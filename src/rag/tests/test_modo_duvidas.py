"""Testes unitários da coexistência entre o modo Verde e o modo de dúvidas com segundo agente conferidor."""

from __future__ import annotations

import os
import unittest
from contextlib import contextmanager
from typing import Any
from unittest.mock import patch

from rag.chain import ExplicadorVerde
from rag.prompt import PROMPT_CONFERENCIA, PROMPT_DUVIDAS, RECUSA_PADRAO_DUVIDAS, RECUSA_PADRAO_VERDE
from rag.retriever import RecuperadorVerde
from rag.vector_store import ArmazenamentoVetorial, _termos_tsquery_portugues


class _MensagemFalsa:
    def __init__(self, content: str, input_tokens: int = 100, output_tokens: int = 20) -> None:
        self.content = content
        self.usage_metadata = {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
        }


class _RecuperadorFalso:
    def __init__(self, resultados: list[dict[str, Any]]) -> None:
        self.resultados = resultados
        self.consultas: list[str] = []
        self.chamadas: list[tuple[str, int, bool | None]] = []

    def buscar(
        self,
        consulta: str,
        limite: int = 3,
        busca_hibrida: bool | None = None,
    ) -> list[dict[str, Any]]:
        self.consultas.append(consulta)
        self.chamadas.append((consulta, limite, busca_hibrida))
        return self.resultados[:limite]


class _ModeloSequencialFalso:
    def __init__(self, respostas: list[_MensagemFalsa]) -> None:
        self.respostas = list(respostas)
        self.prompts: list[str] = []

    def invoke(self, prompt: str) -> _MensagemFalsa:
        self.prompts.append(prompt)
        if not self.respostas:
            raise AssertionError("Mais chamadas ao modelo do que o esperado.")
        return self.respostas.pop(0)


def _trecho_exemplo(similaridade: float = 0.65) -> dict[str, Any]:
    return {
        "id": "fluxo-pomar-trecho-1",
        "conteudo": "A participação na sessão de conciliação on-line é gratuita. Envie 3 documentos em até 24 horas.",
        "fonte": "Fluxo para o POMAR.docx",
        "endpoint": "",
        "metodo": "",
        "assunto": "Fluxo para o POMAR",
        "similaridade": similaridade,
    }


