from __future__ import annotations

from typing import Any

import pytest

from maria.shared.motivos_handoff import MOTIVO_INESPERADO, MOTIVOS_CONHECIDOS, garantir_motivo_do_handoff, motivo_do_handoff


@pytest.mark.parametrize("motivo", [None, "", "   ", "motivo_que_nao_existe", 3])
def test_motivo_ausente_ou_desconhecido_vira_inesperado(motivo: object) -> None:
    assert motivo_do_handoff(motivo) == MOTIVO_INESPERADO


@pytest.mark.parametrize("motivo", sorted(MOTIVOS_CONHECIDOS))
def test_motivo_conhecido_fica_como_veio(motivo: str) -> None:
    assert motivo_do_handoff(motivo) == motivo


def test_motivos_conhecidos_incluem_os_tres_fluxos_e_o_orquestrador() -> None:
    assert {"falha_infra_verde", "erro_interno", "origem_outro_sistema", "nao_e_vitima", "nao_identificado"} <= MOTIVOS_CONHECIDOS


def test_handoff_sem_motivo_ganha_inesperado() -> None:
    resultado: dict[str, Any] = {"statusFinal": "handoff_humano"}
    garantir_motivo_do_handoff(resultado)
    assert resultado["motivoHandoff"] == "inesperado"


def test_handoff_com_motivo_conhecido_nao_muda() -> None:
    resultado: dict[str, Any] = {"statusFinal": "handoff_humano", "motivoHandoff": "falha_cadastro"}
    garantir_motivo_do_handoff(resultado)
    assert resultado["motivoHandoff"] == "falha_cadastro"


@pytest.mark.parametrize("status", ["concluido", "expirado", None])
def test_outros_desfechos_nao_ganham_motivo(status: str | None) -> None:
    resultado: dict[str, Any] = {"statusFinal": status}
    garantir_motivo_do_handoff(resultado)
    assert "motivoHandoff" not in resultado
