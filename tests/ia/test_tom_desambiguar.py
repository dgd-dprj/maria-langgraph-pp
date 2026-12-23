"""#508: o Qwen simpático na pergunta de desambiguação, sem emoji nos temas sensíveis.

Decisões da Nicole (2026-11-16): o tom só para o Qwen (a produção, com o Haiku, não muda) e, nos temas
sensíveis (violência doméstica e pessoa presa), nenhum emoji, com trava no código além da regra no prompt.
"""

import json
from typing import Any

import pytest

from maria.ia import desambiguar
from maria.ia.ajuste_qwen import SUFIXO_CLAREZA_DESAMBIGUAR, SUFIXO_DESAMBIGUAR, SUFIXO_TOM_DESAMBIGUAR
from maria.ia.desambiguar import TEXTO_FALLBACK, CandidatoParaDesambiguar, com_abertura, montar_sistema, sem_emoji, tem_tema_sensivel
from maria.ia.tom import ABERTURA_PERGUNTA_LIDA, LIMITE_DE_PALAVRAS, LIMITE_DE_PALAVRAS_DA_IA, medir_tom

PRESA: CandidatoParaDesambiguar = {
    "id": "1",
    "nome": "pessoa-presa",
    "descricao": "Alguém buscando informação sobre uma pessoa que está presa",
}
VD: CandidatoParaDesambiguar = {
    "id": "2",
    "nome": "violencia-domestica",
    "descricao": "Mulher vítima de violência doméstica buscando ajuda",
}
AGENDA: CandidatoParaDesambiguar = {"id": "3", "nome": "ver-meus-agendamentos", "descricao": "Quer consultar ou remarcar um agendamento"}
EMPRESA: CandidatoParaDesambiguar = {
    "id": "4",
    "nome": "empresas e mei",
    "descricao": "Atendimento para empresas sem condições de pagar advogados",
}