class TestModoDuvidasECoexistenciaVerde(unittest.TestCase):
    def _criar_explicador(
        self,
        resultados: list[dict[str, Any]],
        respostas_modelo: list[_MensagemFalsa],
    ) -> tuple[ExplicadorVerde, _RecuperadorFalso, _ModeloSequencialFalso]:
        recuperador = _RecuperadorFalso(resultados)
        modelo = _ModeloSequencialFalso(respostas_modelo)
        with patch("rag.chain.ChatBedrockConverse", return_value=modelo):
            explicador = ExplicadorVerde(recuperador)  # type: ignore[arg-type]
        return explicador, recuperador, modelo

    def test_modo_duvidas_aprova_resposta_fundamentada_e_soma_tokens_dos_dois_agentes(self) -> None:
        explicador, recuperador, modelo = self._criar_explicador(
            [_trecho_exemplo()],
            [
                _MensagemFalsa("Não precisa pagar nada, a sessão de conciliação on-line é gratuita.", input_tokens=400, output_tokens=18),
                _MensagemFalsa(
                    "VEREDITO: APROVAR\nMOTIVO: A gratuidade consta literalmente no trecho.",
                    input_tokens=500,
                    output_tokens=22,
                ),
            ],
        )

        resultado = explicador.responder_duvida("Precisa pagar para participar da conversa de acordo?")

        self.assertEqual(recuperador.consultas, ["Precisa pagar para participar da conversa de acordo?"])
        self.assertEqual(resultado["modo"], "duvidas")
        self.assertEqual(resultado["acao"], "respondeu")
        self.assertTrue(resultado["respondeu"])
        self.assertFalse(resultado["recusou"])
        self.assertIsNone(resultado["motivo_recusa"])
        self.assertEqual(resultado["resposta"], "Não precisa pagar nada, a sessão de conciliação on-line é gratuita.")
        self.assertEqual(resultado["tokens_entrada"], 900)
        self.assertEqual(resultado["tokens_saida"], 40)
        self.assertEqual(len(resultado["trechos_usados"]), 1)
        self.assertEqual(len(modelo.prompts), 2)

    def test_segundo_agente_troca_resposta_inventada_pela_recusa_padrao(self) -> None:
        explicador, _, modelo = self._criar_explicador(
            [_trecho_exemplo()],
            [
                _MensagemFalsa("A Defensoria cobra 2 salários mínimos para o divórcio.", input_tokens=420, output_tokens=15),
                _MensagemFalsa(
                    "VEREDITO: RECUSAR\nMOTIVO: O trecho não menciona cobrança em salários mínimos nem divórcio.",
                    input_tokens=520,
                    output_tokens=25,
                ),
            ],
        )

        resultado = explicador.responder_duvida("Quanto que a Defensoria cobra de taxa para dar entrada no divórcio consensual?")

        self.assertEqual(resultado["modo"], "duvidas")
        self.assertEqual(resultado["acao"], "recusou")
        self.assertFalse(resultado["respondeu"])
        self.assertTrue(resultado["recusou"])
        self.assertEqual(resultado["motivo_recusa"], "agente_conferidor")
        self.assertEqual(resultado["resposta"], RECUSA_PADRAO_DUVIDAS)
        self.assertEqual(resultado["explicacao"], RECUSA_PADRAO_DUVIDAS)
        self.assertEqual(resultado["tokens_entrada"], 940)
        self.assertEqual(resultado["tokens_saida"], 40)
        self.assertEqual(len(modelo.prompts), 2)

    def test_recusa_do_primeiro_agente_nao_chama_segundo_agente(self) -> None:
        explicador, _, modelo = self._criar_explicador(
            [_trecho_exemplo()],
            [
                _MensagemFalsa(RECUSA_PADRAO_DUVIDAS, input_tokens=380, output_tokens=28),
            ],
        )

        resultado = explicador.responder_duvida("A defensoria abre domingo de manhã para eu levar os papéis da pensão?")

        self.assertEqual(resultado["acao"], "recusou")
        self.assertEqual(resultado["motivo_recusa"], "agente_respondedor")
        self.assertEqual(resultado["resposta"], RECUSA_PADRAO_DUVIDAS)
        self.assertEqual(resultado["tokens_entrada"], 380)
        self.assertEqual(resultado["tokens_saida"], 28)
        self.assertIsNone(resultado["chamadas"]["agente_conferidor"])
        self.assertEqual(len(modelo.prompts), 1)

    def test_sem_trechos_acima_do_limiar_recusa_sem_chamar_modelo(self) -> None:
        explicador, _, modelo = self._criar_explicador(
            [_trecho_exemplo(similaridade=0.15)],
            [],
        )

        resultado = explicador.responder_duvida("Fiz um empréstimo ontem, posso cancelar em 7 dias?")

        self.assertEqual(resultado["acao"], "recusou")
        self.assertEqual(resultado["motivo_recusa"], "sem_trechos_acima_do_limiar")
        self.assertEqual(resultado["resposta"], RECUSA_PADRAO_DUVIDAS)
        self.assertEqual(resultado["tokens_entrada"], 0)
        self.assertEqual(resultado["tokens_saida"], 0)
        self.assertEqual(resultado["trechos_usados"], [])
        self.assertEqual(len(modelo.prompts), 0)

    def test_roteamento_automatico_escolhe_modo_verde_para_requisicao_do_verde(self) -> None:
        trecho_verde = {
            "id": "get-integra-cep-trecho-1",
            "conteudo": "Endpoint: GET /integra/cep/{codigoCep}\nResposta HTTP 400: CEP inválido.",
            "fonte": "swagger.json",
            "endpoint": "/integra/cep/{codigoCep}",
            "metodo": "GET",
            "assunto": "CEP",
            "similaridade": 0.72,
        }
        explicador, recuperador, _ = self._criar_explicador(
            [trecho_verde],
            [
                _MensagemFalsa("VERDE", input_tokens=190, output_tokens=3),
                _MensagemFalsa("O CEP informado foi recusado pela validação do sistema Verde.", input_tokens=310, output_tokens=16),
            ],
        )

        resultado = explicador.explicar("CEP inválido", endpoint="/integra/cep/{codigoCep}", metodo="GET", status_http=400)

        self.assertEqual(resultado["modo"], "verde")
        self.assertIn("Mensagem da API Verde: CEP inválido", recuperador.consultas[0])
        self.assertEqual(resultado["explicacao"], "O CEP informado foi recusado pela validação do sistema Verde.")
        self.assertEqual(resultado["roteamento_modo"]["modo"], "verde")

    def test_roteamento_automatico_escolhe_modo_duvidas_para_pergunta_da_pessoa(self) -> None:
        explicador, recuperador, _ = self._criar_explicador(
            [_trecho_exemplo()],
            [
                _MensagemFalsa("DUVIDAS", input_tokens=200, output_tokens=4),
                _MensagemFalsa("São 3 documentos em até 24 horas.", input_tokens=410, output_tokens=12),
                _MensagemFalsa("VEREDITO: APROVAR\nMOTIVO: Consta nos trechos.", input_tokens=490, output_tokens=14),
            ],
        )

        resultado = explicador.explicar("Quantos documentos e qual o prazo para participar da conciliação?")

        self.assertEqual(resultado["modo"], "duvidas")
        self.assertEqual(recuperador.consultas[0], "Quantos documentos e qual o prazo para participar da conciliação?")
        self.assertEqual(resultado["acao"], "respondeu")
        self.assertEqual(resultado["resposta"], "São 3 documentos em até 24 horas.")
        self.assertEqual(resultado["roteamento_modo"]["modo"], "duvidas")

    def test_modo_verde_preserva_recusa_original_quando_sem_trechos(self) -> None:
        explicador, _, _ = self._criar_explicador([_trecho_exemplo(similaridade=0.10)], [])

        resultado = explicador.explicar("Erro desconhecido", modo="verde")

        self.assertEqual(resultado["modo"], "verde")
        self.assertEqual(resultado["explicacao"], RECUSA_PADRAO_VERDE)
        self.assertEqual(resultado["acao"], "recusou")

    def test_sem_validador_fixo_q10_encaminha_decisao_ao_conferidor(self) -> None:
        explicador, _, modelo = self._criar_explicador(
            [_trecho_exemplo()],
            [
                _MensagemFalsa(
                    'Você pode selecionar a opção "Não tenho, encerrar" para finalizar.',
                    input_tokens=390,
                    output_tokens=18,
                ),
                _MensagemFalsa(
                    "VEREDITO: RECUSAR\nMOTIVO: A resposta fala de etapa documental e não de sair da conversa.",
                    input_tokens=450,
                    output_tokens=20,
                ),
            ],
        )

        resultado = explicador.responder_duvida("Como eu faço pra cancelar e sair dessa conversa de divórcio no zap?")

        self.assertEqual(resultado["acao"], "recusou")
        self.assertTrue(resultado["recusou"])
        self.assertEqual(resultado["motivo_recusa"], "agente_conferidor")
        self.assertEqual(resultado["resposta"], RECUSA_PADRAO_DUVIDAS)
        self.assertIsNotNone(resultado["chamadas"]["agente_conferidor"])
        self.assertEqual(len(modelo.prompts), 2)

    def test_responder_duvida_repassa_limite_e_busca_hibrida_ao_recuperador(self) -> None:
        explicador, recuperador, _ = self._criar_explicador(
            [_trecho_exemplo()],
            [
                _MensagemFalsa("Envie #sair para encerrar a conversa.", input_tokens=390, output_tokens=12),
                _MensagemFalsa("VEREDITO: APROVAR\nMOTIVO: Consta nos trechos.", input_tokens=450, output_tokens=14),
            ],
        )

        resultado = explicador.responder_duvida(
            "Como eu faço pra cancelar e sair dessa conversa de divórcio no zap?",
            limite=5,
            busca_hibrida=False,
        )

        self.assertEqual(resultado["acao"], "respondeu")
        self.assertEqual(
            recuperador.chamadas,
            [("Como eu faço pra cancelar e sair dessa conversa de divórcio no zap?", 5, False)],
        )

    def test_prompts_contem_excecao_encaminhamento_e_reforco_conferidor(self) -> None:
        self.assertIn("Exceção para encaminhamento humano", PROMPT_DUVIDAS)
        self.assertIn("mesma fonte e no mesmo serviço/situação", PROMPT_CONFERENCIA)
        self.assertIn("intenção exata", PROMPT_CONFERENCIA)

    def test_interruptor_busca_hibrida_desligado_por_padrao_e_exige_true_exato(self) -> None:
        class _EmbeddingsFalso:
            def embed_query(self, texto: str) -> list[float]:
                return [0.1, 0.2]

        class _ArmazenamentoRastreado:
            def __init__(self) -> None:
                self.chamadas_lexical: list[str] = []

            def buscar(self, embedding: list[float], limite: int = 3) -> list[dict[str, Any]]:
                return [
                    {"id": "v1", "conteudo": "v1", "fonte": "A.docx", "endpoint": "", "metodo": "", "assunto": "", "similaridade": 0.45},
                ][:limite]

            def buscar_lexical(self, embedding: list[float], consulta: str, limite: int = 15) -> list[dict[str, Any]]:
                self.chamadas_lexical.append(consulta)
                return [
                    {"id": "l1", "conteudo": "l1", "fonte": "B.docx", "endpoint": "", "metodo": "", "assunto": "", "similaridade": 0.32},
                ]

        armazenamento = _ArmazenamentoRastreado()
        rec = RecuperadorVerde(armazenamento, _EmbeddingsFalso())  # type: ignore[arg-type]

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("RAG_BUSCA_HIBRIDA", None)
            rec.buscar("consulta padrao", limite=3)
        self.assertEqual(armazenamento.chamadas_lexical, [])

        with patch.dict(os.environ, {"RAG_BUSCA_HIBRIDA": "True"}):
            rec.buscar("consulta capitalizada", limite=3)
        self.assertEqual(armazenamento.chamadas_lexical, [])

        with patch.dict(os.environ, {"RAG_BUSCA_HIBRIDA": "1"}):
            rec.buscar("consulta numerica", limite=3)
        self.assertEqual(armazenamento.chamadas_lexical, [])

        with patch.dict(os.environ, {"RAG_BUSCA_HIBRIDA": "true"}):
            rec.buscar("consulta env true", limite=3)
            rec.buscar("consulta override false", limite=3, busca_hibrida=False)
        self.assertEqual(armazenamento.chamadas_lexical, ["consulta env true"])

        with patch.dict(os.environ, {"RAG_BUSCA_HIBRIDA": "false"}):
            rec.buscar("consulta override true", limite=3, busca_hibrida=True)
        self.assertEqual(armazenamento.chamadas_lexical, ["consulta env true", "consulta override true"])

    def test_busca_hibrida_rrf_preserva_multiplos_trechos_da_mesma_fonte(self) -> None:
        class _EmbeddingsFalso:
            def embed_query(self, texto: str) -> list[float]:
                return [0.1, 0.2]

        class _ArmazenamentoHibridoFalso:
            def buscar(self, embedding: list[float], limite: int = 3) -> list[dict[str, Any]]:
                return [
                    {"id": "a1", "conteudo": "a1", "fonte": "A.docx", "endpoint": "", "metodo": "", "assunto": "", "similaridade": 0.45},
                    {"id": "a2", "conteudo": "a2", "fonte": "A.docx", "endpoint": "", "metodo": "", "assunto": "", "similaridade": 0.44},
                    {"id": "b1", "conteudo": "b1", "fonte": "B.docx", "endpoint": "", "metodo": "", "assunto": "", "similaridade": 0.40},
                ][:limite]

            def buscar_lexical(self, embedding: list[float], consulta: str, limite: int = 15) -> list[dict[str, Any]]:
                return [
                    {
                        "id": "a2",
                        "conteudo": "a2",
                        "fonte": "A.docx",
                        "endpoint": "",
                        "metodo": "",
                        "assunto": "",
                        "similaridade": 0.44,
                        "relevancia_lexical": 0.8,
                    },
                    {
                        "id": "a1",
                        "conteudo": "a1",
                        "fonte": "A.docx",
                        "endpoint": "",
                        "metodo": "",
                        "assunto": "",
                        "similaridade": 0.45,
                        "relevancia_lexical": 0.6,
                    },
                ]

        rec = RecuperadorVerde(_ArmazenamentoHibridoFalso(), _EmbeddingsFalso())  # type: ignore[arg-type]

        resultado = rec.buscar("conta bronze gov br", limite=3, busca_hibrida=True)
        ids = [item["id"] for item in resultado]
        self.assertEqual(ids, ["a1", "a2", "b1"])
        self.assertTrue(resultado[0]["achou_por_palavra"])
        self.assertTrue(resultado[1]["achou_por_palavra"])
        self.assertFalse(resultado[2]["achou_por_palavra"])
        self.assertEqual(resultado[0]["similaridade"], 0.45)

    def test_achou_por_palavra_nao_contorna_limiar_no_modo_duvidas(self) -> None:
        trecho_lexical_fraco = {
            **_trecho_exemplo(similaridade=0.18),
            "achou_por_palavra": True,
        }
        explicador, _, modelo = self._criar_explicador([trecho_lexical_fraco], [])

        resultado = explicador.responder_duvida("Precisa pagar para participar da conciliação?")

        self.assertEqual(resultado["acao"], "recusou")
        self.assertEqual(resultado["motivo_recusa"], "sem_trechos_acima_do_limiar")
        self.assertEqual(resultado["resposta"], RECUSA_PADRAO_DUVIDAS)
        self.assertEqual(resultado["fontes"], [])
        self.assertEqual(len(modelo.prompts), 0)

    def test_achou_por_palavra_acima_do_limiar_preserva_similaridade_real(self) -> None:
        trecho_lexical_forte = {
            **_trecho_exemplo(similaridade=0.31),
            "achou_por_palavra": True,
        }
        explicador, _, _ = self._criar_explicador(
            [trecho_lexical_forte],
            [
                _MensagemFalsa("A sessão de conciliação on-line é gratuita.", input_tokens=400, output_tokens=15),
                _MensagemFalsa("VEREDITO: APROVAR\nMOTIVO: Consta no trecho.", input_tokens=480, output_tokens=14),
            ],
        )

        resultado = explicador.responder_duvida("Precisa pagar para participar da conciliação?")

        self.assertEqual(resultado["acao"], "respondeu")
        self.assertEqual(resultado["similaridade"], 0.31)
        self.assertEqual(resultado["fontes"][0]["similaridade"], 0.31)
        self.assertTrue(resultado["fontes"][0]["achou_por_palavra"])

    def test_modo_verde_respeita_limiar_e_desliga_busca_hibrida(self) -> None:
        trecho_verde = {
            "id": "get-integra-cep-trecho-1",
            "conteudo": "Endpoint: GET /integra/cep/{codigoCep}\nResposta HTTP 400: CEP inválido.",
            "fonte": "swagger.json",
            "endpoint": "/integra/cep/{codigoCep}",
            "metodo": "GET",
            "assunto": "CEP",
            "similaridade": 0.19,
            "achou_por_palavra": True,
        }
        explicador, recuperador, modelo = self._criar_explicador([trecho_verde], [])

        resultado = explicador.explicar_verde("CEP inválido", endpoint="/integra/cep/{codigoCep}", metodo="GET", status_http=400)

        self.assertEqual(resultado["acao"], "recusou")
        self.assertEqual(resultado["explicacao"], RECUSA_PADRAO_VERDE)
        self.assertEqual(resultado["fontes"], [])
        self.assertEqual(len(modelo.prompts), 0)
        self.assertIs(recuperador.chamadas[0][2], False)

    def test_vector_store_cria_indice_gin_e_usa_tsvector_portugues(self) -> None:
        self.assertEqual(_termos_tsquery_portugues("Como sair do divórcio? #sair"), "como | sair | do | divórcio")

        comandos_sql: list[tuple[str, Any]] = []

        class _ResultadoFalso:
            def fetchall(self) -> list[dict[str, Any]]:
                return []

        class _ConexaoFalsa:
            def execute(self, sql: str, params: Any = None) -> _ResultadoFalso:
                comandos_sql.append((sql, params))
                return _ResultadoFalso()

        class _PoolFalso:
            def open(self, wait: bool = True) -> None:
                return None

            @contextmanager
            def connection(self) -> Any:
                yield _ConexaoFalsa()

        armazenamento = ArmazenamentoVetorial.__new__(ArmazenamentoVetorial)
        armazenamento._pool = _PoolFalso()  # type: ignore[assignment]

        armazenamento.abrir()
        self.assertTrue(
            any("rag_documentos_swagger_lexical_idx" in sql and "to_tsvector('portuguese', conteudo)" in sql for sql, _ in comandos_sql)
        )

        comandos_sql.clear()
        armazenamento.buscar_lexical([0.1, 0.2], "Quero sair do divórcio #sair", limite=10)
        self.assertEqual(len(comandos_sql), 1)
        sql_busca, params_busca = comandos_sql[0]
        self.assertIn("to_tsvector('portuguese', doc.conteudo)", sql_busca)
        self.assertIn("to_tsquery('portuguese', %s)", sql_busca)
        self.assertNotIn("LIKE", sql_busca)
        self.assertEqual(params_busca[0], "quero | sair | do | divórcio")
        self.assertEqual(params_busca[3], 10)


if __name__ == "__main__":
    unittest.main()
