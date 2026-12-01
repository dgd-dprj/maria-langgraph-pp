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
    monkeypatch.syspath_prepend(str(RAIZ / "infra/terraform-sp/lambdas/avisos_bot"))  # o `painel.py` fica ao lado, no pacote da Lambda
    monkeypatch.setenv("URL_PRODUCAO", "https://producao.exemplo")
    segredos = {
        "SEGREDO_BOT": {"webhook_secret": SEGREDO_DO_WEBHOOK, "status_api_key": CHAVE_DO_STATUS},
        "SEGREDO_TELEGRAM": {"token": TOKEN_DO_BOT, "chat_id": GRUPO},
    }
    handler._segredo = lambda nome: segredos[nome]
    handler.chamadas = []
    handler.respostas = {
        "/health": (200, {"status": "ok"}),
        "/status/hoje": (200, PARCIAL),
        "/status/hoje?dia=2026-11-29": (200, PARCIAL),
        "/status/hoje?dia=2026-11-28": (200, {**PARCIAL, "total": 40}),
        "/status/hoje?mes=2026-10": (200, PARCIAL),
        "/status/hoje?mes=2026-09": (200, PARCIAL),
        "/status/dependencias": (200, {"banco": {"ok": True, "detalhe": "respondeu"}, "verde": {"ok": False, "detalhe": "token expirado"}}),
    }

    def abrir(url: str, cabecalhos: dict[str, str]) -> tuple[int, Any]:
        handler.chamadas.append((url, cabecalhos))
        resposta: tuple[int, Any] = handler.respostas[url.removeprefix("https://producao.exemplo")]
        return resposta

    handler._abrir = abrir
    handler.enviadas = []
    handler.silenciosas = []  # um `silencioso` por envio, na ordem
    handler._responder = lambda token, chat, texto, silencioso=False: (
        handler.enviadas.append((token, chat, texto)),
        handler.silenciosas.append(silencioso),
    )
    handler.fotos = []
    handler._enviar_foto = lambda token, chat, png, legenda, silencioso=False: (
        handler.fotos.append((token, chat, png, legenda)),
        handler.silenciosas.append(silencioso),
    )
    return handler


def _evento(texto: str = "/status", chat: str = GRUPO, segredo: str | None = SEGREDO_DO_WEBHOOK) -> dict[str, Any]:
    cabecalhos = {"X-Telegram-Bot-Api-Secret-Token": segredo} if segredo is not None else {}
    return {"headers": cabecalhos, "body": json.dumps({"message": {"chat": {"id": int(chat)}, "text": texto}})}


@pytest.mark.parametrize("texto", ["/status", "/status@MariaCRC_Bot", "/STATUS", "  /status  agora"])
def test_status_responde_so_com_a_saude_em_texto(bot: Any, texto: str) -> None:
    assert bot.lambda_handler(_evento(texto), None, AGORA)["statusCode"] == 200
    token, chat, resposta = bot.enviadas[0]
    assert (token, chat) == (TOKEN_DO_BOT, GRUPO) and bot.fotos == []
    assert "Produção ✅" in resposta and "Banco ✅ respondeu" in resposta and "Verde ❌ token expirado" in resposta
    assert "12:00" in resposta  # 15:00 UTC em Brasília
    assert bot.chamadas[1][1] == {"authorization": f"Bearer {CHAVE_DO_STATUS}"}
    # Papéis separados (pedido do Ícaro): a parcial do dia é do /hoje, e o /status não a consulta.
    assert "Parcial" not in resposta and "Atendimentos iniciados" not in resposta
    assert [c[0].removeprefix("https://producao.exemplo") for c in bot.chamadas] == ["/health", "/status/dependencias"]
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


PARCIAL = {
    "ok": True,
    "total": 38,
    "porFluxo": {"Pessoa presa": 20, "Violência doméstica": 10, "Plano de saúde": 6, "Outros": 2},
    "porSituacao": {"concluido": 25, "handoff_humano": 8, "expirado": 2, "em_andamento": 3},
    "porDestino": {"agendamento": 6, "atendimento_humano": 8},
    "handoffPorMotivo": {"sem_orgao_disponivel": 3, "falha_infra_verde": 2},
    "errosDoSistema": {"total": 2, "porMotivo": {"falha_infra_verde": 2}},
    "tokens": 123456,
    "voltaramParaTykhe": {"total": 5, "porTipoCaso": {"outros": 3, "saude": 2}},
}


