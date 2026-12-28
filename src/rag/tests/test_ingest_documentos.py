"""Testes unitários de ingestão de documentos (OpenAPI, HTML, PDF, DOCX, Excel e imagens)."""

from __future__ import annotations

import json
import struct
import zipfile
import zlib
from pathlib import Path
from unittest.mock import patch

import pytest

from rag.ingest_documentos import (
    EXTENSOES_SUPORTADAS,
    carregar_documento_arquivo,
    carregar_documentos,
    documentos_de_docx,
    documentos_de_excel,
    documentos_de_imagem,
    documentos_de_pdf,
)


def _criar_docx_exemplo(caminho: Path, paragrafo: str, celulas: tuple[str, str]) -> None:
    xml_documento = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
    <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
      <w:body>
        <w:p><w:r><w:t>{paragrafo}</w:t></w:r></w:p>
        <w:tbl>
          <w:tr>
            <w:tc><w:p><w:r><w:t>{celulas[0]}</w:t></w:r></w:p></w:tc>
            <w:tc><w:p><w:r><w:t>{celulas[1]}</w:t></w:r></w:p></w:tc>
          </w:tr>
        </w:tbl>
      </w:body>
    </w:document>
    """
    with zipfile.ZipFile(caminho, "w") as pacote:
        pacote.writestr("word/document.xml", xml_documento)


def _criar_xlsx_exemplo(caminho: Path) -> None:
    workbook_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"
              xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
      <sheets>
        <sheet name="Atendimentos" sheetId="1" r:id="rId1"/>
      </sheets>
    </workbook>
    """
    rels_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
      <Relationship Id="rId1" Target="worksheets/sheet1.xml"/>
    </Relationships>
    """
    shared_strings_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
      <si><t>Código</t></si>
      <si><t>Orientação</t></si>
      <si><t>Prazo de contestação de 15 dias</t></si>
    </sst>
    """
    sheet1_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
      <sheetData>
        <row r="1">
          <c r="A1" t="s"><v>0</v></c>
          <c r="B1" t="s"><v>1</v></c>
        </row>
        <row r="2">
          <c r="A2" t="inlineStr"><is><t>ERR-404</t></is></c>
          <c r="B2" t="s"><v>2</v></c>
        </row>
      </sheetData>
    </worksheet>
    """
    with zipfile.ZipFile(caminho, "w") as pacote:
        pacote.writestr("xl/workbook.xml", workbook_xml)
        pacote.writestr("xl/_rels/workbook.xml.rels", rels_xml)
        pacote.writestr("xl/sharedStrings.xml", shared_strings_xml)
        pacote.writestr("xl/worksheets/sheet1.xml", sheet1_xml)


def _criar_pdf_exemplo(caminho: Path, texto: str) -> None:
    fluxo_bt = f"BT /F1 12 Tf 72 720 Td ({texto}) Tj ET".encode("latin-1")
    comprimido = zlib.compress(fluxo_bt)
    conteudo_pdf = (
        b"%PDF-1.4\n"
        b"1 0 obj << /Length "
        + str(len(comprimido)).encode("ascii")
        + b" /Filter /FlateDecode >>\nstream\n"
        + comprimido
        + b"\nendstream\nendobj\n%%EOF\n"
    )
    caminho.write_bytes(conteudo_pdf)


def _criar_png_com_texto(caminho: Path, texto: str) -> None:
    assinatura = b"\x89PNG\r\n\x1a\n"
    dados_text = b"Description\x00" + texto.encode("latin-1")
    chunk_text = struct.pack(">I", len(dados_text)) + b"tEXt" + dados_text + b"\x00\x00\x00\x00"
    chunk_iend = struct.pack(">I", 0) + b"IEND\xaeB`\x82"
    caminho.write_bytes(assinatura + chunk_text + chunk_iend)


def test_extensoes_suportadas_incluem_pdf_docx_excel_e_imagens() -> None:
    for ext in (".pdf", ".docx", ".xlsx", ".csv", ".png", ".jpg", ".jpeg", ".webp"):
        assert ext in EXTENSOES_SUPORTADAS


def test_documentos_de_docx_extrai_paragrafos_tabelas_e_omite_pii(tmp_path: Path) -> None:
    arquivo = tmp_path / "Manual Atendimento.docx"
    _criar_docx_exemplo(
        arquivo,
        "Orientação sobre erro de cadastro para CPF 123.456.789-01.",
        ("Campo", "Obrigatório no Verde"),
    )
    docs = documentos_de_docx(arquivo)
    assert len(docs) == 1
    assert docs[0].fonte == "Manual Atendimento.docx"
    assert "[CPF omitido]" in docs[0].conteudo
    assert "123.456.789-01" not in docs[0].conteudo
    assert "Campo | Obrigatório no Verde" in docs[0].conteudo


def test_documentos_de_excel_extrai_xlsx_e_csv(tmp_path: Path) -> None:
    arquivo_xlsx = tmp_path / "tabela_erros.xlsx"
    _criar_xlsx_exemplo(arquivo_xlsx)
    docs_xlsx = documentos_de_excel(arquivo_xlsx)
    assert len(docs_xlsx) == 1
    assert "Planilha: Atendimentos" in docs_xlsx[0].conteudo
    assert "Código: ERR-404 | Orientação: Prazo de contestação de 15 dias" in docs_xlsx[0].conteudo

    arquivo_csv = tmp_path / "contatos.csv"
    arquivo_csv.write_text("Setor;Responsavel\nTriagem;pessoa@defensoria.rj.def.br\n", encoding="utf-8")
    docs_csv = documentos_de_excel(arquivo_csv)
    assert len(docs_csv) == 1
    assert "Setor: Triagem | Responsavel: [e-mail omitido]" in docs_csv[0].conteudo


def test_documentos_de_pdf_extrai_fluxo_comprimido(tmp_path: Path) -> None:
    arquivo_pdf = tmp_path / "fluxo-agendamento.pdf"
    _criar_pdf_exemplo(arquivo_pdf, "Agendamento presencial na comarca do Rio de Janeiro")
    docs_pdf = documentos_de_pdf(arquivo_pdf)
    assert len(docs_pdf) == 1
    assert docs_pdf[0].fonte == "fluxo-agendamento.pdf"
    assert "Agendamento presencial na comarca do Rio de Janeiro" in docs_pdf[0].conteudo


def test_documentos_de_imagem_usa_ocr_local_ou_metadados(tmp_path: Path) -> None:
    arquivo_png = tmp_path / "captura_erro.png"
    _criar_png_com_texto(arquivo_png, "Mensagem de falha no envio de anexo")
    with patch("rag.ingest_documentos._extrair_texto_ocr_local", return_value="Erro 422: CPF invalido"):
        docs_img = documentos_de_imagem(arquivo_png)
    assert len(docs_img) == 1
    assert "Erro 422: CPF invalido" in docs_img[0].conteudo
    assert "Mensagem de falha no envio de anexo" in docs_img[0].conteudo


def test_carregar_documentos_combina_swagger_e_novos_formatos_na_pasta(tmp_path: Path) -> None:
    swagger = {
        "openapi": "3.0.0",
        "info": {"title": "API Verde Teste", "version": "1.0"},
        "paths": {
            "/integra/cep/{cep}": {
                "get": {
                    "summary": "Consulta CEP",
                    "responses": {"200": {"description": "OK"}},
                }
            }
        },
    }
    (tmp_path / "swagger.json").write_text(json.dumps(swagger), encoding="utf-8")
    _criar_docx_exemplo(tmp_path / "guia.docx", "Texto do guia em Word", ("ColA", "ColB"))
    _criar_xlsx_exemplo(tmp_path / "planilha.xlsx")
    _criar_pdf_exemplo(tmp_path / "manual.pdf", "Conteudo do manual em PDF")
    _criar_png_com_texto(tmp_path / "tela.png", "Texto extraido da imagem PNG")

    with patch("rag.ingest_documentos._extrair_texto_ocr_local", return_value=""):
        fragmentos = carregar_documentos(tmp_path)

    fontes = {doc.fonte for doc in fragmentos}
    assert fontes == {"swagger.json", "guia.docx", "planilha.xlsx", "manual.pdf", "tela.png"}


def test_extensao_xls_nao_e_aceita_na_ingestao(tmp_path: Path) -> None:
    assert ".xls" not in EXTENSOES_SUPORTADAS

    arquivo_xls = tmp_path / "legado.xls"
    arquivo_xls.write_bytes(b"conteudo-binario-xls")
    with pytest.raises(ValueError):
        carregar_documento_arquivo(arquivo_xls)


def test_imagem_sem_texto_e_pulada_e_registrada_sem_derrubar_ingestao(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    (tmp_path / "valido.csv").write_text("Coluna\nInformacao valida\n", encoding="utf-8")
    # PNG mínimo válido sem chunks de texto
    png_vazio = b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 0) + b"IEND\xaeB`\x82"
    (tmp_path / "sem_texto.png").write_bytes(png_vazio)

    with (
        caplog.at_level("WARNING"),
        patch("rag.ingest_documentos._extrair_texto_ocr_local", return_value=""),
    ):
        fragmentos = carregar_documentos(tmp_path)

    fontes = {doc.fonte for doc in fragmentos}
    assert fontes == {"valido.csv"}
    assert any("sem_texto.png" in reg.getMessage() for reg in caplog.records)


def test_dois_arquivos_com_mesmo_nome_em_pastas_diferentes_geram_ids_distintos(tmp_path: Path) -> None:
    pasta_a = tmp_path / "pasta_a"
    pasta_b = tmp_path / "pasta_b"
    pasta_a.mkdir()
    pasta_b.mkdir()
    _criar_pdf_exemplo(pasta_a / "manual.pdf", "Conteudo da pasta A")
    _criar_pdf_exemplo(pasta_b / "manual.pdf", "Conteudo da pasta B")

    fragmentos = carregar_documentos(tmp_path)

    ids = [doc.id for doc in fragmentos]
    assert len(ids) == 2
    assert len(set(ids)) == 2
    assert any("pasta-a" in doc_id for doc_id in ids)
    assert any("pasta-b" in doc_id for doc_id in ids)
