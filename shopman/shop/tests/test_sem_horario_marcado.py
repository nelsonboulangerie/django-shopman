"""A linha "Sem horário marcado" se lê e se aceita como as outras da grade (DEV-2026-2042)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from django.core.cache import cache
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from shopman.craftsman.models import ProductionMode, Recipe
from shopman.offerman.models import Product, ProductComponent

from shopman.shop.policies.no_set_time import NO_SET_TIME, is_no_set_time
from shopman.shop.services import fulfillment_window
from shopman.shop.services import stock as stock_service
from shopman.shop.tests.test_teto_proposto_dia_sem_plano import _sugestao

pytestmark = pytest.mark.django_db


def test_a_linha_tem_rotulo_nao_tem_hora_e_e_aceita():
    ref = NO_SET_TIME["ref"]

    assert is_no_set_time(ref) and not is_no_set_time("slot-09") and not is_no_set_time("")
    assert fulfillment_window.window_label(ref, for_customer=True) == "Sem horário marcado"
    assert fulfillment_window.window_start_time(ref) is None
    assert fulfillment_window.validate(timezone.localdate() + timedelta(days=2), ref, ["CR"]) is None


def test_o_combo_soma_com_o_solto_e_a_conta_nao_cresce_com_a_sacola(monkeypatch):
    cache.clear()
    pao, caixa, *outros = [
        Product.objects.create(sku=sku, name=sku, base_price_q=900) for sku in ("CR", "KIT", "A", "B", "C", "D")
    ]
    ProductComponent.objects.create(parent=caixa, component=pao, qty=Decimal("10"))
    Recipe.objects.create(
        ref="ficha-cr", name="CR", output_sku="CR", batch_size=Decimal("1"), is_active=True,
        production_mode=ProductionMode.BATCH,
    )
    _sugestao(monkeypatch, {"CR": 40})
    dia = timezone.localdate() + timedelta(days=3)

    assert not stock_service.beyond_suggestion([("CR", 20), ("KIT", 2)], dia)
    assert stock_service.beyond_suggestion([("CR", 21), ("KIT", 2)], dia)

    def consultas(lines, day):
        with CaptureQueriesContext(connection) as ctx:
            stock_service.beyond_suggestion(lines, day)
        return len(ctx.captured_queries)

    assert consultas([("CR", 1), *((p.sku, 1) for p in outros)], dia) == consultas([("CR", 1)], dia)
    assert consultas([("CR", 1), ("KIT", 1)], timezone.localdate()) == 0