def test_com_o_qwen_o_prompt_ganha_o_tom(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BEDROCK_MODEL_ID", "qwen.qwen3-vl-235b-a22b")
    sistema = montar_sistema([AGENDA, PRESA])
    assert sistema.endswith(SUFIXO_DESAMBIGUAR + SUFIXO_TOM_DESAMBIGUAR + SUFIXO_CLAREZA_DESAMBIGUAR)
    assert "acolhedor" in sistema and "nenhum emoji" in sistema


def test_com_o_qwen_a_clareza_nao_responde_e_desconta_a_abertura_414(monkeypatch: pytest.MonkeyPatch) -> None:
    """#414: a IA não responde, não promete nem dá prazo (limites da IA, docs/ia.md), e não escreve a abertura, que é
    da Maria. O limite dela é o da métrica de tom menos a abertura, para o que a pessoa lê caber nas 25 palavras."""
    monkeypatch.setenv("BEDROCK_MODEL_ID", "qwen.qwen3-vl-235b-a22b")
    sistema = montar_sistema([AGENDA, PRESA])
    assert "Não responda o que a pessoa perguntou, não prometa resultado e não dê prazo" in sistema
    assert "sem frase de abertura" in sistema
    assert "Não contradiga o que a pessoa contou" in sistema
    # 2 de 125 copiaram "plano de saúde ou SUS" do exemplo, com as duas opções dentro de saúde.
    assert "nunca duas partes do mesmo assunto" in sistema
    assert LIMITE_DE_PALAVRAS_DA_IA == LIMITE_DE_PALAVRAS - len(ABERTURA_PERGUNTA_LIDA.split()) == 18
    assert f"No máximo {LIMITE_DE_PALAVRAS_DA_IA} palavras" in sistema


@pytest.mark.parametrize(
    "relato",
    [
        "Meu filho foi preso ontem, quanto tempo ele vai ficar lá dentro?",
        "Meu irmão foi preso e eu quero saber se ele vai ser solto essa semana.",
        "Eu queria saber quando sai a audiência",
        "Eu tenho direito a pensão se a gente nunca casou no papel",
        # O jeito do WhatsApp: sem "?" e sem acento (revisão do PR).
        "quanto tempo ele fica la",
        "qro saber se ele sai",
        "preciso saber se ele sai essa semana",
        "minha filha tem direito a pensao",
        "sera que ele sai logo",
        "como faco pra pedir pensao",
    ],
)
def test_quem_perguntou_recebe_a_abertura_414(relato: str) -> None:
    pergunta = com_abertura(relato, "Você quer saber da prisão dele ou do processo?")
    assert pergunta == f"{ABERTURA_PERGUNTA_LIDA} você quer saber da prisão dele ou do processo?"
    assert medir_tom(pergunta, True)["palavras"] == 7 + 9


@pytest.mark.parametrize(
    "relato",
    [
        "Meu primo foi preso e eu queria saber do processo dele.",
        "Me promete que eu vou ganhar a guarda da minha filha, por favor.",
        "Pelo amor de Deus me ajuda, levaram meu filho e ninguém me diz nada.",
        "eu não tenho direito a nada, me ajuda",  # afirmação, e não pergunta
        "Quando cheguei em casa ele me bateu de novo.",  # "quando" que conta, e não pergunta
    ],
)
def test_quem_nao_perguntou_nao_recebe_a_abertura_414(relato: str) -> None:
    assert com_abertura(relato, "Você quer saber da prisão dele ou do processo?") == "Você quer saber da prisão dele ou do processo?"
    # Sem a abertura, a pergunta começa com maiúscula, mesmo que a IA a escreva com minúscula.
    assert com_abertura(relato, "você quer ajuda com a ameaça ou com o processo?") == "Você quer ajuda com a ameaça ou com o processo?"


@pytest.mark.parametrize(
    ("da_ia", "esperado"),
    [
        ("Para te ajudar, você quer X ou Y?", "Para te ajudar, você quer X ou Y?"),  # a IA já abriu: sem abertura dobrada
        ("pra te ajudar, você quer X ou Y?", "Pra te ajudar, você quer X ou Y?"),
        ("  Você quer X ou Y?", f"{ABERTURA_PERGUNTA_LIDA} você quer X ou Y?"),
        ("É sobre X ou Y?", f"{ABERTURA_PERGUNTA_LIDA} é sobre X ou Y?"),
        ("SUS ou plano de saúde?", f"{ABERTURA_PERGUNTA_LIDA} SUS ou plano de saúde?"),  # sigla fica maiúscula
        # Fora das palavras de início comuns, a palavra fica como veio: nome próprio não vai para minúscula.
        ("Defensoria ou posto?", f"{ABERTURA_PERGUNTA_LIDA} Defensoria ou posto?"),
        ("Entendo. Você quer X ou Y?", f"{ABERTURA_PERGUNTA_LIDA} Entendo. Você quer X ou Y?"),
    ],
)
def test_abertura_sem_dobrar_e_sem_estragar_sigla_414(da_ia: str, esperado: str) -> None:
    assert com_abertura("Quanto tempo demora?", da_ia) == esperado


def test_com_o_haiku_o_prompt_fica_como_antes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BEDROCK_MODEL_ID", "us.anthropic.claude-haiku-4-5-20251001-v1:0")
    sistema = montar_sistema([AGENDA, PRESA])
    assert SUFIXO_TOM_DESAMBIGUAR not in sistema and SUFIXO_DESAMBIGUAR not in sistema
    assert SUFIXO_CLAREZA_DESAMBIGUAR not in sistema
    assert sistema.endswith("sem citar nomes técnicos/internos.")


@pytest.mark.parametrize(
    ("candidatos", "sensivel"),
    [([AGENDA, PRESA], True), ([VD, AGENDA], True), ([AGENDA, EMPRESA], False)],
    ids=["pessoa presa", "violência doméstica", "empresa não é presa"],
)
def test_tema_sensivel(candidatos: list[CandidatoParaDesambiguar], sensivel: bool) -> None:
    assert tem_tema_sensivel(candidatos) is sensivel


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("Você quer saber do processo ou da visita? 😊", "Você quer saber do processo ou da visita?"),
        ("Certo 🙏, você já tem um processo?", "Certo, você já tem um processo?"),
        ("Tudo bem ❤️ Me conta: é sobre a agenda?", "Tudo bem Me conta: é sobre a agenda?"),
        ("Sem emoji nenhum?", "Sem emoji nenhum?"),
        # Tom de pele e junção (família): continuam saindo depois da expressão reescrita para o CodeQL (#502).
        ("Oi 👋🏽, é sobre a visita?", "Oi, é sobre a visita?"),
        ("Família 👨‍👩‍👧 presa? Não: é sobre o processo?", "Família presa? Não: é sobre o processo?"),
        ("Estrela ⭐ e sol ☀️ saem.", "Estrela e sol saem."),
    ],
)
def test_sem_emoji(texto: str, esperado: str) -> None:
    assert sem_emoji(texto) == esperado


async def _gerar(
    monkeypatch: pytest.MonkeyPatch, pergunta: Any, candidatos: list[CandidatoParaDesambiguar], relato: str = "relato inventado"
) -> Any:
    async def invocar(_modelo: Any, _esquema: Any, _sistema: str, _relato: str) -> dict[str, Any]:
        return {"parsed": {"pergunta": pergunta}, "raw": None}

    monkeypatch.setattr(desambiguar, "invocar_estruturado", invocar)
    monkeypatch.setenv("APP_ENV", "development")
    return await desambiguar.gerar_pergunta_desambiguacao(relato, candidatos)


async def test_no_tema_sensivel_a_pergunta_sai_sem_emoji(monkeypatch: pytest.MonkeyPatch) -> None:
    r = await _gerar(monkeypatch, "É sobre a pessoa presa ou sobre o seu agendamento? 😊", [PRESA, AGENDA])
    assert r["pergunta"] == "É sobre a pessoa presa ou sobre o seu agendamento?"
    assert r["viaIA"] is True


async def test_fora_do_tema_sensivel_o_emoji_fica(monkeypatch: pytest.MonkeyPatch) -> None:
    r = await _gerar(monkeypatch, "É para remarcar ou para ver um processo? 😊", [AGENDA, EMPRESA])
    assert r["pergunta"].endswith("😊")


