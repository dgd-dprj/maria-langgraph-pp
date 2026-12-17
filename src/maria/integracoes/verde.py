"""Cliente do Verde, o sistema da Defensoria (tradução de `integracoes/verde.ts`).

Sem VERDE_JWT_TOKEN (dev local e testes), toda função cai num mock com
sentinelas fixas e nunca chama o Verde.

Fidelidade a develop que não é óbvia (spec do módulo integracoes, #219):
- Cada leitura de resposta usa `_js.prop`/`_js.opt`, porque o código de develop
  distingue chave ausente de null, trata `{}` como verdadeiro e LANÇA TypeError
  em `null.campo` (o que vira 500 na rota).
- Prazo total de 30 s por tentativa (TIMEOUT_VERDE_MS), também sobre a leitura
  do corpo. Nos três POST, o corpo é lido FORA do retry, como em develop: um
  timeout lendo o corpo nunca reenvia um encaminhamento ou um cadastro. Nos seis
  GET, a leitura fica dentro do retry (divergência aceita).
- Correção da #344 (janela das correções, depois da régua): a chamada inteira,
  com as novas tentativas, cabe em PRAZO_TOTAL_VERDE_S (25 s), abaixo do corte de
  30 s do CloudFront; o prazo estourado não é tentado de novo e sai no log como
  `tipoErro: "timeout"`. As novas tentativas ficam para as falhas rápidas.
- URLs montadas à mão, com `true`/`false` e escape igual ao encodeURIComponent.
"""

from __future__ import annotations

import asyncio
import datetime
import json
import os
import re
import time
from collections.abc import Awaitable, Callable, Mapping
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, NotRequired, TypedDict, cast
from urllib.parse import quote

import httpx

from maria.integracoes.cliente_http import obter_cliente_http
from maria.shared import _js
from maria.shared._js import AUSENTE
from maria.shared.contexto import contexto_atual
from maria.shared.logger import logger
from maria.shared.types import (
    CasosPessoa,
    DadosApenado,
    DadosCep,
    DadosPessoa,
    DadosProcesso,
    OrgaoAtendimento,
    OrgaosPrimeiroAtendimento,
    OrgaosViolenciaDomestica,
    Plantao,
    ResultadoCadastroPessoa,
    ResultadoEncaminhamento,
)

# O VERDE_JWT_TOKEN é renovado pelo workflow verificar-token-verde.yml
# (docs/integracao-verde.md). A aplicação o lê no boot e, com VERDE_SEGREDO_ID
# definido, o relê do Secrets Manager ao receber 401 (recarregar_token_verde).
# Lidos na importação, como em develop (verde.ts:17-19): sem fail-fast.
VERDE_API_URL = os.environ.get("VERDE_API_URL", "https://homologacao.verde.rj.def.br/api/integra")
VERDE_JWT_TOKEN = os.environ.get("VERDE_JWT_TOKEN", "")
VERDE_CLIENT_ID = os.environ.get("VERDE_CLIENT_ID", "")
# Issue #196: um RG real voltou "não encontrado" porque o Verde de homologação
# levou 13,5 s e o timeout antigo era de 20 s.
TIMEOUT_VERDE_S = 30.0
# Segredo (nome ou ARN) que guarda o VERDE_JWT_TOKEN. Vazio: sem recarga (dev local, testes).
VERDE_SEGREDO_ID = os.environ.get("VERDE_SEGREDO_ID", "")
# Intervalo mínimo entre duas leituras do segredo: um Verde fora do ar não vira rajada no Secrets Manager.
INTERVALO_RECARGA_TOKEN_S = 30.0
_ultima_recarga_token = 0.0
TENTATIVAS_RETRY_VERDE = 3
# Issue #344: quem chama a Maria (CloudFront da produção) desiste aos 30 s. A chamada ao Verde inteira, somadas
# as tentativas, termina em até 25 s, e cada tentativa tem o prazo que sobrar (no máximo TIMEOUT_VERDE_S). Uma
# nova tentativa só começa se sobrarem pelo menos PRAZO_MINIMO_DA_TENTATIVA_S.
PRAZO_TOTAL_VERDE_S = 25.0
PRAZO_MINIMO_DA_TENTATIVA_S = 2.0
# O fim do prazo total da chamada em andamento (relógio do loop), lido por `_requisicao`.
_fim_do_prazo_total: ContextVar[float | None] = ContextVar("fim_do_prazo_total_verde", default=None)

MENSAGEM_MOCK = "[verde] VERDE_JWT_TOKEN ausente — modo mock (dev local)"
# #497: sentinelas do mock da pessoa pelo CPF que fecham a conta dos dígitos verificadores.
CPF_MOCK_NAO_ENCONTRADO = "00000000191"
CPF_MOCK_FALHA_INFRA = "66666666070"
MENSAGEM_CRC_MOCK = (
    "Para dar continuidade ao seu atendimento, favor entrar em contato com a Central de Relacionamento com o Cidadão ligando 129"
)


def _agora_ms() -> int:
    return time.time_ns() // 1_000_000


def _escapar(valor: str) -> str:
    """encodeURIComponent: só A-Z a-z 0-9 - _ . ! ~ * ' ( ) ficam sem codificar."""
    return quote(valor, safe="!*'()")


# --- Recarga do token sem reinício ----------------------------------------------


def _ler_token_do_segredo(segredo_id: str) -> str:
    import boto3  # type: ignore[import-untyped]  # só carrega quando há recarga configurada

    resposta = boto3.client("secretsmanager").get_secret_value(SecretId=segredo_id)
    return str(json.loads(resposta["SecretString"]).get("VERDE_JWT_TOKEN", ""))


