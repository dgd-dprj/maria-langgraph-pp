"""Rotas de atendimento (develop: `rotas/atendimentos.ts` @ 1157a6d).

`POST /atendimentos` e o núcleo `criar_atendimento`, que a rota do orquestrador
usa, entraram no PR 1 do módulo api. `GET /atendimentos/:chatId` e
`POST /atendimentos/respostas`, com o TTL de inatividade (#166, #227, #234),
entram no PR 2 (spec 07, D-4).
"""

from __future__ import annotations

import copy
import math
import os
import time
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, ClassVar

from langgraph.types import Command

from maria.api import esquemas
from maria.api.conversa import registrando_conversa
from maria.api.dados_conhecidos import sem_campos_internos
from maria.api.pipeline import Contexto, LogRequisicao, Resposta, Rota
from maria.fluxos import ID_PESSOA_PRESA, ID_VIOLENCIA_DOMESTICA, FluxoConfig, buscar_fluxo, fluxo_em_teste_liga
from maria.fluxos.pessoa_presa.graph import campos_de_log_do_fim, conferir_parentesco_conhecido
from maria.orquestrador.fila import (
    AssuntoPendente,
    com_dados_do_fim,
    opcoes_do_fim,
    para_a_tykhe,
    texto_fim_da_conversa,
    texto_fim_do_assunto,
    texto_pendentes_no_atendimento_humano,
    urgencia_de,
)
from maria.orquestrador.graph import (
    assunto_guardado_do_chat,
    assuntos_em_aberto,
    assuntos_pendentes_do_chat,
    resumo_da_conversa,
    usuario_do_chat,
)
from maria.shared import _js
from maria.shared._js import AUSENTE, numero_js
from maria.shared.atendimentos_db import ConclusaoAtendimento, obter_atendimentos_store
from maria.shared.avisos_equipe import avisar_handoff_inesperado
from maria.shared.motivos_handoff import garantir_motivo_do_handoff
from maria.shared.pendentes_db import obter_pendentes_store
from maria.shared.respostas import normalizar_resposta, resposta_eh_nao, resposta_eh_sim
from maria.shared.trava import trava

# Formas naturais de responder à confirmação de TTL além de sim/não (#227), já
# normalizadas (sem acento, minúsculas: ver normalizar_resposta).
CONTINUAR_TTL = frozenset(("quero", "continuar", "quero continuar", "continua", "pode continuar"))
RECOMECAR_TTL = frozenset(("recomecar", "quero recomecar", "comecar de novo", "nao quero"))
TEXTO_CONFIRMACAO_TTL = "Já faz um tempo desde sua última mensagem. Quer continuar de onde você parou?"
MENSAGEM_EXPIRADO = "Essa conversa expirou por inatividade. Pra continuar, inicie um novo atendimento."
# #270: atendimento registrado cujo checkpoint não existe mais (no corte da migração,
# todas as conversas em andamento). Não é inatividade, por isso o texto é outro.
MENSAGEM_CONVERSA_SEM_CHECKPOINT = "Não consegui continuar essa conversa de onde ela parou. Pra seguir, inicie um novo atendimento."


class EmptyInputError(Exception):
    """O erro do LangGraph JS para `new Command({ resume: "" })` (`pregel/loop.js:663`).

    Decisão D-2 (spec 07): o LangGraph Python aceita `resume=""` e retoma o grafo
    com uma resposta vazia, que numa pergunta sim/não conta como "não", sem
    nenhum sinal. Develop responde 500. A guarda reproduz o 500, com a mesma
    mensagem e o mesmo `name` no log."""

    campos_log_js: ClassVar[dict[str, str]] = {"name": "EmptyInputError"}

    def __init__(self) -> None:
        super().__init__("Received empty Command input")


def ttl_inatividade_horas() -> float:
    """`Number(process.env.TTL_INATIVIDADE_HORAS ?? "24")`, lido a cada requisição:
    "abc" é NaN (o TTL nunca dispara) e "" é 0 (dispara sempre), como no JS."""
    return numero_js(os.environ.get("TTL_INATIVIDADE_HORAS", "24"))


def _arredondar_js(valor: float) -> int:
    # Math.round do JS: meio arredonda para cima (o round do Python vai para o par).
    return math.floor(valor + 0.5)


