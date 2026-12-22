"""#750: relatório mensal de onde as pessoas travam, só com contagens (sem o que a pessoa escreveu).

Decisão da Nicole (2026-12-21): a Nicole faz o relatório uma vez por mês e transforma o padrão em frases inventadas no
banco (`tests/frases/`), antes de mudar a regra ou o prompt.

Uso (na pasta maria-langgraph-pp, com credencial da AWS que leia o CloudWatch Logs de São Paulo, só leitura):

    uv run python scripts/avaliacao/relatorio_mensal.py                         # o mês passado, produção
    uv run python scripts/avaliacao/relatorio_mensal.py --inicio 2026-12-19T00:00 --fim 2026-12-21T10:00

Datas no horário de Brasília. Saída em Markdown, para colar na #750 ou no Visor.

LGPD: as consultas só agregam. Nenhuma lê `@message`, e o `chatId` só aparece no meio da conta de "onde param"
(para juntar os eventos de uma conversa), nunca na saída: cada consulta declara as colunas que pode devolver, e uma
coluna fora dessa lista (um `chatId` com outro nome, por exemplo) interrompe o relatório.
"""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import boto3  # type: ignore[import-untyped]  # sem stubs no projeto

BRASILIA = timezone(timedelta(hours=-3))
REGIAO = "sa-east-1"
LOG_GROUPS = {"producao": "/ecs/maria-langgraph-pp-prod-sp/api", "release": "/ecs/maria-langgraph-pp-release-sp/api"}

# Os eventos de recusa e de leitura das respostas, todos sem o texto da pessoa.
EVENTOS_DE_RESPOSTA = (
    "rg_recusado_formato",
    "rg_parece_cpf",
    "rg_desconhecido",
    "processo_recusado_formato",
    "cpf_digito_invalido",
    "parentesco_sem_ia",
    "parentesco_fora_da_lista",
)
_LISTA = ", ".join(f'"{e}"' for e in EVENTOS_DE_RESPOSTA)


@dataclass(frozen=True)
class Consulta:
    titulo: str
    texto: str
    colunas: frozenset[str]  # as únicas colunas que a saída pode ter
    observacao: str = ""


CONSULTAS: dict[str, Consulta] = {
    "desfechos": Consulta(
        "Como os atendimentos terminaram",
        'filter evento = "atendimento_finalizado" '
        "| stats count(*) as atendimentos by fluxoId, statusFinal, motivoHandoff | sort atendimentos desc",
        frozenset({"atendimentos", "fluxoId", "statusFinal", "motivoHandoff"}),
    ),
    "respostas": Consulta(
        "Como a Maria leu as respostas: recusas e leituras sem IA (por tipo, sem o texto)",
        # `cpf_digito_invalido` vem da pessoa presa e do plano de saúde (o fluxoId separa); ele loga `tentativa`, e
        # `parentesco_fora_da_lista` loga `motivo` (fora_da_lista ou tipo_errado), nunca o valor.
        f"filter evento in [{_LISTA}] "
        "| stats count(*) as vezes by evento, fluxoId, tipo, recusa, vez, tentativa, motivo, temLetra, "
        "digitos > 0 as comNumero | sort vezes desc",
        frozenset({"vezes", "evento", "fluxoId", "tipo", "recusa", "vez", "tentativa", "motivo", "temLetra", "comNumero"}),
    ),
    "onde_param": Consulta(
        "Conversas sem desfecho: o último evento antes de a pessoa parar",
        'filter ispresent(chatId) and ispresent(evento) and evento not in ["pergunta_enviada", "resposta_recebida"] '
        '| stats latest(evento) as ultimoEvento, sum(evento = "atendimento_finalizado") as fim, '
        'sum(evento = "atendimento_criado") as criado by chatId '
        "| filter fim = 0 and criado > 0 | stats count(*) as conversas by ultimoEvento | sort conversas desc",
        frozenset({"conversas", "ultimoEvento"}),
        observacao="Conta também as conversas que ainda estavam em andamento no fim do período (as do último dia).",
    ),
}


