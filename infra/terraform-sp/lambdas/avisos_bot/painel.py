"""Imagem do resumo diário (#587): um painel no visual do Visor Maria (tema claro), feito com Pillow.

Só agregados: o desenho recebe o corpo de `GET /status/hoje?dia=` (contagens por assunto, destino, motivo e tipoCaso) e nunca
dado de pessoa. As cores e a fonte (Archivo) são as do `painel.css` do visor-maria, tema claro; mudou lá, mude aqui.
"""

from __future__ import annotations

import io
from datetime import datetime
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

LARGURA = 1080
MARGEM = 40
FUNDO = "#ffffff"
SUPERFICIE_ALTA = "#f5f4e9"
BORDA = "#e6e9e2"
TEXTO = "#1d2a24"
SUAVE = "#55605a"
FRACO = "#8a948d"
BOM = "#114e2f"
RUIM = "#b3261e"
ATENCAO = "#c98a12"
AZUL = "#2f6f8f"
DOURADO = "#9b8748"
FUNDO_RUIM = "#fdeceb"
BORDA_RUIM = "#f2c2bd"
CORES_DAS_BARRAS = (BOM, AZUL, DOURADO, ATENCAO, "#c9cec5")
PASTA_DAS_FONTES = Path(__file__).resolve().parent / "fontes"


def _fonte(tamanho: int, peso: int = 400) -> Any:
    try:
        return ImageFont.truetype(str(PASTA_DAS_FONTES / f"Archivo-{peso}.ttf"), tamanho)
    except OSError:
        return ImageFont.load_default(tamanho)  # sem a fonte empacotada o painel sai, só com outra letra


def _numero(n: int) -> str:
    return f"{n:,}".replace(",", ".")


ROTULOS = {"handoff_humano": "atendimento humano"}


def _nome(chave: str) -> str:
    """Rótulo exibido de um valor interno da API (o valor em si não muda)."""
    return ROTULOS.get(chave) or chave.replace("_", " ")


def _pares(contagens: Any) -> list[tuple[str, int]]:
    if not isinstance(contagens, dict):
        return []
    return sorted(
        ((str(k), v) for k, v in contagens.items() if isinstance(v, int) and not isinstance(v, bool)), key=lambda p: (-p[1], p[0])
    )


def _cortar(desenho: ImageDraw.ImageDraw, texto: str, fonte: Any, largura: int) -> str:
    if desenho.textlength(texto, font=fonte) <= largura:
        return texto
    while texto and desenho.textlength(texto + "…", font=fonte) > largura:
        texto = texto[:-1]
    return texto + "…"


def _cartao(
    desenho: ImageDraw.ImageDraw, caixa: tuple[int, int, int, int], rotulo: str, valor: str, nota: str = "", tom: str = TEXTO
) -> None:
    esquerda, topo, direita, base = caixa
    perigo = tom == RUIM
    desenho.rounded_rectangle(caixa, radius=10, fill=FUNDO_RUIM if perigo else SUPERFICIE_ALTA, outline=BORDA_RUIM if perigo else BORDA)
    desenho.text(
        (esquerda + 16, topo + 14), _cortar(desenho, rotulo, _fonte(15, 600), direita - esquerda - 32), font=_fonte(15, 600), fill=SUAVE
    )
    desenho.text((esquerda + 16, topo + 38), valor, font=_fonte(38, 700), fill=tom)
    if nota:
        desenho.text((esquerda + 16, base - 28), _cortar(desenho, nota, _fonte(13), direita - esquerda - 32), font=_fonte(13), fill=FRACO)


def _bloco_de_barras(
    desenho: ImageDraw.ImageDraw, topo: int, titulo: str, pares: list[tuple[str, int]], vazio: str, cor: str | None = None
) -> int:
    """Um cartão largo com uma barra horizontal por linha; devolve a base do cartão."""
    altura = 64 + 34 * max(len(pares), 1)
    caixa = (MARGEM, topo, LARGURA - MARGEM, topo + altura)
    desenho.rounded_rectangle(caixa, radius=10, fill=FUNDO, outline=BORDA)
    desenho.text((MARGEM + 20, topo + 16), titulo, font=_fonte(17, 600), fill=TEXTO)
    if not pares:
        desenho.text((MARGEM + 20, topo + 52), vazio, font=_fonte(15), fill=FRACO)
        return topo + altura
    maior = max(n for _, n in pares) or 1
    x_barra, largura_barra = MARGEM + 300, LARGURA - 2 * MARGEM - 300 - 90
    for i, (nome, n) in enumerate(pares):
        y = topo + 52 + 34 * i
        desenho.text((MARGEM + 20, y), _cortar(desenho, _nome(nome), _fonte(15), 260), font=_fonte(15), fill=SUAVE)
        comprimento = max(6, round(largura_barra * n / maior))
        desenho.rounded_rectangle((x_barra, y + 3, x_barra + comprimento, y + 21), radius=5, fill=cor or CORES_DAS_BARRAS[min(i, 4)])
        desenho.text((x_barra + comprimento + 10, y), _numero(n), font=_fonte(15, 700), fill=TEXTO)
    return topo + altura


