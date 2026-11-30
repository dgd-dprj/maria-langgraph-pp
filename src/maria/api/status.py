"""GET /status/dependencias e /status/hoje: dependências e parcial do dia, para `/status` (#581) e `/hoje` (#595) do bot do Telegram.

Só leitura. Autenticação própria (`STATUS_API_KEY`, Bearer), diferente da `API_KEY` da Tykhe e da `VERSOES_API_KEY`: uma não
abre as rotas da outra. Sem `STATUS_API_KEY` a rota não existe (404), como a leitura das versões (#547). Fica fora do /docs
público (sem tags).

A resposta tem só `ok` e um texto fixo por dependência: nunca mensagem de exceção, URL, token nem dado do assistido. O
Verde é consultado por duas leituras sem dado de pessoa, no máximo 1 vez a cada 30 s: `GET /plantao/vigente` (a API responde de verdade) e
`GET /autenticacao/token/status` (token válido, com a data de expiração).
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta, timezone
from datetime import time as hora_do_dia
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import psycopg

from maria.api.pipeline import Contexto, Resposta, Rota
from maria.fluxos import ID_PESSOA_PRESA, ID_PROBLEMAS_PLANO_SAUDE, ID_VIOLENCIA_DOMESTICA
from maria.integracoes import verde
from maria.integracoes.cliente_http import obter_cliente_http
from maria.shared.avisos_equipe import MOTIVOS_DE_ERRO
from maria.shared.pool import criar_pool

CHAVE = "status"
PRAZO_BANCO_S = 3.0
PRAZO_VERDE_S = 5.0
CACHE_VERDE_S = 30.0
PRAZO_HOJE_S = 5.0
FLUXOS = {ID_PESSOA_PRESA: "Pessoa presa", ID_VIOLENCIA_DOMESTICA: "Violência doméstica", ID_PROBLEMAS_PLANO_SAUDE: "Plano de saúde"}
# Erros do sistema no resumo do dia: os do aviso por handoff (#579) mais o Verde fora (que o aviso trata à parte).
MOTIVOS_DE_ERRO_DO_DIA = MOTIVOS_DE_ERRO | {"falha_infra_verde"}
FUSO_DO_DIA = "America/Sao_Paulo"
# #595: os que voltaram para a Tykhe (`redirecionado` + `tipoCaso`) não criam atendimento; a tabela guarda só data e tipoCaso.
SQL_REDIRECIONADOS_HOJE = """
SELECT tipo_caso, count(*) AS total FROM redirecionamentos_tykhe
WHERE criado_em >= %s AND criado_em < %s
GROUP BY 1
"""
# Só agregados: `chat_id` nunca é lido. O dia é o de Brasília (00:00 até 24:00), sobre os atendimentos criados nele.
SQL_HOJE = """
SELECT flow_id::text AS fluxo, status_final, destino, motivo_handoff, count(*) AS total,
       coalesce(sum(tokens_total), 0) AS tokens
