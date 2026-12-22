"""Os limites da IA que o código garante, um teste por limite (#750).

A tabela fica em `docs/ia.md`, seção "Limites da IA". Cada linha que dá para conferir por código cita um teste deste
arquivo (ou de outro), e `test_a_tabela_dos_limites_cita_testes_que_existem` confere que os dois andam juntos.

O que só o prompt pede (não inventar dado, reescrever sem mudar o sentido) não tem teste aqui: é medido com frases
inventadas pelo roteiro `scripts/avaliacao/perguntas_com_ia.py`, fora do CI.

Os testes usam o Bedrock falso de `tests/ia/conftest.py`: nada sai da máquina e nada é cobrado.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest

from maria.fluxos.pessoa_presa import graph as pessoa_presa
from maria.ia import (
    _estruturado,
    classificar,
    classificar_fluxos,
    classificar_necessidades,
    desambiguar,
    extrair,
    reescrever,
    sentimento,
    sumarizar,
)
from maria.ia.classificar import classificar_entre_opcoes, classificar_multiplo_entre_opcoes
from maria.ia.classificar_fluxos import classificar_fluxos_plausiveis
from maria.ia.classificar_necessidades import classificar_necessidades as classificar_necessidades_do_relato
from maria.ia.desambiguar import TEXTO_FALLBACK, gerar_pergunta_desambiguacao
from maria.ia.extrair import extrair_campos_livre
from maria.ia.reescrever import reescrever_pergunta
from maria.ia.sentimento import classificar_mensagem, ler_na_hora
from maria.ia.sumarizar import sumarizar_relato
from tests.ia.conftest import ERRO_500, BedrockFalso, Roteiro, ferramenta

RAIZ = Path(__file__).resolve().parents[2]
SIS = "sistema de teste"
OPCOES = [{"id": "a", "nome": "Assunto A", "descricao": "da"}, {"id": "b", "nome": "Assunto B", "descricao": "db"}]
# Frase inventada, com um RG e um CPF fictícios, para procurar no log.
RELATO = "relato-sigiloso-de-teste RG 998877665 CPF 123.456.789-09"


@pytest.fixture
def ia(bedrock: BedrockFalso, monkeypatch: pytest.MonkeyPatch) -> BedrockFalso:
    """O Bedrock falso também para a classificação por necessidades, que o conftest não troca."""
    monkeypatch.setattr(classificar_necessidades, "modelo", classificar.modelo)
    return bedrock


def _sentimento_responde(monkeypatch: pytest.MonkeyPatch, saida: str | Exception, recebidos: list[str] | None = None) -> None:
    """A leitura de emoção usa outro cliente (não o do `_estruturado`): a chamada é trocada aqui."""

    def chamar(texto_enviado: str, modelo: str) -> dict[str, Any]:
        if recebidos is not None:
            recebidos.append(texto_enviado)
        if isinstance(saida, Exception):
            raise saida
        return {"output": {"message": {"content": [{"text": saida}]}}, "usage": {"inputTokens": 5, "outputTokens": 3}}

    monkeypatch.setattr(sentimento, "_chamar", chamar)


async def _parentesco(texto_da_pessoa: str) -> str:
    return str((await pessoa_presa.classificar_parentesco(texto_da_pessoa))["parentesco"])


# ---- 1. Só escolhe numa lista fechada: o que vem de fora vira o valor seguro --------------------------------------------


Caso = tuple[Roteiro, Callable[[], Awaitable[Any]], Callable[[Any], Any], Any]

FORA_DA_LISTA: dict[str, Caso] = {
    "escolha_unica": (
        ferramenta({"escolhaId": "inventado"}),
        lambda: classificar_entre_opcoes(RELATO, SIS, ["a", "b"]),
        lambda r: r["escolhaId"],
        None,
    ),
    "escolha_multipla": (
        ferramenta({"idsPlausiveis": ["a", "inventado"]}),
        lambda: classificar_multiplo_entre_opcoes(RELATO, SIS, ["a", "b"]),
        lambda r: r["ids"],
        ["a"],
    ),
    "fluxos_do_orquestrador": (
        ferramenta({"idsPlausiveis": ["inventado"]}),
        lambda: classificar_fluxos_plausiveis(RELATO, OPCOES),  # type: ignore[arg-type]
        lambda r: r["ids"],
        [],
    ),
    "necessidades": (
        ferramenta({"quantidade": "sem_id_compativel", "necessidades": [{"id": "inventado", "evidencia": "x"}]}),
        lambda: classificar_necessidades_do_relato(RELATO, OPCOES),  # type: ignore[arg-type]
        lambda r: r["necessidades"],
        [],
    ),
    "parentesco": (ferramenta({"escolhaId": "Primo de segundo grau"}), lambda: _parentesco(RELATO), lambda r: r, "Outro"),
    "pergunta_da_desambiguacao": (
        ferramenta({"pergunta": ["a", "b"]}),
        lambda: gerar_pergunta_desambiguacao(RELATO, OPCOES),  # type: ignore[arg-type]
        lambda r: r["pergunta"],
        TEXTO_FALLBACK,
    ),
}


@pytest.mark.parametrize("caso", list(FORA_DA_LISTA))
async def test_limite_valor_fora_da_lista_vira_o_valor_seguro(ia: BedrockFalso, caso: str) -> None:
    roteiro, chamar, ler, seguro = FORA_DA_LISTA[caso]
    ia.roteirizar(roteiro)
    assert ler(await chamar()) == seguro


async def test_limite_emocao_fora_das_nove_e_descartada(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "development")
    _sentimento_responde(monkeypatch, "euforia 9 7")
    assert await classificar_mensagem(RELATO) is None
    assert await ler_na_hora(RELATO) is None


# ---- Cada função de IA, com o valor seguro dela (usadas nos limites 2, 3 e 5) ----------------------------------------


FALHA: dict[str, tuple[Callable[[], Awaitable[Any]], Any]] = {
    "escolha_unica": (lambda: classificar_entre_opcoes(RELATO, SIS, ["a"]), {"escolhaId": None, "viaIA": False}),
    "escolha_multipla": (lambda: classificar_multiplo_entre_opcoes(RELATO, SIS, ["a"]), {"ids": [], "viaIA": False}),
    "fluxos_do_orquestrador": (
        lambda: classificar_fluxos_plausiveis(RELATO, OPCOES),  # type: ignore[arg-type]
        {"ids": [], "viaIA": False},
    ),
    "necessidades": (
        lambda: classificar_necessidades_do_relato(RELATO, OPCOES),  # type: ignore[arg-type]
        {"necessidades": [], "idsEmAmbiguidade": [], "viaIA": False},
    ),
    "parentesco": (lambda: _parentesco(RELATO), "Outro"),
    "pergunta_da_desambiguacao": (
        lambda: gerar_pergunta_desambiguacao(RELATO, OPCOES),  # type: ignore[arg-type]
        {"pergunta": TEXTO_FALLBACK, "viaIA": False},
    ),
    "resumo": (lambda: sumarizar_relato(RELATO), {"resumo": RELATO, "viaIA": False}),
    "reescrita": (lambda: reescrever_pergunta("rg", "Qual o RG?"), {"texto": "Qual o RG?", "viaIA": False}),
    "extracao": (lambda: extrair_campos_livre(RELATO), {"viaIA": False}),
}


# ---- 2. Não decide desfecho: o que a IA devolve não carrega o fim da conversa ----------------------------------------


# Os campos do estado que decidem o fim da conversa (só o grafo grava), e outros que um modelo poderia inventar.
CAMPOS_DE_DESFECHO = {"statusFinal": "concluido", "motivoHandoff": "x", "handoff": True, "regime": "aberto", "prazo": "amanhã"}

# Uma resposta do modelo com o que cada função espera e, junto, os campos de desfecho.
COM_DESFECHO = ferramenta(
    {
        "escolhaId": "a",
        "idsPlausiveis": ["a"],
        "quantidade": "uma",
        "necessidades": [{"id": "a", "evidencia": "e", "evidenciaClara": True, "urgente": False, **CAMPOS_DE_DESFECHO}],
        "pergunta": "Qual?",
        "resumo": "r",
        **CAMPOS_DE_DESFECHO,
    }
)

# A extração livre espalha o que o modelo devolve; o fluxo só copia os quatro campos dela. Isso é conferido no fluxo:
# tests/fluxos/test_pessoa_presa.py::test_750_cpf_extraido_pela_ia_nao_vai_ao_verde.
SEM_EXTRACAO = [caso for caso in FALHA if caso != "extracao"]


def _chaves(valor: Any) -> set[str]:
    if isinstance(valor, dict):
        return set(valor) | {c for v in valor.values() for c in _chaves(v)}
    if isinstance(valor, list):
        return {c for v in valor for c in _chaves(v)}
    return set()


@pytest.mark.parametrize("caso", SEM_EXTRACAO)
async def test_limite_ia_nao_devolve_desfecho(ia: BedrockFalso, caso: str) -> None:
    chamar, _ = FALHA[caso]
    ia.roteirizar(COM_DESFECHO)
    resultado = await (pessoa_presa.classificar_parentesco(RELATO) if caso == "parentesco" else chamar())
    assert _chaves(resultado) & set(CAMPOS_DE_DESFECHO) == set()


def test_limite_modulos_de_ia_nao_gravam_desfecho() -> None:
    # A leitura de emoção devolve um rótulo (emoção, humor, risco) que só escolhe entre frases aprovadas pela equipe.
    for modulo in (
        _estruturado,
        classificar,
        classificar_fluxos,
        classificar_necessidades,
        desambiguar,
        extrair,
        reescrever,
        sentimento,
        sumarizar,
    ):
        codigo = Path(modulo.__file__ or "").read_text(encoding="utf-8")
        assert not re.search(r"\b(statusFinal|motivoHandoff)\b", codigo), modulo.__name__


# ---- 3. A falha da IA nunca quebra o fluxo: cada função devolve o valor seguro ----------------------------------------


@pytest.mark.parametrize("caso", list(FALHA))
async def test_limite_falha_da_ia_devolve_o_valor_seguro(ia: BedrockFalso, caso: str) -> None:
    chamar, seguro = FALHA[caso]
    ia.roteirizar(ERRO_500)
    assert await chamar() == seguro


async def test_limite_falha_da_leitura_de_emocao_devolve_nada(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "development")
    _sentimento_responde(monkeypatch, TimeoutError())
    assert await classificar_mensagem(RELATO) is None
    assert await ler_na_hora(RELATO) is None


# ---- 4. A IA não é a única barreira do dado sensível ------------------------------------------------------------------
# O RG que a IA tirasse do relato passa pela regra do RG digitado: o teste fica em
# tests/fluxos/test_pessoa_presa.py, que sobe o fluxo inteiro.


async def test_limite_numero_sai_do_texto_antes_da_leitura_de_emocao(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "development")
    recebidos: list[str] = []
    _sentimento_responde(monkeypatch, "medo 2 0", recebidos)
    await classificar_mensagem(RELATO)
    (enviado,) = recebidos
    assert "998877665" not in enviado
    assert "123.456.789-09" not in enviado


async def test_limite_numero_e_email_saem_do_relato_antes_do_modelo(ia: BedrockFalso) -> None:
    """#765: classificação, desambiguação, parentesco e resumo mandam ao Bedrock o relato sem CPF, RG, telefone nem e-mail."""
    relato = f"{RELATO} telefone 21 99999-8888 e-mail ana@exemplo.com.br"
    chamadas: list[Callable[[], Awaitable[Any]]] = [
        lambda: classificar_entre_opcoes(relato, SIS, ["a"]),
        lambda: classificar_multiplo_entre_opcoes(relato, SIS, ["a"]),
        lambda: classificar_fluxos_plausiveis(relato, OPCOES),  # type: ignore[arg-type]
        lambda: classificar_necessidades_do_relato(relato, OPCOES),  # type: ignore[arg-type]
        lambda: gerar_pergunta_desambiguacao(relato, OPCOES),  # type: ignore[arg-type]
        lambda: sumarizar_relato(relato),
        lambda: _parentesco(relato),
    ]
    ia.roteirizar(ERRO_500)
    for chamar in chamadas:
        ia.requisicoes.clear()
        await chamar()
        assert ia.requisicoes, "a chamada não chegou ao Bedrock falso"
        enviado = "".join(r.corpo_bruto.decode() for r in ia.requisicoes)
        for sensivel in ("998877665", "123.456.789-09", "99999-8888", "ana@exemplo"):
            assert sensivel not in enviado
        assert "relato-sigiloso-de-teste" in enviado


