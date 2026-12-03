"""Pergunta pronta para relato curto e vago, antes da IA (#633): a função e o grafo, na produção e no release."""

from __future__ import annotations

from typing import Any

import pytest
from langgraph.types import Command

from maria.fluxos import ID_PESSOA_PRESA, ID_PROBLEMAS_PLANO_SAUDE, ID_VIOLENCIA_DOMESTICA, catalogo_para_classificacao
from maria.orquestrador import graph
from maria.orquestrador.atalho import ATALHOS, MOTIVO_PESSOA_PRESA, atalho_pela_palavra, expressao_normalizada
from maria.orquestrador.graph import RECOMECO, obter_grafo
from maria.orquestrador.relato_vago import (
    ANDAMENTO,
    NOVO,
    NUMERO_DE_PROCESSO,
    NUMERO_SOZINHO,
    OUTROS,
    PERGUNTAS,
    SAIR,
    SEGUNDA_PERGUNTA,
    SEM_PALAVRAS,
    destino_da_resposta,
    e_numero_pessoal,
    pergunta_para_relato_vago,
    por_motivo,
)
from tests.fluxos.conftest import novo_config, pergunta, texto
from tests.orquestrador.conftest import Modelo

PROCESSO = por_motivo("palavra_vaga_processo")
# Números de teste, sem pessoa por trás: o formato do CPF, de telefone e o do processo (CNJ, 20 dígitos).
CPF = "000.000.000-00"
TELEFONE = "(21) 90000-0000"
NUMERO_CNJ = "0000000-00.0000.0.00.0000"


# ── A função ──


@pytest.mark.parametrize(
    ("mensagem", "motivo"),
    [
        ("processo", "palavra_vaga_processo"),
        ("Processo?", "palavra_vaga_processo"),
        ("  MEU PROCESSO!! ", "palavra_vaga_processo"),
        ("procesu", "palavra_vaga_processo"),
        ("prosseso", "palavra_vaga_processo"),
        ("Justiça", "palavra_vaga_processo"),
        ("audiência", "palavra_vaga_audiencia"),
        ("audiencia", "palavra_vaga_audiencia"),
        ("mandado", "palavra_vaga_mandado"),
        ("recurso", "palavra_vaga_recurso"),
        ("pensão", "palavra_vaga_pensao"),
        ("pensao", "palavra_vaga_pensao"),
        ("guarda", "palavra_vaga_familia"),
        ("meu marido", "palavra_vaga_companheiro"),
        ("Delegacia", "palavra_vaga_policia"),
        ("B.O.", "palavra_vaga_policia"),
        ("meu filho", "familiar_sem_assunto"),
        ("consulta", "palavra_vaga_consulta"),
        ("exame", "palavra_vaga_exame"),
        ("que dia?", "palavra_vaga_data"),
        ("certidão", "palavra_vaga_documento"),
        ("despejo", "palavra_vaga_moradia"),
        ("INSS", "palavra_vaga_beneficio"),
        ("não funciona", "palavra_vaga_falha"),
        ("cadastro", "palavra_vaga_cadastro"),
        ("ninguém me responde", "espera_ou_reclamacao"),
        ("oi", "relato_sem_assunto"),
        ("Bom dia!", "relato_sem_assunto"),
        ("ok", "relato_sem_assunto"),
        ("obrigada", "agradecimento"),
        ("preciso de ajuda", "pedido_de_ajuda"),
        ("atendente", "pedido_de_atendimento"),
        ("falar com alguém", "pedido_de_atendimento"),
        ("socorro", "urgencia"),
        ("URGENTE!!!", "urgencia"),
    ],
)
def test_expressao_vaga_ganha_a_pergunta_do_assunto(mensagem: str, motivo: str) -> None:
    p = pergunta_para_relato_vago(mensagem)
    assert p is not None and p.motivo == motivo


@pytest.mark.parametrize("mensagem", ["?", "??", "🙏", "👍🏽", "...", "!"])
def test_so_pontuacao_ou_emoji_pede_o_assunto(mensagem: str) -> None:
    assert pergunta_para_relato_vago(mensagem) is SEM_PALAVRAS