async def recarregar_token_verde() -> bool:
    """Relê o VERDE_JWT_TOKEN do Secrets Manager e o troca em memória. Devolve True
    só se o token mudou. Nunca lança: qualquer falha mantém o token atual e a
    chamada segue o caminho normal (handoff humano). Nada do token vai para o log."""
    global VERDE_JWT_TOKEN, _ultima_recarga_token
    if not VERDE_SEGREDO_ID:
        return False
    agora = time.monotonic()
    if _ultima_recarga_token and agora - _ultima_recarga_token < INTERVALO_RECARGA_TOKEN_S:
        return False
    _ultima_recarga_token = agora
    try:
        novo = await asyncio.to_thread(_ler_token_do_segredo, VERDE_SEGREDO_ID)
    except Exception as erro:
        logger.error("[verde] recarga do token falhou", **contexto_atual(), err=erro, evento="verde_token_recarga", resultado="erro")
        return False
    if not novo or novo == VERDE_JWT_TOKEN:
        logger.warn("[verde] recarga do token: segredo sem token novo", **contexto_atual(), evento="verde_token_recarga", resultado="igual")
        return False
    VERDE_JWT_TOKEN = novo
    logger.info("[verde] token recarregado do segredo", **contexto_atual(), evento="verde_token_recarga", resultado="trocado")
    return True


# --- Retry de infra (issue #172) ---------------------------------------------


def _eh_auth_ou_infra(status: int) -> bool:
    return status in (401, 403) or status >= 500


def _log_http_nao_ok(chamada: str, status: int, duracao_ms: int, inicio_ms: int, **extra: Any) -> None:
    """Issue #112: 401/403/5xx (auth_ou_infra, nível error) separados de 404/422
    (nao_encontrado, nível warn)."""
    tipo_erro = "auth_ou_infra" if _eh_auth_ou_infra(status) else "nao_encontrado"
    registrar = logger.error if tipo_erro == "auth_ou_infra" else logger.warn
    registrar(
        f"[verde] {chamada}: HTTP não-ok",
        **contexto_atual(),
        status=status,
        tipoErro=tipo_erro,
        evento="verde_chamada",
        chamada=chamada,
        resultado="nao_ok",
        duracaoMs=duracao_ms,
        inicioMs=inicio_ms,
        classeResultado=_classe_http(status),
        **extra,
    )


@dataclass
class ResultadoChamadaVerde:
    """`{ok: true, res}` ou `{ok: false, res?, falhaInfra}` de develop."""

    ok: bool
    res: httpx.Response | None = None
    falha_infra: bool = False
    # #708: dados da última tentativa, só para o log (não mudam o que o fluxo recebe).
    tentativa: int = 1
    classe: str = "conexao"


def _classe_http(status: int) -> str:
    return "sucesso" if status < 400 else ("http_4xx" if status < 500 else "http_5xx")


def _eh_prazo_estourado(erro: Exception) -> bool:
    """O prazo da tentativa (asyncio) ou o de abrir a conexão (httpx) estourou."""
    return isinstance(erro, (TimeoutError, httpx.TimeoutException))


async def chamar_verde_com_retry(chamada: str, montar_requisicao: Callable[[], Awaitable[httpx.Response]]) -> ResultadoChamadaVerde:
    """401/403/5xx e falhas rápidas de rede são retentadas até 3 vezes, sem
    espera, enquanto houver prazo total (#344); 404/422 saem na primeira
    tentativa. O prazo estourado não é retentado: esperar de novo só levaria a
    resposta para depois do corte de quem chama. `res` vem na falha de negócio e
    na última falha de infra por status, nunca numa exceção."""
    loop = asyncio.get_running_loop()
    fim = loop.time() + PRAZO_TOTAL_VERDE_S
    marca = _fim_do_prazo_total.set(fim)
    try:
        for tentativa in range(1, TENTATIVAS_RETRY_VERDE + 1):
            inicio = _agora_ms()
            try:
                res = await montar_requisicao()
                duracao_ms = _agora_ms() - inicio
                if res.is_success:
                    return ResultadoChamadaVerde(ok=True, res=res, tentativa=tentativa, classe="sucesso")
                if not _eh_auth_ou_infra(res.status_code):
                    _log_http_nao_ok(chamada, res.status_code, duracao_ms, inicio, tentativa=tentativa)
                    return ResultadoChamadaVerde(
                        ok=False, res=res, falha_infra=False, tentativa=tentativa, classe=_classe_http(res.status_code)
                    )
                ultima = tentativa == TENTATIVAS_RETRY_VERDE or fim - loop.time() < PRAZO_MINIMO_DA_TENTATIVA_S
                _log_http_nao_ok(
                    chamada,
                    res.status_code,
                    duracao_ms,
                    inicio,
                    tentativa=tentativa,
                    tentativasRestantes=0 if ultima else TENTATIVAS_RETRY_VERDE - tentativa,
                )
                if ultima:
                    return ResultadoChamadaVerde(
                        ok=False, res=res, falha_infra=True, tentativa=tentativa, classe=_classe_http(res.status_code)
                    )
                await res.aclose()
                if res.status_code == 401:
                    await recarregar_token_verde()
            except Exception as erro:
                duracao_ms = _agora_ms() - inicio
                estourou = _eh_prazo_estourado(erro)
                classe = "timeout" if estourou else "conexao"
                logger.error(
                    f"[verde] {chamada}: falha na chamada (tentativa {tentativa})",
                    **contexto_atual(),
                    err=erro,
                    evento="verde_chamada",
                    chamada=chamada,
                    resultado="erro",
                    duracaoMs=duracao_ms,
                    inicioMs=inicio,
                    classeResultado=classe,
                    tentativa=tentativa,
                    tipoErro="timeout" if estourou else "auth_ou_infra",
                )
                if estourou or tentativa == TENTATIVAS_RETRY_VERDE or fim - loop.time() < PRAZO_MINIMO_DA_TENTATIVA_S:
                    return ResultadoChamadaVerde(ok=False, falha_infra=True, tentativa=tentativa, classe=classe)
        return ResultadoChamadaVerde(ok=False, falha_infra=True)  # inalcançável, como em develop
    finally:
        _fim_do_prazo_total.reset(marca)


