"""Tradução de `fluxos/pessoaPresa/graph.test.ts` (develop @ 0aecd98): 40 testes,
na mesma ordem, com o Verde em mock e o checkpointer em memória.

Os `process.env.X = original` de develop viram `monkeypatch.setenv`, que
restaura o valor anterior (em develop, restaurar `undefined` grava a string
"undefined"; nenhum teste depende disso).
"""

import json
import re
from typing import Any

import pytest

from maria.fluxos.pessoa_presa import graph as pessoa_presa
from maria.fluxos.pessoa_presa.graph import formatar_numero_cnj, obter_grafo
from tests.fluxos.conftest import Fluxo, pergunta, texto


def _fluxo() -> Fluxo:
    return Fluxo(obter_grafo(), "teste-grafo")


async def test_primeira_invocacao_pausa_em_pedir_tem_processo() -> None:
    r = await _fluxo().iniciar()
    p = pergunta(r)
    assert p is not None and p["tipo"] == "sim_nao"
    assert re.search("número do processo", texto(r))


async def test_tem_processo_true_pergunta_numero_do_processo() -> None:
    f = _fluxo()
    await f.iniciar()
    r = await f.responder("true")
    assert re.search("Qual o número do processo", texto(r))


async def test_tem_processo_true_consulta_processo_e_segue_pro_rg() -> None:
    f = _fluxo()
    await f.iniciar()
    r = await f.responder("true", "0000088-95.2026.8.19.0010")
    assert re.search("RG da pessoa presa", texto(r)), "consultarProcesso não deve travar o fluxo"
    # #484: a consulta roda em segundo plano; o resultado entra no estado no `concluir`.
    assert "dadosProcesso" not in r
    r = await f.responder("11111111111", "Sim", "amigo")
    assert isinstance(r["dadosProcesso"]["encontrado"], bool)


async def test_tem_processo_false_pula_direto_pro_rg() -> None:
    f = _fluxo()
    await f.iniciar()
    r = await f.responder("false")
    assert re.search("RG da pessoa presa", texto(r))


async def test_753_sim_tenho_pergunta_o_numero() -> None:
    # #753: "sim, tenho" conta como sim e a Maria pede o número, em vez de pular para o RG.
    f = _fluxo()
    await f.iniciar()
    r = await f.responder("Sim, tenho")
    assert re.search("Qual o número do processo", texto(r))


async def test_753_numero_digitado_direto_vai_consultar_sem_perguntar() -> None:
    # #753: quem digita o número no lugar do "sim" não é perguntado de novo; vai direto ao RG (consulta em segundo plano).
    f = _fluxo()
    await f.iniciar()
    r = await f.responder("0000088-95.2026.8.19.0010")
    assert re.search("RG da pessoa presa", texto(r))
    assert not re.search("Qual o número do processo", texto(r))
    assert (await f.estado())["numeroProcesso"] == "0000088-95.2026.8.19.0010"
    r = await f.responder("11111111111", "Sim", "amigo")
    assert isinstance(r["dadosProcesso"]["encontrado"], bool)


async def test_753_nao_tenho_continua_indo_pro_rg() -> None:
    f = _fluxo()
    await f.iniciar()
    r = await f.responder("não tenho")
    assert re.search("RG da pessoa presa", texto(r))


async def test_resume_com_sim_literal_funciona_igual() -> None:
    # Achado ao vivo de 2026-08-31: a Tykhe repassa "Sim"/"Não" digitados.
    f = _fluxo()
    await f.iniciar()
    r = await f.responder("Sim")
    assert re.search("Qual o número do processo", texto(r))


async def test_resume_com_false_em_string_nao_quebra() -> None:
    f = _fluxo()
    await f.iniciar()
    await f.responder("false")


async def test_fluxo_completo_sem_processo_nome_confirmado_handoff_issue_49() -> None:
    f = _fluxo()
    await f.iniciar()
    await f.responder("false")
    r_apenado = await f.responder("11111111111")
    assert re.search("Confirma que a pessoa presa é", texto(r_apenado))
    r_confirma = await f.responder("true")
    assert re.search("parentesco", texto(r_confirma))
    r_final = await f.responder("amigo")
    assert pergunta(r_final) is None
    assert r_final["statusFinal"] == "handoff_humano", "sem número do processo não deveria concluir"
    assert r_final["motivoHandoff"] == "sem_numero_processo"
    assert re.search("número do processo", r_final["mensagemFinal"], re.IGNORECASE)


async def test_fluxo_completo_com_processo_nome_confirmado_concluido() -> None:
    f = _fluxo()
    await f.iniciar()
    await f.responder("true", "0000088-95.2026.8.19.0010")
    r_apenado = await f.responder("11111111111")
    assert re.search("Confirma que a pessoa presa é", texto(r_apenado))
    r_confirma = await f.responder("true")
    assert re.search("parentesco", texto(r_confirma))
    r_final = await f.responder("amigo")
    assert r_final["statusFinal"] == "concluido"
    assert r_final.get("motivoHandoff") is None


async def test_fluxo_completo_processo_de_origem_nao_suportada_handoff_issue_51() -> None:
    f = _fluxo()
    await f.iniciar()
    await f.responder("true", "0000000-00.0000.0.00.0000")
    r_apenado = await f.responder("11111111111")
    assert re.search("Confirma que a pessoa presa é", texto(r_apenado))
    r_confirma = await f.responder("true")
    assert re.search("parentesco", texto(r_confirma))
    r_final = await f.responder("amigo")
    assert r_final["statusFinal"] == "handoff_humano"
    assert r_final["motivoHandoff"] == "origem_outro_sistema"
    assert re.search("origem", r_final["mensagemFinal"], re.IGNORECASE)


async def test_fluxo_completo_processo_nao_encontrado_motivo_proprio() -> None:
    f = _fluxo()
    await f.iniciar()
    r_final = await f.responder("true", "0000000-00.0000.0.00.0001", "11111111111", "true", "amigo")
    assert r_final["statusFinal"] == "handoff_humano"
    assert r_final["motivoHandoff"] == "processo_nao_localizado"


@pytest.mark.parametrize(
    "rg",
    [
        pytest.param("22222222222", id="situacao-libertado"),
        pytest.param("44444444444", id="regime-aberto"),
    ],
)
async def test_fluxo_completo_dados_do_apenado_fora_do_permitido_issue_57(rg: str) -> None:
    # Testes de develop (situação e regime), um por sentinela. O tipo de preso saiu da regra na #561.
    f = _fluxo()
    await f.iniciar()
    r_final = await f.responder("true", "0000088-95.2026.8.19.0010", rg, "true", "amigo")
    assert r_final["statusFinal"] == "handoff_humano"
    assert r_final["motivoHandoff"] == "dados_pessoa_nao_atendidos"


async def test_561_tipo_de_preso_provisorio_conclui_se_situacao_e_regime_passam() -> None:
    # "33333333333" é a sentinela do mock: ATIVO, PROVISÓRIO, SEMIABERTO. O Felipe disse que o regime decide.
    f = _fluxo()
    await f.iniciar()
    r_final = await f.responder("true", "0000088-95.2026.8.19.0010", "33333333333", "true", "amigo")
    assert r_final["statusFinal"] == "concluido"
    assert r_final.get("motivoHandoff") is None


async def test_fluxo_completo_situacao_com_prefixo_em_conclui_issue_57() -> None:
    f = _fluxo()
    await f.iniciar()
    r_final = await f.responder("true", "0000088-95.2026.8.19.0010", "55555555555", "true", "amigo")
    assert r_final["statusFinal"] == "concluido", "'EM RESDOM' deveria ser reconhecido como 'RESDOM'"
    assert r_final.get("motivoHandoff") is None


