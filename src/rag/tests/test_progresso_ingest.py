"""Testes unitários para a funcionalidade de acompanhamento de progresso do ingest."""

from __future__ import annotations

import io
import json
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from rag.api import app, rastreador_ingest
from rag.base import Documento
from rag.ingest import criar_formatador_terminal
from rag.ingest_documentos import carregar_documentos
from rag.progresso import ProgressoIngest, RastreadorProgresso
from rag.retriever import RecuperadorVerde


def test_progresso_ingest_to_dict_e_campos() -> None:
    p = ProgressoIngest(
        etapa="embeddings",
        mensagem="Gerando embeddings...",
        atual=10,
        total=20,
        porcentagem=50.0,
        arquivo_atual="manual.pdf",
        em_andamento=True,
    )
    dados = p.to_dict()
    assert dados["etapa"] == "embeddings"
    assert dados["porcentagem"] == 50.0
    assert dados["atual"] == 10
    assert dados["total"] == 20
    assert dados["arquivo_atual"] == "manual.pdf"
    assert dados["em_andamento"] is True


def test_rastreador_ciclo_de_vida_completo() -> None:
    rastreador = RastreadorProgresso()
    status_inicial = rastreador.obter_status()
    assert status_inicial["em_andamento"] is False
    assert status_inicial["etapa"] == "ocioso"

    rastreador.iniciar("Iniciando teste...")
    status = rastreador.obter_status()
    assert status["em_andamento"] is True
    assert status["etapa"] == "iniciando"
    assert status["iniciado_em"] is not None

    rastreador.atualizar(
        etapa="embeddings",
        mensagem="Processando lote 1",
        atual=25,
        total=50,
        detalhes={"lote": 1},
    )
    status = rastreador.obter_status()
    assert status["etapa"] == "embeddings"
    assert status["atual"] == 25
    assert status["total"] == 50
    assert status["porcentagem"] == 50.0
    assert status["detalhes"]["lote"] == 1

    rastreador.concluir(resumo={"documentos": 50, "embeddings_gerados": 50, "já_indexados": 0})
    status_fim = rastreador.obter_status()
    assert status_fim["em_andamento"] is False
    assert status_fim["etapa"] == "concluido"
    assert status_fim["porcentagem"] == 100.0
    assert status_fim["resumo"]["documentos"] == 50


def test_rastreador_falha() -> None:
    rastreador = RastreadorProgresso()
    rastreador.iniciar()
    rastreador.falhar("Erro de conexão com o banco")
    status = rastreador.obter_status()
    assert status["em_andamento"] is False
    assert status["etapa"] == "erro"
    assert "Erro de conexão" in status["erro"]


def test_carregar_documentos_notifica_progresso(tmp_path: Path) -> None:
    doc_json = {
        "openapi": "3.0.0",
        "info": {"title": "API Teste", "version": "1.0"},
        "paths": {"/teste": {"get": {"summary": "Endpoint teste", "responses": {"200": {"description": "OK"}}}}},
    }
    (tmp_path / "swagger.json").write_text(json.dumps(doc_json), encoding="utf-8")

    eventos: list[ProgressoIngest] = []
    carregar_documentos(tmp_path, callback_progresso=eventos.append)

    etapas = [e.etapa for e in eventos]
    assert "descoberta" in etapas
    assert "carregamento" in etapas
    assert "fragmentacao" in etapas


def test_recuperador_verde_indexar_com_lotes_e_progresso(tmp_path: Path) -> None:
    mock_armazenamento = MagicMock()
    mock_armazenamento.hashes_existentes.return_value = {}
    mock_embeddings = MagicMock()
    mock_embeddings.embed_documents.side_effect = lambda textos: [[0.1] * 1024 for _ in textos]

    docs_falsos = [Documento(id=f"doc-{i}", conteudo=f"Conteúdo do documento {i}", fonte="teste.json") for i in range(1, 6)]

    recuperador = RecuperadorVerde(mock_armazenamento, mock_embeddings)
    eventos: list[ProgressoIngest] = []

    (tmp_path / "swagger.json").write_text(
        json.dumps(
            {
                "openapi": "3.0.0",
                "info": {"title": "T", "version": "1"},
                "paths": {"/t": {"get": {"responses": {"200": {"description": "ok"}}}}},
            }
        ),
        encoding="utf-8",
    )

    with patch("rag.retriever.carregar_documentos", return_value=docs_falsos):
        resumo = recuperador.indexar(
            pasta=tmp_path,
            callback_progresso=eventos.append,
            tamanho_lote=2,
        )

    assert resumo["documentos"] == 5
    assert resumo["embeddings_gerados"] == 5
    assert resumo["já_indexados"] == 0
    assert mock_embeddings.embed_documents.call_count == 3

    etapas = [e.etapa for e in eventos]
    assert "carregando" in etapas
    assert "comparacao" in etapas
    assert "embeddings" in etapas
    assert "persistindo" in etapas
    assert "concluido" in etapas


def test_formatador_terminal() -> None:
    buffer = io.StringIO()
    formatter = criar_formatador_terminal(stream=buffer, silencioso=False)

    formatter(ProgressoIngest(etapa="descoberta", mensagem="3 arquivos encontrados"))
    formatter(ProgressoIngest(etapa="carregamento", mensagem="Carregando doc.pdf", atual=1, total=3, arquivo_atual="doc.pdf"))
    formatter(
        ProgressoIngest(
            etapa="comparacao",
            mensagem="Verificando",
            detalhes={"total_documentos": 10, "ja_indexados": 5, "pendentes": 5},
        )
    )
    formatter(
        ProgressoIngest(
            etapa="embeddings",
            mensagem="Lote 1",
            atual=5,
            total=5,
            detalhes={"lote": 1, "total_lotes": 1},
        )
    )
    formatter(ProgressoIngest(etapa="persistindo", mensagem="Removendo obsoletos"))

    saida = buffer.getvalue()
    assert "Descoberta" in saida
    assert "doc.pdf" in saida
    assert "pgvector" in saida
    assert "Bedrock" in saida


def test_api_status_indexacao_e_concorrencia() -> None:
    cliente = TestClient(app)

    resposta = cliente.get("/api/index/status")
    assert resposta.status_code == 200
    dados = resposta.json()
    assert "etapa" in dados
    assert "em_andamento" in dados

    rastreador_ingest.iniciar("Teste em andamento")
    try:
        resposta_concorrente = cliente.post("/api/index")
        assert resposta_concorrente.status_code == 409
        assert "já está em andamento" in resposta_concorrente.json()["detail"]["mensagem"]
    finally:
        rastreador_ingest.concluir(resumo={})
