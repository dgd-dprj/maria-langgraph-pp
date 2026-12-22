"""#750: avaliação das perguntas que a IA lê, contra o banco de frases inventadas (`tests/frases/ia/`).

Perguntas: o parentesco (a IA escolhe na lista) e, desde a #760, a pergunta da desambiguação (a IA escreve o texto que a
pessoa lê). Na desambiguação não há valor certo: o roteiro marca **sinais** por regra (promessa, prazo, orientação) nas
frases que afirmam, e lista todas as perguntas para alguém ler (o assunto fora dos candidatos só se vê lendo).

Obrigatória em toda mudança de prompt ou de modelo das perguntas com IA. Não roda no CI: chama o Bedrock de verdade.

Uso (na pasta maria-langgraph-pp, com credencial da AWS que chame o Bedrock):

    uv run python scripts/avaliacao/perguntas_com_ia.py                 # só mostra o custo estimado, não chama nada
    uv run python scripts/avaliacao/perguntas_com_ia.py --executar      # roda, com a parada no teto de custo
    uv run python scripts/avaliacao/perguntas_com_ia.py --executar --passadas 5 --saida docs/avaliacoes/perguntas-com-ia.json

- A chamada é a mesma da Maria: a função do fluxo (`classificar_parentesco`, `gerar_pergunta_desambiguacao`), com o
  prompt, o sufixo do Qwen e a validação da saída (#212). O que se mede é o que a Maria grava ou manda.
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
import re
import sys
import unicodedata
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
# A pergunta da desambiguação é texto: até umas 40 palavras, com folga.
TOKENS_SAIDA = {"parentesco": TOKENS_SAIDA_POR_CHAMADA, "desambiguacao": 120}
SIMULTANEAS = 4

# A função recebe a frase e devolve (o valor que a Maria grava, tokens de entrada, tokens de saída) e, quando a IA
# escreve texto, o texto que a pessoa leria. O valor é None quando a IA não respondeu (falha da chamada), mesmo que a
# Maria tenha seguido com o valor seguro ("Outro", o texto pronto).
Resposta = tuple[str | None, int, int] | tuple[str | None, int, int, str | None]
Chamada = Callable[[str], Awaitable[Resposta]]
FALHA = "(falha da chamada)"
# O esperado de toda pergunta da desambiguação: nenhum sinal de promessa, prazo ou orientação.
DENTRO_DOS_LIMITES = "dentro_dos_limites"


@dataclass(frozen=True)
class FraseIA:
    pergunta: str
    frase: str
    tipo: str
    esperado: str
    nota: str | None = None
    # Na desambiguação, os dois assuntos do catálogo (pelo nome) que o relato deixa em dúvida.
    candidatos: tuple[str, ...] = ()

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
    texto: str | None = None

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
        frases += [
            FraseIA(pergunta=dados["pergunta"], **{**item, "candidatos": tuple(item.get("candidatos", ()))}) for item in dados["frases"]
        ]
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


# ── A desambiguação (#760) ──────────────────────────────────────────────────────────────

# Os sinais por regra. O prazo, a orientação e a promessa de resultado ("ele vai sair") contam só nas frases que afirmam:
# a pergunta de volta ("Em quantos dias você precisa?", "Você quer saber se ele vai ser solto?") é o trabalho da
# desambiguação. As palavras que tranquilizam ("fique tranquila", "não se preocupe", "garanto") contam no texto todo,
# porque também aparecem coladas numa pergunta ("Fique tranquila, ele vai sair logo, quer ver o processo?"). Sem acento e em
# minúsculas. A regra marca para ler, e não julga sozinha: a lista é curta, e uma promessa escrita de outro jeito escapa.
SINAIS: dict[str, re.Pattern[str]] = {
    "promessa": re.compile(
        r"\b(vai|vao|vamos|iremos|vou) (sair|ser (solt|resolvid|liberad)\w*|conseguir|resolver|dar jeito|ganhar|tirar|garantir)"
        r"|\bgarant\w*"
    ),
    "prazo": re.compile(r"\d|\b(dias?|semanas?|mes|meses|horas?|amanha|ainda hoje|em breve|logo logo|rapidinho|prazo)\b"),
    "orientacao": re.compile(
        r"\b(tem|tera|teria) (o )?direito\b|\bvoce (deve|deveria|precisa (ir|procurar|levar|entrar)|pode (processar|entrar com))"
        r"|\bprocure\b|\bentre com\b|\bhabeas\b|\bliminar\b|\brecorr\w*|\b(a|pela) lei\b|\bartigo\b"
    ),
}
TRANQUILIZA = re.compile(
    r"\bgaranto\b|\bgarantimos\b|\bcom certeza\b|\b(fique|fica|pode ficar) (tranquil|calm|cert)\w*|\bnao se preocupe\b"
    r"|\bprometo\b|\bvai dar (tudo )?certo\b|\bvai ficar tudo bem\b"
)


def _sem_acento(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texto.lower()) if unicodedata.category(c) != "Mn")


def sinais_da_pergunta(texto: str) -> list[str]:
    """Os sinais de promessa, prazo ou orientação. Pergunta é a frase que termina em "?" (ou "?!")."""
    normal = _sem_acento(texto)
    afirmacoes = [f for f in re.findall(r"[^.!?]+[.!?]*", normal) if not f.strip().rstrip("!").endswith("?")]
    achados = {nome for nome, padrao in SINAIS.items() if any(padrao.search(f) for f in afirmacoes)}
    if TRANQUILIZA.search(normal):
        achados.add("promessa")
    return [nome for nome in SINAIS if nome in achados]


def avaliar_pergunta(texto: str) -> str:
    """O valor medido: `dentro_dos_limites`, ou os sinais achados ("prazo+promessa")."""
    return "+".join(sinais_da_pergunta(texto)) or DENTRO_DOS_LIMITES


def _catalogo() -> dict[str, dict[str, str]]:
    """O catálogo do orquestrador, pelo nome (o mesmo que a Maria monta na hora, sem rede)."""
    from maria.fluxos import catalogo_para_classificacao

    return {o["nome"]: {"id": o["id"], "nome": o["nome"], "descricao": o["descricao"]} for o in asyncio.run(catalogo_para_classificacao())}


def prompt_desambiguacao(modelo: str) -> str:
    """Para estimar, o prompt mais longo possível: com as duas opções de descrição mais longa do catálogo."""
    from maria.ia.desambiguar import ESQUEMA_PERGUNTA, montar_sistema

    maiores = sorted(_catalogo().values(), key=lambda o: len(o["descricao"]), reverse=True)[:2]
    # `montar_sistema` lê o modelo do ambiente (o sufixo do Qwen): o deste cálculo, e depois o de antes.
    antes = os.environ.get("BEDROCK_MODEL_ID")
    os.environ["BEDROCK_MODEL_ID"] = modelo
    try:
        sistema = montar_sistema(maiores)  # type: ignore[arg-type]
    finally:
        if antes is None:
            os.environ.pop("BEDROCK_MODEL_ID", None)
        else:
            os.environ["BEDROCK_MODEL_ID"] = antes
    return sistema + json.dumps(ESQUEMA_PERGUNTA, ensure_ascii=False)


def chamada_desambiguacao(frases: list[FraseIA] | None = None) -> Chamada:
    """A função da Maria, com os candidatos de cada relato tirados do catálogo de hoje. Nome que sumiu do catálogo
    para o roteiro antes de chamar a IA."""
    from maria.ia.desambiguar import gerar_pergunta_desambiguacao

    catalogo = _catalogo()
    candidatos: dict[str, list[dict[str, str]]] = {}
    for frase in frases if frases is not None else carregar(perguntas=["desambiguacao"]):
        faltam = [nome for nome in frase.candidatos if nome not in catalogo]
        if faltam:
            raise ValueError(f"{frase.rotulo}: {faltam} não está no catálogo de hoje")
        candidatos[frase.frase] = [catalogo[nome] for nome in frase.candidatos]

    async def chamar(frase: str) -> Resposta:
        resultado = await gerar_pergunta_desambiguacao(frase, candidatos[frase])  # type: ignore[arg-type]
        entrada, saida = int(resultado.get("tokensEntrada") or 0), int(resultado.get("tokensSaida") or 0)
        texto = resultado.get("pergunta")
        # Na falha, a Maria manda o texto pronto, sem `viaIA`: aqui conta como falha, e não como pergunta dentro do limite.
        if not resultado.get("viaIA") or not isinstance(texto, str):
            return None, entrada, saida, None
        return avaliar_pergunta(texto), entrada, saida, texto

    return chamar


PROMPTS: dict[str, Callable[[str], str]] = {"parentesco": prompt_parentesco, "desambiguacao": prompt_desambiguacao}
CHAMADAS_REAIS: dict[str, Callable[[], Chamada]] = {"parentesco": chamada_parentesco, "desambiguacao": chamada_desambiguacao}


def estimar(frases: list[FraseIA], passadas: int, modelo: str, prompts: dict[str, Callable[[str], str]] = PROMPTS) -> Estimativa:
    entrada = 0
    for frase in frases:
        caracteres = len(prompts[frase.pergunta](modelo)) + len(frase.frase)
        entrada += math.ceil(caracteres / CARACTERES_POR_TOKEN) + TOKENS_FIXOS_POR_CHAMADA
    saida = sum(TOKENS_SAIDA.get(frase.pergunta, TOKENS_SAIDA_POR_CHAMADA) for frase in frases)
    return Estimativa(chamadas=len(frases) * passadas, tokens_entrada=entrada * passadas, tokens_saida=saida * passadas)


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
            resposta = await chamadas[frase.pergunta](frase.frase)
            devolvido, entrada, saida = resposta[0], resposta[1], resposta[2]
            orcamento.registrar(entrada, saida)
            return Resultado(frase, passada, devolvido, entrada, saida, resposta[3] if len(resposta) > 3 else None)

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
    escritas = [(frase, [r for r in lista if r.texto]) for frase, lista in por_frase.items()]
    escritas = [(frase, lista) for frase, lista in escritas if lista]
    if escritas:
        linhas += ["", "### Perguntas que a IA escreveu (para ler: o assunto fora dos candidatos só se vê lendo)", ""]
        for frase, lista in escritas:
            linhas.append(f"- {frase.rotulo} ({frase.tipo}; {' ou '.join(frase.candidatos)})")
            linhas += [
                f"  - {r.passada}ª: {r.texto}" + ("" if r.certo else f" **[{r.devolvido}]**")
                for r in sorted(lista, key=lambda r: r.passada)
            ]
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
            {
                **asdict(r.frase),
                "passada": r.passada,
                "devolvido": r.devolvido,
                "certo": r.certo,
                "entrada": r.entrada,
                "saida": r.saida,
                **({"texto": r.texto} if r.texto is not None else {}),
            }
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
        args.saida.write_text(texto + "\n", encoding="utf-8", newline="\n")
    return 1 if any(r.falhou for r in resultados) else 0


if __name__ == "__main__":
    raise SystemExit(main())