async def test_esgota_cpf_do_assistido_entra_em_cadastro_e_conclui_issue_183() -> None:
    f = _fluxo()
    await f.iniciar({"viaOrquestrador": True})
    await f.responder("true", "0000088-95.2026.8.19.0010", "11111111111", "true", "amigo")
    t1 = await f.responder("00000000191")
    assert re.search("tentativa 1 de 3", texto(t1))
    await f.responder("Sim")
    t2 = await f.responder("00000000191")
    assert re.search("tentativa 2 de 3", texto(t2))
    await f.responder("Sim")
    t3 = await f.responder("00000000191")
    assert re.search("qual o seu nome completo", texto(t3))
    await f.responder("Maria de Teste")
    r_data_nasc = await f.responder("01/01/1990")
    assert re.search("CEP", texto(r_data_nasc))
    r_confirma = await f.responder("20000-000", "123", "não")
    assert re.search("Confirma que seus dados são", texto(r_confirma))
    r_final = await f.responder("sim")
    assert pergunta(r_final) is None
    assert r_final["statusFinal"] == "concluido"
    assert r_final.get("motivoHandoff") is None


async def test_cpf_do_assistido_com_falha_de_infra_handoff_direto_issue_172() -> None:
    f = _fluxo()
    await f.iniciar({"viaOrquestrador": True})
    await f.responder("false", "11111111111", "true", "amigo")
    r_final = await f.responder("66666666070")
    assert pergunta(r_final) is None, "nem retry de negócio, nem cadastro"
    assert r_final["statusFinal"] == "handoff_humano"
    assert r_final["motivoHandoff"] == "falha_infra_verde"


