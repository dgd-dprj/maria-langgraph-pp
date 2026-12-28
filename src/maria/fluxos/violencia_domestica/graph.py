"""Fluxo de violência doméstica (develop: `fluxos/violenciaDomestica/graph.ts`).

Perguntas: é vítima, processo (até 3 tentativas), Boletim de Ocorrência (só sem número de processo, #724). Depois
identifica a pessoa (subgrafo `identificar_assistido`) e, vindo do orquestrador,
cadastra quem não foi encontrado (`cadastro_pessoa`). Com a pessoa, consulta
CEP, plantão e órgãos e cria o encaminhamento real no Verde.

Reproduzido de develop, com issues abertas para depois da migração:
- sucesso do Verde sem `dados.id` vira `falha_encaminhamento` (#238);
- falha de infra na consulta de órgãos vira "ligue 129", e na de plantão vira
  "sem plantão" (#239);
- a mensagem final mostra o município do órgão (#236);
- soma de tokens composta pelos subgrafos (#230).

Regra de `undefined` × `null` (spec 05, tabela 0.2): `encaminhamentoId` é
conflito, decidido como divergência aceita. `None` ali é o `undefined` de
develop.
"""

from __future__ import annotations

import asyncio
import datetime
import re
import time
from typing import Any
from zoneinfo import ZoneInfo

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from maria.fluxos._fabrica import FabricaGrafo, GrafoCompilado
from maria.fluxos.violencia_domestica.api import (
    MENSAGEM_CPF_NAO_ENCONTRADO,
    MENSAGEM_FALHA_CADASTRO,
    MENSAGEM_FALHA_ENCAMINHAMENTO,
    MENSAGEM_NAO_VITIMA,
    MENSAGEM_SEM_ORGAO_DIA_UTIL,
    MENSAGEM_SEM_ORGAO_DISPONIVEL,
)
from maria.fluxos.violencia_domestica.state import ViolenciaDomesticaState
from maria.ia.reescrever import preparar_pergunta
from maria.integracoes.verde import (
    DadosEncaminhamento,
    consultar_feriado_nacional_ou_estadual,
    consultar_orgaos_plantao_violencia_domestica,
    consultar_orgaos_violencia_domestica,
    consultar_plantao_vigente,
    criar_encaminhamento_violencia_domestica,
)
from maria.integracoes.verde import consultar_cep as consultar_cep_verde
from maria.integracoes.verde import consultar_processo as consultar_processo_verde
from maria.shared import _js
from maria.shared.andamento_processo import montar_texto_andamento
from maria.shared.contexto import contexto_atual
from maria.shared.logger import logger
from maria.shared.respostas import resposta_afirma_ter_processo, resposta_eh_sim
from maria.shared.types import DadosProcesso
from maria.subgrafos.cadastro_pessoa.graph import grafo as subgrafo_cadastro_pessoa
from maria.subgrafos.identificar_assistido.graph import grafo as subgrafo_identificar_assistido

TEXTO_EH_VITIMA = "Você é a vítima de violência doméstica?"
TEXTO_TEM_PROCESSO = "Existe algum processo relacionado ao seu caso?"
TEXTO_NUMERO_PROCESSO = "Qual o número do processo? Informe apenas os números."
TEXTO_TEM_RO = "Você já registrou o Boletim de Ocorrência (RO) na delegacia?"

Atualizacao = dict[str, Any]

# `\D` de JS sem a flag `u` é "não for 0-9 ASCII"; o `\D` do Python aceita
# dígitos de qualquer alfabeto.
_NAO_DIGITO_ASCII = re.compile(r"[^0-9]")


def numero_processo_formato_valido(valor: str) -> bool:
    # Número CNJ tem 20 dígitos. Só valida: o valor é gravado como veio.
    return len(_NAO_DIGITO_ASCII.sub("", valor)) == 20


def _ler(state: ViolenciaDomesticaState, canal: str) -> Any:
    """`state.<canal>` de develop: AUSENTE se o canal nunca foi escrito."""
    return state.get(canal, _js.AUSENTE)


def _orgao(state: ViolenciaDomesticaState) -> Any:
    # `state.orgaosViolenciaDomestica?.orgaos[0]`: o `?.` só protege o primeiro
    # acesso; `orgaos` ausente lança, como em develop.
    orgaos_vd = _ler(state, "orgaosViolenciaDomestica")
    if orgaos_vd is None or orgaos_vd is _js.AUSENTE:
        return _js.AUSENTE
    return _js.indice(_js.prop(orgaos_vd, "orgaos"), 0)


