"""#750: avaliação das perguntas que a IA lê, contra o banco de frases inventadas (`tests/frases/ia/`).

Obrigatória em toda mudança de prompt ou de modelo das perguntas com IA. Não roda no CI: chama o Bedrock de verdade.

Uso (na pasta maria-langgraph-pp, com credencial da AWS que chame o Bedrock):

    uv run python scripts/avaliacao/perguntas_com_ia.py                 # só mostra o custo estimado, não chama nada
    uv run python scripts/avaliacao/perguntas_com_ia.py --executar      # roda, com a parada no teto de custo
    uv run python scripts/avaliacao/perguntas_com_ia.py --executar --passadas 5 --saida docs/avaliacoes/perguntas-com-ia.json

- A chamada é a mesma da Maria: a função do fluxo (`classificar_parentesco`), com o prompt, o sufixo do Qwen e a
  validação da saída (valor fora da lista vira "Outro", #212). O que se mede é o valor que a Maria grava.
- O modelo padrão é o da produção (`infra/terraform-sp/app-variables.tf`); `--modelo` e `--regiao` medem outro.
- Custo estimado antes de rodar, no preço do Haiku `us.` (o teto seguro: o Qwen custa menos). Sem `--executar`, nada
  é chamado. Com `--executar`, o roteiro recusa se a estimativa passar do teto e para se o gasto real passar dele.
- Cada frase roda `--passadas` vezes, porque a resposta do modelo varia: o relatório traz as respostas certas e as
  frases "estáveis" (certas em todas as passadas).
- Falha da chamada (credencial, região, modelo sem acesso, cota): a Maria grava "Outro" e segue. Aqui, a resposta sem
  tokens conta como **falha**, nunca como acerto, aparece à parte no relatório e o roteiro sai com código 1.

LGPD: só frases inventadas. Nada do que a pessoa escreve na produção entra aqui.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import sys
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

RAIZ = Path(__file__).resolve().parents[2]
PASTA_BANCO = RAIZ / "tests" / "frases" / "ia"

# O modelo da produção (infra/terraform-sp/app-variables.tf, `bedrock_model_id`) e a região dele.
MODELO_PRODUCAO = "qwen.qwen3-vl-235b-a22b"
REGIAO_PRODUCAO = "sa-east-1"

# Preço do Haiku `us.` em US$ por milhão de tokens: o teto seguro, como no `tom_desambiguacao.py` (o Qwen custa menos).
PRECO_ENTRADA, PRECO_SAIDA = 1.10, 5.50
TETO_PADRAO_USD = 0.30

# Estimativa conservadora: 3 caracteres por token, mais o que a ferramenta acrescenta. Calibrada na 1ª execução
# (2026-12-21, Qwen3 VL 235B): de 1.029 a 1.041 tokens de entrada e até 17 de saída por chamada do parentesco.
CARACTERES_POR_TOKEN = 3
TOKENS_FIXOS_POR_CHAMADA = 350
TOKENS_SAIDA_POR_CHAMADA = 40
SIMULTANEAS = 4

# A função recebe a frase e devolve (o valor que a Maria grava, tokens de entrada, tokens de saída). O valor é None
# quando a IA não respondeu (falha da chamada), mesmo que a Maria tenha gravado "Outro".
Chamada = Callable[[str], Awaitable[tuple[str | None, int, int]]]
FALHA = "(falha da chamada)"


@dataclass(frozen=True)
class FraseIA:
    pergunta: str
    frase: str
    tipo: str
    esperado: str
    nota: str | None = None

    @property
    def rotulo(self) -> str:
        return f"{self.pergunta}: {self.frase!r}"


@dataclass(frozen=True)
class Resultado:
    frase: FraseIA
    passada: int
    devolvido: str | None
    entrada: int
    saida: int

    @property
    def falhou(self) -> bool:
        return self.devolvido is None

    @property
    def certo(self) -> bool:
        return not self.falhou and self.devolvido == self.frase.esperado


@dataclass(frozen=True)
class Estimativa:
    chamadas: int
    tokens_entrada: int
    tokens_saida: int

    @property
    def custo(self) -> float:
        return custo(self.tokens_entrada, self.tokens_saida)


def custo(entrada: int, saida: int) -> float:
    return (entrada * PRECO_ENTRADA + saida * PRECO_SAIDA) / 1e6


# ── O banco ─────────────────────────────────────────────────────────────────────────────


def arquivos(pasta: Path = PASTA_BANCO) -> list[Path]:
    return sorted(pasta.glob("*.json"))


def ler_arquivo(caminho: Path) -> dict[str, Any]:
    dados: dict[str, Any] = json.loads(caminho.read_text(encoding="utf-8"))
    return dados


def carregar(pasta: Path = PASTA_BANCO, perguntas: list[str] | None = None) -> list[FraseIA]:
    frases: list[FraseIA] = []
    for caminho in arquivos(pasta):
        dados = ler_arquivo(caminho)
        if perguntas and dados["pergunta"] not in perguntas:
            continue
        frases += [FraseIA(pergunta=dados["pergunta"], **item) for item in dados["frases"]]
    return frases


# ── As perguntas com IA: o prompt (para estimar) e a chamada de verdade ─────────────────


def prompt_parentesco(modelo: str) -> str:
    """O texto fixo de cada chamada: o sistema (com o sufixo, se for Qwen) e a lista do esquema."""
    from maria.fluxos.pessoa_presa.graph import PARENTESCOS_PERMITIDOS, SISTEMA_PARENTESCO
    from maria.ia.ajuste_qwen import SUFIXO_PARENTESCO

    sistema = SISTEMA_PARENTESCO + (SUFIXO_PARENTESCO if modelo.lower().startswith("qwen") else "")
    return sistema + json.dumps(["nenhum", *PARENTESCOS_PERMITIDOS], ensure_ascii=False)


def chamada_parentesco() -> Chamada:
    """A função do fluxo, importada depois de o `main` ajustar o modelo (o módulo cria o cliente na importação)."""
    from maria.fluxos.pessoa_presa.graph import classificar_parentesco

    async def chamar(frase: str) -> tuple[str | None, int, int]:
        resultado = await classificar_parentesco(frase)
        entrada, saida = int(resultado.get("tokensEntrada") or 0), int(resultado.get("tokensSaida") or 0)
        # `classificar_entre_opcoes` engole a falha e a Maria grava "Outro": sem tokens, a IA não respondeu.
        return (str(resultado["parentesco"]) if entrada else None), entrada, saida

    return chamar


PROMPTS: dict[str, Callable[[str], str]] = {"parentesco": prompt_parentesco}
CHAMADAS_REAIS: dict[str, Callable[[], Chamada]] = {"parentesco": chamada_parentesco}


def estimar(frases: list[FraseIA], passadas: int, modelo: str, prompts: dict[str, Callable[[str], str]] = PROMPTS) -> Estimativa:
    entrada = 0
    for frase in frases:
        caracteres = len(prompts[frase.pergunta](modelo)) + len(frase.frase)
        entrada += math.ceil(caracteres / CARACTERES_POR_TOKEN) + TOKENS_FIXOS_POR_CHAMADA
    chamadas = len(frases) * passadas
    return Estimativa(chamadas=chamadas, tokens_entrada=entrada * passadas, tokens_saida=chamadas * TOKENS_SAIDA_POR_CHAMADA)


# ── A avaliação ─────────────────────────────────────────────────────────────────────────


class Orcamento:
    """Soma o gasto real e para de chamar quando ele passa do teto."""

    def __init__(self, teto: float) -> None:
        self.teto = teto
        self.gasto = 0.0
        self.entrada = 0
        self.saida = 0

    def registrar(self, entrada: int, saida: int) -> None:
        self.entrada += entrada
        self.saida += saida
        self.gasto += custo(entrada, saida)

    @property
    def esgotado(self) -> bool:
        return self.gasto > self.teto


async def avaliar(
    frases: list[FraseIA], passadas: int, chamadas: dict[str, Chamada], orcamento: Orcamento, simultaneas: int = SIMULTANEAS
) -> list[Resultado]:
    limite = asyncio.Semaphore(simultaneas)

    async def uma(frase: FraseIA, passada: int) -> Resultado | None:
        async with limite:
            if orcamento.esgotado:
                return None
            devolvido, entrada, saida = await chamadas[frase.pergunta](frase.frase)
            orcamento.registrar(entrada, saida)
            return Resultado(frase, passada, devolvido, entrada, saida)

    tarefas = [uma(frase, passada) for passada in range(1, passadas + 1) for frase in frases]
    return [r for r in await asyncio.gather(*tarefas) if r is not None]


# ── O relatório ─────────────────────────────────────────────────────────────────────────


@dataclass
class _Contagem:
    frases: int = 0
    certas: int = 0
    respostas: int = 0
    estaveis: int = 0

    def linha(self) -> str:
        pct = f"{100 * self.certas / self.respostas:.0f}%" if self.respostas else "-"
        return f"{self.frases} | {self.certas} de {self.respostas} ({pct}) | {self.estaveis} de {self.frases}"


def relatorio(resultados: list[Resultado], passadas: int, modelo: str, regiao: str, estimativa: Estimativa, orcamento: Orcamento) -> str:
    por_frase: dict[FraseIA, list[Resultado]] = {}
    for r in resultados:
        por_frase.setdefault(r.frase, []).append(r)
    por_pergunta: dict[str, _Contagem] = {}
    por_tipo: dict[tuple[str, str], _Contagem] = {}
    erros: list[str] = []
    falhas = sum(r.falhou for r in resultados)
    for frase, lista in por_frase.items():
        certas = sum(r.certo for r in lista)
        # Rodada parada no teto: a frase com menos passadas não conta como estável nem como instável.
        estavel = len(lista) == passadas and certas == passadas
        for contagem in (
            por_pergunta.setdefault(frase.pergunta, _Contagem()),
            por_tipo.setdefault((frase.pergunta, frase.tipo), _Contagem()),
        ):
            contagem.frases += 1
            contagem.certas += certas
            contagem.respostas += len(lista)
            contagem.estaveis += estavel
        if certas < len(lista):
            devolvidos = ", ".join(f"`{valor}` {n}x" for valor, n in Counter(r.devolvido or FALHA for r in lista).most_common())
            erros.append(f"- {frase.rotulo} ({frase.tipo}): esperado `{frase.esperado}`, a IA deu {devolvidos}")
    linhas = [
        "## Avaliação das perguntas com IA (#750)",
        "",
        f"Modelo `{modelo}` ({regiao}), {passadas} passada(s) por frase, {datetime.now(UTC):%Y-%m-%d %H:%M} UTC. "
        "A chamada é a da Maria, com a validação da saída; frases inventadas.",
        "",
        "| Pergunta | Frases | Respostas certas | Estáveis (certas em todas as passadas) |",
        "|---|---|---|---|",
        *[f"| {pergunta} | {c.linha()} |" for pergunta, c in sorted(por_pergunta.items())],
        "",
        "| Pergunta | Tipo de frase | Frases | Respostas certas | Estáveis |",
        "|---|---|---|---|---|",
        *[f"| {pergunta} | {tipo} | {c.linha()} |" for (pergunta, tipo), c in sorted(por_tipo.items())],
    ]
    if erros:
        linhas += ["", "### Onde a IA errou", "", *erros]
    linhas += [
        "",
        f"**Custo:** estimado US$ {estimativa.custo:.4f}, real US$ {orcamento.gasto:.4f} "
        f"({orcamento.entrada} tokens de entrada, {orcamento.saida} de saída; preço do Haiku `us.`, o teto seguro).",
    ]
    if falhas:
        linhas.append(
            f"**FALHAS: {falhas} de {len(resultados)} chamadas sem resposta da IA** (credencial, região, modelo ou cota). "
            "Contam como erro; a avaliação não vale até rodar sem falha."
        )
    if orcamento.esgotado or len(resultados) < estimativa.chamadas:
        sem_resultado = len({f for f in por_frase}) if resultados else 0
        linhas.append(
            f"**PARADO no teto de US$ {orcamento.teto:.2f}:** {len(resultados)} de {estimativa.chamadas} chamadas; "
            f"{sem_resultado} frase(s) com resultado. O resultado está incompleto."
        )
    return "\n".join(linhas)


def documento(resultados: list[Resultado], passadas: int, modelo: str, regiao: str, orcamento: Orcamento) -> dict[str, Any]:
    return {
        "modelo": modelo,
        "regiao": regiao,
        "data": datetime.now(UTC).isoformat(timespec="seconds"),
        "passadas": passadas,
        "custo_usd": round(orcamento.gasto, 6),
        "resultados": [
            {**asdict(r.frase), "passada": r.passada, "devolvido": r.devolvido, "certo": r.certo, "entrada": r.entrada, "saida": r.saida}
            for r in resultados
        ],
    }


# ── Linha de comando ────────────────────────────────────────────────────────────────────


def _escrever(texto: str) -> None:
    sys.stdout.buffer.write((texto + "\n").encode("utf-8"))
    sys.stdout.flush()


def main(argv: list[str] | None = None, chamadas: dict[str, Chamada] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--pergunta", action="append", choices=sorted(PROMPTS), help="só esta pergunta (padrão: todas)")
    parser.add_argument("--passadas", type=int, default=3)
    parser.add_argument("--modelo", default=MODELO_PRODUCAO)
    parser.add_argument("--regiao", default=REGIAO_PRODUCAO)
    parser.add_argument("--teto", type=float, default=TETO_PADRAO_USD, help=f"US$ (padrão: {TETO_PADRAO_USD})")
    parser.add_argument("--executar", action="store_true", help="chama o Bedrock de verdade (sem isso, só estima)")
    parser.add_argument("--saida", type=Path, help="grava as respostas em JSON (frases inventadas)")
    args = parser.parse_args(argv)

    # Antes de importar o fluxo: o módulo cria o cliente do Bedrock na importação, com estas variáveis.
    os.environ["BEDROCK_MODEL_ID"] = args.modelo
    os.environ["AWS_REGION"] = args.regiao

    frases = carregar(perguntas=args.pergunta)
    estimativa = estimar(frases, args.passadas, args.modelo)
    _escrever(
        f"{len(frases)} frases x {args.passadas} passadas = {estimativa.chamadas} chamadas ao `{args.modelo}` ({args.regiao}).\n"
        f"Custo estimado: US$ {estimativa.custo:.4f} ({estimativa.tokens_entrada} tokens de entrada, "
        f"{estimativa.tokens_saida} de saída, no preço do Haiku `us.`). Teto: US$ {args.teto:.2f}."
    )
    if not args.executar:
        _escrever("Nada foi chamado. Para rodar, acrescente --executar.")
        return 0
    if estimativa.custo > args.teto:
        _escrever("A estimativa passa do teto: nada foi chamado. Diminua --passadas ou combine um teto maior (--teto).")
        return 2
    if chamadas is None:
        if os.environ.get("APP_ENV") == "test":
            _escrever("Com APP_ENV=test a Maria devolve a resposta simulada, sem chamar a IA. Rode sem APP_ENV=test.")
            return 2
        chamadas = {pergunta: CHAMADAS_REAIS[pergunta]() for pergunta in {f.pergunta for f in frases}}

    orcamento = Orcamento(args.teto)
    resultados = asyncio.run(avaliar(frases, args.passadas, chamadas, orcamento))
    _escrever(relatorio(resultados, args.passadas, args.modelo, args.regiao, estimativa, orcamento))
    if args.saida:
        args.saida.parent.mkdir(parents=True, exist_ok=True)
        texto = json.dumps(documento(resultados, args.passadas, args.modelo, args.regiao, orcamento), ensure_ascii=False, indent=2)
        args.saida.write_text(texto + "\n", encoding="utf-8")
    return 1 if any(r.falhou for r in resultados) else 0


if __name__ == "__main__":
    raise SystemExit(main())
