"""#704: `correlationId` por requisição: nos logs, no cabeçalho da resposta e repassado na chamada interna."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

import pytest
from fastapi import FastAPI

from maria.app import criar_app
from maria.shared import correlacao
from maria.shared.logger import logger


@pytest.fixture
async def app(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[FastAPI]:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    aplicacao = criar_app(pre_aquecer=False)
    async with aplicacao.router.lifespan_context(aplicacao):
        yield aplicacao


async def _chamar(app: FastAPI, cabecalhos: dict[str, str] | None = None) -> dict[str, str]:
    enviados: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(mensagem: Any) -> None:
        enviados.append(mensagem)

    headers = [(b"host", b"127.0.0.1:3001")] + [(k.lower().encode(), v.encode()) for k, v in (cabecalhos or {}).items()]
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/health",
        "raw_path": b"/health",
        "query_string": b"",
        "root_path": "",
        "headers": headers,
        "client": ("127.0.0.1", 1),
        "server": ("127.0.0.1", 3001),
    }
    await app(scope, receive, send)
    return {k.decode(): v.decode() for k, v in enviados[0]["headers"]}


def _linhas(capsys: pytest.CaptureFixture[str]) -> list[dict[str, Any]]:
    return [json.loads(x) for x in capsys.readouterr().out.splitlines() if x.strip().startswith("{")]


async def test_sem_cabecalho_gera_uuid_igual_ao_req_id_dos_logs(app: FastAPI, capsys: pytest.CaptureFixture[str]) -> None:
    cabecalhos = await _chamar(app)
    id_gerado = cabecalhos["x-correlation-id"]
    assert str(uuid.UUID(id_gerado)) == id_gerado
    da_requisicao = [x for x in _linhas(capsys) if "reqId" in x]
    assert da_requisicao
    assert {x["reqId"] for x in da_requisicao} == {id_gerado}
    assert {x["correlationId"] for x in da_requisicao} == {id_gerado}


async def test_usa_o_id_da_tykhe_quando_valido(app: FastAPI, capsys: pytest.CaptureFixture[str]) -> None:
    cabecalhos = await _chamar(app, {"X-Correlation-Id": "tykhe-123"})
    assert cabecalhos["x-correlation-id"] == "tykhe-123"
    assert {x["correlationId"] for x in _linhas(capsys) if "reqId" in x} == {"tykhe-123"}


@pytest.mark.parametrize("invalido", ["com espaço", "x" * 65, "", "a/b", "ação"])
async def test_valor_invalido_vira_uuid(app: FastAPI, invalido: str) -> None:
    try:
        cabecalhos = await _chamar(app, {"X-Correlation-Id": invalido})
    except UnicodeEncodeError:
        pytest.skip("o ASGI só carrega latin-1")
    assert cabecalhos["x-correlation-id"] != invalido
    uuid.UUID(cabecalhos["x-correlation-id"])


async def test_requisicoes_concorrentes_nao_misturam_ids(app: FastAPI) -> None:
    ids = [f"req-{n}" for n in range(20)]
    respostas = await asyncio.gather(*(_chamar(app, {"X-Correlation-Id": i}) for i in ids))
    assert [r["x-correlation-id"] for r in respostas] == ids


def test_linha_fora_de_requisicao_nao_leva_o_id(capsys: pytest.CaptureFixture[str]) -> None:
    logger.info("inicialização")
    assert "correlationId" not in _linhas(capsys)[0]


def test_linha_do_logger_dentro_do_contexto_leva_o_id(capsys: pytest.CaptureFixture[str]) -> None:
    token = correlacao.definir("abc-1")
    try:
        logger.info("[verde] chamada", duracaoMs=3)
    finally:
        correlacao.restaurar(token)
    assert _linhas(capsys)[0]["correlationId"] == "abc-1"
    assert correlacao.atual() is None
