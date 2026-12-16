"""Durable POS settlement context: original order, drawer and operator.

The context is committed with the order. Local settlement and its receipt share
one transaction. A gateway attempt is claimed before leaving the transaction;
an uncertain attempt can only be repaired from an existing Payman intent.
"""

from __future__ import annotations

import logging

from django.db import transaction
from shopman.cashman.models import Entry, Shift
from shopman.orderman.models import IdempotencyKey, Order

from shopman.shop.services.pos_intent import PosCommittedSaleError, PosIntentError

logger = logging.getLogger(__name__)
SCOPE = "pos:committed-settlement:v1"


def prepare(order_ref: str, *, shift_id: int, operator_username: str) -> None:
    """Called inside the order transaction; no context can outlive a rollback."""
    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError("Settlement context must commit with the order")
    IdempotencyKey.objects.get_or_create(
        scope=SCOPE,
        key=order_ref,
        defaults={
            "status": "in_progress",
            "expires_at": None,
            "response_body": {"state": "ready", "shift_id": shift_id, "operator_username": operator_username},
        },
    )


def _error(order_ref, *, code="sale_settlement_failed", message="", recovery=""):
    return PosCommittedSaleError(
        code=code,
        order_ref=order_ref,
        status=409,
        field="payment",
        focus="payment",
        message=message or f"Venda {order_ref} criada; o registro do pagamento ainda precisa ser conferido.",
        recovery=recovery
        or "Mantenha esta tentativa. Não refaça a venda; confira o pedido e o turno original no gestor.",
    )


def _as_error(order_ref, exc):
    if isinstance(exc, PosCommittedSaleError):
        return exc
    if isinstance(exc, PosIntentError):
        return PosCommittedSaleError(**exc.as_dict(), status=exc.status, order_ref=order_ref)
    logger.exception("pos_settlement_recovery_failed order=%s", order_ref)
    return _error(order_ref)


def _save(context, state):
    context.response_body = {**context.response_body, "state": state}
    context.status = "done" if state == "done" else "failed" if state == "failed" else "in_progress"
    context.response_code = 200 if state == "done" else None
    context.save(update_fields=["response_body", "status", "response_code"])


def _sale_entry(order_ref, shift_id=None):
    entries = Entry.objects.filter(kind=Entry.Kind.SALE, order_ref=order_ref)
    if shift_id is not None:
        entries = entries.filter(shift_id=shift_id)
    return entries.first()


