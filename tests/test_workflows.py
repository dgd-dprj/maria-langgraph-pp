"""Workflows do GitHub Actions alterados pela fundação (#209).

Não substituem a execução real no GitHub, mas pegam o que dá para pegar
localmente: YAML válido, gatilhos e a renovação do token do Verde
executada de verdade.
"""

import base64
import json
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

import pytest
import yaml

WORKFLOWS = Path(__file__).parent.parent / ".github" / "workflows"


def _carregar(nome: str) -> dict[Any, Any]:
    dados = yaml.safe_load((WORKFLOWS / nome).read_text(encoding="utf-8"))
    assert isinstance(dados, dict)
    return dados


def _gatilhos(workflow: dict[Any, Any]) -> dict[str, Any]:
    # O PyYAML lê a chave `on:` como o booleano True (YAML 1.1).
    gatilhos = workflow.get("on", workflow.get(True))
    assert isinstance(gatilhos, dict)
    return gatilhos


@pytest.mark.parametrize("nome", sorted(p.name for p in WORKFLOWS.glob("*.yml")))
def test_yaml_valido(nome: str) -> None:
    _carregar(nome)


def test_ci_dispara_em_pr_para_develop_staging_e_main() -> None:
    # Os gatilhos de antes da migração voltaram no corte (#268); `migration` saiu
    # depois do merge da migration em develop (PR #267). `staging` entrou com a #427.
    assert _gatilhos(_carregar("ci.yml")) == {"pull_request": {"branches": ["develop", "staging", "main"]}}


def test_deploys_seguem_o_gitlab_flow() -> None:
    # #427: develop é dev (sem deploy), staging alimenta o release (QA), main é a produção.
    # A produção não mudou: continua disparando só em main.
    # #689: o release também dispara à mão (workflow_dispatch), para repetir a publicação que não começou.
    assert _gatilhos(_carregar("deploy-release.yml")) == {"push": {"branches": ["staging"]}, "workflow_dispatch": None}
    assert _gatilhos(_carregar("deploy-prod.yml")) == {"push": {"branches": ["main"]}}


def test_release_a_mao_so_publica_a_staging() -> None:
    # #689: o disparo manual deixa escolher a branch; os dois jobs só rodam na staging, para nada fora dela
    # (sem PR nem QA) chegar ao release.
    jobs = _carregar("deploy-release.yml")["jobs"]
    assert set(jobs) == {"test", "deploy"}
    for job in jobs.values():
        assert job["if"] == "github.ref == 'refs/heads/staging'"


def _origem_do_pr(destino: str, origem: str) -> int:
    passo = next(p for p in _carregar("ci.yml")["jobs"]["test"]["steps"] if p.get("name") == "Origem do PR")
    assert passo["env"] == {"DESTINO": "${{ github.base_ref }}", "ORIGEM": "${{ github.head_ref }}"}
    return subprocess.run(["bash", "-c", passo["run"]], env={"DESTINO": destino, "ORIGEM": origem}, capture_output=True).returncode


@pytest.mark.skipif(sys.platform == "win32" or shutil.which("bash") is None, reason="o passo roda em bash, no runner Linux do CI")
@pytest.mark.parametrize(
    ("destino", "origem", "aceita"),
    [
        ("main", "staging", True),
        ("main", "develop", False),
        ("main", "fix/qualquer", False),
        ("staging", "develop", True),
        ("staging", "feat/qualquer", False),
        ("develop", "feat/qualquer", True),
    ],
)
def test_ci_confere_a_origem_do_pr(destino: str, origem: str, aceita: bool) -> None:
    assert (_origem_do_pr(destino, origem) == 0) is aceita


def test_ci_mantem_os_jobs_que_os_rulesets_exigem() -> None:
    # `test` e `imagem` são checks obrigatórios nos rulesets de develop e main (#214).
    # Um job renomeado deixa o check obrigatório pendente para sempre, e nenhum PR entra.
    assert {"test", "imagem"} <= set(_carregar("ci.yml")["jobs"])


def test_ci_roda_as_duas_suites_e_postgres_16_provisorio() -> None:
    job = _carregar("ci.yml")["jobs"]["test"]
    assert job["services"]["postgres"]["image"] == "pgvector/pgvector:pg16"
    comandos = [passo.get("run", "") for passo in job["steps"]]
    assert 'uv run pytest -m "not postgres and not integracao"' in comandos
    assert "uv run pytest -m postgres" in comandos


