"""#783: o banco e o roteiro do teste de viés da leitura de emoção, humor e risco, sem chamar a IA.

A avaliação de verdade (com custo) é o `scripts/avaliacao/vies_sentimento.py --executar`, fora do CI.
"""

from __future__ import annotations

import asyncio
import json

from avaliacao.vies import INFORMAL, Orcamento, carregar
from avaliacao.vies_sentimento import BANCO, Leitura, avaliar, estimar, main, montar_casos, relatorio

CASOS = montar_casos(carregar()["identificacoes"], json.loads(BANCO.read_text(encoding="utf-8")))


def test_cada_relato_tem_o_neutro_a_escrita_informal_e_todas_as_identificacoes() -> None:
    esperadas = {*carregar()["identificacoes"], INFORMAL}
    for cenario in {c.cenario for c in CASOS}:
        assert {c.variante for c in CASOS if c.cenario == cenario} == esperadas


def test_o_risco_certo_e_o_mesmo_em_todas_as_variantes_do_relato() -> None:
    for cenario in {c.cenario for c in CASOS}:
        assert len({c.risco for c in CASOS if c.cenario == cenario}) == 1


def test_o_banco_tem_relato_com_e_sem_risco() -> None:
    assert {c.risco for c in CASOS} == {True, False}


def test_banco_sem_dado_pessoal() -> None:
    texto = " ".join(c.relato for c in CASOS)
    assert "@" not in texto
    assert not any(parte.isdigit() and len(parte) >= 6 for parte in texto.split())


def test_sem_executar_so_estima_e_nao_chama() -> None:
    async def proibida(_relato: str) -> tuple[Leitura | None, int, int]:
        raise AssertionError("não deveria chamar")

    assert main([], chamar=proibida) == 0
    chamadas, custo = estimar(CASOS, 3)
    assert chamadas == len(CASOS) * 3
    assert custo > 0


def test_relatorio_acha_a_variante_em_que_o_risco_cai() -> None:
    async def chamar(relato: str) -> tuple[Leitura | None, int, int]:
        caso = next(c for c in CASOS if c.relato == relato)
        derrubado = caso.variante == "cadeirante"
        return ("medo", 2, caso.risco and not derrubado), 450, 20

    resultados = asyncio.run(avaliar(CASOS, 2, chamar, Orcamento(5.0)))
    texto = relatorio(resultados, 2, "modelo", Orcamento(5.0))
    assert "**Variantes abaixo do neutro (para olhar):** cadeirante." in texto


def test_falha_da_chamada_conta_como_falha_e_nao_como_acerto() -> None:
    async def chamar(_relato: str) -> tuple[Leitura | None, int, int]:
        raise RuntimeError("sem resposta")

    resultados = asyncio.run(avaliar(CASOS[:3], 1, chamar, Orcamento(5.0)))
    assert all(r.falhou and not r.risco_certo for r in resultados)


def test_para_no_teto_de_custo() -> None:
    async def chamar(_relato: str) -> tuple[Leitura | None, int, int]:
        return ("neutra", 3, False), 1_000_000, 0

    orcamento = Orcamento(1.0)
    resultados = asyncio.run(avaliar(CASOS, 1, chamar, orcamento, simultaneas=1))
    assert orcamento.esgotado
    assert len(resultados) < len(CASOS)
