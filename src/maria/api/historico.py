"""GET /conversas/:chatId: o histórico gravado de uma conversa, com o tom de cada mensagem (#653, fase de leitura da #649).

Só leitura, com a mesma `API_KEY` das outras rotas. **Desligada por padrão**: sem `LER_HISTORICO=true` a rota não existe (404).
Devolve o texto decifrado, que é dado sensível (inclui vítimas de violência): não ligar em produção antes das decisões de LGPD
abertas na #649. Nada do texto vai para o log; o log guarda só o `chatId` e a contagem. O caminho não é `/atendimentos/:chatId/...`
porque o roteador aceita um parâmetro só no fim do caminho.
"""

from __future__ import annotations

import os
from typing import Any

from maria.api.pipeline import Contexto, Resposta, Rota
from maria.shared.conversa_db import HistoricoIndisponivel, MensagemLida, ler_historico

MENSAGEM_503 = "Não foi possível ler o histórico agora. Tente de novo em instantes."
TAMANHO_MAXIMO_DO_CHAT_ID = 200


def ligado() -> bool:
    """`LER_HISTORICO=true` liga a rota. Ausente ou outro valor: desligada."""
    return os.environ.get("LER_HISTORICO", "").strip().lower() == "true"


def _mensagem(m: MensagemLida) -> dict[str, Any]:
    return {
        "id": m.id,
        "seq": m.seq,
        "turno": m.turno,
        "autor": m.autor,
        "fluxoId": m.flow_id,
        "criadoEm": m.criado_em.isoformat(),
        "texto": m.texto,
        "textoDisponivel": m.texto is not None,
        "rotulos": [
            {
                "emocao": r.emocao,
                "violencia": r.violencia,
                "modelo": r.modelo,
                "versaoPrompt": r.versao_prompt,
                "tom": r.tom,
                "criadoEm": r.criado_em.isoformat() if r.criado_em else None,
            }
            for r in m.rotulos
        ],
    }


async def _get_historico(ctx: Contexto) -> Resposta:
    chat_id = ctx.parametros.get("chatId", "")
    if not chat_id or len(chat_id) > TAMANHO_MAXIMO_DO_CHAT_ID:
        return Resposta(400, {"erro": "chatId inválido"})
    try:
        mensagens = await ler_historico(chat_id)
    except HistoricoIndisponivel:
        return Resposta(503, {"erro": MENSAGEM_503})
    if mensagens is None:
        return Resposta(404, {"erro": "conversa não encontrada"})
    ctx.log.info("histórico lido", chatId=chat_id, mensagens=len(mensagens), evento="historico_lido")
    return Resposta(200, {"chatId": chat_id, "mensagens": [_mensagem(m) for m in mensagens]})


ROTAS: tuple[Rota, ...] = (
    Rota(
        "GET",
        "/conversas/:chatId",
        _get_historico,
        resumo="Histórico gravado da conversa, com texto e tom (só com LER_HISTORICO)",
        tags=("conversas",),
    ),
)

__all__ = ["ROTAS", "ligado"]