# --- Requisição com o prazo do AbortSignal -------------------------------------

_PRAZO = "maria_prazo"


def _cabecalhos(*, com_accept: bool, com_corpo: bool) -> dict[str, str]:
    cabecalhos: dict[str, str] = {}
    if com_corpo:
        cabecalhos["content-type"] = "application/json"
    if com_accept:
        cabecalhos["accept"] = "application/json"
    cabecalhos["authorization"] = f"Bearer {VERDE_JWT_TOKEN}"
    cabecalhos["x-client-id"] = VERDE_CLIENT_ID
    return cabecalhos


def _requisicao(
    metodo: str, url: str, *, com_accept: bool, corpo: object = AUSENTE, ler_corpo: bool
) -> Callable[[], Awaitable[httpx.Response]]:
    """Uma tentativa, com o próprio prazo de 30 s (o AbortSignal é criado por
    tentativa em develop), cortado pelo prazo total da chamada (#344). Com
    `ler_corpo` (os GET), o corpo de uma resposta 2xx é lido aqui, dentro do
    retry. Sem ele (os POST), a resposta volta em modo stream e o corpo é lido
    depois, fora do retry, sob o mesmo prazo."""

    async def montar() -> httpx.Response:
        prazo = asyncio.get_running_loop().time() + TIMEOUT_VERDE_S
        fim_total = _fim_do_prazo_total.get()
        if fim_total is not None:
            prazo = min(prazo, fim_total)
        cliente = obter_cliente_http()
        conteudo = None if corpo is AUSENTE else _js.json_stringify(corpo).encode("utf-8")
        requisicao = cliente.build_request(
            metodo, url, headers=_cabecalhos(com_accept=com_accept, com_corpo=conteudo is not None), content=conteudo
        )
        async with asyncio.timeout_at(prazo):
            res = await cliente.send(requisicao, stream=True)
            if ler_corpo and res.is_success:
                await res.aread()
        res.extensions[_PRAZO] = prazo
        return res

    return montar


async def _ler_json(res: httpx.Response) -> Any:
    """`await res.json()` de develop: lê sob o prazo da tentativa e lança se falhar."""
    async with asyncio.timeout_at(res.extensions[_PRAZO]):
        bruto = await res.aread()
    return _js.json_parse(bruto)


async def _ler_json_ou_vazio(res: httpx.Response) -> Any:
    """`res.json().catch(() => ({}))` de develop: qualquer falha (timeout, conexão
    cortada, JSON inválido) vira {}."""
    try:
        return await _ler_json(res)
    except Exception:
        return {}


async def _fechar(resultado: ResultadoChamadaVerde) -> None:
    if resultado.res is not None:
        await resultado.res.aclose()


def _sucesso(chamada: str, inicio: int, resultado: ResultadoChamadaVerde, **extra: Any) -> None:
    status = {} if resultado.res is None else {"status": resultado.res.status_code}
    logger.info(
        f"[verde] {chamada}: chamada concluída",
        **contexto_atual(),
        **extra,
        **status,
        evento="verde_chamada",
        chamada=chamada,
        resultado="sucesso",
        duracaoMs=_agora_ms() - inicio,
        inicioMs=inicio,
        classeResultado="sucesso",
        tentativa=resultado.tentativa,
    )


def _com_falha_infra(base: dict[str, Any], falha_infra: bool) -> dict[str, Any]:
    if falha_infra:
        base["falhaInfra"] = True
    return base


# --- Apenado (POST /apenado) ---------------------------------------------------


def _apenado_mock(rg: str) -> DadosApenado:
    # "000000000": não encontrado. "66666666666": falha de infra esgotada (#172).
    # Sentinelas da #57 com situação/tipo/regime fora do permitido; os valores não
    # têm "(mock)" porque concluir() compara por igualdade estrita.
    if rg == "000000000":
        return {"encontrado": False}
    if rg == "66666666666":
        return {"encontrado": False, "falhaInfra": True}
    variacoes = {
        "22222222222": ("LIBERTADO", "CONDENADO", "SEMIABERTO"),
        "33333333333": ("ATIVO", "PROVISÓRIO", "SEMIABERTO"),
        "44444444444": ("ATIVO", "CONDENADO", "ABERTO"),
        "55555555555": ("EM RESDOM", "CONDENADO", "FECHADO"),
    }
    situacao, tipo_preso, regime = variacoes.get(rg, ("ATIVO", "CONDENADO", "SEMIABERTO"))
    return {
        "encontrado": True,
        "idSeap": 999999,
        "idPessoa": 999999,
        "nome": "Pessoa de Teste (mock)",
        "situacao": situacao,
        "tipoPreso": tipo_preso,
        "regime": regime,
    }


async def consultar_apenado_por_rg(rg: str) -> DadosApenado:
    if not VERDE_JWT_TOKEN:
        logger.warn(MENSAGEM_MOCK, **contexto_atual())
        return _apenado_mock(rg)
    inicio = _agora_ms()
    resultado = await chamar_verde_com_retry(
        "apenado", _requisicao("POST", f"{VERDE_API_URL}/apenado", com_accept=False, corpo={"rg": rg}, ler_corpo=False)
    )
    if not resultado.ok or resultado.res is None:
        await _fechar(resultado)
        return cast(DadosApenado, _com_falha_infra({"encontrado": False}, resultado.falha_infra))
    corpo = await _ler_json(resultado.res)
    _sucesso("apenado", inicio, resultado)
    # RG não encontrado: o Verde devolve "dados": {} (objeto vazio, verdadeiro em
    # JS). O teste é pela CHAVE idPessoa, que só existe se achou.
    dados = _js.prop(corpo, "dados")
    if not _js.verdadeiro(dados) or _js.prop(dados, "idPessoa") is AUSENTE:
        return {"encontrado": False}
    saida: dict[str, Any] = {"encontrado": True}
    for chave in ("idSeap", "idPessoa", "nome", "situacao", "tipoPreso", "regime"):
        _js.definir(saida, chave, _js.prop(dados, chave))
    return cast(DadosApenado, saida)


