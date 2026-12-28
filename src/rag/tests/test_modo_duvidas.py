"""Testes unitários da coexistência entre o modo Verde e o modo de dúvidas com segundo agente conferidor."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

from rag.chain import ExplicadorVerde
from rag.prompt import PROMPT_CONFERENCIA, PROMPT_DUVIDAS, RECUSA_PADRAO_DUVIDAS, RECUSA_PADRAO_VERDE
from rag.retriever import RecuperadorVerde, _extrair_termos_busca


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

    def buscar(self, consulta: str, limite: int = 3) -> list[dict[str, Any]]:
        self.consultas.append(consulta)
        return self.resultados[:limite]


class _ModeloSequencialFalso:
    def __init__(self, respostas: list[_MensagemFalsa | Exception]) -> None:
        self.respostas = list(respostas)
        self.prompts: list[str] = []

    def invoke(self, prompt: str) -> _MensagemFalsa:
        self.prompts.append(prompt)
        if not self.respostas:
            raise AssertionError("Mais chamadas ao modelo do que o esperado.")
        proximo = self.respostas.pop(0)
        if isinstance(proximo, Exception):
            raise proximo
        return proximo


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


def _criar_explicador(
    resultados: list[dict[str, Any]],
    respostas_modelo: list[_MensagemFalsa | Exception],
) -> tuple[ExplicadorVerde, _RecuperadorFalso, _ModeloSequencialFalso]:
    recuperador = _RecuperadorFalso(resultados)
    modelo = _ModeloSequencialFalso(respostas_modelo)
    with patch("rag.chain.ChatBedrockConverse", return_value=modelo):
        explicador = ExplicadorVerde(recuperador)  # type: ignore[arg-type]
    return explicador, recuperador, modelo


def test_modo_duvidas_aprova_resposta_fundamentada_e_soma_tokens_dos_dois_agentes() -> None:
    explicador, recuperador, modelo = _criar_explicador(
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

    assert recuperador.consultas == ["Precisa pagar para participar da conversa de acordo?"]
    assert resultado["modo"] == "duvidas"
    assert resultado["acao"] == "respondeu"
    assert resultado["respondeu"] is True
    assert resultado["recusou"] is False
    assert resultado["motivo_recusa"] is None
    assert resultado["resposta"] == "Não precisa pagar nada, a sessão de conciliação on-line é gratuita."
    assert resultado["tokens_entrada"] == 900
    assert resultado["tokens_saida"] == 40
    assert len(resultado["trechos_usados"]) == 1
    assert len(modelo.prompts) == 2


def test_segundo_agente_troca_resposta_inventada_pela_recusa_padrao() -> None:
    explicador, _, modelo = _criar_explicador(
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

    assert resultado["modo"] == "duvidas"
    assert resultado["acao"] == "recusou"
    assert resultado["respondeu"] is False
    assert resultado["recusou"] is True
    assert resultado["motivo_recusa"] == "agente_conferidor"
    assert resultado["resposta"] == RECUSA_PADRAO_DUVIDAS
    assert resultado["explicacao"] == RECUSA_PADRAO_DUVIDAS
    assert resultado["tokens_entrada"] == 940
    assert resultado["tokens_saida"] == 40
    assert len(modelo.prompts) == 2


def test_recusa_do_primeiro_agente_nao_chama_segundo_agente() -> None:
    explicador, _, modelo = _criar_explicador(
        [_trecho_exemplo()],
        [
            _MensagemFalsa(RECUSA_PADRAO_DUVIDAS, input_tokens=380, output_tokens=28),
        ],
    )

    resultado = explicador.responder_duvida("A defensoria abre domingo de manhã para eu levar os papéis da pensão?")

    assert resultado["acao"] == "recusou"
    assert resultado["motivo_recusa"] == "agente_respondedor"
    assert resultado["resposta"] == RECUSA_PADRAO_DUVIDAS
    assert resultado["tokens_entrada"] == 380
    assert resultado["tokens_saida"] == 28
    assert resultado["chamadas"]["agente_conferidor"] is None
    assert len(modelo.prompts) == 1


def test_sem_trechos_acima_do_limiar_recusa_sem_chamar_modelo() -> None:
    explicador, _, modelo = _criar_explicador(
        [_trecho_exemplo(similaridade=0.15)],
        [],
    )

    resultado = explicador.responder_duvida("Fiz um empréstimo ontem, posso cancelar em 7 dias?")

    assert resultado["acao"] == "recusou"
    assert resultado["motivo_recusa"] == "sem_trechos_acima_do_limiar"
    assert resultado["resposta"] == RECUSA_PADRAO_DUVIDAS
    assert resultado["tokens_entrada"] == 0
    assert resultado["tokens_saida"] == 0
    assert resultado["trechos_usados"] == []
    assert len(modelo.prompts) == 0


def test_roteamento_automatico_escolhe_modo_verde_para_requisicao_do_verde() -> None:
    trecho_verde = {
        "id": "get-integra-cep-trecho-1",
        "conteudo": "Endpoint: GET /integra/cep/{codigoCep}\nResposta HTTP 400: CEP inválido.",
        "fonte": "swagger.json",
        "endpoint": "/integra/cep/{codigoCep}",
        "metodo": "GET",
        "assunto": "CEP",
        "similaridade": 0.72,
    }
    explicador, recuperador, _ = _criar_explicador(
        [trecho_verde],
        [
            _MensagemFalsa("VERDE", input_tokens=190, output_tokens=3),
            _MensagemFalsa("O CEP informado foi recusado pela validação do sistema Verde.", input_tokens=310, output_tokens=16),
        ],
    )

    resultado = explicador.explicar("CEP inválido", endpoint="/integra/cep/{codigoCep}", metodo="GET", status_http=400)

    assert resultado["modo"] == "verde"
    assert "Mensagem da API Verde: CEP inválido" in recuperador.consultas[0]
    assert resultado["explicacao"] == "O CEP informado foi recusado pela validação do sistema Verde."
    assert resultado["roteamento_modo"]["modo"] == "verde"


def test_roteamento_automatico_escolhe_modo_duvidas_para_pergunta_da_pessoa() -> None:
    explicador, recuperador, _ = _criar_explicador(
        [_trecho_exemplo()],
        [
            _MensagemFalsa("DUVIDAS", input_tokens=200, output_tokens=4),
            _MensagemFalsa("São 3 documentos em até 24 horas.", input_tokens=410, output_tokens=12),
            _MensagemFalsa("VEREDITO: APROVAR\nMOTIVO: Consta nos trechos.", input_tokens=490, output_tokens=14),
        ],
    )

    resultado = explicador.explicar("Quantos documentos e qual o prazo para participar da conciliação?")

    assert resultado["modo"] == "duvidas"
    assert recuperador.consultas[0] == "Quantos documentos e qual o prazo para participar da conciliação?"
    assert resultado["acao"] == "respondeu"
    assert resultado["resposta"] == "São 3 documentos em até 24 horas."
    assert resultado["roteamento_modo"]["modo"] == "duvidas"


def test_modo_verde_preserva_recusa_original_quando_sem_trechos() -> None:
    explicador, _, _ = _criar_explicador([_trecho_exemplo(similaridade=0.10)], [])

    resultado = explicador.explicar("Erro desconhecido", modo="verde")

    assert resultado["modo"] == "verde"
    assert resultado["explicacao"] == RECUSA_PADRAO_VERDE
    assert resultado["acao"] == "recusou"


def test_validacao_deterministica_recusa_encerramento_de_etapa_ao_pedir_sair_da_conversa() -> None:
    explicador, _, modelo = _criar_explicador(
        [_trecho_exemplo()],
        [
            _MensagemFalsa(
                'Você pode selecionar a opção "Não tenho, encerrar" para finalizar.',
                input_tokens=390,
                output_tokens=18,
            ),
        ],
    )

    resultado = explicador.responder_duvida("Como eu faço pra cancelar e sair dessa conversa de divórcio no zap?")

    assert resultado["acao"] == "recusou"
    assert resultado["recusou"] is True
    assert resultado["motivo_recusa"] == "validacao_deterministica"
    assert resultado["resposta"] == RECUSA_PADRAO_DUVIDAS
    assert resultado["chamadas"]["agente_conferidor"] is None
    assert len(modelo.prompts) == 1


def test_validacao_deterministica_permite_resposta_que_informa_comando_sair() -> None:
    explicador, _, modelo = _criar_explicador(
        [_trecho_exemplo()],
        [
            _MensagemFalsa("Envie #sair para encerrar a conversa.", input_tokens=390, output_tokens=12),
            _MensagemFalsa("VEREDITO: APROVAR\nMOTIVO: Consta nos trechos.", input_tokens=450, output_tokens=14),
        ],
    )

    resultado = explicador.responder_duvida("Como eu faço pra cancelar e sair dessa conversa no zap?")

    assert resultado["acao"] == "respondeu"
    assert resultado["resposta"] == "Envie #sair para encerrar a conversa."
    assert len(modelo.prompts) == 2


def test_prompts_contem_excecao_encaminhamento_e_reforco_conferidor() -> None:
    assert "Exceção para encaminhamento humano" in PROMPT_DUVIDAS
    assert "mesma fonte e no mesmo serviço/situação" in PROMPT_CONFERENCIA
    assert "intenção exata" in PROMPT_CONFERENCIA


def test_busca_hibrida_diversifica_fontes_e_promove_match_lexical() -> None:
    class _EmbeddingsFalso:
        def embed_query(self, texto: str) -> list[float]:
            return [0.1, 0.2]

    class _ArmazenamentoHibridoFalso:
        def buscar(self, embedding: list[float], limite: int = 3) -> list[dict[str, Any]]:
            return [
                {"id": "a1", "conteudo": "a1", "fonte": "A.docx", "endpoint": "", "metodo": "", "assunto": "", "similaridade": 0.45},
                {"id": "a2", "conteudo": "a2", "fonte": "A.docx", "endpoint": "", "metodo": "", "assunto": "", "similaridade": 0.44},
                {"id": "a3", "conteudo": "a3", "fonte": "A.docx", "endpoint": "", "metodo": "", "assunto": "", "similaridade": 0.43},
                {"id": "b1", "conteudo": "b1", "fonte": "B.docx", "endpoint": "", "metodo": "", "assunto": "", "similaridade": 0.40},
            ][:limite]

        def buscar_lexical(self, embedding: list[float], termos: list[str], limite: int = 15) -> list[dict[str, Any]]:
            return [
                {
                    "id": "ocr1",
                    "conteudo": "motorista deaplicativo",
                    "fonte": "08.jpeg",
                    "endpoint": "",
                    "metodo": "",
                    "assunto": "",
                    "similaridade": 0.18,
                    "hits_lexicais": 2,
                },
            ]

    rec = RecuperadorVerde(_ArmazenamentoHibridoFalso(), _EmbeddingsFalso())  # type: ignore[arg-type]
    termos = _extrair_termos_busca("Qual modelo quando motorista de aplicativo?")
    assert "motori" in termos
    assert "aplica" in termos

    resultado = rec.buscar("Qual modelo quando motorista de aplicativo?", limite=3)
    ids = [item["id"] for item in resultado]
    assert len(ids) == 3
    assert "ocr1" in ids
    assert "b1" in ids
    ocr_item = next(item for item in resultado if item["id"] == "ocr1")
    assert ocr_item["similaridade"] == 0.18
    assert ocr_item["achou_por_palavra"] is True
    b1_item = next(item for item in resultado if item["id"] == "b1")
    assert b1_item["achou_por_palavra"] is False


def test_achou_por_palavra_permite_responder_preservando_similaridade_real() -> None:
    trecho_lexical = {
        **_trecho_exemplo(similaridade=0.18),
        "achou_por_palavra": True,
    }
    explicador, _, _ = _criar_explicador(
        [trecho_lexical],
        [
            _MensagemFalsa("A sessão de conciliação on-line é gratuita.", input_tokens=400, output_tokens=15),
            _MensagemFalsa("VEREDITO: APROVAR\nMOTIVO: Consta no trecho.", input_tokens=480, output_tokens=14),
        ],
    )

    resultado = explicador.responder_duvida("Precisa pagar para participar da conciliação?")

    assert resultado["acao"] == "respondeu"
    assert resultado["similaridade"] == 0.18
    assert resultado["fontes"][0]["similaridade"] == 0.18
    assert resultado["fontes"][0]["achou_por_palavra"] is True


def test_modo_verde_aceita_trecho_achado_por_palavra_preservando_similaridade_real() -> None:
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
    explicador, _, _ = _criar_explicador(
        [trecho_verde],
        [
            _MensagemFalsa("O CEP informado foi recusado pela validação do sistema Verde.", input_tokens=300, output_tokens=16),
        ],
    )

    resultado = explicador.explicar_verde("CEP inválido", endpoint="/integra/cep/{codigoCep}", metodo="GET", status_http=400)

    assert resultado["acao"] == "respondeu"
    assert resultado["similaridade"] == 0.19
    assert resultado["fontes"][0]["similaridade"] == 0.19
    assert resultado["fontes"][0]["achou_por_palavra"] is True


def test_falha_do_agente_conferidor_vira_recusa_padrao_em_vez_de_excecao() -> None:
    explicador, _, modelo = _criar_explicador(
        [_trecho_exemplo()],
        [
            _MensagemFalsa("A participação na sessão de conciliação on-line é gratuita.", input_tokens=400, output_tokens=16),
            TimeoutError("Tempo esgotado ao chamar o conferidor no Bedrock"),
        ],
    )

    resultado = explicador.responder_duvida("Precisa pagar para participar da conciliação?")

    assert resultado["modo"] == "duvidas"
    assert resultado["acao"] == "recusou"
    assert resultado["respondeu"] is False
    assert resultado["recusou"] is True
    assert resultado["motivo_recusa"] == "erro_agente_conferidor"
    assert resultado["resposta"] == RECUSA_PADRAO_DUVIDAS
    assert resultado["explicacao"] == RECUSA_PADRAO_DUVIDAS
    assert resultado["tokens_entrada"] == 400
    assert resultado["tokens_saida"] == 16
    assert resultado["chamadas"]["agente_conferidor"]["aprovada"] is False
    assert "Tempo esgotado" in resultado["chamadas"]["agente_conferidor"]["erro"]
    assert len(modelo.prompts) == 2


def test_rota_duvidas_devolve_recusa_quando_conferidor_falha_sem_erro_500() -> None:
    from fastapi.testclient import TestClient

    import rag.api as api_mod

    explicador, _, _ = _criar_explicador(
        [_trecho_exemplo()],
        [
            _MensagemFalsa("A participação é gratuita.", input_tokens=300, output_tokens=10),
            TimeoutError("Read timed out"),
        ],
    )

    cliente = TestClient(api_mod.app)
    with patch.object(api_mod, "explicador", explicador):
        resposta = cliente.post("/api/duvidas", json={"pergunta": "Precisa pagar?"})

    assert resposta.status_code == 200
    dados = resposta.json()
    assert dados["acao"] == "recusou"
    assert dados["recusou"] is True
    assert dados["resposta"] == RECUSA_PADRAO_DUVIDAS
