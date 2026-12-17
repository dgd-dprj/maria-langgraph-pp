"""#733/#738: andamento do processo logo depois do número.

Violência doméstica: pergunta sim/não com o andamento e a dúvida (#738). Pessoa presa: junto da pergunta do RG (#733).
Só dados fictícios.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

import httpx
import pytest

from maria.fluxos.pessoa_presa.graph import obter_grafo as obter_pp
from maria.fluxos.violencia_domestica import graph as grafo_vd
from maria.fluxos.violencia_domestica.graph import obter_grafo as obter_vd
from maria.shared.andamento_processo import montar_texto_andamento
from tests.fluxos.conftest import Fluxo, texto
from tests.fluxos.test_spec_fluxos import _rotas_pp, _rotas_vd
from tests.integracoes.conftest import TransporteFalso

PROCESSO = {
    "encontrado": True,
    "id": 31,
    "origem": "SEEU",
    "nomeAssunto": "Assunto de Teste",
    "nomeOrgaoJulgador": "Vara de Teste",
    "movimentos": [
        {"titulo": "Juntada", "data": "2026-12-01T10:00:00.000Z", "descricao": "d1", "traducao": "Um documento foi anexado."},
        {"titulo": "Audiência", "data": "2026-12-10T10:00:00.000Z", "descricao": "d2", "traducao": "Audiência marcada."},
        {"titulo": "Despacho", "data": "2026-12-05T10:00:00.000Z", "descricao": "d3", "traducao": "O juiz deu uma ordem."},
        {"titulo": "Distribuição", "data": "2026-11-20T10:00:00.000Z", "descricao": "d4", "traducao": "O processo foi enviado à vara."},
    ],
}


def test_mostra_assunto_orgao_e_os_tres_ultimos_movimentos_do_mais_recente_ao_mais_antigo() -> None:
    assert montar_texto_andamento(PROCESSO) == (
        "Encontrei o seu processo (assunto: Assunto de Teste; órgão: Vara de Teste). Últimas movimentações:\n"
        "- 10/12/2026: Audiência marcada.\n"
        "- 05/12/2026: O juiz deu uma ordem.\n"
        "- 01/12/2026: Um documento foi anexado."
    )


def test_sem_traducao_usa_o_titulo_e_corta_texto_longo() -> None:
    dados = {
        "encontrado": True,
        "movimentos": [{"titulo": "T" * 300, "data": "2026-12-01T10:00:00Z"}, {"titulo": "Só título", "traducao": " "}],
    }
    texto = montar_texto_andamento(dados)
    assert texto.startswith("Encontrei o seu processo. Últimas movimentações:\n")
    assert "- 01/12/2026: " + "T" * 199 + "…" in texto
    assert "- Só título" in texto


def test_sem_o_que_mostrar_devolve_vazio() -> None:
    assert montar_texto_andamento({"encontrado": False}) == ""
    assert montar_texto_andamento({"encontrado": True}) == ""
    assert montar_texto_andamento({"encontrado": True, "movimentos": []}) == ""
    assert montar_texto_andamento({"encontrado": True, "movimentos": [{"data": "2026-12-01"}, "x", None]}) == ""
    assert montar_texto_andamento(None) == ""


def _verde_com_processo(verde: TransporteFalso, rotas: dict[Any, Any], processo: dict[str, Any]) -> None:
    async def responder(requisicao: httpx.Request) -> httpx.Response:
        caminho = requisicao.url.raw_path.decode().removeprefix("/api/integra")
        if caminho.startswith("/processo/consultar/"):
            return httpx.Response(200, json={"dados": processo})
        for (metodo, prefixo), (st, corpo) in rotas.items():
            if requisicao.method == metodo and caminho.startswith(prefixo):
                return httpx.Response(st, json=corpo)
        return httpx.Response(404, json={"dados": None})

    verde.tratador = responder


async def test_vd_pergunta_a_duvida_com_o_andamento_logo_depois_do_numero(verde_real: TransporteFalso) -> None:
    _verde_com_processo(verde_real, _rotas_vd(), PROCESSO)
    f = Fluxo(obter_vd(), "teste-738-vd")
    await f.iniciar()
    r = await f.responder("true", "true", "0000088-95.2026.8.19.0010")
    pergunta = texto(r)
    assert pergunta.index("Audiência marcada.") < pergunta.index("dúvida sobre o andamento")
    assert "CPF" not in pergunta, "a dúvida vem antes do CPF"
    r = await f.responder("false")
    assert re.search("CPF", texto(r))
    r = await f.responder("12345678909")
    assert r["statusFinal"] == "concluido"


async def test_vd_com_cpf_da_tykhe_tambem_pergunta_a_duvida(verde_real: TransporteFalso) -> None:
    _verde_com_processo(verde_real, _rotas_vd(), PROCESSO)
    f = Fluxo(obter_vd(), "teste-738-vd-cpf")
    await f.iniciar({"cpf": "12345678909"})
    r = await f.responder("true", "true", "0000088-95.2026.8.19.0010")
    assert "Audiência marcada." in texto(r) and "dúvida sobre o andamento" in texto(r)
    assert "statusFinal" not in r, "a pergunta vem antes de concluir"
    r = await f.responder("false")
    assert r["statusFinal"] == "concluido"


async def test_vd_com_duvida_vai_ao_atendimento_humano(verde_real: TransporteFalso) -> None:
    _verde_com_processo(verde_real, _rotas_vd(), PROCESSO)
    f = Fluxo(obter_vd(), "teste-738-vd-duvida")
    await f.iniciar({"cpf": "12345678909"})
    r = await f.responder("true", "true", "0000088-95.2026.8.19.0010", "true")
    assert (r["statusFinal"], r["motivoHandoff"]) == ("handoff_humano", "duvida_andamento_processo")


async def test_vd_com_verde_lento_espera_e_mostra_o_andamento(verde_real: TransporteFalso, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(grafo_vd, "PRAZO_INICIAL_PROCESSO_S", 0.01)
    rotas = _rotas_vd()

    async def responder(requisicao: httpx.Request) -> httpx.Response:
        caminho = requisicao.url.raw_path.decode().removeprefix("/api/integra")
        if caminho.startswith("/processo/consultar/"):
            await asyncio.sleep(0.1)  # passa do prazo inicial e termina dentro da espera do andamento
            return httpx.Response(200, json={"dados": PROCESSO})
        for (metodo, prefixo), (st, corpo) in rotas.items():
            if requisicao.method == metodo and caminho.startswith(prefixo):
                return httpx.Response(st, json=corpo)
        return httpx.Response(404, json={"dados": None})

    verde_real.tratador = responder
    f = Fluxo(obter_vd(), "teste-738-vd-lento")
    await f.iniciar()
    r = await f.responder("true", "true", "0000088-95.2026.8.19.0010")
    assert "Audiência marcada." in texto(r)


async def test_vd_com_verde_mais_lento_que_o_prazo_segue_sem_a_pergunta(
    verde_real: TransporteFalso, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(grafo_vd, "PRAZO_INICIAL_PROCESSO_S", 0.01)
    monkeypatch.setattr(grafo_vd, "PRAZO_ANDAMENTO_PROCESSO_S", 0.05)
    grafo_vd._consultas_processo.clear()
    liberar = asyncio.Event()
    rotas = _rotas_vd()

    async def responder(requisicao: httpx.Request) -> httpx.Response:
        caminho = requisicao.url.raw_path.decode().removeprefix("/api/integra")
        if caminho.startswith("/processo/consultar/"):
            await liberar.wait()
            return httpx.Response(200, json={"dados": PROCESSO})
        for (metodo, prefixo), (st, corpo) in rotas.items():
            if requisicao.method == metodo and caminho.startswith(prefixo):
                return httpx.Response(st, json=corpo)
        return httpx.Response(404, json={"dados": None})

    verde_real.tratador = responder
    f = Fluxo(obter_vd(), "teste-738-vd-muito-lento")
    await f.iniciar()
    r = await f.responder("true", "true", "0000088-95.2026.8.19.0010")
    assert re.search("CPF", texto(r)) and "dúvida" not in texto(r)
    liberar.set()


async def test_vd_processo_nao_localizado_segue_sem_a_pergunta(verde_real: TransporteFalso) -> None:
    _verde_com_processo(verde_real, _rotas_vd(), {"id": None})
    f = Fluxo(obter_vd(), "teste-738-vd-nao-localizado")
    await f.iniciar()
    r = await f.responder("true", "true", "0000088-95.2026.8.19.0010")
    assert "dúvida" not in texto(r)


async def test_pessoa_presa_mostra_o_andamento_junto_da_pergunta_do_rg(verde_real: TransporteFalso) -> None:
    _verde_com_processo(verde_real, _rotas_pp(), PROCESSO)
    f = Fluxo(obter_pp(), "teste-733-pp")
    await f.iniciar()
    r = await f.responder("true", "0000088-95.2026.8.19.0010")
    pergunta = texto(r)
    assert "Audiência marcada." in pergunta
    assert pergunta.index("Audiência marcada.") < pergunta.index("RG da pessoa presa")
