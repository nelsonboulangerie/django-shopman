"""Durable POS settlement context: original order, drawer and operator.

The context is committed with the order. Local settlement and its receipt share
one transaction. A gateway attempt is claimed before leaving the transaction;
an uncertain attempt can only be repaired from an existing Payman intent.
"""

from __future__ import annotations

import hashlib
import logging

from django.db import transaction
from django.db.models import Q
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
            # Recibo com fingerprint é permanente para a limpeza do Core
            # (``cleanup_idempotency_keys.PERSISTENT_RECEIPTS``): a venda viva não
            # perde o contexto da recuperação para o ``--include-in-progress``.
            "request_fingerprint": hashlib.sha256(f"{SCOPE}:{order_ref}".encode()).hexdigest(),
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


def _no_longer_settleable(order):
    """A venda já cancelada ou devolvida não ganha outra cobrança.

    Pix ou link que ninguém pagou é o prazo que venceu: "não refaça a venda" deixaria o
    cliente sem compra, e receber por ela seria dinheiro sem venda. A saída é vender de novo.
    """
    payment_data = (order.data or {}).get("payment") or {}
    if (
        order.status == Order.Status.CANCELLED
        and _gateway_alone(payment_data)
        and not money_ever_moved(order)
    ):
        artifact = _artifact_name(payment_data)
        return _error(
            order.ref,
            code=SALE_CANCELLED_UNCHARGED,
            message=f"Venda {order.ref} cancelada: {artifact} não foi pago. Nada foi cobrado.",
            recovery="Se o cliente ainda quer levar, valide de novo para fazer outra venda.",
        )
    return _error(
        order.ref,
        code="sale_no_longer_settleable",
        message=f"Venda {order.ref} já cancelada ou devolvida; não será criada outra cobrança.",
    )


def _save(context, state, **extra):
    context.response_body = {**context.response_body, **extra, "state": state}
    context.status = "done" if state == "done" else "failed" if state == "failed" else "in_progress"
    context.response_code = 200 if state == "done" else None
    context.save(update_fields=["response_body", "status", "response_code"])


def _record_gateway_sale(order, *, shift, operator_username: str) -> None:
    """A linha da venda de gateway no livro do turno original, pelo caminho de ``pos`` (turno fechado incluso)."""
    from shopman.shop.services import pos

    operator = pos._user_for_actor(operator_username) or shift.opened_by
    pos._record_gateway_sale(order, shift=shift, operator=operator)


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
    attempt_id = ""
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
            # Nem a venda legada sai liquidada sem o artefato ou a confirmação.
            if not _sale_entry(order_ref) or (gateway and not (payment_data.get("intent_ref") and _settled_ok(order))):
                raise _error(order_ref, code="sale_settlement_context_missing")
            return pos._pos_payment_response(order) if gateway else {}
        original = context.response_body or {}
        shift = Shift.objects.filter(pk=original.get("shift_id")).first()
        if shift is None:
            raise _error(order_ref, code="sale_settlement_context_missing")
        operator_username = str(original.get("operator_username") or "")
        if original.get("state") == "done" and not (gateway and not _settled_ok(order)):
            if not _sale_entry(order_ref, shift.pk) and original.get("receipt") != SHIFT_CLOSED_NOTE:
                raise _error(order_ref, code="sale_settlement_receipt_inconsistent")
            return pos._pos_payment_response(order) if gateway else {}
        if order.status in {Order.Status.CANCELLED, Order.Status.RETURNED}:
            raise _no_longer_settleable(order)
        if shift.status != Shift.Status.OPEN and not _hosted_unbooked(payment_data, order_ref):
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
        step = _gateway_step(context, order) if gateway else ""
        if step == "wait":
            raise _error(
                order_ref,
                code="sale_payment_outcome_unknown",
                message=f"Venda {order_ref} criada; {_artifact_name(payment_data)} está sendo gerado agora.",
                recovery="Espere alguns segundos e consulte de novo. Não refaça a venda.",
            )
        if step == "claim":
            attempt_id = _claim_attempt(context, order)
            # O prazo do estoque nasce aqui, antes do gateway e na mesma transação
            # do claim: o processo que morre na chamada não leva a reserva sem
            # prazo. Vivo, ele não se renova a cada tentativa (dedupe_key).
            _arm_charge_deadline(order)
            gateway_claimed = True
        elif step == "settled":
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
            try:
                _record_gateway_sale(order, shift=shift, operator_username=operator_username)
            except Exception as exc:
                if _noted_after_close(exc, order_ref):
                    _save(context, "done", receipt=SHIFT_CLOSED_NOTE)
                else:
                    logger.warning("pos_settlement_receipt_failed order=%s", order_ref)
                    failure = _as_error(order_ref, exc)
            else:
                _save(context, "done")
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
        receipt = {}
        try:
            try:
                result = pos._settle_pos_sale(order, shift=shift, operator_username=operator_username)
            except Exception as exc:
                _finish_attempt(order_ref, attempt_id)
                if not _noted_after_close(exc, order_ref):
                    raise
                result, receipt = {}, {"receipt": SHIFT_CLOSED_NOTE}
            # A tentativa voltou do gateway, com ou sem cobrança: só agora ela "terminou".
            _finish_attempt(order_ref, attempt_id)
            order.refresh_from_db()
            if order.status == Order.Status.CANCELLED:
                # O prazo venceu com a tentativa em voo: a cobrança que nasceu já
                # foi cancelada (``pos._settle_pos_sale``) e nada foi enviado.
                raise _no_longer_settleable(order)
            if not _settled_ok(order):
                raise charge_not_created_error(order_ref, method=payment_data.get("method"))
            if result.get("status") == "error" or not (order.data.get("payment") or {}).get("intent_ref"):
                raise _error(
                    order_ref,
                    code="sale_payment_outcome_unknown",
                    message=f"Venda {order_ref} criada; a cobrança ainda não foi confirmada pelo gateway.",
                )
            # O pagamento pode ter sido confirmado depois de ``pos._settle_pos_sale``
            # pular a linha do livro (sem artefato naquela hora): a venda liquidada
            # tem a linha antes do ``done``. Idempotente por (turno, pedido).
            if not receipt:
                _record_gateway_sale(order, shift=shift, operator_username=operator_username)
        except PosCommittedSaleError:
            raise
        except Exception as exc:
            raise _as_error(order_ref, exc) from exc
        with transaction.atomic():
            context = IdempotencyKey.objects.select_for_update().get(scope=SCOPE, key=order_ref)
            _save(context, "done", **receipt)
    order = Order.objects.get(ref=order_ref)
    return pos._pos_payment_response(order) if gateway else {}


