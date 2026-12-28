"""Grafo do orquestrador (develop: `orquestrador/graph.ts` @ 1157a6d, issues #28, #32, #34, #43, #47).

Classifica o relato livre entre as opções de `catalogo_para_classificacao` e,
quando sobra mais de uma, pergunta até convergir. O que fazer com o desfecho
(seguir para o fluxo ou devolver à Tykhe) é da rota, no módulo `api`.

Pontos onde a tradução ingênua muda o comportamento (spec 06, seção 3):
- a saída do modelo não é validada (#212): `ids` que não é lista lança
  `TypeError`, como o `ids.map` de develop, em vez de ser iterado; item que
  não é string não acha nada, como o `Map.get` do JS, em vez de lançar;
- `candidatosRestantes` e `resumoRelato` são testados contra `None`, nunca por
  truthiness: `""` é um resumo válido;
- a pergunta tirada do banco devolve só `perguntaAtualTexto`; escrever os
  tokens ali apagaria o que o `classificar` gravou;
- `${...}` de JS é `_js.texto_template`, não `str()`.
"""

from __future__ import annotations

import asyncio
import os
import re
from collections.abc import Hashable, Mapping
from typing import Any, Literal, cast

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from maria.fluxos import (
    ID_PESSOA_PRESA,
    ID_PROBLEMAS_PLANO_SAUDE,
    ID_VIOLENCIA_DOMESTICA,
    catalogo_para_classificacao,
    fluxo_em_teste_liga,
)
from maria.fluxos._fabrica import FabricaGrafo, GrafoCompilado
from maria.ia.classificar_fluxos import classificar_fluxos_plausiveis
from maria.ia.classificar_necessidades import classificar_necessidades
from maria.ia.desambiguar import CandidatoParaDesambiguar, gerar_pergunta_desambiguacao
from maria.ia.sentimento import Leitura, LeituraNaHora, analise_de_sentimento_permitida, ler_na_hora
from maria.ia.sumarizar import sumarizar_relato
from maria.orquestrador import conducao
from maria.orquestrador import fila as _fila
from maria.orquestrador.atalho import atalho_pela_palavra, expressao_normalizada
from maria.orquestrador.relato_vago import (
    SEGUNDA_PERGUNTA,
    destino_da_resposta,
    e_numero_pessoal,
    pergunta_para_relato_vago,
)
from maria.orquestrador.state import CandidatoOrquestrador, OrquestradorState
from maria.shared import _js
from maria.shared.atendimentos_db import obter_atendimentos_store
from maria.shared.embeddings_fluxos import buscar_candidatos
from maria.shared.pendentes_db import obter_pendentes_store
from maria.shared.perguntas_db import OpcaoPergunta, PerguntaArvore, obter_perguntas_store
from maria.shared.tokens_acumulados import TokensGastos

# Quantos candidatos entram no prompt de classificação/retrieval na 1ª rodada.
# Era 10 desde antes da issue #28 (CANDIDATOS_MAXIMOS em rotas/orquestrador.ts).
# #353 (2026-10-27): 15, medido com as 74 categorias ligadas fora do ar. A
# conversa chega ao destino certo em 95% dos relatos, contra 90% com 10, por
# ~900 tokens a mais por chamada e o mesmo tempo. Com até 15 opções no
# catálogo, a busca não corta nada (hoje são 9).
CANDIDATOS_MAXIMOS = 15

# Quantas rodadas de desambiguação no máximo antes de desistir e cair para
# "não identificado". Subido de 3 para 5 (issue #43, 2026-09-14), quando o
# catálogo tinha 76 categorias e relatos ambíguos entre categorias parecidas
# levavam mais idas e vindas para convergir.
LIMITE_RODADAS = 5

# Issue #47: a partir desta rodada (inclusive), a classificação e a
# desambiguação usam resumo + última resposta em vez do histórico bruto.
LIMITE_RODADAS_SUMARIZACAO = 3

TEXTO_PEDIR_DESAMBIGUACAO_PADRAO = "Pra te ajudar melhor, pode contar com mais detalhes o que você precisa?"


def texto_para_classificacao(state: OrquestradorState) -> Any:
    """Enquanto não sumarizou (`resumoRelato` None), o histórico bruto; depois,
    resumo (do que veio ANTES) + última resposta (verbatim)."""
    # `=== undefined`: "" é resumo válido. O `null` do modelo também cai aqui
    # (divergência aceita, spec 06 D-1).
    resumo = state.get("resumoRelato")
    if resumo is None:
        return state.get("mensagem", _js.AUSENTE)
    return f"{_js.texto_template(resumo)}\n{_js.texto_template(_js.coalesce(state.get('ultimaResposta'), ''))}"


def _lista_de_ids(ids: Any) -> list[Any]:
    """O `ids.map` de develop: lança `TypeError` se `ids` não for lista, com a
    mesma mensagem do JS. Sem isso, o Python iteraria os caracteres de uma
    string ou as chaves de um objeto e seguiria."""
    if isinstance(ids, list):
        return ids
    if ids is None or ids is _js.AUSENTE:
        raise TypeError(f"Cannot read properties of {'null' if ids is None else 'undefined'} (reading 'map')")
    raise TypeError("ids.map is not a function")


def _delta_tokens(resultado: Any) -> TokensGastos:
    return {
        "input": _js.coalesce(resultado.get("tokensEntrada"), 0),
        "output": _js.coalesce(resultado.get("tokensSaida"), 0),
        "total": _js.coalesce(resultado.get("tokensTotal"), 0),
    }


def _tokens_da_chamada(resultado: Any) -> TokensGastos | None:
    """Tokens medidos nesta chamada de IA (#34, #340). Sem medição, devolve None (nunca zero)."""
    entrada = resultado.get("tokensEntrada")
    saida = resultado.get("tokensSaida")
    total = resultado.get("tokensTotal")
    if entrada is None and saida is None and total is None:
        return None
    inp = cast(int, _js.coalesce(entrada, 0))
    out = cast(int, _js.coalesce(saida, 0))
    tot = total if isinstance(total, int) else inp + out
    if inp == 0 and out == 0 and tot == 0:
        return None
    return {"input": inp, "output": out, "total": tot}


# Issue #419 (decisão do Ícaro, 2026-11-05): quando os candidatos são só estes dois, o orquestrador não pergunta
# nada e segue direto para o fluxo desenhado com o NUDECON (a cirurgia pelo SUS não tem pergunta própria).
# A chave é o conjunto de ids (a ordem não importa); o valor é o fluxo escolhido.
ESCOLHA_DIRETA: dict[frozenset[str], str] = {frozenset({ID_PROBLEMAS_PLANO_SAUDE, "tykhe:saude"}): ID_PROBLEMAS_PLANO_SAUDE}


