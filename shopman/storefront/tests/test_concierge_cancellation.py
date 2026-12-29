"""Cancelamento pela Concierge, conforme a etapa (dono, 03/10/2026).

A Concierge cancela sozinha exatamente quando o próprio cliente poderia cancelar
pelo site (``customer_orders.can_cancel``: antes do preparo, pago ou não), pelo
mesmo serviço, depois de um "sim".
Fora disso, a regra da casa R4: a equipe. O pedido registra quem cancelou e por quê.

Depois do corte O7 (D-045) o turno é só o motor: a pergunta "Cancelo o pedido X?" e o "sim" são
do motor (``cancel_order``), e o efeito é o executor ``cancellation._execute`` (``effect_site``).
Aqui se prova o executor, com a conversa no turno (a posse conferida no efeito).
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.utils import timezone
from shopman.orderman.models import Order
from shopman.payman import PaymentService

from shopman.shop.models import Conversation, ConversationMessage
from shopman.storefront.concierge import cancellation, tools
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401  (fixtures)
    _accept_review,
    _claim_conversation,
    _create_inbound,
    _pickup_ready,
    conversation,
    ctx,
    customer,
    outbox,
    surface,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def placed(ctx, django_capture_on_commit_callbacks):  # noqa: F811
    """Um pedido da cliente pelo WhatsApp, recém-registrado (Pix pendente)."""
    review = _pickup_ready(ctx)
    _accept_review(ctx, review)
    with django_capture_on_commit_callbacks(execute=True):
        result = tools.place_order(ctx, review["quote_token"], "pix", "")
    assert result["ok"], result
    # O que veio antes fica consumido: o turno de agora começa na próxima fala.
    ConversationMessage.objects.filter(
        conversation=ctx.conversation, kind=ConversationMessage.Kind.INBOUND
    ).update(consumed_by=1)
    Conversation.objects.filter(pk=ctx.conversation.pk).update(claim_until=None, session_key="")
    return Order.objects.get(ref=result["order_ref"])


def _cancel(conversation, request: str, django_capture_on_commit_callbacks, *, order_ref: str):  # noqa: F811
    """O efeito do motor (``effect_site._cancel_order``): o executor, com a conversa no turno."""
    _create_inbound(conversation, request, f"cancel-{ConversationMessage.objects.count()}-{timezone.now().timestamp()}")
    claimed = _claim_conversation(conversation)
    with django_capture_on_commit_callbacks(execute=True):
        return cancellation._execute(claimed, {"order_ref": order_ref, "request": request})


def test_within_the_window_she_cancels(placed, conversation, django_capture_on_commit_callbacks):  # noqa: F811
    done = _cancel(conversation, "Quero cancelar meu pedido", django_capture_on_commit_callbacks, order_ref=placed.ref)

    assert done.code == "cancelled" and done.order_ref == placed.ref
    placed.refresh_from_db()
    assert placed.status == "cancelled"
    assert placed.data["cancelled_by"] == "concierge"
    assert placed.data["cancellation_reason"] == "customer_requested"
    # O que a resposta diz do pagamento é lido do sistema depois do cancelamento
    # (aqui o lifecycle roda no fim do bloco de teste; em produção, no commit).
    assert done.text.startswith(f"Pronto, cancelei o pedido {placed.ref}, como você pediu. ")
    assert "nada foi cobrado" in done.text.lower()
    from shopman.shop.services import payment

    assert payment.get_payment_status(placed) == "cancelled"
    event = placed.events.get(type="concierge_cancelled")
    assert event.actor == "concierge"
    assert event.payload["note"] == 'Cancelado pela Concierge a pedido do cliente: "Quero cancelar meu pedido"'
    # A transição também carrega o ator, e o Gestor lê o rótulo em português.
    assert placed.events.filter(type="status_changed", actor="concierge").exists()
    from shopman.backstage.projections.order_queue import _build_timeline

    assert "Cancelado pela Concierge a pedido do cliente" in [row.label for row in _build_timeline(placed)]
    note = conversation.messages.get(kind=ConversationMessage.Kind.NOTE)
    assert placed.ref in note.text


def test_out_of_the_window_is_refused_and_the_order_stays(placed, conversation, django_capture_on_commit_callbacks):  # noqa: F811
    # Aceito e em preparo: o cliente já não cancela pelo site, então a Concierge também não (R4: a equipe).
    placed.transition_status("accepted", actor="test")
    placed.transition_status("preparing", actor="test")

    result = _cancel(conversation, "sim", django_capture_on_commit_callbacks, order_ref=placed.ref)

    assert result.code == "refused"
    placed.refresh_from_db()
    assert placed.status == "preparing"
    assert not placed.events.filter(type="concierge_cancelled").exists()


def test_paid_order_before_preparation_is_cancelled_and_refunded(placed, conversation, django_capture_on_commit_callbacks):  # noqa: F811
    # Regra do dono (06/11/2026): antes do preparo, pago ou não, cancela e devolve.
    # A Concierge segue a mesma régua do site.
    from shopman.shop.services import payment

    with django_capture_on_commit_callbacks(execute=True):
        assert payment.mock_confirm(placed)
    placed.refresh_from_db()
    assert placed.status in {"new", "accepted"}

    done = _cancel(conversation, "Quero cancelar meu pedido", django_capture_on_commit_callbacks, order_ref=placed.ref)

    assert done.code == "cancelled"
    placed.refresh_from_db()
    assert placed.status == "cancelled"
    assert "estorn" in done.text


@pytest.mark.parametrize("card_created", [True, False])
@pytest.mark.parametrize("paid", [True, False])
def test_unread_payment_never_says_nothing_was_charged(
    placed, conversation, django_capture_on_commit_callbacks, paid, card_created,  # noqa: F811
):
    """Sem leitura do que entrou, a resposta não fala de cobrança, e só promete a equipe com o cartão criado (#6466)."""
    from shopman.backstage.models import OperatorAlert
    from shopman.shop.adapters import alert as alert_adapter
    from shopman.shop.services import payment

    if paid:
        with django_capture_on_commit_callbacks(execute=True):
            assert payment.mock_confirm(placed)
    broken = {} if card_created else {"side_effect": RuntimeError("sem cartão")}
    with patch.object(PaymentService, "captured_total", side_effect=RuntimeError("Payman mudo")), \
            patch.object(alert_adapter, "create", wraps=alert_adapter.create, **broken):
        done = _cancel(conversation, "Quero cancelar meu pedido", django_capture_on_commit_callbacks, order_ref=placed.ref)

    said = "Não consegui conferir o pagamento agora" + ("; a equipe confere e te avisa aqui." if card_created else ".")
    assert done.text == f"Pronto, cancelei o pedido {placed.ref}, como você pediu. {said}"
    cards = OperatorAlert.objects.filter(type="concierge_effect_unconfirmed", order_ref=placed.ref)
    assert [bool(card.respond_by) and "ler o pagamento" in card.message for card in cards] == [True] * card_created


def test_a_pix_paid_on_an_older_code_is_money_of_the_order(placed, conversation, django_capture_on_commit_callbacks):  # noqa: F811
    older = PaymentService.create_intent(placed.ref, placed.total_q, "pix", gateway="mock", gateway_id="gw-antigo")
    PaymentService.authorize(older.ref)
    PaymentService.capture(older.ref)

    done = _cancel(conversation, "Quero cancelar meu pedido", django_capture_on_commit_callbacks, order_ref=placed.ref)

    assert "nada foi cobrado" not in done.text.lower() and "estorn" in done.text


def test_someone_elses_order_is_never_cancelled(placed, conversation, django_capture_on_commit_callbacks):  # noqa: F811
    # O pedido é de outra pessoa (outro cliente, outro telefone); a fala cita o número dele.
    data = dict(placed.data)
    data["customer_ref"] = "OUTRA-PESSOA"
    data["customer"] = {"name": "Outra", "phone": "+5543999990000", "ref": "OUTRA-PESSOA"}
    Order.objects.filter(pk=placed.pk).update(data=data, handle_ref="+5543999990000")

    result = _cancel(conversation, f"Cancela o pedido {placed.ref}", django_capture_on_commit_callbacks,
                     order_ref=placed.ref)

    assert result.code == "refused"
    placed.refresh_from_db()
    assert placed.status == "new"
    from shopman.storefront.concierge.subject_order import subject_order

    assert subject_order(conversation, f"cancela o pedido {placed.ref}").order is None


def test_a_cited_number_must_be_one_of_hers(placed, conversation):  # noqa: F811
    from shopman.storefront.concierge.subject_order import subject_order

    code = placed.ref.rsplit("-", 1)[-1]
    assert subject_order(conversation, f"cancela o {code}").order == placed
    assert subject_order(conversation, "cancela o pedido NB-261003-Z99").order is None


def test_payment_line_says_only_what_the_system_did():
    card = SimpleNamespace(data={"payment": {"method": "card"}})
    pix = SimpleNamespace(data={"payment": {"method": "pix"}})
    counter = SimpleNamespace(data={})
    line = cancellation._payment_line
    assert line(card, had_intent=True, status_before="authorized", captured_before=0, status_after="cancelled") == (
        "A reserva no cartão foi desfeita, e nada foi cobrado."
    )
    assert line(pix, had_intent=True, status_before="pending", captured_before=0, status_after="cancelled") == (
        "O pagamento pendente foi cancelado, e nada foi cobrado."
    )
    assert line(pix, had_intent=True, status_before="captured", captured_before=500, status_after="refunded") == (
        "O valor pago, R$ 5,00, foi estornado pelo mesmo meio de pagamento."
    )
    assert line(pix, had_intent=True, status_before="captured", captured_before=500, status_after="captured") == (
        "O estorno do valor pago, R$ 5,00, foi pedido ao meio de pagamento."
    )
    for unread in ({"captured_before": None, "status_after": "pending"}, {"captured_before": 0, "status_after": "unknown"}):
        assert line(pix, had_intent=True, status_before="pending", **unread) == cancellation.UNREAD_PAYMENT_TEAM
    assert line(counter, had_intent=False, status_before="", captured_before=0, status_after="") == ""
