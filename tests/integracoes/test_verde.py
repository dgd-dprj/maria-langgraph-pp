"""Verde: tradução de `src/integracoes/verde.test.ts` (8 testes de retry) e os
testes novos da spec do módulo integracoes (#219), com transporte falso, sem rede.

Os valores de referência de escape e de corpo foram calculados com o
encodeURIComponent e o JSON.stringify do Node (develop).
"""

import asyncio
import json
from collections.abc import AsyncIterator

import httpx
import pytest

from maria.integracoes import verde
from maria.integracoes.cliente_http import criar_cliente_http, definir_cliente_http, fechar_cliente_http
from maria.shared.logger import configurar_logging_stdlib
from tests.integracoes.conftest import URL_VERDE, TransporteFalso

# --- Tradução de verde.test.ts (issue #172) --------------------------------------


def resposta(status: int) -> httpx.Response:
    return httpx.Response(status)


class _Contador:
    def __init__(self) -> None:
        self.n = 0


async def test_sucesso_de_primeira_nao_retenta() -> None:
    c = _Contador()

    async def montar() -> httpx.Response:
        c.n += 1
        return resposta(200)

    resultado = await verde.chamar_verde_com_retry("teste", montar)
    assert c.n == 1
    assert resultado.ok is True


@pytest.mark.parametrize("status", [404, 422])
async def test_falha_de_negocio_nao_retenta(status: int) -> None:
    c = _Contador()

    async def montar() -> httpx.Response:
        c.n += 1
        return resposta(status)

    resultado = await verde.chamar_verde_com_retry("teste", montar)
    assert c.n == 1, f"{status} é resposta de negócio válida, não deveria retentar"
    assert resultado.ok is False
    assert resultado.falha_infra is False


async def test_500_retenta_ate_esgotar() -> None:
    c = _Contador()

    async def montar() -> httpx.Response:
        c.n += 1
        return resposta(500)

    resultado = await verde.chamar_verde_com_retry("teste", montar)
    assert c.n == verde.TENTATIVAS_RETRY_VERDE
    assert resultado.ok is False
    assert resultado.falha_infra is True


async def test_401_retenta_e_sucede_depois() -> None:
    c = _Contador()

    async def montar() -> httpx.Response:
        c.n += 1
        return resposta(401 if c.n < 2 else 200)

    resultado = await verde.chamar_verde_com_retry("teste", montar)
    assert c.n == 2
    assert resultado.ok is True