def resolver_escolha_direta(candidatos: list[CandidatoOrquestrador]) -> list[CandidatoOrquestrador]:
    escolhido = ESCOLHA_DIRETA.get(frozenset(c["id"] for c in candidatos))
    return [c for c in candidatos if c["id"] == escolhido] if escolhido else candidatos


async def classificar(state: OrquestradorState) -> dict[str, Any]:
    """1ª rodada: retrieval no catálogo completo (issue #8) e classificação.
    Rodadas seguintes: classifica de novo, só DENTRO do que já sobrou."""
    # Lookup contra o catálogo INTEIRO, não só o pool do retrieval: em teste, o
    # mock devolve um id fixo sem olhar o pool (embedding falso, sem significado).
    catalogo_completo = await catalogo_para_classificacao()
    pool: list[CandidatoOrquestrador] | None = state.get("candidatosRestantes")
    if pool is None and (atalho := _pelo_atalho(state, catalogo_completo)) is not None:
        return atalho
    if pool is None and (vago := _pelo_relato_vago(state, catalogo_completo)) is not None:
        return vago
    # #633: a resposta à pergunta pronta, antes da IA. Daqui em diante, a pergunta pronta não vale mais.
    limpar: dict[str, Any] = {}
    if pool is not None and state.get("perguntaPronta"):
        if (resposta := _depois_da_pergunta_pronta(state, catalogo_completo)) is not None:
            return resposta
        limpar = {"perguntaPronta": None}
    primeira = pool is None
    if pool is None:
        # A rota sempre manda `mensagem` no 1º invoke (`body.mensagem ?? ""`).
        pool = await buscar_candidatos(cast(str, state.get("mensagem", _js.AUSENTE)), CANDIDATOS_MAXIMOS, catalogo_completo)
    if fluxo_em_teste_liga():
        resultado_necessidades = {**await _classificar_por_necessidades(state, catalogo_completo, pool), **limpar}
        return await _talvez_conduzir(state, catalogo_completo, resultado_necessidades, primeira)
    resultado = await classificar_fluxos_plausiveis(texto_para_classificacao(state), pool)
    por_id: dict[str, CandidatoOrquestrador] = {c["id"]: c for c in catalogo_completo}
    # `Map.get` com um valor que não é chave devolve undefined; `dict.get` com
    # lista ou objeto lançaria. Item que não é string não acha nada.
    plausiveis = [por_id[i] for i in _lista_de_ids(resultado.get("ids", _js.AUSENTE)) if isinstance(i, str) and i in por_id]
    plausiveis = resolver_escolha_direta(plausiveis)
    # Sempre o 1º nó da rodada: sobrescreve (não soma) de propósito, é o início
    # da contagem desta rodada (issue #34). tokensGastosConversa tem reducer de
    # soma; aqui vai só o DELTA desta chamada.
    classificado = {
        "candidatosRestantes": plausiveis,
        "tokensGastosRodada": _tokens_da_chamada(resultado),
        "tokensGastosConversa": _delta_tokens(resultado),
        **limpar,
    }
    return await _talvez_conduzir(state, catalogo_completo, classificado, primeira)


# ── Condução do relato vago (#299), só com CONDUCAO_RELATO_VAGO=true ───────────
# Quando a IA não acha o assunto, a Maria pergunta com as frases do catálogo (`conducao.py`, revisadas pela equipe de
# acessibilidade), escolhidas pela emoção lida na hora (`ia.sentimento`, prompt v4), em vez de mandar para "outros". Na dúvida
# entre pessoa presa, violência doméstica e plano de saúde, a 2ª pergunta revisada entra no lugar da pergunta gerada pela IA.
# A emoção lida nunca fica no estado nem vai para o log.
MOTIVO_CONDUCAO = "conducao"
MOTIVO_CONDUCAO_MEDO = "conducao_medo"
MOTIVO_CONDUCAO_MENU = "conducao_menu"
_MOTIVOS_DA_CONDUCAO = frozenset({MOTIVO_CONDUCAO, MOTIVO_CONDUCAO_MEDO, MOTIVO_CONDUCAO_MENU})
_ASSUNTO_DO_FLUXO: dict[str, conducao.Assunto] = {
    ID_PESSOA_PRESA: "pessoa_presa",
    ID_VIOLENCIA_DOMESTICA: "violencia_domestica",
    ID_PROBLEMAS_PLANO_SAUDE: "plano_de_saude",
}
_FLUXO_DO_MENU = {"1": ID_PESSOA_PRESA, "2": ID_VIOLENCIA_DOMESTICA, "3": ID_PROBLEMAS_PLANO_SAUDE}
_RESPOSTA_DO_MENU = re.compile(r"(?:opcao |numero )?([1-4])")
_SEM_EMOCAO = Leitura("neutra", 3, False)


def conducao_ligada() -> bool:
    """`CONDUCAO_RELATO_VAGO=true` liga a condução, fora do release e da produção (#699). Ausente: o caminho de antes."""
    return analise_de_sentimento_permitida() and os.environ.get("CONDUCAO_RELATO_VAGO", "").strip().lower() == "true"


def _com_tokens_da_leitura(resultado: dict[str, Any], lido: LeituraNaHora | None) -> dict[str, Any]:
    """Soma os tokens da leitura da emoção aos da rodada e da conversa (#34, #340)."""
    if lido is None or lido.tokens_entrada + lido.tokens_saida == 0:
        return {}
    total = lido.tokens_entrada + lido.tokens_saida
    tokens_leitura: TokensGastos = {"input": lido.tokens_entrada, "output": lido.tokens_saida, "total": total}
    delta = resultado.get("tokensGastosConversa") or {"input": 0, "output": 0, "total": 0}
    return {
        "tokensGastosRodada": somar_tokens_rodada(resultado.get("tokensGastosRodada"), tokens_leitura),
        "tokensGastosConversa": {
            "input": delta["input"] + lido.tokens_entrada,
            "output": delta["output"] + lido.tokens_saida,
            "total": delta["total"] + total,
        },
    }


def _perguntar_na_conducao(catalogo: list[CandidatoOrquestrador], motivo: str, mensagem: conducao.Mensagem) -> dict[str, Any]:
    """A pergunta da condução vira a pergunta pronta da desambiguação, com o catálogo inteiro como candidatos."""
    return {
        "candidatosRestantes": list(catalogo),
        "fila": None,
        "perguntaPronta": motivo,
        "perguntaProntaTexto": mensagem.texto,
        "conducaoOpcoes": list(mensagem.opcoes) or None,
    }