# --- Casos da pessoa (GET /caso/consultar-casos-pessoa/{idPessoa}) ---------------


async def consultar_casos_pessoa(id_pessoa: int) -> CasosPessoa:
    """#558: os processos dos casos de uma pessoa, para conferir se o processo informado é dela.

    Falha de infra ou resposta fora do formato voltam como `consultado: False`, e o chamador decide (hoje, segue como antes).
    Nada do corpo vai para log: só o resultado e a contagem."""
    vazio: CasosPessoa = {"consultado": False, "numeros": [], "ids": []}
    if not VERDE_JWT_TOKEN:
        logger.warn(MENSAGEM_MOCK, **contexto_atual())
        return vazio
    inicio = _agora_ms()
    url = f"{VERDE_API_URL}/caso/consultar-casos-pessoa/{_escapar(str(id_pessoa))}"
    resultado = await chamar_verde_com_retry("casos_pessoa", _requisicao("GET", url, com_accept=True, ler_corpo=True))
    if not resultado.ok or resultado.res is None:
        await _fechar(resultado)
        return vazio
    corpo = _js.json_parse(resultado.res.content)
    casos = _js.prop(corpo, "dados")
    if not isinstance(casos, list):
        return vazio
    numeros: list[str] = []
    ids: list[int] = []
    for caso in casos:
        numero = _js.prop(caso, "numeroProcesso")
        if isinstance(numero, str) and (digitos := re.sub(r"\D", "", numero)):
            numeros.append(digitos)
        id_processo = _js.prop(caso, "idProcesso")
        if isinstance(id_processo, int) and not isinstance(id_processo, bool):
            ids.append(id_processo)
    _sucesso("casos_pessoa", inicio, resultado, casos=len(casos))
    return {"consultado": True, "numeros": numeros, "ids": ids}


# --- Processo (GET /processo/consultar/{numero}) --------------------------------


async def consultar_processo(numero: str) -> DadosProcesso:
    dados, _ = await consultar_processo_com_status(numero)
    return dados


# #341/#352: respostas em que o Verde diz que não achou o número (Swagger de
# `GET /processo/consultar`): 400 fora do padrão, 404 não encontrado, 422 inválido
# ou de fora do RJ. Nenhuma é "origem que ainda não consigo tratar".
STATUS_PROCESSO_NAO_LOCALIZADO = frozenset({400, 404, 422})


async def consultar_processo_com_status(numero: str) -> tuple[DadosProcesso, int | None]:
    """A consulta de processo e, quando o Verde responde que não achou, o status
    HTTP dessa resposta de negócio (#341). `None` em sucesso, na falha de infra e
    no modo mock. O status fica fora de `DadosProcesso` porque violência
    doméstica devolve `dadosProcesso` inteiro à Tykhe, e o contrato não muda."""
    if not VERDE_JWT_TOKEN:
        logger.warn(MENSAGEM_MOCK, **contexto_atual())
        # Issue #51: só origem "SEEU" é resolvida pelo bot.
        # #624: o Verde real responde 404 a um número que não acha; o mock também.
        if numero in ("000000000", "0000000-00.0000.0.00.0001"):
            return {"encontrado": False}, 404
        if numero == "0000000-00.0000.0.00.0000":
            return {"encontrado": True, "id": 999999, "origem": "e-Proc (mock)", "nomeAssunto": "Processo de Teste (mock)"}, None
        return {"encontrado": True, "id": 999999, "origem": "SEEU", "nomeAssunto": "Processo de Teste (mock)"}, None
    inicio = _agora_ms()
    url = f"{VERDE_API_URL}/processo/consultar/{_escapar(numero)}"
    resultado = await chamar_verde_com_retry("processo", _requisicao("GET", url, com_accept=True, ler_corpo=True))
    if not resultado.ok or resultado.res is None:
        status = resultado.res.status_code if resultado.res is not None and not resultado.falha_infra else None
        await _fechar(resultado)
        return {"encontrado": False}, status
    corpo = _js.json_parse(resultado.res.content)
    _sucesso("processo", inicio, resultado)
    dados = _js.prop(corpo, "dados")
    if not _js.verdadeiro(dados) or _js.prop(dados, "id") is AUSENTE:
        return {"encontrado": False}, None
    saida: dict[str, Any] = {"encontrado": True}
    for chave in ("id", "origem", "instancia", "nomeAssunto", "nomeOrgaoJulgador", "movimentos"):
        _js.definir(saida, chave, _js.prop(dados, chave))
    return cast(DadosProcesso, saida), None


# --- Pessoa (GET /pessoa?cpf=) ---------------------------------------------------


CHAVES_PESSOA = ("idPessoa", "nome", "nomeSocial", "genero", "endereco", "enderecoDetalhado")
# #433: data de nascimento, e-mail e telefones, só quando pedido (`completo=True`). Os outros fluxos continuam lendo
# o que liam, para não levar mais dado do Verde ao estado e à resposta.
CHAVES_PESSOA_COMPLETA = (*CHAVES_PESSOA, "dataNascimento", "email", "telefonesAssistido")


