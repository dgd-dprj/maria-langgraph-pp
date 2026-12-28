"""#750: o banco de frases inventadas e a avaliação das regras da Maria contra ele.

Cada arquivo `tests/frases/<pergunta>.json` traz frases **inventadas** (nunca de conversa real, nem "anonimizadas"), o
tipo de cada uma e o que a Maria deve fazer. Este módulo liga cada pergunta à regra de verdade, a mesma que o fluxo
chama, sem IA e sem Verde, e diz o que a Maria faz hoje com cada frase.

Relatório do acerto por pergunta e por tipo (sem custo, sem rede):

    uv run python -m tests.frases.avaliar

Uma frase com `pendente` é uma lacuna conhecida: o `esperado` diz o que a Maria deveria fazer, e o `pendente` diz a
issue (ou "sem issue") que trata disso. O teste não falha por ela, mas falha quando ela passa a acertar, para a marca
sair no mesmo PR.

Uma frase com `sem_decisao` é o contrário: o `esperado` é o que a Maria faz hoje, mas ninguém decidiu se é o certo (e
muitas vezes não é bom para a pessoa). Ela conta no acerto, para pegar regressão, e aparece à parte no relatório, para
o acerto não esconder o que falta decidir.

Fora do banco: o atalho da extração livre (a primeira mensagem já traz o RG, o parentesco ou se tem processo) e a
resposta à pergunta curta do parentesco (`opcoesParentesco`). O banco mede a resposta à pergunta feita.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from maria.fluxos.pessoa_presa.graph import (
    PARENTESCOS_PERMITIDOS,
    depois_de_pedir_rg,
    depois_de_registrar_rg_desconhecido,
    formatar_numero_cnj,
)
from maria.shared.cpf import cpf_valido
from maria.shared.parentesco import PEDEM_PERGUNTA, parentesco_pela_resposta
from maria.shared.respostas import resposta_afirma_ter_processo
from maria.subgrafos.identificar_assistido.graph import depois_de_pedir_cpf

PASTA = Path(__file__).parent

# Contextos em que a mesma frase muda de sentido. Sem contexto, é a primeira resposta à pergunta.
CONTEXTOS = frozenset({"depois_da_explicacao"})

# LGPD: um número que fecha a conta do CPF só entra no banco se for um destes, fictícios e já usados nos testes (#497).
CPFS_FICTICIOS = frozenset({"12345678909", "52998224725", "00000000191", "66666666070"})
# LGPD: o número de processo inventado começa por 00000, como os dos testes (#624).
PREFIXO_PROCESSO_FICTICIO = "00000"
TAMANHO_MAXIMO_FRASE = 120


@dataclass(frozen=True)
class Frase:
    pergunta: str
    frase: str
    tipo: str
    esperado: str
    contexto: str | None = None
    pendente: str | None = None
    sem_decisao: str | None = None
    nota: str | None = None

    @property
    def textos(self) -> list[str]:
        """Todo texto livre da frase, para as travas de LGPD."""
        return [t for t in (self.frase, self.pendente, self.sem_decisao, self.nota) if t]

    @property
    def rotulo(self) -> str:
        contexto = f" [{self.contexto}]" if self.contexto else ""
        return f"{self.pergunta}: {self.frase!r}{contexto}"


# ── O que a Maria faz hoje com cada frase, pela regra de cada pergunta ──────────────────


def _rg(frase: str, contexto: str | None) -> str:
    """Pergunta do RG da pessoa presa: as mesmas funções de roteamento do grafo (#343, #394, #497, #538)."""
    estado: dict[str, Any] = {"rg": frase}
    if contexto == "depois_da_explicacao":
        estado["vezesRgDesconhecido"] = 1
    rota = depois_de_pedir_rg(estado)  # type: ignore[arg-type]
    if rota == "valido":
        return "consultar_rg"
    if rota == "invalido":
        return "parece_cpf" if cpf_valido(frase) else "recusa_formato"
    estado["vezesRgDesconhecido"] = estado.get("vezesRgDesconhecido", 0) + 1
    seguinte = depois_de_registrar_rg_desconhecido(estado)  # type: ignore[arg-type]
    return "explica_onde_achar_rg" if seguinte == "explicar" else "atendimento_humano"


def _tem_processo(frase: str, contexto: str | None) -> str:
    """Pergunta "Você tem o número do processo?" (#753): o número de 20 dígitos digitado direto e as formas comuns de
    "tenho" contam como sim, pela mesma regra do nó (`formatar_numero_cnj` e `resposta_afirma_ter_processo`)."""
    if formatar_numero_cnj(frase) is not None:
        return "sim"
    return "sim" if resposta_afirma_ter_processo(frase) else "nao"


def _numero_processo(frase: str, contexto: str | None) -> str:
    """Número do processo (#624): com 20 dígitos vai ao Verde no formato CNJ; sem eles, a Maria pede de novo."""
    return "consultar_processo" if formatar_numero_cnj(frase) is not None else "pede_de_novo"


def _cpf(frase: str, contexto: str | None) -> str:
    """CPF do assistido (#497): com a conta dos dígitos verificadores errada, não vai ao Verde."""
    rota = depois_de_pedir_cpf({"cpf": frase, "cpfDaTykhe": False})
    return "consultar_cpf" if rota == "consultar" else "recusa_digito"


def _parentesco(frase: str, contexto: str | None) -> str:
    """Parentesco pelas palavras (#212): o valor da lista, a pergunta curta (mãe ou pai?) ou a IA decide.

    Mesma ordem do nó `pedir_parentesco` (sem `opcoesParentesco`): um valor fora de `PARENTESCOS_PERMITIDOS` vai à IA.
    """
    valor = parentesco_pela_resposta(frase)
    if valor in PEDEM_PERGUNTA:
        return "pergunta_curta"
    if valor in PARENTESCOS_PERMITIDOS:
        return valor
    return "ia_decide"


REGRAS: dict[str, Callable[[str, str | None], str]] = {
    "rg": _rg,
    "tem_processo": _tem_processo,
    "numero_processo": _numero_processo,
    "cpf": _cpf,
    "parentesco": _parentesco,
}


def acao(frase: Frase) -> str:
    return REGRAS[frase.pergunta](frase.frase, frase.contexto)


# ── Leitura do banco ──────────────────────────────────────────────────────────────────


def ler_arquivo(caminho: Path) -> dict[str, Any]:
    dados: dict[str, Any] = json.loads(caminho.read_text(encoding="utf-8"))
    return dados


def arquivos() -> list[Path]:
    return sorted(PASTA.glob("*.json"))


def carregar() -> list[Frase]:
    frases: list[Frase] = []
    for caminho in arquivos():
        dados = ler_arquivo(caminho)
        for item in dados["frases"]:
            frases.append(Frase(pergunta=dados["pergunta"], **item))
    return frases


# ── Travas de LGPD: só dado inventado entra no banco ──────────────────────────────────

_SEPARADORES = re.compile(r"[.\-‐‑–—/\s]")


def problemas_de_lgpd(frase: str) -> list[str]:
    """CPF que fecha a conta fora da lista de fictícios, número de processo que não começa por 00000, frase longa.

    A trava é parcial: não reconhece nome, endereço, telefone nem RG real. Isso fica com a revisão do PR.
    """
    problemas: list[str] = []
    corrido = _SEPARADORES.sub("", frase)
    for sequencia in re.findall(r"\d+", corrido):
        for inicio in range(len(sequencia) - 10):
            onze = sequencia[inicio : inicio + 11]
            if cpf_valido(onze) and onze not in CPFS_FICTICIOS:
                problemas.append(f"um CPF que fecha a conta e não está entre os fictícios ({onze[:3]}…)")
        if len(sequencia) == 20 and not sequencia.startswith(PREFIXO_PROCESSO_FICTICIO):
            problemas.append("um número de processo que não começa por 00000")
    if len(frase) > TAMANHO_MAXIMO_FRASE:
        problemas.append(f"mais de {TAMANHO_MAXIMO_FRASE} caracteres")
    return problemas


# ── Relatório ─────────────────────────────────────────────────────────────────────────


@dataclass
class Contagem:
    total: int = 0
    acertos: int = 0
    pendentes: int = 0
    sem_decisao: int = 0

    def somar(self, frase: Frase, acertou: bool) -> None:
        self.total += 1
        self.acertos += acertou
        self.pendentes += frase.pendente is not None and not acertou
        self.sem_decisao += frase.sem_decisao is not None

    @property
    def percentual(self) -> str:
        return f"{100 * self.acertos / self.total:.0f}%" if self.total else "-"


def relatorio(frases: list[Frase]) -> str:
    por_pergunta: dict[str, Contagem] = {}
    por_tipo: dict[tuple[str, str], Contagem] = {}
    erros: list[str] = []
    sem_decisao: list[str] = []
    for frase in frases:
        feito = acao(frase)
        acertou = feito == frase.esperado
        por_pergunta.setdefault(frase.pergunta, Contagem()).somar(frase, acertou)
        por_tipo.setdefault((frase.pergunta, frase.tipo), Contagem()).somar(frase, acertou)
        if not acertou:
            marca = f"pendente: {frase.pendente}" if frase.pendente else "REGRESSÃO"
            erros.append(f"- {frase.rotulo}: esperado `{frase.esperado}`, a Maria faz `{feito}` ({marca})")
        if frase.sem_decisao:
            sem_decisao.append(f"- {frase.rotulo}: a Maria faz `{feito}` ({frase.sem_decisao})")
    linhas = [
        "## Acerto das regras no banco de frases (#750)",
        "",
        "O acerto inclui as frases **sem decisão**, em que o esperado é só o que a Maria faz hoje.",
        "",
        "| Pergunta | Frases | Acerto | Lacunas conhecidas | Sem decisão |",
        "|---|---|---|---|---|",
    ]
    for pergunta, c in sorted(por_pergunta.items()):
        linhas.append(f"| {pergunta} | {c.total} | {c.acertos} ({c.percentual}) | {c.pendentes} | {c.sem_decisao} |")
    linhas += ["", "| Pergunta | Tipo de frase | Frases | Acerto | Sem decisão |", "|---|---|---|---|---|"]
    for (pergunta, tipo), c in sorted(por_tipo.items()):
        linhas.append(f"| {pergunta} | {tipo} | {c.total} | {c.acertos} ({c.percentual}) | {c.sem_decisao} |")
    if erros:
        linhas += ["", "### O que a Maria ainda não faz como devia", "", *erros]
    if sem_decisao:
        linhas += ["", "### O que falta decidir (o esperado é o que a Maria faz hoje)", "", *sem_decisao]
    return "\n".join(linhas)


if __name__ == "__main__":
    sys.stdout.buffer.write((relatorio(carregar()) + "\n").encode("utf-8"))