async def _talvez_conduzir(
    state: OrquestradorState, catalogo: list[CandidatoOrquestrador], resultado: dict[str, Any], primeira: bool
) -> dict[str, Any]:
    if not conducao_ligada() or resultado.get("fila") or len(catalogo) < 2:
        return resultado
    candidatos: list[CandidatoOrquestrador] = resultado.get("candidatosRestantes") or []
    tentativa = state.get("conducaoTentativa") or 0
    ultimas = state.get("conducaoUltimas") or {}
    # QA de 09/12: no relato vago, a IA às vezes devolve só "outros" da Tykhe em vez de nada, e a condução era pulada.
    # "Outros" sozinho conta como "não achou o assunto"; depois do menu, segue para "outros", como antes.
    if candidatos and all(c["id"] == _fila.ID_OUTROS for c in candidatos) and not state.get("conducaoMenu"):
        candidatos = []
    if not candidatos:
        if state.get("conducaoMenu"):
            return resultado  # nem o menu resolveu: "outros", como antes
        if tentativa >= 1:
            return {
                **resultado,
                **_perguntar_na_conducao(catalogo, MOTIVO_CONDUCAO_MENU, conducao.menu()),
                "conducaoTentativa": tentativa + 1,
                "conducaoMenu": True,
            }
        lido = await _ler_a_emocao(state)
        leitura = lido.leitura if lido else _SEM_EMOCAO
        mensagem = conducao.abertura(leitura.emocao, leitura.humor, leitura.risco, ultimas)
        return {
            **resultado,
            **_com_tokens_da_leitura(resultado, lido),
            **_perguntar_na_conducao(catalogo, MOTIVO_CONDUCAO_MEDO if mensagem.opcoes else MOTIVO_CONDUCAO, mensagem),
            "conducaoTentativa": 1,
            "conducaoUltimas": conducao.guardar_ultimas(ultimas, mensagem),
            "relatoVago": state.get("relatoVago") or MOTIVO_CONDUCAO,
        }
    assuntos = [_ASSUNTO_DO_FLUXO.get(c["id"]) for c in candidatos]
    if not primeira or tentativa or len(assuntos) not in (2, 3) or None in assuntos:
        return resultado
    lido = await _ler_a_emocao(state)
    leitura = lido.leitura if lido else _SEM_EMOCAO
    pergunta = conducao.segunda_pergunta([a for a in assuntos if a is not None])
    mensagem = (
        conducao.abertura(leitura.emocao, leitura.humor, True)
        if leitura.risco
        else conducao.com_acolhimento(leitura.emocao, leitura.humor, pergunta, ultimas)
    )
    return {
        **resultado,
        **_com_tokens_da_leitura(resultado, lido),
        "perguntaPronta": MOTIVO_CONDUCAO,
        "perguntaProntaTexto": mensagem.texto,
        "conducaoOpcoes": None,
        "conducaoTentativa": 1,
        "conducaoUltimas": conducao.guardar_ultimas(ultimas, mensagem),
        "relatoVago": state.get("relatoVago") or MOTIVO_CONDUCAO,
    }


async def _ler_a_emocao(state: OrquestradorState) -> LeituraNaHora | None:
    texto = texto_para_classificacao(state)
    return await ler_na_hora(texto) if isinstance(texto, str) and texto.strip() else None


def _resposta_da_conducao(
    state: OrquestradorState, motivo: str, resposta: str, por_id: Mapping[str, CandidatoOrquestrador]
) -> dict[str, Any] | None:
    """Os botões do medo e o número do menu, sem IA. Fora disso, None: a IA classifica a resposta."""
    if motivo == MOTIVO_CONDUCAO_MEDO:
        if not (_fila.aceitou(resposta) or _fila.recusou(resposta)):
            return None
        texto = conducao.depois_do_medo(_fila.aceitou(resposta)).texto
        return {"perguntaPronta": MOTIVO_CONDUCAO, "perguntaProntaTexto": texto, "conducaoOpcoes": None, **_SEM_TOKENS}
    if motivo == MOTIVO_CONDUCAO_MENU and (achado := _RESPOSTA_DO_MENU.fullmatch(expressao_normalizada(resposta) or "")):
        escolhido = _FLUXO_DO_MENU.get(achado.group(1))
        if escolhido is None:  # 4. Outro assunto
            return {"candidatosRestantes": [], "perguntaPronta": None, "atalho": "conducao_menu_outro", **_SEM_TOKENS}
        if escolhido in por_id:
            return _direto(por_id[escolhido], "conducao_menu")
    return None


_SEM_TOKENS: dict[str, Any] = {"tokensGastosRodada": None, "tokensGastosConversa": {"input": 0, "output": 0, "total": 0}}


def _direto(candidato: CandidatoOrquestrador, motivo: str) -> dict[str, Any]:
    """Um destino só, sem IA: segue como o atalho (o motivo vai no campo `atalho` do log)."""
    return {"candidatosRestantes": [candidato], "fila": None, "atalho": motivo, "perguntaPronta": None, **_SEM_TOKENS}


def _pelo_relato_vago(state: OrquestradorState, catalogo: list[CandidatoOrquestrador]) -> dict[str, Any] | None:
    """#633: o relato que é só uma expressão vaga da lista (`relato_vago.py`) ganha uma pergunta pronta, sem IA, e os
    candidatos ficam só os que fazem sentido. Com um candidato só no catálogo (o outro desligado, ou a escolha direta
    da #419), segue direto. O número sozinho que identifica a pessoa sai da `mensagem`: nunca vai para a IA."""
    mensagem = state.get("mensagem")
    pergunta = pergunta_para_relato_vago(mensagem)
    if pergunta is None:
        return None
    if pergunta.destinos is None:
        candidatos = list(catalogo)
    else:
        por_id = {c["id"]: c for c in catalogo}
        candidatos = resolver_escolha_direta([por_id[i] for i in pergunta.destinos if i in por_id])
    if not candidatos:
        return None
    if len(candidatos) == 1:
        return {**_direto(candidatos[0], pergunta.motivo), "relatoVago": pergunta.motivo}
    return {
        "candidatosRestantes": candidatos,
        "fila": None,
        "perguntaPronta": pergunta.motivo,
        "perguntaProntaTexto": pergunta.pergunta,
        "relatoVago": pergunta.motivo,
        **({"mensagem": ""} if e_numero_pessoal(mensagem) else {}),
        **_SEM_TOKENS,
    }


