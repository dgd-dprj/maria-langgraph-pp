"""Terraform de São Paulo (#482): o ambiente da Maria e os modelos que a task pode chamar.

Lê os `.tf` como texto, como `tests/api/test_fluxo_em_teste.py` faz com o stack da Virgínia: o CI não
tem o state, e o que importa aqui é o que está declarado.
"""

from __future__ import annotations

import re
from pathlib import Path

SP = Path("infra/terraform-sp")
MINISTRAL_14B = "arn:aws:bedrock:sa-east-1::foundation-model/mistral.ministral-3-14b-instruct"


def _texto(arquivo: str) -> str:
    return (SP / arquivo).read_text(encoding="utf-8")


def test_o_ambiente_da_maria_vem_do_environment_e_nunca_de_um_valor_fixo() -> None:
    """Um stack de produção em São Paulo não pode herdar o "release" (plano de saúde e multi-fluxo ligados)."""
    ecs = _texto("ecs.tf")
    valores = re.findall(r'\{\s*name\s*=\s*"MARIA_AMBIENTE"\s*,\s*value\s*=\s*([^}]+?)\s*\}', ecs)
    assert valores == ["local.maria_ambiente"]


def test_so_o_environment_release_liga_os_fluxos_em_teste() -> None:
    """A mesma regra do código (`maria/fluxos/__init__.py`): só "release" exato; o resto é produção."""
    ecs = _texto("ecs.tf")
    expressao = re.search(r"maria_ambiente\s*=\s*(.+)", ecs)
    assert expressao is not None
    assert expressao.group(1).strip() == 'var.environment == "release" ? "release" : "producao"'


def test_a_permissao_do_projeto_sentimento_fica_desligada_por_padrao() -> None:
    """#729: a análise de sentimento fica só na develop até 2027 (#717); a promoção não pode criar a permissão."""
    variaveis = _texto("variables.tf")
    bloco = re.search(r'variable "sentimento_zdr_ativo"\s*\{(.*?)\n\}', variaveis, re.S)
    assert bloco is not None
    assert re.search(r"type\s*=\s*bool", bloco.group(1)) and re.search(r"default\s*=\s*false", bloco.group(1))
    iam = _texto("iam.tf")
    recurso = re.search(r'resource "aws_iam_role_policy" "task_projeto_sentimento"\s*\{(.*?)\n\}', iam, re.S)
    assert recurso is not None
    assert re.search(r"count\s*=\s*var\.sentimento_zdr_ativo \? 1 : 0", recurso.group(1))
    # Ninguém mais aponta para o recurso sem índice (com count, seria erro no plan).
    todos = "".join(p.read_text(encoding="utf-8") for p in SP.glob("*.tf"))
    assert "aws_iam_role_policy.task_projeto_sentimento." not in todos


def test_a_task_pode_chamar_o_qwen_e_a_volta_atras_para_o_ministral_14b() -> None:
    variaveis = _texto("variables.tf")
    bloco = re.search(r'variable "bedrock_model_arns"\s*\{(.*?)\n\}', variaveis, re.S)
    assert bloco is not None
    arns = re.findall(r'"(arn:aws:bedrock:[^"]+)"', bloco.group(1))
    assert "arn:aws:bedrock:sa-east-1::foundation-model/qwen.*" in arns
    assert MINISTRAL_14B in arns
    # O 3B saiu na #472 ("mãe" virava "Outro"): não entra por engano junto com o 14B.
    assert not any("ministral-3-3b" in a or "ministral-3-8b" in a for a in arns)


def test_alarmes_de_infra_da_producao_avisam_na_entrada_e_na_volta() -> None:
    """#583 e #550: sem tarefa, pouco espaço e CPU alta no banco e 401 do Verde publicam no tópico de avisos nos dois sentidos."""
    alarmes = _texto("alarmes.tf")
    blocos = re.findall(r'resource "aws_cloudwatch_metric_alarm" "(\w+)"', alarmes)
    assert blocos == ["prod_sem_tarefa", "banco_pouco_espaco", "banco_cpu_alta", "verde_401_prod"]
    assert alarmes.count("alarm_actions       = local.alarme_aviso") == 4
    assert alarmes.count("ok_actions          = local.alarme_aviso") == 4
    # #550: o filtro lê só o 401 do Verde no log da produção (nunca o do release).
    assert 'pattern        = "{ $.evento = \\"verde_chamada\\" && $.status = 401 }"' in alarmes
    assert "aws_cloudwatch_log_group.api_prod.name" in alarmes
    assert "aws_ecs_service.api_prod.name" in alarmes and "api-release" not in alarmes


def test_so_cloudwatch_e_budgets_da_propria_conta_publicam_no_topico() -> None:
    alarmes = _texto("alarmes.tf")
    servicos = re.findall(r'identifiers = \["(\w+)\.amazonaws\.com"\]', alarmes)
    assert servicos == ["cloudwatch", "budgets"]
    assert alarmes.count('variable = "aws:SourceAccount"') == 2
    assert "subscriber_sns_topic_arns" in _texto("budget-ecr.tf")


def test_a_layer_do_pillow_nao_quebra_nem_acusa_drift_no_plan_do_ci_sem_o_zip() -> None:
    """#584: o plan agendado não tem `.build/pillow-layer.zip`; o hash tolera a falta e a layer ignora o zip."""
    bot = _texto("avisos_bot.tf")
    layer = bot[bot.index('resource "aws_lambda_layer_version" "pillow"') :]
    layer = layer[: layer.index("\n}\n")]
    assert "try(filebase64sha256(" in layer and "ignore_changes = [filename, source_code_hash]" in layer
    assert re.search(r'variable "avisos_resumo_diario".*?default\s*=\s*true', _texto("variables.tf"), re.S)


def test_o_papel_do_ci_le_os_segredos_do_email_para_o_plan_agendado() -> None:
    """#584: sem isso o plan falha ao atualizar `aws_secretsmanager_secret_version` do e-mail do NUDECON."""
    oidc = _texto("github-oidc.tf")
    bloco = oidc[oidc.index('sid       = "LerSegredosDoEmailNudeconNoPlan"') :]
    bloco = bloco[: bloco.index("}")]
    assert 'actions   = ["secretsmanager:GetSecretValue"]' in bloco
    assert "aws_secretsmanager_secret.email_nudecon.arn" in bloco and "aws_secretsmanager_secret.email_nudecon_prod.arn" in bloco


def test_a_task_pode_aplicar_so_o_guardrail_de_anonimizacao() -> None:
    """#767: `bedrock:ApplyGuardrail` só no ARN do guardrail, nunca em `*`; o documento é o mesmo do release e da produção."""
    iam = _texto("iam.tf")
    bloco = re.search(r'dynamic "statement"\s*\{(.*?)\n  \}\n', iam, re.S)
    assert bloco is not None
    assert '"bedrock:ApplyGuardrail"' in bloco.group(1)
    assert "guardrail/${var.bedrock_guardrail_id}" in bloco.group(1)
    assert '"*"' not in bloco.group(1)
    assert "data.aws_iam_policy_document.task.json" in _texto("prod.tf")
