"""A conversa inteira (#649): tabelas, turno atômico, texto cifrado e separado, rótulo, retenção e relatórios de contagem."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from cryptography.fernet import Fernet

from maria.shared import conversa_db
from maria.shared.conversa_db import Rotulo, decifrar


@pytest.fixture
def chave(monkeypatch: pytest.MonkeyPatch) -> str:
    valor = Fernet.generate_key().decode()
    monkeypatch.setenv("MENSAGENS_CHAVE_CIFRA", valor)
    monkeypatch.delenv("MENSAGENS_RETENCAO_DIAS", raising=False)
    return valor


@pytest.fixture
async def memoria(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    await conversa_db.fechar_conversa_store()
    yield
    await conversa_db.fechar_conversa_store()


ROTULO = Rotulo("triste", "nenhuma", "modelo-de-teste", "v1", 100, 3, 800)


def test_so_liga_com_true(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GRAVAR_CONVERSA", raising=False)
    assert conversa_db.gravacao_ligada() is False
    monkeypatch.setenv("GRAVAR_CONVERSA", "1")
    assert conversa_db.gravacao_ligada() is False
    monkeypatch.setenv("GRAVAR_CONVERSA", "True")
    assert conversa_db.gravacao_ligada() is True


def test_texto_cifrado_nao_e_o_texto_e_volta_com_a_chave(chave: str) -> None:
    cifrado = conversa_db.cifrar("Ele me ameaçou")
    assert cifrado is not None and "ameaçou" not in cifrado
    assert decifrar(cifrado) == "Ele me ameaçou"


def test_sem_chave_ou_com_chave_invalida_nao_cifra(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MENSAGENS_CHAVE_CIFRA", raising=False)
    assert conversa_db.cifrar("texto") is None
    monkeypatch.setenv("MENSAGENS_CHAVE_CIFRA", "isto-nao-e-uma-chave")
    assert conversa_db.cifrar("texto") is None


def test_troca_de_chave_decifra_o_antigo(monkeypatch: pytest.MonkeyPatch) -> None:
    antiga, nova = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    monkeypatch.setenv("MENSAGENS_CHAVE_CIFRA", antiga)
    cifrado = conversa_db.cifrar("texto")
    assert cifrado is not None
    monkeypatch.setenv("MENSAGENS_CHAVE_CIFRA", f"{nova},{antiga}")
    assert decifrar(cifrado) == "texto"
    monkeypatch.setenv("MENSAGENS_CHAVE_CIFRA", nova)
    assert decifrar(cifrado) is None


@pytest.mark.parametrize(("valor", "esperado"), [("30", 30), ("0", None), ("-1", None), ("abc", None), ("", None)])
def test_retencao_configuravel_e_sem_padrao(monkeypatch: pytest.MonkeyPatch, valor: str, esperado: int | None) -> None:
    monkeypatch.setenv("MENSAGENS_RETENCAO_DIAS", valor)
    assert conversa_db.retencao_do_texto_dias() == esperado
    monkeypatch.delenv("MENSAGENS_RETENCAO_DIAS")
    assert conversa_db.retencao_do_texto_dias() is None


async def test_memoria_numera_turno_e_sequencia(memoria: None, chave: str) -> None:
    primeira = await conversa_db.registrar_rodada("c1", None, "Qual o seu nome?", "fluxo-a")  # a Maria fala primeiro
    assert primeira is not None and (primeira.turno, primeira.id_assistido) == (0, None) and primeira.id_maria == 1
    segunda = await conversa_db.registrar_rodada("c1", "Maria da Silva", "Qual o CPF?", "fluxo-a")
    assert segunda is not None and segunda.turno == 1 and (segunda.id_assistido, segunda.id_maria) == (2, 3)
    outra = await conversa_db.registrar_rodada("c2", "oi", "Olá", None)
    assert outra is not None and outra.turno == 1, "cada conversa tem a sua contagem"
    store = conversa_db._store
    assert isinstance(store, conversa_db._StoreEmMemoria)
    assert [(m.chat_id, m.seq, m.turno, m.autor) for m in store.mensagens] == [
        ("c1", 1, 0, "maria"),
        ("c1", 2, 1, "assistido"),
        ("c1", 3, 1, "maria"),
        ("c2", 1, 1, "assistido"),
        ("c2", 2, 1, "maria"),
    ]


async def test_rodada_vazia_nao_grava(memoria: None) -> None:
    assert await conversa_db.registrar_rodada("c1", None, None, None) is None


async def test_sem_chave_grava_a_mensagem_mas_nao_o_texto(memoria: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MENSAGENS_CHAVE_CIFRA", raising=False)
    await conversa_db.registrar_rodada("c1", "segredo", "resposta", None)
    store = conversa_db._store
    assert isinstance(store, conversa_db._StoreEmMemoria)
    assert len(store.mensagens) == 2 and all(m.texto_cifrado is None for m in store.mensagens)


async def test_rotulo_e_idempotente_por_versao_do_prompt(memoria: None, chave: str) -> None:
    registro = await conversa_db.registrar_rodada("c1", "oi", "olá", None)
    assert registro is not None and registro.id_assistido is not None
    assert await conversa_db.gravar_rotulo(registro.id_assistido, ROTULO) is True
    assert await conversa_db.gravar_rotulo(registro.id_assistido, ROTULO) is False
    outra_versao = Rotulo("normal", "nenhuma", "modelo-de-teste", "v2")
    assert await conversa_db.gravar_rotulo(registro.id_assistido, outra_versao) is True


async def test_retencao_e_apagar_so_o_texto_expirado(memoria: None, chave: str, monkeypatch: pytest.MonkeyPatch) -> None:
    await conversa_db.registrar_rodada("c1", "sem prazo", None, None)
    monkeypatch.setenv("MENSAGENS_RETENCAO_DIAS", "30")
    await conversa_db.registrar_rodada("c1", "com prazo", None, None)
    assert await conversa_db.apagar_textos_expirados() == 0, "nada expirou"
    assert await conversa_db.apagar_textos_expirados(datetime.now(UTC) + timedelta(days=31)) == 1
    store = conversa_db._store
    assert isinstance(store, conversa_db._StoreEmMemoria)
    assert [m.texto_cifrado is not None for m in store.mensagens] == [True, False], "só o texto com prazo foi apagado"
    assert len(store.mensagens) == 2, "a mensagem fica"


async def test_falha_ao_gravar_nao_levanta(memoria: None, monkeypatch: pytest.MonkeyPatch) -> None:
    async def quebrado() -> None:
        raise RuntimeError("conexao-ficticia-com-senha")

    monkeypatch.setattr(conversa_db, "_obter_store", quebrado)
    assert await conversa_db.registrar_rodada("c1", "oi", "olá", None) is None
    assert await conversa_db.gravar_rotulo(1, ROTULO) is False


# ---------------------------------------------------------------------------------------------------------------------
# Postgres de verdade (CI, com DATABASE_URL)

pytestmark_postgres = pytest.mark.postgres


@pytest.mark.postgres
async def test_postgres_cria_o_chat_no_primeiro_contato_e_liga_as_mensagens(
    banco_de_negocio: psycopg.AsyncConnection[tuple[object, ...]], chave: str
) -> None:
    registro = await conversa_db.registrar_rodada(
        "pg-1", "oi, preciso de ajuda", "Olá! Qual o seu nome?", "11111111-1111-1111-1111-111111111111"
    )
    assert registro is not None and registro.turno == 1 and registro.id_assistido is not None and registro.id_maria is not None
    cursor = await banco_de_negocio.execute("SELECT ultimo_turno, ultima_seq FROM conversas WHERE chat_id = 'pg-1'")
    assert await cursor.fetchone() == (1, 2)
    cursor = await banco_de_negocio.execute("SELECT seq, turno, autor, flow_id FROM mensagens WHERE chat_id = 'pg-1' ORDER BY seq")
    assert await cursor.fetchall() == [
        (1, 1, "assistido", "11111111-1111-1111-1111-111111111111"),
        (2, 1, "maria", "11111111-1111-1111-1111-111111111111"),
    ]
    cursor = await banco_de_negocio.execute("SELECT texto_cifrado FROM mensagens_texto WHERE mensagem_id = %s", (registro.id_assistido,))
    linha = await cursor.fetchone()
    assert linha is not None and "preciso de ajuda" not in str(linha[0]), "no banco só há o texto cifrado"
    assert decifrar(str(linha[0])) == "oi, preciso de ajuda"


@pytest.mark.postgres
async def test_postgres_turno_atomico_com_rodadas_ao_mesmo_tempo(
    banco_de_negocio: psycopg.AsyncConnection[tuple[object, ...]], chave: str
) -> None:
    rodadas = await asyncio.gather(*[conversa_db.registrar_rodada("pg-2", f"m{i}", f"r{i}", None) for i in range(20)])
    assert all(r is not None for r in rodadas)
    assert sorted(r.turno for r in rodadas if r is not None) == list(range(1, 21)), "nenhum turno repetido nem faltando"
    cursor = await banco_de_negocio.execute("SELECT seq FROM mensagens WHERE chat_id = 'pg-2' ORDER BY seq")
    assert [linha[0] for linha in await cursor.fetchall()] == list(range(1, 41))


@pytest.mark.postgres
async def test_postgres_chave_estrangeira_e_unicidade(banco_de_negocio: psycopg.AsyncConnection[tuple[object, ...]], chave: str) -> None:
    await conversa_db.registrar_rodada("pg-3", "oi", "olá", None)
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        await banco_de_negocio.execute("INSERT INTO mensagens (chat_id, seq, turno, autor) VALUES ('nao-existe', 1, 1, 'maria')")
    with pytest.raises(psycopg.errors.UniqueViolation):
        await banco_de_negocio.execute("INSERT INTO mensagens (chat_id, seq, turno, autor) VALUES ('pg-3', 1, 1, 'maria')")
    with pytest.raises(psycopg.errors.CheckViolation):
        await banco_de_negocio.execute("INSERT INTO mensagens (chat_id, seq, turno, autor) VALUES ('pg-3', 9, 1, 'robo')")


@pytest.mark.postgres
async def test_postgres_rotulo_idempotente_e_apagar_texto_mantem_mensagem_e_rotulo(
    banco_de_negocio: psycopg.AsyncConnection[tuple[object, ...]], chave: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MENSAGENS_RETENCAO_DIAS", "30")
    registro = await conversa_db.registrar_rodada("pg-4", "texto que expira", None, None)
    assert registro is not None and registro.id_assistido is not None
    assert await conversa_db.gravar_rotulo(registro.id_assistido, ROTULO) is True
    assert await conversa_db.gravar_rotulo(registro.id_assistido, ROTULO) is False
    assert await conversa_db.apagar_textos_expirados() == 0
    assert await conversa_db.apagar_textos_expirados(datetime.now(UTC) + timedelta(days=31)) == 1
    for tabela, esperado in (("mensagens_texto", 0), ("mensagens", 1), ("mensagens_rotulos", 1)):
        cursor = await banco_de_negocio.execute(f"SELECT count(*) FROM {tabela}")
        assert (await cursor.fetchone()) == (esperado,)


@pytest.mark.postgres
async def test_postgres_sem_retencao_nada_expira(banco_de_negocio: psycopg.AsyncConnection[tuple[object, ...]], chave: str) -> None:
    await conversa_db.registrar_rodada("pg-5", "texto", None, None)
    assert await conversa_db.apagar_textos_expirados(datetime.now(UTC) + timedelta(days=36500)) == 0


@pytest.mark.postgres
async def test_postgres_relatorios_de_contagem(banco_de_negocio: psycopg.AsyncConnection[tuple[object, ...]], chave: str) -> None:
    fluxo = "22222222-2222-2222-2222-222222222222"
    await conversa_db.registrar_rodada("pg-6", "oi", "olá", None)  # orquestrador: sem fluxo ainda
    await conversa_db.registrar_rodada("pg-6", "meu nome é x", "qual o cpf?", fluxo)
    registro = await conversa_db.registrar_rodada("pg-6", "ele me bateu", "sinto muito", fluxo)
    assert registro is not None and registro.id_assistido is not None
    await conversa_db.gravar_rotulo(registro.id_assistido, Rotulo("vulneravel", "relata", "m", "v1"))
    await conversa_db.registrar_rodada("pg-7", None, "primeira pergunta", fluxo)

    cursor = await banco_de_negocio.execute("SELECT fluxo, autor, mensagens FROM mensagens_por_dia ORDER BY fluxo, autor")
    assert await cursor.fetchall() == [
        (fluxo, "assistido", 2),
        (fluxo, "maria", 3),
        ("orquestrador", "assistido", 1),
        ("orquestrador", "maria", 1),
    ]
    cursor = await banco_de_negocio.execute(
        "SELECT chat_id, mensagens, do_assistido, da_maria, do_humano, turnos FROM mensagens_por_conversa ORDER BY chat_id"
    )
    assert await cursor.fetchall() == [("pg-6", 6, 3, 3, 0, 3), ("pg-7", 1, 0, 1, 0, 0)]
    cursor = await banco_de_negocio.execute("SELECT fluxo, emocao, violencia, mensagens FROM rotulos_por_dia")
    assert await cursor.fetchall() == [(fluxo, "vulneravel", "relata", 1)]


async def test_historico_em_memoria_ordena_decifra_e_junta_o_rotulo(memoria: None, chave: str) -> None:
    assert await conversa_db.ler_historico("nao-existe") is None
    registro = await conversa_db.registrar_rodada("h1", "oi", "olá", "fluxo-a")
    assert registro is not None and registro.id_assistido is not None
    await conversa_db.gravar_rotulo(registro.id_assistido, ROTULO)
    historico = await conversa_db.ler_historico("h1")
    assert historico is not None
    assert [(m.seq, m.autor, m.texto) for m in historico] == [(1, "assistido", "oi"), (2, "maria", "olá")]
    assert [(r.emocao, r.violencia) for r in historico[0].rotulos] == [("triste", "nenhuma")] and historico[1].rotulos == ()


async def test_historico_com_falha_levanta_so_o_tipo(memoria: None, monkeypatch: pytest.MonkeyPatch) -> None:
    async def quebrado() -> None:
        raise RuntimeError("conexao-ficticia-com-senha")

    monkeypatch.setattr(conversa_db, "_obter_store", quebrado)
    with pytest.raises(conversa_db.HistoricoIndisponivel) as erro:
        await conversa_db.ler_historico("h1")
    assert "senha" not in str(erro.value)


@pytest.mark.postgres
async def test_postgres_historico_em_ordem_com_texto_rotulo_e_texto_apagado(
    banco_de_negocio: psycopg.AsyncConnection[tuple[object, ...]], chave: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert await conversa_db.ler_historico("pg-h-vazio") is None
    monkeypatch.setenv("MENSAGENS_RETENCAO_DIAS", "30")
    await conversa_db.registrar_rodada("pg-h", None, "primeira", None)
    registro = await conversa_db.registrar_rodada("pg-h", "segunda", "terceira", "22222222-2222-2222-2222-222222222222")
    assert registro is not None and registro.id_assistido is not None
    await conversa_db.gravar_rotulo(registro.id_assistido, ROTULO)
    historico = await conversa_db.ler_historico("pg-h")
    assert historico is not None
    assert [(m.seq, m.autor, m.turno, m.texto) for m in historico] == [
        (1, "maria", 0, "primeira"),
        (2, "assistido", 1, "segunda"),
        (3, "maria", 1, "terceira"),
    ]
    assert [r.emocao for r in historico[1].rotulos] == ["triste"] and historico[0].rotulos == ()
    assert await conversa_db.apagar_textos_expirados(datetime.now(UTC) + timedelta(days=31)) == 3
    sem_texto = await conversa_db.ler_historico("pg-h")
    assert sem_texto is not None and [m.texto for m in sem_texto] == [None, None, None] and len(sem_texto) == 3


async def test_mesma_mensagem_sem_resposta_no_meio_nao_duplica_mas_com_resposta_sim(memoria: None, chave: str) -> None:
    primeira = await conversa_db.registrar_rodada("d1", "relato", None, None)  # a Maria falhou
    assert primeira is not None and primeira.id_assistido is not None and primeira.id_maria is None
    repetida = await conversa_db.registrar_rodada("d1", "relato", "resposta", "fluxo-a")
    assert repetida is not None and repetida.id_assistido == primeira.id_assistido and repetida.turno == primeira.turno
    # "sim" repetido de propósito, com a Maria respondendo entre os dois, são duas mensagens
    await conversa_db.registrar_rodada("d1", "sim", "pergunta 2", None)
    segundo = await conversa_db.registrar_rodada("d1", "sim", "pergunta 3", None)
    assert segundo is not None
    historico = await conversa_db.ler_historico("d1")
    assert historico is not None
    assert [(m.seq, m.autor, m.turno) for m in historico] == [
        (1, "assistido", 1),
        (2, "maria", 1),
        (3, "assistido", 2),
        (4, "maria", 2),
        (5, "assistido", 3),
        (6, "maria", 3),
    ]


@pytest.mark.postgres
async def test_postgres_repeticao_depois_de_falha_reaproveita_a_mensagem(
    banco_de_negocio: psycopg.AsyncConnection[tuple[object, ...]], chave: str
) -> None:
    primeira = await conversa_db.registrar_rodada("pg-d", "relato", None, None)
    repetida = await conversa_db.registrar_rodada("pg-d", "relato", "resposta", None)
    assert primeira is not None and repetida is not None and repetida.id_assistido == primeira.id_assistido
    again = await conversa_db.registrar_rodada("pg-d", "relato", None, None)  # falha de novo, depois de a Maria responder
    assert again is not None and again.id_assistido != primeira.id_assistido, "com a Maria no meio, é outra mensagem"
    historico = await conversa_db.ler_historico("pg-d")
    assert historico is not None
    assert [(m.seq, m.autor, m.turno) for m in historico] == [(1, "assistido", 1), (2, "maria", 1), (3, "assistido", 2)]


async def test_tom_em_memoria_vai_ao_historico_e_fica_nulo_sem_valor(memoria: None, chave: str) -> None:
    registro = await conversa_db.registrar_rodada("tom1", "oi", "olá", None)
    assert registro is not None and registro.id_assistido is not None
    await conversa_db.gravar_rotulo(registro.id_assistido, Rotulo("triste", "nenhuma", "m", "v1", tom=2))
    await conversa_db.gravar_rotulo(registro.id_assistido, Rotulo("triste", "nenhuma", "m", "v2"))
    historico = await conversa_db.ler_historico("tom1")
    assert historico is not None
    assert [r.tom for r in historico[0].rotulos] == [2, None]


@pytest.mark.parametrize("tom", [0, 6, -1])
def test_tom_fora_da_escala_e_recusado(tom: int) -> None:
    with pytest.raises(ValueError):
        Rotulo("normal", "nenhuma", "m", "v1", tom=tom)


@pytest.mark.postgres
async def test_postgres_tom_gravado_e_lido_e_banco_recusa_fora_da_escala(
    banco_de_negocio: psycopg.AsyncConnection[tuple[object, ...]], chave: str
) -> None:
    registro = await conversa_db.registrar_rodada("pg-tom", "oi", "olá", None)
    assert registro is not None and registro.id_assistido is not None
    assert await conversa_db.gravar_rotulo(registro.id_assistido, Rotulo("triste", "nenhuma", "m", "v1", tom=4)) is True
    assert await conversa_db.gravar_rotulo(registro.id_assistido, Rotulo("triste", "nenhuma", "m", "v2")) is True
    historico = await conversa_db.ler_historico("pg-tom")
    assert historico is not None and [r.tom for r in historico[0].rotulos] == [4, None]
    with pytest.raises(psycopg.errors.CheckViolation):
        await banco_de_negocio.execute("UPDATE mensagens_rotulos SET tom = 9 WHERE mensagem_id = %s", (registro.id_assistido,))


@pytest.mark.postgres
async def test_postgres_rotulo_sem_violencia_e_gravado(banco_de_negocio: psycopg.AsyncConnection[tuple[object, ...]], chave: str) -> None:
    registro = await conversa_db.registrar_rodada("pg-sem-violencia", "oi", "olá", None)
    assert registro is not None and registro.id_assistido is not None
    assert await conversa_db.gravar_rotulo(registro.id_assistido, Rotulo(None, None, "m", "v3", tom=2)) is True
    historico = await conversa_db.ler_historico("pg-sem-violencia")
    assert historico is not None and [(r.violencia, r.tom) for r in historico[0].rotulos] == [(None, 2)]


@pytest.mark.postgres
async def test_postgres_rotulo_v4_com_emocao_nova_e_risco(
    banco_de_negocio: psycopg.AsyncConnection[tuple[object, ...]], chave: str
) -> None:
    """#691: a regra da emoção aceita as nove novas e as cinco antigas, o risco é gravado e lido, e o esquema roda de novo sem erro."""
    registro = await conversa_db.registrar_rodada("pg-v4", "tenho medo", "estou aqui", None)
    assert registro is not None and registro.id_assistido is not None
    assert await conversa_db.gravar_rotulo(registro.id_assistido, Rotulo("medo", None, "m", "v4", tom=2, risco=True)) is True
    assert await conversa_db.gravar_rotulo(registro.id_assistido, Rotulo("triste", "nenhuma", "m", "v1", tom=2)) is True
    historico = await conversa_db.ler_historico("pg-v4")
    assert historico is not None
    assert [(r.versao_prompt, r.emocao, r.tom, r.risco) for r in historico[0].rotulos] == [
        ("v4", "medo", 2, True),
        ("v1", "triste", 2, None),
    ]
    with pytest.raises(psycopg.errors.CheckViolation):
        await banco_de_negocio.execute("UPDATE mensagens_rotulos SET emocao = 'pavor' WHERE versao_prompt = 'v4'")
    for comando in conversa_db._ESQUEMA:
        await banco_de_negocio.execute(comando)
    cursor = await banco_de_negocio.execute("SELECT emocao, risco, mensagens FROM rotulos_por_dia ORDER BY emocao")
    assert await cursor.fetchall() == [("medo", True, 1), ("triste", None, 1)]


def test_emocao_fora_da_lista_e_recusada() -> None:
    with pytest.raises(ValueError, match="emoção fora da lista"):
        Rotulo("pavor", None, "m", "v4")  # type: ignore[arg-type]


def test_regra_da_emocao_no_banco_e_a_de_EMOCOES() -> None:
    import re

    bloco = next(c for c in conversa_db._ESQUEMA if "mensagens_rotulos_emocao_v4" in c)
    lista = re.search(r"emocao IN \(([^)]*)\)", bloco)
    assert lista is not None
    assert tuple(re.findall(r"'(\w+)'", lista.group(1))) == conversa_db.EMOCOES
