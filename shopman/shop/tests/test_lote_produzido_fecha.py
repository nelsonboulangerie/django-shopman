"""Lote da data já produzido não aceita quantidade nova, em porta nenhuma (dono, 29/12/2026; DEV-2026-2033)."""

import ast
import re
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from django.conf import settings
from django.utils import timezone
from shopman.craftsman import craft
from shopman.craftsman.models import Recipe
from shopman.offerman.models import Listing, ListingItem, Product, ProductComponent
from shopman.orderman import registry
from shopman.orderman.exceptions import ValidationError
from shopman.orderman.models import Order, Session
from shopman.stockman.models import Batch

from shopman.backstage.projections.pos import build_pos_schedule
from shopman.shop.models import Channel
from shopman.shop.services import order_edit, reschedule
from shopman.shop.services.pos_intent import PosIntentError
from shopman.shop.tests import test_pos_encomenda_acima_do_plano_bloqueia as plano
from shopman.shop.tests._payment import with_payment
from shopman.shop.tests.test_pos_encomenda_acima_do_plano_bloqueia import _cache_limpo, joyce  # noqa: F401
from shopman.shop.tests.test_pos_encomenda_sem_plano import grade  # noqa: F401
from shopman.shop.tests.test_pos_scheduled_order import balcao  # noqa: F401
from shopman.shop.tests.test_preorder_closed_store_commit import _commit

pytestmark = pytest.mark.django_db
_dia = lambda n=1: timezone.localdate() + timedelta(days=n)  # noqa: E731
PORTAS = ["pdv", "pdv-pin", "pdv-caixa", "loja", "loja-caixa", "edicao", "remarcacao", "remarcacao-sem-reserva"]
#: Quem escreve a data numa sacola, que ainda passa pelo commit, ou no despertador do pedido.
SACOLA = {
    "preorder.handle", "preorder_date.preorder_date_errors", "cart._apply_chosen_date", "cart.change_cart_day", "views._post",
    "pos._replace_session_ops", "pos._append_schedule_ops", "pos_edit_session._fit_schedule", "effect_site._set_fulfillment",
    "pos_intent.parse_pos_sale_intent", "reschedule._move_activation",
}
GRAVA = re.compile(r"\['delivery_date'\] = |(update\(\{|\*\*).*'delivery_date':|'path': 'delivery_date'")


def _recusa(acao) -> str:
    try:
        acao()
    except (PosIntentError, ValidationError, order_edit.EditRefused, reschedule.RescheduleRefused) as exc:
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

        def loja(self, day, sku):
            item = {"line_id": "L1", "sku": sku, "name": "Croissant", "qty": 1, "unit_price_q": 900}
            data = with_payment("web", {"delivery_date": day.isoformat()})
            Session.objects.create(session_key="S", channel_ref="web", rev=1, items=[item], data=data)
            return _commit("S", "web", "KEY-S")

        def edita(self, order, qty):
            line = {**order_edit.product_lines(order)[0], "qty": qty}
            return order_edit.edit(order, lines=[line], actor="t", approved_by=joyce, notify_customer=False)

    return Casa()


