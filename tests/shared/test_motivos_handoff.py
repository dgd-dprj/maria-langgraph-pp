from __future__ import annotations

import re
from pathlib import Path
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


# #671: todo motivo escrito no código dos fluxos e do orquestrador precisa estar na lista conhecida. Senão, um
# encaminhamento legítimo vira `inesperado` e dispara aviso falso no Telegram (caso da #558 em 07/12).
_SRC = Path(__file__).resolve().parents[2] / "src" / "maria"
# `"motivoHandoff": "x"` e a atribuição `motivo = "x"` (com espaços, como o ruff formata). O argumento `motivo="x"` de
# linha de log fica de fora: não é motivo de encaminhamento.
_MOTIVO_NO_CODIGO = re.compile(r"""(?:["']motivoHandoff["']\s*:\s*|\bmotivo\w*\s+=\s+)["']([a-z][a-z_]*)["']""")


def _motivos_no_codigo() -> dict[str, set[str]]:
    achados: dict[str, set[str]] = {}
    for pasta in ("fluxos", "orquestrador"):
        for arquivo in (_SRC / pasta).rglob("*.py"):
            for motivo in _MOTIVO_NO_CODIGO.findall(arquivo.read_text(encoding="utf-8")):
                achados.setdefault(motivo, set()).add(arquivo.relative_to(_SRC).as_posix())
    return achados


def test_todo_motivo_do_codigo_esta_na_lista_conhecida() -> None:
    achados = _motivos_no_codigo()
    assert "processo_nao_vinculado_ao_rg" in achados  # a busca acha os motivos de verdade
    faltam = {motivo: sorted(arquivos) for motivo, arquivos in achados.items() if motivo not in MOTIVOS_CONHECIDOS}
    assert faltam == {}, f"motivo fora do Literal do fluxo (vira `inesperado`): {faltam}"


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