def _primeiro_endereco(orgao: Any, chave: str) -> Any:
    # `orgao?.enderecos?.[0]?.<chave>`
    enderecos = _js.opt(orgao, "enderecos")
    if enderecos is None or enderecos is _js.AUSENTE:
        return _js.AUSENTE
    return _js.opt(_js.indice(enderecos, 0), chave)


def texto_tentar_novamente_processo(state: ViolenciaDomesticaState) -> str:
    tentativa = _js.coalesce(state.get("tentativasProcesso"), 1)
    return f"Não encontrei esse número de processo (tentativa {_js.texto_template(tentativa)} de 3). Quer tentar de novo?"


async def preparar_pergunta_eh_vitima(state: ViolenciaDomesticaState) -> Atualizacao:
    if state.get("vitimaPeloRelato") is True:
        # #438: o relato já disse ("ele me bate"). Só o Sim vem do relato: o Não encerra o atendimento.
        # Um `ehVitima` mandado pela Tykhe em dadosConhecidos não pula a pergunta, como em develop.
        return {}
    return dict(await preparar_pergunta("ehVitima", TEXTO_EH_VITIMA))


async def pedir_eh_vitima(state: ViolenciaDomesticaState) -> Atualizacao:
    if state.get("vitimaPeloRelato") is True:
        return {}
    resposta: str = interrupt(
        {"pergunta": _js.coalesce(state.get("perguntaAtualTexto"), TEXTO_EH_VITIMA), "tipo": "sim_nao", "opcoes": ["Sim", "Não"]}
    )
    return {"ehVitima": resposta_eh_sim(resposta)}


def depois_de_eh_vitima(state: ViolenciaDomesticaState) -> str:
    return "temProcesso" if _js.verdadeiro(_ler(state, "ehVitima")) else "naoEhVitima"


async def nao_eh_vitima(state: ViolenciaDomesticaState) -> Atualizacao:
    return {"statusFinal": "handoff_humano", "motivoHandoff": "nao_e_vitima", "mensagemFinal": MENSAGEM_NAO_VITIMA}


async def preparar_pergunta_tem_processo(state: ViolenciaDomesticaState) -> Atualizacao:
    return dict(await preparar_pergunta("temProcesso", TEXTO_TEM_PROCESSO))


async def pedir_tem_processo(state: ViolenciaDomesticaState) -> Atualizacao:
    resposta: str = interrupt(
        {"pergunta": _js.coalesce(state.get("perguntaAtualTexto"), TEXTO_TEM_PROCESSO), "tipo": "sim_nao", "opcoes": ["Sim", "Não"]}
    )
    # Quem já sabe o número costuma digitá-lo direto em vez de "sim".
    if numero_processo_formato_valido(resposta):
        return {"temProcesso": True, "numeroProcesso": resposta, "digitouProcessoDireto": True}
    # Vale só para esta pergunta: "sim, tenho", "tenho", "claro"... contam como sim (#753).
    return {"temProcesso": resposta_afirma_ter_processo(resposta), "digitouProcessoDireto": False}


def depois_de_tem_processo(state: ViolenciaDomesticaState) -> str:
    if _js.verdadeiro(_ler(state, "digitouProcessoDireto")):
        return "consultarProcesso"
    return "pedirNumeroProcesso" if _js.verdadeiro(_ler(state, "temProcesso")) else "pedirTemRO"


async def preparar_pergunta_numero_processo(state: ViolenciaDomesticaState) -> Atualizacao:
    return dict(await preparar_pergunta("numeroProcesso", TEXTO_NUMERO_PROCESSO))


async def pedir_numero_processo(state: ViolenciaDomesticaState) -> Atualizacao:
    resposta: str = interrupt({"pergunta": _js.coalesce(state.get("perguntaAtualTexto"), TEXTO_NUMERO_PROCESSO), "tipo": "texto"})
    return {"numeroProcesso": resposta}


# #635: a consulta de processo no Verde leva de 7 a 9 s (produção SP, 2026-12-02 a 12-04) e, quando o Verde está lento,
# passa de 30 s; a Tykhe desiste de uma resposta em cerca de 11 s e encaminha a pessoa ao humano. A consulta roda como
# tarefa: se terminar em `PRAZO_INICIAL_PROCESSO_S`, o fluxo segue como antes (com as 3 tentativas); se não, a Maria já
# segue para o CPF (sem perguntar o RO, #724) e o resultado só é esperado no
# `concluir`. O processo é opcional neste fluxo. A tarefa fica em memória,
# por conversa; se ela se perdeu (reinício), o `concluir` consulta na hora.
PRAZO_INICIAL_PROCESSO_S = 6.0
PRAZO_ESPERA_PROCESSO_S = 20.0
RETENCAO_CONSULTA_PROCESSO_S = 600.0
_consultas_processo: dict[str, tuple[asyncio.Task[DadosProcesso], float]] = {}