def settle(order_ref: str) -> dict:
    """Return current payment details only after settlement is durably recorded.

    No caller-supplied tender/amount/shift enters recovery. For an interrupted
    gateway call, absence of a local intent is uncertainty, never permission to
    send another charge. A linked intent can repair a missing drawer entry.
    """
    from shopman.shop.services import payment, pos

    failure = None
    gateway_claimed = False
    with transaction.atomic():
        context = IdempotencyKey.objects.select_for_update().filter(scope=SCOPE, key=order_ref).first()
        order = Order.objects.select_for_update().get(ref=order_ref)
        payment_data = (order.data or {}).get("payment") or {}
        gateway = (
            payment_data.get("method") in {"pix", "card", "link"}
            and payment_data.get("collection", "terminal") == "terminal"
        )
        if context is None:
            # Legacy successful sales remain readable. A legacy failure without
            # drawer provenance requires review; the retry's drawer is not proof.
            if not _sale_entry(order_ref) or (gateway and not payment_data.get("intent_ref")):
                raise _error(order_ref, code="sale_settlement_context_missing")
            return pos._pos_payment_response(order) if gateway else {}
        original = context.response_body or {}
        shift = Shift.objects.filter(pk=original.get("shift_id")).first()
        if shift is None:
            raise _error(order_ref, code="sale_settlement_context_missing")
        operator_username = str(original.get("operator_username") or "")
        if original.get("state") == "done":
            if not _sale_entry(order_ref, shift.pk):
                raise _error(order_ref, code="sale_settlement_receipt_inconsistent")
            return pos._pos_payment_response(order) if gateway else {}
        if order.status in {Order.Status.CANCELLED, Order.Status.RETURNED}:
            raise _error(
                order_ref,
                code="sale_no_longer_settleable",
                message=f"Venda {order_ref} já cancelada ou devolvida; não será criada outra cobrança.",
            )
        if shift.status != Shift.Status.OPEN:
            raise _error(
                order_ref,
                code="cash_shift_closed_mid_sale",
                message=f"Venda {order_ref} criada; o caixa em que ela começou já fechou.",
            )

        # Recover the operational stamp if the previous process stopped between
        # the database COMMIT and the original post-commit continuation.
        if not (order.data or {}).get("pos_committed_at"):
            session_data = (order.snapshot or {}).get("data") or {}
            pos._mark_tab_committed(
                order_ref=order_ref,
                tab_ref=str(session_data.get("tab_ref") or ""),
                operator_username=operator_username,
                session_data=session_data,
            )
            order.refresh_from_db()
        order = pos._reconcile_order_payment_to_total(order)
        payment_data = (order.data or {}).get("payment") or {}
        if gateway:
            attempted = (
                original.get("state") != "ready"
                or payment_data.get("intent_ref")
                or payment_data.get("idempotency_key")
                or payment_data.get("error")
            )
            if _pix_alone(payment_data) and _pix_attempt_finished_without_pix(original, payment_data):
                # O Pix sozinho que não nasceu (a tentativa anterior TERMINOU e
                # disse isto; a que ainda está em voo segue em ``gateway_started``
                # e responde "em consulta"): tentar de novo é seguro. A chave
                # da cobrança é a mesma (``payment._ensure_payment_idempotency_key``)
                # e o txid da Efí nasce dela; a cobrança que ficou em dúvida é
                # consultada pelo txid antes de qualquer PUT novo. Nenhuma irmã
                # nasce, e o operador não fica preso esperando o gerente.
                _save(context, "gateway_started")
                gateway_claimed = True
            elif attempted:
                # This helper only restores persisted Payman data. No provider
                # calls are allowed in this branch or under the context lock.
                if not payment.restore_existing_intent(order):
                    raise _error(
                        order_ref,
                        code="sale_payment_outcome_unknown",
                        message=f"Venda {order_ref} criada; a resposta da cobrança está em consulta.",
                        recovery="Não crie outra cobrança. Confira o gateway e o pedido original no gestor.",
                    )
                order.refresh_from_db()
                intent_ref = (order.data.get("payment") or {}).get("intent_ref")
                method = order.data["payment"]["method"]
                operator = pos._user_for_actor(operator_username) or shift.opened_by
                try:
                    with transaction.atomic():
                        pos._record_sale(
                            order,
                            shift=shift,
                            operator=operator,
                            cash_q=0,
                            payment_ref=intent_ref,
                            intents={method: intent_ref},
                        )
                except Exception as exc:
                    logger.warning("pos_settlement_receipt_failed order=%s", order_ref)
                    failure = _as_error(order_ref, exc)
                else:
                    _save(context, "done")
            else:
                _save(context, "gateway_started")
                gateway_claimed = True
        else:
            try:
                # _settle_pos_sale uses its own savepoint for the financial
                # writes. Catch outside that savepoint to preserve the existing
                # closed-drawer note/reconciliation path when it raises.
                pos._settle_pos_sale(order, shift=shift, operator_username=operator_username)
            except Exception as exc:
                logger.warning("pos_settlement_local_failed order=%s", order_ref)
                failure = _as_error(order_ref, exc)
                _save(context, "failed")
            else:
                _save(context, "done")
    if failure:
        raise failure
    if gateway_claimed:
        # Exactly one first attempt leaves the context lock to contact gateway.
        try:
            result = pos._settle_pos_sale(order, shift=shift, operator_username=operator_username)
            order.refresh_from_db()
            if _pix_alone(order.data.get("payment") or {}) and not _pix_shown(order):
                hold_until_pix_deadline(order)
                with transaction.atomic():
                    context = IdempotencyKey.objects.select_for_update().get(scope=SCOPE, key=order_ref)
                    _save(context, PIX_NOT_CREATED_STATE)
                raise pix_not_created_error(order_ref)
            if result.get("status") == "error" or not (order.data.get("payment") or {}).get("intent_ref"):
                raise _error(
                    order_ref,
                    code="sale_payment_outcome_unknown",
                    message=f"Venda {order_ref} criada; a cobrança ainda não foi confirmada pelo gateway.",
                )
        except PosCommittedSaleError:
            raise
        except Exception as exc:
            raise _as_error(order_ref, exc) from exc
        with transaction.atomic():
            context = IdempotencyKey.objects.select_for_update().get(scope=SCOPE, key=order_ref)
            _save(context, "done")
    order = Order.objects.get(ref=order_ref)
    return pos._pos_payment_response(order) if gateway else {}


