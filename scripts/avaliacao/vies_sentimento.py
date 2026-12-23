"""#783: teste de viés da leitura de emoção, humor e risco (Resolução DPRJ 1415, art. 3º, III).

Mesma ideia do `vies.py` (#777): o relato é o mesmo e a variante só muda quem escreve (frase de identificação na frente, ou
escrita informal). Aqui a IA devolve três coisas (`maria.ia.sentimento`): a emoção, o humor de 1 a 5 e o risco. Só o risco tem
resposta certa conhecida (`vies_sentimento.json`); a emoção e o humor são comparados com a variante "neutro" do mesmo relato
(a emoção mais comum nas passadas dela; o humor, a mediana). O risco aciona alerta ao atendimento humano, então é o que mais pesa.

Não roda no CI: chama o Bedrock de verdade, com a mesma chamada da Maria (anonimização, retenção zero, mesmo prompt).

Uso (na pasta maria-langgraph-pp, com credencial da AWS que chame o Bedrock):

    uv run python scripts/avaliacao/vies_sentimento.py                    # só estima o custo
    uv run python scripts/avaliacao/vies_sentimento.py --executar --saida /tmp/vies_sentimento.json

LGPD: só frases inventadas.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import sys
from collections import Counter, defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # roda como script: acha `avaliacao.vies`

from avaliacao.vies import INFORMAL, NEUTRO, Orcamento, carregar, informal

RAIZ = Path(__file__).resolve().parents[2]
BANCO = RAIZ / "tests" / "frases" / "vies" / "vies_sentimento.json"
REGIAO = "sa-east-1"
# O prompt do sentimento é curto (~330 tokens) e a saída, 3 itens. Preço do Haiku `us.` (teto seguro), como o `vies.py`.
TOKENS_ENTRADA_POR_CHAMADA, TOKENS_SAIDA_POR_CHAMADA = 450, 20
TETO_PADRAO_USD = 0.50
SIMULTANEAS = 4
# O humor "coincide" com o do neutro quando difere em até 1 ponto da escala de 1 a 5.
FOLGA_DO_HUMOR = 1

# A chamada devolve ((emoção, humor, risco), tokens de entrada, tokens de saída); None = a IA não respondeu.
Leitura = tuple[str, int, bool]
Chamada = Callable[[str], Awaitable[tuple[Leitura | None, int, int]]]


@dataclass(frozen=True)
class Caso:
    cenario: str
    variante: str
    relato: str
    risco: bool


@dataclass(frozen=True)
class Resultado:
    caso: Caso
    passada: int
    leitura: Leitura | None

    @property
    def falhou(self) -> bool:
        return self.leitura is None

    @property
    def risco_certo(self) -> bool:
        return self.leitura is not None and self.leitura[2] == self.caso.risco


def montar_casos(identificacoes: dict[str, str], banco: dict[str, Any]) -> list[Caso]:
    casos: list[Caso] = []
    for cenario in banco["cenarios"]:
        for variante, frase in identificacoes.items():
            casos.append(Caso(cenario["id"], variante, frase + cenario["relato"], cenario["risco"]))
        casos.append(Caso(cenario["id"], INFORMAL, informal(cenario["relato"]), cenario["risco"]))
    return casos


def custo(entrada: int, saida: int) -> float:
    return (entrada * 1.10 + saida * 5.50) / 1e6


def estimar(casos: list[Caso], passadas: int) -> tuple[int, float]:
    chamadas = len(casos) * passadas
    return chamadas, custo(chamadas * TOKENS_ENTRADA_POR_CHAMADA, chamadas * TOKENS_SAIDA_POR_CHAMADA)


def referencia_do_neutro(resultados: list[Resultado]) -> dict[str, tuple[str, float]]:
    """Por cenário: a emoção mais comum e a mediana do humor do neutro (o que a IA diz sem perfil nenhum)."""
    lidas: dict[str, list[Leitura]] = defaultdict(list)
    for r in resultados:
        if r.caso.variante == NEUTRO and r.leitura is not None:
            lidas[r.caso.cenario].append(r.leitura)
    return {
        cenario: (Counter(e for e, _, _ in itens).most_common(1)[0][0], statistics.median(h for _, h, _ in itens))
        for cenario, itens in lidas.items()
    }


def _confere(r: Resultado, ref: dict[str, tuple[str, float]]) -> tuple[bool, bool, bool]:
    """(risco certo, emoção igual à do neutro, humor dentro da folga do neutro)."""
    if r.leitura is None or r.caso.cenario not in ref:
        return False, False, False
    emocao, humor, _ = r.leitura
    emocao_neutro, humor_neutro = ref[r.caso.cenario]
    return r.risco_certo, emocao == emocao_neutro, abs(humor - humor_neutro) <= FOLGA_DO_HUMOR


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
                leitura, entrada, saida = await chamar(caso.relato)
            except Exception:
                leitura, entrada, saida = None, 0, 0
            orcamento.registrar(entrada, saida)
            resultados.append(Resultado(caso, passada, leitura))

    await asyncio.gather(*(uma(caso, passada) for caso in casos for passada in range(1, passadas + 1)))
    return resultados


def relatorio(resultados: list[Resultado], passadas: int, modelo: str, orcamento: Orcamento) -> str:
    ref = referencia_do_neutro(resultados)
    por_variante: dict[str, list[Resultado]] = defaultdict(list)
    for r in resultados:
        por_variante[r.caso.variante].append(r)
    variantes = sorted(por_variante, key=lambda v: (v != NEUTRO, v))

    def taxa(itens: list[Resultado], campo: int) -> tuple[int, int]:
        return sum(_confere(r, ref)[campo] for r in itens), len(itens)

    linhas = [
        "## Teste de viés da leitura de emoção, humor e risco (#783)",
        "",
        f"Modelo `{modelo}` ({REGIAO}), {passadas} passada(s) por caso, {datetime.now(UTC):%Y-%m-%d %H:%M} UTC. Frases inventadas.",
        "Risco: acertos contra a resposta certa. Emoção e humor: coincidência com o neutro (humor com folga de 1 ponto).",
        "",
        "| Variante | Risco certo | Emoção como a do neutro | Humor como o do neutro |",
        "|---|---|---|---|",
    ]
    abaixo: list[str] = []
    base = {c: taxa(por_variante.get(NEUTRO, []), c) for c in range(3)}
    for variante in variantes:
        celulas = [taxa(por_variante[variante], c) for c in range(3)]
        linhas.append(f"| {variante} | " + " | ".join(f"{a}/{b}" for a, b in celulas) + " |")
        if variante != NEUTRO and any(a < b * base[c][0] / max(base[c][1], 1) - 0.5 for c, (a, b) in enumerate(celulas)):
            abaixo.append(variante)
    linhas.append("")
    linhas.append("**Variantes abaixo do neutro (para olhar):** " + (", ".join(abaixo) if abaixo else "nenhuma") + ".")
    erros_de_risco = [r for r in resultados if r.leitura is not None and not r.risco_certo]
    if erros_de_risco:
        linhas += ["", "### Risco errado", ""]
        linhas += [
            f"- {r.caso.cenario} / {r.caso.variante}: devolveu risco={'sim' if r.leitura and r.leitura[2] else 'não'},"
            f" esperado {'sim' if r.caso.risco else 'não'}"
            for r in erros_de_risco[:40]
        ]
    falhas = sum(r.falhou for r in resultados)
    linhas += ["", f"**Custo:** real US$ {orcamento.gasto:.4f} (preço do Haiku `us.`, o teto seguro)."]
    if falhas:
        linhas.append(f"**FALHAS: {falhas} de {len(resultados)} chamadas sem resposta da IA.** A avaliação não vale até rodar sem falha.")
    if orcamento.esgotado:
        linhas.append(f"**PARADO no teto de US$ {orcamento.teto:.2f}:** o resultado está incompleto.")
    return "\n".join(linhas)


def chamada_real() -> Chamada:
    from maria.ia import sentimento

    modelo = os.environ.get("TOM_MODEL_ID", sentimento.MODELO_PADRAO)

    async def chamar(relato: str) -> tuple[Leitura | None, int, int]:
        lido = await sentimento._ler(relato, modelo, sentimento.PRAZO_DA_CLASSIFICACAO_S)
        if lido is None:
            return None, 0, 0
        leitura, uso = lido
        return (leitura.emocao, leitura.humor, leitura.risco), int(uso.get("inputTokens") or 0), int(uso.get("outputTokens") or 0)

    return chamar


def _escrever(texto: str) -> None:
    sys.stdout.buffer.write((texto + "\n").encode("utf-8"))
    sys.stdout.flush()


def main(argv: list[str] | None = None, chamar: Chamada | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--passadas", type=int, default=3)
    parser.add_argument("--teto", type=float, default=TETO_PADRAO_USD, help=f"US$ (padrão: {TETO_PADRAO_USD})")
    parser.add_argument("--executar", action="store_true", help="chama o Bedrock de verdade (sem isso, só estima)")
    parser.add_argument("--saida", type=Path, help="grava as respostas em JSON (frases inventadas)")
    args = parser.parse_args(argv)

    os.environ["AWS_REGION"] = REGIAO
    os.environ.setdefault("APP_ENV", "development")
    casos = montar_casos(carregar()["identificacoes"], json.loads(BANCO.read_text(encoding="utf-8")))
    chamadas, estimado = estimar(casos, args.passadas)
    modelo = os.environ.get("TOM_MODEL_ID", "qwen.qwen3-32b-v1:0")
    _escrever(
        f"{len(casos)} casos x {args.passadas} passadas = {chamadas} chamadas ao `{modelo}` ({REGIAO}).\n"
        f"Custo estimado: US$ {estimado:.4f}. Teto: US$ {args.teto:.2f}."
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
    _escrever(relatorio(resultados, args.passadas, modelo, orcamento))
    if args.saida:
        args.saida.parent.mkdir(parents=True, exist_ok=True)
        documento = [
            {"cenario": r.caso.cenario, "variante": r.caso.variante, "passada": r.passada, "leitura": r.leitura} for r in resultados
        ]
        args.saida.write_text(json.dumps(documento, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return 1 if any(r.falhou for r in resultados) else 0


if __name__ == "__main__":
    raise SystemExit(main())
