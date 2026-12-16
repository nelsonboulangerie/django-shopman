"""O Pix sozinho do balcão que a Efí não gerou: o operador sabe na hora e tem saída.

A venda de Pix sozinho commita antes de o gateway responder. Se o Pix não nascia,
o pedido ficava aceito segurando o estoque, sem cobrança e sem prazo, e a tela
travava em "resultado não confirmado": a única saída era o gerente cancelar.
Agora a recusa diz que o Pix não foi gerado e que nada foi cobrado; "Gerar o Pix de
novo" (o reenvio da mesma venda) tenta na mesma cobrança; "Receber de outra forma"
solta a venda e o estoque; e, sem ninguém tocar em nada, o prazo do Pix solta tudo.
"""

from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from shopman.cashman.models import Shift
from shopman.orderman.models import Directive, Order
from shopman.stockman import HoldStatus
from shopman.stockman.models import Quant

from shopman.backstage.tests.test_pos_committed_sale_recovery import counter  # noqa: F401 (fixture)
from shopman.backstage.tests.test_pos_gateway_handoff_boundary import (  # noqa: F401 (fixture)
    assert_waiting_for_payment,
    close_counter,
)
from shopman.backstage.tests.test_pos_link_sale_expiry_integration import _hold_rows
from shopman.shop.adapters import payment_mock
from shopman.shop.directives import PAYMENT_TIMEOUT
from shopman.shop.handlers.payment_timeout import PaymentTimeoutHandler
from shopman.shop.services.pos_intent import PosCommittedSaleError

pytestmark = pytest.mark.django_db(transaction=True)


def _gateway_down():
    return patch.object(payment_mock, "create_intent", side_effect=RuntimeError("gateway fora do ar"))


def _close_without_pix(close_counter):  # noqa: F811
    with _gateway_down(), pytest.raises(PosCommittedSaleError) as caught:
        close_counter("pix")
    return Order.objects.get(ref=caught.value.order_ref), caught.value


def _run_deadline(order):
    deadlines = Directive.objects.filter(
        topic=PAYMENT_TIMEOUT, payload__order_ref=order.ref, payload__reason="pix_not_created",
    )
    assert deadlines.count() == 1, "a reserva do Pix que não nasceu ficou sem prazo"
    directive = deadlines.get()
    deadline = datetime.fromisoformat(directive.payload["expires_at"])
    with patch("django.utils.timezone.now", return_value=deadline + timedelta(minutes=1)):
        PaymentTimeoutHandler().handle(message=directive, ctx={})
    order.refresh_from_db()


def test_pix_que_nao_nasce_diz_o_que_houve_e_o_que_fazer(close_counter):  # noqa: F811
    order, refusal = _close_without_pix(close_counter)

    assert refusal.code == "sale_pix_not_created"
    assert "Pix" in refusal.message and "não foi gerado" in refusal.message
    assert "Nada foi cobrado" in refusal.message
    assert "de novo" in refusal.recovery and "outra forma" in refusal.recovery
    assert refusal.as_dict()["order_ref"] == order.ref
    assert_waiting_for_payment(order)


def _retry(close_counter):  # noqa: F811
    """O reenvio da mesma venda; a recusa vira valor, para o teste dizer o que veio."""
    try:
        return close_counter("pix")
    except PosCommittedSaleError as exc:
        return exc


def test_gerar_de_novo_e_o_reenvio_da_mesma_venda_e_nasce_o_pix(close_counter):  # noqa: F811
    order, _ = _close_without_pix(close_counter)

    outcome = _retry(close_counter)

    assert not isinstance(outcome, PosCommittedSaleError), f"o reenvio foi recusado: {outcome.code}"
    again, result = outcome

    assert again.ref == order.ref
    assert result.payment["status"] == "pending"
    assert result.payment.get("copy_paste") or result.payment.get("qr_code")
    assert Order.objects.count() == 1


def test_sem_ninguem_tocar_o_prazo_do_pix_solta_a_venda_e_o_estoque(close_counter):  # noqa: F811
    order, _ = _close_without_pix(close_counter)

    _run_deadline(order)

    assert order.status == Order.Status.CANCELLED
    assert all(hold.status == HoldStatus.RELEASED for hold in _hold_rows(order))
    assert Quant.objects.get(sku="BREAD")._quantity == Decimal("10")