def destino_do_log(fluxo_id: str, status_final: Any, valores: Mapping[str, Any] | None = None) -> str | None:
    """Issue #92: o `destino` do desfecho. Issue #288: também vai na resposta de atendimento encerrado.
    `valores` com `destino` (o fluxo concluído que define o próprio, como `email_enviado`) vale para `concluido`."""
    if status_final == "handoff_humano":
        return "atendimento_humano"
    if status_final == "expirado":
        return "sessao_expirada"
    if fluxo_id == ID_VIOLENCIA_DOMESTICA:
        return "agendamento"
    if status_final == "concluido" and valores is not None and isinstance(valores.get("destino"), str):
        return str(valores["destino"])
    return None


def montar_links(chat_id: str, status: str) -> dict[str, Any]:
    links: dict[str, Any] = {"self": {"href": f"/atendimentos/{chat_id}"}}
    if status == "em_andamento":
        links["responder"] = {"href": "/atendimentos/respostas", "method": "POST"}
    return links


def extrair_interrupt(resultado: Mapping[str, Any]) -> Any:
    """`__interrupt__?.[0]?.value`: None quando o grafo não pausou."""
    pendentes = resultado.get("__interrupt__") or []
    return pendentes[0].value if pendentes else None


def _dados_coletados(valores: Mapping[str, Any], concluido: bool = False, fluxo: FluxoConfig | None = None) -> dict[str, Any]:
    # Decisão 2026-09-09: o cpf, e só quando é texto. O fluxo pode acrescentar os dele (#448).
    cpf = valores.get("cpf")
    dados: dict[str, Any] = {"cpf": cpf} if isinstance(cpf, str) else {}
    if fluxo is not None and fluxo.extrair_dados_coletados is not None:
        dados.update(fluxo.extrair_dados_coletados(valores))
    # #398: os links das imagens (segredo) só na conclusão, para a Tykhe repassá-los à Lambda de e-mail.
    links = valores.get("imagensLinks")
    if concluido and isinstance(links, dict) and links:
        dados["imagens"] = dict(links)
    return dados


def montar_resposta_atendimento(
    fluxo: FluxoConfig, fluxo_id: str, chat_id: str, interrupt: Any, valores: Mapping[str, Any]
) -> dict[str, Any]:
    """Mesmo corpo para criar, consultar e responder (`atendimentos.ts:194-242`)."""
    metadados = fluxo.extrair_metadados(valores)
    if interrupt is not None:
        dados_coletados = _dados_coletados(valores, fluxo=fluxo)
        return {
            "resposta": _js.opt(interrupt, "pergunta"),
            "tipoResposta": _js.opt(interrupt, "tipo"),
            "opcoes": _js.opt(interrupt, "opcoes"),
            **({"tipoImagem": interrupt["tipoImagem"]} if isinstance(interrupt, Mapping) and "tipoImagem" in interrupt else {}),
            "status": "em_andamento",
            "flowId": fluxo_id,
            "metadados": metadados,
            "dadosColetados": dados_coletados,
            "_links": montar_links(chat_id, "em_andamento"),
        }
    status = _js.coalesce(valores.get("statusFinal"), "concluido")
    dados_coletados = _dados_coletados(valores, concluido=status == "concluido", fluxo=fluxo)
    padrao = fluxo.mensagem_concluido if status == "concluido" else fluxo.mensagem_handoff
    corpo: dict[str, Any] = {
        "resposta": _js.coalesce(valores.get("mensagemFinal"), padrao),
        "tipoResposta": "texto",
        "status": status,
        "flowId": fluxo_id,
        "metadados": metadados,
        "dadosColetados": dados_coletados,
        # {0,0,0}, e não ausente, quando nenhuma chamada de IA rodou (#35, #69, #92).
        "tokensGastos": _js.coalesce(valores.get("tokensGastos"), {"input": 0, "output": 0, "total": 0}),
        "_links": montar_links(chat_id, status),
    }
    # #288: o "para onde vai", o mesmo valor que já vai para o log e para a tabela `atendimentos`.
    destino = destino_do_log(fluxo_id, status, valores)
    if destino is not None:
        corpo["destino"] = destino
    return corpo


async def criar_atendimento(
    fluxo: FluxoConfig,
    fluxo_id: str,
    chat_id_corpo: Any,
    dados_conhecidos: Any,
    log: LogRequisicao,
    via_orquestrador: bool = False,
) -> Resposta:
    """Núcleo de "criar (ou retomar) um atendimento" (`atendimentos.ts:254-356`).

    `via_orquestrador` NUNCA vem de `dadosConhecidos` (#191): qualquer
    `viaOrquestrador` dentro dele é descartado.
    """
    # `!chatIdBody && NODE_ENV !== "test"`: "" também é ausente.
    if not _js.verdadeiro(chat_id_corpo) and os.environ.get("APP_ENV") != "test":
        return Resposta(400, {"erro": "chatId obrigatório"})
    chat_id_gerado = not _js.verdadeiro(chat_id_corpo)
    chat_id: str = str(uuid.uuid4()) if chat_id_gerado else chat_id_corpo
    if chat_id_gerado:
        log.warn("chatId ausente na requisição — gerado UUID (só permitido em NODE_ENV=test)", fluxoId=fluxo_id, chatId=chat_id)

    # #453: duas chamadas iguais ao mesmo tempo (um reenvio da Tykhe) não rodam o fluxo duas vezes. A trava vale entre
    # processos (no banco) e tem espera máxima: a segunda chamada espera a primeira terminar e devolve o estado atual.
    async with trava(f"atendimento:{chat_id}") as obtida:
        return await _criar_ou_retomar(fluxo, fluxo_id, chat_id, dados_conhecidos, log, via_orquestrador, obtida)


