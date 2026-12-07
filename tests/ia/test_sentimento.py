"""Tom e violência da mensagem (#649): anonimização, leitura da saída do modelo e o caminho que nunca levanta."""

from __future__ import annotations

from typing import Any

import pytest

from maria.ia import sentimento
from maria.ia.sentimento import anonimizar, classificar_mensagem, interpretar


def test_anonimizar_tira_cpf_telefone_processo_e_email() -> None:
    texto = "Meu CPF é 123.456.789-09, ligue 21 99999-8888, processo 0001234-56.2024.8.19.0001, escreva a ana@exemplo.com.br"
    saida = anonimizar(texto)
    for sensivel in ("123.456.789-09", "99999-8888", "0001234-56", "ana@exemplo"):
        assert sensivel not in saida
    assert saida.count("[número]") == 3 and "[e-mail]" in saida


def test_anonimizar_deixa_numeros_curtos_e_o_resto_do_texto() -> None:
    assert anonimizar("A audiência é daqui a 2 horas e estou com medo") == "A audiência é daqui a 2 horas e estou com medo"


@pytest.mark.parametrize(
    ("saida", "esperado"),
    [
        ("T20", ("triste", 2, "nenhuma")),
        ("V12", ("vulneravel", 1, "relata")),
        ("A 3 1", ("ansioso", 3, "possivel")),
        ("<think>pensando em N30</think>I10", ("irritado", 1, "nenhuma")),
        ("N50\n", ("normal", 5, "nenhuma")),
    ],
)
def test_interpretar_le_as_tres_posicoes(saida: str, esperado: tuple[str, int, str]) -> None:
    assert interpretar(saida) == esperado


@pytest.mark.parametrize("saida", ["", "não sei", "X9", "T3", "T0", "T60", "T61", "T2"])
def test_interpretar_descarta_saida_fora_do_formato(saida: str) -> None:
    assert interpretar(saida) is None


def _resposta_do_modelo(texto: str) -> dict[str, Any]:
    return {"output": {"message": {"content": [{"text": texto}]}}, "usage": {"inputTokens": 120, "outputTokens": 3}}


async def test_em_ambiente_de_teste_nunca_chama_o_bedrock(monkeypatch: pytest.MonkeyPatch) -> None:
    def proibido(*_: Any) -> dict[str, Any]:
        raise AssertionError("chamou o Bedrock em APP_ENV=test")

    monkeypatch.setattr(sentimento, "_chamar", proibido)
    rotulo = await classificar_mensagem("qualquer coisa")
    assert rotulo is not None and rotulo.modelo == "mock" and (rotulo.emocao, rotulo.violencia) == ("normal", "nenhuma")
    assert rotulo.tom == 3
    monkeypatch.setenv("MOCK_SENTIMENTO", "vulneravel,relata,1")
    rotulo = await classificar_mensagem("qualquer coisa")
    assert rotulo is not None and (rotulo.emocao, rotulo.violencia, rotulo.tom) == ("vulneravel", "relata", 1)


async def test_com_o_modelo_manda_o_texto_anonimizado_e_guarda_tokens(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "producao")
    monkeypatch.setenv("TOM_MODEL_ID", "modelo-de-teste")
    enviado: list[tuple[str, str]] = []

    def falso(texto: str, modelo: str) -> dict[str, Any]:
        enviado.append((texto, modelo))
        return _resposta_do_modelo("V12")

    monkeypatch.setattr(sentimento, "_chamar", falso)
    rotulo = await classificar_mensagem("Ele me bateu, meu CPF é 123.456.789-09")
    assert enviado == [("Ele me bateu, meu CPF é [número]", "modelo-de-teste")]
    assert rotulo is not None
    assert (rotulo.emocao, rotulo.tom, rotulo.violencia, rotulo.modelo, rotulo.versao_prompt) == (
        "vulneravel",
        1,
        "relata",
        "modelo-de-teste",
        "v2",
    )
    assert (rotulo.tokens_entrada, rotulo.tokens_saida) == (120, 3)
    assert rotulo.latencia_ms is not None


async def test_falha_do_modelo_vira_none_sem_texto_no_log(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("APP_ENV", "producao")

    def quebrado(texto: str, modelo: str) -> dict[str, Any]:
        raise RuntimeError(f"falhou com {texto}")

    monkeypatch.setattr(sentimento, "_chamar", quebrado)
    assert await classificar_mensagem("segredo da pessoa") is None
    saida = capsys.readouterr().out
    assert "sentimento_nao_classificou" in saida and "segredo da pessoa" not in saida


async def test_saida_fora_do_formato_vira_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "producao")
    monkeypatch.setattr(sentimento, "_chamar", lambda texto, modelo: _resposta_do_modelo("não sei dizer"))
    assert await classificar_mensagem("oi") is None


async def test_prazo_estourado_vira_none(monkeypatch: pytest.MonkeyPatch) -> None:
    import time

    monkeypatch.setenv("APP_ENV", "producao")
    monkeypatch.setattr(sentimento, "PRAZO_DA_CLASSIFICACAO_S", 0.05)

    def devagar(texto: str, modelo: str) -> dict[str, Any]:
        time.sleep(0.3)
        return _resposta_do_modelo("N0")

    monkeypatch.setattr(sentimento, "_chamar", devagar)
    assert await classificar_mensagem("oi") is None
