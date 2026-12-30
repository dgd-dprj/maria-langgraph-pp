"""Fluxo de pessoa presa (develop: `fluxos/pessoaPresa/graph.ts`).

Perguntas: relato livre (só com `EXTRACAO_LIVRE_IA`), processo, número, RG (até
3 tentativas no Verde e até 3 recusas pelo formato, #394), confirmação do nome da pessoa presa e parentesco (classificado
por IA). Vindo do orquestrador, identifica quem pede (`identificar_assistido`)
e cadastra quem não foi encontrado (`cadastro_pessoa`).

Reproduzido de develop, com issues abertas para depois da migração:
- `pedirConfirmaNome` mostrava o nome do apenado a partir do RG digitado (#236);
  desde a #393, mostra o nome mascarado (primeiro nome e iniciais);
- a lista de parentescos difere da do SIPEN (#212); desde 2026-11-12, o valor da IA fora da lista vira "Outro";
- `situacao` ou `regime` com `null` do Verde lançam TypeError no
  `concluir`, como o `null.toUpperCase()` de develop (spec 05, 3.2).

Regra de `undefined` × `null` (spec 05, tabela 0.2): `temProcesso`,
`numeroProcesso` e `parentesco` são guardados pela presença da chave; `rg` é
conflito, decidido como divergência aceita (`None` é o undefined de develop).
Desde a #759, o que a extração livre devolve é conferido antes (`conferir_extracao`): o `null` do modelo nesses campos
não pula a pergunta. O `null` que vem da Tykhe (`dadosConhecidos`) segue a tabela 0.2.
"""

from __future__ import annotations

import asyncio
import os
import re
import time
import unicodedata
from collections.abc import Mapping
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from maria.fluxos._fabrica import FabricaGrafo, GrafoCompilado
from maria.fluxos.pessoa_presa.api import (
    MENSAGEM_FALHA_CADASTRO,
    MENSAGEM_HANDOFF_ORIGEM_NAO_SUPORTADA,
    MENSAGEM_HANDOFF_PROCESSO_NAO_LOCALIZADO,
    MENSAGEM_HANDOFF_RG_DESCONHECIDO,
    MENSAGEM_HANDOFF_SEM_NUMERO_PROCESSO,
)
from maria.fluxos.pessoa_presa.state import PessoaPresaState
from maria.ia.ajuste_qwen import SUFIXO_PARENTESCO, com_ajuste_qwen
from maria.ia.classificar import classificar_entre_opcoes
from maria.ia.extrair import extrair_campos_livre
from maria.ia.reescrever import preparar_pergunta
from maria.integracoes.verde import STATUS_PROCESSO_NAO_LOCALIZADO, consultar_apenado_por_rg, consultar_casos_pessoa
from maria.integracoes.verde import consultar_processo_com_status as consultar_processo_verde
from maria.shared import _js
from maria.shared.andamento_processo import montar_texto_andamento
from maria.shared.contexto import contexto_atual
from maria.shared.cpf import cpf_valido
from maria.shared.logger import logger
from maria.shared.parentesco import PEDEM_PERGUNTA, ler_resposta_parentesco, parentesco_pela_resposta, pergunta_curta
from maria.shared.respostas import normalizar_resposta, resposta_afirma_ter_processo, resposta_eh_sim
from maria.subgrafos.cadastro_pessoa.graph import grafo as subgrafo_cadastro_pessoa
from maria.subgrafos.identificar_assistido.graph import grafo as subgrafo_identificar_assistido

# Só processos de execução penal no SEEU, por enquanto. Igualdade estrita,
# sensível a caixa, como em develop.
ORIGEM_PROCESSO_SUPORTADA = "SEEU"

SITUACOES_PERMITIDAS = frozenset(
    {
        "ATIVO",
        "RESDOM",
        "TRABALHO EXTRAMURO",
        "BAIXA HOSPITALAR",
        "VPF",
        "VPF/TRABALHO EXTRAMURO",
        "VPF/ATIVIDADE EDUCACIONAL",
        "ABERTO/DOMICÍLIO COVID-19",
    }
)
# #561 (decisão do Felipe, 2026-11-26): o tipo de preso não decide mais; só situação e regime.
REGIMES_PERMITIDOS = frozenset({"FECHADO", "SEMIABERTO"})

TEXTO_LIVRE = (
    "Pode me contar a situação com suas palavras? Se já souber, pode falar o número do processo, "
    "o RG da pessoa presa e seu parentesco com ela — tudo de uma vez."
)
TEXTO_TEM_PROCESSO = "Você tem o número do processo da pessoa que está presa?"
TEXTO_NUMERO_PROCESSO = "Qual o número do processo? Informe apenas os números."
# #475 (decisão da Nicole, 2026-11-12): a pergunta mostra os dois formatos que a Maria aceita desde o #343. O exemplo
# é fictício.
TEXTO_RG = "Qual o RG da pessoa presa? Pode escrever só os números ou com pontos e traço. Exemplo: 123456789 ou 12.345.678-9."
# #394 (decisão da Nicole, 2026-11-12): na 3ª recusa pelo formato, a conversa vai para o atendimento humano, com
# `motivoHandoff: rg_formato_invalido`. A mensagem de recusa diz a tentativa e dá um exemplo fictício.
LIMITE_RECUSAS_RG_FORMATO = 3
# #538: "não sei" ou "não tenho" na pergunta do RG, sem nenhum número, não conta como recusa pelo formato e vai para o
# atendimento humano com `motivoHandoff: rg_desconhecido`.
# - Decisão da Nicole, 2026-12-21 (no teste da #538, revendo a de 18/11): quem diz que **não tem** o RG ("não tenho",
#   "perdi", "ficou na delegacia", "tá com ele") vai na hora, sem a Maria perguntar de novo o que a pessoa já respondeu.
# - Quem diz que **não sabe** ("não sei", "não lembro") recebe uma vez a explicação de onde achar o RG, porque ainda pode
#   achar o número; na 2ª vez (ou se pedir o atendimento), vai para o atendimento humano.
LIMITE_RG_DESCONHECIDO = 2
TEXTO_RG_DESCONHECIDO = (
    "Tudo bem. O RG fica na carteira de identidade da pessoa presa; se alguém da família tiver uma cópia, o número está "
    "nela. Se você não tiver o documento agora, me diga que eu passo sua conversa para o atendimento humano."
)
# Sem IA, conferidas sem acento, em minúsculas e sem pontuação. Só vale para resposta sem nenhum dígito: "não sei se é
# esse: 123456789" continua indo ao Verde.
_NAO = r"(?:nao|n|nem|num|nn)"
# "não tenho certeza", "não tem problema" e "não, tenho sim" não dizem que a pessoa não tem o RG (revisão do PR).
_RG_NAO_TEM = re.compile(
    r"\b(?:"
    rf"{_NAO} (?:tenho|temos|tem)(?! (?:certeza|problema|sim)\b)|{_NAO} (?:possuo|acho|achei|encontro|encontrei)"
    r"|tenho nao|tem nao|perd(?:i|eu|emos|eram|ido|ida)|extraviad[oa]|roubad[oa]|roubaram|delegacia|apreendid[oa]s?"
    r"|levaram|(?:ta|esta|ficou|fica) com (?:ele|ela|a policia|o advogado|a advogada)"
    r"|sem (?:o |a )?(?:rg|documento|documentos|identidade)"
    r")\b"
)
_RG_NAO_SABE = re.compile(
    r"\b(?:"
    rf"{_NAO} (?:sei|sabe|sabemos|lembro|me lembro|lembramos|recordo|faco ideia|conheco|tenho certeza)"
    r"|sei (?:nao|la)|nem ideia|desconheco|esqueci"
    r")\b"
)
# Quem ainda vai procurar ("não encontrei ainda, vou procurar") não perdeu o RG: recebe a explicação, como o "não sei".
_VAI_PROCURAR = re.compile(r"\b(?:ainda|vou (?:procurar|ver|pegar|buscar|perguntar|pedir|achar))\b")
# Um "não" seco na pergunta do RG é "não sei" ou "não tenho": a explicação na 1ª vez, sem a recusa pelo formato.
_NAO_SECO = frozenset({"nao", "n", "nn", "nao nao"})
# Depois da 1ª vez, a mensagem diz "me diga que eu passo sua conversa para o atendimento humano": um pedido explícito,
# ou um "sim" curto, vai para o atendimento humano. "Vou falar com a família" ou "minha mãe passa o número depois" não
# são pedido (revisão do PR): só com atendente, humano ou um verbo de passar a conversa.
_PEDE_ATENDIMENTO = re.compile(
    r"\b(?:atendente|humano|humana|atendimento humano"
    r"|falar com (?:um |uma |o |a )?(?:atendente|humano|humana|pessoa|alguem)"
    r"|(?:pode|podem|pode me|me|pode sim) (?:passar|transferir|encaminhar)"
    r"|(?:passa|passar|transfere|transferir|encaminha|encaminhar) (?:a conversa|pro|pra|para o|para a|para um|para uma))\b"
)
_SIM_CURTO = frozenset(
    {"sim", "s", "pode", "pode sim", "sim pode", "ok", "quero", "por favor", "sim por favor", "pode ser", "isso", "true"}
)
# #624: o número do processo tem 20 dígitos (padrão CNJ). Se não fechar, a Maria pergunta uma vez de novo, sem consultar o
# Verde; na 2ª vez o número segue como digitado e o Verde decide (o fallback é o atendimento humano).
LIMITE_DIGITOS_PROCESSO = 20
LIMITE_RECUSAS_PROCESSO_FORMATO = 2
TEXTO_PROCESSO_INVALIDO = (
    "Não consegui ler esse número de processo. Ele tem 20 números, como 0000000-00.0000.0.00.0000 (os pontos e o traço "
    "são opcionais). Pode conferir e enviar de novo?"
)
TEXTO_PARENTESCO = "Qual seu parentesco com a pessoa presa?"

