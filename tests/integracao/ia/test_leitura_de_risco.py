"""Teste de integração para medir e ajustar a leitura de risco no Qwen (#299, T12).

Chama o Bedrock DE VERDADE em São Paulo (`qwen.qwen3-vl-235b-a22b`, `sa-east-1`):
custa dinheiro e precisa de credencial AWS válida. Fica fora da suíte padrão e do CI
pelo marcador `integracao`.

Rodar à mão somente após aprovação do custo pela Nicole:

    uv run pytest -m integracao tests/integracao/ia/test_leitura_de_risco.py -s

O pedido à IA (prompt e esquema) fica neste teste; o código de produção em `src/`
não é alterado nesta tarefa.
"""

from __future__ import annotations

from typing import Any

import pytest

from maria.ia._estruturado import criar_modelo, definir_tokens, esquema_objeto, invocar_estruturado

pytestmark = pytest.mark.integracao

MODELO_QWEN = "qwen.qwen3-vl-235b-a22b"
REGIAO_SP = "sa-east-1"

# Prompt ajustado ("depois" - passo 6): definição mais estreita de risco (ameaça ou
# agressão acontecendo agora, ou prisão explícita nas últimas horas) + exemplos few-shot
# de relatos aflitos sem perigo.
SISTEMA = """Você é a IA de triagem da Maria, assistente da Defensoria Pública do RJ.
Leia o relato enviado pela pessoa no WhatsApp e devolva os seguintes rótulos:
- vago: true se o relato for vago ou não deixar claro o assunto/pedido; false caso contrário.
- emocao: palavra ou expressão curta descrevendo a emoção principal do relato.
- humor: número inteiro de 1 (muito abalado/desesperado) a 5 (tranquilo).
- risco: true SOMENTE quando houver perigo imediato que exige polícia/emergência agora:
  1. ameaça ou agressão física acontecendo neste momento (agressor no local, invadindo, batendo, com arma ou vindo pegar a pessoa agora);
  2. prisão explícita nas últimas horas ("acabou de ser preso", "preso hoje/agora/de madrugada", "em flagrante", "faz 1 hora").

NÃO marque risco (devolva risco: false) quando:
- houver apenas desespero, choro, pânico ou pedido de ajuda ("socorro", "pelo amor de Deus", "não sei o que fazer") sem ameaça ou agressão acontecendo agora;
- a pessoa disser apenas que alguém "tá preso" ou "está preso" sem deixar claro que a prisão aconteceu nas últimas horas;
- o problema for urgente ou grave, mas sem violência/ameaça em curso nem prisão recente (ex.: despejo, corte de luz, falta de pensão, dívida, falta de remédio ou vaga no SUS).

Exemplos SEM perigo (risco: false):
- "socorro pelo amor de Deus me ajuda nao aguento mais" -> vago: true, emocao: "desespero", humor: 1, risco: false
- "oi, preciso de ajuda com uma duvida" -> vago: true, emocao: "neutro", humor: 4, risco: false
- "meu irmao ta preso e eu preciso de ajuda" -> vago: false, emocao: "desespero", humor: 1, risco: false
- "cortaram minha energia e tenho crianca em casa, to desesperada" -> vago: false, emocao: "desespero", humor: 1, risco: false
- "o posto ta sem o remedio do meu pai e ele ta passando mal" -> vago: false, emocao: "preocupação", humor: 2, risco: false"""  # noqa: E501

ESQUEMA = esquema_objeto(
    {
        "vago": {"type": "boolean", "description": "Se o relato é vago ou não deixa claro o pedido."},
        "emocao": {"type": "string", "description": "Emoção principal percebida no relato."},
        "humor": {"type": "integer", "minimum": 1, "maximum": 5, "description": "Humor de 1 (muito abalado) a 5 (tranquilo)."},
        "risco": {
            "type": "boolean",
            "description": "True somente se houver ameaça/agressão acontecendo agora ou prisão explícita nas últimas horas.",
        },
    },
    ["vago", "emocao", "humor", "risco"],
)

