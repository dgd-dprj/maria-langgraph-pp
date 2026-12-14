"""Emoção, humor e risco da mensagem da pessoa, em segundo plano (issues #649, #667 e #691).

Uma chamada só ao Bedrock (sa-east-1, os dados ficam no Brasil) devolve três itens (prompt `v4`, #691):

- **a emoção principal**, uma de nove: medo, culpa, tristeza, angustia, raiva, confusao, neutra, alivio, alegria
  (o desenho da condução do relato vago, #299);
- **o humor de 1 (muito mal) a 5 (muito bem)**, 3 neutro, gravado no `tom`: a mesma escala do número do `v3`;
- **o risco agora**: ameaça ou agressão acontecendo, ou prisão nas últimas horas. É a definição que o Icaro calibrou na
  #299 (PR #632, `tests/integracao/ia/test_leitura_de_risco.py`: de 6 para 0 alarmes falsos em 15 relatos aflitos, com os
  10 perigos marcados), com as mesmas exclusões. Estreita de propósito: uma definição larga marca risco em quem só está aflita.

Os prompts `v1`/`v2` classificavam outra lista de emoções e a violência; o `v3` (decisão do Icaro, 2026-12-07) só o número. As
linhas antigas ficam como estão.

O rótulo **só orienta o atendimento humano e o relatório**. A Maria não muda o que diz por causa dele (isso é a #299, depois de a
equipe aprovar as frases). Quem chama roda isto depois da resposta, com prazo, e qualquer falha vira `None`.

Privacidade: o texto vai ao modelo só depois de `anonimizar` (e-mail e qualquer sequência de números: CPF, telefone, RG,
processo). **Nomes não são removidos**: não há como fazer isso de forma confiável sem outro modelo. Nada do texto, da resposta do
modelo nem do rótulo de uma conversa entra no log. A chamada vai pelo projeto do Bedrock com retenção zero (#712): o
Bedrock não guarda a entrada nem a saída.

O `v5` (#694) é o `v4` com três exemplos de "sem risco" (prisão sem dizer quando, pedido desesperado): o `v4` marcava risco
em "meu irmão foi preso e estou com medo", o mesmo caminho da calibração do Icaro.

Validação: o `v4` e o `v5` só foram medidos com relatos inventados (#691, #694), nunca com conversas reais.
`APP_ENV=test` nunca chama o Bedrock (rótulo de mentira, ou `MOCK_SENTIMENTO`, ex.: `medo 2 0` ou só o número).
"""

from __future__ import annotations

import asyncio
import os
import re
import threading
import time
import unicodedata
from typing import Any, NamedTuple, cast

from langchain_aws.utils import create_aws_client

from maria.shared.bedrock import CONFIG_BOTOCORE
from maria.shared.conversa_db import EMOCOES_V4, Emocao, Rotulo
from maria.shared.logger import logger

VERSAO_PROMPT = "v5"
MODELO_PADRAO = "qwen.qwen3-32b-v1:0"
PRAZO_DA_CLASSIFICACAO_S = 20.0

# Igual ao do Visor (visor-maria, `src/painel/dados/classificador.py`): mudou aqui, muda lá e sobe a versão nos dois.
PROMPT = (
    "Você lê a mensagem de uma pessoa atendida pela Defensoria Pública. Responda três itens separados por espaço, ex.: angustia 1 0. "
    "1º a emoção principal, uma destas: medo (teme alguém ou algo, pede sigilo), culpa (se culpa pelo que houve), "
    "tristeza (perda, luto, desânimo), angustia (aflição, desespero, não sabe o que fazer), "
    "raiva (frustração, revolta, reclamação), confusao (não entendeu, está em dúvida), "
    "neutra (pedido ou informação sem emoção clara, inclusive só pedir ajuda), alivio (algo se resolveu), "
    "alegria (contente, agradecida). "
    "2º o humor de 1 a 5: 1 muito mal, 2 mal, 3 neutro, 4 bem, 5 muito bem. "
    "3º o risco: 1 SOMENTE com perigo imediato que exige polícia ou emergência agora: ameaça ou agressão física "
    "acontecendo neste momento (agressor no local, invadindo, batendo, com arma ou vindo pegar a pessoa agora), "
    "ou prisão explícita nas últimas horas (acabou de ser preso, preso hoje ou de madrugada, em flagrante). "
    "0 quando há só desespero, choro, pânico ou pedido de ajuda sem ameaça ou agressão agora; quando alguém está preso "
    "sem dizer que foi nas últimas horas; e em urgências sem violência nem prisão recente "
    "(despejo, luz cortada, pensão, dívida, remédio). "
    'Exemplos sem risco: "meu irmão foi preso e estou com muito medo" -> medo 2 0; "meu filho tá preso" -> angustia 2 0; '
    '"socorro pelo amor de Deus não sei o que fazer" -> angustia 1 0. '
    'Exemplo com risco: "levaram meu marido preso hoje de manhã" -> angustia 1 1. '
    "Responda só os três itens. /no_think"
)