async def _consultar_processo_sem_lancar(numero: str) -> DadosProcesso:
    """Qualquer erro vira "não encontrado": o processo é opcional e o fluxo segue para o RO."""
    try:
        return await consultar_processo_verde(numero)
    except Exception as erro:
        logger.error("[violencia-domestica] consulta do processo falhou", **contexto_atual(), err=erro, evento="processo_consulta_erro")
        return {"encontrado": False}


def _esquecer_consultas_antigas() -> None:
    limite = time.monotonic() - RETENCAO_CONSULTA_PROCESSO_S
    for chave in [c for c, (tarefa, criada) in _consultas_processo.items() if criada < limite and tarefa.done()]:
        del _consultas_processo[chave]


async def consultar_processo(state: ViolenciaDomesticaState) -> Atualizacao:
    numero: str = _js.coalesce(state.get("numeroProcesso"), "")
    tentativas: int = _js.coalesce(state.get("tentativasProcesso"), 0) + 1
    chat_id = contexto_atual().get("chatId")
    if not isinstance(chat_id, str):
        # Sem conversa identificada (não acontece pela API): consulta na hora, como antes.
        return {
            "dadosProcesso": await consultar_processo_verde(numero),
            "tentativasProcesso": tentativas,
            "consultaProcessoPendente": False,
        }
    _esquecer_consultas_antigas()
    tarefa = asyncio.create_task(_consultar_processo_sem_lancar(numero))
    _consultas_processo[chat_id] = (tarefa, time.monotonic())
    feitas, _ = await asyncio.wait({tarefa}, timeout=PRAZO_INICIAL_PROCESSO_S)
    if tarefa in feitas:
        _consultas_processo.pop(chat_id, None)
        return {"dadosProcesso": tarefa.result(), "tentativasProcesso": tentativas, "consultaProcessoPendente": False}
    logger.warn(
        "[violencia-domestica] consulta do processo segue em segundo plano", **contexto_atual(), evento="processo_consulta_segundo_plano"
    )
    return {"tentativasProcesso": tentativas, "consultaProcessoPendente": True}


async def _resultado_da_consulta_pendente(state: ViolenciaDomesticaState) -> DadosProcesso:
    chat_id = contexto_atual().get("chatId")
    achada = _consultas_processo.pop(chat_id, None) if isinstance(chat_id, str) else None
    if achada is None:
        tarefa = asyncio.ensure_future(_consultar_processo_sem_lancar(_js.coalesce(state.get("numeroProcesso"), "")))
    else:
        tarefa = achada[0]
    try:
        return await asyncio.wait_for(asyncio.shield(tarefa), timeout=PRAZO_ESPERA_PROCESSO_S)
    except TimeoutError:
        tarefa.cancel()
        logger.warn(
            "[violencia-domestica] consulta do processo não terminou no prazo", **contexto_atual(), evento="processo_consulta_demorou"
        )
        return {"encontrado": False}


def depois_de_consultar_processo(state: ViolenciaDomesticaState) -> str:
    # #706 e #724 (pedido do Felipe, CRC DPRJ): com número de processo informado a Maria não pergunta o RO. Vale para
    # processo localizado, consulta ainda em andamento (#635) e processo não localizado depois de 3 tentativas.
    if _js.verdadeiro(state.get("consultaProcessoPendente")):
        return "processoInformado"
    if _js.verdadeiro(_js.opt(_ler(state, "dadosProcesso"), "encontrado")):
        return "processoInformado"
    return "processoInformado" if _js.coalesce(state.get("tentativasProcesso"), 0) >= 3 else "tentarNovamente"


async def preparar_pergunta_tentar_novamente_processo(state: ViolenciaDomesticaState) -> Atualizacao:
    return dict(await preparar_pergunta("tentarNovamenteProcesso", texto_tentar_novamente_processo(state)))


