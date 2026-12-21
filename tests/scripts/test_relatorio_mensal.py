"""#750: o relatório mensal das respostas, com o CloudWatch simulado (sem rede, sem custo).

A conferência manual contra a produção de verdade está no PR que entrega este roteiro.
"""

from __future__ import annotations

from datetime import datetime

import pytest

from avaliacao.relatorio_mensal import BRASILIA, CONSULTAS, montar_relatorio, periodo_do_mes_passado, tabela


def test_mes_passado_vai_do_dia_1_ao_dia_1_em_brasilia() -> None:
    inicio, fim = periodo_do_mes_passado(datetime(2027, 1, 15, 10, 0, tzinfo=BRASILIA))
    assert (inicio, fim) == (datetime(2026, 12, 1, tzinfo=BRASILIA), datetime(2027, 1, 1, tzinfo=BRASILIA))


@pytest.mark.parametrize("nome", list(CONSULTAS))
def test_consulta_so_agrega_e_nao_le_a_mensagem(nome: str) -> None:
    _, consulta = CONSULTAS[nome]
    assert "@message" not in consulta
    assert "fields" not in consulta
    ultima_etapa = consulta.split("| stats")[-1]
    assert "chatId" not in ultima_etapa, "o chatId só pode juntar eventos no meio da conta"


def test_tabela_recusa_chat_id() -> None:
    with pytest.raises(ValueError):
        tabela([{"chatId": "qualquer", "n": "1"}])


def test_relatorio_com_as_tres_secoes_e_sem_chat_id() -> None:
    def falso(log_group: str, consulta: str, inicio: datetime, fim: datetime) -> list[dict[str, str]]:
        assert log_group == "/ecs/maria-langgraph-pp-prod-sp/api"
        return [{"evento": "rg_desconhecido", "tipo": "nao_tem", "vezes": "3"}]

    texto = montar_relatorio("producao", datetime(2026, 12, 1, tzinfo=BRASILIA), datetime(2027, 1, 1, tzinfo=BRASILIA), executar=falso)
    for titulo, _ in CONSULTAS.values():
        assert f"### {titulo}" in texto
    assert "| rg_desconhecido | nao_tem | 3 |" in texto
    assert "chatId" not in texto