def _depois_da_pergunta_pronta(state: OrquestradorState, catalogo: list[CandidatoOrquestrador]) -> dict[str, Any] | None:
    """#633: a resposta à pergunta pronta, sem IA, quando dá: uma expressão do atalho (vale o destino dela, mesmo fora
    dos candidatos: a pessoa disse o que quer), uma resposta curta que a própria pergunta conhece ("caso novo"), ou
    vaga de novo (a 2ª pergunta, com exemplos, uma vez só). Fora disso, None: a IA classifica dentro dos candidatos."""
    resposta = state.get("respostaDaPerguntaPronta")
    if not isinstance(resposta, str):
        return None
    por_id = {c["id"]: c for c in catalogo}
    atalho = atalho_pela_palavra(resposta)
    if atalho is not None and atalho[0] in por_id:
        return _direto(por_id[atalho[0]], atalho[1])
    motivo = state.get("perguntaPronta")
    if motivo in _MOTIVOS_DA_CONDUCAO:
        return _resposta_da_conducao(state, motivo, resposta, por_id)
    destino = destino_da_resposta(motivo, resposta)
    if destino is not None and destino in por_id:
        return _direto(por_id[destino], f"resposta_{motivo}")
    if motivo != SEGUNDA_PERGUNTA.motivo and (pergunta_para_relato_vago(resposta) is not None or e_numero_pessoal(resposta)):
        return {"perguntaPronta": SEGUNDA_PERGUNTA.motivo, "perguntaProntaTexto": SEGUNDA_PERGUNTA.pergunta, **_SEM_TOKENS}
    return None


def _pelo_atalho(state: OrquestradorState, catalogo: list[CandidatoOrquestrador]) -> dict[str, Any] | None:
    """#553: o relato que é só uma expressão curta da lista do atalho (`atalho.py`) vai direto ao destino (fluxo da Maria
    ou tipo da Tykhe), sem busca e sem IA, na produção e no release. Só no relato (1ª classificação ou relato novo); a
    resposta a uma pergunta de esclarecimento segue com a IA.

    `tokensGastosRodada` fica None, como em toda rodada sem chamada de IA (#34); a conversa soma 0."""
    atalho = atalho_pela_palavra(state.get("mensagem"))
    if atalho is None:
        return None
    flow_id, motivo = atalho
    candidato = next((c for c in catalogo if c["id"] == flow_id), None)
    if candidato is None:
        return None  # fluxo fora do catálogo (desligado): a IA decide, como antes
    return {
        "candidatosRestantes": [candidato],
        "fila": None,
        "atalho": motivo,
        "tokensGastosRodada": None,
        "tokensGastosConversa": {"input": 0, "output": 0, "total": 0},
    }


async def _classificar_por_necessidades(
    state: OrquestradorState, catalogo_completo: list[CandidatoOrquestrador], pool: list[CandidatoOrquestrador]
) -> dict[str, Any]:
    """Multi-fluxo, fase 1a (#435), só no release.

    - 2 assuntos ou mais: monta a fila, e a Maria pergunta a ordem.
    - Dúvida entre opções para um mesmo assunto: o caminho de hoje (escolha direta da #419 e desambiguação).
    - 1 assunto: segue direto, como hoje."""
    resultado = await classificar_necessidades(texto_para_classificacao(state), pool)
    por_id: dict[str, CandidatoOrquestrador] = {c["id"]: c for c in catalogo_completo}
    fila = _fila.montar_fila(resultado["necessidades"])
    tokens = {"tokensGastosRodada": _tokens_da_chamada(resultado), "tokensGastosConversa": _delta_tokens(resultado)}
    if len(fila) >= 2:
        return {"fila": fila, **tokens}
    if len(resultado["idsEmAmbiguidade"]) >= 2:
        candidatos = [por_id[i] for i in resultado["idsEmAmbiguidade"] if i in por_id]
    else:
        candidatos = [por_id[i["id"]] for i in fila if i["id"] in por_id]
    return {"candidatosRestantes": resolver_escolha_direta(candidatos), "fila": None, **tokens}


RotaDaClassificacao = Literal["nenhum", "um", "muitos", "fila"]
ROTAS_DA_CLASSIFICACAO: dict[Hashable, str] = {
    "nenhum": "naoIdentificado",
    "um": "identificado",
    "muitos": "prepararPerguntaDesambiguacao",
    "fila": "perguntarOrdem",
}


def depois_de_classificar(state: OrquestradorState) -> Literal[RotaDaClassificacao, "buscarPendentes"]:
    """#450 (só no release): com o `idUsuario` da Tykhe, antes de seguir, os assuntos guardados da pessoa, uma vez
    por conversa."""
    if precisa_buscar_pendentes(state):
        return "buscarPendentes"
    return rota_da_classificacao(state)


def rota_da_classificacao(state: OrquestradorState) -> RotaDaClassificacao:
    """Esgotar o limite de rodadas com mais de 1 candidato vira "nenhum"."""
    if len(state.get("fila") or []) >= 2:
        return "fila"
    n = len(_js.coalesce(state.get("candidatosRestantes"), []))
    if n == 0:
        return "nenhum"
    if n == 1:
        return "um"
    if _js.coalesce(state.get("rodada"), 0) >= LIMITE_RODADAS:
        return "nenhum"
    return "muitos"


async def identificado(state: OrquestradorState) -> dict[str, Any]:
    candidatos = _js.coalesce(state.get("candidatosRestantes"), [])
    return {"statusFinal": "identificado", "flowIdEscolhido": candidatos[0]["id"] if candidatos else None}


async def nao_identificado(state: OrquestradorState) -> dict[str, Any]:
    return {"statusFinal": "nao_identificado"}


def _resposta_normalizada(o: OpcaoPergunta) -> str:
    """`o.resposta.trim().toUpperCase()`, com as exceções do JS quando a resposta
    do banco não é texto (achado na varredura: `resposta` nula dava
    AttributeError no Python e TypeError em develop)."""
    resposta: Any = _js.prop(o, "resposta")
    if resposta is None or resposta is _js.AUSENTE:
        raise TypeError(f"Cannot read properties of {'null' if resposta is None else 'undefined'} (reading 'trim')")
    if not isinstance(resposta, str):
        raise TypeError("o.resposta.trim is not a function")
    return _js.trim_js(resposta).upper()


def mesmo_conjunto_de_opcoes(a: list[OpcaoPergunta], b: list[OpcaoPergunta]) -> bool:
    """Mesmo conjunto de respostas, sem depender de ordem (issue #32).

    A ordenação do JS (code units UTF-16) e a do Python (code points) diferem
    fora do BMP, mas não muda o resultado: com os dois lados ordenados do mesmo
    jeito, comparar posição a posição é comparar multiconjuntos."""
    if len(a) != len(b):
        return False
    textos_a = sorted(_resposta_normalizada(o) for o in a)
    textos_b = sorted(_resposta_normalizada(o) for o in b)
    return textos_a == textos_b


async def buscar_pergunta_real_compartilhada(candidatos: list[CandidatoOrquestrador]) -> str | None:
    """Issue #32: quando TODOS os candidatos restantes têm a mesma pergunta raiz
    do Verde (mesmo texto e mesmas opções), usa o texto real em vez de gerar
    uma pergunta por IA. Só olha `ordem = 0` (raiz)."""
    if len(candidatos) < 2:
        return None
    store = await obter_perguntas_store()
    raizes: list[PerguntaArvore | None] = list(await asyncio.gather(*(store.buscar_pergunta_raiz(c["id"]) for c in candidatos)))
    primeira = raizes[0]
    if primeira is None:
        return None
    todas_iguais = all(
        r is not None and r["textoPergunta"] == primeira["textoPergunta"] and mesmo_conjunto_de_opcoes(r["opcoes"], primeira["opcoes"])
        for r in raizes
    )
    return primeira["textoPergunta"] if todas_iguais else None