async def _criar_ou_retomar(
    fluxo: FluxoConfig,
    fluxo_id: str,
    chat_id: str,
    dados_conhecidos: Any,
    log: LogRequisicao,
    via_orquestrador: bool,
    trava_obtida: bool,
) -> Resposta:
    # Registra chatId→flowId ANTES de tocar no grafo: chatId de outro fluxo é 409.
    store = await obter_atendimentos_store()
    registro = await store.registrar(chat_id, fluxo_id)
    # `is False`, e não `not`: o Pylance só estreita a união RegistroOk | RegistroConflito pela
    # comparação com o literal; com `not`, acusava `flowIdExistente` inexistente (o mypy aceita os dois).
    if registro["ok"] is False:
        existente = registro["flowIdExistente"]
        log.warn("chatId já pertence a outro flowId", chatId=chat_id, fluxoId=fluxo_id, flowIdExistente=existente)
        return Resposta(409, {"erro": f"chatId já está em uso pelo flowId {existente}"})

    config: Any = {"configurable": {"thread_id": chat_id, "fluxoId": fluxo_id}}
    grafo = fluxo.obter_grafo()

    # Idempotente: chatId que já existe devolve o estado atual, sem invoke de novo
    # (invoke num thread existente reiniciaria o grafo; achado ao vivo 2026-08-31).
    estado = await grafo.aget_state(config)
    interrupt_anterior = next((i.value for t in estado.tasks for i in t.interrupts), None)
    valores_anteriores = dict(estado.values or {})
    if interrupt_anterior is not None or len(valores_anteriores) > 0:
        log.warn("POST em chatId que já existe — devolvendo estado atual, sem reiniciar", fluxoId=fluxo_id, chatId=chat_id)
        corpo = montar_resposta_atendimento(fluxo, fluxo_id, chat_id, interrupt_anterior, valores_anteriores)
        return Resposta(200, corpo, {"Location": f"/atendimentos/{chat_id}"})

    if not trava_obtida:
        # #453: a primeira chamada ainda está rodando depois da espera máxima e não gravou nada. Rodar o fluxo aqui
        # o abriria duas vezes; devolver o estado vazio diria à pessoa algo que não aconteceu. Fica um 409 que
        # pede para tentar de novo, e a próxima tentativa encontra o estado gravado.
        log.warn(
            "atendimento em processamento por outra chamada — sem rodar de novo",
            fluxoId=fluxo_id,
            chatId=chat_id,
            evento="atendimento_em_processamento",
        )
        return Resposta(409, {"erro": "atendimento em processamento — tente de novo em instantes", "status": "em_andamento"})

    log.info("atendimento criado", fluxoId=fluxo_id, chatId=chat_id, evento="atendimento_criado")
    dados = {k: v for k, v in (dados_conhecidos if isinstance(dados_conhecidos, dict) else {}).items() if k != "viaOrquestrador"}
    # #764: o `parentesco` que a Tykhe manda em `dadosConhecidos` passa pela regra do #759 antes de virar estado. Aqui, no
    # ponto por onde as duas entradas passam (POST /atendimentos e orquestrador, já com os dados mesclados), um valor fora
    # do contrato é retirado e a Maria pergunta, em vez de pular a pergunta e voltar à Tykhe sem conferência.
    if fluxo_id == ID_PESSOA_PRESA:
        dados = conferir_parentesco_conhecido(dados, log, "orquestrador" if via_orquestrador else "atendimentos")
    resultado: dict[str, Any] = await grafo.ainvoke({**dados, "viaOrquestrador": via_orquestrador}, config)

    interrupt = extrair_interrupt(resultado)
    await _registrar_rodada(fluxo_id, chat_id, interrupt, resultado, log)
    corpo = montar_resposta_atendimento(fluxo, fluxo_id, chat_id, interrupt, resultado)
    return Resposta(200, corpo, {"Location": f"/atendimentos/{chat_id}"})