PARENTESCOS_PERMITIDOS = [
    "Mãe",
    "Pai",
    # #212 (decisão da Nicole, 2026-11-13): "Irmão(a)" virou dois valores. Valor novo para a Tykhe: só vai para a
    # produção depois de ela confirmar a conversão (#479).
    "Irmão",
    "Irmã",
    "Esposo(a)",
    "Ex-esposo(a)",
    "Companheiro(a)",
    "Filho(a)",
    "Amigo(a)",
    "Primo(a)",
    "Tio(a)",
    "Sobrinho(a)",
    "Avô/Avó",
    "Cunhado(a)",
    "Sogro(a)",
    # #438 (decisão da Nicole, 2026-11-06): "meu avô foi preso" também é parentesco.
    "Neto(a)",
    # #212 (decisão da Nicole, 2026-11-13): quem é casado com o filho ou a filha da pessoa presa. Antes era "Outro",
    # e o Qwen lia como "Sogro(a)". Valor novo para a Tykhe: só vai para a produção depois de ela confirmar (#479).
    "Genro/Nora",
    "Outro",
]

# O prompt de sempre (o do Haiku da produção). Com o Qwen, entram as regras de `SUFIXO_PARENTESCO` (#212).
SISTEMA_PARENTESCO = f"""Você classifica o parentesco de quem busca informação sobre uma pessoa presa, na Defensoria Pública do RJ, a partir de um relato livre.
Parentescos possíveis: {", ".join(PARENTESCOS_PERMITIDOS)}.
Regras: escolha o que melhor descreve a relação, mesmo que o relato seja indireto (ex: "fui casada com ele mas já nos divorciamos" → "Ex-esposo(a)"). Se não bater com confiança em nenhum, responda "nenhum"."""  # noqa: E501

Atualizacao = dict[str, Any]

# `/^EM\s+/` de JS: o `\s` de lá é Unicode e inclui U+FEFF, mas não `\x1c` a
# `\x1f`, ao contrário do `\s` do Python.
_PREFIXO_EM = re.compile(f"^EM{_js.CLASSE_ESPACO_JS}+")
# `/^\d+$/` de JS: só 0-9 ASCII, com casamento completo (`fullmatch`, e não o
# `$` do Python, que aceita um `\n` final).
_SO_DIGITOS_ASCII = re.compile(r"[0-9]+")
# #343: o RG como aparece no documento ("12.345.678-9"). Ponto, traço (também
# os do celular: ‐ ‑ – —) e espaços em qualquer posição saem antes de conferir
# e de consultar o Verde.
# #624: o que não é dígito 0-9 ASCII, para contar os 20 dígitos do número do processo.
_NAO_DIGITO_ASCII = re.compile(r"[^0-9]")
_PONTUACAO_RG = re.compile(f"[.\\-‐‑–—]|{_js.CLASSE_ESPACO_JS}")


def _ler(state: PessoaPresaState, canal: str) -> Any:
    """`state.<canal>` de develop: AUSENTE se o canal nunca foi escrito."""
    return state.get(canal, _js.AUSENTE)


def _to_upper_case(valor: Any, nome: str) -> str:
    """`valor.toUpperCase()` de JS: lança TypeError com null e com não string."""
    if isinstance(valor, str):
        return valor.upper()
    if valor is None:
        raise TypeError("Cannot read properties of null (reading 'toUpperCase')")
    raise TypeError(f"{nome}.toUpperCase is not a function")


def normalizar_situacao(situacao: Any) -> str:
    """O Verde devolve "EM VPF/TRABALHO EXTRAMURO"; a lista usa "VPF/TRABALHO EXTRAMURO"."""
    partes = _to_upper_case(situacao, "situacao").split("/")
    return "/".join(_PREFIXO_EM.sub("", _js.trim_js(parte), count=1) for parte in partes)


def dados_apenado_atendidos(state: PessoaPresaState) -> bool:
    # `const { situacao, regime } = state.dadosApenado ?? {}`. O `tipoPreso` saiu da regra na #561.
    dados = _js.coalesce(_ler(state, "dadosApenado"), {})
    situacao = _js.prop(dados, "situacao")
    regime = _js.prop(dados, "regime")
    if situacao is _js.AUSENTE or regime is _js.AUSENTE:
        return False
    # `&&` com curto-circuito: só o primeiro null encontrado lança.
    return normalizar_situacao(situacao) in SITUACOES_PERMITIDAS and _to_upper_case(regime, "regime") in REGIMES_PERMITIDOS


def _criterio_nao_atendido(dados: Any) -> tuple[str, bool] | None:
    """O 1º critério da #57 que barrou, na ordem do `concluir`, e se foi por falta do dado. None se todos batem."""
    for campo in ("situacao", "regime"):
        valor = _js.prop(dados, campo) if _js.verdadeiro(dados) else _js.AUSENTE
        if valor is _js.AUSENTE or not isinstance(valor, str):
            return campo, True
        if campo == "situacao" and normalizar_situacao(valor) not in SITUACOES_PERMITIDAS:
            return campo, False
        if campo == "regime" and valor.upper() not in REGIMES_PERMITIDOS:
            return campo, False
    return None


# #683: a categoria do órgão julgador, para medir de que tipo são os processos que não são do SEEU. Nunca o nome do
# órgão no log: só a categoria. A ordem importa ("Juizado de Violência Doméstica" é violência doméstica; "Câmara
# Criminal" é segundo grau).
_CATEGORIAS_DO_ORGAO: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("execucao_penal", ("EXECUC",)),
    ("violencia_domestica", ("VIOLENCIA DOMESTICA", "VIOLENCIA CONTRA A MULHER")),
    ("infancia_juventude", ("INFANCIA", "JUVENTUDE")),
    ("segundo_grau", ("CAMARA", "TURMA", "SECAO", "ORGAO ESPECIAL", "DESEMBARG")),
    ("juizado", ("JUIZADO",)),
    ("criminal", ("CRIMINAL", "CRIME", "JURI", "CUSTODIA")),
)


def categoria_do_orgao(nome: object) -> str | None:
    """`execucao_penal`, `violencia_domestica`, `infancia_juventude`, `segundo_grau`, `juizado`, `criminal` ou `outro`;
    None sem o nome. Sem acento e em maiúsculas antes de comparar."""
    if not isinstance(nome, str) or not nome.strip():
        return None
    texto = unicodedata.normalize("NFKD", nome).encode("ascii", "ignore").decode().upper()
    for categoria, trechos in _CATEGORIAS_DO_ORGAO:
        if any(trecho in texto for trecho in trechos):
            return categoria
    return "outro"


def _campos_do_processo(processo: Mapping[str, Any]) -> dict[str, Any]:
    """#683: de que tipo é o processo localizado, sem dado pessoal: a instância, a categoria do órgão e se há andamento."""
    campos: dict[str, Any] = {}
    instancia = processo.get("instancia")
    if isinstance(instancia, int) and not isinstance(instancia, bool) and 0 < instancia < 10:
        campos["instanciaProcesso"] = instancia
    categoria = categoria_do_orgao(processo.get("nomeOrgaoJulgador"))
    if categoria is not None:
        campos["tipoOrgaoJulgador"] = categoria
    movimentos = processo.get("movimentos")
    if isinstance(movimentos, list):
        campos["temMovimentos"] = bool(movimentos)
    return campos