def somar_tokens_rodada(a: TokensGastos | None, b: TokensGastos | None) -> TokensGastos | None:
    """None + None = None ("não medido", não "custou 0"); só soma quando
    pelo menos 1 dos 2 lados teve medição (issues #34, #340)."""
    if a is None and b is None:
        return None
    base_a = a or {"input": 0, "output": 0, "total": 0}
    base_b = b or {"input": 0, "output": 0, "total": 0}
    return {
        "input": base_a["input"] + base_b["input"],
        "output": base_a["output"] + base_b["output"],
        "total": base_a["total"] + base_b["total"],
    }


async def preparar_pergunta_desambiguacao(state: OrquestradorState) -> dict[str, Any]:
    # #633: a pergunta pronta do relato vago vale uma vez, sem banco e sem IA.
    pronta = state.get("perguntaProntaTexto")
    if isinstance(pronta, str) and pronta:
        return {"perguntaAtualTexto": pronta, "perguntaProntaTexto": None}
    candidatos = _js.coalesce(state.get("candidatosRestantes"), [])
    pergunta_do_banco = await buscar_pergunta_real_compartilhada(candidatos)
    # Match no banco não chama IA: devolve SÓ a pergunta, e o
    # tokensGastosRodada do `classificar` fica como está.
    if _js.verdadeiro(pergunta_do_banco):
        return {"perguntaAtualTexto": pergunta_do_banco}
    resultado = await gerar_pergunta_desambiguacao(
        texto_para_classificacao(state),
        cast(list[CandidatoParaDesambiguar], candidatos),
        # #414: a abertura que mostra que a pergunta da pessoa foi lida vai só na primeira pergunta.
        primeira_rodada=not _js.coalesce(state.get("rodada"), 0),
    )
    return {
        # Chave ausente no retorno da IA é o undefined de develop: grava None.
        "perguntaAtualTexto": resultado.get("pergunta"),
        "tokensGastosRodada": somar_tokens_rodada(state.get("tokensGastosRodada"), _tokens_da_chamada(resultado)),
        "tokensGastosConversa": _delta_tokens(resultado),
    }


async def pedir_desambiguacao(state: OrquestradorState) -> dict[str, Any]:
    # Tipo "texto" (não "opcoes") de propósito, decisão de 2026-09-11: os nomes
    # internos dos candidatos como menu soavam técnicos. Sem a chave `opcoes`.
    pergunta = _js.coalesce(state.get("perguntaAtualTexto"), TEXTO_PEDIR_DESAMBIGUACAO_PADRAO)
    # #299: a pergunta de segurança do medo é Sim/Não, com os botões que a Tykhe já mostra (como a pergunta da ordem, #435).
    botoes = state.get("conducaoOpcoes")
    if botoes:
        resposta = interrupt({"pergunta": pergunta, "tipo": "sim_nao", "opcoes": list(botoes)})
    else:
        resposta = interrupt({"pergunta": pergunta, "tipo": "texto"})
    nova_rodada = cast(int, _js.coalesce(state.get("rodada"), 0)) + 1
    # O botão escolhido não é relato: não entra na `mensagem` que vai para a classificação.
    if botoes and isinstance(resposta, str) and (_fila.aceitou(resposta) or _fila.recusou(resposta)):
        pronta_botao = {"respostaDaPerguntaPronta": resposta} if state.get("perguntaPronta") else {}
        return {"rodada": nova_rodada, "conducaoOpcoes": None, **pronta_botao}
    # candidatosRestantes NÃO é tocado: a próxima rodada reaproveita o mesmo
    # subconjunto. `mensagem` continua acumulando SEMPRE (issue #47). Este código
    # roda depois do interrupt resolver: só o que vem ANTES dele reexecuta.
    # #633: a resposta que é só um número que identifica a pessoa (CPF, telefone) não entra: nunca vai para a IA.
    # Depois de um relato que era só esse número, a `mensagem` ficou vazia: a resposta entra sem a quebra de linha.
    anterior = state.get("mensagem", _js.AUSENTE)
    if e_numero_pessoal(resposta):
        mensagem = _js.texto_template(anterior)
    elif anterior == "" and state.get("perguntaPronta"):
        mensagem = _js.texto_template(resposta)
    else:
        mensagem = f"{_js.texto_template(anterior)}\n{_js.texto_template(resposta)}"
    # #633: depois da pergunta pronta, a resposta é lida antes da IA (atalho, resposta conhecida, vaga de novo).
    pronta = {"respostaDaPerguntaPronta": resposta} if state.get("perguntaPronta") else {}
    limpar_botoes = {"conducaoOpcoes": None} if botoes else {}
    if nova_rodada < LIMITE_RODADAS_SUMARIZACAO:
        return {"mensagem": mensagem, "rodada": nova_rodada, **pronta, **limpar_botoes}
    # A partir do limite: sumariza o que veio ANTES desta resposta; a resposta
    # atual fica fora do resumo, guardada verbatim em ultimaResposta.
    resultado = await sumarizar_relato(texto_para_classificacao(state))
    return {
        "mensagem": mensagem,
        "resumoRelato": resultado.get("resumo"),
        "ultimaResposta": resposta,
        "rodada": nova_rodada,
        "tokensGastosRodada": somar_tokens_rodada(state.get("tokensGastosRodada"), _tokens_da_chamada(resultado)),
        "tokensGastosConversa": _delta_tokens(resultado),
        **pronta,
        **limpar_botoes,
    }


# ── Multi-fluxo, fase 1a (#435): a ordem dos assuntos ─────────────────────────
async def perguntar_ordem(state: OrquestradorState) -> dict[str, Any]:
    """ "Pode ser assim?" (decisão da Nicole, 06/11).

    Sim: segue a ordem. Não, com 2 assuntos: troca. Não, com 3 ou mais: pergunta qual primeiro.
    O nome de um assunto ("o do meu filho") põe esse assunto na frente. Resposta que a Maria não
    entende segue a ordem proposta, sem perguntar de novo."""
    fila = cast(list[_fila.ItemFila], state.get("fila") or [])
    resposta = cast(str, interrupt({"pergunta": _fila.texto_ordem(fila), "tipo": "sim_nao", "opcoes": ["Sim", "Não"], "etapa": "ordem"}))
    escolher = False
    if _fila.aceitou(resposta):
        pass
    elif _fila.recusou(resposta):
        if len(fila) == 2:
            fila = _fila.para_frente(fila, 1)
        else:
            escolher = True
    else:
        posicao = _fila.assunto_escolhido(resposta, fila)
        if posicao is not None:
            fila = _fila.para_frente(fila, posicao)
    return {"fila": fila, "ordemPerguntada": True, "escolherPrimeiro": escolher}


