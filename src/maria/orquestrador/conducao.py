"""Catálogo das frases da condução do relato vago e o montador que escolhe entre elas (#299).

A IA só rotula (emoção, humor e risco, prompt `v4` do classificador, #691); **o código escolhe a frase**, e toda frase daqui
foi escrita pela equipe e revisada pela equipe de acessibilidade (Débora, 16/11/2026). A consolidação, com o que mudou da
revisão e por quê, está em `migracao-specs/conducao-relato-vago/catalogo-blocos-revisado.md` (decisões D1 a D9 aprovadas pela
Nicole em 08/12/2026).

Regras que os testes conferem em toda frase e em toda mensagem montada:

- sem emoji (o leitor de tela lê o nome dele em voz alta);
- sem parênteses nem barra ("seguro(a)", "avaliação/nota");
- uma pergunta só por mensagem;
- a Maria não diz sentir nada ("fico feliz" não entra).

Este módulo é Python puro, sem IA e sem estado: quem chama guarda o id da última frase de cada grupo, para o rodízio não repetir
a mesma frase em seguida. Ainda não está ligado ao orquestrador: a ligação vem depois, desligada por padrão.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from types import MappingProxyType
from typing import Literal, NamedTuple, cast

Emocao = Literal["medo", "culpa", "tristeza", "angustia", "raiva", "confusao", "neutra", "alivio", "alegria"]
Origem = Literal["revisao", "revisao_e_resposta", "ajuste_aprovado"]


class Frase(NamedTuple):
    id: str
    texto: str
    origem: Origem


class Mensagem(NamedTuple):
    """O que vai para a pessoa: o texto, os ids das frases usadas (para o log, nunca o texto) e os botões, se houver."""

    texto: str
    ids: tuple[str, ...]
    opcoes: tuple[str, ...] = ()


def _f(id_: str, texto: str, origem: Origem = "revisao") -> Frase:
    return Frase(id_, texto, origem)


# ── Acolhimento, por emoção (o 1º da lista é o da situação revisada; os outros são as "outras formas") ──
ACOLHIMENTO: Mapping[Emocao, tuple[Frase, ...]] = MappingProxyType(
    {
        "neutra": (),
        "confusao": (
            _f("ac-conf-1", "Não se preocupe! Vou ajudar você a entender."),
            _f("ac-conf-2", "Entendo que pode parecer confuso. Vamos organizar juntos, passo a passo."),
            _f("ac-conf-3", "Entendo que pode parecer confuso. Vamos esclarecer juntos, aos poucos."),
        ),
        "raiva": (
            _f("ac-rai-1", "Vamos encontrar uma solução juntos!"),
            _f("ac-rai-2", "Entendo a sua frustração."),
            _f("ac-rai-3", "Entendo o quanto essa situação é incômoda."),
        ),
        "tristeza": (
            _f("ac-tri-1", "Lamento que esteja passando por isso."),
            _f("ac-tri-2", "Lamento que esteja passando por essa situação. Estou aqui para ajudar você."),
        ),
        "angustia": (
            _f("ac-ang-1", "Lamento que você esteja passando por essa situação. Estou aqui para ajudar."),
            _f(
                "ac-ang-2", "Sei que esse momento pesa muito, mas você deu um passo importante ao buscar ajuda. Vamos resolver isso juntos."
            ),
            _f("ac-ang-3", "Estou aqui para ajudar você a encontrar uma saída."),
        ),
        "culpa": (
            _f("ac-cul-1", "Você não precisa se culpar pelo que aconteceu. Estou aqui para ouvir você."),
            # D8: "sozinho(a)" virou "sem apoio" (parênteses no leitor de tela).
            _f("ac-cul-2", "Pedir ajuda é um passo importante. Você não precisa passar por isso sem apoio.", "ajuste_aprovado"),
        ),
        "medo": (
            # D3: a frase do sigilo ("ac-med-1") fica fora até a Defensoria confirmar que é verdade (`SIGILO_A_CONFIRMAR`).
            _f("ac-med-2", "A Defensoria está aqui para ajudar você. Vamos entender sua situação e orientar sobre os próximos passos."),
            _f("ac-med-3", "Você fez bem em procurar ajuda. A Defensoria está aqui para ajudar você!"),
        ),
        "alivio": (
            # D5: "Fico feliz que esteja melhor!" fazia a Maria dizer que sente.
            _f("ac-ali-1", "Que bom que você está melhor!", "ajuste_aprovado"),
            _f("ac-ali-2", "Pode contar comigo sempre que precisar."),
        ),
        "alegria": (
            # Resposta 5 da Débora e D5 ("Fico muito feliz em saber disso!" saiu).
            _f("ac-ale-1", "Que bom saber disso!", "revisao_e_resposta"),
        ),
    }
)

# ── Convite: a pergunta que segue o acolhimento, por emoção ──
CONVITE: Mapping[Emocao, tuple[Frase, ...]] = MappingProxyType(
    {
        "neutra": (_f("cv-neu-1", "Como posso ajudar você?"), _f("cv-neu-2", "O que está acontecendo?")),
        "confusao": (_f("cv-conf-1", "O que aconteceu?"),),
        "raiva": (_f("cv-rai-1", "Me conte o que aconteceu para que eu possa ajudar."),),
        "tristeza": (_f("cv-tri-1", "Quer me contar o que aconteceu?"),),
        "angustia": (_f("cv-ang-1", "Pode me contar o que aconteceu?"),),
        "culpa": (_f("cv-cul-1", "Pode me contar, com calma, o que aconteceu?"),),
        "medo": (),  # o medo tem a pergunta de segurança, com botões
        "alivio": (_f("cv-ali-1", "Como posso ajudar você agora?"),),
        "alegria": (_f("cv-ale-1", "O que você gostaria de resolver agora?"),),
    }
)

# D3: só volta ao rodízio do medo quando a Defensoria confirmar que o que a pessoa conta é mesmo tratado com sigilo.
SIGILO_A_CONFIRMAR = _f("ac-med-1", "O que você compartilhar comigo será tratado com sigilo.")

# ── Medo: segurança antes de tudo (resposta 3 da Débora) ──
# D4: a Débora sugeriu os botões "Continuar a conversa" / "Falar depois", mas o fluxo da Tykhe só garante botões no Sim/Não
# (`teste-tykhe/fluxo-orquestrador-minimo.json`: outro tipo vira texto). Por isso, Sim/Não com "Podemos conversar agora?".
MEDO_SEGURANCA = _f(
    "med-seg-1",
    "Se você não puder falar com calma ou com segurança agora, tudo bem: podemos continuar depois. Podemos conversar agora?",
    "ajuste_aprovado",
)
OPCOES_DO_MEDO: tuple[str, ...] = ("Sim", "Não")
MEDO_CONTINUAR = _f("med-cont-1", "Estou aqui para ouvir você e entender melhor a situação. Quer me contar o que aconteceu?")
# Resposta 4 da Débora: o 180 junto do 190.
MEDO_DEPOIS = _f(
    "med-dep-1",
    "Tudo bem. Estarei por aqui quando quiser conversar. "
    "Se estiver em perigo agora, ligue 180 em caso de violência doméstica ou 190 para outras emergências.",
    "revisao_e_resposta",
)

# ── Situações fixas ──
VAZIO = _f("vazio-1", "Olá! Como posso ajudar você hoje?")
# D6: sem "vou te passar com prioridade" (o sinal de prioridade muda o contrato com a Tykhe).
RISCO = _f(
    "risco-1",
    "Você está em um lugar seguro? Se estiver em risco, ligue 190 agora. Em caso de violência doméstica, ligue 180.",
    "revisao_e_resposta",
)
TRANSICAO: tuple[Frase, ...] = (_f("tr-1", "Entendi."), _f("tr-2", "Combinado."))
ROBO: tuple[Frase, ...] = (
    _f("ia-1", "Sim! Sou a Maria, assistente virtual da Defensoria Pública, criada com inteligência artificial."),
    _f(
        "ia-2",
        "Sim! Sou a Maria, assistente virtual da Defensoria Pública. Estou aqui para ajudar você e, caso precise, "
        "posso encaminhar seu atendimento para uma pessoa da nossa equipe.",
    ),
    _f(
        "ia-3",
        "Olá! Sou a Maria, assistente virtual da Defensoria Pública. Estou aqui para entender o que você precisa "
        "e ajudar a encontrar o atendimento adequado.",
    ),
)
NOTA = _f("nota-1", "Sua opinião é importante para nós! De 1 a 5, como você avalia o atendimento que recebeu?")
# D7: "avaliação/nota" virou "a sua nota" (a barra é lida em voz alta).
NOTA_NAO_ENTENDIDA = _f("nota-2", "Não consegui entender a sua nota. Por favor, envie um número de 1 a 5.", "ajuste_aprovado")

# ── Assuntos: como cada um aparece nas perguntas (resposta 2 da Débora: "alguém próximo a você") ──
Assunto = Literal["pessoa_presa", "violencia_domestica", "plano_de_saude"]
ASSUNTO_NA_PERGUNTA: Mapping[Assunto, str] = MappingProxyType(
    {
        "pessoa_presa": "alguém próximo a você foi preso",
        "violencia_domestica": "está acontecendo algum caso de violência em casa ou na família",
        "plano_de_saude": "você tem um problema com o plano de saúde",
    }
)
ASSUNTO_NA_LISTA: Mapping[Assunto, str] = MappingProxyType(
    {
        "pessoa_presa": "alguém próximo a você foi preso",
        "violencia_domestica": "você está sofrendo violência em casa ou na família",
        "plano_de_saude": "você tem um problema com o plano de saúde",
    }
)
MENU = _f(
    "menu-1",
    "Para direcionar seu atendimento, preciso saber qual é o assunto: "
    "1. Prisão de alguém próximo a você. 2. Violência em casa ou na família. 3. Problema com plano de saúde. "
    "4. Outro assunto. Digite o número da opção.",
    "revisao_e_resposta",
)
OPCOES_DO_MENU: tuple[str, ...] = ("pessoa_presa", "violencia_domestica", "plano_de_saude", "outro")

# Humor 1 com emoção leve: o acolhimento vem obrigatório e é o da angústia (rascunho de 09/11, seção 3).
_LEVES: frozenset[Emocao] = frozenset({"neutra", "confusao", "alivio", "alegria"})


def proxima(frases: Sequence[Frase], ultima: str | None) -> Frase | None:
    """A frase seguinte à última usada do mesmo grupo (rodízio); a 1ª quando não há última ou ela não é do grupo."""
    if not frases:
        return None
    ids = [f.id for f in frases]
    if ultima not in ids:
        return frases[0]
    return frases[(ids.index(ultima) + 1) % len(frases)]


def _grupo_da_emocao(emocao: str, humor: int) -> Emocao:
    """A família de frases: emoção fora das nove (das versões antigas do prompt) conta como neutra."""
    grupo: Emocao = cast(Emocao, emocao) if emocao in ACOLHIMENTO else "neutra"
    return "angustia" if humor == 1 and grupo in _LEVES else grupo


def abertura(emocao: str, humor: int, risco: bool, ultimas: Mapping[str, str] | None = None) -> Mensagem:
    """A 1ª mensagem da condução, depois de um relato vago: risco desvia para a mensagem fixa; medo pergunta pela segurança,
    com dois botões; o resto é acolhimento (se a emoção tiver) e o convite. `ultimas` guarda o id da última frase por grupo."""
    ultimas = ultimas or {}
    if risco:
        return Mensagem(RISCO.texto, (RISCO.id,))
    grupo = _grupo_da_emocao(emocao, humor)
    acolhe = proxima(ACOLHIMENTO[grupo], ultimas.get(f"acolhimento:{grupo}"))
    if grupo == "medo":
        # Só a pergunta de segurança: com o acolhimento, a mensagem passaria de duas frases. O acolhimento vem depois do Sim.
        return Mensagem(MEDO_SEGURANCA.texto, (MEDO_SEGURANCA.id,), OPCOES_DO_MEDO)
    convite = proxima(CONVITE[grupo], ultimas.get(f"convite:{grupo}"))
    partes = [p for p in (acolhe, convite) if p is not None]
    return Mensagem(" ".join(p.texto for p in partes), tuple(p.id for p in partes))


def com_acolhimento(emocao: str, humor: int, pergunta: Mensagem, ultimas: Mapping[str, str] | None = None) -> Mensagem:
    """O acolhimento da emoção antes de uma pergunta pronta (a 2ª pergunta, com os assuntos possíveis). Sem botões: no medo,
    vale só a frase de acolhimento, e a pergunta de segurança fica para a abertura."""
    grupo = _grupo_da_emocao(emocao, humor)
    acolhe = proxima(ACOLHIMENTO[grupo], (ultimas or {}).get(f"acolhimento:{grupo}"))
    if acolhe is None:
        return pergunta
    return Mensagem(f"{acolhe.texto} {pergunta.texto}", (acolhe.id, *pergunta.ids), pergunta.opcoes)


def guardar_ultimas(ultimas: Mapping[str, str] | None, mensagem: Mensagem) -> dict[str, str]:
    """As últimas frases por grupo, atualizadas com as da mensagem (para o rodízio da próxima)."""
    novas = dict(ultimas or {})
    for emocao, frases in ACOLHIMENTO.items():
        for frase in frases:
            if frase.id in mensagem.ids:
                novas[f"acolhimento:{emocao}"] = frase.id
    for emocao, frases in CONVITE.items():
        for frase in frases:
            if frase.id in mensagem.ids:
                novas[f"convite:{emocao}"] = frase.id
    return novas


def depois_do_medo(pode_conversar: bool) -> Mensagem:
    """A resposta ao Sim/Não da pergunta de segurança: Sim, a Maria ouve; Não, ela espera e lembra o 180 e o 190."""
    frase = MEDO_CONTINUAR if pode_conversar else MEDO_DEPOIS
    return Mensagem(frase.texto, (frase.id,))


def _com_artigo(pessoa: str) -> str:
    """'seu filho' → 'o seu filho'; 'sua mãe' → 'a sua mãe' (a forma de `parentesco.Parente.nome`)."""
    return ("a " if pessoa.startswith("sua ") else "o ") + pessoa


def pessoa_citada(pessoa: str, variante: int = 0) -> Mensagem:
    """A pessoa citou alguém da família (forma `seu filho`, `sua mãe`), nunca um nome próprio."""
    if variante % 2 == 0:
        return Mensagem(f"Entendi! Pode me contar o que está acontecendo com {_com_artigo(pessoa)} para que eu possa ajudar?", ("pes-1",))
    de = ("da " if pessoa.startswith("sua ") else "do ") + pessoa
    return Mensagem(f"Você está falando {de}, certo?", ("pes-2",))


def segunda_pergunta(assuntos: Sequence[Assunto]) -> Mensagem:
    """A 2ª tentativa, com os assuntos possíveis: dois numa frase; três numa pergunta só, em sequência (D9)."""
    if len(assuntos) == 2:
        a, b = (ASSUNTO_NA_PERGUNTA[x] for x in assuntos)
        return Mensagem(f"Para eu te ajudar, me conta: {a} ou {b}?", ("seg-2",))
    if len(assuntos) == 3:
        a, b, c = (ASSUNTO_NA_LISTA[x] for x in assuntos)
        return Mensagem(
            f"Para direcionar seu atendimento, me diga qual destas situações é a sua: {a}, {b}, ou {c}?",
            ("seg-3",),
        )
    return menu()


def menu() -> Mensagem:
    """Depois de duas perguntas sem assunto: o menu numerado (a pessoa responde com o número)."""
    return Mensagem(MENU.texto, (MENU.id,))


def confirmacao_pessoa_presa() -> Mensagem:
    """A Maria acha que entendeu (resposta Sim/Não). Só a de pessoa presa foi revisada; os outros assuntos esperam revisão."""
    return Mensagem("Entendi que alguém próximo a você foi preso. É isso mesmo?", ("cf-presa-1",))


def todas_as_frases() -> tuple[Frase, ...]:
    """Todas as frases fixas do catálogo (para os testes de regra e para o Visor contar o uso por id)."""
    fixas = (MEDO_SEGURANCA, MEDO_CONTINUAR, MEDO_DEPOIS, VAZIO, RISCO, *TRANSICAO, *ROBO, NOTA, NOTA_NAO_ENTENDIDA, MENU)
    return (*[f for g in ACOLHIMENTO.values() for f in g], *[f for g in CONVITE.values() for f in g], *fixas)
