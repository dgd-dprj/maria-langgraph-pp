"""#733: texto com o andamento do processo (Verde), para mostrar logo depois que a pessoa informa o número."""

from __future__ import annotations

import re
from typing import Any

from maria.shared import _js

MAX_MOVIMENTOS_ANDAMENTO = 3
MAX_CARACTERES_MOVIMENTO = 500


def _data_do_movimento(valor: Any) -> str:
    """`2026-12-15T20:26:25.341Z` vira `15/12/2026`; fora do padrão, vai sem data."""
    if isinstance(valor, str) and re.match(r"^\d{4}-\d{2}-\d{2}", valor):
        return f"{valor[8:10]}/{valor[5:7]}/{valor[0:4]}"
    return ""


def _limpar(valor: Any) -> str:
    """Texto do Verde sem espaço sobrando no fim das linhas e sem mais de uma linha em branco seguida."""
    if not isinstance(valor, str):
        return ""
    linhas = [linha.strip() for linha in valor.strip().splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(linhas))


def _bloco_do_movimento(movimento: Any) -> str:
    """`dd/mm/aaaa:` / `Título -` / `explicação em linguagem simples` (`traducao`). Sem `traducao`, só o título."""
    titulo = _limpar(_js.prop(movimento, "titulo"))
    traducao = _limpar(_js.prop(movimento, "traducao"))
    if len(traducao) > MAX_CARACTERES_MOVIMENTO:
        traducao = traducao[: MAX_CARACTERES_MOVIMENTO - 1].rstrip() + "…"
    if not titulo and not traducao:
        return ""
    data = _data_do_movimento(_js.prop(movimento, "data"))
    linhas = [f"{data}:"] if data else []
    if titulo:
        linhas.append(f"{titulo} -" if traducao else titulo)
    if traducao:
        linhas.append(traducao)
    return "\n".join(linhas)


def montar_texto_andamento(dados: Any, numero: Any = None) -> str:
    """#733: andamento do processo (formato pedido pelo Icaro em 2026-12-17): número, órgão, assunto e as 3 últimas
    movimentações, da mais recente à mais antiga. Só com processo localizado e com movimentos; vazio quando não há o que
    mostrar, e o fluxo segue como antes. `numero` é o que a pessoa informou, mostrado só com os dígitos."""
    if not _js.verdadeiro(_js.opt(dados, "encontrado")):
        return ""
    movimentos = _js.prop(dados, "movimentos")
    if not isinstance(movimentos, list):
        return ""
    itens: list[tuple[str, str]] = []
    for movimento in movimentos:
        if not isinstance(movimento, dict):
            continue
        bloco = _bloco_do_movimento(movimento)
        data = movimento.get("data")
        if bloco:
            itens.append((data if isinstance(data, str) else "", bloco))
    if not itens:
        return ""
    # Data ISO ordena como texto; movimento sem data vai para o fim.
    ordenados = sorted(itens, key=lambda item: item[0], reverse=True)[:MAX_MOVIMENTOS_ANDAMENTO]
    partes = ["Detalhes do processo:"]
    digitos = re.sub(r"\D", "", numero) if isinstance(numero, str) else ""
    if digitos:
        partes.append(f"Número: {digitos}")
    for rotulo, chave in (("Órgão responsável", "nomeOrgaoJulgador"), ("Assunto do processo", "nomeAssunto")):
        valor = _limpar(_js.prop(dados, chave))
        if valor:
            partes.append(f"{rotulo}: {valor}")
    partes.append("Movimentações:")
    partes.extend(bloco for _, bloco in ordenados)
    return "\n\n".join(partes)
