"""#649: a conversa inteira gravada pelas rotas, em segundo plano, atrás de flag e sem nunca quebrar o atendimento.

Em memória (sem `DATABASE_URL`), pela API completa. A gravação roda depois da resposta, então cada teste espera as
tarefas com `aguardar_gravacoes` antes de olhar o que foi gravado.
"""

from __future__ import annotations

from itertools import count

import httpx
import pytest
from cryptography.fernet import Fernet

from maria.api.conversa import aguardar_gravacoes
from maria.fluxos import ID_PESSOA_PRESA
from maria.shared import conversa_db
from maria.shared.conversa_db import decifrar

BASE = "/atendimentos"
_ids = count(1)


@pytest.fixture(autouse=True)
async def _ambiente(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MENSAGENS_CHAVE_CIFRA", Fernet.generate_key().decode())
    monkeypatch.delenv("GRAVAR_CONVERSA", raising=False)
    monkeypatch.delenv("CLASSIFICAR_TOM", raising=False)
    monkeypatch.delenv("MOCK_SENTIMENTO", raising=False)
    await conversa_db.fechar_conversa_store()


def _store() -> conversa_db._StoreEmMemoria:
    store = conversa_db._store
    assert isinstance(store, conversa_db._StoreEmMemoria)
    return store


async def _criar(cliente: httpx.AsyncClient, auth: dict[str, str]) -> str:
    chat_id = f"teste-649-{next(_ids)}"
    r = await cliente.post(BASE, json={"chatId": chat_id, "flowId": ID_PESSOA_PRESA}, headers=auth)
    assert r.status_code == 200
    return chat_id


async def test_desligado_por_padrao_nao_grava_nada(cliente: httpx.AsyncClient, auth: dict[str, str]) -> None:
    chat_id = await _criar(cliente, auth)
    await cliente.post(f"{BASE}/respostas", json={"chatId": chat_id, "resposta": "true"}, headers=auth)
    await aguardar_gravacoes()
    assert conversa_db._store is None, "com a flag desligada nem o store é aberto"


async def test_ligado_grava_a_conversa_com_autores_e_texto_cifrado(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GRAVAR_CONVERSA", "true")
    chat_id = await _criar(cliente, auth)
    r = await cliente.post(f"{BASE}/respostas", json={"chatId": chat_id, "resposta": "true"}, headers=auth)
    assert r.status_code == 200
    await aguardar_gravacoes()
    mensagens = [m for m in _store().mensagens if m.chat_id == chat_id]
    assert [(m.seq, m.autor) for m in mensagens] == [(1, "maria"), (2, "assistido"), (3, "maria")]
    assert [m.turno for m in mensagens] == [0, 1, 1]
    assert all(m.texto_cifrado is not None for m in mensagens)
    assert decifrar(mensagens[1].texto_cifrado or "") == "true"
    assert decifrar(mensagens[2].texto_cifrado or "") == r.json()["resposta"], "a fala da Maria é a que o assistido recebeu"


async def test_resposta_repetida_da_484_nao_duplica(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from maria.api import atendimentos

    monkeypatch.setenv("GRAVAR_CONVERSA", "true")
    monkeypatch.setattr(atendimentos, "DURACAO_LENTA_S", 0.0)
    chat_id = await _criar(cliente, auth)
    await cliente.post(f"{BASE}/respostas", json={"chatId": chat_id, "resposta": "true"}, headers=auth)
    await cliente.post(f"{BASE}/respostas", json={"chatId": chat_id, "resposta": "true"}, headers=auth)  # a Tykhe repetiu
    await aguardar_gravacoes()
    assert len([m for m in _store().mensagens if m.chat_id == chat_id and m.autor == "assistido"]) == 1


async def test_erro_na_resposta_nao_e_gravado(cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GRAVAR_CONVERSA", "true")
    r = await cliente.post(f"{BASE}/respostas", json={"chatId": "nao-existe-649", "resposta": "oi"}, headers=auth)
    assert r.status_code != 200
    await aguardar_gravacoes()
    assert [m for m in (_store().mensagens if conversa_db._store else []) if m.chat_id == "nao-existe-649"] == []


async def test_falha_do_banco_nao_quebra_o_atendimento(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GRAVAR_CONVERSA", "true")

    async def quebrado() -> None:
        raise RuntimeError("banco-fora")

    monkeypatch.setattr(conversa_db, "_obter_store", quebrado)
    chat_id = await _criar(cliente, auth)
    r = await cliente.post(f"{BASE}/respostas", json={"chatId": chat_id, "resposta": "true"}, headers=auth)
    assert r.status_code == 200 and r.json()["resposta"]
    await aguardar_gravacoes()


async def test_rotulo_so_com_a_flag_do_tom(cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GRAVAR_CONVERSA", "true")
    chat_id = await _criar(cliente, auth)
    await cliente.post(f"{BASE}/respostas", json={"chatId": chat_id, "resposta": "true"}, headers=auth)
    await aguardar_gravacoes()
    assert len(_store().rotulos) == 0, "sem CLASSIFICAR_TOM não há rótulo"

    monkeypatch.setenv("CLASSIFICAR_TOM", "true")
    monkeypatch.setenv("MOCK_SENTIMENTO", "medo 1 0")
    await cliente.post(f"{BASE}/respostas", json={"chatId": chat_id, "resposta": "11111111111"}, headers=auth)
    await aguardar_gravacoes()
    rotulos = [r for _, r in _store().rotulos]
    assert len(rotulos) == 1
    assert (rotulos[0].emocao, rotulos[0].violencia, rotulos[0].tom, rotulos[0].risco, rotulos[0].versao_prompt) == (
        "medo",
        None,
        1,
        False,
        "v5",
    )


@pytest.mark.parametrize("ambiente", ["release", "producao"])
async def test_no_release_e_na_producao_o_tom_nao_e_classificado(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch, ambiente: str
) -> None:
    """#699: a análise de sentimento fica só na develop; a conversa continua gravada, sem rótulo."""
    monkeypatch.setenv("MARIA_AMBIENTE", ambiente)
    monkeypatch.setenv("GRAVAR_CONVERSA", "true")
    monkeypatch.setenv("CLASSIFICAR_TOM", "true")
    monkeypatch.setenv("MOCK_SENTIMENTO", "medo 1 0")
    chat_id = await _criar(cliente, auth)
    await cliente.post(f"{BASE}/respostas", json={"chatId": chat_id, "resposta": "true"}, headers=auth)
    await aguardar_gravacoes()
    assert [m.autor for m in _store().mensagens if m.chat_id == chat_id] == ["maria", "assistido", "maria"]
    assert len(_store().rotulos) == 0


async def test_orquestrador_grava_no_primeiro_contato(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GRAVAR_CONVERSA", "true")
    chat_id = f"teste-649-orq-{next(_ids)}"
    r = await cliente.post("/atendimentos/orquestrador", json={"chatId": chat_id, "mensagem": "oi, preciso de ajuda"}, headers=auth)
    await aguardar_gravacoes()
    if r.status_code == 200:
        autores = [m.autor for m in _store().mensagens if m.chat_id == chat_id]
        assert autores[:1] == ["assistido"] or autores[:1] == ["maria"]
        assert "assistido" in autores


# --- #659: o relato do orquestrador não se perde quando a Maria falha, e a repetição não duplica


def _quebrar_o_orquestrador(monkeypatch: pytest.MonkeyPatch, falhar: bool) -> None:
    from maria.api import orquestrador
    from maria.orquestrador.graph import obter_grafo

    def grafo() -> object:
        if falhar:
            raise RuntimeError("falha-ficticia")
        return obter_grafo()

    monkeypatch.setattr(orquestrador, "obter_grafo", grafo)


async def test_relato_do_orquestrador_fica_gravado_quando_a_maria_falha(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GRAVAR_CONVERSA", "true")
    _quebrar_o_orquestrador(monkeypatch, True)
    r = await cliente.post("/atendimentos/orquestrador", json={"chatId": "t659-a", "mensagem": "relato de teste"}, headers=auth)
    assert r.status_code == 500, "o erro continua sendo o que o cliente recebe"
    await aguardar_gravacoes()
    mensagens = [m for m in _store().mensagens if m.chat_id == "t659-a"]
    assert [(m.autor, m.turno) for m in mensagens] == [("assistido", 1)]
    assert decifrar(mensagens[0].texto_cifrado or "") == "relato de teste"


async def test_repeticao_depois_da_falha_nao_duplica_e_a_maria_entra_no_mesmo_turno(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GRAVAR_CONVERSA", "true")
    _quebrar_o_orquestrador(monkeypatch, True)
    corpo = {"chatId": "t659-b", "mensagem": "relato de teste"}
    assert (await cliente.post("/atendimentos/orquestrador", json=corpo, headers=auth)).status_code == 500
    await aguardar_gravacoes()
    _quebrar_o_orquestrador(monkeypatch, False)
    assert (await cliente.post("/atendimentos/orquestrador", json=corpo, headers=auth)).status_code == 200
    await aguardar_gravacoes()
    mensagens = [m for m in _store().mensagens if m.chat_id == "t659-b"]
    assert [(m.seq, m.autor, m.turno) for m in mensagens] == [(1, "assistido", 1), (2, "maria", 1)]


async def test_erro_de_cliente_do_orquestrador_continua_sem_gravar(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GRAVAR_CONVERSA", "true")
    r = await cliente.post("/atendimentos/orquestrador", json={"chatId": "t659-c", "resposta": "   "}, headers=auth)
    assert r.status_code == 400
    await aguardar_gravacoes()
    assert [m for m in (_store().mensagens if conversa_db._store else []) if m.chat_id == "t659-c"] == []
