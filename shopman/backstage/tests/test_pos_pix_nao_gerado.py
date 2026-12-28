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
        topic=PAYMENT_TIMEOUT, payload__order_ref=order.ref, payload__reason="charge_not_created",
    )
    assert deadlines.count() == 1, "a reserva do Pix que não nasceu ficou sem prazo"
    directive = deadlines.get()
    deadline = datetime.fromisoformat(directive.payload["expires_at"])
    with patch("django.utils.timezone.now", return_value=deadline + timedelta(minutes=1)):
        PaymentTimeoutHandler().handle(message=directive, ctx={})
    order.refresh_from_db()


def test_pix_que_nao_nasce_diz_o_que_houve_e_o_que_fazer(close_counter):  # noqa: F811
    order, refusal = _close_without_pix(close_counter)

    assert refusal.code == "sale_charge_not_created"
    assert "Pix" in refusal.message and "não foi gerado" in refusal.message
    assert "Nada foi cobrado" in refusal.message
    assert "de novo" in refusal.recovery and "outra forma" in refusal.recovery
    assert refusal.as_dict()["order_ref"] == order.ref
    assert_waiting_for_payment(order)


def _retry(close_counter, **overrides):  # noqa: F811
    """O reenvio da mesma venda; a recusa vira valor, para o teste dizer o que veio."""
    try:
        return close_counter("pix", **overrides)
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


def test_gerar_de_novo_depois_do_prazo_diz_que_a_venda_caiu_e_manda_vender_de_novo(close_counter):  # noqa: F811
    """Cancelada pelo prazo, "não refaça a venda" deixava o cliente sem compra."""
    order, _ = _close_without_pix(close_counter)
    _run_deadline(order)

    again = _retry(close_counter)

    assert isinstance(again, PosCommittedSaleError)
    assert again.code == "sale_cancelled_uncharged"
    assert again.message == f"Venda {order.ref} cancelada: o Pix não foi pago. Nada foi cobrado."
    assert "Não refaça" not in again.recovery and "outra venda" in again.recovery


def test_venda_cancelada_que_ja_teve_dinheiro_nunca_diz_que_nada_foi_cobrado(close_counter):  # noqa: F811
    """Estornado, ou cobrado por outra forma: o dinheiro andou, e a frase não pode negar."""
    from shopman.payman.models import PaymentIntent

    order, _ = _close_without_pix(close_counter)
    _run_deadline(order)
    PaymentIntent.objects.create(
        ref="PI-ESTORNADO", order_ref=order.ref, method="card", amount_q=order.total_q, status="refunded",
    )

    again = _retry(close_counter)

    assert again.code == "sale_no_longer_settleable", again
    assert "Nada foi cobrado" not in again.message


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
    assert caught.value.code == "sale_charge_not_created"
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
    assert getattr(outcome, "code", None) == "sale_charge_not_created", f"fechou sem QR: {outcome}"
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
        first = _retry(close_counter, client_request_id="efi-qr-partial")
        assert getattr(first, "code", None) == "sale_charge_not_created", f"fechou sem QR: {first}"
        retry = _retry(close_counter, client_request_id="efi-qr-partial")

    assert not isinstance(retry, PosCommittedSaleError), f"o reenvio foi recusado: {retry.code}"
    assert retry[1].payment.get("copy_paste") or retry[1].payment.get("qr_code")
    assert calls == ["PUT", "GET", "GET"]
    assert PaymentService.get_by_order(first.order_ref).count() == 1


# ── A tentativa do Pix tem identidade e prazo de voo ─────────────────────────


class _ProcessDied(BaseException):
    """O processo que morre no meio da chamada: nada mais dele roda."""


def _gateway_with_a_second_request_in_flight(close_counter, answers):  # noqa: F811
    """O gateway real, mas, enquanto ele trabalha, o operador toca de novo: a resposta vai para ``answers``."""
    real = payment_mock.create_intent

    def gateway(**kwargs):
        outcome = _retry(close_counter)
        answers.append(getattr(outcome, "code", "liquidada"))
        return real(**kwargs)

    return patch.object(payment_mock, "create_intent", side_effect=gateway)


def test_reenvio_durante_gerar_de_novo_responde_em_consulta_sem_outra_chamada(close_counter):  # noqa: F811
    # A tentativa anterior terminou com ``error``; a nova está em voo. O ``error``
    # velho não pode liberar outra chamada ao gateway.
    _close_without_pix(close_counter)
    answers = []

    with _gateway_with_a_second_request_in_flight(close_counter, answers) as create:
        outcome = _retry(close_counter)

    assert answers == ["sale_payment_outcome_unknown"], f"o toque em voo deu {answers}"
    assert create.call_count == 1
    assert not isinstance(outcome, PosCommittedSaleError), f"o reenvio foi recusado: {outcome.code}"


