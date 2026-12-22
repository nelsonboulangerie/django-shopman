"""A venda leva no livro o fato da gaveta que a liberou (DEV-2026-1528).

O dono, 22/12: "o sistema tem que ser capaz de auxiliar com total segurança e confiabilidade a
auditoria!". A linha ``sale`` diz como a tela leu a gaveta ao liberar a venda, em vez de deixar a
auditoria deduzir do silêncio. É registro: um fato torto nunca recusa a venda.
"""

from __future__ import annotations

import pytest
from shopman.orderman.models import Order

from shopman.shop.services.pos_intent import PosIntentError
from shopman.shop.tests.test_pos_cash_ledger import _Counter

pytestmark = pytest.mark.django_db

GATE = {"lock": "armed", "reading": "closed", "cause": "pulse_unseen", "age_ms": 41_000}


@pytest.fixture
def counter():
    return _Counter()


def _vende(counter, ref, **extra):
    try:
        return counter.close(client_request_id=ref, **extra), ""
    except PosIntentError as exc:
        return None, exc.message


def test_a_linha_da_venda_leva_o_fato_da_gaveta(counter):
    result, recusa = _vende(counter, "pos:gaveta-1", drawer_gate=GATE)

    assert result is not None, f"a venda recusou o fato da gaveta: {recusa}"
    (linha,) = counter.sale_lines()
    assert linha.payload.get("drawer") == GATE
    assert Order.objects.get(ref=result.order_ref).data["pos"]["drawer_gate"] == GATE


def test_fato_torto_vira_desconhecido_e_a_venda_segue(counter):
    result, recusa = _vende(counter, "pos:gaveta-2", drawer_gate={"reading": "aberta?", "age_ms": "x", "cause": ""})

    assert result is not None, f"fato torto da gaveta recusou a venda: {recusa}"
    (linha,) = counter.sale_lines()
    assert linha.payload.get("drawer") == {"lock": "unknown", "reading": "unknown", "cause": "unknown", "age_ms": 0}


def test_venda_sem_o_fato_nao_inventa_gaveta(counter):
    counter.close(client_request_id="pos:gaveta-3")

    (linha,) = counter.sale_lines()
    assert "drawer" not in linha.payload