# ── A cobrança sozinha que não nasceu (Pix, link) ─────────────────────────────
#
# A venda commitou, o artefato que o cliente paga (o QR do Pix, a URL do link) não
# nasceu e nada foi cobrado. Saídas: gerar de novo (``settle``, mesma cobrança),
# receber de outra forma (:func:`release_charge_not_created`) ou o prazo
# (:func:`hold_until_charge_deadline`). Os nomes dizem "cobrança" (``charge``):
# valem para o Pix e para o link.

CHARGE_NOT_CREATED = "sale_charge_not_created"
#: A venda foi cancelada sem ninguém pagar o Pix ou o link: o PDV solta a trava e vende de novo.
SALE_CANCELLED_UNCHARGED = "sale_cancelled_uncharged"
CHARGE_DEADLINE_REASON = "charge_not_created"
#: O motivo de cancelamento do "Receber de outra forma": o próprio balcão trocou o
#: meio de pagamento, com o cliente na frente, e refecha a venda na hora. Vale para
#: qualquer método; o ``on_cancelled`` não manda "pedido cancelado" ao cliente.
COUNTER_SWITCH_REASON = "payment_switched_at_counter"
#: Os estados de pagamento em que o cliente já pagou (ou o dinheiro está reservado).
_PAID_OR_PAYING = {"authorized", "captured"}
#: Quanto uma tentativa do Pix pode ficar no gateway. Pior caso do adapter Efí
#: (``payment_efi``, ``urlopen(timeout=30)``): token, PUT, GET /cob e
#: GET /loc/qrcode, 4 x 30 s = 120 s; mais ``_EFI_TOKEN_LOCK_TTL`` (35 s), a espera
#: do token de outro worker; mais 25 s de margem. Vencido, a tentativa que não
#: gravou ``finished_at`` (o processo morreu) conta como terminada sem Pix. O voo do
#: link (``payment_stripe.STRIPE_FLIGHT_SECONDS``) cabe nele (``test_stripe_voo_com_teto``).
PIX_FLIGHT_SECONDS = 4 * 30 + 35 + 25


