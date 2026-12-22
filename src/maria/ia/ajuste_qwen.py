"""Regras acrescentadas aos prompts da IA só quando o modelo é um Qwen (#458, homolog em São Paulo).

O prompt foi afinado no Haiku. Medido com os 66 casos de `tests/integracao/ia`, 3 passadas, no Bedrock de
`sa-east-1`: o Qwen3 VL 235B passou de 58,0 para 61,7 acertos com estas regras (Haiku 4.5 `us.`: 61,3 sem elas).
Para qualquer outro modelo o prompt fica idêntico ao de antes.

#472 (2026-11-12): três outras versões das regras da triagem foram medidas com o VL 235B, 3 passadas cada (61,0,
61,7 e 61,0), sem ganho acima da variação entre rodadas (cerca de 3 casos); as regras da triagem ficaram as de
cima. O Qwen3 Coder 30B fez 54 de 66 com elas. Entrou só a regra da pergunta de desambiguação, que com o Qwen
perguntava sobre uma opção só ("Seu plano de saúde está envolvido nisso?").
"""

from __future__ import annotations

import os

from maria.ia.tom import LIMITE_DE_PALAVRAS_DA_IA

SUFIXO_NECESSIDADES = """
Conferência final antes de responder (vale para qualquer assunto):
- Cada necessidade precisa de um PEDIDO da pessoa. Fato citado sem pedido (alguém doente, desempregado, preso, morando longe) é só contexto e não vira necessidade, a menos que a pessoa peça algo sobre esse fato. Mensagem que é só o nome do assunto, sem mais nada ("preso", "cadeia", "pensão"), já é o pedido sobre ele.
- Para cada pessoa presa, confira o campo "prisao": "pedido" só se a pessoa pede algo sobre o preso ou a prisão; "recente" só se a prisão foi agora, hoje ou ontem; senão, "contexto".
- Para cada pedido de saúde, confira: o relato cita posto, SUS, UPA, clínica da família ou hospital público? Se cita, é a saúde pública, sem dúvida com o plano. Se não diz se é pelo plano ou pela rede pública, é uma necessidade só, com dúvida entre as duas.
- Se "quantidade" for "uma" ou "mais_de_uma", a lista "necessidades" não pode ficar vazia. Confira cada assunto do relato contra o catálogo, um por um, e inclua todos os que cabem em algum id.
- Quando a informação que decide entre dois ids do catálogo não está no relato, marque "haAmbiguidade" como true e liste os dois ids em "idsEmAmbiguidade", em vez de escolher um sozinho. Exemplo de outro assunto: pedido de pensão sem dizer se é para filho ou para ex-cônjuge é dúvida entre os dois ids de pensão, e não a escolha de um deles.
- Quando o relato já traz a informação que decide, escolha só o id que cobre o caso e não acrescente outros por garantia."""  # noqa: E501

SUFIXO_FLUXOS = """
Como decidir (vale para qualquer assunto):
- Leia a descrição de cada fluxo inteira, inclusive as exclusões ("menos X", "não entra aqui", "só quando"). Se a descrição exclui o assunto do relato, esse fluxo não serve.
- Se o relato já traz a informação que separa dois fluxos, devolva só o fluxo que a descrição cobre. Não acrescente outro fluxo "por garantia".
- Se falta no relato justamente a informação que separa dois fluxos, devolva os dois. Exemplo de outro assunto: se um fluxo cobre pensão alimentícia de filhos e outro pensão entre ex-cônjuges, "preciso entrar com pedido de pensão" não diz qual dos dois e devolve os dois; "meu ex não paga a pensão do nosso filho" devolve só o primeiro.
- Não devolva lista vazia se algum fluxo cobre o assunto."""  # noqa: E501

SUFIXO_DESAMBIGUAR = """
Na pergunta, cite as opções em dúvida pelo que as separa, de forma neutra e na mesma pergunta (por exemplo: "pelo plano de saúde ou pelo SUS?", "você já tem um processo ou quer abrir um novo?"). Não pergunte só sobre uma das opções."""  # noqa: E501

# #508 (decisões da Nicole, 2026-11-16): o Qwen vai ser a IA de frente e deve ser simpático com a pessoa atendida.
# Por enquanto, só na pergunta de desambiguação. Emoji permitido, nunca nos temas sensíveis; além da regra, o
# código tira o emoji da pergunta quando uma das opções é violência doméstica ou pessoa presa (desambiguar.py).
SUFIXO_TOM_DESAMBIGUAR = """
Tom: acolhedor, simples e gentil, como quem atende bem no balcão da Defensoria. Frases curtas, palavras do dia a dia, trate a pessoa por "você", sem termo jurídico. Pode usar um emoji discreto, menos quando uma das opções for violência doméstica ou pessoa presa: nesses casos, nenhum emoji."""  # noqa: E501

