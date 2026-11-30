"""Aviso de deploy no tópico SNS da equipe (issue #582): concluído, falhou ou produção voltou para uma tag anterior.

Roda como último job dos workflows de deploy (`if: always()`, `continue-on-error: true`): só lê o resultado dos jobs
anteriores e publica. Falhar aqui nunca muda o resultado do deploy. A mensagem leva só ambiente, commit curto, tag, título
do PR de origem, o nome do passo que falhou e o link da execução: nenhum token, segredo ou dado de assistido.
"""

import os
import re
import sys
from typing import Any

import avisos

TAG_VALIDA = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
LIMITE_TITULO_DO_PR = 120


def _uma_linha(texto: str, limite: int) -> str:
    return " ".join(texto.split())[:limite]


def montar_aviso(env: dict[str, str]) -> dict[str, Any]:
    """O aviso do deploy a partir das variáveis do job. `RESULTADO_TESTE` e `RESULTADO_DEPLOY` vêm de `needs.*.result`."""
    ambiente = env.get("AMBIENTE", "produção")
    sha = env.get("COMMIT_SHA", "")
    teste, deploy = env.get("RESULTADO_TESTE", ""), env.get("RESULTADO_DEPLOY", "")
    rollback = env.get("TAG_DO_ROLLBACK", "")
    dados = {"Commit": sha[:7], "Tag": f"sha-{sha}" if sha else ""}
    if env.get("PR_NUMERO"):
        dados["PR"] = f"#{env['PR_NUMERO']}"
    titulo_do_pr = _uma_linha(env.get("PR_TITULO", ""), LIMITE_TITULO_DO_PR)
    link = env.get("URL_DA_EXECUCAO", "")
    if rollback:
        if not TAG_VALIDA.match(rollback):
            raise ValueError("tag do rollback inválida")
        concluiu = deploy == "success"
        return avisos.montar_mensagem(
            origem="deploy",
            titulo=f"{'Produção voltou' if concluiu else 'Volta da produção falhou'} para {rollback}",
            texto=f"O ambiente {ambiente} {'voltou' if concluiu else 'não conseguiu voltar'} para a imagem {rollback}.",
            severidade="aviso" if concluiu else "erro",
            ambiente=ambiente,
            dados={"Tag": rollback},
            link=link,
        )
    if deploy == "success":
        return avisos.montar_mensagem(
            origem="deploy",
            titulo=f"Deploy da {ambiente} concluído",
            texto=titulo_do_pr or "A versão nova está no ar.",
            severidade="info",
            ambiente=ambiente,
            dados={k: v for k, v in dados.items() if v},
            link=link,
        )
    passo = _uma_linha(env.get("PASSO_QUE_FALHOU", ""), 80)
    if teste != "success":
        passo = passo or "testes"
        causa = "Os testes falharam antes do deploy."
    else:
        passo = passo or "deploy"
        causa = "O deploy não terminou."
    estado = "cancelado" if deploy == "cancelled" else "falhou"
    return avisos.montar_mensagem(
        origem="deploy",
        titulo=f"Deploy da {ambiente} {estado}",
        texto=f"{causa} Passo: {passo}.",
        severidade="erro",
        ambiente=ambiente,
        dados={k: v for k, v in dados.items() if v},
        link=link,
    )


def main(env: dict[str, str] | None = None) -> int:
    env = dict(os.environ) if env is None else env
    topico = env.get("AVISOS_TOPIC_ARN", "")
    if not topico:
        print("::notice::AVISOS_TOPIC_ARN vazio: nenhum aviso de deploy")
        return 0
    try:
        mensagem = montar_aviso(env)
    except ValueError:
        print("::warning::aviso de deploy não montado (tag do rollback inválida)")
        return 1
    codigo = avisos.publicar(topico, mensagem, env.get("AVISOS_REGIAO", "sa-east-1"))
    if codigo != 0:
        print(f"::warning::aviso de deploy não publicado (aws sns publish, código {codigo})")
        return 1
    print(f"aviso de deploy publicado: {mensagem['titulo']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