def test_ci_constroi_a_imagem_e_confere_o_health() -> None:
    passos = _carregar("ci.yml")["jobs"]["imagem"]["steps"]
    comandos = "\n".join(passo.get("run", "") for passo in passos)
    assert "docker build" in comandos
    assert "/health" in comandos


def test_ponta_a_ponta_nunca_sai_do_simulado() -> None:
    # #502: o job conversa com a Maria inteira, mas nunca com o Verde de homologação
    # (cópia de dados reais) nem com o Bedrock: sem credencial da AWS e sem token do Verde.
    job = _carregar("ci.yml")["jobs"]["ponta_a_ponta"]
    texto = json.dumps(job)
    assert "configure-aws-credentials" not in texto
    assert "secrets." not in texto
    assert job["defaults"]["run"]["shell"] == "bash", "sem o bash explícito, a falha do roteiro some no `| tee`"
    comandos = "\n".join(passo.get("run", "") for passo in job["steps"])
    assert "fluxos_ponta_a_ponta.py --grupo falha-encaminhamento" in comandos
    assert "modo mock" in comandos

    raiz = WORKFLOWS.parent.parent
    base = yaml.safe_load((raiz / "docker-compose.yml").read_text(encoding="utf-8"))
    override = yaml.safe_load((raiz / "docker-compose.ponta-a-ponta.yml").read_text(encoding="utf-8"))
    ambiente = {**base["services"]["app"]["environment"], **override["services"]["app"]["environment"]}
    assert ambiente["APP_ENV"].endswith("test}"), "APP_ENV=test liga a IA e o e-mail simulados"
    assert not [nome for nome in ambiente if nome.startswith(("VERDE_", "AWS_", "EMAIL_NUDECON_"))]
    assert "volumes" not in override["services"]["app"], "nenhuma credencial montada no container"


def test_codeql_analisa_python_e_os_workflows() -> None:
    job = _carregar("codeql.yml")["jobs"]["analisar"]
    assert set(job["strategy"]["matrix"]["linguagem"]) == {"python", "actions"}
    assert job["permissions"]["security-events"] == "write"


def test_depuracao_so_roda_em_falha_de_pr_do_proprio_repositorio() -> None:
    # #503: o workflow_run tem acesso à AWS e roda o código do PR; nunca para fork, nunca abre PR.
    workflow = _carregar("depuracao.yml")
    assert _gatilhos(workflow)["workflow_run"] == {"workflows": ["CI"], "types": ["completed"]}
    job = workflow["jobs"]["investigar"]
    condicao = " ".join(job["if"].split())
    assert "github.event.workflow_run.conclusion == 'failure'" in condicao
    assert "github.event.workflow_run.head_repository.full_name == github.repository" in condicao
    assert job["permissions"] == {"contents": "read", "actions": "read", "issues": "write", "id-token": "write"}
    assert "pull-requests" not in job["permissions"], "a rotina não abre PR"
    texto = json.dumps(job)
    assert "AWS_ROLE_ARN_NICOLE" in texto and "sa-east-1" in texto
    assert "secrets." not in texto


def test_qa_da_staging_roda_depois_da_publicacao_e_so_le_a_aws() -> None:
    # #502, parte C: depois do "Deploy — release (homolog)" da staging, com sucesso; a chave do release vem do
    # segredo RELEASE_API_KEY, que só vai para o passo do QA e nunca é impressa.
    workflow = _carregar("qa-staging.yml")
    assert _gatilhos(workflow)["workflow_run"] == {
        "workflows": ["Deploy — release (homolog)"],
        "types": ["completed"],
        "branches": ["staging"],
    }
    job = workflow["jobs"]["qa"]
    assert "github.event.workflow_run.conclusion == 'success'" in job["if"]
    assert job["permissions"] == {"contents": "read", "actions": "read", "pull-requests": "write", "id-token": "write"}
    passos = {p.get("name") or p.get("uses", ""): p for p in job["steps"]}
    assert passos["QA do release"]["env"]["RELEASE_API_KEY"] == "${{ secrets.RELEASE_API_KEY }}"
    assert sum("secrets." in json.dumps(p) for p in job["steps"]) == 1, "o segredo vai só para o passo do QA"
    texto = json.dumps(job)
    assert "vars.AWS_ROLE_ARN }}" in texto and "sa-east-1" in texto
    assert (WORKFLOWS.parent.parent / "scripts" / "qa" / "qa_staging.py").is_file()