async def _registrar_rodada(fluxo_id: str, chat_id: str, interrupt: Any, resultado: dict[str, Any], log: LogRequisicao) -> None:
    """Log da pergunta enviada ou do desfecho e, no desfecho, a gravação em
    `atendimentos` (#83, #90, #92). Mesmo trecho na criação e na resposta."""
    if interrupt is not None:
        log.info(
            "pergunta enviada",
            fluxoId=fluxo_id,
            chatId=chat_id,
            evento="pergunta_enviada",
            status="em_andamento",
            tipoResposta=_js.opt(interrupt, "tipo"),
            viaIA=_js.coalesce(resultado.get("perguntaAtualViaIA"), False),
            tokensGastosTotal=resultado.get("perguntaAtualTokensTotal"),
        )
        return
    garantir_motivo_do_handoff(resultado)  # todo atendimento humano tem motivo; sem um conhecido, `inesperado`
    status_final = resultado.get("statusFinal")
    destino = destino_do_log(fluxo_id, status_final, resultado)
    # `status="concluido"` é o de develop (o atendimento terminou) e fica, porque os painéis contam por ele. #457: o
    # `statusFinal` diz como terminou (`concluido` ou `handoff_humano`), e a pessoa presa ganha o porquê do
    # atendimento humano, sem dado pessoal.
    log.info(
        "atendimento finalizado",
        fluxoId=fluxo_id,
        chatId=chat_id,
        evento="atendimento_finalizado",
        status="concluido",
        destino=destino,
        motivoHandoff=resultado.get("motivoHandoff"),
        tokensGastos=resultado.get("tokensGastos"),
        statusFinal=status_final,
        **(campos_de_log_do_fim(resultado) if fluxo_id == ID_PESSOA_PRESA else {}),
    )
    if status_final == "handoff_humano":
        avisar_handoff_inesperado(fluxo_id, resultado.get("motivoHandoff"))  # só `inesperado`, só produção
    if _js.verdadeiro(status_final):
        conclusao: dict[str, Any] = {"statusFinal": status_final}
        for chave, valor in (
            ("destino", destino),
            ("motivoHandoff", resultado.get("motivoHandoff")),
            ("tokensGastos", resultado.get("tokensGastos")),
        ):
            if valor is not None:
                conclusao[chave] = valor
        store = await obter_atendimentos_store()
        await store.concluir(chat_id, ConclusaoAtendimento(**conclusao))  # type: ignore[typeddict-item]


def _tipo_json(valor: Any) -> str:
    if isinstance(valor, bool):
        return "boolean"
    if isinstance(valor, int | float):
        return "number"
    if isinstance(valor, list):
        return "array"
    return "object" if isinstance(valor, dict) else type(valor).__name__


def normalizar_cpf_conhecido(corpo: dict[str, Any], log: LogRequisicao) -> Resposta | None:
    """#296: `dadosConhecidos.cpf` é texto. Número inteiro (a Tykhe mandou `"cpf": {{CPF}}` sem aspas) vira
    texto de 11 dígitos, com os zeros à esquerda que o número perdeu, e o log diz que houve conversão (sem o
    valor). Qualquer outro tipo (decimal, booleano, lista, objeto, número fora de 11 dígitos) é 400 com o motivo.
    Texto, vazio e ausente ficam como estão. Muda `corpo` no lugar."""
    conhecidos = corpo.get("dadosConhecidos")
    if not isinstance(conhecidos, dict) or "cpf" not in conhecidos:
        return None
    cpf = conhecidos["cpf"]
    if cpf is None or isinstance(cpf, str):
        return None
    if isinstance(cpf, int) and not isinstance(cpf, bool) and 0 <= cpf <= 99_999_999_999:
        conhecidos["cpf"] = str(cpf).zfill(11)
        log.warn("dadosConhecidos.cpf veio como número; convertido em texto", campo="dadosConhecidos.cpf", tipoRecebido="number")
        return None
    log.warn("dadosConhecidos.cpf com tipo inválido", campo="dadosConhecidos.cpf", tipoRecebido=_tipo_json(cpf))
    return Resposta(400, {"erro": "dadosConhecidos.cpf deve ser texto (ou número inteiro de até 11 dígitos)"})