async def test_extracao_livre_segue_lendo_rg_e_numero_do_processo(ia: BedrockFalso, monkeypatch: pytest.MonkeyPatch) -> None:
    """A extração livre (desligada em todo ambiente) precisa dos números: é a única que não anonimiza o texto."""
    monkeypatch.setenv("EXTRACAO_LIVRE_IA", "true")
    ia.roteirizar(ferramenta({"rg": "998877665"}))
    await extrair_campos_livre(RELATO)
    assert "998877665" in ia.requisicoes[0].corpo_bruto.decode()


# As duas funções que não conferem a saída da IA ficam desligadas em todos os ambientes. Ligar uma delas pede, antes,
# conferir a saída: o parentesco extraído do relato iria para a Tykhe sem passar pela lista (#212), e a reescrita mudou o
# sentido de perguntas na produção (2026-08-31).
FLAGS_SEM_CONFERENCIA = ("EXTRACAO_LIVRE_IA", "REESCREVER_IA")


def _arquivos_de_ambiente() -> list[Path]:
    return [
        *RAIZ.glob("infra/**/*.tf"),
        *RAIZ.glob("infra/**/*.tfvars"),
        *RAIZ.glob("infra/**/*.y*ml"),
        *RAIZ.glob(".github/workflows/*.y*ml"),
        *RAIZ.glob("docker-compose*.y*ml"),
        RAIZ / "Dockerfile",
        # Só o exemplo versionado: o `.env` de cada pessoa é local e pode ligar as flags para testar.
        RAIZ / ".env.example",
    ]