@pytest.mark.parametrize("fecha", ["antes", "enquanto-grava"])
@pytest.mark.parametrize("porta", PORTAS)
def test_lote_produzido_nao_aceita_quantidade_nova(casa, monkeypatch, porta, fecha):
    lote = casa.planeja(42, _dia())
    aberto = casa.pdv(casa.pedido(10, _dia(2 if "remarcacao" in porta else 1), chave="antes"))
    if porta == "remarcacao-sem-reserva":
        Order.objects.filter(pk=aberto.pk).update(data={k: v for k, v in aberto.data.items() if k != "hold_ids"})
    payload = casa.pedido(60 if porta == "pdv-pin" else 1, _dia(), sku="KIT" if "caixa" in porta else "CR", pin=porta == "pdv-pin")
    if fecha == "antes":
        casa.produz(lote)
    else:  # a Produção fecha o lote, e a gravação que esperava a trava dele lê o lote já fechado
        espera, trava = [lote], "shopman.shop.adapters.production.lock_work_orders_for_day"
        monkeypatch.setattr(trava, lambda skus, day: espera and casa.produz(espera.pop()), raising=False)

    frase = _recusa(
        (lambda: casa.pdv(payload)) if porta.startswith("pdv")
        else (lambda: casa.loja(_dia(), payload["items"][0]["sku"])) if porta.startswith("loja")
        else (lambda: casa.edita(aberto, 11)) if porta == "edicao"
        else (lambda: reschedule.reschedule(aberto, date=_dia().isoformat(), slot="", actor="t", notify=False))
    )
    assert f"O lote de Croissant de {_dia():%d/%m} já foi produzido. Combine outra data." in frase
    assert Order.objects.count() == 1


def test_a_grade_e_a_revisao_do_pdv_dizem_antes(casa, grade):  # noqa: F811
    casa.produz(casa.planeja(42, _dia()))
    tela = build_pos_schedule(delivery_date=_dia().isoformat(), skus=["CR"])
    assert {"CR", "KIT"} <= set(tela["sold_out_skus"]) and "CR" not in tela["unplanned_skus"]
    for sku in ("CR", "KIT"):
        assert "O lote de Croissant" in str(plano._review(grade[0], casa.pedido(1, _dia(), sku=sku)).warnings)


def test_pedido_que_ja_existe_nao_perde_nada(casa):
    lote = casa.planeja(42, _dia())
    payload = casa.pedido(60, _dia(), pin=True)
    order = casa.pdv(dict(payload))
    casa.produz(lote)
    assert casa.pdv(dict(payload)).ref == order.ref, "o reenvio devolve a venda que já existe"
    assert _recusa(lambda: order_edit.edit(order, notes="sem sacola", actor="t", notify_customer=False)) == ""
    assert _recusa(lambda: casa.edita(order, 59)) == ""


def test_hoje_e_lote_parte_planejado_seguem_como_antes(casa):
    casa.produz(casa.planeja(42, _dia(0)))
    casa.produz(casa.planeja(30, _dia()), 30)
    casa.planeja(20, _dia())
    assert _recusa(lambda: casa.pdv(casa.pedido(60, _dia(0), chave="hoje"))) == ""
    assert _recusa(lambda: casa.pdv(casa.pedido(21, _dia()))), "vale o plano (20), sem as 30 produzidas"
    assert _recusa(lambda: casa.pdv(casa.pedido(20, _dia()))) == ""


def test_todo_caminho_que_grava_a_data_num_pedido_passa_pela_regra():
    """Pedido nasce no commit, onde a regra roda sempre, ou no iFood, que chega vendido; e só a remarcação troca a data."""
    criam, gravam = set(), set()
    for path in [p for raiz in ("shopman", "packages/orderman/shopman") for p in Path(settings.BASE_DIR, raiz).rglob("*.py")]:
        if "/tests/" in str(path) or not re.search("delivery_date|Order.objects", fonte := path.read_text()):
            continue
        for node in ast.walk(ast.parse(fonte)):
            if isinstance(node, ast.Call) and re.match(r"Order\.objects\.\w*create", ast.unparse(node.func)):
                criam.add(path.stem)
            if isinstance(node, ast.FunctionDef) and GRAVA.search(ast.unparse(node)):
                gravam.add(f"{path.stem}.{node.name}")
    assert "shop.closed_lot" in {getattr(rule, "code", "") for rule in registry.get_validators(stage="commit")}
    assert criam == {"commit", "ifood_ingest"}
    assert gravam - SACOLA == {"ifood_ingest.ingest", "reschedule.reschedule"}, "porta nova: ela pergunta a `stock.closed_lots`?"