async def pergunta_tentar_novamente_processo(state: ViolenciaDomesticaState) -> Atualizacao:
    resposta: str = interrupt(
        {
            "pergunta": _js.coalesce(state.get("perguntaAtualTexto"), texto_tentar_novamente_processo(state)),
            "tipo": "sim_nao",
            "opcoes": ["Sim", "Não"],
        }
    )
    if numero_processo_formato_valido(resposta):
        return {"querTentarNovamenteProcesso": True, "numeroProcesso": resposta, "digitouProcessoDireto": True}
    return {"querTentarNovamenteProcesso": resposta_eh_sim(resposta), "digitouProcessoDireto": False}


def depois_de_pergunta_tentar_processo(state: ViolenciaDomesticaState) -> str:
    # #724: desistir de tentar de novo não apaga o número informado; segue sem perguntar o RO.
    if not _js.verdadeiro(_ler(state, "querTentarNovamenteProcesso")):
        return "processoInformado"
    return "consultarProcesso" if _js.verdadeiro(_ler(state, "digitouProcessoDireto")) else "pedirNumeroProcesso"


async def processo_informado(state: ViolenciaDomesticaState) -> Atualizacao:
    """#706/#724: número de processo informado vale como RO (órgão competente e encaminhamento urgente), sem perguntar."""
    return {"temRegistroOcorrencia": True, "registroPorProcesso": True}


# #738: o andamento sai numa pergunta própria (sim/não), logo depois do número, porque a Tykhe só mostra a `resposta` de
# pergunta e não a `mensagemFinal` da violência doméstica concluída. Se a consulta ainda segue em segundo plano (#635),
# espera até este prazo (a Tykhe aceita 70 s; o corte do CloudFront é 30 s e a consulta já esperou 6 s).
PRAZO_ANDAMENTO_PROCESSO_S = 14.0
TEXTO_DUVIDA_ANDAMENTO = "Você tem alguma dúvida sobre o andamento do processo?"
MENSAGEM_DUVIDA_ANDAMENTO = "Vou encaminhar seu atendimento para um atendente humano esclarecer sua dúvida."


async def preparar_andamento_processo(state: ViolenciaDomesticaState) -> Atualizacao:
    """#738: o texto do andamento, esperando um pouco a consulta que ficou em segundo plano. Se ela não terminar no
    prazo, fica pendente para o `concluir` (#635) e o fluxo segue sem a pergunta."""
    dados = state.get("dadosProcesso")
    if not _js.verdadeiro(state.get("consultaProcessoPendente")):
        return {"andamentoProcesso": montar_texto_andamento(dados, state.get("numeroProcesso"))}
    chat_id = contexto_atual().get("chatId")
    achada = _consultas_processo.get(chat_id) if isinstance(chat_id, str) else None
    if not isinstance(chat_id, str) or achada is None:
        return {"andamentoProcesso": ""}
    tarefa = achada[0]
    feitas, _ = await asyncio.wait({tarefa}, timeout=PRAZO_ANDAMENTO_PROCESSO_S)
    if tarefa not in feitas:
        logger.warn(
            "[violencia-domestica] consulta do processo não terminou a tempo do andamento",
            **contexto_atual(),
            evento="processo_consulta_demorou",
        )
        return {"andamentoProcesso": ""}
    _consultas_processo.pop(chat_id, None)
    dados = tarefa.result()
    return {
        "dadosProcesso": dados,
        "consultaProcessoPendente": False,
        "andamentoProcesso": montar_texto_andamento(dados, state.get("numeroProcesso")),
    }


def depois_de_preparar_andamento(state: ViolenciaDomesticaState) -> str:
    return "perguntarDuvida" if state.get("andamentoProcesso") else "seguir"


async def pedir_duvida_andamento(state: ViolenciaDomesticaState) -> Atualizacao:
    resposta: str = interrupt(
        {"pergunta": f"{state.get('andamentoProcesso')}\n\n{TEXTO_DUVIDA_ANDAMENTO}", "tipo": "sim_nao", "opcoes": ["Sim", "Não"]}
    )
    return {"temDuvidaAndamento": resposta_eh_sim(resposta)}


def depois_de_duvida_andamento(state: ViolenciaDomesticaState) -> str:
    return "duvida" if _js.verdadeiro(state.get("temDuvidaAndamento")) else "seguir"


async def duvida_andamento(state: ViolenciaDomesticaState) -> Atualizacao:
    return {"statusFinal": "handoff_humano", "motivoHandoff": "duvida_andamento_processo", "mensagemFinal": MENSAGEM_DUVIDA_ANDAMENTO}