# ── O Pix sozinho que não nasceu ──────────────────────────────────────────────
#
# A venda de Pix sozinho commita antes de a Efí responder. Se o Pix não nasce
# (gateway fora, credencial, rede), a venda existe, nada foi cobrado e o estoque
# está reservado. O operador tem duas saídas, e as duas são seguras:
#
# - **Gerar o Pix de novo**: o reenvio da mesma venda (mesma chave) volta aqui e
#   tenta de novo, na MESMA cobrança (ver ``settle``).
# - **Receber de outra forma**: :func:`release_pix_not_created` cancela a venda
#   que nada cobrou, a reserva volta ao estoque, e o carrinho segue na tela para
#   fechar em dinheiro ou cartão.
#
# Ninguém tocando em nada, o prazo do Pix do canal vence e o ``payment.timeout``
# cancela a venda e solta o estoque (:func:`hold_until_pix_deadline`).

PIX_NOT_CREATED = "sale_pix_not_created"
PIX_DEADLINE_REASON = "pix_not_created"
# O estado do contexto da liquidação quando a tentativa terminou sem o Pix.
PIX_NOT_CREATED_STATE = "pix_not_created"
#: Os estados de pagamento em que o cliente já pode ter pagado: não se desiste da venda.
_PAID_OR_PAYING = {"authorized", "captured"}


def _pix_alone(payment_data: dict) -> bool:
    return (
        str(payment_data.get("method") or "").strip().lower() == "pix"
        and str(payment_data.get("collection") or "terminal").strip().lower() == "terminal"
    )


def _pix_attempt_finished_without_pix(original: dict, payment_data: dict) -> bool:
    """A última tentativa do Pix acabou, sem Pix e sem nada em voo?

    Duas provas: a liquidação gravou ``pix_not_created``; ou a cobrança do commit
    (``payment.timing`` do canal) voltou com ``error`` gravado antes de a
    liquidação começar (contexto ainda em ``ready``). A chave da cobrança sem
    ``error`` nem ``intent_ref`` é tentativa em voo: segue "em consulta".
    """
    if payment_data.get("intent_ref"):
        return False
    state = original.get("state")
    return state == PIX_NOT_CREATED_STATE or (state == "ready" and bool(payment_data.get("error")))


def _pix_shown(order) -> bool:
    """O Pix desta venda chegou a nascer com o QR (o cliente pode ter pagado)?"""
    payment_data = (order.data or {}).get("payment") or {}
    return bool(payment_data.get("intent_ref") and (payment_data.get("copy_paste") or payment_data.get("qr_code")))


def pix_not_created_error(order_ref: str) -> PosCommittedSaleError:
    return _error(
        order_ref,
        code=PIX_NOT_CREATED,
        message=f"O Pix da venda {order_ref} não foi gerado. Nada foi cobrado.",
        recovery="Gere o Pix de novo ou receba de outra forma. Não refaça a venda.",
    )


