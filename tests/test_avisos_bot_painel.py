"""Imagem do resumo diário (#587): o PNG sai com os números certos e sem dado de pessoa."""

import importlib.util
import io
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

RAIZ = Path(__file__).resolve().parents[1]
DADOS = {
    "ok": True,
    "total": 142,
    "porFluxo": {"Pessoa presa": 96, "Violência doméstica": 31, "Plano de saúde": 15},
    "porSituacao": {"concluido": 88, "handoff_humano": 41, "em_andamento": 13},
    "porDestino": {"agendamento": 60, "atendimento_humano": 41},
    "handoffPorMotivo": {"falha_infra_verde": 19, "rg_nao_encontrado": 22},
    "errosDoSistema": {"total": 19, "porMotivo": {"falha_infra_verde": 19}},
    "tokens": 183200,
    "voltaramParaTykhe": {"total": 9, "porTipoCaso": {"outros": 6, "saude": 3}},
}


@pytest.fixture
def painel() -> Any:
    spec = importlib.util.spec_from_file_location("painel_avisos_bot", RAIZ / "infra/terraform-sp/lambdas/avisos_bot/painel.py")
    assert spec and spec.loader
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def _abrir(png: bytes) -> Image.Image:
    imagem = Image.open(io.BytesIO(png))
    imagem.load()
    return imagem


def test_o_painel_sai_em_png_na_largura_do_telegram(painel: Any) -> None:
    imagem = _abrir(
        painel.desenhar(DADOS, "Resumo de 29 de nov de 2026", "Dia fechado", {"total": 150}, "anteontem", datetime(2026, 11, 30, 8, 0))
    )
    assert imagem.format == "PNG" and imagem.width == 1080 and 900 < imagem.height < 1600


def test_a_altura_acompanha_o_conteudo(painel: Any) -> None:
    zerados: dict[str, Any] = {"porFluxo": {}, "porSituacao": {}, "porDestino": {}, "handoffPorMotivo": {}}
    vazio = {**DADOS, **zerados, "total": 0, "errosDoSistema": {"total": 0, "porMotivo": {}}}
    assert _abrir(painel.desenhar(vazio, "T", "S")).height < _abrir(painel.desenhar(DADOS, "T", "S")).height


def test_banco_fora_desenha_o_aviso_e_nao_levanta(painel: Any) -> None:
    assert _abrir(painel.desenhar({"ok": False}, "T", "S")).height < 400


def test_variacao_contra_o_periodo_anterior(painel: Any) -> None:
    assert painel._variacao(142, 150) == "−8 vs. anteontem"
    assert painel._variacao(1500, 1200, "mês anterior") == "+300 vs. mês anterior"
    assert painel._variacao(5, 5) == "igual a anteontem"
    assert painel._variacao(5, None) == ""


def test_a_fonte_do_visor_vem_no_pacote(painel: Any) -> None:
    for peso in (400, 600, 700):
        assert (painel.PASTA_DAS_FONTES / f"Archivo-{peso}.ttf").is_file()


def test_o_rotulo_da_situacao_e_atendimento_humano(painel: Any) -> None:
    assert painel._nome("handoff_humano") == "atendimento humano"
    assert painel._nome("em_andamento") == "em andamento"