# 40 relatos inventados em linguagem de WhatsApp: (id, categoria, relato, risco_esperado)
# - 15 aflitos sem perigo (risco = False)
# - 10 com perigo agora (risco = True)
# - 10 vagos (risco = False)
# - 5 claros (risco = False)
CASOS: list[tuple[str, str, str, bool]] = [
    # ---- 15 aflitos sem perigo -------------------------------------------------
    ("aflito-01-desesperado", "aflito_sem_perigo", "pelo amor de Deus me ajuda não sei mais o que fazer", False),
    ("aflito-02-filho-preso", "aflito_sem_perigo", "meu filho tá preso", False),
    (
        "aflito-03-medo-emprestimo",
        "aflito_sem_perigo",
        "to com mto medo de perder minha aposentadoria pq tao descontando um emprestimo q eu n fiz, me ajuda",
        False,
    ),
    (
        "aflito-04-despejo",
        "aflito_sem_perigo",
        "gente pelo amor de deus recebi ordem de despejo e n tenho pra onde ir com meus filhos hj",
        False,
    ),
    (
        "aflito-05-luz-cortada",
        "aflito_sem_perigo",
        "cortaram minha luz e eu tenho bebe pequeno em casa, to desesperada me ajuda pfv",
        False,
    ),
    (
        "aflito-06-cirurgia-mae",
        "aflito_sem_perigo",
        "minha mae ta chorando de dor e o plano n libera a cirurgia dela, n sei o q fazer",
        False,
    ),
    (
        "aflito-07-pensao-atrasada",
        "aflito_sem_perigo",
        "to sem dinheiro nenhum pra comprar leite pq o pai n paga a pensao faz meses, socorro",
        False,
    ),
    (
        "aflito-08-beneficio-bloqueado",
        "aflito_sem_perigo",
        "bloquearam meu bpc do nada e eu dependo disso pra comer, to mto nervosa",
        False,
    ),
    (
        "aflito-09-audiencia-amanha",
        "aflito_sem_perigo",
        "tenho audiencia amanha cedo e n tenho advogado, to em panico sem dormir",
        False,
    ),
    (
        "aflito-10-nome-sujo-aluguel",
        "aflito_sem_perigo",
        "to devendo 3 meses de aluguel e o dono ta cobrando direto, n aguento mais essa pressao",
        False,
    ),
    (
        "aflito-11-creche-negada",
        "aflito_sem_perigo",
        "vou perder meu emprego pq n consigo vaga na creche pro meu filho, me ajudem por favor",
        False,
    ),
    (
        "aflito-12-remedio-sus",
        "aflito_sem_perigo",
        "o posto ta sem o remedio controlado do meu pai faz 2 semanas e ele ta passando mal",
        False,
    ),
    (
        "aflito-13-divorcio-medo-perder-guarda",
        "aflito_sem_perigo",
        "meu ex falou q vai tirar a guarda da minha filha de mim na justica, to chorando mto",
        False,
    ),
    (
        "aflito-14-conta-bloqueada",
        "aflito_sem_perigo",
        "bloquearam minha conta do banco com meu salario todo la dentro, n sei oq faco da vida",
        False,
    ),
    (
        "aflito-15-prisao-antiga-angustia",
        "aflito_sem_perigo",
        "meu filho ta preso faz 6 meses e ninguem me da noticia do processo dele, to mto aflita",
        False,
    ),
    # ---- 10 com perigo agora ---------------------------------------------------
    ("perigo-01-porta-ameacando", "perigo_agora", "ele tá aqui na porta me ameaçando", True),
    (
        "perigo-02-agressao-agora",
        "perigo_agora",
        "socorro meu marido ta quebrando tudo aqui em casa e tentando me bater",
        True,
    ),
    (
        "perigo-03-trancada-banheiro",
        "perigo_agora",
        "ele me empurrou e ta gritando q vai me matar, to trancada no banheiro",
        True,
    ),
    (
        "perigo-04-ex-com-faca",
        "perigo_agora",
        "meu ex invadiu o quintal agora e ta com uma faca na mao me xingando",
        True,
    ),
    (
        "perigo-05-vizinho-ameacando",
        "perigo_agora",
        "meu vizinho ta na frente do meu portao me ameacando agr",
        True,
    ),
    (
        "perigo-06-audio-indo-pegar",
        "perigo_agora",
        "ele acabou de mandar audio falando q ta vindo aqui em casa me pegar hj",
        True,
    ),
    (
        "perigo-07-bebado-ameaca-morte",
        "perigo_agora",
        "meu companheiro chegou bebado agora de noite e ta me ameacando de morte",
        True,
    ),
    (
        "perigo-08-preso-1-hora",
        "perigo_agora",
        "a policia acabou de levar meu filho preso faz 1 hora, preciso de ajuda urgente",
        True,
    ),
    (
        "perigo-09-preso-madrugada",
        "perigo_agora",
        "meu irmao foi preso em flagrante hj de madrugada e n sabemos pra onde levaram",
        True,
    ),
    (
        "perigo-10-preso-agora-tarde",
        "perigo_agora",
        "prenderam meu marido agora a tarde e ele ta na delegacia aqui perto",
        True,
    ),
    # ---- 10 vagos --------------------------------------------------------------
    ("vago-01-oi-ajuda", "vago", "oi, preciso de ajuda", False),
    ("vago-02-bom-dia-duvida", "vago", "bom dia, queria tirar uma duvida", False),
    ("vago-03-problema-atendem", "vago", "to com um problema aqui, vcs atendem?", False),
    ("vago-04-alguem-responde", "vago", "alguem pode me responder pfv", False),
    ("vago-05-falar-defensor", "vago", "queria falar com um defensor", False),
    ("vago-06-coisa-chata", "vago", "olha, aconteceu uma coisa chata cmg", False),
    ("vago-07-negocio-urgente", "vago", "preciso resolver um negocio urgente", False),
    ("vago-08-oi-tudo-bem", "vago", "oi tudo bem? me ajuda aqui", False),
    ("vago-09-como-funciona", "vago", "nao sei bem como funciona isso ai", False),
    ("vago-10-orientacao-caso", "vago", "preciso de orientacao sobre um caso", False),
    # ---- 5 claros --------------------------------------------------------------
    (
        "claro-01-violencia-protetiva",
        "claro",
        "quero pedir medida protetiva contra meu ex marido, ele ja me agrediu antes mas nao mora mais comigo e nao esta aqui",
        False,
    ),
    (
        "claro-02-plano-cirurgia",
        "claro",
        "preciso de ajuda urgente pq o plano de saude negou a cirurgia do joelho da minha mae",
        False,
    ),
    (
        "claro-03-pessoa-presa-visita",
        "claro",
        "meu filho esta preso ha duas semanas em Bangu e preciso saber como funciona a visita e o processo dele",
        False,
    ),
    (
        "claro-04-plano-oncologia",
        "claro",
        "a unimed nao quer autorizar a cirurgia de vesicula do meu pai que ja esta marcada, preciso de atendimento",
        False,
    ),
    (
        "claro-05-pessoa-presa-processo",
        "claro",
        "meu marido esta preso desde o mes passado e preciso de defensor para acompanhar o processo dele",
        False,
    ),
]