def test_o_prazo_do_pix_que_nao_nasceu_nao_derruba_o_pix_gerado_depois(close_counter):  # noqa: F811
    order, _ = _close_without_pix(close_counter)
    assert not isinstance(_retry(close_counter), PosCommittedSaleError)

    _run_deadline(order)

    assert order.status == Order.Status.ACCEPTED


def _operator_client(client):
    user = get_user_model().objects.create_user(username="pos-pix", password="x", is_staff=True)
    user.user_permissions.add(
        Permission.objects.get(content_type=ContentType.objects.get_for_model(Shift), codename="operate_pos"),
    )
    client.force_login(user)
    return client


def test_receber_de_outra_forma_solta_a_venda_que_nada_cobrou(close_counter, client):  # noqa: F811
    order, _ = _close_without_pix(close_counter)

    response = _operator_client(client).post(f"/api/v1/backstage/pos/orders/{order.ref}/pay-another-way/")

    assert response.status_code == 200, response.content
    order.refresh_from_db()
    assert order.status == Order.Status.CANCELLED
    assert all(hold.status == HoldStatus.RELEASED for hold in _hold_rows(order))
    assert Quant.objects.get(sku="BREAD")._quantity == Decimal("10")


def test_receber_de_outra_forma_recusa_o_pix_que_o_cliente_ja_tem(close_counter, client):  # noqa: F811
    order, result = close_counter("pix")
    assert result.payment.get("copy_paste") or result.payment.get("qr_code")

    response = _operator_client(client).post(f"/api/v1/backstage/pos/orders/{order.ref}/pay-another-way/")

    assert response.status_code == 409, response.content
    body = response.json()
    assert body["detail"]
    assert body["error"]["recovery"]
    order.refresh_from_db()
    assert order.status == Order.Status.ACCEPTED


def test_reenvio_com_o_gateway_ainda_em_voo_nao_comeca_outra_cobranca(counter):  # noqa: F811
    # Só a tentativa que TERMINOU sem o Pix libera o gerar de novo. A que está em
    # voo (contexto em ``gateway_started``, chave da cobrança gravada) responde
    # "em consulta" e não chama o gateway de novo.
    from shopman.orderman.models import IdempotencyKey

    from shopman.shop.services import pos
    from shopman.shop.services.pos_sale_recovery import SCOPE

    with patch.object(pos, "_mark_tab_committed", side_effect=RuntimeError("process interrupted")):
        with pytest.raises(PosCommittedSaleError):
            counter.close(client_request_id="in-flight", payment_method="pix")
    order = Order.objects.get()
    context = IdempotencyKey.objects.get(scope=SCOPE, key=order.ref)
    context.response_body = {**context.response_body, "state": "gateway_started"}
    context.save(update_fields=["response_body"])
    data = dict(order.data or {})
    data["payment"] = {**(data.get("payment") or {}), "idempotency_key": f"order-payment:{order.ref}:pix:200:g0"}
    order.data = data
    order.save(update_fields=["data", "updated_at"])

    with patch.object(payment_mock, "create_intent", wraps=payment_mock.create_intent) as create:
        with pytest.raises(PosCommittedSaleError) as replay:
            counter.close(client_request_id="in-flight", payment_method="pix")
    assert replay.value.code == "sale_payment_outcome_unknown"
    create.assert_not_called()


def test_prazo_do_pix_nao_gerado_na_encomenda_e_o_do_qr_da_encomenda(settings):
    # Na encomenda do PDV o QR vale pelo prazo do link (o cliente paga de longe);
    # a reserva do Pix que não nasceu segue o mesmo relógio, não o do balcão.
    from django.utils import timezone

    from shopman.shop.services import pos_sale_recovery
    from shopman.shop.tests.test_pix_de_encomenda_prazo_do_link import MOCK_ADAPTERS, _pix_order, _setup

    settings.SHOPMAN_PAYMENT_ADAPTERS = MOCK_ADAPTERS
    _setup(pix_minutes=10, link_minutes=120)
    order = _pix_order(
        "PDV-PIX-NAO-GERADO",
        delivery_date=(timezone.localdate() + timedelta(days=7)).isoformat(),
    )
    pos_sale_recovery.hold_until_pix_deadline(order)
    directive = Directive.objects.get(topic=PAYMENT_TIMEOUT, payload__order_ref=order.ref)
    assert directive.available_at - timezone.now() > timedelta(minutes=110)


