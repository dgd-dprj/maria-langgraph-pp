"""GET /status/dependencias: o banco e o Verde estão de pé? Para o comando `/status` do bot do Telegram (#581).

Só leitura. Autenticação própria (`STATUS_API_KEY`, Bearer), diferente da `API_KEY` da Tykhe e da `VERSOES_API_KEY`: uma não
abre as rotas da outra. Sem `STATUS_API_KEY` a rota não existe (404), como a leitura das versões (#547). Fica fora do /docs
público (sem tags).

A resposta tem só `ok` e um texto fixo por dependência: nunca mensagem de exceção, URL, token nem dado do assistido. O
Verde é consultado pelo `token/status` (leitura, a mesma consulta do deploy), no máximo 1 vez a cada 30 s.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import time
from datetime import UTC, datetime
from typing import Any

import httpx

from maria.api.pipeline import Contexto, Resposta, Rota
from maria.integracoes import verde
from maria.integracoes.cliente_http import obter_cliente_http
from maria.shared.pool import criar_pool

CHAVE = "status"
PRAZO_BANCO_S = 3.0
PRAZO_VERDE_S = 5.0
CACHE_VERDE_S = 30.0

_cache_verde: tuple[float, dict[str, Any]] | None = None


def chave_configurada() -> str | None:
    return os.environ.get("STATUS_API_KEY") or None


def ligado() -> bool:
    return chave_configurada() is not None


async def _consultar_banco() -> dict[str, Any]:
    url = os.environ.get("DATABASE_URL")
    if not url:
        return {"ok": False, "detalhe": "banco não configurado"}
    pool = criar_pool(url)
    try:
        async with asyncio.timeout(PRAZO_BANCO_S):
            await pool.open()  # o criar_pool devolve o pool fechado
            async with pool.connection() as conexao:
                await conexao.execute("SELECT 1")
        return {"ok": True, "detalhe": "respondeu"}
    except TimeoutError:
        return {"ok": False, "detalhe": "sem resposta em 3 s"}
    except Exception:
        return {"ok": False, "detalhe": "falha ao consultar"}
    finally:
        with contextlib.suppress(Exception):
            await pool.close()


def _ler_status_do_token(res: httpx.Response) -> dict[str, Any]:
    if res.status_code != 200:
        return {"ok": False, "detalhe": f"token recusado ou Verde com problema (HTTP {res.status_code})"}
    try:
        corpo = res.json()
    except ValueError:
        return {"ok": False, "detalhe": "resposta do Verde ilegível"}
    status = corpo.get("dados", corpo) if isinstance(corpo, dict) else None
    if not isinstance(status, dict) or not ({"valido", "expirado", "revogado"} & status.keys()):
        return {"ok": False, "detalhe": "resposta do Verde em formato inesperado"}
    if status.get("revogado"):
        return {"ok": False, "detalhe": "token revogado"}
    if status.get("expirado"):
        return {"ok": False, "detalhe": "token expirado"}
    if status.get("valido") is False:
        return {"ok": False, "detalhe": "token inválido"}
    return {"ok": True, "detalhe": "token válido"}


async def _consultar_verde() -> dict[str, Any]:
    global _cache_verde
    agora = time.monotonic()
    if _cache_verde is not None and agora - _cache_verde[0] < CACHE_VERDE_S:
        return _cache_verde[1]
    try:
        async with asyncio.timeout(PRAZO_VERDE_S):
            res = await obter_cliente_http().get(
                f"{verde.VERDE_API_URL.rstrip('/')}/autenticacao/token/status",
                headers={
                    "accept": "application/json",
                    "authorization": f"Bearer {verde.VERDE_JWT_TOKEN}",
                    "x-client-id": verde.VERDE_CLIENT_ID,
                },
            )
        resultado = _ler_status_do_token(res)
    except TimeoutError:
        resultado = {"ok": False, "detalhe": "sem resposta em 5 s"}
    except Exception:
        resultado = {"ok": False, "detalhe": "sem resposta do Verde"}
    _cache_verde = (agora, resultado)
    return resultado


async def _dependencias(_ctx: Contexto) -> Resposta:
    banco, verde_status = await asyncio.gather(_consultar_banco(), _consultar_verde())
    return Resposta(200, {"lidoEm": datetime.now(UTC).isoformat(), "banco": banco, "verde": verde_status})


ROTAS: tuple[Rota, ...] = (Rota("GET", "/status/dependencias", _dependencias, chave=CHAVE),)
