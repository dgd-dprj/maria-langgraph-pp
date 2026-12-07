"""#457: o porquê de cada atendimento humano da pessoa presa no `atendimento_finalizado`, sem dado pessoal.

Campos novos do log (registrados em `CAMPOS_DE_LOG_POSTERIORES`, `tests/api/campos_posteriores.py`):
"statusFinal" (todos os fluxos), "processoLocalizado", "origemProcesso", "statusVerdeProcesso",
"criterioNaoAtendido", "criterioSemDado" e "digitosRg". O `status` de develop continua "concluido".

#683 (medir o PJe e o DCP antes de decidir): "instanciaProcesso", "tipoOrgaoJulgador", "temMovimentos" e
"passariaSituacaoRegime".
"""

from __future__ import annotations

import json
from itertools import count
from typing import Any

import httpx
import pytest

from maria.fluxos import ID_PESSOA_PRESA
from maria.fluxos.pessoa_presa.graph import campos_de_log_do_fim, categoria_do_orgao

BASE = "/atendimentos"
_ids = count(1)

APENADO_OK = {"encontrado": True, "situacao": "EM VPF", "tipoPreso": "CONDENADO", "regime": "SEMIABERTO"}


# ---- os campos, um motivo por vez --------------------------------------------------


def test_origem_de_processo_achado_traz_o_sistema_e_nao_o_numero() -> None:
    campos = campos_de_log_do_fim(
        {
            "motivoHandoff": "origem_outro_sistema",
            "numeroProcesso": "0000088-95.2026.8.19.0010",
            "dadosProcesso": {"encontrado": True, "id": 123, "origem": "PJe"},
            "dadosApenado": APENADO_OK,
        }
    )
    assert campos == {"processoLocalizado": True, "origemProcesso": "PJe", "passariaSituacaoRegime": True}


# ---- #683: medir o que a Maria faria com o PJe e o DCP (só log) ----------------------

PROCESSO_PJE = {
    "encontrado": True,
    "id": 123,
    "origem": "PJe",
    "instancia": 1,
    "nomeAssunto": "Assunto que não pode ir para o log",
    "nomeOrgaoJulgador": "12ª Vara Criminal da Comarca da Capital",
    "movimentos": [{"descricao": "Movimento que não pode ir para o log"}],
}


def test_683_origem_outro_sistema_diz_se_passaria_e_o_tipo_do_processo() -> None:
    campos = campos_de_log_do_fim({"motivoHandoff": "origem_outro_sistema", "dadosProcesso": PROCESSO_PJE, "dadosApenado": APENADO_OK})
    assert campos == {
        "processoLocalizado": True,
        "origemProcesso": "PJe",
        "instanciaProcesso": 1,
        "tipoOrgaoJulgador": "criminal",
        "temMovimentos": True,
        "passariaSituacaoRegime": True,
    }


@pytest.mark.parametrize(
    ("apenado", "criterio"),
    [({**APENADO_OK, "regime": "ABERTO"}, ("regime", False)), ({"encontrado": True, "situacao": "ATIVO"}, ("regime", True))],
)
def test_683_quando_nao_passaria_diz_o_criterio_sem_o_valor(apenado: dict[str, Any], criterio: tuple[str, bool]) -> None:
    campos = campos_de_log_do_fim({"motivoHandoff": "origem_outro_sistema", "dadosProcesso": PROCESSO_PJE, "dadosApenado": apenado})
    assert (campos["passariaSituacaoRegime"], campos["criterioNaoAtendido"], campos["criterioSemDado"]) == (False, *criterio)
    assert "ABERTO" not in json.dumps(campos)


def test_683_concluido_do_seeu_traz_o_tipo_do_processo_para_comparar() -> None:
    processo = {**PROCESSO_PJE, "origem": "SEEU", "nomeOrgaoJulgador": "Vara de Execuções Penais", "movimentos": []}
    campos = campos_de_log_do_fim({"motivoHandoff": None, "dadosProcesso": processo, "dadosApenado": APENADO_OK})
    assert campos == {"instanciaProcesso": 1, "tipoOrgaoJulgador": "execucao_penal", "temMovimentos": False}