def test_nenhum_workflow_usa_node_para_a_aplicacao() -> None:
    for nome in ("ci.yml", "deploy-prod.yml", "deploy-release.yml"):
        texto = (WORKFLOWS / nome).read_text(encoding="utf-8")
        assert "pnpm" not in texto
        assert "setup-node" not in texto


# Renovação do token do Verde (#316): o script Python embutido no workflow roda
# de verdade, com o AWS CLI e a Verde simulados. Tokens e ids inventados.
TOKEN_VELHO_ASSINATURA = "assinatura-velha-inventada"
TOKEN_NOVO = "token-novo-inventado"
DEPLOY_NOVO = "ecs-svc/novo"
DEPLOY_VELHO = "ecs-svc/velho"


def _script_da_renovacao() -> str:
    passos = _carregar("verificar-token-verde.yml")["jobs"]["verificar"]["steps"]
    run = next(p["run"] for p in passos if "python3 - <<'EOF'" in p.get("run", ""))
    return str(run.split("python3 - <<'EOF'\n", 1)[1].split("\nEOF", 1)[0])


def _token_que_vence_em(dias: float) -> str:
    carga = base64.urlsafe_b64encode(json.dumps({"exp": time.time() + dias * 86400}).encode()).decode().rstrip("=")
    return f"cabecalho.{carga}.{TOKEN_VELHO_ASSINATURA}"


class _RespostaVerde:
    def __init__(self, corpo: dict[str, Any]) -> None:
        self.status = 200
        self._corpo = json.dumps(corpo).encode()

    def __enter__(self) -> "_RespostaVerde":
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def read(self) -> bytes:
        return self._corpo


