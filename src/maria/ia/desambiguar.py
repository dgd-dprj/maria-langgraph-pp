"""Gera 1 pergunta que ajuda a distinguir entre candidatos ambíguos (issue #28),
traduzido de `src/ia/desambiguar.ts`.

Os candidatos (nome e descrição de cada fluxo) vêm do catálogo, escolhidos pelo
chamador; a IA só escreve o texto da pergunta. Desde 2026-09-11 a pergunta vai à
pessoa como texto, sem menu de opções: o que a IA escreve é o que a pessoa lê,
com uma abertura fixa na frente quando a pessoa perguntou algo (#414). Os limites
desse texto (sem promessa, prazo nem orientação) ficam no prompt e são medidos com
relatos inventados (`scripts/avaliacao/perguntas_com_ia.py`, #760).
"""

from __future__ import annotations

import os
import re
from typing import Any, NotRequired, TypedDict, cast

from maria.ia._estruturado import avisar_saida_invalida, criar_modelo, definir_tokens, erro_para_log, esquema_objeto, invocar_estruturado
from maria.ia.ajuste_qwen import (
    SUFIXO_CLAREZA_DESAMBIGUAR,
    SUFIXO_DESAMBIGUAR,
    SUFIXO_TOM_DESAMBIGUAR,
    com_ajuste_qwen,
    modelo_e_qwen,
)
from maria.ia.tom import ABERTURA_PERGUNTA_LIDA, medir_tom
from maria.shared import _js
from maria.shared._js import AUSENTE
from maria.shared.contexto import contexto_atual
from maria.shared.logger import logger

modelo = criar_modelo()

TEXTO_FALLBACK = "Pra te ajudar melhor, qual dessas opções descreve o que você precisa?"

ESQUEMA_PERGUNTA = esquema_objeto(
    {
        "pergunta": {
            "type": "string",
            "description": (
                "pergunta curta, natural, em português do Brasil, que ajuda a pessoa a escolher entre as opções"
                " — sem citar nomes técnicos/internos"
            ),
        }
    },
    ["pergunta"],
)


class CandidatoParaDesambiguar(TypedDict):
    id: str
    nome: str
    descricao: str


# #508: temas sensíveis, em que a pergunta nunca leva emoji (decisão da Nicole, 2026-11-16). Pelo nome e pela
# descrição da opção no catálogo ("pessoa-presa", "violencia-domestica", "prisão em flagrante"), e não pelo id:
# importar os ids de maria.fluxos aqui traria os grafos dos fluxos para dentro da IA. \b evita "empresa".
TEMA_SENSIVEL = re.compile(r"\b(pessoa[- ]presa|pres[oa]s?|pris[aã]o|viol[eê]ncia[- ]dom[eé]stica)\b", re.IGNORECASE)
# Emoji e o que vem colado nele: os blocos de emoji (1F000-1FAFF, que já incluem o tom de pele 1F3FB-1F3FF), os
# símbolos (2600-27BF e 2B00-2BFF), o seletor de variação (FE0F) e a junção (200D). Escritos por código, sem faixa
# repetida: a faixa do tom de pele, listada à parte, gerava o alerta do CodeQL `py/overly-large-range` (#502).
EMOJI = re.compile("[\U0001f000-\U0001faff☀-➿⬀-⯿️‍]+")