def test_tentativa_que_morreu_em_voo_gera_de_novo_depois_do_prazo_uma_vez_so(close_counter):  # noqa: F811
    from django.utils import timezone
    from shopman.orderman.models import IdempotencyKey

    from shopman.shop.services.pos_sale_recovery import SCOPE

    with patch.object(payment_mock, "create_intent", side_effect=_ProcessDied()):
        with pytest.raises(_ProcessDied):
            close_counter("pix")
    order = Order.objects.get()
    context = IdempotencyKey.objects.get(scope=SCOPE, key=order.ref)
    long_ago = (timezone.now() - timedelta(hours=1)).isoformat()
    context.response_body = {**context.response_body, "gateway_started_at": long_ago}
    context.save(update_fields=["response_body"])
    answers = []

    with _gateway_with_a_second_request_in_flight(close_counter, answers) as create:
        outcome = _retry(close_counter)

    assert answers == ["sale_payment_outcome_unknown"], f"o toque em voo deu {answers}"
    assert create.call_count == 1
    assert not isinstance(outcome, PosCommittedSaleError), f"o reenvio foi recusado: {outcome.code}"
    assert outcome[1].payment.get("copy_paste") or outcome[1].payment.get("qr_code")


def test_pix_pago_pelo_webhook_com_a_tentativa_em_voo_e_liquidado(close_counter):  # noqa: F811
    # O processo morreu depois de a cobrança nascer, e o webhook confirmou o
    # pagamento: a venda é liquidada sem nova chamada, mesmo sem QR no pedido.
    from shopman.cashman.models import Entry
    from shopman.payman import PaymentService

    def charge_then_die(**kwargs):
        key = kwargs["metadata"]["idempotency_key"]
        PaymentService.create_intent(
            order_ref=kwargs["order_ref"], amount_q=kwargs["amount_q"], method="pix", gateway="mock",
            gateway_data={"idempotency_key": key}, idempotency_key=key,
            expires_at=datetime.now().astimezone() + timedelta(minutes=10),
        )
        raise _ProcessDied()

    with patch.object(payment_mock, "create_intent", side_effect=charge_then_die):
        with pytest.raises(_ProcessDied):
            close_counter("pix")
    order = Order.objects.get()
    intent = PaymentService.get_by_order(order.ref).get()
    PaymentService.authorize(intent.ref)
    PaymentService.capture(intent.ref)

    with patch.object(payment_mock, "create_intent", side_effect=AssertionError("não chama o gateway")):
        outcome = _retry(close_counter)

    assert not isinstance(outcome, PosCommittedSaleError), f"o pago foi recusado: {outcome.code}"
    assert Entry.objects.filter(kind=Entry.Kind.SALE, order_ref=order.ref).count() == 1


# ── O livro do turno, o prazo antes do gateway, a varredura e o handler ──────


def test_processo_que_morre_na_chamada_ao_gateway_deixa_o_prazo_do_estoque(close_counter):  # noqa: F811
    from shopman.shop.services import payment

    real = payment.initiate

    def initiate_then_die(order):
        real(order)
        raise _ProcessDied()

    with _gateway_down(), patch.object(payment, "initiate", side_effect=initiate_then_die):
        with pytest.raises(_ProcessDied):
            close_counter("pix")
    order = Order.objects.get()

    assert Directive.objects.filter(topic=PAYMENT_TIMEOUT, payload__order_ref=order.ref).exists(), (
        "o processo morreu e a reserva ficou sem prazo"
    )


def test_venda_so_pix_sem_qr_nao_entra_no_livro_do_turno(close_counter):  # noqa: F811
    from shopman.cashman.models import Entry
    from shopman.payman import PaymentService

    def charged_without_qr(**kwargs):
        key = kwargs["metadata"]["idempotency_key"]
        PaymentService.create_intent(
            order_ref=kwargs["order_ref"], amount_q=kwargs["amount_q"], method="pix", gateway="mock",
            gateway_data={"idempotency_key": key}, idempotency_key=key,
            expires_at=datetime.now().astimezone() + timedelta(minutes=10),
        )
        raise RuntimeError("QR fetch failed after PUT")

    with patch.object(payment_mock, "create_intent", side_effect=charged_without_qr):
        _retry(close_counter)
    order = Order.objects.get()

    assert not Entry.objects.filter(kind=Entry.Kind.SALE, order_ref=order.ref).exists(), (
        "a venda sem Pix entrou no livro do turno"
    )


