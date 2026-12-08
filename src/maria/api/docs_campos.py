"""O que o /docs mostra além dos schemas de rota: obrigatório, descrição e exemplo (issue #283).

Os schemas de `esquemas.py` também validam o corpo e serializam a resposta, na ordem de develop.
Por isso a documentação entra aqui, por cima de uma cópia: `required` e `anyOf` não passam a
rejeitar nada, e a ordem de serialização não muda.
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from typing import Any

from maria.shared.conversa_db import EMOCOES

Schema = dict[str, Any]

_PARAMETRO_CAMINHO = re.compile(r":(\w+)")

ERRO_401: Schema = {
    "type": "object",
    "properties": {"error": {"type": "string", "description": '"missing authorization header" ou "invalid authorization header"'}},
}

DESCRICAO_CHAT_ID = (
    "Identificador da conversa, atribuído pela Tykhe: o mesmo em todas as rodadas. Até 100 caracteres, "
    "sem `/`, `?`, `#` nem espaço (vai no caminho da consulta e nos `_links`)."
)

# Descrição por nome de campo, aplicada onde o campo existe nas respostas.
DESCRICOES_RESPOSTA: dict[str, Schema] = {
    "tipoCaso": {
        "description": ("Só vem com `status: redirecionado` (caso que a Tykhe atende). `outros` também cobre relato não identificado.")
    },
    "destino": {
        "description": (
            "Só em atendimento encerrado: para onde a pessoa vai. `atendimento_humano` (acompanha `handoff_humano`), "
            "`agendamento` (violência doméstica concluída), "
            "`email_enviado` (plano de saúde concluído, por e-mail ao NUDECON) ou `sessao_expirada`. "
            "Ausente quando o fluxo concluído não tem destino definido."
        )
    },
    "flowId": {
        "description": "Id do fluxo da Maria identificado. Não vem na desambiguação nem no `redirecionado`.",
    },
    "dadosColetados": {
        "type": "object",
        "description": (
            "Dados já coletados pelo fluxo. Hoje `cpf`, quando existe, e, no plano de saúde concluído, `imagens` "
            "(`carteirinhaFrente` e `carteirinhaVerso`: links das imagens, para a Tykhe repassar à função de e-mail; nunca em log). "
            ""
            "No plano de saúde para outra pessoa (#448), também `solicitante` (`nome`, `cpf`: quem está falando) e `outraPessoa` "
            "(`cpf`, `nome`, `dataNascimento`, `endereco`, `telefone`, `whatsapp`, `email`, `estadoCivil`, `profissao`, `rg`, "
            "`parentesco` e `origem`: `verde` ou `informado`); `cpf` continua o de quem fala. Dado pessoal: nunca em log. "
            "Só aparece na resposta do fluxo da Maria identificado; nunca no `redirecionado` nem na desambiguação."
        ),
        "properties": {
            "cpf": {"type": "string"},
            "imagens": {
                "type": "object",
                "properties": {"carteirinhaFrente": {"type": "string"}, "carteirinhaVerso": {"type": "string"}},
            },
        },
    },
}

DESCRICOES_PARAMETROS: dict[str, str] = {"chatId": DESCRICAO_CHAT_ID}

DESCRICOES_ROTA: dict[tuple[str, str], str] = {
    ("POST", "/atendimentos/orquestrador"): (
        "1ª chamada: `{ chatId, mensagem }`. Continuação da desambiguação (resposta sem `flowId` e com "
        "`_links.responder` apontando para esta rota): `{ chatId, resposta }`. Mandar `mensagem` de novo reinicia a "
        "classificação do zero. `resposta` vazia é 400. `status: redirecionado` traz `tipoCaso` e encerra a conversa aqui."
    ),
    ("GET", "/atendimentos/:chatId"): "Só lê o estado; não avança o fluxo. `chatId` com mais de 100 caracteres responde 414.",
    ("GET", "/conversas/:chatId"): (
        "Histórico gravado da conversa (#653), em ordem de `seq`, com o texto decifrado e o tom, a emoção e o risco de cada mensagem. "
        "**Só existe com `LER_HISTORICO=true`**; sem ela a rota responde 404 e não aparece neste documento. Usa a mesma `API_KEY` "
        "(Bearer). O texto é dado sensível: não ligar em produção antes das decisões de LGPD da #649. `texto` vem `null` com "
        "`textoDisponivel: false` quando não há texto (sem chave de cifra na gravação, texto expirado ou chave que não decifra). "
        "`autor` é `assistido`, `maria` ou `humano` (o `humano` ainda não é gravado). `rotulos` só vem preenchido com "
        "`CLASSIFICAR_TOM=true` na gravação, e é uma lista porque a mesma mensagem pode ter um rótulo por versão do prompt. "
        "404 se o chat não tem conversa gravada; 503, sem detalhe, se o banco falhar."
    ),
}

_ERRO_SIMPLES: Schema = {"type": "object", "properties": {"erro": {"type": "string"}}}

_ROTULO_DO_HISTORICO: Schema = {
    "type": "object",
    "properties": {
        "tom": {
            "type": "integer",
            "minimum": 1,
            "maximum": 5,
            "nullable": True,
            "description": (
                "Número do tom do assistido naquela mensagem: 1 muito negativo, 3 neutro, 5 muito positivo. "
                "No prompt `v4` (#691) é o humor, na mesma escala (1 muito mal, 5 muito bem). "
                "`null` quando a mensagem foi classificada sem número (versões antigas do prompt)."
            ),
        },
        "emocao": {
            "type": "string",
            "nullable": True,
            "enum": list(EMOCOES),
            "description": (
                "Emoção principal da mensagem (prompt `v4`, #691): `medo`, `culpa`, `tristeza`, `angustia`, `raiva`, `confusao`, "
                "`neutra`, `alivio` ou `alegria`. Rótulos dos prompts `v1`/`v2` trazem a lista antiga (`normal`, `triste`, "
                "`ansioso`, `irritado`, `vulneravel`); os do `v3`, `null`."
            ),
        },
        "risco": {
            "type": "boolean",
            "nullable": True,
            "description": (
                "Perigo físico agora ou iminente (ameaça ou agressão acontecendo, agressor por perto, perigo de vida), pelo prompt "
                "`v4` (#691). Prisão, medo sem perigo imediato e fatos passados dão `false`. `null` nos prompts que não o classificam."
            ),
        },
    },
}

_MENSAGEM_DO_HISTORICO: Schema = {
    "type": "object",
    "properties": {
        "id": {"type": "integer", "description": "Id próprio da mensagem."},
        "seq": {"type": "integer", "description": "Posição na conversa, a partir de 1, sem repetir."},
        "turno": {
            "type": "integer",
            "description": "Rodada: a fala da pessoa e a resposta da Maria têm o mesmo turno. 0 antes da 1ª fala.",
        },
        "autor": {"type": "string", "enum": ["assistido", "maria", "humano"]},
        "fluxoId": {"type": "string", "nullable": True, "description": "Fluxo ativo na hora; `null` no orquestrador."},
        "criadoEm": {"type": "string", "format": "date-time"},
        "texto": {"type": "string", "nullable": True, "description": "Texto decifrado. Dado sensível: nunca em log."},
        "textoDisponivel": {"type": "boolean"},
        "rotulos": {"type": "array", "items": _ROTULO_DO_HISTORICO},
    },
}

# Respostas que só a documentação mostra. Não entram na serialização: o schema do pipeline trocaria `texto: null` por "".
RESPOSTAS_SO_DOCUMENTACAO: dict[tuple[str, str], dict[int, Schema]] = {
    ("GET", "/conversas/:chatId"): {
        200: {
            "type": "object",
            "properties": {"chatId": {"type": "string"}, "mensagens": {"type": "array", "items": _MENSAGEM_DO_HISTORICO}},
        },
        400: _ERRO_SIMPLES,
        404: _ERRO_SIMPLES,
        503: _ERRO_SIMPLES,
    },
}


@dataclass(frozen=True)
class CamposCorpo:
    obrigatorios: tuple[str, ...] = ()
    # Pelo menos um destes precisa vir (OpenAPI `anyOf` de `required`).
    um_de: tuple[str, ...] = ()
    descricoes: dict[str, str] = field(default_factory=dict)
    exemplo: dict[str, Any] = field(default_factory=dict)


_DADOS_CONHECIDOS = (
    "Opcional. O que a Tykhe já sabe, para a Maria não perguntar de novo. Hoje só `cpf`. "
    "Vale na criação do atendimento; no orquestrador, é repassado ao fluxo identificado. "
    "`cpf` é texto; número inteiro vira texto de 11 dígitos (com zeros à esquerda) e qualquer outro tipo é 400 (#296)."
)

CORPOS: dict[tuple[str, str], CamposCorpo] = {
    ("POST", "/atendimentos/orquestrador"): CamposCorpo(
        obrigatorios=("chatId",),
        um_de=("mensagem", "resposta"),
        descricoes={
            "chatId": f"Obrigatório (só dispensado com `APP_ENV=test`). {DESCRICAO_CHAT_ID}",
            "mensagem": "Relato livre da pessoa. Use na 1ª chamada da conversa.",
            "resposta": ("Resposta à pergunta de desambiguação. Use nas chamadas seguintes, na mesma rota. Não pode ser vazia (400)."),
            "dadosConhecidos": _DADOS_CONHECIDOS,
            "idUsuario": (
                "Opcional, só no ambiente de teste (release). O id da pessoa na Tykhe, na 1ª chamada: a chave dos "
                "assuntos guardados para quando ela voltar. Sem ele, nada fica guardado. Nunca o CPF nem o telefone."
            ),
        },
        exemplo={
            "chatId": "conversa-0001",
            "mensagem": "Preciso de ajuda com uma situação em casa.",
            "dadosConhecidos": {"cpf": "00000000000"},
        },
    ),
    ("POST", "/atendimentos"): CamposCorpo(
        obrigatorios=("flowId",),
        descricoes={
            "chatId": f"Obrigatório (só dispensado com `APP_ENV=test`). {DESCRICAO_CHAT_ID}",
            "flowId": "Obrigatório. Id do fluxo; os ids disponíveis estão em `GET /fluxos`.",
            "dadosConhecidos": _DADOS_CONHECIDOS,
        },
        exemplo={"chatId": "conversa-0001", "flowId": "00000000-0000-4000-8000-000000000000"},
    ),
    ("POST", "/atendimentos/respostas"): CamposCorpo(
        obrigatorios=("chatId", "resposta"),
        descricoes={
            "chatId": f"Obrigatório. {DESCRICAO_CHAT_ID} O servidor resolve o fluxo sozinho a partir dele.",
            "resposta": 'Obrigatória. `"true"`/`"false"` para `sim_nao`; texto livre para as demais.',
        },
        exemplo={"chatId": "conversa-0001", "resposta": "true"},
    ),
    # #450 (decisão da Nicole, 2026-11-13): o assunto pelos mesmos campos de `assuntosEmAberto`, com exemplo de verdade.
    ("POST", "/atendimentos/proximo-assunto"): CamposCorpo(
        obrigatorios=("chatId",),
        descricoes={
            "chatId": "Obrigatório. O `chatId` da conversa (não o do assunto).",
            "flowId": (
                "Opcional. Assunto da Maria a abrir: o `flowId` de um item de `assuntosEmAberto` (os ids estão em "
                "`GET /fluxos`). Sem `flowId`, `tipoCaso` e `resposta`, abre o próximo assunto da conversa, na ordem."
            ),
            "tipoCaso": "Opcional. Assunto da Tykhe a abrir: o `tipoCaso` de um item de `assuntosEmAberto` (por exemplo, `agendamentos`).",
            "resposta": (
                "Opcional. A resposta da pessoa à lista dos assuntos em aberto: o número da opção, o texto do botão ou o nome do assunto."
            ),
            "assunto": "Antigo: o mesmo que `flowId` ou `tipoCaso`. Ainda aceito; prefira os campos acima.",
        },
        exemplo={"chatId": "conversa-0001", "flowId": "3df874f2-675a-4c43-9ec7-480f7c702f50"},
    ),
    ("POST", "/atendimentos/assuntos-em-aberto"): CamposCorpo(
        obrigatorios=("chatId",),
        descricoes={"chatId": "Obrigatório. O `chatId` da conversa."},
        exemplo={"chatId": "conversa-0001"},
    ),
}


def caminho_openapi(caminho: str) -> str:
    """`/atendimentos/:chatId` → `/atendimentos/{chatId}`."""
    return _PARAMETRO_CAMINHO.sub(r"{\1}", caminho)


def parametros_caminho(caminho: str) -> list[Schema]:
    return [
        {
            "name": nome,
            "in": "path",
            "required": True,
            "description": DESCRICOES_PARAMETROS.get(nome, ""),
            "schema": {"type": "string", "maxLength": 100},
        }
        for nome in _PARAMETRO_CAMINHO.findall(caminho)
    ]


def documentar_corpo(metodo: str, caminho: str, schema: Schema) -> Schema:
    campos = CORPOS.get((metodo, caminho))
    documentado = copy.deepcopy(schema)
    if campos is None:
        return documentado
    propriedades = documentado.get("properties", {})
    for nome, descricao in campos.descricoes.items():
        if nome in propriedades:
            propriedades[nome]["description"] = descricao
    if campos.obrigatorios:
        documentado["required"] = list(campos.obrigatorios)
    if campos.um_de:
        documentado["anyOf"] = [{"required": [nome]} for nome in campos.um_de]
    if campos.exemplo:
        documentado["example"] = campos.exemplo
    return documentado


def documentar_resposta(schema: Schema) -> Schema:
    documentado = copy.deepcopy(schema)
    propriedades = documentado.get("properties", {})
    for nome, extra in DESCRICOES_RESPOSTA.items():
        if nome in propriedades:
            # Com `type`, a definição substitui a do schema (é o caso de dadosColetados, que difere entre as rotas).
            propriedades[nome] = copy.deepcopy(extra) if "type" in extra else {**propriedades[nome], **extra}
    return documentado