def campos_de_log_do_fim(values: Mapping[str, Any]) -> dict[str, Any]:
    """#457: o porquê de cada atendimento humano, no `atendimento_finalizado`, só quando se aplica e **sem dado pessoal**:
    nunca o número do processo, o RG, o nome, a situação ou o regime, só o nome do critério.

    - `origem_outro_sistema` e `processo_nao_localizado` (#624; antes, `origem_processo_nao_suportada`):
      `processoLocalizado` e, quando o Verde achou, `origemProcesso` (o sistema de origem, como "PJe"); quando não
      achou, `statusVerdeProcesso` (400, 404 ou 422).
    - `dados_pessoa_nao_atendidos`: `criterioNaoAtendido` (`situacao` ou `regime`, o 1º que barrou) e
      `criterioSemDado` (o Verde não mandou esse campo).
    - `rg_nao_encontrado`: `digitosRg`, quantos dígitos tinha o último RG consultado.

    #683 (medir antes de decidir sobre PJe e DCP; só log, nada muda no desfecho):
    - com o processo localizado, em qualquer desfecho: `instanciaProcesso`, `tipoOrgaoJulgador` (só a categoria, nunca
      o nome do órgão) e `temMovimentos`;
    - em `origem_outro_sistema`: `passariaSituacaoRegime`, as regras da #57 aplicadas aos dados que já estão na
      conversa, e, quando não passaria, `criterioNaoAtendido` e `criterioSemDado`."""
    motivo = values.get("motivoHandoff")
    campos: dict[str, Any] = {}
    processo = values.get("dadosProcesso")
    if isinstance(processo, Mapping) and _js.verdadeiro(processo.get("encontrado")):
        campos.update(_campos_do_processo(processo))
    if motivo in ("origem_outro_sistema", "processo_nao_localizado"):
        localizado = isinstance(processo, Mapping) and _js.verdadeiro(processo.get("encontrado"))
        campos["processoLocalizado"] = localizado
        origem = processo.get("origem") if isinstance(processo, Mapping) else None
        if localizado and isinstance(origem, str):
            campos["origemProcesso"] = origem
        status = values.get("statusConsultaProcesso")
        if not localizado and isinstance(status, int):
            campos["statusVerdeProcesso"] = status
        if motivo == "origem_outro_sistema" and localizado:
            criterio = _criterio_nao_atendido(values.get("dadosApenado"))
            campos["passariaSituacaoRegime"] = criterio is None
            if criterio is not None:
                campos["criterioNaoAtendido"], campos["criterioSemDado"] = criterio
    elif motivo == "dados_pessoa_nao_atendidos":
        criterio = _criterio_nao_atendido(values.get("dadosApenado"))
        if criterio is not None:
            campos["criterioNaoAtendido"], campos["criterioSemDado"] = criterio
    elif motivo == "rg_nao_encontrado":
        rg = values.get("rg")
        if isinstance(rg, str):
            campos["digitosRg"] = sum(c in "0123456789" for c in limpar_rg(rg))
    return campos


def extracao_livre_habilitada() -> bool:
    # Lida a cada chamada, como em develop.
    return os.environ.get("EXTRACAO_LIVRE_IA") == "true"


def limpar_rg(rg: str) -> str:
    """Só os dígitos que vão para o Verde: sem ponto, traço e espaços (#343)."""
    return _PONTUACAO_RG.sub("", rg)


def rg_formato_valido(rg: Any) -> bool:
    """Só dígitos 0-9 depois de `limpar_rg` (#343). Develop recusava tudo o que
    não fosse só dígitos (`z.string().trim().regex(/^\\d+$/)`), e o RG com ponto
    e traço caía num laço de recusas."""
    return isinstance(rg, str) and _SO_DIGITOS_ASCII.fullmatch(limpar_rg(rg)) is not None


def formatar_numero_cnj(numero: Any) -> str | None:
    """#624: o número do processo no formato CNJ (`NNNNNNN-DD.AAAA.J.TR.OOOO`) que o Verde espera, a partir do que a
    pessoa digitou (só dígitos, com pontos, traços ou espaços). `None` quando não fecham 20 dígitos."""
    if not isinstance(numero, str):
        return None
    digitos = _NAO_DIGITO_ASCII.sub("", numero)
    if len(digitos) != LIMITE_DIGITOS_PROCESSO:
        return None
    return f"{digitos[:7]}-{digitos[7:9]}.{digitos[9:13]}.{digitos[13]}.{digitos[14:16]}.{digitos[16:]}"


def rg_veio_da_extracao(state: PessoaPresaState) -> bool:
    # `state.rg !== undefined`. Conflito da tabela 0.2: None é o undefined
    # gravado por `prepararPerguntaRgInvalido`, e um `rg: null` da Tykhe também
    # pergunta (divergência aceita, MIGRACAO.md).
    return state.get("rg") is not None and _js.coalesce(state.get("tentativasRg"), 0) == 0


def texto_rg_invalido(recusa: int) -> str:
    """#394: a mensagem de recusa do RG pelo formato, com a tentativa e um exemplo fictício."""
    return (
        f"Não consegui ler esse RG (tentativa {recusa} de {LIMITE_RECUSAS_RG_FORMATO}). "
        "Escreva só os números do RG da pessoa presa, sem letras. Por exemplo: 123456789."
    )


def texto_rg_parece_cpf(recusa: int) -> str:
    """#497: a pessoa escreveu um CPF na pergunta do RG. A Maria não consulta o Verde e conta como recusa pelo formato."""
    return (
        "Esse número parece um CPF. Preciso do RG da pessoa presa: o número da identidade dela "
        f"(tentativa {recusa} de {LIMITE_RECUSAS_RG_FORMATO}). Pode escrever só os números ou com pontos e traço."
    )


def texto_tentar_novamente(state: PessoaPresaState) -> str:
    tentativa = _js.coalesce(state.get("tentativasRg"), 1)
    return f"Não encontrei ninguém com esse RG (tentativa {_js.texto_template(tentativa)} de 3). Quer tentar de novo?"


def texto_confirma_nome(state: PessoaPresaState) -> str:
    nome = _js.coalesce(_js.opt(_ler(state, "dadosApenado"), "nome"), "essa pessoa")
    # #551 (pedido do Ícaro, 2026-11-25): a confirmação do RG mostra o nome completo; desfaz o item 2 da #393.
    # A confirmação do CPF do assistido (subgrafo identificar_assistido) continua mascarada.
    return f"Confirma que a pessoa presa é {_js.texto_template(nome)}?"


def _parentesco_da_extracao(valor: Any, *, permitir_outro: bool = False) -> tuple[str | None, str | None]:
    """O parentesco que a extração devolveu, pelas regras da pergunta do parentesco (#212): o valor da lista, ou o que as
    palavras reconhecem ("esposa" vira "Esposo(a)"). Devolve o valor e, quando não passa, o motivo.

    `permitir_outro` (#764): quando o valor vem da Tykhe em `dadosConhecidos`, "Outro" é um valor que a própria Maria pode
    ter mandado em `assuntosPendentes`, então vale (decisão D1 da Nicole, 2026-12-28). Na extração livre da IA (o padrão)
    "Outro" quer dizer "não soube", e a Maria pergunta."""
    if not isinstance(valor, str):
        return None, "tipo_errado"
    # "Outro" escrito pela IA quer dizer que ela não soube: a Maria pergunta. "Vizinho" ou "namorada", que as palavras
    # leem como "Outro", valem, como na pergunta do parentesco. Da Tykhe (#764), "Outro" é um valor da própria Maria.
    if valor.strip() == "Outro":
        return ("Outro", None) if permitir_outro else (None, "fora_da_lista")
    if valor.strip() in PARENTESCOS_PERMITIDOS:
        return valor.strip(), None
    # "meu filho" pede a pergunta curta (mãe ou pai), que é a própria pergunta do parentesco: não pula.
    lido = parentesco_pela_resposta(valor)
    if lido in PARENTESCOS_PERMITIDOS:
        return lido, None
    return None, "fora_da_lista"