async def test_401_recarrega_o_token_do_segredo_e_a_proxima_tentativa_usa_o_novo(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(verde, "VERDE_SEGREDO_ID", "segredo-de-teste")
    monkeypatch.setattr(verde, "VERDE_JWT_TOKEN", "token-velho")
    monkeypatch.setattr(verde, "_ultima_recarga_token", 0.0)
    monkeypatch.setattr(verde, "_ler_token_do_segredo", lambda _id: "token-novo")
    usados: list[str] = []

    async def montar() -> httpx.Response:
        usados.append(verde.VERDE_JWT_TOKEN)
        return resposta(401 if verde.VERDE_JWT_TOKEN == "token-velho" else 200)

    resultado = await verde.chamar_verde_com_retry("teste", montar)
    assert usados == ["token-velho", "token-novo"]
    assert resultado.ok is True


async def test_recarga_sem_segredo_configurado_nao_faz_nada(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(verde, "VERDE_SEGREDO_ID", "")
    assert await verde.recarregar_token_verde() is False


async def test_recarga_que_falha_mantem_o_token_e_nao_lanca(monkeypatch: pytest.MonkeyPatch) -> None:
    def falhar(_id: str) -> str:
        raise RuntimeError("sem permissão")

    monkeypatch.setattr(verde, "VERDE_SEGREDO_ID", "segredo-de-teste")
    monkeypatch.setattr(verde, "VERDE_JWT_TOKEN", "token-velho")
    monkeypatch.setattr(verde, "_ultima_recarga_token", 0.0)
    monkeypatch.setattr(verde, "_ler_token_do_segredo", falhar)
    assert await verde.recarregar_token_verde() is False
    assert verde.VERDE_JWT_TOKEN == "token-velho"


async def test_recarga_respeita_o_intervalo_minimo(monkeypatch: pytest.MonkeyPatch) -> None:
    chamadas: list[str] = []

    def ler(segredo_id: str) -> str:
        chamadas.append(segredo_id)
        return "token-novo"

    monkeypatch.setattr(verde, "VERDE_SEGREDO_ID", "segredo-de-teste")
    monkeypatch.setattr(verde, "VERDE_JWT_TOKEN", "token-velho")
    monkeypatch.setattr(verde, "_ultima_recarga_token", 0.0)
    monkeypatch.setattr(verde, "_ler_token_do_segredo", ler)
    assert await verde.recarregar_token_verde() is True
    assert await verde.recarregar_token_verde() is False
    assert len(chamadas) == 1


async def test_403_retenta_igual_401_e_500() -> None:
    c = _Contador()

    async def montar() -> httpx.Response:
        c.n += 1
        return resposta(403)

    resultado = await verde.chamar_verde_com_retry("teste", montar)
    assert c.n == verde.TENTATIVAS_RETRY_VERDE
    assert resultado.falha_infra is True


async def test_excecao_retenta_e_esgota() -> None:
    c = _Contador()

    async def montar() -> httpx.Response:
        c.n += 1
        raise httpx.ConnectError("conexão recusada simulada")

    resultado = await verde.chamar_verde_com_retry("teste", montar)
    assert c.n == verde.TENTATIVAS_RETRY_VERDE
    assert resultado.ok is False
    assert resultado.falha_infra is True
    assert resultado.res is None


async def test_excecao_na_primeira_sucesso_na_segunda() -> None:
    c = _Contador()

    async def montar() -> httpx.Response:
        c.n += 1
        if c.n == 1:
            raise httpx.ConnectError("conexão recusada simulada")
        return resposta(200)

    resultado = await verde.chamar_verde_com_retry("teste", montar)
    assert c.n == 2
    assert resultado.ok is True


# --- #344: prazo estourado não é retentado, e a chamada inteira cabe no prazo total ----------


@pytest.mark.parametrize("erro", [TimeoutError("prazo da tentativa"), httpx.ConnectTimeout("prazo de conectar")])
async def test_344_prazo_estourado_nao_retenta_e_sai_como_timeout(erro: Exception, capsys: pytest.CaptureFixture[str]) -> None:
    c = _Contador()

    async def montar() -> httpx.Response:
        c.n += 1
        raise erro

    capsys.readouterr()
    resultado = await verde.chamar_verde_com_retry("apenado", montar)
    assert c.n == 1, "esperar de novo só levaria a resposta para depois do corte de 30 s"
    assert (resultado.ok, resultado.falha_infra, resultado.res) == (False, True, None)
    [linha] = _linhas(capsys)
    assert (linha["tipoErro"], linha["resultado"], linha["tentativa"]) == ("timeout", "erro", 1)


async def test_344_falha_rapida_continua_com_novas_tentativas(capsys: pytest.CaptureFixture[str]) -> None:
    respostas = iter([resposta(503), resposta(401), resposta(200)])

    async def montar() -> httpx.Response:
        return next(respostas)

    capsys.readouterr()
    assert (await verde.chamar_verde_com_retry("apenado", montar)).ok is True
    assert [linha["tipoErro"] for linha in _linhas(capsys)] == ["auth_ou_infra", "auth_ou_infra"]


async def test_344_o_prazo_total_corta_a_tentativa(verde_real: TransporteFalso, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(verde, "PRAZO_TOTAL_VERDE_S", 0.3)

    async def tratar(_req: httpx.Request) -> httpx.Response:
        await asyncio.sleep(5)
        return json_ok({"dados": {"idPessoa": 9}})

    verde_real.tratador = tratar
    loop = asyncio.get_running_loop()
    inicio = loop.time()
    assert await verde.consultar_apenado_por_rg("1") == {"encontrado": False, "falhaInfra": True}
    assert loop.time() - inicio < 2, "a tentativa termina no prazo total, não nos 30 s dela"
    assert len(verde_real.requisicoes) == 1


async def test_344_sem_prazo_para_outra_tentativa_o_5xx_para(verde_real: TransporteFalso, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(verde, "PRAZO_TOTAL_VERDE_S", 1.0)
    monkeypatch.setattr(verde, "PRAZO_MINIMO_DA_TENTATIVA_S", 0.8)

    async def tratar(_req: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.3)
        return httpx.Response(500)

    verde_real.tratador = tratar
    assert await verde.consultar_apenado_por_rg("1") == {"encontrado": False, "falhaInfra": True}
    assert len(verde_real.requisicoes) == 1, "depois da 1ª, sobram 0,7 s, menos que o mínimo de uma tentativa"


async def test_344_o_prazo_total_e_de_cada_chamada() -> None:
    async def montar() -> httpx.Response:
        return resposta(200)

    await verde.chamar_verde_com_retry("teste", montar)
    assert verde._fim_do_prazo_total.get() is None, "fora de uma chamada, nenhum prazo fica valendo"


# --- Auxiliares --------------------------------------------------------------------


def json_ok(dados: object, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=dados)


class CorpoQuePara(httpx.AsyncByteStream):
    """Entrega um pedaço e depois espera, para o prazo estourar no meio do corpo."""

    def __init__(self, primeiro: bytes, espera: float) -> None:
        self.primeiro = primeiro
        self.espera = espera

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield self.primeiro
        await asyncio.sleep(self.espera)
        yield b"}"


class CorpoCortado(httpx.AsyncByteStream):
    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield b'{"dados": {"idPes'
        raise httpx.ReadError("conexão cortada no meio do corpo")


# --- 3.1.1 Redirect -----------------------------------------------------------------


async def test_1_apenado_com_302_segue_e_encontra(verde_real: TransporteFalso) -> None:
    async def tratar(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/api/integra/apenado":
            return httpx.Response(302, headers={"location": f"{URL_VERDE}/apenado-novo"})
        return json_ok({"dados": {"idPessoa": 2, "nome": "X"}})

    verde_real.tratador = tratar
    resultado = await verde.consultar_apenado_por_rg("123")
    assert resultado == {"encontrado": True, "idPessoa": 2, "nome": "X"}


@pytest.mark.parametrize(
    ("status", "metodo_esperado", "com_corpo"), [(302, "GET", False), (303, "GET", False), (307, "POST", True), (308, "POST", True)]
)
async def test_1b_redirect_do_encaminhamento_troca_metodo_como_o_fetch(
    verde_real: TransporteFalso, status: int, metodo_esperado: str, com_corpo: bool
) -> None:
    async def tratar(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/encaminhar"):
            return httpx.Response(status, headers={"location": f"{URL_VERDE}/destino"})
        return json_ok({"dados": {"id": 5}}, 201)

    verde_real.tratador = tratar
    await verde.criar_encaminhamento_violencia_domestica({"idPessoa": 1, "idOrgao": 2, "urgente": False})
    segunda = verde_real.requisicoes[1]
    assert segunda.method == metodo_esperado
    assert (verde_real.corpos[1] != b"") is com_corpo


async def test_1b_redirect_para_outra_origem_remove_authorization_e_mantem_client_id(verde_real: TransporteFalso) -> None:
    async def tratar(req: httpx.Request) -> httpx.Response:
        if req.url.host == "verde.teste":
            return httpx.Response(302, headers={"location": "https://outra-origem.teste/x"})
        return json_ok({"dados": {"idPessoa": 1}})

    verde_real.tratador = tratar
    await verde.consultar_pessoa_por_cpf("1")
    destino = verde_real.requisicoes[1]
    assert "authorization" not in destino.headers
    assert destino.headers["x-client-id"] == "cliente-de-teste"


# --- 3.1.2 Prazo total por tentativa ---------------------------------------------------


@pytest.fixture
def prazo_curto(monkeypatch: pytest.MonkeyPatch) -> float:
    monkeypatch.setattr(verde, "TIMEOUT_VERDE_S", 0.4)
    return 0.4


async def test_2_cabecalhos_dentro_do_prazo_encontra_e_fora_do_prazo_esgota(verde_real: TransporteFalso, prazo_curto: float) -> None:
    espera = {"s": prazo_curto * 0.5}

    async def tratar(_req: httpx.Request) -> httpx.Response:
        await asyncio.sleep(espera["s"])
        return json_ok({"dados": {"idPessoa": 9}})

    verde_real.tratador = tratar
    assert (await verde.consultar_apenado_por_rg("1"))["encontrado"] is True

    espera["s"] = prazo_curto * 2
    verde_real.requisicoes.clear()
    assert await verde.consultar_apenado_por_rg("1") == {"encontrado": False, "falhaInfra": True}
    assert len(verde_real.requisicoes) == 1, "#344: o prazo estourado não é tentado de novo"


async def test_2b_cada_tentativa_tem_o_proprio_prazo(verde_real: TransporteFalso, prazo_curto: float) -> None:
    # Desde a #344, a nova tentativa vem só de falha rápida (aqui, 500); cada uma tem o próprio prazo.
    async def tratar(_req: httpx.Request) -> httpx.Response:
        if len(verde_real.requisicoes) == 1:
            return httpx.Response(500)
        await asyncio.sleep(prazo_curto * 0.7)
        return json_ok({"dados": {"idPessoa": 9}})

    verde_real.tratador = tratar
    assert (await verde.consultar_apenado_por_rg("1"))["encontrado"] is True
    assert len(verde_real.requisicoes) == 2


# --- 3.1.3 true/True e null na query string ----------------------------------------------


async def test_3_indicacao_ro_vai_como_true_e_false(verde_real: TransporteFalso) -> None:
    async def tratar(_req: httpx.Request) -> httpx.Response:
        return json_ok({"dados": []})

    verde_real.tratador = tratar
    await verde.consultar_orgaos_violencia_domestica(True, 123)
    await verde.consultar_orgaos_violencia_domestica(False, 123)
    assert [r.url.query for r in verde_real.requisicoes] == [b"indicacaoRO=true&idPessoa=123", b"indicacaoRO=false&idPessoa=123"]


async def test_3b_id_plantao_nulo_vai_como_null(verde_real: TransporteFalso) -> None:
    await verde.consultar_orgaos_plantao_violencia_domestica([1, None], 5)
    assert verde_real.requisicoes[0].url.query == b"idPlantao=1&idPlantao=null&idAssistido=5"


# --- 3.1.4 Escape igual ao encodeURIComponent ---------------------------------------------

REFERENCIA_ENCODE_URI_COMPONENT = {
    "123.456.789-01": "123.456.789-01",
    "0000000-00.0000.0.00.0000": "0000000-00.0000.0.00.0000",
    "a b/c?d=é": "a%20b%2Fc%3Fd%3D%C3%A9",
    "!*()~'_.-": "!*()~'_.-",
    "0001234-56.2024/8.19#0001": "0001234-56.2024%2F8.19%230001",
    "72.500-000 & co": "72.500-000%20%26%20co",
}


@pytest.mark.parametrize(("valor", "esperado"), list(REFERENCIA_ENCODE_URI_COMPONENT.items()))
async def test_4_escape_igual_ao_encode_uri_component(verde_real: TransporteFalso, valor: str, esperado: str) -> None:
    await verde.consultar_processo(valor)
    await verde.consultar_pessoa_por_cpf(valor)
    await verde.consultar_cep(valor)
    processo, pessoa, cep = verde_real.requisicoes
    assert processo.url.raw_path.decode() == f"/api/integra/processo/consultar/{esperado}"
    assert pessoa.url.raw_path.decode() == f"/api/integra/pessoa?cpf={esperado}"
    assert cep.url.raw_path.decode() == f"/api/integra/cep/{esperado}"


async def test_4b_numero_com_barra_e_um_segmento_so(verde_real: TransporteFalso) -> None:
    await verde.consultar_processo("0001234-56.2024/8.19.0001")
    assert verde_real.requisicoes[0].url.raw_path == b"/api/integra/processo/consultar/0001234-56.2024%2F8.19.0001"


# --- Corpos enviados -----------------------------------------------------------------


async def test_5_corpo_do_cadastro_igual_ao_json_stringify(verde_real: TransporteFalso) -> None:
    # Referência do Node: o complemento undefined some; o bairro null vai como null.
    verde_real.tratador = None
    await verde.cadastrar_pessoa(
        {
            "nome": "Ana Souza",
            "cpf": "123.456.789-01",
            "dataNascimento": "1990-05-04",
            "endereco": {"logradouro": "Rua São João", "numero": "10", "bairro": None, "uf": "RJ"},  # type: ignore[typeddict-item]
        }
    )
    assert (
        verde_real.corpos[0]
        == (
            '{"nome":"Ana Souza","cpf":"123.456.789-01","dtNascimento":"1990-05-04",'
            '"endereco":{"logradouro":"Rua São João","numero":"10","bairro":null,"uf":"RJ"}}'
        ).encode()
    )


async def test_6_corpo_do_encaminhamento_na_ordem_de_develop(verde_real: TransporteFalso) -> None:
    await verde.criar_encaminhamento_violencia_domestica({"idPessoa": 7, "idOrgao": 1226, "urgente": False})
    await verde.criar_encaminhamento_violencia_domestica({"idPessoa": 7, "idOrgao": 1226, "idLocalAtendimento": 1009, "urgente": True})
    assert verde_real.corpos == [
        b'{"idPessoa":7,"idOrgao":1226,"urgencia":false,"preferenciaAtendimento":"Remoto","fluxoEncaminhamento":"VIOLENCIA_DOMESTICA"}',
        '{"idPessoa":7,"idOrgao":1226,"idLocalAtendimento":1009,"urgencia":true,"preferenciaAtendimento":"Remoto",'
        '"fluxoEncaminhamento":"VIOLENCIA_DOMESTICA","motivoUrgencia":"Violência doméstica com Boletim de Ocorrência registrado"}'.encode(),
    ]


async def test_7_accept_por_chamada(verde_real: TransporteFalso) -> None:
    await verde.consultar_apenado_por_rg("1")
    await verde.consultar_processo("1")
    apenado, processo = verde_real.requisicoes
    assert apenado.headers["accept"] == "*/*"  # o POST /apenado não define accept; o fetch manda */*
    assert apenado.headers["content-type"] == "application/json"
    assert processo.headers["accept"] == "application/json"
    assert "content-type" not in processo.headers


async def test_8_proxy_do_ambiente_e_ignorado(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")
    transporte = TransporteFalso()
    await fechar_cliente_http()
    definir_cliente_http(criar_cliente_http(httpx.MockTransport(transporte)))
    monkeypatch.setattr(verde, "VERDE_JWT_TOKEN", "t")
    monkeypatch.setattr(verde, "VERDE_API_URL", URL_VERDE)
    try:
        await verde.consultar_processo("1")
    finally:
        await fechar_cliente_http()
    assert len(transporte.requisicoes) == 1


# --- 3.3 Ausente, null e objeto vazio ---------------------------------------------------


async def test_9_apenado_dados_vazio_nao_encontrado_e_id_pessoa_null_encontrado(verde_real: TransporteFalso) -> None:
    respostas = iter([json_ok({"dados": {}}), json_ok({"dados": {"idPessoa": None}})])

    async def tratar(_req: httpx.Request) -> httpx.Response:
        return next(respostas)

    verde_real.tratador = tratar
    assert await verde.consultar_apenado_por_rg("1") == {"encontrado": False}
    assert await verde.consultar_apenado_por_rg("1") == {"encontrado": True, "idPessoa": None}


async def test_10_cep_com_dados_vazio_e_encontrado_sem_campos(verde_real: TransporteFalso) -> None:
    verde_real.tratador = None  # devolve {"dados": {}}
    assert await verde.consultar_cep("20000000") == {"encontrado": True}


async def test_11_plantao_mantem_id_null_e_descarta_sem_chave(verde_real: TransporteFalso) -> None:
    async def tratar(_req: httpx.Request) -> httpx.Response:
        return json_ok({"dados": [{"id": None}, {"tipo": "x"}]})

    verde_real.tratador = tratar
    assert await verde.consultar_plantao_vigente() == [{"id": None}]


async def test_12_orgao_de_plantao_objeto_unico_e_codigo(verde_real: TransporteFalso) -> None:
    respostas = iter([json_ok({"dados": {"id": 3, "nome": "Órgão"}}), json_ok({"codigo": "REQUISICAO_INVALIDA", "mensagem": "ligue 129"})])

    async def tratar(_req: httpx.Request) -> httpx.Response:
        return next(respostas)

    verde_real.tratador = tratar
    assert await verde.consultar_orgaos_plantao_violencia_domestica([1], 5) == {"encontrado": True, "orgaos": [{"id": 3, "nome": "Órgão"}]}
    assert await verde.consultar_orgaos_plantao_violencia_domestica([1], 5) == {
        "encontrado": False,
        "orgaos": [],
        "contactarCrc": True,
        "mensagemCrc": "ligue 129",
    }


async def test_12b_dados_como_objeto_no_endpoint_normal_lanca_como_develop(verde_real: TransporteFalso) -> None:
    # Achado da tradução: `(corpo.dados ?? []).map` lança TypeError em develop (500 na rota).
    async def tratar(_req: httpx.Request) -> httpx.Response:
        return json_ok({"dados": {"id": 1}})

    verde_real.tratador = tratar
    with pytest.raises(TypeError):
        await verde.consultar_orgaos_violencia_domestica(False, 1)


async def test_13_encaminhamento_sem_id_e_com_infra_esgotada(verde_real: TransporteFalso) -> None:
    async def tratar(_req: httpx.Request) -> httpx.Response:
        return json_ok({"dados": {}}, 201)

    verde_real.tratador = tratar
    assert await verde.criar_encaminhamento_violencia_domestica({"idPessoa": 1, "idOrgao": 2, "urgente": False}) == {"sucesso": True}

    async def cair(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("sem rede")

    verde_real.tratador = cair
    assert await verde.criar_encaminhamento_violencia_domestica({"idPessoa": 1, "idOrgao": 2, "urgente": False}) == {
        "sucesso": False,
        "erro": "falha na chamada ao Verde (infra esgotada)",
    }


async def test_14_sentinela_de_cep_nao_aceita_digitos_unicode() -> None:
    assert verde.VERDE_JWT_TOKEN == "", "a suíte roda em modo mock"
    assert (await verde.consultar_cep("٠٠٠٠٠٠٠٠"))["encontrado"] is True
    assert (await verde.consultar_cep("00000-000"))["encontrado"] is False


# --- Observabilidade ------------------------------------------------------------------


def _linhas(capsys: pytest.CaptureFixture[str]) -> list[dict[str, object]]:
    return [json.loads(linha) for linha in capsys.readouterr().out.splitlines() if linha.strip()]


async def test_17_logs_de_verde_chamada(verde_real: TransporteFalso, capsys: pytest.CaptureFixture[str]) -> None:
    respostas = iter([httpx.Response(500), json_ok({"dados": {"id": 1}})])

    async def tratar(_req: httpx.Request) -> httpx.Response:
        return next(respostas)

    verde_real.tratador = tratar
    capsys.readouterr()
    await verde.consultar_processo("1")
    erro, sucesso = _linhas(capsys)
    assert erro["level"] == 50
    assert erro["msg"] == "[verde] processo: HTTP não-ok"
    assert {k: erro[k] for k in ("status", "tipoErro", "evento", "chamada", "resultado", "tentativa", "tentativasRestantes")} == {
        "status": 500,
        "tipoErro": "auth_ou_infra",
        "evento": "verde_chamada",
        "chamada": "processo",
        "resultado": "nao_ok",
        "tentativa": 1,
        "tentativasRestantes": 2,
    }
    assert isinstance(erro["duracaoMs"], int)
    assert sucesso["msg"] == "[verde] processo: chamada concluída"
    assert sucesso["level"] == 30
    assert "chatId" not in sucesso and "fluxoId" not in sucesso  # fora de um run, ausentes e não null


async def test_708_campos_novos_e_contrato_do_verde_chamada(verde_real: TransporteFalso, capsys: pytest.CaptureFixture[str]) -> None:
    """#708: só acrescenta campos. Os que o Visor e as consultas leem seguem com o mesmo nome e tipo."""
    respostas = iter([httpx.Response(503), json_ok({"dados": {"id": 1}})])

    async def tratar(_req: httpx.Request) -> httpx.Response:
        return next(respostas)

    verde_real.tratador = tratar
    capsys.readouterr()
    await verde.consultar_processo("1")
    erro, sucesso = _linhas(capsys)
    # Contrato antigo (não pode sumir nem mudar de tipo).
    for linha in (erro, sucesso):
        assert linha["evento"] == "verde_chamada" and linha["chamada"] == "processo"
        assert isinstance(linha["duracaoMs"], int) and isinstance(linha["time"], int)
        assert isinstance(linha["level"], int) and isinstance(linha["msg"], str)
    assert erro["resultado"] == "nao_ok" and erro["tipoErro"] == "auth_ou_infra" and erro["status"] == 503
    assert sucesso["resultado"] == "sucesso"
    # Campos novos.
    assert erro["classeResultado"] == "http_5xx" and erro["tentativa"] == 1
    assert sucesso["classeResultado"] == "sucesso" and sucesso["status"] == 200 and sucesso["tentativa"] == 2
    for linha in (erro, sucesso):
        assert isinstance(linha["inicioMs"], int) and isinstance(linha["time"], int) and linha["inicioMs"] <= linha["time"]


async def test_708_classe_timeout_e_conexao(verde_real: TransporteFalso, capsys: pytest.CaptureFixture[str]) -> None:
    async def recusa(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("recusada")

    verde_real.tratador = recusa
    capsys.readouterr()
    await verde.consultar_processo("1")
    linhas = _linhas(capsys)
    assert linhas and all(linha["classeResultado"] == "conexao" and "status" not in linha for linha in linhas)
    assert [linha["tentativa"] for linha in linhas] == list(range(1, len(linhas) + 1))


# --- 3.2.1 Leitura do corpo: POST fora do retry, GET dentro ----------------------------------


async def test_18_encaminhamento_com_corpo_parado_envia_um_post_so(verde_real: TransporteFalso, prazo_curto: float) -> None:
    async def tratar(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(201, stream=CorpoQuePara(b'{"dados": {"id": 77', prazo_curto * 3))

    verde_real.tratador = tratar
    resultado = await verde.criar_encaminhamento_violencia_domestica({"idPessoa": 1, "idOrgao": 2, "urgente": False})
    assert len(verde_real.requisicoes) == 1
    assert resultado == {"sucesso": True}  # sem id: no grafo, vai para falha_encaminhamento


async def test_18b_cadastro_com_corpo_parado_envia_um_post_so(verde_real: TransporteFalso, prazo_curto: float) -> None:
    async def tratar(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(201, stream=CorpoQuePara(b'{"dados": {"idPessoa": 1', prazo_curto * 3))

    verde_real.tratador = tratar
    resultado = await verde.cadastrar_pessoa({"nome": "A", "cpf": "1", "dataNascimento": "2000-01-01"})
    assert len(verde_real.requisicoes) == 1
    assert resultado == {"sucesso": False, "erro": "Verde não devolveu idPessoa"}


async def test_18c_apenado_com_corpo_parado_envia_um_post_e_lanca(verde_real: TransporteFalso, prazo_curto: float) -> None:
    async def tratar(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=CorpoQuePara(b'{"dados": {"idPessoa": 1', prazo_curto * 3))

    verde_real.tratador = tratar
    with pytest.raises(TimeoutError):
        await verde.consultar_apenado_por_rg("1")
    assert len(verde_real.requisicoes) == 1


async def test_19_get_com_corpo_cortado_e_retentado(verde_real: TransporteFalso, capsys: pytest.CaptureFixture[str]) -> None:
    # Divergência aceita: em develop, o corte no meio do corpo de um GET vira 500.
    respostas = iter([httpx.Response(200, stream=CorpoCortado()), json_ok({"dados": {"idPessoa": 4}})])

    async def tratar(_req: httpx.Request) -> httpx.Response:
        return next(respostas)

    verde_real.tratador = tratar
    capsys.readouterr()
    assert (await verde.consultar_pessoa_por_cpf("1"))["encontrado"] is True
    assert len(verde_real.requisicoes) == 2
    assert [linha["level"] for linha in _linhas(capsys)] == [50, 30]


# --- Cabeçalhos, mock e logs sem dado pessoal -------------------------------------------------


async def test_20_cabecalhos_implicitos_do_fetch(verde_real: TransporteFalso) -> None:
    await verde.consultar_processo("1")
    cabecalhos = verde_real.requisicoes[0].headers
    assert cabecalhos["user-agent"] == "node"
    assert cabecalhos["accept-language"] == "*"
    assert cabecalhos["sec-fetch-mode"] == "cors"
    assert cabecalhos["authorization"] == "Bearer token-de-teste"
    assert cabecalhos["x-client-id"] == "cliente-de-teste"


async def test_21_interruptores_mock_lidos_a_cada_chamada(monkeypatch: pytest.MonkeyPatch) -> None:
    assert verde.VERDE_JWT_TOKEN == ""
    dados = {"idPessoa": 1, "idOrgao": 2, "urgente": False}
    assert await verde.criar_encaminhamento_violencia_domestica(dados) == {"sucesso": True, "id": 999999}  # type: ignore[arg-type]
    monkeypatch.setenv("MOCK_ENCAMINHAMENTO_FALHA", "true")
    assert await verde.criar_encaminhamento_violencia_domestica(dados) == {"sucesso": False, "erro": "falha simulada (mock)"}  # type: ignore[arg-type]
    monkeypatch.setenv("MOCK_CADASTRO_FALHA", "true")
    assert (await verde.cadastrar_pessoa({"nome": "A", "cpf": "1", "dataNascimento": "x"}))["sucesso"] is False
    monkeypatch.setenv("MOCK_PLANTAO_VIGENTE", "true")
    assert await verde.consultar_plantao_vigente() == [{"id": 1, "tipo": "Violência Doméstica (mock)"}]
    monkeypatch.setenv("MOCK_CEP_INCOMPLETO", "true")
    assert await verde.consultar_cep("20000000") == {"encontrado": True, "idUf": 19, "uf": "RJ"}
    # O token é lido na importação: mudar o ambiente depois não tira do modo mock.
    monkeypatch.setenv("VERDE_JWT_TOKEN", "agora-tem-token")
    assert await verde.consultar_processo("1") == {
        "encontrado": True,
        "id": 999999,
        "origem": "SEEU",
        "nomeAssunto": "Processo de Teste (mock)",
    }


@pytest.mark.parametrize("cenario", ["500", "timeout"])
async def test_22_cpf_nao_aparece_em_nenhuma_linha_de_log(
    verde_real: TransporteFalso, prazo_curto: float, capsys: pytest.CaptureFixture[str], cenario: str
) -> None:
    import logging

    cpf = "98765432100"

    async def tratar(_req: httpx.Request) -> httpx.Response:
        if cenario == "timeout":
            await asyncio.sleep(prazo_curto * 2)
        return httpx.Response(500)

    verde_real.tratador = tratar
    raiz = logging.getLogger()
    estado = raiz.handlers[:], raiz.level
    try:
        configurar_logging_stdlib()
        capsys.readouterr()
        await verde.consultar_pessoa_por_cpf(cpf)
    finally:
        raiz.handlers, raiz.level = estado
    saida = capsys.readouterr()
    assert cpf not in saida.out
    assert cpf not in saida.err
    assert len(_linhas_brutas(saida.out)) == (1 if cenario == "timeout" else verde.TENTATIVAS_RETRY_VERDE)


def _linhas_brutas(texto: str) -> list[str]:
    return [linha for linha in texto.splitlines() if linha.strip()]


# --- #220: a resposta do Verde fora do log do encaminhamento e do cadastro ---------------------------------------------
# Decisão da Nicole (2026-11-18): fica só o status HTTP e o `codigo` do erro. Os dados abaixo são inventados.

NOME_FICTICIO = "PESSOA FICTICIA DA SILVA"
CPF_FICTICIO = "98765432100"
DADOS_CADASTRO = {"nome": NOME_FICTICIO, "cpf": CPF_FICTICIO, "dataNascimento": "2000-01-01"}
DADOS_ENCAMINHAMENTO = {"idPessoa": 1, "idOrgao": 2, "urgente": True}


def _linhas_com(saida: str, msg: str) -> list[dict[str, object]]:
    return [linha for linha in (json.loads(x) for x in _linhas_brutas(saida)) if linha["msg"] == msg]


async def _escrever(chamada: str) -> object:
    if chamada == "cadastroPessoa":
        return await verde.cadastrar_pessoa(DADOS_CADASTRO)  # type: ignore[arg-type]
    return await verde.criar_encaminhamento_violencia_domestica(DADOS_ENCAMINHAMENTO)  # type: ignore[arg-type]


@pytest.mark.parametrize("chamada", ["cadastroPessoa", "encaminhamento"])
async def test_220_falha_registra_so_status_e_codigo(verde_real: TransporteFalso, capsys: pytest.CaptureFixture[str], chamada: str) -> None:
    mensagem = f"Pessoa {NOME_FICTICIO} (CPF {CPF_FICTICIO}) já cadastrada anteriormente"

    async def tratar(_req: httpx.Request) -> httpx.Response:
        return json_ok({"codigo": "PESSOA_JA_CADASTRADA", "mensagem": mensagem}, 400)

    verde_real.tratador = tratar
    capsys.readouterr()
    resultado = await _escrever(chamada)
    saida = capsys.readouterr().out
    [linha] = _linhas_com(saida, f"[verde] {chamada}: falhou, corpo de erro da Verde")
    assert {k: linha[k] for k in ("status", "codigo", "evento", "chamada", "resultado")} == {
        "status": 400,
        "codigo": "PESSOA_JA_CADASTRADA",
        "evento": "verde_chamada",
        "chamada": chamada,
        "resultado": "nao_ok",
    }
    assert "corpo" not in linha and "mensagem" not in linha
    assert NOME_FICTICIO not in saida and CPF_FICTICIO not in saida
    # O que volta para o fluxo não muda neste PR: a mensagem do Verde segue em `erro`.
    assert resultado == {"sucesso": False, "erro": mensagem}


@pytest.mark.parametrize(
    ("chamada", "resposta"),
    [
        ("cadastroPessoa", {"dados": {"idPessoa": 5, "nome": NOME_FICTICIO, "cpf": CPF_FICTICIO}}),
        ("encaminhamento", {"dados": {"id": 9, "urgente": True, "nomeAssistido": NOME_FICTICIO}}),
    ],
)
async def test_220_sucesso_nao_registra_o_corpo(
    verde_real: TransporteFalso, capsys: pytest.CaptureFixture[str], chamada: str, resposta: dict[str, object]
) -> None:
    async def tratar(_req: httpx.Request) -> httpx.Response:
        return json_ok(resposta, 201)

    verde_real.tratador = tratar
    capsys.readouterr()
    resultado = await _escrever(chamada)
    saida = capsys.readouterr().out
    [linha] = [json.loads(x) for x in _linhas_brutas(saida)]
    assert linha["msg"] == f"[verde] {chamada}: chamada concluída"
    assert linha["resultado"] == "sucesso" and isinstance(linha["duracaoMs"], int)
    assert "corpo" not in linha
    assert NOME_FICTICIO not in saida and CPF_FICTICIO not in saida
    assert resultado == ({"sucesso": True, "idPessoa": 5} if chamada == "cadastroPessoa" else {"sucesso": True, "id": 9})


@pytest.mark.parametrize(
    ("corpo", "codigo"),
    [
        ({"codigo": 409, "mensagem": "x"}, 409),
        ({"codigo": "X" * 64}, "X" * 64),
        ({"codigo": "X" * 65}, None),  # longo demais para ser um código: pode ser texto livre
        ({"codigo": ""}, None),
        ({"codigo": True}, None),
        ({"codigo": {"nome": NOME_FICTICIO}}, None),
        ({"codigo": [CPF_FICTICIO]}, None),
        ({"mensagem": "sem código"}, None),
        ([], None),
    ],
)
async def test_220_codigo_so_entra_quando_e_um_codigo_curto(
    verde_real: TransporteFalso, capsys: pytest.CaptureFixture[str], corpo: object, codigo: object
) -> None:
    async def tratar(_req: httpx.Request) -> httpx.Response:
        return json_ok(corpo, 422)

    verde_real.tratador = tratar
    capsys.readouterr()
    await _escrever("cadastroPessoa")
    [linha] = _linhas_com(capsys.readouterr().out, "[verde] cadastroPessoa: falhou, corpo de erro da Verde")
    assert linha.get("codigo") == codigo
    assert ("codigo" in linha) is (codigo is not None)
    assert linha["status"] == 422


async def test_220_falha_de_infra_nao_tem_status_nem_codigo(verde_real: TransporteFalso, capsys: pytest.CaptureFixture[str]) -> None:
    async def cair(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("sem rede")

    verde_real.tratador = cair
    capsys.readouterr()
    assert await _escrever("cadastroPessoa") == {"sucesso": False, "erro": "falha na chamada ao Verde (infra esgotada)"}
    linhas = [json.loads(x) for x in _linhas_brutas(capsys.readouterr().out)]
    final = [x for x in linhas if x["msg"] == "[verde] cadastroPessoa: falhou, corpo de erro da Verde"]
    assert len(final) == 1
    assert "status" not in final[0] and "codigo" not in final[0] and "corpo" not in final[0]


# --- Consulta completa da pessoa (#433): data de nascimento, e-mail e telefones só quando pedido ----------------------

CORPO_PESSOA = {
    "dados": {
        "idPessoa": 7,
        "nome": "PESSOA FICTICIA",
        "nomeSocial": "",
        "genero": "Feminino",
        "dataNascimento": "02/02/1991",
        "email": "ficticia@exemplo.org",
        "endereco": "Rua Fictícia, nº 2",
        "enderecoDetalhado": {"cep": "24020005"},
        "telefonesAssistido": [{"numeroTelefone": "21977770000", "inWhatsapp": True, "tipo": "Celular"}],
        "representantes": [{"idPessoa": 9, "nome": "OUTRA", "tipoRepresentante": "Familiar", "temSigilo": False}],
    }
}


async def test_pessoa_sem_completo_le_o_mesmo_de_antes(verde_real: TransporteFalso) -> None:
    async def tratar(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=CORPO_PESSOA)

    verde_real.tratador = tratar
    pessoa = await verde.consultar_pessoa_por_cpf("52998224725")
    assert set(pessoa) == {"encontrado", "idPessoa", "nome", "nomeSocial", "genero", "endereco", "enderecoDetalhado"}
    assert not {"dataNascimento", "email", "telefonesAssistido", "representantes"} & pessoa.keys()


async def test_pessoa_completa_traz_nascimento_email_e_telefones_e_nunca_os_representantes(verde_real: TransporteFalso) -> None:
    async def tratar(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=CORPO_PESSOA)

    verde_real.tratador = tratar
    pessoa = await verde.consultar_pessoa_por_cpf("52998224725", completo=True)
    assert pessoa["dataNascimento"] == "02/02/1991" and pessoa["email"] == "ficticia@exemplo.org"
    assert pessoa["telefonesAssistido"] == [{"numeroTelefone": "21977770000", "inWhatsapp": True, "tipo": "Celular"}]
    assert "representantes" not in pessoa
    assert pessoa["nome"] == "PESSOA FICTICIA" and pessoa["encontrado"] is True


async def test_pessoa_completa_com_campos_ausentes_nao_levanta_e_o_log_nao_leva_dado(
    verde_real: TransporteFalso, capsys: pytest.CaptureFixture[str]
) -> None:
    async def tratar(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"dados": {"idPessoa": 7, "nome": "SO NOME"}})

    verde_real.tratador = tratar
    capsys.readouterr()
    pessoa = await verde.consultar_pessoa_por_cpf("52998224725", completo=True)
    assert pessoa["encontrado"] is True and pessoa["nome"] == "SO NOME"
    saida = capsys.readouterr().out
    for dado in ("52998224725", "SO NOME", "exemplo.org"):
        assert dado not in saida


def test_pessoa_mock_completo_traz_os_campos_extras_so_quando_pedido() -> None:
    import asyncio

    simples = asyncio.run(verde.consultar_pessoa_por_cpf("11111111111"))
    completo = asyncio.run(verde.consultar_pessoa_por_cpf("11111111111", completo=True))
    assert "email" not in simples and "dataNascimento" not in simples
    assert completo["dataNascimento"] and completo["telefonesAssistido"][0]["inWhatsapp"] is True


@pytest.mark.parametrize("status", [400, 404, 422])
async def test_446_consulta_completa_devolve_o_status_da_recusa_de_negocio_e_a_simples_nao(
    verde_real: TransporteFalso, status: int
) -> None:
    async def tratar(req: httpx.Request) -> httpx.Response:
        return json_ok({"codigo": "X", "mensagem": "recusa"}, status)

    verde_real.tratador = tratar
    assert await verde.consultar_pessoa_por_cpf("1", completo=True) == {"encontrado": False, "statusHttp": status}
    assert await verde.consultar_pessoa_por_cpf("1") == {"encontrado": False}, "os outros fluxos não mudam"


async def test_446_falha_de_infra_na_consulta_completa_nao_leva_status(verde_real: TransporteFalso) -> None:
    async def tratar(req: httpx.Request) -> httpx.Response:
        return json_ok({}, 503)

    verde_real.tratador = tratar
    assert await verde.consultar_pessoa_por_cpf("1", completo=True) == {"encontrado": False, "falhaInfra": True}


# --- #558: casos da pessoa (GET /caso/consultar-casos-pessoa/{idPessoa}) ------------------------------------------


async def test_558_casos_da_pessoa_devolvem_so_digitos_e_ids(verde_real: TransporteFalso) -> None:
    async def tratador(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "dados": [
                    {"numeroProcesso": "0130854-84.2017.8.19.0001", "idProcesso": 926, "assunto": {"nome": "x"}},
                    {"numeroProcesso": "00590785520168190002", "idProcesso": "nao-e-numero"},
                    {"numeroProcesso": None, "idProcesso": 7},
                    {"andamentos": []},
                ]
            },
        )

    verde_real.tratador = tratador
    casos = await verde.consultar_casos_pessoa(2861514)
    assert casos == {"consultado": True, "numeros": ["01308548420178190001", "00590785520168190002"], "ids": [926, 7]}
    assert verde_real.requisicoes[0].url.raw_path == b"/api/integra/caso/consultar-casos-pessoa/2861514"
    assert verde_real.requisicoes[0].headers["authorization"] == "Bearer token-de-teste"


@pytest.mark.parametrize("corpo", [{"dados": {}}, {"dados": None}, {}, {"dados": "x"}])
async def test_558_resposta_fora_do_formato_nao_conta_como_consultada(verde_real: TransporteFalso, corpo: dict[str, object]) -> None:
    async def tratador(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=corpo)

    verde_real.tratador = tratador
    assert await verde.consultar_casos_pessoa(1) == {"consultado": False, "numeros": [], "ids": []}


@pytest.mark.parametrize("status", [404, 500])
async def test_558_erro_do_verde_nao_conta_como_consultada(verde_real: TransporteFalso, status: int) -> None:
    async def tratador(_: httpx.Request) -> httpx.Response:
        return httpx.Response(status)

    verde_real.tratador = tratador
    assert (await verde.consultar_casos_pessoa(1))["consultado"] is False


async def test_558_sem_token_nao_consulta_e_nao_barra(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(verde, "VERDE_JWT_TOKEN", "")
    assert await verde.consultar_casos_pessoa(1) == {"consultado": False, "numeros": [], "ids": []}


# --- #565: feriado nacional ou estadual (GET /feriado?data=dd/mm/aaaa) -------------------------------------------------


@pytest.mark.parametrize(
    ("corpo", "esperado"),
    [
        ({"dados": [{"tipo": "Nacional", "nome": "Natal"}]}, True),
        ({"dados": [{"tipo": "Estadual", "nome": "Dia da Consciência Negra"}]}, True),
        ({"dados": [{"tipo": "Municipal", "nome": "Feriado Municipal", "municipio": "Rio de Janeiro"}]}, False),
        ({"dados": {}}, False),
        ({"dados": []}, False),
        ({"dados": [{"tipo": "Municipal"}, {"tipo": "Estadual"}]}, True),
        ({"codigo": "FORMATO_DE_DATA_INVALIDO", "mensagem": "x"}, None),
    ],
)
async def test_565_feriado_nacional_ou_estadual(verde_real: TransporteFalso, corpo: dict[str, object], esperado: bool | None) -> None:
    import datetime

    async def tratador(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=corpo)

    verde_real.tratador = tratador
    assert await verde.consultar_feriado_nacional_ou_estadual(datetime.date(2026, 12, 25)) is esperado
    assert verde_real.requisicoes[0].url.raw_path == b"/api/integra/feriado?data=25%2F12%2F2026", "dd/mm/aaaa, sem município"


async def test_565_feriado_erro_do_verde_ou_sem_token_nao_sabe(verde_real: TransporteFalso, monkeypatch: pytest.MonkeyPatch) -> None:
    import datetime

    async def tratador(_: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    verde_real.tratador = tratador
    assert await verde.consultar_feriado_nacional_ou_estadual(datetime.date(2026, 12, 25)) is None
    monkeypatch.setattr(verde, "VERDE_JWT_TOKEN", "")
    assert await verde.consultar_feriado_nacional_ou_estadual(datetime.date(2026, 12, 25)) is None