async def consultar_pessoa_por_cpf(cpf: str, *, completo: bool = False) -> DadosPessoa:
    if not VERDE_JWT_TOKEN:
        logger.warn(MENSAGEM_MOCK, **contexto_atual())
        # #497: o CPF digitado na conversa só chega aqui se fechar a conta dos dígitos verificadores, e as sentinelas
        # antigas (dígitos iguais) não fecham. Cada uma ganhou uma equivalente que fecha; as antigas continuam valendo para o
        # CPF que vem da Tykhe, que não passa pela conta.
        if cpf in ("00000000000", CPF_MOCK_NAO_ENCONTRADO):
            return {"encontrado": False}
        if cpf in ("66666666666", CPF_MOCK_FALHA_INFRA):
            return {"encontrado": False, "falhaInfra": True}
        mock: DadosPessoa = {
            "encontrado": True,
            "idPessoa": 999999,
            "nome": "Pessoa de Teste (mock)",
            "genero": "Feminino",
            "endereco": "Rua de Teste, 123 (mock)",
            "enderecoDetalhado": {"cep": "20000-000"},
        }
        if completo:
            mock["dataNascimento"] = "01/01/1990"
            mock["email"] = "teste@exemplo.org"
            mock["telefonesAssistido"] = [{"numeroTelefone": "21999990000", "inWhatsapp": True, "tipo": "Celular"}]
        return mock
    inicio = _agora_ms()
    # 404 (não encontrado) e 422 (mais de uma pessoa) caem no mesmo encontrado: False.
    url = f"{VERDE_API_URL}/pessoa?cpf={_escapar(cpf)}"
    resultado = await chamar_verde_com_retry("pessoa", _requisicao("GET", url, com_accept=True, ler_corpo=True))
    if not resultado.ok or resultado.res is None:
        status = resultado.res.status_code if resultado.res is not None else None
        await _fechar(resultado)
        nao_achou = _com_falha_infra({"encontrado": False}, resultado.falha_infra)
        # #446: na consulta completa, o status da falha de negócio separa "sem cadastro" (404) de "CPF inválido" (400)
        # e "mais de uma pessoa" (422). Os outros fluxos continuam recebendo só `encontrado`.
        if completo and status is not None and not resultado.falha_infra:
            nao_achou["statusHttp"] = status
        return cast(DadosPessoa, nao_achou)
    corpo = _js.json_parse(resultado.res.content)
    _sucesso("pessoa", inicio, resultado)
    dados = _js.prop(corpo, "dados")
    if not _js.verdadeiro(dados) or _js.prop(dados, "idPessoa") is AUSENTE:
        return {"encontrado": False}
    saida: dict[str, Any] = {"encontrado": True}
    for chave in CHAVES_PESSOA_COMPLETA if completo else CHAVES_PESSOA:
        _js.definir(saida, chave, _js.prop(dados, chave))
    return cast(DadosPessoa, saida)


# --- CEP (GET /cep/{cep}) ---------------------------------------------------------


def _id_de_campo_cep(campo: Any) -> Any:
    # `campo && typeof campo === "object" ? campo.id : undefined`
    return _js.prop(campo, "id") if _js.verdadeiro(campo) and isinstance(campo, dict | list) else AUSENTE


def _nome_de_campo_cep(campo: Any) -> Any:
    return _js.prop(campo, "nome") if _js.verdadeiro(campo) and isinstance(campo, dict | list) else AUSENTE


async def consultar_cep(cep: str) -> DadosCep:
    if not VERDE_JWT_TOKEN:
        logger.warn(MENSAGEM_MOCK, **contexto_atual())
        # [^0-9], e não \D: em Python, \D casa dígitos Unicode como "٠".
        if re.sub(r"[^0-9]", "", cep) == "00000000":
            return {"encontrado": False}
        # Lida a cada chamada (interruptor de teste), como em develop.
        if os.environ.get("MOCK_CEP_INCOMPLETO") == "true":
            return {"encontrado": True, "idUf": 19, "uf": "RJ"}
        return {
            "encontrado": True,
            "idUf": 19,
            "idBairro": 9948,
            "idMunicipio": 3643,
            "uf": "RJ",
            "bairro": "Bairro de Teste (mock)",
            "municipio": "Rio de Janeiro (mock)",
            "logradouro": "Rua de Teste (mock)",
        }
    inicio = _agora_ms()
    url = f"{VERDE_API_URL}/cep/{_escapar(cep)}"
    resultado = await chamar_verde_com_retry("cep", _requisicao("GET", url, com_accept=True, ler_corpo=True))
    if not resultado.ok or resultado.res is None:
        await _fechar(resultado)
        return cast(DadosCep, _com_falha_infra({"encontrado": False}, resultado.falha_infra))
    corpo = _js.json_parse(resultado.res.content)
    _sucesso("cep", inicio, resultado)
    dados = _js.prop(corpo, "dados")
    # Só `!corpo.dados`: aqui, `dados: {}` conta como encontrado, sem campos.
    if not _js.verdadeiro(dados):
        return {"encontrado": False}
    saida: dict[str, Any] = {"encontrado": True}
    _js.definir(saida, "idUf", _id_de_campo_cep(_js.prop(dados, "uf")))
    _js.definir(saida, "idBairro", _id_de_campo_cep(_js.prop(dados, "bairro")))
    _js.definir(saida, "idMunicipio", _id_de_campo_cep(_js.prop(dados, "municipio")))
    _js.definir(saida, "uf", _js.opt(_js.prop(dados, "uf"), "sigla"))
    _js.definir(saida, "bairro", _nome_de_campo_cep(_js.prop(dados, "bairro")))
    _js.definir(saida, "municipio", _nome_de_campo_cep(_js.prop(dados, "municipio")))
    # `logradouro ?? undefined`: null vira ausente.
    logradouro = _js.prop(dados, "logradouro")
    _js.definir(saida, "logradouro", AUSENTE if logradouro is None else logradouro)
    return cast(DadosCep, saida)


# --- Órgãos de violência doméstica ----------------------------------------------


