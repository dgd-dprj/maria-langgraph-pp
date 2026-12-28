"""Interpretação das respostas sim/não digitadas, como em develop (`shared/respostaSimNao.ts`, #234).

Usada pelos nós sim/não dos fluxos e subgrafos e pela confirmação de TTL do
módulo api. O contrato com a Tykhe prevê "true"/"false" crus, mas na prática ela
às vezes repassa o texto que a pessoa digitou ("Sim"/"Não", com acento e
maiúscula variáveis; achado ao vivo em 2026-08-31), e o bridge do WhatsApp
sempre repassa o texto digitado. Antes do #234, a mesma `respostaEhSim` estava
copiada em quatro arquivos de develop, com o texto idêntico.
"""

from __future__ import annotations

import re
import unicodedata

from maria.shared._js import trim_js

_MARCAS_COMBINANTES = re.compile("[̀-ͯ]")

_SIM = frozenset(("true", "sim", "s", "yes"))
_NAO = frozenset(("false", "nao", "n", "no"))


def normalizar_resposta(resposta: str) -> str:
    """`normalize("NFD")`, remoção de U+0300 a U+036F (acentos), `trim()` e `toLowerCase()`."""
    return trim_js(_MARCAS_COMBINANTES.sub("", unicodedata.normalize("NFD", resposta))).lower()


def resposta_eh_sim(resposta: str) -> bool:
    """Verdadeiro só para "true", "sim", "s" e "yes" depois de normalizar, por
    igualdade exata. "sim." e "claro" são falsos, como em develop."""
    return normalizar_resposta(resposta) in _SIM


def resposta_eh_nao(resposta: str) -> bool:
    """Verdadeiro só para "false", "nao", "n" e "no" depois de normalizar."""
    return normalizar_resposta(resposta) in _NAO


def limpar_resposta(resposta: str) -> str:
    """Sem acento, sem pontuação e com um espaço só: "Pode!" e "pode" são a mesma resposta."""
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", normalizar_resposta(resposta)).split())


# "Pode", "blz", "ok": formas de aceitar, além do Sim que resposta_eh_sim já entende.
# Usada pelo orquestrador (aceitou) e pela leitura da pergunta "tem o número do processo?" (#753).
ACEITES = frozenset(
    {
        "pode",
        "pode ser",
        "pode sim",
        "ok",
        "okay",
        "blz",
        "beleza",
        "isso",
        "aham",
        "ss",
        "sim sim",
        "claro",
        "tudo bem",
        "certo",
        "ta bom",
        "ta",
        "bora",
    }
)


def aceitou(resposta: str) -> bool:
    return resposta_eh_sim(resposta) or limpar_resposta(resposta) in ACEITES or resposta_eh_sim(limpar_resposta(resposta))


def recusou(resposta: str) -> bool:
    """ "Não", "não quero", "prefiro não"... "Não sei" não é recusa: segue a ordem proposta."""
    limpa = limpar_resposta(resposta)
    if limpa.startswith("nao sei"):
        return False
    return resposta_eh_nao(resposta) or limpa == "nao" or limpa.startswith("nao ") or limpa.endswith(" nao")


# Formas comuns de dizer que tem o número, além do Sim e dos ACEITES. Leitura por regra, sem IA (#753).
_TEM_PROCESSO_SIM = frozenset(("tenho", "sim tenho", "tenho sim"))


def resposta_afirma_ter_processo(resposta: str) -> bool:
    """Leitura afirmativa da pergunta "tem o número do processo?" (#753).

    Vale só para essa pergunta: aceita as formas comuns de "tenho", os ACEITES e o
    Sim que resposta_eh_sim já entende, sem mudar a resposta_eh_sim geral. A negação
    é conferida antes, para "não tenho" e "ainda não" não virarem sim.
    """
    if recusou(resposta):
        return False
    return aceitou(resposta) or limpar_resposta(resposta) in _TEM_PROCESSO_SIM
