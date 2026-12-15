"""#735: na pessoa presa, o andamento do processo (texto da #733) vem logo depois do número, junto da pergunta do RG.

Só dados fictícios; Verde falso; checkpointer em memória.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

import httpx
import pytest

from maria.fluxos.pessoa_presa import graph as grafo_pp
from maria.fluxos.pessoa_presa.graph import obter_grafo as obter_pp
from tests.fluxos.conftest import Fluxo, texto
from tests.fluxos.test_spec_fluxos import APENADO, _rotas_pp
from tests.integracoes.conftest import TransporteFalso

NUMERO = "0000088-95.2026.8.19.0010"
PROCESSO = {
    "id": 31,
    "origem": "SEEU",
    "nomeAssunto": "Assunto de Teste",
    "nomeOrgaoJulgador": "Vara de Teste",
    "movimentos": [
        {"titulo": "Juntada", "data": "2026-12-01T10:00:00.000Z", "traducao": "Um documento foi anexado."},
        {"titulo": "Audiência", "data": "2026-12-10T10:00:00.000Z", "traducao": "Audiência marcada."},
    ],
}
ANDAMENTO = (
    "Encontrei o seu processo (assunto: Assunto de Teste; órgão: Vara de Teste). Últimas movimentações:\n"
    "- 10/12/2026: Audiência marcada.\n"
    "- 01/12/2026: Um documento foi anexado."
)


def _verde(verde: TransporteFalso, processo: dict[str, object], apenado: dict[str, object] | None = None) -> None:
    rotas = _rotas_pp(apenado=apenado or APENADO)

    async def responder(requisicao: httpx.Request) -> httpx.Response:
        caminho = requisicao.url.raw_path.decode().removeprefix("/api/integra")
        if caminho.startswith("/processo/consultar/"):
            return httpx.Response(200, json={"dados": processo})
        for (metodo, prefixo), (st, corpo) in rotas.items():
            if requisicao.method == metodo and caminho.startswith(prefixo):
                return httpx.Response(st, json=corpo)
        return httpx.Response(404, json={"dados": None})

    verde.tratador = responder


async def _ate_o_rg(chat: str) -> dict[str, Any]:
    f = Fluxo(obter_pp(), chat)
    await f.iniciar()
    return await f.responder("true", NUMERO)


@pytest.fixture(autouse=True)
def _sem_consultas_de_outros_testes() -> None:
    grafo_pp._consultas_processo.clear()


async def test_o_andamento_vem_logo_depois_do_numero_junto_da_pergunta_do_rg(verde_real: TransporteFalso) -> None:
    _verde(verde_real, PROCESSO)
    r = await _ate_o_rg("teste-735-ok")
    assert texto(r).startswith(ANDAMENTO)
    assert re.search("RG da pessoa presa", texto(r))


async def test_o_andamento_sai_uma_vez_so_e_o_fluxo_segue_igual(verde_real: TransporteFalso) -> None:
    _verde(verde_real, PROCESSO)
    f = Fluxo(obter_pp(), "teste-735-uma-vez")
    await f.iniciar()
    await f.responder("true", NUMERO)
    r = await f.responder("abc")  # RG recusado pelo formato: a pergunta nova não repete o andamento
    assert "Audiência marcada" not in texto(r)
    r = await f.responder("11111111111", "true", "amigo")
    assert r["statusFinal"] == "concluido"
    assert "andamentoProcesso" not in r.get("metadados", {})


async def test_sem_movimentos_pergunta_o_rg_como_antes(verde_real: TransporteFalso) -> None:
    _verde(verde_real, {"id": 31, "origem": "SEEU", "movimentos": []})
    r = await _ate_o_rg("teste-735-vazio")
    assert "Encontrei o seu processo" not in texto(r)
    assert re.search("RG da pessoa presa", texto(r))


async def test_verde_lento_nao_trava_nem_mostra_andamento(verde_real: TransporteFalso, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(grafo_pp, "PRAZO_ANDAMENTO_S", 0.05)
    liberar = asyncio.Event()

    async def responder(requisicao: httpx.Request) -> httpx.Response:
        caminho = requisicao.url.raw_path.decode().removeprefix("/api/integra")
        if caminho.startswith("/processo/consultar/"):
            await liberar.wait()
            return httpx.Response(200, json={"dados": PROCESSO})
        return httpx.Response(404, json={"dados": None})

    verde_real.tratador = responder
    r = await asyncio.wait_for(_ate_o_rg("teste-735-lento"), timeout=5)
    assert "Encontrei o seu processo" not in texto(r)
    assert re.search("RG da pessoa presa", texto(r))
    liberar.set()