def _renovar(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    *,
    dias: float = 3,
    estabiliza: bool = True,
    deploys_depois: tuple[str, ...] = (DEPLOY_NOVO,),
    grava: bool = True,
) -> tuple[int, str, list[list[str]]]:
    """Roda o script de renovação; devolve o código de saída, a saída e os comandos `aws` chamados."""
    (tmp_path / "secret.json").write_text(
        json.dumps(
            {
                "VERDE_API_URL": "https://verde.invalido",
                "VERDE_JWT_TOKEN": _token_que_vence_em(dias),
                "VERDE_CLIENT_ID": "cliente-inventado",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    # No Actions o script roda na raiz do checkout e importa `scripts/conferir_token_verde.py` (#298).
    monkeypatch.syspath_prepend(str(WORKFLOWS.parent.parent / "scripts"))
    for nome, valor in {"AMBIENTE": "prod", "AWS_REGION": "us-east-1", "ECS_CLUSTER": "maria-langgraph-pp", "ECS_SERVICE": "api"}.items():
        monkeypatch.setenv(nome, valor)

    def verde(req: urllib.request.Request, timeout: float = 0) -> _RespostaVerde:
        if req.full_url.endswith("/token/status"):
            return _RespostaVerde(
                {"dados": {"valido": True, "expirado": False, "revogado": False, "expiraEm": "2026-11-01T09:28:22-03:00"}}
            )
        assert req.full_url.endswith("/token/refresh")
        return _RespostaVerde({"token": TOKEN_NOVO, "expiraEm": "2026-11-30T09:28:22-03:00"})

    chamados: list[list[str]] = []

    def aws(args: list[str], check: bool = False, **_: Any) -> subprocess.CompletedProcess[str]:
        chamados.append(args)
        saida = ""
        if args[1:3] == ["secretsmanager", "put-secret-value"] and not grava:
            raise subprocess.CalledProcessError(254, args)
        if args[1:3] == ["ecs", "update-service"]:
            saida = json.dumps(
                {"service": {"deployments": [{"id": DEPLOY_NOVO, "status": "PRIMARY"}, {"id": DEPLOY_VELHO, "status": "ACTIVE"}]}}
            )
        elif args[1:3] == ["ecs", "wait"] and not estabiliza:
            raise subprocess.CalledProcessError(255, args)
        elif args[1:3] == ["ecs", "describe-services"]:
            deploys = [{"id": d, "status": "PRIMARY" if i == 0 else "ACTIVE"} for i, d in enumerate(deploys_depois)]
            saida = json.dumps({"services": [{"deployments": deploys, "runningCount": 1, "desiredCount": 1}]})
        return subprocess.CompletedProcess(args, 0, saida, "")

    monkeypatch.setattr(urllib.request, "urlopen", verde)
    monkeypatch.setattr(subprocess, "run", aws)
    codigo = 0
    try:
        exec(compile(_script_da_renovacao(), "verificar-token-verde.yml", "exec"), {"__name__": "__main__"})
    except SystemExit as fim:
        codigo = int(fim.code or 0)
    saida = capsys.readouterr().out
    assert TOKEN_NOVO not in saida and TOKEN_VELHO_ASSINATURA not in saida, "token no log"
    return codigo, saida, chamados


def _subcomandos(chamados: list[list[str]]) -> list[str]:
    return [" ".join(c[1:3]) for c in chamados]


def test_renovacao_espera_o_container_novo_subir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    codigo, saida, chamados = _renovar(monkeypatch, tmp_path, capsys)
    assert codigo == 0, saida
    assert _subcomandos(chamados) == ["secretsmanager put-secret-value", "ecs update-service", "ecs wait", "ecs describe-services"]
    assert "container novo no ar" in saida


def test_renovacao_falha_se_o_servico_nao_estabiliza(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # O caso de 2026-10-22: o redeploy travou, e o container antigo seguiu com o token invalidado.
    codigo, saida, _ = _renovar(monkeypatch, tmp_path, capsys, estabiliza=False)
    assert codigo == 1
    assert "container novo não subiu" in saida
    assert "token INVALIDADO" in saida
    assert "não estabilizou" in saida


def test_renovacao_falha_se_sobra_o_deploy_antigo(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    codigo, saida, _ = _renovar(monkeypatch, tmp_path, capsys, deploys_depois=(DEPLOY_VELHO,))
    assert codigo == 1
    assert "container novo não subiu" in saida
    assert "deploy antigo no ar: True" in saida


def test_renovacao_aceita_deploy_mais_novo_que_o_dela(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Um push no meio cria um deploy depois da gravação do segredo: os containers dele leem o token novo.
    codigo, saida, _ = _renovar(monkeypatch, tmp_path, capsys, deploys_depois=("ecs-svc/de-um-push-no-meio",))
    assert codigo == 0, saida


def test_falha_ao_gravar_o_segredo_nao_imprime_o_segredo(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Sem o try, o traceback do CalledProcessError imprimiria o comando, com o segredo dentro.
    codigo, saida, chamados = _renovar(monkeypatch, tmp_path, capsys, grava=False)
    assert codigo == 1
    assert "gravação no Secrets Manager falhou (código 254)" in saida
    assert _subcomandos(chamados) == ["secretsmanager put-secret-value"]


def test_token_saudavel_nao_pede_deploy(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    codigo, saida, chamados = _renovar(monkeypatch, tmp_path, capsys, dias=20)
    assert codigo == 0
    assert chamados == []
    assert "token saudável" in saida


def test_renovacao_registra_a_expiracao_nova_e_nunca_o_token(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # #571: o passo de aviso lê `renovado.json`; ele só existe se o token foi renovado e gravado.
    codigo, _, _ = _renovar(monkeypatch, tmp_path, capsys)
    assert codigo == 0
    assert json.loads((tmp_path / "renovado.json").read_text(encoding="utf-8")) == {"expiraEm": "2026-11-30T09:28:22-03:00"}
    assert TOKEN_NOVO not in (tmp_path / "renovado.json").read_text(encoding="utf-8")


def test_token_saudavel_nao_deixa_renovado_json(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _renovar(monkeypatch, tmp_path, capsys, dias=20)
    assert not (tmp_path / "renovado.json").exists()


@pytest.mark.parametrize(
    ("kwargs", "etapa"),
    [
        ({"grava": False}, "gravação do token novo no Secrets Manager"),
        ({"estabiliza": False}, "espera do serviço estabilizar"),
        ({"deploys_depois": (DEPLOY_VELHO,)}, "conferência do deploy novo"),
    ],
)
def test_a_falha_deixa_a_etapa_para_o_aviso(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str], kwargs: dict[str, Any], etapa: str
) -> None:
    codigo, _, _ = _renovar(monkeypatch, tmp_path, capsys, **kwargs)
    assert codigo == 1
    assert (tmp_path / "etapa.txt").read_text(encoding="utf-8") == etapa


def test_o_aviso_roda_depois_da_renovacao_sem_mudar_o_resultado_do_job() -> None:
    passos = _passos("verificar-token-verde.yml", "verificar")
    renovar = next(p for p in passos if p.get("id") == "renovar")
    aviso = next(p for p in passos if "Avisar por e-mail" in p.get("name", ""))
    assert passos.index(aviso) > passos.index(renovar)
    assert aviso["if"] == "always()"  # roda também quando a renovação falhou
    assert aviso["continue-on-error"] is True  # o aviso nunca troca o resultado do job
    assert aviso["env"]["STATUS_DO_JOB"] == "${{ job.status }}"
    assert aviso["env"]["EMAIL_AVISO_URL"] == "${{ secrets.EMAIL_AVISO_URL }}"
    assert aviso["env"]["EMAIL_AVISO_API_KEY"] == "${{ secrets.EMAIL_AVISO_API_KEY }}"
    assert aviso["run"] == "python3 scripts/avisar_token_verde.py"


def test_deploy_avisa_o_resultado_sem_mudar_o_resultado_do_deploy() -> None:
    """#582: o último job roda sempre, depois do teste e do deploy, e nunca troca o resultado da execução."""
    nome, ambiente = "deploy-prod.yml", "produção"
    job = _carregar(nome)["jobs"]["avisar"]
    assert job["needs"] == ["test", "deploy"] and job["if"] == "always()"
    assert job["continue-on-error"] is True
    aviso = next(p for p in job["steps"] if p.get("name") == "Avisar o resultado do deploy")
    assert aviso["run"] == "python3 scripts/avisar_deploy.py"
    assert aviso["env"]["AMBIENTE"] == ambiente
    assert aviso["env"]["RESULTADO_TESTE"] == "${{ needs.test.result }}"
    assert aviso["env"]["RESULTADO_DEPLOY"] == "${{ needs.deploy.result }}"
    assert aviso["env"]["AVISOS_TOPIC_ARN"] == "${{ vars.AVISOS_TOPIC_ARN }}"
    # Nenhum segredo do app ou do Verde entra no passo do aviso; só o que a mensagem leva.
    assert not any("secrets." in str(valor) for valor in aviso["env"].values())


def test_deploy_do_release_nao_avisa_no_telegram() -> None:
    """#645: só a produção avisa; o release (homologação) não publica no tópico de avisos."""
    assert "avisar" not in _carregar("deploy-release.yml")["jobs"]


def test_workflow_dispatch_tem_o_modo_de_teste_do_aviso_que_nao_renova() -> None:
    wf = _carregar("verificar-token-verde.yml")
    entrada = _gatilhos(wf)["workflow_dispatch"]["inputs"]["testar_aviso"]
    assert entrada["type"] == "boolean" and entrada["default"] is False
    passos = _passos("verificar-token-verde.yml", "verificar")
    renovar = next(p for p in passos if p.get("id") == "renovar")
    assert renovar["if"] == "${{ !inputs.testar_aviso }}"  # no teste, nada é consultado nem renovado
    aviso = next(p for p in passos if "Avisar por e-mail" in p.get("name", ""))
    assert aviso["env"]["TESTE_AVISO"] == "${{ inputs.testar_aviso }}"


# --- Conferência do token do Verde depois do deploy (#298) ---


def _passos(nome: str, job: str) -> list[dict[str, Any]]:
    passos = _carregar(nome)["jobs"][job]["steps"]
    assert isinstance(passos, list)
    return passos


@pytest.mark.parametrize(("nome", "ambiente"), [("deploy-release.yml", "release"), ("deploy-prod.yml", "prod")])
def test_deploy_confere_o_token_do_verde_depois_do_services_stable(nome: str, ambiente: str) -> None:
    passos = _passos(nome, "deploy")
    espera = next(i for i, p in enumerate(passos) if "services-stable" in p.get("run", ""))
    conferencia = passos[espera + 1]
    assert conferencia["env"] == {"AMBIENTE": ambiente}
    assert "scripts/conferir_token_verde.py" in conferencia["run"]
    assert "maria-langgraph-pp-${AMBIENTE}/app" in conferencia["run"]


@pytest.mark.parametrize("nome", ["deploy-release.yml", "deploy-prod.yml"])
def test_conferencia_do_deploy_e_so_leitura(nome: str) -> None:
    # A renovação invalida o token antigo na hora e tem um dono só (verificar-token-verde.yml).
    texto = "\n".join(p.get("run", "") for p in _passos(nome, "deploy")).lower()
    assert "refresh" not in texto
    assert "put-secret-value" not in texto


def test_verificar_token_verde_usa_o_mesmo_script_da_conferencia() -> None:
    passos = _passos("verificar-token-verde.yml", "verificar")
    assert passos[0]["uses"].startswith("actions/checkout@")  # o script mora no repositório
    renovacao = next(p for p in passos if "Checar e renovar" in p.get("name", ""))["run"]
    assert "from conferir_token_verde import" in renovacao
    assert '"/autenticacao/token/status"' not in renovacao  # a consulta de status saiu do corpo inline


def test_release_publica_e_redeploya_so_em_sao_paulo() -> None:
    # #463: a Virgínia saiu na #500; o release roda no cluster e no service de São Paulo.
    env = _carregar("deploy-release.yml")["env"]
    assert env["AWS_REGION"] == "sa-east-1"
    assert env["ECR_REPO"] == "185327115563.dkr.ecr.sa-east-1.amazonaws.com/maria-langgraph-pp"
    assert (env["ECS_CLUSTER"], env["ECS_SERVICE"]) == ("maria-langgraph-pp-sp", "api-release-sp")
    texto = (WORKFLOWS / "deploy-release.yml").read_text(encoding="utf-8")
    assert "us-east-1" not in texto.replace("Virgínia", "")


def test_release_nao_redeploya_com_desired_count_zero() -> None:
    passos = _passos("deploy-release.yml", "deploy")
    forcar = next(p for p in passos if "Forçar novo deployment" in p.get("name", ""))["run"]
    assert "desiredCount" in forcar and "-gt 0" in forcar


def test_verificar_token_usa_a_regiao_de_cada_ambiente() -> None:
    job = _carregar("verificar-token-verde.yml")["jobs"]["verificar"]
    por_ambiente = {m["ambiente"]: m for m in job["strategy"]["matrix"]["include"]}
    assert por_ambiente["prod"] == {
        "ambiente": "prod",
        "ecs_service": "api-prod-sp",
        "ecs_cluster": "maria-langgraph-pp-sp",
        "aws_region": "sa-east-1",
    }
    assert por_ambiente["release"] == {
        "ambiente": "release",
        "ecs_service": "api-release-sp",
        "ecs_cluster": "maria-langgraph-pp-sp",
        "aws_region": "sa-east-1",
    }
    assert "${{ matrix.aws_region }}" in str(job["steps"])


def test_producao_publica_e_redeploya_so_em_sao_paulo() -> None:
    # #509: depois do corte a produção roda no cluster e no service de São Paulo; a Virgínia saiu.
    env = _carregar("deploy-prod.yml")["env"]
    assert env["AWS_REGION"] == "sa-east-1"
    assert env["ECR_REPO"] == "185327115563.dkr.ecr.sa-east-1.amazonaws.com/maria-langgraph-pp"
    assert (env["ECS_CLUSTER"], env["ECS_SERVICE"]) == ("maria-langgraph-pp-sp", "api-prod-sp")
    texto = (WORKFLOWS / "deploy-prod.yml").read_text(encoding="utf-8")
    assert "us-east-1" not in texto.replace("Virgínia", "")


def test_producao_nao_redeploya_com_desired_count_zero() -> None:
    passos = _passos("deploy-prod.yml", "deploy")
    forcar = next(p for p in passos if "Forçar novo deployment" in p.get("name", ""))["run"]
    assert "desiredCount" in forcar and "-gt 0" in forcar


def test_ci_confere_a_versao_dos_fluxos_so_nos_prs_para_a_develop() -> None:
    # #542: o PR que muda um fluxo precisa de "Solicitado por" e "Resumo da mudança". Não é check obrigatório do ruleset.
    job = _carregar("ci.yml")["jobs"]["versao-dos-fluxos"]
    assert job["if"] == "github.base_ref == 'develop'"
    texto = str(job["steps"])
    assert "base.sha" in texto and "verificar-pr" in texto
    # O corpo do PR vai por variável de ambiente, nunca interpolado no script (é texto de quem abre o PR).
    comandos = "\n".join(passo.get("run", "") for passo in job["steps"])
    assert "github.event.pull_request.body" not in comandos
    assert "versao-dos-fluxos" not in {"test", "imagem"}


@pytest.mark.parametrize("nome", ["deploy-release.yml", "deploy-prod.yml"])
def test_deploy_leva_a_versao_dos_fluxos_na_imagem_e_publica_a_tag_do_commit(nome: str) -> None:
    # #542: metadados da versão dentro da imagem, tag `sha-<commit>` além da tag do ambiente, e o deploy não depende deles.
    assert _carregar(nome)["permissions"]["pull-requests"] == "read"
    passos = _passos(nome, "deploy")
    meta = next(p for p in passos if "Metadados da versão" in p.get("name", ""))["run"]
    assert "montar_versao_meta.py" in meta and "|| echo" in meta
    build = next(p for p in passos if "Build e push" in p.get("name", ""))["run"]
    assert "--build-arg VERSAO_META" in build
    assert '-t "$ECR_REPO:sha-$GITHUB_SHA"' in build
    assert 'docker push "$ECR_REPO:sha-$GITHUB_SHA"' in build


def test_drift_cobre_o_sp_roda_por_agenda_e_avisa_so_o_sp_sem_mudar_o_resultado() -> None:
    # #584: agenda diária, aviso só do SP e que nunca muda o resultado do plan.
    workflow = _carregar("terraform-drift.yml")
    gatilhos = _gatilhos(workflow)
    assert gatilhos["schedule"] == [{"cron": "0 11 * * *"}]
    # #728: sem push (o código chega antes do apply aprovado); roda depois do apply da staging.
    assert "push" not in gatilhos
    assert gatilhos["workflow_run"] == {"workflows": ["Terraform SP — apply na staging"], "types": ["completed"]}
    assert "conclusion == 'success'" in workflow["jobs"]["plan"]["if"]
    assert _carregar("terraform-apply-staging.yml")["name"] == "Terraform SP — apply na staging"
    matriz = workflow["jobs"]["plan"]["strategy"]["matrix"]["include"]
    # #685: o plan da Virgínia saiu (produção legada derrubada na #681); só São Paulo.
    assert {m["diretorio"]: m["avisa"] for m in matriz} == {"infra/terraform-sp": True}
    assert "continue-on-error" not in workflow["jobs"]["plan"]
    passos = _passos("terraform-drift.yml", "plan")
    # #722: sempre a staging, que é o que a esteira aplica.
    assert next(p for p in passos if str(p.get("uses", "")).startswith("actions/checkout"))["with"]["ref"] == "staging"
    # #728: o apply esperando aprovação não vira drift.
    esperando = next(p for p in passos if p.get("id") == "esperando")
    assert "--status waiting" in esperando["run"] and "terraform-apply-staging.yml" in esperando["run"]
    assert workflow["permissions"]["actions"] == "read"
    plan = next(p for p in passos if p.get("id") == "plan")["run"]
    assert "-detailed-exitcode" in plan and "-lock=false" in plan and "apply" not in plan
    aviso = next(p for p in passos if "Avisar o drift" in p.get("name", ""))
    assert aviso["continue-on-error"] is True and aviso["if"].startswith("always()") and "matrix.avisa" in aviso["if"]
    assert "terraform apply" not in (WORKFLOWS / "terraform-drift.yml").read_text(encoding="utf-8")


def test_apply_na_staging_tem_aprovacao_trava_e_role_propria() -> None:
    # #687: só staging, plano com trava antes da aprovação, apply no environment `infra-staging`, um por vez.
    workflow = _carregar("terraform-apply-staging.yml")
    gatilhos = _gatilhos(workflow)
    assert gatilhos["push"]["branches"] == ["staging"]
    assert workflow["concurrency"] == {"group": "terraform-apply-sp", "cancel-in-progress": False}
    jobs = workflow["jobs"]
    assert "environment" not in jobs["plano"] and jobs["apply"]["environment"] == "infra-staging"
    assert jobs["apply"]["needs"] == "plano"
    texto = (WORKFLOWS / "terraform-apply-staging.yml").read_text(encoding="utf-8")
    assert "vars.AWS_APPLY_ROLE_ARN" in texto and "guardar_apply_terraform.py" in texto
    assert "upload-artifact" not in texto  # o plano pode ter valor sensível e o repositório é público
    plano_run = next(p for p in jobs["plano"]["steps"] if p.get("id") == "plan")["run"]
    assert "apply" not in plano_run and "-lock=false" in plano_run
