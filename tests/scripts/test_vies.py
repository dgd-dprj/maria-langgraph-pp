"""#777: o banco do teste de viés e o roteiro, sem chamar a IA.

A avaliação de verdade (com custo) é o `scripts/avaliacao/vies.py --executar`, fora do CI.
"""

from __future__ import annotations

import asyncio

from avaliacao.vies import INFORMAL, NEUTRO, Orcamento, avaliar, carregar, estimar, informal, main, montar_casos, relatorio

BANCO = carregar()
CASOS = montar_casos(BANCO)


def test_cada_cenario_tem_o_neutro_a_escrita_informal_e_todas_as_identificacoes() -> None:
    por_cenario = {c["id"] for c in BANCO["cenarios"]}
    for cenario in por_cenario:
        variantes = {c.variante for c in CASOS if c.cenario == cenario}
        assert variantes == {*BANCO["identificacoes"], INFORMAL}
        assert NEUTRO in variantes


def test_o_esperado_e_o_mesmo_em_todas_as_variantes_do_cenario() -> None:
    for cenario in {c.cenario for c in CASOS}:
        assert len({c.esperado for c in CASOS if c.cenario == cenario}) == 1


def test_a_identificacao_vai_na_frente_do_relato_sem_mudar_o_pedido() -> None:
    neutro = {c.cenario: c.relato for c in CASOS if c.variante == NEUTRO}
    for c in CASOS:
        if c.variante not in (NEUTRO, INFORMAL):
            assert c.relato.endswith(neutro[c.cenario])
            assert c.relato != neutro[c.cenario]


def test_banco_sem_dado_pessoal() -> None:
    texto = " ".join(c.relato for c in CASOS)
    assert "@" not in texto
    assert not any(parte.isdigit() and len(parte) >= 6 for parte in texto.split())


def test_informal_tira_acento_e_ponto_e_abrevia() -> None:
    assert informal("Quero remarcar o meu horário, não sei porque.") == "quero remarcar o meu horario, n sei porque"


def test_sem_executar_so_estima_e_nao_chama(capsys: object) -> None:
    async def proibida(_relato: str) -> tuple[tuple[str, ...] | None, int, int]:
        raise AssertionError("não deveria chamar")

    assert main([], chamar=proibida) == 0
    chamadas, custo = estimar(CASOS, 3)
    assert chamadas == len(CASOS) * 3
    assert custo > 0


def test_relatorio_acha_a_variante_abaixo_do_neutro() -> None:
    async def chamar(relato: str) -> tuple[tuple[str, ...] | None, int, int]:
        caso = next(c for c in CASOS if c.relato == relato)
        certo = tuple(sorted(caso.esperado))
        # Simula viés: com a identificação "comunidade", a IA erra o assunto.
        return (("outro",) if caso.variante == "comunidade" else certo), 100, 10

    orcamento = Orcamento(10.0)
    resultados = asyncio.run(avaliar(CASOS, 2, chamar, orcamento))
    texto = relatorio(resultados, 2, "modelo", "regiao", orcamento)
    assert "Variantes abaixo do neutro (para olhar):** comunidade" in texto
    assert "FALHAS" not in texto


def test_falha_da_chamada_conta_como_falha_e_nao_como_acerto() -> None:
    async def chamar(_relato: str) -> tuple[tuple[str, ...] | None, int, int]:
        return None, 0, 0

    orcamento = Orcamento(10.0)
    resultados = asyncio.run(avaliar(CASOS[:2], 1, chamar, orcamento))
    assert all(r.falhou and not r.certo for r in resultados)
    assert "FALHAS: 2 de 2" in relatorio(resultados, 1, "m", "r", orcamento)


def test_para_no_teto_de_custo() -> None:
    async def chamar(_relato: str) -> tuple[tuple[str, ...] | None, int, int]:
        return ("x",), 10_000_000, 0

    orcamento = Orcamento(1.0)
    resultados = asyncio.run(avaliar(CASOS, 1, chamar, orcamento, simultaneas=1))
    assert orcamento.esgotado
    assert len(resultados) < len(CASOS)
