"""Estado do orquestrador (develop: `orquestrador/state.ts`).

Regra de estado da migração (spec 06, seção 0.2): onde develop grava `undefined`
num canal, o Python grava `None`. Em `resumoRelato` o `null` do modelo também
vira `None`, e a divergência está aceita (D-1).
"""

from __future__ import annotations

from typing import Any, Literal, TypedDict

from maria.orquestrador.fila import AssuntoGuardado, AssuntoPendente, ItemFila
from maria.shared.tokens_acumulados import CanalTokensGastos, TokensGastos


class CandidatoOrquestrador(TypedDict):
    id: str
    nome: str
    descricao: str


class OrquestradorState(TypedDict, total=False):
    # Relato acumulado BRUTO: nas rodadas de desambiguação, a resposta da
    # pessoa é concatenada aqui, sempre, mesmo depois de começar a sumarizar
    # (issue #47). Serve de registro completo, mas deixa de ser o texto usado
    # para classificar a partir de LIMITE_RODADAS_SUMARIZACAO (ver
    # texto_para_classificacao em orquestrador/graph.py).
    mensagem: str
    # Issue #47: resumo do que já foi dito ATÉ a resposta mais recente
    # (exclusive). None = ainda não sumarizou. Sem validação (#212): o modelo
    # pode devolver outro tipo.
    resumoRelato: Any
    # Resposta mais recente, guardada separada do resumo e sempre enviada
    # verbatim para a classificação e a desambiguação.
    ultimaResposta: str | None
    # None = ainda não fez retrieval (1ª rodada). Definido = já filtrado por uma
    # rodada anterior: a próxima classifica DENTRO desse subconjunto.
    candidatosRestantes: list[CandidatoOrquestrador] | None
    rodada: int | None
    flowIdEscolhido: str | None
    statusFinal: Literal["identificado", "nao_identificado"] | None
    # Sem validação (#212): a pergunta gerada pelo modelo pode vir de outro tipo.
    perguntaAtualTexto: Any
    # Tokens gastos com IA NESTA rodada (entre 2 pausas do grafo); não acumula
    # entre rodadas. `classificar` sobrescreve; `prepararPerguntaDesambiguacao`
    # e `pedirDesambiguacao` somam em cima (issues #34, #340).
    tokensGastosRodada: TokensGastos | None
    # Soma de TODOS os tokens desta conversa do orquestrador (issues #35, #69,
    # #92). A rota repassa como dadosConhecidos.tokensGastos ao fluxo escolhido.
    tokensGastosConversa: CanalTokensGastos
    # Multi-fluxo, fase 1a (#435), só no release. A fila de assuntos do relato, na ordem em que a
    # Maria vai tratar; None quando o relato tem um assunto só (o caminho de sempre).
    fila: list[ItemFila] | None
    # A pessoa recusou a ordem com 3 assuntos ou mais: falta perguntar qual vem primeiro.
    escolherPrimeiro: bool | None
    # A Maria perguntou a ordem: a resposta que abre o fluxo começa com "Combinado. Vamos começar…".
    ordemPerguntada: bool | None
    # Os assuntos da fila depois do primeiro, para a Tykhe seguir com eles (campo `assuntosPendentes`).
    assuntosPendentes: list[AssuntoPendente] | None
    # #442: os `dadosConhecidos` da 1ª chamada. A resposta à desambiguação ou à ordem volta só com
    # `{ chatId, resposta }`, e sem isto o fluxo aberto depois começava sem os dados da pessoa. Dado
    # pessoal: fica no checkpoint, como nos fluxos, e nunca vai para log.
    dadosConhecidos: dict[str, Any] | None
    # #450: posições (2, 3…) dos assuntos pendentes da Tykhe (`tipoCaso`) já devolvidos pela rota do
    # próximo assunto. Os da Maria não precisam: o atendimento registrado com o `chatId` do assunto já diz.
    assuntosEncaminhados: list[int] | None
    # #450 (decisão da Nicole, 2026-11-10, só no release): o id da pessoa na Tykhe, mandado na 1ª chamada. É a chave
    # dos assuntos guardados (`shared/pendentes_db.py`) e substitui a identificação pelo CPF no começo. Fica no
    # checkpoint e nunca vai para log.
    idUsuario: str | None
    # A busca dos assuntos guardados já rodou nesta conversa (uma vez só, mesmo com a desambiguação depois).
    pendentesBuscados: bool | None
    # #450 (2026-11-11): o assunto guardado que a conversa retomou sozinha (o que a pessoa contou era ele), para o
    # fim do fluxo marcar como resolvido.
    assuntoResgatado: AssuntoGuardado | None
    # A pessoa respondeu à lista com outra coisa: o texto vira o relato, e a classificação roda de novo.
    reclassificar: bool | None
    # A pessoa pediu um assunto novo na lista (ou não tinha assunto em aberto).
    querAssuntoNovo: bool | None
    # Os assuntos guardados de outras conversas desta pessoa, e o que ela escolheu atender agora.
    pendentesGuardados: list[AssuntoGuardado] | None
    pendenteEscolhido: AssuntoGuardado | None
    # #553: o motivo do atalho por palavra (o relato era só uma palavra da lista, e a IA não foi chamada). Vai no log da
    # rota, sem a mensagem. None quando a classificação foi pela IA.
    atalho: str | None
    # #633: o motivo da pergunta pronta que a Maria fez (o relato era vago), enquanto espera a resposta; volta a None
    # quando a resposta é lida. `perguntaProntaTexto` é o texto, usado uma vez pela pergunta de desambiguação.
    perguntaPronta: str | None
    perguntaProntaTexto: str | None
    # A resposta à pergunta pronta, lida antes da IA (atalho, resposta conhecida, vaga de novo).
    respostaDaPerguntaPronta: Any
    # #633: o motivo da 1ª pergunta pronta da conversa, para o log do desfecho (medir o relato vago). Nunca a mensagem.
    relatoVago: str | None
    # #299 (só com CONDUCAO_RELATO_VAGO): quantas perguntas da condução a Maria já fez, se o menu numerado já foi
    # mostrado, os botões da pergunta em espera (o medo: "Continuar a conversa" / "Falar depois") e o id da última frase
    # de cada grupo do catálogo, para o rodízio não repetir. A emoção lida nunca fica no estado nem no log.
    conducaoTentativa: int | None
    conducaoMenu: bool | None
    conducaoOpcoes: list[str] | None
    conducaoUltimas: dict[str, str] | None
