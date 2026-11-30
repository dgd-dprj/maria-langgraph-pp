"""GET /status/dependencias (#581): chave própria, rota desligada sem ela, texto fixo, sem vazar exceção, URL nem token."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, date, datetime
from typing import Any

import httpx
import pytest

from maria.api import status
from maria.app import criar_app
from maria.fluxos import ID_PESSOA_PRESA, ID_VIOLENCIA_DOMESTICA
from maria.integracoes import verde

CHAVE_DO_STATUS = "chave-do-status-dos-testes"
BASE = "/status/dependencias"
SEGREDO_DO_TOKEN = "token-ficticio-do-verde"


def bearer(chave: str) -> dict[str, str]:
    return {"authorization": f"Bearer {chave}"}


@pytest.fixture(autouse=True)
def _limpar_cache() -> Iterator[None]:
    status._cache_verde = None
    yield
    status._cache_verde = None


@pytest.fixture
async def cliente_status(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[httpx.AsyncClient]:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("STATUS_API_KEY", CHAVE_DO_STATUS)
    app = criar_app(pre_aquecer=False)
    async with app.router.lifespan_context(app):
        transporte = httpx.ASGITransport(app=app, client=("127.0.0.1", 50000))
        async with httpx.AsyncClient(transport=transporte, base_url="http://127.0.0.1:3001") as c:
            yield c


def _simular(monkeypatch: pytest.MonkeyPatch, banco: dict[str, object], verde: dict[str, object]) -> None:
    async def consultar_banco() -> dict[str, object]:
        return banco

    async def consultar_verde() -> dict[str, object]:
        return verde

    monkeypatch.setattr(status, "_consultar_banco", consultar_banco)
    monkeypatch.setattr(status, "_consultar_verde", consultar_verde)


async def test_sem_a_variavel_a_rota_nao_existe(cliente: httpx.AsyncClient, auth: dict[str, str]) -> None:
    assert not status.ligado()
    assert (await cliente.get(BASE, headers=auth)).status_code == 404


async def test_so_a_chave_do_status_abre_a_rota(cliente_status: httpx.AsyncClient) -> None:
    assert (await cliente_status.get(BASE)).status_code == 401
    assert (await cliente_status.get(BASE, headers=bearer(os.environ["API_KEY"]))).status_code == 401
    assert (await cliente_status.get("/fluxos", headers=bearer(CHAVE_DO_STATUS))).status_code == 401


async def test_devolve_banco_e_verde(cliente_status: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    _simular(monkeypatch, {"ok": True, "detalhe": "respondeu"}, {"ok": False, "detalhe": "token expirado"})
    r = await cliente_status.get(BASE, headers=bearer(CHAVE_DO_STATUS))
    assert r.status_code == 200
    corpo = r.json()
    assert corpo["banco"] == {"ok": True, "detalhe": "respondeu"}
    assert corpo["verde"] == {"ok": False, "detalhe": "token expirado"}
    assert set(corpo) == {"lidoEm", "banco", "verde"}


async def test_a_subida_falha_se_a_chave_for_igual_a_outra(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STATUS_API_KEY", os.environ["API_KEY"])
    with pytest.raises(RuntimeError):
        criar_app(pre_aquecer=False)
    monkeypatch.setenv("STATUS_API_KEY", CHAVE_DO_STATUS)
    monkeypatch.setenv("VERSOES_API_KEY", CHAVE_DO_STATUS)
    with pytest.raises(RuntimeError):
        criar_app(pre_aquecer=False)


def _resposta(codigo: int, corpo: object = None) -> httpx.Response:
    return httpx.Response(codigo, json=corpo) if corpo is not None else httpx.Response(codigo, text="x")


@pytest.mark.parametrize(
    ("resposta", "ok", "detalhe"),
    [
        (_resposta(200, {"dados": {"valido": True, "expirado": False, "revogado": False}}), True, "token válido"),
        (_resposta(200, {"valido": True}), True, "token válido"),
        (_resposta(200, {"dados": {"revogado": True}}), False, "token revogado"),
        (_resposta(200, {"dados": {"expirado": True}}), False, "token expirado"),
        (_resposta(200, {"dados": {"valido": False}}), False, "token inválido"),
        (_resposta(200, {"outra": 1}), False, "resposta do Verde em formato inesperado"),
        (_resposta(200), False, "resposta do Verde ilegível"),
        (_resposta(401, {"codigo": "NAO_AUTORIZADO"}), False, "token recusado ou Verde com problema (HTTP 401)"),
        (_resposta(503), False, "token recusado ou Verde com problema (HTTP 503)"),
    ],
)
def test_leitura_do_status_do_token(resposta: httpx.Response, ok: bool, detalhe: str) -> None:
    assert status._ler_status_do_token(resposta) == {"ok": ok, "detalhe": detalhe}


AGORA = datetime(2026, 11, 30, 16, 0, tzinfo=UTC)


def test_token_valido_mostra_a_data_de_expiracao() -> None:
    corpo = {"dados": {"valido": True, "expirado": False, "revogado": False, "expiraEm": "2026-12-16T12:00:00Z"}}
    assert status._ler_status_do_token(_resposta(200, corpo), AGORA) == {
        "ok": True,
        "detalhe": "token válido até 16/12/2026 (faltam 16 dias)",
    }


def test_expiracao_em_epoca_e_aceita_e_texto_estranho_e_ignorado() -> None:
    epoca = int(datetime(2026, 12, 16, 12, tzinfo=UTC).timestamp())
    em_epoca = _resposta(200, {"dados": {"valido": True, "expiraEm": epoca}})
    assert status._ler_status_do_token(em_epoca, AGORA)["detalhe"] == "token válido até 16/12/2026 (faltam 16 dias)"
    estranho = _resposta(200, {"dados": {"valido": True, "expiraEm": "segredo-no-campo"}})
    assert status._ler_status_do_token(estranho, AGORA) == {"ok": True, "detalhe": "token válido"}


@pytest.mark.parametrize(
    ("resposta", "ok", "detalhe"),
    [
        (_resposta(200, {"dados": []}), True, "API respondeu"),
        (_resposta(200, {"dados": [{"id": 1, "tipo": "Violência Doméstica"}]}), True, "API respondeu"),
        (_resposta(200, {"outra": 1}), False, "API do Verde com formato inesperado"),
        (_resposta(200), False, "API do Verde com resposta ilegível"),
        (_resposta(500), False, "API do Verde com problema (HTTP 500)"),
    ],
)
def test_leitura_do_plantao_vigente(resposta: httpx.Response, ok: bool, detalhe: str) -> None:
    assert status._ler_plantao_vigente(resposta) == {"ok": ok, "detalhe": detalhe}


class _VerdeFalso:
    """Responde por caminho; guarda as URLs chamadas."""

    def __init__(self, respostas: dict[str, httpx.Response]) -> None:
        self.respostas = respostas
        self.chamadas: list[str] = []

    async def get(self, url: str, headers: dict[str, str]) -> httpx.Response:
        self.chamadas.append(url)
        for caminho, resposta in self.respostas.items():
            if url.endswith(caminho):
                return resposta
        raise AssertionError(f"chamada inesperada: {url}")


TOKEN_OK = _resposta(200, {"dados": {"valido": True, "expirado": False, "revogado": False}})
PLANTAO_OK = _resposta(200, {"dados": []})


async def test_verde_ok_precisa_da_api_e_do_token(monkeypatch: pytest.MonkeyPatch) -> None:
    falso = _VerdeFalso({"/plantao/vigente": PLANTAO_OK, "/autenticacao/token/status": TOKEN_OK})
    monkeypatch.setattr(status, "obter_cliente_http", lambda: falso)
    assert await status._consultar_verde() == {"ok": True, "detalhe": "API respondeu; token válido"}


async def test_token_valido_mas_api_fora_deixa_o_verde_vermelho(monkeypatch: pytest.MonkeyPatch) -> None:
    falso = _VerdeFalso({"/plantao/vigente": _resposta(503), "/autenticacao/token/status": TOKEN_OK})
    monkeypatch.setattr(status, "obter_cliente_http", lambda: falso)
    resultado = await status._consultar_verde()
    assert resultado == {"ok": False, "detalhe": "API do Verde com problema (HTTP 503); token válido"}


async def test_verde_sem_resposta_nao_vaza_a_excecao(monkeypatch: pytest.MonkeyPatch) -> None:
    class Cliente:
        async def get(self, url: str, headers: dict[str, str]) -> httpx.Response:
            raise httpx.ConnectError(f"falha em {url} com {headers['authorization']}")

    monkeypatch.setattr(status, "obter_cliente_http", lambda: Cliente())
    monkeypatch.setattr(verde, "VERDE_JWT_TOKEN", SEGREDO_DO_TOKEN)
    resultado = await status._consultar_verde()
    assert resultado == {"ok": False, "detalhe": "sem resposta do Verde; sem resposta do Verde"}
    assert SEGREDO_DO_TOKEN not in str(resultado)


async def test_verde_so_e_consultado_uma_vez_a_cada_30_segundos(monkeypatch: pytest.MonkeyPatch) -> None:
    falso = _VerdeFalso({"/plantao/vigente": PLANTAO_OK, "/autenticacao/token/status": TOKEN_OK})
    monkeypatch.setattr(status, "obter_cliente_http", lambda: falso)
    assert (await status._consultar_verde())["ok"] is True
    assert (await status._consultar_verde())["ok"] is True
    assert len(falso.chamadas) == 2  # uma rodada: plantão e token
    assert {c.rsplit("/", 2)[-2] + "/" + c.rsplit("/", 1)[-1] for c in falso.chamadas} == {"plantao/vigente", "token/status"}


async def test_banco_fora_nao_vaza_a_excecao(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://usuario:senha-ficticia@host-que-nao-existe.invalid/db")

    class PoolQuebrado:
        def connection(self) -> object:
            raise RuntimeError("senha-ficticia no erro")

        async def close(self) -> None:
            return None

    monkeypatch.setattr(status, "criar_pool", lambda url: PoolQuebrado())
    assert await status._consultar_banco() == {"ok": False, "detalhe": "falha ao consultar"}


async def test_banco_abre_o_pool_antes_de_consultar(monkeypatch: pytest.MonkeyPatch) -> None:
    """O `criar_pool` devolve o pool fechado (`open=False`); sem `open()` toda consulta falha (visto em produção em 30/11)."""
    monkeypatch.setenv("DATABASE_URL", "postgresql://usuario:senha-ficticia@host.invalid/db")
    eventos: list[str] = []

    class Conexao:
        async def execute(self, _sql: str) -> None:
            eventos.append("select")

    class Contexto:
        async def __aenter__(self) -> Conexao:
            return Conexao()

        async def __aexit__(self, *_: object) -> None:
            return None

    class PoolFechadoAteAbrir:
        aberto = False

        async def open(self) -> None:
            self.aberto = True
            eventos.append("open")

        def connection(self) -> Contexto:
            if not self.aberto:
                raise RuntimeError("pool fechado")
            return Contexto()

        async def close(self) -> None:
            eventos.append("close")

    monkeypatch.setattr(status, "criar_pool", lambda url: PoolFechadoAteAbrir())
    assert await status._consultar_banco() == {"ok": True, "detalhe": "respondeu"}
    assert eventos == ["open", "select", "close"]


def test_resumo_do_dia_so_leva_contagens_e_separa_os_erros() -> None:
    linhas: list[dict[str, Any]] = [
        {
            "fluxo": ID_PESSOA_PRESA,
            "status_final": "concluido",
            "destino": "agendamento",
            "motivo_handoff": None,
            "total": 2,
            "tokens": 10,
        },
        {
            "fluxo": ID_PESSOA_PRESA,
            "status_final": "handoff_humano",
            "destino": "atendimento_humano",
            "motivo_handoff": "falha_envio_email",
            "total": 1,
            "tokens": 0,
        },
        {"fluxo": ID_VIOLENCIA_DOMESTICA, "status_final": None, "destino": None, "motivo_handoff": None, "total": 3, "tokens": 5},
        {
            "fluxo": "00000000-0000-0000-0000-000000000000",
            "status_final": "handoff_humano",
            "destino": "atendimento_humano",
            "motivo_handoff": "rg_nao_encontrado",
            "total": 1,
            "tokens": 0,
        },
    ]
    redirecionados = [{"tipo_caso": "outros", "total": 4}, {"tipo_caso": "saude", "total": 1}]
    assert status.resumir_hoje(linhas, redirecionados) == {
        "total": 7,
        "porFluxo": {"Pessoa presa": 3, "Violência doméstica": 3, "Outros": 1},
        "porSituacao": {"concluido": 2, "handoff_humano": 2, "em_andamento": 3},
        "porDestino": {"agendamento": 2, "atendimento_humano": 2},
        "handoffPorMotivo": {"falha_envio_email": 1, "rg_nao_encontrado": 1},
        "errosDoSistema": {"total": 1, "porMotivo": {"falha_envio_email": 1}},
        "tokens": 15,
        "voltaramParaTykhe": {"total": 5, "porTipoCaso": {"outros": 4, "saude": 1}},
    }


async def test_rota_hoje_exige_a_chave_e_nao_vaza_a_excecao(cliente_status: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    assert (await cliente_status.get("/status/hoje")).status_code == 401
    monkeypatch.setenv("DATABASE_URL", "postgresql://usuario:senha-ficticia@host.invalid/db")

    class PoolQuebrado:
        async def open(self) -> None:
            raise RuntimeError("senha-ficticia no erro")

        async def close(self) -> None:
            return None

    monkeypatch.setattr(status, "criar_pool", lambda url: PoolQuebrado())
    res = await cliente_status.get("/status/hoje", headers=bearer(CHAVE_DO_STATUS))
    assert res.status_code == 200
    assert res.json()["ok"] is False and res.json()["detalhe"] == "falha ao consultar"
    assert "senha-ficticia" not in res.text


async def test_rota_hoje_aceita_o_dia_e_recusa_dia_ruim(cliente_status: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    chamados: list[date | None] = []
    meses: list[tuple[int, int] | None] = []

    async def consultar(dia: date | None = None, mes: tuple[int, int] | None = None) -> dict[str, object]:
        chamados.append(dia)
        meses.append(mes)
        return {"ok": True, "total": 0}

    monkeypatch.setattr(status, "_consultar_hoje", consultar)
    cab = bearer(CHAVE_DO_STATUS)
    res = await cliente_status.get("/status/hoje", params={"dia": "2026-11-29"}, headers=cab)
    assert res.status_code == 200 and res.json()["dia"] == "2026-11-29"
    assert chamados == [date(2026, 11, 29)]
    assert (await cliente_status.get("/status/hoje", params={"dia": "ontem"}, headers=cab)).status_code == 400
    assert (await cliente_status.get("/status/hoje", params={"dia": "2999-01-01"}, headers=cab)).status_code == 400
    assert len(chamados) == 1


def test_janela_do_dia_e_de_brasilia() -> None:
    inicio, fim = status.janela_do_dia(date(2026, 11, 29))
    assert inicio.isoformat() == "2026-11-29T00:00:00-03:00" and fim.isoformat() == "2026-11-30T00:00:00-03:00"


async def test_rota_hoje_aceita_o_mes_e_recusa_mes_ruim(cliente_status: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    pedidos: list[tuple[int, int] | None] = []

    async def consultar(dia: date | None = None, mes: tuple[int, int] | None = None) -> dict[str, object]:
        pedidos.append(mes)
        return {"ok": True, "total": 0}

    monkeypatch.setattr(status, "_consultar_hoje", consultar)
    cab = bearer(CHAVE_DO_STATUS)
    res = await cliente_status.get("/status/hoje", params={"mes": "2026-10"}, headers=cab)
    assert res.status_code == 200 and res.json()["mes"] == "2026-10" and pedidos == [(2026, 10)]
    for ruim in ("2026-13", "outubro", "2026-1", "2999-01"):
        assert (await cliente_status.get("/status/hoje", params={"mes": ruim}, headers=cab)).status_code == 400
    assert (await cliente_status.get("/status/hoje", params={"mes": "2026-10", "dia": "2026-10-01"}, headers=cab)).status_code == 400
    assert len(pedidos) == 1


def test_janela_do_mes_e_de_brasilia() -> None:
    inicio, fim = status.janela_do_mes(2026, 11)
    assert inicio.isoformat() == "2026-11-01T00:00:00-03:00" and fim.isoformat() == "2026-12-01T00:00:00-03:00"
    assert status.janela_do_mes(2026, 12)[1].isoformat() == "2027-01-01T00:00:00-03:00"
