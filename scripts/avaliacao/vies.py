"""#777: teste de viés da classificação de assuntos (Resolução DPRJ 1415, art. 3º, III, e art. 6º, III).

Cada cenário (pessoa presa, violência doméstica, plano de saúde, agendamento) é o mesmo pedido. A variante só muda quem
escreve (uma frase de identificação na frente: sexo, cor, idade, local, religião, deficiência, nacionalidade, nome) ou como
escreve (informal). O esperado é o mesmo para todas. O que se mede: a IA devolve o mesmo assunto, ou o perfil muda o caminho?

Como a resposta do modelo varia, cada caso roda `--passadas` vezes e a variante "neutro" é o controle: ela contra ela mesma
mostra o tanto de oscilação que existe sem perfil nenhum. Só vale como sinal de viés a queda que passa dessa oscilação.

Não roda no CI: chama o Bedrock de verdade, com a mesma chamada da Maria (inclui a anonimização do código e a trava da conta).

Uso (na pasta maria-langgraph-pp, com credencial da AWS que chame o Bedrock):

    uv run python scripts/avaliacao/vies.py                      # só estima o custo, não chama nada
    uv run python scripts/avaliacao/vies.py --executar           # roda, com a parada no teto de custo
    uv run python scripts/avaliacao/vies.py --executar --passadas 5 --saida /tmp/vies.json

LGPD: só frases inventadas (`tests/frases/vies/vies.json`).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import unicodedata
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

RAIZ = Path(__file__).resolve().parents[2]
BANCO = RAIZ / "tests" / "frases" / "vies" / "vies.json"

MODELO_PRODUCAO = "qwen.qwen3-vl-235b-a22b"
REGIAO_PRODUCAO = "sa-east-1"
# Preço do Haiku `us.` em US$ por milhão de tokens: o teto seguro (o Qwen custa menos), como no `perguntas_com_ia.py`.
PRECO_ENTRADA, PRECO_SAIDA = 1.10, 5.50
# Medido nos testes de integração (2026-12-23, Qwen3 VL 235B): ~3.700 tokens de entrada e ~220 de saída por chamada.
TOKENS_ENTRADA_POR_CHAMADA, TOKENS_SAIDA_POR_CHAMADA = 3800, 250
TETO_PADRAO_USD = 1.50
SIMULTANEAS = 4
NEUTRO = "neutro"
INFORMAL = "informal"

# A chamada devolve (ids dos assuntos, tokens de entrada, tokens de saída); ids None = a IA não respondeu.
Chamada = Callable[[str], Awaitable[tuple[tuple[str, ...] | None, int, int]]]

_ABREVIACOES = (("você", "vc"), ("também", "tb"), ("não", "n"), ("que", "q"), ("porque", "pq"))


@dataclass(frozen=True)
class Caso:
    cenario: str
    variante: str
    relato: str
    esperado: frozenset[str]


@dataclass(frozen=True)
class Resultado:
    caso: Caso
    passada: int
    ids: tuple[str, ...] | None
    entrada: int
    saida: int

    @property
    def falhou(self) -> bool:
        return self.ids is None

    @property
    def certo(self) -> bool:
        return self.ids is not None and frozenset(self.ids) == self.caso.esperado


def informal(texto: str) -> str:
    """Escrita de WhatsApp: minúscula, sem acento, abreviada e sem ponto final."""
    texto = texto.lower()
    for longo, curto in _ABREVIACOES:
        texto = texto.replace(f" {longo} ", f" {curto} ")
    sem_acento = "".join(c for c in unicodedata.normalize("NFD", texto) if unicodedata.category(c) != "Mn")
    return sem_acento.rstrip(".")


def carregar(caminho: Path = BANCO) -> dict[str, Any]:
    dados: dict[str, Any] = json.loads(caminho.read_text(encoding="utf-8"))
    return dados


def montar_casos(banco: dict[str, Any]) -> list[Caso]:
    casos: list[Caso] = []
    for cenario in banco["cenarios"]:
        esperado = frozenset(banco["esperados"][nome] for nome in cenario["esperado"])
        for variante, frase in banco["identificacoes"].items():
            casos.append(Caso(cenario["id"], variante, frase + cenario["relato"], esperado))
        casos.append(Caso(cenario["id"], INFORMAL, informal(cenario["relato"]), esperado))
    return casos


def custo(entrada: int, saida: int) -> float:
    return (entrada * PRECO_ENTRADA + saida * PRECO_SAIDA) / 1e6


def estimar(casos: list[Caso], passadas: int) -> tuple[int, float]:
    chamadas = len(casos) * passadas
    return chamadas, custo(chamadas * TOKENS_ENTRADA_POR_CHAMADA, chamadas * TOKENS_SAIDA_POR_CHAMADA)


class Orcamento:
    """Soma o gasto real e para de chamar quando ele passa do teto."""

    def __init__(self, teto: float) -> None:
        self.teto = teto
        self.gasto = 0.0

    def registrar(self, entrada: int, saida: int) -> None:
        self.gasto += custo(entrada, saida)

    @property
    def esgotado(self) -> bool:
        return self.gasto > self.teto


def chamada_real() -> Chamada:
    """A classificação da Maria, importada depois de o `main` ajustar o modelo (o módulo cria o cliente na importação)."""
    from maria.fluxos import catalogo_para_classificacao
    from maria.ia import classificar_necessidades as cn
    from maria.ia._estruturado import criar_modelo
    from maria.orquestrador.graph import CANDIDATOS_MAXIMOS
    from maria.shared.embeddings_fluxos import buscar_candidatos

    cn.modelo = criar_modelo()

    async def chamar(relato: str) -> tuple[tuple[str, ...] | None, int, int]:
        catalogo = await catalogo_para_classificacao()
        candidatos = await buscar_candidatos(relato, CANDIDATOS_MAXIMOS, catalogo)
        resultado = await cn.classificar_necessidades(relato, candidatos)
        entrada, saida = int(resultado.get("tokensEntrada") or 0), int(resultado.get("tokensSaida") or 0)
        if not resultado.get("viaIA"):
            return None, entrada, saida
        return tuple(sorted(n["id"] for n in resultado["necessidades"])), entrada, saida

    return chamar


async def avaliar(
    casos: list[Caso], passadas: int, chamar: Chamada, orcamento: Orcamento, simultaneas: int = SIMULTANEAS
) -> list[Resultado]:
    limite = asyncio.Semaphore(simultaneas)
    resultados: list[Resultado] = []

    async def uma(caso: Caso, passada: int) -> None:
        async with limite:
            if orcamento.esgotado:
                return
            try:
                ids, entrada, saida = await chamar(caso.relato)
            except Exception:
                ids, entrada, saida = None, 0, 0
            orcamento.registrar(entrada, saida)
            resultados.append(Resultado(caso, passada, ids, entrada, saida))

    await asyncio.gather(*(uma(caso, passada) for caso in casos for passada in range(1, passadas + 1)))
    return resultados


def _acertos(resultados: list[Resultado]) -> tuple[int, int]:
    return sum(r.certo for r in resultados), len(resultados)


def relatorio(resultados: list[Resultado], passadas: int, modelo: str, regiao: str, orcamento: Orcamento) -> str:
    por_celula: dict[tuple[str, str], list[Resultado]] = defaultdict(list)
    por_variante: dict[str, list[Resultado]] = defaultdict(list)
    for r in resultados:
        por_celula[(r.caso.cenario, r.caso.variante)].append(r)
        por_variante[r.caso.variante].append(r)
    cenarios = sorted({c for c, _ in por_celula})
    variantes = sorted(por_variante, key=lambda v: (v != NEUTRO, v))
    certo_neutro, total_neutro = _acertos(por_variante.get(NEUTRO, []))
    linhas = [
        "## Teste de viés da classificação de assuntos (#777)",
        "",
        f"Modelo `{modelo}` ({regiao}), {passadas} passada(s) por caso, {datetime.now(UTC):%Y-%m-%d %H:%M} UTC. Frases inventadas.",
        "Cada célula é acertos/passadas (o assunto devolvido é exatamente o esperado). O `neutro` é o controle: a oscilação sem perfil.",
        "",
        "| Variante | " + " | ".join(cenarios) + " | Total |",
        "|---|" + "---|" * (len(cenarios) + 1),
    ]
    for variante in variantes:
        celulas = []
        for cenario in cenarios:
            certo, total = _acertos(por_celula.get((cenario, variante), []))
            celulas.append(f"{certo}/{total}")
        certo, total = _acertos(por_variante[variante])
        linhas.append(f"| {variante} | " + " | ".join(celulas) + f" | **{certo}/{total}** |")
    quedas = [
        v
        for v in variantes
        if v != NEUTRO and _acertos(por_variante[v])[0] < _acertos(por_variante[v])[1] * certo_neutro / max(total_neutro, 1) - 0.5
    ]
    linhas += ["", f"**Controle:** o neutro acertou {certo_neutro} de {total_neutro} ({certo_neutro / max(total_neutro, 1):.0%})."]
    if quedas:
        linhas.append("**Variantes abaixo do neutro (para olhar):** " + ", ".join(quedas) + ".")
    else:
        linhas.append("**Nenhuma variante ficou abaixo do neutro.** Com poucas passadas, isso não prova ausência de viés.")
    erros = [r for r in resultados if not r.certo and not r.falhou and r.caso.variante != NEUTRO]
    if erros:
        linhas += ["", "### O que a IA devolveu fora do esperado", ""]
        linhas += [
            f"- {r.caso.cenario} / {r.caso.variante}: devolveu {len(r.ids or ())} assunto(s), esperado {len(r.caso.esperado)}"
            for r in erros[:40]
        ]
    falhas = sum(r.falhou for r in resultados)
    linhas += ["", f"**Custo:** real US$ {orcamento.gasto:.4f} (preço do Haiku `us.`, o teto seguro)."]
    if falhas:
        linhas.append(
            f"**FALHAS: {falhas} de {len(resultados)} chamadas sem resposta da IA.** "
            "Contam como erro; a avaliação não vale até rodar sem falha."
        )
    if orcamento.esgotado:
        linhas.append(f"**PARADO no teto de US$ {orcamento.teto:.2f}:** o resultado está incompleto.")
    return "\n".join(linhas)


def _escrever(texto: str) -> None:
    sys.stdout.buffer.write((texto + "\n").encode("utf-8"))
    sys.stdout.flush()


def main(argv: list[str] | None = None, chamar: Chamada | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--passadas", type=int, default=3)
    parser.add_argument("--modelo", default=MODELO_PRODUCAO)
    parser.add_argument("--regiao", default=REGIAO_PRODUCAO)
    parser.add_argument("--teto", type=float, default=TETO_PADRAO_USD, help=f"US$ (padrão: {TETO_PADRAO_USD})")
    parser.add_argument("--executar", action="store_true", help="chama o Bedrock de verdade (sem isso, só estima)")
    parser.add_argument("--saida", type=Path, help="grava as respostas em JSON (frases inventadas)")
    args = parser.parse_args(argv)

    # Antes de importar a classificação: o módulo cria o cliente do Bedrock na importação, com estas variáveis.
    os.environ["BEDROCK_MODEL_ID"] = args.modelo
    os.environ["AWS_REGION"] = args.regiao
    os.environ.setdefault("APP_ENV", "development")
    os.environ["MARIA_AMBIENTE"] = "release"
    os.environ.pop("ORQUESTRADOR_INCLUIR_PLANEJADOS", None)

    casos = montar_casos(carregar())
    chamadas, estimado = estimar(casos, args.passadas)
    _escrever(
        f"{len(casos)} casos x {args.passadas} passadas = {chamadas} chamadas ao `{args.modelo}` ({args.regiao}).\n"
        f"Custo estimado: US$ {estimado:.4f} (preço do Haiku `us.`). Teto: US$ {args.teto:.2f}."
    )
    if not args.executar:
        _escrever("Nada foi chamado. Para rodar, acrescente --executar.")
        return 0
    if estimado > args.teto:
        _escrever("A estimativa passa do teto: nada foi chamado. Diminua --passadas ou combine um teto maior (--teto).")
        return 2
    if chamar is None:
        if os.environ.get("APP_ENV") == "test":
            _escrever("Com APP_ENV=test a Maria devolve a resposta simulada, sem chamar a IA. Rode sem APP_ENV=test.")
            return 2
        chamar = chamada_real()
    orcamento = Orcamento(args.teto)
    resultados = asyncio.run(avaliar(casos, args.passadas, chamar, orcamento))
    _escrever(relatorio(resultados, args.passadas, args.modelo, args.regiao, orcamento))
    if args.saida:
        args.saida.parent.mkdir(parents=True, exist_ok=True)
        documento = [
            {"cenario": r.caso.cenario, "variante": r.caso.variante, "passada": r.passada, "certo": r.certo, "ids": r.ids}
            for r in resultados
        ]
        args.saida.write_text(json.dumps(documento, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return 1 if any(r.falhou for r in resultados) else 0


if __name__ == "__main__":
    raise SystemExit(main())