def test_683_nada_de_dado_do_processo_nem_da_pessoa_no_log() -> None:
    campos = campos_de_log_do_fim(
        {
            "motivoHandoff": "origem_outro_sistema",
            "numeroProcesso": "0000088-95.2026.8.19.0010",
            "dadosProcesso": PROCESSO_PJE,
            "dadosApenado": {**APENADO_OK, "nome": "Nome Que Não Pode Ir"},
        }
    )
    texto = json.dumps(campos, ensure_ascii=False)
    for proibido in ("Vara", "Comarca", "Assunto que", "Movimento que", "0000088", "Nome Que", "VPF", "SEMIABERTO", "CONDENADO"):
        assert proibido not in texto


@pytest.mark.parametrize(
    ("nome", "categoria"),
    [
        ("Vara de Execuções Penais", "execucao_penal"),
        ("VARA DE EXECUCOES PENAIS", "execucao_penal"),
        ("I Juizado de Violência Doméstica e Familiar contra a Mulher", "violencia_domestica"),
        ("Vara da Infância, da Juventude e do Idoso", "infancia_juventude"),
        ("3ª Câmara Criminal", "segundo_grau"),
        ("Juizado Especial Criminal", "juizado"),
        ("2ª Vara Criminal", "criminal"),
        ("Tribunal do Júri", "criminal"),
        ("Central de Audiência de Custódia", "criminal"),
        ("1ª Vara Cível", "outro"),
        ("", None),
        (None, None),
        (123, None),
    ],
)
def test_683_categoria_do_orgao(nome: object, categoria: str | None) -> None:
    assert categoria_do_orgao(nome) == categoria


@pytest.mark.parametrize("instancia", [True, 0, 12, "1", None])
def test_683_instancia_fora_do_esperado_fica_de_fora(instancia: object) -> None:
    processo = {"encontrado": True, "origem": "PJe", "instancia": instancia}
    campos = campos_de_log_do_fim({"motivoHandoff": "origem_outro_sistema", "dadosProcesso": processo, "dadosApenado": APENADO_OK})
    assert "instanciaProcesso" not in campos


def test_processo_nao_localizado_traz_o_status_do_verde() -> None:
    campos = campos_de_log_do_fim(
        {"motivoHandoff": "processo_nao_localizado", "dadosProcesso": {"encontrado": False}, "statusConsultaProcesso": 422}
    )
    assert campos == {"processoLocalizado": False, "statusVerdeProcesso": 422}


def test_processo_sem_resposta_do_verde_so_diz_que_nao_localizou() -> None:
    assert campos_de_log_do_fim({"motivoHandoff": "processo_nao_localizado"}) == {"processoLocalizado": False}


@pytest.mark.parametrize(
    ("apenado", "esperado"),
    [
        ({**APENADO_OK, "situacao": "EVADIDO"}, ("situacao", False)),
        ({**APENADO_OK, "regime": "ABERTO"}, ("regime", False)),
        # Na ordem do `concluir`: a situação é olhada antes do regime.
        ({**APENADO_OK, "situacao": "EVADIDO", "regime": "ABERTO"}, ("situacao", False)),
        # O Verde não mandou o campo, ou mandou nulo.
        ({"encontrado": True, "situacao": "ATIVO", "tipoPreso": "CONDENADO"}, ("regime", True)),
        ({**APENADO_OK, "regime": None}, ("regime", True)),
        (None, ("situacao", True)),
    ],
)
def test_criterio_que_barrou_sem_o_valor(apenado: Any, esperado: tuple[str, bool]) -> None:
    campos = campos_de_log_do_fim({"motivoHandoff": "dados_pessoa_nao_atendidos", "dadosApenado": apenado})
    assert campos == {"criterioNaoAtendido": esperado[0], "criterioSemDado": esperado[1]}
    assert not {"EVADIDO", "PROVISÓRIO", "ABERTO"} & {str(v) for v in campos.values()}