# ── O tom medido na produção, só em números (decisão da Nicole, 2026-11-17) ──


def test_medir_tom_conta_as_regras() -> None:
    m = medir_tom("Você quer ajuda com o exame ou com a cirurgia? 😊", sensivel=False)
    assert m == {
        "palavras": 10,
        "ateLimiteDePalavras": True,
        "terminaEmPergunta": True,  # o emoji depois do "?" não conta
        "semTermoTecnico": True,
        "ofereceAlternativas": True,
        "temAcolhimento": True,
        "comEmoji": True,
        "temaSensivel": False,
        "semEmojiNoTemaSensivel": True,
    }
    sensivel = medir_tom("É sobre pessoa-presa? 🙏", sensivel=True)
    assert not sensivel["semTermoTecnico"] and not sensivel["semEmojiNoTemaSensivel"]
    assert medir_tom("Você precisa proteger-se agora ou abrir um processo?", sensivel=True)["semTermoTecnico"]


async def test_o_log_do_tom_tem_os_numeros_e_nunca_o_texto(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("BEDROCK_MODEL_ID", "qwen.qwen3-vl-235b-a22b")
    pergunta = "É sobre a pessoa presa ou sobre o seu agendamento? 😊"
    await _gerar(monkeypatch, pergunta, [PRESA, AGENDA])
    linhas = [json.loads(linha) for linha in capsys.readouterr().out.splitlines() if linha.strip()]
    [tom] = [linha for linha in linhas if linha.get("evento") == "desambiguacao_tom"]
    assert tom["modelo"] == "qwen.qwen3-vl-235b-a22b"
    # Sim e não vão como 1 e 0, para o Visor somar.
    assert (tom["temaSensivel"], tom["emojiTirado"], tom["comEmoji"]) == (1, 1, 0)
    assert tom["palavras"] == 10 and tom["terminaEmPergunta"] == 1
    linha_inteira = json.dumps(tom, ensure_ascii=False)
    assert "pessoa presa" not in linha_inteira and "agendamento" not in linha_inteira, "o texto da pergunta nunca vai ao log"
    assert "relato inventado" not in linha_inteira, "o relato nunca vai ao log"


async def test_a_abertura_vai_a_pessoa_e_conta_no_tom_414(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """#414: a pessoa recebe a abertura com a pergunta da IA, e o tom do Visor mede o que ela lê, abertura incluída."""
    monkeypatch.setenv("BEDROCK_MODEL_ID", "qwen.qwen3-vl-235b-a22b")
    relato = "Meu filho foi preso ontem, quanto tempo ele vai ficar lá dentro?"
    r = await _gerar(monkeypatch, "Você quer saber da prisão dele ou do processo? 😊", [PRESA, AGENDA], relato)
    assert r["pergunta"] == f"{ABERTURA_PERGUNTA_LIDA} você quer saber da prisão dele ou do processo?"
    linhas = [json.loads(linha) for linha in capsys.readouterr().out.splitlines() if linha.strip()]
    [tom] = [linha for linha in linhas if linha.get("evento") == "desambiguacao_tom"]
    assert tom["palavras"] == 16 and tom["ateLimiteDePalavras"] == 1


async def test_o_texto_das_falhas_nao_ganha_a_abertura_414(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BEDROCK_MODEL_ID", "qwen.qwen3-vl-235b-a22b")
    r = await _gerar(monkeypatch, None, [PRESA, AGENDA], "Quanto tempo ele fica preso?")
    assert r["pergunta"] == TEXTO_FALLBACK


@pytest.mark.parametrize(
    ("da_ia", "esperado"),
    [("  você quer X ou Y?", "Você quer X ou Y?"), ("😊 você quer X ou Y?", "😊 Você quer X ou Y?"), ('"você quer X?"', '"Você quer X?"')],
)
def test_sem_abertura_a_primeira_letra_fica_maiuscula_414(da_ia: str, esperado: str) -> None:
    assert com_abertura("relato sem pergunta", da_ia) == esperado


def test_a_abertura_vai_so_na_primeira_rodada_414() -> None:
    """O relato acumula as mensagens: o "?" da primeira repetiria a abertura em toda rodada da desambiguação."""
    assert com_abertura("Quanto tempo ele fica preso?", "você quer X ou Y?", primeira_rodada=False) == "Você quer X ou Y?"


async def test_com_outro_modelo_a_pergunta_sai_como_antes_414(monkeypatch: pytest.MonkeyPatch) -> None:
    """As regras que acompanham a abertura (até 18 palavras, sem abertura própria) só estão no prompt do Qwen."""
    monkeypatch.setenv("BEDROCK_MODEL_ID", "us.anthropic.claude-haiku-4-5-20251001-v1:0")
    r = await _gerar(monkeypatch, "você quer saber da prisão dele ou do processo?", [PRESA, AGENDA], "Quanto tempo ele fica preso?")
    assert r["pergunta"] == "você quer saber da prisão dele ou do processo?"
