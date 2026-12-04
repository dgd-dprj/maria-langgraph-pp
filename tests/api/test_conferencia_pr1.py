"""Conferência diferencial do PR 1 do api, como teste de regressão.

`tests/fixtures/contrato/conferencia-api-pr1/develop.json` guarda as respostas do
app real de develop @ 1157a6d (`executor-develop.mts`, por inject) para os 343
cenários de `cenarios.json` (`gerar_cenarios.py`): caminhos principais e a
varredura da entrada vinda de fora (cada campo de corpo com null, texto, número,
booleano, objeto, lista, vazio, ausente, inteiro grande; content-type, corpo,
autenticação). O teste roda os mesmos cenários, na mesma ordem e numa única
aplicação, e compara status, content-type, Location e o corpo byte a byte. O UUID
gerado (chatId ausente em APP_ENV=test) é normalizado.

As linhas de log de cada requisição foram comparadas na execução da conferência
(PR #246); aqui ficam as respostas.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import httpx
import pytest

from maria.app import criar_app
from tests.api.casos_aposentados import AMBIENTE_DAS_CONFERENCIAS, CASOS_APOSENTADOS, PREFIXO_STATUS, falhas_da_conferencia
from tests.api.fluxo_de_brinquedo import CASOS_DE_UM_FLUXO_NOVO, aposentados_do_brinquedo, casos_que_falharam, registrar_fluxo_de_brinquedo

RAIZ = Path("tests/fixtures/contrato/conferencia-api-pr1")
CENARIOS: list[dict[str, Any]] = json.loads((RAIZ / "cenarios.json").read_text(encoding="utf-8"))
DEVELOP: list[dict[str, Any]] = json.loads((RAIZ / "develop.json").read_text(encoding="utf-8"))
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
_FIXOS = {"3df874f2-675a-4c43-9ec7-480f7c702f50", "cabb2495-4e12-4f4a-9956-3d20649059bc", "00000000-0000-4000-8000-000000000000"}

# O httpx trata "//health" como referência de rede (host "health"). Conferido por
# ASGI cru: o Python responde "Route GET://health not found", igual a develop.
CLIENTE_DE_TESTE = {"dupla_barra"}

# Divergências, com o motivo. O teste confere o comportamento do Python.
DIVERGENCIAS = {
    # Decisão 1 do fluxos (#241): o colapso de null e undefined em encaminhamentoId.
    # Além do desfecho já registrado, develop devolve metadados.encaminhamentoId: null
    # e o Python omite a chave.
    "dados_encaminhamentoId_null": "colapso null/undefined em encaminhamentoId (fluxos, decisão 1)",
    # #303 (opção B, 2026-11-16): mensagem vazia, nula ou só de espaços vai para "outros" sem chamar a IA. Develop
    # mandava o texto em branco ao classificador. As fixtures ficam intactas.
    "orq_mensagem_null": "mensagem nula vai para outros sem IA (#303)",
    "orq_mensagem_vazio": "mensagem vazia vai para outros sem IA (#303)",
    # #633 (decisão da Nicole, 2026-12-03): relato vago ganha uma pergunta pronta, sem IA. Número sozinho é dado
    # pessoal e nunca vai para a IA; develop mandava o número ao classificador.
    "orq_mensagem_zero": "número sozinho ganha a pergunta pronta, sem IA (#633)",
    "orq_mensagem_sete": "número sozinho ganha a pergunta pronta, sem IA (#633)",
    "orq_mensagem_float": "número sozinho ganha a pergunta pronta, sem IA (#633)",
    "orq_mensagem_inteiro_grande": "número de 20 dígitos pergunta entre andamento e pessoa presa (#633)",
    "bytes_orq_quatro_truncado": "relato sem palavras (só emoji) ganha a pergunta pronta (#633)",
}
# dadosConhecidos.tokensGastos vindo de fora. Develop aceitava e zerava ou corrompia a contagem em silêncio, e o
# Python lançava TypeError na criação: 500 (D-5 da spec 07, divergência aceita em 2026-10-17). Desde a #240
# (decisão da Nicole, 2026-11-17), `tokensGastos` é campo interno dos fluxos e é descartado na entrada: a criação
# segue com 200, como sem o campo. O corpo não é comparado com develop, que devolvia a contagem corrompida.
TOKENS_DESCARTADOS = {
    c["nome"] for c in CENARIOS if c["nome"].startswith(("dados_tokensGastos_", "dados_tokens_")) or c["nome"] == "criar_tokens_null_500"
}


def _norm(texto: str | None) -> str | None:
    if texto is None:
        return None
    return _UUID.sub(lambda m: m.group(0) if m.group(0) in _FIXOS else "<uuid>", texto)


@pytest.fixture
async def cliente_conferencia(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("API_KEY", "chave-conferencia")
    monkeypatch.setenv("MARIA_AMBIENTE", AMBIENTE_DAS_CONFERENCIAS)  # #324: o contrato vale na produção
    for variavel in (
        "DATABASE_URL",
        "VERDE_JWT_TOKEN",
        "MOCK_CLASSIFICACAO_FLOWID",
        "MOCK_CLASSIFICACAO_FLOWIDS",
        "ORQUESTRADOR_INCLUIR_PLANEJADOS",
        "TTL_INATIVIDADE_HORAS",
    ):
        monkeypatch.delenv(variavel, raising=False)
    app = criar_app(pre_aquecer=False)
    async with app.router.lifespan_context(app):
        transporte = httpx.ASGITransport(app=app, client=("127.0.0.1", 50000))
        async with httpx.AsyncClient(transport=transporte, base_url="http://localhost:80") as cliente:
            yield cliente


def test_conferencia_tem_343_cenarios_e_as_saidas_de_develop() -> None:
    assert len(CENARIOS) == len(DEVELOP) == 343
    assert [c["nome"] for c in CENARIOS] == [d["nome"] for d in DEVELOP]


async def _conferir(cliente_conferencia: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch) -> dict[str, list[str]]:
    """As falhas de cada cenário, pelo nome (lista vazia quando bate com develop)."""
    por_caso: dict[str, list[str]] = {}
    for c, d in zip(CENARIOS, DEVELOP, strict=True):
        env = {"APP_ENV": c["env"].get("APP_ENV", "test"), **{k: v for k, v in c["env"].items() if k != "APP_ENV"}}
        with monkeypatch.context() as m:
            for k, v in env.items():
                m.setenv(k, v)
            conteudo: bytes | None
            if "corpo_hex" in c:
                conteudo = bytes.fromhex(c["corpo_hex"])
            else:
                conteudo = None if c["corpo"] is None else c["corpo"].encode("utf-8")
            r = await cliente_conferencia.request(c["metodo"], c["caminho"], headers=c["headers"], content=conteudo)
        nome = c["nome"]
        if nome in CLIENTE_DE_TESTE:
            continue
        do_caso = por_caso.setdefault(nome, [])
        if nome in TOKENS_DESCARTADOS:
            if r.status_code != 200:
                do_caso.append(f"{nome}: esperado 200 (#240, tokensGastos de fora descartado), veio {r.status_code}")
            continue
        obtido = (r.status_code, r.headers.get("content-type"), _norm(r.headers.get("location")), _norm(r.content.decode("utf-8")))
        esperado = (d["status"], d["contentType"], _norm(d["location"]), _norm(d["corpo"]))
        if nome in DIVERGENCIAS:
            if obtido == esperado:
                do_caso.append(f"{nome}: a divergência registrada sumiu ({DIVERGENCIAS[nome]})")
            continue
        if r.status_code != d["status"]:
            # À parte, para valer também num caso aposentado só no corpo (`mantem_status`, #210 e #211).
            do_caso.append(f"{PREFIXO_STATUS}{nome}: status {r.status_code} != {d['status']}")
        if obtido != esperado:
            do_caso.append(f"{nome}:\n    python:  {obtido}\n    develop: {esperado}")
    return por_caso


async def test_conferencia_diferencial_contra_develop(cliente_conferencia: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    falhas = falhas_da_conferencia(await _conferir(cliente_conferencia, monkeypatch), CASOS_APOSENTADOS["pr1"])
    assert not falhas, "\n".join(falhas)


async def test_fluxo_novo_muda_so_os_casos_medidos(cliente_conferencia: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    # #321: com um fluxo a mais, quebram só os casos medidos; aposentados, a conferência passa.
    registrar_fluxo_de_brinquedo(monkeypatch)
    por_caso = await _conferir(cliente_conferencia, monkeypatch)
    assert casos_que_falharam(por_caso, "pr1") == CASOS_DE_UM_FLUXO_NOVO["pr1"]
    assert falhas_da_conferencia(por_caso, aposentados_do_brinquedo("pr1")) == []
