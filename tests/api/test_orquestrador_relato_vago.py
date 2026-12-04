"""Pergunta pronta para relato vago (#633) pela rota POST /atendimentos/orquestrador: a resposta e as linhas de log.

Os campos `perguntaPronta` (linha "pergunta de desambiguação enviada") e `relatoVago` (linha do desfecho) são
posteriores à gravação das fixtures de contrato (`campos_posteriores.py`): este teste cobre a presença deles com a
pergunta pronta e a ausência sem ela. A mensagem nunca vai para o log.
"""

from __future__ import annotations

import json
from itertools import count
from typing import Any

import httpx
import pytest

from maria.orquestrador.relato_vago import NUMERO_SOZINHO, por_motivo

BASE = "/atendimentos/orquestrador"
_ids = count(1)


def _linhas(saida: str, evento: str) -> list[dict[str, Any]]:
    return [json.loads(x) for x in saida.splitlines() if f'"{evento}"' in x]


@pytest.mark.parametrize("ambiente", ["producao", "release"])
async def test_processo_sozinho_ganha_a_pergunta_pronta_e_a_resposta_conhecida_redireciona(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], ambiente: str
) -> None:
    monkeypatch.setenv("MARIA_AMBIENTE", ambiente)
    # A IA simulada mandaria para andamento (o caso de 03/12): quem decide é a pergunta pronta.
    monkeypatch.setenv("MOCK_CLASSIFICACAO_FLOWID", "tykhe:andamento-processo")
    chat = f"teste-vago-{next(_ids)}"
    capsys.readouterr()
    r = await cliente.post(BASE, json={"chatId": chat, "mensagem": "Processo?"}, headers=auth)
    corpo = r.json()
    pergunta = por_motivo("palavra_vaga_processo")
    assert pergunta is not None
    assert r.status_code == 200
    assert (corpo["status"], corpo["tipoResposta"], corpo["resposta"]) == ("em_andamento", "texto", pergunta.pergunta)
    [linha] = _linhas(capsys.readouterr().out, "orquestrador_pergunta_enviada")
    assert linha["perguntaPronta"] == "palavra_vaga_processo"

    r = await cliente.post(BASE, json={"chatId": chat, "resposta": "caso novo"}, headers=auth)
    corpo = r.json()
    assert (corpo["status"], corpo["tipoCaso"]) == ("redirecionado", "novo-processo")
    assert corpo["tokensGastos"] == {"input": 0, "output": 0, "total": 0}
    saida = capsys.readouterr().out
    [linha] = _linhas(saida, "orquestrador_redirecionado")
    assert linha["relatoVago"] == "palavra_vaga_processo"
    assert linha["atalho"] == "resposta_palavra_vaga_processo"
    assert "caso novo" not in saida


async def test_numero_sozinho_nao_vai_para_o_log(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("MOCK_CLASSIFICACAO_FLOWID", "tykhe:outros")
    capsys.readouterr()
    r = await cliente.post(BASE, json={"chatId": f"teste-vago-{next(_ids)}", "mensagem": "000.000.000-00"}, headers=auth)
    assert r.json()["resposta"] == NUMERO_SOZINHO.pergunta
    saida = capsys.readouterr().out
    assert "000.000.000-00" not in saida
    [linha] = _linhas(saida, "orquestrador_pergunta_enviada")
    assert linha["perguntaPronta"] == "numero_sozinho"


async def test_sem_pergunta_pronta_as_linhas_nao_tem_os_campos(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("MOCK_CLASSIFICACAO_FLOWID", "tykhe:novo-processo")
    capsys.readouterr()
    r = await cliente.post(BASE, json={"chatId": f"teste-vago-{next(_ids)}", "mensagem": "quero me divorciar do meu marido"}, headers=auth)
    assert r.json()["tipoCaso"] == "novo-processo"
    [linha] = _linhas(capsys.readouterr().out, "orquestrador_redirecionado")
    assert "relatoVago" not in linha and "perguntaPronta" not in linha