def conferir_extracao(extraido: Mapping[str, Any]) -> Atualizacao:
    """#759: o que a extração livre grava na conversa. A IA não grava valor que a Maria não aceitaria da pessoa:
    - o parentesco passa pelas regras da pergunta do parentesco, e o que não passa faz a Maria perguntar;
    - o `temProcesso` só pula a pergunta quando é booleano. O texto "false" contaria como verdadeiro (`_js.verdadeiro`), e
      a Maria pediria o número de quem disse que não tem processo;
    - o RG e o número do processo só são gravados quando são texto com algo escrito. Um `null` no número pularia a
      pergunta e consultaria o Verde com o número vazio. O formato deles é conferido depois, como na resposta digitada;
    - #787: e só com algum dígito. O guardrail da conta (#767) troca o RG por `{rg}` e o processo por `{processo-cnj}`
      antes de o texto chegar ao modelo, e a IA devolve o marcador. Gravado, ele seria recusado pelo formato, e a Maria
      diria "não consegui ler esse RG" a quem não digitou nada, gastando uma das recusas.
    Cada campo descartado vai ao log com o motivo, nunca com o valor nem o relato."""
    atualizacao: Atualizacao = {}
    for campo in ("temProcesso", "numeroProcesso", "rg", "parentesco"):
        if campo not in extraido:
            continue
        valor, descarte = extraido[campo], None
        if campo == "temProcesso" and not isinstance(valor, bool):
            descarte = "tipo_errado"
        elif campo in ("numeroProcesso", "rg") and not (isinstance(valor, str) and valor.strip()):
            descarte = "tipo_errado"
        elif campo in ("numeroProcesso", "rg") and not any(c in "0123456789" for c in valor):
            descarte = "sem_digito"
        elif campo == "parentesco":
            valor, descarte = _parentesco_da_extracao(valor)
        if descarte is not None:
            logger.warn(
                "[pessoa-presa] valor da extração livre descartado; a Maria pergunta",
                **contexto_atual(),
                evento="extracao_descartada",
                campo=campo,
                motivo=descarte,
            )
            continue
        atualizacao[campo] = valor
    return atualizacao


def conferir_parentesco_conhecido(dados: Any, log: Any, origem: str) -> Any:
    """#764: o `parentesco` de `dadosConhecidos` (Tykhe) passa pela regra do #759 antes de virar estado do fluxo.

    O que a Maria repassou em `assuntosPendentes` (#442) está na lista e continua pulando a pergunta; "esposa", "amigo" etc.
    são lidos pelas palavras e também pulam; "Outro" vale (D1). O que não passa (fora da lista, tipo errado, `null` — D2)
    é retirado, e a Maria pergunta, como faria sem o dado. Sem a conferência aqui, o `if "parentesco" in state` dos nós
    pularia a pergunta e o valor sairia em `metadados.parentesco`. O log leva só o motivo, nunca o valor.

    `log` é o logger da requisição (`LogRequisicao`); só o `warn` é usado. O que não é dicionário volta igual."""
    if not isinstance(dados, dict) or "parentesco" not in dados:
        return dados
    valor, descarte = _parentesco_da_extracao(dados["parentesco"], permitir_outro=True)
    if descarte is None:
        return {**dados, "parentesco": valor}
    log.warn(
        "dadosConhecidos.parentesco fora do contrato: retirado, a Maria pergunta",
        evento="parentesco_conhecido_descartado",
        motivo=descarte,  # "fora_da_lista" ou "tipo_errado", nunca o valor
        origem=origem,
    )
    return {campo: v for campo, v in dados.items() if campo != "parentesco"}


async def preparar_pergunta_livre(state: PessoaPresaState) -> Atualizacao:
    return dict(await preparar_pergunta("relatoLivre", TEXTO_LIVRE))


async def pedir_livre(state: PessoaPresaState) -> Atualizacao:
    resposta: str = interrupt({"pergunta": _js.coalesce(state.get("perguntaAtualTexto"), TEXTO_LIVRE), "tipo": "texto"})
    extraido = await extrair_campos_livre(resposta)
    # `...(extraido.x !== undefined ? { x } : {})` em develop, que gravava o que viesse, até o null. Desde a #759, o
    # parentesco e o `temProcesso` são conferidos antes (`conferir_extracao`).
    atualizacao = conferir_extracao(extraido)
    atualizacao["tokensGastos"] = {
        "input": _js.coalesce(extraido.get("tokensEntrada"), 0),
        "output": _js.coalesce(extraido.get("tokensSaida"), 0),
        "total": _js.coalesce(extraido.get("tokensTotal"), 0),
    }
    return atualizacao


def roteamento_inicial(state: PessoaPresaState) -> str:
    return "comExtracao" if extracao_livre_habilitada() else "semExtracao"


# Bypass das perguntas: `state.x !== undefined` em develop. Nenhum destes
# canais recebe undefined em develop, então o undefined é a chave ausente, e
# um null (Tykhe ou modelo) também pula a pergunta (tabela 0.2). Desde a #759, o
# null do modelo no `temProcesso` e no parentesco não chega aqui: a Maria pergunta.


async def preparar_pergunta_tem_processo(state: PessoaPresaState) -> Atualizacao:
    if "temProcesso" in state:
        return {}
    return dict(await preparar_pergunta("temProcesso", TEXTO_TEM_PROCESSO))


async def pedir_tem_processo(state: PessoaPresaState) -> Atualizacao:
    if "temProcesso" in state:
        return {}
    resposta: str = interrupt(
        {"pergunta": _js.coalesce(state.get("perguntaAtualTexto"), TEXTO_TEM_PROCESSO), "tipo": "sim_nao", "opcoes": ["Sim", "Não"]}
    )
    # Quem já sabe o número costuma digitá-lo direto em vez de "sim" (#753); como a violência doméstica já faz.
    # Com o número presente, as perguntas do número têm bypass e a Maria vai direto consultar.
    if formatar_numero_cnj(resposta) is not None:
        return {"temProcesso": True, "numeroProcesso": resposta}
    # Vale só para esta pergunta: "sim, tenho", "tenho", "claro"... contam como sim (#753).
    return {"temProcesso": resposta_afirma_ter_processo(resposta)}


async def preparar_pergunta_numero_processo(state: PessoaPresaState) -> Atualizacao:
    if "numeroProcesso" in state:
        return {}
    return dict(await preparar_pergunta("numeroProcesso", TEXTO_NUMERO_PROCESSO))


def _repergunta_numero_processo(state: PessoaPresaState) -> bool:
    """#624: o número foi recusado pelo formato e limpo; pergunta de novo, sem o bypass de `numeroProcesso` presente."""
    return _js.coalesce(state.get("recusasProcessoFormato"), 0) > 0 and state.get("numeroProcesso") is None


async def normalizar_numero_processo(state: PessoaPresaState) -> Atualizacao:
    """#624: o Verde recusa com 400 o número que não está no formato CNJ, e a Maria pede "apenas os números". Com 20
    dígitos, o número vai ao Verde formatado. Sem eles, conta a recusa (o log leva só quantos dígitos, nunca o número)."""
    numero = state.get("numeroProcesso")
    if not isinstance(numero, str):
        return {}
    formatado = formatar_numero_cnj(numero)
    if formatado is not None:
        return {"numeroProcesso": formatado}
    recusas = _js.coalesce(state.get("recusasProcessoFormato"), 0) + 1
    logger.info(
        "Número de processo recusado pelo formato",
        **contexto_atual(),
        evento="processo_recusado_formato",
        recusa=recusas,
        digitos=len(_NAO_DIGITO_ASCII.sub("", numero)),
    )
    return {"recusasProcessoFormato": recusas}


def depois_de_normalizar_numero_processo(state: PessoaPresaState) -> str:
    recusas = _js.coalesce(state.get("recusasProcessoFormato"), 0)
    numero = state.get("numeroProcesso")
    if not isinstance(numero, str) or formatar_numero_cnj(numero) is not None:
        return "consultar"
    return "consultar" if recusas >= LIMITE_RECUSAS_PROCESSO_FORMATO else "perguntarDeNovo"


async def preparar_pergunta_processo_invalido(state: PessoaPresaState) -> Atualizacao:
    preparado = await preparar_pergunta("processoInvalido", TEXTO_PROCESSO_INVALIDO)
    # Limpa o número recusado para o `pedirNumeroProcesso` perguntar de novo (como o RG).
    return {**preparado, "numeroProcesso": None}


async def pedir_numero_processo(state: PessoaPresaState) -> Atualizacao:
    if "numeroProcesso" in state and not _repergunta_numero_processo(state):
        return {}
    resposta: str = interrupt({"pergunta": _js.coalesce(state.get("perguntaAtualTexto"), TEXTO_NUMERO_PROCESSO), "tipo": "texto"})
    return {"numeroProcesso": resposta}