def depois_da_ordem(state: OrquestradorState) -> Literal["escolher", "comecar"]:
    return "escolher" if state.get("escolherPrimeiro") else "comecar"


async def perguntar_primeiro(state: OrquestradorState) -> dict[str, Any]:
    """ "Qual você quer resolver primeiro?" Sem entender a resposta, segue a ordem proposta."""
    fila = cast(list[_fila.ItemFila], state.get("fila") or [])
    # Decisão da Nicole (2026-11-13): com botões numerados, como a lista dos assuntos em aberto.
    pergunta = {
        "pergunta": _fila.texto_qual_primeiro(fila),
        "tipo": "opcoes",
        "opcoes": _fila.opcoes_qual_primeiro(fila),
        "etapa": "primeiro",
    }
    resposta = cast(str, interrupt(pergunta))
    posicao = _fila.assunto_escolhido(resposta, fila)
    return {"fila": _fila.para_frente(fila, posicao) if posicao is not None else fila, "escolherPrimeiro": False}


async def comecar_fila(state: OrquestradorState) -> dict[str, Any]:
    """O primeiro assunto da fila segue como um relato de um assunto só; os outros ficam pendentes."""
    fila = cast(list[_fila.ItemFila], state.get("fila") or [])
    por_id = {c["id"]: c for c in await catalogo_para_classificacao()}
    primeiro = por_id.get(fila[0]["id"]) if fila else None
    return {
        "candidatosRestantes": [primeiro] if primeiro is not None else [],
        "assuntosPendentes": [_fila.pendente(i) for i in fila[1:]],
    }


def depois_de_comecar(state: OrquestradorState) -> Literal["um", "nenhum"]:
    return "um" if state.get("candidatosRestantes") else "nenhum"


# ── #450 (multi-fluxo, só no release): os assuntos guardados da pessoa ──
# Decisão da Nicole (2026-11-10): a pessoa é identificada pelo `idUsuario` que a Tykhe manda na 1ª chamada, e não
# mais pelo CPF pedido logo depois da 1ª mensagem. Sem `idUsuario`, nada é buscado nem guardado, e a conversa segue
# como antes. O CPF volta a ser pedido pelos fluxos que precisam dele.


def precisa_buscar_pendentes(state: OrquestradorState) -> bool:
    # #299 (futuro): com sinal de risco no relato, o aviso de segurança sai primeiro. A detecção de risco ainda não
    # existe; quando existir, ela entra aqui, antes da pergunta dos guardados.
    if not fluxo_em_teste_liga() or state.get("pendentesBuscados") or not state.get("idUsuario"):
        return False
    # Quem só quer sair da conversa não recebe a pergunta dos guardados.
    so_sair = not state.get("fila") and [c["id"] for c in state.get("candidatosRestantes") or []] == [_fila.ID_SAIR]
    return not so_sair


async def buscar_pendentes(state: OrquestradorState, config: RunnableConfig) -> dict[str, Any]:
    """Os assuntos guardados de OUTRAS conversas desta pessoa (pelo `idUsuario`), os urgentes primeiro. A consulta
    apaga os vencidos (sem contato por 30 dias, ou 60 com a prorrogação)."""
    id_usuario = state.get("idUsuario")
    if not id_usuario:
        return {"pendentesGuardados": None, "pendentesBuscados": True}
    chat_id = str(config.get("configurable", {}).get("thread_id", "")).removeprefix("orquestrador:")
    store = await obter_pendentes_store()
    guardados: list[_fila.AssuntoGuardado] = []
    nomes: set[str] = set()
    for p in await store.listar_ativos(id_usuario):
        if p["chatIdOrigem"] == chat_id or p["nome"] in nomes:
            continue  # o mesmo assunto guardado duas vezes aparece uma vez só (o mais antigo)
        nomes.add(p["nome"])
        guardado: _fila.AssuntoGuardado = {
            "chatIdOrigem": p["chatIdOrigem"],
            "posicao": p["posicao"],
            "nome": p["nome"],
            "urgente": p["urgente"],
            "urgencia": p["urgencia"],
        }
        if "flowId" in p:
            guardado["flowId"] = p["flowId"]
        if "tipoCaso" in p:
            guardado["tipoCaso"] = p["tipoCaso"]
        guardados.append(guardado)
    return {"pendentesGuardados": _fila.em_ordem_de_urgencia(guardados) or None, "pendentesBuscados": True}


def depois_de_buscar_pendentes(state: OrquestradorState) -> Literal[RotaDaClassificacao, "perguntar", "novo"]:
    """#450 (2026-11-11): a conversa não começa com pergunta. Só quando a pessoa pede para ver os assuntos ("quero ver
    meus assuntos"), a Maria mostra a lista; sem assunto em aberto, pede o que ela precisa."""
    if _fila.pediu_para_ver_assuntos(_js.texto_template(state.get("mensagem", ""))):
        return "perguntar" if state.get("pendentesGuardados") else "novo"
    return rota_da_classificacao(state)


RECOMECO: dict[str, Any] = {
    # A conversa recomeça com um relato novo: o que a classificação anterior deixou não vale mais.
    "candidatosRestantes": None,
    "fila": None,
    "rodada": 0,
    "resumoRelato": None,
    "ultimaResposta": None,
    "perguntaAtualTexto": None,
    "assuntosPendentes": None,
    "tokensGastosRodada": None,
    "atalho": None,
    "perguntaPronta": None,
    "perguntaProntaTexto": None,
    "respostaDaPerguntaPronta": None,
    "relatoVago": None,
}


async def perguntar_abertos(state: OrquestradorState) -> dict[str, Any]:
    """ "Qual você quer resolver agora?", com os assuntos guardados e "Nenhum, quero um assunto novo". A escolha abre o
    assunto guardado nesta conversa. Uma resposta que não é escolha vira o relato de um assunto novo."""
    guardados = cast(list[_fila.AssuntoGuardado], state.get("pendentesGuardados") or [])
    resposta = cast(
        str,
        interrupt(
            {
                "pergunta": _fila.texto_abertos(guardados),
                "tipo": "opcoes",
                "opcoes": _fila.opcoes_abertos(guardados),
                "etapa": "pendentes",
            }
        ),
    )
    texto = _js.texto_template(resposta)
    escolha = _fila.escolha_nos_abertos(texto, guardados)
    if escolha == "nenhum":
        return {"querAssuntoNovo": True, "reclassificar": False, "tokensGastosRodada": None}
    # "Encerrar" não está nesta lista: vira o relato novo, e a classificação leva ao "sair" da Tykhe.
    if isinstance(escolha, int):
        return {"pendenteEscolhido": guardados[escolha], "tokensGastosRodada": None}
    return {**RECOMECO, "mensagem": texto, "reclassificar": True}


