"""`scripts/avisos.py` e o handler da Lambda do Telegram (issue #577), sem rede e sem AWS de verdade."""

import importlib.util
import json
import subprocess
import urllib.error
from pathlib import Path
from typing import Any

import pytest

import avisos
from avisar_token_verde import main, montar_aviso, montar_mensagem_da_equipe

RAIZ = Path(__file__).resolve().parents[2]
EXECUCAO = "https://github.com/dgd-dprj/maria-langgraph-pp/actions/runs/1"
TOPICO = "arn:aws:sns:sa-east-1:000000000000:maria-langgraph-pp-avisos-sp"
TOKEN_FICTICIO = "123456:token-ficticio-do-bot"


def _carregar_handler() -> Any:
    caminho = RAIZ / "infra/terraform-sp/lambdas/avisos_telegram/handler.py"
    spec = importlib.util.spec_from_file_location("handler_avisos_telegram", caminho)
    assert spec and spec.loader
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


class Aws:
    def __init__(self, codigo: int = 0) -> None:
        self.codigo = codigo
        self.chamadas: list[list[str]] = []

    def __call__(self, comando: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        self.chamadas.append(comando)
        return subprocess.CompletedProcess(comando, self.codigo, "", "")


def _mensagem() -> dict[str, Any]:
    return avisos.montar_mensagem(
        origem="teste", titulo="Token do Verde renovado", texto="Tudo certo.", ambiente="Produção (SP)",
        dados={"Nova expiração": "2026-12-27"}, link=EXECUCAO, protocolo="P-1",
    )  # fmt: skip


def test_publica_no_topico_com_um_corpo_por_protocolo() -> None:
    aws = Aws()
    assert avisos.publicar(TOPICO, _mensagem(), "sa-east-1", aws) == 0
    comando = aws.chamadas[0]
    assert comando[:3] == ["aws", "sns", "publish"]
    assert comando[comando.index("--topic-arn") + 1] == TOPICO
    assert comando[comando.index("--message-structure") + 1] == "json"
    corpo = json.loads(comando[comando.index("--message") + 1])
    assert "Nova expiração: 2026-12-27" in corpo["default"]
    assert json.loads(corpo["lambda"])["link"] == EXECUCAO


def test_falha_do_sns_vira_codigo_de_saida_sem_levantar() -> None:
    assert avisos.publicar(TOPICO, _mensagem(), "sa-east-1", Aws(codigo=254)) == 254


def test_assunto_longo_e_cortado_em_100_caracteres() -> None:
    mensagem = avisos.montar_mensagem(origem="t", titulo="x" * 300, texto="y")
    aws = Aws()
    avisos.publicar(TOPICO, mensagem, "sa-east-1", aws)
    assert len(aws.chamadas[0][aws.chamadas[0].index("--subject") + 1]) == 100


def test_severidade_invalida_e_recusada() -> None:
    with pytest.raises(ValueError):
        avisos.montar_mensagem(origem="t", titulo="a", texto="b", severidade="grave")


def test_aviso_do_token_vira_mensagem_da_equipe_sem_segredo() -> None:
    corpo = montar_aviso("prod", "failure", "redeploy do ECS", None, EXECUCAO, __import__("datetime").date(2026, 11, 30))
    assert corpo is not None
    mensagem = montar_mensagem_da_equipe(corpo, "prod")
    assert mensagem["severidade"] == "erro" and mensagem["link"] == EXECUCAO
    assert mensagem["dados"] == {"Resultado": "Falha na renovação", "Etapa": "redeploy do ECS"}


def test_main_publica_no_topico_e_falha_ao_publicar_nao_levanta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "renovado.json").write_text(json.dumps({"expiraEm": "2026-12-27"}), encoding="utf-8")
    env = {"AMBIENTE": "prod", "STATUS_DO_JOB": "success", "URL_DA_EXECUCAO": EXECUCAO, "AVISOS_TOPIC_ARN": TOPICO}
    aws = Aws()
    monkeypatch.setattr(subprocess, "run", aws)
    assert main(env, tmp_path) == 0
    assert len(aws.chamadas) == 1
    aws.codigo = 255
    assert main(env, tmp_path) == 1
    assert "código 255" in capsys.readouterr().out


def test_telegram_recebe_o_texto_formatado_e_o_token_so_na_url(monkeypatch: pytest.MonkeyPatch) -> None:
    handler = _carregar_handler()
    pedidos: list[Any] = []

    def abrir(pedido: Any, timeout: float) -> "Resposta":
        pedidos.append(pedido)
        return Resposta()

    class Resposta:
        def __enter__(self) -> "Resposta":
            return self

        def __exit__(self, *_: object) -> None:
            return None

    monkeypatch.setattr(handler.urllib.request, "urlopen", abrir)
    monkeypatch.setattr(handler, "_ler_segredo", lambda: {"token": TOKEN_FICTICIO, "chat_id": "-100123"})
    evento = {"Records": [{"Sns": {"Message": json.dumps(_mensagem())}}]}
    assert handler.lambda_handler(evento) == {"enviados": 1}
    corpo = json.loads(pedidos[0].data)
    assert corpo["chat_id"] == "-100123"
    assert corpo["text"].startswith("ℹ️ Token do Verde renovado") and EXECUCAO in corpo["text"]
    assert TOKEN_FICTICIO not in json.dumps(corpo)


def test_erro_do_telegram_falha_a_invocacao_sem_expor_o_token(monkeypatch: pytest.MonkeyPatch) -> None:
    handler = _carregar_handler()

    def recusa(pedido: Any, timeout: float) -> None:
        raise urllib.error.HTTPError(pedido.full_url, 401, "Unauthorized", None, None)  # type: ignore[arg-type]

    monkeypatch.setattr(handler.urllib.request, "urlopen", recusa)
    with pytest.raises(RuntimeError) as erro:
        handler.enviar(TOKEN_FICTICIO, "-100123", "oi")
    assert "HTTP 401" in str(erro.value) and TOKEN_FICTICIO not in str(erro.value)
    assert erro.value.__cause__ is None


def test_alarme_do_cloudwatch_vira_aviso_em_portugues_com_link_e_volta_ao_normal() -> None:
    handler = _carregar_handler()
    alarme = {
        "AlarmName": "Produção sem tarefa rodando",
        "AlarmDescription": "O serviço api-prod-sp ficou 5 minutos sem tarefa.",
        "NewStateValue": "ALARM",
        "StateChangeTime": "2026-11-30T18:00:00.000+0000",
    }
    texto = handler.formatar(handler.converter(json.dumps(alarme)))
    assert texto.startswith("🚨 Produção sem tarefa rodando") and "api-prod-sp" in texto
    assert "Ambiente: produção" in texto and "alarmsV2:alarm/Produ%C3%A7%C3%A3o" in texto
    volta = handler.formatar(handler.converter(json.dumps({**alarme, "NewStateValue": "OK"})))
    assert volta.startswith("ℹ️ Produção sem tarefa rodando: voltou ao normal")


def test_texto_do_budgets_chega_ao_grupo_sem_ser_json() -> None:
    handler = _carregar_handler()
    texto = handler.formatar(handler.converter("AWS Budgets: gasto do ECR passou de 100% do limite."))
    assert texto.startswith("⚠️ Orçamento da AWS") and "passou de 100%" in texto
