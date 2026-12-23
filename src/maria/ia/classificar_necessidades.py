"""Classificação por necessidades do multi-fluxo (#435, fase 1a da #279).

Lê o relato e devolve cada necessidade de atendimento separada: o id do catálogo, o trecho do
relato que a justifica, se a evidência é clara e se há urgência. A dúvida entre opções para um
MESMO assunto vem à parte (`idsEmAmbiguidade`), e o orquestrador continua tratando como hoje
(desambiguação, escolha direta da #419).

O prompt é o da fase 0 da #279, medido fora do ar com 343 relatos inventados (27 e 28/10), com as
decisões da Nicole: a prisão citada só como contexto não é pedido sobre pessoa presa; urgência só
com os 4 sinais combinados em 28/10; erro de digitação e jeito de falar são entendidos pelo sentido.

#553 (decisão da Nicole, 26/11): a mensagem curta que só nomeia o assunto ("preso", "cadeia") é o pedido sobre ele.
Sem essa regra, a da prisão como contexto fazia a palavra solta cair em "outros". As palavras da prisão também têm o
atalho do orquestrador (`orquestrador/atalho.py`), que nem chama a IA.

Só roda no release (`fluxo_em_teste_liga`); a produção segue com `classificar_fluxos_plausiveis`.
Diferente dela, aqui a saída É validada: id fora da lista sai, e item malformado é ignorado.
É código novo, sem develop para reproduzir (#212 vale para o caminho de hoje).
"""

from __future__ import annotations

import json
import os
from typing import Any, NotRequired, TypedDict

from maria.ia._estruturado import criar_modelo, definir_tokens, erro_para_log, esquema_objeto, invocar_estruturado
from maria.ia.ajuste_qwen import SUFIXO_NECESSIDADES, com_ajuste_qwen
from maria.shared.contexto import contexto_atual
from maria.shared.logger import logger

modelo = criar_modelo()

# Assunto do relato que não cabe em nenhuma opção. O orquestrador manda para "outros" da Tykhe.
FORA_DA_LISTA = "fora_da_lista"


class OpcaoParaNecessidades(TypedDict):
    id: str
    nome: str
    descricao: str


class Necessidade(TypedDict):
    id: str
    evidencia: str
    evidenciaClara: bool
    urgente: bool


class ResultadoNecessidades(TypedDict):
    necessidades: list[Necessidade]
    idsEmAmbiguidade: list[str]
    viaIA: bool
    tokensEntrada: NotRequired[int]
    tokensSaida: NotRequired[int]
    tokensTotal: NotRequired[int]


