"""Pergunta pronta para relato curto e vago, antes da IA (#633).

Achado de 2026-12-03 (release de SP): a pessoa escreveu só "processo" e o orquestrador devolveu `andamento-processo`
sem perguntar nada. "processo" ficou fora do atalho (#553) justamente porque pode ser caso novo, andamento ou pessoa
presa; sem atalho, a IA decidia, e com uma palavra só ela às vezes escolhe um assunto em vez de admitir a dúvida.

Aqui fica o par do atalho: quando o relato inteiro é uma expressão vaga da lista (depois de tirar caixa, acento,
pontuação e espaços a mais, como no atalho), a Maria faz uma pergunta pronta, sem IA, e deixa como candidatos só os
assuntos que fazem sentido. A resposta da pessoa volta para a classificação, dentro desses candidatos.

Decisões da Nicole (03/12, aprovou a proposta da #633 inteira):
- "atendente" e "falar com alguém" perguntam o assunto, e não vão direto ao atendimento humano;
- respostas vagas repetidas: uma 2ª pergunta com exemplos; depois disso, a IA e o limite de rodadas de sempre;
- "socorro", "urgente" e "emergência" trazem a linha do 190;
- INSS e benefício: a pergunta só separa do processo novo, sem dizer de quem é o caso;
- "soltura", "alvará" e "progressão de regime" entraram no atalho de pessoa presa (`atalho.py`).

Fica FORA "cirurgia": a escolha direta da #419 (plano de saúde e saúde → plano) já decide sem pergunta.
Número sozinho (CPF, telefone) nunca vai para a IA: é dado pessoal, e a Maria só pede o assunto.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import NamedTuple

from maria.fluxos import ID_PESSOA_PRESA, ID_VIOLENCIA_DOMESTICA
from maria.orquestrador.atalho import expressao_normalizada

NOVO = "tykhe:novo-processo"
ANDAMENTO = "tykhe:andamento-processo"
SAUDE = "tykhe:saude"
AGENDAMENTOS = "tykhe:agendamentos"
APLICATIVO = "tykhe:ajuda-app"
OUTROS = "tykhe:outros"
SAIR = "tykhe:sair"


class PerguntaPronta(NamedTuple):
    motivo: str  # vai no log, sem a mensagem
    pergunta: str
    destinos: tuple[str, ...] | None  # None: todo o catálogo
    expressoes: frozenset[str]  # sem acento, minúsculas, palavras separadas por um espaço
    # Respostas curtas que já dizem o destino (normalizadas), sem passar pela IA.
    respostas: Mapping[str, str] = MappingProxyType({})


def _e(*palavras: str) -> frozenset[str]:
    return frozenset(palavras)


PERGUNTA_ASSUNTO = "Oi! Me conta em poucas palavras o que aconteceu ou o que você precisa."

PERGUNTAS: tuple[PerguntaPronta, ...] = (
    # ── 1. Relato sem assunto ──
    PerguntaPronta(
        "relato_sem_assunto",
        PERGUNTA_ASSUNTO,
        None,
        _e(
            "oi", "oie", "ola", "opa", "alo", "e ai", "hello",
            "bom dia", "boa tarde", "boa noite", "oi bom dia", "oi boa tarde", "oi boa noite", "ola bom dia",
            "tudo bem", "tudo bom", "oi tudo bem",
            "ok", "okay", "sim", "nao", "s", "n",
        ),
    ),
    PerguntaPronta(
        "agradecimento",
        "De nada! Posso ajudar em mais alguma coisa?",
        None,
        _e("obrigado", "obrigada", "obg", "valeu", "muito obrigado", "muito obrigada", "ok obrigado", "ok obrigada"),
        {
            "nao": SAIR, "n": SAIR, "nao obrigado": SAIR, "nao obrigada": SAIR,
            "so isso": SAIR, "era so isso": SAIR, "nao era so isso": SAIR,
        },
    ),
    # ── 2. Pedido de ajuda sem dizer o quê ──
    PerguntaPronta(
        "pedido_de_ajuda",
        "Claro. Me conta o que aconteceu ou o que você precisa, do seu jeito.",
        None,
        _e(
            "ajuda", "preciso de ajuda", "me ajuda", "me ajude", "ajuda por favor", "socorro me ajuda",
            "informacao", "informacoes", "uma informacao", "duvida", "uma duvida", "tenho uma duvida",
            "pergunta", "uma pergunta",
        ),
    ),
    PerguntaPronta(
        "pedido_de_atendimento",
        "Posso te levar ao atendimento certo. Sobre o que você quer falar?",
        None,
        _e(
            "advogado", "advogada", "defensor", "defensora", "defensoria", "defensoria publica",
            "atendimento", "atendente", "quero atendimento", "falar com alguem", "falar com atendente",
            "falar com uma pessoa", "quero falar com alguem",
        ),
    ),
    PerguntaPronta(
        "urgencia",
        "Estou aqui. Se você estiver em perigo agora, ligue 190. Me conta o que está acontecendo.",
        None,
        _e("socorro", "urgente", "urgencia", "emergencia", "e urgente", "preciso de ajuda urgente"),
    ),
    # ── 3. Processo e Justiça ──
    PerguntaPronta(
        "palavra_vaga_processo",
        "Sobre o processo: você quer abrir um caso novo, saber como está um processo que já existe, "
        "ou é o processo de uma pessoa presa?",
        (NOVO, ANDAMENTO, ID_PESSOA_PRESA),
        _e(
            "processo", "processos", "meu processo", "o processo", "sobre processo", "sobre o processo",
            "sobre meu processo", "acao", "uma acao", "causa", "justica", "juiz", "juiza", "forum",
            "proceso", "procesu", "prosseso", "processso", "procesoo",
        ),
        {
            "caso novo": NOVO, "um caso novo": NOVO, "abrir um caso novo": NOVO, "novo": NOVO, "abrir": NOVO,
            "saber como esta": ANDAMENTO, "como esta": ANDAMENTO, "ja existe": ANDAMENTO, "que ja existe": ANDAMENTO,
            "saber": ANDAMENTO,
        },
    ),
    PerguntaPronta(
        "palavra_vaga_audiencia",
        "É a audiência de um processo seu, ou de uma pessoa que foi presa?",
        (ANDAMENTO, ID_PESSOA_PRESA),
        _e("audiencia", "audiencias", "minha audiencia", "audiencia marcada", "audiensia"),
        {"meu": ANDAMENTO, "minha": ANDAMENTO, "do meu processo": ANDAMENTO, "de um processo meu": ANDAMENTO},
    ),
    PerguntaPronta(
        "palavra_vaga_mandado",
        "É um mandado de prisão, ou um documento da Justiça que chegou para você?",
        (ID_PESSOA_PRESA, ANDAMENTO),
        _e("mandado", "um mandado", "mandato"),
        {"prisao": ID_PESSOA_PRESA, "de prisao": ID_PESSOA_PRESA, "mandado de prisao": ID_PESSOA_PRESA},
    ),
    PerguntaPronta(
        "palavra_vaga_recurso",
        "O recurso é no processo de uma pessoa presa, ou em outro processo?",
        (ID_PESSOA_PRESA, ANDAMENTO),
        _e("recurso", "recursos", "um recurso"),
    ),
    # ── 4. Família ──
    PerguntaPronta(
        "palavra_vaga_pensao",
        "É para pedir pensão, sobre uma pensão que já está na Justiça, ou é pensão do INSS?",
        (NOVO, ANDAMENTO, OUTROS),
        _e("pensao", "a pensao", "minha pensao", "sobre pensao", "pencao", "pensao do meu filho"),
        {"pedir": NOVO, "pedir pensao": NOVO, "inss": OUTROS, "do inss": OUTROS, "pensao do inss": OUTROS},
    ),
    PerguntaPronta(
        "palavra_vaga_familia",
        "É para pedir guarda, visita ou pensão, ou já existe um processo sobre isso?",
        (NOVO, ANDAMENTO),
        _e("guarda", "visita", "visitas", "filho", "filhos", "filha", "filhas", "crianca", "criancas", "guarda do meu filho"),
        {"pedir": NOVO, "pedir guarda": NOVO, "ja existe": ANDAMENTO, "ja existe um processo": ANDAMENTO},
    ),
    PerguntaPronta(
        "palavra_vaga_companheiro",
        "Me conta um pouco mais: é sobre separação, pensão ou guarda, ou ele está te ameaçando ou agredindo?",
        (ID_VIOLENCIA_DOMESTICA, NOVO, ANDAMENTO),
        _e(
            "marido", "meu marido", "esposo", "meu esposo", "ex", "meu ex", "ex marido", "meu ex marido",
            "companheiro", "meu companheiro", "namorado", "meu namorado",
        ),
        {
            "ameacando": ID_VIOLENCIA_DOMESTICA, "esta me ameacando": ID_VIOLENCIA_DOMESTICA,
            "agredindo": ID_VIOLENCIA_DOMESTICA, "esta me agredindo": ID_VIOLENCIA_DOMESTICA,
            "me bateu": ID_VIOLENCIA_DOMESTICA, "ele me bateu": ID_VIOLENCIA_DOMESTICA,
            "separacao": NOVO, "pensao": NOVO, "guarda": NOVO,
        },
    ),
    # ── 5. Polícia e prisão ──
    PerguntaPronta(
        "palavra_vaga_policia",
        "Alguém da sua família foi preso, você precisa de proteção por violência em casa, ou é outro assunto?",
        (ID_PESSOA_PRESA, ID_VIOLENCIA_DOMESTICA, OUTROS),
        _e("policia", "delegacia", "bo", "b o", "boletim de ocorrencia", "ocorrencia", "registro de ocorrencia"),
        {"foi preso": ID_PESSOA_PRESA, "foi presa": ID_PESSOA_PRESA, "protecao": ID_VIOLENCIA_DOMESTICA, "outro assunto": OUTROS},
    ),
    PerguntaPronta(
        "familiar_sem_assunto",
        "Me conta o que aconteceu, em poucas palavras.",
        None,
        _e(
            "meu filho", "minha filha", "meu irmao", "minha irma", "meu pai", "minha mae",
            "meu neto", "minha neta", "meu sobrinho", "minha sobrinha", "meu primo", "minha prima",
        ),
    ),
    # ── 6. Saúde ──
    PerguntaPronta(
        "palavra_vaga_consulta",
        "É uma consulta médica, a consulta de um processo, ou um atendimento marcado na Defensoria?",
        (SAUDE, ANDAMENTO, AGENDAMENTOS),
        _e("consulta", "consultas", "uma consulta", "minha consulta"),
        {"medica": SAUDE, "consulta medica": SAUDE, "de um processo": ANDAMENTO, "processo": ANDAMENTO, "marcado": AGENDAMENTOS},
    ),
    PerguntaPronta(
        "palavra_vaga_exame",
        "É um exame de saúde, ou um exame de DNA?",
        (SAUDE, NOVO),
        _e("exame", "exames", "um exame"),
        {"saude": SAUDE, "de saude": SAUDE, "dna": NOVO, "de dna": NOVO},
    ),
    # ── 7. Datas e atendimento marcado ──
    PerguntaPronta(
        "palavra_vaga_data",
        "É o dia de um atendimento marcado na Defensoria, ou a data de uma audiência do seu processo?",
        (AGENDAMENTOS, ANDAMENTO),
        _e("data", "dia", "horario", "marcar", "marcado", "marcada", "qual o dia", "que dia"),
        {"atendimento": AGENDAMENTOS, "atendimento marcado": AGENDAMENTOS, "audiencia": ANDAMENTO},
    ),
    # ── 8. Documentos, casa e dinheiro ──
    PerguntaPronta(
        "palavra_vaga_documento",
        "Que documento você precisa: uma certidão (nascimento, casamento, óbito) ou um documento de um processo seu?",
        (NOVO, ANDAMENTO, OUTROS),
        _e("documento", "documentos", "certidao", "segunda via", "2 via", "2a via"),
        {"certidao": NOVO, "de um processo": ANDAMENTO, "do processo": ANDAMENTO},
    ),
    PerguntaPronta(
        "palavra_vaga_moradia",
        "Já existe um processo de despejo, ou você está sendo ameaçado de sair de casa?",
        (ANDAMENTO, NOVO),
        _e("despejo", "aluguel", "casa", "minha casa", "moradia"),
        {"ja existe": ANDAMENTO, "existe": ANDAMENTO, "ameacado": NOVO, "estou sendo ameacado": NOVO},
    ),
    PerguntaPronta(
        "palavra_vaga_beneficio",
        "É um pedido ao INSS, ou outro benefício?",
        (OUTROS, NOVO),
        _e("beneficio", "inss", "auxilio", "aposentadoria", "bpc", "loas", "bolsa familia"),
        {"inss": OUTROS, "ao inss": OUTROS},
    ),
    # ── 9. Aplicativo e canal ──
    PerguntaPronta(
        "palavra_vaga_falha",
        "O que não está funcionando: o aplicativo Defensoria RJ, ou outra coisa?",
        (APLICATIVO, OUTROS),
        _e("nao consigo", "nao funciona", "erro", "deu erro", "travou", "nao entra", "nao abre"),
        {"aplicativo": APLICATIVO, "o aplicativo": APLICATIVO, "app": APLICATIVO, "outra coisa": OUTROS},
    ),
    PerguntaPronta(
        "palavra_vaga_cadastro",
        "É o cadastro no aplicativo Defensoria RJ?",
        (APLICATIVO, NOVO),
        _e("cadastro", "meu cadastro", "fazer cadastro", "cadastrar"),
        {"sim": APLICATIVO, "s": APLICATIVO, "e": APLICATIVO, "isso": APLICATIVO},
    ),
    # ── 10. Espera e reclamação ──
    PerguntaPronta(
        "espera_ou_reclamacao",
        "Você está esperando resposta sobre um processo, sobre um atendimento marcado, ou quer fazer uma reclamação?",
        (ANDAMENTO, AGENDAMENTOS, OUTROS),
        _e(
            "ninguem me responde", "ninguem responde", "estou esperando", "to esperando", "demora", "demorando",
            "reclamacao", "quero reclamar", "fazer reclamacao",
        ),
        {"processo": ANDAMENTO, "um processo": ANDAMENTO, "atendimento marcado": AGENDAMENTOS, "reclamacao": OUTROS},
    ),
)  # fmt: skip

# Número sozinho: o CPF ou o telefone é dado pessoal e não vai para a IA; o número do processo (20 dígitos, CNJ) vira
# a pergunta entre andamento e pessoa presa.
NUMERO_SOZINHO = PerguntaPronta("numero_sozinho", "Recebi só um número. Me conta em poucas palavras o que você precisa.", None, frozenset())
NUMERO_DE_PROCESSO = PerguntaPronta(
    "numero_de_processo",
    "Esse é o número de um processo. Você quer saber como ele está, ou é o processo de uma pessoa presa?",
    (ANDAMENTO, ID_PESSOA_PRESA),
    frozenset(),
    {"saber como esta": ANDAMENTO, "como esta": ANDAMENTO, "pessoa presa": ID_PESSOA_PRESA},
)
# Só pontuação ou emoji ("?", "🙏"): a mesma pergunta do relato sem assunto.
SEM_PALAVRAS = PERGUNTAS[0]

# Resposta vaga de novo depois da pergunta pronta: uma 2ª pergunta, com exemplos. Depois dela, a IA.
SEGUNDA_PERGUNTA = PerguntaPronta(
    "segunda_pergunta",
    'Pode me contar com outras palavras? Por exemplo: "meu filho foi preso", "sofri violência em casa", '
    '"quero pedir pensão", "preciso de um remédio" ou "quero saber do meu processo".',
    None,
    frozenset(),
)

MAXIMO_DE_PALAVRAS = max(len(e.split()) for p in PERGUNTAS for e in p.expressoes)
DIGITOS_DO_PROCESSO = 20
# A partir daqui o número pode identificar a pessoa (CPF tem 11, telefone 10 a 13, RG 7 a 10): não vai para a IA.
DIGITOS_DE_DADO_PESSOAL = 7

_POR_MOTIVO = {p.motivo: p for p in (*PERGUNTAS, NUMERO_SOZINHO, NUMERO_DE_PROCESSO, SEGUNDA_PERGUNTA)}


def _so_digitos(mensagem: str) -> str | None:
    """Os dígitos, quando a mensagem é só um número (com ponto, traço, barra, parênteses ou espaços)."""
    expressao = expressao_normalizada(mensagem)
    if not expressao or not all(p.isdigit() for p in expressao.split()):
        return None
    return expressao.replace(" ", "")


def e_numero_pessoal(mensagem: object) -> bool:
    """A mensagem é só um número que pode identificar a pessoa (CPF, telefone, RG). Não vai para a IA."""
    if not isinstance(mensagem, str):
        return False
    digitos = _so_digitos(mensagem)
    return digitos is not None and len(digitos) >= DIGITOS_DE_DADO_PESSOAL and len(digitos) != DIGITOS_DO_PROCESSO


def pergunta_para_relato_vago(mensagem: object) -> PerguntaPronta | None:
    """A pergunta pronta para o relato, ou None para seguir (atalho, IA)."""
    if not isinstance(mensagem, str) or not mensagem.strip():
        return None  # vazio: a rota já trata (#303)
    digitos = _so_digitos(mensagem)
    if digitos is not None:
        return NUMERO_DE_PROCESSO if len(digitos) == DIGITOS_DO_PROCESSO else NUMERO_SOZINHO
    expressao = expressao_normalizada(mensagem)
    if not expressao:
        return SEM_PALAVRAS
    if len(expressao.split()) > MAXIMO_DE_PALAVRAS:
        return None
    for pergunta in PERGUNTAS:
        if expressao in pergunta.expressoes:
            return pergunta
    return None


def por_motivo(motivo: object) -> PerguntaPronta | None:
    return _POR_MOTIVO.get(motivo) if isinstance(motivo, str) else None


def destino_da_resposta(motivo: object, resposta: object) -> str | None:
    """O destino que uma resposta curta à pergunta pronta já diz ("caso novo" → processo novo), sem IA."""
    pergunta = por_motivo(motivo)
    if pergunta is None or not isinstance(resposta, str):
        return None
    return pergunta.respostas.get(expressao_normalizada(resposta))
