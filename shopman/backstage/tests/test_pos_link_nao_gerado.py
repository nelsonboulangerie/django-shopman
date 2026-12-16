"""O link de pagamento do balcão que não nasceu: sem URL viva e sem confirmação, a venda nunca é liquidada.

A encomenda paga por link commita antes de o gateway responder. Se a sessão do
Stripe não nascia, a venda entrava no livro do turno sem cobrança, a tela dizia
"Pagamento criado" sem URL para mandar, e o estoque ficava preso sem prazo. Agora
vale a mesma régua do Pix sozinho: o artefato do link é a URL da cobrança viva no
Payman; sem ela, a recusa diz que o link não foi gerado, "Gerar de novo" retoma a
mesma cobrança, "Receber de outra forma" solta a venda, e o prazo nasce no claim.
"""

from datetime import timedelta
from unittest.mock import MagicMock, patch

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from shopman.cashman.models import Entry, Shift
from shopman.orderman.models import Directive, Order
from shopman.payman import PaymentService

from shopman.backstage.tests.test_pos_gateway_handoff_boundary import close_counter  # noqa: F401 (fixture)
from shopman.shop.adapters import payment_mock, payment_stripe
from shopman.shop.directives import PAYMENT_TIMEOUT
from shopman.shop.handlers.payment_timeout import PaymentTimeoutHandler
from shopman.shop.services.pos_intent import PosCommittedSaleError

pytestmark = pytest.mark.django_db(transaction=True)

URL = "https://checkout.stripe.com/c/pay/cs_test_link"


def _close_link(close_counter):  # noqa: F811
    """A encomenda paga por link; a recusa vira valor, para o teste dizer o que veio."""
    from django.utils import timezone
    from shopman.guestman.models import Customer

    Customer.objects.get_or_create(ref="ana-link", defaults={"first_name": "Ana", "phone": "43999990000"})
    try:
        return close_counter(
            "link", client_request_id="link-sem-url", sales_mode="order", customer_ref="ana-link",
            delivery_date=timezone.localdate().isoformat(), fiscal_tax_id="", customer_phone="43999990000",
        )
    except PosCommittedSaleError as exc:
        return exc


def _stripe(*outcomes):
    """O SDK do Stripe: cada ``Session.create`` responde o próximo desfecho (exceção ou sessão)."""
    sdk = MagicMock()
    sdk.checkout.Session.create.side_effect = list(outcomes)
    return patch.object(payment_stripe, "_get_stripe", return_value=sdk), sdk


def _session():
    return MagicMock(id="cs_test_link", url=URL, payment_intent=None)


def _deadline(order):
    return Directive.objects.filter(
        topic=PAYMENT_TIMEOUT, payload__order_ref=order.ref, payload__reason="charge_not_created",
    )


def test_link_sem_url_nao_e_liquidado_e_gerar_de_novo_retoma_a_mesma_cobranca(close_counter, settings):  # noqa: F811
    settings.SHOPMAN_PAYMENT_ADAPTERS = {**settings.SHOPMAN_PAYMENT_ADAPTERS, "link": "shopman.shop.adapters.payment_stripe"}
    patcher, _ = _stripe(RuntimeError("Stripe fora do ar"))
    with patcher:
        refusal = _close_link(close_counter)

    assert isinstance(refusal, PosCommittedSaleError), "a venda sem link foi dada como liquidada"
    assert refusal.code == "sale_charge_not_created", f"veio {refusal.code}"
    assert "link" in refusal.message and "Nada foi cobrado" in refusal.message
    assert refusal.recovery == "Gere o link de novo ou cancele a encomenda. Não refaça a venda.", refusal.recovery
    order = Order.objects.get(ref=refusal.order_ref)
    assert not Entry.objects.filter(kind=Entry.Kind.SALE, order_ref=order.ref).exists(), "a venda sem link entrou no livro"
    assert _deadline(order).count() == 1, "a reserva do link que não nasceu ficou sem prazo"
    first = PaymentService.get_by_order(order.ref).get()

    patcher, sdk = _stripe(_session())
    with patcher:
        again = _close_link(close_counter)

    assert not isinstance(again, PosCommittedSaleError), f"o reenvio foi recusado: {again.code}"
    assert again[1].payment["checkout_url"] == URL
    assert PaymentService.get_by_order(order.ref).get().ref == first.ref
    assert sdk.checkout.Session.create.call_args.kwargs["idempotency_key"] == first.idempotency_key
    assert Entry.objects.filter(kind=Entry.Kind.SALE, order_ref=order.ref).exists()


def _gateway_down():
    return patch.object(payment_mock, "create_intent", side_effect=RuntimeError("gateway fora do ar"))


