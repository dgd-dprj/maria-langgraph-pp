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
COMANDOS = {"/status", "/hoje", "/ontem", "/mes"}
_MESES = ("jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez")
_MESES_POR_EXTENSO = (
    "janeiro",
    "fevereiro",
    "março",
    "abril",
    "maio",
    "junho",
    "julho",
    "agosto",
    "setembro",
    "outubro",
    "novembro",
    "dezembro",
)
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


# o painel (painel.py) não é importado aqui: o Pillow é opcional; por isso o mapa se repete lá
ROTULOS = {"handoff_humano": "atendimento humano"}


def _lista(contagens: Any) -> str:
    """{"a": 3, "b": 1} vira "a 3 · b 1", do maior para o menor; vazio vira "nenhum"."""
    if not isinstance(contagens, dict) or not contagens:
        return "nenhum"
    pares = sorted(((str(k), v) for k, v in contagens.items() if isinstance(v, int)), key=lambda par: (-par[1], par[0]))
    return " · ".join(f"{ROTULOS.get(nome) or nome.replace('_', ' ')} {n}" for nome, n in pares) or "nenhum"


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


def _responder(token: str, chat_id: str, texto: str, silencioso: bool = False) -> None:
    """`silencioso`: a resposta a um comando chega sem som nem vibração (#611); o resumo agendado e os alertas notificam."""
    pedido = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        method="POST",
        data=json.dumps({"chat_id": chat_id, "text": texto, "disable_web_page_preview": True, "disable_notification": silencioso}).encode(
            "utf-8"
        ),
        headers={"content-type": "application/json"},
    )
    try:
        with urllib.request.urlopen(pedido, timeout=PRAZO_S):
            return
    except urllib.error.HTTPError as erro:
        raise RuntimeError(f"Telegram recusou a resposta (HTTP {erro.code})") from None
    except (urllib.error.URLError, TimeoutError, OSError) as erro:
        raise RuntimeError(f"Telegram inacessível ({type(erro).__name__})") from None