@pytest.mark.parametrize("texto", ["/hoje", "/hoje@MariaCRC_Bot", "/HOJE"])
def test_hoje_responde_com_a_parcial_do_dia(bot: Any, texto: str) -> None:
    bot.respostas["/status/hoje"] = (200, PARCIAL)
    assert bot.lambda_handler(_evento(texto), None, AGORA)["statusCode"] == 200
    assert [c[0] for c in bot.chamadas] == ["https://producao.exemplo/status/hoje"]
    assert bot.chamadas[0][1] == {"authorization": f"Bearer {CHAVE_DO_STATUS}"}
    _, chat, png, resposta = bot.fotos[0]
    assert chat == GRUPO and png.startswith(b"\x89PNG")
    assert "Parcial de hoje (30/11, até 12:00, Brasília)" in resposta
    assert "Atendimentos iniciados: 38" in resposta
    assert "Por assunto: Pessoa presa 20 · Violência doméstica 10 · Plano de saúde 6 · Outros 2" in resposta
    assert "Atendimento humano, por motivo: sem orgao disponivel 3 · falha infra verde 2" in resposta
    assert "Erros do sistema: 2 (falha infra verde 2)" in resposta
    assert "Voltaram para a Tykhe: 5 (outros 3 · saude 2)" in resposta
    assert "Tokens gastos: 123.456" in resposta
    assert TOKEN_DO_BOT not in resposta and CHAVE_DO_STATUS not in resposta


def test_hoje_fora_do_grupo_ou_sem_segredo_nao_consulta(bot: Any) -> None:
    bot.lambda_handler(_evento("/hoje", chat="-100"), None, AGORA)
    bot.lambda_handler(_evento("/hoje", segredo="errado"), None, AGORA)
    assert bot.chamadas == [] and bot.enviadas == [] and bot.fotos == []


def test_hoje_sem_atendimento_e_com_banco_fora(bot: Any) -> None:
    bot.respostas["/status/hoje"] = (200, {"ok": True, "total": 0})
    bot.lambda_handler(_evento("/hoje"), None, AGORA)
    assert "Nenhum atendimento ainda hoje." in bot.fotos[-1][3]
    bot.respostas["/status/hoje"] = (200, {"ok": False, "detalhe": "falha ao consultar"})
    bot.lambda_handler(_evento("/hoje"), None, AGORA)
    assert "Não consegui consultar o banco agora." in bot.fotos[-1][3]
    bot.respostas["/status/hoje"] = (0, None)
    bot.lambda_handler(_evento("/hoje"), None, AGORA)
    assert "Não consegui consultar o banco agora." in bot.fotos[-1][3]


def test_ontem_manda_o_painel_do_dia_anterior_com_legenda(bot: Any) -> None:
    bot.lambda_handler(_evento("/ontem"), None, AGORA)
    assert [c[0].removeprefix("https://producao.exemplo") for c in bot.chamadas] == [
        "/status/hoje?dia=2026-11-29",
        "/status/hoje?dia=2026-11-28",
    ]
    token, chat, png, legenda = bot.fotos[0]
    assert (token, chat) == (TOKEN_DO_BOT, GRUPO) and png.startswith(b"\x89PNG")
    assert "Resumo de 29/11" in legenda and "38 atendimentos" in legenda and "5 foram ao humano" in legenda
    assert bot.enviadas == []


def test_a_agenda_dispara_o_mesmo_resumo_sem_webhook(bot: Any) -> None:
    assert bot.lambda_handler({"resumo_diario": True}, None, AGORA)["statusCode"] == 200
    assert len(bot.fotos) == 1 and "Resumo de 29/11" in bot.fotos[0][3]


def test_resumo_com_banco_fora_avisa_em_vez_de_calar(bot: Any) -> None:
    bot.respostas["/status/hoje?dia=2026-11-29"] = (500, None)
    bot.lambda_handler({"resumo_diario": True}, None, AGORA)
    assert "Não consegui consultar o banco" in bot.fotos[0][3] and bot.fotos[0][2].startswith(b"\x89PNG")