FROM atendimentos
WHERE criado_em >= %s AND criado_em < %s
GROUP BY 1, 2, 3, 4
"""

_cache_verde: tuple[float, dict[str, Any]] | None = None


def chave_configurada() -> str | None:
    return os.environ.get("STATUS_API_KEY") or None


def ligado() -> bool:
    return chave_configurada() is not None


async def _consultar_banco() -> dict[str, Any]:
    url = os.environ.get("DATABASE_URL")
    if not url:
        return {"ok": False, "detalhe": "banco não configurado"}
    pool = criar_pool(url)
    try:
        async with asyncio.timeout(PRAZO_BANCO_S):
            await pool.open()  # o criar_pool devolve o pool fechado
            async with pool.connection() as conexao:
                await conexao.execute("SELECT 1")
        return {"ok": True, "detalhe": "respondeu"}
    except TimeoutError:
        return {"ok": False, "detalhe": "sem resposta em 3 s"}
    except Exception:
        return {"ok": False, "detalhe": "falha ao consultar"}
    finally:
        with contextlib.suppress(Exception):
            await pool.close()


def _data_de_expiracao(valor: object) -> datetime | None:
    """`expiraEm` do Verde: texto ISO ou época (s ou ms). Qualquer outra coisa vira None (nada é repetido na resposta)."""
    try:
        if isinstance(valor, (int, float)) and not isinstance(valor, bool):
            return datetime.fromtimestamp(valor / 1000 if valor > 1e11 else valor, UTC)
        if isinstance(valor, str):
            data = datetime.fromisoformat(valor.replace("Z", "+00:00"))
            return data if data.tzinfo else data.replace(tzinfo=timezone(timedelta(hours=-3)))
    except (ValueError, OverflowError, OSError):
        return None
    return None


def _validade_do_token(expira_em: object, agora: datetime) -> str:
    data = _data_de_expiracao(expira_em)
    if data is None:
        return "token válido"
    brasilia = timezone(timedelta(hours=-3))
    dias = (data.astimezone(brasilia).date() - agora.astimezone(brasilia).date()).days
    return f"token válido até {data.astimezone(brasilia):%d/%m/%Y} (faltam {dias} dias)"


def _ler_status_do_token(res: httpx.Response, agora: datetime | None = None) -> dict[str, Any]:
    if res.status_code != 200:
        return {"ok": False, "detalhe": f"token recusado ou Verde com problema (HTTP {res.status_code})"}
    try:
        corpo = res.json()
    except ValueError:
        return {"ok": False, "detalhe": "resposta do Verde ilegível"}
    status = corpo.get("dados", corpo) if isinstance(corpo, dict) else None
    if not isinstance(status, dict) or not ({"valido", "expirado", "revogado"} & status.keys()):
        return {"ok": False, "detalhe": "resposta do Verde em formato inesperado"}
    if status.get("revogado"):
        return {"ok": False, "detalhe": "token revogado"}
    if status.get("expirado"):
        return {"ok": False, "detalhe": "token expirado"}
    if status.get("valido") is False:
        return {"ok": False, "detalhe": "token inválido"}
    return {"ok": True, "detalhe": _validade_do_token(status.get("expiraEm"), agora or datetime.now(UTC))}


def _ler_plantao_vigente(res: httpx.Response) -> dict[str, Any]:
    """`GET /plantao/vigente`: sem parâmetro e sem dado de pessoa; lista vazia (fora de plantão) também é 200. Só o formato conta."""
    if res.status_code != 200:
        return {"ok": False, "detalhe": f"API do Verde com problema (HTTP {res.status_code})"}
    try:
        corpo = res.json()
    except ValueError:
        return {"ok": False, "detalhe": "API do Verde com resposta ilegível"}
    if not isinstance(corpo, dict) or not isinstance(corpo.get("dados"), list):
        return {"ok": False, "detalhe": "API do Verde com formato inesperado"}
    return {"ok": True, "detalhe": "API respondeu"}


async def _chamar_verde(caminho: str, ler: Callable[[httpx.Response], dict[str, Any]]) -> dict[str, Any]:
    try:
        async with asyncio.timeout(PRAZO_VERDE_S):
            res = await obter_cliente_http().get(
                f"{verde.VERDE_API_URL.rstrip('/')}{caminho}",
                headers={
                    "accept": "application/json",
                    "authorization": f"Bearer {verde.VERDE_JWT_TOKEN}",
                    "x-client-id": verde.VERDE_CLIENT_ID,
                },
            )
        return ler(res)
    except TimeoutError:
        return {"ok": False, "detalhe": "sem resposta em 5 s"}
    except Exception:
        return {"ok": False, "detalhe": "sem resposta do Verde"}


async def _consultar_verde() -> dict[str, Any]:
    """Uma linha para o /status: a API responde (plantão vigente) e o token vale (com a data de expiração)."""
    global _cache_verde
    agora = time.monotonic()
    if _cache_verde is not None and agora - _cache_verde[0] < CACHE_VERDE_S:
        return _cache_verde[1]
    api, token = await asyncio.gather(
        _chamar_verde("/plantao/vigente", _ler_plantao_vigente),
        _chamar_verde("/autenticacao/token/status", _ler_status_do_token),
    )
    resultado = {"ok": bool(api["ok"] and token["ok"]), "detalhe": f"{api['detalhe']}; {token['detalhe']}"}
    _cache_verde = (agora, resultado)
    return resultado


def _somar(destino: dict[str, int], chave: str, valor: int) -> None:
    destino[chave] = destino.get(chave, 0) + valor


def resumir_hoje(linhas: list[dict[str, Any]], redirecionados: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Junta as linhas agregadas do banco no corpo de `GET /status/hoje`. Só nomes de categoria e números."""
    por_fluxo: dict[str, int] = {}
    por_situacao: dict[str, int] = {}
    por_destino: dict[str, int] = {}
    handoff_por_motivo: dict[str, int] = {}
    erros_por_motivo: dict[str, int] = {}
    total = tokens = 0
    for linha in linhas:
        n = int(linha["total"])
        total += n
        tokens += int(linha["tokens"])
        _somar(por_fluxo, FLUXOS.get(str(linha["fluxo"]), "Outros"), n)
        _somar(por_situacao, str(linha["status_final"] or "em_andamento"), n)
        if linha["destino"]:
            _somar(por_destino, str(linha["destino"]), n)
        motivo = linha["motivo_handoff"]
        if motivo:
            _somar(handoff_por_motivo, str(motivo), n)
            if motivo in MOTIVOS_DE_ERRO_DO_DIA:
                _somar(erros_por_motivo, str(motivo), n)
    por_tipo_caso = {str(r["tipo_caso"]): int(r["total"]) for r in redirecionados or []}
    return {
        "total": total,
        "porFluxo": por_fluxo,
        "porSituacao": por_situacao,
        "porDestino": por_destino,
        "handoffPorMotivo": handoff_por_motivo,
        "errosDoSistema": {"total": sum(erros_por_motivo.values()), "porMotivo": erros_por_motivo},
        "tokens": tokens,
        "voltaramParaTykhe": {"total": sum(por_tipo_caso.values()), "porTipoCaso": por_tipo_caso},
    }