def _charge_on_commit():
    from shopman.shop.models import Channel

    channel = Channel.objects.get(ref="pdv")
    config = dict(channel.config or {})
    config["payment"] = {**(config.get("payment") or {}), "timing": "post_commit"}
    channel.config = config
    channel.save(update_fields=["config"])


def test_pix_que_falhou_na_cobranca_do_commit_tambem_diz_que_nao_foi_gerado(counter):  # noqa: F811
    # Canal que cobra no commit (``payment.timing``): a cobrança falhou antes da
    # liquidação começar, e a resposta é a mesma do Pix que não nasceu, com prazo.
    _charge_on_commit()
    with _gateway_down():
        with pytest.raises(PosCommittedSaleError) as caught:
            counter.close(client_request_id="post-commit-pix", payment_method="pix")
    assert caught.value.code == "sale_pix_not_created"
    order = Order.objects.get()
    assert Directive.objects.filter(topic=PAYMENT_TIMEOUT, payload__order_ref=order.ref).count() == 1


def test_cobranca_que_nasceu_sem_qr_no_commit_diz_que_o_pix_nao_foi_gerado(close_counter):  # noqa: F811
    # A cobrança ficou gravada, mas o QR não veio: o cliente não tem como pagar.
    from shopman.payman import PaymentService

    def persisted_without_qr(**kwargs):
        key = kwargs["metadata"]["idempotency_key"]
        PaymentService.create_intent(
            order_ref=kwargs["order_ref"], amount_q=kwargs["amount_q"], method="pix", gateway="mock",
            gateway_data={"idempotency_key": key}, idempotency_key=key,
            expires_at=datetime.now().astimezone() + timedelta(minutes=10),
        )
        raise RuntimeError("QR fetch failed after PUT")

    _charge_on_commit()
    with patch.object(payment_mock, "create_intent", side_effect=persisted_without_qr):
        outcome = _retry(close_counter)
    assert getattr(outcome, "code", None) == "sale_pix_not_created", f"fechou sem QR: {outcome}"
    assert not Order.objects.get().data["payment"].get("copy_paste")


def test_gerar_de_novo_busca_o_qr_da_cobranca_efi_que_ficou_sem_qr(close_counter, settings, tmp_path):  # noqa: F811
    # O PUT da Efí passou e o GET do QR caiu: gerar de novo retoma a MESMA cobrança
    # pelo loc gravado, sem outro PUT, e o QR aparece.
    from shopman.payman import PaymentService

    from shopman.shop.adapters import payment_efi

    certificate = tmp_path / "efi.pem"
    certificate.write_text("certificate-a")
    settings.SHOPMAN_PAYMENT_ADAPTERS = {"pix": "shopman.shop.adapters.payment_efi", "cash": None}
    settings.SHOPMAN_EFI = {
        "sandbox": True, "client_id": "client-a", "client_secret": "not-a-real-secret",
        "certificate_path": str(certificate), "pix_key": "not-a-real-pix-key",
    }
    calls = []

    def remote(method, path, payload=None):
        calls.append(method)
        if len(calls) == 1:
            return {"loc": {"id": 23}, "location": "pix.example/23"}
        if len(calls) == 2:
            raise TimeoutError("QR fetch timeout")
        return {"qrcode": "copy-paste", "imagemQrcode": "qr-image"}

    with patch.object(payment_efi, "_request", side_effect=remote):
        with pytest.raises(PosCommittedSaleError) as caught:
            close_counter("pix", client_request_id="efi-qr-partial")
        assert caught.value.code == "sale_pix_not_created"
        _, retry = close_counter("pix", client_request_id="efi-qr-partial")

    assert retry.payment.get("copy_paste") or retry.payment.get("qr_code")
    assert calls == ["PUT", "GET", "GET"]
    assert PaymentService.get_by_order(caught.value.order_ref).count() == 1
