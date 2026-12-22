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
    except (PosIntentError, ArithmeticError) as exc:  # a recusa e o estouro: os dois derrubavam a venda
        return None, str(exc)


def test_a_linha_da_venda_leva_o_fato_da_gaveta(counter):
    result, recusa = _vende(counter, "pos:gaveta-1", drawer_gate=GATE)

    assert result is not None, f"a venda recusou o fato da gaveta: {recusa}"
    (linha,) = counter.sale_lines()
    assert linha.payload.get("drawer") == GATE
    assert Order.objects.get(ref=result.order_ref).data["pos"]["drawer_gate"] == GATE


UNKNOWN = {"lock": "unknown", "reading": "unknown", "cause": "unknown", "age_ms": "unknown"}
VINTE_E_CINCO_HORAS = 25 * 60 * 60 * 1000


@pytest.mark.parametrize(
    "torto, gravado",
    [
        ({"age_ms": float("inf")}, {}),  # o 1e400 do JSON chega assim
        ({"age_ms": float("nan")}, {}),
        ({"age_ms": -1}, {}),
        ({"age_ms": True}, {}),
        ({"age_ms": "41000"}, {}),
        ({"lock": {"x": 1}, "cause": {"x": 1}}, {}),
        ({"lock": "armada?", "reading": "aberta?", "cause": "armada?"}, {}),
        ({"age_ms": VINTE_E_CINCO_HORAS}, {"age_ms": VINTE_E_CINCO_HORAS}),  # a idade real, sem teto
        ({**GATE, "lock": "off", "cause": "agent_outdated"}, {**GATE, "lock": "off", "cause": "agent_outdated"}),
    ],
)
def test_fato_torto_vira_desconhecido_e_a_venda_segue(counter, torto, gravado):
    result, recusa = _vende(counter, "pos:gaveta-2", drawer_gate=torto)

    assert result is not None, f"fato torto da gaveta recusou a venda: {recusa}"
    (linha,) = counter.sale_lines()
    assert linha.payload.get("drawer") == {**UNKNOWN, **gravado}


def test_venda_sem_o_fato_nao_inventa_gaveta(counter):
    counter.close(client_request_id="pos:gaveta-3")

    (linha,) = counter.sale_lines()
    assert "drawer" not in linha.payload