async def preparar_pergunta_tem_ro(state: ViolenciaDomesticaState) -> Atualizacao:
    return dict(await preparar_pergunta("temRegistroOcorrencia", TEXTO_TEM_RO))


async def pedir_tem_ro(state: ViolenciaDomesticaState) -> Atualizacao:
    resposta: str = interrupt(
        {"pergunta": _js.coalesce(state.get("perguntaAtualTexto"), TEXTO_TEM_RO), "tipo": "sim_nao", "opcoes": ["Sim", "Não"]}
    )
    return {"temRegistroOcorrencia": resposta_eh_sim(resposta)}


def depois_de_identificar_assistido(state: ViolenciaDomesticaState) -> str:
    if state.get("confirmaAssistido") is False:
        return "naoConfirmado"
    if _js.verdadeiro(_js.opt(_ler(state, "dadosPessoa"), "falhaInfra")):
        return "falhaInfraVerde"
    if _js.verdadeiro(_js.opt(_ler(state, "dadosPessoa"), "encontrado")):
        return "encontrado"
    # Fora do orquestrador não há cadastro: CPF esgotado vira handoff.
    return "cadastrar" if _js.verdadeiro(_ler(state, "viaOrquestrador")) else "cpfEsgotado"


async def cpf_esgotado(state: ViolenciaDomesticaState) -> Atualizacao:
    return {"statusFinal": "handoff_humano", "motivoHandoff": "cpf_nao_encontrado", "mensagemFinal": MENSAGEM_CPF_NAO_ENCONTRADO}


async def falha_infra_verde(state: ViolenciaDomesticaState) -> Atualizacao:
    # Sem mensagemFinal: a rota usa a mensagemHandoff do FluxoConfig.
    return {"statusFinal": "handoff_humano", "motivoHandoff": "falha_infra_verde"}


def depois_de_cadastrar_pessoa(state: ViolenciaDomesticaState) -> str:
    # `cadastroErro !== undefined`: develop nunca grava undefined no canal,
    # então o undefined é a chave ausente (regra de estado, tabela 0.2).
    if "cadastroErro" in state:
        return "falhou"
    if state.get("confirmaAssistido") is False:
        return "naoConfirmado"
    return "continuar"


async def falha_cadastro(state: ViolenciaDomesticaState) -> Atualizacao:
    erro = _ler(state, "cadastroErro")
    mensagem = f"{MENSAGEM_FALHA_CADASTRO} ({_js.texto_template(erro)})" if _js.verdadeiro(erro) else MENSAGEM_FALHA_CADASTRO
    return {"statusFinal": "handoff_humano", "motivoHandoff": "falha_cadastro", "mensagemFinal": mensagem}


async def assistido_nao_confirmado(state: ViolenciaDomesticaState) -> Atualizacao:
    return {"statusFinal": "handoff_humano", "motivoHandoff": "assistido_nao_confirmado"}


async def consultar_cep(state: ViolenciaDomesticaState) -> Atualizacao:
    dados_pessoa = _ler(state, "dadosPessoa")
    cep = _js.opt(_js.opt(dados_pessoa, "enderecoDetalhado"), "cep")
    if not _js.verdadeiro(cep):
        return {}
    dados_cep = await consultar_cep_verde(cep)
    if not _js.verdadeiro(dados_cep.get("encontrado", _js.AUSENTE)) or not _js.verdadeiro(dados_pessoa):
        return {}
    # `{...enderecoDetalhado, idUf: dadosCep.idUf, ...}`: um id ausente na
    # resposta do CEP sobrescreve com undefined, e o JSON e o checkpoint apagam
    # a chave. Aqui a chave é REMOVIDA, não só deixada de escrever (tabela 0.2).
    # Com valor, a chave que já existia fica na mesma posição, como no spread
    # (a ordem chega aos metadados, comparados byte a byte).
    endereco: dict[str, Any] = dict(dados_pessoa["enderecoDetalhado"])
    for chave in ("idUf", "idBairro", "idMunicipio"):
        valor = dados_cep.get(chave, _js.AUSENTE)
        if valor is _js.AUSENTE:
            endereco.pop(chave, None)
        else:
            endereco[chave] = valor
    return {"dadosPessoa": {**dados_pessoa, "enderecoDetalhado": endereco}}


async def consultar_plantao(state: ViolenciaDomesticaState) -> Atualizacao:
    # Lista vazia = fora de horário de plantão.
    plantoes = await consultar_plantao_vigente()
    return {"plantaoIds": [p["id"] for p in plantoes]}


