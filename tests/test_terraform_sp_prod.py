"""Terraform de São Paulo, produção (#509): service, segredos e roles da produção, ao lado do release.

Lê os `.tf` como texto (o CI não tem o state), como `tests/api/test_fluxo_em_teste.py` faz com o stack da Virgínia.
"""

from __future__ import annotations

import re
from pathlib import Path

SP = Path("infra/terraform-sp")
VIRGINIA = Path("infra/terraform")


def _texto(caminho: Path) -> str:
    return caminho.read_text(encoding="utf-8")


def _chaves_de_segredos(ecs: str) -> list[list[str]]:
    """As listas `for k in [...]` do bloco `secrets` de uma task definition."""
    return [re.findall(r'"([A-Z0-9_]+)"', lista) for lista in re.findall(r"for k in (\[[^\]]*\])", ecs)]


def test_a_producao_em_sp_roda_com_maria_ambiente_producao_fixo() -> None:
    """Só "release" exato liga os fluxos em teste (maria/fluxos/__init__.py): a produção nunca pode herdá-lo."""
    prod = _texto(SP / "prod.tf")
    valores = re.findall(r'\{\s*name\s*=\s*"MARIA_AMBIENTE"\s*,\s*value\s*=\s*([^}]+?)\s*\}', prod)
    assert valores == ['"producao"']


def test_a_producao_nao_grava_nem_le_a_conversa_antes_do_ripd() -> None:
    """#649 (LGPD): gravar texto de conversa na produção só depois do RIPD e da base legal aprovados pelo encarregado
    da DPRJ. Sem estas variáveis, o código deixa a gravação, o histórico e o classificador desligados (padrão), e a
    produção pode receber o código da `staging` sem gravar nada. Quem tirar esta trava precisa citar a aprovação."""
    proibidas = ("GRAVAR_CONVERSA", "LER_HISTORICO", "CLASSIFICAR_TOM", "MENSAGENS_CHAVE_CIFRA", "aws_secretsmanager_secret.mensagens")
    for arquivo in (SP / "prod.tf", VIRGINIA / "ecs.tf"):
        texto = _texto(arquivo)
        assert [p for p in proibidas if p in texto] == [], f"{arquivo} liga a gravação da conversa (#649)"


def test_a_producao_nao_liga_a_conducao_do_relato_vago() -> None:
    """#299: a condução muda o que a Maria diz. Só no release, até o teste da equipe e o horário combinado; quem ligar na
    produção tira esta trava e cita a decisão registrada."""
    for arquivo in (SP / "prod.tf", VIRGINIA / "ecs.tf"):
        assert "CONDUCAO_RELATO_VAGO" not in _texto(arquivo), f"{arquivo} liga a condução do relato vago (#299)"


def test_o_service_de_producao_nasce_sem_tasks_e_sem_trocar_o_trafego() -> None:
    prod = _texto(SP / "prod.tf")
    padrao = re.search(r'variable "prod_desired_count"\s*\{[^}]*default\s*=\s*(\d+)', prod)
    assert padrao is not None
    assert padrao.group(1) == "0"
    assert 'name            = "api-prod-sp"' in prod


def test_a_producao_nao_usa_segredos_nem_roles_do_release() -> None:
    prod = _texto(SP / "prod.tf")
    release = [
        "aws_secretsmanager_secret.app.",
        "aws_secretsmanager_secret.email_nudecon.",
        "aws_iam_role.execution.",
        "aws_iam_role.task.",
        "aws_cloudwatch_log_group.api.",
        "aws_ecs_task_definition.api.",
    ]
    assert [r for r in release if r in prod] == []


def test_as_chaves_de_segredo_da_producao() -> None:
    """Uma chave faltando no segredo derruba a task ao subir. #681: a Virgínia foi derrubada, então a lista é conferida aqui."""
    sp = _chaves_de_segredos(_texto(SP / "prod.tf"))
    # #411: a produção em SP tem as chaves da Lambda de e-mail; #581: e a do STATUS_API_KEY (segredo próprio, só em SP).
    assert sp == [
        ["VERDE_API_URL", "VERDE_JWT_TOKEN", "VERDE_CLIENT_ID", "DATABASE_URL", "API_KEY"],
        ["EMAIL_NUDECON_URL", "EMAIL_NUDECON_API_KEY"],
        ["STATUS_API_KEY"],
    ]


def test_a_esteira_pode_redeployar_e_ler_o_segredo_da_producao_em_sp() -> None:
    oidc = _texto(SP / "github-oidc.tf")
    assert "aws_ecs_service.api_prod.id" in oidc
    assert oidc.count("aws_secretsmanager_secret.app_prod.arn") == 2


def test_a_producao_tem_cloudfront_proprio_que_manda_o_cabecalho_da_regra_do_alb() -> None:
    """O release e a produção não dividem distribuição: a da produção manda `X-Maria-Env: prod` à origem."""
    prod = _texto(SP / "prod.tf")
    bloco = re.search(r'resource "aws_cloudfront_distribution" "api_prod_sp" \{(.*?)\n\}\n', prod, re.S)
    assert bloco is not None
    assert re.search(r'custom_header\s*\{\s*name\s*=\s*"X-Maria-Env"\s*value\s*=\s*"prod"\s*\}', bloco.group(1))
    regra = re.search(r'http_header_name\s*=\s*"([^"]+)"\s*values\s*=\s*\["([^"]+)"\]', prod)
    assert regra is not None
    assert regra.groups() == ("X-Maria-Env", "prod")
    # A distribuição do release (cloudfront.tf) não manda cabeçalho: cai no padrão do ALB.
    assert "custom_header" not in _texto(SP / "cloudfront.tf")


def test_nenhuma_task_de_sp_recebe_a_chave_do_langsmith() -> None:
    """#215: a chave de um serviço externo de rastreamento, sem uso, deixa o relato a uma variável de ambiente de sair da
    infraestrutura (o tracing do LangSmith manda prompt e resposta). Se o tracing for decidido, volta com decisão registrada."""
    achados = [f.name for f in SP.glob("*.tf") if re.search(r"LANGSMITH|LANGCHAIN_", _texto(f))]
    assert achados == []