# #484: a consulta de processo no Verde leva uns 10 s (medido na homologação em 2026-11-27) e a Tykhe desiste de uma
# resposta em cerca de 11 s e repete a mensagem. Por isso a consulta roda em segundo plano, enquanto a Maria já pergunta o
# RG, e o resultado só é esperado no `concluir`, que é onde ele é usado. A tarefa fica em memória, por conversa; se ela
# se perdeu (a conversa continuou em outro processo, ou houve reinício), o `concluir` consulta na hora, como antes.
PRAZO_ESPERA_PROCESSO_S = 20.0
PRAZO_ANDAMENTO_PROCESSO_S = 6.0
RETENCAO_CONSULTA_PROCESSO_S = 600.0
_ResultadoProcesso = tuple[Any, int | None]
_consultas_processo: dict[str, tuple[asyncio.Task[_ResultadoProcesso], float]] = {}


async def _consultar_processo_sem_lancar(numero: str) -> _ResultadoProcesso:
    """A consulta que roda em segundo plano nunca lança: qualquer erro vira "não encontrado", e o `concluir` encaminha
    ao atendimento humano, como na consulta de antes."""
    try:
        return await consultar_processo_verde(numero)
    except Exception as erro:
        logger.error("[pessoa-presa] consulta do processo falhou", **contexto_atual(), err=erro, evento="processo_consulta_erro")
        return {"encontrado": False}, None


def _esquecer_consultas_antigas() -> None:
    limite = time.monotonic() - RETENCAO_CONSULTA_PROCESSO_S
    for chave in [c for c, (tarefa, criada) in _consultas_processo.items() if criada < limite and tarefa.done()]:
        del _consultas_processo[chave]


async def consultar_processo(state: PessoaPresaState) -> Atualizacao:
    # Sem contagem de tentativas: o processo não tem retry neste fluxo. Não espera o Verde: o resultado entra no estado
    # no `concluir` (#484).
    chat_id = contexto_atual().get("chatId")
    if not isinstance(chat_id, str):
        # Sem conversa identificada (não acontece pela API): consulta na hora, como antes.
        dados, status = await consultar_processo_verde(_js.coalesce(state.get("numeroProcesso"), ""))
        return {"dadosProcesso": dados, "statusConsultaProcesso": status}
    _esquecer_consultas_antigas()
    tarefa = asyncio.create_task(_consultar_processo_sem_lancar(_js.coalesce(state.get("numeroProcesso"), "")))
    _consultas_processo[chat_id] = (tarefa, time.monotonic())
    # #733: espera pouco pelo Verde para mostrar o andamento logo depois do número. Se não terminar, segue em segundo
    # plano como na #484 e o andamento não é mostrado.
    feitas, _ = await asyncio.wait({tarefa}, timeout=PRAZO_ANDAMENTO_PROCESSO_S)
    if tarefa not in feitas:
        return {}
    # A tarefa fica guardada: o `concluir` usa o resultado dela, como na #484.
    return {"andamentoProcesso": montar_texto_andamento(tarefa.result()[0], state.get("numeroProcesso"))}


async def _resultado_da_consulta_de_processo(state: PessoaPresaState) -> _ResultadoProcesso:
    """O `dadosProcesso` e o status da consulta: do estado (consulta feita na hora), da tarefa em segundo plano (#484) ou,
    se ela se perdeu, de uma consulta nova. Sem número de processo, não consulta (o `concluir` segue como antes)."""
    if "dadosProcesso" in state:
        return state.get("dadosProcesso"), state.get("statusConsultaProcesso")
    if "numeroProcesso" not in state:
        # A pergunta do número foi pulada (`temProcesso: null`): não houve consulta, e o `concluir` segue como antes.
        return _js.AUSENTE, None
    chat_id = contexto_atual().get("chatId")
    achada = _consultas_processo.pop(chat_id, None) if isinstance(chat_id, str) else None
    if achada is None:
        return await _consultar_processo_sem_lancar(_js.coalesce(state.get("numeroProcesso"), ""))
    tarefa, _ = achada
    try:
        return await asyncio.wait_for(asyncio.shield(tarefa), timeout=PRAZO_ESPERA_PROCESSO_S)
    except TimeoutError:
        tarefa.cancel()
        logger.warn("[pessoa-presa] consulta do processo não terminou no prazo", **contexto_atual(), evento="processo_consulta_demorou")
        return {"encontrado": False}, None


async def preparar_pergunta_rg(state: PessoaPresaState) -> Atualizacao:
    if rg_veio_da_extracao(state):
        return {}
    return dict(await preparar_pergunta("rg", TEXTO_RG))


async def pedir_rg(state: PessoaPresaState) -> Atualizacao:
    if rg_veio_da_extracao(state):
        return {}
    pergunta: str = _js.coalesce(state.get("perguntaAtualTexto"), TEXTO_RG)
    # #733: o andamento do processo sai uma vez, junto da pergunta do RG, logo depois do número do processo.
    andamento = state.get("andamentoProcesso")
    com_andamento = bool(andamento) and not state.get("andamentoMostrado")
    if com_andamento:
        pergunta = f"{andamento}\n\n{pergunta}"
    resposta: str = interrupt({"pergunta": pergunta, "tipo": "texto"})
    return {"rg": resposta, **({"andamentoMostrado": True} if com_andamento else {})}


def depois_de_tem_processo(state: PessoaPresaState) -> str:
    return "pedirNumeroProcesso" if _js.verdadeiro(_ler(state, "temProcesso")) else "pedirRg"


def _sem_pontuacao(resposta: str) -> str:
    """#538: sem acento, em minúsculas e com a pontuação trocada por espaço ("Não sei..." -> "nao sei")."""
    return " ".join(re.sub(r"[^a-z0-9]+", " ", normalizar_resposta(resposta)).split())


def tipo_rg_desconhecido(resposta: Any) -> str | None:
    """#538: `nao_tem` ("não tenho", "perdi", "ficou na delegacia"...), `nao_sabe` ("não sei", "não lembro"...) ou None.
    "Não tem" vale mais: "não tenho o RG, só sei o nome" é `nao_tem`. Resposta com algum dígito nunca entra."""
    if not isinstance(resposta, str) or any(c.isdigit() for c in resposta):
        return None
    texto = _sem_pontuacao(resposta)
    if texto in _NAO_SECO:
        return "nao_sabe"
    nao_tem = _RG_NAO_TEM.search(texto) is not None
    if nao_tem and not _VAI_PROCURAR.search(texto):
        return "nao_tem"
    if nao_tem or _RG_NAO_SABE.search(texto):
        return "nao_sabe"
    return None


def diz_que_nao_sabe_o_rg(resposta: Any) -> bool:
    """#538: a pessoa disse que não sabe ou não tem o RG."""
    return tipo_rg_desconhecido(resposta) is not None


def pede_o_atendimento_humano(resposta: Any) -> bool:
    """#538: depois da 1ª vez, "pode passar", "quero falar com um atendente" ou um "sim" curto, sem nenhum dígito."""
    if not isinstance(resposta, str) or any(c.isdigit() for c in resposta):
        return False
    texto = _sem_pontuacao(resposta)
    return texto in _SIM_CURTO or _PEDE_ATENDIMENTO.search(texto) is not None


def depois_de_pedir_rg(state: PessoaPresaState) -> str:
    rg = _js.coalesce(state.get("rg"), "")
    # #497: um CPF tem o formato de um RG (só números), mas não vai ao Verde.
    if rg_formato_valido(rg) and not cpf_valido(rg):
        return "valido"
    ja_disse = _js.coalesce(state.get("vezesRgDesconhecido"), 0) > 0
    if diz_que_nao_sabe_o_rg(rg) or (ja_disse and pede_o_atendimento_humano(rg)):
        return "desconhecido"
    return "invalido"


def _tipo_da_resposta_desconhecida(state: PessoaPresaState) -> str:
    """#538: `nao_tem`, `nao_sabe` ou `pediu_atendimento` (o pedido depois da explicação)."""
    return tipo_rg_desconhecido(state.get("rg")) or "pediu_atendimento"


async def registrar_rg_desconhecido(state: PessoaPresaState) -> Atualizacao:
    """#538: conta quantas vezes a pessoa disse que não sabe ou não tem o RG e registra o evento, sem o que ela
    escreveu (só o tipo). Não conta como recusa pelo formato. O texto sai do estado no nó seguinte."""
    vezes = _js.coalesce(state.get("vezesRgDesconhecido"), 0) + 1
    logger.info(
        "RG desconhecido: a pessoa não sabe ou não tem o RG, ou pediu o atendimento humano",
        **contexto_atual(),
        evento="rg_desconhecido",
        vez=vezes,
        tipo=_tipo_da_resposta_desconhecida(state),
    )
    return {"vezesRgDesconhecido": vezes}