def hold_until_pix_deadline(order) -> None:
    """A reserva do Pix que não nasceu tem prazo: o do Pix do canal.

    Agenda o ``payment.timeout`` sem cobrança (``intent_ref`` vazio). Vencido, o
    handler confere o gateway e cancela a venda que nada cobrou, e o estoque
    volta. Se o Pix nascer antes (gerar de novo), o prazo que vale é o dele.
    """
    from datetime import timedelta

    from django.utils import timezone

    from shopman.shop.directives import PAYMENT_TIMEOUT, create_deduped
    from shopman.shop.services import payment

    # O prazo é o MESMO que o QR teria (``payment._adapter_config``: o do canal
    # no balcão, o do link na encomenda): o relógio da reserva não é outro só
    # porque o Pix não nasceu.
    minutes = int(payment._adapter_config(order, method="pix")["pix_timeout_minutes"])
    expires_at = timezone.now() + timedelta(minutes=minutes)
    create_deduped(
        PAYMENT_TIMEOUT,
        payload={
            "order_ref": order.ref,
            "intent_ref": "",
            "expires_at": expires_at.isoformat(),
            "reason": PIX_DEADLINE_REASON,
        },
        available_at=expires_at,
        dedupe_key=f"{PAYMENT_TIMEOUT}:{order.ref}:{PIX_DEADLINE_REASON}",
    )


def release_pix_not_created(order_ref: str, *, actor: str) -> None:
    """Receber de outra forma: a venda cujo Pix não nasceu é cancelada, e o estoque volta.

    Sem PIN do gerente porque nada foi cobrado, e é o servidor que confere:
    só venda do PDV, de Pix sozinho, sem QR mostrado ao cliente e sem pagamento
    autorizado ou capturado. A cobrança que ficou em dúvida no gateway é
    cancelada no ``on_cancelled``; pago depois disso, o Pix é estornado pelo
    caminho de sempre (``payment_after_cancel``).
    """
    from shopman.shop.services import payment
    from shopman.shop.services.cancellation import cancel

    # Venda do PDV é a que tem o contexto do fechamento (``prepare``), gravado
    # junto com o pedido: é ele que diz que a venda é do balcão.
    order = Order.objects.filter(ref=order_ref).first()
    if order is None or not IdempotencyKey.objects.filter(scope=SCOPE, key=order_ref).exists():
        raise PosIntentError(
            code="sale_not_found",
            message=f"Venda {order_ref} não encontrada no PDV.",
            status=404,
            recovery="Confira o número da venda nas Últimas vendas.",
        )
    payment_data = (order.data or {}).get("payment") or {}
    refused = ""
    if order.status == Order.Status.CANCELLED:
        return
    if order.status not in {Order.Status.NEW, Order.Status.ACCEPTED} or not _pix_alone(payment_data):
        refused = "Esta venda não está esperando o Pix."
    elif _pix_shown(order):
        refused = "O Pix desta venda já foi gerado e o cliente pode ter pagado."
    elif (payment.get_payment_status(order) or "").lower() in _PAID_OR_PAYING | {"unknown"}:
        refused = "O pagamento desta venda está em conferência."
    if refused:
        raise PosIntentError(
            code="pix_not_created_release_refused",
            message=refused,
            field="payment",
            focus="payment",
            status=409,
            recovery="Confira a venda nas Últimas vendas. Para desfazer, use Cancelar com o gerente.",
        )
    with transaction.atomic():
        cancelled = cancel(
            order,
            reason=PIX_DEADLINE_REASON,
            actor=actor,
            extra_data={"cancellation_reason_key": "payment_not_confirmed"},
            expected_unpaid_intent_ref=str(payment_data.get("intent_ref") or ""),
        )
    if not cancelled:
        order.refresh_from_db()
        if order.status == Order.Status.CANCELLED:
            return
        raise PosIntentError(
            code="pix_not_created_release_refused",
            message="O pagamento desta venda mudou agora.",
            field="payment",
            focus="payment",
            status=409,
            recovery="Confira a venda nas Últimas vendas antes de cobrar de novo.",
        )
    logger.info("pos_pix_not_created_released order=%s actor=%s", order_ref, actor)