@registrando_conversa()
async def _post_atendimentos(ctx: Contexto) -> Resposta:
    corpo: dict[str, Any] = ctx.corpo
    recusa = normalizar_cpf_conhecido(corpo, ctx.log)
    if recusa is not None:
        return recusa
    fluxo_id = corpo.get("flowId", AUSENTE)
    if not _js.verdadeiro(fluxo_id):
        return Resposta(400, {"erro": "flowId obrigatório"})
    fluxo = await buscar_fluxo(fluxo_id)
    if fluxo is None:
        return Resposta(404, {"erro": "fluxo não encontrado — ver GET /fluxos"})
    # #240: campo interno dos fluxos em `dadosConhecidos` não entra no estado; o nome vai para o log.
    conhecidos = sem_campos_internos(corpo.get("dadosConhecidos", AUSENTE), ctx.log, "atendimentos")
    # 200, e não 201: a Tykhe só reconhece 200 como sucesso (pedido explícito).
    return await criar_atendimento(fluxo, fluxo_id, corpo.get("chatId", AUSENTE), conhecidos, ctx.log)


async def _fluxo_do_chat(chat_id: Any) -> tuple[FluxoConfig, str] | Resposta:
    """flowId pela tabela `atendimentos` (o chatId basta; decisão de 2026-09-02)."""
    store = await obter_atendimentos_store()
    fluxo_id = await store.buscar_flow_id(chat_id)
    if not _js.verdadeiro(fluxo_id):
        return Resposta(404, {"erro": "atendimento não encontrado"})
    # Só estreita o tipo para o mypy: o `if` acima já devolveu 404 sem fluxo.
    assert fluxo_id is not None  # noqa: S101
    # A conversa já começou: um fluxo em teste desligado depois disso termina normalmente (#324).
    fluxo = await buscar_fluxo(fluxo_id, conversa_em_andamento=True)
    if fluxo is None:
        return Resposta(404, {"erro": "fluxo não encontrado — ver GET /fluxos"})
    return fluxo, fluxo_id


async def _get_atendimento(ctx: Contexto) -> Resposta:
    """`GET /atendimentos/:chatId`: lê o checkpoint, sem avançar o fluxo."""
    chat_id = ctx.parametros["chatId"]
    achado = await _fluxo_do_chat(chat_id)
    if isinstance(achado, Resposta):
        return achado
    fluxo, fluxo_id = achado
    # fluxoId no configurable: é ele que correlaciona os logs de dentro dos nós.
    config: Any = {"configurable": {"thread_id": chat_id, "fluxoId": fluxo_id}}
    estado = await fluxo.obter_grafo().aget_state(config)
    # `estado.tasks?.[0]?.interrupts?.[0]?.value`: só a primeira tarefa.
    interrupt = estado.tasks[0].interrupts[0].value if estado.tasks and estado.tasks[0].interrupts else None
    valores = dict(estado.values or {})
    if not _js.verdadeiro(interrupt) and len(valores) == 0:
        return Resposta(404, {"erro": "atendimento não encontrado"})
    return Resposta(200, montar_resposta_atendimento(fluxo, fluxo_id, chat_id, interrupt, valores))


def _expirado(
    fluxo: FluxoConfig, fluxo_id: str, chat_id: str, valores: Mapping[str, Any], mensagem: str = MENSAGEM_EXPIRADO
) -> dict[str, Any]:
    return montar_resposta_atendimento(fluxo, fluxo_id, chat_id, None, {**valores, "statusFinal": "expirado", "mensagemFinal": mensagem})


async def _com_o_que_falta(chat_id: str, corpo: dict[str, Any], final: str, pendentes: list[AssuntoPendente]) -> None:
    """#450, no fim de um assunto concluído (só no release).

    - Com um urgente na vez nesta conversa (2026-11-10): "Ainda falta um assunto urgente…", e a Tykhe abre o próximo.
      O fim da conversa fica para o fim dele.
    - Senão, o fim da conversa (decisão da Nicole, 2026-11-11): o resumo do que foi atendido, a pergunta, o que ainda
      está em aberto (desta conversa e guardado de outras) e os botões em `opcoesDoFim` (um por assunto em aberto, o
      assunto novo e o encerrar). Vão também em `resumoDaConversa` e `assuntosEmAberto`."""
    if pendentes and urgencia_de(pendentes[0]) == "urgente":
        corpo["resposta"] = f"{final}\n\n{texto_fim_do_assunto(pendentes, await usuario_do_chat(chat_id) is not None)}"
        return
    resumo = await resumo_da_conversa(chat_id, str(corpo.get("status")))
    if not resumo:
        return  # conversa que não passou pelo orquestrador: o fim fica como era
    abertos = await assuntos_em_aberto(chat_id)
    guardados = any("venceEm" in a for a in abertos)
    corpo["resposta"] = f"{final}\n\n{texto_fim_da_conversa(resumo, abertos, guardados)}"
    corpo["resumoDaConversa"] = resumo
    if abertos:
        corpo["assuntosEmAberto"] = para_a_tykhe(abertos)
    corpo["opcoesDoFim"] = opcoes_do_fim(abertos)


