"""Lote da data já produzido não aceita quantidade nova, em porta nenhuma (dono, 29/12/2026; DEV-2026-2033)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone
from shopman.craftsman import craft
from shopman.craftsman.models import Recipe
from shopman.offerman.models import Listing, ListingItem, Product, ProductComponent
from shopman.orderman.exceptions import ValidationError
from shopman.orderman.models import Order, Session
from shopman.stockman.models import Batch

from shopman.backstage.projections.pos import build_pos_schedule
from shopman.shop.models import Channel
from shopman.shop.services import availability, order_edit, reschedule
from shopman.shop.services.pos_intent import PosIntentError
from shopman.shop.tests import test_pos_encomenda_acima_do_plano_bloqueia as plano
from shopman.shop.tests._payment import with_payment
from shopman.shop.tests.test_pos_encomenda_acima_do_plano_bloqueia import _cache_limpo, joyce  # noqa: F401
from shopman.shop.tests.test_pos_encomenda_sem_plano import grade  # noqa: F401
from shopman.shop.tests.test_pos_scheduled_order import balcao  # noqa: F401
from shopman.shop.tests.test_preorder_closed_store_commit import _commit

pytestmark = pytest.mark.django_db
RECUSAS = (PosIntentError, ValidationError, order_edit.EditRefused, reschedule.RescheduleRefused)


def _dia(n: int = 1):
    return timezone.localdate() + timedelta(days=n)


def _recusa(acao) -> str:
    """A frase da recusa, ou vazio quando vendeu."""
    try:
        acao()
    except RECUSAS as exc:
        return exc.message
    return ""


@pytest.fixture
def casa(grade, joyce, django_capture_on_commit_callbacks):  # noqa: F811
    """PDV e Loja sobre o mesmo Croissant, solto e em caixa de dez, com 10 na vitrine de hoje."""
    croissant = Product.objects.get(sku="CR")
    kit = Product.objects.create(sku="KIT", name="Caixa", base_price_q=8000, is_published=True, is_sellable=True)
    ProductComponent.objects.create(parent=kit, component=croissant, qty=Decimal("10"))
    Channel.objects.create(ref="web", name="Loja", is_active=True, config={})
    web = Listing.objects.create(ref="web", name="Loja", is_active=True)
    for listing, product in ((web, croissant), (web, kit), (Listing.objects.get(ref="pdv"), kit)):
        ListingItem.objects.create(listing=listing, product=product, price_q=900)

    def ja(acao):
        with django_capture_on_commit_callbacks(execute=True):
            return acao()

    class Casa:
        def planeja(self, qty, day):
            return ja(lambda: craft.plan(Recipe.objects.get(ref="ficha-cr"), qty, date=day, position_ref="loja"))

        def produz(self, wo, qty=42):
            ja(lambda: craft.start(wo, quantity=qty, actor="t"))
            ja(lambda: craft.finish(wo, finished=qty, actor="t"))
            Batch.objects.filter(sku="CR").update(quality_grade_ref="standard")

        def pedido(self, qty, day, *, sku="CR", chave="enc", pin=False) -> dict:
            payload = {**plano._encomenda(grade[1], qty=qty), "delivery_date": day.isoformat(), "client_request_id": chave}
            payload["items"][0].update({"sku": sku, "name": {"CR": "Croissant", "KIT": "Caixa"}[sku]})
            if pin:
                payload["manager_approval"] = plano._carimbo(joyce, grade[0], plano._review(grade[0], dict(payload)))
            return payload

        def pdv(self, payload) -> Order:
            return Order.objects.get(ref=ja(lambda: plano._fechar(grade[0], payload)).order_ref)

        def loja(self, qty, day, *, sku="CR"):
            item = {"line_id": "L1", "sku": sku, "name": "Item", "qty": qty, "unit_price_q": 900}
            data = with_payment("web", {"delivery_date": day.isoformat()})
            Session.objects.create(session_key="S", channel_ref="web", state="open", rev=1, items=[item], data=data)
            return _commit("S", "web", "KEY-S")

        def edita(self, order, qty):
            line = {**order_edit.product_lines(order)[0], "qty": qty}
            return order_edit.edit(order, lines=[line], actor="t", approved_by=joyce, notify_customer=False)

        def avisos(self, payload) -> str:
            return " ".join(w["message"] for w in plano._review(grade[0], payload).warnings)

    return Casa()


@pytest.mark.parametrize("porta", ["pdv", "pdv-pin", "pdv-caixa", "loja", "loja-caixa", "edicao", "remarcacao"])
def test_lote_produzido_nao_aceita_quantidade_nova(casa, porta):
    lote = casa.planeja(42, _dia())
    aberto = casa.pdv(casa.pedido(10, _dia(2 if porta == "remarcacao" else 1), chave="antes"))
    assinado = casa.pedido(60, _dia(), pin=porta == "pdv-pin")
    casa.produz(lote)

    frase = _recusa({
        "pdv": lambda: casa.pdv(casa.pedido(1, _dia())),
        "pdv-pin": lambda: casa.pdv(assinado),
        "pdv-caixa": lambda: casa.pdv(casa.pedido(1, _dia(), sku="KIT")),
        "loja": lambda: casa.loja(1, _dia()),
        "loja-caixa": lambda: casa.loja(1, _dia(), sku="KIT"),
        "edicao": lambda: casa.edita(aberto, 11),
        "remarcacao": lambda: reschedule.reschedule(aberto, date=_dia().isoformat(), slot="", actor="t", notify=False),
    }[porta])

    nome = "Item" if porta == "loja" else "Croissant"
    assert f"O lote de {nome} de {_dia():%d/%m} já foi produzido. Combine outra data." in frase
    assert Order.objects.count() == 1


def test_as_telas_ja_dizem_antes_de_fechar(casa):
    casa.produz(casa.planeja(42, _dia()))
    grade_do_dia = build_pos_schedule(delivery_date=_dia().isoformat(), skus=["CR"])

    assert "CR" in grade_do_dia["sold_out_skus"] and "CR" not in grade_do_dia["unplanned_skus"]
    for sku in ("CR", "KIT"):
        assert "O lote de Croissant" in casa.avisos(casa.pedido(1, _dia(), sku=sku))
        assert not availability.check(sku, 1, channel_ref="web", target_date=_dia())["ok"]
        assert not availability.reserve(sku, 1, session_key="S", channel_ref="web", target_date=_dia())["ok"]


def test_pedido_que_ja_existe_nao_perde_nada(casa):
    lote = casa.planeja(42, _dia())
    payload = casa.pedido(60, _dia(), pin=True)
    order = casa.pdv(dict(payload))
    casa.produz(lote)

    assert _recusa(lambda: casa.pdv(casa.pedido(1, _dia(), chave="nova"))), "o lote fechou"
    assert casa.pdv(dict(payload)).ref == order.ref
    assert _recusa(lambda: order_edit.edit(order, notes="sem sacola", actor="t", notify_customer=False)) == ""
    assert _recusa(lambda: casa.edita(order, 59)) == ""


def test_hoje_e_lote_parte_planejado_seguem_como_antes(casa):
    casa.produz(casa.planeja(42, _dia(0)))
    casa.produz(casa.planeja(30, _dia()), 30)
    casa.planeja(20, _dia())

    assert _recusa(lambda: casa.pdv(casa.pedido(60, _dia(0), chave="hoje"))) == ""
    assert "acima do plano" not in casa.avisos(casa.pedido(20, _dia()))
    assert _recusa(lambda: casa.pdv(casa.pedido(21, _dia()))), "vale o plano (20), sem somar as 30 produzidas"
    assert _recusa(lambda: casa.pdv(casa.pedido(20, _dia()))) == ""
