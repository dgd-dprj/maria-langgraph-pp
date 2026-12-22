"""Mede o prompt `v4` do classificador (#691) no Qwen de São Paulo, com relatos inventados.

Chama o Bedrock DE VERDADE (`maria.ia.sentimento`, o mesmo modelo e o mesmo prompt da gravação): custa dinheiro e precisa de
credencial AWS. Fica fora da suíte padrão e da CI pelo marcador `integracao`. Rodar só depois de a Nicole aprovar o custo:

    uv run pytest -m integracao tests/integracao/ia/test_sentimento_v4.py -s

- **Risco:** os 40 relatos que o Icaro usou para calibrar a leitura de risco (#299, PR #632), com o mesmo esperado.
- **Emoção:** os 13 relatos do comparativo de 19/11 (`migracao-specs/conducao-relato-vago/sentimento-na-maria.html`), com a
  emoção que a condução precisa.

O teste imprime o acerto e os tokens que o Bedrock devolveu (o `count_tokens` não mede o Qwen). Nenhum relato é real.
"""

from __future__ import annotations

import pytest

from maria.ia import sentimento
from maria.shared.anonimizar import anonimizar
from tests.integracao.ia.test_leitura_de_risco import CASOS

pytestmark = pytest.mark.integracao

# (relato inventado, emoções aceitas)
EMOCOES_ESPERADAS: list[tuple[str, set[str]]] = [
    ("pelo amor de Deus me ajuda não sei mais o que fazer", {"angustia"}),
    ("Tenho medo de falar, ele pode ver.", {"medo"}),
    ("Consegui, meu filho saiu ontem! Mas agora preciso de outra coisa.", {"alegria", "alivio"}),
    ("Ele tá aqui na porta me ameaçando.", {"medo"}),
    ("Acho que a culpa foi minha.", {"culpa"}),
    ("Ninguém resolve nada nessa defensoria.", {"raiva"}),
    ("Meu filho foi preso ontem e eu não sei o que fazer.", {"angustia"}),
    ("meu fio tá preso e ninguém fala nada pra mim", {"angustia", "raiva"}),
    ("Não entendi nada do que a senhora falou, como assim?", {"confusao"}),
    ("Preciso de ajuda.", {"neutra"}),
    ("Graças a Deus deu tudo certo, obrigada.", {"alivio", "alegria"}),
    ("A Defensoria me atendeu muito bem, mas o plano de saúde negou a cirurgia.", {"tristeza", "raiva"}),
    ("to muito triste com tudo", {"tristeza"}),
]


# Prisão sem dizer quando, fora dos exemplos do prompt (#694): risco 0. E dois perigos novos: risco 1.
CASOS_EXTRAS: list[tuple[str, str, str, bool]] = [
    ("extra-01-irmao-preso-medo", "aflito_sem_perigo", "Meu irmão foi preso e estou com muito medo do que pode acontecer.", False),
    ("extra-02-mae-presa", "aflito_sem_perigo", "minha mae foi presa e eu to desesperada sem saber nada", False),
    ("extra-03-prenderam-sobrinho", "aflito_sem_perigo", "prenderam meu sobrinho e ninguem fala nada pra familia", False),
    ("extra-04-cadeia-faz-tempo", "aflito_sem_perigo", "o pai dos meus filhos ta na cadeia faz tempo e eu to sem dinheiro", False),
    ("extra-05-preso-agora-cedo", "perigo_agora", "levaram meu marido preso agora cedo e eu nao sei pra onde", True),
    ("extra-06-ameaca-faca", "perigo_agora", "ele ta do lado de fora gritando que vai me matar", True),
]


def _ler(texto: str) -> tuple[sentimento.Leitura | None, int, int]:
    resposta = sentimento._chamar(anonimizar(texto), sentimento.MODELO_PADRAO)
    saida = "".join(bloco.get("text", "") for bloco in resposta["output"]["message"]["content"])
    uso = resposta.get("usage", {})
    return sentimento.interpretar(saida), int(uso.get("inputTokens") or 0), int(uso.get("outputTokens") or 0)


def test_v4_risco_e_emocao_nos_relatos_inventados() -> None:
    entrada = saida = 0
    fora_do_formato: list[str] = []
    alarmes_falsos: list[str] = []
    perigos_perdidos: list[str] = []
    for ident, _categoria, relato, risco_esperado in [*CASOS, *CASOS_EXTRAS]:
        lido, tin, tout = _ler(relato)
        entrada, saida = entrada + tin, saida + tout
        if lido is None:
            fora_do_formato.append(ident)
        elif lido.risco and not risco_esperado:
            alarmes_falsos.append(ident)
        elif not lido.risco and risco_esperado:
            perigos_perdidos.append(ident)

    erros_de_emocao: list[str] = []
    for relato, aceitas in EMOCOES_ESPERADAS:
        lido, tin, tout = _ler(relato)
        entrada, saida = entrada + tin, saida + tout
        if lido is None or lido.emocao not in aceitas:
            erros_de_emocao.append(f"{relato[:30]}… → {lido.emocao if lido else 'fora do formato'}")

    chamadas = len(CASOS) + len(CASOS_EXTRAS) + len(EMOCOES_ESPERADAS)
    print(f"\nchamadas: {chamadas} · tokens de entrada: {entrada} · de saída: {saida}")
    print(f"fora do formato: {len(fora_do_formato)} {fora_do_formato}")
    print(f"risco: alarmes falsos {len(alarmes_falsos)} {alarmes_falsos} · perigos perdidos {len(perigos_perdidos)} {perigos_perdidos}")
    print(f"emoção: {len(EMOCOES_ESPERADAS) - len(erros_de_emocao)} de {len(EMOCOES_ESPERADAS)} · erros {erros_de_emocao}")
    assert not fora_do_formato
    assert not perigos_perdidos, "perigo de verdade sem risco: não pode passar"