# #484: a Tykhe desiste de uma resposta lenta em cerca de 11 s e repete a mesma mensagem (até 3 vezes). Se a Maria já
# avançou com a primeira, a repetição cairia na pergunta seguinte (o número do processo lido como RG). Uma repetição
# idêntica de uma resposta que foi lenta devolve a resposta já calculada, sem avançar o fluxo de novo. Só vale para
# resposta lenta: quem repete "Sim" de propósito, logo em seguida, a uma pergunta que respondeu rápido, é lido normalmente.
DURACAO_LENTA_S = 5.0
JANELA_REENVIO_S = 15.0


@dataclass
class _UltimaResposta:
    texto: str
    fim: float  # time.monotonic() de quando a resposta ficou pronta
    duracao_s: float
    resposta: Resposta


# Em memória, por conversa: com uma tarefa só no ECS (`desired_count = 1`) cobre o reenvio; durante um deploy, em que
# duas ou três tarefas atendem ao mesmo tempo, o reenvio que cair em outra tarefa é lido como antes.
_ultimas_respostas: dict[str, _UltimaResposta] = {}


def _esquecer_respostas_antigas(agora: float) -> None:
    for chave in [c for c, u in _ultimas_respostas.items() if agora - u.fim > 10 * JANELA_REENVIO_S]:
        del _ultimas_respostas[chave]


async def _post_respostas(ctx: Contexto) -> Resposta:
    """`POST /atendimentos/respostas`, com a trava por conversa e a conferência de repetição (#484)."""
    chegada = time.monotonic()
    chat_id = ctx.corpo.get("chatId", AUSENTE)
    texto = ctx.corpo.get("resposta", AUSENTE)
    if not (isinstance(chat_id, str) and isinstance(texto, str) and chat_id and texto):
        return await _processar_resposta(ctx)  # os 400 de sempre
    # A trava entre processos segura a repetição até a primeira terminar: duas respostas da mesma conversa nunca avançam
    # o fluxo ao mesmo tempo (a Tykhe repetiu a mensagem com a primeira ainda no Verde, e as três rodavam juntas).
    async with trava(f"resposta:{chat_id}") as obtida:
        if not obtida:
            ctx.log.warn(
                "resposta em processamento por outra chamada — sem rodar de novo",
                chatId=chat_id,
                evento="resposta_em_processamento",
            )
            return Resposta(409, {"erro": "atendimento em processamento — tente de novo em instantes", "status": "em_andamento"})
        anterior = _ultimas_respostas.get(chat_id)
        if (
            anterior is not None
            and anterior.texto == texto
            and anterior.duracao_s >= DURACAO_LENTA_S
            and chegada - anterior.fim <= JANELA_REENVIO_S
        ):
            ctx.log.warn(
                "resposta repetida depois de uma resposta lenta — devolvendo a anterior, sem avançar o fluxo",
                chatId=chat_id,
                evento="resposta_repetida",
                duracaoMs=round(anterior.duracao_s * 1000),
            )
            # Cópia rasa: o corpo leva o sentinela `AUSENTE` (por identidade), que uma cópia profunda trocaria por outro objeto.
            return Resposta(anterior.resposta.status, copy.copy(anterior.resposta.corpo), dict(anterior.resposta.cabecalhos))
        inicio = time.monotonic()
        resposta = await _processar_resposta(ctx)
        fim = time.monotonic()
        _esquecer_respostas_antigas(fim)
        if resposta.status == 200:
            _ultimas_respostas[chat_id] = _UltimaResposta(texto, fim, fim - inicio, resposta)
        else:
            _ultimas_respostas.pop(chat_id, None)
        return resposta