async def test_esgota_cpf_do_assistido_cadastro_falha_falha_cadastro_issue_183(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MOCK_CADASTRO_FALHA", "true")
    f = _fluxo()
    await f.iniciar({"viaOrquestrador": True})
    await f.responder("false", "11111111111", "true", "amigo")
    await f.responder("00000000191", "Sim", "00000000191", "Sim", "00000000191")
    r_final = await f.responder("Maria de Teste", "01/01/1990", "20000-000", "123", "não")
    assert pergunta(r_final) is None
    assert r_final["statusFinal"] == "handoff_humano"
    assert r_final["motivoHandoff"] == "falha_cadastro"
    assert re.search("Não consegui localizar nem cadastrar", r_final["mensagemFinal"])


async def test_cpf_do_assistido_valido_mas_nao_confirma_issue_189() -> None:
    f = _fluxo()
    await f.iniciar({"viaOrquestrador": True})
    await f.responder("false", "11111111111", "true", "amigo", "12345678909")
    r = await f.responder("não")
    assert pergunta(r) is None
    assert r["statusFinal"] == "handoff_humano"
    assert r["motivoHandoff"] == "assistido_nao_confirmado"


async def test_cadastra_assistido_novo_mas_nao_confirma_issue_189() -> None:
    f = _fluxo()
    await f.iniciar({"viaOrquestrador": True})
    await f.responder("false", "11111111111", "true", "amigo", "00000000191", "Não")
    await f.responder("Maria de Teste", "01/01/1990", "20000-000", "123", "não")
    r = await f.responder("não")
    assert pergunta(r) is None
    assert r["statusFinal"] == "handoff_humano"
    assert r["motivoHandoff"] == "assistido_nao_confirmado"


async def test_sem_via_orquestrador_com_processo_conclui_sem_perguntar_cpf_issue_191() -> None:
    f = _fluxo()
    await f.iniciar()
    r_final = await f.responder("true", "0000088-95.2026.8.19.0010", "11111111111", "true", "amigo")
    assert pergunta(r_final) is None, "deve concluir direto, sem CPF nem confirmação"
    assert r_final["statusFinal"] == "concluido"
    assert r_final.get("motivoHandoff") is None
    assert "dadosPessoa" not in r_final, "identificarAssistido nunca rodou"


async def test_confirmacao_de_nome_com_sim_literal_segue_pro_parentesco() -> None:
    f = _fluxo()
    await f.iniciar()
    r_confirma = await f.responder("Não", "11111111111", "Sim")
    assert re.search("parentesco", texto(r_confirma)), "'Sim' deveria confirmar o nome"


async def test_nome_nao_confirmado_handoff_sem_perguntar_parentesco() -> None:
    f = _fluxo()
    await f.iniciar()
    r_final = await f.responder("false", "11111111111", "false")
    assert pergunta(r_final) is None
    assert r_final["statusFinal"] == "handoff_humano"


async def test_rg_nao_encontrado_pergunta_se_quer_tentar_de_novo() -> None:
    f = _fluxo()
    await f.iniciar()
    r = await f.responder("false", "000000000")
    p = pergunta(r)
    assert p is not None and p["tipo"] == "sim_nao"
    assert re.search("tentativa 1 de 3", p["pergunta"])


async def test_rg_nao_encontrado_aceita_tentar_de_novo_e_acha_na_segunda() -> None:
    f = _fluxo()
    await f.iniciar()
    await f.responder("false", "000000000")
    r_pergunta = await f.responder("true")
    assert re.search("RG da pessoa presa", texto(r_pergunta))
    r_apenado = await f.responder("11111111111")
    assert re.search("Confirma que a pessoa presa é", texto(r_apenado))


async def test_rg_nao_encontrado_digita_rg_novo_direto_na_confirmacao_issue_54() -> None:
    f = _fluxo()
    await f.iniciar()
    await f.responder("false", "000000000")
    r_apenado = await f.responder("11111111111")
    assert re.search("Confirma que a pessoa presa é", texto(r_apenado)), "deveria consultar direto, sem perguntar o RG de novo"


async def test_rg_nao_encontrado_resposta_invalida_na_confirmacao_vira_nao() -> None:
    f = _fluxo()
    await f.iniciar()
    await f.responder("false", "000000000")
    r_final = await f.responder("não sei")
    assert pergunta(r_final) is None
    assert r_final["statusFinal"] == "handoff_humano"


async def test_rg_nao_encontrado_nao_quer_tentar_handoff_direto() -> None:
    f = _fluxo()
    await f.iniciar()
    await f.responder("false", "000000000")
    r_final = await f.responder("false")
    assert pergunta(r_final) is None
    assert r_final["statusFinal"] == "handoff_humano"


async def test_rg_nao_encontrado_3x_esgota_e_vai_pro_atendente() -> None:
    f = _fluxo()
    await f.iniciar()
    await f.responder("false")
    r1 = await f.responder("000000000")
    assert re.search("tentativa 1 de 3", texto(r1))
    await f.responder("true")
    r2 = await f.responder("000000000")
    assert re.search("tentativa 2 de 3", texto(r2))
    await f.responder("true")
    r_final = await f.responder("000000000")
    assert pergunta(r_final) is None, "esgotou as 3 tentativas"
    assert r_final["statusFinal"] == "handoff_humano"


async def test_rg_com_falha_de_infra_handoff_direto_falha_infra_verde_issue_172() -> None:
    f = _fluxo()
    await f.iniciar()
    r_final = await f.responder("false", "66666666666")
    assert pergunta(r_final) is None
    assert r_final["statusFinal"] == "handoff_humano"
    assert r_final["motivoHandoff"] == "falha_infra_verde"


async def test_rg_com_letras_rejeitado_sem_consultar_verde_nem_contar_tentativa() -> None:
    f = _fluxo()
    await f.iniciar()
    r = await f.responder("false", "abc123")
    assert re.search("RG da pessoa presa|apenas números", texto(r))
    assert r.get("dadosApenado") is None, "não deveria ter chamado consultarApenado"
    assert r.get("tentativasRg") is None, "rejeição de formato não conta tentativa"


async def test_rg_com_letras_corrige_na_segunda_e_segue() -> None:
    f = _fluxo()
    await f.iniciar()
    r = await f.responder("false", "abc123", "11111111111")
    assert re.search("Confirma que a pessoa presa é", texto(r))


# ---- #475: a pergunta do RG mostra os formatos aceitos ------------------------------
# Decisão da Nicole (2026-11-12): os dois formatos que a Maria aceita desde o #343. Cobre os casos aposentados
# pessoa-presa-resposta-texto-sem-opcoes-200, pp_sem_processo e orq_identifica_responde
# (tests/api/casos_aposentados.py).


async def test_475_pergunta_do_rg_mostra_os_formatos_aceitos() -> None:
    f = _fluxo()
    await f.iniciar()
    r = await f.responder("false")
    assert texto(r) == ("Qual o RG da pessoa presa? Pode escrever só os números ou com pontos e traço. Exemplo: 123456789 ou 12.345.678-9.")


async def test_475_os_dois_formatos_do_exemplo_sao_aceitos() -> None:
    for rg in ("11111111111", "11.111.111-111"):
        f = _fluxo()
        await f.iniciar()
        r = await f.responder("false", rg)
        assert re.search("Confirma que a pessoa presa é", texto(r)), rg


# ---- #394: limite de recusas do RG pelo formato -------------------------------------
# Decisão da Nicole (2026-11-12): a mensagem diz a tentativa e dá um exemplo fictício; na 3ª recusa, a
# conversa vai para o atendimento humano com `motivoHandoff: rg_formato_invalido`. Cobre o caso aposentado
# pp_rg_invalido (tests/api/casos_aposentados.py).


async def test_394_recusa_diz_a_tentativa_e_da_um_exemplo() -> None:
    f = _fluxo()
    await f.iniciar()
    r1 = await f.responder("false", "abc123")
    assert texto(r1) == (
        "Não consegui ler esse RG (tentativa 1 de 3). Escreva só os números do RG da pessoa presa, sem letras. Por exemplo: 123456789."
    )
    r2 = await f.responder("12/345")
    assert texto(r2).startswith("Não consegui ler esse RG (tentativa 2 de 3).")


async def test_394_terceira_recusa_vai_para_o_atendimento_humano_sem_consultar_o_verde() -> None:
    f = _fluxo()
    await f.iniciar()
    # #538: "não sei o RG" tem caminho próprio desde a #538; a 3ª recusa aqui é um texto que não é RG.
    r = await f.responder("false", "abc", "12/345", "rg?")
    assert pergunta(r) is None
    assert (r["statusFinal"], r["motivoHandoff"]) == ("handoff_humano", "rg_formato_invalido")
    assert r.get("dadosApenado") is None, "nenhuma consulta ao Verde"
    # O texto recusado não fica no estado (nem nos metadados).
    assert r.get("rg") is None


async def test_394_rg_certo_depois_de_duas_recusas_segue_normal() -> None:
    f = _fluxo()
    await f.iniciar()
    r = await f.responder("false", "abc", "12/345", "11.111.111-111")
    assert re.search("Confirma que a pessoa presa é", texto(r))


async def test_394_evento_da_recusa_sem_o_que_foi_digitado(capsys: pytest.CaptureFixture[str]) -> None:
    f = _fluxo()
    await f.iniciar()
    capsys.readouterr()
    await f.responder("false", "ab12c3")
    saida = capsys.readouterr().out
    [linha] = [x for x in saida.splitlines() if '"rg_recusado_formato"' in x]
    assert '"recusa":1' in linha.replace(" ", "")
    assert '"digitos":3' in linha.replace(" ", "")
    assert '"temLetra":true' in linha.replace(" ", "")
    assert "ab12c3" not in saida


# ---- #497: um CPF no lugar do RG não vai ao Verde ----------------------------------
# Decisão da Nicole (2026-11-16): conferido pelos dígitos verificadores, sem IA. Conta como recusa pelo formato
# (limite de 3, `rg_formato_invalido`) e não gasta tentativa do Verde. CPFs fictícios.

TEXTO_RG_PARECE_CPF_1 = (
    "Esse número parece um CPF. Preciso do RG da pessoa presa: o número da identidade dela (tentativa 1 de 3). "
    "Pode escrever só os números ou com pontos e traço."
)


async def test_497_cpf_na_pergunta_do_rg_pede_o_rg_sem_consultar_o_verde() -> None:
    f = _fluxo()
    await f.iniciar()
    r = await f.responder("false", "123.456.789-09")
    assert texto(r) == TEXTO_RG_PARECE_CPF_1
    assert r.get("dadosApenado") is None, "não deveria ter consultado o Verde"
    assert r.get("tentativasRg") is None, "o CPF não gasta tentativa do Verde"


async def test_750_cpf_extraido_pela_ia_nao_vai_ao_verde(monkeypatch: pytest.MonkeyPatch) -> None:
    """Limites da IA (#750, docs/ia.md), com a extração livre ligada: o RG que a IA tira do relato passa pela mesma regra
    do RG digitado (#497), e o que a extração devolve a mais (um desfecho inventado) não entra na conversa."""
    monkeypatch.setenv("EXTRACAO_LIVRE_IA", "true")

    async def extracao(_: str) -> dict[str, Any]:
        # CPF fictício, e campos de desfecho que o modelo não devia devolver: a extração espalha o que vem.
        return {"rg": "123.456.789-09", "statusFinal": "concluido", "motivoHandoff": "x", "viaIA": True}

    monkeypatch.setattr(pessoa_presa, "extrair_campos_livre", extracao)
    f = Fluxo(obter_grafo(), "teste-limites")
    await f.iniciar()
    r = await f.responder("meu irmão foi preso", "false")
    assert texto(r) == TEXTO_RG_PARECE_CPF_1
    assert r.get("dadosApenado") is None, "o CPF não pode ir ao Verde como RG"
    assert r.get("statusFinal") is None and r.get("motivoHandoff") is None, "a IA não decide o desfecho"


RELATO_INVENTADO = "meu primo de segundo grau foi preso ontem"


async def _com_extracao(monkeypatch: pytest.MonkeyPatch, extraido: dict[str, Any]) -> Fluxo:
    """#759: o fluxo com a extração livre ligada e a resposta da IA simulada; devolve o fluxo depois do relato."""
    monkeypatch.setenv("EXTRACAO_LIVRE_IA", "true")

    async def extracao(_: str) -> dict[str, Any]:
        return {**extraido, "viaIA": True}

    monkeypatch.setattr(pessoa_presa, "extrair_campos_livre", extracao)
    return Fluxo(obter_grafo(), "teste-759")


def _descartes(saida: str) -> list[dict[str, Any]]:
    return [json.loads(linha) for linha in saida.splitlines() if '"extracao_descartada"' in linha]


# "Outro" escrito pela IA é "não soube"; "meu filho" pede a pergunta de mãe ou pai, que é a própria pergunta do parentesco.
@pytest.mark.parametrize("parentesco", ["Primo de segundo grau", None, 123, "", "Outro", "meu filho"])
async def test_759_parentesco_fora_da_lista_faz_a_maria_perguntar(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], parentesco: Any
) -> None:
    f = await _com_extracao(monkeypatch, {"temProcesso": False, "rg": "11111111111", "parentesco": parentesco})
    await f.iniciar()
    capsys.readouterr()
    r = await f.responder(RELATO_INVENTADO)
    assert re.search("Confirma que a pessoa presa é", texto(r))
    r = await f.responder("Sim")
    assert re.search("parentesco", texto(r)), "a Maria pergunta o parentesco, como faria sem a extração"
    assert "parentesco" not in await f.estado()
    [descarte] = _descartes(capsys.readouterr().out)
    motivo = "fora_da_lista" if isinstance(parentesco, str) else "tipo_errado"
    assert (descarte["campo"], descarte["motivo"]) == ("parentesco", motivo)
    linha = json.dumps(descarte, ensure_ascii=False)
    assert "segundo grau" not in linha and RELATO_INVENTADO not in linha, "o log não leva o valor nem o relato"


