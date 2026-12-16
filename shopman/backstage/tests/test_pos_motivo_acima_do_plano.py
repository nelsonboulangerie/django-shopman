"""O motivo do gerente ao liberar a encomenda acima do plano vira fato do pedido (#3688).

De DEV-2026-099: a liberação acima do plano já ficava gravada no pedido
(``preorder_over_plan``: as linhas, quem liberou e quando), mas sem o porquê. O
diálogo "Autorizar a venda" ganha uma linha de texto livre e opcional, no mesmo
passo do PIN (decisão do Chefe, 14/12/2026). O que o gerente escreve:

- viaja DENTRO do carimbo assinado do diálogo (o fechamento não tem campo de
  motivo: um motivo posto no corpo da venda não entra);
- chega ao pedido em ``preorder_over_plan.note``;
- aparece na "Promessa em risco" do Gestor, no item que passou do plano, com
  quem liberou: "Joyce liberou acima do plano: festa da escola."
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from shopman.cashman.models import Shift
from shopman.craftsman.models import Recipe
from shopman.craftsman.service import CraftService as craft
from shopman.doorman.models import PinCredential
from shopman.offerman.models import Product
from shopman.orderman.models import Order
from shopman.stockman.models import Position, PositionKind

from shopman.backstage.projections import order_promise
from shopman.shop.tests.test_pos_encomenda_acima_do_plano_bloqueia import (  # noqa: F401
    _amanha,
    _cache_limpo,
    _encomenda,
    _fechar,
    _review,
)
from shopman.shop.tests.test_pos_scheduled_order import balcao  # noqa: F401

pytestmark = pytest.mark.django_db

URL = "/api/v1/backstage/pos/manager-approval/check/"
PIN = "4321"


def _grant(user, codename: str) -> None:
    ct = ContentType.objects.get_for_model(Shift)
    user.user_permissions.add(Permission.objects.get(content_type=ct, codename=codename))


@pytest.fixture
def joyce():
    user = get_user_model().objects.create_user(username="joyce", password="x", first_name="Joyce", is_staff=True)
    _grant(user, "adjust_shift")
    PinCredential.set_for(user, PIN)
    return user


@pytest.fixture
def lote_de_22():
    """O lote de 22 croissants planejado para amanhã, pela Produção de verdade."""
    import shopman.craftsman.contrib.stockman.handlers  # noqa: F401  (a ponte do lote com o estoque)

    product = Product.objects.get(sku="CR")
    product.shelf_life_days = 0
    product.save(update_fields=["shelf_life_days"])
    Position.objects.get_or_create(
        ref="loja", defaults={"name": "Loja", "kind": PositionKind.PHYSICAL, "is_saleable": True},
    )
    recipe = Recipe.objects.create(ref="croissant", name="Croissant", output_sku="CR", batch_size=Decimal("22"))
    return craft.plan(recipe, quantity=Decimal("22"), date=_amanha())


def _dialogo(client, operator, review, *, note=None) -> dict:
    """O diálogo "Autorizar a venda": o gerente vê as linhas, escreve (ou não) o motivo e digita o PIN."""
    operator.is_staff = True
    operator.save(update_fields=["is_staff"])
    _grant(operator, "operate_pos")
    client.force_login(operator)
    body = {
        "manager_approval": {"username": "joyce", "pin": PIN},
        "scope": {
            "tab_ref": "",
            "over_plan": [
                {key: str(line[key]) for key in ("date", "sku", "requested_qty", "planned_qty", "unclaimed_qty")}
                for line in review.preorder_over_plan
            ],
        },
    }
    if note is not None:
        body["note"] = note
    response = client.post(URL, body, content_type="application/json")
    assert response.status_code == 200, response.content
    return {"token": response.json()["token"]}


def _vende_30(client, operator, shift, capture, *, note=None, corpo: dict | None = None) -> Order:
    payload = _encomenda(shift, qty=30)
    review = _review(operator, dict(payload))
    assert "preorder_over_plan" in review.approval_reasons
    payload["manager_approval"] = {**_dialogo(client, operator, review, note=note), **(corpo or {})}
    with capture(execute=True):
        result = _fechar(operator, payload)
    return Order.objects.get(ref=result.order_ref)


def test_o_motivo_escrito_no_dialogo_chega_ao_pedido_e_ao_gestor(
    balcao, joyce, lote_de_22, client, django_capture_on_commit_callbacks,  # noqa: F811
):
    operator, shift = balcao

    order = _vende_30(
        client, operator, shift, django_capture_on_commit_callbacks,
        note="  Festa da escola,\n a diretora confirmou ",
    )

    released = order.snapshot["data"]["preorder_over_plan"]
    assert released["approved_by"] == "joyce"
    assert released.get("note") == "Festa da escola, a diretora confirmou"

    # O Gestor: o item que passou do plano está em risco (8 sem lote), e o porquê
    # dele diz quem liberou e o motivo escrito.
    promise = order_promise.read_for([order]).get(order.ref)
    assert promise is not None and promise.state == order_promise.STATE_AT_RISK
    [item] = [item for item in promise.items if item.sku == "CR"]
    assert item.at_risk
    assert item.detail.endswith("Joyce liberou acima do plano: Festa da escola, a diretora confirmou.")


def test_sem_motivo_o_gestor_diz_quem_liberou(
    balcao, joyce, lote_de_22, client, django_capture_on_commit_callbacks,  # noqa: F811
):
    operator, shift = balcao

    order = _vende_30(client, operator, shift, django_capture_on_commit_callbacks)

    assert order.snapshot["data"]["preorder_over_plan"].get("note") == ""
    [item] = [item for item in order_promise.read_for([order])[order.ref].items if item.sku == "CR"]
    assert item.detail.endswith("Joyce liberou acima do plano.")


def test_motivo_posto_no_corpo_da_venda_nao_entra(
    balcao, joyce, lote_de_22, client, django_capture_on_commit_callbacks,  # noqa: F811
):
    """O motivo é o que o gerente assinou no diálogo, nunca um campo do fechamento."""
    operator, shift = balcao

    order = _vende_30(
        client, operator, shift, django_capture_on_commit_callbacks,
        note="Cliente da casa", corpo={"note": "Outro motivo"},
    )

    assert order.snapshot["data"]["preorder_over_plan"].get("note") == "Cliente da casa"

