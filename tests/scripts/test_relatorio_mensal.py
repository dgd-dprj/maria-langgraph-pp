"""#750: o relatório mensal das respostas, com o CloudWatch simulado (sem rede, sem custo).

A conferência manual contra a produção de verdade está no PR que entrega este roteiro.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import pytest

from avaliacao.relatorio_mensal import (
    BRASILIA,
    CONSULTAS,
    executar_no_cloudwatch,
    ler_data,
    main,
    montar_relatorio,
    periodo_do_mes_passado,
    tabela,
)


def test_mes_passado_vai_do_dia_1_ao_dia_1_em_brasilia() -> None:
    inicio, fim = periodo_do_mes_passado(datetime(2027, 1, 15, 10, 0, tzinfo=BRASILIA))
    assert (inicio, fim) == (datetime(2026, 12, 1, tzinfo=BRASILIA), datetime(2027, 1, 1, tzinfo=BRASILIA))


@pytest.mark.parametrize("nome", list(CONSULTAS))
def test_consulta_so_agrega_e_nao_le_a_mensagem(nome: str) -> None:
    consulta = CONSULTAS[nome].texto
    assert "@message" not in consulta
    assert "fields" not in consulta
    ultima_etapa = consulta.split("| stats")[-1]
    assert "chatId" not in ultima_etapa, "o chatId só pode juntar eventos no meio da conta"


@pytest.mark.parametrize("nome", list(CONSULTAS))
def test_consulta_nao_declara_o_chat_id_como_coluna(nome: str) -> None:
    assert "chatId" not in CONSULTAS[nome].colunas


def test_tabela_recusa_chat_id() -> None:
    with pytest.raises(ValueError):
        tabela([{"chatId": "qualquer", "n": "1"}], frozenset({"n"}))


def test_tabela_recusa_coluna_nao_declarada_mesmo_com_outro_nome() -> None:
    """O chatId com outro nome (`stats ... by chatId as conversa`) também para o relatório."""
    with pytest.raises(ValueError, match="conversa"):
        tabela([{"conversa": "qualquer", "vezes": "1"}], CONSULTAS["respostas"].colunas)


def test_data_no_horario_de_brasilia() -> None:
    assert ler_data("2026-12-19T00:00") == datetime(2026, 12, 19, tzinfo=BRASILIA)


class _LogsFalso:
    def __init__(self, status: list[str]) -> None:
        self.status = status
        self.pedidos: list[dict[str, Any]] = []

    def start_query(self, **kwargs: Any) -> dict[str, str]:
        self.pedidos.append(kwargs)
        return {"queryId": "q1"}

    def get_query_results(self, queryId: str) -> dict[str, Any]:
        linha = [{"field": "vezes", "value": "2"}, {"field": "@ptr", "value": "x"}]
        return {"status": self.status.pop(0), "results": [linha]}


def test_cloudwatch_espera_terminar_e_tira_o_ptr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("avaliacao.relatorio_mensal.time.sleep", lambda _: None)
    logs = _LogsFalso(["Running", "Complete"])
    inicio, fim = datetime(2026, 12, 1, tzinfo=BRASILIA), datetime(2027, 1, 1, tzinfo=BRASILIA)
    assert executar_no_cloudwatch("/ecs/x", "stats count(*)", inicio, fim, logs=logs) == [{"vezes": "2"}]
    assert logs.pedidos[0]["startTime"] == int(inicio.timestamp())


@pytest.mark.parametrize("status", ["Failed", "Timeout", "Cancelled"])
def test_cloudwatch_com_falha_interrompe(status: str) -> None:
    with pytest.raises(RuntimeError, match=status):
        executar_no_cloudwatch("/ecs/x", "q", datetime(2026, 12, 1), datetime(2026, 12, 2), logs=_LogsFalso([status]))


def test_main_com_datas_e_ambiente(capsysbinary: pytest.CaptureFixture[bytes]) -> None:
    pedidos: list[tuple[str, datetime, datetime]] = []

    def falso(log_group: str, consulta: str, inicio: datetime, fim: datetime) -> list[dict[str, str]]:
        pedidos.append((log_group, inicio, fim))
        return []

    main(["--ambiente", "release", "--inicio", "2026-12-19T00:00", "--fim", "2026-12-21T10:00"], executar=falso)
    assert {p[0] for p in pedidos} == {"/ecs/maria-langgraph-pp-release-sp/api"}
    assert pedidos[0][1:] == (datetime(2026, 12, 19, tzinfo=BRASILIA), datetime(2026, 12, 21, 10, tzinfo=BRASILIA))
    assert "Relatório mensal" in capsysbinary.readouterr().out.decode("utf-8")


def test_relatorio_com_as_tres_secoes_e_sem_chat_id() -> None:
    def falso(log_group: str, consulta: str, inicio: datetime, fim: datetime) -> list[dict[str, str]]:
        assert log_group == "/ecs/maria-langgraph-pp-prod-sp/api"
        if consulta == CONSULTAS["respostas"].texto:
            return [{"evento": "rg_desconhecido", "tipo": "nao_tem", "vezes": "3"}]
        return []

    texto = montar_relatorio("producao", datetime(2026, 12, 1, tzinfo=BRASILIA), datetime(2027, 1, 1, tzinfo=BRASILIA), executar=falso)
    for consulta in CONSULTAS.values():
        assert f"### {consulta.titulo}" in texto
    assert "| rg_desconhecido | nao_tem | 3 |" in texto
    assert "chatId" not in texto
