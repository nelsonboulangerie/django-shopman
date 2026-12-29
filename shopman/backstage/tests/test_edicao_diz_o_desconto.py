"""DEV-2026-2069: a edição da encomenda diz o desconto que o preço já tem, e não o tira de novo (#6383)."""

from uuid import uuid4

import pytest
from django.contrib.auth.models import Permission
from django.urls import reverse
from shopman.orderman.models import Order, Session

from shopman.backstage.projections.pos import build_open_tab
from shopman.shop.services import order_composition
from shopman.shop.tests.test_pos_cash_ledger import _Counter, _encomenda
from shopman.shop.tests.test_pos_cupom_no_balcao import _coupon

TEN_OFF = {"manual_discount": {"type": "percent", "value": 10, "reason": "cortesia"}}
COUPON = {"coupon_code": "NELSON5"}


@pytest.mark.django_db
@pytest.mark.parametrize(("sold_with", "says"), [
    (TEN_OFF, ["percent", "10.0", "cortesia", ""]), (COUPON, ["", "", "", "NELSON5"]),
    ({**TEN_OFF, **COUPON}, ["percent", "10.0", "cortesia", "NELSON5"]), ({}, []),
])
def test_a_edicao_diz_o_desconto_e_nao_o_tira_de_novo(client, sold_with, says):
    counter = _Counter()
    counter.operator.user_permissions.add(*Permission.objects.filter(codename__in=["operate_pos", "manage_orders"]))
    type(counter.operator).objects.update(is_staff=True)
    _coupon("NELSON5", value=5)
    sale = _encomenda(items=[{"sku": "PAO", "qty": 3, "unit_price_q": 1200}], payment_collection="on_delivery", **sold_with)
    order = Order.objects.get(ref=counter.close(client_request_id="enc-1", **sale).order_ref)
    client.force_login(counter.operator)

    def post(name, body, *args):
        response = client.post(reverse(f"api-backstage-{name}", args=args), data=body, content_type="application/json")
        assert response.status_code == 200, response.json()
        return response.json()
    opened = post("pos-preorder-edit-session", {}, order.ref)
    edit, tab = opened["edit"], opened["tab"]
    assert list((edit.get("sold_discount") or {}).values()) == says
    # Uma unidade a mais, e a comanda se salva sozinha duas vezes.
    charged = [line["charged_price_q"] for line in tab["items"]]
    tab["items"][0]["qty"] += 1
    for _ in range(2):
        items = [{key: line[key] for key in ("line_id", "sku", "name", "qty")} | {"unit_price_q": line["price_q"]} for line in tab["items"]]
        body = {key: tab[key] for key in ("sales_mode", "fulfillment_type", "delivery_date", "customer_ref")}
        post("pos-tab-save", {**body, "tab_session_key": tab["session_key"], "expected_revision": tab["revision"], "items": items})
        tab = build_open_tab(Session.objects.get(session_key=tab["session_key"]))
        assert [line["charged_price_q"] for line in tab["items"]] == charged
    # A prévia anuncia, e a gravação cumpre: a unidade nova pelo preço de hoje, e o resto como foi vendido.
    preview = post("order-edit-preview", {"items": items}, order.ref)["preview"]
    read = {"base_revision": edit["base_revision"], "expected_actor_id": edit["actor_id"]}
    post("order-edit", {**read, "items": items, "idempotency_key": str(uuid4())}, order.ref)
    order.refresh_from_db()
    assert order_composition.effective_total_q(order) == preview["total_q"] == order.total_q + 1200
