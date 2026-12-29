"""Produzido, fechado: o lote da data que já saiu é o fim da conta (dono, 29/12/2026).

"Depois do "produzido", já era, nem por remanejamento. As quantidades já estão
consolidadas" (DEV-2026-2033).

Medido antes deste PR: com o lote de amanhã já produzido (42), a encomenda de 60 no PDV
fechava sem PIN nenhum e com as 60 sem lote, porque o fechamento tira o lote do plano da
data e a leitura voltava a dizer "data sem plano". Era mais frouxo que o lote só planejado.

A matriz: {amanhã produzido, hoje produzido, parte produzida e parte planejada} x {cabe,
não cabe} x {PDV sem PIN, PDV com PIN, Loja}.
"""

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
from shopman.stockman import stock
from shopman.stockman.models import Batch, Hold

from shopman.backstage.projections.pos import build_pos_schedule
from shopman.shop.models import Channel
from shopman.shop.services import reschedule
from shopman.shop.services import stock as stock_service
from shopman.shop.services.pos_intent import PosIntentError
from shopman.shop.tests._payment import with_payment
from shopman.shop.tests.test_pos_encomenda_acima_do_plano_bloqueia import (  # noqa: F401
    _cache_limpo,
    _carimbo,
    _encomenda,
    _fechar,
    _review,
    joyce,
)
from shopman.shop.tests.test_pos_encomenda_sem_plano import grade  # noqa: F401
from shopman.shop.tests.test_pos_scheduled_order import balcao  # noqa: F401
from shopman.shop.tests.test_preorder_closed_store_commit import _commit

pytestmark = pytest.mark.django_db


def _hoje():
    return timezone.localdate()


def _amanha():
    return _hoje() + timedelta(days=1)


def _reservado(order) -> tuple[Decimal, Decimal]:
    """``(do lote, sem lote)`` nas reservas do pedido, inclusive as que a venda de hoje já baixou."""
    holds = Hold.objects.filter(pk__in=stock_service.hold_pks(order.data.get("hold_ids") or []))
    backed = sum((hold.quantity for hold in holds if hold.quant_id is not None), Decimal("0"))
    return backed, sum((hold.quantity for hold in holds if hold.quant_id is None), Decimal("0"))


def _resposta(acao) -> str:
    """``"vendeu"``, ou o código da recusa."""
    try:
        acao()
    except (PosIntentError, ValidationError) as exc:
        return exc.code
    return "vendeu"


def _vendido(acao) -> Order:
    recusa, order = None, None
    try:
        order = acao()
    except (PosIntentError, ValidationError) as exc:
        recusa = exc
    assert recusa is None, f"devia vender, e recusou: {recusa}"
    return order


def _aviso(casa, day, qty: int) -> str:
    """O que o balcão lê do item antes de fechar o pedido de ``qty`` para ``day``."""
    review = _review(casa.operator, _pedido(casa, day, qty))
    return " ".join(w["message"] for w in review.warnings if w["code"] == "item_low_stock")


def _conferido():
    """A conferência da Produção: sem o grau, o lote não é vendável em canal nenhum."""
    Batch.objects.filter(sku="CR").update(quality_grade_ref="standard")


@pytest.fixture
def casa(grade, django_capture_on_commit_callbacks):  # noqa: F811
    """PDV e Loja sobre o mesmo Croissant de um dia de validade, com 10 na vitrine de hoje."""
    Product.objects.filter(sku="CR").update(shelf_life_days=1)
    Channel.objects.create(ref="web", name="Loja", is_active=True, config={})
    listing = Listing.objects.create(ref="web", name="Loja", is_active=True)
    ListingItem.objects.create(listing=listing, product=Product.objects.get(sku="CR"), price_q=900)

    def lote(qty: int, day, *, produzido: bool = True):
        with django_capture_on_commit_callbacks(execute=True):
            wo = craft.plan(Recipe.objects.get(ref="ficha-cr"), qty, date=day, position_ref="loja")
        return finaliza(wo, qty) if produzido else wo

    def finaliza(wo, qty: int):
        with django_capture_on_commit_callbacks(execute=True):
            craft.start(wo, quantity=qty, actor="t")
        with django_capture_on_commit_callbacks(execute=True):
            craft.finish(wo, finished=qty, actor="t")
        _conferido()
        return wo

    def pdv(payload) -> Order:
        with django_capture_on_commit_callbacks(execute=True):
            result = _fechar(grade[0], payload)
        return Order.objects.get(ref=result.order_ref)

    _conferido()
    lote.finaliza, lote.pdv = finaliza, pdv
    lote.operator, lote.shift = grade
    return lote


