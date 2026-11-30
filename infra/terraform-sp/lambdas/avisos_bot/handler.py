"""Lambda do bot do Telegram: responde ao `/status` no grupo da equipe (issue #581).

Chamada pelo webhook do Telegram (URL de função pública). Duas conferências antes de qualquer coisa: o cabeçalho
`X-Telegram-Bot-Api-Secret-Token` (o `secret_token` do `setWebhook`) e o `chat.id` do grupo. Qualquer outra requisição
recebe 200 e nada mais acontece: nem consulta, nem resposta.

Segredos no Secrets Manager (nunca no código): `SEGREDO_TELEGRAM` (`token` e `chat_id`) e `SEGREDO_BOT` (`webhook_secret` e
`status_api_key`). A resposta leva só ✅/❌ e um texto fixo por item; nunca token, URL interna, exceção nem dado do assistido.
"""

# ruff: noqa: S310  (as URLs são https: a do Telegram é fixa e as da produção vêm da variável de ambiente do Terraform)
import hmac
import json
import os
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

PRAZO_S = 5
COMANDOS = {"/status"}
_segredos: dict[str, dict[str, str]] = {}


def _segredo(nome_da_variavel: str) -> dict[str, str]:
    if nome_da_variavel not in _segredos:
        import boto3

        resposta = boto3.client("secretsmanager").get_secret_value(SecretId=os.environ[nome_da_variavel])
        _segredos[nome_da_variavel] = json.loads(resposta["SecretString"])
    return _segredos[nome_da_variavel]


def _comando(texto: str) -> str:
    """`/status` ou `/status@MariaCRC_Bot` viram `/status`; o resto vira vazio."""
    primeira = texto.strip().split(maxsplit=1)[0] if texto.strip() else ""
    comando = primeira.split("@", 1)[0].lower()
    return comando if comando in COMANDOS else ""


def _abrir(url: str, cabecalhos: dict[str, str]) -> tuple[int, Any]:
    pedido = urllib.request.Request(url, headers=cabecalhos, method="GET")
    try:
        with urllib.request.urlopen(pedido, timeout=PRAZO_S) as resposta:
            corpo = resposta.read()
            return resposta.status, json.loads(corpo) if corpo else None
    except urllib.error.HTTPError as erro:
        return erro.code, None
    except ValueError:
        return 200, None
    except (urllib.error.URLError, TimeoutError, OSError):
        return 0, None


def montar_resposta(producao_ok: bool, dependencias: Any, agora: datetime) -> str:
    """O texto do `/status`. `dependencias` é o corpo de `/status/dependencias` ou None."""
    hora = agora.astimezone(timezone(timedelta(hours=-3))).strftime("%d/%m %H:%M")
    linhas = [f"Status da produção ({hora}, Brasília)", ""]
    if not producao_ok:
        linhas.append("Produção ❌ sem resposta do /health")
        linhas.append("Banco e Verde não foram consultados.")
        return "\n".join(linhas)
    linhas.append("Produção ✅ no ar")
    for chave, nome in (("banco", "Banco"), ("verde", "Verde")):
        item = dependencias.get(chave) if isinstance(dependencias, dict) else None
        if isinstance(item, dict) and isinstance(item.get("ok"), bool):
            linhas.append(f"{nome} {'✅' if item['ok'] else '❌'} {item.get('detalhe', '')}".rstrip())
        else:
            linhas.append(f"{nome} ❓ não consegui consultar")
    return "\n".join(linhas)


def _responder(token: str, chat_id: str, texto: str) -> None:
    pedido = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        method="POST",
        data=json.dumps({"chat_id": chat_id, "text": texto, "disable_web_page_preview": True}).encode("utf-8"),
        headers={"content-type": "application/json"},
    )
    try:
        with urllib.request.urlopen(pedido, timeout=PRAZO_S):
            return
    except urllib.error.HTTPError as erro:
        raise RuntimeError(f"Telegram recusou a resposta (HTTP {erro.code})") from None
    except (urllib.error.URLError, TimeoutError, OSError) as erro:
        raise RuntimeError(f"Telegram inacessível ({type(erro).__name__})") from None


def _cabecalho(evento: dict[str, Any], nome: str) -> str:
    return next((str(v) for k, v in (evento.get("headers") or {}).items() if k.lower() == nome), "")


def lambda_handler(evento: dict[str, Any], _contexto: object = None, agora: datetime | None = None) -> dict[str, Any]:
    ok = {"statusCode": 200, "body": ""}
    bot = _segredo("SEGREDO_BOT")
    if not hmac.compare_digest(_cabecalho(evento, "x-telegram-bot-api-secret-token"), bot["webhook_secret"]):
        return ok
    try:
        mensagem = (json.loads(evento.get("body") or "{}")).get("message") or {}
    except ValueError:
        return ok
    telegram = _segredo("SEGREDO_TELEGRAM")
    if str((mensagem.get("chat") or {}).get("id")) != str(telegram["chat_id"]):
        return ok
    if not _comando(str(mensagem.get("text") or "")):
        return ok
    base = os.environ["URL_PRODUCAO"].rstrip("/")
    status_health, _ = _abrir(f"{base}/health", {})
    producao_ok = status_health == 200
    dependencias = None
    if producao_ok:
        codigo, dependencias = _abrir(f"{base}/status/dependencias", {"authorization": f"Bearer {bot['status_api_key']}"})
        if codigo != 200:
            dependencias = None
    _responder(telegram["token"], str(telegram["chat_id"]), montar_resposta(producao_ok, dependencias, agora or datetime.now(UTC)))
    return ok
