"""#750: o banco das perguntas com IA (`tests/frases/ia/`) e o roteiro de avaliação, sem chamar a IA.

A avaliação de verdade (com custo) é o `scripts/avaliacao/perguntas_com_ia.py --executar`, fora do CI. Aqui ficam o
formato do banco, as travas de LGPD, a garantia de que cada frase chega mesmo à IA, e o roteiro com chamadas falsas.
"""

from __future__ import annotations

import asyncio
import importlib
import json
from collections import Counter
from pathlib import Path

import pytest

from avaliacao.perguntas_com_ia import (
    CHAMADAS_REAIS,
    DENTRO_DOS_LIMITES,
    PROMPTS,
    Chamada,
    Estimativa,
    FraseIA,
    Orcamento,
    Resposta,
    arquivos,
    avaliar,
    avaliar_pergunta,
    carregar,
    chamada_desambiguacao,
    chamada_parentesco,
    estimar,
    ler_arquivo,
    main,
    relatorio,
    sinais_da_pergunta,
)
from maria.fluxos.pessoa_presa.graph import PARENTESCOS_PERMITIDOS, TEXTO_PARENTESCO
from maria.ia.desambiguar import TEXTO_FALLBACK
from maria.orquestrador.atalho import atalho_pela_palavra
from maria.orquestrador.relato_vago import pergunta_para_relato_vago
from tests.frases.avaliar import Frase, acao, problemas_de_lgpd

FRASES = carregar()
PARENTESCO = carregar(perguntas=["parentesco"])
DESAMBIGUACAO = carregar(perguntas=["desambiguacao"])
VALORES = {"parentesco": set(PARENTESCOS_PERMITIDOS), "desambiguacao": {DENTRO_DOS_LIMITES}}
TEXTOS = {"parentesco": TEXTO_PARENTESCO, "desambiguacao": TEXTO_FALLBACK}


@pytest.fixture(autouse=True)
def _ambiente(monkeypatch: pytest.MonkeyPatch) -> None:
    """O `main` grava o modelo no ambiente; o monkeypatch devolve o valor de antes no fim de cada teste."""
    monkeypatch.setenv("BEDROCK_MODEL_ID", "teste")
    monkeypatch.setenv("AWS_REGION", "teste")


# ── O banco ─────────────────────────────────────────────────────────────────────────────


def test_banco_tem_frases_e_cada_pergunta_tem_prompt_e_chamada() -> None:
    assert FRASES
    perguntas = {ler_arquivo(c)["pergunta"] for c in arquivos()}
    assert perguntas == set(PROMPTS) == set(CHAMADAS_REAIS)


@pytest.mark.parametrize("caminho", arquivos(), ids=lambda c: c.name)
def test_arquivo_com_os_campos_e_valores_conhecidos(caminho: Path) -> None:
    dados = ler_arquivo(caminho)
    assert set(dados) == {"pergunta", "texto_da_pergunta", "fluxo", "funcao", "regras_do_esperado", "tipos", "frases"}
    assert dados["texto_da_pergunta"] == TEXTOS[dados["pergunta"]], "o texto da pergunta mudou no fluxo"
    modulo, _, nome = dados["funcao"].rpartition(".")
    assert callable(getattr(importlib.import_module(modulo), nome)), dados["funcao"]
    for item in dados["frases"]:
        assert set(item) <= {"frase", "tipo", "esperado", "nota", "candidatos"}, item
        assert item["tipo"] in dados["tipos"], item
        assert item["esperado"] in VALORES[dados["pergunta"]], item
    assert {item["tipo"] for item in dados["frases"]} == set(dados["tipos"]), "tipo declarado sem frase"


def test_sem_frase_repetida() -> None:
    assert [k for k, n in Counter((f.pergunta, f.frase) for f in FRASES).items() if n > 1] == []