def _loja(day, qty: int, key: str = "LOJA-1") -> Order:
    Session.objects.create(
        session_key=key, channel_ref="web", state="open", rev=1,
        items=[{"line_id": "L1", "sku": "CR", "name": "Croissant", "qty": qty, "unit_price_q": 900}],
        data=with_payment("web", {"delivery_date": day.isoformat()}),
    )
    return Order.objects.get(ref=_commit(key, "web", f"KEY-{key}").order_ref)


def _pedido(casa, day, qty: int) -> dict:
    return {**_encomenda(casa.shift, qty=qty), "delivery_date": day.isoformat() if day else ""}


# (dia, o que cabe): o lote de amanhã não soma a vitrine de hoje; o de hoje soma.
FECHADOS = [pytest.param(_amanha, 42, id="amanha-produzido"), pytest.param(_hoje, 52, id="hoje-produzido")]


@pytest.mark.parametrize(("dia", "cabe"), FECHADOS)
def test_pdv_o_que_cabe_sai_do_lote_de_verdade(casa, dia, cabe):
    casa(42, dia())

    order = _vendido(lambda: casa.pdv(_pedido(casa, dia(), cabe)))

    assert _reservado(order) == (Decimal(cabe), Decimal("0"))


@pytest.mark.parametrize(("dia", "cabe"), FECHADOS)
def test_pdv_o_que_nao_cabe_e_recusado_e_ninguem_e_chamado(casa, dia, cabe):
    casa(42, dia())
    payload = _pedido(casa, dia(), cabe + 1)

    review = _review(casa.operator, dict(payload))
    resposta = _resposta(lambda: casa.pdv(payload))

    assert not review.requires_manager_approval, "não há o que o gerente assinar"
    assert f"já foi produzido e ainda tem {cabe} para vender" in _aviso(casa, dia(), cabe + 1)
    assert resposta == "preorder_over_closed_lot"
    assert not Order.objects.exists()


def test_pdv_com_pin_o_lote_que_fechou_depois_da_assinatura_recusa(casa, joyce):  # noqa: F811
    """O gerente liberou 60 com o lote planejado; o lote saiu com 42 antes do Validar."""
    wo = casa(42, _amanha(), produzido=False)
    payload = _pedido(casa, _amanha(), 60)
    payload["manager_approval"] = _carimbo(joyce, casa.operator, _review(casa.operator, dict(payload)))
    casa.finaliza(wo, 42)

    assert _resposta(lambda: casa.pdv(payload)) == "preorder_over_closed_lot"
    assert not Order.objects.exists()


def test_pdv_hoje_com_pin_tambem_recusa(casa, joyce):  # noqa: F811
    casa(42, _hoje())
    payload = _pedido(casa, _hoje(), 53)
    payload["manager_approval"] = _carimbo(joyce, casa.operator, _review(casa.operator, dict(payload)))

    assert _resposta(lambda: casa.pdv(payload)) == "preorder_over_closed_lot"


@pytest.mark.parametrize(("dia", "cabe"), FECHADOS)
def test_loja_o_que_cabe_sai_do_lote_e_o_que_passa_e_recusado(casa, dia, cabe):
    casa(42, dia())

    assert _resposta(lambda: _loja(dia(), cabe + 1, "LOJA-PASSA")) == "insufficient_supply"
    order = _vendido(lambda: _loja(dia(), cabe, "LOJA-CABE"))

    assert _reservado(order) == (Decimal(cabe), Decimal("0"))
    assert not Hold.objects.filter(sku="CR", quant__isnull=True).exists()