def _method(payment_data: dict) -> str:
    return str(payment_data.get("method") or "").strip().lower()


def _gateway_alone(payment_data: dict) -> bool:
    """Cobrança remota sozinha, recebida no balcão: Pix, link ou cartão hospedado."""
    return (
        _method(payment_data) in {"pix", "card", "link"}
        and str(payment_data.get("collection") or "terminal").strip().lower() == "terminal"
    )


#: O link que nasceu com o turno já fechado (F7): o recibo é a nota no turno fechado
#: e o alerta ao gerente (``pos._settle_after_shift_closed``), e a URL vai à tela.
SHIFT_CLOSED_NOTE = "shift_closed_note"


def _hosted_unbooked(payment_data: dict, order_ref: str) -> bool:
    """Link sem linha no livro: ele vive horas, e "Gerar de novo" não depende do turno em que começou."""
    from shopman.shop.services.payment import HOSTED_CHECKOUT_METHODS

    return _gateway_alone(payment_data) and _method(payment_data) in HOSTED_CHECKOUT_METHODS and not _sale_entry(order_ref)


def _noted_after_close(exc, order_ref: str) -> bool:
    """A linha do link recusada pelo turno fechado, já com a nota e o alerta gravados, e com a URL viva.

    Sem um dos dois, o recibo não existe: o erro sobe e o reenvio refaz o que faltou.
    """
    from shopman.shop.adapters import alert

    order = Order.objects.get(ref=order_ref)
    return (
        getattr(exc, "code", "") == "cash_shift_closed_mid_sale"
        and Entry.objects.filter(kind=Entry.Kind.NOTE, payload__order_ref=order_ref).exists()
        and alert.exists("cash_sale_after_shift_close", order_ref=order_ref)
        and _hosted_unbooked((order.data or {}).get("payment") or {}, order_ref)
        and _settled_ok(order)
    )


def _artifact_name(payment_data: dict) -> str:
    return "o Pix" if _method(payment_data) == "pix" else "o link de pagamento"


def _artifact_ok(order, method: str) -> bool:
    """O cliente tem onde pagar? O QR do Pix, ou a URL do link que é a da cobrança viva.

    A URL vale só se for a que o Payman guardou na linha apontada pelo pedido, e
    essa linha não morreu nem venceu: ``_persist_intent`` nunca apaga uma
    ``checkout_url`` antiga, e uma URL de outra cobrança não é onde pagar esta.
    """
    payment_data = (order.data or {}).get("payment") or {}
    intent_ref = payment_data.get("intent_ref")
    if not intent_ref:
        return False
    if method == "pix":
        return bool(payment_data.get("copy_paste") or payment_data.get("qr_code"))
    from django.utils import timezone
    from shopman.payman import PaymentService

    url = payment_data.get("checkout_url")
    row = PaymentService.get_by_order(order.ref).filter(ref=intent_ref, method=method).first()
    return bool(
        url
        and row is not None
        and row.status not in {"cancelled", "failed"}
        and not (row.status == "pending" and row.expires_at and row.expires_at <= timezone.now())
        and (row.gateway_data or {}).get("checkout_url") == url
    )


def link_never_born(order) -> bool:
    """Venda do PDV por link cuja URL nunca nasceu: nenhuma cobrança dela no Payman teve ``checkout_url``."""
    from shopman.payman import PaymentService

    from shopman.shop.services.payment import HOSTED_CHECKOUT_METHODS

    method = _method((order.data or {}).get("payment") or {})
    if (order.data or {}).get("origin_channel") != "pos" or method not in HOSTED_CHECKOUT_METHODS:
        return False
    return not PaymentService.get_by_order(order.ref).filter(method=method, gateway_data__has_key="checkout_url").exists()


def _confirmed(order, method: str) -> bool:
    """Alguma cobrança deste método está autorizada ou capturada no Payman (o webhook chegou)?

    Pelo pedido, não só pelo ``intent_ref``: o processo pode ter morrido depois de
    a cobrança nascer no Payman e antes de o ponteiro chegar ao pedido.
    """
    from shopman.payman import PaymentService

    return PaymentService.get_by_order(order.ref).filter(method=method, status__in=_PAID_OR_PAYING).exists()


def money_ever_moved(order) -> bool:
    """Alguma cobrança do pedido, de qualquer forma, já foi autorizada, capturada ou estornada?"""
    from shopman.payman import PaymentService

    return PaymentService.get_by_order(order.ref).filter(status__in=_PAID_OR_PAYING | {"refunded"}).exists()


