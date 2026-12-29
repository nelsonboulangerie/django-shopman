"""O lote que ninguém abriu sai da venda quando o dia dele fecha (ordem do dono, 28/12/2026).

Pão de forma planejado para ontem, 20 peças, dura 3 dias. Ninguém abriu o lote, o gerente
liberou o fechamento, e a Loja abria hoje oferecendo as 20. O lote continua na Produção
para quem for fazê-lo de manhã, e volta a contar quando abre.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from shopman.craftsman.models import Recipe, WorkOrder
from shopman.craftsman.service import CraftService as craft
from shopman.offerman.models import Product
from shopman.orderman.models import Order
from shopman.stockman.models import Hold, HoldStatus, Position, PositionKind, Quant

from shopman.backstage.projections.order_promise import STATE_AT_RISK, read_for
from shopman.backstage.services import closing, production
from shopman.shop.models import Channel, Shop
from shopman.shop.services import availability

pytestmark = pytest.mark.django_db

D = Decimal
PAO = "PAO-DE-FORMA"


@pytest.fixture
def ficha(monkeypatch):
    monkeypatch.setattr(production, "check_finish_materials", lambda work_order: [])
    release = {"requested_by": "quem-fecha", "approved_by": "gerente", "work_orders": []}
    monkeypatch.setattr(closing, "_authorize_production_release", lambda **kwargs: release)
    Shop.objects.create(name="Loja")
    Channel.objects.create(ref="pdv", name="PDV", is_active=True)
    Product.objects.create(
        sku=PAO, name="Pão de forma", base_price_q=2000, availability_policy="planned_ok", shelf_life_days=3,
        is_published=True, is_sellable=True,
    )
    Position.objects.create(ref="producao", name="Produção", kind=PositionKind.PHYSICAL, is_saleable=False)
    Position.objects.create(ref="vitrine", name="Vitrine", kind=PositionKind.PHYSICAL, is_saleable=True)
    return Recipe.objects.create(ref="pao-de-forma", name="Pão de forma", output_sku=PAO, batch_size=D("10"))


def _ontem():
    return timezone.localdate() - timedelta(days=1)


def _planeja(ficha, qty: str) -> WorkOrder:
    return craft.plan(ficha, quantity=D(qty), date=_ontem(), position_ref="producao")


def _fecha_ontem() -> None:
    user, _ = get_user_model().objects.get_or_create(username="quem-fecha")
    closing.perform_day_closing(user=user, items=[], quantities_by_sku={}, closing_date=_ontem(), production_release={})


def _gesto(aplica, lote, **kwargs) -> None:
    lote.refresh_from_db()
    with TestCase.captureOnCommitCallbacks(execute=True):
        aplica(
            work_order_id=lote.pk, actor="production:forneiro", expected_rev=lote.rev,
            idempotency_key=f"{aplica.__name__}-{lote.pk}", **kwargs,
        )


def _conclui(lote, qty: str, **kwargs) -> None:
    _gesto(
        production.apply_finish, lote, quantity=qty, partition=[{"quantity": qty, "quality_grade_ref": "standard"}],
        yield_deviation_confirmed=True, yield_deviation_reason="Rendeu menos", **kwargs,
    )


def _livre() -> Decimal:
    [answer] = availability.decide_many([(PAO, D("1"))], channel_ref="pdv", target_date=timezone.localdate())
    return D(str(answer["available_qty"]))


def _vitrine() -> Decimal:
    return sum((q.quantity for q in Quant.objects.filter(sku=PAO, position__ref="vitrine")), D("0"))


def test_o_lote_que_ninguem_abriu_sai_da_venda_e_volta_ao_abrir(ficha):
    lote = _planeja(ficha, "20")
    assert _livre() == 20

    _fecha_ontem()

    lote.refresh_from_db()
    assert (_livre(), lote.status) == (0, WorkOrder.Status.PLANNED)

    _gesto(production.apply_start, lote, quantity="20")
    assert _livre() == 20
    _conclui(lote, "18")
    assert (_livre(), _vitrine()) == (18, 18)


def test_concluir_direto_com_menos_acha_o_lote_inteiro(ficha):
    lote = _planeja(ficha, "20")
    _fecha_ontem()
    assert _livre() == 0
    _conclui(lote, "18", allow_implicit_start=True)
    assert (_livre(), _vitrine()) == (18, 18)


def test_o_que_sobrou_de_um_lote_aberto_nao_sai(ficha):
    """A conclusão do lote aberto com menos cobra o resto do plano dele: tirá-lo a travaria."""
    aberto, parado = _planeja(ficha, "10"), _planeja(ficha, "20")
    _gesto(production.apply_start, aberto, quantity="6")

    _fecha_ontem()
    assert _livre() == 10

    _conclui(aberto, "6")
    assert (_livre(), _vitrine()) == (6, 6)
    _gesto(production.apply_start, parado, quantity="20")
    assert _livre() == 26


def test_cancelar_um_lote_fora_da_venda_nao_tira_do_outro(ficha):
    parado = _planeja(ficha, "20")
    _fecha_ontem()
    novo = _planeja(ficha, "5")
    assert _livre() == 5
    _gesto(production.apply_void, parado)
    novo.refresh_from_db()
    assert (_livre(), novo.status) == (5, WorkOrder.Status.PLANNED)


def test_a_encomenda_do_lote_fica_em_promessa_em_risco_ate_ele_abrir(ficha):
    _planeja(ficha, "20")
    order = Order.objects.create(ref="WEB-7", channel_ref="pdv", session_key="s-7", status="accepted", total_q=8000)
    hold = Hold.objects.create(
        sku=PAO, quant=Quant.objects.get(sku=PAO), quantity=D("4"), target_date=_ontem(), status=HoldStatus.CONFIRMED,
        metadata={"reference": "order:WEB-7"},
    )
    order.data = {"hold_ids": [{"hold_id": f"hold:{hold.pk}", "sku": PAO, "qty": 4}]}
    order.save(update_fields=["data"])

    _fecha_ontem()

    promessa = read_for([order]).get(order.ref)
    assert promessa is not None and promessa.state == STATE_AT_RISK
    assert [(item.sku, item.missing_qty) for item in promessa.items] == [(PAO, "4")]
    hold.refresh_from_db()
    assert (hold.status, _livre()) == (HoldStatus.CONFIRMED, 0)