def depois_de_registrar_rg_desconhecido(state: PessoaPresaState) -> str:
    # Decisão de 2026-12-21: "não tenho" (e o pedido do atendimento) encaminha na hora; só o "não sei" é explicado uma vez.
    if _tipo_da_resposta_desconhecida(state) != "nao_sabe":
        return "esgotado"
    return "esgotado" if _js.coalesce(state.get("vezesRgDesconhecido"), 0) >= LIMITE_RG_DESCONHECIDO else "explicar"


async def preparar_pergunta_rg_desconhecido(state: PessoaPresaState) -> Atualizacao:
    preparado = await preparar_pergunta("rgDesconhecido", TEXTO_RG_DESCONHECIDO)
    # Limpa o texto da pessoa para o `pedirRg` perguntar de novo (como em `preparar_pergunta_rg_invalido`).
    return {**preparado, "rg": None}


async def rg_desconhecido(state: PessoaPresaState) -> Atualizacao:
    """#538: "não tenho" na hora, ou o 2º "não sei" (ou o pedido do atendimento depois da explicação). O texto da pessoa
    não fica no estado (nem nos metadados)."""
    return {
        "statusFinal": "handoff_humano",
        "motivoHandoff": "rg_desconhecido",
        "mensagemFinal": MENSAGEM_HANDOFF_RG_DESCONHECIDO,
        "rg": None,
    }


async def recusar_rg(state: PessoaPresaState) -> Atualizacao:
    """#394: conta a recusa pelo formato e registra o evento, sem o que a pessoa digitou (só quantos dígitos havia e
    se havia letra). #497: um CPF no lugar do RG conta igual, com o evento `rg_parece_cpf`."""
    rg = state.get("rg")
    texto = rg if isinstance(rg, str) else ""
    recusas = _js.coalesce(state.get("recusasRgFormato"), 0) + 1
    parece_cpf = cpf_valido(texto)
    logger.info(
        "RG recusado: parece um CPF" if parece_cpf else "RG recusado pelo formato",
        **contexto_atual(),
        evento="rg_parece_cpf" if parece_cpf else "rg_recusado_formato",
        recusa=recusas,
        digitos=sum(c in "0123456789" for c in texto),
        temLetra=any(c.isalpha() for c in texto),
    )
    return {"recusasRgFormato": recusas}


def depois_de_recusar_rg(state: PessoaPresaState) -> str:
    return "esgotado" if _js.coalesce(state.get("recusasRgFormato"), 0) >= LIMITE_RECUSAS_RG_FORMATO else "perguntarDeNovo"


async def rg_formato_invalido(state: PessoaPresaState) -> Atualizacao:
    """#394: três recusas pelo formato. O texto recusado não fica no estado (nem nos metadados)."""
    return {"statusFinal": "handoff_humano", "motivoHandoff": "rg_formato_invalido", "rg": None}


async def preparar_pergunta_rg_invalido(state: PessoaPresaState) -> Atualizacao:
    recusa = _js.coalesce(state.get("recusasRgFormato"), 1)
    texto = texto_rg_parece_cpf(recusa) if cpf_valido(state.get("rg")) else texto_rg_invalido(recusa)
    preparado = await preparar_pergunta("rgInvalido", texto)
    # `{ ...preparado, rg: undefined }`: limpa o RG inválido para o pedirRg
    # perguntar de novo (regra de estado: undefined no canal vira None).
    return {**preparado, "rg": None}


async def consultar_apenado(state: PessoaPresaState) -> Atualizacao:
    # O estado e os metadados guardam o RG como a pessoa digitou; o Verde
    # recebe só os dígitos (#343).
    rg = _js.coalesce(state.get("rg"), "")
    dados = await consultar_apenado_por_rg(limpar_rg(rg) if isinstance(rg, str) else rg)
    tentativas: int = _js.coalesce(state.get("tentativasRg"), 0)
    return {"dadosApenado": dados, "tentativasRg": tentativas + 1}


def depois_de_consultar_apenado(state: PessoaPresaState) -> str:
    apenado = _ler(state, "dadosApenado")
    if _js.verdadeiro(_js.opt(apenado, "encontrado")):
        return "pedirConfirmaNome"
    # Issue #172: falha de infra sai direto, sem o "quer tentar de novo?".
    if _js.verdadeiro(_js.opt(apenado, "falhaInfra")):
        return "naoConfirmado"
    if _js.coalesce(state.get("tentativasRg"), 0) >= 3:
        return "naoConfirmado"
    return "perguntaTentarNovamente"


async def preparar_pergunta_tentar_novamente(state: PessoaPresaState) -> Atualizacao:
    return dict(await preparar_pergunta("tentarNovamenteRg", texto_tentar_novamente(state)))


async def pergunta_tentar_novamente(state: PessoaPresaState) -> Atualizacao:
    resposta: str = interrupt(
        {
            "pergunta": _js.coalesce(state.get("perguntaAtualTexto"), texto_tentar_novamente(state)),
            "tipo": "sim_nao",
            "opcoes": ["Sim", "Não"],
        }
    )
    # Qualquer resposta só com dígitos (inclusive "1"), com ou sem ponto, traço
    # e espaços (#343), é RG digitado direto.
    if rg_formato_valido(resposta):
        return {"querTentarNovamente": True, "rg": resposta, "digitouRgDireto": True}
    return {"querTentarNovamente": resposta_eh_sim(resposta), "digitouRgDireto": False}


def depois_de_pergunta_tentar(state: PessoaPresaState) -> str:
    if not _js.verdadeiro(_ler(state, "querTentarNovamente")):
        return "naoConfirmado"
    if not _js.verdadeiro(_ler(state, "digitouRgDireto")):
        return "pedirRg"
    # #497: um CPF digitado direto no "quer tentar de novo?" também não vai ao Verde.
    return "recusarRg" if cpf_valido(state.get("rg")) else "consultarApenado"


async def preparar_pergunta_confirma_nome(state: PessoaPresaState) -> Atualizacao:
    return dict(await preparar_pergunta("confirmaNome", texto_confirma_nome(state)))


async def pedir_confirma_nome(state: PessoaPresaState) -> Atualizacao:
    resposta: str = interrupt(
        {
            "pergunta": _js.coalesce(state.get("perguntaAtualTexto"), texto_confirma_nome(state)),
            "tipo": "sim_nao",
            "opcoes": ["Sim", "Não"],
        }
    )
    return {"confirmaNome": resposta_eh_sim(resposta)}


async def preparar_pergunta_parentesco(state: PessoaPresaState) -> Atualizacao:
    if "parentesco" in state:
        return {}
    # #438: com "meu filho" no relato, "Você é a mãe ou o pai dele?"; com dois parentes, qual deles.
    return dict(await preparar_pergunta("parentesco", state.get("perguntaParentesco") or TEXTO_PARENTESCO))


class ResultadoClassificarParentesco(TypedDict, total=False):
    parentesco: Any
    tokensTotal: Any
    tokensEntrada: Any
    tokensSaida: Any


async def classificar_parentesco(resposta_livre: str) -> ResultadoClassificarParentesco:
    # `NODE_ENV === "test"` em develop. `??`: uma variável vazia passa como "".
    if os.environ.get("APP_ENV") == "test":
        return {"parentesco": _js.coalesce(os.environ.get("MOCK_CLASSIFICACAO_PARENTESCO"), "Outro")}
    resultado = await classificar_entre_opcoes(
        resposta_livre, com_ajuste_qwen(SISTEMA_PARENTESCO, SUFIXO_PARENTESCO), PARENTESCOS_PERMITIDOS
    )
    escolha = resultado.get("escolhaId")
    if escolha is not None and not (isinstance(escolha, str) and escolha in PARENTESCOS_PERMITIDOS):
        # #212 (decisão da Nicole, 2026-11-12): valor fora da lista não chega à Tykhe; vira "Outro", como o
        # "nenhum". O log diz só o motivo, nunca o valor devolvido nem a resposta da pessoa.
        logger.warn(
            "[parentesco] a IA devolveu um valor fora da lista; gravado como Outro",
            **contexto_atual(),
            evento="parentesco_fora_da_lista",
            motivo="fora_da_lista" if isinstance(escolha, str) else "tipo_errado",
        )
        escolha = None
    return {
        "parentesco": _js.coalesce(escolha, "Outro"),
        "tokensTotal": resultado.get("tokensTotal"),
        "tokensEntrada": resultado.get("tokensEntrada"),
        "tokensSaida": resultado.get("tokensSaida"),
    }