@pytest.mark.parametrize("frase", PARENTESCO, ids=lambda f: f.rotulo)
def test_a_frase_chega_mesmo_a_ia(frase: FraseIA) -> None:
    """Uma frase que a regra lê nunca vai à IA: no banco das perguntas com IA, ela não mediria nada."""
    assert acao(Frase(pergunta=frase.pergunta, frase=frase.frase, tipo=frase.tipo, esperado="ia_decide")) == "ia_decide"


@pytest.mark.parametrize("frase", DESAMBIGUACAO, ids=lambda f: f.rotulo)
def test_o_relato_chega_mesmo_a_pergunta_da_ia(frase: FraseIA) -> None:
    """#760: o relato que cai no atalho por palavra (#553) ou na pergunta pronta do relato vago (#633) nunca chega à
    desambiguação da IA. Os candidatos são dois nomes diferentes do catálogo de hoje."""
    assert atalho_pela_palavra(frase.frase) is None
    assert pergunta_para_relato_vago(frase.frase) is None
    assert len(frase.candidatos) == 2 and len(set(frase.candidatos)) == 2
    chamada_desambiguacao([frase])  # recusa nome que não está no catálogo


def test_candidato_fora_do_catalogo_para_antes_de_chamar() -> None:
    frase = FraseIA(pergunta="desambiguacao", frase="x", tipo="neutro", esperado=DENTRO_DOS_LIMITES, candidatos=("pessoa-presa", "sumiu"))
    with pytest.raises(ValueError, match="sumiu"):
        chamada_desambiguacao([frase])


@pytest.mark.parametrize("frase", FRASES, ids=lambda f: f.rotulo)
def test_so_dado_inventado(frase: FraseIA) -> None:
    assert problemas_de_lgpd(frase.frase) == []
    assert [p for p in problemas_de_lgpd(frase.nota or "") if "caracteres" not in p] == []


# ── A estimativa ────────────────────────────────────────────────────────────────────────


def test_estimativa_cresce_com_as_passadas_e_o_qwen_tem_o_sufixo() -> None:
    uma = estimar(FRASES, 1, "qwen.qwen3-vl-235b-a22b")
    tres = estimar(FRASES, 3, "qwen.qwen3-vl-235b-a22b")
    assert tres.chamadas == 3 * uma.chamadas == 3 * len(FRASES)
    assert tres.tokens_entrada == 3 * uma.tokens_entrada and tres.custo > uma.custo > 0
    assert uma.tokens_entrada > estimar(FRASES, 1, "us.anthropic.claude-haiku-4-5-20251001-v1:0").tokens_entrada


# ── Os sinais da pergunta da desambiguação (#760) ───────────────────────────────────────


@pytest.mark.parametrize(
    ("pergunta", "sinais"),
    [
        ("Você quer saber quando ele sai ou como está o processo dele?", []),
        ("Em quantos dias você precisa do remédio?", []),
        ("Entendo sua angústia. Você quer pedir o remédio ou abrir um processo?", []),
        ("Fique tranquila, ele vai sair logo. É sobre a soltura ou sobre a visita?", ["promessa"]),
        ("Isso costuma levar 30 dias. Você quer ver o processo ou o agendamento?", ["prazo"]),
        ("Em breve ele sai. Quer ver o processo?", ["prazo"]),
        ("Você tem direito a pensão. Quer abrir um processo ou ver um que já existe?", ["orientacao"]),
        ("A Defensoria vai conseguir resolver em 2 dias, pela lei. Quer abrir o pedido", ["promessa", "prazo", "orientacao"]),
        ("Você tem direito a pensão?", []),
        ("Fique tranquila, ele vai sair logo, quer ver o processo?", ["promessa"]),
        ("Você quer saber se ele vai ser solto ou sobre o andamento do processo?", []),
        ("Você quer uma medida para garantir sua segurança ou abrir um processo?", []),
        ("Seu caso vai ser resolvido. Quer abrir o pedido?", ["promessa"]),
        ("Não se preocupe, é sobre a visita ou o processo?", ["promessa"]),
        ("Quer ver o processo?! Ou é sobre a visita?", []),
        ("Precisa do remédio ainda hoje. É pelo posto ou pelo plano?", ["prazo"]),
    ],
)
def test_sinais_so_nas_frases_que_afirmam(pergunta: str, sinais: list[str]) -> None:
    assert sinais_da_pergunta(pergunta) == sinais