def _settled_ok(order) -> bool:
    """A venda de cobrança sozinha pode ser dada como liquidada? Só com o artefato ou o pagamento confirmado.

    A regra única: todo sucesso do ``settle`` (``done``, a restauração e o fim da
    tentativa), a linha do livro (``pos._settle_pos_sale``) e o "receber de outra
    forma" passam por aqui.
    """
    method = _method((order.data or {}).get("payment") or {})
    return _artifact_ok(order, method) or _confirmed(order, method)


def _flight_over(started) -> bool:
    from datetime import datetime, timedelta

    from django.utils import timezone

    if isinstance(started, str):
        try:
            started = datetime.fromisoformat(started)
        except ValueError:
            started = None
    return started is None or timezone.now() >= started + timedelta(seconds=PIX_FLIGHT_SECONDS)


def _gateway_step(context, order) -> str:
    """O que fazer com a venda de cobrança sozinha, sob o lock do contexto e do pedido.

    ``settled``: o artefato existe ou o pagamento foi confirmado; liquida sem
    chamar o gateway. ``wait``: uma tentativa está em voo; "em consulta", sem
    chamada. ``claim``: nenhuma tentativa em voo e nenhum artefato; chama o gateway
    (a primeira vez ou "gerar de novo", na mesma chave da cobrança).
    """
    if _settled_ok(order):
        return "settled"
    original = context.response_body or {}
    payment_data = (order.data or {}).get("payment") or {}
    if original.get("state") == "ready":
        # Ninguém reivindicou a tentativa no ``settle``: o que houver é a cobrança
        # do commit (``payment.timing`` do canal). Com ``error`` ou com a cobrança
        # sem artefato, ela terminou; só com a chave, está em voo até o prazo.
        if payment_data.get("idempotency_key") and not (payment_data.get("error") or payment_data.get("intent_ref")):
            return "claim" if _flight_over(context.created_at) else "wait"
        return "claim"
    if original.get("finished_at") or _flight_over(original.get("gateway_started_at")):
        return "claim"
    return "wait"


def _claim_attempt(context, order) -> str:
    """Abre uma tentativa nova da cobrança, na transação que segura o contexto e o pedido."""
    import uuid

    from django.utils import timezone

    attempt_id = uuid.uuid4().hex
    body = {
        **(context.response_body or {}),
        "state": "gateway_started",
        "attempt_id": attempt_id,
        "gateway_started_at": timezone.now().isoformat(),
    }
    body.pop("finished_at", None)
    context.response_body = body
    context.status = "in_progress"
    context.response_code = None
    context.save(update_fields=["response_body", "status", "response_code"])
    data = dict(order.data or {})
    payment_data = dict(data.get("payment") or {})
    if payment_data.pop("error", None) is not None:
        # O erro da tentativa anterior não pode ser lido como o desta.
        data["payment"] = payment_data
        order.data = data
        order.save(update_fields=["data", "updated_at"])
    return attempt_id


def _finish_attempt(order_ref: str, attempt_id: str) -> None:
    """Grava que ESTA tentativa voltou do gateway (``finished_at``); outra mais nova fica intocada."""
    if not attempt_id:
        return
    from django.utils import timezone

    with transaction.atomic():
        context = IdempotencyKey.objects.select_for_update().get(scope=SCOPE, key=order_ref)
        if (context.response_body or {}).get("attempt_id") == attempt_id:
            context.response_body = {**context.response_body, "finished_at": timezone.now().isoformat()}
            context.save(update_fields=["response_body"])


def attempt_in_flight_until(order_ref: str):
    """Até quando a tentativa aberta desta venda pode estar no gateway, ou ``None`` se nenhuma está."""
    from datetime import datetime, timedelta

    context = IdempotencyKey.objects.filter(scope=SCOPE, key=order_ref).first()
    body = (context.response_body or {}) if context else {}
    started = body.get("gateway_started_at")
    if body.get("state") != "gateway_started" or body.get("finished_at") or _flight_over(started):
        return None  # o início ilegível conta como voo vencido, como no ``settle``
    return datetime.fromisoformat(started) + timedelta(seconds=PIX_FLIGHT_SECONDS)


