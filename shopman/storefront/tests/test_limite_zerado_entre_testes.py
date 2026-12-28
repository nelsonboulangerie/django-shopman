"""Um teste da Loja não herda as requisições que o anterior gastou (#5954, DEV-2026-1841)."""

import pytest

pytestmark = pytest.mark.django_db

TELA = "/api/v1/stock-alert/manage/"


def _pede(client):
    return client.get(TELA, HTTP_X_STOCK_ALERT_CAPABILITY="nao-existe").status_code


@pytest.mark.parametrize("volta", ["primeira", "segunda"])
def test_o_limite_que_um_teste_gastou_nao_recusa_o_seguinte(client, volta):
    """Cada volta gasta o limite inteiro. A segunda só começa atendida se ele voltou a zero entre as duas."""
    assert _pede(client) == 404, f"a {volta} volta começou com o limite gasto por outro teste"
    for _ in range(200):
        if _pede(client) == 429:
            return
    pytest.fail("esta tela não tem mais limite: a prova precisa de uma que tenha")