def test_a_varredura_do_worker_rearma_o_prazo_perdido(close_counter):  # noqa: F811
    from io import StringIO

    from django.core.management import call_command

    order, _ = _close_without_pix(close_counter)
    Directive.objects.filter(topic=PAYMENT_TIMEOUT, payload__order_ref=order.ref).delete()

    call_command("maintenance_worker", "--once", stdout=StringIO())

    assert Directive.objects.filter(
        topic=PAYMENT_TIMEOUT, payload__order_ref=order.ref, status=Directive.Status.QUEUED,
    ).exists(), "a reserva sem prazo seguiu sem prazo depois da varredura"


def test_o_prazo_nao_cancela_com_cobranca_viva_no_payman(close_counter):  # noqa: F811
    # A cobrança nasceu no Payman e o ponteiro não chegou ao pedido: o cliente
    # ainda pode pagar até o ``expires_at`` dela. O prazo espera por ela.
    from django.utils import timezone
    from shopman.payman import PaymentService

    order, _ = _close_without_pix(close_counter)
    directive = Directive.objects.get(topic=PAYMENT_TIMEOUT, payload__order_ref=order.ref)
    later = datetime.fromisoformat(directive.payload["expires_at"]) + timedelta(minutes=30)
    PaymentService.create_intent(
        order_ref=order.ref, amount_q=order.total_q, method="pix", gateway="mock", expires_at=later,
    )

    _run_deadline(order)

    assert order.status == Order.Status.ACCEPTED, "cancelou a venda com a cobrança viva"
    directive.refresh_from_db()
    assert directive.status == Directive.Status.QUEUED
    assert abs((directive.available_at - later).total_seconds()) < 1
    assert timezone.now() < directive.available_at


def _paid_right_after_the_call(close_counter, *, close_shift=False):  # noqa: F811
    """A cobrança nasce sem QR, e o webhook a confirma logo depois da chamada (o caixa pode fechar junto)."""
    from shopman.payman import PaymentService

    from shopman.shop.services import pos_sale_recovery

    def charged_without_qr(**kwargs):
        key = kwargs["metadata"]["idempotency_key"]
        PaymentService.create_intent(
            order_ref=kwargs["order_ref"], amount_q=kwargs["amount_q"], method="pix", gateway="mock",
            gateway_data={"idempotency_key": key}, idempotency_key=key,
            expires_at=datetime.now().astimezone() + timedelta(minutes=10),
        )
        raise RuntimeError("QR fetch failed after PUT")

    real_finish = pos_sale_recovery._finish_attempt

    def finish_then_paid(order_ref, attempt_id):
        real_finish(order_ref, attempt_id)
        for intent in PaymentService.get_by_order(order_ref).filter(status="pending"):
            PaymentService.authorize(intent.ref)
            PaymentService.capture(intent.ref)
        if close_shift:
            from shopman.cashman import services as cash

            shift = Shift.objects.filter(status="open").get()
            cash.close_shift(shift, counted_q=0, actor=shift.opened_by)

    with patch.object(payment_mock, "create_intent", side_effect=charged_without_qr):
        with patch.object(pos_sale_recovery, "_finish_attempt", side_effect=finish_then_paid):
            return _retry(close_counter)


def test_pix_confirmado_logo_depois_da_chamada_entra_no_livro(close_counter):  # noqa: F811
    # O webhook confirma a cobrança sem QR entre a volta do gateway e o fim do
    # settle: a venda liquidada tem a linha do livro do turno.
    from shopman.cashman.models import Entry

    outcome = _paid_right_after_the_call(close_counter)
    order = Order.objects.get()

    assert not isinstance(outcome, PosCommittedSaleError), f"o pago foi recusado: {outcome.code}"
    assert Entry.objects.filter(kind=Entry.Kind.SALE, order_ref=order.ref).count() == 1


def test_pix_confirmado_com_o_caixa_fechado_no_meio_avisa_o_caixa_fechado(close_counter):  # noqa: F811
    outcome = _paid_right_after_the_call(close_counter, close_shift=True)

    assert getattr(outcome, "code", None) == "cash_shift_closed_mid_sale", f"veio {outcome}"


# ── A encomenda paga por Pix que não nasceu ──────────────────────────────────


