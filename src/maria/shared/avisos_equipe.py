"""Avisos da equipe pelo tópico SNS de avisos (issue #579, continuação da #577).

A Maria avisa o grupo do Telegram (e os e-mails assinantes do tópico) quando o Verde cai e quando um atendimento vai ao
humano por erro do sistema. Só na produção: sem `AVISOS_TOPIC_ARN`, ou com `MARIA_AMBIENTE` diferente de `producao`, nada
é publicado. A variável só existe na tarefa de produção (Terraform de SP).

Regras que não mudam:
- O aviso nunca atrasa nem derruba o atendimento: a publicação roda em segundo plano e qualquer erro vira só um log, sem o
  conteúdo da mensagem.
- No máximo 1 aviso a cada 30 minutos por tipo; o seguinte diz quantas ocorrências houve desde o anterior. O limite é por
  tarefa do ECS.
- Versão nova de fluxo (#586) é um evento, não um problema: não entra no limite de 30 minutos, mas cada processo avisa no
  máximo `LIMITE_DE_VERSOES` por subida (trava contra reinício em laço).
- A mensagem leva só tipo, motivo, fluxo e chamada. Nunca `chatId`, CPF, RG, nome, telefone nem relato.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from collections.abc import Callable
from typing import Any

from maria.shared.logger import logger

ORIGEM = "maria-api"
INTERVALO_S = 30 * 60
LIMITE_DE_VERSOES = 10
AMBIENTE_DA_PRODUCAO = "producao"
MOTIVOS_DE_ERRO = frozenset({"erro_interno", "falha_cadastro", "falha_encaminhamento", "falha_envio_email"})

_ultimo_aviso: dict[str, float] = {}
_suprimidos: dict[str, int] = {}
_em_falha: set[str] = set()
_versoes_avisadas = 0
_tarefas: set[asyncio.Task[None]] = set()


def _topico() -> str:
    return os.environ.get("AVISOS_TOPIC_ARN", "")


def ligado() -> bool:
    # Lida a cada chamada, como `maria.fluxos.ambiente()` (que este módulo não importa: evita ciclo com as integrações).
    return bool(_topico()) and os.environ.get("MARIA_AMBIENTE") == AMBIENTE_DA_PRODUCAO


def _corpo(severidade: str, titulo: str, texto: str, dados: dict[str, str]) -> dict[str, Any]:
    return {
        "origem": ORIGEM,
        "titulo": titulo,
        "texto": texto,
        "severidade": severidade,
        "ambiente": "Produção (SP)",
        "dados": dados,
        "link": "",
        "protocolo": "",
    }


def _legivel(mensagem: dict[str, Any]) -> str:
    linhas = [mensagem["titulo"], "", mensagem["texto"], f"Ambiente: {mensagem['ambiente']}"]
    linhas += [f"{chave}: {valor}" for chave, valor in mensagem["dados"].items()]
    return "\n".join(linhas)


def _publicar(mensagem: dict[str, Any]) -> None:
    """`sns:Publish` com um corpo por protocolo (texto para e-mail, JSON para a Lambda do Telegram). Roda numa thread."""
    try:
        from botocore.session import get_session

        cliente: Any = get_session().create_client("sns", region_name=os.environ.get("AWS_REGION", "sa-east-1"))
        cliente.publish(
            TopicArn=_topico(),
            Subject=" ".join(mensagem["titulo"].split())[:100],
            MessageStructure="json",
            Message=json.dumps({"default": _legivel(mensagem), "lambda": json.dumps(mensagem, ensure_ascii=False)}),
        )
    except Exception as erro:
        logger.error("[avisos] aviso da equipe não publicado", err=erro, evento="aviso_equipe", resultado="erro")


def _enviar_em_segundo_plano(mensagem: dict[str, Any], publicar: Callable[[dict[str, Any]], None]) -> None:
    try:
        tarefa = asyncio.get_running_loop().create_task(asyncio.to_thread(publicar, mensagem))
    except RuntimeError:
        return  # sem laço de eventos (chamada fora do servidor): nada a avisar
    _tarefas.add(tarefa)
    tarefa.add_done_callback(_tarefas.discard)


def avisar_problema(tipo: str, titulo: str, texto: str, dados: dict[str, str] | None = None, *, agora: float | None = None) -> bool:
    """Avisa um problema, no máximo 1 vez por `INTERVALO_S` por `tipo`. Devolve se publicou (ou agendou a publicação)."""
    if not ligado():
        return False
    momento = time.monotonic() if agora is None else agora
    anterior = _ultimo_aviso.get(tipo)
    if anterior is not None and momento - anterior < INTERVALO_S:
        _suprimidos[tipo] = _suprimidos.get(tipo, 0) + 1
        return False
    campos = dict(dados or {})
    if _suprimidos.get(tipo):
        campos["Ocorrências desde o último aviso"] = str(_suprimidos[tipo])
    _ultimo_aviso[tipo] = momento
    _suprimidos[tipo] = 0
    _em_falha.add(tipo)
    _enviar_em_segundo_plano(_corpo("erro", titulo, texto, campos), _publicar)
    return True


def avisar_normalizado(tipo: str, titulo: str, texto: str) -> bool:
    """Avisa que o problema `tipo` passou, uma única vez, e só se ele tinha sido avisado antes."""
    if not ligado() or tipo not in _em_falha:
        return False
    _em_falha.discard(tipo)
    _ultimo_aviso.pop(tipo, None)
    _suprimidos.pop(tipo, None)
    _enviar_em_segundo_plano(_corpo("info", titulo, texto, {}), _publicar)
    return True


def avisar_handoff_por_erro(fluxo_id: str, motivo: str | None) -> bool:
    """Handoff ao humano por erro do sistema (não por regra de negócio). `falha_infra_verde` fica com o aviso do Verde."""
    if motivo not in MOTIVOS_DE_ERRO:
        return False
    return avisar_problema(
        f"handoff_{motivo}",
        "Atendimento foi ao humano por erro",
        "Um atendimento terminou no atendimento humano por erro do sistema.",
        {"Motivo": motivo, "Fluxo": fluxo_id},
    )


def _curto(valor: object, limite: int) -> str:
    texto = " ".join(str(valor or "").split())
    return texto if len(texto) <= limite else texto[: limite - 1] + "…"


def avisar_versao_de_fluxo(versao: dict[str, Any]) -> bool:
    """Um fluxo ganhou versão nova em produção (#586). Só campos do versionamento, nunca dado de assistido."""
    global _versoes_avisadas
    if not ligado() or _versoes_avisadas >= LIMITE_DE_VERSOES:
        return False
    _versoes_avisadas += 1
    dados = {"Fluxo": _curto(versao.get("nome") or versao.get("fluxo"), 80)}
    for rotulo, chave, limite in (
        ("Solicitado por", "solicitante", 80),
        ("PR", "pr_numero", 10),
        ("Commit", "commit_sha", 7),
    ):
        if versao.get(chave):
            dados[rotulo] = _curto(versao[chave], limite)
    texto = _curto(versao.get("resumo"), 600) or "Sem resumo registrado."
    titulo = f"Fluxo {dados['Fluxo']} mudou em produção"
    _enviar_em_segundo_plano(_corpo("info", titulo, texto, dados), _publicar)
    return True
