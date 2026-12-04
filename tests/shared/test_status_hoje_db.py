"""`GET /status/hoje` (issue #595) contra um Postgres de verdade: a janela do dia de Brasília e os agregados."""

from datetime import timedelta

import psycopg
import pytest
from psycopg.rows import TupleRow

from maria.api import status
from maria.fluxos import ID_PESSOA_PRESA, ID_VIOLENCIA_DOMESTICA
from maria.shared.atendimentos_db import obter_atendimentos_store
from maria.shared.redirecionamentos_db import registrar_redirecionamento

pytestmark = pytest.mark.usefixtures("stores_limpas")


@pytest.mark.postgres
async def test_parcial_do_dia_conta_so_hoje_em_brasilia(banco_de_negocio: psycopg.AsyncConnection[TupleRow]) -> None:
    store = await obter_atendimentos_store()
    for chat, fluxo in [
        ("h1", ID_PESSOA_PRESA),
        ("h2", ID_PESSOA_PRESA),
        ("h3", ID_VIOLENCIA_DOMESTICA),
        ("h4", ID_PESSOA_PRESA),
        ("ontem", ID_PESSOA_PRESA),
    ]:
        await store.registrar(chat, fluxo)
    await store.concluir(
        "h1", {"statusFinal": "concluido", "destino": "agendamento", "tokensGastos": {"input": 1, "output": 2, "total": 3}}
    )
    await store.concluir("h2", {"statusFinal": "handoff_humano", "destino": "atendimento_humano", "motivoHandoff": "rg_nao_encontrado"})
    await store.concluir("h3", {"statusFinal": "handoff_humano", "destino": "atendimento_humano", "motivoHandoff": "falha_infra_verde"})
    # h4 fica em andamento; "ontem" foi criado 1 minuto antes da meia-noite de Brasília de hoje.
    meia_noite = "date_trunc('day', now() AT TIME ZONE 'America/Sao_Paulo') AT TIME ZONE 'America/Sao_Paulo'"
    await banco_de_negocio.execute(f"UPDATE atendimentos SET criado_em = {meia_noite} - interval '1 minute' WHERE chat_id = 'ontem'")
    resultado = await status._consultar_hoje()
    assert resultado["voltaramParaTykhe"] == {"total": 0, "porTipoCaso": {}}  # a tabela nem existe ainda: vazio, sem erro
    for tipo in ("outros", "outros", "saude"):
        await registrar_redirecionamento(tipo)
    await banco_de_negocio.execute(
        f"INSERT INTO redirecionamentos_tykhe (criado_em, tipo_caso) VALUES ({meia_noite} - interval '1 minute', 'outros')"
    )
    resultado = await status._consultar_hoje()
    assert resultado["voltaramParaTykhe"] == {"total": 3, "porTipoCaso": {"outros": 2, "saude": 1}}
    assert resultado["ok"] is True
    assert resultado["total"] == 4
    assert resultado["porFluxo"] == {"Pessoa presa": 3, "Violência doméstica": 1}
    assert resultado["porSituacao"] == {"concluido": 1, "handoff_humano": 2, "em_andamento": 1}
    assert resultado["porDestino"] == {"agendamento": 1, "atendimento_humano": 2}
    assert resultado["handoffPorMotivo"] == {"rg_nao_encontrado": 1, "falha_infra_verde": 1}
    assert resultado["errosDoSistema"] == {"total": 1, "porMotivo": {"falha_infra_verde": 1}}
    assert resultado["tokens"] == 3
    assert "chat" not in str(resultado)
    # O dia fechado (`?dia=`, resumo diário #587): ontem só tem o atendimento de 23:59 e o redirecionamento de 23:59.
    ontem = status.janela_do_dia()[0].date() - timedelta(days=1)
    anterior = await status._consultar_hoje(ontem)
    assert anterior["total"] == 1 and anterior["voltaramParaTykhe"] == {"total": 1, "porTipoCaso": {"outros": 1}}
    # O mês fechado (`?mes=`, resumo mensal): o mês de hoje tem ao menos os 4 de hoje.
    hoje = status.janela_do_dia()[0]
    assert (await status._consultar_hoje(mes=(hoje.year, hoje.month)))["total"] >= 4