async def pedir_parentesco(state: PessoaPresaState) -> Atualizacao:
    if "parentesco" in state:
        return {}
    resposta: str = interrupt({"pergunta": _js.coalesce(state.get("perguntaAtualTexto"), TEXTO_PARENTESCO), "tipo": "texto"})
    opcoes = state.get("opcoesParentesco")
    if opcoes:
        # #438: a resposta à pergunta curta é lida pelas palavras ("o primo", "sou a mãe").
        escolhido = ler_resposta_parentesco(resposta, opcoes)
        if escolhido in PEDEM_PERGUNTA:
            # Escolheu o filho ou o irmão: falta saber se é a mãe ou o pai, o irmão ou a irmã (volta à pergunta).
            return dict(pergunta_curta(escolhido))
        if escolhido in PARENTESCOS_PERMITIDOS:
            return {"parentesco": escolhido, "opcoesParentesco": None}
    # #212: as formas comuns ("genro", "sou a mãe dele", "marido da filha dele") pelas palavras, sem IA.
    pelas_palavras = parentesco_pela_resposta(resposta)
    if pelas_palavras in PEDEM_PERGUNTA and not opcoes:
        # "meu filho", "meu irmão" (decisão da Nicole, 2026-11-13): a pergunta curta, uma vez só. Se a pessoa repetir
        # na pergunta curta, a resposta segue para a IA, sem laço.
        return dict(pergunta_curta(pelas_palavras))
    if pelas_palavras in PARENTESCOS_PERMITIDOS:
        logger.info("[parentesco] lido pelas palavras, sem IA", **contexto_atual(), evento="parentesco_sem_ia")
        return {"parentesco": pelas_palavras}
    classificado = await classificar_parentesco(resposta)
    return {
        "parentesco": classificado["parentesco"],
        "tokensGastos": {
            "input": _js.coalesce(classificado.get("tokensEntrada"), 0),
            "output": _js.coalesce(classificado.get("tokensSaida"), 0),
            "total": _js.coalesce(classificado.get("tokensTotal"), 0),
        },
    }


async def processo_e_do_rg(state: PessoaPresaState) -> bool:
    """#558: o processo informado está entre os casos da pessoa do RG? Falso só quando o Verde respondeu e o processo não
    está lá. Sem número, sem `idPessoa` ou com a consulta de casos falhando (infra, mock), segue como antes (True):
    não derruba quem está certo. O log leva o resultado e a contagem, nunca o número do processo, o RG nem o corpo."""
    numero = state.get("numeroProcesso")
    id_pessoa = _js.opt(_ler(state, "dadosApenado"), "idPessoa")
    if not isinstance(numero, str) or not isinstance(id_pessoa, int) or isinstance(id_pessoa, bool):
        return True
    casos = await consultar_casos_pessoa(id_pessoa)
    if not casos["consultado"]:
        logger.warn(
            "[pessoa-presa] conferência do processo com o RG não feita; segue como antes",
            **contexto_atual(),
            evento="processo_rg_nao_conferido",
        )
        return True
    id_processo = _js.opt(_ler(state, "dadosProcesso"), "id")
    if re.sub(r"\D", "", numero) in casos["numeros"] or (isinstance(id_processo, int) and id_processo in casos["ids"]):
        return True
    logger.info(
        "[pessoa-presa] o processo não está entre os casos da pessoa do RG",
        **contexto_atual(),
        evento="processo_nao_vinculado_ao_rg",
        casos=len(casos["numeros"]),
    )
    return False


async def concluir(state: PessoaPresaState) -> Atualizacao:
    if state.get("temProcesso") is False:
        return {
            "statusFinal": "handoff_humano",
            "motivoHandoff": "sem_numero_processo",
            "mensagemFinal": MENSAGEM_HANDOFF_SEM_NUMERO_PROCESSO,
        }
    # #484: o resultado da consulta de processo (feita em segundo plano desde que a pessoa informou o número) entra no
    # estado aqui, para o resumo do atendimento e o log do fim terem os mesmos campos de antes.
    gravar: Atualizacao = {}
    if "dadosProcesso" not in state:
        dados_processo, status_processo = await _resultado_da_consulta_de_processo(state)
        if dados_processo is not _js.AUSENTE:
            gravar = {"dadosProcesso": dados_processo, "statusConsultaProcesso": status_processo}
            state = {**state, **gravar}  # type: ignore[typeddict-item]
    if _js.opt(_ler(state, "dadosProcesso"), "origem") != ORIGEM_PROCESSO_SUPORTADA:
        # #624 (antes, tudo era `origem_processo_nao_suportada`): três motivos, e o fallback é sempre o atendimento humano.
        # #341/#352: as mensagens de antes se mantêm. Falha ou demora do Verde: sem `mensagemFinal`, a rota usa a
        # mensagemHandoff do FluxoConfig, como no `falha_infra_verde` do RG.
        if _js.opt(_ler(state, "dadosProcesso"), "encontrado") is _js.AUSENTE:
            # Sem consulta (a pergunta do número foi pulada): não há número para conferir.
            return {
                **gravar,
                "statusFinal": "handoff_humano",
                "motivoHandoff": "sem_numero_processo",
                "mensagemFinal": MENSAGEM_HANDOFF_SEM_NUMERO_PROCESSO,
            }
        if _js.verdadeiro(_js.opt(_ler(state, "dadosProcesso"), "encontrado")):
            return {
                **gravar,
                "statusFinal": "handoff_humano",
                "motivoHandoff": "origem_outro_sistema",
                "mensagemFinal": MENSAGEM_HANDOFF_ORIGEM_NAO_SUPORTADA,
            }
        if state.get("statusConsultaProcesso") in STATUS_PROCESSO_NAO_LOCALIZADO:
            return {
                **gravar,
                "statusFinal": "handoff_humano",
                "motivoHandoff": "processo_nao_localizado",
                "mensagemFinal": MENSAGEM_HANDOFF_PROCESSO_NAO_LOCALIZADO,
            }
        return {**gravar, "statusFinal": "handoff_humano", "motivoHandoff": "falha_infra_verde"}
    if not await processo_e_do_rg(state):
        # #558 (decisão do Icaro, 2026-11-26): o assistido não é avisado do motivo. Sem mensagemFinal: a rota usa a
        # mensagemHandoff do FluxoConfig, a mesma dos outros encaminhamentos.
        return {**gravar, "statusFinal": "handoff_humano", "motivoHandoff": "processo_nao_vinculado_ao_rg"}
    if not dados_apenado_atendidos(state):
        # Sem mensagemFinal: a rota usa a mensagemHandoff do FluxoConfig.
        return {**gravar, "statusFinal": "handoff_humano", "motivoHandoff": "dados_pessoa_nao_atendidos"}
    return {**gravar, "statusFinal": "concluido"}


async def nao_confirmado(state: PessoaPresaState) -> Atualizacao:
    apenado = _ler(state, "dadosApenado")
    if _js.verdadeiro(_js.opt(apenado, "falhaInfra")):
        motivo = "falha_infra_verde"
    elif _js.verdadeiro(_js.opt(apenado, "encontrado")):
        motivo = "nome_nao_confirmado"
    else:
        motivo = "rg_nao_encontrado"
    return {"statusFinal": "handoff_humano", "motivoHandoff": motivo}


def depois_de_confirmar_nome(state: PessoaPresaState) -> str:
    return "concluir" if _js.verdadeiro(_ler(state, "confirmaNome")) else "naoConfirmado"


def depois_de_parentesco(state: PessoaPresaState) -> str:
    if "parentesco" not in state:
        # #438: escolheu o filho na pergunta de "qual deles": pergunta se é a mãe ou o pai.
        return "perguntarDeNovo"
    return "identificar" if _js.verdadeiro(_ler(state, "viaOrquestrador")) else "concluir"


def depois_de_identificar_assistido(state: PessoaPresaState) -> str:
    if state.get("confirmaAssistido") is False:
        return "assistidoNaoConfirmado"
    if _js.verdadeiro(_js.opt(_ler(state, "dadosPessoa"), "falhaInfra")):
        return "falhaInfraVerde"
    return "encontrado" if _js.verdadeiro(_js.opt(_ler(state, "dadosPessoa"), "encontrado")) else "cadastrar"


