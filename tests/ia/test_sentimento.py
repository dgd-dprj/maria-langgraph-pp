"""Emoção, humor e risco da mensagem (#649, #691): anonimização, leitura da saída do modelo e o caminho que nunca levanta."""

from __future__ import annotations

from typing import Any

import pytest

from maria.ia import sentimento
from maria.ia.sentimento import Leitura, classificar_mensagem, interpretar
from maria.shared.anonimizar import anonimizar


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
        ("medo 2 0", Leitura("medo", 2, False)),
        ("angustia 1 1", Leitura("angustia", 1, True)),
        ("Angústia 1 0", Leitura("angustia", 1, False)),
        ("confusão, 3, 0", Leitura("confusao", 3, False)),
        (" alívio 4 0\n", Leitura("alivio", 4, False)),
        ("<think>talvez medo 1 1</think>neutra 3 0", Leitura("neutra", 3, False)),
        ("raiva 2 0. Correção: raiva 1 0", Leitura("raiva", 1, False)),
        ("preocupação 2 0", Leitura("angustia", 2, False)),
        ("Frustração 2 0", Leitura("raiva", 2, False)),
        ("neutro 3 0", Leitura("neutra", 3, False)),
    ],
)
def test_interpretar_le_emocao_humor_e_risco(saida: str, esperado: Leitura) -> None:
    assert interpretar(saida) == esperado


@pytest.mark.parametrize(
    "saida",
    ["", "não sei", "2", "medo", "medo 6 0", "medo 0 0", "medo 2 2", "triste 2 0", "medonho 2 0", "T30", "medo 12 0"],
)
def test_interpretar_descarta_saida_fora_do_formato(saida: str) -> None:
    assert interpretar(saida) is None


def _resposta_do_modelo(texto: str) -> dict[str, Any]:
    return {"output": {"message": {"content": [{"text": texto}]}}, "usage": {"inputTokens": 120, "outputTokens": 3}}


async def test_em_ambiente_de_teste_nunca_chama_o_bedrock(monkeypatch: pytest.MonkeyPatch) -> None:
    def proibido(*_: Any) -> dict[str, Any]:
        raise AssertionError("chamou o Bedrock em APP_ENV=test")

    monkeypatch.setattr(sentimento, "_chamar", proibido)
    rotulo = await classificar_mensagem("qualquer coisa")
    assert rotulo is not None and rotulo.modelo == "mock" and rotulo.versao_prompt == "v5"
    assert (rotulo.emocao, rotulo.tom, rotulo.risco, rotulo.violencia) == ("neutra", 3, False, None)


@pytest.mark.parametrize(
    ("mock", "esperado"),
    [("medo 2 1", ("medo", 2, True)), ("1", ("neutra", 1, False)), ("bobagem", ("neutra", 3, False))],
)
async def test_mock_aceita_o_formato_novo_e_o_numero_antigo(
    monkeypatch: pytest.MonkeyPatch, mock: str, esperado: tuple[str, int, bool]
) -> None:
    monkeypatch.setenv("MOCK_SENTIMENTO", mock)
    rotulo = await classificar_mensagem("qualquer coisa")
    assert rotulo is not None and (rotulo.emocao, rotulo.tom, rotulo.risco) == esperado


async def test_com_o_modelo_manda_o_texto_anonimizado_e_guarda_tokens(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "producao")
    monkeypatch.setenv("TOM_MODEL_ID", "modelo-de-teste")
    enviado: list[tuple[str, str]] = []

    def falso(texto: str, modelo: str) -> dict[str, Any]:
        enviado.append((texto, modelo))
        return _resposta_do_modelo("medo 1 1")

    monkeypatch.setattr(sentimento, "_chamar", falso)
    rotulo = await classificar_mensagem("Ele me bateu, meu CPF é 123.456.789-09")
    assert enviado == [("Ele me bateu, meu CPF é [número]", "modelo-de-teste")]
    assert rotulo is not None
    assert (rotulo.emocao, rotulo.tom, rotulo.risco, rotulo.violencia, rotulo.modelo, rotulo.versao_prompt) == (
        "medo",
        1,
        True,
        None,
        "modelo-de-teste",
        "v5",
    )
    assert (rotulo.tokens_entrada, rotulo.tokens_saida) == (120, 3)
    assert rotulo.latencia_ms is not None


def test_o_prompt_lista_as_nove_emocoes_e_o_risco_estreito() -> None:
    for emocao in ("medo", "culpa", "tristeza", "angustia", "raiva", "confusao", "neutra", "alivio", "alegria"):
        assert emocao in sentimento.PROMPT
    assert "prisão explícita nas últimas horas" in sentimento.PROMPT
    assert "sem dizer que foi nas últimas horas" in sentimento.PROMPT
    assert sentimento.PROMPT.endswith("/no_think")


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


class _ClienteFalso:
    """Guarda os argumentos do `converse`, sem rede nem custo."""

    def __init__(self) -> None:
        self.argumentos: dict[str, Any] = {}

    def converse(self, **argumentos: Any) -> dict[str, Any]:
        self.argumentos = argumentos
        return _resposta_do_modelo("neutra 3 0")


def test_chamar_vai_pelo_projeto_com_retencao_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SENTIMENTO_PROJETO_BEDROCK", raising=False)
    cliente = _ClienteFalso()
    monkeypatch.setattr(sentimento, "_obter_cliente", lambda: cliente)
    sentimento._chamar("texto", "modelo-de-teste")
    assert cliente.argumentos["projectIdentifier"] == sentimento.PROJETO_COM_RETENCAO_ZERO


def test_variavel_troca_o_projeto(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SENTIMENTO_PROJETO_BEDROCK", " proj_outro ")
    cliente = _ClienteFalso()
    monkeypatch.setattr(sentimento, "_obter_cliente", lambda: cliente)
    sentimento._chamar("texto", "modelo-de-teste")
    assert cliente.argumentos["projectIdentifier"] == "proj_outro"


def test_variavel_vazia_vai_pelo_projeto_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SENTIMENTO_PROJETO_BEDROCK", "")
    cliente = _ClienteFalso()
    monkeypatch.setattr(sentimento, "_obter_cliente", lambda: cliente)
    sentimento._chamar("texto", "modelo-de-teste")
    assert "projectIdentifier" not in cliente.argumentos