def _enviar_foto(token: str, chat_id: str, png: bytes, legenda: str, silencioso: bool = False) -> None:
    """`sendPhoto` com o PNG no corpo (multipart); o Telegram guarda a imagem, a Lambda não."""
    limite = "----avisosbot" + os.urandom(8).hex()
    mudo = "true" if silencioso else "false"
    partes = b"".join(
        [
            f'--{limite}\r\nContent-Disposition: form-data; name="chat_id"\r\n\r\n{chat_id}\r\n'.encode(),
            f'--{limite}\r\nContent-Disposition: form-data; name="caption"\r\n\r\n{legenda[:1000]}\r\n'.encode(),
            f'--{limite}\r\nContent-Disposition: form-data; name="disable_notification"\r\n\r\n{mudo}\r\n'.encode(),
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


def _painel_ou_texto(token: str, chat_id: str, legenda: str, texto: str, silencioso: bool = False, **desenho: Any) -> None:
    """Manda o painel em imagem, com `legenda`; se o Pillow não está na Lambda ou o desenho falha, manda `texto`."""
    try:
        import painel  # ao lado, no pacote da Lambda; o Pillow vem da layer

        png = painel.desenhar(**desenho)
    except Exception:
        _responder(token, chat_id, texto + "\n(não consegui montar a imagem)", silencioso)
        return
    _enviar_foto(token, chat_id, png, legenda, silencioso)


def _corpo(res: tuple[int, Any]) -> dict[str, Any] | None:
    return res[1] if res[0] == 200 and isinstance(res[1], dict) else None


def _texto_do_resumo(dados: Any, titulo: str) -> str:
    """O resumo sem imagem: as mesmas contagens do `/hoje`, com o título do período fechado."""
    corpo = montar_parcial(dados if isinstance(dados, dict) else None, datetime.now(UTC), dentro_do_status=True)
    return corpo.replace("Parcial do dia (desde 00:00)", titulo, 1)


def _legenda(dados: dict[str, Any], titulo: str) -> str:
    if dados.get("ok") is not True or not isinstance(dados.get("total"), int):
        return f"{titulo}\n\n❌ Não consegui consultar o banco."
    erros = (dados.get("errosDoSistema") or {}).get("total", 0)
    humano = sum(n for n in (dados.get("handoffPorMotivo") or {}).values() if isinstance(n, int))
    return f"{titulo}\n\n{dados['total']} atendimentos · {humano} foram ao humano · {erros} por erro do sistema"


def resumo_do_dia(base: str, chave: str, token: str, chat_id: str, agora: datetime, silencioso: bool = False) -> None:
    """O resumo do dia anterior: consulta `/status/hoje?dia=` (ontem e anteontem) e manda o painel em imagem, com legenda."""
    brasilia = agora.astimezone(timezone(timedelta(hours=-3))).date()
    ontem, anteontem = brasilia - timedelta(days=1), brasilia - timedelta(days=2)
    autorizacao = {"authorization": f"Bearer {chave}"}
    dados = _corpo(_abrir(f"{base}/status/hoje?dia={ontem.isoformat()}", autorizacao)) or {"ok": False}
    anterior = _corpo(_abrir(f"{base}/status/hoje?dia={anteontem.isoformat()}", autorizacao))
    titulo = f"Resumo de {ontem:%d/%m} (Brasília)"
    _painel_ou_texto(
        token,
        chat_id,
        _legenda(dados, titulo),
        _texto_do_resumo(dados, titulo),
        silencioso,
        dados=dados,
        titulo=f"Resumo de {ontem.day} de {_MESES[ontem.month - 1]} de {ontem.year}",
        subtitulo="Produção, dia fechado (Brasília). Só contagens, sem dado de assistido.",
        anterior=anterior if anterior and anterior.get("ok") is True else None,
        rotulo_anterior="anteontem",
        lido_em=agora,
        vazio="Nenhum atendimento neste dia.",
    )


def resumo_do_mes(base: str, chave: str, token: str, chat_id: str, agora: datetime, silencioso: bool = False) -> None:
    """O resumo do mês anterior (dia 1º, 10h): `/status/hoje?mes=` do mês fechado e do anterior a ele, para o comparativo."""
    brasilia = agora.astimezone(timezone(timedelta(hours=-3))).date()
    ano, mes = (brasilia.year - 1, 12) if brasilia.month == 1 else (brasilia.year, brasilia.month - 1)
    ano_ant, mes_ant = (ano - 1, 12) if mes == 1 else (ano, mes - 1)
    autorizacao = {"authorization": f"Bearer {chave}"}
    dados = _corpo(_abrir(f"{base}/status/hoje?mes={ano:04d}-{mes:02d}", autorizacao)) or {"ok": False}
    anterior = _corpo(_abrir(f"{base}/status/hoje?mes={ano_ant:04d}-{mes_ant:02d}", autorizacao))
    titulo = f"Resumo de {_MESES_POR_EXTENSO[mes - 1]} de {ano} (Brasília)"
    _painel_ou_texto(
        token,
        chat_id,
        _legenda(dados, titulo),
        _texto_do_resumo(dados, titulo),
        silencioso,
        dados=dados,
        titulo=f"Resumo de {_MESES_POR_EXTENSO[mes - 1]} de {ano}",
        subtitulo="Produção, mês fechado (Brasília). Só contagens, sem dado de assistido.",
        anterior=anterior if anterior and anterior.get("ok") is True else None,
        rotulo_anterior="mês anterior",
        lido_em=agora,
        vazio="Nenhum atendimento neste mês.",
    )


def _parcial_de_hoje(base: str, chave: str, token: str, chat_id: str, agora: datetime, silencioso: bool = False) -> None:
    """`/hoje`: a parcial do dia em imagem; a legenda é o texto de sempre."""
    dados = _corpo(_abrir(f"{base}/status/hoje", {"authorization": f"Bearer {chave}"})) or {"ok": False}
    hora = agora.astimezone(timezone(timedelta(hours=-3)))
    texto = montar_parcial(dados, agora)
    _painel_ou_texto(
        token,
        chat_id,
        texto,
        texto,
        silencioso,
        dados=dados,
        titulo=f"Parcial de hoje, {hora:%d/%m}",
        subtitulo=f"Desde 00:00 até {hora:%H:%M} (Brasília). Só contagens, sem dado de assistido.",
        lido_em=agora,
        vazio="Nenhum atendimento ainda hoje.",
    )


def _status_completo(base: str, chave: str, token: str, chat_id: str, agora: datetime, silencioso: bool = False) -> None:
    """`/status`: só a saúde do sistema (Produção, Banco, Verde e a validade do token), em texto e rápido."""
    producao_ok = _abrir(f"{base}/health", {})[0] == 200
    dependencias = _corpo(_abrir(f"{base}/status/dependencias", {"authorization": f"Bearer {chave}"})) if producao_ok else None
    _responder(token, chat_id, montar_resposta(producao_ok, dependencias, agora), silencioso)


def _cabecalho(evento: dict[str, Any], nome: str) -> str:
    return next((str(v) for k, v in (evento.get("headers") or {}).items() if k.lower() == nome), "")


def lambda_handler(evento: dict[str, Any], _contexto: object = None, agora: datetime | None = None) -> dict[str, Any]:
    ok = {"statusCode": 200, "body": ""}
    agora = agora or datetime.now(UTC)
    agendado = evento.get("resumo_diario") is True or evento.get("resumo_mensal") is True
    if agendado:  # a agenda do EventBridge (#587), sem webhook nem cabeçalho
        telegram, bot = _segredo("SEGREDO_TELEGRAM"), _segredo("SEGREDO_BOT")
        enviar = resumo_do_mes if evento.get("resumo_mensal") is True else resumo_do_dia
        enviar(os.environ["URL_PRODUCAO"].rstrip("/"), bot["status_api_key"], telegram["token"], str(telegram["chat_id"]), agora)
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
    quem = (base, bot["status_api_key"], telegram["token"], str(telegram["chat_id"]), agora)
    {"/ontem": resumo_do_dia, "/mes": resumo_do_mes, "/hoje": _parcial_de_hoje, "/status": _status_completo}[comando](
        *quem, silencioso=True
    )
    return ok
