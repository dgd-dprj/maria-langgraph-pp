"""Contagem dos que voltaram para a Tykhe (issue #595): só data e `tipoCaso`, e nunca atrapalha a resposta."""

import pytest

from maria.shared import redirecionamentos_db as red


@pytest.fixture(autouse=True)
def _limpar(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    red.em_memoria.clear()


async def test_sem_banco_conta_em_memoria_so_o_tipo_caso() -> None:
    await red.registrar_redirecionamento("outros")
    await red.registrar_redirecionamento("saude")
    assert [tipo for _, tipo in red.em_memoria] == ["outros", "saude"]


async def test_falha_ao_registrar_nao_levanta(monkeypatch: pytest.MonkeyPatch) -> None:
    async def quebrado() -> None:
        raise RuntimeError("conexao-ficticia-com-senha")

    monkeypatch.setattr(red, "_obter_pool", quebrado)
    await red.registrar_redirecionamento("outros")  # não levanta
    assert red.em_memoria == []