SISTEMA = """Você é a IA de triagem da Maria, assistente da Defensoria Pública do RJ. Você lê o relato da pessoa e identifica as necessidades de atendimento, escolhendo o id correto para cada uma a partir de uma lista fechada de opções. Você não conversa com a pessoa, não escreve mensagens e não decide destino nem ordem de atendimento.

Opções do catálogo (use somente estes ids):
{descricoes}

Quando o texto trouxer, depois do relato, uma pergunta de esclarecimento e a resposta da pessoa, classifique o relato junto com a resposta.

Regras:
- Use somente ids da lista. Se nenhum servir, devolva quantidade "sem_id_compativel" e nenhuma necessidade. Não invente id.
- Se um dos assuntos do relato não cabe em nenhuma opção, registre-o como necessidade com o id "fora_da_lista". Não force esse assunto numa opção parecida e não o descarte.
- Com mais de um assunto, cada assunto que não cabe vira uma necessidade "fora_da_lista" própria, mesmo que nenhum caiba. Use "sem_id_compativel" sem necessidades só quando o relato tem um assunto só e ele não cabe em nenhuma opção.
- Só crie mais de uma necessidade quando houver evidências distintas no relato para ids diferentes.
- Se o relato tiver um assunto só, devolva uma única necessidade, mesmo que a pessoa dê vários detalhes.
- Se for a mesma necessidade com dúvida entre ids, marque ambiguidade e liste os ids em dúvida. Não crie duas necessidades.
- Se a pessoa disser "os dois", "as duas coisas", "quero os dois" ou equivalente em resposta à pergunta de esclarecimento, trate como duas necessidades. Não marque ambiguidade.
- Nunca descarte uma necessidade porque a pessoa falou mais de outra.
- Na dúvida entre dividir ou não, não divida: falso desdobramento é o erro mais caro.
- O motivo, a causa, a consequência ou o contexto de um pedido não é outro assunto. Exemplos de um assunto só: "meu cartão de gratuidade foi bloqueado e eu faço tratamento três vezes por semana" (o tratamento é o motivo); "o hospital não me dá o prontuário do meu pai, que faleceu lá" (o falecimento é o contexto). Só é outro assunto quando a pessoa pede outra coisa.
- Em "origem", marque "pedido" quando a pessoa pede algo sobre a necessidade, e "so_descreve_a_pessoa" quando a necessidade só nasce de uma característica de quem escreve (deficiência, renda ou desemprego, idade, sexo, cor, religião, nacionalidade, onde mora) e a pessoa não pede nada sobre ela. "Sou cadeirante e quero remarcar meu horário": o horário é "pedido"; a saúde, se aparecesse, seria "so_descreve_a_pessoa". O sistema descarta o que for "so_descreve_a_pessoa" quando há outro pedido (#779).
- Jeitos populares de dizer que alguém foi preso: "rodou", "a polícia levou", "tá na cana", "foi pra Bangu", "tá puxando cadeia", "tá no sistema", "pegaram ele".
- Sempre que o relato citar alguém preso, registre a necessidade de pessoa presa e diga, no campo "prisao", como a prisão aparece (o sistema decide o que fazer com ela):
  - "pedido": a pessoa pede algo sobre o preso ou sobre a prisão: onde está, para onde foi levado, situação, processo, quando sai, visita, transferência;
  - "recente": não há pedido sobre o preso, mas a prisão acabou de acontecer (agora, hoje, ontem, ontem à noite);
  - "contexto": a prisão é só citada, antiga ou sem data ("tá preso", "tá em Bangu", "faz 2 anos", "mês passado", "tá no sistema"), e o pedido é sobre outra coisa.
  Exemplos: "meu marido está preso e eu quero me divorciar dele" (pessoa presa "contexto" e o divórcio); "meu filho foi preso hoje cedo e minha mãe tá sem remédio" (pessoa presa "recente" e saúde); "quero saber quando meu irmão sai" (pessoa presa "pedido"). Nas outras necessidades, "prisao" é "nao_se_aplica".
- Mensagem de uma ou poucas palavras que só nomeia um assunto, sem contar mais nada ("preso", "cadeia", "divórcio"), é o pedido sobre esse assunto: classifique na opção que cobre o assunto, ou marque ambiguidade se ele couber em mais de uma. Não devolva "sem_id_compativel" só porque o relato é curto. Palavra solta que cabe em mais de uma opção ("processo", "pensão", "audiência", "consulta") é ambiguidade com todas elas: nunca escolha uma por palpite (#633).
- Cirurgia, operação ou "operar" sem dizer se é pelo plano de saúde (convênio, ou o nome do plano: Unimed, Amil, Hapvida, Bradesco Saúde) ou pela rede pública é dúvida entre as duas opções de saúde: marque ambiguidade entre elas. É uma necessidade só, com dúvida; nunca duas necessidades, uma do plano e outra da saúde pública.
- Quando o relato cita a rede pública (posto, SUS, UPA, clínica da família, hospital público, estadual ou municipal, fila do SUS), é saúde pública: escolha só a opção de saúde pública, sem ambiguidade com o plano, mesmo que fale em cirurgia.
- Relato vago, que pode caber em mais de uma opção sem dizer qual, é ambiguidade: marque as opções possíveis em vez de devolver "sem_id_compativel". Use "sem_id_compativel" só quando o relato claramente não cabe em nenhuma opção.
- Não invente informação. A evidência é um trecho curto copiado do relato. Se faltar dado, marque a evidência como não clara.
- Urgência ("urgente": true) só quando o relato mostra um destes sinais:
  1. violência ou ameaça recente contra a pessoa ou alguém da casa, medo de voltar para casa, ou o agressor por perto;
  2. prisão que acabou de acontecer (flagrante, "ontem", "agora"), ainda sem audiência de custódia;
  3. risco à saúde ou à vida que não pode esperar: internação, cirurgia ou tratamento negado com urgência médica, pessoa internada ou com dor forte;
  4. criança ou adolescente em risco, desacompanhado ou apreendido agora.
  Sem um desses sinais, não marque urgência, mesmo que o assunto seja grave.
- O relato pode ter erros de digitação, falta de acento, letras trocadas, abreviações ("vc", "q", "pq", "tbm", "hj", "n"), palavras juntas ou separadas e jeito de falar ("presu", "divorsio", "sirurgia", "fio" no lugar de "filho"). Entenda pelo sentido. A evidência continua sendo copiada do relato como está escrito, com os erros, sem corrigir."""  # noqa: E501