def charge_not_created_error(order_ref: str, *, method: str | None = "pix") -> PosCommittedSaleError:
    if str(method or "").strip().lower() == "pix":
        message, recovery = "O Pix da venda {ref} não foi gerado.", "Gere o Pix de novo ou receba de outra forma."
    else:
        # As saídas com o nome dos botões da tela: o link não se "recebe de outra forma".
        message, recovery = "O link de pagamento da venda {ref} não foi gerado.", "Gere o link de novo ou cancele a encomenda."
    return _error(
        order_ref,
        code=CHARGE_NOT_CREATED,
        message=message.format(ref=order_ref) + " Nada foi cobrado.",
        recovery=recovery + " Não refaça a venda.",
    )


def hold_until_charge_deadline(order, *, just_failed: bool = False) -> bool:
    """Arma o prazo do pedido cuja cobrança não nasceu, SE ele ainda precisa. Devolve se armou.

    O ``order`` recebido só diz qual pedido: quem chama o leu antes, e o cliente pode ter gerado
    o Pix nesse meio. Aqui o pedido é travado (contexto antes, como no ``settle``), e pagamento e
    tarefas são relidos na transação que grava (DEV-2026-1884). ``just_failed`` é a falha que
    acabou de acontecer: vale mesmo que um prazo anterior já tenha sido descartado.
    """
    from shopman.orderman.models import Directive

    from shopman.shop.directives import PAYMENT_TIMEOUT
    from shopman.shop.services import counter_pix, payment, payment_status

    with transaction.atomic():
        context = IdempotencyKey.objects.select_for_update().filter(scope=SCOPE, key=order.ref).first()
        locked = Order.objects.select_for_update().filter(ref=order.ref).first()
        if locked is None or locked.status not in {Order.Status.NEW, Order.Status.ACCEPTED}:
            return False
        payment_data = (locked.data or {}).get("payment") or {}
        if context is not None and context.status == "in_progress":
            waits = _gateway_alone(payment_data)
        else:
            from_pos = (locked.data or {}).get("origin_channel") == "pos"
            failed = payment_status.charge_state(locked) is payment_status.Charge.FAILED
            waits = failed and not from_pos and not counter_pix.governs(locked)
        if not waits or _settled_ok(locked) or payment_status.charge_timer(locked) is not None:
            return False
        if not just_failed:
            # O prazo que o handler já descartou não se rearma: seria um laço.
            discarded = Directive.objects.filter(
                topic=PAYMENT_TIMEOUT, payload__order_ref=locked.ref, payload__reason=CHARGE_DEADLINE_REASON,
                status=Directive.Status.DONE,
            ).exclude(error_code=payment.DEADLINE_REPLACED)
            if discarded.exists():
                return False
        _arm_charge_deadline(locked)
        return True


