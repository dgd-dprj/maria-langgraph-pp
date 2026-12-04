"""Todo atendimento humano tem motivo (issue a preencher no PR).

Quando o fluxo termina em `handoff_humano` com o motivo ausente, vazio ou fora da lista conhecida, a Maria grava
`inesperado`. É o único motivo que avisa a equipe no Telegram (`avisos_equipe.avisar_handoff_inesperado`): os demais são
regra de negócio ou falha já tratada e aparecem nos resumos.

Limite conhecido: quando a Tykhe encaminha sozinha por timeout, a Maria não recebe o evento e não grava handoff; esse
caso não passa por aqui.
"""

from __future__ import annotations

from collections.abc import MutableMapping
from typing import Any, get_args

from maria.fluxos.pessoa_presa.state import MotivoHandoffPessoaPresa
from maria.fluxos.plano_saude.state import MotivoHandoffPlanoSaude
from maria.fluxos.violencia_domestica.state import MotivoHandoffViolenciaDomestica

MOTIVO_INESPERADO = "inesperado"
# `nao_identificado` é o do orquestrador (sem fluxo para o relato); fica fora dos Literals dos fluxos.
MOTIVOS_CONHECIDOS = frozenset(
    {
        *get_args(MotivoHandoffPessoaPresa),
        *get_args(MotivoHandoffPlanoSaude),
        *get_args(MotivoHandoffViolenciaDomestica),
        "nao_identificado",
    }
)


def motivo_do_handoff(motivo: object) -> str:
    """O motivo conhecido volta como veio; qualquer outra coisa (ausente, vazio, desconhecido) vira `inesperado`."""
    return motivo if isinstance(motivo, str) and motivo in MOTIVOS_CONHECIDOS else MOTIVO_INESPERADO


def garantir_motivo_do_handoff(resultado: MutableMapping[str, Any]) -> None:
    """Preenche `motivoHandoff` no resultado do fluxo que terminou em `handoff_humano`. Não mexe nos outros desfechos."""
    if resultado.get("statusFinal") == "handoff_humano":
        resultado["motivoHandoff"] = motivo_do_handoff(resultado.get("motivoHandoff"))