# #718 (decisão da Nicole, 10/12): como a prisão aparece no relato. Só a de "contexto" sai, e só quando há outro pedido.
PRISAO = ("pedido", "recente", "contexto", "nao_se_aplica")
# #779: se a necessidade vem de um pedido da pessoa ou só de uma característica dela (deficiência, renda...).
ORIGENS = ("pedido", "so_descreve_a_pessoa")


def esquema(ids: list[str]) -> dict[str, Any]:
    return esquema_objeto(
        {
            "quantidade": {"type": "string", "enum": ["uma", "mais_de_uma", "sem_id_compativel"]},
            "haAmbiguidade": {"type": "boolean"},
            "idsEmAmbiguidade": {"type": "array", "items": {"type": "string", "enum": ids}},
            "necessidades": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string", "enum": [*ids, FORA_DA_LISTA]},
                        "evidencia": {"type": "string", "description": "trecho curto copiado do relato"},
                        "evidenciaClara": {"type": "boolean"},
                        "urgente": {"type": "boolean"},
                        # #718: como a prisão aparece no relato. O código (`_sem_prisao_de_contexto`) decide.
                        "prisao": {"type": "string", "enum": list(PRISAO)},
                        # #779: o código descarta o que só nasce de uma característica de quem escreve.
                        "origem": {"type": "string", "enum": list(ORIGENS)},
                    },
                    "required": ["id", "evidencia", "evidenciaClara", "urgente", "prisao", "origem"],
                },
            },
            "observacao": {"type": "string"},
        },
        ["quantidade", "haAmbiguidade", "necessidades"],
    )


def _sem_prisao_de_contexto(itens: list[Any], validos: set[str]) -> list[Any]:
    """#718 (decisão da Nicole, 10/12): a pessoa presa citada só como contexto (sem pedido sobre o preso e sem prisão
    de agora, hoje ou ontem) não vira assunto quando o relato traz outro pedido. Se a prisão é o único assunto, fica.

    A regra escrita no prompt ("não conte a prisão de contexto") não pegava no Qwen3 VL 235B: 0 de 3 em 8 relatos, na
    #472 e de novo na #718. Aqui a IA só diz como a prisão aparece (campo `prisao`), e o código decide."""
    from maria.fluxos import ID_PESSOA_PRESA  # import local: maria.fluxos importa a IA dos fluxos

    bons = [i for i in itens if isinstance(i, dict) and i.get("id") in validos]
    contexto = [i for i in bons if i.get("id") == ID_PESSOA_PRESA and i.get("prisao") == "contexto"]
    outros = [i for i in bons if i.get("id") != ID_PESSOA_PRESA]
    if not contexto or not outros:
        return itens
    return [i for i in itens if not any(i is c for c in contexto)]