def _orgaos(lista: Any) -> list[OrgaoAtendimento]:
    """`lista.map(o => ({id: o.id ?? 0, nome: o.nome ?? "", enderecos: o.enderecos}))`.
    Lança TypeError, como em develop, se `lista` não for array ou se um item for null."""
    if not isinstance(lista, list):
        raise TypeError("corpo.dados.map is not a function")
    orgaos: list[OrgaoAtendimento] = []
    for o in lista:
        orgao: dict[str, Any] = {"id": _js.coalesce(_js.prop(o, "id"), 0), "nome": _js.coalesce(_js.prop(o, "nome"), "")}
        _js.definir(orgao, "enderecos", _js.prop(o, "enderecos"))
        orgaos.append(cast(OrgaoAtendimento, orgao))
    return orgaos


def _contactar_crc(mensagem: Any) -> OrgaosViolenciaDomestica:
    saida: dict[str, Any] = {"encontrado": False, "orgaos": [], "contactarCrc": True}
    _js.definir(saida, "mensagemCrc", mensagem)
    return cast(OrgaosViolenciaDomestica, saida)


async def consultar_orgaos_violencia_domestica(indicacao_ro: bool, id_pessoa: int) -> OrgaosViolenciaDomestica:
    """O Verde resolve a regra de órgão pelo endereço cadastrado da pessoa. Com
    RO: Juizado de VD ou DP única; sem RO: NUDEM, núcleo de 1º atendimento ou DP
    única. Devolve em ordem de prioridade."""
    if not VERDE_JWT_TOKEN:
        logger.warn(MENSAGEM_MOCK, **contexto_atual())
        if indicacao_ro and id_pessoa == 0:
            return {"encontrado": False, "orgaos": [], "contactarCrc": True, "mensagemCrc": MENSAGEM_CRC_MOCK}
        orgao: OrgaoAtendimento = (
            {
                "id": 274,
                "nome": "DP de Defesa da Mulher junto ao Juizado de Violência Doméstica (mock)",
                "enderecos": [{"municipio": "Município de Teste", "idLocalAtendimento": 222}],
            }
            if indicacao_ro
            else {
                "id": 525,
                "nome": "Coordenação de Defesa dos Direitos da Mulher (mock)",
                "enderecos": [{"municipio": "Rio de Janeiro (mock)", "idLocalAtendimento": 1233}],
            }
        )
        return {"encontrado": True, "orgaos": [orgao]}
    inicio = _agora_ms()
    # Booleano como "true"/"false", como o template literal de develop; nunca
    # `params=` do httpx.
    url = (
        f"{VERDE_API_URL}/orgao/violencia-domestica?indicacaoRO={_js.texto_template(indicacao_ro)}&idPessoa={_js.texto_template(id_pessoa)}"
    )
    resultado = await chamar_verde_com_retry("orgao-violencia-domestica", _requisicao("GET", url, com_accept=True, ler_corpo=True))
    if not resultado.ok or resultado.res is None:
        await _fechar(resultado)
        return {"encontrado": False, "orgaos": []}
    corpo = _js.json_parse(resultado.res.content)
    _sucesso("orgao-violencia-domestica", inicio, resultado)
    # "CONTACTAR_CRC": "não achei nada, ligue 129" (só com RO). Igualdade estrita.
    if _js.prop(corpo, "codigo") == "CONTACTAR_CRC":
        return _contactar_crc(_js.prop(corpo, "mensagem"))
    orgaos = _orgaos(_js.coalesce(_js.prop(corpo, "dados"), []))
    return {"encontrado": len(orgaos) > 0, "orgaos": orgaos}


async def consultar_orgaos_primeiro_atendimento(id_pessoa: int, id_assunto: int) -> OrgaosPrimeiroAtendimento:
    """Órgãos habilitados para o assunto, escolhidos pelo endereço cadastrado da pessoa
    (o CEP que a Tykhe manda não entra). Lista vazia vira `encontrado: False`.
    Sem `idPessoa` o Verde responde 400; com `idPessoa` inexistente, 500."""
    if not VERDE_JWT_TOKEN:
        logger.warn(MENSAGEM_MOCK, **contexto_atual())
        orgao: OrgaoAtendimento = {
            "id": 1358,
            "nome": "Núcleo de Primeiro Atendimento Cível de Teste (mock)",
            "enderecos": [
                {
                    "logradouro": "Rua de Teste",
                    "numero": "1",
                    "bairro": "Centro",
                    "municipio": "Município de Teste",
                    "uf": "RJ",
                    "horariosUrgenciaFormatado": "Seg a Sex, 11:00-17:00",
                }
            ],
        }
        return {"encontrado": True, "orgaos": [orgao]}
    inicio = _agora_ms()
    url = f"{VERDE_API_URL}/orgao/primeiro-atendimento?idAssunto={_js.texto_template(id_assunto)}&idPessoa={_js.texto_template(id_pessoa)}"
    resultado = await chamar_verde_com_retry("orgao-primeiro-atendimento", _requisicao("GET", url, com_accept=True, ler_corpo=True))
    if not resultado.ok or resultado.res is None:
        await _fechar(resultado)
        return cast(OrgaosPrimeiroAtendimento, _com_falha_infra({"encontrado": False, "orgaos": []}, resultado.falha_infra))
    corpo = _js.json_parse(resultado.res.content)
    _sucesso("orgao-primeiro-atendimento", inicio, resultado)
    orgaos = _orgaos(_js.coalesce(_js.prop(corpo, "dados"), []))
    return {"encontrado": len(orgaos) > 0, "orgaos": orgaos}