@pytest.mark.parametrize(("dia", "cabe"), FECHADOS)
def test_pdv_o_combo_nao_fura_o_lote_fechado(casa, dia, cabe):
    """O combo não tem lote: quem tem é o croissant dentro dele, somado ao croissant solto."""
    kit = Product.objects.create(sku="KIT", name="Caixa", base_price_q=8000, is_published=True, is_sellable=True)
    ProductComponent.objects.create(parent=kit, component=Product.objects.get(sku="CR"), qty=Decimal("10"))
    ListingItem.objects.create(listing=Listing.objects.get(ref="pdv"), product=kit, price_q=8000)
    casa(42, dia())

    def pedido(soltos: int, chave: str) -> dict:
        payload = {**_pedido(casa, dia(), soltos), "client_request_id": chave}
        payload["items"] = [*payload["items"], {"sku": "KIT", "name": "Caixa", "qty": 4, "unit_price_q": 8000}]
        return payload

    assert _resposta(lambda: casa.pdv(pedido(cabe - 39, "passa"))) == "preorder_over_closed_lot"
    assert _reservado(_vendido(lambda: casa.pdv(pedido(cabe - 40, "cabe")))) == (Decimal(cabe), Decimal("0"))


def test_lote_produzido_e_todo_prometido_fica_em_zero_e_nao_volta_a_ser_dia_sem_plano(casa):
    casa(42, _amanha())
    _vendido(lambda: casa.pdv({**_pedido(casa, _amanha(), 42), "client_request_id": "leva-tudo"}))

    assert _resposta(lambda: casa.pdv(_pedido(casa, _amanha(), 1))) == "preorder_over_closed_lot"
    assert _resposta(lambda: _loja(_amanha(), 1)) == "insufficient_supply"


def test_a_liberacao_do_plano_nao_volta_a_valer_depois_de_produzido(casa, joyce):  # noqa: F811
    """60 liberadas pelo gerente para amanhã, remarcadas para depois; o lote sai com 42; de volta, não cabe."""
    wo = casa(42, _amanha(), produzido=False)
    payload = _pedido(casa, _amanha(), 60)
    payload["manager_approval"] = _carimbo(joyce, casa.operator, _review(casa.operator, dict(payload)))
    order = _vendido(lambda: casa.pdv(payload))
    depois = _amanha() + timedelta(days=1)
    reschedule.reschedule(order, date=depois.isoformat(), slot="", actor="t", notify=False)
    casa.finaliza(wo, 42)
    order.refresh_from_db()

    try:
        reschedule.reschedule(order, date=_amanha().isoformat(), slot="", actor="t", notify=False)
    except reschedule.RescheduleRefused:
        pass
    order.refresh_from_db()
    assert order.data["delivery_date"] == depois.isoformat(), "voltou para o lote fechado, 60 sobre 42"


# ── Parte produzida, parte planejada: o lote em aberto ainda se remaneja ─────


def test_parte_produzida_e_parte_planejada_somam_e_o_que_cabe_reserva_das_duas(casa):
    casa(30, _amanha())
    casa(20, _amanha(), produzido=False)

    order = _vendido(lambda: casa.pdv(_pedido(casa, _amanha(), 45)))
    assert _reservado(order) == (Decimal("45"), Decimal("0"))
    assert _reservado(_vendido(lambda: _loja(_amanha(), 5))) == (Decimal("5"), Decimal("0"))


