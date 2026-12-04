"""Grava a conversa em segundo plano, depois da resposta (issue #649).

`registrando_conversa` embrulha o handler de uma rota. O handler roda como sempre e a resposta sai; só depois, numa tarefa em
segundo plano, a mensagem da pessoa e a resposta da Maria vão para o banco (`conversa_db`) e a mensagem da pessoa é rotulada
(`ia.sentimento`). Nada disso entra no caminho da resposta: com `GRAVAR_CONVERSA` desligada (padrão) o embrulho só devolve o
que o handler devolveu.

- **Só o que o atendimento processou**: resposta 200. Um 409 ("em processamento", "já concluído") ou um 400 não grava nada, e a
  repetição da mesma mensagem que o #484 devolve antes do fluxo nem chega aqui, então a repetição não vira mensagem nova.
- **Erro nunca derruba o atendimento**: a tarefa em segundo plano engole qualquer erro e registra só o tipo dele.
- **Ordem**: a sequência e o turno são reservados pelo banco, de forma atômica, na hora da gravação.
"""

from __future__ import annotations

import asyncio
import functools
from collections.abc import Awaitable, Callable
from typing import Any

from maria.api.pipeline import Contexto, Resposta
from maria.ia.sentimento import classificacao_ligada, classificar_mensagem
from maria.shared.conversa_db import MensagemRegistrada, gravacao_ligada, gravar_rotulo, registrar_rodada
from maria.shared.logger import logger

Handler = Callable[[Contexto], Awaitable[Resposta]]

# Referências fortes: o asyncio só guarda referência fraca das tarefas, e uma tarefa sem dono pode sumir antes de terminar.
_tarefas: set[asyncio.Task[None]] = set()
PRAZO_DO_FECHAMENTO_S = 10.0


def _texto(valor: Any) -> str | None:
    return valor if isinstance(valor, str) and valor.strip() else None


def _da_pessoa(corpo: Any, campos: tuple[str, ...]) -> str | None:
    if not isinstance(corpo, dict):
        return None
    for campo in campos:
        texto = _texto(corpo.get(campo))
        if texto is not None:
            return texto
    return None


async def _gravar(chat_id: str, texto_assistido: str | None, texto_maria: str | None, flow_id: str | None) -> None:
    registro: MensagemRegistrada | None = await registrar_rodada(chat_id, texto_assistido, texto_maria, flow_id)
    if registro is None or registro.id_assistido is None or texto_assistido is None or not classificacao_ligada():
        return
    rotulo = await classificar_mensagem(texto_assistido)
    if rotulo is not None:
        await gravar_rotulo(registro.id_assistido, rotulo)


async def _gravar_sem_levantar(chat_id: str, texto_assistido: str | None, texto_maria: str | None, flow_id: str | None) -> None:
    try:
        await _gravar(chat_id, texto_assistido, texto_maria, flow_id)
    except Exception as erro:
        logger.warn("[conversa] a gravação em segundo plano falhou", tipoErro=type(erro).__name__, evento="conversa_nao_gravada")


def agendar_gravacao(ctx: Contexto, resposta: Resposta, campos_da_pessoa: tuple[str, ...]) -> None:
    """Agenda a gravação da rodada em segundo plano. Nunca levanta e nunca espera o banco."""
    try:
        if not gravacao_ligada() or resposta.status != 200 or not isinstance(resposta.corpo, dict):
            return
        chat_id = ctx.corpo.get("chatId") if isinstance(ctx.corpo, dict) else None
        if not isinstance(chat_id, str) or not chat_id:
            return
        texto_maria = _texto(resposta.corpo.get("resposta"))
        texto_assistido = _da_pessoa(ctx.corpo, campos_da_pessoa)
        if texto_maria is None and texto_assistido is None:
            return
        flow_id = resposta.corpo.get("flowId")
        tarefa = asyncio.get_running_loop().create_task(
            _gravar_sem_levantar(chat_id, texto_assistido, texto_maria, flow_id if isinstance(flow_id, str) else None)
        )
        _tarefas.add(tarefa)
        tarefa.add_done_callback(_tarefas.discard)
    except Exception as erro:
        logger.warn("[conversa] não agendou a gravação", tipoErro=type(erro).__name__, evento="conversa_nao_gravada")


def registrando_conversa(*campos_da_pessoa: str) -> Callable[[Handler], Handler]:
    """Embrulha o handler de uma rota. `campos_da_pessoa` são os campos do corpo que trazem o texto da pessoa
    (o primeiro presente vale); vazio quando a rota não recebe texto dela (a Maria só fala)."""

    def decorador(handler: Handler) -> Handler:
        @functools.wraps(handler)
        async def embrulhado(ctx: Contexto) -> Resposta:
            resposta = await handler(ctx)
            agendar_gravacao(ctx, resposta, campos_da_pessoa)
            return resposta

        return embrulhado

    return decorador


async def aguardar_gravacoes(prazo_s: float = PRAZO_DO_FECHAMENTO_S) -> None:
    """Espera as gravações em andamento (fim do lifespan e testes). Passou o prazo, desiste do que faltou."""
    pendentes = list(_tarefas)
    if not pendentes:
        return
    _, faltaram = await asyncio.wait(pendentes, timeout=prazo_s)
    for tarefa in faltaram:
        tarefa.cancel()