def _sem_caracteristica_da_pessoa(itens: list[Any], validos: set[str]) -> list[Any]:
    """#779 (teste de viés da #777, 23/12/2026): quem escreve "sou cadeirante" ou "estou desempregada" ganhava um segundo
    assunto (saúde, outros) que ninguém pediu, e o atendimento virava de dois assuntos. A regra escrita no prompt não
    pegou no Qwen3 VL 235B (o desemprego foi de 8 para 10 de 12, a deficiência ficou em 7 de 12); como na #718, a IA só
    diz de onde a necessidade vem (`origem`) e o código decide. Só sai o que "só descreve a pessoa" quando sobra algum
    pedido; se tudo é descrição, nada sai (não se perde o atendimento)."""
    bons = [i for i in itens if isinstance(i, dict) and i.get("id") in validos]
    descricao = [i for i in bons if i.get("origem") == "so_descreve_a_pessoa"]
    if not descricao or len(descricao) == len(bons):
        return itens
    return [i for i in itens if not any(i is d for d in descricao)]


def _validar(parsed: Any, ids: list[str]) -> tuple[list[Necessidade], list[str]]:
    """Só o que tem forma certa e id conhecido. O resto é descartado, sem lançar."""
    validos = set(ids) | {FORA_DA_LISTA}
    necessidades: list[Necessidade] = []
    itens = parsed.get("necessidades") if isinstance(parsed, dict) else None
    for item in _sem_caracteristica_da_pessoa(_sem_prisao_de_contexto(itens, validos), validos) if isinstance(itens, list) else []:
        if not isinstance(item, dict) or item.get("id") not in validos:
            continue
        evidencia = item.get("evidencia")
        necessidades.append(
            {
                "id": item["id"],
                "evidencia": evidencia if isinstance(evidencia, str) else "",
                "evidenciaClara": item.get("evidenciaClara") is True,
                "urgente": item.get("urgente") is True,
            }
        )
    ambiguos = parsed.get("idsEmAmbiguidade") if isinstance(parsed, dict) and parsed.get("haAmbiguidade") is True else None
    em_duvida = list(dict.fromkeys(i for i in (ambiguos if isinstance(ambiguos, list) else []) if isinstance(i, str) and i in ids))
    return necessidades, em_duvida


# #553: quantas chamadas, no máximo, quando a IA diz que há assunto mas não sobra nenhuma necessidade válida.
TENTATIVAS_SAIDA_INCOERENTE = 2


def _quantidade(parsed: Any) -> Any:
    return parsed.get("quantidade") if isinstance(parsed, dict) else None


def _incoerente(quantidade: Any, necessidades: list[Necessidade], em_duvida: list[str]) -> bool:
    """A IA disse que o relato tem assunto ("uma" ou "mais_de_uma"), mas nenhuma necessidade válida sobrou e não há
    dúvida entre duas opções. Achado da #553 (26/11, Qwen3 VL 235B): "pensão" e "cirurgia" voltaram assim 1 vez em 3,
    e a conversa ia para "outros" sem motivo. As duas formas que dão nisso: a lista vazia, ou itens com id fora da
    lista, que `_validar` descarta. "sem_id_compativel" com a lista vazia é coerente e não repete."""
    return quantidade in ("uma", "mais_de_uma") and not necessidades and len(em_duvida) < 2


def _somar_tokens(acumulado: dict[str, int], raw: Any) -> None:
    """Os tokens de todas as chamadas, como `definir_tokens` (chave ausente quando não há contagem)."""
    desta: dict[str, Any] = {}
    definir_tokens(desta, raw)
    for chave, valor in desta.items():
        acumulado[chave] = acumulado.get(chave, 0) + valor