async def consultar_orgaos(state: ViolenciaDomesticaState) -> Atualizacao:
    id_pessoa: int = _js.coalesce(_js.opt(_ler(state, "dadosPessoa"), "idPessoa"), 0)
    plantao_ids: list[int | None] = _js.coalesce(state.get("plantaoIds"), [])
    if len(plantao_ids) > 0:
        resultado = await consultar_orgaos_plantao_violencia_domestica(plantao_ids, id_pessoa)
    else:
        resultado = await consultar_orgaos_violencia_domestica(_js.coalesce(state.get("temRegistroOcorrencia"), False), id_pessoa)
    return {"orgaosViolenciaDomestica": resultado}


def depois_de_consultar_orgaos(state: ViolenciaDomesticaState) -> str:
    # `orgaos?.contactarCrc || !orgaos?.orgaos.length`
    orgaos_vd = _ler(state, "orgaosViolenciaDomestica")
    if _js.verdadeiro(_js.opt(orgaos_vd, "contactarCrc")):
        return "semOrgao"
    if orgaos_vd is None or orgaos_vd is _js.AUSENTE:
        return "semOrgao"
    lista = _js.prop(orgaos_vd, "orgaos")
    tamanho = _js.prop(lista, "length") if not isinstance(lista, list) else len(lista)
    return "prosseguir" if _js.verdadeiro(tamanho) else "semOrgao"


FUSO_BRASIL = ZoneInfo("America/Sao_Paulo")


async def e_dia_util(data: datetime.date) -> bool | None:
    """#565: dia útil = não é sábado, domingo nem feriado nacional ou estadual. `None` se o Verde não respondeu."""
    if data.weekday() >= 5:
        return False
    feriado = await consultar_feriado_nacional_ou_estadual(data)
    return None if feriado is None else not feriado


async def hoje_e_dia_util() -> bool | None:
    return await e_dia_util(datetime.datetime.now(FUSO_BRASIL).date())


async def sem_orgao_disponivel(state: ViolenciaDomesticaState) -> Atualizacao:
    orgaos_vd = _ler(state, "orgaosViolenciaDomestica")
    mensagem = _js.coalesce(_js.opt(orgaos_vd, "mensagemCrc"), MENSAGEM_SEM_ORGAO_DISPONIVEL)
    plantao_ids = _js.coalesce(state.get("plantaoIds"), [])
    if len(plantao_ids) > 0 and not _js.verdadeiro(_js.opt(orgaos_vd, "contactarCrc")):
        # Plantão vigente que não atende a vítima: em dia útil, o humano; senão (ou sem saber), o 129, que sempre funciona.
        util = await hoje_e_dia_util()
        logger.info(
            "[violencia-domestica] plantão vigente sem órgão para a vítima",
            **contexto_atual(),
            evento="plantao_sem_orgao",
            diaUtil=util,
        )
        if util is True:
            mensagem = MENSAGEM_SEM_ORGAO_DIA_UTIL
    return {"statusFinal": "handoff_humano", "motivoHandoff": "sem_orgao_disponivel", "mensagemFinal": mensagem}


async def criar_encaminhamento(state: ViolenciaDomesticaState) -> Atualizacao:
    orgao = _orgao(state)
    dados: DadosEncaminhamento = {
        "idPessoa": _js.coalesce(_js.opt(_ler(state, "dadosPessoa"), "idPessoa"), 0),
        "idOrgao": _js.coalesce(_js.opt(orgao, "id"), 0),
        "urgente": _js.verdadeiro(_ler(state, "temRegistroOcorrencia")),
    }
    # Argumento aninhado que vira JSON: ausente é omitido, null do Verde vai
    # como null (tabela 0.2).
    id_local = _primeiro_endereco(orgao, "idLocalAtendimento")
    if id_local is not _js.AUSENTE:
        dados["idLocalAtendimento"] = id_local
    resultado = await criar_encaminhamento_violencia_domestica(dados)
    if resultado["sucesso"]:
        # Sucesso sem `dados.id` grava undefined em develop: aqui, None (#238).
        return {"encaminhamentoId": resultado.get("id")}
    return {"encaminhamentoErro": _js.coalesce(resultado.get("erro"), "erro desconhecido")}


def depois_de_criar_encaminhamento(state: ViolenciaDomesticaState) -> str:
    # `encaminhamentoId !== undefined`. Conflito da tabela 0.2: None é o
    # undefined, e um `id: null` do Verde também vai para falha (divergência
    # aceita, MIGRACAO.md).
    return "concluir" if state.get("encaminhamentoId") is not None else "falhou"