@pytest.mark.parametrize("tipo_preso", ["SENTENCIADO", "PROVISÓRIO", None])
def test_561_tipo_de_preso_nao_e_criterio(tipo_preso: str | None) -> None:
    campos = campos_de_log_do_fim({"motivoHandoff": "dados_pessoa_nao_atendidos", "dadosApenado": {**APENADO_OK, "tipoPreso": tipo_preso}})
    assert campos == {}


@pytest.mark.parametrize(("rg", "digitos"), [("123456789", 9), ("12.345.678-9", 9), ("12345678", 8), ("12345678901", 11)])
def test_rg_nao_encontrado_traz_so_quantos_digitos(rg: str, digitos: int) -> None:
    assert campos_de_log_do_fim({"motivoHandoff": "rg_nao_encontrado", "rg": rg}) == {"digitosRg": digitos}


@pytest.mark.parametrize("motivo", [None, "sem_numero_processo", "nome_nao_confirmado", "falha_infra_verde"])
def test_outros_desfechos_nao_ganham_campo(motivo: str | None) -> None:
    valores = {"motivoHandoff": motivo, "rg": "123456789", "dadosProcesso": {"encontrado": True, "origem": "PJe"}}
    assert campos_de_log_do_fim(valores) == {}


# ---- no log de verdade, pela API --------------------------------------------------


def _fim(saida: str) -> dict[str, Any]:
    [linha] = [json.loads(x) for x in saida.splitlines() if '"atendimento_finalizado"' in x]
    return dict(linha)


async def _pessoa_presa(cliente: httpx.AsyncClient, auth: dict[str, str], respostas: list[str]) -> dict[str, Any]:
    chat_id = f"teste-log-motivos-{next(_ids)}"
    corpo = (await cliente.post(BASE, json={"chatId": chat_id, "flowId": ID_PESSOA_PRESA}, headers=auth)).json()
    for resposta in respostas:
        corpo = (await cliente.post(f"{BASE}/respostas", json={"chatId": chat_id, "resposta": resposta}, headers=auth)).json()
    return dict(corpo)


async def test_rg_nao_encontrado_no_log_sem_o_rg(
    cliente: httpx.AsyncClient, auth: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    # Verde em mock: "000000000" não acha.
    capsys.readouterr()
    corpo = await _pessoa_presa(cliente, auth, ["false", "000000000", "true", "000000000", "true", "000000000"])
    assert corpo["status"] == "handoff_humano"
    saida = capsys.readouterr().out
    fim = _fim(saida)
    assert (fim["status"], fim["statusFinal"], fim["motivoHandoff"], fim["digitosRg"]) == (
        "concluido",
        "handoff_humano",
        "rg_nao_encontrado",
        9,
    )
    assert "000000000" not in json.dumps(fim)


async def test_origem_nao_suportada_no_log(cliente: httpx.AsyncClient, auth: dict[str, str], capsys: pytest.CaptureFixture[str]) -> None:
    # Verde em mock: esse número é de outra origem ("e-Proc (mock)").
    capsys.readouterr()
    await _pessoa_presa(cliente, auth, ["true", "0000000-00.0000.0.00.0000", "11111111111", "true", "amigo"])
    fim = _fim(capsys.readouterr().out)
    assert (fim["statusFinal"], fim["motivoHandoff"]) == ("handoff_humano", "origem_outro_sistema")
    assert (fim["processoLocalizado"], fim["origemProcesso"]) == (True, "e-Proc (mock)")
    assert "0000000-00.0000.0.00.0000" not in json.dumps(fim)


async def test_concluido_traz_so_o_status_final(
    cliente: httpx.AsyncClient, auth: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    corpo = await _pessoa_presa(cliente, auth, ["true", "0000088-95.2026.8.19.0010", "11111111111", "true", "amigo"])
    assert corpo["status"] == "concluido"
    fim = _fim(capsys.readouterr().out)
    assert fim["statusFinal"] == "concluido"
    assert not {"processoLocalizado", "origemProcesso", "criterioNaoAtendido", "digitosRg"} & set(fim)