def test_o_prazo_que_vence_com_o_link_em_voo_espera_a_tentativa(close_counter):  # noqa: F811
    with _gateway_down():
        refusal = _close_link(close_counter)
    order = Order.objects.get(ref=refusal.order_ref)
    assert _deadline(order).count() == 1, "a reserva do link que não nasceu ficou sem prazo"
    hold = _deadline(order).get()
    clock = [hold.available_at - timedelta(seconds=10)]
    real = payment_mock.create_intent

    def handler_runs_mid_flight(**kwargs):
        # "Gerar de novo" tocado 10 s antes do prazo; o prazo vence com a chamada em voo.
        clock[0] = hold.available_at + timedelta(seconds=5)
        PaymentTimeoutHandler().handle(message=hold, ctx={})
        return real(**kwargs)

    with (
        patch("django.utils.timezone.now", side_effect=lambda: clock[0]),
        patch.object(payment_mock, "create_intent", side_effect=handler_runs_mid_flight),
    ):
        again = _close_link(close_counter)

    order.refresh_from_db()
    assert order.status != Order.Status.CANCELLED, "o prazo cancelou a venda com a tentativa em voo"
    assert not isinstance(again, PosCommittedSaleError), f"o reenvio foi recusado: {again.code}"
    assert again[1].payment.get("checkout_url")
    hold.refresh_from_db()
    assert hold.status == Directive.Status.QUEUED and hold.available_at > clock[0]


def test_link_que_nasce_para_venda_ja_cancelada_morre_sem_aviso(close_counter):  # noqa: F811
    from shopman.shop.services.cancellation import cancel

    with _gateway_down():
        refusal = _close_link(close_counter)
    order = Order.objects.get(ref=refusal.order_ref)
    real = payment_mock.create_intent

    def cancelled_mid_flight(**kwargs):
        cancel(Order.objects.get(ref=order.ref), reason="payment_timeout", actor="payment.timeout")
        return real(**kwargs)

    with patch.object(payment_mock, "create_intent", side_effect=cancelled_mid_flight):
        again = _close_link(close_counter)

    assert isinstance(again, PosCommittedSaleError) and again.code == "sale_no_longer_settleable", again
    assert not Directive.objects.filter(
        payload__order_ref=order.ref, payload__template="payment_link_sent",
    ).exists(), "o link de um pedido cancelado foi mandado ao cliente"
    assert PaymentService.get_by_order(order.ref).get().status == "cancelled"
    assert not Entry.objects.filter(kind=Entry.Kind.SALE, order_ref=order.ref).exists()


def test_a_varredura_rearma_o_prazo_do_link_que_nao_nasceu(close_counter):  # noqa: F811
    from shopman.shop.services.pos_sale_recovery import rearm_charge_deadlines

    with _gateway_down():
        refusal = _close_link(close_counter)
    order = Order.objects.get(ref=refusal.order_ref)
    Directive.objects.filter(topic=PAYMENT_TIMEOUT, payload__order_ref=order.ref).delete()

    assert rearm_charge_deadlines() == 1, "a reserva do link sem prazo seguiu sem prazo depois da varredura"
    assert _deadline(order).filter(status=Directive.Status.QUEUED).exists()


def test_receber_de_outra_forma_solta_a_encomenda_cujo_link_nao_nasceu(close_counter, client):  # noqa: F811
    with _gateway_down():
        refusal = _close_link(close_counter)
    user = get_user_model().objects.create_user(username="pos-link", password="x", is_staff=True)
    user.user_permissions.add(
        Permission.objects.get(content_type=ContentType.objects.get_for_model(Shift), codename="operate_pos"),
    )
    client.force_login(user)

    response = client.post(f"/api/v1/backstage/pos/orders/{refusal.order_ref}/pay-another-way/")

    assert response.status_code == 200, response.content
    assert Order.objects.get(ref=refusal.order_ref).status == Order.Status.CANCELLED


def test_receber_de_outra_forma_solta_a_encomenda_cujo_link_venceu(close_counter, client):  # noqa: F811
    from django.utils import timezone
    from shopman.payman.models import PaymentIntent

    order, result = _close_link(close_counter)
    assert result.payment.get("checkout_url")
    PaymentIntent.objects.filter(order_ref=order.ref).update(expires_at=timezone.now() - timedelta(minutes=1))
    user = get_user_model().objects.create_user(username="pos-link-venceu", password="x", is_staff=True)
    user.user_permissions.add(
        Permission.objects.get(content_type=ContentType.objects.get_for_model(Shift), codename="operate_pos"),
    )
    client.force_login(user)

    response = client.post(f"/api/v1/backstage/pos/orders/{order.ref}/pay-another-way/")

    assert response.status_code == 200, response.content