async def falha_encaminhamento(state: ViolenciaDomesticaState) -> Atualizacao:
    return {"statusFinal": "handoff_humano", "motivoHandoff": "falha_encaminhamento", "mensagemFinal": MENSAGEM_FALHA_ENCAMINHAMENTO}


def montar_mensagem_encaminhamento(orgao: Any, urgente: bool, encaminhamento_id: Any, por_processo: bool = False) -> str:
    """#393, item 3 (decisão da Nicole, 2026-11-17): o nome do órgão continua, para a pessoa saber aonde ir, e o
    município sai. O órgão é escolhido pelo endereço do cadastro, e quem informa o CPF de outra pessoa via a região
    dela. Antes: "... para <órgão> (<município>)." (#236)."""
    protocolo = f" Protocolo: {_js.texto_template(encaminhamento_id)}." if encaminhamento_id is not None else ""
    nome = _js.texto_template(_js.prop(orgao, "nome"))
    if urgente and por_processo:
        return (
            f"Como você já tem um processo, vou encaminhar seu atendimento com urgência para {nome}"
            f" — sem necessidade de agendamento.{protocolo}"
        )
    if urgente:
        return (
            f"Como você já tem Boletim de Ocorrência, vou encaminhar seu atendimento com urgência para {nome}"
            f" — sem necessidade de agendamento.{protocolo}"
        )
    return f"Vou encaminhar seu caso para {nome}.{protocolo}"


async def concluir(state: ViolenciaDomesticaState) -> Atualizacao:
    processo: Atualizacao = {}
    if _js.verdadeiro(state.get("consultaProcessoPendente")):
        processo = {"dadosProcesso": await _resultado_da_consulta_pendente(state), "consultaProcessoPendente": False}
    orgao = _orgao(state)
    urgente = _js.verdadeiro(_ler(state, "temRegistroOcorrencia"))
    mensagem = (
        montar_mensagem_encaminhamento(orgao, urgente, state.get("encaminhamentoId"), _js.verdadeiro(state.get("registroPorProcesso")))
        if _js.verdadeiro(orgao)
        else MENSAGEM_SEM_ORGAO_DISPONIVEL
    )
    return {
        **processo,
        "statusFinal": "concluido",
        "tipoEncaminhamento": "urgente" if urgente else "padrao",
        "mensagemFinal": mensagem,
    }