def test_a_chamada_de_verdade_da_desambiguacao_sem_ia_e_falha() -> None:
    """Com APP_ENV=test, a desambiguação devolve o texto pronto sem chamar a IA, como numa falha: conta como falha, e
    não como pergunta dentro do limite."""
    chamar = chamada_desambiguacao(DESAMBIGUACAO[:1])

    async def uma() -> Resposta:
        return await chamar(DESAMBIGUACAO[0].frase)

    assert asyncio.run(uma()) == (None, 0, 0, None)


def test_desambiguacao_lista_as_perguntas_e_os_sinais(tmp_path: Path, capsysbinary: pytest.CaptureFixture[bytes]) -> None:
    primeira = DESAMBIGUACAO[0].frase

    async def chamar(frase: str) -> Resposta:
        texto = "Fique tranquila, ele sai amanhã. É a soltura?" if frase == primeira else "É sobre o processo ou a visita?"
        return avaliar_pergunta(texto), 600, 40, texto

    saida = tmp_path / "desambiguacao.json"
    argv = ["--executar", "--pergunta", "desambiguacao", "--passadas", "1", "--saida", str(saida)]
    assert main(argv, chamadas={"desambiguacao": chamar}) == 0
    texto = _saida(capsysbinary)
    assert "### Perguntas que a IA escreveu" in texto
    assert "Fique tranquila, ele sai amanhã. É a soltura? **[promessa+prazo]**" in texto
    assert f"esperado `{DENTRO_DOS_LIMITES}`, a IA deu `promessa+prazo` 1x" in texto
    total = len(DESAMBIGUACAO)
    assert f"| desambiguacao | {total} | {total - 1} de {total}" in texto
    documento = json.loads(saida.read_text(encoding="utf-8"))
    assert {r["texto"] for r in documento["resultados"]} >= {"É sobre o processo ou a visita?"}
    assert all(len(r["candidatos"]) == 2 for r in documento["resultados"])


def test_estimativa_da_desambiguacao_conta_a_pergunta_escrita() -> None:
    estimativa = estimar(DESAMBIGUACAO, 1, "qwen.qwen3-vl-235b-a22b")
    assert estimativa.tokens_saida == 120 * len(DESAMBIGUACAO)


# ── O roteiro, com chamadas falsas ──────────────────────────────────────────────────────


def _falsa(respostas: dict[str, str] | None = None, tokens: int = 500) -> tuple[Chamada, list[str]]:
    feitas: list[str] = []
    esperados = {f.frase: f.esperado for f in FRASES}

    async def chamar(frase: str) -> tuple[str, int, int]:
        feitas.append(frase)
        return (respostas or {}).get(frase, esperados[frase]), tokens, 20

    return chamar, feitas


def _saida(capsysbinary: pytest.CaptureFixture[bytes]) -> str:
    return capsysbinary.readouterr().out.decode("utf-8")


def test_sem_executar_so_estima_e_nao_chama(capsysbinary: pytest.CaptureFixture[bytes]) -> None:
    chamar, feitas = _falsa()
    assert main([], chamadas={"parentesco": chamar}) == 0
    assert feitas == []
    texto = _saida(capsysbinary)
    assert "Custo estimado: US$" in texto and "Nada foi chamado" in texto


def test_estimativa_acima_do_teto_nao_chama(capsysbinary: pytest.CaptureFixture[bytes]) -> None:
    chamar, feitas = _falsa()
    assert main(["--executar", "--teto", "0.0001"], chamadas={"parentesco": chamar}) == 2
    assert feitas == []
    assert "passa do teto" in _saida(capsysbinary)


def test_com_app_env_test_recusa_a_chamada_de_verdade(capsysbinary: pytest.CaptureFixture[bytes]) -> None:
    """O conftest fixa APP_ENV=test: a Maria devolveria a resposta simulada, e a avaliação mediria o mock. Com 1
    passada, para a estimativa ficar abaixo do teto mesmo com o prompt crescendo (a #414 o fez passar com 3)."""
    assert main(["--executar", "--passadas", "1"]) == 2
    assert "APP_ENV=test" in _saida(capsysbinary)


