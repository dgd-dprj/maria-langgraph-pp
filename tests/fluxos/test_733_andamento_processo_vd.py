"""#733: violência doméstica e pessoa presa mostram o andamento do processo logo depois do número (últimos movimentos em
linguagem simples).

Só dados fictícios.
"""

from __future__ import annotations

from typing import Any

import httpx

from maria.fluxos.pessoa_presa.graph import obter_grafo as obter_pp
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


async def test_vd_mostra_o_andamento_junto_da_pergunta_do_cpf_e_so_uma_vez(verde_real: TransporteFalso) -> None:
    _verde_com_processo(verde_real, _rotas_vd(), PROCESSO)
    f = Fluxo(obter_vd(), "teste-733-vd")
    await f.iniciar()
    r = await f.responder("true", "true", "0000088-95.2026.8.19.0010")
    pergunta = texto(r)
    assert "Audiência marcada." in pergunta
    assert pergunta.index("Audiência marcada.") < pergunta.index("CPF")
    r = await f.responder("12345678909")
    assert r["statusFinal"] == "concluido"
    assert "Audiência marcada." not in r["mensagemFinal"], "o andamento não repete na mensagem final"


async def test_vd_sem_pergunta_de_cpf_o_andamento_entra_na_mensagem_final(verde_real: TransporteFalso) -> None:
    _verde_com_processo(verde_real, _rotas_vd(), PROCESSO)
    f = Fluxo(obter_vd(), "teste-733-vd-final")
    await f.iniciar({"cpf": "12345678909"})
    r = await f.responder("true", "true", "0000088-95.2026.8.19.0010")
    assert r["statusFinal"] == "concluido"
    assert r["mensagemFinal"].index("Audiência marcada.") < r["mensagemFinal"].index("Como você já tem um processo")


async def test_pessoa_presa_mostra_o_andamento_junto_da_pergunta_do_rg(verde_real: TransporteFalso) -> None:
    _verde_com_processo(verde_real, _rotas_pp(), PROCESSO)
    f = Fluxo(obter_pp(), "teste-733-pp")
    await f.iniciar()
    r = await f.responder("true", "0000088-95.2026.8.19.0010")
    pergunta = texto(r)
    assert "Audiência marcada." in pergunta
    assert pergunta.index("Audiência marcada.") < pergunta.index("RG da pessoa presa")
