"""A conversa inteira, mensagem por mensagem (issue #649).

Três tabelas e uma de apoio, só criadas e usadas com `GRAVAR_CONVERSA=true` (desligado por padrão):

- `conversas`: uma linha por `chatId`, criada no **primeiro contato** (inclusive no orquestrador, antes de existir
  `atendimentos`) e o contador atômico do turno e da sequência. É a chave estrangeira das mensagens. `atendimentos` só
  existe depois de o fluxo ser escolhido, e mexer no `registrar` dele muda o 409 de `chatId` em outro fluxo; por isso a
  ligação com `atendimentos` é por `chat_id` (junção), e não por chave estrangeira.
- `mensagens`: cada mensagem com `id` próprio, `autor` (`assistido`, `maria` ou `humano`), `turno` e `seq`.
- `mensagens_texto`: o texto, **cifrado** (Fernet) e separado, com `expira_em` opcional. Apagar o texto não apaga a
  mensagem nem o rótulo.
- `mensagens_rotulos`: o rótulo da mensagem da pessoa (#649, fase 1), ligado ao `id` da mensagem. No prompt `v4` (#691):
  emoção, humor (no `tom`) e risco; nos antigos, emoção e violência (`v1`/`v2`) ou só o número (`v3`).

Regras que valem aqui:

- **Nunca atrapalha o atendimento.** Toda função pública engole o erro e só registra o tipo dele, sem texto. Quem chama roda
  isto em segundo plano, depois da resposta (`maria.api.conversa`).
- **Sem chave de cifra, o texto não é gravado** (só a mensagem, sem o conteúdo). A chave vem de
  `MENSAGENS_CHAVE_CIFRA`; várias chaves separadas por vírgula servem à troca de chave (a primeira cifra, todas decifram).
- **Retenção configurável e sem apagar nada por padrão.** `MENSAGENS_RETENCAO_DIAS` define o `expira_em` do texto; sem a
  variável, o texto não expira. Nada roda sozinho: `apagar_textos_expirados` só apaga quando alguém a chama.
- Sem DATABASE_URL (testes), guarda em memória.

Os relatórios de contagem são as views `mensagens_por_dia`, `mensagens_por_conversa` e `rotulos_por_dia`: só números, nunca o
texto. O dia é o de Brasília (00h00 a 23h59), como no resumo diário.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from maria.shared.logger import logger
from maria.shared.pool import PoolAsync, criar_pool

Autor = Literal["assistido", "maria", "humano"]
# As emoções do prompt `v4` (#691, o desenho da #299) e as dos `v1`/`v2` (#649), que continuam valendo nas linhas antigas.
Emocao = Literal[
    "medo",
    "culpa",
    "tristeza",
    "angustia",
    "raiva",
    "confusao",
    "neutra",
    "alivio",
    "alegria",
    "normal",
    "triste",
    "ansioso",
    "irritado",
    "vulneravel",
]
Violencia = Literal["nenhuma", "possivel", "relata"]

EMOCOES_V4: tuple[Emocao, ...] = ("medo", "culpa", "tristeza", "angustia", "raiva", "confusao", "neutra", "alivio", "alegria")
EMOCOES_ANTIGAS: tuple[Emocao, ...] = ("normal", "triste", "ansioso", "irritado", "vulneravel")
EMOCOES: tuple[Emocao, ...] = EMOCOES_V4 + EMOCOES_ANTIGAS
VIOLENCIAS: tuple[Violencia, ...] = ("nenhuma", "possivel", "relata")
TOM_MINIMO = 1
TOM_MAXIMO = 5

# Se o banco não responde em tantos segundos, a gravação desiste (e o atendimento nem sente: roda em segundo plano).
PRAZO_DA_LEITURA_S = 10.0
PRAZO_DA_GRAVACAO_S = 5.0
# Depois de uma falha ao criar o esquema, só tenta de novo depois deste tempo, para não bater no banco a cada mensagem.
ESPERA_APOS_FALHA_S = 60.0


def gravacao_ligada() -> bool:
    """`GRAVAR_CONVERSA=true` liga a gravação das mensagens. Ausente ou outro valor: desligada."""
    return os.environ.get("GRAVAR_CONVERSA", "").strip().lower() == "true"


def retencao_do_texto_dias() -> int | None:
    """`MENSAGENS_RETENCAO_DIAS`: dias até o texto poder ser apagado. Ausente ou inválida: o texto não expira."""
    bruto = os.environ.get("MENSAGENS_RETENCAO_DIAS", "").strip()
    if not bruto:
        return None
    try:
        dias = int(bruto)
    except ValueError:
        return None
    return dias if dias > 0 else None


_avisou_sem_chave = False


def _cifrador() -> MultiFernet | None:
    """As chaves de `MENSAGENS_CHAVE_CIFRA` (Fernet, separadas por vírgula). Chave inválida conta como ausente."""
    global _avisou_sem_chave
    bruto = os.environ.get("MENSAGENS_CHAVE_CIFRA", "").strip()
    chaves: list[Fernet] = []
    try:
        chaves = [Fernet(c.strip().encode()) for c in bruto.split(",") if c.strip()]
    except ValueError:
        chaves = []
    if not chaves:
        if not _avisou_sem_chave:
            _avisou_sem_chave = True
            logger.warn("[conversa] sem MENSAGENS_CHAVE_CIFRA válida: as mensagens são gravadas sem o texto")
        return None
    return MultiFernet(chaves)


def cifrar(texto: str) -> str | None:
    """O texto cifrado, ou `None` sem chave (nunca grava o texto em claro)."""
    cifrador = _cifrador()
    if cifrador is None:
        return None
    return cifrador.encrypt(texto.encode()).decode()


def decifrar(token: str) -> str | None:
    """O texto de volta, ou `None` com chave ausente ou trocada sem a antiga."""
    cifrador = _cifrador()
    if cifrador is None:
        return None
    try:
        return cifrador.decrypt(token.encode()).decode()
    except InvalidToken:
        return None


@dataclass(frozen=True)
class Rotulo:
    emocao: Emocao | None
    violencia: Violencia | None
    modelo: str
    versao_prompt: str
    tokens_entrada: int | None = None
    tokens_saida: int | None = None
    latencia_ms: int | None = None
    # Número do tom do assistido: 1 muito negativo, 3 neutro, 5 muito positivo. `None` até o classificador preencher.
    # No `v4` (#691) é o humor, na mesma escala (1 muito mal, 5 muito bem).
    tom: int | None = None
    # Ameaça ou agressão agora, ou prisão nas últimas horas (`v4`, #691). `None` nos prompts que não classificam o risco.
    risco: bool | None = None

    def __post_init__(self) -> None:
        if self.tom is not None and not TOM_MINIMO <= self.tom <= TOM_MAXIMO:
            raise ValueError(f"tom fora da escala {TOM_MINIMO} a {TOM_MAXIMO}")
        if self.emocao is not None and self.emocao not in EMOCOES:
            raise ValueError(f"emoção fora da lista: {self.emocao}")


@dataclass(frozen=True)
class MensagemRegistrada:
    """Os ids da rodada gravada: `id_assistido` é `None` quando a rodada não teve mensagem da pessoa."""

    turno: int
    id_assistido: int | None
    id_maria: int | None


@dataclass(frozen=True)
class RotuloLido:
    emocao: str | None
    violencia: str | None
    modelo: str
    versao_prompt: str
    criado_em: datetime | None = None
    tom: int | None = None
    risco: bool | None = None


@dataclass(frozen=True)
class MensagemLida:
    """Uma mensagem do histórico. `texto` é `None` quando não há texto (sem chave na gravação, expirado, ou chave que não decifra)."""

    id: int
    seq: int
    turno: int
    autor: str
    flow_id: str | None
    criado_em: datetime
    texto: str | None
    rotulos: tuple[RotuloLido, ...] = ()


class ConversaStore(Protocol):
    async def historico(self, chat_id: str) -> list[MensagemLida] | None: ...
    async def registrar_rodada(
        self, chat_id: str, texto_assistido: str | None, texto_maria: str | None, flow_id: str | None
    ) -> MensagemRegistrada | None: ...
    async def gravar_rotulo(self, mensagem_id: int, rotulo: Rotulo) -> bool: ...
    async def apagar_textos_expirados(self, agora: datetime | None = None) -> int: ...


# ---------------------------------------------------------------------------------------------------------------------
# Em memória (testes)


@dataclass
class _MensagemEmMemoria:
    id: int
    chat_id: str
    seq: int
    turno: int
    autor: Autor
    flow_id: str | None
    criado_em: datetime
    texto_cifrado: str | None = None
    expira_em: datetime | None = None


@dataclass
class _StoreEmMemoria:
    conversas: dict[str, dict[str, int]] = field(default_factory=dict)
    mensagens: list[_MensagemEmMemoria] = field(default_factory=list)
    rotulos: list[tuple[int, Rotulo]] = field(default_factory=list)

    async def registrar_rodada(
        self, chat_id: str, texto_assistido: str | None, texto_maria: str | None, flow_id: str | None
    ) -> MensagemRegistrada | None:
        itens: list[tuple[Autor, str]] = []
        if texto_assistido is not None:
            itens.append(("assistido", texto_assistido))
        if texto_maria is not None:
            itens.append(("maria", texto_maria))
        if not itens:
            return None
        conversa = self.conversas.setdefault(chat_id, {"ultimo_turno": 0, "ultima_seq": 0})
        orfa = self._orfa_igual(chat_id, texto_assistido)
        if orfa is not None:
            itens = [item for item in itens if item[0] != "assistido"]
            if not itens:
                return MensagemRegistrada(conversa["ultimo_turno"], orfa.id, None)
        else:
            conversa["ultimo_turno"] += 1 if texto_assistido is not None else 0
        seq0 = conversa["ultima_seq"]
        conversa["ultima_seq"] += len(itens)
        agora = datetime.now(UTC)
        dias = retencao_do_texto_dias()
        ids: dict[str, int] = {}
        for posicao, (autor, texto) in enumerate(itens, start=1):
            mensagem = _MensagemEmMemoria(
                id=len(self.mensagens) + 1,
                chat_id=chat_id,
                seq=seq0 + posicao,
                turno=conversa["ultimo_turno"],
                autor=autor,
                flow_id=flow_id,
                criado_em=agora,
                texto_cifrado=cifrar(texto),
            )
            if mensagem.texto_cifrado is not None and dias is not None:
                mensagem.expira_em = agora + timedelta(days=dias)
            self.mensagens.append(mensagem)
            ids[autor] = mensagem.id
        return MensagemRegistrada(conversa["ultimo_turno"], orfa.id if orfa else ids.get("assistido"), ids.get("maria"))

    def _orfa_igual(self, chat_id: str, texto_assistido: str | None) -> _MensagemEmMemoria | None:
        """A última mensagem do chat, se for da pessoa, sem resposta da Maria depois e com o mesmo texto (#659)."""
        if texto_assistido is None:
            return None
        ultima = max((m for m in self.mensagens if m.chat_id == chat_id), key=lambda m: m.seq, default=None)
        if ultima is None or ultima.autor != "assistido" or ultima.texto_cifrado is None:
            return None
        return ultima if decifrar(ultima.texto_cifrado) == texto_assistido else None

    async def historico(self, chat_id: str) -> list[MensagemLida] | None:
        if chat_id not in self.conversas:
            return None
        lidas = []
        for m in sorted((m for m in self.mensagens if m.chat_id == chat_id), key=lambda m: m.seq):
            rotulos = tuple(
                RotuloLido(r.emocao, r.violencia, r.modelo, r.versao_prompt, None, r.tom, r.risco) for i, r in self.rotulos if i == m.id
            )
            lidas.append(
                MensagemLida(
                    m.id,
                    m.seq,
                    m.turno,
                    m.autor,
                    m.flow_id,
                    m.criado_em,
                    decifrar(m.texto_cifrado) if m.texto_cifrado is not None else None,
                    rotulos,
                )
            )
        return lidas

    async def gravar_rotulo(self, mensagem_id: int, rotulo: Rotulo) -> bool:
        if any(i == mensagem_id and r.versao_prompt == rotulo.versao_prompt for i, r in self.rotulos):
            return False
        self.rotulos.append((mensagem_id, rotulo))
        return True

    async def apagar_textos_expirados(self, agora: datetime | None = None) -> int:
        limite = agora or datetime.now(UTC)
        apagados = 0
        for mensagem in self.mensagens:
            if mensagem.texto_cifrado is not None and mensagem.expira_em is not None and mensagem.expira_em <= limite:
                mensagem.texto_cifrado = None
                mensagem.expira_em = None
                apagados += 1
        return apagados


# ---------------------------------------------------------------------------------------------------------------------
# Postgres

_ESQUEMA = (
    """
    CREATE TABLE IF NOT EXISTS conversas (
      chat_id TEXT PRIMARY KEY,
      criado_em TIMESTAMPTZ NOT NULL DEFAULT now(),
      atualizado_em TIMESTAMPTZ NOT NULL DEFAULT now(),
      ultimo_turno INTEGER NOT NULL DEFAULT 0,
      ultima_seq INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS mensagens (
      id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      chat_id TEXT NOT NULL REFERENCES conversas (chat_id),
      seq INTEGER NOT NULL,
      turno INTEGER NOT NULL,
      autor TEXT NOT NULL CHECK (autor IN ('assistido', 'maria', 'humano')),
      flow_id TEXT,
      criado_em TIMESTAMPTZ NOT NULL DEFAULT now(),
      UNIQUE (chat_id, seq)
    )
    """,
    "CREATE INDEX IF NOT EXISTS mensagens_criado_em ON mensagens (criado_em)",
    """
    CREATE TABLE IF NOT EXISTS mensagens_texto (
      mensagem_id BIGINT PRIMARY KEY REFERENCES mensagens (id) ON DELETE CASCADE,
      texto_cifrado TEXT NOT NULL,
      expira_em TIMESTAMPTZ
    )
    """,
    "CREATE INDEX IF NOT EXISTS mensagens_texto_expira_em ON mensagens_texto (expira_em) WHERE expira_em IS NOT NULL",
    """
    CREATE TABLE IF NOT EXISTS mensagens_rotulos (
      id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      mensagem_id BIGINT NOT NULL REFERENCES mensagens (id) ON DELETE CASCADE,
      emocao TEXT NOT NULL CHECK (emocao IN ('normal', 'triste', 'ansioso', 'irritado', 'vulneravel')),
      violencia TEXT NOT NULL CHECK (violencia IN ('nenhuma', 'possivel', 'relata')),
      modelo TEXT NOT NULL,
      versao_prompt TEXT NOT NULL,
      tokens_entrada INTEGER,
      tokens_saida INTEGER,
      latencia_ms INTEGER,
      criado_em TIMESTAMPTZ NOT NULL DEFAULT now(),
      UNIQUE (mensagem_id, versao_prompt)
    )
    """,
    # Número do tom (1 a 5), nulo até o classificador preencher (#662). Idempotente para bancos que já têm a tabela.
    "ALTER TABLE mensagens_rotulos ADD COLUMN IF NOT EXISTS tom SMALLINT CHECK (tom BETWEEN 1 AND 5)",
    # O classificador só dá o número do tom (#667): linhas novas ficam com `emocao` e `violencia` nulas; as antigas são mantidas.
    "ALTER TABLE mensagens_rotulos ALTER COLUMN violencia DROP NOT NULL",
    "ALTER TABLE mensagens_rotulos ALTER COLUMN emocao DROP NOT NULL",
    # Prompt `v4` (#691): o risco agora (nulo nas linhas antigas) e as nove emoções novas, ao lado das cinco antigas. A troca da
    # regra da emoção roda uma vez só: depois que a regra nova existe, o bloco não faz nada. Se duas tarefas subirem juntas e
    # uma falhar por a outra ter criado a regra antes, ela tenta de novo depois de ESPERA_APOS_FALHA_S e passa. A lista é a de
    # `EMOCOES` (o teste `test_regra_da_emocao_no_banco_e_a_de_EMOCOES` confere).
    "ALTER TABLE mensagens_rotulos ADD COLUMN IF NOT EXISTS risco BOOLEAN",
    """
    DO $$
    BEGIN
      IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'mensagens_rotulos_emocao_v4') THEN
        ALTER TABLE mensagens_rotulos DROP CONSTRAINT IF EXISTS mensagens_rotulos_emocao_check;
        ALTER TABLE mensagens_rotulos ADD CONSTRAINT mensagens_rotulos_emocao_v4
          CHECK (emocao IN ('medo', 'culpa', 'tristeza', 'angustia', 'raiva', 'confusao', 'neutra', 'alivio', 'alegria',
                            'normal', 'triste', 'ansioso', 'irritado', 'vulneravel'));
      END IF;
    END $$
    """,
    # Os relatórios de contagem: só números, nunca o texto. Dia de Brasília.
    """
    CREATE OR REPLACE VIEW mensagens_por_dia AS
    SELECT (m.criado_em AT TIME ZONE 'America/Sao_Paulo')::date AS dia,
           COALESCE(m.flow_id, 'orquestrador') AS fluxo,
           m.autor,
           count(*)::int AS mensagens
      FROM mensagens m
     GROUP BY 1, 2, 3
    """,
    """
    CREATE OR REPLACE VIEW mensagens_por_conversa AS
    SELECT m.chat_id,
           min(m.criado_em) AS primeira_em,
           max(m.criado_em) AS ultima_em,
           count(*)::int AS mensagens,
           (count(*) FILTER (WHERE m.autor = 'assistido'))::int AS do_assistido,
           (count(*) FILTER (WHERE m.autor = 'maria'))::int AS da_maria,
           (count(*) FILTER (WHERE m.autor = 'humano'))::int AS do_humano,
           max(m.turno) AS turnos
      FROM mensagens m
     GROUP BY m.chat_id
    """,
    """
    CREATE OR REPLACE VIEW rotulos_por_dia AS
    SELECT (m.criado_em AT TIME ZONE 'America/Sao_Paulo')::date AS dia,
           COALESCE(m.flow_id, 'orquestrador') AS fluxo,
           r.emocao,
           r.violencia,
           count(*)::int AS mensagens,
           r.risco
      FROM mensagens_rotulos r
      JOIN mensagens m ON m.id = r.mensagem_id
     GROUP BY 1, 2, 3, 4, 6
    """,
)

_RESERVAR = """
    UPDATE conversas
       SET ultimo_turno = ultimo_turno + %(novo_turno)s,
           ultima_seq = ultima_seq + %(quantas)s,
           atualizado_em = now()
     WHERE chat_id = %(chat_id)s
 RETURNING ultimo_turno, ultima_seq
"""
_INSERIR_MENSAGEM = """
    INSERT INTO mensagens (chat_id, seq, turno, autor, flow_id)
    VALUES (%(chat_id)s, %(seq)s, %(turno)s, %(autor)s, %(flow_id)s)
    ON CONFLICT (chat_id, seq) DO NOTHING
 RETURNING id
"""
_INSERIR_TEXTO = """
    INSERT INTO mensagens_texto (mensagem_id, texto_cifrado, expira_em)
    VALUES (%(id)s, %(texto)s, %(expira_em)s)
    ON CONFLICT (mensagem_id) DO NOTHING
"""
_ULTIMA_MENSAGEM = """
    SELECT m.id, m.autor, t.texto_cifrado
      FROM mensagens m LEFT JOIN mensagens_texto t ON t.mensagem_id = m.id
     WHERE m.chat_id = %s ORDER BY m.seq DESC LIMIT 1
"""
_LER_MENSAGENS = """
    SELECT m.id, m.seq, m.turno, m.autor, m.flow_id, m.criado_em, t.texto_cifrado
      FROM mensagens m LEFT JOIN mensagens_texto t ON t.mensagem_id = m.id
     WHERE m.chat_id = %s ORDER BY m.seq
"""

_LER_ROTULOS = """
    SELECT r.mensagem_id, r.emocao, r.violencia, r.modelo, r.versao_prompt, r.criado_em, r.tom, r.risco
      FROM mensagens_rotulos r JOIN mensagens m ON m.id = r.mensagem_id
     WHERE m.chat_id = %s ORDER BY r.mensagem_id, r.criado_em
"""

_INSERIR_ROTULO = """
    INSERT INTO mensagens_rotulos
      (mensagem_id, emocao, violencia, modelo, versao_prompt, tokens_entrada, tokens_saida, latencia_ms, tom, risco)
    VALUES (%(id)s, %(emocao)s, %(violencia)s, %(modelo)s, %(versao)s, %(tin)s, %(tout)s, %(lat)s, %(tom)s, %(risco)s)
    ON CONFLICT (mensagem_id, versao_prompt) DO NOTHING
 RETURNING id
"""


class _StorePostgres:
    def __init__(self, pool: PoolAsync) -> None:
        self._pool = pool

    async def registrar_rodada(
        self, chat_id: str, texto_assistido: str | None, texto_maria: str | None, flow_id: str | None
    ) -> MensagemRegistrada | None:
        itens: list[tuple[Autor, str]] = []
        if texto_assistido is not None:
            itens.append(("assistido", texto_assistido))
        if texto_maria is not None:
            itens.append(("maria", texto_maria))
        if not itens:
            return None
        dias = retencao_do_texto_dias()
        async with self._pool.connection() as conexao, conexao.transaction():
            # O chat nasce no primeiro contato; o UPDATE seguinte trava a linha, e é ele que torna o turno e a
            # sequência atômicos (duas rodadas do mesmo chat nunca recebem o mesmo número).
            await conexao.execute("INSERT INTO conversas (chat_id) VALUES (%s) ON CONFLICT (chat_id) DO NOTHING", (chat_id,))
            # Trava a linha antes de olhar a última mensagem, para a conferência da repetição também ser atômica.
            await conexao.execute("SELECT 1 FROM conversas WHERE chat_id = %s FOR UPDATE", (chat_id,))
            orfa = await self._orfa_igual(conexao, chat_id, texto_assistido)
            if orfa is not None:
                itens = [item for item in itens if item[0] != "assistido"]
            cursor = await conexao.execute(
                _RESERVAR,
                {
                    "chat_id": chat_id,
                    "novo_turno": 1 if texto_assistido is not None and orfa is None else 0,
                    "quantas": len(itens),
                },
            )
            linha = await cursor.fetchone()
            if linha is None:
                return None
            turno, ultima_seq = int(linha["ultimo_turno"]), int(linha["ultima_seq"])
            seq0 = ultima_seq - len(itens)
            ids: dict[str, int] = {"assistido": orfa} if orfa is not None else {}
            for posicao, (autor, texto) in enumerate(itens, start=1):
                cursor = await conexao.execute(
                    _INSERIR_MENSAGEM,
                    {"chat_id": chat_id, "seq": seq0 + posicao, "turno": turno, "autor": autor, "flow_id": flow_id},
                )
                inserida = await cursor.fetchone()
                if inserida is None:
                    continue
                id_mensagem = int(inserida["id"])
                ids[autor] = id_mensagem
                cifrado = cifrar(texto)
                if cifrado is not None:
                    expira_em = datetime.now(UTC) + timedelta(days=dias) if dias is not None else None
                    await conexao.execute(_INSERIR_TEXTO, {"id": id_mensagem, "texto": cifrado, "expira_em": expira_em})
        return MensagemRegistrada(turno, ids.get("assistido"), ids.get("maria"))

    async def _orfa_igual(self, conexao: Any, chat_id: str, texto_assistido: str | None) -> int | None:
        """O id da última mensagem do chat, se for da pessoa, sem resposta da Maria depois e com o mesmo texto (#659)."""
        if texto_assistido is None:
            return None
        cursor = await conexao.execute(_ULTIMA_MENSAGEM, (chat_id,))
        ultima = await cursor.fetchone()
        if ultima is None or ultima["autor"] != "assistido" or ultima["texto_cifrado"] is None:
            return None
        return int(ultima["id"]) if decifrar(ultima["texto_cifrado"]) == texto_assistido else None

    async def historico(self, chat_id: str) -> list[MensagemLida] | None:
        async with self._pool.connection() as conexao:
            cursor = await conexao.execute("SELECT 1 FROM conversas WHERE chat_id = %s", (chat_id,))
            if await cursor.fetchone() is None:
                return None
            cursor = await conexao.execute(_LER_MENSAGENS, (chat_id,))
            linhas = await cursor.fetchall()
            cursor = await conexao.execute(_LER_ROTULOS, (chat_id,))
            rotulos: dict[int, list[RotuloLido]] = {}
            for r in await cursor.fetchall():
                rotulos.setdefault(int(r["mensagem_id"]), []).append(
                    RotuloLido(r["emocao"], r["violencia"], r["modelo"], r["versao_prompt"], r["criado_em"], r["tom"], r["risco"])
                )
        return [
            MensagemLida(
                int(m["id"]),
                int(m["seq"]),
                int(m["turno"]),
                m["autor"],
                m["flow_id"],
                m["criado_em"],
                decifrar(m["texto_cifrado"]) if m["texto_cifrado"] is not None else None,
                tuple(rotulos.get(int(m["id"]), ())),
            )
            for m in linhas
        ]

    async def gravar_rotulo(self, mensagem_id: int, rotulo: Rotulo) -> bool:
        async with self._pool.connection() as conexao:
            cursor = await conexao.execute(
                _INSERIR_ROTULO,
                {
                    "id": mensagem_id,
                    "emocao": rotulo.emocao,
                    "violencia": rotulo.violencia,
                    "modelo": rotulo.modelo,
                    "versao": rotulo.versao_prompt,
                    "tin": rotulo.tokens_entrada,
                    "tout": rotulo.tokens_saida,
                    "lat": rotulo.latencia_ms,
                    "tom": rotulo.tom,
                    "risco": rotulo.risco,
                },
            )
            return await cursor.fetchone() is not None

    async def apagar_textos_expirados(self, agora: datetime | None = None) -> int:
        async with self._pool.connection() as conexao:
            cursor = await conexao.execute(
                "DELETE FROM mensagens_texto WHERE expira_em IS NOT NULL AND expira_em <= %s", (agora or datetime.now(UTC),)
            )
            return cursor.rowcount


# ---------------------------------------------------------------------------------------------------------------------
# Acesso

_store: ConversaStore | None = None
_pool: PoolAsync | None = None
_trava_da_criacao = asyncio.Lock()
_proxima_tentativa = 0.0


async def _obter_store() -> ConversaStore | None:
    """A store do processo, criada no primeiro uso. `None` enquanto o banco falhar (nova tentativa após a espera)."""
    global _store, _pool, _proxima_tentativa
    if _store is not None:
        return _store
    async with _trava_da_criacao:
        if _store is not None:
            return _store
        url = os.environ.get("DATABASE_URL")
        if not url:
            if os.environ.get("APP_ENV") != "test":
                logger.warn("[conversa] sem DATABASE_URL: gravação em memória, sem limite e sem persistir", evento="conversa_em_memoria")
            _store = _StoreEmMemoria()
            return _store
        if time.monotonic() < _proxima_tentativa:
            return None
        pool = criar_pool(url)
        try:
            await pool.open()
            async with pool.connection() as conexao:
                for comando in _ESQUEMA:
                    await conexao.execute(comando)
        except BaseException as erro:  # inclui o cancelamento pelo prazo: o pool não pode ficar aberto
            _proxima_tentativa = time.monotonic() + ESPERA_APOS_FALHA_S
            logger.warn("[conversa] não preparou as tabelas", tipoErro=type(erro).__name__)
            with contextlib.suppress(Exception):
                await asyncio.shield(pool.close())
            if not isinstance(erro, Exception):
                raise
            return None
        _pool = pool
        _store = _StorePostgres(pool)
        logger.info("[conversa] tabelas da conversa prontas (Postgres)")
        return _store


async def registrar_rodada(
    chat_id: str, texto_assistido: str | None, texto_maria: str | None, flow_id: str | None
) -> MensagemRegistrada | None:
    """Grava a rodada (a mensagem da pessoa e a resposta da Maria) numa transação. Nunca levanta; `None` se falhou."""
    try:
        async with asyncio.timeout(PRAZO_DA_GRAVACAO_S):
            store = await _obter_store()
            if store is None:
                return None
            return await store.registrar_rodada(chat_id, texto_assistido, texto_maria, flow_id)
    except Exception as erro:
        logger.warn("[conversa] não gravou a rodada", tipoErro=type(erro).__name__, evento="conversa_nao_gravada")
        return None


async def gravar_rotulo(mensagem_id: int, rotulo: Rotulo) -> bool:
    """Grava o rótulo da mensagem. Nunca levanta; `False` se não gravou."""
    try:
        async with asyncio.timeout(PRAZO_DA_GRAVACAO_S):
            store = await _obter_store()
            if store is None:
                return False
            return await store.gravar_rotulo(mensagem_id, rotulo)
    except Exception as erro:
        logger.warn("[conversa] não gravou o rótulo", tipoErro=type(erro).__name__, evento="conversa_rotulo_nao_gravado")
        return False


class HistoricoIndisponivel(Exception):
    """O banco ou a store não respondeu. A mensagem nunca traz texto da conversa."""


async def ler_historico(chat_id: str) -> list[MensagemLida] | None:
    """O histórico do chat em ordem, ou `None` se não há conversa gravada. Levanta `HistoricoIndisponivel` se falhar."""
    try:
        async with asyncio.timeout(PRAZO_DA_LEITURA_S):
            store = await _obter_store()
            if store is None:
                raise HistoricoIndisponivel("store indisponível")
            return await store.historico(chat_id)
    except HistoricoIndisponivel:
        raise
    except Exception as erro:
        logger.warn("[conversa] não leu o histórico", tipoErro=type(erro).__name__, evento="conversa_historico_falhou")
        raise HistoricoIndisponivel(type(erro).__name__) from None


async def apagar_textos_expirados(agora: datetime | None = None) -> int:
    """Apaga o **texto** (não a mensagem nem o rótulo) cujo `expira_em` já passou. Só roda quando alguém chama:
    nenhum agendamento a chama. Sem `expira_em` (retenção não definida), nada é apagado."""
    try:
        store = await _obter_store()
        if store is None:
            return 0
        return await store.apagar_textos_expirados(agora)
    except Exception as erro:
        logger.warn("[conversa] não apagou os textos expirados", tipoErro=type(erro).__name__)
        return 0


async def fechar_conversa_store() -> None:
    """Fecha o pool e zera a store (lifespan e testes)."""
    global _store, _pool, _proxima_tentativa, _avisou_sem_chave
    pool, _pool, _store, _proxima_tentativa, _avisou_sem_chave = _pool, None, None, 0.0, False
    if pool is not None:
        await pool.close()
