"""#750: as regras da Maria contra o banco de frases inventadas (`tests/frases/*.json`).

- Uma frase sem `pendente` que a regra erra derruba o CI: é regressão.
- Uma frase com `pendente` é uma lacuna conhecida (`xfail` estrito): quando passa a acertar, o teste falha para a marca
  sair no mesmo PR, e o acerto de referência sobe junto.
- As travas de LGPD conferem que só dado inventado entra no banco.

Decisões da Nicole (2026-12-21, #750): o banco fica aqui; entram todas as perguntas que a Maria entende por regra; toda
frase nova passa pela revisão dela no PR.
"""

from __future__ import annotations

import re
from collections import Counter

import pytest

from maria.shared.cpf import _digito_verificador
from tests.frases.avaliar import CONTEXTOS, REGRAS, Frase, acao, arquivos, carregar, ler_arquivo, problemas_de_lgpd, relatorio

FRASES = carregar()


def _parametros() -> list[object]:
    parametros: list[object] = []
    for frase in FRASES:
        marcas = [pytest.mark.xfail(reason=f"lacuna conhecida: {frase.pendente}", strict=True)] if frase.pendente else []
        parametros.append(pytest.param(frase, id=frase.rotulo, marks=marcas))
    return parametros


@pytest.mark.parametrize("frase", _parametros())
def test_a_regra_faz_o_esperado(frase: Frase) -> None:
    assert acao(frase) == frase.esperado, frase.nota or ""


# ── O formato do banco ─────────────────────────────────────────────────────────────────


def test_cada_pergunta_com_regra_tem_um_arquivo_e_vice_versa() -> None:
    assert {ler_arquivo(caminho)["pergunta"] for caminho in arquivos()} == set(REGRAS)


@pytest.mark.parametrize("caminho", arquivos(), ids=lambda c: c.name)
def test_arquivo_com_os_campos_e_valores_conhecidos(caminho: object) -> None:
    dados = ler_arquivo(caminho)  # type: ignore[arg-type]
    assert {"pergunta", "texto_da_pergunta", "fluxo", "acoes", "tipos", "frases"} <= set(dados)
    assert dados["frases"], "arquivo sem frases"
    for item in dados["frases"]:
        assert set(item) <= {"frase", "tipo", "esperado", "contexto", "pendente", "nota"}, item
        assert item["esperado"] in dados["acoes"], item
        assert item["tipo"] in dados["tipos"], item
        assert item.get("contexto") is None or item["contexto"] in CONTEXTOS, item
        pendente = item.get("pendente")
        assert pendente is None or re.match(r"^(#\d+|sem issue: .+)$", pendente), f"pendente com a issue ou 'sem issue: …': {item}"


def test_sem_frase_repetida() -> None:
    repetidas = [chave for chave, n in Counter((f.pergunta, f.frase, f.contexto) for f in FRASES).items() if n > 1]
    assert repetidas == []


def test_todo_tipo_declarado_tem_frase() -> None:
    for caminho in arquivos():
        dados = ler_arquivo(caminho)
        usados = {item["tipo"] for item in dados["frases"]}
        assert set(dados["tipos"]) == usados, caminho.name


# ── LGPD: só dado inventado ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("frase", FRASES, ids=lambda f: f.rotulo)
def test_so_dado_inventado(frase: Frase) -> None:
    assert problemas_de_lgpd(frase.frase) == []


def _cpf_que_fecha_a_conta(nove: str) -> str:
    dez = nove + str(_digito_verificador(nove))
    return dez + str(_digito_verificador(dez))


def test_controle_a_trava_acha_um_cpf_fora_da_lista() -> None:
    """Conferência manual da trava: um CPF calculado aqui (fora da lista de fictícios) é apontado."""
    cpf = _cpf_que_fecha_a_conta("987654321")
    assert problemas_de_lgpd(f"meu cpf é {cpf[:3]}.{cpf[3:6]}.{cpf[6:9]}-{cpf[9:]}")
    assert problemas_de_lgpd("123.456.789-09") == [], "o fictício da #497 passa"


def test_controle_a_trava_acha_um_processo_que_nao_comeca_por_zeros() -> None:
    assert problemas_de_lgpd("1234567-89.2026.8.19.0001")
    assert problemas_de_lgpd("0000088-95.2026.8.19.0010") == []


# ── O relatório ───────────────────────────────────────────────────────────────────────


def test_relatorio_tem_uma_linha_por_pergunta_e_nenhuma_regressao() -> None:
    texto = relatorio(FRASES)
    for pergunta in REGRAS:
        assert f"| {pergunta} |" in texto
    assert "REGRESSÃO" not in texto