# #414: o relato em que a pessoa perguntou algo, também no jeito do WhatsApp, sem "?" nem acento ("quanto tempo ele
# fica la", "qro saber se ele sai", "tem direito a pensao"). Só o que é pergunta: "queria saber do processo dele" é
# pedido, e "não tenho direito a nada" é afirmação; nenhum dos dois leva a abertura. "Quando" sozinho fica de fora:
# começa muito relato ("quando cheguei, ele me bateu"). Pergunta escrita de outro jeito, sem "?", fica sem abertura.
PERGUNTA_NO_RELATO = re.compile(
    r"\?"
    r"|\b(quero|queria|qro|gostaria de|preciso|pra|para) saber (se|quando|quanto|quantos|quantas|qual|como|onde|o que|por que)\b"
    r"|(?<!n[aã]o )\b(tenho|tem|terei|vou ter) direito\b"
    r"|\b(quanto tempo|ser[aá] que|como fa[cç]o|o que (eu )?(fa[cç]o|devo))\b",
    re.IGNORECASE,
)
JA_ABRE = re.compile(r"(para|pra) te ajudar\b", re.IGNORECASE)
# As palavras com que a IA costuma começar a pergunta, que vão para minúscula depois dos dois-pontos. Outra palavra
# (um nome próprio, "Defensoria") fica como veio: maiúscula depois de dois-pontos lê mal, mas não estraga a palavra.
INICIO_COMUM = re.compile(r"(Você|Vocês|Voce|Vc|É|Quer|Prefere|Precisa|Qual|Sobre|Seria|Isso|Já|O|A|Tem)\b")


def _maiuscula_na_primeira_letra(texto: str) -> str:
    """A primeira letra em maiúscula, mesmo depois de emoji ou aspas ("😊 você…" → "😊 Você…")."""
    return re.sub(r"[^\W\d_]", lambda m: m.group().upper(), texto, count=1)


def com_abertura(relato: str, pergunta: str, *, primeira_rodada: bool = True) -> str:
    """A pergunta da IA com a abertura que mostra que a pergunta da pessoa foi lida (#414), só quando ela perguntou
    algo e só na primeira pergunta da desambiguação: o relato acumula as mensagens, e o "?" da primeira repetiria a
    abertura em toda rodada. Sem resposta, promessa ou prazo: a abertura é fixa, e a IA só pergunta."""
    pergunta = pergunta.strip()
    if not primeira_rodada or not PERGUNTA_NO_RELATO.search(relato) or JA_ABRE.match(pergunta):
        # Avisada de que não abre a frase, a IA começou com minúscula em 9 de 125 ("você quer ajuda…", 2026-12-22).
        return _maiuscula_na_primeira_letra(pergunta)
    if INICIO_COMUM.match(pergunta):
        pergunta = pergunta[0].lower() + pergunta[1:]
    return f"{ABERTURA_PERGUNTA_LIDA} {pergunta}"


def tem_tema_sensivel(candidatos: list[CandidatoParaDesambiguar]) -> bool:
    return any(TEMA_SENSIVEL.search(f"{c['nome']} {c['descricao']}") for c in candidatos)


def sem_emoji(texto: str) -> str:
    """O texto sem emoji, com os espaços que sobram arrumados ("Certo 😊, você…" → "Certo, você…")."""
    limpo = EMOJI.sub("", texto)
    limpo = re.sub(r"\s+([,.!?;:])", r"\1", limpo)
    return re.sub(r"\s{2,}", " ", limpo).strip()


def montar_sistema(candidatos: list[CandidatoParaDesambiguar]) -> str:
    """O prompt de sistema da desambiguação. Com o Qwen, ganha as regras dele: citar as opções em dúvida
    (2026-11-12), o tom acolhedor (#508) e a clareza (#414: não responder, não contradizer o relato, opções que separam
    os assuntos, e o limite de palavras sem a abertura). Com outro modelo, fica idêntico ao de antes."""
    opcoes = "\n".join(f"- {c['nome']}: {c['descricao']}" for c in candidatos)
    sistema = f"""Você ajuda a Defensoria Pública do RJ a esclarecer qual tipo de atendimento uma pessoa precisa, quando o relato dela bate com mais de uma opção.
Opções possíveis:
{opcoes}
Gere 1 pergunta curta, natural, em português, que ajude a pessoa a escolher entre essas opções — foque na diferença prática entre elas, sem citar nomes técnicos/internos."""  # noqa: E501
    return com_ajuste_qwen(sistema, SUFIXO_DESAMBIGUAR + SUFIXO_TOM_DESAMBIGUAR + SUFIXO_CLAREZA_DESAMBIGUAR)