# Palavras que o modelo às vezes usa no lugar das nove (medição de 08/12: "preocupação 2 0" para a falta de remédio). Cada
# uma vira a emoção mais próxima do desenho; palavra fora daqui e das nove continua fora do formato.
SINONIMOS: dict[str, Emocao] = {
    "preocupacao": "angustia",
    "preocupada": "angustia",
    "preocupado": "angustia",
    "ansiedade": "angustia",
    "desespero": "angustia",
    "aflicao": "angustia",
    "nervosismo": "angustia",
    "panico": "angustia",
    "frustracao": "raiva",
    "revolta": "raiva",
    "irritacao": "raiva",
    "indignacao": "raiva",
    "duvida": "confusao",
    "luto": "tristeza",
    "desanimo": "tristeza",
    "gratidao": "alegria",
    "felicidade": "alegria",
    "tranquilidade": "alivio",
    "neutro": "neutra",
}
_RESPOSTA = re.compile(r"\b(" + "|".join((*EMOCOES_V4, *SINONIMOS)) + r")\b\W{0,3}([1-5])\W{0,3}([01])\b")
_PENSAMENTO = re.compile(r"<think>.*?</think>", re.DOTALL)

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# CPF, telefone, RG, número de processo e datas: qualquer sequência de 6 ou mais dígitos, com os separadores comuns.
_NUMEROS = re.compile(r"\d[\d .()/-]{4,}\d")


class Leitura(NamedTuple):
    """O que o modelo disse de uma mensagem."""

    emocao: Emocao
    humor: int
    risco: bool


def anonimizar(texto: str) -> str:
    """Tira e-mail e números longos do texto antes de ele ir ao modelo. Nomes ficam (ver o aviso do módulo)."""
    return _NUMEROS.sub("[número]", _EMAIL.sub("[e-mail]", texto))


def _sem_acento(texto: str) -> str:
    decomposto = unicodedata.normalize("NFKD", texto.lower())
    return "".join(c for c in decomposto if not unicodedata.combining(c))


def interpretar(saida: str) -> Leitura | None:
    """Emoção, humor (1 a 5) e risco da resposta do modelo, ou `None` se vier fora do formato.

    Aceita a emoção com acento ("angústia") e separadores curtos ("medo, 2, 0"); vale o último trio da saída."""
    achado = _RESPOSTA.findall(_sem_acento(_PENSAMENTO.sub("", saida)))
    if not achado:
        return None
    emocao, humor, risco = achado[-1]
    return Leitura(SINONIMOS.get(emocao, cast(Emocao, emocao)), int(humor), risco == "1")


# #699 (decisão da Nicole, 09/12): a análise de sentimento (este classificador e a condução do relato vago, #299) fica só
# na develop por enquanto. Nos ambientes publicados, as chaves são ignoradas mesmo ligadas na task; para voltar a valer
# no release, tire "release" daqui num PR.
AMBIENTES_SEM_ANALISE_DE_SENTIMENTO = frozenset({"release", "producao"})


def analise_de_sentimento_permitida() -> bool:
    """Falso no release e na produção (`MARIA_AMBIENTE`); verdadeiro na develop e nos testes locais."""
    return os.environ.get("MARIA_AMBIENTE", "").strip().lower() not in AMBIENTES_SEM_ANALISE_DE_SENTIMENTO


def classificacao_ligada() -> bool:
    """`CLASSIFICAR_TOM=true` liga a classificação em segundo plano, fora do release e da produção (#699)."""
    return analise_de_sentimento_permitida() and os.environ.get("CLASSIFICAR_TOM", "").strip().lower() == "true"


_cliente: Any = None
_trava_do_cliente = threading.Lock()


def _obter_cliente() -> Any:
    global _cliente
    with _trava_do_cliente:
        if _cliente is None:
            _cliente = create_aws_client(
                service_name="bedrock-runtime", region_name=os.environ.get("AWS_REGION", "sa-east-1"), config=CONFIG_BOTOCORE
            )
        return _cliente


# #712: projeto do Bedrock com retenção zero (`none`), só para este classificador. A conta e o projeto `default` ficam em
# `inherit`, em que o Bedrock pode guardar entradas e saídas até 30 dias para detectar abuso. O Qwen3-32B aceita `none`
# (chamada de teste, 2026-12-10). `SENTIMENTO_PROJETO_BEDROCK` troca o projeto; vazia, a chamada vai pelo `default`.
PROJETO_COM_RETENCAO_ZERO = "proj_g4uengtpffhdsmnqhqh6"


