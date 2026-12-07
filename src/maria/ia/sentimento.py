"""Tom e violência da mensagem da pessoa, em segundo plano (issue #649, fase 1).

Três posições (emoção, número do tom e violência), numa chamada só ao Bedrock (sa-east-1, os dados ficam no Brasil):

- **emoção:** normal, triste, ansioso, irritado ou vulnerável (sofrimento intenso, medo, desamparo, risco);
- **tom:** número de 1 (muito negativo) a 5 (muito positivo), 3 neutro (#664);
- **violência:** nenhuma, possível (medo de alguém, controle, indício) ou relata (agressão ou ameaça atual ou recente).

O rótulo **só orienta o atendimento humano e o relatório**. A Maria não muda o que diz por causa dele (isso fica para a fase 2,
depois de medir com conversas reais). Quem chama roda isto depois da resposta, com prazo, e qualquer falha vira `None`.

Privacidade: o texto vai ao modelo só depois de `anonimizar` (e-mail e qualquer sequência de números: CPF, telefone, RG,
processo). **Nomes não são removidos**: não há como fazer isso de forma confiável sem outro modelo. Nada do texto, da resposta do
modelo nem do rótulo de uma conversa entra no log.

Validação (conversas inventadas, não reais): em 100 mensagens, a emoção acertou 95 e a violência explícita 20 de 20, sem perder
caso de violência; com mensagens em contexto o acerto da emoção cai (67% em 64), por isso aqui cada mensagem vai sozinha.
`APP_ENV=test` nunca chama o Bedrock (rótulo de mentira, ou `MOCK_SENTIMENTO=emocao,violencia[,tom]`).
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
from maria.shared.conversa_db import EMOCOES, VIOLENCIAS, Emocao, Rotulo, Violencia
from maria.shared.logger import logger

VERSAO_PROMPT = "v2"
MODELO_PADRAO = "qwen.qwen3-32b-v1:0"
PRAZO_DA_CLASSIFICACAO_S = 20.0

PROMPT = (
    "Você classifica a mensagem de uma pessoa atendida pela Defensoria Pública. Responda três posições, sem espaço, ex.: T20. "
    "1ª = estado emocional agora: N normal/neutro, T triste (luto, desânimo, perda), A ansioso/preocupado, "
    "I irritado (raiva, frustração, ironia), V vulnerável (sofrimento intenso, medo, desamparo, sem apoio, risco). "
    "2ª = tom da mensagem agora, de 1 a 5: 1 muito negativo (desespero, raiva forte), 2 negativo, 3 neutro, 4 positivo, "
    "5 muito positivo (alívio, gratidão). "
    "3ª = violência: 0 nenhuma (inclui fato antigo ou assunto não violento), 1 possível (medo de alguém, controle, indício), "
    "2 relata agressão ou ameaça atual ou recente. "
    "Na dúvida escolha a mais grave. Responda só com as três posições. /no_think"
)

_EMOCAO_POR_LETRA: dict[str, Emocao] = {"N": "normal", "T": "triste", "A": "ansioso", "I": "irritado", "V": "vulneravel"}
_VIOLENCIA_POR_NUMERO: dict[str, Violencia] = {"0": "nenhuma", "1": "possivel", "2": "relata"}
_RESPOSTA = re.compile(r"([NTAIV])\s*([1-5])\s*([012])")
_PENSAMENTO = re.compile(r"<think>.*?</think>", re.DOTALL)

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# CPF, telefone, RG, número de processo e datas: qualquer sequência de 6 ou mais dígitos, com os separadores comuns.
_NUMEROS = re.compile(r"\d[\d .()/-]{4,}\d")


def anonimizar(texto: str) -> str:
    """Tira e-mail e números longos do texto antes de ele ir ao modelo. Nomes ficam (ver o aviso do módulo)."""
    return _NUMEROS.sub("[número]", _EMAIL.sub("[e-mail]", texto))


def interpretar(saida: str) -> tuple[Emocao, int, Violencia] | None:
    """Emoção, tom (1 a 5) e violência da resposta do modelo, ou `None` se vierem fora do formato."""
    achado = _RESPOSTA.findall(_PENSAMENTO.sub("", saida))
    if not achado:
        return None
    letra, tom, numero = achado[-1]
    return _EMOCAO_POR_LETRA[letra], int(tom), _VIOLENCIA_POR_NUMERO[numero]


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
    emocao, _, resto = os.environ.get("MOCK_SENTIMENTO", "normal,nenhuma").partition(",")
    violencia, _, tom = resto.partition(",")
    return Rotulo(
        emocao=emocao if emocao in EMOCOES else "normal",
        violencia=violencia if violencia in VIOLENCIAS else "nenhuma",
        modelo="mock",
        versao_prompt=VERSAO_PROMPT,
        tom=int(tom) if tom.strip() in ("1", "2", "3", "4", "5") else 3,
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
            emocao=lido[0],
            tom=lido[1],
            violencia=lido[2],
            modelo=modelo,
            versao_prompt=VERSAO_PROMPT,
            tokens_entrada=uso.get("inputTokens"),
            tokens_saida=uso.get("outputTokens"),
            latencia_ms=round((time.monotonic() - inicio) * 1000),
        )
    except Exception as erro:
        logger.warn("[sentimento] não classificou", tipoErro=type(erro).__name__, evento="sentimento_nao_classificou")
        return None