def test_limite_ia_sem_conferencia_fica_desligada_em_todo_ambiente() -> None:
    arquivos = [a for a in _arquivos_de_ambiente() if a.is_file()]
    assert any(a.suffix == ".tf" for a in arquivos), "não achei o Terraform: o teste estaria olhando o lugar errado"
    for arquivo in arquivos:
        conteudo = arquivo.read_text(encoding="utf-8")
        for flag in FLAGS_SEM_CONFERENCIA:
            assert flag not in conteudo, f"{flag} em {arquivo.relative_to(RAIZ)}: ver a seção Limites da IA em docs/ia.md"


# ---- 5. O que a pessoa escreveu não vai para o log --------------------------------------------------------------------


async def test_limite_texto_da_pessoa_nunca_vai_para_o_log(
    ia: BedrockFalso, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    resposta_do_modelo = "resposta-sigilosa-do-modelo"
    capsys.readouterr()
    roteiros = (
        ferramenta(
            {
                "escolhaId": resposta_do_modelo,
                "idsPlausiveis": [resposta_do_modelo],
                "quantidade": "uma",
                "necessidades": [{"id": resposta_do_modelo, "evidencia": resposta_do_modelo}],
                "pergunta": resposta_do_modelo,
                "resumo": resposta_do_modelo,
                "rg": resposta_do_modelo,
            }
        ),
        ferramenta({"pergunta": [resposta_do_modelo]}),
        ERRO_500,
    )
    for roteiro in roteiros:
        ia.roteirizar(roteiro)
        for chamar, _ in FALHA.values():
            await chamar()
    for saida in (f"{resposta_do_modelo} 9 9", RuntimeError(RELATO)):
        _sentimento_responde(monkeypatch, saida)
        await classificar_mensagem(RELATO)
        await ler_na_hora(RELATO)
    capturado = capsys.readouterr()
    for trecho in ("relato-sigiloso-de-teste", "998877665", "123.456.789-09", resposta_do_modelo):
        assert trecho not in capturado.out
        assert trecho not in capturado.err
    assert capturado.out.strip(), "o teste precisa ver algum log, senão não prova nada"


# ---- A tabela de docs/ia.md e estes testes andam juntos ---------------------------------------------------------------


def _secao_limites() -> str:
    doc = (RAIZ / "docs" / "ia.md").read_text(encoding="utf-8")
    inicio = doc.index("## Limites da IA")
    fim = doc.find("\n## ", inicio + 1)
    return doc[inicio : fim if fim != -1 else len(doc)]


def test_a_tabela_dos_limites_cita_testes_que_existem() -> None:
    citados = re.findall(r"`(tests/[\w/]+\.py)::(test_\w+)`", _secao_limites())
    assert citados, "a seção Limites da IA não cita nenhum teste"
    for caminho, nome in citados:
        codigo = (RAIZ / caminho).read_text(encoding="utf-8")
        assert re.search(rf"^(async )?def {nome}\(", codigo, re.MULTILINE), f"{caminho}::{nome} não existe"
    deste = {nome for caminho, nome in citados if caminho == "tests/ia/test_limites_da_ia.py"}
    daqui = set(re.findall(r"^(?:async )?def (test_limite_\w+)\(", Path(__file__).read_text(encoding="utf-8"), re.MULTILINE))
    assert daqui - deste == set(), "teste de limite que a tabela de docs/ia.md não cita"