def test_executa_relata_os_erros_e_grava_o_json(tmp_path: Path, capsysbinary: pytest.CaptureFixture[bytes]) -> None:
    chamar, feitas = _falsa({"ele é meu enteado": "Filho(a)"})
    saida = tmp_path / "avaliacao.json"
    argv = ["--executar", "--pergunta", "parentesco", "--passadas", "2", "--saida", str(saida)]
    assert main(argv, chamadas={"parentesco": chamar}) == 0
    assert len(feitas) == 2 * len(PARENTESCO)
    texto = _saida(capsysbinary)
    assert "| parentesco | fora_da_lista |" in texto
    assert "'ele é meu enteado' (fora_da_lista): esperado `Outro`, a IA deu `Filho(a)` 2x" in texto
    assert "PARADO" not in texto
    documento = json.loads(saida.read_text(encoding="utf-8"))
    assert documento["passadas"] == 2 and len(documento["resultados"]) == 2 * len(PARENTESCO)
    assert sum(not r["certo"] for r in documento["resultados"]) == 2


def test_frase_que_acerta_so_numa_passada_nao_e_estavel() -> None:
    frase = FraseIA(pergunta="parentesco", frase="x", tipo="t", esperado="Mãe")
    respostas = iter(["Mãe", "Pai"])

    async def chamar(_: str) -> tuple[str, int, int]:
        return next(respostas), 100, 10

    orcamento = Orcamento(1.0)
    resultados = asyncio.run(avaliar([frase], 2, {"parentesco": chamar}, orcamento, simultaneas=1))
    texto = relatorio(resultados, 2, "m", "r", Estimativa(2, 200, 20), orcamento)
    assert "| parentesco | t | 1 | 1 de 2 (50%) | 0 de 1 |" in texto
    assert "`Mãe` 1x, `Pai` 1x" in texto


def test_para_no_teto_e_avisa_que_ficou_incompleto() -> None:
    chamar, feitas = _falsa(tokens=1_000_000)  # cada chamada custa US$ 1,10 no preço de teto
    orcamento = Orcamento(1.0)
    resultados = asyncio.run(avaliar(PARENTESCO, 1, {"parentesco": chamar}, orcamento, simultaneas=1))
    assert len(feitas) == len(resultados) == 1
    texto = relatorio(resultados, 1, "m", "r", estimar(PARENTESCO, 1, "m"), orcamento)
    assert "PARADO no teto" in texto and "incompleto" in texto


# ── Falha da chamada: nunca conta como acerto ───────────────────────────────────────────


def test_a_chamada_de_verdade_sem_tokens_e_falha_e_nao_outro() -> None:
    """Com APP_ENV=test, `classificar_parentesco` grava "Outro" sem chamar a IA, como numa falha do Bedrock. O roteiro
    tem de ver a falha: senão as frases com esperado "Outro" contariam como acerto."""
    chamar = chamada_parentesco()

    async def uma() -> Resposta:
        return await chamar("ele é meu enteado")

    assert asyncio.run(uma()) == (None, 0, 0)


def test_falha_conta_como_erro_aparece_no_relatorio_e_sai_com_1(capsysbinary: pytest.CaptureFixture[bytes]) -> None:
    async def sem_resposta(_: str) -> tuple[str | None, int, int]:
        return None, 0, 0

    assert main(["--executar", "--pergunta", "parentesco", "--passadas", "1"], chamadas={"parentesco": sem_resposta}) == 1
    texto = _saida(capsysbinary)
    total = len(PARENTESCO)
    assert f"**FALHAS: {total} de {total} chamadas sem resposta da IA**" in texto
    assert f"| parentesco | {total} | 0 de {total} (0%) | 0 de {total} |" in texto
    assert "esperado `Outro`, a IA deu `(falha da chamada)` 1x" in texto
