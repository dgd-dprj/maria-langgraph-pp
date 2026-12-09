"""`scripts/guardar_apply_terraform.py` (issue #687): bloqueia produção, compartilhados e delete; resumo sem valores."""

import json
from pathlib import Path
from typing import Any

import pytest

from guardar_apply_terraform import analisar, carregar_protegidos, hash_do_resumo, main

PROTEGIDOS_REAL = Path(__file__).parent.parent.parent / "infra" / "terraform-sp" / "apply-protegidos.txt"


def _plano(*itens: tuple[str, ...]) -> dict[str, Any]:
    return {"resource_changes": [{"address": i[0], "change": {"actions": list(i[1:]), "after": {"senha": "valor-secreto"}}} for i in itens]}


def _protegidos() -> list[str]:
    return carregar_protegidos(PROTEGIDOS_REAL)


def test_mudanca_so_de_homologacao_passa() -> None:
    resumo, motivos = analisar(
        _plano(("aws_ecs_service.api", "update"), ("aws_lambda_function.avisos_bot", "update"), ("aws_sns_topic.avisos", "no-op")),
        _protegidos(),
    )
    assert motivos == []
    assert resumo == ["alterar aws_ecs_service.api", "alterar aws_lambda_function.avisos_bot"]


@pytest.mark.parametrize(
    "endereco",
    [
        "aws_ecs_service.api_prod",
        "aws_lb_listener_rule.api_prod",
        "aws_cloudfront_distribution.api_prod_sp",
        "aws_db_instance.main",
        "aws_db_proxy.main",
        "aws_lb.main",
        "aws_security_group.rds",
        "aws_secretsmanager_secret_version.app",
        "aws_iam_role_policy.github_actions_deploy_sp",
        "aws_instance.bastion",
    ],
)
def test_producao_e_compartilhados_bloqueiam(endereco: str) -> None:
    _, motivos = analisar(_plano((endereco, "update")), _protegidos())
    assert motivos and "protegido" in motivos[0]


@pytest.mark.parametrize("acoes", [("delete",), ("delete", "create"), ("create", "delete")])
def test_delete_e_recriacao_bloqueiam_mesmo_em_homologacao(acoes: tuple[str, ...]) -> None:
    _, motivos = analisar(_plano(("aws_ecs_service.api", *acoes)), _protegidos())
    assert any("nunca é automático" in m for m in motivos)


def test_chave_do_endereco_nao_vai_para_o_resumo() -> None:
    resumo, _ = analisar(_plano(('aws_sns_topic_subscription.avisos_email["pessoa@exemplo.com"]', "create")), _protegidos())
    assert resumo == ["criar aws_sns_topic_subscription.avisos_email"]


def test_lista_de_protegidos_ignora_comentario_e_linha_vazia(tmp_path: Path) -> None:
    arquivo = tmp_path / "p.txt"
    arquivo.write_text("# c\n\n*prod*  # fim\naws_vpc.*\n", encoding="utf-8")
    assert carregar_protegidos(arquivo) == ["*prod*", "aws_vpc.*"]


def test_main_bloqueia_sem_vazar_valor(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    plano = tmp_path / "plano.json"
    plano.write_text(json.dumps(_plano(("aws_ecs_service.api_prod", "update"))), encoding="utf-8")
    assert main([str(plano), "--protegidos", str(PROTEGIDOS_REAL)]) == 1
    saida = capsys.readouterr()
    assert "BLOQUEADO" in saida.err and "valor-secreto" not in saida.out + saida.err


def test_main_confere_o_resumo_aprovado(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    plano = tmp_path / "plano.json"
    plano.write_text(json.dumps(_plano(("aws_ecs_service.api", "update"))), encoding="utf-8")
    assert main([str(plano), "--protegidos", str(PROTEGIDOS_REAL)]) == 0
    sha = hash_do_resumo(["alterar aws_ecs_service.api"])
    assert f"sha256={sha}" in capsys.readouterr().out
    assert main([str(plano), "--protegidos", str(PROTEGIDOS_REAL), "--esperado", sha]) == 0
    assert main([str(plano), "--protegidos", str(PROTEGIDOS_REAL), "--esperado", "outro"]) == 1


def test_recriar_task_definition_da_homologacao_passa() -> None:
    """#697: a task definition só ganha revisão nova; não apaga dado."""
    resumo, motivos = analisar(
        _plano(("aws_ecs_task_definition.api", "delete", "create"), ("aws_ecs_service.api", "update")), _protegidos()
    )
    assert motivos == []
    assert resumo == ["alterar aws_ecs_service.api", "recriar aws_ecs_task_definition.api"]


@pytest.mark.parametrize(
    "endereco, acoes",
    [
        ("aws_ecs_task_definition.api_prod", ("delete", "create")),
        ("aws_ecs_task_definition.api", ("delete",)),
        ("aws_ecs_service.api", ("delete", "create")),
    ],
)
def test_so_a_recriacao_da_task_definition_de_homologacao_e_liberada(endereco: str, acoes: tuple[str, ...]) -> None:
    _, motivos = analisar(_plano((endereco, *acoes)), _protegidos())
    assert motivos


def test_politica_iam_do_deploy_continua_barrada_junto_da_task_definition() -> None:
    _, motivos = analisar(
        _plano(("aws_ecs_task_definition.api", "delete", "create"), ("aws_iam_role_policy.github_actions_deploy_sp", "update")),
        _protegidos(),
    )
    assert len(motivos) == 1 and "github_actions_deploy_sp" in motivos[0]
