"""`maria/shared/avisos_equipe.py` (issue #579): só produção, 1 aviso a cada 30 min por tipo, sem dado do assistido."""

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from maria.shared import avisos_equipe as av

TOPICO = "arn:aws:sns:sa-east-1:000000000000:maria-langgraph-pp-avisos-sp"
CHAT_ID_FICTICIO = "5521999990000@c.us"


@pytest.fixture(autouse=True)
def producao(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[dict[str, Any]]]:
    monkeypatch.setenv("AVISOS_TOPIC_ARN", TOPICO)
    monkeypatch.setenv("MARIA_AMBIENTE", "producao")
    publicadas: list[dict[str, Any]] = []
    monkeypatch.setattr(av, "_enviar_em_segundo_plano", lambda mensagem, _publicar: publicadas.append(mensagem))
    for estado in (av._ultimo_aviso, av._suprimidos):
        estado.clear()
    av._em_falha.clear()
    av._versoes_avisadas = 0
    yield publicadas


def test_sem_o_topico_ou_fora_da_producao_nada_e_publicado(monkeypatch: pytest.MonkeyPatch, producao: list[dict[str, Any]]) -> None:
    monkeypatch.setenv("MARIA_AMBIENTE", "release")
    assert av.avisar_problema("verde_fora", "t", "x") is False
    monkeypatch.setenv("MARIA_AMBIENTE", "producao")
    monkeypatch.delenv("AVISOS_TOPIC_ARN")
    assert av.avisar_problema("verde_fora", "t", "x") is False
    assert producao == []


def test_um_aviso_a_cada_30_minutos_por_tipo_e_a_contagem_no_seguinte(producao: list[dict[str, Any]]) -> None:
    assert av.avisar_problema("verde_fora", "Verde fora do ar", "x", {"Chamada": "apenado"}, agora=1000.0)
    assert not av.avisar_problema("verde_fora", "Verde fora do ar", "x", agora=1600.0)
    assert not av.avisar_problema("verde_fora", "Verde fora do ar", "x", agora=2000.0)
    assert av.avisar_problema("outro_tipo", "Outro", "x", agora=1700.0)  # outro tipo tem o seu próprio relógio
    assert av.avisar_problema("verde_fora", "Verde fora do ar", "x", agora=1000.0 + av.INTERVALO_S)
    assert len(producao) == 3
    assert producao[2]["dados"]["Ocorrências desde o último aviso"] == "2"
    assert producao[0]["severidade"] == "erro" and producao[0]["dados"] == {"Chamada": "apenado"}


def test_voltou_ao_normal_so_depois_de_um_aviso_e_uma_unica_vez(producao: list[dict[str, Any]]) -> None:
    assert not av.avisar_normalizado("verde_fora", "Verde voltou ao normal", "x")
    av.avisar_problema("verde_fora", "Verde fora do ar", "x", agora=1.0)
    assert av.avisar_normalizado("verde_fora", "Verde voltou ao normal", "x")
    assert not av.avisar_normalizado("verde_fora", "Verde voltou ao normal", "x")
    assert [m["severidade"] for m in producao] == ["erro", "info"]


@pytest.mark.parametrize("motivo", ["erro_interno", "falha_cadastro", "falha_encaminhamento", "falha_envio_email"])
def test_handoff_por_erro_publica(motivo: str, producao: list[dict[str, Any]]) -> None:
    assert av.avisar_handoff_por_erro("fluxo-x", motivo)
    assert producao[0]["dados"] == {"Motivo": motivo, "Fluxo": "fluxo-x"}


@pytest.mark.parametrize("motivo", ["falha_infra_verde", "rg_nao_encontrado", "nome_nao_confirmado", None])
def test_handoff_de_negocio_ou_do_verde_nao_publica(motivo: str | None, producao: list[dict[str, Any]]) -> None:
    assert not av.avisar_handoff_por_erro("fluxo-x", motivo)
    assert producao == []


def test_a_mensagem_nao_leva_dado_do_assistido(producao: list[dict[str, Any]]) -> None:
    av.avisar_handoff_por_erro("fluxo-x", "erro_interno")
    assert CHAT_ID_FICTICIO not in json.dumps(producao)


def test_erro_do_sns_nao_levanta_e_nao_vaza_a_mensagem(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    class Quebrado:
        def create_client(self, *_: object, **__: object) -> object:
            raise RuntimeError("sem credencial")

    monkeypatch.setattr("botocore.session.get_session", lambda: Quebrado())
    av._publicar(av._corpo("erro", "Titulo secreto", "Texto secreto", {}))
    saida = capsys.readouterr()
    assert "Texto secreto" not in saida.out + saida.err


def test_o_terraform_so_da_o_topico_e_a_permissao_a_producao() -> None:
    sp = Path("infra/terraform-sp")
    prod = (sp / "prod.tf").read_text(encoding="utf-8")
    ecs = (sp / "ecs.tf").read_text(encoding="utf-8")
    avisos = (sp / "avisos.tf").read_text(encoding="utf-8")
    assert re.search(r'name = "AVISOS_TOPIC_ARN", value = aws_sns_topic\.avisos\.arn', prod)
    assert "AVISOS_TOPIC_ARN" not in ecs  # o release não avisa
    bloco = re.search(r'resource "aws_iam_role_policy" "avisos_publicar_prod" \{(.*?)\n\}', avisos, re.S)
    assert bloco is not None and "aws_iam_role.task_prod.id" in bloco.group(1)


def test_versao_nova_de_fluxo_avisa_sem_o_limite_de_30_minutos_e_so_com_campos_do_versionamento(producao: list[dict[str, Any]]) -> None:
    versao = {
        "fluxo": "f1",
        "nome": "pessoa-presa",
        "resumo": "Pede o nome completo.",
        "solicitante": "Nicole",
        "pr_numero": 10,
        "commit_sha": "abc1234",
    }
    assert av.avisar_versao_de_fluxo(versao) and av.avisar_versao_de_fluxo({**versao, "nome": "saude"})
    assert [m["titulo"] for m in producao] == ["Fluxo pessoa-presa mudou em produção", "Fluxo saude mudou em produção"]
    assert producao[0]["severidade"] == "info"
    assert producao[0]["dados"] == {"Fluxo": "pessoa-presa", "Solicitado por": "Nicole", "PR": "10", "Commit": "abc1234"}
    assert producao[0]["texto"] == "Pede o nome completo."


def test_versao_nova_tem_trava_por_processo_e_nao_avisa_fora_da_producao(
    monkeypatch: pytest.MonkeyPatch, producao: list[dict[str, Any]]
) -> None:
    for i in range(av.LIMITE_DE_VERSOES + 3):
        av.avisar_versao_de_fluxo({"fluxo": f"f{i}"})
    assert len(producao) == av.LIMITE_DE_VERSOES
    av._versoes_avisadas = 0
    monkeypatch.setenv("MARIA_AMBIENTE", "release")
    assert av.avisar_versao_de_fluxo({"fluxo": "f"}) is False
