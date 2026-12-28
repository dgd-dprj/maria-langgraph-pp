"""Tokens de entrada e de saída nos eventos de log do orquestrador (#340).

Cobre os quatro eventos (`orquestrador_pergunta_enviada`, `orquestrador_finalizado_sem_fluxo`,
`orquestrador_redirecionado` e `orquestrador_fluxo_identificado`), a soma separada de
entrada/saída na mesma rodada, o zero verdadeiro da mensagem em branco (#303) e a ausência
do campo quando a IA não devolve medição ou não foi chamada (decisão de 2026-11-18).
"""

from __future__ import annotations

import json
from itertools import count
from typing import Any

import httpx
import pytest

from maria.fluxos import ID_PESSOA_PRESA, ID_VIOLENCIA_DOMESTICA
from maria.orquestrador import graph

BASE = "/atendimentos/orquestrador"
_ids = count(1)


def _linhas(saida: str, evento: str) -> list[dict[str, Any]]:
    return [json.loads(x) for x in saida.splitlines() if f'"{evento}"' in x]


async def test_orquestrador_redirecionado_registra_tokens_divididos(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def _fake_classificar(_texto: str, _fluxos: list[Any]) -> dict[str, Any]:
        return {"ids": ["tykhe:saude"], "viaIA": True, "tokensEntrada": 900, "tokensSaida": 40, "tokensTotal": 940}

    monkeypatch.setattr(graph, "classificar_fluxos_plausiveis", _fake_classificar)
    capsys.readouterr()
    r = await cliente.post(BASE, json={"chatId": f"teste-tok-{next(_ids)}", "mensagem": "preciso de um exame médico"}, headers=auth)
    assert r.status_code == 200
    assert r.json()["tokensGastos"] == {"input": 900, "output": 40, "total": 940}
    [linha] = _linhas(capsys.readouterr().out, "orquestrador_redirecionado")
    assert linha["tokensGastos"] == {"input": 900, "output": 40, "total": 940}
    assert linha["tokensGastosTotal"] == 940


async def test_orquestrador_fluxo_identificado_registra_tokens_divididos(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def _fake_classificar(_texto: str, _fluxos: list[Any]) -> dict[str, Any]:
        return {"ids": [ID_PESSOA_PRESA], "viaIA": True, "tokensEntrada": 500, "tokensSaida": 30, "tokensTotal": 530}

    monkeypatch.setattr(graph, "classificar_fluxos_plausiveis", _fake_classificar)
    capsys.readouterr()
    r = await cliente.post(BASE, json={"chatId": f"teste-tok-{next(_ids)}", "mensagem": "meu irmão foi detido ontem"}, headers=auth)
    assert r.status_code == 200
    assert r.json()["flowId"] == ID_PESSOA_PRESA
    [linha] = _linhas(capsys.readouterr().out, "orquestrador_fluxo_identificado")
    assert linha["tokensGastos"] == {"input": 500, "output": 30, "total": 530}
    assert linha["tokensGastosTotal"] == 530


async def test_orquestrador_pergunta_enviada_soma_entrada_e_saida_entre_chamadas(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def _fake_classificar(_texto: str, _fluxos: list[Any]) -> dict[str, Any]:
        return {
            "ids": [ID_PESSOA_PRESA, ID_VIOLENCIA_DOMESTICA],
            "viaIA": True,
            "tokensEntrada": 900,
            "tokensSaida": 40,
            "tokensTotal": 940,
        }

    async def _fake_gerar(_texto: str, _candidatos: list[Any]) -> dict[str, Any]:
        return {"pergunta": "Pode explicar melhor?", "viaIA": True, "tokensEntrada": 300, "tokensSaida": 25, "tokensTotal": 325}

    monkeypatch.setattr(graph, "classificar_fluxos_plausiveis", _fake_classificar)
    monkeypatch.setattr(graph, "gerar_pergunta_desambiguacao", _fake_gerar)
    capsys.readouterr()
    r = await cliente.post(BASE, json={"chatId": f"teste-tok-{next(_ids)}", "mensagem": "aconteceu uma situação em casa"}, headers=auth)
    assert r.status_code == 200
    assert r.json()["status"] == "em_andamento"
    [linha] = _linhas(capsys.readouterr().out, "orquestrador_pergunta_enviada")
    assert linha["tokensGastos"] == {"input": 1200, "output": 65, "total": 1265}
    assert linha["tokensGastosTotal"] == 1265


async def test_orquestrador_finalizado_sem_fluxo_registra_tokens_divididos(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def _fake_classificar(_texto: str, _fluxos: list[Any]) -> dict[str, Any]:
        return {"ids": [], "viaIA": True, "tokensEntrada": 410, "tokensSaida": 15, "tokensTotal": 425}

    monkeypatch.setattr(graph, "classificar_fluxos_plausiveis", _fake_classificar)
    capsys.readouterr()
    r = await cliente.post(BASE, json={"chatId": f"teste-tok-{next(_ids)}", "mensagem": "assunto completamente fora"}, headers=auth)
    assert r.status_code == 200
    assert (r.json()["status"], r.json()["tipoCaso"]) == ("redirecionado", "outros")
    [linha] = _linhas(capsys.readouterr().out, "orquestrador_finalizado_sem_fluxo")
    assert linha["tokensGastos"] == {"input": 410, "output": 15, "total": 425}
    assert linha["tokensGastosTotal"] == 425


async def test_mensagem_em_branco_sem_ia_registra_tokens_zerados(
    cliente: httpx.AsyncClient, auth: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    r = await cliente.post(BASE, json={"chatId": f"teste-tok-{next(_ids)}", "mensagem": "   "}, headers=auth)
    assert r.status_code == 200
    assert (r.json()["status"], r.json()["tipoCaso"]) == ("redirecionado", "outros")
    [linha] = _linhas(capsys.readouterr().out, "orquestrador_finalizado_sem_fluxo")
    assert linha["tokensGastos"] == {"input": 0, "output": 0, "total": 0}
    assert linha["tokensGastosTotal"] == 0


async def test_chamada_ia_sem_medicao_omite_tokens_do_evento(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def _fake_classificar(_texto: str, _fluxos: list[Any]) -> dict[str, Any]:
        return {"ids": ["tykhe:saude"], "viaIA": True}

    monkeypatch.setattr(graph, "classificar_fluxos_plausiveis", _fake_classificar)
    capsys.readouterr()
    r = await cliente.post(BASE, json={"chatId": f"teste-tok-{next(_ids)}", "mensagem": "preciso de um exame médico"}, headers=auth)
    assert r.status_code == 200
    [linha] = _linhas(capsys.readouterr().out, "orquestrador_redirecionado")
    assert "tokensGastos" not in linha
    assert "tokensGastosTotal" not in linha


async def test_rodada_sem_ia_por_atalho_omite_tokens_do_evento(
    cliente: httpx.AsyncClient, auth: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    r = await cliente.post(BASE, json={"chatId": f"teste-tok-{next(_ids)}", "mensagem": "Remédio!"}, headers=auth)
    assert r.status_code == 200
    [linha] = _linhas(capsys.readouterr().out, "orquestrador_redirecionado")
    assert "tokensGastos" not in linha
    assert "tokensGastosTotal" not in linha