def depois_dos_abertos(state: OrquestradorState) -> Literal["escolhido", "novo", "reclassificar"]:
    if state.get("pendenteEscolhido"):
        return "escolhido"
    return "reclassificar" if state.get("reclassificar") else "novo"


async def pedir_assunto_novo(state: OrquestradorState) -> dict[str, Any]:
    """ "Pode me contar o que você precisa?" A resposta é o relato novo, e a classificação roda de novo."""
    texto = _fila.TEXTO_ASSUNTO_NOVO if state.get("pendentesGuardados") else _fila.TEXTO_SEM_ABERTOS
    resposta = cast(str, interrupt({"pergunta": texto, "tipo": "texto", "etapa": "assuntoNovo"}))
    return {**RECOMECO, "mensagem": _js.texto_template(resposta), "querAssuntoNovo": False, "reclassificar": True}


_construtor = StateGraph(OrquestradorState)
_construtor.add_node("classificar", classificar)
_construtor.add_node("identificado", identificado)
_construtor.add_node("naoIdentificado", nao_identificado)
_construtor.add_node("prepararPerguntaDesambiguacao", preparar_pergunta_desambiguacao)
_construtor.add_node("pedirDesambiguacao", pedir_desambiguacao)
_construtor.add_node("perguntarOrdem", perguntar_ordem)
_construtor.add_node("perguntarPrimeiro", perguntar_primeiro)
_construtor.add_node("comecarFila", comecar_fila)
_construtor.add_node("buscarPendentes", buscar_pendentes)
_construtor.add_node("perguntarAbertos", perguntar_abertos)
_construtor.add_node("pedirAssuntoNovo", pedir_assunto_novo)

_construtor.add_edge(START, "classificar")
_construtor.add_conditional_edges(
    "classificar",
    depois_de_classificar,
    {**ROTAS_DA_CLASSIFICACAO, "buscarPendentes": "buscarPendentes"},
)
# #450: a pergunta dos assuntos guardados (só alcançada no release, com o idUsuario da Tykhe).
_construtor.add_conditional_edges(
    "buscarPendentes",
    depois_de_buscar_pendentes,
    {**ROTAS_DA_CLASSIFICACAO, "perguntar": "perguntarAbertos", "novo": "pedirAssuntoNovo"},
)
_construtor.add_conditional_edges(
    "perguntarAbertos", depois_dos_abertos, {"escolhido": END, "novo": "pedirAssuntoNovo", "reclassificar": "classificar"}
)
_construtor.add_edge("pedirAssuntoNovo", "classificar")
_construtor.add_edge("prepararPerguntaDesambiguacao", "pedirDesambiguacao")
_construtor.add_edge("pedirDesambiguacao", "classificar")
_construtor.add_conditional_edges("perguntarOrdem", depois_da_ordem, {"escolher": "perguntarPrimeiro", "comecar": "comecarFila"})
_construtor.add_edge("perguntarPrimeiro", "comecarFila")
_construtor.add_conditional_edges("comecarFila", depois_de_comecar, {"um": "identificado", "nenhum": "naoIdentificado"})
_construtor.add_edge("identificado", END)
_construtor.add_edge("naoIdentificado", END)

_fabrica = FabricaGrafo(_construtor)
criar_grafo = _fabrica.criar


def obter_grafo() -> GrafoCompilado:
    return _fabrica.obter()


async def assuntos_pendentes_do_chat(chat_id: str) -> list[_fila.AssuntoPendente] | None:
    """Os outros assuntos que o orquestrador guardou para esta conversa (#435), para a resposta final
    do fluxo. Só no release: na produção, nem lê o checkpoint."""
    if not fluxo_em_teste_liga():
        return None
    # #450: num assunto aberto pela rota do próximo assunto (`<chatId>-assunto-N`), os pendentes são os da
    # conversa de origem que vêm depois dele.
    origem, posicao = _fila.origem_do_chat(chat_id)
    estado = await obter_grafo().aget_state({"configurable": {"thread_id": f"orquestrador:{origem}"}})
    return await pendentes_ainda_nao_abertos(origem, estado.values or {}, posicao) or None


async def pendentes_ainda_nao_abertos(origem: str, valores: Mapping[str, Any], depois_da_posicao: int) -> list[_fila.AssuntoPendente]:
    """#493: os pendentes da conversa depois da posição dada que ainda não foram abertos nem encaminhados, na ordem.

    O mesmo critério de `assuntos_em_aberto`: um assunto da Tykhe já devolvido (`assuntosEncaminhados`) ou um assunto
    com atendimento registrado (aberto pela rota do próximo assunto, inclusive fora da ordem) sai da lista. Sem isso, a
    Tykhe podia oferecer ou abrir de novo um assunto que a pessoa já resolveu."""
    atendimentos = await obter_atendimentos_store()
    encaminhados = set(valores.get("assuntosEncaminhados") or [])
    restantes: list[_fila.AssuntoPendente] = []
    for indice, pendente in enumerate(valores.get("assuntosPendentes") or []):
        posicao = indice + 2
        if posicao <= depois_da_posicao or posicao in encaminhados:
            continue
        if await atendimentos.buscar_atividade(_fila.chat_id_do_assunto(origem, posicao)) is not None:
            continue
        restantes.append(pendente)
    return restantes


async def assunto_guardado_do_chat(chat_id: str) -> str | None:
    """#450: o id (o `chatId` do assunto) da linha de `assuntos_pendentes` que este atendimento atende.

    Um assunto aberto pela rota do próximo assunto (`<chatId>-assunto-N`) é ele mesmo. Um assunto guardado que a
    pessoa escolheu numa conversa nova está no estado do orquestrador dessa conversa. Só no release: na produção,
    nem lê o checkpoint."""
    if not fluxo_em_teste_liga():
        return None
    _, posicao = _fila.origem_do_chat(chat_id)
    if posicao >= 2:
        return chat_id
    estado = await obter_grafo().aget_state({"configurable": {"thread_id": f"orquestrador:{chat_id}"}})
    valores = estado.values or {}
    # O guardado escolhido na lista ou retomado sozinho (o que a pessoa contou era ele).
    for chave in ("pendenteEscolhido", "assuntoResgatado"):
        escolhido = valores.get(chave)
        if isinstance(escolhido, dict) and "flowId" in escolhido:
            return _fila.chat_id_do_assunto(str(escolhido["chatIdOrigem"]), int(escolhido["posicao"]))
    return None


