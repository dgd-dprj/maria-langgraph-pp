"""Ingestão e recuperação semântica dos contratos da API Verde."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from pathlib import Path
from typing import Any

from langchain_aws import BedrockEmbeddings

from .ingest_documentos import carregar_documentos
from .progresso import CallbackProgresso, ProgressoIngest
from .vector_store import ArmazenamentoVetorial

_STOPWORDS_BUSCA = frozenset(
    {
        "como",
        "para",
        "qual",
        "quais",
        "onde",
        "quando",
        "sobre",
        "pode",
        "posso",
        "precisa",
        "preciso",
        "quem",
        "fazer",
        "esse",
        "essa",
        "isso",
        "dessa",
        "desse",
        "pelo",
        "pela",
        "pelos",
        "pelas",
        "aqui",
        "mais",
        "muito",
        "tudo",
        "nada",
        "esta",
        "estao",
        "voce",
        "voces",
        "meu",
        "minha",
        "nosso",
        "nossa",
        "dela",
        "dele",
        "entao",
        "porque",
        "maria",
        "defensoria",
        "sistema",
        "fluxo",
    }
)


def _extrair_termos_busca(consulta: str) -> list[str]:
    sem_acento = "".join(ch for ch in unicodedata.normalize("NFKD", consulta.casefold()) if not unicodedata.combining(ch))
    tokens = re.findall(r"#?[a-z0-9]{3,}", sem_acento)
    termos: list[str] = []
    vistos: set[str] = set()
    for token in tokens:
        if len(token) < 4 and not token.startswith("#"):
            continue
        if token in _STOPWORDS_BUSCA:
            continue
        if len(token) >= 7:
            termo = token[:6]
        elif len(token) >= 5 and token.endswith("s"):
            termo = token[:-1]
        else:
            termo = token
        if termo not in vistos:
            vistos.add(termo)
            termos.append(termo)
    return termos


def _fundir_e_diversificar(
    vetoriais: list[dict[str, Any]],
    lexicais: list[dict[str, Any]],
    limite: int,
    total_termos: int = 0,
) -> list[dict[str, Any]]:
    k_rrf = 60.0
    scores: dict[str, float] = {}
    itens: dict[str, dict[str, Any]] = {}

    for pos, item in enumerate(vetoriais, start=1):
        tid = str(item["id"])
        itens[tid] = dict(item)
        scores[tid] = scores.get(tid, 0.0) + (1.0 / (k_rrf + pos))

    for pos, item in enumerate(lexicais, start=1):
        tid = str(item["id"])
        copia = dict(item)
        hits = int(copia.pop("hits_lexicais", 0) or 0)
        if hits >= 2 and float(copia.get("similaridade", 0.0)) < 0.26:
            copia["similaridade"] = 0.26
        if tid not in itens:
            itens[tid] = copia
        elif float(copia.get("similaridade", 0.0)) > float(itens[tid].get("similaridade", 0.0)):
            itens[tid]["similaridade"] = copia["similaridade"]
        cobertura = (hits / total_termos) if total_termos > 0 else 0.0
        bonus_cobertura = cobertura * 0.025 if hits >= 4 and cobertura >= 0.55 else 0.0
        scores[tid] = scores.get(tid, 0.0) + (0.9 / (k_rrf + pos)) + bonus_cobertura

    ordenados = [itens[tid] for tid, _ in sorted(scores.items(), key=lambda par: par[1], reverse=True)]
    selecionados: list[dict[str, Any]] = []
    fontes_vistas: set[str] = set()
    restantes: list[dict[str, Any]] = []

    for item in ordenados:
        fonte = str(item.get("fonte", ""))
        if fonte and fonte not in fontes_vistas:
            fontes_vistas.add(fonte)
            selecionados.append(item)
            if len(selecionados) == limite:
                return selecionados
        else:
            restantes.append(item)

    for item in restantes:
        selecionados.append(item)
        if len(selecionados) == limite:
            break
    return selecionados


class RecuperadorVerde:
    def __init__(self, armazenamento: ArmazenamentoVetorial, embeddings: BedrockEmbeddings) -> None:
        self.armazenamento = armazenamento
        self.embeddings = embeddings

    def indexar(
        self,
        pasta: str | Path | None = None,
        callback_progresso: CallbackProgresso | None = None,
        tamanho_lote: int = 25,
    ) -> dict[str, int]:
        """Gera embeddings apenas para documentos novos ou alterados, com acompanhamento de progresso."""
        if callback_progresso:
            callback_progresso(
                ProgressoIngest(
                    etapa="carregando",
                    mensagem="Iniciando leitura e fragmentação dos documentos...",
                )
            )

        documentos = carregar_documentos(pasta=pasta, callback_progresso=callback_progresso)

        if callback_progresso:
            callback_progresso(
                ProgressoIngest(
                    etapa="comparacao",
                    mensagem="Consultando hashes existentes no pgvector...",
                    atual=0,
                    total=len(documentos),
                )
            )

        hashes_existentes = self.armazenamento.hashes_existentes()
        alterados = [(documento, hashlib.sha256(documento.conteudo.encode("utf-8")).hexdigest()) for documento in documentos]
        pendentes = [(documento, hash_atual) for documento, hash_atual in alterados if hashes_existentes.get(documento.id) != hash_atual]
        ja_indexados = len(documentos) - len(pendentes)

        if callback_progresso:
            callback_progresso(
                ProgressoIngest(
                    etapa="comparacao",
                    mensagem=f"Verificação concluída: {len(documentos)} total, {ja_indexados} já indexados, {len(pendentes)} pendentes.",
                    atual=ja_indexados,
                    total=len(documentos),
                    detalhes={"total_documentos": len(documentos), "ja_indexados": ja_indexados, "pendentes": len(pendentes)},
                )
            )

        if pendentes:
            total_pendentes = len(pendentes)
            tamanho_lote_efetivo = max(1, tamanho_lote)
            total_lotes = (total_pendentes + tamanho_lote_efetivo - 1) // tamanho_lote_efetivo
            processados = 0

            for i in range(0, total_pendentes, tamanho_lote_efetivo):
                lote = pendentes[i : i + tamanho_lote_efetivo]
                lote_idx = (i // tamanho_lote_efetivo) + 1

                if callback_progresso:
                    msg_lote = f"Gerando embeddings: lote {lote_idx}/{total_lotes} ({processados}/{total_pendentes} concluídos)..."
                    callback_progresso(
                        ProgressoIngest(
                            etapa="embeddings",
                            mensagem=msg_lote,
                            atual=processados,
                            total=total_pendentes,
                            detalhes={"lote": lote_idx, "total_lotes": total_lotes, "lote_tamanho": len(lote)},
                        )
                    )

                docs_lote = [documento for documento, _ in lote]
                hashes_lote = [hash_atual for _, hash_atual in lote]
                textos_lote = [doc.conteudo for doc in docs_lote]

                vetores = self.embeddings.embed_documents(textos_lote)
                self.armazenamento.salvar_documentos(docs_lote, hashes_lote, vetores)

                processados += len(lote)
                if callback_progresso:
                    callback_progresso(
                        ProgressoIngest(
                            etapa="embeddings",
                            mensagem=f"Lote {lote_idx}/{total_lotes} concluído ({processados}/{total_pendentes} salvos no pgvector).",
                            atual=processados,
                            total=total_pendentes,
                            detalhes={"lote": lote_idx, "total_lotes": total_lotes, "processados": processados},
                        )
                    )

        if callback_progresso:
            callback_progresso(
                ProgressoIngest(
                    etapa="persistindo",
                    mensagem="Sincronizando pgvector e removendo documentos obsoletos...",
                    atual=len(documentos),
                    total=len(documentos),
                )
            )

        self.armazenamento.excluir_ids_ausentes({documento.id for documento in documentos})
        resumo = {"documentos": len(documentos), "embeddings_gerados": len(pendentes), "já_indexados": ja_indexados}

        if callback_progresso:
            msg_fim = f"Indexação concluída: {resumo['embeddings_gerados']} gerados, {resumo['já_indexados']} reaproveitados."
            callback_progresso(
                ProgressoIngest(
                    etapa="concluido",
                    mensagem=msg_fim,
                    atual=len(documentos),
                    total=len(documentos),
                    resumo=resumo,
                    detalhes={"resumo": resumo},
                )
            )

        return resumo

    def buscar(self, consulta: str, limite: int = 3) -> list[dict[str, Any]]:
        vetor = self.embeddings.embed_query(consulta)
        if not hasattr(self.armazenamento, "buscar_lexical"):
            return self.armazenamento.buscar(vetor, limite=limite)
        janela = max(limite * 5, 15)
        vetoriais = self.armazenamento.buscar(vetor, limite=janela)
        termos = _extrair_termos_busca(consulta)
        lexicais = self.armazenamento.buscar_lexical(vetor, termos, limite=janela) if termos else []
        if not lexicais:
            return _fundir_e_diversificar(vetoriais, [], limite=limite, total_termos=len(termos))
        return _fundir_e_diversificar(vetoriais, lexicais, limite=limite, total_termos=len(termos))


def criar_documento_de_mensagem(mensagem: str, endpoint: str = "", metodo: str = "", status_http: int | None = None) -> str:
    """Acrescenta contexto observável da chamada ao texto pesquisado."""
    partes = [f"Mensagem da API Verde: {mensagem}"]
    if endpoint:
        partes.append(f"Endpoint: {metodo.upper()} {endpoint}".strip())
    if status_http is not None:
        partes.append(f"Status HTTP: {status_http}")
    return "\n".join(partes)