def janela_do_dia(dia: date | None = None) -> tuple[datetime, datetime]:
    """Início e fim (exclusivo) do dia de Brasília; sem `dia`, o de hoje."""
    fuso = ZoneInfo(FUSO_DO_DIA)
    dia = dia or datetime.now(fuso).date()
    inicio = datetime.combine(dia, hora_do_dia.min, tzinfo=fuso)
    return inicio, datetime.combine(dia + timedelta(days=1), hora_do_dia.min, tzinfo=fuso)


def janela_do_mes(ano: int, mes: int) -> tuple[datetime, datetime]:
    """Início e fim (exclusivo) do mês de Brasília."""
    fuso = ZoneInfo(FUSO_DO_DIA)
    proximo = date(ano + (mes == 12), mes % 12 + 1, 1)
    return datetime.combine(date(ano, mes, 1), hora_do_dia.min, tzinfo=fuso), datetime.combine(proximo, hora_do_dia.min, tzinfo=fuso)


async def _consultar_hoje(dia: date | None = None, mes: tuple[int, int] | None = None) -> dict[str, Any]:
    url = os.environ.get("DATABASE_URL")
    if not url:
        return {"ok": False, "detalhe": "banco não configurado"}
    janela = janela_do_mes(*mes) if mes else janela_do_dia(dia)
    pool = criar_pool(url)
    try:
        async with asyncio.timeout(PRAZO_HOJE_S):
            await pool.open()
            async with pool.connection() as conexao:
                cursor = await conexao.execute(SQL_HOJE, janela)
                linhas = await cursor.fetchall()
                try:
                    cursor = await conexao.execute(SQL_REDIRECIONADOS_HOJE, janela)
                    redirecionados = await cursor.fetchall()
                except psycopg.errors.UndefinedTable:
                    redirecionados = []  # ainda nenhum redirecionamento registrado desde o deploy: a tabela nasce no primeiro
        return {"ok": True, **resumir_hoje(linhas, redirecionados)}
    except TimeoutError:
        return {"ok": False, "detalhe": "sem resposta em 5 s"}
    except Exception:
        return {"ok": False, "detalhe": "falha ao consultar"}
    finally:
        with contextlib.suppress(Exception):
            await pool.close()


def _ler_mes(texto: str) -> tuple[int, int] | None:
    try:
        ano, mes = (int(parte) for parte in texto.split("-"))
        date(ano, mes, 1)
    except ValueError:
        return None
    return (ano, mes) if len(texto) == 7 else None


async def _hoje(ctx: Contexto) -> Resposta:
    """Sem parâmetro, o dia de hoje; `?dia=AAAA-MM-DD` ou `?mes=AAAA-MM` devolvem aquele período fechado (resumos diário e mensal,
    #587). Período futuro, mal escrito, ou `dia` junto com `mes`: 400."""
    agora = datetime.now(ZoneInfo(FUSO_DO_DIA))
    if "dia" in ctx.consulta and "mes" in ctx.consulta:
        return Resposta(400, {"erro": "use dia ou mes, não os dois"})
    if "mes" in ctx.consulta:
        mes = _ler_mes(str(ctx.consulta["mes"]))
        if mes is None:
            return Resposta(400, {"erro": "mes deve ser AAAA-MM"})
        if mes > (agora.year, agora.month):
            return Resposta(400, {"erro": "mes no futuro"})
        return Resposta(
            200, {"lidoEm": datetime.now(UTC).isoformat(), "mes": f"{mes[0]:04d}-{mes[1]:02d}", **await _consultar_hoje(mes=mes)}
        )
    dia = None
    if "dia" in ctx.consulta:
        try:
            dia = date.fromisoformat(str(ctx.consulta["dia"]))
        except ValueError:
            return Resposta(400, {"erro": "dia deve ser AAAA-MM-DD"})
        if dia > agora.date():
            return Resposta(400, {"erro": "dia no futuro"})
    return Resposta(200, {"lidoEm": datetime.now(UTC).isoformat(), "dia": (dia or agora.date()).isoformat(), **await _consultar_hoje(dia)})


async def _dependencias(_ctx: Contexto) -> Resposta:
    banco, verde_status = await asyncio.gather(_consultar_banco(), _consultar_verde())
    return Resposta(200, {"lidoEm": datetime.now(UTC).isoformat(), "banco": banco, "verde": verde_status})


ROTAS: tuple[Rota, ...] = (
    Rota("GET", "/status/dependencias", _dependencias, chave=CHAVE),
    Rota("GET", "/status/hoje", _hoje, chave=CHAVE),
)