# #414 (pedido da Nicole, 2026-12-22): os achados de clareza da medição da #760 (125 perguntas, 25 relatos inventados,
# Qwen3 VL 235B). (1) Quem perguntou algo ("tenho direito a pensão?", "quanto tempo ele fica lá?") recebia só a
# pergunta do assunto, como se não tivesse sido lido: 47 de 50. Pedida no prompt, a abertura que mostra a leitura
# saiu em 20 de 50 numa medição e em 6 de 50 na seguinte; por isso quem a põe é a Maria (desambiguar.py), e a IA só
# não pode responder: responder seria orientação ou previsão, fora dos limites da IA (docs/ia.md). (2) Uma pergunta
# contradizia o relato ("antes de ele ser preso", para quem já está na cadeia). (3) 13 de 125 passavam de 25 palavras,
# quase todas listando exemplos das duas opções. (4) Com o limite curto, 2 de 125 copiaram o exemplo "plano de saúde
# ou SUS" e puseram as duas opções dentro de saúde. O limite da IA desconta a abertura (tom.py).
SUFIXO_CLAREZA_DESAMBIGUAR = f"""
Não responda o que a pessoa perguntou, não prometa resultado e não dê prazo: pergunte só o que falta para separar as opções. Comece direto pela pergunta, sem frase de abertura.
Não contradiga o que a pessoa contou: as duas opções têm de caber no relato (se ela disse que alguém já está preso, não pergunte sobre antes da prisão).
Cada opção da pergunta é um dos dois assuntos em dúvida, nunca duas partes do mesmo assunto. Os exemplos acima mostram só a forma da pergunta: não copie o assunto deles.
No máximo {LIMITE_DE_PALAVRAS_DA_IA} palavras: cite as opções pelo que as separa, sem listar exemplos de cada uma."""  # noqa: E501

# #212 (decisão da Nicole, 2026-11-12): o parentesco só da lista, sem inventar. Medido na comparação da #472, com 53
# respostas no formato das da produção (1 a 4 palavras): o VL 235B foi de 48 para 60 de 61 (8 delas fora dos exemplos
# do prompt), igual em 2 passadas. No Haiku, as mesmas regras derrubaram o acerto (52 de 61, contra 57,3 com o prompt
# de sempre), com "mãe" lido como "Filho(a)": o prompt dele fica o de sempre, e o valor fora da lista é barrado no
# fluxo para os dois modelos. Erro que fica com o Qwen: quem é casado com o filho ou a filha da pessoa presa ("genro",
# "sou casado com a filha dele") vira "Sogro(a)". Uma regra geral de direção ("quem escreve é [valor] da pessoa
# presa") não corrigiu e fez a "nora" voltar a errar (3 passadas, 2026-11-12): ficou esta versão.
# 2026-11-13 (decisão da Nicole): "Genro/Nora" entrou na lista, e as formas comuns são lidas pelas palavras antes da
# IA (`parentesco_pela_resposta`). Medido no mesmo dia: 74 de 76 no caminho da produção (#212). Depois, "Irmão(a)"
# virou "Irmão" e "Irmã" (decisão da Nicole): a regra do gênero, abaixo, ainda sem medição no Bedrock.
SUFIXO_PARENTESCO = """
Regras a mais:
- Responda só com um dos parentescos possíveis, escrito exatamente como na lista (por exemplo, "Irmã", e não "Irmã(o)" nem "Irmão(a)"), ou com "nenhum". Nunca invente outro valor.
- "Irmão" e "Irmã" dizem o gênero de quem escreve ("irmã dele" → "Irmã"). Se não dá para saber se quem escreve é irmão ou irmã ("meu irmão"), responda "nenhum".
- O parentesco é o de quem escreve em relação à pessoa presa. Uma palavra só, ou "X dele/dela", diz quem a pessoa que escreve é, sem inverter: "filha" → "Filho(a)", "neta" → "Neto(a)", "mamãe" → "Mãe", "vó dele" → "Avô/Avó". Quem vive junto sem casar no papel → "Companheiro(a)".
- Só inverta quando a pessoa usa "meu" ou "minha" para dizer quem a pessoa presa é para ela: "minha mãe" → "Filho(a)", "meu marido" → "Esposo(a)", "meu neto" → "Avô/Avó". Se a inversão deixa dúvida entre dois parentescos ("meu filho" pode ser "Mãe" ou "Pai"), responda "nenhum".
- Quem é casado com o filho ou a filha da pessoa presa ("genro", "nora", "sou casado com a filha dele", "marido da filha dele") → "Genro/Nora". "Sogro(a)" é o contrário: quem é pai ou mãe do marido ou da esposa da pessoa presa ("sogra", "mãe da esposa dele").
- Parente que não está na lista (enteado(a), padrasto, madrasta, padrinho, tio-avô) e quem não é parente (advogado, vizinho, colega) → "Outro". Não troque por um parentesco parecido: enteado(a) não é "Filho(a)", e ex-companheiro(a) é "Ex-esposo(a)", não "Companheiro(a)"."""  # noqa: E501


def modelo_e_qwen() -> bool:
    """`BEDROCK_MODEL_ID` de um Qwen (`qwen.qwen3-vl-235b-a22b`). Lido a cada chamada, como `criar_modelo` lê na importação."""
    return os.environ.get("BEDROCK_MODEL_ID", "").strip().lower().startswith("qwen")


def com_ajuste_qwen(sistema: str, sufixo: str) -> str:
    return sistema + sufixo if modelo_e_qwen() else sistema