@pytest.mark.parametrize(
    ("parentesco", "esperado"), [("Primo(a)", "Primo(a)"), ("esposa", "Esposo(a)"), (" tia ", "Tio(a)"), ("vizinho", "Outro")]
)
async def test_759_parentesco_reconhecido_pula_a_pergunta(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], parentesco: str, esperado: str
) -> None:
    f = await _com_extracao(monkeypatch, {"temProcesso": False, "rg": "11111111111", "parentesco": parentesco})
    await f.iniciar()
    await f.responder(RELATO_INVENTADO)
    r = await f.responder("Sim")
    assert pergunta(r) is None, "sem pergunta do parentesco"
    assert r["parentesco"] == esperado
    assert (r["statusFinal"], r["motivoHandoff"]) == ("handoff_humano", "sem_numero_processo")
    assert _descartes(capsys.readouterr().out) == []


class _LogFalso:
    """Captura os `warn` do `conferir_parentesco_conhecido` (#764), no lugar do `LogRequisicao`."""

    def __init__(self) -> None:
        self.avisos: list[dict[str, Any]] = []

    def warn(self, mensagem: str, **kw: Any) -> None:
        self.avisos.append({"mensagem": mensagem, **kw})


# "Outro" vindo da Tykhe vale (D1), ao contrário do "Outro" da IA; "esposa" é lido pelas palavras.
@pytest.mark.parametrize(("enviado", "esperado"), [("Tio(a)", "Tio(a)"), ("esposa", "Esposo(a)"), ("Outro", "Outro")])
def test_764_parentesco_valido_da_tykhe_pula_a_pergunta(enviado: Any, esperado: str) -> None:
    log = _LogFalso()
    dados = pessoa_presa.conferir_parentesco_conhecido({"parentesco": enviado, "rg": "x"}, log, "atendimentos")
    assert dados["parentesco"] == esperado, "continua no estado: o nó pula a pergunta"
    assert dados["rg"] == "x", "os outros campos ficam"
    assert log.avisos == []


# "" e fora da lista: "fora_da_lista"; `null` (D2) e tipo errado: "tipo_errado". Todos fazem a Maria perguntar.
@pytest.mark.parametrize(
    ("enviado", "motivo"),
    [("Primo de segundo grau", "fora_da_lista"), ("", "fora_da_lista"), (None, "tipo_errado"), (123, "tipo_errado")],
)
def test_764_parentesco_invalido_da_tykhe_e_retirado_e_logado(enviado: Any, motivo: str) -> None:
    log = _LogFalso()
    dados = pessoa_presa.conferir_parentesco_conhecido({"parentesco": enviado, "rg": "x"}, log, "orquestrador")
    assert "parentesco" not in dados, "retirado: sem a chave, o nó faz a pergunta"
    assert dados["rg"] == "x", "só o parentesco sai"
    [aviso] = log.avisos
    assert (aviso["evento"], aviso["motivo"], aviso["origem"]) == ("parentesco_conhecido_descartado", motivo, "orquestrador")
    linha = json.dumps(aviso, ensure_ascii=False, default=str)
    assert "segundo grau" not in linha and "123" not in linha, "o log leva só o motivo, nunca o valor"


def test_764_sem_parentesco_nao_mexe_nos_dados() -> None:
    log = _LogFalso()
    dados = pessoa_presa.conferir_parentesco_conhecido({"rg": "x"}, log, "atendimentos")
    assert dados == {"rg": "x"} and log.avisos == []


@pytest.mark.parametrize("tem_processo", ["false", "true", None, 0, "não"])
async def test_759_tem_processo_que_nao_e_booleano_faz_a_maria_perguntar(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tem_processo: Any
) -> None:
    f = await _com_extracao(monkeypatch, {"temProcesso": tem_processo})
    await f.iniciar()
    capsys.readouterr()
    r = await f.responder(RELATO_INVENTADO)
    p = pergunta(r)
    assert p is not None and p["tipo"] == "sim_nao"
    assert re.search("número do processo", p["pergunta"]), "a Maria pergunta se tem processo"
    [descarte] = _descartes(capsys.readouterr().out)
    assert (descarte["campo"], descarte["motivo"]) == ("temProcesso", "tipo_errado")
    # Quem responde "Não" segue para o RG, e não para o número do processo.
    r = await f.responder("Não")
    assert re.search("RG", texto(r))


async def test_759_tem_processo_booleano_pula_a_pergunta(monkeypatch: pytest.MonkeyPatch) -> None:
    f = await _com_extracao(monkeypatch, {"temProcesso": True})
    await f.iniciar()
    r = await f.responder(RELATO_INVENTADO)
    assert re.search("Qual o número do processo", texto(r))
    f = await _com_extracao(monkeypatch, {"temProcesso": False})
    await f.iniciar()
    r = await f.responder(RELATO_INVENTADO)
    assert re.search("RG", texto(r)) and not re.search("número do processo", texto(r))


@pytest.mark.parametrize("valor", [None, 123, "", "   "])
async def test_759_numero_do_processo_sem_texto_faz_a_maria_perguntar(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], valor: Any
) -> None:
    """Um `null` gravado pularia a pergunta do número e consultaria o Verde com o número vazio."""
    f = await _com_extracao(monkeypatch, {"temProcesso": True, "numeroProcesso": valor})
    await f.iniciar()
    capsys.readouterr()
    r = await f.responder(RELATO_INVENTADO)
    assert re.search("Qual o número do processo", texto(r))
    assert "numeroProcesso" not in await f.estado()
    [descarte] = _descartes(capsys.readouterr().out)
    assert (descarte["campo"], descarte["motivo"]) == ("numeroProcesso", "tipo_errado")


@pytest.mark.parametrize("valor", [None, 123, ""])
async def test_759_rg_sem_texto_faz_a_maria_perguntar_sem_gastar_tentativa(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], valor: Any
) -> None:
    f = await _com_extracao(monkeypatch, {"temProcesso": False, "rg": valor})
    await f.iniciar()
    capsys.readouterr()
    r = await f.responder(RELATO_INVENTADO)
    assert texto(r).startswith("Qual o RG da pessoa presa?"), "a pergunta do RG, sem recusa nem tentativa gasta"
    assert r.get("tentativasRg") is None and r.get("recusasRgFormato") is None
    [descarte] = _descartes(capsys.readouterr().out)
    assert (descarte["campo"], descarte["motivo"]) == ("rg", "tipo_errado")


# #787: o guardrail da conta (#767) troca o RG por `{rg}` antes do modelo, e a IA devolve o marcador, com ou sem as chaves.
@pytest.mark.parametrize("valor", ["rg", "{rg}", "RG"])
async def test_787_rg_mascarado_pelo_guardrail_faz_a_maria_perguntar_sem_gastar_recusa(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], valor: str
) -> None:
    f = await _com_extracao(monkeypatch, {"temProcesso": False, "rg": valor})
    await f.iniciar()
    capsys.readouterr()
    r = await f.responder(RELATO_INVENTADO)
    assert texto(r).startswith("Qual o RG da pessoa presa?"), "a pergunta do RG, e não 'não consegui ler esse RG'"
    assert r.get("tentativasRg") is None and r.get("recusasRgFormato") is None
    assert (await f.estado()).get("rg") is None
    [descarte] = _descartes(capsys.readouterr().out)
    assert (descarte["campo"], descarte["motivo"]) == ("rg", "sem_digito")


