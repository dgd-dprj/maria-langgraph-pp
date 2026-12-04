"""/docs e /docs/json (spec 07, D-3: divergência aceita no conteúdo).

Em develop, o @fastify/swagger gera o OpenAPI dos schemas das rotas e o
@fastify/swagger-ui o serve em /docs, com o documento em /docs/json. Aqui o
documento sai das MESMAS definições de rota que o pipeline usa, e a página é o
Swagger UI do FastAPI. Não é contrato com a Tykhe: nenhuma fixture cobre essas
rotas, que ficam fora da autenticação, como em develop.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from fastapi import FastAPI
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse, JSONResponse

from maria.api.docs_campos import (
    DESCRICOES_ROTA,
    ERRO_401,
    RESPOSTAS_SO_DOCUMENTACAO,
    caminho_openapi,
    documentar_corpo,
    documentar_resposta,
    parametros_caminho,
)
from maria.api.pipeline import Rota

DESCRICAO = (
    "Ponte Tykhe↔Verde pros fluxos de atendimento. Todo atendimento vive em /atendimentos — o campo flowId no body "
    "do POST de criação escolhe o fluxo (chamadas seguintes, GET e /respostas, resolvem sozinhas a partir do chatId); "
    "comece por GET /fluxos pra ver os ids disponíveis. Nível 3 de Richardson (HATEOAS) — siga os `_links` de cada resposta."
)


def montar_openapi(rotas: Iterable[Rota]) -> dict[str, Any]:
    caminhos: dict[str, Any] = {}
    for rota in rotas:
        if not rota.tags:  # /health fica fora, como o `hide: true` de develop
            continue
        operacao: dict[str, Any] = {"tags": list(rota.tags), "summary": rota.resumo}
        if (rota.metodo, rota.caminho) in DESCRICOES_ROTA:
            operacao["description"] = DESCRICOES_ROTA[(rota.metodo, rota.caminho)]
        parametros = parametros_caminho(rota.caminho)
        if parametros:
            operacao["parameters"] = parametros
        if rota.protegida:
            operacao["security"] = [{"bearerAuth": []}]
        if rota.corpo is not None:
            schema_corpo = documentar_corpo(rota.metodo, rota.caminho, rota.corpo)
            operacao["requestBody"] = {"required": True, "content": {"application/json": {"schema": schema_corpo}}}
        respostas = {
            str(status): {"description": "Default Response", "content": {"application/json": {"schema": documentar_resposta(schema)}}}
            for status, schema in {**rota.respostas, **RESPOSTAS_SO_DOCUMENTACAO.get((rota.metodo, rota.caminho), {})}.items()
        }
        if rota.protegida:
            respostas.setdefault("401", {"description": "Unauthorized", "content": {"application/json": {"schema": ERRO_401}}})
        operacao["responses"] = respostas
        caminhos.setdefault(caminho_openapi(rota.caminho), {})[rota.metodo.lower()] = operacao
    return {
        "openapi": "3.0.3",
        "info": {"title": "Maria — API (LangGraph nativo)", "description": DESCRICAO, "version": "0.2.0"},
        "tags": [
            {"name": "fluxos", "description": "Descoberta de quais fluxos existem e seus ids"},
            {"name": "atendimentos", "description": "Ciclo de vida de um atendimento (thread do grafo), pra qualquer fluxo"},
            {"name": "conversas", "description": "Histórico gravado da conversa (só com LER_HISTORICO=true; não é contrato com a Tykhe)"},
        ],
        "components": {
            "securitySchemes": {
                "bearerAuth": {"type": "http", "scheme": "bearer", "description": "API_KEY — pedir no secret do ambiente"},
            }
        },
        "paths": caminhos,
    }


def registrar_docs(app: FastAPI, rotas: Iterable[Rota]) -> None:
    documento = montar_openapi(rotas)

    @app.get("/docs/json", include_in_schema=False)
    async def openapi_json() -> JSONResponse:
        return JSONResponse(documento)

    @app.get("/docs", include_in_schema=False)
    async def swagger() -> HTMLResponse:
        return get_swagger_ui_html(openapi_url="/docs/json", title="Maria — API")
