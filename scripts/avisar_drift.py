"""Aviso de drift do Terraform de SP no tópico SNS da equipe (issue #584).

Roda como passo do `terraform-drift.yml` depois do `plan -detailed-exitcode`: lê o código de saída do plan e o plano em JSON
(`terraform show -json`), conta os recursos que mudariam e publica. Plan limpo (código 0) não avisa. A mensagem leva só
contagens por ação e o endereço dos recursos **sem a chave entre colchetes** (que pode ser um e-mail), nunca valores do plano.
Falhar aqui nunca muda o resultado do job.

#728: quando o apply da staging espera aprovação (`APPLY_ESPERANDO`, o link da execução), a diferença é o que a
promoção trouxe e ainda não foi aplicado: o aviso diz isso, com o link para aprovar, e não "drift".
"""

import json
import os
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import avisos

LIMITE_DE_RECURSOS = 10
ACOES = {"create": "criar", "update": "alterar", "delete": "apagar", "replace": "recriar"}


def _acao(acoes: list[str]) -> str:
    if "delete" in acoes and "create" in acoes:
        return "replace"
    return next((a for a in ("delete", "create", "update") if a in acoes), "")


def resumir(plano: dict[str, Any]) -> tuple[Counter[str], list[str]]:
    """Contagem por ação e os endereços (sem chave) dos recursos que mudariam."""
    contagem: Counter[str] = Counter()
    enderecos: list[str] = []
    for recurso in plano.get("resource_changes", []):
        acao = _acao(recurso.get("change", {}).get("actions", []))
        if not acao:
            continue
        contagem[acao] += 1
        endereco = str(recurso.get("address", "")).split("[")[0]
        if endereco not in enderecos:
            enderecos.append(endereco)
    return contagem, enderecos


def _dia(instante: str) -> str:
    """'2026-12-14T15:16:06Z' -> '14/12'; vazio se não der para ler."""
    try:
        return f"{instante[8:10]}/{instante[5:7]}" if len(instante) >= 10 and instante[4] == "-" else ""
    except IndexError:
        return ""


def montar_aviso(codigo: str, plano: dict[str, Any] | None, link: str, esperando: str = "", desde: str = "") -> dict[str, Any] | None:
    """`None` quando não há o que avisar (plan sem mudança). `esperando`: o link do apply da staging que espera aprovação."""
    if codigo == "0":
        return None
    if codigo != "2" or plano is None:
        return avisos.montar_mensagem(
            origem="terraform",
            titulo="Drift no Terraform de SP: o plan falhou",
            texto="O plan agendado não terminou, então não dá para saber se há diferença entre a infra e o código.",
            severidade="erro",
            ambiente="São Paulo",
            link=link,
        )
    contagem, enderecos = resumir(plano)
    total = sum(contagem.values())
    partes = ", ".join(f"{contagem[a]} a {ACOES[a]}" for a in ACOES if contagem[a])
    extra = f" (+{len(enderecos) - LIMITE_DE_RECURSOS})" if len(enderecos) > LIMITE_DE_RECURSOS else ""
    if esperando:
        dia = _dia(desde)
        return avisos.montar_mensagem(
            origem="terraform",
            titulo="Apply de SP esperando aprovação",
            texto=(
                f"Não é drift: a promoção para a staging{f' de {dia}' if dia else ''} trouxe {total} recurso(s) ({partes}), "
                "e o apply espera a aprovação no environment infra-staging. Depois de aprovado, o aviso para."
            ),
            severidade="info",
            ambiente="São Paulo",
            dados={"Recursos": ", ".join(enderecos[:LIMITE_DE_RECURSOS]) + extra},
            link=esperando,
        )
    return avisos.montar_mensagem(
        origem="terraform",
        titulo="Drift no Terraform de SP",
        texto=f"A infra de São Paulo é diferente do código: {total} recurso(s) mudariam ({partes}).",
        severidade="aviso",
        ambiente="São Paulo",
        dados={"Recursos": ", ".join(enderecos[:LIMITE_DE_RECURSOS]) + extra},
        link=link,
    )


def main(env: dict[str, str] | None = None) -> int:
    env = dict(os.environ) if env is None else env
    topico = env.get("AVISOS_TOPIC_ARN", "")
    if not topico:
        print("::notice::AVISOS_TOPIC_ARN vazio: nenhum aviso de drift")
        return 0
    codigo = env.get("CODIGO_DO_PLAN", "")
    plano: dict[str, Any] | None = None
    caminho = env.get("PLANO_JSON", "")
    if caminho and Path(caminho).is_file():
        try:
            lido = json.loads(Path(caminho).read_text(encoding="utf-8"))
            plano = lido if isinstance(lido, dict) else None
        except ValueError:
            plano = None
    mensagem = montar_aviso(
        codigo, plano, env.get("URL_DA_EXECUCAO", ""), env.get("APPLY_ESPERANDO", ""), env.get("APPLY_ESPERANDO_DESDE", "")
    )
    if mensagem is None:
        print("sem drift no Terraform de SP: nenhum aviso")
        return 0
    resultado = avisos.publicar(topico, mensagem, env.get("AVISOS_REGIAO", "sa-east-1"))
    if resultado != 0:
        print(f"::warning::aviso de drift não publicado (aws sns publish, código {resultado})")
        return 1
    print(f"aviso de drift publicado: {mensagem['titulo']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