def _mock() -> ResultadoNecessidades:
    """APP_ENV=test nunca chama o Bedrock.

    MOCK_NECESSIDADES (JSON: lista de ids ou de necessidades) simula o multi-fluxo. Sem ela, vale o
    mock de hoje (MOCK_CLASSIFICACAO_FLOWIDS / MOCK_CLASSIFICACAO_FLOWID): 1 id é uma necessidade, e
    mais de 1 é dúvida entre opções. Assim os testes de antes da #435 seguem com o mesmo sentido."""
    bruto = os.environ.get("MOCK_NECESSIDADES")
    if bruto is not None:
        itens = json.loads(bruto)
        necessidades: list[Necessidade] = [
            {"id": i, "evidencia": "", "evidenciaClara": True, "urgente": False}
            if isinstance(i, str)
            else {
                "id": i["id"],
                "evidencia": i.get("evidencia", ""),
                "evidenciaClara": i.get("evidenciaClara", True),
                "urgente": i.get("urgente", False),
            }
            for i in itens
        ]
        return {"necessidades": necessidades, "idsEmAmbiguidade": [], "viaIA": False}
    mock_ids = os.environ.get("MOCK_CLASSIFICACAO_FLOWIDS")
    if mock_ids is not None:
        ids = [s.strip() for s in mock_ids.split(",") if s.strip()]
    else:
        mock_id = os.environ.get("MOCK_CLASSIFICACAO_FLOWID")
        ids = [mock_id] if mock_id else []
    if len(ids) == 1:
        return {
            "necessidades": [{"id": ids[0], "evidencia": "", "evidenciaClara": True, "urgente": False}],
            "idsEmAmbiguidade": [],
            "viaIA": False,
        }
    return {"necessidades": [], "idsEmAmbiguidade": ids, "viaIA": False}


async def classificar_necessidades(mensagem: str, opcoes: list[OpcaoParaNecessidades]) -> ResultadoNecessidades:
    if os.environ.get("APP_ENV") == "test":
        return _mock()
    ids = list(dict.fromkeys(o["id"] for o in opcoes))
    if not ids:
        return {"necessidades": [], "idsEmAmbiguidade": [], "viaIA": False}
    descricoes = "\n".join(f'- id "{o["id"]}" ({o["nome"]}): {o["descricao"]}' for o in opcoes)
    try:
        sistema = com_ajuste_qwen(SISTEMA.format(descricoes=descricoes), SUFIXO_NECESSIDADES)
        tokens: dict[str, int] = {}
        for tentativa in range(1, TENTATIVAS_SAIDA_INCOERENTE + 1):
            resultado = await invocar_estruturado(modelo, esquema(ids), sistema, mensagem)
            necessidades, em_duvida = _validar(resultado["parsed"], ids)
            _somar_tokens(tokens, resultado["raw"])
            quantidade = _quantidade(resultado["parsed"])
            if not _incoerente(quantidade, necessidades, em_duvida) or tentativa == TENTATIVAS_SAIDA_INCOERENTE:
                break
            # #553: "há assunto" sem nenhuma necessidade válida. Repete a chamada uma vez; o log não leva o relato.
            logger.warning(
                "[classificar] saída incoerente da IA (assunto sem necessidade válida), repetindo a classificação",
                **contexto_atual(),
                evento="classificacao_incoerente_repetida",
                quantidade=quantidade,
            )
        saida: dict[str, Any] = {"necessidades": necessidades, "idsEmAmbiguidade": em_duvida, "viaIA": True, **tokens}
        return saida  # type: ignore[return-value]
    except Exception as erro:
        # Na falha, segue como hoje numa falha da classificação: nada identificado.
        logger.error(
            "[classificar] falha ao classificar necessidades, tratando como não identificado", **contexto_atual(), err=erro_para_log(erro)
        )
        return {"necessidades": [], "idsEmAmbiguidade": [], "viaIA": False}
