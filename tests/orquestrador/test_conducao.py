"""Catálogo e montador da condução do relato vago (#299): as regras da revisão de acessibilidade em toda frase e a escolha."""

from __future__ import annotations

import re
import unicodedata
from typing import get_args

import pytest

from maria.orquestrador import conducao
from maria.orquestrador.conducao import Emocao, Mensagem, abertura, depois_do_medo, menu, pessoa_citada, proxima, segunda_pergunta

_EMOJI = re.compile("[\U0001f300-\U0001faff☀-➿]")
_SENTE = re.compile(r"\b(fico|estou|fiquei)\s+(muito\s+)?(feliz|triste|contente)", re.IGNORECASE)


def _todas_as_mensagens() -> list[Mensagem]:
    mensagens = [abertura(e, h, r) for e in get_args(Emocao) for h in range(1, 6) for r in (False, True)]
    mensagens += [depois_do_medo(True), depois_do_medo(False), menu()]
    mensagens += [pessoa_citada("seu filho", v) for v in (0, 1)] + [pessoa_citada("sua mãe", v) for v in (0, 1)]
    mensagens += [
        segunda_pergunta(["pessoa_presa", "violencia_domestica"]),
        segunda_pergunta(["pessoa_presa", "violencia_domestica", "plano_de_saude"]),
    ]
    mensagens += [conducao.confirmacao_pessoa_presa()]
    mensagens += [Mensagem(f.texto, (f.id,)) for f in conducao.todas_as_frases()]
    return mensagens


@pytest.mark.parametrize("mensagem", _todas_as_mensagens(), ids=lambda m: "+".join(m.ids))
def test_regras_da_revisao_de_acessibilidade(mensagem: Mensagem) -> None:
    texto = mensagem.texto
    assert not _EMOJI.search(texto), "sem emoji: o leitor de tela lê o nome"
    assert "(" not in texto and ")" not in texto and "/" not in texto, "sem parênteses nem barra"
    assert texto.count("?") <= 1, "uma pergunta só"
    assert not _SENTE.search(texto), "a Maria não diz sentir nada"
    assert texto == texto.strip() and "  " not in texto


def test_ids_unicos() -> None:
    ids = [f.id for f in conducao.todas_as_frases()]
    assert len(ids) == len(set(ids))


def test_risco_vem_antes_de_tudo() -> None:
    for emocao in get_args(Emocao):
        assert abertura(emocao, 3, True).ids == ("risco-1",)
    texto = abertura("neutra", 3, True).texto
    assert "190" in texto and "180" in texto


def test_medo_pergunta_pela_seguranca_com_sim_e_nao() -> None:
    mensagem = abertura("medo", 2, False)
    assert mensagem.ids == ("med-seg-1",)
    assert mensagem.opcoes == ("Sim", "Não")
    assert mensagem.texto.endswith("Podemos conversar agora?")
    assert "180" in depois_do_medo(False).texto
    assert depois_do_medo(True).texto.endswith("Quer me contar o que aconteceu?")


def test_sigilo_fica_fora_ate_a_confirmacao() -> None:
    """D3: a frase do sigilo não entra em nenhuma mensagem enquanto a Defensoria não confirmar."""
    ids = {f.id for f in conducao.todas_as_frases()}
    assert conducao.SIGILO_A_CONFIRMAR.id not in ids
    for humor in range(1, 6):
        assert "sigilo" not in abertura("medo", humor, False).texto


@pytest.mark.parametrize(
    ("emocao", "humor", "esperado"),
    [
        ("neutra", 3, "Como posso ajudar você?"),
        ("tristeza", 2, "Lamento que esteja passando por isso. Quer me contar o que aconteceu?"),
        ("raiva", 2, "Vamos encontrar uma solução juntos! Me conte o que aconteceu para que eu possa ajudar."),
        (
            "culpa",
            2,
            "Você não precisa se culpar pelo que aconteceu. Estou aqui para ouvir você. Pode me contar, com calma, o que aconteceu?",
        ),
        ("alegria", 5, "Que bom saber disso! O que você gostaria de resolver agora?"),
        # humor 1 com emoção leve: o acolhimento da angústia
        ("neutra", 1, "Lamento que você esteja passando por essa situação. Estou aqui para ajudar. Pode me contar o que aconteceu?"),
    ],
)
def test_abertura_por_emocao_e_humor(emocao: Emocao, humor: int, esperado: str) -> None:
    assert abertura(emocao, humor, False).texto == esperado


def test_rodizio_nao_repete_em_seguida() -> None:
    primeira = abertura("raiva", 2, False)
    segunda = abertura("raiva", 2, False, {"acolhimento:raiva": primeira.ids[0]})
    assert segunda.ids[0] != primeira.ids[0]
    assert proxima(conducao.ACOLHIMENTO["raiva"], "ac-rai-3") == conducao.ACOLHIMENTO["raiva"][0]
    assert proxima(conducao.ACOLHIMENTO["raiva"], "id-de-outro-grupo") == conducao.ACOLHIMENTO["raiva"][0]
    assert proxima((), None) is None


def test_pessoa_citada_sem_nome_e_com_concordancia() -> None:
    assert "com o seu filho" in pessoa_citada("seu filho").texto
    assert "com a sua mãe" in pessoa_citada("sua mãe").texto
    assert pessoa_citada("sua mãe", 1).texto == "Você está falando da sua mãe, certo?"


def test_segunda_pergunta_e_menu() -> None:
    dois = segunda_pergunta(["pessoa_presa", "violencia_domestica"]).texto
    assert dois.startswith("Para eu te ajudar, me conta: alguém próximo a você foi preso ou ")
    assert segunda_pergunta(["pessoa_presa"]) == menu()
    assert menu().texto.endswith("Digite o número da opção.")
    assert len(conducao.OPCOES_DO_MENU) == 4


def test_palavras_do_texto_sem_acento_quebrado() -> None:
    for frase in conducao.todas_as_frases():
        assert unicodedata.is_normalized("NFC", frase.texto)
