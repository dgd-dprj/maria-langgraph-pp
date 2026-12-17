"""#635: na violência doméstica, a consulta lenta do processo no Verde não segura a resposta (a Tykhe desiste em ~11 s).

Verde falso; checkpointer em memória.
"""

import asyncio
import re

import httpx
import pytest

from maria.fluxos.violencia_domestica import graph as grafo_vd
from maria.fluxos.violencia_domestica.graph import obter_grafo as obter_vd
from tests.fluxos.conftest import Fluxo, texto
from tests.fluxos.test_spec_fluxos import _rotas_vd
from tests.integracoes.conftest import TransporteFalso

NUMERO = "0000088-95.2026.8.19.0010"


def _verde_com_processo_lento(verde: TransporteFalso, liberar: asyncio.Event, status: int = 200) -> None:
    rotas = _rotas_vd()

    async def responder(requisicao: httpx.Request) -> httpx.Response:
        caminho = requisicao.url.raw_path.decode().removeprefix("/api/integra")
        if caminho.startswith("/processo/consultar/"):
            await liberar.wait()
            return httpx.Response(status, json={"dados": {"id": 31, "origem": "SEEU"}} if status == 200 else {"mensagem": "erro"})
        for (metodo, prefixo), (st, corpo) in rotas.items():
            if requisicao.method == metodo and caminho.startswith(prefixo):
                return httpx.Response(st, json=corpo)
        return httpx.Response(404, json={"dados": None})

    verde.tratador = responder


@pytest.fixture(autouse=True)
def _prazos_curtos(monkeypatch: pytest.MonkeyPatch) -> None:
    grafo_vd._consultas_processo.clear()
    monkeypatch.setattr(grafo_vd, "PRAZO_INICIAL_PROCESSO_S", 0.05)
    monkeypatch.setattr(grafo_vd, "PRAZO_ESPERA_PROCESSO_S", 0.2)
    monkeypatch.setattr(grafo_vd, "PRAZO_ANDAMENTO_PROCESSO_S", 0.05)  # #738: espera do andamento


async def test_verde_lento_nao_segura_a_pergunta_do_ro_e_o_resultado_entra_no_concluir(verde_real: TransporteFalso) -> None:
    liberar = asyncio.Event()
    _verde_com_processo_lento(verde_real, liberar)
    f = Fluxo(obter_vd(), "teste-635-lento")
    await f.iniciar()
    r = await asyncio.wait_for(f.responder("true", "true", NUMERO), timeout=5)
    assert re.search("CPF", texto(r)), "sem handoff, sem esperar o Verde e sem perguntar o RO (#724)"
    assert "Boletim" not in texto(r)
    assert "statusFinal" not in r
    liberar.set()
    r = await f.responder("12345678909")
    assert r["statusFinal"] == "concluido"
    assert r["tipoEncaminhamento"] == "urgente"
    assert "Como você já tem um processo" in r["mensagemFinal"]
    assert r["dadosProcesso"]["origem"] == "SEEU"


async def test_verde_que_nao_responde_no_prazo_segue_sem_handoff(verde_real: TransporteFalso) -> None:
    _verde_com_processo_lento(verde_real, asyncio.Event())  # nunca libera
    f = Fluxo(obter_vd(), "teste-635-nunca")
    await f.iniciar()
    await f.responder("true", "true", NUMERO)
    r = await f.responder("12345678909")
    assert r["statusFinal"] == "concluido"
    assert r["dadosProcesso"] == {"encontrado": False}


async def test_verde_rapido_continua_como_antes(verde_real: TransporteFalso) -> None:
    liberar = asyncio.Event()
    liberar.set()
    _verde_com_processo_lento(verde_real, liberar)
    f = Fluxo(obter_vd(), "teste-635-rapido")
    await f.iniciar()
    r = await f.responder("true", "true", NUMERO)
    assert re.search("CPF", texto(r)), "processo localizado pula o RO (#706)"
    assert r["dadosProcesso"]["id"] == 31