async def consultar_plantao_vigente() -> list[Plantao]:
    """Lista vazia = fora de horário de plantão."""
    if not VERDE_JWT_TOKEN:
        logger.warn(MENSAGEM_MOCK, **contexto_atual())
        if os.environ.get("MOCK_PLANTAO_VIGENTE") == "true":
            return [{"id": 1, "tipo": "Violência Doméstica (mock)"}]
        return []
    inicio = _agora_ms()
    resultado = await chamar_verde_com_retry(
        "plantao-vigente", _requisicao("GET", f"{VERDE_API_URL}/plantao/vigente", com_accept=True, ler_corpo=True)
    )
    if not resultado.ok or resultado.res is None:
        await _fechar(resultado)
        return []
    corpo = _js.json_parse(resultado.res.content)
    _sucesso("plantao-vigente", inicio, resultado)
    lista = _js.coalesce(_js.prop(corpo, "dados"), [])
    if not isinstance(lista, list):
        raise TypeError("(corpo.dados ?? []).filter is not a function")
    plantoes: list[Plantao] = []
    # `filter(p => p.id !== undefined)`: mantém id null (chave presente).
    for p in lista:
        if _js.prop(p, "id") is AUSENTE:
            continue
        plantao: dict[str, Any] = {"id": _js.prop(p, "id")}
        _js.definir(plantao, "tipo", _js.prop(p, "tipo"))
        plantoes.append(cast(Plantao, plantao))
    return plantoes


async def consultar_feriado_nacional_ou_estadual(data: datetime.date) -> bool | None:
    """#565: a data é feriado nacional ou estadual? `GET /feriado?data=dd/mm/aaaa`, sem município, então o feriado municipal
    não conta. `None` quando não deu para saber (falha de infra, formato fora do esperado ou modo mock); o chamador decide.
    O Verde devolve `dados` como lista quando há feriado e como objeto vazio quando não há."""
    if not VERDE_JWT_TOKEN:
        logger.warn(MENSAGEM_MOCK, **contexto_atual())
        return None
    inicio = _agora_ms()
    url = f"{VERDE_API_URL}/feriado?data={_escapar(data.strftime('%d/%m/%Y'))}"
    resultado = await chamar_verde_com_retry("feriado", _requisicao("GET", url, com_accept=True, ler_corpo=True))
    if not resultado.ok or resultado.res is None:
        await _fechar(resultado)
        return None
    corpo = _js.json_parse(resultado.res.content)
    if _js.verdadeiro(_js.prop(corpo, "codigo")):
        return None
    _sucesso("feriado", inicio, resultado)
    dados = _js.prop(corpo, "dados")
    if not isinstance(dados, list):
        return False
    return any(_js.prop(f, "tipo") in ("Nacional", "Estadual") for f in dados)


async def consultar_orgaos_plantao_violencia_domestica(id_plantao: list[int | None], id_assistido: int) -> OrgaosViolenciaDomestica:
    if not VERDE_JWT_TOKEN:
        logger.warn(MENSAGEM_MOCK, **contexto_atual())
        if id_assistido == 0:
            return {"encontrado": False, "orgaos": [], "contactarCrc": True, "mensagemCrc": MENSAGEM_CRC_MOCK}
        return {
            "encontrado": True,
            "orgaos": [
                {
                    "id": 999,
                    "nome": "Órgão de Plantão (mock)",
                    "enderecos": [{"municipio": "Rio de Janeiro (mock)", "idLocalAtendimento": 333}],
                }
            ],
        }
    inicio = _agora_ms()
    # idPlantao repetível; um id null vira "idPlantao=null", como em develop.
    query = "&".join(f"idPlantao={_js.texto_template(i)}" for i in id_plantao)
    url = f"{VERDE_API_URL}/orgao/plantao/violencia-domestica?{query}&idAssistido={_js.texto_template(id_assistido)}"
    resultado = await chamar_verde_com_retry("orgao-plantao-violencia-domestica", _requisicao("GET", url, com_accept=True, ler_corpo=True))
    if not resultado.ok or resultado.res is None:
        await _fechar(resultado)
        return {"encontrado": False, "orgaos": []}
    # Aqui o log de sucesso vem ANTES do parse (verde.ts:560).
    _sucesso("orgao-plantao-violencia-domestica", inicio, resultado)
    corpo = _js.json_parse(resultado.res.content)
    # Qualquer `codigo` não vazio é erro (ex.: REQUISICAO_INVALIDA), mesma UX do CONTACTAR_CRC.
    if _js.verdadeiro(_js.prop(corpo, "codigo")):
        return _contactar_crc(_js.prop(corpo, "mensagem"))
    # O Swagger documenta `dados` como objeto único aqui; normaliza os dois formatos.
    bruto = _js.prop(corpo, "dados")
    lista = bruto if isinstance(bruto, list) else ([bruto] if _js.verdadeiro(bruto) else [])
    orgaos = _orgaos(lista)
    return {"encontrado": len(orgaos) > 0, "orgaos": orgaos}


# --- Encaminhamento (POST /encaminhamento/encaminhar) -----------------------------


class DadosEncaminhamento(TypedDict):
    idPessoa: int
    idOrgao: int
    idLocalAtendimento: NotRequired[int]
    urgente: bool


def _mensagem_de_erro(corpo_erro: Any, resultado: ResultadoChamadaVerde) -> Any:
    """`corpoErro?.mensagem ?? (falhaInfra ? "…infra esgotada" : `HTTP ${res?.status}`)`."""
    status = AUSENTE if resultado.res is None else resultado.res.status_code
    padrao = "falha na chamada ao Verde (infra esgotada)" if resultado.falha_infra else f"HTTP {_js.texto_template(status)}"
    return _js.coalesce(_js.opt(corpo_erro, "mensagem"), padrao)


# #220 (decisão da Nicole, 2026-11-18): a resposta do Verde não vai mais para o log do encaminhamento e do cadastro.
# A mensagem de erro é escrita pelo Verde e pode repetir o que foi enviado (nome, CPF, endereço). Fica só o status
# HTTP e o `codigo` do erro, quando ele é um código curto (texto ou número), como o WhatsApp faz com `erroDetalhe`.
TAMANHO_MAXIMO_DO_CODIGO = 64