class ResultadoDesambiguacao(TypedDict):
    # Sem validação (#212): pode vir de outro tipo, ou ausente.
    pergunta: NotRequired[Any]
    viaIA: bool
    tokensEntrada: NotRequired[int]
    tokensSaida: NotRequired[int]
    tokensTotal: NotRequired[int]


async def gerar_pergunta_desambiguacao(
    relato: str, candidatos: list[CandidatoParaDesambiguar], *, primeira_rodada: bool = True
) -> ResultadoDesambiguacao:
    # Em develop, este guard fica FORA do try.
    if os.environ.get("APP_ENV") == "test":
        return {"pergunta": TEXTO_FALLBACK, "viaIA": False}
    try:
        # A Converse API exige que a conversa comece com "user" (achado ao
        # vivo em 2026-09-11): o relato vai como mensagem do usuário.
        resultado = await invocar_estruturado(modelo, ESQUEMA_PERGUNTA, montar_sistema(candidatos), relato)
        saida: dict[str, Any] = {}
        pergunta = _js.prop(resultado["parsed"], "pergunta")
        # #212: pergunta que não é texto (ou vazia) não vai para a pessoa; vale o texto genérico das falhas, e os
        # tokens continuam contados, porque a chamada aconteceu.
        if not isinstance(pergunta, str) or not pergunta.strip():
            avisar_saida_invalida("gerar_pergunta_desambiguacao", "chave_ausente" if pergunta is AUSENTE else "tipo_errado")
            pergunta = TEXTO_FALLBACK
        sensivel = tem_tema_sensivel(candidatos)
        # #508: nos temas sensíveis, a pergunta sai sem emoji, mesmo que o modelo ponha um.
        emoji_tirado = False
        if isinstance(pergunta, str) and sensivel:
            limpa = sem_emoji(pergunta)
            emoji_tirado = limpa != pergunta
            pergunta = limpa
        # #414: a abertura só vai na pergunta escrita pela IA, e não no texto pronto das falhas de formato. Só com o
        # Qwen, o único com as regras que a acompanham no prompt (até 18 palavras, sem frase de abertura própria):
        # com outro modelo, a pergunta sai como antes.
        if isinstance(pergunta, str) and pergunta != TEXTO_FALLBACK and modelo_e_qwen():
            pergunta = com_abertura(relato, pergunta, primeira_rodada=primeira_rodada)
        if isinstance(pergunta, str):
            # #508 (2026-11-17): o tom da pergunta que a pessoa recebe, só em números, para o Visor. Sem o texto.
            # Sim e não vão como 1 e 0: o Logs Insights do Visor soma os campos direto (`sum(temAcolhimento)`).
            # Cada campo vai por nome: o contrato do Visor (scripts/extrair_contrato_da_maria.py) lê os nomes daqui.
            tom = {campo: int(valor) for campo, valor in medir_tom(pergunta, sensivel).items()}
            logger.info(
                "[desambiguar] tom da pergunta",
                **contexto_atual(),
                evento="desambiguacao_tom",
                modelo=os.environ.get("BEDROCK_MODEL_ID", ""),
                emojiTirado=int(emoji_tirado),
                palavras=tom["palavras"],
                ateLimiteDePalavras=tom["ateLimiteDePalavras"],
                terminaEmPergunta=tom["terminaEmPergunta"],
                semTermoTecnico=tom["semTermoTecnico"],
                ofereceAlternativas=tom["ofereceAlternativas"],
                temAcolhimento=tom["temAcolhimento"],
                comEmoji=tom["comEmoji"],
                temaSensivel=tom["temaSensivel"],
                semEmojiNoTemaSensivel=tom["semEmojiNoTemaSensivel"],
            )
        _js.definir(saida, "pergunta", pergunta)
        saida["viaIA"] = True
        definir_tokens(saida, resultado["raw"])
        return cast(ResultadoDesambiguacao, saida)
    except Exception as erro:
        logger.error("[desambiguar] falha ao gerar pergunta, usando texto genérico", **contexto_atual(), err=erro_para_log(erro))
        return {"pergunta": TEXTO_FALLBACK, "viaIA": False}
