"""Data SEM lote: vende até o teto proposto, nunca acima (#3687).

Dono, 28/11/2026: "Vende até o teto proposto (nunca acima)", e antes, "o SKU é que
diz isso" e "algo definido pela capacidade x sugestão, aprovável pelo gestor".

- ``demand_ok`` segue livre; ``stock_only`` nunca aceita encomenda;
- ``planned_ok`` feito aqui em lote: teto = min(capacidade da ficha, sugestão da
  data) menos o já prometido; sem sugestão, a capacidade; sem nenhum, zero;
- aprovar acima é planejar o lote, e com lote vale o plano da data (#3689).

A régua vale no portão de commit (loja, WhatsApp) e no fechamento do PDV. Venda já
consumada fora do portão (iFood) segue como demanda: recusar cancelaria uma venda real.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.utils import timezone
from shopman.craftsman.models import ProductionMode, Recipe
from shopman.offerman.models import AvailabilityPolicy, Product
from shopman.orderman.exceptions import ValidationError
from shopman.orderman.models import Order
from shopman.stockman.models import Hold

from shopman.shop.services import stock as stock_service
from shopman.shop.services.pos_intent import PosIntentError
from shopman.shop.tests.test_pos_encomenda_sem_plano import (  # noqa: F401
    _cache_limpo,
    _croissants,
    _dia,
    _encomenda,
    _fechar,
    _plano,
    _review,
)
from shopman.shop.tests.test_pos_encomenda_sem_plano import grade as _grade_medida  # noqa: F401
from shopman.shop.tests.test_pos_scheduled_order import balcao  # noqa: F401
from shopman.shop.tests.test_preorder_closed_store_commit import (
    SKU,
    _commit,
    _make_shop_channel_product,
    _open_session,
    _plan_dated_stock,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def grade(request):
    """A grade do PDV de ``test_pos_encomenda_sem_plano``: Croissant e Baguette em lote."""
    return request.getfixturevalue("_grade_medida")


def _capacidade(sku: str, qty) -> None:
    for recipe in Recipe.objects.filter(output_sku=sku):
        recipe.meta = {**(recipe.meta or {}), "capacity_per_day": str(qty)}
        recipe.save(update_fields=["meta"])


def _sugestao(monkeypatch, by_sku: dict[str, int], *, sample_size: int = 8) -> None:
    def fake(target_date, output_skus=None):
        return [
            SimpleNamespace(
                recipe=SimpleNamespace(output_sku=sku), quantity=Decimal(qty), basis={"sample_size": sample_size},
            )
            for sku, qty in by_sku.items()
            if not output_skus or sku in output_skus
        ]

    monkeypatch.setattr("shopman.shop.services.production.suggest_for", fake)


def _prometer(sku: str, qty: int, day) -> None:
    """Uma encomenda já fechada para a data, sem lote: reserva de demanda do pedido."""
    from shopman.shop.adapters import stock as stock_adapter

    result = stock_adapter.create_hold(
        sku=sku, qty=Decimal(qty), target_date=day, reference="order:JA-PROMETIDA", allow_demand=True,
    )
    assert result["success"], result


def _holds_of(order) -> list[Hold]:
    return list(Hold.objects.filter(pk__in=stock_service.hold_pks(order.data.get("hold_ids") or [])).active())


# ── A régua ──────────────────────────────────────────────────────────────────


def test_sem_sugestao_o_teto_e_a_capacidade_menos_o_prometido(grade):
    _capacidade("CR", 40)
    assert stock_service.proposed_ceiling_on(["CR"], _dia())["CR"] == {
        "proposed_qty": Decimal("40"), "promised_qty": Decimal("0"), "ceiling_qty": Decimal("40"),
    }

    _prometer("CR", 30, _dia())

    assert stock_service.proposed_ceiling_on(["CR"], _dia())["CR"]["ceiling_qty"] == Decimal("10")


def test_com_sugestao_vale_a_menor_das_duas(grade, monkeypatch):
    _capacidade("CR", 144)
    _capacidade("BF", 24)
    _sugestao(monkeypatch, {"CR": 75, "BF": 48})

    ceilings = stock_service.proposed_ceiling_on(["CR", "BF"], _dia())

    assert ceilings["CR"]["proposed_qty"] == Decimal("75"), "a sugestão abaixo da capacidade"
    assert ceilings["BF"]["proposed_qty"] == Decimal("24"), "a capacidade abaixo da sugestão"


def test_a_sugestao_ja_conta_o_prometido_e_ele_nao_entra_duas_vezes(grade, monkeypatch):
    """A sugestão é (média + prometido) × margem: o teto é o lote proposto menos o prometido."""
    _capacidade("CR", 144)
    _prometer("CR", 30, _dia())
    _sugestao(monkeypatch, {"CR": 66})

    assert stock_service.proposed_ceiling_on(["CR"], _dia())["CR"]["ceiling_qty"] == Decimal("36")


def test_ficha_sem_amostra_nao_e_sugestao(grade, monkeypatch):
    """Sem amostra a Produção sugere só o prometido; o teto fica com a capacidade."""
    _capacidade("CR", 40)
    _sugestao(monkeypatch, {"CR": 33}, sample_size=0)

    assert stock_service.proposed_ceiling_on(["CR"], _dia())["CR"]["ceiling_qty"] == Decimal("40")


def test_sem_capacidade_e_sem_sugestao_o_teto_e_zero(grade):
    Recipe.objects.filter(output_sku="CR").update(meta={})

    assert stock_service.proposed_ceiling_on(["CR"], _dia())["CR"]["ceiling_qty"] == Decimal("0")


def test_o_sku_decide_demand_ok_livre_e_stock_only_zero(grade):
    _capacidade("CR", 40)
    _capacidade("BF", 40)
    Product.objects.filter(sku="CR").update(availability_policy=AvailabilityPolicy.DEMAND_OK)
    Product.objects.filter(sku="BF").update(availability_policy=AvailabilityPolicy.STOCK_ONLY)

    ceilings = stock_service.proposed_ceiling_on(["CR", "BF"], _dia())

    assert "CR" not in ceilings, "demand_ok segue livre"
    assert ceilings["BF"]["ceiling_qty"] == Decimal("0"), "stock_only nunca aceita encomenda"


def test_com_lote_na_data_vale_o_plano_e_nao_o_teto_proposto(grade):
    _capacidade("CR", 40)
    _plano("22", sku="CR")

    assert stock_service.proposed_ceiling_on(["CR"], _dia()) == {}


# ── PDV ──────────────────────────────────────────────────────────────────────


def test_pdv_dentro_do_teto_fecha_sem_gerente_como_pedido_a_producao(grade, django_capture_on_commit_callbacks):
    operator, shift = grade
    _capacidade("CR", 40)

    with django_capture_on_commit_callbacks(execute=True):
        result = _fechar(operator, _encomenda(shift, _croissants(30)))

    holds = _holds_of(Order.objects.get(ref=result.order_ref))
    assert sum(h.quantity for h in holds) == Decimal("30")
    assert all(h.quant_id is None for h in holds)


def test_pdv_acima_do_teto_a_review_diz_o_numero_e_o_fechamento_recusa(grade):
    operator, shift = grade
    _capacidade("CR", 40)
    payload = _encomenda(shift, _croissants(50))

    review = _review(operator, dict(payload))
    [remark] = [w for w in review.warnings if w.get("sku") == "CR"]
    day = _dia().strftime("%d/%m")
    assert remark["message"] == (
        f"Croissant: ainda sem lote planejado para {day}, e a Produção propõe até 40. "
        "Acima disso, só planejando o lote."
    )
    assert "preorder_over_plan" not in review.approval_reasons, "não há gerente que libere: aprovar é planejar"

    with pytest.raises(PosIntentError) as exc:
        _fechar(operator, payload)

    assert exc.value.code == "preorder_over_proposed"
    assert f"50 pedidas, a Produção propõe até 40 para {day}" in exc.value.message
    assert not Order.objects.filter(channel_ref="pdv").exists()
    assert not Hold.objects.filter(sku="CR", quant__isnull=True).exists()


def test_pdv_o_prometido_conta_no_teto(grade):
    operator, shift = grade
    _capacidade("CR", 40)
    _prometer("CR", 30, _dia())

    with pytest.raises(PosIntentError) as exc:
        _fechar(operator, _encomenda(shift, _croissants(11)))

    assert exc.value.code == "preorder_over_proposed"


def test_pdv_depois_de_planejar_vale_o_plano_da_data(grade):
    """Aprovar é planejar: com lote de 60, 50 cabem no plano, e o teto proposto sai de cena."""
    operator, shift = grade
    _capacidade("CR", 40)
    _plano("60", sku="CR")

    review = _review(operator, _encomenda(shift, _croissants(50)))

    assert not review.preorder_over_plan
    assert not [w for w in review.warnings if "propõe" in str(w.get("message"))]


# ── Loja e WhatsApp: o portão de commit ──────────────────────────────────────


@pytest.fixture
def loja():
    channel, position = _make_shop_channel_product()
    day = timezone.localdate() + timedelta(days=2)
    # Um lote noutra data deixa o SKU rastreado; a data da encomenda segue sem lote.
    _plan_dated_stock(position, day + timedelta(days=1), qty=42)
    Recipe.objects.create(
        ref="ficha-mini-baguete", name="Mini Baguete", output_sku=SKU, batch_size=Decimal("1"),
        is_active=True, production_mode=ProductionMode.BATCH, meta={"capacity_per_day": "8"},
    )
    return channel, day


@pytest.mark.parametrize("channel_ref", ["preorder-web", "whatsapp"])
def test_portao_de_commit_acima_do_teto_recusa_e_nada_vira_demanda(loja, channel_ref):
    from shopman.shop.models import Channel

    _channel, day = loja
    Channel.objects.get_or_create(ref=channel_ref, defaults={"name": channel_ref, "is_active": True, "config": {}})
    _open_session(channel_ref, f"TETO-{channel_ref}", day, qty=10)

    with pytest.raises(ValidationError) as exc:
        _commit(f"TETO-{channel_ref}", channel_ref, f"TETO-KEY-{channel_ref}")

    assert exc.value.code == "insufficient_supply"
    assert not Order.objects.filter(channel_ref=channel_ref).exists()
    assert not Hold.objects.filter(sku=SKU, quant__isnull=True).exists()


def test_portao_de_commit_dentro_do_teto_fecha_como_demanda(loja):
    channel, day = loja
    _open_session(channel.ref, "TETO-8", day, qty=8)

    order = Order.objects.get(ref=_commit("TETO-8", channel.ref, "TETO-KEY-8").order_ref)

    holds = _holds_of(order)
    assert sum(h.quantity for h in holds) == Decimal("8")
    assert all(h.quant_id is None for h in holds)


def test_portao_de_commit_o_segundo_pedido_nao_passa_do_que_sobrou(loja):
    channel, day = loja
    _open_session(channel.ref, "TETO-A", day, qty=5)
    _commit("TETO-A", channel.ref, "TETO-KEY-A")
    _open_session(channel.ref, "TETO-B", day, qty=4)

    with pytest.raises(ValidationError) as exc:
        _commit("TETO-B", channel.ref, "TETO-KEY-B")

    assert exc.value.code == "insufficient_supply"


# ── iFood: venda consumada, fora do portão ───────────────────────────────────


def test_venda_consumada_fora_do_portao_segue_como_demanda(loja):
    """iFood chega pago: recusar cancelaria uma venda real. Vira demanda, que a Produção vê."""
    from shopman.shop.models import Channel

    _channel, day = loja
    Channel.objects.get_or_create(ref="ifood", defaults={"name": "iFood", "is_active": True, "config": {}})
    data = {"delivery_date": day.isoformat()}
    order = Order.objects.create(
        ref="IFOOD-ACIMA", channel_ref="ifood", status=Order.Status.ACCEPTED, total_q=10_000, data=data,
        snapshot={"items": [{"sku": SKU, "name": "Mini Baguete", "qty": 10, "line_id": "l1", "meta": {}}],
                  "data": dict(data)},
    )

    stock_service.hold(order, require_all=False)

    holds = _holds_of(order)
    assert sum(h.quantity for h in holds) == Decimal("10")
    assert all(h.quant_id is None for h in holds)