def _codigo_do_erro(corpo_erro: Any) -> Any:
    codigo = _js.opt(corpo_erro, "codigo")
    if isinstance(codigo, bool) or not isinstance(codigo, str | int):
        return AUSENTE
    if isinstance(codigo, str) and (not codigo or len(codigo) > TAMANHO_MAXIMO_DO_CODIGO):
        return AUSENTE
    return codigo


async def _registrar_falha_de_escrita(chamada: str, resultado: ResultadoChamadaVerde, inicio: int) -> Any:
    corpo_erro = AUSENTE if resultado.res is None else await _ler_json_ou_vazio(resultado.res)
    campos: dict[str, Any] = dict(contexto_atual())
    _js.definir(campos, "codigo", _codigo_do_erro(corpo_erro))
    if resultado.res is not None:
        campos["status"] = resultado.res.status_code
    logger.error(
        f"[verde] {chamada}: falhou, corpo de erro da Verde",
        **campos,
        evento="verde_chamada",
        chamada=chamada,
        resultado="nao_ok",
        duracaoMs=_agora_ms() - inicio,
        inicioMs=inicio,
        classeResultado=resultado.classe,
        tentativa=resultado.tentativa,
    )
    return corpo_erro


async def criar_encaminhamento_violencia_domestica(dados: DadosEncaminhamento) -> ResultadoEncaminhamento:
    """Cria o encaminhamento de verdade no Verde. preferenciaAtendimento sempre
    "Remoto" (é chatbot); idAssunto não é enviado (confirmado com o Verde)."""
    if not VERDE_JWT_TOKEN:
        logger.warn(MENSAGEM_MOCK, **contexto_atual())
        if os.environ.get("MOCK_ENCAMINHAMENTO_FALHA") == "true":
            return {"sucesso": False, "erro": "falha simulada (mock)"}
        return {"sucesso": True, "id": 999999}
    inicio = _agora_ms()
    corpo_envio: dict[str, Any] = {"idPessoa": dados["idPessoa"], "idOrgao": dados["idOrgao"]}
    if "idLocalAtendimento" in dados:
        corpo_envio["idLocalAtendimento"] = dados["idLocalAtendimento"]
    corpo_envio["urgencia"] = dados["urgente"]
    corpo_envio["preferenciaAtendimento"] = "Remoto"
    corpo_envio["fluxoEncaminhamento"] = "VIOLENCIA_DOMESTICA"
    if _js.verdadeiro(dados["urgente"]):
        corpo_envio["motivoUrgencia"] = "Violência doméstica com Boletim de Ocorrência registrado"
    resultado = await chamar_verde_com_retry(
        "encaminhamento",
        _requisicao("POST", f"{VERDE_API_URL}/encaminhamento/encaminhar", com_accept=True, corpo=corpo_envio, ler_corpo=False),
    )
    if not resultado.ok or resultado.res is None:
        corpo_erro = await _registrar_falha_de_escrita("encaminhamento", resultado, inicio)
        await _fechar(resultado)
        return {"sucesso": False, "erro": _mensagem_de_erro(corpo_erro, resultado)}
    corpo = await _ler_json_ou_vazio(resultado.res)
    _sucesso("encaminhamento", inicio, resultado)
    saida: dict[str, Any] = {"sucesso": True}
    _js.definir(saida, "id", _js.opt(_js.prop(corpo, "dados"), "id"))
    return cast(ResultadoEncaminhamento, saida)


# --- Cadastro de pessoa (POST /pessoa) -----------------------------------------------


class EnderecoCadastroPessoa(TypedDict, total=False):
    logradouro: str
    numero: str
    complemento: str
    cep: str
    bairro: str
    municipio: str
    uf: str


class DadosCadastroPessoa(TypedDict):
    nome: str
    cpf: str
    dataNascimento: str
    # Issue #176: opcional; sem ele, o cadastro vai sem endereço.
    endereco: NotRequired[EnderecoCadastroPessoa]


async def cadastrar_pessoa(dados: DadosCadastroPessoa) -> ResultadoCadastroPessoa:
    """Issue #171: cria o cadastro (CPF válido e ainda não cadastrado), só com os
    campos obrigatórios e, desde a #176, o endereço."""
    if not VERDE_JWT_TOKEN:
        logger.warn(MENSAGEM_MOCK, **contexto_atual())
        if os.environ.get("MOCK_CADASTRO_FALHA") == "true":
            return {"sucesso": False, "erro": "falha simulada (mock)"}
        return {"sucesso": True, "idPessoa": 888888}
    inicio = _agora_ms()
    corpo_envio: dict[str, Any] = {"nome": dados["nome"], "cpf": dados["cpf"], "dtNascimento": dados["dataNascimento"]}
    endereco = cast(Mapping[str, Any], dados).get("endereco", AUSENTE)
    if _js.verdadeiro(endereco):
        corpo_envio["endereco"] = endereco
    resultado = await chamar_verde_com_retry(
        "cadastroPessoa", _requisicao("POST", f"{VERDE_API_URL}/pessoa", com_accept=True, corpo=corpo_envio, ler_corpo=False)
    )
    if not resultado.ok or resultado.res is None:
        corpo_erro = await _registrar_falha_de_escrita("cadastroPessoa", resultado, inicio)
        await _fechar(resultado)
        return {"sucesso": False, "erro": _mensagem_de_erro(corpo_erro, resultado)}
    corpo = await _ler_json_ou_vazio(resultado.res)
    _sucesso("cadastroPessoa", inicio, resultado)
    id_pessoa = _js.opt(_js.prop(corpo, "dados"), "idPessoa")
    if id_pessoa is AUSENTE:
        return {"sucesso": False, "erro": "Verde não devolveu idPessoa"}
    return {"sucesso": True, "idPessoa": id_pessoa}
