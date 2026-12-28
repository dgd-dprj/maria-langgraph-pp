"""Testes unitários de indexação do RecuperadorVerde e preservação de documentos existentes."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from rag.base import Documento
from rag.retriever import RecuperadorVerde


class ArmazenamentoEmMemoria:
    """Fake em memória do ArmazenamentoVetorial que reproduz salvar_documentos e excluir_ids_ausentes."""

    def __init__(self, iniciais: dict[str, str] | None = None) -> None:
        self.hashes: dict[str, str] = dict(iniciais or {})
        self.chamadas_exclusao: list[set[str]] = []

    def hashes_existentes(self) -> dict[str, str]:
        return dict(self.hashes)

    def salvar_documentos(
        self,
        documentos: Sequence[Documento],
        hashes: Sequence[str],
        embeddings: Sequence[Sequence[float]],
    ) -> None:
        if not (len(documentos) == len(hashes) == len(embeddings)):
            raise ValueError("Documentos, hashes e embeddings precisam ter o mesmo tamanho.")
        for documento, hash_atual in zip(documentos, hashes, strict=True):
            self.hashes[documento.id] = hash_atual

    def excluir_ids_ausentes(self, ids_validos: set[str]) -> None:
        self.chamadas_exclusao.append(set(ids_validos))
        self.hashes = {doc_id: hash_conteudo for doc_id, hash_conteudo in self.hashes.items() if doc_id in ids_validos}


class EmbeddingsFalso:
    """Fake de embeddings sem chamadas externas ao Bedrock."""

    def __init__(self) -> None:
        self.lotes: list[list[str]] = []

    def embed_documents(self, textos: list[str]) -> list[list[float]]:
        self.lotes.append(list(textos))
        return [[0.1, 0.2] for _ in textos]


def test_nova_ingestao_preserva_documentos_ja_existentes(tmp_path: Path) -> None:
    """Documentos que já estavam na base devem permanecer após uma nova ingestão."""
    armazenamento = ArmazenamentoEmMemoria(
        iniciais={"pasta-antiga-manual-pdf-trecho-1": "hash-antigo"},
    )
    embeddings = EmbeddingsFalso()
    recuperador = RecuperadorVerde(armazenamento, embeddings)  # type: ignore[arg-type]

    (tmp_path / "novo.csv").write_text("Coluna\nValor novo\n", encoding="utf-8")

    resumo = recuperador.indexar(pasta=tmp_path)

    assert resumo["documentos"] == 1
    assert resumo["embeddings_gerados"] == 1
    assert "pasta-antiga-manual-pdf-trecho-1" in armazenamento.hashes
    assert any("novo-csv" in doc_id for doc_id in armazenamento.hashes)


def test_arquivo_com_erro_pulado_nao_apaga_documentos_anteriores(tmp_path: Path) -> None:
    """Se um arquivo falhar na leitura e for pulado, os documentos anteriores continuam na base."""
    armazenamento = ArmazenamentoEmMemoria(
        iniciais={"imagem-antiga-png-trecho-1": "hash-imagem"},
    )
    embeddings = EmbeddingsFalso()
    recuperador = RecuperadorVerde(armazenamento, embeddings)  # type: ignore[arg-type]

    (tmp_path / "bom.csv").write_text("Coluna\nConteudo valido\n", encoding="utf-8")
    (tmp_path / "quebrado.pdf").write_bytes(b"nao-eh-um-pdf-valido")

    recuperador.indexar(pasta=tmp_path)

    assert "imagem-antiga-png-trecho-1" in armazenamento.hashes
    assert any("bom-csv" in doc_id for doc_id in armazenamento.hashes)
