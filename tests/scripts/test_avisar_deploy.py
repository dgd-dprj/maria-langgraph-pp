"""`scripts/avisar_deploy.py` (issue #582): a mensagem de cada resultado e a publicação, sem rede e sem AWS."""

from typing import Any

import pytest

import avisos
from avisar_deploy import main, montar_aviso

SHA = "0123456789abcdef0123456789abcdef01234567"
EXECUCAO = "https://github.com/dgd-dprj/maria-langgraph-pp/actions/runs/1"


def _env(**extra: str) -> dict[str, str]:
    base = {
        "AMBIENTE": "produção",
        "COMMIT_SHA": SHA,
        "RESULTADO_TESTE": "success",
        "RESULTADO_DEPLOY": "success",
        "PR_NUMERO": "604",
        "PR_TITULO": "Promoção para a produção: painel em /hoje",
        "URL_DA_EXECUCAO": EXECUCAO,
    }
    return {**base, **extra}


def test_deploy_concluido_leva_commit_tag_pr_e_link() -> None:
    m = montar_aviso(_env())
    assert m["titulo"] == "Deploy da produção concluído" and m["severidade"] == "info" and m["ambiente"] == "produção"
    assert m["texto"] == "Promoção para a produção: painel em /hoje"
    assert m["dados"] == {"Commit": "0123456", "Tag": f"sha-{SHA}", "PR": "#604"} and m["link"] == EXECUCAO


def test_deploy_concluido_sem_pr_ainda_avisa() -> None:
    m = montar_aviso(_env(PR_NUMERO="", PR_TITULO=""))
    assert m["texto"] == "A versão nova está no ar." and "PR" not in m["dados"]


def test_deploy_que_falha_diz_o_passo_e_o_link() -> None:
    m = montar_aviso(_env(RESULTADO_DEPLOY="failure", PASSO_QUE_FALHOU="Esperar o serviço estabilizar"))
    assert m["titulo"] == "Deploy da produção falhou" and m["severidade"] == "erro"
    assert "Passo: Esperar o serviço estabilizar." in m["texto"] and m["link"] == EXECUCAO


def test_teste_que_falha_antes_do_deploy() -> None:
    m = montar_aviso(_env(RESULTADO_TESTE="failure", RESULTADO_DEPLOY="skipped"))
    assert m["titulo"] == "Deploy da produção falhou" and "testes falharam" in m["texto"] and "Passo: testes." in m["texto"]


def test_deploy_cancelado_nao_e_confundido_com_sucesso() -> None:
    assert montar_aviso(_env(RESULTADO_DEPLOY="cancelled"))["titulo"] == "Deploy da produção cancelado"


def test_release_leva_o_ambiente_no_titulo() -> None:
    assert montar_aviso(_env(AMBIENTE="release"))["titulo"] == "Deploy da release concluído"


def test_rollback_tem_mensagem_propria() -> None:
    m = montar_aviso(_env(TAG_DO_ROLLBACK="sha-abc123"))
    assert m["titulo"] == "Produção voltou para sha-abc123" and m["severidade"] == "aviso" and m["dados"] == {"Tag": "sha-abc123"}
    falhou = montar_aviso(_env(TAG_DO_ROLLBACK="sha-abc123", RESULTADO_DEPLOY="failure"))
    assert falhou["titulo"] == "Volta da produção falhou para sha-abc123" and falhou["severidade"] == "erro"


@pytest.mark.parametrize("tag", ["a b", "sha;rm -rf", "x" * 200, "a\nb"])
def test_tag_de_rollback_invalida_nao_vira_mensagem(tag: str) -> None:
    with pytest.raises(ValueError):
        montar_aviso(_env(TAG_DO_ROLLBACK=tag))


def test_titulo_do_pr_vira_uma_linha_curta() -> None:
    m = montar_aviso(_env(PR_TITULO="linha um\nlinha dois " + "x" * 300))
    assert "\n" not in m["texto"] and len(m["texto"]) <= 120


def test_a_mensagem_nao_leva_segredo_nem_o_corpo_do_ambiente() -> None:
    m = montar_aviso(_env(AWS_SECRET_ACCESS_KEY="segredo-ficticio", GH_TOKEN="token-ficticio"))
    assert "segredo-ficticio" not in str(m) and "token-ficticio" not in str(m)


def test_publica_no_topico_e_devolve_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    publicados: list[tuple[str, dict[str, Any], str]] = []

    def publicar(topico: str, mensagem: dict[str, Any], regiao: str) -> int:
        publicados.append((topico, mensagem, regiao))
        return 0

    monkeypatch.setattr(avisos, "publicar", publicar)
    assert main(_env(AVISOS_TOPIC_ARN="arn:aws:sns:sa-east-1:1:avisos")) == 0
    assert publicados[0][0].endswith(":avisos") and publicados[0][2] == "sa-east-1"


def test_sem_topico_nao_avisa_e_nao_falha(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(avisos, "publicar", lambda *a: pytest.fail("não devia publicar"))
    assert main(_env()) == 0


def test_falha_ao_publicar_vira_codigo_de_saida_sem_levantar(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(avisos, "publicar", lambda *a: 255)
    assert main(_env(AVISOS_TOPIC_ARN="arn:aws:sns:sa-east-1:1:avisos")) == 1