@pytest.mark.parametrize("mensagem", [CPF, "00000000000", TELEFONE, "7", "0", "1.5", "12 34"])
def test_numero_sozinho_pede_o_assunto(mensagem: str) -> None:
    assert pergunta_para_relato_vago(mensagem) is NUMERO_SOZINHO


def test_numero_de_processo_pergunta_entre_andamento_e_pessoa_presa() -> None:
    p = pergunta_para_relato_vago(NUMERO_CNJ)
    assert p is NUMERO_DE_PROCESSO
    assert p.destinos == (ANDAMENTO, ID_PESSOA_PRESA)


@pytest.mark.parametrize(
    "mensagem",
    [
        "meu filho foi preso ontem à noite",  # frase com contexto: a IA separa
        "quero abrir um processo de pensão para meu filho",
        "processo de pensão",  # não está na lista: a IA
        "preso",  # é do atalho
        "remédio",
        "cirurgia",  # a escolha direta da #419 decide
        "",
        "   ",
    ],
)
def test_frase_com_contexto_ou_fora_da_lista_segue(mensagem: str) -> None:
    assert pergunta_para_relato_vago(mensagem) is None


@pytest.mark.parametrize("mensagem", [None, 123, ["processo"], {"mensagem": "processo"}])
def test_mensagem_que_nao_e_texto_segue(mensagem: Any) -> None:
    assert pergunta_para_relato_vago(mensagem) is None


@pytest.mark.parametrize(
    ("mensagem", "pessoal"),
    [(CPF, True), (TELEFONE, True), ("1234567", True), ("123456", False), (NUMERO_CNJ, False), ("processo 123", False), (None, False)],
)
def test_numero_pessoal(mensagem: Any, pessoal: bool) -> None:
    assert e_numero_pessoal(mensagem) is pessoal


@pytest.mark.parametrize(
    ("motivo", "resposta", "destino"),
    [
        ("palavra_vaga_processo", "Caso novo", NOVO),
        ("palavra_vaga_processo", "saber como está", ANDAMENTO),
        ("palavra_vaga_pensao", "do INSS", OUTROS),
        ("palavra_vaga_companheiro", "ele me bateu", ID_VIOLENCIA_DOMESTICA),
        ("agradecimento", "não, obrigada", SAIR),
        ("numero_de_processo", "pessoa presa", ID_PESSOA_PRESA),
        ("palavra_vaga_processo", "não sei", None),
        ("motivo_que_nao_existe", "caso novo", None),
        ("palavra_vaga_processo", None, None),
    ],
)
def test_resposta_curta_conhecida(motivo: str, resposta: Any, destino: str | None) -> None:
    assert destino_da_resposta(motivo, resposta) == destino


def test_cada_expressao_tem_uma_pergunta_so_e_nao_e_do_atalho() -> None:
    do_atalho = {e for a in ATALHOS for e in a.expressoes}
    vistas: dict[str, str] = {}
    for p in PERGUNTAS:
        for expressao in p.expressoes:
            assert expressao == expressao_normalizada(expressao), f"{expressao!r} não está normalizada"
            assert expressao not in vistas, f"{expressao!r} em {vistas.get(expressao)} e em {p.motivo}"
            assert expressao not in do_atalho, f"{expressao!r} é do atalho e da pergunta {p.motivo}"
            vistas[expressao] = p.motivo
        for resposta in p.respostas:
            assert resposta == expressao_normalizada(resposta), f"{resposta!r} não está normalizada"
    assert len({p.motivo for p in PERGUNTAS}) == len(PERGUNTAS)


def test_respostas_conhecidas_ficam_entre_os_destinos_da_pergunta() -> None:
    for p in (*PERGUNTAS, NUMERO_DE_PROCESSO):
        if p.destinos is not None:
            assert set(p.respostas.values()) <= set(p.destinos), p.motivo
        else:
            assert set(p.respostas.values()) <= {SAIR}, p.motivo


