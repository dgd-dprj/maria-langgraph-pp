"""Lambda do bot do Telegram: `/status` (#581, com a parcial do dia dentro) e `/hoje` (#595, só a parcial) no grupo da equipe.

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
COMANDOS = {"/status", "/hoje", "/ontem"}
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


def _lista(contagens: Any) -> str:
    """{"a": 3, "b": 1} vira "a 3 · b 1", do maior para o menor; vazio vira "nenhum"."""
    if not isinstance(contagens, dict) or not contagens:
        return "nenhum"
    pares = sorted(((str(k), v) for k, v in contagens.items() if isinstance(v, int)), key=lambda par: (-par[1], par[0]))
    return " · ".join(f"{nome.replace('_', ' ')} {n}" for nome, n in pares) or "nenhum"


def montar_parcial(dados: Any, agora: datetime, dentro_do_status: bool = False) -> str:
    """O texto do `/hoje`. `dados` é o corpo de `/status/hoje` (só contagens) ou None."""
    brasilia = agora.astimezone(timezone(timedelta(hours=-3)))
    titulo = "Parcial do dia (desde 00:00)" if dentro_do_status else f"Parcial de hoje ({brasilia:%d/%m}, até {brasilia:%H:%M}, Brasília)"
    if not isinstance(dados, dict) or dados.get("ok") is not True or not isinstance(dados.get("total"), int):
        return f"{titulo}\n\n❌ Não consegui consultar o banco agora."
    if dados["total"] == 0:
        return f"{titulo}\n\nNenhum atendimento ainda hoje."
    erros = dados.get("errosDoSistema") if isinstance(dados.get("errosDoSistema"), dict) else {}
    tykhe = dados.get("voltaramParaTykhe") if isinstance(dados.get("voltaramParaTykhe"), dict) else {}
    linhas = [
        titulo,
        "",
        f"Atendimentos iniciados: {dados['total']}",
        f"Por assunto: {_lista(dados.get('porFluxo'))}",
        f"Situação agora: {_lista(dados.get('porSituacao'))}",
        f"Para onde foram: {_lista(dados.get('porDestino'))}",
        f"Atendimento humano, por motivo: {_lista(dados.get('handoffPorMotivo'))}",
        f"Erros do sistema: {erros.get('total', 0)} ({_lista(erros.get('porMotivo'))})",
        f"Voltaram para a Tykhe: {tykhe.get('total', 0)} ({_lista(tykhe.get('porTipoCaso'))})",
        f"Tokens gastos: {dados.get('tokens', 0):,}".replace(",", "."),
    ]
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


def _enviar_foto(token: str, chat_id: str, png: bytes, legenda: str) -> None:
    """`sendPhoto` com o PNG no corpo (multipart); o Telegram guarda a imagem, a Lambda não."""
    limite = "----avisosbot" + os.urandom(8).hex()
    partes = b"".join(
        [
            f'--{limite}\r\nContent-Disposition: form-data; name="chat_id"\r\n\r\n{chat_id}\r\n'.encode(),
            f'--{limite}\r\nContent-Disposition: form-data; name="caption"\r\n\r\n{legenda}\r\n'.encode(),
            (
                f'--{limite}\r\nContent-Disposition: form-data; name="photo"; filename="resumo.png"\r\nContent-Type: image/png\r\n\r\n'
            ).encode(),
            png,
            f"\r\n--{limite}--\r\n".encode(),
        ]
    )
    pedido = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendPhoto",
        method="POST",
        data=partes,
        headers={"content-type": f"multipart/form-data; boundary={limite}"},
    )
    try:
        with urllib.request.urlopen(pedido, timeout=PRAZO_S):
            return
    except urllib.error.HTTPError as erro:
        raise RuntimeError(f"Telegram recusou a imagem (HTTP {erro.code})") from None
    except (urllib.error.URLError, TimeoutError, OSError) as erro:
        raise RuntimeError(f"Telegram inacessível ({type(erro).__name__})") from None


def montar_resumo_em_texto(dados: Any, dia: Any) -> str:
    """O resumo sem imagem, para quando o Pillow não está na Lambda: as mesmas contagens do `/hoje`, com o título do dia fechado."""
    corpo = montar_parcial(dados if isinstance(dados, dict) else None, datetime.now(UTC), dentro_do_status=True)
    return corpo.replace("Parcial do dia (desde 00:00)", f"Resumo de {dia:%d/%m} (Brasília)", 1)


def resumo_do_dia(base: str, chave: str, token: str, chat_id: str, agora: datetime) -> None:
    """O resumo do dia anterior: consulta `/status/hoje?dia=` (ontem e anteontem) e manda o painel em imagem, com legenda."""
    brasilia = agora.astimezone(timezone(timedelta(hours=-3))).date()
    ontem, anteontem = brasilia - timedelta(days=1), brasilia - timedelta(days=2)
    autorizacao = {"authorization": f"Bearer {chave}"}
    codigo, dados = _abrir(f"{base}/status/hoje?dia={ontem.isoformat()}", autorizacao)
    dados = dados if codigo == 200 and isinstance(dados, dict) else {"ok": False}
    codigo, anterior = _abrir(f"{base}/status/hoje?dia={anteontem.isoformat()}", autorizacao)
    anterior = anterior if codigo == 200 and isinstance(anterior, dict) and anterior.get("ok") is True else None
    try:
        import painel  # ao lado, no pacote da Lambda; o Pillow vem da layer e, sem ela, o resumo sai em texto

        png = painel.desenhar(dados, ontem, anterior, agora)
        legenda = painel.legenda(dados, ontem)
    except Exception:
        _responder(token, chat_id, montar_resumo_em_texto(dados, ontem) + "\n(não consegui montar a imagem)")
        return
    _enviar_foto(token, chat_id, png, legenda)


def _cabecalho(evento: dict[str, Any], nome: str) -> str:
    return next((str(v) for k, v in (evento.get("headers") or {}).items() if k.lower() == nome), "")


def lambda_handler(evento: dict[str, Any], _contexto: object = None, agora: datetime | None = None) -> dict[str, Any]:
    ok = {"statusCode": 200, "body": ""}
    if evento.get("resumo_diario") is True:  # a agenda do EventBridge (#587), sem webhook nem cabeçalho
        telegram, bot = _segredo("SEGREDO_TELEGRAM"), _segredo("SEGREDO_BOT")
        resumo_do_dia(
            os.environ["URL_PRODUCAO"].rstrip("/"),
            bot["status_api_key"],
            telegram["token"],
            str(telegram["chat_id"]),
            agora or datetime.now(UTC),
        )
        return ok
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
    comando = _comando(str(mensagem.get("text") or ""))
    if not comando:
        return ok
    base = os.environ["URL_PRODUCAO"].rstrip("/")
    if comando == "/ontem":
        resumo_do_dia(base, bot["status_api_key"], telegram["token"], str(telegram["chat_id"]), agora or datetime.now(UTC))
        return ok
    if comando == "/hoje":
        codigo, parcial = _abrir(f"{base}/status/hoje", {"authorization": f"Bearer {bot['status_api_key']}"})
        texto = montar_parcial(parcial if codigo == 200 else None, agora or datetime.now(UTC))
        _responder(telegram["token"], str(telegram["chat_id"]), texto)
        return ok
    status_health, _ = _abrir(f"{base}/health", {})
    producao_ok = status_health == 200
    dependencias = None
    texto_parcial = ""
    if producao_ok:
        autorizacao = {"authorization": f"Bearer {bot['status_api_key']}"}
        codigo, dependencias = _abrir(f"{base}/status/dependencias", autorizacao)
        if codigo != 200:
            dependencias = None
        codigo, parcial = _abrir(f"{base}/status/hoje", autorizacao)
        texto_parcial = "\n\n" + montar_parcial(parcial if codigo == 200 else None, agora or datetime.now(UTC), dentro_do_status=True)
    texto = montar_resposta(producao_ok, dependencias, agora or datetime.now(UTC)) + texto_parcial
    _responder(telegram["token"], str(telegram["chat_id"]), texto)
    return ok