def test_parte_planejada_acima_dos_dois_pede_o_gerente_e_a_loja_recusa(casa, joyce):  # noqa: F811
    casa(30, _amanha())
    casa(20, _amanha(), produzido=False)
    payload = _pedido(casa, _amanha(), 60)
    review = _review(casa.operator, dict(payload))

    assert _resposta(lambda: _loja(_amanha(), 51)) == "insufficient_supply"
    assert _resposta(lambda: casa.pdv(dict(payload))) == "manager_approval_required"
    payload["manager_approval"] = _carimbo(joyce, casa.operator, review)
    order = _vendido(lambda: casa.pdv(payload))

    assert [(line["planned_qty"], line["unclaimed_qty"]) for line in review.preorder_over_plan] == [(50, 50)]
    assert _reservado(order) == (Decimal("50"), Decimal("10"))


# ── O que não muda ───────────────────────────────────────────────────────────


def test_venda_de_balcao_acima_do_que_o_sistema_ve_continua_valendo(casa):
    """Sem data nem horário, o pão está na mão do cliente: vende-se."""
    casa(42, _hoje())

    order = casa.pdv(_pedido(casa, None, 60))

    assert order.snapshot["items"][0]["qty"] == "60.000"


def test_o_balcao_de_hoje_vende_o_que_a_sacola_segura(casa):
    """Sacola aberta cede à retirada combinada de hoje; pedido não cede."""
    casa(42, _hoje())
    stock.hold(
        Decimal("20"), Product.objects.get(sku="CR"), target_date=_hoje(), reference="sessao-aberta",
        expires_at=timezone.now() + timedelta(minutes=30),
    )
    assert "ainda tem 52 para vender" in _aviso(casa, _hoje(), 90)

    _loja(_hoje(), 30)
    assert "ainda tem 22 para vender" in _aviso(casa, _hoje(), 90)


def test_item_sem_lote_nem_contagem_segue_sem_trava(casa):
    casa(42, _hoje())
    Product.objects.create(sku="TOTE", name="Tote", base_price_q=5000, is_published=True, is_sellable=True)

    ListingItem.objects.create(
        listing=Listing.objects.get(ref="pdv"), product=Product.objects.get(sku="TOTE"), price_q=5000,
    )
    payload = _pedido(casa, _hoje(), 9)
    payload["items"] = [{"sku": "TOTE", "name": "Tote", "qty": 9, "unit_price_q": 5000}]

    assert _resposta(lambda: casa.pdv(payload)) == "vendeu"


def test_o_reenvio_da_venda_que_levou_o_lote_devolve_o_mesmo_pedido(casa):
    casa(42, _amanha())
    payload = _pedido(casa, _amanha(), 42)

    assert casa.pdv(dict(payload)).ref == casa.pdv(dict(payload)).ref


def test_o_vendido_no_balcao_e_o_prometido_descontam_do_lote_produzido(casa):
    casa(42, _amanha())
    casa.pdv(_pedido(casa, _amanha(), 30))

    schedule = build_pos_schedule(delivery_date=_amanha().isoformat(), skus=["CR"])

    assert schedule["plan_by_sku"] == {"CR": {"planned_qty": 42, "unclaimed_qty": 12, "closed": True}}
    assert "CR" not in schedule["unplanned_skus"], "lote produzido não é data sem plano"


def test_pao_so_do_dia_fechado_na_vespera_tambem_fecha(casa):
    """Validade zero: o Stockman não ancora no lote que entrou na véspera, mas o teto é o mesmo.

    O que cabe fica como encomenda da data, dentro do que o lote tem; o que passa é
    recusado, e a segunda encomenda já conta a primeira.
    """
    Product.objects.filter(sku="CR").update(shelf_life_days=0)
    casa(42, _amanha())

    _vendido(lambda: casa.pdv(_pedido(casa, _amanha(), 30)))
    segunda = {**_pedido(casa, _amanha(), 13), "client_request_id": "enc-2"}

    assert "ainda tem 12 para vender" in _aviso(casa, _amanha(), 13)
    assert _resposta(lambda: casa.pdv(segunda)) == "preorder_over_closed_lot"
    assert _resposta(lambda: _loja(_amanha(), 13)) == "insufficient_supply"