def depois_de_cadastrar_pessoa(state: PessoaPresaState) -> str:
    # `cadastroErro !== undefined`: develop nunca grava undefined no canal,
    # então o undefined é a chave ausente (regra de estado, tabela 0.2).
    if "cadastroErro" in state:
        return "falhou"
    if state.get("confirmaAssistido") is False:
        return "assistidoNaoConfirmado"
    return "continuar"


async def falha_cadastro(state: PessoaPresaState) -> Atualizacao:
    erro = _ler(state, "cadastroErro")
    mensagem = f"{MENSAGEM_FALHA_CADASTRO} ({_js.texto_template(erro)})" if _js.verdadeiro(erro) else MENSAGEM_FALHA_CADASTRO
    return {"statusFinal": "handoff_humano", "motivoHandoff": "falha_cadastro", "mensagemFinal": mensagem}


async def assistido_nao_confirmado(state: PessoaPresaState) -> Atualizacao:
    return {"statusFinal": "handoff_humano", "motivoHandoff": "assistido_nao_confirmado"}


async def falha_infra_assistido(state: PessoaPresaState) -> Atualizacao:
    return {"statusFinal": "handoff_humano", "motivoHandoff": "falha_infra_verde"}


_construtor = StateGraph(PessoaPresaState)
_construtor.add_node("prepararPerguntaLivre", preparar_pergunta_livre)
_construtor.add_node("pedirLivre", pedir_livre)
_construtor.add_node("prepararPerguntaTemProcesso", preparar_pergunta_tem_processo)
_construtor.add_node("pedirTemProcesso", pedir_tem_processo)
_construtor.add_node("prepararPerguntaNumeroProcesso", preparar_pergunta_numero_processo)
_construtor.add_node("pedirNumeroProcesso", pedir_numero_processo)
_construtor.add_node("normalizarNumeroProcesso", normalizar_numero_processo)
_construtor.add_node("prepararPerguntaProcessoInvalido", preparar_pergunta_processo_invalido)
_construtor.add_node("consultarProcesso", consultar_processo)
_construtor.add_node("prepararPerguntaRg", preparar_pergunta_rg)
_construtor.add_node("pedirRg", pedir_rg)
_construtor.add_node("recusarRg", recusar_rg)
_construtor.add_node("rgFormatoInvalido", rg_formato_invalido)
_construtor.add_node("prepararPerguntaRgInvalido", preparar_pergunta_rg_invalido)
_construtor.add_node("registrarRgDesconhecido", registrar_rg_desconhecido)
_construtor.add_node("prepararPerguntaRgDesconhecido", preparar_pergunta_rg_desconhecido)
_construtor.add_node("rgDesconhecido", rg_desconhecido)
_construtor.add_node("consultarApenado", consultar_apenado)
_construtor.add_node("prepararPerguntaTentarNovamente", preparar_pergunta_tentar_novamente)
_construtor.add_node("perguntaTentarNovamente", pergunta_tentar_novamente)
_construtor.add_node("prepararPerguntaConfirmaNome", preparar_pergunta_confirma_nome)
_construtor.add_node("pedirConfirmaNome", pedir_confirma_nome)
_construtor.add_node("prepararPerguntaParentesco", preparar_pergunta_parentesco)
_construtor.add_node("pedirParentesco", pedir_parentesco)
_construtor.add_node("identificarAssistido", subgrafo_identificar_assistido)
_construtor.add_node("cadastroPessoa", subgrafo_cadastro_pessoa)
_construtor.add_node("falhaCadastro", falha_cadastro)
_construtor.add_node("assistidoNaoConfirmado", assistido_nao_confirmado)
_construtor.add_node("falhaInfraAssistido", falha_infra_assistido)
_construtor.add_node("concluir", concluir)
_construtor.add_node("naoConfirmado", nao_confirmado)
_construtor.add_conditional_edges(
    START, roteamento_inicial, {"comExtracao": "prepararPerguntaLivre", "semExtracao": "prepararPerguntaTemProcesso"}
)
_construtor.add_edge("prepararPerguntaLivre", "pedirLivre")
_construtor.add_edge("pedirLivre", "prepararPerguntaTemProcesso")
_construtor.add_edge("prepararPerguntaTemProcesso", "pedirTemProcesso")
_construtor.add_conditional_edges(
    "pedirTemProcesso", depois_de_tem_processo, {"pedirNumeroProcesso": "prepararPerguntaNumeroProcesso", "pedirRg": "prepararPerguntaRg"}
)
_construtor.add_edge("prepararPerguntaNumeroProcesso", "pedirNumeroProcesso")
_construtor.add_edge("pedirNumeroProcesso", "normalizarNumeroProcesso")
_construtor.add_conditional_edges(
    "normalizarNumeroProcesso",
    depois_de_normalizar_numero_processo,
    {"consultar": "consultarProcesso", "perguntarDeNovo": "prepararPerguntaProcessoInvalido"},
)
_construtor.add_edge("prepararPerguntaProcessoInvalido", "pedirNumeroProcesso")
_construtor.add_edge("consultarProcesso", "prepararPerguntaRg")
_construtor.add_edge("prepararPerguntaRg", "pedirRg")
_construtor.add_conditional_edges(
    "pedirRg",
    depois_de_pedir_rg,
    {"valido": "consultarApenado", "invalido": "recusarRg", "desconhecido": "registrarRgDesconhecido"},
)
_construtor.add_conditional_edges(
    "registrarRgDesconhecido",
    depois_de_registrar_rg_desconhecido,
    {"explicar": "prepararPerguntaRgDesconhecido", "esgotado": "rgDesconhecido"},
)
_construtor.add_edge("prepararPerguntaRgDesconhecido", "pedirRg")
_construtor.add_edge("rgDesconhecido", END)
_construtor.add_conditional_edges(
    "recusarRg", depois_de_recusar_rg, {"perguntarDeNovo": "prepararPerguntaRgInvalido", "esgotado": "rgFormatoInvalido"}
)
_construtor.add_edge("rgFormatoInvalido", END)
_construtor.add_edge("prepararPerguntaRgInvalido", "pedirRg")
_construtor.add_conditional_edges(
    "consultarApenado",
    depois_de_consultar_apenado,
    {
        "pedirConfirmaNome": "prepararPerguntaConfirmaNome",
        "perguntaTentarNovamente": "prepararPerguntaTentarNovamente",
        "naoConfirmado": "naoConfirmado",
    },
)
_construtor.add_edge("prepararPerguntaTentarNovamente", "perguntaTentarNovamente")
_construtor.add_conditional_edges(
    "perguntaTentarNovamente",
    depois_de_pergunta_tentar,
    {"pedirRg": "prepararPerguntaRg", "naoConfirmado": "naoConfirmado", "consultarApenado": "consultarApenado", "recusarRg": "recusarRg"},
)
_construtor.add_edge("prepararPerguntaConfirmaNome", "pedirConfirmaNome")
_construtor.add_conditional_edges(
    "pedirConfirmaNome", depois_de_confirmar_nome, {"concluir": "prepararPerguntaParentesco", "naoConfirmado": "naoConfirmado"}
)
_construtor.add_edge("prepararPerguntaParentesco", "pedirParentesco")
_construtor.add_conditional_edges(
    "pedirParentesco",
    depois_de_parentesco,
    {"identificar": "identificarAssistido", "concluir": "concluir", "perguntarDeNovo": "prepararPerguntaParentesco"},
)
_construtor.add_conditional_edges(
    "identificarAssistido",
    depois_de_identificar_assistido,
    {
        "encontrado": "concluir",
        "cadastrar": "cadastroPessoa",
        "assistidoNaoConfirmado": "assistidoNaoConfirmado",
        "falhaInfraVerde": "falhaInfraAssistido",
    },
)
_construtor.add_conditional_edges(
    "cadastroPessoa",
    depois_de_cadastrar_pessoa,
    {"continuar": "concluir", "falhou": "falhaCadastro", "assistidoNaoConfirmado": "assistidoNaoConfirmado"},
)
_construtor.add_edge("falhaCadastro", END)
_construtor.add_edge("assistidoNaoConfirmado", END)
_construtor.add_edge("falhaInfraAssistido", END)
_construtor.add_edge("naoConfirmado", END)
_construtor.add_edge("concluir", END)

_fabrica = FabricaGrafo(_construtor)
criar_grafo = _fabrica.criar


def obter_grafo() -> GrafoCompilado:
    return _fabrica.obter()
