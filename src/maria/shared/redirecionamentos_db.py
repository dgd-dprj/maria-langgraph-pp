"""Contagem dos atendimentos que voltaram para a Tykhe, por `tipoCaso` (issue #595).

O orquestrador devolve `redirecionado` + `tipoCaso` sem criar atendimento (`api/orquestrador.py`), então nada ficava no banco: só havia o
log. Esta tabela guarda **só a data e o `tipoCaso`**, uma linha por redirecionamento: nunca `chatId`, relato, `idUsuario` nem
dado de pessoa. Serve à parcial do dia no `/status` e ao resumo diário (#587).

Registrar nunca atrapalha a resposta: qualquer falha vira log sem conteúdo. Sem DATABASE_URL (testes), conta em memória.
"""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime

from maria.shared.logger import logger
from maria.shared.pool import PoolAsync, criar_pool

_CRIAR = """
    CREATE TABLE IF NOT EXISTS redirecionamentos_tykhe (
      id BIGSERIAL PRIMARY KEY,
      criado_em TIMESTAMPTZ NOT NULL DEFAULT now(),
      tipo_caso TEXT NOT NULL
    )
"""
_INDICE = "CREATE INDEX IF NOT EXISTS redirecionamentos_tykhe_criado_em ON redirecionamentos_tykhe (criado_em)"

_pool: PoolAsync | None = None
_trava_da_criacao = asyncio.Lock()
em_memoria: list[tuple[datetime, str]] = []


async def _obter_pool() -> PoolAsync | None:
    global _pool
    url = os.environ.get("DATABASE_URL")
    if not url:
        return None
    async with _trava_da_criacao:
        if _pool is None:
            pool = criar_pool(url)
            await pool.open()
            async with pool.connection() as conexao:
                await conexao.execute(_CRIAR)
                await conexao.execute(_INDICE)
            _pool = pool
    return _pool


async def registrar_redirecionamento(tipo_caso: str) -> None:
    """Uma linha por redirecionamento para a Tykhe. Nunca levanta."""
    try:
        pool = await _obter_pool()
        if pool is None:
            em_memoria.append((datetime.now(UTC), tipo_caso))
            return
        async with pool.connection() as conexao:
            await conexao.execute("INSERT INTO redirecionamentos_tykhe (tipo_caso) VALUES (%s)", (tipo_caso,))
    except Exception as erro:
        logger.warn("[redirecionamentos] não registrou o redirecionamento", tipoErro=type(erro).__name__)


async def fechar_redirecionamentos() -> None:
    global _pool
    if _pool is not None:
        pool, _pool = _pool, None
        await pool.close()
