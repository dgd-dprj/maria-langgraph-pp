"""#733: na violência doméstica, a mensagem final mostra o andamento do processo (últimos movimentos em linguagem simples).

Só dados fictícios.
"""

from __future__ import annotations

import httpx

from maria.fluxos.violencia_domestica.graph import montar_texto_andamento
from maria.fluxos.violencia_domestica.graph import obter_grafo as obter_vd
from tests.fluxos.conftest import Fluxo
from tests.fluxos.test_spec_fluxos import _rotas_vd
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


async def test_fluxo_completo_traz_o_andamento_antes_do_encaminhamento(verde_real: TransporteFalso) -> None:
    rotas = _rotas_vd()

    async def responder(requisicao: httpx.Request) -> httpx.Response:
        caminho = requisicao.url.raw_path.decode().removeprefix("/api/integra")
        if caminho.startswith("/processo/consultar/"):
            return httpx.Response(200, json={"dados": PROCESSO})
        for (metodo, prefixo), (st, corpo) in rotas.items():
            if requisicao.method == metodo and caminho.startswith(prefixo):
                return httpx.Response(st, json=corpo)
        return httpx.Response(404, json={"dados": None})

    verde_real.tratador = responder
    f = Fluxo(obter_vd(), "teste-733")
    await f.iniciar()
    r = await f.responder("true", "true", "0000088-95.2026.8.19.0010", "12345678909")
    assert r["statusFinal"] == "concluido"
    mensagem = r["mensagemFinal"]
    assert mensagem.index("Audiência marcada.") < mensagem.index("Como você já tem um processo")