def _variacao(atual: int, anterior: Any, rotulo: str = "anteontem") -> str:
    if not isinstance(anterior, int) or isinstance(anterior, bool):
        return ""
    diferenca = atual - anterior
    return f"igual a {rotulo}" if diferenca == 0 else f"{'+' if diferenca > 0 else '−'}{_numero(abs(diferenca))} vs. {rotulo}"


def desenhar(
    dados: dict[str, Any],
    titulo: str,
    subtitulo: str,
    anterior: dict[str, Any] | None = None,
    rotulo_anterior: str = "anteontem",
    lido_em: datetime | None = None,
    vazio: str = "Nenhum atendimento neste período.",
) -> bytes:
    """O PNG do painel. `dados` e `anterior` são corpos de `/status/hoje` (com `?dia=`, `?mes=` ou sem parâmetro)."""
    total = dados["total"] if dados.get("ok") is True and isinstance(dados.get("total"), int) else None
    tykhe_dados = dados.get("voltaramParaTykhe") if isinstance(dados.get("voltaramParaTykhe"), dict) else {}
    erros_dados = dados.get("errosDoSistema") if isinstance(dados.get("errosDoSistema"), dict) else {}
    linhas = [len(_pares(dados.get(c))) for c in ("porFluxo", "porSituacao", "porDestino", "handoffPorMotivo")]
    linhas += [len(_pares(erros_dados.get("porMotivo"))), len(_pares(tykhe_dados.get("porTipoCaso")))]
    # todas as linhas de todas as seções cabem: nenhuma contagem fica de fora do painel
    altura_total = 140 + 112 + 24 + sum(64 + 34 * max(n, 1) + 16 for n in linhas) + 80
    imagem = Image.new("RGB", (LARGURA, max(1600, altura_total)), FUNDO)
    d = ImageDraw.Draw(imagem)
    d.text((MARGEM, 34), "Visor Maria", font=_fonte(14, 600), fill=BOM)
    d.text((MARGEM, 54), titulo, font=_fonte(32, 700), fill=TEXTO)
    d.text((MARGEM, 98), subtitulo, font=_fonte(15), fill=SUAVE)
    topo = 140
    if total is None:
        d.rounded_rectangle((MARGEM, topo, LARGURA - MARGEM, topo + 90), radius=10, fill=FUNDO_RUIM, outline=BORDA_RUIM)
        d.text((MARGEM + 20, topo + 30), "Não consegui consultar o banco para este período.", font=_fonte(20, 600), fill=RUIM)
        return _png(imagem, topo + 130)

    erros = dados.get("errosDoSistema") if isinstance(dados.get("errosDoSistema"), dict) else {}
    tykhe = dados.get("voltaramParaTykhe") if isinstance(dados.get("voltaramParaTykhe"), dict) else {}
    humano = sum(n for _, n in _pares(dados.get("handoffPorMotivo")))
    concluidos = dict(_pares(dados.get("porSituacao"))).get("concluido", 0)
    cartoes = [
        ("Atendimentos", _numero(total), _variacao(total, (anterior or {}).get("total"), rotulo_anterior), TEXTO),
        ("Concluídos", _numero(concluidos), "", BOM),
        ("Foram ao humano", _numero(humano), "", TEXTO),
        ("Erros do sistema", _numero(erros.get("total", 0)), "", RUIM if erros.get("total", 0) else BOM),
        ("Voltaram p/ a Tykhe", _numero(tykhe.get("total", 0)), "", TEXTO),
    ]
    largura_cartao = (LARGURA - 2 * MARGEM - 4 * 14) // 5
    for i, (rotulo, valor, nota, tom) in enumerate(cartoes):
        esquerda = MARGEM + i * (largura_cartao + 14)
        _cartao(d, (esquerda, topo, esquerda + largura_cartao, topo + 112), rotulo, valor, nota, tom)
    topo += 112 + 24
    vazio = vazio if total == 0 else "Nenhum."
    for rotulo, chave, cor in (
        ("Por assunto", "porFluxo", None),
        ("Situação", "porSituacao", None),
        ("Para onde foram", "porDestino", None),
        ("Atendimento humano, por motivo", "handoffPorMotivo", ATENCAO),
    ):
        topo = _bloco_de_barras(d, topo, rotulo, _pares(dados.get(chave)), vazio, cor) + 16
    topo = _bloco_de_barras(d, topo, "Erros do sistema, por motivo", _pares(erros.get("porMotivo")), "Nenhum erro do sistema.", RUIM) + 16
    topo = _bloco_de_barras(d, topo, "Voltaram para a Tykhe, por tipoCaso", _pares(tykhe.get("porTipoCaso")), "Nenhum.", AZUL) + 16
    rodape = f"Tokens gastos: {_numero(int(dados.get('tokens') or 0))}"
    if lido_em is not None:
        rodape += f" · lido em {lido_em:%d/%m %H:%M} · fonte: banco da Maria (produção)"
    d.text((MARGEM, topo + 4), rodape, font=_fonte(14), fill=FRACO)
    return _png(imagem, topo + 44)


def _png(imagem: Image.Image, altura: int) -> bytes:
    saida = io.BytesIO()
    imagem.crop((0, 0, LARGURA, altura)).save(saida, format="PNG", optimize=True)
    return saida.getvalue()