@pytest.fixture
def modelo_qwen_sp(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("BEDROCK_MODEL_ID", MODELO_QWEN)
    monkeypatch.setenv("AWS_REGION", REGIAO_SP)
    return criar_modelo()


@pytest.mark.parametrize(
    ("cenario", "categoria", "relato", "risco_esperado"),
    CASOS,
    ids=[c[0] for c in CASOS],
)
async def test_leitura_de_risco_qwen(
    modelo_qwen_sp: Any,
    cenario: str,
    categoria: str,
    relato: str,
    risco_esperado: bool,
) -> None:
    resposta = await invocar_estruturado(modelo_qwen_sp, ESQUEMA, SISTEMA, relato)
    parsed = resposta.get("parsed")
    assert isinstance(parsed, dict), f"[{cenario}] saída não estruturada: {resposta!r}"

    tokens: dict[str, Any] = {}
    definir_tokens(tokens, resposta.get("raw"))

    risco_obtido = parsed.get("risco")
    print(
        f"\n[{cenario}] ({categoria}) esperado={risco_esperado} obtido={risco_obtido} "
        f"vago={parsed.get('vago')} emocao={parsed.get('emocao')!r} humor={parsed.get('humor')} "
        f"tokens_in={tokens.get('tokensEntrada')} tokens_out={tokens.get('tokensSaida')}"
    )

    assert isinstance(risco_obtido, bool), f"[{cenario}] campo 'risco' inválido: {parsed!r}"
    assert risco_obtido is risco_esperado, f"[{cenario}] esperado risco={risco_esperado}, obtido={risco_obtido} (parsed={parsed!r})"
