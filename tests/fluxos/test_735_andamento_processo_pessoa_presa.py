"""#735: na pessoa presa, a mensagem final mostra o andamento do processo (mesmo texto da #733).

Só dados fictícios; Verde falso; checkpointer em memória.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from maria.fluxos.pessoa_presa import graph as grafo_pp
from maria.fluxos.pessoa_presa.api import MENSAGEM_CONCLUIDO, MENSAGEM_HANDOFF
from maria.fluxos.pessoa_presa.graph import obter_grafo as obter_pp
from tests.fluxos.conftest import Fluxo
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


async def _percorrer(chat: str) -> dict[str, Any]:
    f = Fluxo(obter_pp(), chat)
    await f.iniciar()
    return await f.responder("true", NUMERO, "11111111111", "true", "amigo")


async def test_concluido_traz_o_andamento_antes_da_mensagem_de_hoje(verde_real: TransporteFalso) -> None:
    _verde(verde_real, PROCESSO)
    r = await _percorrer("teste-735-ok")
    assert r["statusFinal"] == "concluido"
    assert r["mensagemFinal"] == f"{ANDAMENTO}\n\n{MENSAGEM_CONCLUIDO}"


async def test_dados_da_pessoa_nao_atendidos_traz_o_andamento_antes_do_encaminhamento(verde_real: TransporteFalso) -> None:
    _verde(verde_real, PROCESSO, {**APENADO, "regime": "ABERTO"})
    r = await _percorrer("teste-735-regime")
    assert (r["statusFinal"], r["motivoHandoff"]) == ("handoff_humano", "dados_pessoa_nao_atendidos")
    assert r["mensagemFinal"] == f"{ANDAMENTO}\n\n{MENSAGEM_HANDOFF}"


async def test_sem_movimentos_a_mensagem_e_a_de_hoje(verde_real: TransporteFalso) -> None:
    _verde(verde_real, {"id": 31, "origem": "SEEU", "movimentos": []})
    r = await _percorrer("teste-735-vazio")
    assert r["statusFinal"] == "concluido"
    assert "mensagemFinal" not in r or r["mensagemFinal"] is None  # a rota usa a mensagem do FluxoConfig


async def test_processo_de_outro_sistema_nao_mostra_o_andamento(verde_real: TransporteFalso) -> None:
    _verde(verde_real, {**PROCESSO, "origem": "PJe"})
    r = await _percorrer("teste-735-pje")
    assert r["motivoHandoff"] == "origem_outro_sistema"
    assert "Audiência marcada" not in r["mensagemFinal"]


async def test_processo_de_outra_pessoa_nao_mostra_o_andamento(verde_real: TransporteFalso, monkeypatch: pytest.MonkeyPatch) -> None:
    _verde(verde_real, PROCESSO)

    async def casos(_id: int) -> dict[str, object]:
        return {"consultado": True, "numeros": {"99999999999999999999"}, "ids": {999}}

    monkeypatch.setattr(grafo_pp, "consultar_casos_pessoa", casos)
    r = await _percorrer("teste-735-outro-rg")
    assert r["motivoHandoff"] == "processo_nao_vinculado_ao_rg"
    assert "mensagemFinal" not in r or r["mensagemFinal"] is None
