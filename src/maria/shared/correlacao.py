"""Identificador de correlação da requisição (#704).

Um id por requisição HTTP: o `X-Correlation-Id` que a Tykhe mandar (se válido) ou um UUID novo. Fica numa `ContextVar`,
que o logger lê para pôr `correlationId` em toda linha escrita dentro da requisição (Verde, IA, desfecho) e que os
avisos da equipe levam no Telegram. Não é dado pessoal e não deriva do `chatId`.
"""

from __future__ import annotations

import re
import uuid
from contextvars import ContextVar, Token

CABECALHO = "X-Correlation-Id"
_VALIDO = re.compile(r"[A-Za-z0-9._-]{1,64}")

_atual: ContextVar[str | None] = ContextVar("correlation_id", default=None)


def id_da_requisicao(recebido: str | None) -> str:
    """O id recebido, se for válido; senão, um UUID novo."""
    if recebido is not None and _VALIDO.fullmatch(recebido.strip()):
        return recebido.strip()
    return str(uuid.uuid4())


def definir(valor: str) -> Token[str | None]:
    return _atual.set(valor)


def restaurar(token: Token[str | None]) -> None:
    _atual.reset(token)


def atual() -> str | None:
    return _atual.get()