async def usuario_do_chat(chat_id: str) -> str | None:
    """#450: o `idUsuario` que a Tykhe mandou na conversa deste atendimento. Com ele, os pendentes ficam guardados
    e o fim do assunto avisa os 30 dias. Só no release."""
    if not fluxo_em_teste_liga():
        return None
    origem, _ = _fila.origem_do_chat(chat_id)
    estado = await obter_grafo().aget_state({"configurable": {"thread_id": f"orquestrador:{origem}"}})
    id_usuario = (estado.values or {}).get("idUsuario")
    return id_usuario if isinstance(id_usuario, str) and id_usuario else None


async def assuntos_em_aberto(chat_id: str) -> list[_fila.AssuntoAberto]:
    """#450 (2026-11-11): os assuntos em aberto da pessoa, os urgentes primeiro, para a oferta do fim do assunto e a
    lista da rota dos assuntos em aberto.

    - Desta conversa: os pendentes ainda não abertos (sem atendimento com o `chatId` do assunto e, os da Tykhe, ainda
      não devolvidos), menos o assunto do próprio `chat_id`.
    - De outras conversas, com o `idUsuario`: os guardados ainda pendentes.
    O mesmo assunto aparece uma vez só (o primeiro). Só no release."""
    if not fluxo_em_teste_liga():
        return []
    origem, atual = _fila.origem_do_chat(chat_id)
    valores = (await obter_grafo().aget_state({"configurable": {"thread_id": f"orquestrador:{origem}"}})).values or {}
    candidatos: list[_fila.AssuntoAberto] = []

    def incluir(item: Mapping[str, Any], id_assunto: str) -> None:
        aberto: _fila.AssuntoAberto = {
            "nome": str(item["nome"]),
            "urgente": item.get("urgente") is True,
            "urgencia": _fila.urgencia_de(item),
            "chatIdAssunto": id_assunto,
            "codigo": _fila.codigo_do_assunto(id_assunto),
            "fase": "em_andamento" if item.get("situacao") == "em_andamento" else "nao_iniciado",
        }
        vence = item.get("venceEm")
        if vence is not None:
            aberto["venceEm"] = vence.date().isoformat() if hasattr(vence, "date") else str(vence)[:10]
        if isinstance(item.get("flowId"), str):
            aberto["flowId"] = item["flowId"]
        if isinstance(item.get("tipoCaso"), str):
            aberto["tipoCaso"] = item["tipoCaso"]
        candidatos.append(aberto)

    atendimentos = await obter_atendimentos_store()
    encaminhados = set(valores.get("assuntosEncaminhados") or [])
    id_usuario = valores.get("idUsuario")
    pendentes_store = await obter_pendentes_store() if isinstance(id_usuario, str) and id_usuario else None
    for indice, pendente in enumerate(valores.get("assuntosPendentes") or []):
        posicao = indice + 2
        id_assunto = _fila.chat_id_do_assunto(origem, posicao)
        if posicao == atual or posicao in encaminhados or await atendimentos.buscar_atividade(id_assunto) is not None:
            continue
        # Guardado também (com o idUsuario): a data de até quando fica em aberto vem de lá.
        guardado = await pendentes_store.buscar_da_pessoa(str(id_usuario), id_assunto) if pendentes_store is not None else None
        incluir({**pendente, **({"venceEm": guardado["venceEm"]} if guardado else {})}, id_assunto)
    if isinstance(id_usuario, str) and id_usuario:
        for guardado in await (await obter_pendentes_store()).listar_ativos(id_usuario):
            if guardado["chatIdOrigem"] != origem:
                incluir(guardado, guardado["chatIdAssunto"])
    vistos: set[str] = set()
    unicos: list[_fila.AssuntoAberto] = []
    for aberto in candidatos:
        chave = aberto.get("flowId") or f"tykhe:{aberto.get('tipoCaso', 'outros')}"
        if chave not in vistos:
            vistos.add(chave)
            unicos.append(aberto)
    return sorted(unicos, key=lambda a: _fila.URGENCIAS.index(a["urgencia"]))


async def resumo_da_conversa(chat_id: str, status_atual: str) -> list[_fila.ResumoDoAssunto]:
    """#450 (decisão da Nicole, 2026-11-11): o resumo da conversa para o fim, um item por assunto já atendido, com o
    desfecho e o código. Sem nada do relato. `status_atual` é o fim do assunto deste `chat_id`, que pode ainda não
    estar gravado. Só no release."""
    if not fluxo_em_teste_liga():
        return []
    origem, atual = _fila.origem_do_chat(chat_id)
    valores = (await obter_grafo().aget_state({"configurable": {"thread_id": f"orquestrador:{origem}"}})).values or {}
    if not valores:
        return []  # conversa que não passou pelo orquestrador (POST /atendimentos direto): sem resumo
    atendimentos = await obter_atendimentos_store()

    async def status_de(id_assunto: str, posicao: int, tipo_da_tykhe: bool) -> str | None:
        if posicao == atual:
            return status_atual
        atividade = await atendimentos.buscar_atividade(id_assunto)
        if atividade is not None:
            return atividade.get("statusFinal") or None
        return "redirecionado" if tipo_da_tykhe else None

    resumo: list[_fila.ResumoDoAssunto] = []
    escolhido = valores.get("pendenteEscolhido") or valores.get("assuntoResgatado")
    fila = valores.get("fila") or []
    if isinstance(escolhido, dict):
        primeiro_id, primeiro_nome = _fila.id_do_assunto(escolhido), str(escolhido["nome"])
    else:
        primeiro_id = str(valores.get("flowIdEscolhido") or _fila.ID_OUTROS)
        primeiro_nome = fila[0]["nome"] if fila else _fila.NOME_SIMPLES.get(primeiro_id, "o outro assunto")
    status = await status_de(origem, 1, primeiro_id.startswith("tykhe:"))
    resumo.append(
        {"nome": primeiro_nome, "desfecho": _fila.desfecho_do_assunto(primeiro_id, status), "codigo": _fila.codigo_do_assunto(origem)}
    )

    encaminhados = set(valores.get("assuntosEncaminhados") or [])
    for indice, pendente in enumerate(valores.get("assuntosPendentes") or []):
        posicao = indice + 2
        id_assunto = _fila.chat_id_do_assunto(origem, posicao)
        tipo = _fila.id_do_assunto(pendente)
        aberto = posicao != atual and posicao not in encaminhados and await atendimentos.buscar_atividade(id_assunto) is None
        if aberto:
            continue  # ainda não foi atendido: vai para "Ainda em aberto"
        status = "redirecionado" if posicao in encaminhados else await status_de(id_assunto, posicao, tipo.startswith("tykhe:"))
        resumo.append(
            {
                "nome": str(pendente["nome"]),
                "desfecho": _fila.desfecho_do_assunto(tipo, status),
                "codigo": _fila.codigo_do_assunto(id_assunto),
            }
        )
    return resumo
