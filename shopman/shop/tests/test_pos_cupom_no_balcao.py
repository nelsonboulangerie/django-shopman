"""O cupom da loja vale no balcão, pelas mesmas portas e o mesmo motor (lote L5, 15/12).

Antes não havia onde o operador digitar o cupom: a venda aceitava promoção
automática e desconto manual com gerente, e o cliente com o cupom na mão ouvia
"aqui não dá". Decisão conservadora: o mesmo cupom, com as mesmas regras
(``cart.check_coupon`` e o ``DiscountModifier``); a promoção diz em que canais
vale. A recusa diz o motivo e o que fazer.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone
from shopman.orderman.models import Order

from shopman.shop.models import Channel, Coupon, Promotion
from shopman.shop.services import pos as pos_service
from shopman.shop.services.pos_intent import PosIntentError
from shopman.shop.tests.test_pos_cash_ledger import _Counter

pytestmark = pytest.mark.django_db


@pytest.fixture
def counter():
    return _Counter()


def _coupon(code: str, *, value=10, kind=Promotion.PERCENT, channels=None, **fields) -> Coupon:
    now = timezone.now()
    promo = Promotion.objects.create(
        ref=f"cupom-{code.lower()}",
        name=f"Cupom {code}",
        type=kind,
        value=value,
        valid_from=now - timedelta(days=1),
        valid_until=now + timedelta(days=1),
        **fields,
    )
    if channels is not None:
        promo.channels.set(channels)
    return Coupon.objects.create(code=code, promotion=promo, max_uses=0, is_active=True)


def _review(**overrides):
    payload = {
        "items": [{"sku": "PAO", "name": "Pão", "qty": 1, "unit_price_q": 1200}],
        "customer_name": "Cliente",
        "payment_method": "cash",
        **overrides,
    }
    return pos_service.review_sale(channel_ref="pdv", payload=payload, operator_username="marina")


def _reviewed(**overrides):
    """A revisão que tem de passar: recusa aqui é o defeito, dito na falha."""
    try:
        return _review(**overrides)
    except PosIntentError as exc:
        raise AssertionError(f"a revisão recusou o cupom: {exc.code} {exc.message}") from exc


def test_o_cupom_desconta_na_revisao_e_o_fechamento_cobra_o_mesmo_total(counter):
    _coupon("PAO10")

    review = _reviewed(coupon_code="pao10")

    assert review.total_q == 1080
    assert review.coupon == {"code": "PAO10", "discount_q": 120}
    assert review.discount_q == 0  # desconto do cupom não é desconto do operador: não pede gerente

    result = counter.close(client_request_id="cupom-1", coupon_code="PAO10", expected_total_q=review.total_q)

    order = Order.objects.get(ref=result.order_ref)
    assert order.total_q == 1080
    assert ((order.snapshot or {}).get("pricing") or {}).get("coupon", {}).get("discount_q") == 120


@pytest.mark.parametrize(
    ("make", "code", "reason"),
    [
        (lambda: Coupon.objects.all().delete(), "invalid_coupon", "não existe"),
        (lambda: Coupon.objects.filter(code="X").update(is_active=False), "invalid_coupon", "não existe"),
        (
            lambda: Promotion.objects.filter(ref="cupom-x").update(valid_until=timezone.now() - timedelta(hours=1)),
            "coupon_expired",
            "fora da validade",
        ),
        (
            lambda: Promotion.objects.get(ref="cupom-x").channels.set(
                [Channel.objects.create(ref="web", name="Web")]
            ),
            "coupon_wrong_channel",
            "não vale no balcão",
        ),
        (
            lambda: Promotion.objects.filter(ref="cupom-x").update(customer_segments=["staff"]),
            "coupon_not_eligible",
            "só para alguns clientes",
        ),
    ],
)
def test_a_recusa_do_cupom_diz_o_motivo_e_o_que_fazer(counter, make, code, reason):
    _coupon("X")
    make()

    with pytest.raises(PosIntentError) as review_refusal:
        _review(coupon_code="X")
    with pytest.raises(PosIntentError) as close_refusal:
        counter.close(client_request_id=f"cupom-{code}", coupon_code="X", expected_total_q=1200)

    for refusal in (review_refusal.value, close_refusal.value):
        assert refusal.code == code
        assert refusal.field == "coupon_code"
        assert reason in refusal.message and "X" in refusal.message
        assert refusal.recovery
    assert not Order.objects.exists()


def test_cupom_que_nao_desconta_avisa_por_que_e_nao_e_gasto(counter):
    _coupon("MIN50", min_order_q=5000)

    review = _reviewed(coupon_code="MIN50")

    assert review.total_q == 1200
    assert review.coupon == {"code": "MIN50", "discount_q": 0}
    warning = next(w for w in review.warnings if w["code"] == "coupon_no_discount")
    assert warning["field"] == "coupon_code"
    assert "R$ 38,00" in warning["message"] and "tire o cupom" in warning["message"]


def test_cupom_tirado_da_comanda_nao_volta_no_fechamento(counter):
    """A comanda salva com cupom guarda o código na sessão; tirado na tela, ele sai dela."""
    from shopman.backstage.models import POSTab
    from shopman.backstage.projections.pos import build_open_tab

    _coupon("PAO10")
    POSTab.objects.create(ref="00002001", label="2001")
    key = build_open_tab(pos_service.open_pos_tab(
        channel_ref="pdv", tab_ref="2001", actor="pos:marina", operator_username="marina",
    ))["tab_session_key"]
    tab = {"items": [{"line_id": "L-1", "sku": "PAO", "name": "Pão", "qty": 1, "unit_price_q": 1200}],
           "tab_ref": "2001", "tab_session_key": key, "payment_method": "cash"}
    pos_service.save_pos_tab(channel_ref="pdv", payload={**tab, "coupon_code": "PAO10"},
                             actor="pos:marina", operator_username="marina")

    sem_cupom = _reviewed(**tab)
    assert sem_cupom.total_q == 1200 and sem_cupom.coupon is None
    try:
        result = counter.close(client_request_id="cupom-tirado", expected_total_q=1200, **tab)
    except PosIntentError as exc:
        raise AssertionError(f"o fechamento sem o cupom recusou: {exc.code} {exc.message}") from exc
    assert Order.objects.get(ref=result.order_ref).total_q == 1200


def test_reenvio_da_venda_com_cupom_gasto_devolve_o_pedido(counter):
    coupon = _coupon("UMA")
    first = counter.close(client_request_id="cupom-reenvio", coupon_code="UMA")
    Coupon.objects.filter(pk=coupon.pk).update(max_uses=1, uses_count=1)
    try:
        again = counter.close(client_request_id="cupom-reenvio", coupon_code="UMA", expected_total_q=1080)
    except PosIntentError as exc:
        raise AssertionError(f"o reenvio recusou a venda já fechada: {exc.code}") from exc
    assert again.order_ref == first.order_ref and Order.objects.count() == 1


def test_cupom_que_perde_para_o_desconto_manual_avisa_que_nao_desconta(counter):
    _coupon("PAO10")
    item = {"sku": "PAO", "name": "Pão", "qty": 1, "unit_price_q": 1200,
            "discount": {"type": "percent", "value": 50, "reason": "cortesia"}}
    review = _reviewed(coupon_code="PAO10", items=[item])
    assert review.coupon == {"code": "PAO10", "discount_q": 0}
    assert any(w["code"] == "coupon_no_discount" for w in review.warnings)