def periodo_do_mes_passado(agora: datetime) -> tuple[datetime, datetime]:
    """Do dia 1 do mês passado ao dia 1 deste mês, à meia-noite de Brasília."""
    local = agora.astimezone(BRASILIA)
    inicio_deste = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    inicio_passado = (inicio_deste - timedelta(days=1)).replace(day=1)
    return inicio_passado, inicio_deste


def ler_data(texto: str) -> datetime:
    return datetime.fromisoformat(texto).replace(tzinfo=BRASILIA)


Executor = Callable[[str, str, datetime, datetime], list[dict[str, str]]]


def executar_no_cloudwatch(log_group: str, consulta: str, inicio: datetime, fim: datetime, logs: Any = None) -> list[dict[str, str]]:
    logs = logs or boto3.client("logs", region_name=REGIAO)
    consulta_id = logs.start_query(
        logGroupName=log_group, startTime=int(inicio.timestamp()), endTime=int(fim.timestamp()), queryString=consulta
    )["queryId"]
    for _ in range(100):
        resposta: dict[str, Any] = logs.get_query_results(queryId=consulta_id)
        if resposta["status"] in ("Complete", "Failed", "Cancelled", "Timeout"):
            break
        time.sleep(2)
    if resposta["status"] != "Complete":
        raise RuntimeError(f"a consulta terminou com status {resposta['status']}")
    return [{c["field"]: c["value"] for c in linha if c["field"] != "@ptr"} for linha in resposta["results"]]


def tabela(linhas: list[dict[str, str]], permitidas: frozenset[str]) -> str:
    if not linhas:
        return "_nenhum registro no período_"
    colunas = list(dict.fromkeys(campo for linha in linhas for campo in linha))
    fora = [c for c in colunas if c not in permitidas]
    if fora:  # trava: o relatório só leva as colunas declaradas (nunca o chatId, com qualquer nome)
        raise ValueError(f"a consulta devolveu colunas não declaradas ({', '.join(fora)}); o relatório só leva contagens")
    saida = ["| " + " | ".join(colunas) + " |", "|" + "---|" * len(colunas)]
    saida += ["| " + " | ".join(linha.get(c, "") for c in colunas) + " |" for linha in linhas]
    return "\n".join(saida)


def montar_relatorio(ambiente: str, inicio: datetime, fim: datetime, executar: Executor = executar_no_cloudwatch) -> str:
    partes = [
        f"## Relatório mensal das respostas ({ambiente}, #750)",
        "",
        f"De {inicio:%d/%m/%Y %H:%M} a {fim:%d/%m/%Y %H:%M} (Brasília). Só contagens, sem o que a pessoa escreveu.",
    ]
    for consulta in CONSULTAS.values():
        partes += ["", f"### {consulta.titulo}", ""]
        if consulta.observacao:
            partes += [consulta.observacao, ""]
        partes.append(tabela(executar(LOG_GROUPS[ambiente], consulta.texto, inicio, fim), consulta.colunas))
    partes += [
        "",
        "### Próximo passo",
        "",
        "Para cada padrão novo, escrever frases **inventadas** parecidas em `tests/frases/` (revisão da Nicole no PR), "
        "rodar `uv run python -m tests.frases.avaliar` e só então mudar a regra ou o prompt.",
    ]
    return "\n".join(partes)


def main(argv: list[str] | None = None, executar: Executor = executar_no_cloudwatch) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--ambiente", choices=sorted(LOG_GROUPS), default="producao")
    parser.add_argument("--inicio", help="AAAA-MM-DDTHH:MM, horário de Brasília (padrão: dia 1 do mês passado)")
    parser.add_argument("--fim", help="AAAA-MM-DDTHH:MM, horário de Brasília (padrão: dia 1 deste mês)")
    args = parser.parse_args(argv)
    inicio, fim = periodo_do_mes_passado(datetime.now(BRASILIA))
    if args.inicio:
        inicio = ler_data(args.inicio)
    if args.fim:
        fim = ler_data(args.fim)
    sys.stdout.buffer.write((montar_relatorio(args.ambiente, inicio, fim, executar) + "\n").encode("utf-8"))


if __name__ == "__main__":
    main()
