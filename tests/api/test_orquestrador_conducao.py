"""Condução do relato vago (#299) pela rota POST /atendimentos/orquestrador, com CONDUCAO_RELATO_VAGO ligada e desligada.

A IA da classificação é simulada (MOCK_CLASSIFICACAO_FLOWIDS vazio: nenhum assunto) e a emoção também (MOCK_SENTIMENTO).
Todos os relatos são inventados. A emoção lida nunca vai para o log.
"""

from __future__ import annotations

from itertools import count
from typing import Any

import httpx
import pytest

from maria.fluxos import ID_PESSOA_PRESA, ID_VIOLENCIA_DOMESTICA
from maria.orquestrador import conducao

BASE = "/atendimentos/orquestrador"
_ids = count(1)
RELATO_VAGO = "aconteceu uma coisa chata comigo e eu nao sei o que fazer"


def _chat() -> str:
    return f"teste-conducao-{next(_ids)}"


async def _falar(cliente: httpx.AsyncClient, auth: dict[str, str], chat: str, **corpo: str) -> dict[str, Any]:
    r = await cliente.post(BASE, json={"chatId": chat, **corpo}, headers=auth)
    assert r.status_code == 200
    return dict(r.json())


@pytest.fixture
def sem_assunto(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MOCK_CLASSIFICACAO_FLOWIDS", "")


async def test_desligada_o_relato_sem_assunto_vai_para_outros_como_antes(
    cliente: httpx.AsyncClient, auth: dict[str, str], sem_assunto: None
) -> None:
    corpo = await _falar(cliente, auth, _chat(), mensagem=RELATO_VAGO)
    assert (corpo["status"], corpo.get("tipoCaso")) == ("redirecionado", "outros")


@pytest.mark.parametrize("ambiente", ["release", "producao", "Release "])
async def test_no_release_e_na_producao_a_chave_ligada_e_ignorada(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch, sem_assunto: None, ambiente: str
) -> None:
    """#699: a análise de sentimento fica só na develop; nos ambientes publicados, o relato vago vai para "outros"."""
    monkeypatch.setenv("MARIA_AMBIENTE", ambiente)
    monkeypatch.setenv("CONDUCAO_RELATO_VAGO", "true")
    corpo = await _falar(cliente, auth, _chat(), mensagem=RELATO_VAGO)
    assert (corpo["status"], corpo.get("tipoCaso")) == ("redirecionado", "outros")


async def test_ligada_pergunta_depois_mostra_o_menu_e_o_numero_escolhe(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch, sem_assunto: None
) -> None:
    monkeypatch.delenv("MARIA_AMBIENTE", raising=False)
    monkeypatch.setenv("CONDUCAO_RELATO_VAGO", "true")
    chat = _chat()
    corpo = await _falar(cliente, auth, chat, mensagem=RELATO_VAGO)
    assert (corpo["status"], corpo["tipoResposta"]) == ("em_andamento", "texto")
    assert corpo["resposta"] == conducao.abertura("neutra", 3, False).texto
    corpo = await _falar(cliente, auth, chat, resposta="ah sei la, uma coisa")
    assert corpo["resposta"] == conducao.menu().texto
    corpo = await _falar(cliente, auth, chat, resposta="4")
    assert (corpo["status"], corpo.get("tipoCaso")) == ("redirecionado", "outros")


async def test_ligada_a_ia_devolver_so_outros_tambem_conduz(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """QA de 09/12: o mesmo relato vago às vezes vinha da IA como "outros" da Tykhe, e a condução era pulada."""
    monkeypatch.setenv("CONDUCAO_RELATO_VAGO", "true")
    monkeypatch.setenv("MOCK_CLASSIFICACAO_FLOWIDS", "tykhe:outros")
    chat = _chat()
    corpo = await _falar(cliente, auth, chat, mensagem=RELATO_VAGO)
    assert (corpo["status"], corpo["resposta"]) == ("em_andamento", conducao.abertura("neutra", 3, False).texto)
    corpo = await _falar(cliente, auth, chat, resposta="ah sei la, uma coisa")
    assert corpo["resposta"] == conducao.menu().texto
    corpo = await _falar(cliente, auth, chat, resposta="4")
    assert (corpo["status"], corpo.get("tipoCaso")) == ("redirecionado", "outros")


async def test_desligada_a_ia_devolver_outros_redireciona_como_antes(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MOCK_CLASSIFICACAO_FLOWIDS", "tykhe:outros")
    corpo = await _falar(cliente, auth, _chat(), mensagem=RELATO_VAGO)
    assert (corpo["status"], corpo.get("tipoCaso")) == ("redirecionado", "outros")


async def test_menu_com_o_numero_do_assunto_abre_o_fluxo(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch, sem_assunto: None
) -> None:
    monkeypatch.setenv("CONDUCAO_RELATO_VAGO", "true")
    chat = _chat()
    await _falar(cliente, auth, chat, mensagem=RELATO_VAGO)
    await _falar(cliente, auth, chat, resposta="uma coisa")
    corpo = await _falar(cliente, auth, chat, resposta="1")
    assert corpo["flowId"] == ID_PESSOA_PRESA


async def test_medo_pergunta_sim_ou_nao_e_o_nao_traz_o_180(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch, sem_assunto: None
) -> None:
    monkeypatch.setenv("CONDUCAO_RELATO_VAGO", "true")
    monkeypatch.setenv("MOCK_SENTIMENTO", "medo 2 0")
    chat = _chat()
    corpo = await _falar(cliente, auth, chat, mensagem="tenho medo de falar, ele pode ver")
    assert corpo["tipoResposta"] == "sim_nao"
    assert corpo["opcoes"] == ["Sim", "Não"]
    corpo = await _falar(cliente, auth, chat, resposta="Não")
    assert (corpo["tipoResposta"], corpo["resposta"]) == ("texto", conducao.MEDO_DEPOIS.texto)


async def test_medo_com_sim_a_maria_pede_para_contar(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch, sem_assunto: None
) -> None:
    monkeypatch.setenv("CONDUCAO_RELATO_VAGO", "true")
    monkeypatch.setenv("MOCK_SENTIMENTO", "medo 2 0")
    chat = _chat()
    await _falar(cliente, auth, chat, mensagem="tenho medo de falar, ele pode ver")
    corpo = await _falar(cliente, auth, chat, resposta="Sim")
    assert corpo["resposta"] == conducao.MEDO_CONTINUAR.texto


async def test_risco_traz_o_190_e_o_180(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch, sem_assunto: None
) -> None:
    monkeypatch.setenv("CONDUCAO_RELATO_VAGO", "true")
    monkeypatch.setenv("MOCK_SENTIMENTO", "medo 1 1")
    corpo = await _falar(cliente, auth, _chat(), mensagem="ele ta aqui na porta")
    assert corpo["resposta"] == conducao.RISCO.texto


async def test_duvida_entre_assuntos_usa_a_pergunta_revisada_com_acolhimento(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("CONDUCAO_RELATO_VAGO", "true")
    monkeypatch.setenv("MOCK_SENTIMENTO", "tristeza 2 0")
    monkeypatch.setenv("MOCK_CLASSIFICACAO_FLOWIDS", f"{ID_PESSOA_PRESA},{ID_VIOLENCIA_DOMESTICA}")
    capsys.readouterr()
    corpo = await _falar(cliente, auth, _chat(), mensagem="é sobre o meu marido")
    assert corpo["resposta"] == (
        "Lamento que esteja passando por isso. Para eu te ajudar, me conta: alguém próximo a você foi preso "
        "ou está acontecendo algum caso de violência em casa ou na família?"
    )
    saida = capsys.readouterr().out
    assert "tristeza" not in saida and "meu marido" not in saida


async def test_desligada_a_duvida_entre_assuntos_segue_com_a_pergunta_de_antes(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MOCK_SENTIMENTO", "tristeza 2 0")
    monkeypatch.setenv("MOCK_CLASSIFICACAO_FLOWIDS", f"{ID_PESSOA_PRESA},{ID_VIOLENCIA_DOMESTICA}")
    corpo = await _falar(cliente, auth, _chat(), mensagem="é sobre o meu marido")
    assert not corpo["resposta"].startswith("Lamento")
