"""Tira dado pessoal identificável do texto antes de ele ir ao modelo de IA (#765, Resolução DPRJ 1415, art. 13)."""

from __future__ import annotations

import re

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# CPF, telefone, RG, número de processo e datas: qualquer sequência de 6 ou mais dígitos, com os separadores comuns.
_NUMEROS = re.compile(r"\d[\d .()/-]{4,}\d")


def anonimizar(texto: str) -> str:
    """Tira e-mail e números longos do texto antes de ele ir ao modelo. Nomes ficam (não há como tirá-los de forma confiável)."""
    return _NUMEROS.sub("[número]", _EMAIL.sub("[e-mail]", texto))
