"""Ajustar o lote planejado mede a massa pela ficha dela, como abrir e fechar já medem.

A casa, os números e os gestos são os de ``test_massa_sai_pela_ficha`` (DEV-2026-1667): dez pães
levam 3.600 g de massa, que são 2.150 g de farinha, e o depósito tem 10.000 g dela e massa nenhuma.
"""

from __future__ import annotations

from decimal import Decimal as D

import pytest
from django.utils import timezone
from shopman.craftsman.models import WorkOrder

from shopman.backstage.services import production
from shopman.backstage.tests.test_massa_sai_pela_ficha import FARINHA, MASSA, PAO, _entrada, casa  # noqa: F401

pytestmark = pytest.mark.django_db


def _planejar(casa, paes, **lote):  # noqa: F811
    production.apply_planned(
        recipe_id=casa[PAO].pk, quantity=paes, target_date_value=timezone.localdate(), position_ref="producao",
        actor="production:x", idempotency_key=f"plano-{paes}", **lote,
    )


def _ajustar(casa, paes):  # noqa: F811
    """O que o gesto respondeu: a recusa, ou vazio quando o plano mudou."""
    lote = WorkOrder.objects.get()
    try:
        _planejar(casa, paes, expected_rev=lote.rev, work_order_id=lote.pk)
    except production.ProductionError as recusa:
        return str(recusa)
    return ""


@pytest.mark.parametrize("paes", [6, 14], ids=["para menos", "para mais"])
@pytest.mark.parametrize("massa_g", [0, 1000], ids=["sem massa", "com parte da massa"])
def test_o_plano_se_ajusta_quando_ha_farinha_para_a_massa_que_falta(casa, paes, massa_g):  # noqa: F811
    if massa_g:
        _entrada(MASSA, massa_g, "l1", dias=1)
    _planejar(casa, 10)

    assert _ajustar(casa, paes) == ""
    assert WorkOrder.objects.get().quantity == D(paes)


def test_crescer_sem_farinha_diz_a_farinha_e_nao_a_massa(casa):  # noqa: F811
    _planejar(casa, 10)

    recusa = _ajustar(casa, 60)  # 60 pães pedem 12.900 g de farinha

    assert casa[MASSA].name not in recusa
    assert FARINHA.title() in recusa
    assert WorkOrder.objects.get().quantity == D(10)