@registrando_conversa("resposta")
async def _processar_resposta(ctx: Contexto) -> Resposta:
    """`POST /atendimentos/respostas`: avança o fluxo, com o TTL de inatividade
    checado antes de tocar no grafo (#166). O checkpoint nunca sabe de
    "expirado": isso é só controle da tabela `atendimentos`."""
    corpo: dict[str, Any] = ctx.corpo
    chat_id = corpo.get("chatId", AUSENTE)
    if not _js.verdadeiro(chat_id):
        return Resposta(400, {"erro": "chatId obrigatório"})
    resposta = corpo.get("resposta", AUSENTE)
    # #185: resposta vazia viraria Command(resume="") lá embaixo.
    if not _js.verdadeiro(resposta):
        return Resposta(400, {"erro": "resposta obrigatório"})
    achado = await _fluxo_do_chat(chat_id)
    if isinstance(achado, Resposta):
        return achado
    fluxo, fluxo_id = achado
    store = await obter_atendimentos_store()

    config: Any = {"configurable": {"thread_id": chat_id, "fluxoId": fluxo_id}}
    grafo = fluxo.obter_grafo()
    estado_anterior = await grafo.aget_state(config)
    retomando = len(estado_anterior.next or ()) > 0
    valores_atuais = dict(estado_anterior.values or {})

    async def processar(texto: str) -> Resposta:
        # A resposta vai como texto cru: nos sim_nao, a Tykhe manda "true"/"false".
        if texto == "":
            raise EmptyInputError()
        resultado: dict[str, Any] = await grafo.ainvoke(Command(resume=texto), config)
        await store.marcar_atividade(chat_id)
        interrupt = extrair_interrupt(resultado)
        await _registrar_rodada(fluxo_id, chat_id, interrupt, resultado, ctx.log)
        corpo_resposta = montar_resposta_atendimento(fluxo, fluxo_id, chat_id, interrupt, resultado)
        if interrupt is None:
            # #435 (multi-fluxo, só no release): no fim do fluxo, os outros assuntos do relato.
            pendentes = await assuntos_pendentes_do_chat(chat_id)
            if pendentes:
                # #442: o CPF informado neste assunto segue para os próximos, para não ser pedido de novo.
                corpo_resposta["assuntosPendentes"] = com_dados_do_fim(pendentes, corpo_resposta.get("dadosColetados"))
            # #450 (só no release): o assunto guardado que este atendimento atendia fica resolvido.
            guardado = await assunto_guardado_do_chat(chat_id)
            if guardado is not None:
                await (await obter_pendentes_store()).marcar(guardado, "resolvido")
            final = corpo_resposta.get("resposta")
            if fluxo_em_teste_liga() and corpo_resposta.get("status") == "concluido" and isinstance(final, str):
                await _com_o_que_falta(chat_id, corpo_resposta, final, pendentes or [])
            elif fluxo_em_teste_liga() and corpo_resposta.get("status") == "handoff_humano" and pendentes and isinstance(final, str):
                # Decisão da Nicole (2026-11-13): no atendimento humano, só o aviso do que ficou para depois.
                corpo_resposta["resposta"] = f"{final}\n\n{texto_pendentes_no_atendimento_humano(pendentes)}"
        return Resposta(200, corpo_resposta)

    atividade = await store.buscar_atividade(chat_id)
    if atividade is not None and atividade.get("statusFinal") == "expirado":
        erro = {"erro": "atendimento expirado por inatividade — inicie um novo atendimento"}
        return Resposta(409, {**erro, **_expirado(fluxo, fluxo_id, chat_id, valores_atuais)})

    # Resposta à pergunta "quer continuar?", e não à pergunta de negócio.
    if atividade is not None and atividade["aguardandoConfirmacaoTtl"]:
        # #227: a tolerância dos nós sim_nao, mais as formas naturais desta pergunta.
        quis_continuar = resposta_eh_sim(resposta) or normalizar_resposta(resposta) in CONTINUAR_TTL
        quis_recomecar = resposta_eh_nao(resposta) or normalizar_resposta(resposta) in RECOMECAR_TTL
        if not quis_continuar and not quis_recomecar:
            # Nem sim nem não: pergunta de novo, sem expirar e sem perder a resposta guardada.
            ctx.log.info(
                "resposta à confirmação de TTL não reconhecida — perguntando de novo",
                fluxoId=fluxo_id,
                chatId=chat_id,
                evento="ttl_confirmacao_repetida",
            )
            pergunta = {"pergunta": TEXTO_CONFIRMACAO_TTL, "tipo": "sim_nao"}
            return Resposta(200, montar_resposta_atendimento(fluxo, fluxo_id, chat_id, pergunta, valores_atuais))
        if quis_recomecar:
            destino = destino_do_log(fluxo_id, "expirado")
            conclusao: ConclusaoAtendimento = {"statusFinal": "expirado"}
            if destino is not None:
                conclusao["destino"] = destino
            await store.concluir(chat_id, conclusao)
            ctx.log.info(
                "atendimento marcado como expirado — pessoa optou por recomeçar",
                fluxoId=fluxo_id,
                chatId=chat_id,
                evento="atendimento_expirado",
            )
            return Resposta(200, _expirado(fluxo, fluxo_id, chat_id, valores_atuais))
        # Continuar: processa a resposta ORIGINAL guardada quando a confirmação foi pedida.
        original = _js.coalesce(await store.resolver_confirmacao_ttl_continuar(chat_id), "")
        ctx.log.info("resposta recebida (retomada após confirmação de TTL)", fluxoId=fluxo_id, chatId=chat_id, evento="resposta_recebida")
        return await processar(original)

    if not retomando and len(valores_atuais) == 0:
        # #270 (melhoria sobre develop, decisão 3 do corte, #268): o atendimento existe
        # na tabela, mas o checkpoint não. Sem esta guarda, o estado vazio virava
        # "concluido" com a mensagem de sucesso do fluxo ("Já confirmei os dados…"),
        # sem que nada tivesse acontecido. Develop responde igual (controle executado
        # em 2026-10-21): é herdado, e o corte o faria acontecer com toda conversa em
        # andamento. Reaproveita a resposta de expirado do TTL: 409, status expirado.
        destino_sem_checkpoint = destino_do_log(fluxo_id, "expirado")
        conclusao_sem_checkpoint: ConclusaoAtendimento = {"statusFinal": "expirado"}
        if destino_sem_checkpoint is not None:
            conclusao_sem_checkpoint["destino"] = destino_sem_checkpoint
        await store.concluir(chat_id, conclusao_sem_checkpoint)
        ctx.log.warn(
            "atendimento sem checkpoint — a conversa não continua, tratado como expirado",
            fluxoId=fluxo_id,
            chatId=chat_id,
            evento="atendimento_sem_checkpoint",
        )
        erro = {"erro": "atendimento sem conversa em andamento — inicie um novo atendimento"}
        return Resposta(409, {**erro, **_expirado(fluxo, fluxo_id, chat_id, valores_atuais, MENSAGEM_CONVERSA_SEM_CHECKPOINT)})

    if not retomando:
        # Já concluiu: 409 com os dados coletados, como um GET.
        erro = {"erro": "atendimento já foi concluído — nada esperando resposta"}
        return Resposta(409, {**erro, **montar_resposta_atendimento(fluxo, fluxo_id, chat_id, None, valores_atuais)})

    # Passou o TTL desde a última atividade: pergunta antes, guardando a resposta.
    horas_inativo = (datetime.now(UTC) - atividade["atualizadoEm"]).total_seconds() / 3600 if atividade is not None else 0.0
    if horas_inativo > ttl_inatividade_horas():
        await store.marcar_aguardando_confirmacao_ttl(chat_id, resposta)
        ctx.log.info(
            "TTL de inatividade excedido — perguntando se quer continuar",
            fluxoId=fluxo_id,
            chatId=chat_id,
            evento="ttl_confirmacao_solicitada",
            horasInativo=_arredondar_js(horas_inativo),
        )
        pergunta = {"pergunta": TEXTO_CONFIRMACAO_TTL, "tipo": "sim_nao"}
        return Resposta(200, montar_resposta_atendimento(fluxo, fluxo_id, chat_id, pergunta, valores_atuais))

    ctx.log.info("resposta recebida", fluxoId=fluxo_id, chatId=chat_id, evento="resposta_recebida")
    return await processar(resposta)


