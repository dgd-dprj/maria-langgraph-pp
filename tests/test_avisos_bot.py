"""Lambda do bot do Telegram, comando /status (issue #581), sem rede e sem AWS de verdade."""

import importlib.util
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

RAIZ = Path(__file__).resolve().parents[1]
GRUPO = "-5553720979"
SEGREDO_DO_WEBHOOK = "segredo-ficticio-do-webhook"
CHAVE_DO_STATUS = "chave-ficticia-do-status"
TOKEN_DO_BOT = "123456:token-ficticio-do-bot"
AGORA = datetime(2026, 11, 30, 15, 0, tzinfo=UTC)


def _carregar() -> Any:
    spec = importlib.util.spec_from_file_location("handler_avisos_bot", RAIZ / "infra/terraform-sp/lambdas/avisos_bot/handler.py")
    assert spec and spec.loader
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


@pytest.fixture
def bot(monkeypatch: pytest.MonkeyPatch) -> Any:
    handler = _carregar()
    monkeypatch.setenv("URL_PRODUCAO", "https://producao.exemplo")
    segredos = {
        "SEGREDO_BOT": {"webhook_secret": SEGREDO_DO_WEBHOOK, "status_api_key": CHAVE_DO_STATUS},
        "SEGREDO_TELEGRAM": {"token": TOKEN_DO_BOT, "chat_id": GRUPO},
    }
    handler._segredo = lambda nome: segredos[nome]
    handler.chamadas = []
    handler.respostas = {
        "/health": (200, {"status": "ok"}),
        "/status/dependencias": (200, {"banco": {"ok": True, "detalhe": "respondeu"}, "verde": {"ok": False, "detalhe": "token expirado"}}),
    }

    def abrir(url: str, cabecalhos: dict[str, str]) -> tuple[int, Any]:
        handler.chamadas.append((url, cabecalhos))
        resposta: tuple[int, Any] = handler.respostas[url.removeprefix("https://producao.exemplo")]
        return resposta

    handler._abrir = abrir
    handler.enviadas = []
    handler._responder = lambda token, chat, texto: handler.enviadas.append((token, chat, texto))
    return handler


def _evento(texto: str = "/status", chat: str = GRUPO, segredo: str | None = SEGREDO_DO_WEBHOOK) -> dict[str, Any]:
    cabecalhos = {"X-Telegram-Bot-Api-Secret-Token": segredo} if segredo is not None else {}
    return {"headers": cabecalhos, "body": json.dumps({"message": {"chat": {"id": int(chat)}, "text": texto}})}


@pytest.mark.parametrize("texto", ["/status", "/status@MariaCRC_Bot", "/STATUS", "  /status  agora"])
def test_status_responde_com_producao_banco_e_verde(bot: Any, texto: str) -> None:
    assert bot.lambda_handler(_evento(texto), None, AGORA)["statusCode"] == 200
    token, chat, resposta = bot.enviadas[0]
    assert (token, chat) == (TOKEN_DO_BOT, GRUPO)
    assert "Produção ✅" in resposta and "Banco ✅ respondeu" in resposta and "Verde ❌ token expirado" in resposta
    assert "12:00" in resposta  # 15:00 UTC em Brasília
    assert bot.chamadas[1][1] == {"authorization": f"Bearer {CHAVE_DO_STATUS}"}
    assert CHAVE_DO_STATUS not in resposta and TOKEN_DO_BOT not in resposta


@pytest.mark.parametrize("segredo", [None, "errado", ""])
def test_sem_o_segredo_do_webhook_nada_acontece(bot: Any, segredo: str | None) -> None:
    bot.lambda_handler(_evento(segredo=segredo), None, AGORA)
    assert bot.enviadas == [] and bot.chamadas == []


def test_chat_diferente_do_grupo_e_ignorado(bot: Any) -> None:
    bot.lambda_handler(_evento(chat="123"), None, AGORA)
    assert bot.enviadas == [] and bot.chamadas == []


@pytest.mark.parametrize("texto", ["oi", "/start", "/statusx", "", "status"])
def test_texto_livre_e_outros_comandos_sao_ignorados(bot: Any, texto: str) -> None:
    bot.lambda_handler(_evento(texto), None, AGORA)
    assert bot.enviadas == [] and bot.chamadas == []


def test_corpo_ilegivel_e_ignorado(bot: Any) -> None:
    evento = {"headers": {"x-telegram-bot-api-secret-token": SEGREDO_DO_WEBHOOK}, "body": "{nao e json"}
    assert bot.lambda_handler(evento, None, AGORA)["statusCode"] == 200
    assert bot.enviadas == []


def test_producao_fora_nao_consulta_o_resto(bot: Any) -> None:
    bot.respostas["/health"] = (0, None)
    bot.lambda_handler(_evento(), None, AGORA)
    assert len(bot.chamadas) == 1
    assert "Produção ❌" in bot.enviadas[0][2] and "não foram consultados" in bot.enviadas[0][2]


def test_dependencias_sem_resposta_viram_interrogacao(bot: Any) -> None:
    bot.respostas["/status/dependencias"] = (401, None)
    bot.lambda_handler(_evento(), None, AGORA)
    assert "Banco ❓" in bot.enviadas[0][2] and "Verde ❓" in bot.enviadas[0][2]
