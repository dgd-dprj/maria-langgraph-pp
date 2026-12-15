"""Texto do andamento do processo (Verde) para a mensagem final dos fluxos (#733 violência doméstica, pessoa presa).

Sem dado pessoal em log: a função só monta texto, não escreve nada."""

from __future__ import annotations

import re
from typing import Any

from maria.shared import _js

MAX_MOVIMENTOS_ANDAMENTO = 3
MAX_CARACTERES_MOVIMENTO = 200


def _data_do_movimento(valor: Any) -> str:
    """`2026-12-15T20:26:25.341Z` vira `15/12/2026`; fora do padrão, vai sem data."""
    if isinstance(valor, str) and re.match(r"^\d{4}-\d{2}-\d{2}", valor):
        return f"{valor[8:10]}/{valor[5:7]}/{valor[0:4]}"
    return ""


def _texto_do_movimento(movimento: Any) -> str:
    texto = ""
    for chave in ("traducao", "titulo"):
        valor = _js.prop(movimento, chave)
        if isinstance(valor, str) and valor.strip():
            texto = " ".join(valor.split())
            break
    if len(texto) > MAX_CARACTERES_MOVIMENTO:
        texto = texto[: MAX_CARACTERES_MOVIMENTO - 1].rstrip() + "…"
    return texto


def montar_texto_andamento(dados: Any) -> str:
    """#733: andamento do processo para a mensagem final, só com processo localizado e com movimentos. Os últimos
    movimentos, do mais recente ao mais antigo, em linguagem simples (`traducao`, ou `titulo` se faltar). Vazio quando
    não há o que mostrar: o fluxo segue como antes."""
    if not _js.verdadeiro(_js.opt(dados, "encontrado")):
        return ""
    movimentos = _js.prop(dados, "movimentos")
    if not isinstance(movimentos, list):
        return ""
    itens: list[tuple[str, str]] = []
    for movimento in movimentos:
        texto = _texto_do_movimento(movimento) if isinstance(movimento, dict) else ""
        data = _js.prop(movimento, "data") if isinstance(movimento, dict) else ""
        if texto:
            itens.append((data if isinstance(data, str) else "", texto))
    if not itens:
        return ""
    # Data ISO ordena como texto; movimento sem data vai para o fim.
    ordenados = sorted(itens, key=lambda item: item[0], reverse=True)[:MAX_MOVIMENTOS_ANDAMENTO]
    cabecalho = "Encontrei o seu processo"
    detalhes = [
        f"{rotulo}: {valor.strip()}"
        for rotulo, valor in (("assunto", _js.prop(dados, "nomeAssunto")), ("órgão", _js.prop(dados, "nomeOrgaoJulgador")))
        if isinstance(valor, str) and valor.strip()
    ]
    if detalhes:
        cabecalho += f" ({'; '.join(detalhes)})"
    linhas = [f"- {_data_do_movimento(data)}: {texto}" if _data_do_movimento(data) else f"- {texto}" for data, texto in ordenados]
    return cabecalho + ". Últimas movimentações:\n" + "\n".join(linhas)
