"""Lambda assinante do tópico de avisos da equipe: manda cada aviso ao grupo do Telegram (issue #577).

O token do bot e o `chat_id` ficam no Secrets Manager (`SEGREDO_ID`, JSON com `token` e `chat_id`), nunca no código.
Se o Telegram recusar, a invocação falha e o SNS tenta de novo; o token nunca vai para o log nem para a exceção.
"""

import json
import os
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import quote

ICONES = {"info": "ℹ️", "aviso": "⚠️", "erro": "🚨"}
PRAZO_S = 10
_segredo: dict[str, str] | None = None


def _ler_segredo() -> dict[str, str]:
    global _segredo
    if _segredo is None:
        import boto3

        resposta = boto3.client("secretsmanager").get_secret_value(SecretId=os.environ["SEGREDO_ID"])
        _segredo = json.loads(resposta["SecretString"])
    return _segredo


def formatar(aviso: dict[str, Any]) -> str:
    icone = ICONES.get(aviso.get("severidade", "info"), ICONES["info"])
    linhas = [f"{icone} {aviso.get('titulo', 'Aviso')}", "", str(aviso.get("texto", ""))]
    if aviso.get("ambiente"):
        linhas.append(f"Ambiente: {aviso['ambiente']}")
    linhas += [f"{chave}: {valor}" for chave, valor in (aviso.get("dados") or {}).items()]
    if aviso.get("link"):
        linhas.append(aviso["link"])
    return "\n".join(linhas)[:4000]  # o Telegram aceita até 4096 caracteres


def _de_alarme(alarme: dict[str, Any]) -> dict[str, Any]:
    """Alarme do CloudWatch (#583): o nome do alarme já está em português e a descrição diz o que ele mede."""
    estado = alarme.get("NewStateValue", "")
    nome = str(alarme.get("AlarmName", "Alarme"))
    voltou = estado == "OK"
    return {
        "severidade": "info" if voltou else "erro",
        "titulo": f"{nome}: voltou ao normal" if voltou else nome,
        "texto": str(alarme.get("AlarmDescription") or ""),
        "ambiente": "produção",
        "dados": {"Horário": str(alarme.get("StateChangeTime", ""))[:19]} if alarme.get("StateChangeTime") else {},
        "link": f"https://sa-east-1.console.aws.amazon.com/cloudwatch/home?region=sa-east-1#alarmsV2:alarm/{quote(nome)}",
    }


def converter(mensagem: str) -> dict[str, Any]:
    """Entende o aviso da Maria (JSON), o alarme do CloudWatch (JSON com `AlarmName`) e o texto do Budgets."""
    try:
        carga = json.loads(mensagem)
    except ValueError:
        return {"severidade": "aviso", "titulo": "Orçamento da AWS", "texto": mensagem.strip()[:3000]}
    if isinstance(carga, dict) and "AlarmName" in carga:
        return _de_alarme(carga)
    return carga if isinstance(carga, dict) else {"titulo": "Aviso", "texto": str(carga)}


def enviar(token: str, chat_id: str, texto: str) -> None:
    pedido = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        method="POST",
        data=json.dumps({"chat_id": chat_id, "text": texto, "disable_web_page_preview": True}).encode("utf-8"),
        headers={"content-type": "application/json"},
    )
    try:
        with urllib.request.urlopen(pedido, timeout=PRAZO_S):  # noqa: S310 - URL fixa em https
            return
    except urllib.error.HTTPError as erro:
        raise RuntimeError(f"Telegram recusou o aviso (HTTP {erro.code})") from None
    except (urllib.error.URLError, TimeoutError, OSError) as erro:
        raise RuntimeError(f"Telegram inacessível ({type(erro).__name__})") from None


def lambda_handler(evento: dict[str, Any], _contexto: object = None) -> dict[str, int]:
    segredo = _ler_segredo()
    for registro in evento["Records"]:
        enviar(segredo["token"], segredo["chat_id"], formatar(converter(registro["Sns"]["Message"])))
    return {"enviados": len(evento["Records"])}