@pytest.mark.parametrize("valor", ["processo-cnj", "{processo-cnj}"])
async def test_787_processo_mascarado_pelo_guardrail_faz_a_maria_perguntar(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], valor: str
) -> None:
    f = await _com_extracao(monkeypatch, {"temProcesso": True, "numeroProcesso": valor})
    await f.iniciar()
    capsys.readouterr()
    r = await f.responder(RELATO_INVENTADO)
    assert re.search("Qual o número do processo", texto(r)), "a pergunta do número, e não 'não consegui ler'"
    assert "numeroProcesso" not in await f.estado()
    [descarte] = _descartes(capsys.readouterr().out)
    assert (descarte["campo"], descarte["motivo"]) == ("numeroProcesso", "sem_digito")


async def test_787_rg_com_digitos_continua_gravado(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """Controle: o RG que a IA leu de verdade pula a pergunta, como antes (o mesmo de `test_759_parentesco_reconhecido`)."""
    f = await _com_extracao(monkeypatch, {"temProcesso": False, "rg": "11111111111"})
    await f.iniciar()
    capsys.readouterr()
    r = await f.responder(RELATO_INVENTADO)
    assert re.search("Confirma que a pessoa presa é", texto(r))
    assert _descartes(capsys.readouterr().out) == []


async def test_497_tres_cpfs_vao_para_o_atendimento_humano_como_rg_formato_invalido() -> None:
    f = _fluxo()
    await f.iniciar()
    r = await f.responder("false", "12345678909", "52998224725", "123.456.789-09")
    assert pergunta(r) is None
    assert (r["statusFinal"], r["motivoHandoff"]) == ("handoff_humano", "rg_formato_invalido")
    assert r.get("dadosApenado") is None, "nenhuma consulta ao Verde"
    assert r.get("rg") is None


async def test_497_cpf_e_letras_contam_juntos_no_limite() -> None:
    f = _fluxo()
    await f.iniciar()
    r = await f.responder("false", "abc", "12345678909")
    assert texto(r).startswith("Esse número parece um CPF.")
    assert "(tentativa 2 de 3)" in texto(r)


async def test_497_cpf_e_depois_o_rg_segue_normal() -> None:
    f = _fluxo()
    await f.iniciar()
    r = await f.responder("false", "12345678909", "123456789")
    assert re.search("Confirma que a pessoa presa é", texto(r))


@pytest.mark.parametrize("rg", ["12345678900", "11111111111", "11.111.111-111"])
async def test_497_rg_de_11_digitos_que_nao_e_cpf_segue_para_o_verde(rg: str) -> None:
    f = _fluxo()
    await f.iniciar()
    r = await f.responder("false", rg)
    assert re.search("Confirma que a pessoa presa é", texto(r)), rg


async def test_497_cpf_digitado_direto_no_quer_tentar_de_novo_nao_consulta() -> None:
    f = _fluxo()
    await f.iniciar()
    r = await f.responder("false", "000000000", "123.456.789-09")
    assert texto(r) == TEXTO_RG_PARECE_CPF_1
    assert r["tentativasRg"] == 1, "só a consulta do RG não encontrado"


async def test_497_evento_rg_parece_cpf_sem_o_numero(capsys: pytest.CaptureFixture[str]) -> None:
    f = _fluxo()
    await f.iniciar()
    capsys.readouterr()
    await f.responder("false", "123.456.789-09")
    saida = capsys.readouterr().out
    [linha] = [x for x in saida.splitlines() if '"rg_parece_cpf"' in x]
    assert '"recusa":1' in linha.replace(" ", "")
    assert '"rg_recusado_formato"' not in saida
    assert "123.456.789-09" not in saida and "12345678909" not in saida


# ---- #538: "não sei" ou "não tenho" na pergunta do RG --------------------------------
# Decisão da Nicole (2026-11-18, revista em 2026-12-21 no teste local): quem **não tem** o RG vai na hora para o
# atendimento humano (`motivoHandoff: rg_desconhecido`), sem a Maria perguntar de novo o que a pessoa já respondeu.
# Quem **não sabe** recebe uma vez a explicação de onde achar o RG; na 2ª vez (ou com o pedido do atendimento), vai.
# Nenhum dos dois conta como recusa pelo formato.

TEXTO_RG_DESCONHECIDO = (
    "Tudo bem. O RG fica na carteira de identidade da pessoa presa; se alguém da família tiver uma cópia, o número está "
    "nela. Se você não tiver o documento agora, me diga que eu passo sua conversa para o atendimento humano."
)
MENSAGEM_HANDOFF_RG_DESCONHECIDO = (
    "Tudo bem. Sem o RG, não consigo encontrar a pessoa presa por aqui. Vou passar sua conversa para o atendimento humano."
)


@pytest.mark.parametrize(
    "resposta",
    ["não sei", "Não sei o RG dele", "n sei", "nem sei", "sei não", "sei lá", "não lembro", "esqueci", "NÃO SEI!!!"],
)
async def test_538_nao_sei_explica_uma_vez_e_nao_conta_como_recusa(resposta: str) -> None:
    f = _fluxo()
    await f.iniciar()
    r = await f.responder("false", resposta)
    assert texto(r) == TEXTO_RG_DESCONHECIDO, resposta
    assert r.get("recusasRgFormato") is None, "não conta como recusa pelo formato"
    assert r.get("dadosApenado") is None, "não consulta o Verde"
    assert r.get("rg") is None, "o texto não fica no estado"


@pytest.mark.parametrize(
    "resposta",
    [
        # A frase do teste local de 2026-12-21: a Maria perguntava de novo o que a pessoa já tinha respondido.
        "Não tenho RG da pessoa presa, só sei o nome todo",
        "não tenho",
        "Não tenho o RG",
        "nao tenho esse documento",
        "não temos",
        "perdi",
        "perdeu tudo",
        "não acho o documento",
        "ficou na delegacia",
        "o documento tá com ele",
        "está com a polícia",
        "levaram os documentos dele",
        "foi apreendido",
        "estou sem o rg",
    ],
)
async def test_538_nao_tenho_vai_na_hora_para_o_atendimento_humano(resposta: str) -> None:
    f = _fluxo()
    await f.iniciar()
    r = await f.responder("false", resposta)
    assert pergunta(r) is None, f"não pergunta de novo: {resposta}"
    assert (r["statusFinal"], r["motivoHandoff"]) == ("handoff_humano", "rg_desconhecido"), resposta
    assert r["mensagemFinal"] == MENSAGEM_HANDOFF_RG_DESCONHECIDO
    assert r.get("dadosApenado") is None, "não consulta o Verde"
    assert r.get("rg") is None, "o texto não fica no estado"


@pytest.mark.parametrize(
    "resposta",
    [
        # Achados da revisão do PR: quem não tem certeza ou ainda vai procurar recebe a explicação, não o encerramento.
        "Não tenho certeza",
        "Nao encontrei ainda, vou procurar",
        "ainda não tenho, vou pedir pra minha mãe",
        # Um "não" seco na pergunta do RG: a explicação, não "Não consegui ler esse RG".
        "Não",
        "n",
        "não conheço",
    ],
)
async def test_538_revisao_quem_ainda_pode_achar_recebe_a_explicacao(resposta: str) -> None:
    f = _fluxo()
    await f.iniciar()
    r = await f.responder("false", resposta)
    assert texto(r) == TEXTO_RG_DESCONHECIDO, resposta


@pytest.mark.parametrize("resposta", ["Não tem problema, vou procurar", "não, tenho sim"])
async def test_538_revisao_frases_que_nao_dizem_nao_tenho_nao_encerram(resposta: str) -> None:
    f = _fluxo()
    await f.iniciar()
    r = await f.responder("false", resposta)
    assert pergunta(r) is not None, f"não encerra: {resposta}"
    assert r.get("statusFinal") is None, resposta


@pytest.mark.parametrize("resposta", ["vou falar com a família", "minha mãe passa o número depois", "ok vou ver com o advogado"])
async def test_538_revisao_depois_da_explicacao_conversa_sobre_achar_o_rg_nao_encerra(resposta: str) -> None:
    f = _fluxo()
    await f.iniciar()
    r = await f.responder("false", "não sei", resposta)
    assert r.get("statusFinal") is None, f"não encerra: {resposta}"


async def test_538_revisao_nao_seco_depois_da_explicacao_encaminha() -> None:
    """A explicação diz "se você não tiver o documento agora, me diga": um "não" depois dela encaminha."""
    f = _fluxo()
    await f.iniciar()
    r = await f.responder("false", "não sei", "não")
    assert (r["statusFinal"], r["motivoHandoff"]) == ("handoff_humano", "rg_desconhecido")


@pytest.mark.parametrize("resposta", ["abc", "rg?", "pra que vc precisa do rg?", "só tenho a certidão 12"])
async def test_538_outras_respostas_continuam_sendo_recusa_pelo_formato(resposta: str) -> None:
    f = _fluxo()
    await f.iniciar()
    r = await f.responder("false", resposta)
    assert texto(r).startswith("Não consegui ler esse RG (tentativa 1 de 3)."), resposta


async def test_538_com_numero_nao_entra_na_regra() -> None:
    """A resposta com número nunca entra na regra (texto da issue): vai ao Verde se for só número, senão é recusa."""
    f = _fluxo()
    await f.iniciar()
    r = await f.responder("false", "não sei se é esse: 123456789")
    assert texto(r).startswith("Não consegui ler esse RG (tentativa 1 de 3).")


@pytest.mark.parametrize("segunda", ["não sei", "não tenho", "esqueci"])
async def test_538_nao_sei_e_depois_nao_sei_ou_nao_tenho_vai_para_o_atendimento_humano(segunda: str) -> None:
    f = _fluxo()
    await f.iniciar()
    r = await f.responder("false", "não sei", segunda)
    assert pergunta(r) is None
    assert (r["statusFinal"], r["motivoHandoff"]) == ("handoff_humano", "rg_desconhecido")
    assert r["mensagemFinal"] == MENSAGEM_HANDOFF_RG_DESCONHECIDO
    assert r.get("dadosApenado") is None, "nenhuma consulta ao Verde"
    assert r.get("rg") is None


@pytest.mark.parametrize("pedido", ["pode passar", "Quero falar com um atendente", "sim", "Sim, por favor", "atendimento humano"])
async def test_538_depois_da_primeira_vez_o_pedido_do_atendimento_encaminha(pedido: str) -> None:
    f = _fluxo()
    await f.iniciar()
    r = await f.responder("false", "não sei", pedido)
    assert (r["statusFinal"], r["motivoHandoff"]) == ("handoff_humano", "rg_desconhecido"), pedido


async def test_538_pedido_do_atendimento_sem_ter_dito_nao_sei_e_recusa_pelo_formato() -> None:
    f = _fluxo()
    await f.iniciar()
    r = await f.responder("false", "pode passar")
    assert texto(r).startswith("Não consegui ler esse RG (tentativa 1 de 3).")


async def test_538_rg_certo_depois_do_nao_sei_segue_normal() -> None:
    f = _fluxo()
    await f.iniciar()
    r = await f.responder("false", "não sei", "11.111.111-111")
    assert re.search("Confirma que a pessoa presa é", texto(r))


async def test_538_recusas_e_nao_sei_contam_separado() -> None:
    """Duas recusas pelo formato e um "não sei" não chegam às 3 recusas; a recusa seguinte é a 3ª."""
    f = _fluxo()
    await f.iniciar()
    r = await f.responder("false", "abc", "12/345", "não sei")
    assert texto(r) == TEXTO_RG_DESCONHECIDO
    r = await f.responder("xyz")
    assert (r["statusFinal"], r["motivoHandoff"]) == ("handoff_humano", "rg_formato_invalido")


@pytest.mark.parametrize(
    ("respostas", "tipos"),
    [
        (["ficou na delegacia"], ["nao_tem"]),
        (["não sei", "esqueci"], ["nao_sabe", "nao_sabe"]),
        (["não sei", "pode passar"], ["nao_sabe", "pediu_atendimento"]),
    ],
)
async def test_538_evento_rg_desconhecido_com_o_tipo_e_sem_o_texto(
    capsys: pytest.CaptureFixture[str], respostas: list[str], tipos: list[str]
) -> None:
    f = _fluxo()
    await f.iniciar()
    capsys.readouterr()
    await f.responder("false", *respostas)
    saida = capsys.readouterr().out
    linhas = [x for x in (y.replace(" ", "") for y in saida.splitlines()) if '"evento":"rg_desconhecido"' in x]
    assert len(linhas) == len(tipos)
    for vez, (linha, tipo) in enumerate(zip(linhas, tipos, strict=True), start=1):
        assert f'"vez":{vez}' in linha
        assert f'"tipo":"{tipo}"' in linha
    assert '"rg_recusado_formato"' not in saida
    for resposta in respostas:
        assert resposta.replace(" ", "") not in "".join(linhas)


async def test_538_motivo_rg_desconhecido_e_conhecido() -> None:
    """#639: motivo fora da lista vira `inesperado` e avisa a equipe; o novo precisa estar na lista."""
    from maria.shared.motivos_handoff import motivo_do_handoff

    assert motivo_do_handoff("rg_desconhecido") == "rg_desconhecido"


# ---- #551: a confirmação do RG mostra o nome completo da pessoa presa -------------
# Pedido do Ícaro (2026-11-25), que desfaz o item 2 da #393. A confirmação do CPF do
# assistido continua mascarada (tests/subgrafos/test_subgrafos.py).


async def test_551_confirmacao_do_rg_mostra_o_nome_completo() -> None:
    f = _fluxo()
    await f.iniciar()
    r = await f.responder("false", "11111111111")
    assert texto(r) == "Confirma que a pessoa presa é Pessoa de Teste (mock)?"


def test_551_texto_da_confirmacao_com_nome_real_e_sem_nome() -> None:
    from maria.fluxos.pessoa_presa.graph import texto_confirma_nome

    assert texto_confirma_nome({"dadosApenado": {"encontrado": True, "nome": "JOSE DOS SANTOS PEREIRA"}}) == (
        "Confirma que a pessoa presa é JOSE DOS SANTOS PEREIRA?"
    )
    assert texto_confirma_nome({}) == "Confirma que a pessoa presa é essa pessoa?"


async def test_extracao_livre_campos_pre_preenchidos_pulam_perguntas_mas_verde_roda() -> None:
    f = _fluxo()
    r = await f.iniciar({"temProcesso": True, "numeroProcesso": "0000088-95.2026.8.19.0010", "rg": "11111111111", "parentesco": "amigo"})
    assert re.search("Confirma que a pessoa presa é", texto(r))
    assert r["dadosApenado"]["encontrado"] is True
    # #484: a consulta de processo roda em segundo plano e entra no estado no `concluir`.
    assert "dadosProcesso" not in r
    r = await f.responder("Sim")
    assert isinstance(r["dadosProcesso"]["encontrado"], bool)


async def test_extracao_livre_confirmacao_de_nome_nunca_pula() -> None:
    r = await _fluxo().iniciar({"temProcesso": False, "rg": "11111111111", "parentesco": "amigo"})
    p = pergunta(r)
    assert p is not None and p["tipo"] == "sim_nao"
    assert re.search("Confirma que a pessoa presa é", p["pergunta"])


async def test_extracao_livre_rg_pre_preenchido_que_falha_entra_no_retry() -> None:
    r = await _fluxo().iniciar({"temProcesso": False, "rg": "000000000"})
    assert re.search("tentativa 1 de 3", texto(r))


async def test_extracao_livre_rg_pre_preenchido_invalido_e_rejeitado() -> None:
    r = await _fluxo().iniciar({"temProcesso": False, "rg": "amigo"})
    assert re.search("RG da pessoa presa|apenas números", texto(r))


async def test_extracao_livre_ligada_pausa_na_pergunta_livre(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EXTRACAO_LIVRE_IA", "true")
    r = await _fluxo().iniciar()
    p = pergunta(r)
    assert p is not None and p["tipo"] == "texto"
    assert re.search("situação", p["pergunta"])


async def test_extracao_livre_ligada_em_teste_nao_extrai_e_segue(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EXTRACAO_LIVRE_IA", "true")
    f = _fluxo()
    await f.iniciar()
    r = await f.responder("meu marido tá preso, RG 11111111111, sou esposa")
    p = pergunta(r)
    assert p is not None and p["tipo"] == "sim_nao"
    assert re.search("número do processo", p["pergunta"]), "nada extraído em APP_ENV=test"


async def _ate_parentesco(resposta: str) -> dict[str, Any]:
    f = _fluxo()
    await f.iniciar()
    return await f.responder("false", "11111111111", "true", resposta)


async def test_parentesco_relato_indireto_classificado_issue_17(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MOCK_CLASSIFICACAO_PARENTESCO", "Ex-esposo(a)")
    r = await _ate_parentesco("Fui casada por dez anos mas já nos divorciamos")
    assert r["parentesco"] == "Ex-esposo(a)"


async def test_parentesco_valor_da_lista_issue_17(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MOCK_CLASSIFICACAO_PARENTESCO", "Amigo(a)")
    r = await _ate_parentesco("amigo")
    assert r["parentesco"] == "Amigo(a)"


@pytest.mark.parametrize(
    ("resposta", "esperado"),
    [("genro", "Genro/Nora"), ("sou casada com o filho dele", "Genro/Nora"), ("sou a mãe dele", "Mãe"), ("meu tio", "Sobrinho(a)")],
)
async def test_212_parentesco_pelas_palavras_sem_ia(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], resposta: str, esperado: str
) -> None:
    """A IA (simulada) diria "Sogro(a)"; a resposta lida pelas palavras não chega a ela e não gasta tokens."""
    monkeypatch.setenv("MOCK_CLASSIFICACAO_PARENTESCO", "Sogro(a)")
    capsys.readouterr()
    r = await _ate_parentesco(resposta)
    assert r["parentesco"] == esperado
    saida = capsys.readouterr().out
    [linha] = [x for x in saida.splitlines() if '"parentesco_sem_ia"' in x]
    assert resposta not in linha and esperado not in linha, "o log não leva a resposta nem o valor"


async def test_212_frase_que_pede_interpretacao_continua_com_a_ia(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MOCK_CLASSIFICACAO_PARENTESCO", "Ex-esposo(a)")
    r = await _ate_parentesco("fui casada com ele mas a gente se separou")
    assert r["parentesco"] == "Ex-esposo(a)"


async def test_parentesco_sem_match_cai_em_outro_issue_17(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MOCK_CLASSIFICACAO_PARENTESCO", raising=False)
    r = await _ate_parentesco("um relato qualquer sem relação clara")
    assert r["parentesco"] == "Outro"


# ---- #212: o parentesco da IA só vale se estiver na lista ----------------------------
# Decisão da Nicole (2026-11-12): a IA escolhe da lista, sem inventar. Na comparação da #472, o Haiku
# devolveu "Irmã(o)", que chegaria à Tykhe em metadados.parentesco.


def _ia_de_parentesco(monkeypatch: pytest.MonkeyPatch, escolha: Any) -> None:
    from maria.fluxos.pessoa_presa import graph

    async def falsa(mensagem: str, sistema: str, ids: list[str]) -> dict[str, Any]:
        assert sistema == graph.SISTEMA_PARENTESCO and ids == graph.PARENTESCOS_PERMITIDOS
        return {"escolhaId": escolha, "viaIA": True, "tokensEntrada": 10, "tokensSaida": 2, "tokensTotal": 12}

    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("BEDROCK_MODEL_ID", "us.anthropic.claude-haiku-4-5-20251001-v1:0")
    monkeypatch.setattr(graph, "classificar_entre_opcoes", falsa)


@pytest.mark.parametrize(("escolha", "motivo"), [("Irmã(o)", "fora_da_lista"), ("Tio-avô", "fora_da_lista"), (["Irmã(o)"], "tipo_errado")])
async def test_212_parentesco_fora_da_lista_vira_outro_com_aviso_sem_o_valor(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], escolha: Any, motivo: str
) -> None:
    from maria.fluxos.pessoa_presa.graph import classificar_parentesco

    _ia_de_parentesco(monkeypatch, escolha)
    capsys.readouterr()
    resultado = await classificar_parentesco("resposta da pessoa")
    saida = capsys.readouterr().out
    assert resultado["parentesco"] == "Outro"
    assert resultado["tokensTotal"] == 12, "a chamada aconteceu e custou: os tokens continuam contados"
    [linha] = [x for x in saida.splitlines() if '"parentesco_fora_da_lista"' in x]
    assert f'"motivo":"{motivo}"' in linha.replace(" ", "")
    for trecho in ("Irm", "Tio-av", "resposta da pessoa"):
        assert trecho not in saida, "o log não leva o valor devolvido nem a resposta"


@pytest.mark.parametrize(("escolha", "gravado"), [("Irmã", "Irmã"), ("Neto(a)", "Neto(a)"), ("Outro", "Outro"), (None, "Outro")])
async def test_212_parentesco_da_lista_passa_sem_aviso(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], escolha: Any, gravado: str
) -> None:
    from maria.fluxos.pessoa_presa.graph import classificar_parentesco

    _ia_de_parentesco(monkeypatch, escolha)
    capsys.readouterr()
    assert (await classificar_parentesco("resposta"))["parentesco"] == gravado
    assert "parentesco_fora_da_lista" not in capsys.readouterr().out


async def test_212_so_o_qwen_recebe_as_regras_do_parentesco(monkeypatch: pytest.MonkeyPatch) -> None:
    """Com o Haiku, as regras novas derrubaram o acerto ("mãe" virou "Filho(a)"): o prompt dele fica o de sempre."""
    from maria.fluxos.pessoa_presa import graph
    from maria.ia.ajuste_qwen import SUFIXO_PARENTESCO

    enviados: list[str] = []

    async def falsa(mensagem: str, sistema: str, ids: list[str]) -> dict[str, Any]:
        enviados.append(sistema)
        return {"escolhaId": "Mãe", "viaIA": True}

    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setattr(graph, "classificar_entre_opcoes", falsa)
    for modelo in ("us.anthropic.claude-haiku-4-5-20251001-v1:0", "qwen.qwen3-vl-235b-a22b"):
        monkeypatch.setenv("BEDROCK_MODEL_ID", modelo)
        await graph.classificar_parentesco("mãe")
    assert enviados == [graph.SISTEMA_PARENTESCO, graph.SISTEMA_PARENTESCO + SUFIXO_PARENTESCO]
    assert "Regras: escolha o que melhor descreve a relação" in graph.SISTEMA_PARENTESCO


def test_212_regras_do_qwen_pedem_so_valores_da_lista() -> None:
    from maria.ia.ajuste_qwen import SUFIXO_PARENTESCO

    assert "Nunca invente outro valor" in SUFIXO_PARENTESCO
    # As leituras erradas medidas na #472: grafia trocada, relação invertida e parente fora da lista.
    assert '"Irmã(o)"' in SUFIXO_PARENTESCO
    assert '"minha mãe" → "Filho(a)"' in SUFIXO_PARENTESCO
    assert '"filha" → "Filho(a)"' in SUFIXO_PARENTESCO
    # #212 (2026-11-13): genro e nora têm valor próprio, e o "Sogro(a)" é o contrário.
    assert '→ "Genro/Nora"' in SUFIXO_PARENTESCO
    assert "nora, genro" not in SUFIXO_PARENTESCO, "genro e nora saíram dos parentes fora da lista"


# ---- #236: CPF vindo da Tykhe, pelo orquestrador ---------------------------------
# Fora da tradução de develop: decisão de 03/11, na janela das correções (#208).


async def test_cpf_da_tykhe_via_orquestrador_conclui_sem_confirmacao_issue_236() -> None:
    f = _fluxo()
    await f.iniciar({"cpf": "11111111111", "viaOrquestrador": True})
    r = await f.responder("true", "0000088-95.2026.8.19.0010", "11111111111", "true", "amigo")
    assert pergunta(r) is None, "o CPF veio da Tykhe: sem a pergunta com o nome do titular"
    assert r["statusFinal"] == "concluido"
    assert r.get("motivoHandoff") is None
    assert r["dadosPessoa"]["encontrado"] is True


async def test_cpf_digitado_via_orquestrador_continua_com_confirmacao_issue_236() -> None:
    f = _fluxo()
    await f.iniciar({"viaOrquestrador": True})
    r_confirma = await f.responder("true", "0000088-95.2026.8.19.0010", "11111111111", "true", "amigo", "12345678909")
    assert re.search("Confirma que seus dados são", texto(r_confirma)), "CPF digitado na conversa: confirmação como antes"
    r = await f.responder("sim")
    assert pergunta(r) is None
    assert r["statusFinal"] == "concluido"


# ---- #558: o processo informado tem de ser da pessoa do RG ------------------------
# O Verde de teste (mock) não tem casos; os testes trocam a consulta de casos por uma resposta fixa.


def _casos(
    monkeypatch: pytest.MonkeyPatch, *, consultado: bool = True, numeros: list[str] | None = None, ids: list[int] | None = None
) -> None:
    async def falso(id_pessoa: int) -> dict[str, Any]:
        return {"consultado": consultado, "numeros": numeros or [], "ids": ids or []}

    monkeypatch.setattr("maria.fluxos.pessoa_presa.graph.consultar_casos_pessoa", falso)


async def _ate_o_fim() -> dict[str, Any]:
    f = _fluxo()
    await f.iniciar()
    await f.responder("true", "0000088-95.2026.8.19.0010")
    await f.responder("11111111111")
    await f.responder("true")
    return await f.responder("amigo")


async def test_558_processo_nos_casos_do_rg_conclui(monkeypatch: pytest.MonkeyPatch) -> None:
    _casos(monkeypatch, numeros=["00000889520268190010"])
    r = await _ate_o_fim()
    assert r["statusFinal"] == "concluido"
    assert r.get("motivoHandoff") is None


async def test_558_processo_pelo_id_do_processo_tambem_vale(monkeypatch: pytest.MonkeyPatch) -> None:
    _casos(monkeypatch, numeros=["99999999999999999999"], ids=[999999])  # o `id` do processo no mock do Verde é 999999
    r = await _ate_o_fim()
    assert r["statusFinal"] == "concluido"


async def test_558_processo_fora_dos_casos_vai_ao_humano_sem_avisar(monkeypatch: pytest.MonkeyPatch) -> None:
    _casos(monkeypatch, numeros=["11111111111111111111"], ids=[1])
    r = await _ate_o_fim()
    assert r["statusFinal"] == "handoff_humano"
    assert r["motivoHandoff"] == "processo_nao_vinculado_ao_rg"
    # Sem mensagemFinal própria: vale a mensagem genérica de encaminhamento, que não cita processo, RG nem divergência.
    assert r.get("mensagemFinal") is None
    from maria.fluxos.pessoa_presa.api import MENSAGEM_HANDOFF

    assert not re.search(r"processo|pertence|vincul|diverg", MENSAGEM_HANDOFF, re.IGNORECASE)


async def test_558_lista_de_casos_vazia_tambem_vai_ao_humano(monkeypatch: pytest.MonkeyPatch) -> None:
    _casos(monkeypatch)
    r = await _ate_o_fim()
    assert r["statusFinal"] == "handoff_humano"
    assert r["motivoHandoff"] == "processo_nao_vinculado_ao_rg"


async def test_558_consulta_de_casos_falhou_segue_como_antes(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _casos(monkeypatch, consultado=False)
    r = await _ate_o_fim()
    assert r["statusFinal"] == "concluido"
    assert "processo_rg_nao_conferido" in capsys.readouterr().out


async def test_558_sem_numero_de_processo_nao_consulta_casos(monkeypatch: pytest.MonkeyPatch) -> None:
    chamadas: list[int] = []

    async def falso(id_pessoa: int) -> dict[str, Any]:
        chamadas.append(id_pessoa)
        return {"consultado": True, "numeros": [], "ids": []}

    monkeypatch.setattr("maria.fluxos.pessoa_presa.graph.consultar_casos_pessoa", falso)
    f = _fluxo()
    await f.iniciar()
    await f.responder("false")
    await f.responder("11111111111")
    await f.responder("true")
    r = await f.responder("amigo")
    assert r["motivoHandoff"] == "sem_numero_processo"
    assert chamadas == []


async def test_558_o_log_nao_leva_numero_do_processo_nem_rg(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _casos(monkeypatch, numeros=["11111111111111111111"])
    await _ate_o_fim()
    saida = capsys.readouterr().out
    assert "processo_nao_vinculado_ao_rg" in saida
    assert "0000088-95.2026.8.19.0010" not in saida and "00000889520268190010" not in saida
    assert "11111111111" not in saida.replace("11111111111111111111", "")


# ---- #624: o número do processo vai ao Verde no formato CNJ; se não fechar 20 dígitos, uma nova pergunta ----


@pytest.mark.parametrize(
    ("digitado", "esperado"),
    [
        ("00000889520268190010", "0000088-95.2026.8.19.0010"),
        ("0000088-95.2026.8.19.0010", "0000088-95.2026.8.19.0010"),
        (" 0000088 95 2026 8 19 0010 ", "0000088-95.2026.8.19.0010"),
        ("Processo 0000088-95.2026.8.19.0010.", "0000088-95.2026.8.19.0010"),
        ("123456", None),
        ("0000088-95.2026.8.19.001", None),
        (None, None),
    ],
)
def test_624_formatar_numero_cnj(digitado: str | None, esperado: str | None) -> None:
    assert formatar_numero_cnj(digitado) == esperado


async def test_624_numero_sem_pontuacao_vai_ao_verde_formatado() -> None:
    f = _fluxo()
    await f.iniciar()
    await f.responder("true", "00000889520268190010")
    assert (await f.estado())["numeroProcesso"] == "0000088-95.2026.8.19.0010"


async def test_624_numero_incompleto_pergunta_de_novo_uma_vez() -> None:
    f = _fluxo()
    await f.iniciar()
    r = await f.responder("true", "123456")
    assert "Não consegui ler esse número de processo" in texto(r)
    assert (await f.estado())["numeroProcesso"] is None
    r = await f.responder("00000889520268190010")
    assert re.search("RG da pessoa presa", texto(r))
    assert (await f.estado())["numeroProcesso"] == "0000088-95.2026.8.19.0010"


async def test_624_segundo_numero_incompleto_segue_como_digitado_e_o_verde_decide() -> None:
    f = _fluxo()
    await f.iniciar()
    await f.responder("true", "123456")
    r = await f.responder("654321")
    assert re.search("RG da pessoa presa", texto(r)), "só uma nova pergunta; depois segue (o fallback é o humano)"
    assert (await f.estado())["numeroProcesso"] == "654321"