def test_pergunta_pronta_tem_texto_e_a_urgencia_traz_o_190() -> None:
    for p in (*PERGUNTAS, NUMERO_SOZINHO, NUMERO_DE_PROCESSO, SEGUNDA_PERGUNTA):
        assert p.pergunta.strip() and p.pergunta[0].isupper(), p.motivo
    assert "190" in (por_motivo("urgencia") or SEM_PALAVRAS).pergunta


@pytest.fixture(params=["producao", "release"])
def ambiente(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("MARIA_AMBIENTE", request.param)
    return str(request.param)


@pytest.mark.usefixtures("ambiente")
async def test_todo_destino_esta_no_catalogo() -> None:
    ids = {c["id"] for c in await catalogo_para_classificacao()}
    for p in (*PERGUNTAS, NUMERO_DE_PROCESSO):
        assert set(p.destinos or ()) <= ids, p.motivo
        assert set(p.respostas.values()) <= ids, p.motivo


def test_palavras_novas_do_atalho_de_pessoa_presa() -> None:
    for mensagem in ["soltura", "Alvará", "alvará de soltura", "progressão", "Progressão de regime!"]:
        assert atalho_pela_palavra(mensagem) == (ID_PESSOA_PRESA, MOTIVO_PESSOA_PRESA), mensagem
    assert atalho_pela_palavra("quero pedir a progressão de regime do meu filho") is None


def test_recomeco_limpa_a_pergunta_pronta() -> None:
    for chave in ("perguntaPronta", "perguntaProntaTexto", "respostaDaPerguntaPronta", "relatoVago"):
        assert chave in RECOMECO and RECOMECO[chave] is None


# ── O grafo ──


def _ids(r: dict[str, Any]) -> list[str]:
    return [c["id"] for c in r["candidatosRestantes"]]


@pytest.mark.usefixtures("ambiente")
@pytest.mark.parametrize("mensagem", ["processo", "Processo?", "procesu"])
async def test_relato_vago_pergunta_sem_ia_e_deixa_so_as_opcoes(modelo: Modelo, mensagem: str) -> None:
    # A IA, se fosse chamada, escolheria andamento (o caso do release em 03/12).
    modelo.classificacoes = [{"ids": [ANDAMENTO], "tokensTotal": 99}]
    r: dict[str, Any] = await obter_grafo().ainvoke({"mensagem": mensagem}, novo_config("teste-orq-vago"))
    assert PROCESSO is not None
    assert texto(r) == PROCESSO.pergunta
    assert pergunta(r) == {"pergunta": PROCESSO.pergunta, "tipo": "texto"}
    assert sorted(_ids(r)) == sorted([NOVO, ANDAMENTO, ID_PESSOA_PRESA])
    assert r["relatoVago"] == "palavra_vaga_processo"
    assert modelo.textos_classificados == [] and modelo.textos_desambiguados == []
    assert modelo.retrievals == 0
    assert r["tokensGastosConversa"] == {"input": 0, "output": 0, "total": 0}


@pytest.mark.usefixtures("ambiente")
@pytest.mark.parametrize(("resposta", "destino"), [("caso novo", NOVO), ("Saber como está", ANDAMENTO)])
async def test_resposta_conhecida_vai_direto(modelo: Modelo, resposta: str, destino: str) -> None:
    modelo.classificacoes = [{"ids": [OUTROS]}]
    grafo, config = obter_grafo(), novo_config("teste-orq-vago")
    await grafo.ainvoke({"mensagem": "processo"}, config)
    r: dict[str, Any] = await grafo.ainvoke(Command(resume=resposta), config)
    assert (r["statusFinal"], r["flowIdEscolhido"]) == ("identificado", destino)
    assert r["atalho"] == "resposta_palavra_vaga_processo"
    assert r["relatoVago"] == "palavra_vaga_processo"
    assert modelo.textos_classificados == []


@pytest.mark.usefixtures("ambiente")
async def test_resposta_do_atalho_vale_mesmo_fora_das_opcoes(modelo: Modelo) -> None:
    # "audiência" deixa andamento e pessoa presa; a pessoa responde "medida protetiva": vale o que ela disse.
    modelo.classificacoes = [{"ids": [OUTROS]}]
    grafo, config = obter_grafo(), novo_config("teste-orq-vago")
    await grafo.ainvoke({"mensagem": "audiência"}, config)
    r: dict[str, Any] = await grafo.ainvoke(Command(resume="medida protetiva"), config)
    assert r["flowIdEscolhido"] == ID_VIOLENCIA_DOMESTICA
    assert r["atalho"] == "palavra_de_violencia_domestica"
    assert modelo.textos_classificados == []


@pytest.mark.usefixtures("ambiente")
async def test_resposta_com_contexto_vai_para_a_ia_dentro_das_opcoes(modelo: Modelo) -> None:
    modelo.classificacoes = [{"ids": [ID_PESSOA_PRESA]}]
    grafo, config = obter_grafo(), novo_config("teste-orq-vago")
    await grafo.ainvoke({"mensagem": "audiência"}, config)
    r: dict[str, Any] = await grafo.ainvoke(Command(resume="é a audiência de custódia do meu filho"), config)
    assert r["flowIdEscolhido"] == ID_PESSOA_PRESA
    assert r.get("atalho") is None
    assert modelo.textos_classificados == ["audiência\né a audiência de custódia do meu filho"]
    assert r.get("perguntaPronta") is None


@pytest.mark.usefixtures("ambiente")
async def test_vaga_de_novo_ganha_a_segunda_pergunta_e_depois_a_ia(modelo: Modelo) -> None:
    modelo.classificacoes = [{"ids": [NOVO]}]
    grafo, config = obter_grafo(), novo_config("teste-orq-vago")
    await grafo.ainvoke({"mensagem": "pensão"}, config)
    r: dict[str, Any] = await grafo.ainvoke(Command(resume="oi"), config)
    assert texto(r) == SEGUNDA_PERGUNTA.pergunta
    assert sorted(_ids(r)) == sorted([NOVO, ANDAMENTO, OUTROS]), "as opções continuam as da 1ª pergunta"
    assert modelo.textos_classificados == []
    # Vaga outra vez: agora a IA, dentro das opções.
    r = await grafo.ainvoke(Command(resume="ok"), config)
    assert r["flowIdEscolhido"] == NOVO
    assert modelo.textos_classificados == ["pensão\noi\nok"]


@pytest.mark.usefixtures("ambiente")
async def test_agradecimento_e_nao_encerra(modelo: Modelo) -> None:
    grafo, config = obter_grafo(), novo_config("teste-orq-vago")
    r: dict[str, Any] = await grafo.ainvoke({"mensagem": "Obrigada!"}, config)
    assert texto(r) == "De nada! Posso ajudar em mais alguma coisa?"
    r = await grafo.ainvoke(Command(resume="não"), config)
    assert r["flowIdEscolhido"] == SAIR
    assert modelo.textos_classificados == []


@pytest.mark.usefixtures("ambiente")
async def test_oi_pergunta_e_a_resposta_vai_para_a_ia_no_catalogo_inteiro(modelo: Modelo) -> None:
    modelo.classificacoes = [{"ids": [ID_PESSOA_PRESA]}]
    grafo, config = obter_grafo(), novo_config("teste-orq-vago")
    r: dict[str, Any] = await grafo.ainvoke({"mensagem": "Oi, bom dia"}, config)
    catalogo = {c["id"] for c in await catalogo_para_classificacao()}
    assert set(_ids(r)) == catalogo
    r = await grafo.ainvoke(Command(resume="meu filho foi levado pela polícia ontem"), config)
    assert r["flowIdEscolhido"] == ID_PESSOA_PRESA
    assert len(modelo.textos_classificados) == 1


@pytest.mark.usefixtures("ambiente")
async def test_numero_pessoal_nunca_vai_para_a_ia(modelo: Modelo) -> None:
    modelo.classificacoes = [{"ids": [NOVO]}]
    grafo, config = obter_grafo(), novo_config("teste-orq-vago")
    r: dict[str, Any] = await grafo.ainvoke({"mensagem": CPF}, config)
    assert texto(r) == NUMERO_SOZINHO.pergunta
    assert r["mensagem"] == ""
    # Outro número na resposta: a 2ª pergunta, e ele também fica fora.
    r = await grafo.ainvoke(Command(resume=TELEFONE), config)
    assert texto(r) == SEGUNDA_PERGUNTA.pergunta
    r = await grafo.ainvoke(Command(resume="quero pedir pensão para meu filho"), config)
    assert r["flowIdEscolhido"] == NOVO
    assert modelo.textos_classificados == ["quero pedir pensão para meu filho"]
    assert "0000" not in r["mensagem"]


@pytest.mark.usefixtures("ambiente")
async def test_numero_de_processo_pelo_grafo(modelo: Modelo) -> None:
    grafo, config = obter_grafo(), novo_config("teste-orq-vago")
    r: dict[str, Any] = await grafo.ainvoke({"mensagem": NUMERO_CNJ}, config)
    assert texto(r) == NUMERO_DE_PROCESSO.pergunta
    assert sorted(_ids(r)) == sorted([ANDAMENTO, ID_PESSOA_PRESA])
    r = await grafo.ainvoke(Command(resume="pessoa presa"), config)
    assert r["flowIdEscolhido"] == ID_PESSOA_PRESA
    assert modelo.textos_classificados == []


@pytest.mark.usefixtures("ambiente")
async def test_cirurgia_continua_com_a_ia(modelo: Modelo) -> None:
    # Fora da pergunta pronta: a IA e a escolha direta da #419 decidem, como antes.
    modelo.classificacoes = [{"ids": [ID_PROBLEMAS_PLANO_SAUDE, "tykhe:saude"]}]
    r: dict[str, Any] = await obter_grafo().ainvoke({"mensagem": "cirurgia"}, novo_config("teste-orq-vago"))
    assert modelo.textos_classificados == ["cirurgia"]
    assert r.get("relatoVago") is None


@pytest.mark.usefixtures("ambiente")
async def test_com_uma_opcao_so_no_catalogo_vai_direto(modelo: Modelo, monkeypatch: pytest.MonkeyPatch) -> None:
    # Pessoa presa desligada: "audiência" só tem andamento, e não há o que perguntar.
    completo = await catalogo_para_classificacao()

    async def sem_pessoa_presa() -> list[Any]:
        return [c for c in completo if c["id"] != ID_PESSOA_PRESA]

    monkeypatch.setattr(graph, "catalogo_para_classificacao", sem_pessoa_presa)
    r: dict[str, Any] = await obter_grafo().ainvoke({"mensagem": "audiência"}, novo_config("teste-orq-vago"))
    assert (r["statusFinal"], r["flowIdEscolhido"]) == ("identificado", ANDAMENTO)
    assert r["atalho"] == r["relatoVago"] == "palavra_vaga_audiencia"
    assert modelo.textos_classificados == []


@pytest.mark.usefixtures("ambiente")
async def test_resposta_da_desambiguacao_da_ia_nao_usa_a_pergunta_pronta(modelo: Modelo) -> None:
    # Sem pergunta pronta, "processo" como resposta à pergunta da IA continua com a IA (o relato tinha contexto).
    modelo.classificacoes = [{"ids": [NOVO, ANDAMENTO]}, {"ids": [ANDAMENTO]}]
    grafo, config = obter_grafo(), novo_config("teste-orq-vago")
    r: dict[str, Any] = await grafo.ainvoke({"mensagem": "preciso resolver a pensão do meu filho com o pai dele"}, config)
    assert texto(r) == "Pergunta da IA?"
    r = await grafo.ainvoke(Command(resume="processo"), config)
    assert r["flowIdEscolhido"] == ANDAMENTO
    assert len(modelo.textos_classificados) == 2
