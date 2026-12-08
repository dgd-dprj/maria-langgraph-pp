"""#653: o histórico de uma conversa pela API: desligado por padrão, protegido pela chave, texto decifrado e tom por mensagem."""

from __future__ import annotations

from itertools import count

import httpx
import pytest
from cryptography.fernet import Fernet

from maria.api.conversa import aguardar_gravacoes
from maria.fluxos import ID_PESSOA_PRESA
from maria.shared import conversa_db

BASE = "/atendimentos"
_ids = count(1)


@pytest.fixture(autouse=True)
async def _ambiente(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MENSAGENS_CHAVE_CIFRA", Fernet.generate_key().decode())
    monkeypatch.setenv("GRAVAR_CONVERSA", "true")
    monkeypatch.setenv("LER_HISTORICO", "true")
    monkeypatch.delenv("CLASSIFICAR_TOM", raising=False)
    monkeypatch.delenv("MOCK_SENTIMENTO", raising=False)
    await conversa_db.fechar_conversa_store()


async def _conversa(cliente: httpx.AsyncClient, auth: dict[str, str]) -> str:
    chat_id = f"teste-653-{next(_ids)}"
    assert (await cliente.post(BASE, json={"chatId": chat_id, "flowId": ID_PESSOA_PRESA}, headers=auth)).status_code == 200
    assert (await cliente.post(f"{BASE}/respostas", json={"chatId": chat_id, "resposta": "true"}, headers=auth)).status_code == 200
    await aguardar_gravacoes()
    return chat_id


async def test_devolve_a_conversa_em_ordem_com_texto_e_autor(cliente: httpx.AsyncClient, auth: dict[str, str]) -> None:
    chat_id = await _conversa(cliente, auth)
    r = await cliente.get(f"/conversas/{chat_id}", headers=auth)
    assert r.status_code == 200
    corpo = r.json()
    assert corpo["chatId"] == chat_id
    mensagens = corpo["mensagens"]
    assert [(m["seq"], m["autor"], m["turno"]) for m in mensagens] == [(1, "maria", 0), (2, "assistido", 1), (3, "maria", 1)]
    assert mensagens[1]["texto"] == "true" and mensagens[1]["textoDisponivel"] is True
    assert all(m["criadoEm"] and m["rotulos"] == [] for m in mensagens)


async def test_traz_o_tom_junto_da_mensagem(cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLASSIFICAR_TOM", "true")
    monkeypatch.setenv("MOCK_SENTIMENTO", "angustia 1 1")
    chat_id = await _conversa(cliente, auth)
    mensagens = (await cliente.get(f"/conversas/{chat_id}", headers=auth)).json()["mensagens"]
    assert mensagens[0]["rotulos"] == [] and mensagens[2]["rotulos"] == []
    assert mensagens[1]["rotulos"] == [{"tom": 1, "emocao": "angustia", "risco": True}]


async def test_rotulo_v3_so_com_o_numero_continua_abrindo(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rótulo gravado antes do `v4` (#691): só o número, sem emoção nem risco."""
    chat_id = await _conversa(cliente, auth)
    mensagens = (await cliente.get(f"/conversas/{chat_id}", headers=auth)).json()["mensagens"]
    from maria.shared import conversa_db

    await conversa_db.gravar_rotulo(
        mensagens[1]["id"], conversa_db.Rotulo(emocao=None, violencia=None, modelo="m", versao_prompt="v3", tom=2)
    )
    mensagens = (await cliente.get(f"/conversas/{chat_id}", headers=auth)).json()["mensagens"]
    assert mensagens[1]["rotulos"] == [{"tom": 2, "emocao": None, "risco": None}]


async def test_sem_chave_de_cifra_na_gravacao_o_texto_fica_indisponivel(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("MENSAGENS_CHAVE_CIFRA")
    chat_id = await _conversa(cliente, auth)
    mensagens = (await cliente.get(f"/conversas/{chat_id}", headers=auth)).json()["mensagens"]
    assert len(mensagens) == 3 and all(m["texto"] is None and m["textoDisponivel"] is False for m in mensagens)


async def test_chat_sem_conversa_gravada_da_404(cliente: httpx.AsyncClient, auth: dict[str, str]) -> None:
    assert (await cliente.get("/conversas/nao-existe-653", headers=auth)).status_code == 404


async def test_sem_a_chave_da_api_da_401(cliente: httpx.AsyncClient, auth: dict[str, str]) -> None:
    chat_id = await _conversa(cliente, auth)
    assert (await cliente.get(f"/conversas/{chat_id}")).status_code == 401


async def test_desligado_por_padrao_a_rota_nao_existe(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("LER_HISTORICO")
    from maria.app import criar_app

    app = criar_app(pre_aquecer=False)
    async with app.router.lifespan_context(app):
        transporte = httpx.ASGITransport(app=app, client=("127.0.0.1", 50000))
        async with httpx.AsyncClient(transport=transporte, base_url="http://127.0.0.1:3001") as c:
            assert (await c.get("/conversas/qualquer", headers=auth)).status_code == 404


async def test_falha_do_banco_vira_503_sem_detalhe(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def quebrado() -> None:
        raise RuntimeError("segredo-do-banco")

    monkeypatch.setattr(conversa_db, "_obter_store", quebrado)
    r = await cliente.get("/conversas/qualquer", headers=auth)
    assert r.status_code == 503 and "segredo-do-banco" not in r.text
    assert "segredo-do-banco" not in capsys.readouterr().out


async def test_o_texto_nao_vai_para_o_log(cliente: httpx.AsyncClient, auth: dict[str, str], capsys: pytest.CaptureFixture[str]) -> None:
    chat_id = await _conversa(cliente, auth)
    capsys.readouterr()
    r = await cliente.get(f"/conversas/{chat_id}", headers=auth)
    saida = capsys.readouterr().out
    assert '"evento":"historico_lido"' in saida
    for m in r.json()["mensagens"]:
        assert m["texto"] and m["texto"] not in saida


async def test_documenta_o_historico_no_swagger_so_quando_ligado(cliente: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from maria.app import criar_app

    async def documento() -> dict[str, object]:
        app = criar_app(pre_aquecer=False)
        async with app.router.lifespan_context(app):
            transporte = httpx.ASGITransport(app=app, client=("127.0.0.1", 50000))
            async with httpx.AsyncClient(transport=transporte, base_url="http://127.0.0.1:3001") as c:
                corpo: dict[str, object] = (await c.get("/docs/json")).json()
                return corpo

    ligado = await documento()
    operacao = ligado["paths"]["/conversas/{chatId}"]["get"]  # type: ignore[index]
    assert operacao["tags"] == ["conversas"] and operacao["security"] == [{"bearerAuth": []}]
    assert [(p["name"], p["in"], p["required"]) for p in operacao["parameters"]] == [("chatId", "path", True)]
    assert {"200", "400", "401", "404", "503"} <= set(operacao["responses"])
    assert "LER_HISTORICO" in operacao["description"]
    mensagem = operacao["responses"]["200"]["content"]["application/json"]["schema"]["properties"]["mensagens"]["items"]["properties"]
    assert {"autor", "turno", "texto", "textoDisponivel", "rotulos"} <= set(mensagem)
    monkeypatch.delenv("LER_HISTORICO")
    assert "/conversas/{chatId}" not in (await documento())["paths"]  # type: ignore[operator]
