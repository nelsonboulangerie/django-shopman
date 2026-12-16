"""O caixa não mostra texto interno na tela (DEV-2026-1251, parte fora do Core da #4787).

Dois restos:

- Abrir a gaveta que outro dispositivo abriu no mesmo instante recusava com
  "Terminal POS já possui turno aberto." e mandava "usar o operador correto" ou
  "selecionar outro terminal": frases da custódia por pessoa, que não existe mais.
  Com a custódia na gaveta, abrir é idempotente: a corrida devolve o turno aberto,
  como o reenvio.
- A venda que chega depois do fechamento dizia "depois do fechamento do turno 42":
  o número do turno é do log, não do operador nem do gerente.
"""

from __future__ import annotations

from unittest import mock

import pytest
from django.contrib.auth import get_user_model
from shopman.cashman import services as cash
from shopman.cashman.models import Terminal
from shopman.orderman.models import Order

from shopman.backstage.services.exceptions import POSError
from shopman.backstage.services.pos import open_cash_shift
from shopman.shop.models import Channel, Shop
from shopman.shop.services import pos as pos_service
from shopman.shop.services.pos_intent import PosIntentError

pytestmark = pytest.mark.django_db


@pytest.fixture
def loja():
    Shop.objects.create(name="Test Shop", brand_name="Test")
    Channel.objects.create(
        ref="pdv",
        name="PDV",
        is_active=True,
        config={
            "confirmation": {"mode": "immediate"},
            "payment": {"method": "cash", "timing": "external"},
            "stock": {"check_on_commit": False},
        },
    )
    return get_user_model().objects.create_user(username="marina", password="x")


def test_abrir_a_gaveta_que_outro_dispositivo_abriu_no_mesmo_instante_devolve_o_turno_dela(loja):
    outro = get_user_model().objects.create_user(username="joyce", password="x")
    aberto = cash.open_shift(operator=outro, terminal=Terminal.default(), float_q=5000)
    real = cash.open_shift_for_terminal
    # A conferência de antes não viu o turno do outro dispositivo (ainda não estava
    # commitado); a constraint do Cashman é quem decide a corrida.
    primeira = {"vista": False}

    def ainda_nao_via(terminal):
        if not primeira["vista"]:
            primeira["vista"] = True
            return None
        return real(terminal)

    with mock.patch.object(cash, "open_shift_for_terminal", side_effect=ainda_nao_via):
        try:
            turno = open_cash_shift(operator=loja, opening_amount_raw="50,00", terminal_ref="pdv-main")
        except POSError as exc:
            raise AssertionError(f"a gaveta aberta virou recusa: {exc}") from exc

    assert turno.pk == aberto.pk


def test_venda_depois_do_fechamento_nao_mostra_o_numero_do_turno(loja):
    from shopman.offerman.models import Product

    Product.objects.create(sku="PAO", name="Pão", base_price_q=1200, is_published=True, is_sellable=True)
    shift = cash.open_shift(operator=loja, float_q=10000)
    payload = {
        "items": [{"sku": "PAO", "name": "Pão", "qty": 1, "unit_price_q": 1200}],
        "customer_name": "Cliente",
        "payment_method": "cash",
        "client_request_id": "depois-do-fechamento",
        "cash_shift_id": shift.pk,
        "tendered_q": 1200,
    }
    payload["expected_total_q"] = pos_service.review_sale(
        channel_ref="pdv", payload=payload, operator_username="marina"
    ).total_q
    order_ref = pos_service.close_sale(
        channel_ref="pdv", payload=payload, actor="pos:marina", operator_username="marina"
    ).order_ref
    cash.close_shift(shift, counted_q=11200, actor=loja)

    with pytest.raises(PosIntentError) as exc:
        pos_service._settle_after_shift_closed(
            Order.objects.get(ref=order_ref), shift=shift, operator=loja, resettle=False
        )

    assert f"turno {shift.pk}" not in exc.value.message
    assert order_ref in exc.value.message
    assert "Confira a gaveta" in exc.value.message


@pytest.mark.django_db(transaction=True)
def test_retomar_venda_cujo_caixa_fechou_nao_mostra_o_numero_do_turno(settings):
    from shopman.shop.services.pos_intent import PosCommittedSaleError
    from shopman.shop.tests.test_pos_cash_ledger import _Counter

    settings.SHOPMAN_PAYMENT_ADAPTERS = {"pix": "shopman.shop.adapters.payment_mock", "cash": None}
    counter = _Counter()
    with mock.patch.object(pos_service, "_record_sale", side_effect=RuntimeError("livro fora do ar")):
        with pytest.raises(PosCommittedSaleError):
            counter.close(client_request_id="caixa-fechou")
    cash.close_shift(counter.shift, counted_q=10000, actor=counter.operator)
    novo = cash.open_shift(operator=counter.operator, terminal=counter.shift.terminal, float_q=0)

    with pytest.raises(PosCommittedSaleError) as exc:
        counter.close(client_request_id="caixa-fechou", shift=novo)

    assert exc.value.code == "cash_shift_closed_mid_sale"
    assert f"turno original {counter.shift.pk}" not in exc.value.message
    assert "já fechou" in exc.value.message