def _close_order_without_pix(close_counter, request_id):  # noqa: F811
    from django.utils import timezone
    from shopman.guestman.models import Customer

    customer = Customer.objects.create(ref="ana-encomenda", first_name="Ana", phone="43999990000")
    with _gateway_down(), pytest.raises(PosCommittedSaleError) as caught:
        close_counter(
            "pix", client_request_id=request_id, sales_mode="order", customer_ref=customer.ref,
            delivery_date=timezone.localdate().isoformat(), fiscal_tax_id="",
        )
    assert caught.value.code == "sale_charge_not_created"
    return Order.objects.get(ref=caught.value.order_ref)


def _cancel_notices(order):
    return Directive.objects.filter(payload__order_ref=order.ref, payload__template="order_cancelled")


def test_encomenda_trocada_de_meio_no_balcao_nao_avisa_cancelamento_ao_cliente(close_counter, client):  # noqa: F811
    order = _close_order_without_pix(close_counter, "encomenda-outra-forma")

    response = _operator_client(client).post(f"/api/v1/backstage/pos/orders/{order.ref}/pay-another-way/")

    assert response.status_code == 200, response.content
    order.refresh_from_db()
    assert order.status == Order.Status.CANCELLED
    assert not _cancel_notices(order).exists(), "a troca de meio no balcão avisou cancelamento ao cliente"


def test_encomenda_cujo_prazo_vence_sem_gesto_do_balcao_avisa_o_cliente(close_counter):  # noqa: F811
    order = _close_order_without_pix(close_counter, "encomenda-prazo")

    _run_deadline(order)

    assert order.status == Order.Status.CANCELLED
    assert order.data["cancellation_reason"] == "payment_timeout"
    assert _cancel_notices(order).count() == 1, "o prazo vencido não avisou o cliente"


def test_gerar_de_novo_consulta_pelo_txid_a_cobranca_efi_cujo_put_estourou_o_tempo(
    close_counter, settings, tmp_path,  # noqa: F811
):
    # Trava (#5261, já valia no main): a cobrança fica em dúvida, e "Gerar o Pix de novo"
    # pergunta pelo MESMO txid antes de qualquer PUT: nenhuma cobrança irmã.
    from shopman.payman import PaymentService

    from shopman.shop.adapters import payment_efi

    certificate = tmp_path / "efi.pem"
    certificate.write_text("certificate-a")
    settings.SHOPMAN_PAYMENT_ADAPTERS = {"pix": "shopman.shop.adapters.payment_efi", "cash": None}
    settings.SHOPMAN_EFI = {"sandbox": True, "client_id": "client-a", "client_secret": "not-a-real-secret",
                            "certificate_path": str(certificate), "pix_key": "not-a-real-pix-key"}
    calls = []

    def remote(method, path, payload=None):
        calls.append((method, path))
        if method == "PUT":
            raise TimeoutError("PUT /v2/cob timeout")
        if path.startswith("/v2/cob/"):
            return {"status": "ATIVA", "loc": {"id": 31}, "location": "pix.example/31"}
        return {"qrcode": "copy-paste", "imagemQrcode": "qr-image"}

    with patch.object(payment_efi, "_request", side_effect=remote):
        first = _retry(close_counter, client_request_id="efi-put-timeout")
        assert getattr(first, "code", None) == "sale_charge_not_created", f"fechou sem QR: {first}"
        intent = PaymentService.get_by_order(first.order_ref).get()
        assert intent.status == "pending"
        retry = _retry(close_counter, client_request_id="efi-put-timeout")

    assert not isinstance(retry, PosCommittedSaleError), f"o reenvio foi recusado: {retry.code}"
    assert retry[1].payment.get("copy_paste") or retry[1].payment.get("qr_code")
    charge = calls[0][1]
    assert calls == [("PUT", charge), ("GET", charge), ("GET", "/v2/loc/31/qrcode")], f"veio {calls}"
    assert PaymentService.get_by_order(first.order_ref).get().ref == intent.ref


def test_pagamento_que_nao_nasce_no_pdv_avisa_o_operador_e_nao_o_cliente(close_counter):  # noqa: F811
    # O operador resolve na hora (gerar de novo, receber de outra forma): "Tente de novo
    # por aqui" ao cliente abriria uma segunda tentativa em paralelo (#5283).
    from shopman.backstage.models import OperatorAlert

    balcao, _ = _close_without_pix(close_counter)
    encomenda = _close_order_without_pix(close_counter, "encomenda-sem-aviso")

    for order in (balcao, encomenda):
        assert OperatorAlert.objects.filter(type="payment_failed", order_ref=order.ref).exists()
        assert not Directive.objects.filter(payload__order_ref=order.ref, payload__template="payment_failed").exists()