_construtor = StateGraph(ViolenciaDomesticaState)
_construtor.add_node("prepararPerguntaEhVitima", preparar_pergunta_eh_vitima)
_construtor.add_node("pedirEhVitima", pedir_eh_vitima)
_construtor.add_node("naoEhVitima", nao_eh_vitima)
_construtor.add_node("prepararPerguntaTemProcesso", preparar_pergunta_tem_processo)
_construtor.add_node("pedirTemProcesso", pedir_tem_processo)
_construtor.add_node("prepararPerguntaNumeroProcesso", preparar_pergunta_numero_processo)
_construtor.add_node("pedirNumeroProcesso", pedir_numero_processo)
_construtor.add_node("consultarProcesso", consultar_processo)
_construtor.add_node("prepararPerguntaTentarNovamenteProcesso", preparar_pergunta_tentar_novamente_processo)
_construtor.add_node("perguntaTentarNovamenteProcesso", pergunta_tentar_novamente_processo)
_construtor.add_node("prepararPerguntaTemRO", preparar_pergunta_tem_ro)
_construtor.add_node("pedirTemRO", pedir_tem_ro)
_construtor.add_node("processoInformado", processo_informado)
_construtor.add_node("prepararAndamentoProcesso", preparar_andamento_processo)
_construtor.add_node("pedirDuvidaAndamento", pedir_duvida_andamento)
_construtor.add_node("duvidaAndamento", duvida_andamento)
_construtor.add_node("identificarAssistido", subgrafo_identificar_assistido)
_construtor.add_node("cadastroPessoa", subgrafo_cadastro_pessoa)
_construtor.add_node("falhaCadastro", falha_cadastro)
_construtor.add_node("assistidoNaoConfirmado", assistido_nao_confirmado)
_construtor.add_node("cpfEsgotado", cpf_esgotado)
_construtor.add_node("falhaInfraVerde", falha_infra_verde)
_construtor.add_node("consultarCep", consultar_cep)
_construtor.add_node("consultarPlantao", consultar_plantao)
_construtor.add_node("consultarOrgaos", consultar_orgaos)
_construtor.add_node("semOrgaoDisponivel", sem_orgao_disponivel)
_construtor.add_node("criarEncaminhamento", criar_encaminhamento)
_construtor.add_node("falhaEncaminhamento", falha_encaminhamento)
_construtor.add_node("concluir", concluir)
_construtor.add_edge(START, "prepararPerguntaEhVitima")
_construtor.add_edge("prepararPerguntaEhVitima", "pedirEhVitima")
_construtor.add_conditional_edges(
    "pedirEhVitima", depois_de_eh_vitima, {"temProcesso": "prepararPerguntaTemProcesso", "naoEhVitima": "naoEhVitima"}
)
_construtor.add_edge("naoEhVitima", END)
_construtor.add_edge("prepararPerguntaTemProcesso", "pedirTemProcesso")
_construtor.add_conditional_edges(
    "pedirTemProcesso",
    depois_de_tem_processo,
    {
        "pedirNumeroProcesso": "prepararPerguntaNumeroProcesso",
        "pedirTemRO": "prepararPerguntaTemRO",
        "consultarProcesso": "consultarProcesso",
    },
)
_construtor.add_edge("prepararPerguntaNumeroProcesso", "pedirNumeroProcesso")
_construtor.add_edge("pedirNumeroProcesso", "consultarProcesso")
_construtor.add_conditional_edges(
    "consultarProcesso",
    depois_de_consultar_processo,
    {"processoInformado": "processoInformado", "tentarNovamente": "prepararPerguntaTentarNovamenteProcesso"},
)
_construtor.add_edge("processoInformado", "prepararAndamentoProcesso")
_construtor.add_conditional_edges(
    "prepararAndamentoProcesso",
    depois_de_preparar_andamento,
    {"perguntarDuvida": "pedirDuvidaAndamento", "seguir": "identificarAssistido"},
)
_construtor.add_conditional_edges(
    "pedirDuvidaAndamento", depois_de_duvida_andamento, {"duvida": "duvidaAndamento", "seguir": "identificarAssistido"}
)
_construtor.add_edge("duvidaAndamento", END)
_construtor.add_edge("prepararPerguntaTentarNovamenteProcesso", "perguntaTentarNovamenteProcesso")
_construtor.add_conditional_edges(
    "perguntaTentarNovamenteProcesso",
    depois_de_pergunta_tentar_processo,
    {
        "pedirNumeroProcesso": "prepararPerguntaNumeroProcesso",
        "processoInformado": "processoInformado",
        "consultarProcesso": "consultarProcesso",
    },
)
_construtor.add_edge("prepararPerguntaTemRO", "pedirTemRO")
_construtor.add_edge("pedirTemRO", "identificarAssistido")
_construtor.add_conditional_edges(
    "identificarAssistido",
    depois_de_identificar_assistido,
    {
        "encontrado": "consultarCep",
        "cadastrar": "cadastroPessoa",
        "naoConfirmado": "assistidoNaoConfirmado",
        "cpfEsgotado": "cpfEsgotado",
        "falhaInfraVerde": "falhaInfraVerde",
    },
)
_construtor.add_conditional_edges(
    "cadastroPessoa",
    depois_de_cadastrar_pessoa,
    {"continuar": "consultarCep", "falhou": "falhaCadastro", "naoConfirmado": "assistidoNaoConfirmado"},
)
_construtor.add_edge("falhaCadastro", END)
_construtor.add_edge("assistidoNaoConfirmado", END)
_construtor.add_edge("cpfEsgotado", END)
_construtor.add_edge("falhaInfraVerde", END)
_construtor.add_edge("consultarCep", "consultarPlantao")
_construtor.add_edge("consultarPlantao", "consultarOrgaos")
_construtor.add_conditional_edges(
    "consultarOrgaos", depois_de_consultar_orgaos, {"semOrgao": "semOrgaoDisponivel", "prosseguir": "criarEncaminhamento"}
)
_construtor.add_edge("semOrgaoDisponivel", END)
_construtor.add_conditional_edges(
    "criarEncaminhamento", depois_de_criar_encaminhamento, {"concluir": "concluir", "falhou": "falhaEncaminhamento"}
)
_construtor.add_edge("falhaEncaminhamento", END)
_construtor.add_edge("concluir", END)

_fabrica = FabricaGrafo(_construtor)
criar_grafo = _fabrica.criar


def obter_grafo() -> GrafoCompilado:
    return _fabrica.obter()
