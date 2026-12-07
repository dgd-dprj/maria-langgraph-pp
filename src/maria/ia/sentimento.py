"""Número do tom da mensagem da pessoa, em segundo plano (issues #649 e #667).

Uma chamada só ao Bedrock (sa-east-1, os dados ficam no Brasil) devolve **um número de 1 (muito negativo) a 5 (muito positivo)**,
3 neutro. A emoção e a violência deixaram de ser classificadas no prompt `v3` (decisão do Icaro, 2026-12-07; as linhas antigas
ficam como estão).

O rótulo **só orienta o atendimento humano e o relatório**. A Maria não muda o que diz por causa dele (isso fica para a fase 2,
depois de medir com conversas reais). Quem chama roda isto depois da resposta, com prazo, e qualquer falha vira `None`.

Privacidade: o texto vai ao modelo só depois de `anonimizar` (e-mail e qualquer sequência de números: CPF, telefone, RG,
processo). **Nomes não são removidos**: não há como fazer isso de forma confiável sem outro modelo. Nada do texto, da resposta do
modelo nem do rótulo de uma conversa entra no log.

Validação: o número do tom ainda não foi medido com conversas reais (o acerto antigo de emoção e violência era de mensagens inventadas).
`APP_ENV=test` nunca chama o Bedrock (rótulo de mentira, ou `MOCK_SENTIMENTO=tom`).
"""

from __future__ import annotations

import asyncio
import os
import re
import threading
import time
from typing import Any

from langchain_aws.utils import create_aws_client

from maria.shared.bedrock import CONFIG_BOTOCORE
from maria.shared.conversa_db import Rotulo
from maria.shared.logger import logger

VERSAO_PROMPT = "v3"
MODELO_PADRAO = "qwen.qwen3-32b-v1:0"
PRAZO_DA_CLASSIFICACAO_S = 20.0

PROMPT = (
    "Você avalia o tom da mensagem de uma pessoa atendida pela Defensoria Pública. Responda só um número de 1 a 5: "
    "1 muito negativo (desespero, raiva forte, medo intenso), 2 negativo, 3 neutro, 4 positivo, "
    "5 muito positivo (alívio, gratidão). Na dúvida escolha o mais negativo. Responda só com o número. /no_think"
)

_RESPOSTA = re.compile(r"\b([1-5])\b")
_PENSAMENTO = re.compile(r"<think>.*?</think>", re.DOTALL)

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# CPF, telefone, RG, número de processo e datas: qualquer sequência de 6 ou mais dígitos, com os separadores comuns.
_NUMEROS = re.compile(r"\d[\d .()/-]{4,}\d")


def anonimizar(texto: str) -> str:
    """Tira e-mail e números longos do texto antes de ele ir ao modelo. Nomes ficam (ver o aviso do módulo)."""
    return _NUMEROS.sub("[número]", _EMAIL.sub("[e-mail]", texto))


def interpretar(saida: str) -> int | None:
    """O tom (1 a 5) da resposta do modelo, ou `None` se vier fora do formato."""
    achado = _RESPOSTA.findall(_PENSAMENTO.sub("", saida))
    if not achado:
        return None
    return int(achado[-1])


def classificacao_ligada() -> bool:
    """`CLASSIFICAR_TOM=true` liga a classificação em segundo plano. Ausente ou outro valor: desligada."""
    return os.environ.get("CLASSIFICAR_TOM", "").strip().lower() == "true"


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


def _chamar(texto: str, modelo: str) -> dict[str, Any]:
    resposta: dict[str, Any] = _obter_cliente().converse(
        modelId=modelo,
        system=[{"text": PROMPT}],
        messages=[{"role": "user", "content": [{"text": texto}]}],
        inferenceConfig={"maxTokens": 300, "temperature": 0},
    )
    return resposta


def _rotulo_de_mentira() -> Rotulo:
    tom = os.environ.get("MOCK_SENTIMENTO", "3").strip()
    return Rotulo(
        emocao=None,
        violencia=None,
        modelo="mock",
        versao_prompt=VERSAO_PROMPT,
        tom=int(tom) if tom in ("1", "2", "3", "4", "5") else 3,
    )


async def classificar_mensagem(texto: str) -> Rotulo | None:
    """O rótulo de tom e violência da mensagem, ou `None` (falha, prazo ou saída fora do formato). Nunca levanta."""
    if os.environ.get("APP_ENV") == "test":
        return _rotulo_de_mentira()
    modelo = os.environ.get("TOM_MODEL_ID", MODELO_PADRAO)
    inicio = time.monotonic()
    try:
        resposta = await asyncio.wait_for(asyncio.to_thread(_chamar, anonimizar(texto), modelo), PRAZO_DA_CLASSIFICACAO_S)
        saida = "".join(bloco.get("text", "") for bloco in resposta["output"]["message"]["content"])
        lido = interpretar(saida)
        if lido is None:
            logger.warn("[sentimento] saída fora do formato, descartada", evento="sentimento_saida_invalida")
            return None
        uso = resposta.get("usage", {})
        return Rotulo(
            emocao=None,
            tom=lido,
            violencia=None,
            modelo=modelo,
            versao_prompt=VERSAO_PROMPT,
            tokens_entrada=uso.get("inputTokens"),
            tokens_saida=uso.get("outputTokens"),
            latencia_ms=round((time.monotonic() - inicio) * 1000),
        )
    except Exception as erro:
        logger.warn("[sentimento] não classificou", tipoErro=type(erro).__name__, evento="sentimento_nao_classificou")
        return None
