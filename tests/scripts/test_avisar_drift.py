"""`scripts/avisar_drift.py` (issue #584): aviso só quando o plan do SP tem diferença ou falha, sem valores nem chaves."""

import json
from pathlib import Path
from typing import Any

import pytest

import avisos
from avisar_drift import main, montar_aviso, resumir

EXECUCAO = "https://github.com/dgd-dprj/maria-langgraph-pp/actions/runs/1"
TOPICO = "arn:aws:sns:sa-east-1:000000000000:maria-langgraph-pp-avisos-sp"


def _plano() -> dict[str, Any]:
    def r(endereco: str, *acoes: str) -> dict[str, Any]:
        return {"address": endereco, "change": {"actions": list(acoes), "after": {"senha": "valor-secreto"}}}

    return {
        "resource_changes": [
            r("aws_sns_topic.avisos", "no-op"),
            r("aws_lambda_function.avisos_bot", "update"),
            r('aws_sns_topic_subscription.avisos_email["pessoa@exemplo.com"]', "create"),
            r("aws_db_instance.main", "delete", "create"),
            r("aws_ecs_service.api_prod", "read"),
        ]
    }


def test_resumo_conta_por_acao_e_tira_a_chave_do_endereco() -> None:
    contagem, enderecos = resumir(_plano())
    assert dict(contagem) == {"update": 1, "create": 1, "replace": 1}
    assert enderecos == ["aws_lambda_function.avisos_bot", "aws_sns_topic_subscription.avisos_email", "aws_db_instance.main"]


def test_plan_limpo_nao_avisa() -> None:
    assert montar_aviso("0", {"resource_changes": []}, EXECUCAO) is None


def test_plan_com_mudanca_avisa_com_contagem_e_link_sem_valores() -> None:
    m = montar_aviso("2", _plano(), EXECUCAO)
    assert m is not None and m["titulo"] == "Drift no Terraform de SP" and m["link"] == EXECUCAO
    assert "3 recurso(s)" in m["texto"] and "1 a recriar" in m["texto"]
    texto = json.dumps(m)
    assert "valor-secreto" not in texto and "pessoa@exemplo.com" not in texto


def test_apply_esperando_aprovacao_nao_e_drift() -> None:
    # #728: a promoção trouxe o recurso e o apply espera aprovação; o aviso aponta para o apply, e não diz "drift".
    apply = "https://github.com/dgd-dprj/maria-langgraph-pp/actions/runs/2"
    m = montar_aviso("2", _plano(), EXECUCAO, apply, "2026-12-14T15:16:06Z")
    assert m is not None and m["titulo"] == "Apply de SP esperando aprovação" and m["severidade"] == "info"
    assert m["link"] == apply and "Não é drift" in m["texto"] and "de 14/12" in m["texto"]
    assert "Drift" not in m["titulo"] and "valor-secreto" not in json.dumps(m)
    sem_data = montar_aviso("2", _plano(), EXECUCAO, apply, "")
    assert sem_data is not None and "staging trouxe" in sem_data["texto"]


def test_plan_que_falha_avisa_como_erro() -> None:
    m = montar_aviso("1", None, EXECUCAO)
    assert m is not None and m["severidade"] == "erro" and "falhou" in m["titulo"]


def test_main_publica_so_com_drift_e_nao_derruba_se_a_publicacao_falha(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    arquivo = tmp_path / "plano.json"
    arquivo.write_text(json.dumps(_plano()), encoding="utf-8")
    publicadas: list[dict[str, Any]] = []

    def publicar(_t: str, mensagem: dict[str, Any], _r: str, *_: Any) -> int:
        publicadas.append(mensagem)
        return 0

    monkeypatch.setattr(avisos, "publicar", publicar)
    env = {"AVISOS_TOPIC_ARN": TOPICO, "CODIGO_DO_PLAN": "2", "PLANO_JSON": str(arquivo), "URL_DA_EXECUCAO": EXECUCAO}
    assert main(env) == 0 and len(publicadas) == 1
    assert main({**env, "CODIGO_DO_PLAN": "0"}) == 0 and len(publicadas) == 1
    assert main({**env, "APPLY_ESPERANDO": EXECUCAO}) == 0 and publicadas[-1]["titulo"] == "Apply de SP esperando aprovação"
    publicadas.pop()
    assert main({"CODIGO_DO_PLAN": "2"}) == 0 and len(publicadas) == 1  # sem tópico
    monkeypatch.setattr(avisos, "publicar", lambda *_a, **_k: 255)
    assert main(env) == 1