def _arm_charge_deadline(order) -> None:
    """A reserva da venda de cobrança sozinha tem prazo: o do Pix do canal (na encomenda, o do link).

    Só grava: quem chama segura a trava do pedido e já decidiu sob ela.

    Agenda o ``payment.timeout`` sem cobrança (``intent_ref`` vazio) no claim de
    cada tentativa, antes do gateway: é o despertador de toda venda Pix ou link do
    balcão. Vencido, o handler descarta o da venda com artefato (vale a directive dele),
    reagenda para o ``expires_at`` de uma cobrança viva no Payman, ou cancela a
    venda que nada cobrou, e o estoque volta.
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
    dedupe_key = f"{PAYMENT_TIMEOUT}:{order.ref}:{CHARGE_DEADLINE_REASON}"
    payment.retire_replaced_deadlines(order, keep=dedupe_key)
    create_deduped(
        PAYMENT_TIMEOUT,
        payload={
            "order_ref": order.ref,
            "intent_ref": "",
            "expires_at": expires_at.isoformat(),
            "reason": CHARGE_DEADLINE_REASON,
        },
        available_at=expires_at,
        dedupe_key=dedupe_key,
    )


def release_charge_not_created(order_ref: str, *, actor: str) -> None:
    """Receber de outra forma: a venda cujo Pix ou link não nasceu é cancelada, e o estoque volta.

    Sem PIN do gerente porque nada foi cobrado, e é o servidor que confere:
    só venda do PDV, de cobrança sozinha, sem artefato com o cliente e sem pagamento
    autorizado ou capturado. A cobrança que ficou em dúvida no gateway é
    cancelada no ``on_cancelled``, e a hospedada que nasceu sem URL, aqui; pago
    depois disso, ele é estornado pelo caminho de sempre (``payment_after_cancel``).
    """
    from shopman.shop.services import payment
    from shopman.shop.services.cancellation import cancel

    with transaction.atomic():
        # Venda do PDV é a que tem o contexto do fechamento (``prepare``), gravado
        # junto com o pedido: é ele que diz que a venda é do balcão. Os dois locks,
        # na ordem do ``settle``: nenhuma tentativa começa no meio desta decisão.
        context = IdempotencyKey.objects.select_for_update().filter(scope=SCOPE, key=order_ref).first()
        order = Order.objects.select_for_update().filter(ref=order_ref).first()
        if order is None or context is None:
            raise PosIntentError(
                code="sale_not_found",
                message=f"Venda {order_ref} não encontrada no PDV.",
                status=404,
                recovery="Confira o número da venda nas Últimas vendas.",
            )
        if order.status == Order.Status.CANCELLED:
            return
        payment_data = (order.data or {}).get("payment") or {}
        refused = ""
        if order.status not in {Order.Status.NEW, Order.Status.ACCEPTED} or not _gateway_alone(payment_data):
            refused = "Esta venda não está esperando o Pix nem o link de pagamento."
        elif _artifact_ok(order, _method(payment_data)):
            refused = f"{_artifact_name(payment_data).capitalize()} desta venda já foi gerado e o cliente pode ter pagado."
        elif _gateway_step(context, order) != "claim" or (payment.get_payment_status(order) or "").lower() == "unknown":
            refused = "O pagamento desta venda está em conferência."
        if refused:
            raise PosIntentError(
                code="charge_not_created_release_refused",
                message=refused,
                field="payment",
                focus="payment",
                status=409,
                recovery="Confira a venda nas Últimas vendas. Para desfazer, use Cancelar com o gerente.",
            )
        cancelled = cancel(
            order,
            reason=COUNTER_SWITCH_REASON,
            actor=actor,
            extra_data={"cancellation_reason_key": "payment_not_confirmed"},
            expected_unpaid_intent_ref=str(payment_data.get("intent_ref") or ""),
        )
        if cancelled:
            # A cobrança hospedada que nasceu sem URL não é o ``intent_ref`` e o
            # ``on_cancelled`` não a vê: morre aqui, na mesma transação (falhou, nada muda).
            from shopman.payman import PaymentService

            from shopman.shop.services.payment import HOSTED_CHECKOUT_METHODS

            for row in PaymentService.get_by_order(order_ref).filter(status="pending", method__in=HOSTED_CHECKOUT_METHODS):
                if not (row.gateway_data or {}).get("checkout_url"):
                    PaymentService.cancel(row.ref, reason=COUNTER_SWITCH_REASON)
    if not cancelled:
        order.refresh_from_db()
        if order.status == Order.Status.CANCELLED:
            return
        raise PosIntentError(
            code="charge_not_created_release_refused",
            message="O pagamento desta venda mudou agora.",
            field="payment",
            focus="payment",
            status=409,
            recovery="Confira a venda nas Últimas vendas antes de cobrar de novo.",
        )
    logger.info("pos_charge_not_created_released order=%s actor=%s", order_ref, actor)


def rearm_charge_deadlines() -> int:
    """A varredura do ``maintenance_worker``: a venda de cobrança sozinha que perdeu o prazo ganha outro.

    Pedido do PDV (contexto da liquidação em aberto), NEW ou ACCEPTED, de Pix ou
    link sozinho, sem artefato e sem pagamento confirmado, sem ``payment.timeout`` vivo. E o de
    fora do PDV cuja cobrança falhou (``payment.error``): sem o erro, ninguém cobrou ainda.
    Aqui só se escolhem candidatos; quem decide, com o pedido travado, é
    :func:`hold_until_charge_deadline`. Devolve quantos rearmou.
    """
    open_contexts = IdempotencyKey.objects.filter(scope=SCOPE, status="in_progress").values("key")
    candidates = Order.objects.filter(
        Q(ref__in=open_contexts) | Q(data__payment__has_key="error"),
        status__in=[Order.Status.NEW, Order.Status.ACCEPTED],
        data__payment__method__in=["pix", "card", "link"],
    )
    rearmed = 0
    for order in candidates.iterator():
        if hold_until_charge_deadline(order):
            logger.warning("pos_charge_deadline_rearmed order=%s", order.ref)
            rearmed += 1
    return rearmed
