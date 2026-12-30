"""Traduzido de `test/orquestrador.test.ts` (develop @ 1157a6d): a mecânica da rota
POST /atendimentos/orquestrador. A classificação fica no mock
(`MOCK_CLASSIFICACAO_FLOWID`/`FLOWIDS`), e `APP_ENV=test` nunca chama o Bedrock.

Os 23 testes de develop (os 7 tipos da Tykhe contam um por tipo): 22 no PR 1 do
api e, no PR 2, o de `viaOrquestrador` (#189/#191), que responde pelo
`POST /atendimentos/respostas`, e as conferências por `GET /atendimentos/:chatId`.
"""

import re
import uuid
from collections.abc import AsyncIterator
from itertools import count
from typing import Any

import httpx
import pytest

from maria.api.pipeline import Resposta
from maria.fluxos import ID_PESSOA_PRESA, ID_PROBLEMAS_PLANO_SAUDE, ID_VIOLENCIA_DOMESTICA, catalogo_para_classificacao
from maria.fluxos.tipos_tykhe import TIPOS_TYKHE, TipoTykhe
from maria.shared import redirecionamentos_db
from maria.shared.fluxos_planejados_db import FluxoPlanejado, adicionar_planejado_de_teste, remover_planejado_de_teste
from maria.shared.perguntas_db import PerguntaArvore, obter_perguntas_store

BASE = "/atendimentos/orquestrador"
_ids = count(1)


def novo_chat_id() -> str:
    return f"teste-orq-{next(_ids)}"


def _planejado(id_: str, nome: str, categoria: int) -> FluxoPlanejado:
    return {"id": id_, "nome": nome, "descricao": nome, "idCategoriaAssuntoVerde": categoria, "palavrasChave": []}


@pytest.fixture
async def planejado() -> AsyncIterator[FluxoPlanejado]:
    fluxo = _planejado("00000000-0000-0000-0000-000000000099", "fluxo-teste-planejado", 99999)
    await adicionar_planejado_de_teste(fluxo)
    yield fluxo
    await remover_planejado_de_teste(fluxo["id"])


async def test_sem_mensagem_400(cliente: httpx.AsyncClient, auth: dict[str, str]) -> None:
    r = await cliente.post(BASE, json={}, headers=auth)
    assert r.status_code == 400


async def test_resposta_vazia_400_e_nao_500(cliente: httpx.AsyncClient, auth: dict[str, str]) -> None:
    # #185: viraria Command(resume="").
    r = await cliente.post(BASE, json={"chatId": novo_chat_id(), "resposta": ""}, headers=auth)
    assert r.status_code == 400


@pytest.mark.parametrize("mensagem", ["", None, "   ", "\n\t "])
async def test_mensagem_em_branco_vai_para_outros_sem_ia_303(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch, mensagem: str | None
) -> None:
    # #303 (opção B): vazia, nula ou só de espaços tem o mesmo resultado e não chama o grafo (0 token).
    def grafo_proibido() -> Any:
        raise AssertionError("mensagem em branco não pode chamar o grafo nem a IA")

    monkeypatch.setattr("maria.api.orquestrador.obter_grafo", grafo_proibido)
    r = await cliente.post(BASE, json={"chatId": novo_chat_id(), "mensagem": mensagem}, headers=auth)
    corpo = r.json()
    assert r.status_code == 200
    assert corpo["status"] == "redirecionado"
    assert corpo["tipoCaso"] == "outros"
    assert corpo["tokensGastos"] == {"input": 0, "output": 0, "total": 0}


@pytest.mark.parametrize("resposta", ["", "   ", "\n"])
async def test_resposta_em_branco_400_303(cliente: httpx.AsyncClient, auth: dict[str, str], resposta: str) -> None:
    r = await cliente.post(BASE, json={"chatId": novo_chat_id(), "resposta": resposta}, headers=auth)
    assert r.status_code == 400


async def test_sem_authorization_401(cliente: httpx.AsyncClient) -> None:
    r = await cliente.post(BASE, json={"mensagem": "qualquer coisa"})
    assert r.status_code == 401