def projeto_do_bedrock() -> str:
    return os.environ.get("SENTIMENTO_PROJETO_BEDROCK", PROJETO_COM_RETENCAO_ZERO).strip()


def _chamar(texto: str, modelo: str) -> dict[str, Any]:
    projeto = projeto_do_bedrock()
    resposta: dict[str, Any] = _obter_cliente().converse(
        modelId=modelo,
        system=[{"text": PROMPT}],
        messages=[{"role": "user", "content": [{"text": texto}]}],
        inferenceConfig={"maxTokens": 300, "temperature": 0},
        **({"projectIdentifier": projeto} if projeto else {}),
    )
    return resposta


def _rotulo_de_mentira() -> Rotulo:
    """`MOCK_SENTIMENTO` no formato do `v4` (`medo 2 0`) ou só o número do humor (como no `v3`); sem ele, `neutra 3 0`."""
    bruto = os.environ.get("MOCK_SENTIMENTO", "").strip()
    lido = interpretar(bruto) if bruto else None
    if lido is None:
        humor = int(bruto) if bruto in ("1", "2", "3", "4", "5") else 3
        lido = Leitura("neutra", humor, False)
    return Rotulo(
        emocao=lido.emocao,
        violencia=None,
        modelo="mock",
        versao_prompt=VERSAO_PROMPT,
        tom=lido.humor,
        risco=lido.risco,
    )


async def classificar_mensagem(texto: str) -> Rotulo | None:
    """O rótulo de emoção, humor e risco da mensagem, ou `None` (falha, prazo ou saída fora do formato). Nunca levanta."""
    if os.environ.get("APP_ENV") == "test":
        return _rotulo_de_mentira()
    modelo = os.environ.get("TOM_MODEL_ID", MODELO_PADRAO)
    inicio = time.monotonic()
    lido = await _ler(texto, modelo, PRAZO_DA_CLASSIFICACAO_S)
    if lido is None:
        return None
    leitura, uso = lido
    return Rotulo(
        emocao=leitura.emocao,
        tom=leitura.humor,
        risco=leitura.risco,
        violencia=None,
        modelo=modelo,
        versao_prompt=VERSAO_PROMPT,
        tokens_entrada=uso.get("inputTokens"),
        tokens_saida=uso.get("outputTokens"),
        latencia_ms=round((time.monotonic() - inicio) * 1000),
    )


async def _ler(texto: str, modelo: str, prazo_s: float) -> tuple[Leitura, dict[str, Any]] | None:
    """A leitura e o uso de tokens, ou `None` (falha, prazo ou saída fora do formato). Nunca levanta; o log leva só o tipo."""
    try:
        resposta = await asyncio.wait_for(asyncio.to_thread(_chamar, anonimizar(texto), modelo), prazo_s)
        saida = "".join(bloco.get("text", "") for bloco in resposta["output"]["message"]["content"])
        lido = interpretar(saida)
        if lido is None:
            logger.warn("[sentimento] saída fora do formato, descartada", evento="sentimento_saida_invalida")
            return None
        return lido, resposta.get("usage", {})
    except Exception as erro:
        logger.warn("[sentimento] não classificou", tipoErro=type(erro).__name__, evento="sentimento_nao_classificou")
        return None


# A leitura antes da resposta (condução do relato vago, #299): o prazo é curto porque a pessoa está esperando, e a classificação
# do assunto já gastou parte dos 30 s do CloudFront. Medido em 08/12: cerca de 1,2 s.
PRAZO_DA_LEITURA_NA_HORA_S = 6.0


class LeituraNaHora(NamedTuple):
    leitura: Leitura
    tokens_entrada: int
    tokens_saida: int


async def ler_na_hora(texto: str) -> LeituraNaHora | None:
    """Emoção, humor e risco da mensagem antes da resposta (#299). `None` em falha ou prazo: quem chama segue sem acolhimento.
    Em `APP_ENV=test`, a leitura de `MOCK_SENTIMENTO`, sem chamar o Bedrock."""
    if os.environ.get("APP_ENV") == "test":
        rotulo = _rotulo_de_mentira()
        return LeituraNaHora(Leitura(cast(Emocao, rotulo.emocao), rotulo.tom or 3, bool(rotulo.risco)), 0, 0)
    lido = await _ler(texto, os.environ.get("TOM_MODEL_ID", MODELO_PADRAO), PRAZO_DA_LEITURA_NA_HORA_S)
    if lido is None:
        return None
    leitura, uso = lido
    return LeituraNaHora(leitura, int(uso.get("inputTokens") or 0), int(uso.get("outputTokens") or 0))