def test_sem_o_pillow_o_comando_responde_em_texto(bot: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(__import__("sys").modules, "painel", None)  # `import painel` levanta ImportError, como numa Lambda sem a layer
    for comando in ("/hoje", "/ontem", "/mes"):
        bot.lambda_handler(_evento(comando), None, AGORA)
    assert bot.fotos == [] and len(bot.enviadas) == 3
    assert all("não consegui montar a imagem" in texto for _, _, texto in bot.enviadas)
    assert "Parcial de hoje" in bot.enviadas[0][2]
    assert "Resumo de 29/11" in bot.enviadas[1][2] and "Resumo de outubro de 2026" in bot.enviadas[2][2]


def test_mes_e_a_agenda_mensal_mandam_o_painel_do_mes_anterior(bot: Any) -> None:
    bot.respostas["/status/hoje?mes=2026-10"] = (200, {**PARCIAL, "total": 900})
    bot.respostas["/status/hoje?mes=2026-09"] = (200, {**PARCIAL, "total": 800})
    bot.lambda_handler(_evento("/mes"), None, AGORA)
    assert bot.lambda_handler({"resumo_mensal": True}, None, AGORA)["statusCode"] == 200
    chamadas = [c[0].removeprefix("https://producao.exemplo") for c in bot.chamadas]
    assert chamadas == ["/status/hoje?mes=2026-10", "/status/hoje?mes=2026-09"] * 2
    assert len(bot.fotos) == 2 and all("Resumo de outubro de 2026" in f[3] and f[2].startswith(b"\x89PNG") for f in bot.fotos)


def test_a_agenda_mensal_de_janeiro_olha_dezembro(bot: Any) -> None:
    bot.respostas["/status/hoje?mes=2025-12"] = (200, PARCIAL)
    bot.respostas["/status/hoje?mes=2025-11"] = (200, PARCIAL)
    bot.lambda_handler({"resumo_mensal": True}, None, datetime(2026, 1, 1, 13, 0, tzinfo=UTC))
    assert "Resumo de dezembro de 2025" in bot.fotos[0][3]


def test_respostas_a_comandos_saem_em_silencio_e_os_resumos_agendados_notificam(bot: Any) -> None:
    for comando in ("/status", "/hoje", "/ontem", "/mes"):
        bot.lambda_handler(_evento(comando), None, AGORA)
    assert bot.silenciosas == [True, True, True, True]
    bot.silenciosas.clear()
    bot.lambda_handler({"resumo_diario": True}, None, AGORA)
    bot.lambda_handler({"resumo_mensal": True}, None, AGORA)
    assert bot.silenciosas == [False, False]


def test_o_telegram_recebe_disable_notification_no_texto_e_na_foto(monkeypatch: pytest.MonkeyPatch) -> None:
    handler = _carregar()
    pedidos: list[Any] = []

    class Resposta:
        def __enter__(self) -> "Resposta":
            return self

        def __exit__(self, *_: object) -> None:
            return None

    def abrir(pedido: Any, timeout: float) -> Resposta:
        pedidos.append(pedido)
        return Resposta()

    monkeypatch.setattr(handler.urllib.request, "urlopen", abrir)
    handler._responder("t", GRUPO, "oi", True)
    handler._responder("t", GRUPO, "oi")
    handler._enviar_foto("t", GRUPO, b"\x89PNG", "legenda", True)
    handler._enviar_foto("t", GRUPO, b"\x89PNG", "legenda")
    assert [json.loads(p.data)["disable_notification"] for p in pedidos[:2]] == [True, False]
    assert b'name="disable_notification"\r\n\r\ntrue' in pedidos[2].data
    assert b'name="disable_notification"\r\n\r\nfalse' in pedidos[3].data


def test_painel_mostra_todos_os_motivos_sem_cortar_nos_seis_maiores(bot: Any) -> None:
    """Em 30/11 o gráfico cortava em 6 e a soma do cartão (145) não batia com as barras (134)."""
    import painel  # type: ignore[import-not-found]  # fica no pacote da Lambda (syspath da fixture)
    from PIL import Image, ImageDraw

    motivos = {f"motivo_{i}": i + 1 for i in range(9)}
    imagem = Image.new("RGB", (1000, 1000))
    base = painel._bloco_de_barras(ImageDraw.Draw(imagem), 0, "Motivos", painel._pares(motivos), "Nenhum.")
    assert base == 64 + 34 * 9  # uma linha por motivo, nenhuma de fora

    png = painel.desenhar({**PARCIAL, "handoffPorMotivo": motivos}, "Resumo", "teste")
    assert png.startswith(b"\x89PNG")


def test_texto_mostra_atendimento_humano_no_lugar_de_handoff_humano(bot: Any) -> None:
    texto = bot.montar_parcial(PARCIAL, AGORA)
    assert "atendimento humano 8" in texto and "handoff humano" not in texto