async def test_nao_identifica_nenhum_fluxo_redireciona_para_outros(cliente: httpx.AsyncClient, auth: dict[str, str]) -> None:
    r = await cliente.post(BASE, json={"chatId": novo_chat_id(), "mensagem": "quero saber sobre meu carnê do IPTU"}, headers=auth)
    corpo = r.json()
    assert r.status_code == 200
    assert corpo["status"] == "redirecionado"
    assert corpo["tipoCaso"] == "outros"
    assert "flowId" not in corpo
    assert corpo["tokensGastos"] == {"input": 0, "output": 0, "total": 0}
    assert [tipo for _, tipo in redirecionamentos_db.em_memoria][-1:] == ["outros"]  # #595: conta só o tipoCaso


async def test_identifica_fluxo_planejado_grafo_padrao_conclui(
    cliente: httpx.AsyncClient, auth: dict[str, str], planejado: FluxoPlanejado, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MOCK_CLASSIFICACAO_FLOWID", planejado["id"])
    monkeypatch.setenv("ORQUESTRADOR_INCLUIR_PLANEJADOS", "true")  # #225: planejados só com a chave ligada
    r = await cliente.post(BASE, json={"chatId": novo_chat_id(), "mensagem": "preciso de um fluxo que ainda não existe"}, headers=auth)
    corpo = r.json()
    assert r.status_code == 200
    assert corpo["status"] == "concluido"
    assert corpo["flowId"] == planejado["id"], "flowId do planejado deve aparecer: o grafo padrão rodou de verdade"
    assert "sendo construíd" in corpo["resposta"].lower()


async def test_duas_categorias_planejadas_nao_misturam_estado(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    a = _planejado("00000000-0000-0000-0000-0000000000a1", "planejado-a", 88881)
    b = _planejado("00000000-0000-0000-0000-0000000000b2", "planejado-b", 88882)
    await adicionar_planejado_de_teste(a)
    await adicionar_planejado_de_teste(b)
    monkeypatch.setenv("ORQUESTRADOR_INCLUIR_PLANEJADOS", "true")
    try:
        chat_a = novo_chat_id()
        chat_b = novo_chat_id()
        monkeypatch.setenv("MOCK_CLASSIFICACAO_FLOWID", a["id"])
        res_a = await cliente.post(BASE, json={"chatId": chat_a, "mensagem": "relato A"}, headers=auth)
        monkeypatch.setenv("MOCK_CLASSIFICACAO_FLOWID", b["id"])
        res_b = await cliente.post(BASE, json={"chatId": chat_b, "mensagem": "relato B"}, headers=auth)
        assert res_a.json()["flowId"] == a["id"]
        assert res_b.json()["flowId"] == b["id"]
        assert res_a.json()["status"] == "concluido"
        assert res_b.json()["status"] == "concluido"
        # Como develop: o GET usa o chatId enviado, o que prova também que o
        # atendimento ficou gravado nele.
        get_a = await cliente.get(f"/atendimentos/{chat_a}", headers=auth)
        get_b = await cliente.get(f"/atendimentos/{chat_b}", headers=auth)
        assert get_a.json()["flowId"] == a["id"], "o GET do chatId A não vaza o flowId de B"
        assert get_b.json()["flowId"] == b["id"], "o GET do chatId B não vaza o flowId de A"
    finally:
        await remover_planejado_de_teste(a["id"])
        await remover_planejado_de_teste(b["id"])


async def test_identifica_pessoa_presa_cria_atendimento_com_flow_id(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MOCK_CLASSIFICACAO_FLOWID", ID_PESSOA_PRESA)
    chat_id = novo_chat_id()
    r = await cliente.post(BASE, json={"chatId": chat_id, "mensagem": "meu marido foi preso, queria saber do processo dele"}, headers=auth)
    corpo = r.json()
    assert r.status_code == 200
    assert corpo["status"] == "em_andamento"
    assert corpo["flowId"] == ID_PESSOA_PRESA
    assert "número do processo" in corpo["resposta"]
    # Dali em diante é o mesmo atendimento: o GET resolve pela tabela chatId→flowId.
    get = await cliente.get(f"/atendimentos/{chat_id}", headers=auth)
    assert get.status_code == 200
    assert get.json()["resposta"] == corpo["resposta"]


async def test_764_parentesco_fora_da_lista_pela_entrada_do_orquestrador_faz_perguntar(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # #764: o parentesco que a Tykhe manda em `dadosConhecidos` também passa pela conferência quando a entrada é o
    # orquestrador. "Primo de segundo grau" (fora da lista) é retirado e a Maria pergunta, em vez de voltar sem conferência.
    monkeypatch.setenv("MOCK_CLASSIFICACAO_FLOWID", ID_PESSOA_PRESA)
    chat_id = novo_chat_id()
    criado = await cliente.post(
        BASE,
        json={
            "chatId": chat_id,
            "mensagem": "preciso de ajuda sobre uma pessoa que foi presa",
            "dadosConhecidos": {"temProcesso": False, "rg": "11111111111", "parentesco": "Primo de segundo grau"},
        },
        headers=auth,
    )
    corpo = criado.json()
    assert corpo["flowId"] == ID_PESSOA_PRESA
    assert re.search("Confirma que a pessoa presa é", corpo["resposta"]), "temProcesso e rg já vieram em dadosConhecidos"
    r = await cliente.post("/atendimentos/respostas", json={"chatId": chat_id, "resposta": "Sim"}, headers=auth)
    c2 = r.json()
    assert c2["status"] == "em_andamento"
    assert re.search("parentesco", c2["resposta"]), "a conferência vale também pela entrada do orquestrador"


async def test_chat_id_de_outro_flow_id_409(cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    chat_id = novo_chat_id()
    await cliente.post("/atendimentos", json={"chatId": chat_id, "flowId": ID_PESSOA_PRESA}, headers=auth)
    monkeypatch.setenv("MOCK_CLASSIFICACAO_FLOWID", ID_VIOLENCIA_DOMESTICA)
    r = await cliente.post(BASE, json={"chatId": chat_id, "mensagem": "sou vítima de violência doméstica"}, headers=auth)
    assert r.status_code == 409


async def test_relato_ambiguo_pergunta_e_resposta_resolve(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MOCK_CLASSIFICACAO_FLOWIDS", f"{ID_PESSOA_PRESA},{ID_VIOLENCIA_DOMESTICA}")
    chat_id = novo_chat_id()
    r1 = await cliente.post(BASE, json={"chatId": chat_id, "mensagem": "relato que bate com 2 fluxos"}, headers=auth)
    c1 = r1.json()
    assert r1.status_code == 200
    assert c1["status"] == "em_andamento"
    assert "flowId" not in c1, "não deveria ter flowId enquanto ainda está desambiguando"
    assert c1["tipoResposta"] == "texto", "pergunta de desambiguação é texto livre (decisão 2026-09-11)"

    monkeypatch.setenv("MOCK_CLASSIFICACAO_FLOWIDS", ID_PESSOA_PRESA)
    r2 = await cliente.post(BASE, json={"chatId": chat_id, "resposta": "pessoa-presa"}, headers=auth)
    c2 = r2.json()
    assert r2.status_code == 200
    assert c2["flowId"] == ID_PESSOA_PRESA
    assert c2["status"] == "em_andamento", "agora é o fluxo real perguntando"


async def test_dados_conhecidos_da_1a_chamada_chegam_ao_fluxo_depois_da_desambiguacao_297(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # #297: o CPF vai só na 1ª chamada; a resposta da desambiguação volta com `{ chatId, resposta }` e o fluxo
    # identificado ali ainda recebe o CPF (guardado no checkpoint do orquestrador, #442), sem a Tykhe reenviá-lo.
    from maria.api import orquestrador as rota

    recebidos: list[dict[str, Any]] = []

    async def falso(fluxo: Any, fluxo_id: str, chat_id: str, dados: dict[str, Any], log: Any, via_orquestrador: bool = False) -> Resposta:
        recebidos.append(dict(dados))
        return Resposta(200, {"status": "em_andamento"})

    monkeypatch.setattr(rota, "criar_atendimento", falso)
    monkeypatch.setenv("MOCK_CLASSIFICACAO_FLOWIDS", f"{ID_PESSOA_PRESA},{ID_VIOLENCIA_DOMESTICA}")
    chat_id = novo_chat_id()
    r1 = await cliente.post(
        BASE,
        json={"chatId": chat_id, "mensagem": "relato que bate com 2 fluxos", "dadosConhecidos": {"cpf": "11111111111"}},
        headers=auth,
    )
    assert "flowId" not in r1.json(), "ainda desambiguando: o fluxo não abriu"
    assert recebidos == []

    monkeypatch.setenv("MOCK_CLASSIFICACAO_FLOWIDS", ID_PESSOA_PRESA)
    r2 = await cliente.post(BASE, json={"chatId": chat_id, "resposta": "pessoa-presa"}, headers=auth)
    assert r2.status_code == 200
    assert [d.get("cpf") for d in recebidos] == ["11111111111"]


async def test_sem_dados_conhecidos_a_desambiguacao_nao_inventa_cpf_297(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from maria.api import orquestrador as rota

    recebidos: list[dict[str, Any]] = []

    async def falso(fluxo: Any, fluxo_id: str, chat_id: str, dados: dict[str, Any], log: Any, via_orquestrador: bool = False) -> Resposta:
        recebidos.append(dict(dados))
        return Resposta(200, {"status": "em_andamento"})

    monkeypatch.setattr(rota, "criar_atendimento", falso)
    monkeypatch.setenv("MOCK_CLASSIFICACAO_FLOWIDS", f"{ID_PESSOA_PRESA},{ID_VIOLENCIA_DOMESTICA}")
    chat_id = novo_chat_id()
    await cliente.post(BASE, json={"chatId": chat_id, "mensagem": "relato que bate com 2 fluxos"}, headers=auth)
    monkeypatch.setenv("MOCK_CLASSIFICACAO_FLOWIDS", ID_PESSOA_PRESA)
    await cliente.post(BASE, json={"chatId": chat_id, "resposta": "pessoa-presa"}, headers=auth)
    assert len(recebidos) == 1 and "cpf" not in recebidos[0]


def _pergunta_raiz(flow_id: str, texto: str) -> PerguntaArvore:
    return {
        "id": str(uuid.uuid4()),
        "flowId": flow_id,
        "idItemCategoria": None,
        "veioDaRespostaId": None,
        "textoPergunta": texto,
        "tipo": "sim_nao",
        "opcoes": [{"id": 1, "resposta": "SIM"}, {"id": 2, "resposta": "NÃO"}],
        "ordem": 0,
    }


@pytest.mark.parametrize(
    ("texto_pp", "texto_vd", "esperado"),
    [
        ("JÁ TEM PROCESSO JUDICIAL?", "JÁ TEM PROCESSO JUDICIAL?", "JÁ TEM PROCESSO JUDICIAL?"),  # idêntica: usa o banco
        ("pergunta A", "pergunta B", "qual dessas opções descreve"),  # diferente: IA (fallback)
        ("só pessoa presa tem essa pergunta", None, "qual dessas opções descreve"),  # só 1 tem: IA
    ],
    ids=["identica_usa_o_banco", "diferente_cai_na_ia", "so_um_tem_cai_na_ia"],
)
async def test_desambiguacao_com_pergunta_raiz(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch, texto_pp: str, texto_vd: str | None, esperado: str
) -> None:
    monkeypatch.setenv("MOCK_CLASSIFICACAO_FLOWIDS", f"{ID_PESSOA_PRESA},{ID_VIOLENCIA_DOMESTICA}")
    store = await obter_perguntas_store()
    await store.inserir_pergunta(_pergunta_raiz(ID_PESSOA_PRESA, texto_pp))
    if texto_vd is not None:
        await store.inserir_pergunta(_pergunta_raiz(ID_VIOLENCIA_DOMESTICA, texto_vd))
    try:
        r = await cliente.post(BASE, json={"chatId": novo_chat_id(), "mensagem": "relato ambíguo"}, headers=auth)
        if texto_vd == texto_pp:
            # Develop: `assert.equal(resposta, "JÁ TEM PROCESSO JUDICIAL?")`, igualdade exata.
            assert r.json()["resposta"] == esperado, "deveria usar o texto real do banco, não a pergunta genérica de IA"
        else:
            # Develop: `assert.match(resposta, /qual dessas opções descreve/i)`.
            assert re.search(esperado, r.json()["resposta"], re.IGNORECASE)
    finally:
        await store.limpar_flow(ID_PESSOA_PRESA)
        await store.limpar_flow(ID_VIOLENCIA_DOMESTICA)


async def test_ambiguidade_que_nunca_resolve_vira_outros(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MOCK_CLASSIFICACAO_FLOWIDS", f"{ID_PESSOA_PRESA},{ID_VIOLENCIA_DOMESTICA}")
    chat_id = novo_chat_id()
    r = await cliente.post(BASE, json={"chatId": chat_id, "mensagem": "relato sempre ambíguo"}, headers=auth)
    assert r.json()["status"] == "em_andamento", "pergunta 1"
    for numero in range(2, 6):
        r = await cliente.post(BASE, json={"chatId": chat_id, "resposta": "não esclarece"}, headers=auth)
        assert r.json()["status"] == "em_andamento", f"pergunta {numero}"
    r = await cliente.post(BASE, json={"chatId": chat_id, "resposta": "não esclarece"}, headers=auth)
    corpo = r.json()
    assert corpo["status"] == "redirecionado", "esgotou as 5 rodadas, ainda ambíguo: desiste"
    assert corpo["tipoCaso"] == "outros"


@pytest.mark.parametrize("tipo", TIPOS_TYKHE, ids=[t.tipo_caso for t in TIPOS_TYKHE])
async def test_tipo_da_tykhe_redireciona_sem_criar_atendimento(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch, tipo: TipoTykhe
) -> None:
    monkeypatch.setenv("MOCK_CLASSIFICACAO_FLOWID", tipo.id)
    chat_id = novo_chat_id()
    r = await cliente.post(BASE, json={"chatId": chat_id, "mensagem": "relato qualquer"}, headers=auth)
    corpo = r.json()
    assert r.status_code == 200
    assert corpo["status"] == "redirecionado"
    assert corpo["tipoCaso"] == tipo.tipo_caso
    assert corpo["resposta"] == tipo.mensagem
    assert "flowId" not in corpo
    assert "metadados" not in corpo
    assert "responder" not in corpo["_links"], "nada a responder na Maria depois de redirecionar"
    assert corpo["tokensGastos"], "tokensGastos sempre presente"
    get = await cliente.get(f"/atendimentos/{chat_id}", headers=auth)
    assert get.status_code == 404, "nenhum atendimento é criado na Maria"
    assert [tipo for _, tipo in redirecionamentos_db.em_memoria][-1:] == [tipo.tipo_caso]  # #595


async def test_catalogo_com_2_implementados_e_7_tipos_da_tykhe() -> None:
    ids = [c["id"] for c in await catalogo_para_classificacao()]
    assert len(ids) == 9
    assert ID_PESSOA_PRESA in ids and ID_VIOLENCIA_DOMESTICA in ids
    assert all(t.id in ids for t in TIPOS_TYKHE)


async def test_variavel_true_devolve_os_planejados(monkeypatch: pytest.MonkeyPatch) -> None:
    fluxo = _planejado("00000000-0000-0000-0000-0000000000c3", "planejado-c", 88883)
    await adicionar_planejado_de_teste(fluxo)
    monkeypatch.setenv("ORQUESTRADOR_INCLUIR_PLANEJADOS", "true")
    try:
        assert fluxo["id"] in [c["id"] for c in await catalogo_para_classificacao()]
    finally:
        await remover_planejado_de_teste(fluxo["id"])


async def test_via_orquestrador_cpf_encontrado_pergunta_confirmacao_189_191(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Quem entra pelo orquestrador ganha a confirmação de dados (#189); quem chama
    # POST /atendimentos direto (a Tykhe) não. Mesmo CPF, mesmo mock.
    monkeypatch.setenv("MOCK_CLASSIFICACAO_FLOWID", ID_VIOLENCIA_DOMESTICA)
    monkeypatch.delenv("MOCK_CLASSIFICACAO_FLOWIDS", raising=False)
    chat_id = novo_chat_id()
    await cliente.post(BASE, json={"chatId": chat_id, "mensagem": "sou vítima de violência doméstica"}, headers=auth)

    async def responder(resposta: str) -> httpx.Response:
        return await cliente.post("/atendimentos/respostas", json={"chatId": chat_id, "resposta": resposta}, headers=auth)

    await responder("true")  # é vítima
    await responder("false")  # sem processo
    r_cpf = await responder("true")  # tem RO; sem CPF pré-preenchido: pergunta
    assert "Qual o seu CPF" in r_cpf.json()["resposta"]
    r_confirma = await responder("12345678909")
    assert "Confirma que seus dados são" in r_confirma.json()["resposta"], "via orquestrador pergunta a confirmação"
    r = await responder("sim")
    assert r.json()["status"] == "concluido"


async def test_via_orquestrador_cpf_da_tykhe_conclui_sem_confirmacao_236(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # #236 (03/11): com o CPF em dadosConhecidos, a Maria não mostra o nome do titular
    # nem pede confirmação. O contrato não muda: mesma rota, mesmos campos e status.
    monkeypatch.setenv("MOCK_CLASSIFICACAO_FLOWID", ID_VIOLENCIA_DOMESTICA)
    monkeypatch.delenv("MOCK_CLASSIFICACAO_FLOWIDS", raising=False)
    chat_id = novo_chat_id()
    corpo = {"chatId": chat_id, "mensagem": "sou vítima de violência doméstica", "dadosConhecidos": {"cpf": "11111111111"}}
    await cliente.post(BASE, json=corpo, headers=auth)

    async def responder(resposta: str) -> httpx.Response:
        return await cliente.post("/atendimentos/respostas", json={"chatId": chat_id, "resposta": resposta}, headers=auth)

    await responder("true")  # é vítima
    await responder("false")  # sem processo
    r = await responder("true")  # tem RO; o CPF veio da Tykhe: nem pergunta, nem confirmação
    assert "Confirma que seus dados são" not in r.json()["resposta"]
    assert r.json()["status"] == "concluido"


async def test_na_producao_o_plano_de_saude_nao_entra_no_catalogo_do_orquestrador() -> None:
    # #386: o orquestrador oferece o fluxo do NUDECON, mas ele está em teste (#324) e, sem
    # MARIA_AMBIENTE=release, fica fora do catálogo.
    assert ID_PROBLEMAS_PLANO_SAUDE not in [c["id"] for c in await catalogo_para_classificacao()]


async def _dados_entregues_ao_fluxo(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch, flow_id: str, corpo_extra: dict[str, Any]
) -> dict[str, Any]:
    """Roda a rota com `criar_atendimento` trocado e devolve o `dadosConhecidos` que chegaria ao fluxo."""
    from maria.api import orquestrador as rota

    capturado: dict[str, Any] = {}

    async def falso(fluxo: Any, fluxo_id: str, chat_id: str, dados: dict[str, Any], log: Any, via_orquestrador: bool = False) -> Resposta:
        capturado.update(dados)
        return Resposta(200, {"status": "em_andamento"})

    monkeypatch.setattr(rota, "criar_atendimento", falso)
    # O plano de saúde está em teste (#324): só entra no catálogo do orquestrador no release.
    monkeypatch.setenv("MARIA_AMBIENTE", "release")
    monkeypatch.setenv("MOCK_CLASSIFICACAO_FLOWID", flow_id)
    monkeypatch.delenv("MOCK_CLASSIFICACAO_FLOWIDS", raising=False)
    r = await cliente.post(
        BASE, json={"chatId": novo_chat_id(), "mensagem": "meu plano negou a cirurgia do meu pai", **corpo_extra}, headers=auth
    )
    assert r.status_code == 200
    return capturado


async def test_fluxo_com_usa_relato_recebe_o_relato_no_canal_proprio_334(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # O CPF da Tykhe (CPF de teste do Verde simulado) vai para o fluxo em `dadosConhecidos`, e o fluxo não o pergunta.
    dados = await _dados_entregues_ao_fluxo(
        cliente, auth, monkeypatch, ID_PROBLEMAS_PLANO_SAUDE, {"dadosConhecidos": {"cpf": "11111111111"}}
    )
    assert dados["relato"] == "meu plano negou a cirurgia do meu pai"


async def test_relato_em_dados_conhecidos_nao_sobrepoe_o_da_triagem_334(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    dados = await _dados_entregues_ao_fluxo(
        cliente, auth, monkeypatch, ID_PROBLEMAS_PLANO_SAUDE, {"dadosConhecidos": {"relato": "texto da Tykhe", "cpf": "00000000000"}}
    )
    assert dados["relato"] == "meu plano negou a cirurgia do meu pai"
    assert dados["cpf"] == "00000000000"


async def test_fluxo_sem_usa_relato_nao_recebe_relato_334(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    dados = await _dados_entregues_ao_fluxo(cliente, auth, monkeypatch, ID_PESSOA_PRESA, {})
    assert "relato" not in dados


async def test_relato_da_triagem_nao_vai_para_o_log_334(
    cliente: httpx.AsyncClient, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    await _dados_entregues_ao_fluxo(cliente, auth, monkeypatch, ID_PROBLEMAS_PLANO_SAUDE, {})
    saida = capsys.readouterr()
    assert "negou a cirurgia" not in saida.out + saida.err