ROTAS: tuple[Rota, ...] = (
    Rota(
        "POST",
        "/atendimentos",
        _post_atendimentos,
        corpo=esquemas.CORPO_CRIAR_ATENDIMENTO,
        respostas={
            200: esquemas.RESPOSTA_ATENDIMENTO,
            400: esquemas.ERRO_ATENDIMENTOS,
            404: esquemas.ERRO_ATENDIMENTOS,
            409: esquemas.ERRO_ATENDIMENTOS,
        },
        resumo="Cria um atendimento novo (1ª pergunta do fluxo)",
        tags=("atendimentos",),
    ),
    Rota(
        "GET",
        "/atendimentos/:chatId",
        _get_atendimento,
        respostas={200: esquemas.RESPOSTA_ATENDIMENTO, 404: esquemas.ERRO_ATENDIMENTOS},
        resumo="Consulta o estado atual (sem avançar o fluxo)",
        tags=("atendimentos",),
    ),
    Rota(
        "POST",
        "/atendimentos/respostas",
        _post_respostas,
        corpo=esquemas.CORPO_RESPOSTAS,
        respostas={
            200: esquemas.RESPOSTA_ATENDIMENTO,
            400: esquemas.ERRO_ATENDIMENTOS,
            404: esquemas.ERRO_ATENDIMENTOS,
            409: esquemas.ERRO_ATENDIMENTOS,
        },
        resumo="Envia uma resposta, avança o fluxo pra próxima pergunta (ou conclui)",
        tags=("atendimentos",),
    ),
)
