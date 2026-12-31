"""
Payment orchestration service.

Core: PaymentService (create_intent, authorize, capture, refund, cancel)
Adapter: get_adapter("payment", method=...) → payment_efi / payment_stripe / payment_mock

The contract between this service and the adapters is defined in
shopman.adapters.payment_types: adapters return PaymentIntent / PaymentResult
dataclasses, not dicts. This service consumes them by attribute access.

order.data["payment"] contract: {intent_ref, method} are the core keys.
Display keys (qr_code, copy_paste, client_secret, expires_at, amount_q) are also stored.
Payman is the live canonical source when an intent exists. Embedded status is
only a compatibility/read fallback for imported or legacy orders without an
intent.

Métodos sem gateway (``cash``, ``external``): o Payman também é o livro
deles (ADR-022). Quando a coleta é no terminal (``payment.collection ==
"terminal"``, escrito pelo PDV) o intent nasce capturado na venda via
``PaymentService.settle``; sem ``collection`` (loja online) ou com coleta na
entrega (COD) o dinheiro ainda não trocou de mãos e o intent nasce no acerto.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import timedelta
from importlib import import_module

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from shopman.utils.formatting import format_local

from shopman.shop.adapters import get_adapter, payment_method_disabled
from shopman.shop.adapters.payment_types import PaymentIntent, PaymentResult
from shopman.shop.services import order_composition, payment_deadline
from shopman.shop.services.refusals import OperatorRefusal

logger = logging.getLogger(__name__)


#: Formas que passam por GATEWAY REMOTO: a cobrança nasce numa rede que não é a
#: nossa, e a verdade volta por webhook. Fora daqui estão as formas do BALCÃO —
#: dinheiro, crédito e débito na maquininha física —, onde o operador atesta o
#: que aconteceu e não há webhook para esperar.
_GATEWAY_METHODS = frozenset({"pix", "card", "link"})

#: Das de gateway, as que vivem numa SESSÃO HOSPEDADA (Stripe Checkout): o
#: cliente abre uma URL e paga lá. O Pix fica de fora — a prova dele é o QR, e a
#: cobrança expira sozinha. São estas que têm `checkout_url` para mostrar e que a
#: reconciliação tardia sabe reconsultar.
#:
#: Público de propósito: o webhook do Stripe, o `reconcile_payments` e o
#: acompanhamento do cliente perguntam "é sessão hospedada?" a ESTE conjunto.
#: Enquanto cada um tinha o seu literal `"card"`, o `link` ficava de fora dos
#: três — pago no gateway e nunca capturado, sem rede contra webhook perdido e
#: sem botão de pagar para quem voltava ao pedido.
HOSTED_CHECKOUT_METHODS = frozenset({"card", "link"})

# Provider operations are routed by the gateway persisted on the Payman intent,
# not by today's shop setting.  A config flip must not send an old mock intent
# to Efí, nor an old Efí intent to the mock after rollback.
_PAYMENT_GATEWAY_ADAPTER_PATHS = {
    "efi": "shopman.shop.adapters.payment_efi",
    "mock": "shopman.shop.adapters.payment_mock",
    "stripe": "shopman.shop.adapters.payment_stripe",
}


def settles_without_gateway(method: str | None) -> bool:
    """True para os métodos que liquidam sem gateway (dinheiro, cobrança externa).

    Dono da lista é o Payman (``PaymentIntent.METHODS_WITHOUT_GATEWAY``); este
    helper existe para quem raciocina a partir do ``Order.data.payment.method``.
    Um intent desses nasce capturado na venda: não há webhook, autorização
    remota nem ``on_paid`` a recuperar (o pedido do PDV já roda o ciclo pelo
    ``payment.timing == "external"``).
    """
    from shopman.payman import PaymentIntent as PaymanIntent

    return str(method or "").strip().lower() in PaymanIntent.METHODS_WITHOUT_GATEWAY


def initiate(order) -> None:
    """
    Create a payment intent for the order.

    Resolves the adapter by payment method (from order.data["payment"]["method"]),
    calls adapter.create_intent(), then saves intent_ref and display data
    in order.data["payment"].

    Métodos sem gateway (``cash``/``external``) não têm adapter: quando a
    coleta é no terminal o intent nasce capturado (``settle_terminal_tenders``);
    fora disso não há intent a criar ainda.

    SYNC — needs the intent/QR data to show to the client.
    """
    payment_data = order.data.get("payment", {})
    method = payment_data.get("method")

    if not method:
        return

    if settles_without_gateway(method):
        if payment_data.get("intent_ref"):
            return
        settle_terminal_tenders(order)
        return

    # O total que vale AGORA: pedido editado enquanto novo (concierge, Gestor)
    # tem o total no ajuste, e o ``total_q`` selado é o de nascimento. Cobrar o
    # selado mandava ao cliente um Pix com o valor antigo (P0-6).
    amount_q = _charge_amount_q(order)
    adapter = get_adapter("payment", method=method)
    route_by_persisted_gateway = str(method).lower() == "pix"
    expected_gateway = (
        (_gateway_for_adapter(adapter) or "__unresolved__")
        if route_by_persisted_gateway
        else None
    )
    resume_creation = False

    # Idempotent only inside the same provider route.  On a config flip, an old
    # pending/authorized mock charge is kept for explicit reconciliation; it is
    # neither adopted by Efí nor silently cancelled/replaced.  Captured remains
    # a payment fact and is never charged again.
    if (intent_ref := payment_data.get("intent_ref")) and not _retire_intent_with_old_amount(
        order, payment_data=payment_data, method=method, amount_q=amount_q, intent_ref=intent_ref,
    ):
        return
    if intent_ref := payment_data.get("intent_ref"):
        persisted = _payman_intent(intent_ref)
        if (
            route_by_persisted_gateway
            and persisted is not None
            and persisted.status != "captured"
            and persisted.gateway != expected_gateway
        ):
            expected_label = (
                expected_gateway
                if expected_gateway != "__unresolved__"
                else "um adapter sem rota de gateway reconhecida"
            )
            _record_initiate_error(
                order,
                payment_data=payment_data,
                method=method,
                amount_q=amount_q,
                error=(
                    f"A cobrança pendente pertence ao gateway {persisted.gateway or 'local'}, "
                    f"mas Pix agora usa {expected_label}. Reconcilie a cobrança anterior antes de gerar outra."
                ),
            )
            return
        if (
            route_by_persisted_gateway
            and persisted is not None
            and persisted.gateway == "efi"
            and not _efi_intent_environment_matches_runtime(persisted)
        ):
            return
        hosted_resume = _hosted_intent_needs_creation_resume(persisted)
        if not (hosted_resume or _pix_intent_needs_creation_resume(persisted, expected_gateway=expected_gateway)):
            if (
                route_by_persisted_gateway
                and persisted is not None
                and persisted.gateway == "efi"
                and (persisted.gateway_data or {}).get("client_secret")
                and not (payment_data.get("copy_paste") or payment_data.get("qr_code"))
            ):
                _persist_intent(
                    order,
                    payment_data=payment_data,
                    method=method,
                    amount_q=amount_q,
                    intent=_payment_intent_from_payman(persisted),
                )
            return
        # A Efí já pode ter aceitado o PUT e falhado apenas ao buscar o QR. O
        # adapter tem um cursor durável (txid + loc) e sabe retomar no MESMO
        # intent. Reusar exatamente a chave original é o que impede outro PUT
        # e outra cobrança irmã.
        persisted_key = str(getattr(persisted, "idempotency_key", "") or "").strip()
        if not persisted_key:
            _record_initiate_error(
                order,
                payment_data=payment_data,
                method=method,
                amount_q=amount_q,
                error=(
                    ("A cobrança ficou sem link de pagamento" if hosted_resume else "A cobrança Pix ficou sem QR")
                    + " e não possui chave segura para retomada. Reconcilie a cobrança antes de tentar novamente."
                ),
            )
            return
        payment_data["idempotency_key"] = persisted_key
        resume_creation = True

    if not resume_creation:
        existing_intent = _existing_active_intent(
            order, method=method, amount_q=amount_q, gateway=expected_gateway,
        )
        if existing_intent:
            _persist_intent(order, payment_data=payment_data, method=method, amount_q=amount_q, intent=existing_intent)
            logger.info(
                "payment.initiate: reused existing %s intent %s for order %s",
                method,
                existing_intent.intent_ref,
                order.ref,
            )
            return

    if not adapter:
        logger.warning("payment.initiate: no adapter for method=%s", method)
        _record_initiate_error(
            order,
            payment_data=payment_data,
            method=method,
            amount_q=amount_q,
            error="Método de pagamento indisponível.",
        )
        return

    try:
        idempotency_key = _ensure_payment_idempotency_key(
            order,
            payment_data=payment_data,
            method=method,
            amount_q=amount_q,
        )
    except PaymentAttemptLookupUnavailable:
        # Sem conseguir ler as tentativas anteriores no Payman, qualquer chave
        # é um chute: a guardada pode estar envenenada por uma falha terminal
        # (o gateway repete a falha e o cliente não consegue pagar) e uma nova
        # pode ser irmã de uma cobrança viva. Não cobramos no escuro.
        _record_initiate_error(
            order,
            payment_data=payment_data,
            method=method,
            amount_q=amount_q,
            error="Não conseguimos conferir a cobrança anterior. Tente de novo em instantes.",
        )
        return
    adapter_config = _adapter_config(order, method=method)
    adapter_config["idempotency_key"] = idempotency_key
    try:
        intent = adapter.create_intent(
            order_ref=order.ref,
            amount_q=amount_q,
            currency="BRL",
            method=method,
            metadata={"method": method, "idempotency_key": idempotency_key},
            **adapter_config,
        )
    except Exception as exc:
        logger.error(
            "payment.initiate: create_intent failed for order %s method=%s: %s",
            order.ref,
            method,
            exc,
        )
        if resume_creation and _hosted_intent_burned(payment_data.get("intent_ref")):
            # O adapter queimou a geração que retomava (prazo que não cabe mais no
            # gateway): o pedido esquece a cobrança morta, e o próximo "tentar de
            # novo" nasce com a chave g+1 em vez de voltar a esta linha cancelada.
            _forget_intent_presentation(order, payment_data)
        existing_intent = _existing_active_intent(
            order, method=method, amount_q=amount_q, gateway=expected_gateway,
        )
        if existing_intent:
            _persist_intent(order, payment_data=payment_data, method=method, amount_q=amount_q, intent=existing_intent)
            if method == "pix" and not existing_intent.client_secret:
                _record_initiate_error(
                    order,
                    payment_data=dict((order.data or {}).get("payment") or {}),
                    method=method,
                    amount_q=amount_q,
                    error=str(exc),
                )
                return
            logger.warning(
                "payment.initiate: recovered existing %s intent %s for order %s after adapter error: %s",
                method,
                existing_intent.intent_ref,
                order.ref,
                exc,
            )
            return
        _record_initiate_error(
            order,
            payment_data=payment_data,
            method=method,
            amount_q=amount_q,
            error=str(exc),
        )
        return

    _persist_intent(order, payment_data=payment_data, method=method, amount_q=amount_q, intent=intent)
    logger.info(
        "payment.initiate: %s intent %s for order %s",
        method,
        intent.intent_ref,
        order.ref,
    )


_INTENT_PRESENTATION_KEYS = ("intent_ref", "idempotency_key", "qr_code", "copy_paste", "expires_at", "checkout_url")


def _charge_amount_q(order) -> int:
    """O valor da cobrança do pedido: o total efetivo, ou o saldo do Pix do balcão.

    O Pix do balcão de uma encomenda com parte paga cobra só o SALDO (#2917): o
    valor vem da marca dele (``counter_pix.charge_amount_q``). Fora disso, o total
    efetivo, como sempre.
    """
    from shopman.shop.services import counter_pix

    balance = counter_pix.charge_amount_q(order)
    return balance if balance is not None else order_composition.effective_total_q(order)


def _retire_intent_with_old_amount(order, *, payment_data: dict, method: str, amount_q: int, intent_ref: str) -> bool:
    """A cobrança viva do pedido tem o valor de antes da edição? Cancela e libera a nova.

    O cliente nunca pode ter na mão um QR com o valor errado: a cobrança
    pendente (ou autorizada) com valor diferente do total efetivo é cancelada no
    provedor (``cancel_stale_intents``, que só dá baixa local depois do sim do
    gateway) e o ``order.data["payment"]`` perde os dados dela, para o
    ``initiate`` abrir a cobrança com o valor novo.

    Devolve ``False`` quando a cobrança velha não pôde ser cancelada: o erro fica
    gravado no pedido e nada novo é criado (dois QR vivos com valores diferentes
    é pior do que nenhum). Cobrança capturada é fato e não se toca aqui.
    """
    persisted = _payman_intent(intent_ref)
    if persisted is None or persisted.status not in {"pending", "authorized"}:
        return True
    if int(persisted.amount_q or 0) == int(amount_q):
        return True
    cancel_stale_intents(order, keep_intent_ref="", reason="superseded_by_order_edit")
    refreshed = _payman_intent(intent_ref)
    if refreshed is None or refreshed.status in {"pending", "authorized"}:
        _record_initiate_error(
            order,
            payment_data=payment_data,
            method=method,
            amount_q=amount_q,
            error=(
                "A cobrança anterior tem o valor de antes da alteração e não pôde ser cancelada. "
                "Cancele essa cobrança antes de gerar outra."
            ),
        )
        return False
    logger.info(
        "payment.initiate: retired %s intent %s (amount %s) for order %s, new total %s",
        method, intent_ref, persisted.amount_q, order.ref, amount_q,
    )
    for key in _INTENT_PRESENTATION_KEYS:
        payment_data.pop(key, None)
    data = dict(order.data or {})
    data["payment"] = payment_data
    order.data = data
    order.save(update_fields=["data", "updated_at"])
    return True


def restore_existing_intent(order) -> bool:
    """Restore a persisted Payman intent to Order data without contacting a provider."""
    payment_data = dict((order.data or {}).get("payment") or {})
    method = payment_data.get("method")
    amount_q = _charge_amount_q(order)
    route_by_persisted_gateway = str(method or "").lower() == "pix"
    expected_gateway = (
        _gateway_for_adapter(get_adapter("payment", method=method)) or "__unresolved__"
        if route_by_persisted_gateway
        else None
    )
    if payment_data.get("intent_ref"):
        from shopman.payman import PaymentService

        try:
            intent = PaymentService.get(payment_data["intent_ref"])
        except Exception:
            logger.warning("payment.restore_existing_intent_failed order=%s", order.ref)
            return False
        return (
            intent.order_ref == order.ref
            and intent.method == method
            and intent.amount_q == amount_q
            and (
                not route_by_persisted_gateway
                or intent.status == "captured"
                or intent.gateway == expected_gateway
            )
        )
    existing = _existing_active_intent(
        order, method=method, amount_q=amount_q, gateway=expected_gateway,
    )
    if existing is None:
        return False
    _persist_intent(order, payment_data=payment_data, method=method, amount_q=amount_q, intent=existing)
    return True


def _persist_intent(
    order,
    *,
    payment_data: dict,
    method: str,
    amount_q: int,
    intent: PaymentIntent,
) -> None:
    from django.db import transaction
    from shopman.orderman.models import Order

    from shopman.shop.services.payment_provenance import confirmation_provenance

    # Financial provenance belongs to the persisted charge, not to a later
    # webhook payload.  Copy it as soon as the Efí intent exists so even a
    # pending sandbox order cannot appear as real revenue in Order-based BI.
    persisted_intent = _payman_intent(intent.intent_ref)
    provenance = confirmation_provenance(persisted_intent or intent)

    def persist_into(target) -> dict:
        locked_data = dict(target.data or {})
        current_payment = dict(locked_data.get("payment") or {})
        # Build payment data to save — intent_ref + method + display fields only.
        # Status is NOT stored here; Payman (PaymentService) is the canonical source.
        result = {
            **payment_data,
            **current_payment,
            "intent_ref": intent.intent_ref,
            "amount_q": amount_q,
            "method": method,
            **provenance,
        }
        result.pop("error", None)

        # Extract QR/client_secret data for UI display
        if method == "pix":
            qr_data = _extract_qr_data(intent)
            result["qr_code"] = (
                qr_data.get("imagemQrcode")
                or qr_data.get("qr_image")
                or qr_data.get("qr_code")
                or qr_data.get("qrcode")
            )
            result["copy_paste"] = (
                qr_data.get("brcode") or qr_data.get("copy_paste") or qr_data.get("qrcode")
            )
        elif method in HOSTED_CHECKOUT_METHODS:
            # Sessão hospedada (Stripe Checkout): a URL que o cliente abre para pagar.
            checkout_url = (intent.metadata or {}).get("checkout_url")
            if checkout_url:
                result["checkout_url"] = checkout_url
        # O prazo é de quem TEM prazo, não de um método: o QR do Pix e o link de
        # pagamento vencem, e os dois precisam dizer isso ao cliente ("vale até …")
        # e ao `payment.timeout` (logo abaixo). Enquanto a chave só era gravada no
        # ramo do Pix, o link nascia com prazo no Payman e sem prazo no pedido.
        if intent.expires_at:
            result["expires_at"] = intent.expires_at.isoformat()

        locked_data["payment"] = result
        target.data = locked_data
        target.save(update_fields=["data", "updated_at"])
        return locked_data

    # A confirmação pode chegar entre o PUT da cobrança e a busca/persistência
    # do QR. Leia o JSON canônico sob lock: recibos, e2e, captured_at e
    # provenance escritos pelo webhook vencem o snapshot anterior do initiate;
    # somente os artefatos de apresentação acima são atualizados por nós.
    if isinstance(order, Order) and getattr(order, "pk", None) is not None:
        with transaction.atomic():
            locked = Order.objects.select_for_update().get(pk=order.pk)
            persisted_data = persist_into(locked)
            if intent.expires_at:
                # Na mesma transação e sob a mesma trava: quem decide o prazo do pedido
                # (``pos_sale_recovery.hold_until_charge_deadline``) vê a cobrança já com o dela.
                _schedule_payment_timeout(locked, intent)
    else:
        # Adapter/service unit tests intentionally use lightweight Order
        # protocols. Preserve that supported seam without attempting a DB lock.
        persisted_data = persist_into(order)
        if intent.expires_at:
            _schedule_payment_timeout(order, intent)

    order.data = persisted_data
    _ack_payment_failed_alerts(order)


def settle_terminal_tenders(order) -> dict[str, str]:
    """Liquida no Payman o que o terminal recebeu, UM intent por método.

    É o que faz do Payman o livro de pagamentos de todos os métodos: receita
    por método sai daqui, não do JSON do pedido, e a reconciliação enxerga
    dinheiro. Devolve ``{method: intent_ref}`` só dos métodos liquidados aqui.

    Regras:
    - Só quando ``payment.collection == "terminal"``: é o PDV declarando que o
      valor foi recebido no balcão, no ato. Sem ``collection`` (loja online,
      WhatsApp) ou com ``on_delivery`` (COD) o dinheiro ainda não trocou de
      mãos, e o intent nasce no acerto, não aqui.
    - O valor de cada método é a SOMA dos seus tenders recebidos no terminal
      (o que ficou na gaveta depois do troco), nunca o que o cliente entregou
      nem o total do pedido.
    - ``cash``/``external`` liquidam sempre. ``pix``/``card`` só numa venda
      MISTA: ali não há gateway (o operador atestou o recebimento: QR estático,
      maquininha avulsa) e o intent nasce ``asserted_at_terminal``. Numa venda
      só de pix/cartão o caminho continua sendo o gateway (``initiate``).
    - Idempotente por método: repetir devolve o mesmo intent (chave estável
      no Payman + reaproveitamento do capturado quando o ``data`` não gravou).

    Grava ``tenders[i].intent_ref`` em cada linha do método e, quando o pedido
    tem UM método, também ``payment.intent_ref`` (contrato que o restante do
    orquestrador já lê). O ``payment.method`` continua sendo o do pedido.
    """
    payment_data = dict((order.data or {}).get("payment") or {})
    collection = str(payment_data.get("collection") or "").strip().lower()
    if collection != "terminal":
        return {}
    if str(getattr(order, "status", "") or "").lower() in {"cancelled", "returned"}:
        # Venda que morreu no próprio commit (gate de disponibilidade) não
        # recebeu dinheiro: liquidar aqui inventaria captura em pedido cancelado.
        return {}

    by_method = _terminal_amounts_by_method(order, payment_data=payment_data)
    if not by_method:
        return {}
    mixed = len(by_method) > 1

    from shopman.payman import PaymentService

    settled: dict[str, str] = {}
    for method, amount_q in by_method.items():
        gateway_method = not settles_without_gateway(method)
        if gateway_method and not mixed:
            continue  # pix/cartão sozinhos: gateway, via initiate()
        existing_ref = _existing_tender_intent_ref(payment_data, method=method)
        if existing_ref:
            settled[method] = existing_ref
            continue
        existing_intent = _existing_active_intent(
            order, method=method, amount_q=amount_q, gateway="",
        )
        if existing_intent and existing_intent.status == "captured":
            settled[method] = existing_intent.intent_ref
            logger.info(
                "payment.settle_terminal_tenders: reused captured %s intent %s for order %s",
                method,
                existing_intent.intent_ref,
                order.ref,
            )
            continue
        # Sem o valor na chave. Com ele, um total que mudasse entre duas
        # tentativas (falha parcial + reedição) gerava chave nova e um SEGUNDO
        # intent capturado do mesmo método no mesmo pedido — receita dobrada no
        # Payman com uma gaveta só, e linha imutável que ninguém apaga. Chave
        # estável por (pedido, método) deixa o `_require_idempotent_match` do
        # Payman acusar a divergência de valor, que é para isso que ele existe:
        # o erro sobe, o PDV registra `pos_sale_settlement_failed`, e a venda
        # fica sem intent — falta que a reconciliação diária aponta e um humano
        # conserta, ao contrário do dobro.
        idempotency_key = f"order-payment:{order.ref}:{method}:terminal"
        if method == "account":
            # Em conta: a obrigação nasce reconhecida (authorized), não paga. O
            # cliente já foi validado como elegível antes do commit (close_sale).
            intent = PaymentService.charge_to_account(
                order.ref,
                amount_q,
                customer_ref=str((order.data or {}).get("customer_ref") or ""),
                currency="BRL",
                idempotency_key=idempotency_key,
                gateway_data={"collection": "terminal", "terminal_ref": _terminal_ref(order)},
            )
        else:
            gateway_data = {"collection": "terminal", "terminal_ref": _terminal_ref(order)}
            if method == "pix":
                # Quem atestou o Pix que o provedor não viu (gesto "Recebi o Pix").
                gateway_data.update(_pix_confirmation(payment_data))
            intent = PaymentService.settle(
                order.ref,
                amount_q,
                method,
                currency="BRL",
                idempotency_key=idempotency_key,
                gateway_data=gateway_data,
                asserted_at_terminal=gateway_method,
            )
        settled[method] = intent.ref
        logger.info(
            "payment.settle_terminal_tenders: %s settled at terminal, intent %s for order %s",
            method,
            intent.ref,
            order.ref,
        )

    if settled:
        _persist_tender_intents(order, payment_data=payment_data, settled=settled, single=not mixed)
    return settled


def _pix_confirmation(payment_data: dict) -> dict:
    """``{pix_confirmed_by, pix_confirmed_at}`` da linha de Pix atestada, ou ``{}``."""
    for tender in payment_data.get("tenders") or []:
        if not isinstance(tender, dict) or str(tender.get("method") or "").strip().lower() != "pix":
            continue
        if tender.get("pix_confirmed_by"):
            return {
                "pix_confirmed_by": str(tender["pix_confirmed_by"]),
                "pix_confirmed_at": str(tender.get("pix_confirmed_at") or ""),
            }
    return {}


def _terminal_amounts_by_method(order, *, payment_data: dict) -> dict[str, int]:
    """Soma dos tenders recebidos no terminal, por método; sem tenders, o método do pedido pelo total."""
    tenders = [t for t in (payment_data.get("tenders") or []) if isinstance(t, dict)]
    totals: dict[str, int] = {}
    if not tenders:
        method = str(payment_data.get("method") or "").strip().lower()
        total_q = int(order.total_q or 0)
        if method and method != "mixed" and total_q > 0:
            totals[method] = total_q
        return totals
    for tender in tenders:
        method = str(tender.get("method") or "").strip().lower()
        if not method or str(tender.get("collection") or "terminal").strip().lower() != "terminal":
            continue
        try:
            amount_q = int(tender.get("amount_q") or 0)
        except (TypeError, ValueError):
            # O meio de pagamento atestado no balcão some da soma: o estorno e a
            # conciliação contam menos do que entrou.
            logger.warning(
                "payment.terminal_tender_amount_unreadable order=%s method=%s raw=%r",
                order.ref,
                method,
                tender.get("amount_q"),
            )
            continue
        if amount_q <= 0:
            continue
        totals[method] = totals.get(method, 0) + amount_q
    return totals


def _existing_tender_intent_ref(payment_data: dict, *, method: str) -> str:
    for tender in payment_data.get("tenders") or []:
        if not isinstance(tender, dict):
            continue
        if str(tender.get("method") or "").strip().lower() == method and tender.get("intent_ref"):
            return str(tender["intent_ref"])
    if len(_methods_of(payment_data)) <= 1 and payment_data.get("intent_ref"):
        return str(payment_data["intent_ref"])
    return ""


def _methods_of(payment_data: dict) -> set[str]:
    tenders = [t for t in (payment_data.get("tenders") or []) if isinstance(t, dict)]
    if tenders:
        return {str(t.get("method") or "").strip().lower() for t in tenders if t.get("method")}
    method = str(payment_data.get("method") or "").strip().lower()
    return {method} if method and method != "mixed" else set()


def _terminal_ref(order) -> str:
    return str(((order.data or {}).get("pos") or {}).get("terminal_ref") or "")


def _persist_tender_intents(order, *, payment_data: dict, settled: dict[str, str], single: bool) -> None:
    """Grava a ref do intent nas linhas de tender do método (e no topo, quando há um método só)."""
    result = dict(payment_data)
    tenders = [dict(t) for t in (result.get("tenders") or []) if isinstance(t, dict)]
    for tender in tenders:
        method = str(tender.get("method") or "").strip().lower()
        if method in settled and str(tender.get("collection") or "terminal").strip().lower() == "terminal":
            tender["intent_ref"] = settled[method]
    if tenders:
        result["tenders"] = tenders
    if single:
        ((method, ref),) = settled.items()
        result["intent_ref"] = ref
        result["method"] = method
    result.pop("error", None)
    data = dict(order.data or {})
    data["payment"] = result
    order.data = data
    order.save(update_fields=["data", "updated_at"])
    _ack_payment_failed_alerts(order)


def capture(order) -> None:
    """
    Capture a previously authorized payment via adapter.

    Reads intent_ref from order.data["payment"] and calls adapter.capture().
    Uses Payman (PaymentService) as idempotency source.

    SYNC — capture must succeed.
    """
    from django.db import transaction
    from shopman.orderman.models import Order

    if not isinstance(order, Order):
        # Unit-level adapters also use a lightweight Order protocol. The real
        # orchestration path below always receives the persisted model.
        _capture_once(order)
        return

    # Serialize the final Payman check and adapter call by the canonical order.
    # This keeps two lifecycle workers from both issuing a capture. A process
    # crash after provider acceptance still requires provider reconciliation;
    # the row lock does not claim otherwise.
    with transaction.atomic():
        locked = Order.objects.select_for_update().get(pk=order.pk)
        _capture_once(locked)
        order.data = locked.data
    if capture_failure(order) is not None:
        request_new_payment_after_capture_failure(order)


def _capture_once(order) -> None:
    """Capture after the caller has acquired the canonical Order lock."""
    data = dict(order.data or {})
    payment_data = dict(data.get("payment") or {})
    intent_ref = payment_data.get("intent_ref")

    if not intent_ref or payment_data.get("transaction_id"):
        return

    # Payman is authoritative, and persisted callers make this check under lock.
    if _payman_intent_captured(intent_ref):
        return

    method = payment_data.get("method", "pix")
    adapter = _adapter_for_persisted_intent(intent_ref, method=method)
    if not adapter:
        return

    result = adapter.capture(intent_ref)
    if result.success:
        payment_data["transaction_id"] = result.transaction_id
        # A cobrança que passou apaga a recusa anterior: a tela deixa de dizer
        # que o cartão não foi cobrado.
        payment_data.pop(CAPTURE_FAILURE_KEY, None)
        if isinstance(getattr(result, "card_funding", None), str):
            payment_data["card_funding"] = result.card_funding
        data["payment"] = payment_data
        order.data = data
        order.save(update_fields=["data", "updated_at"])
        _ack_payment_failed_alerts(order)
        cancel_stale_intents(order, keep_intent_ref=intent_ref)
        # A cobrança no aceite é um fato do histórico: sem esta linha, o Gestor
        # mostrava a autorização e nada mais, como se o cartão nunca tivesse
        # sido cobrado (beta 06/11, F4). O protocolo leve dos adapters (sem
        # histórico) fica de fora.
        if hasattr(order, "emit_event"):
            order.emit_event(
                event_type="payment.captured",
                actor="payment.capture",
                payload={
                    "method": method,
                    "amount_q": int(getattr(result, "amount_q", None) or order_composition.effective_total_q(order)),
                    "intent_ref": intent_ref,
                },
            )

        logger.info("payment.capture: captured %s for order %s", intent_ref, order.ref)
        return

    # A captura recusada fica observável e continua recuperável.
    logger.error(
        "payment.capture_failed order=%s intent=%s method=%s code=%s",
        order.ref,
        intent_ref,
        method,
        result.error_code,
    )
    _record_capture_failure(order, payment_data=payment_data, intent_ref=intent_ref, method=method, result=result)
    _alert_capture_failed(order, intent_ref=intent_ref, method=method, result=result)


#: ``order.data["payment"][CAPTURE_FAILURE_KEY]``: a cobrança do cartão autorizado
#: foi recusada no aceite. É o fato que o acompanhamento e o Gestor leem para
#: dizer a mesma coisa (beta 06/11): sem ele, o cliente lia "Cartão autorizado"
#: e o Gestor "Aguardando pagamento", com o dinheiro que não entrou.
CAPTURE_FAILURE_KEY = "capture_failure"


def _record_capture_failure(order, *, payment_data: dict, intent_ref: str, method: str, result) -> None:
    """Grava ``{code, at, intent_ref}`` da captura recusada e o fato no histórico."""
    code = str(getattr(result, "error_code", "") or "capture_failed")[:64]
    payment_data[CAPTURE_FAILURE_KEY] = {
        "code": code,
        "at": timezone.now().isoformat(),
        "intent_ref": intent_ref,
    }
    data = dict(order.data or {})
    data["payment"] = payment_data
    order.data = data
    if not hasattr(order, "save"):
        return
    order.save(update_fields=["data", "updated_at"])
    if hasattr(order, "emit_event"):
        order.emit_event(
            event_type="payment.capture_failed",
            actor="payment.capture",
            payload={"method": method, "intent_ref": intent_ref, "code": code},
        )


#: ``order.data["payment"][REPAYMENT_KEY]``: a cobrança do cartão falhou depois
#: do aceite e o cliente foi chamado a pagar de novo (decisão do dono, 07/11).
REPAYMENT_KEY = "repayment"


def request_new_payment_after_capture_failure(order) -> bool:
    """A cobrança do cartão não passou depois do aceite: pede um pagamento novo.

    Decisão do dono (07/11/2026): o pedido fica em espera, transparente para a
    casa, e só segue quando o pagamento for confirmado. A espera é a que o Core
    já tem para o pedido aceito sem captura: o avanço fica barrado
    (``PAYMENT_NOT_CAPTURED``), a cozinha não recebe nada, o ``payment.timeout``
    cancela no prazo e o ``on_paid`` retoma do aceite quando o dinheiro entra.

    Aqui só se troca a cobrança: a autorização velha é anulada no gateway (a
    reserva sai do cartão do cliente) e uma cobrança nova nasce, com prazo.
    Se a anulação falhar, nada novo é criado: duas reservas no cartão do cliente
    é pior que nenhuma, e o pedido segue em "Cobrança recusada" com o alerta.

    Devolve ``True`` quando a cobrança nova foi aberta.
    """
    failure = capture_failure(order)
    if failure is None:
        return False
    old_intent_ref = str(failure.get("intent_ref") or "")
    cancel(order, reason="capture_failed")
    if (get_payment_status(order) or "").lower() == "authorized":
        logger.warning("payment.repayment_skipped_hold_still_active order=%s intent=%s", order.ref, old_intent_ref)
        return False

    payment_data = dict((order.data or {}).get("payment") or {})
    for key in _INTENT_PRESENTATION_KEYS:
        payment_data.pop(key, None)
    payment_data.pop("last_decline", None)
    payment_data[REPAYMENT_KEY] = {
        "after_intent_ref": old_intent_ref,
        "requested_at": timezone.now().isoformat(),
    }
    if payment_method_disabled(payment_data.get("method")) and _channel_accepts_pix(order):
        # Cartão desligado no deploy: o pagamento novo nasce em Pix. Uma cobrança
        # de cartão aqui não nasceria, e o pedido aceito esperaria sem prazo.
        payment_data["method"] = "pix"
    data = dict(order.data or {})
    data["payment"] = payment_data
    order.data = data
    order.save(update_fields=["data", "updated_at"])
    initiate(order)
    _stamp_repayment_terms(order)
    order.emit_event(
        event_type="payment.repayment_requested",
        actor="payment.capture",
        payload={"after_intent_ref": old_intent_ref, "intent_ref": str(((order.data or {}).get("payment") or {}).get("intent_ref") or "")},
    )
    return True


def _channel_accepts_pix(order) -> bool:
    from shopman.shop.config import ChannelConfig

    return "pix" in ChannelConfig.for_channel(order.channel_ref).payment.available_methods


def _stamp_repayment_terms(order) -> None:
    """Guarda no ``repayment`` o prazo da cobrança nova e se o canal aceita Pix.

    O prazo é UM só para o novo pagamento: trocar para Pix não estica o relógio
    (``_adapter_config`` lê ``deadline_at``). ``pix_allowed`` decide se a tela e o
    aviso podem oferecer o Pix.
    """
    from shopman.shop.services.order_helpers import merge_order_data

    payment_data = (order.data or {}).get("payment") or {}
    repayment = dict(payment_data.get(REPAYMENT_KEY) or {})
    if not repayment:
        return
    repayment["deadline_at"] = str(payment_data.get("expires_at") or "")
    repayment["pix_allowed"] = _channel_accepts_pix(order)
    merge_order_data(order, {REPAYMENT_KEY: repayment}, block="payment")


#: Por que a troca para Pix foi recusada (a tela mostra ``message``).
class RepaymentSwitchRefused(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def switch_repayment_to_pix(order) -> None:
    """O cliente escolheu pagar o novo pagamento com Pix (decisão do dono, 07/11).

    Só na espera do novo pagamento de cartão, com Pix aceito no canal. A cobrança
    de cartão aberta é cancelada no gateway ANTES de o Pix nascer: duas cobranças
    abertas para o mesmo pedido deixariam o cliente pagar duas vezes. O Pix vale
    até o mesmo prazo (``repayment.deadline_at``); dali em diante o fluxo é o do
    Pix de sempre (confirmou, ``on_paid`` segue; venceu, ``payment.timeout`` cancela).
    """
    from shopman.orderman.models import Order

    repayment = awaiting_repayment(order)
    payment_data = dict((order.data or {}).get("payment") or {})
    if order.status != Order.Status.ACCEPTED or repayment is None:
        raise RepaymentSwitchRefused("not_awaiting_repayment", "Este pedido não está esperando um novo pagamento.")
    if str(payment_data.get("method") or "").lower() == "pix":
        return
    if not repayment.get("pix_allowed"):
        raise RepaymentSwitchRefused("pix_unavailable", "O Pix não está disponível para este pedido.")

    card_intent_ref = str(payment_data.get("intent_ref") or "")
    cancel(order, reason="switched_to_pix")
    if (get_payment_status(order) or "").lower() not in {"cancelled", "failed", ""}:
        logger.warning("payment.switch_to_pix_card_still_open order=%s intent=%s", order.ref, card_intent_ref)
        raise RepaymentSwitchRefused(
            "card_charge_still_open",
            "Não conseguimos fechar a cobrança do cartão agora. Tente de novo em instantes.",
        )

    payment_data = dict((order.data or {}).get("payment") or {})
    for key in _INTENT_PRESENTATION_KEYS:
        payment_data.pop(key, None)
    payment_data.pop("last_decline", None)
    payment_data.pop("error", None)
    payment_data["method"] = "pix"
    data = dict(order.data or {})
    data["payment"] = payment_data
    order.data = data
    order.save(update_fields=["data", "updated_at"])
    initiate(order)
    order.emit_event(
        event_type="payment.method_changed",
        actor="customer",
        payload={"from": "card", "to": "pix", "cancelled_intent_ref": card_intent_ref},
    )


def awaiting_repayment(order) -> dict | None:
    """O pedido espera o pagamento NOVO pedido depois da cobrança recusada.

    ``{after_intent_ref, requested_at}`` enquanto a cobrança nova está aberta e o
    dinheiro não entrou; ``None`` depois da captura (``transaction_id``) ou fora
    desse caminho.
    """
    payment_data = (getattr(order, "data", None) or {}).get("payment") or {}
    repayment = payment_data.get(REPAYMENT_KEY)
    if not isinstance(repayment, dict) or payment_data.get("transaction_id"):
        return None
    if str(payment_data.get("intent_ref") or "") == str(repayment.get("after_intent_ref") or ""):
        return None
    # A captura pode entrar por caminhos que não gravam ``transaction_id`` no
    # pedido (conferência com o gateway): o Payman é quem diz se pagou.
    if has_sufficient_captured_payment(order) is True:
        return None
    return repayment


def capture_failure(order) -> dict | None:
    """A recusa da cobrança ainda de pé: ``{code, at, intent_ref}`` ou ``None``.

    Só vale enquanto o pagamento não entrou e a recusa é do intent atual: uma
    cobrança nova (outro intent) não herda a recusa da anterior.
    """
    payment_data = (getattr(order, "data", None) or {}).get("payment") or {}
    failure = payment_data.get(CAPTURE_FAILURE_KEY)
    if not isinstance(failure, dict) or payment_data.get("transaction_id"):
        return None
    if str(failure.get("intent_ref") or "") != str(payment_data.get("intent_ref") or ""):
        return None
    return failure


def _alert_capture_failed(order, *, intent_ref: str, method: str, result) -> None:
    """Alerta no Gestor para captura recusada pelo gateway.

    Reusa o tipo ``payment_failed`` de propósito: o modelo o define como
    "cobrança que não passou", e é exatamente o que é. Ganha de graça o
    fechamento automático — ``_ack_payment_failed_alerts`` roda na captura
    bem-sucedida, então a rodada da reconciliação que finalmente conseguir
    apaga o alerta sozinha, sem ninguém ter de reconhecer à mão o que já se
    resolveu.
    """
    from shopman.shop.services.observability import create_operator_alert

    detail = str(getattr(result, "message", "") or getattr(result, "error_code", "") or "")[:200]
    create_operator_alert(
        type="payment_failed",
        severity="error",
        message=(
            f"Não foi possível capturar o pagamento {method.upper()} do pedido "
            f"{order.ref} ({intent_ref}). O cliente autorizou e o dinheiro NÃO "
            "entrou; o pedido segue barrado em 'Cobrança recusada'. Confira "
            f"no painel do gateway antes de entregar. Erro: {detail}"
        ),
        order_ref=order.ref,
        dedupe_key=f"payment_capture_failed:{order.ref}:{intent_ref}",
    )


def refund(
    order,
    *,
    amount_q: int | None = None,
    idempotency_key: str | None = None,
    _from_directive: bool = False,
) -> None:
    """
    Refund payment for the order (o estorno que o SISTEMA consegue fazer sozinho).

    Sem intent não há o que estornar (pedido ainda não liquidado, COD por
    acertar, pedido legado): no-op. Com intent de gateway (pix, cartão), o
    gateway devolve e o Payman registra. ``external``/pix atestado no balcão
    não têm gateway: o Payman registra o estorno como fato declarado, como a
    captura foi.

    ⚠️ **Dinheiro NÃO se estorna aqui.** Cancelar não é devolver: às 22h o
    gestor cancela e ninguém abriu gaveta nenhuma. Dizer ``REFUND`` nesse
    instante afirmaria que o dinheiro voltou ao cliente sem ter voltado, e o
    livro-caixa (cashman) ficaria sem a linha, que é exatamente o que a
    reconciliação cruzada acusa. O intent em dinheiro fica ``captured`` e o
    pedido cancelado aparece em ``pending_cash_refunds`` até alguém, com turno
    aberto, entregar o dinheiro e chamar ``refund_cash`` (Payman + linha
    ``refund`` no turno, na mesma transação).
    Uses Payman (PaymentService) as idempotency source.

    ⚠️ **Maquininha também NÃO se estorna aqui** (crédito, débito, cobrança
    externa, pix/cartão atestados no balcão). A captura foi atestada pelo
    operador, e o estorno só existe depois que alguém o faz NA maquininha, no
    cartão do cliente. Gravar ``REFUND`` no cancel dizia "estornado" com o
    cliente ainda cobrado (P0-2, 13/10/2026). O intent fica ``captured`` e o
    pedido aparece em ``pending_card_machine_refunds`` (PDV) e num aviso no
    Gestor até o "Estornei na maquininha" (:func:`record_card_machine_refund`).

    ``amount_q`` limita o estorno (devolução PARCIAL); ``None`` estorna o saldo
    reembolsável inteiro. O valor nunca excede o saldo do Payman.

    ``idempotency_key`` torna o estorno idempotente ponta a ponta: o gateway
    reapresenta a MESMA devolução num retry e o Payman deduplica por gateway_id.
    Default: ``order-refund:{order.ref}`` (bom p/ o estorno total do cancel);
    a devolução PARCIAL passa uma chave por-devolução (return:{ref}:{idx}).

    SYNC — direct refund.
    """
    payment_data = (order.data or {}).get("payment", {})

    if idempotency_key is None:
        idempotency_key = f"order-refund:{order.ref}"
    requested_q = amount_q

    # Pedido não retirado: "devolve tudo" vira "devolve o que não ficou com a
    # loja" (:func:`retained_q`). Quem passa ``amount_q`` (devolução parcial,
    # retry da directive com o valor já decidido) segue mandando.
    if amount_q is None:
        amount_q = refund_ceiling_q(order)

    # Todo intent capturado do pedido, não só o ``payment.intent_ref``: a venda
    # mista do terminal tem um intent por método, e o cancel dela devolve todos.
    # A fonte é o Payman (livro), não o JSON: pedido antigo sem tenders com
    # intent_ref cai no mesmo laço.
    # Venda em conta cancelada: a dívida morre com ela (authorized → cancelled).
    # Não é estorno (nada foi pago); é o intent deixando de contar no saldo.
    #
    # Venda SÓ em conta com valor decidido (devolução de parte, não retirado com
    # perda): a dívida perde só aquela parte (#2606, #2697). O resto do pedido
    # continua devido.
    #
    # Venda MISTA (conta + outra forma, #3151, decisão da coordenação de
    # 21/11/2026): a DÍVIDA sai primeiro. O cliente deixa de dever antes de
    # qualquer dinheiro sair do caixa; só o que passa da dívida volta pelo meio
    # em que entrou.
    if _pays_on_account(payment_data):
        decided = requested_q is not None or retained_q(order) > 0
        if not decided:
            _cancel_open_account_intents(order)
        elif pays_only_on_account(payment_data):
            forgive_q = requested_q if requested_q is not None else max(0, open_account_debt_q(order) - retained_q(order))
            reduce_account_debt(order, forgive_q, idempotency_key=idempotency_key)
        elif requested_q is not None:
            from_account_q = reduce_account_debt(order, requested_q, idempotency_key=idempotency_key)
            amount_q = max(0, int(requested_q) - from_account_q)
        else:
            # Não retirado com perda: o devolvível (``refund_q`` do bloco) sai da
            # conta primeiro; o dinheiro que volta é o teto de sempre (capturado
            # menos retido), que já desconta a parte da conta.
            block = (order.data or {}).get("no_show") or {}
            reduce_account_debt(order, int(block.get("refund_q") or 0), idempotency_key=idempotency_key)
    intents = _gateway_refund_intents(order, payment_data=payment_data)
    try:
        _refund_gateway_intents(
            order, intents, amount_q=amount_q, idempotency_key=idempotency_key, _from_directive=_from_directive,
        )
    finally:
        announce_card_machine_refund(order)


def _gateway_refund_intents(order, *, payment_data: dict) -> list[tuple[str, str]]:
    """``[(method, intent_ref)]`` que o estorno do pedido devolve pelo gateway.

    Fora: dinheiro, maquininha e o que foi atestado no balcão (não têm gateway).
    """
    from shopman.shop.services.order_edit import CARD_MACHINE_METHODS

    return [
        (method, ref)
        for method, ref in _refundable_intents(order, payment_data=payment_data)
        if method != "cash" and method not in CARD_MACHINE_METHODS and not _asserted_at_terminal(ref)
    ]


def _intent_refund_key(idempotency_key: str, intents, intent_ref: str) -> str:
    """A chave de UM intent no estorno do pedido.

    Um intent só mantém a chave histórica (retries antigos continuam
    deduplicando); com vários, cada estorno tem a sua.
    """
    return idempotency_key if len(intents) == 1 else f"{idempotency_key}:{intent_ref}"


def order_refund_gateway_key(order, intent_ref: str, *, idempotency_key: str | None = None) -> str:
    """A chave que o estorno AUTOMÁTICO do pedido apresentou ao gateway para ``intent_ref``.

    É a mesma regra de :func:`refund` (chave padrão ``order-refund:{ref}``, ou a
    que a directive carregou). Serve a quem precisa REAPRESENTAR aquele estorno
    em vez de abrir outro: a tentativa que ficou sem resposta do gateway pode
    ter saído, e só a mesma chave o faz devolver a mesma devolução.
    """
    payment_data = (order.data or {}).get("payment", {})
    base = idempotency_key or f"order-refund:{order.ref}"
    return _intent_refund_key(base, _gateway_refund_intents(order, payment_data=payment_data), intent_ref)


def _refund_gateway_intents(order, intents, *, amount_q, idempotency_key, _from_directive) -> None:
    remaining_q = amount_q
    for method, intent_ref in intents:
        if remaining_q is not None and remaining_q <= 0:
            return
        refunded_q = _refund_intent(
            order,
            intent_ref=intent_ref,
            method=method,
            amount_q=remaining_q,
            idempotency_key=_intent_refund_key(idempotency_key, intents, intent_ref),
            _from_directive=_from_directive,
        )
        if remaining_q is not None:
            remaining_q -= refunded_q


def _pays_on_account(payment_data: dict) -> bool:
    if str(payment_data.get("method") or "").lower() == "account":
        return True
    return any(
        str(t.get("method") or "").lower() == "account"
        for t in (payment_data.get("tenders") or [])
        if isinstance(t, dict)
    )


def pays_only_on_account(payment_data: dict) -> bool:
    """A venda foi INTEIRA para a conta da casa (sem outra forma de pagamento junto)?"""
    tenders = [t for t in (payment_data.get("tenders") or []) if isinstance(t, dict) and int(t.get("amount_q") or 0)]
    if tenders:
        return all(str(t.get("method") or "").lower() == "account" for t in tenders)
    return str(payment_data.get("method") or "").lower() == "account"


def _open_account_intents(order):
    from shopman.payman import PaymentIntent, PaymentService

    return PaymentService.get_by_order(order.ref).filter(
        method=PaymentIntent.Method.ACCOUNT, status=PaymentIntent.Status.AUTHORIZED,
    )


def open_account_debt_q(order) -> int:
    """O que o cliente ainda deve deste pedido na conta da casa (intents ``account`` em aberto)."""
    return sum(int(intent.amount_q) for intent in _open_account_intents(order))


def account_debt_settled(order) -> bool:
    """A conta deste pedido já foi acertada (algum intent ``account`` capturado)?"""
    from shopman.payman import PaymentIntent, PaymentService

    return PaymentService.get_by_order(order.ref).filter(
        method=PaymentIntent.Method.ACCOUNT, status=PaymentIntent.Status.CAPTURED,
    ).exists()


def reduce_account_debt(order, amount_q: int, *, idempotency_key: str) -> int:
    """Abate ``amount_q`` da dívida em conta DESTE pedido; devolve quanto abateu.

    O Payman não encolhe um intent autorizado. O abatimento é o que a casa já faz
    com a conta: o intent em aberto é cancelado e o que continua devido nasce de
    novo, em conta, para o mesmo cliente (``charge_to_account``). A dívida segue
    derivada dos intents, sem tabela de saldo, e o Payman fica intocado.

    Do mais novo para o mais antigo: a parte mais recente da conta sai primeiro.

    Idempotente pela chave: o abatimento grava o evento ``account_debt_reduced``
    com a chave, na mesma transação. A mesma chave de novo (retry, directive)
    acha o evento e devolve o MESMO valor, sem abater outra vez. Devolver o valor
    (e não zero) importa na venda mista: quem chama desconta a parte da conta do
    dinheiro que volta, e zero no retry devolveria o valor inteiro em dinheiro.
    """
    from shopman.payman import PaymentService

    remaining_q = max(0, int(amount_q or 0))
    if remaining_q <= 0:
        return 0
    done = account_debt_reduced_q(order, idempotency_key)
    if done is not None:
        return done
    reduced_q = 0
    with transaction.atomic():
        for intent in _open_account_intents(order).select_for_update().order_by("-id"):
            if remaining_q <= 0:
                break
            take_q = min(remaining_q, int(intent.amount_q))
            rest_q = int(intent.amount_q) - take_q
            PaymentService.cancel(intent.ref, reason="account_reduced")
            if rest_q > 0:
                PaymentService.charge_to_account(
                    order.ref,
                    rest_q,
                    customer_ref=str((intent.gateway_data or {}).get("customer_ref") or ""),
                    currency=intent.currency or "BRL",
                    idempotency_key=f"{idempotency_key}:{intent.ref}",
                    gateway_data={
                        **{k: v for k, v in (intent.gateway_data or {}).items() if k != "customer_ref"},
                        "reduced_from": intent.ref,
                    },
                )
            remaining_q -= take_q
            reduced_q += take_q
        if reduced_q > 0:
            # Na mesma transação do abatimento: é a marca de idempotência.
            order.emit_event(
                event_type="account_debt_reduced",
                actor="system",
                payload={"method": "account", "amount_q": reduced_q, "idempotency_key": idempotency_key},
            )
    logger.info("payment.reduce_account_debt order=%s reduced_q=%s key=%s", order.ref, reduced_q, idempotency_key)
    return reduced_q


def account_debt_reduced_q(order, idempotency_key: str) -> int | None:
    """Quanto o abatimento com esta chave já tirou da conta, ou ``None`` se não houve."""
    event = (
        order.events.filter(type="account_debt_reduced", payload__idempotency_key=idempotency_key)
        .order_by("pk")
        .values_list("payload", flat=True)
        .first()
    )
    if event is None:
        return None
    return max(0, int((event or {}).get("amount_q") or 0))


def money_tender_methods(payment_data: dict) -> list[str]:
    """As formas de dinheiro de uma venda (tudo que não é a conta da casa), na ordem dos tenders."""
    methods = []
    for tender in payment_data.get("tenders") or []:
        if not isinstance(tender, dict) or not int(tender.get("amount_q") or 0):
            continue
        method = str(tender.get("method") or "").lower()
        if method and method != "account" and method not in methods:
            methods.append(method)
    return methods


def _cancel_open_account_intents(order) -> None:
    from shopman.payman import PaymentIntent, PaymentService

    for intent in PaymentService.get_by_order(order.ref).filter(
        method=PaymentIntent.Method.ACCOUNT, status=PaymentIntent.Status.AUTHORIZED
    ):
        try:
            PaymentService.cancel(intent.ref, reason="order_cancelled")
        except Exception:
            logger.warning(
                "payment.refund: account intent %s cancel failed order=%s", intent.ref, order.ref, exc_info=True
            )


def _refundable_intents(order, *, payment_data: dict) -> list[tuple[str, str]]:
    """``[(method, intent_ref)]`` capturados do pedido, dinheiro primeiro.

    Dinheiro primeiro porque uma devolução parcial devolve o que está na mão:
    o operador entrega nota, não estorna cartão pela metade.
    """
    try:
        from shopman.payman import PaymentService

        intents = list(
            PaymentService.get_by_order(order.ref).filter(status__in={"captured", "refunded"}).order_by("id")
        )
    # O fallback abaixo devolve UM intent legado; um pedido com mais de uma
    # cobrança capturada perde as demais e a devolução sai pela metade.
    except Exception:
        logger.warning("payment.refund: intent lookup failed order=%s", order.ref, exc_info=True)
        intents = []
    if not intents:
        legacy_ref = payment_data.get("intent_ref")
        return [(str(payment_data.get("method") or "pix"), legacy_ref)] if legacy_ref else []
    return sorted(((i.method, i.ref) for i in intents), key=lambda pair: (pair[0] != "cash", pair[1]))


@dataclass(frozen=True)
class PendingCashRefund:
    """Dinheiro que ainda não saiu de nenhuma gaveta: venda cancelada ou devolvida, ou encomenda reduzida."""

    order_ref: str
    amount_q: int
    intent_refs: tuple[str, ...]
    cancelled_at: str  # ISO datetime, "" quando o pedido não guarda (ou não foi cancelado)
    customer_name: str
    channel_ref: str
    #: Por que o dinheiro volta (:func:`refund_reason`): ``cancelled`` e
    #: ``returned`` devolvem tudo; ``partial_return`` (devolução de parte da venda)
    #: e ``reduced`` (encomenda editada que ficou mais barata) devolvem a diferença.
    reason: str = "cancelled"


#: Status em que o pedido devolve TUDO o que entrou (a venda deixou de existir).
_REFUND_ALL_STATUSES = frozenset({"cancelled", "returned"})


def _returned_q(order) -> int:
    """Quanto as devoluções PARCIAIS já registradas tiram do que o pedido vale."""
    from shopman.shop.handlers.returns import returned_total_q

    return returned_total_q(order.data)


def retained_q(order) -> int:
    """Quanto do capturado FICA com a loja num pedido encerrado como não retirado.

    A régua é uma só e mora no bloco ``order.data["no_show"]`` (WP-G11, "o
    dinheiro segue o produto"): o valor das linhas que se perderam. Sem o
    bloco, zero: um cancelado comum devolve tudo, como sempre.
    """
    block = (order.data or {}).get("no_show")
    if not isinstance(block, dict):
        return 0
    try:
        return max(0, int(block.get("retained_q") or 0))
    except (TypeError, ValueError):
        # O bloco do não retirado existe e o retido não se lê: o estorno devolve
        # tudo, inclusive o que era da loja. A conciliação precisa ver isto.
        logger.warning(
            "payment.retained_q_unreadable order=%s raw=%r", getattr(order, "ref", ""), block.get("retained_q")
        )
        return 0


def refund_ceiling_q(order, *, payment_reads=None) -> int | None:
    """O teto do que AINDA volta ao cliente num pedido com valor retido.

    ``capturado líquido − retido``, nunca negativo: cada estorno que sai baixa o
    capturado, então o teto encolhe sozinho e a segunda chamada não devolve de
    novo. ``None`` quando não há retido (sem teto: o pedido devolve tudo).

    Payman mudo devolve ``0``: sem saber quanto entrou, não se devolve o que
    pode ser da loja. A conciliação do dia acusa o saldo que sobrar.
    """
    kept_q = retained_q(order)
    if kept_q <= 0:
        return None
    captured = captured_balance_q(order, payment_reads=payment_reads)
    if captured is None:
        logger.warning("payment.refund_ceiling_unreadable order=%s", order.ref)
        return 0
    return max(0, captured - kept_q)


def refund_reason(order) -> str:
    """Por que o dinheiro do pedido volta ao cliente.

    ``cancelled`` · ``not_picked_up`` (pedido pronto que o cliente não veio
    buscar, encerrado pelo Gestor: volta só o que não ficou com a loja) ·
    ``returned`` (devolução total) · ``partial_return`` (devolução de parte da
    venda) · ``reduced`` (encomenda que ficou mais barata).
    """
    status = str(order.status)
    if status in _REFUND_ALL_STATUSES:
        if status == "returned":
            return "returned"
        return "not_picked_up" if isinstance((order.data or {}).get("no_show"), dict) else "cancelled"
    return "partial_return" if (order.data or {}).get("returns") else "reduced"


def overpaid_q(order, *, payment_reads=None) -> int:
    """Quanto entrou A MAIS do que o pedido vale agora — o que falta devolver.

    O pedido vivo vale o total efetivo (``order_composition``, a encomenda
    editada) menos as devoluções PARCIAIS registradas (``returns``). O que foi
    capturado acima disso volta ao cliente. Venda cancelada/devolvida inteira
    não passa por aqui — ela devolve tudo. ``0`` quando não há o que devolver ou
    o Payman não respondeu.
    """
    from shopman.shop.services import order_composition

    if str(order.status) in _REFUND_ALL_STATUSES:
        return 0
    captured = captured_balance_q(order, payment_reads=payment_reads)
    if captured is None:
        return 0
    kept_q = max(0, order_composition.effective_total_q(order) - _returned_q(order))
    return max(0, captured - kept_q)


def _held_refund_balance(intents) -> tuple[int, list[str]]:
    from shopman.payman import PaymentService

    refs = []
    balance_q = 0
    for intent in intents:
        net = PaymentService.captured_total(intent.ref) - PaymentService.refunded_total(intent.ref)
        if net > 0:
            balance_q += net
            refs.append(intent.ref)
    return balance_q, refs


@dataclass(frozen=True)
class CancelledMoney:
    """O que aconteceu com o dinheiro de um pedido cancelado, lido do Payman.

    ``outcome``:

    - ``refunded``: entrou dinheiro e ele já voltou inteiro;
    - ``refund_requested``: entrou dinheiro e a devolução ainda não fechou;
    - ``card_hold_released``: o cartão foi autorizado e a reserva foi desfeita;
    - ``nothing_charged``: nenhum dinheiro entrou.

    ``late_pix`` marca o Pix que chegou depois de a cobrança morrer
    (``pix_confirmation._book_pix_outside_charge``): o cliente pagou, mas tarde.
    """

    outcome: str
    amount_q: int = 0
    method: str = ""  # pix | card
    late_pix: bool = False


_HOSTED_CARD_METHODS = frozenset({"card", "link"})


def cancelled_money(order) -> CancelledMoney | None:
    """Conta o destino do dinheiro de um pedido digital cancelado. Só LÊ.

    Soma TODOS os intents do pedido, e não só o ``payment.intent_ref``: o Pix
    que chega depois do prazo ganha um intent próprio, capturado e estornado,
    enquanto o ``intent_ref`` segue apontando para a cobrança morta. Lendo só
    ele, a tela do cliente que pagou dizia apenas "Pagamento expirado" (beta
    06/11, PIXEXP-02).

    ``None`` quando não há o que dizer com certeza: pedido não cancelado, forma
    não digital, Payman mudo, ou cartão ainda autorizado (a reserva não foi
    desfeita, e dizer que foi seria falso).
    """
    if str(order.status) != "cancelled":
        return None
    payment_data = (order.data or {}).get("payment") or {}
    method = str(payment_data.get("method") or "").lower()
    if method != "pix" and method not in _HOSTED_CARD_METHODS:
        return None
    try:
        from shopman.payman import PaymentService

        intents = list(PaymentService.get_by_order(order.ref).order_by("id"))
        totals = [
            (intent, PaymentService.captured_total(intent.ref), PaymentService.refunded_total(intent.ref))
            for intent in intents
        ]
    # silêncio-deliberado: sem o Payman a tela não afirma nada sobre o dinheiro.
    except Exception:
        logger.warning("payment.cancelled_money_unreadable order=%s", order.ref, exc_info=True)
        return None

    captured_q = sum(captured for _, captured, _ in totals)
    refunded_q = sum(refunded for _, _, refunded in totals)
    if captured_q > 0:
        paid = [intent for intent, captured, _ in totals if captured > 0]
        money_method = "pix" if str(paid[0].method or "") == "pix" else "card"
        late_pix = any((intent.gateway_data or {}).get("booked_by") == "pix_confirmation" for intent in paid)
        # Não retirado: o que volta é o capturado menos o que ficou com a loja.
        # Quando nada volta, não há devolução a contar: quem explica é o texto
        # do motivo (``policies/no_show_reason``).
        returnable_q = captured_q - min(captured_q, retained_q(order))
        if returnable_q <= 0:
            return None
        if refunded_q >= returnable_q:
            return CancelledMoney("refunded", amount_q=returnable_q, method=money_method, late_pix=late_pix)
        return CancelledMoney(
            "refund_requested",
            amount_q=returnable_q - refunded_q,
            method=money_method,
            late_pix=late_pix,
        )
    if any(str(intent.status) == "authorized" for intent, _, _ in totals):
        return None
    if any(
        str(intent.method) in _HOSTED_CARD_METHODS and intent.authorized_at and str(intent.status) == "cancelled"
        for intent, _, _ in totals
    ):
        return CancelledMoney("card_hold_released", method="card")
    return CancelledMoney("nothing_charged", method="pix" if method == "pix" else "card")


# ── O que ainda volta pelo meio de pagamento online ──────────────────────────

#: Quem registra dinheiro fora da cobrança do pedido (``gateway_data.booked_by``):
#: o Pix que caiu numa cobrança já encerrada (``pix_confirmation``) e o cartão pago
#: depois de o balcão receber (``counter_takeover.handle_late_stripe_payment``).
OUTSIDE_CHARGE_BOOKERS = frozenset({"pix_confirmation", "counter_takeover"})


def booked_outside_charge(intent) -> bool:
    """Este intent é dinheiro registrado FORA da cobrança que ele substitui?

    A cobrança morta ocupa o par único ``(gateway, gateway_id)`` do Payman, então o
    dinheiro que chega depois dela ganha um intent próprio com ``gateway=""`` e a
    cobrança morta em ``superseded_intent_ref``. Ele não é maquininha: volta pelo
    gateway da cobrança substituída (:func:`_adapter_for_persisted_intent`).
    """
    data = getattr(intent, "gateway_data", None) or {}
    superseded = str(data.get("superseded_intent_ref") or "")
    return data.get("booked_by") in OUTSIDE_CHARGE_BOOKERS and bool(superseded) and superseded != intent.ref


def _net_held_q(intent) -> int:
    from shopman.payman import PaymentService

    return (
        PaymentService.captured_total(intent.ref)
        - PaymentService.refunded_total(intent.ref)
        - PaymentService.chargeback_total(intent.ref)
    )


def _counter_refund_claims_q(order, due_q: int) -> int:
    """Quanto de ``due_q`` a gaveta e a maquininha já devolvem, pelas listas do PDV.

    A ordem é a de :func:`card_machine_refund_due`: o dinheiro primeiro (o operador
    entrega nota, não estorna cartão pela metade), depois a maquininha. Só conta o
    pedido que as listas mostram (:func:`pending_cash_refunds`,
    :func:`pending_card_machine_refunds`): o que elas não mostram ninguém devolve
    por lá, e descontar dali deixaria o cliente sem a devolução.
    """
    from shopman.payman.models import PaymentIntent

    data = order.data or {}
    listed = str(order.status) in _REFUND_ALL_STATUSES or order_composition.KEY in data or "returns" in data
    if not listed or due_q <= 0:
        return 0
    cash_q, _ = _held_refund_balance(
        PaymentIntent.objects.filter(order_ref=order.ref, method="cash", status__in={"captured", "refunded"})
    )
    machine_q, _ = card_machine_refund_due(order)
    return min(due_q, max(0, cash_q) + machine_q)


def gateway_refund_owed_q(order) -> int:
    """Quanto o pedido ainda tem a devolver PELO MEIO DE PAGAMENTO ONLINE (Pix, cartão online). Só LÊ.

    Cada caso lê a régua que o estorno automático dele usou, nunca uma conta nova:

    - **cancelado digital** (Pix, cartão online): :func:`cancelled_money`, já
      descontado o que fica com a loja no "não retirado" (:func:`refund_ceiling_q`);
    - **cancelado ou devolvido inteiro, de outro meio**: o saldo de todas as
      cobranças do pedido, com o mesmo teto;
    - **pedido vivo**: o que entrou a mais do que ele vale agora
      (:func:`overpaid_q`: a devolução de parte da venda, a encomenda editada que
      ficou mais barata), mais o pagamento digital que chegou depois de o balcão
      receber (``counter_takeover.late_payment_of_takeover``), que volta inteiro.

    Fora do cancelado digital, sai antes o que a gaveta e a maquininha devolvem
    (:func:`_counter_refund_claims_q`): o mesmo dinheiro nunca é pedido por dois
    caminhos. ``0`` quando não há o que devolver ou o Payman não respondeu.
    """
    money = cancelled_money(order)
    if money is not None:
        if money.outcome != "refund_requested":
            return 0
        owed_q = int(money.amount_q or 0)
        ceiling_q = refund_ceiling_q(order)
        return max(0, owed_q if ceiling_q is None else min(owed_q, ceiling_q))


    from shopman.shop.services import counter_takeover

    try:
        intents = _held_intents(order)
        if str(order.status) in _REFUND_ALL_STATUSES:
            due_q = sum(max(0, _net_held_q(intent)) for intent in intents)
            ceiling_q = refund_ceiling_q(order)
            if ceiling_q is not None:
                due_q = min(due_q, ceiling_q)
            return max(0, due_q - _counter_refund_claims_q(order, due_q))
        due_q = overpaid_q(order)
        due_q -= _counter_refund_claims_q(order, due_q)
        charged = set(order_intent_refs(order))
        late_q = sum(
            max(0, _net_held_q(intent))
            for intent in intents
            if intent.ref not in charged and counter_takeover.late_payment_of_takeover(order, intent)
        )
        return max(0, due_q) + late_q
    # silêncio-deliberado: sem o Payman, nada se afirma devido (e nada se pede de novo).
    except Exception:
        logger.warning("payment.gateway_refund_owed_unreadable order=%s", order.ref, exc_info=True)
        return 0


def gateway_refund_legs(order, owed_q: int) -> tuple[tuple[str, str, int], ...]:
    """``((intent_ref, method, amount_q), …)``: ``owed_q`` repartido pelas cobranças online que ainda guardam dinheiro.

    A rota é a de ``order_edit.refund_route`` (dinheiro, maquininha e o atestado no
    balcão ficam de fora); cada cobrança devolve no máximo o que guarda.
    """
    from shopman.payman import PaymentService

    from shopman.shop.services.order_edit import ROUTE_GATEWAY, refund_route

    legs: list[tuple[str, str, int]] = []
    remaining_q = int(owed_q or 0)
    for intent in PaymentService.get_by_order(order.ref).filter(status__in=("captured", "refunded")).order_by("id"):
        if remaining_q <= 0:
            break
        if refund_route(intent) != ROUTE_GATEWAY:
            continue
        held_q = _net_held_q(intent)
        if held_q <= 0:
            continue
        amount_q = min(held_q, remaining_q)
        legs.append((intent.ref, str(intent.method or ""), amount_q))
        remaining_q -= amount_q
    return tuple(legs)


def refund_retry_available(order) -> bool:
    """O Gestor tem por onde pedir de novo o estorno deste pedido?

    É a régua do "Tentar o estorno de novo" (``backstage.services.refund_retry``):
    há dinheiro a devolver pelo meio online (:func:`gateway_refund_owed_q`) e uma
    cobrança online que o guarda (:func:`gateway_refund_legs`). O aviso do sino a
    usa para dizer o que fazer: no Gestor, quando o botão existe; o suporte, quando
    não existe. Nunca levanta.
    """
    try:
        return bool(gateway_refund_legs(order, gateway_refund_owed_q(order)))
    # silêncio-deliberado: na dúvida, o aviso fica com o suporte, que é quem resolve sem o botão.
    except Exception:
        logger.warning("payment.refund_retry_available_unreadable order=%s", order.ref, exc_info=True)
        return False


def record_card_decline(order, *, code: str = "", intent_ref: str = "") -> None:
    """Guarda a última recusa do cartão em ``payment.last_decline``.

    O acompanhamento lê para dizer "O cartão não foi aprovado" em vez de repetir
    o convite para pagar como se nada tivesse acontecido (beta 06/11, F3).
    Escrevem o webhook ``payment_intent.payment_failed`` e a conferência com o
    gateway (``settle_from_gateway``), que são as duas portas por onde a recusa
    chega.

    ``intent_ref`` é a cobrança recusada, quando quem chama sabe qual foi. A
    recusa de uma cobrança que já não é a do pedido (o cliente trocou para Pix e
    o webhook do cartão chegou depois) não se grava: diria "O cartão não foi
    aprovado" a quem já está pagando com Pix.
    """
    from shopman.shop.services.order_helpers import merge_order_data

    if intent_ref:
        current = str((((order.data or {}).get("payment") or {}).get("intent_ref")) or "")
        if current != str(intent_ref):
            return
    merge_order_data(
        order,
        {"last_decline": {"code": str(code or "declined")[:64], "at": timezone.now().isoformat()}},
        block="payment",
    )


# ── Cartão recusado → Pix (beta 06/11, F3) ──

#: Evento na linha do tempo do pedido (Gestor) quando o cliente troca o cartão
#: recusado por Pix no acompanhamento.
PAYMENT_SWITCHED_TO_PIX_EVENT = "payment_switched_to_pix"

#: Chaves do bloco ``payment`` que pertencem à cobrança do cartão e morrem com
#: ela. O Pix nasce sem nenhuma delas (``initiate`` só cria cobrança quando não
#: há ``intent_ref``; ``_persist_intent`` preservaria o ``checkout_url`` velho).
_CARD_ATTEMPT_KEYS = (*_INTENT_PRESENTATION_KEYS, "last_decline", "error")


def pix_switch_blocker(order) -> str:
    """Por que este pedido NÃO pode trocar o cartão recusado por Pix ("" = pode).

    Decisão do dono (beta 06/11, F3): com o cartão recusado, o acompanhamento
    oferece pagar com Pix além de tentar outro cartão. Só se oferece o que dá
    para cumprir agora:

    - o pedido é de cartão, ainda aberto (``new``/``accepted``), com a cobrança
      nascida e a última tentativa RECUSADA (``payment.last_decline``), ou a
      cobrança que FALHOU ao nascer (``payment.error``), ou o cartão online
      está desligado no deploy (``payment_method_disabled``);
    - nada foi autorizado nem capturado (a autorização passa na frente);
    - o canal aceita Pix e o Pix pode nascer já (``post_commit`` com o pedido
      ainda novo só cobra depois do aceite);
    - o teto do Pix de homologação (Efí sandbox) comporta o total.
    """
    payment = (order.data or {}).get("payment") or {}
    if str(payment.get("method") or "").lower() != "card":
        return "not_card"
    if order.status not in {"new", "accepted"}:
        return "order_closed"
    if payment_method_disabled("card"):
        # Cartão desligado no deploy: o Pix é a saída do pedido que ainda não
        # pagou, com ou sem cobrança de cartão nascida. Só a fila da fornada
        # espera, porque nela nada se cobra antes de a vaga ser confirmada.
        from shopman.shop.policies.waitlist_charge import charge_waits_for_the_queue

        if charge_waits_for_the_queue(order):
            return "waits_queue"
    else:
        from shopman.shop.services.payment_status import Charge, charge_state

        state = charge_state(order)
        if state is Charge.UNBORN:
            return "no_card_charge"
        if state is not Charge.FAILED and not payment.get("last_decline"):
            return "not_declined"
    from shopman.shop.services import waitlist

    if waitlist.state_for(order) == waitlist.RELEASED:
        # A vaga na fila da fornada passou: não há mais pedido a pagar.
        return "slot_released"
    # Cobrança nova depois da captura recusada: a troca para Pix é a do
    # ``switch_repayment_to_pix``, que mantém o prazo único do novo pagamento.
    if awaiting_repayment(order) is not None:
        return "repayment_flow"

    from shopman.shop.config import ChannelConfig

    cfg = ChannelConfig.for_channel(order.channel_ref)
    if "pix" not in {str(m or "").lower() for m in cfg.payment.available_methods}:
        return "channel_without_pix"
    if order.status == "new" and cfg.payment.timing == "post_commit":
        return "pix_waits_acceptance"

    from shopman.shop.services import pix_policy

    try:
        pix_policy.enforce_pix_test_amount_limit(order_composition.effective_total_q(order))
    except pix_policy.PixPaymentPolicyError:  # silêncio-deliberado: a recusa da política volta como o motivo
        return "pix_amount_limit"

    status = (get_payment_status(order) or "").lower()
    if status in _PAID_STATUSES | {"unknown", "authorized", "refunded"}:
        return "card_not_declined"
    return ""


def switch_declined_card_to_pix(order, *, actor: str = "customer") -> bool:
    """Troca a cobrança do cartão recusado por um Pix, no mesmo pedido.

    Ordem que importa:

    1. Pedido travado (``select_for_update``) do começo ao fim: dois toques
       seguidos fazem a troca uma vez só; o segundo encontra o pedido já em Pix
       e devolve ``True`` sem tocar em nada.
    2. Pergunta ao gateway antes de matar o cartão: se o cliente concluiu outro
       cartão noutra aba, a troca não acontece (``settle_from_gateway`` grava a
       autorização e a tela passa a "pagamento autorizado").
    3. Mata a cobrança do cartão NO GATEWAY (expira a sessão do Stripe Checkout,
       ou anula o PaymentIntent). Recusa do gateway = troca recusada, e o cartão
       segue como estava: nunca há dois meios vivos no mesmo pedido.
    4. O bloco ``payment`` perde tudo que era do cartão e vira ``method="pix"``;
       ``payment.switched_from_card`` guarda de onde veio; o Gestor lê o evento
       ``payment_switched_to_pix`` na linha do tempo.
    5. ``initiate`` cria o Pix e agenda o prazo DELE (``payment.timeout`` com o
       ``intent_ref`` do Pix). O prazo do cartão morre sozinho: o handler ignora
       a directive cujo ``intent_ref`` já não é o do pedido.

    O estoque não é tocado: a reserva é do pedido (backstop longo), não da
    cobrança. Se o Pix não nascer, o pedido fica em Pix com ``payment.error`` e
    o acompanhamento mostra "Tentar novamente" (o mesmo ``payment/check``).
    """
    from django.db import transaction
    from shopman.orderman.models import Order

    with transaction.atomic():
        locked = Order.objects.select_for_update().get(pk=order.pk)
        order.data = locked.data
        order.status = locked.status
        payment = dict((order.data or {}).get("payment") or {})
        if str(payment.get("method") or "").lower() == "pix" and payment.get("switched_from_card"):
            return True
        if pix_switch_blocker(order):
            return False

        if settle_from_gateway(order) != "unpaid":
            return False

        card_ref = str(payment.get("intent_ref") or "")
        # Sem cobrança nascida (cartão desligado antes dela) não há o que fechar.
        if card_ref and not _close_card_charge(order, card_ref):
            return False

        new_payment = {k: v for k, v in payment.items() if k not in _CARD_ATTEMPT_KEYS}
        new_payment["method"] = "pix"
        new_payment["switched_from_card"] = {
            "intent_ref": card_ref,
            "at": timezone.now().isoformat(),
        }
        data = dict(order.data or {})
        data["payment"] = new_payment
        locked.data = data
        locked.save(update_fields=["data", "updated_at"])
        order.data = data
        locked.emit_event(
            PAYMENT_SWITCHED_TO_PIX_EVENT,
            actor=actor,
            payload={"from_intent_ref": card_ref},
        )

        initiate(order)
    logger.info("payment.switched_to_pix order=%s from=%s", order.ref, card_ref)
    return True


def _close_card_charge(order, card_ref: str) -> bool:
    """Mata a cobrança do cartão no gateway e, com o sim dele, dá a baixa local."""
    from shopman.payman import PaymentError, PaymentService

    adapter = _adapter_for_persisted_intent(card_ref, method="card")
    if adapter is None or not hasattr(adapter, "cancel"):
        logger.warning("payment.switch_to_pix_no_card_adapter order=%s", order.ref)
        return False
    result = adapter.cancel(card_ref, reason="switched_to_pix", persist_local=False)
    if not getattr(result, "success", False):
        logger.warning(
            "payment.switch_to_pix_card_cancel_refused order=%s intent=%s detail=%s",
            order.ref, card_ref, getattr(result, "message", "") or getattr(result, "error_code", ""),
        )
        return False
    # A baixa local só depois do sim do gateway. Um intent que o webhook da
    # recusa já marcou ``failed`` fica como está: é história, não pendência.
    try:
        if PaymentService.get(card_ref).status in {"pending", "authorized"}:
            PaymentService.cancel(card_ref, reason="switched_to_pix")
    except PaymentError:
        logger.warning("payment.switch_to_pix_local_cancel_failed intent=%s", card_ref, exc_info=True)
    return True


def _customer_name(data: dict) -> str:
    customer = data.get("customer") if isinstance(data.get("customer"), dict) else {}
    return str(data.get("customer_name") or customer.get("name") or "")


def pending_cash_refunds(*, channel_ref: str | None = None) -> list[PendingCashRefund]:
    """Pedidos com dinheiro capturado que ainda precisa voltar para o cliente.

    Três casos, os três derivados de fatos que já existem — nunca uma tabela:

    - **venda cancelada/devolvida inteira**: status do pedido no Orderman +
      saldo capturado − devolvido do intent em dinheiro no Payman. Devolve tudo.
    - **devolução de parte da venda** (``returns``): o pedido segue vivo e vale
      menos o que voltou ao balcão (:func:`overpaid_q`). Devolve só isso.
    - **encomenda reduzida** (``order_edit``): o pedido segue vivo, editado, e
      o dinheiro capturado passou do total efetivo (:func:`overpaid_q`).
      Devolve só a diferença, e só do dinheiro.

    Inventar estado para ela seria o segundo dono da mesma pergunta. Dinheiro
    só: pix/cartão o gateway devolve sozinho, e a maquininha tem a sua lista
    (:func:`pending_card_machine_refunds`).
    """
    from django.db.models import Q
    from shopman.orderman.models import Order
    from shopman.payman.models import PaymentIntent

    from shopman.shop.services import order_composition

    intents = PaymentIntent.objects.filter(method="cash", gateway="", status__in={"captured", "refunded"}).order_by(
        "order_ref", "id"
    )
    by_order: dict[str, list] = {}
    for intent in intents:
        by_order.setdefault(intent.order_ref, []).append(intent)
    if not by_order:
        return []
    orders = Order.objects.filter(ref__in=list(by_order)).filter(
        Q(status__in=_REFUND_ALL_STATUSES)
        | Q(data__has_key=order_composition.KEY)
        | Q(data__has_key="returns")
    )
    if channel_ref:
        orders = orders.filter(channel_ref=channel_ref)
    pending: list[PendingCashRefund] = []
    for order in orders.order_by("updated_at"):
        balance_q, refs = _held_refund_balance(by_order.get(order.ref, []))
        reason = refund_reason(order)
        if str(order.status) not in _REFUND_ALL_STATUSES:
            balance_q = min(balance_q, overpaid_q(order))
        else:
            # Não retirado: só o devolvível sai da gaveta; o retido fica.
            ceiling_q = refund_ceiling_q(order)
            if ceiling_q is not None:
                balance_q = min(balance_q, ceiling_q)
        if balance_q <= 0:
            continue
        data = order.data or {}
        pending.append(
            PendingCashRefund(
                order_ref=order.ref,
                amount_q=balance_q,
                intent_refs=tuple(refs),
                cancelled_at=str(data.get("cancelled_at") or ""),
                customer_name=_customer_name(data),
                channel_ref=order.channel_ref,
                reason=reason,
            )
        )
    return pending


@dataclass(frozen=True)
class PendingCardMachineRefund:
    """Dinheiro que entrou pela maquininha e precisa voltar NELA, ao cartão do cliente.

    A maquininha é física e o sistema só atesta (``METHODS_WITHOUT_GATEWAY``):
    a captura foi declarada pelo operador, e o estorno também é. A pendência
    fica no *Precisa de você* do PDV (e num aviso no Gestor) até alguém estornar
    na maquininha e registrar (:func:`record_card_machine_refund`).
    """

    order_ref: str
    amount_q: int
    method: str  # "credit" · "debit" · "external" · "pix"/"card" atestados no balcão
    intent_refs: tuple[str, ...]
    customer_name: str
    channel_ref: str
    #: Por que o dinheiro volta (chave de :data:`REFUND_REASON_LABELS`).
    reason: str = "reduced"
    #: O caixa em que a venda passou na maquininha ("" quando o intent não guarda).
    terminal_ref: str = ""
    #: Quando a maquininha aprovou (ISO): é como se acha a transação para estornar.
    paid_at: str = ""
    #: NSU e autorização da maquininha, quando a captura os trouxe (TEF).
    nsu: str = ""
    authorization: str = ""


#: Os motivos de :func:`refund_reason`, como rótulo de tela (PDV, gaveta e maquininha).
REFUND_REASON_LABELS = {
    "cancelled": "Venda cancelada",
    "not_picked_up": "Pedido não retirado",
    "returned": "Venda devolvida",
    "partial_return": "Devolução de parte da venda",
    "reduced": "Encomenda ficou mais barata",
}

#: A forma, em minúscula para meio de frase ("no crédito").
CARD_MACHINE_METHOD_WORDS = {"credit": "crédito", "debit": "débito", "pix": "Pix"}

CARD_MACHINE_REFUND_ALERT = "card_machine_refund_due"


def _card_machine_intents(order_refs):
    from shopman.payman.models import PaymentIntent

    from shopman.shop.services.order_edit import ROUTE_CARD_MACHINE, refund_route

    rows = (
        PaymentIntent.objects.filter(order_ref__in=order_refs, status__in={"captured", "refunded"})
        .exclude(method__in={"cash", "account"})
        .order_by("order_ref", "id")
    )
    return [intent for intent in rows if refund_route(intent) == ROUTE_CARD_MACHINE]


def card_machine_refund_due(order, *, intents=None) -> tuple[int, list[str]]:
    """``(valor, intents)`` que ainda falta estornar NA maquininha para este pedido.

    Derivado, nunca gravado: o saldo da maquininha no Payman (capturado −
    estornado) limitado ao que passou do que o pedido ainda vale.

    - venda cancelada ou devolvida inteira: o pedido não vale nada, volta tudo
      o que entrou pela maquininha;
    - pedido não retirado (``order.data["no_show"]``): volta só o devolvível
      (:func:`refund_ceiling_q`); o retido fica com a loja;
    - pedido vivo: vale o total efetivo (``order_composition``, a encomenda
      editada) menos as devoluções parciais. O que entrou acima disso volta.
      O que o gateway (Pix, cartão online) já devolveu saiu do capturado, e o
      que a gaveta vai devolver em dinheiro vem primeiro (o operador entrega
      nota, não estorna cartão pela metade), então a maquininha só fica com a
      parte que é dela.
    """
    if intents is None:
        intents = _card_machine_intents([order.ref])
    if not intents:
        return 0, []
    held_q, refs = _held_refund_balance(intents)
    if held_q <= 0:
        return 0, []
    if str(order.status) in _REFUND_ALL_STATUSES:
        due_q = refund_ceiling_q(order)
        if due_q is None:
            return held_q, refs
    else:
        due_q = overpaid_q(order)
    if due_q <= 0:
        return 0, []
    from shopman.payman.models import PaymentIntent

    cash_q, _ = _held_refund_balance(
        PaymentIntent.objects.filter(order_ref=order.ref, method="cash", status__in={"captured", "refunded"})
    )
    return min(held_q, max(0, due_q - cash_q)), refs


def _intent_detail(intent) -> dict:
    data = intent.gateway_data or {}
    return {
        "terminal_ref": str(data.get("terminal_ref") or ""),
        "paid_at": intent.captured_at.isoformat() if intent.captured_at else "",
        "nsu": str(data.get("nsu") or ""),
        "authorization": str(data.get("authorization_code") or data.get("authorization") or ""),
    }


def _pending_card_machine_refund(order, intents) -> PendingCardMachineRefund | None:
    amount_q, refs = card_machine_refund_due(order, intents=intents)
    if amount_q <= 0:
        return None
    last = intents[-1]
    return PendingCardMachineRefund(
        order_ref=order.ref,
        amount_q=amount_q,
        method=str(last.method or ""),
        intent_refs=tuple(refs),
        customer_name=_customer_name(order.data or {}),
        channel_ref=order.channel_ref,
        reason=refund_reason(order),
        **_intent_detail(last),
    )


def pending_card_machine_refunds(*, channel_ref: str | None = None) -> list[PendingCardMachineRefund]:
    """Pedidos cujo dinheiro volta pela maquininha e ainda não voltou.

    Derivada como a do dinheiro, dos fatos que já existem: venda cancelada ou
    devolvida, devolução parcial ou encomenda editada que ficou mais barata,
    paga na maquininha, com saldo no Payman (:func:`card_machine_refund_due`).

    ``channel_ref`` filtra pelo canal do pedido; o PDV NÃO filtra, porque a
    maquininha não é a gaveta: a entrega cobrada no cartão também se estorna no
    balcão.
    """
    from django.db.models import Q
    from shopman.orderman.models import Order

    from shopman.shop.services import order_composition

    candidates = Order.objects.filter(
        Q(status__in=_REFUND_ALL_STATUSES)
        | Q(data__has_key=order_composition.KEY)
        | Q(data__has_key="returns")
    )
    if channel_ref:
        candidates = candidates.filter(channel_ref=channel_ref)
    by_order: dict[str, list] = {}
    for intent in _card_machine_intents(candidates.values("ref")):
        by_order.setdefault(intent.order_ref, []).append(intent)
    if not by_order:
        return []
    pending: list[PendingCardMachineRefund] = []
    for order in Order.objects.filter(ref__in=list(by_order)).order_by("updated_at"):
        item = _pending_card_machine_refund(order, by_order[order.ref])
        if item is not None:
            pending.append(item)
    return pending


def card_machine_refund_message(pending: PendingCardMachineRefund) -> str:
    """A instrução inteira, para quem não está vendo o pedido: o quê, quanto, onde, como achar."""
    from shopman.utils.monetary import format_money

    method = CARD_MACHINE_METHOD_WORDS.get(pending.method, "cartão")
    reason = REFUND_REASON_LABELS.get(pending.reason, "Venda cancelada").lower()
    clues = [f"pedido {pending.order_ref}", reason]
    paid_at = parse_datetime(pending.paid_at) if pending.paid_at else None
    if paid_at is not None:
        clues.append(f"aprovado em {format_local(paid_at, '%d/%m às {clock}')}")
    if pending.nsu:
        clues.append(f"NSU {pending.nsu}")
    if pending.authorization:
        clues.append(f"autorização {pending.authorization}")
    return (
        f"Estorne R$ {format_money(pending.amount_q)} no {method}, na maquininha ({', '.join(clues)}). "
        "O cliente só recebe de volta depois desse estorno. Feito o estorno, toque em "
        "Estornei na maquininha, no Caixa do PDV."
    )


def announce_card_machine_refund(order) -> None:
    """Avisa o Gestor que há estorno a fazer na maquininha. Nunca levanta.

    O PDV já enxerga a pendência (derivada); o aviso é para quem cancelou longe
    do balcão saber que o dinheiro do cliente ainda não voltou, e leva à Sessão
    de caixa do PDV, onde o gesto mora. Resolve sozinho no "Estornei".
    """
    try:
        intents = _card_machine_intents([order.ref])
        pending = _pending_card_machine_refund(order, intents) if intents else None
        if pending is None:
            return
        from shopman.shop.services.observability import create_operator_alert

        create_operator_alert(
            type=CARD_MACHINE_REFUND_ALERT,
            severity="error",
            message=card_machine_refund_message(pending),
            order_ref=order.ref,
            dedupe_key=f"{CARD_MACHINE_REFUND_ALERT}:{order.ref}:{pending.amount_q}",
        )
    except Exception:
        logger.warning("payment.card_machine_refund_alert_failed order=%s", order.ref, exc_info=True)


class _RefundChanged(OperatorRefusal):
    """O devido não é o que a tela mostrou: nada foi gravado. A frase diz os fatos do livro, nunca deduz quem fez."""

    def __init__(self, order, *, shown_q: int, due_q: int):
        from shopman.utils.formatting import format_local
        from shopman.utils.monetary import format_money

        message = (
            f"Nada foi registrado agora. O valor a {self.verb} deste pedido mudou: "
            f"era R$ {format_money(shown_q)}, agora é R$ {format_money(due_q)}."
        )
        last = order.events.filter(type=self.event).order_by("seq").last()
        if last is not None:
            when = format_local(last.created_at, "%d/%m às {clock}")
            message += f" {self.last}: R$ {format_money(last.payload['amount_q'])}, {when}."
        recovery = f"Se você já {self.done}, pare e chame o gerente."
        super().__init__(f"{message} {recovery}", code=self.refusal_code, recovery=recovery)
        self.due_q = due_q


class CardMachineRefundChanged(_RefundChanged):
    refusal_code, event = "card_machine_refund_changed", "card_machine_refund_recorded"
    verb, last, done = "estornar na maquininha", "Último estorno registrado", "fez o estorno na maquininha"


class CashRefundChanged(_RefundChanged):
    refusal_code, event = "cash_refund_changed", "cash_refund_recorded"
    verb, last, done = "devolver", "Última devolução registrada", "entregou o dinheiro"


def record_card_machine_refund(order, *, actor, amount_q: int, approved_by=None) -> int:
    """O operador estornou na maquininha ``amount_q``: o Payman registra o estorno declarado.

    Mesmo dialeto da captura (atestada no balcão): não há gateway a chamar, o
    fato é o papel da maquininha. ``amount_q`` é o valor que a tela mostrou, o
    que o operador estornou de verdade: se o devido de agora for outro, recusa
    (:class:`CardMachineRefundChanged`) sem gravar. Devolve o valor registrado
    (zero quando o Payman não tinha saldo). Quem e quando ficam no evento
    ``card_machine_refund_recorded`` do pedido (``actor``, hora do evento e
    quem autorizou), e o aviso do Gestor se resolve.
    """
    from django.db import transaction as db_transaction
    from shopman.orderman.models import Order
    from shopman.payman.models import PaymentTransaction

    from shopman.shop.handlers.alert_resolution import resolve_on_commit

    recorded = 0
    with db_transaction.atomic():
        # O pedido travado e relido primeiro, como na edição da encomenda
        # (``order_edit.edit``): o devido sai do pedido como ele está agora. Com o
        # pedido lido antes, uma edição no meio (o item que voltou) não esperava
        # este gesto, e o estorno saía pelo valor antigo da encomenda.
        order = Order.objects.select_for_update().get(pk=order.pk)
        intents = _card_machine_intents([order.ref])
        reason = refund_reason(order)
        # Trava os intents ANTES de ler o devido e o contador, como o "Devolvi em
        # dinheiro": dois "Estornei" simultâneos (dois dispositivos, toque duplo
        # com chaves de pedido diferentes) liam o mesmo devido, e o segundo
        # chegava ao Payman com a contagem nova, chave nova e saldo de sobra na
        # encomenda que ficou mais barata: o estorno saía duas vezes no livro.
        _lock_payment_intents([intent.ref for intent in intents])
        remaining = card_machine_refund_due(order, intents=intents)[0] if intents else 0
        # Grava o que a tela mostrou, ou nada: o operador já estornou aquele valor.
        if remaining != amount_q:
            raise CardMachineRefundChanged(order, shown_q=amount_q, due_q=remaining)
        for intent in reversed(intents):
            if remaining <= 0:
                break
            take = min(_payman_refundable_amount(intent.ref) or 0, remaining)
            if take <= 0:
                continue
            count = PaymentTransaction.objects.filter(intent__ref=intent.ref, type="refund").count()
            key = f"card-machine-refund:{order.ref}:{intent.ref}:{count + 1}"
            result = _refund_without_gateway(intent.ref, amount_q=take, idempotency_key=key)
            if not result.success:
                raise ValueError(result.message or REFUND_NOT_RECORDED)
            recorded += take
            remaining -= take
        if recorded:
            order.emit_event(
                event_type="card_machine_refund_recorded",
                actor=str(actor),
                payload={
                    "amount_q": recorded,
                    "reason": reason,
                    "approved_by": approved_by.get_username() if hasattr(approved_by, "get_username") else "",
                },
            )
            resolve_on_commit(order.ref, (CARD_MACHINE_REFUND_ALERT,), actor=f"card-machine-refund:{actor}")
    logger.info("payment.record_card_machine_refund: %s for order %s", recorded, order.ref)
    return recorded


def _lock_payment_intents(intent_refs) -> None:
    """Trava (``select_for_update``) os intents, em ordem de ``ref``, até o fim do atomic."""
    from shopman.payman.models import PaymentIntent

    refs = sorted({ref for ref in intent_refs if ref})
    if refs:
        list(PaymentIntent.objects.select_for_update().filter(ref__in=refs).order_by("ref").values_list("pk", flat=True))


#: O motivo como o Payman o grava (``PaymentTransaction``), por :func:`refund_reason`.
_PAYMAN_REFUND_REASONS = {
    "cancelled": "order_cancelled",
    "not_picked_up": "order_cancelled",
    "returned": "order_returned",
    "partial_return": "order_returned",
    "reduced": "order_edited",
}


def refund_cash(order, *, shift, actor, approved_by=None, reason: str = "cancelamento", shown_q: int | None = None) -> int:
    """Devolve o dinheiro de uma venda: Payman e livro-caixa na MESMA transação.

    É o gesto físico: alguém com turno aberto entrega as notas ao cliente. Por
    isso exige o turno de quem devolve (o dinheiro sai DESTA gaveta, agora) e
    grava os dois livros juntos: ``PaymentTransaction(REFUND)`` nos intents em
    dinheiro do pedido e uma linha ``refund`` (efeito negativo) no turno,
    apontando para a linha ``sale`` original quando é o mesmo livro. Devolve o
    valor devolvido (zero se não havia saldo em dinheiro a devolver).

    Idempotente: o saldo reembolsável do Payman é a fonte; a segunda chamada
    não encontra saldo e não grava linha. ``shown_q`` é o valor que a tela
    mostrou: se o devido de agora for outro, recusa (:class:`CashRefundChanged`).

    É o gesto "Devolvi em dinheiro": o pedido guarda quem devolveu (``actor`` do
    evento ``cash_refund_recorded``), quando (a hora do evento), quem autorizou,
    o motivo e o turno de onde o dinheiro saiu.
    """
    from django.db import transaction as db_transaction
    from shopman.cashman import Entry, Shift
    from shopman.cashman import services as cash_ledger
    from shopman.orderman.models import Order
    from shopman.payman import PaymentService
    from shopman.payman.models import PaymentTransaction

    if shift is None or not getattr(shift, "is_open", False):
        raise ValueError(f"Abra o caixa para devolver o dinheiro da venda {order.ref}.")

    with db_transaction.atomic():
        # A gaveta antes do pedido, a ordem da casa; e o pedido relido: uma edição muda quanto se devolve.
        Shift.objects.select_for_update().filter(pk=shift.pk).first()
        order = Order.objects.select_for_update().get(pk=order.pk)
        cash_intents = [
            ref
            for method, ref in _refundable_intents(order, payment_data=(order.data or {}).get("payment") or {})
            if method == "cash"
        ]
        # Trava os intents em dinheiro ANTES de ler saldo e contador: dois
        # "Devolvi em dinheiro" simultâneos (dois dispositivos, duplo toque com
        # chaves de pedido diferentes) liam o mesmo saldo e o mesmo contador, e o
        # segundo gravava uma segunda saída na gaveta para um estorno só no
        # Payman. Ordem fixa por ``ref`` para nenhuma dupla travar em cruz.
        _lock_payment_intents(cash_intents)
        # Venda cancelada devolve tudo; encomenda viva (editada, mais barata)
        # devolve só o que passou do total, nunca o dinheiro do que ela ainda vale.
        # O não retirado é a exceção do cancelado: só o devolvível sai (o retido fica).
        # Lido DEPOIS das travas, senão o segundo dispositivo devolve a mesma diferença.
        limit_q = refund_ceiling_q(order) if str(order.status) in _REFUND_ALL_STATUSES else overpaid_q(order)
        if shown_q is not None:
            due_q = sum(_payman_refundable_amount(ref) or 0 for ref in cash_intents)
            if limit_q is not None:
                due_q = min(due_q, limit_q)
            if due_q != shown_q:
                raise CashRefundChanged(order, shown_q=shown_q, due_q=due_q)
        refunded_q = 0
        refunded_refs = []
        for intent_ref in cash_intents:
            balance_q = _payman_refundable_amount(intent_ref) or 0
            if limit_q is not None:
                balance_q = min(balance_q, limit_q - refunded_q)
            if balance_q <= 0:
                continue
            # A chave é por DEVOLUÇÃO: a encomenda reduzida devolve a diferença e,
            # se depois for cancelada, devolve o resto — a mesma chave para as
            # duas calaria a segunda. A primeira mantém a chave histórica.
            prior = PaymentTransaction.objects.filter(intent__ref=intent_ref, type="refund").count()
            gateway_id = f"cash-refund:{order.ref}:{intent_ref}" + (f":{prior + 1}" if prior else "")
            known_refund_ids = set(
                PaymentTransaction.objects.filter(intent__ref=intent_ref, type="refund").values_list("pk", flat=True)
            )
            txn = PaymentService.refund(
                intent_ref,
                amount_q=balance_q,
                reason=_PAYMAN_REFUND_REASONS.get(refund_reason(order), "order_cancelled"),
                gateway_id=gateway_id,
            )
            # O Payman devolve a transação EXISTENTE quando a chave se repete: é
            # um estorno que já tem linha no livro-caixa. Lançar de novo seria
            # dinheiro saindo da gaveta duas vezes no papel e uma na mão.
            if txn.pk in known_refund_ids:
                logger.warning(
                    "payment.refund_cash: refund %s already recorded for intent %s; no second ledger line",
                    gateway_id,
                    intent_ref,
                )
                continue
            refunded_q += balance_q
            refunded_refs.append(intent_ref)
        if refunded_q <= 0:
            if shown_q is not None:
                raise CashRefundChanged(order, shown_q=shown_q, due_q=0)
            return 0
        original = Entry.objects.filter(kind=Entry.Kind.SALE, order_ref=order.ref).order_by("id").first()
        cash_ledger.record(
            "refund",
            shift=shift,
            operator=actor,
            approved_by=approved_by,
            amount_q=-refunded_q,
            order_ref=order.ref,
            payment_ref=refunded_refs[0],
            parent=original if original is not None and original.shift_id == shift.pk else None,
            reason=str(reason or "")[:200],
            payload={"intents_refunded": refunded_refs},
        )
        order.emit_event(
            event_type="cash_refund_recorded",
            actor=actor.get_username() if hasattr(actor, "get_username") else str(actor),
            payload={
                "amount_q": refunded_q,
                "reason": refund_reason(order),
                "approved_by": approved_by.get_username() if hasattr(approved_by, "get_username") else "",
                "shift_id": shift.pk,
            },
        )
    logger.info("payment.refund_cash: refunded %s for order %s in shift %s", refunded_q, order.ref, shift.pk)
    return refunded_q


def _refund_intent(
    order,
    *,
    intent_ref: str,
    method: str,
    amount_q: int | None,
    idempotency_key: str,
    _from_directive: bool,
) -> int:
    """Estorna um intent (gateway ou sem gateway) e devolve quanto pediu para estornar."""
    refundable_q = _payman_refundable_amount(intent_ref)

    # Idempotency via Payman — skip only when the captured balance is fully
    # refunded. Payman status REFUNDED can also mean a partial refund.
    if refundable_q is not None and refundable_q <= 0:
        return 0
    if refundable_q is None and _payman_intent_refunded(intent_ref):
        return 0

    requested_q = refundable_q
    if amount_q is not None:
        requested_q = amount_q if refundable_q is None else min(int(amount_q), refundable_q)
        if requested_q <= 0:
            return 0

    adapter = None
    if not settles_without_gateway(method) and not _asserted_at_terminal(intent_ref):
        adapter = _adapter_for_persisted_intent(intent_ref, method=method)
        if not adapter:
            return 0

    try:
        if adapter is None:
            result = _refund_without_gateway(
                intent_ref,
                amount_q=requested_q,
                idempotency_key=idempotency_key,
            )
        else:
            result = adapter.refund(
                intent_ref,
                amount_q=requested_q,
                reason="order_cancelled",
                idempotency_key=idempotency_key,
            )
    except Exception as exc:
        # Falha TRANSIENTE (gateway fora/timeout). Estorno é idempotente, então
        # retentamos com backoff em vez de desistir e reter o dinheiro do cliente.
        logger.error("payment.refund: exceção no estorno do pedido %s: %s", order.ref, exc)
        if _from_directive:
            # Deixa a Directive retentar (o handler alerta ao esgotar tentativas).
            from shopman.orderman.exceptions import DirectiveTransientError

            raise DirectiveTransientError(f"refund gateway error: {exc}") from exc
        # Caminho síncrono: enfileira o retry assíncrono (não bloqueia o cancel).
        from shopman.shop import directives

        directives.queue(
            directives.PAYMENT_REFUND,
            order,
            amount_q=requested_q,
            idempotency_key=idempotency_key,
        )
        return int(requested_q or 0)

    if result.success:
        logger.info("payment.refund: refunded %s for order %s", intent_ref, order.ref)
        # O estorno entra no histórico do pedido com valor e meio: o Gestor
        # mostrava "Pix · Cancelado" para um Pix que entrou e voltou, e o único
        # rastro era a linha do aviso ao cliente (beta 06/11, PIXEXP-03).
        _record_refund_event(order, method=method, intent_ref=intent_ref, amount_q=requested_q, result=result)
        if adapter is not None:
            _notify_refund(
                order,
                method=method,
                amount_q=int(getattr(result, "amount_q", None) or requested_q or 0),
                idempotency_key=idempotency_key,
            )
        return int(requested_q or 0)

    # Falha TERMINAL (recusa do gateway): retry não ajuda → alerta já.
    detail = getattr(result, "message", None) or getattr(result, "error_code", None) or "ver logs"
    logger.error("payment.refund: adapter recusou o estorno do pedido %s: %s", order.ref, detail)
    alert_refund_failed(order, intent_ref, requested_q, detail)
    return 0


def _record_refund_event(order, *, method: str, intent_ref: str, amount_q, result) -> None:
    """``payment.refunded`` no histórico. Nunca derruba o estorno que já saiu."""
    try:
        order.emit_event(
            event_type="payment.refunded",
            actor="payment.refund",
            payload={
                "method": method,
                "amount_q": int(getattr(result, "amount_q", None) or amount_q or 0),
                "intent_ref": intent_ref,
            },
        )
    except Exception:
        logger.warning("payment.refund_event_failed order=%s intent=%s", order.ref, intent_ref, exc_info=True)


def _notify_refund(order, *, method: str, amount_q: int, idempotency_key: str) -> None:
    """Avisa o cliente de que o GATEWAY devolveu o dinheiro (``payment_refunded``).

    Só o estorno que o sistema fez de fato: o sem gateway (maquininha, cobrança
    externa, Pix atestado no balcão) é devolvido por gente, e avisar daqui seria
    afirmar que o dinheiro voltou sem ter voltado. Um aviso por estorno: a chave de
    idempotência do estorno é a ocorrência do aviso, então o retry do mesmo estorno
    não manda dois, e duas devoluções parciais mandam dois, cada um com o seu valor.
    Falha no aviso não desfaz o estorno (o dinheiro já saiu).
    """
    from shopman.shop.services import notification

    try:
        notification.send(
            order,
            "payment_refunded",
            occurrence=idempotency_key,
            refund_amount_q=amount_q,
            refund_method=method,
            status_note=notification.refund_arrival_note(method),
        )
    except Exception:
        logger.warning("payment.refund: aviso do estorno não enfileirado order=%s", order.ref, exc_info=True)


#: Por onde o dinheiro volta quando a cobrança NÃO passou por gateway. O Admin não
#: devolve dinheiro que não está no gateway: gravar o estorno daqui diria ao livro
#: que o cliente recebeu, com o dinheiro ainda na gaveta ou na adquirente.
_REFUND_ELSEWHERE = {
    "cash": (
        "Esta cobrança foi em dinheiro: a devolução sai da gaveta, no PDV, com o caixa aberto, "
        "e entra no livro-caixa. Nada foi estornado aqui."
    ),
    "card_machine": (
        "Esta cobrança foi na maquininha: o estorno se faz na própria maquininha, e depois se "
        "registra em Estornei na maquininha, no Caixa do PDV. Nada foi estornado aqui."
    ),
    "account": (
        "Esta cobrança é de venda em conta e não passou por gateway. Nada foi estornado aqui."
    ),
}

_GATEWAY_NAMES = {"efi": "Efí", "stripe": "Stripe", "mock": "gateway de teste"}

#: Recusas conhecidas dos adapters, em português de balcão. O resto chega com a
#: mensagem do próprio gateway anexada (``_gateway_answer_text``).
_GATEWAY_REFUSALS = {
    "intent_not_found": "Cobrança não encontrada no Payman.",
    "not_paid": "A Efí diz que esta cobrança Pix não foi paga, então não há o que devolver.",
    "no_payment": "A Efí não encontrou o Pix desta cobrança, então não há o que devolver.",
}


def refund_intent_at_gateway(
    intent_ref: str, *, amount_q: int, idempotency_key: str, actor: str, origin: str = "Admin"
) -> PaymentResult:
    """Devolve ``amount_q`` de UMA cobrança pelo gateway dela (o estorno do Admin).

    É o mesmo caminho do estorno do pedido (:func:`refund`): o adapter da rota
    gravada na cobrança (``_adapter_for_persisted_intent``) devolve no gateway e
    registra no Payman. O que muda é quem pede: aqui é gente, na tela, então nada
    vira retry em segundo plano. Recusa e falha voltam ``success=False`` com a
    frase pronta para a tela, e o livro não é tocado.

    Parcial: Efí (devolução Pix com ``valor``) e Stripe (``Refund`` com
    ``amount``) aceitam; várias parciais somam até o capturado.

    Idempotência: ``idempotency_key`` vai ao gateway (Stripe: chave do
    ``Refund.create``; Efí: ``dev_id`` determinístico da devolução), que devolve a
    MESMA devolução se a chave voltar, e o Payman deduplica pelo id dela. O duplo
    clique não devolve duas vezes.

    Auditoria: ``actor`` entra no motivo da transação de estorno, que é imutável,
    ao lado de ``origin``: a tela de onde o pedido de estorno saiu (o Admin, ou o
    Gestor no "Tentar o estorno de novo").
    """
    from shopman.payman import PaymentError, PaymentService

    from shopman.shop.services.order_edit import ROUTE_GATEWAY, refund_route

    try:
        intent = PaymentService.get(intent_ref)
    except PaymentError:
        return PaymentResult(
            success=False, error_code="intent_not_found", message=_GATEWAY_REFUSALS["intent_not_found"]
        )

    route = refund_route(intent)
    if route != ROUTE_GATEWAY:
        return PaymentResult(success=False, error_code=f"refund_route_{route}", message=_REFUND_ELSEWHERE[route])

    adapter = _adapter_for_persisted_intent(intent_ref, method=intent.method)
    if adapter is None:
        return PaymentResult(
            success=False,
            error_code="no_gateway_route",
            message=(
                "Não há como chegar ao gateway desta cobrança com a configuração de hoje "
                "(gateway desconhecido ou ambiente diferente do que a criou). Nada foi estornado; "
                "confira a cobrança no painel do gateway."
            ),
        )
    gateway = _GATEWAY_NAMES.get(str(intent.gateway or "").lower(), "o gateway")
    refunds = intent.transactions.filter(type="refund")
    before = set(refunds.values_list("pk", flat=True))

    try:
        result = adapter.refund(
            intent_ref, amount_q=amount_q, reason=f"Estorno no {origin} por {actor}", idempotency_key=idempotency_key
        )
    except Exception as exc:
        # Timeout/5xx em volta de uma devolução idempotente é AMBÍGUO: o gateway
        # pode ter aceitado. Nada foi gravado aqui; quem decide é o painel dele.
        logger.error("payment.admin_refund: falha ambígua (%s) intent=%s: %s", gateway, intent_ref, exc)
        from shopman.shop.services.observability import create_operator_alert

        if origin == "Gestor":
            # O sino do balcão: o Gestor reapresenta a mesma chave na tentativa seguinte
            # (``refund_retry`` e o "Estornar" de ``order_refund``), então tentar de novo
            # não devolve duas vezes.
            ambiguous = (
                f"O estorno do pedido {intent.order_ref or intent_ref}, feito no Gestor de pedidos, "
                "ficou sem resposta do meio de pagamento, e pode ter saído. Tente de novo no Gestor em "
                "alguns minutos: a tentativa seguinte confere esta e não devolve duas vezes."
            )
        else:
            ambiguous = (
                f"O estorno da cobrança {intent_ref}, pedido no {origin}, ficou sem resposta ({gateway}). "
                "O dinheiro pode ter saído sem registro aqui: confira no painel antes de estornar de novo."
            )
        create_operator_alert(
            type="payment_refund_failed",
            severity="critical",
            message=ambiguous,
            order_ref=intent.order_ref or "",
            dedupe_key=f"admin_refund_ambiguous:{intent_ref}",
        )
        return PaymentResult(
            success=False,
            error_code="gateway_unreachable",
            message=(
                f"Sem resposta ({gateway}), e o estorno pode ter saído. Nada foi registrado aqui. "
                "Confira no painel do gateway antes de tentar de novo."
            ),
        )

    if not result.success:
        code = str(result.error_code or "")
        logger.warning("payment.admin_refund: recusa (%s) intent=%s: %s", gateway, intent_ref, result.message or code)
        message = _GATEWAY_REFUSALS.get(code) or _gateway_answer_text(gateway, result.message or code)
        return PaymentResult(success=False, error_code=code or "refused", message=message)

    if not refunds.filter(gateway_id=result.transaction_id or "").exists():
        # O adapter já abriu o alerta de conciliação (``payment_ledger_drift``).
        return PaymentResult(
            success=False,
            error_code="ledger_drift",
            transaction_id=result.transaction_id,
            message=(
                f"O dinheiro saiu ({gateway}), mas o registro aqui falhou. O alerta de conciliação "
                "foi aberto. Não estorne de novo."
            ),
        )

    refunded_q = int(result.amount_q or amount_q)
    is_new = refunds.exclude(pk__in=before).exists()
    logger.info(
        "payment.admin_refund: devolveu %sq (%s) intent=%s actor=%s new=%s",
        refunded_q, gateway, intent_ref, actor, is_new,
    )
    if is_new:
        order = _order_for_intent(intent)
        if order is not None:
            _notify_refund(order, method=intent.method, amount_q=refunded_q, idempotency_key=idempotency_key)
    return PaymentResult(success=True, transaction_id=result.transaction_id, amount_q=refunded_q)


def _gateway_answer_text(gateway: str, detail: str) -> str:
    detail = str(detail or "").strip().rstrip(".")
    suffix = f" Resposta ({gateway}): {detail}." if detail else ""
    return f"O estorno foi recusado ({gateway}), e nada foi registrado aqui.{suffix}"


def _order_for_intent(intent):
    if not intent.order_ref:
        return None
    from shopman.orderman.models import Order

    return Order.objects.filter(ref=intent.order_ref).first()


def _asserted_at_terminal(intent_ref: str) -> bool:
    """Pix/cartão atestados no balcão (venda mista) não têm gateway para estornar."""
    try:
        from shopman.payman import PaymentService

        intent = PaymentService.get(intent_ref)
        return bool(intent and not intent.gateway and (intent.gateway_data or {}).get("asserted_at_terminal"))
    except Exception:
        # Sem ler o intent, o estorno segue pelo gateway, que não tem o que estornar.
        logger.warning("payment.asserted_at_terminal_lookup_failed intent_ref=%s", intent_ref, exc_info=True)
        return False


#: A frase da casa para a recusa do Payman num estorno sem gateway, pelo ``code`` do
#: erro (#4787). A mensagem do Payman é de máquina ("Intent não tem saldo capturado
#: para devolver", "Reembolso (1500q) excede disponível (0q)") e vai só para o log: a
#: tela do PDV ("Estornei na maquininha") e o aviso do estorno que não saiu leem esta.
PAYMAN_REFUND_ALREADY_RECORDED = "Outro registro de estorno deste pagamento entrou antes deste."
REFUND_NOT_RECORDED = "Não deu para registrar o estorno."
_PAYMAN_REFUND_REFUSALS = {
    "already_refunded": PAYMAN_REFUND_ALREADY_RECORDED,
    "amount_exceeds_captured": PAYMAN_REFUND_ALREADY_RECORDED,
    "invalid_transition": "Este pagamento não consta como pago, então não há o que estornar.",
}


def _refund_without_gateway(intent_ref: str, *, amount_q: int | None, idempotency_key: str) -> PaymentResult:
    """Estorno de intent sem gateway (dinheiro, cobrança externa): direto no Payman.

    Não há adapter para converter a resposta, então este helper fala o mesmo
    dialeto (``PaymentResult``) para o ``refund`` tratar sucesso, recusa e
    retry por um caminho só. A chave vai no campo próprio
    (``PaymentTransaction.idempotency_key``, com unicidade no banco) e também
    no ``gateway_id``, que é como os adapters reais identificam a devolução: o
    Payman deduplica pelos dois, e sem isso um cancel reapresentado (worker
    morto, at-least-once) devolveria o mesmo dinheiro duas vezes.
    """
    from shopman.payman import PaymentError, PaymentService

    try:
        txn = PaymentService.refund(
            intent_ref,
            amount_q=amount_q,
            reason="order_cancelled",
            gateway_id=idempotency_key,
            idempotency_key=idempotency_key,
        )
    except PaymentError as exc:
        logger.warning(
            "payment.refund_without_gateway: Payman recusou intent=%s code=%s: %s", intent_ref, exc.code, exc.message
        )
        message = _PAYMAN_REFUND_REFUSALS.get(exc.code, REFUND_NOT_RECORDED)
        return PaymentResult(success=False, error_code=exc.code, message=message)
    return PaymentResult(success=True, transaction_id=txn.gateway_id, amount_q=txn.amount_q)


#: O que fazer, no aviso do estorno que não saiu: no Gestor, quando o pedido tem o
#: botão "Tentar o estorno de novo" (:func:`refund_retry_available`); o suporte,
#: quando não tem por onde tentar de novo daqui.
REFUND_FAILED_RETRY_HERE = (
    "No Gestor de pedidos, abra o pedido e toque em Tentar o estorno de novo, com a autorização "
    "de um gerente; se o cliente perguntar, diga que o estorno está sendo feito."
)
REFUND_FAILED_SUPPORT = (
    "O suporte recebeu este aviso por e-mail e resolve no Pix ou no cartão; se o cliente "
    "perguntar, diga que o estorno está sendo feito."
)


def alert_refund_failed(order, intent_ref, amount_q, detail) -> None:
    """Alerta crítico de operador para estorno falho: o dinheiro pode estar retido.

    A frase do que fazer depende do pedido: com o botão "Tentar o estorno de novo"
    no Gestor, ela leva até ele; sem o botão, o suporte resolve (F-13).
    """
    from shopman.utils.monetary import format_money

    from shopman.shop.services.observability import create_operator_alert

    try:
        amount_display = f"R$ {format_money(amount_q)}" if amount_q is not None else "valor a apurar"
    except Exception:
        logger.debug("alert_refund_failed: money format failed for amount_q=%s", amount_q, exc_info=True)
        amount_display = "valor a apurar"

    next_step = REFUND_FAILED_RETRY_HERE if refund_retry_available(order) else REFUND_FAILED_SUPPORT
    reference = f" Referência do pagamento: {intent_ref}." if intent_ref else ""
    create_operator_alert(
        type="payment_refund_failed",
        severity="critical",
        message=(
            f"O estorno do pedido {order.ref} ({amount_display}) não saiu: {str(detail).rstrip('.')}. O dinheiro "
            f"do cliente pode estar retido. {next_step}{reference}"
        ),
        order_ref=order.ref,
        dedupe_key=f"payment_refund_failed:{order.ref}",
    )


def cancel(order, *, reason: str = "order_cancelled") -> None:
    """Cancel an unpaid payment intent.

    Captured payments are not cancelled here; those still go through
    ``refund()`` so Payman remains the canonical payment state.
    """
    payment_data = (order.data or {}).get("payment", {})
    intent_ref = payment_data.get("intent_ref")
    if not intent_ref:
        return

    status = (get_payment_status(order) or "").lower()
    if status in {"captured", "paid", "refunded", "cancelled", "unknown"}:
        return

    method = payment_data.get("method", "pix")
    adapter = _adapter_for_persisted_intent(intent_ref, method=method)
    if not adapter or not hasattr(adapter, "cancel"):
        return

    try:
        result = adapter.cancel(intent_ref, reason=reason)
        if result.success:
            logger.info("payment.cancel: cancelled %s for order %s", intent_ref, order.ref)
    except Exception as exc:
        logger.warning("payment.cancel: failed for order %s: %s", order.ref, exc)


# ── facades ──

_PAID_STATUSES = {"captured", "paid"}


def cancel_stale_intents(
    order, *, keep_intent_ref: str, reason: str = "superseded_by_captured_payment",
) -> int:
    """Cancel same-order pending/authorized intents once one intent wins.

    A stale Pix QR or Stripe link remains payable at its provider. For Efí/mock
    Pix and Stripe hosted checkout the provider-origin adapter must therefore
    cancel first (the Stripe one expires the open Checkout Session); only a
    successful provider result authorizes the local Payman transition. Other
    methods keep the established local cleanup behavior.
    """
    if not keep_intent_ref and reason == "superseded_by_captured_payment":
        return 0
    try:
        from shopman.payman import PaymentService

        count = 0
        for intent in PaymentService.get_by_order(order.ref):
            if intent.ref == keep_intent_ref:
                continue
            if intent.status not in {"pending", "authorized"}:
                continue
            method = str(intent.method or "").lower()
            gateway = str(intent.gateway or "").lower()
            remote = (method == "pix" and gateway in {"efi", "mock"}) or (
                method in HOSTED_CHECKOUT_METHODS and gateway == "stripe"
            )
            try:
                if remote:
                    adapter = (
                        _adapter_for_persisted_intent(intent.ref, method="pix")
                        if method == "pix"
                        else import_module(_PAYMENT_GATEWAY_ADAPTER_PATHS[gateway])
                    )
                    if adapter is None or not hasattr(adapter, "cancel"):
                        _alert_stale_intent_cancel_failed(
                            order,
                            intent_ref=intent.ref,
                            gateway=str(intent.gateway or ""),
                            error="Adapter de origem indisponível.",
                        )
                        continue
                    result = adapter.cancel(intent.ref, reason=reason)
                    if not getattr(result, "success", False):
                        _alert_stale_intent_cancel_failed(
                            order,
                            intent_ref=intent.ref,
                            gateway=str(intent.gateway or ""),
                            error=(
                                getattr(result, "message", "")
                                or getattr(result, "error_code", "")
                                or "Cancelamento recusado pelo gateway."
                            ),
                        )
                        continue
                    # Adapters can own the Payman write (Efí/mock do). Re-read
                    # and complete it only after provider success so a remote
                    # failure can never be disguised as cancelled locally.
                    refreshed = PaymentService.get(intent.ref)
                    if refreshed.status not in {"cancelled", "failed"}:
                        PaymentService.cancel(
                            intent.ref,
                            reason=reason,
                        )
                    count += 1
                    continue
                PaymentService.cancel(intent.ref, reason=reason)
                count += 1
            except Exception as exc:
                logger.warning(
                    "payment.cancel_stale_intent_failed order=%s intent=%s",
                    order.ref,
                    intent.ref,
                    exc_info=True,
                )
                if remote:
                    _alert_stale_intent_cancel_failed(
                        order,
                        intent_ref=intent.ref,
                        gateway=str(intent.gateway or ""),
                        error=str(exc),
                    )
        return count
    # O laço interno já gritava por intent; o `except` de fora ficou mudo — e é
    # ele que pega a falha que impede o laço INTEIRO de rodar. Sem esta faxina,
    # todo QR antigo do pedido continua pagável depois de um já ter sido pago:
    # o cliente paga duas vezes e a loja descobre pela reclamação.
    except Exception:
        logger.warning("payment.cancel_stale_intents_failed order=%s", order.ref, exc_info=True)
        return 0


def void_open_charge(order, *, reason: str) -> None:
    """O pedido deixou de dever: cancela a cobrança aberta no gateway e tira o código ou o link do pedido.

    O pedido só esquece a cobrança que morreu de fato. A que o gateway não cancelou
    fica à vista (``cancel_stale_intents`` já alertou a loja), e a capturada é fato.
    """
    from django.db import transaction
    from shopman.orderman.models import Order

    cancel_stale_intents(order, keep_intent_ref="", reason=reason)
    with transaction.atomic():
        locked = Order.objects.select_for_update().get(pk=order.pk)
        payment_data = dict((locked.data or {}).get("payment") or {})
        intent_ref = payment_data.get("intent_ref")
        intent = _payman_intent(intent_ref) if intent_ref else None
        if intent is not None and intent.status in {"cancelled", "failed"}:
            _forget_intent_presentation(locked, payment_data)
    order.data = locked.data


def _alert_stale_intent_cancel_failed(order, *, intent_ref: str, gateway: str, error: str) -> None:
    """Make an old, still-payable charge (Pix or link) visible without claiming it was cancelled."""
    logger.error(
        "payment.stale_pix_cancel_failed order=%s intent=%s gateway=%s error=%s",
        order.ref,
        intent_ref,
        gateway or "-",
        error,
    )
    try:
        from shopman.shop.services.observability import create_operator_alert

        create_operator_alert(
            type="payment_reconciliation_failed",
            severity="critical",
            message=(
                f"A cobrança antiga {intent_ref} do pedido {order.ref} continua potencialmente "
                f"pagável no gateway {gateway or 'desconhecido'}. O cancelamento remoto falhou; "
                "não foi feita baixa local. Concilie antes de reenviar uma cobrança."
            ),
            order_ref=order.ref,
            dedupe_key=f"stale-pix-cancel:{intent_ref}",
            intent_ref=intent_ref,
            gateway=gateway,
            error=str(error)[:200],
        )
    except Exception:
        logger.warning(
            "payment.stale_pix_cancel_alert_failed order=%s intent=%s",
            order.ref,
            intent_ref,
            exc_info=True,
        )


def read_payments_for(orders):
    """Batch observation for projections only; no model attributes or shared cache.

    Lê o intent do pedido E os intents de cada tender: venda mista do terminal
    liquida um intent por método e só grava ``payment.intent_ref`` quando há um
    método só (``settle_terminal_tenders``). Quem soma o que entrou precisa dos
    dois (:func:`captured_balance_q` com ``payment_reads``).
    """
    from shopman.payman import PaymentService

    refs: set[str] = set()
    for order in orders:
        refs.update(order_intent_refs(order))
    try:
        return PaymentService.read_many(ref for ref in refs if ref)
    except Exception:
        logger.warning("payment.batch_read_failed", exc_info=True)
        return {}  # Every referenced intent becomes unknown, never embedded paid.


def order_intent_refs(order) -> list[str]:
    """Os intents do pedido, sem repetição: o do pedido e os de cada tender."""
    payment_data = (order.data or {}).get("payment") or {}
    refs: list[str] = []
    for ref in [payment_data.get("intent_ref"), *(
        tender.get("intent_ref") for tender in payment_data.get("tenders") or [] if isinstance(tender, dict)
    )]:
        ref = str(ref or "").strip()
        if ref and ref not in refs:
            refs.append(ref)
    return refs


def get_payment_status(order, *, payment_reads=None) -> str | None:
    """
    Retorna o status canônico de pagamento via Payman.

    Consulta PaymentService pelo intent_ref. Retorna None para pedidos sem
    intent/status (dinheiro ainda não recebido: COD por acertar, loja online
    a pagar no balcão). Venda em dinheiro do PDV tem intent capturado e
    responde ``"captured"`` como qualquer outro método. Se existe intent mas
    Payman não responde, retorna ``"unknown"`` para impedir decisões
    operacionais fail-open.
    """
    payment_data = (order.data or {}).get("payment") or {}
    embedded_status = _embedded_payment_status(payment_data)
    intent_ref = payment_data.get("intent_ref")
    if not intent_ref:
        return embedded_status
    if payment_reads is not None:
        observed = payment_reads.get(intent_ref)
        return observed.status if observed is not None else "unknown"
    try:
        from shopman.payman import PaymentService

        intent = PaymentService.get(intent_ref)
        return intent.status
    except Exception:
        logger.warning(
            "get_payment_status: unable to read intent for order %s intent=%s",
            order.ref,
            intent_ref,
            exc_info=True,
        )
        return "unknown"


def lock_order_payment(order) -> None:
    """Hold the payment rows used by a local Order guard until its caller commits.

    Call only after locking Order in an existing atomic block. No provider I/O.
    Payman capture/refund/cancel use these same intent locks.
    """
    from django.db.models import Q
    from shopman.payman.models import PaymentIntent

    intent_ref = str(((order.data or {}).get("payment") or {}).get("intent_ref") or "")
    list(PaymentIntent.objects.select_for_update().filter(Q(order_ref=order.ref) | Q(ref=intent_ref)).order_by("pk"))


def _held_intents(order) -> list:
    """Os intents do pedido com dinheiro capturado, TODOS: os que ele referencia e os outros.

    O pedido só guarda o intent da cobrança da vez (``payment.intent_ref``) e os dos
    tenders; um Pix pago num intent anterior (o cliente pagou o QR velho depois de outro
    ser gerado) continua sendo dinheiro do pedido no Payman (``order_ref``).
    """
    from shopman.payman import PaymentService

    return list(PaymentService.get_by_order(order.ref).filter(status__in=("captured", "refunded")).order_by("id"))


def held_by_order_q(order) -> int | None:
    """O que entrou e continua na casa, somando TODOS os intents do pedido no Payman.

    A régua do estorno do cancelamento (:func:`gateway_refund_owed_q`), para quem precisa
    dizer o mesmo ANTES do gesto: a frase do dinheiro no diálogo de cancelar e de recusar
    lia só os intents que o pedido referencia (:func:`captured_balance_q`) e dizia
    "Nada foi cobrado" de um Pix pago num intent anterior, que o estorno devolve (#2710).
    ``None`` quando o Payman não responde: "não sei" nunca vira zero.
    """
    try:
        return sum(max(0, _net_held_q(intent)) for intent in _held_intents(order))
    # silêncio-deliberado: sem o Payman, nada se afirma (o chamador cala a frase).
    except Exception:
        logger.warning("payment.held_by_order_unreadable order=%s", order.ref, exc_info=True)
        return None


def captured_balance_q(order, *, payment_reads=None) -> int | None:
    """O que entrou e continua na casa, somando TODOS os intents do pedido.

    Capturado menos devolvido e contestado, em cada intent do pedido E de cada
    tender: a venda mista do terminal liquida um intent por método e só grava
    ``payment.intent_ref`` quando há um método só, então ler apenas aquele
    intent dizia "zero pago" para uma venda mista paga.

    - ``payment_reads`` (de :func:`read_payments_for`) serve a leitura em lote,
      sem consulta por pedido; sem ele, cada intent é lido no Payman.
    - ``None`` quando algum intent não pôde ser lido — "não sei" nunca vira
      "zero", porque zero pago num pedido pago faria o balcão cobrar de novo.
    - Pedido sem intent nenhum devolve ``0``: nada foi recebido pelo Payman.
    """
    total = 0
    for ref in order_intent_refs(order):
        if payment_reads is not None:
            observed = payment_reads.get(ref)
            balance_q = (
                int(observed.captured_q) - int(observed.refunded_q) - int(observed.chargeback_q)
                if observed is not None else None
            )
        else:
            balance_q = _payman_captured_balance_q(ref)
        if balance_q is None:
            return None
        total += balance_q
    return total


def on_account_q(order) -> int:
    """Quanto do pedido foi para a CONTA DA CASA (tender ``account``).

    É obrigação do cliente já reconhecida: não é dinheiro recebido, e também não
    é saldo a cobrar no balcão — cobrá-lo de novo seria cobrar duas vezes.
    """
    from shopman.shop.services import order_composition

    payment_data = (order.data or {}).get("payment") or {}
    tenders = [t for t in payment_data.get("tenders") or [] if isinstance(t, dict)]
    if tenders:
        return sum(int(t.get("amount_q") or 0) for t in tenders if t.get("method") == "account")
    return order_composition.effective_total_q(order) if payment_data.get("method") == "account" else 0


def balance_due_q(order, *, payment_reads=None) -> int | None:
    """O que falta receber: total EFETIVO menos o que entrou e o que foi para a conta.

    O total é o de :func:`order_composition.effective_total_q` (o pedido ajustado
    vale pelo total novo, não pelo selado). Nunca negativo — pagamento a mais não
    vira saldo. ``None`` quando o Payman não respondeu por algum intent.

    **iFood** é a exceção: a prova é o payload do iFood (``payments``), não o
    Payman — a casa não cobra o pedido do marketplace. Pré-pago é saldo zero;
    pendente é o ``pending_q`` que ainda se cobra na porta; sem evidência, ``None``.
    Depois do acerto no balcão (``payment.cod_settled_at``) o saldo é zero: o
    dinheiro já entrou, mesmo que o payload do iFood siga dizendo pendente.
    """
    from shopman.shop.services import order_composition

    if order.channel_ref == "ifood":
        return _ifood_balance_due_q(order, order_composition.effective_total_q(order))

    captured = captured_balance_q(order, payment_reads=payment_reads)
    if captured is None:
        return None
    return max(0, order_composition.effective_total_q(order) - captured - on_account_q(order))


def due_at_door(order, *, payment_reads=None) -> tuple[tuple[str, int], ...]:
    """O que o entregador ainda recebe na porta: ``((forma, centavos), ...)``, vazio quando nada.

    O cálculo ÚNICO de quanto falta receber na entrega. Todo mundo que diz esse
    valor lê daqui: a observação da corrida, o Gestor, os papéis, o troco que
    sai, a maquininha e o "Entregador voltou". São as formas pendentes combinadas
    para a porta, nunca acima do saldo (:func:`balance_due_q`): o que já entrou
    no balcão, na conta da casa ou online não se cobra de novo, e item retirado
    depois de pago não deixa cobrança sobrando. Sem linhas, a forma do topo
    responde pelo saldo inteiro. Payman mudo: vale o combinado nas linhas.
    """
    from shopman.shop.services import order_composition
    from shopman.shop.services.order_helpers import get_fulfillment_type

    payment_data = (order.data or {}).get("payment") or {}
    if (
        get_fulfillment_type(order) != "delivery"
        or payment_data.get("collection") != "on_delivery"
        or payment_data.get("cod_settled_at")
    ):
        return ()
    tenders = [t for t in payment_data.get("tenders") or [] if isinstance(t, dict)] or [
        {"method": payment_data.get("method"), "status": payment_data.get("status"),
         "amount_q": order_composition.effective_total_q(order)}
    ]
    lines = [
        (str(t.get("method") or ""), max(0, int(t.get("amount_q") or 0))) for t in tenders
        if t.get("status") not in {"received", "captured", "paid"}
        and t.get("collection", "on_delivery") == "on_delivery" and t.get("method") != "account"
    ]
    due = balance_due_q(order, payment_reads=payment_reads)
    left = sum(amount for _method, amount in lines) if due is None else due
    out = []
    for method, amount in lines:
        amount = min(amount, left)
        left -= amount
        if amount > 0:
            out.append((method, amount))
    return tuple(out)


def leaves_with_courier(order, *, payment_reads=None) -> tuple[tuple[str, int], ...]:
    """A cobrança para a qual a casa manda troco ou maquininha: :func:`due_at_door`, menos o pedido de teste.

    Ninguém cobra o pedido de teste, e só aqui a cobrança na porta pergunta isso.
    """
    from shopman.shop.services.order_helpers import is_test_order

    return () if is_test_order(order) else due_at_door(order, payment_reads=payment_reads)


@dataclass(frozen=True)
class DoorRegister:
    """O que a casa lança quando o entregador volta, ou por que não dá para lançar."""

    lines: tuple[tuple[str, int], ...] = ()
    reason: str = ""


def registers_at_door(order, *, payment_reads=None) -> DoorRegister:
    """O que a casa registra na volta do entregador, a partir de :func:`leaves_with_courier`.

    Só quando tudo é dinheiro, débito ou crédito e soma o que falta receber: é o
    que o acerto aceita. Fora disso não há gesto que feche, e o motivo vai para
    a tela em vez de o valor se perder calado.
    """
    from shopman.utils.monetary import format_money

    lines = leaves_with_courier(order, payment_reads=payment_reads)
    if not lines:
        return DoorRegister()
    methods = {method for method, _amount in lines}
    by_hand = (" Se o entregador trouxer dinheiro, lance em Entrada de caixa." if "cash" in methods else "") + (
        " O valor do cartão se confere na maquininha." if methods & {"credit", "debit"} else "")
    if "pix" in methods:
        where = " no portal do iFood" if order.channel_ref == "ifood" else ""
        return DoorRegister(reason=f"O Pix na entrega não entra no caixa da loja: confira se ele entrou{where}.{by_hand}")
    if not methods <= {"cash", "credit", "debit", "mixed"}:
        return DoorRegister(reason="O pedido não diz se o cliente paga na entrega em dinheiro ou no cartão: confirme com ele.")
    due, total = balance_due_q(order, payment_reads=payment_reads), sum(amount for _method, amount in lines)
    if house_receivable_q(order) is None:
        why = "O iFood não disse quanto falta receber"
    elif due not in {None, total}:
        why = f"As formas da entrega somam R$ {format_money(total)}, mas falta receber R$ {format_money(due)}"
    else:
        return DoorRegister(lines=lines)
    return DoorRegister(reason=f"{why}: este valor não entra no caixa sozinho.{by_hand}")


def house_receivable_q(order) -> int | None:
    """Quanto deste pedido a CASA recebe: o total, menos o pago ao iFood; ``None`` se ele não prova quanto falta.

    Não desconta o que já entrou (isso é :func:`balance_due_q`).
    """
    from shopman.shop.services import order_composition

    total_q = order_composition.effective_total_q(order)
    return _ifood_receivable_q(order, total_q) if order.channel_ref == "ifood" else total_q


def _ifood_balance_due_q(order, total_q: int) -> int | None:
    payment = (order.data or {}).get("payment") or {}
    if payment.get("cod_settled_at"):
        # O saldo foi recebido pela casa (balcão ou porta); o payload do iFood não é
        # reescrito (é fato do marketplace), mas a casa já não tem o que cobrar.
        return 0
    return _ifood_receivable_q(order, total_q)


def _ifood_receivable_q(order, total_q: int) -> int | None:
    from shopman.shop.services.ifood_ingest import payment_status_from_payload

    payments = ((order.data or {}).get("ifood") or {}).get("payments") or {}
    # O total EFETIVO, não o selado: o pedido que o cliente alterou no iFood é
    # pago pelo total novo (``ifood.payments`` é relido no ORDER_PATCHED).
    status = payment_status_from_payload(payments, int(total_q or 0))
    if status == "paid":
        return 0
    if status == "pending":
        pending_q = int(payments.get("pending_q") or 0)
        return max(0, min(total_q, pending_q) if pending_q > 0 else total_q)
    return None


def has_sufficient_captured_payment(order, *, payment_reads=None) -> bool:
    """O Payman mostra dinheiro capturado cobrindo o total EFETIVO do pedido?

    Soma todos os intents do pedido (:func:`captured_balance_q`) e compara com
    :func:`order_composition.effective_total_q` — o pedido ajustado (iFood
    alterado depois de confirmado) vale pelo total novo, não pelo selado. Quando
    o pedido tem ``payment.intent_ref``, o estado daquele intent ainda precisa
    ser de dinheiro capturado (ou devolvido em parte).
    """
    from shopman.shop.services import order_composition

    payment_data = (order.data or {}).get("payment") or {}
    if not order_intent_refs(order):
        # Pedido importado/antigo, sem intent no Payman: vale o estado gravado.
        return (_embedded_payment_status(payment_data) or "") in _PAID_STATUSES

    if payment_data.get("intent_ref"):
        status = (get_payment_status(order, payment_reads=payment_reads) or "").lower()
        if status not in _PAID_STATUSES | {"refunded"}:
            return False

    balance_q = captured_balance_q(order, payment_reads=payment_reads)
    if balance_q is None:
        return False
    return balance_q >= order_composition.effective_total_q(order)


def can_cancel(order) -> bool:
    """True se o cliente pode cancelar sozinho (``policies/customer_cancellation``).

    Antes do preparo, pago ou não: o dinheiro capturado volta pelo próprio
    cancelamento (``lifecycle._on_cancelled``), e o cartão só autorizado tem a
    reserva desfeita. O pagamento ilegível (``unknown``) continua bloqueando.
    """
    from shopman.shop.policies import customer_cancellation

    if order.status not in customer_cancellation.BEFORE_PREPARATION_STATUSES:
        return False
    return customer_cancellation.can_self_cancel(order.status, payment_status=get_payment_status(order) or "")


def _record_gateway_authorization(order, *, intent_ref: str) -> str:
    """Grava no Payman a autorização que o gateway confirma. Retorna o estado.

    Devolve ``"authorized"`` (nem pago nem não-pago): para o timeout isso é
    "não cancele", e para o acompanhamento é "mostre o degrau de autorizado".
    """
    from shopman.payman import PaymentError, PaymentService

    try:
        intent = PaymentService.get(intent_ref)
    except PaymentError:
        # O gateway confirma uma autorização que o Payman não tem: dinheiro preso
        # sem intent local. O estado fica indeterminado e a falha aparece.
        logger.warning("payment.gateway_authorization_intent_missing order=%s intent=%s", order.ref, intent_ref)
        return "indeterminate"

    if str(intent.status or "").lower() == "authorized":
        return "authorized"

    try:
        PaymentService.authorize(intent_ref, gateway_id=intent.gateway_id or intent_ref)
    except PaymentError as exc:
        logger.warning(
            "payment.gateway_authorize_rejected order=%s intent=%s code=%s",
            order.ref,
            intent_ref,
            getattr(exc, "code", ""),
        )
        return "indeterminate"

    order.emit_event(
        event_type="payment.authorized",
        actor="payment.gateway_reconcile",
        payload={"intent_ref": intent_ref},
    )
    logger.info("payment.gateway_authorization_recovered order=%s intent=%s", order.ref, intent_ref)

    # Pedido já aceito com autorização recém-descoberta: quem captura é a mesma
    # regra do lifecycle (``_on_accepted``), que aqui já passou e não voltará.
    from shopman.orderman.models import Order

    if order.status == Order.Status.ACCEPTED:
        capture(order)
        order.refresh_from_db()
        if has_sufficient_captured_payment(order) is True:
            from shopman.shop.lifecycle import dispatch

            dispatch(order, "on_paid")
            return "paid"
    if order.status == Order.Status.NEW:
        # O webhook perdido também não pode deixar a autorização sem vigia.
        from shopman.shop.services import card_authorization

        card_authorization.watch(order)
    return "authorized"


def settle_from_gateway(order) -> str:
    """Pergunta ao gateway se este pedido já foi pago e, se foi, liquida.

    É a rede contra webhook perdido, e serve dois chamadores com necessidades
    opostas: o timeout, que precisa saber se pode cancelar, e o acompanhamento,
    que precisa mostrar a verdade quando o cliente volta do gateway. Os dois
    fazem a mesma pergunta e querem a mesma escrita, então há uma implementação
    só. Retorna:

      ``"paid"``          — gateway mostra captura; o Payman foi reconciliado
                            e o caminho de pago (on_paid) foi disparado;
      ``"authorized"``    — cartão em ``requires_capture``: dinheiro reservado,
                            autorização gravada no Payman, captura é do
                            lifecycle. NÃO cancelar;
      ``"unpaid"``        — gateway respondeu e não há pagamento (cancelar ok);
      ``"indeterminate"`` — sem resposta confiável (NÃO cancelar nesta rodada).

    ⚠️ **Vale para PIX e para CARTÃO.** Enquanto a primeira linha era
    ``if method != "pix": return "unpaid"``, um pedido de cartão pago no Stripe
    era declarado "não pago" sem que ninguém perguntasse a ninguém — o guard que
    existe para não cancelar pedido pago autorizava justamente isso. A porta
    verdadeira nunca foi o método: é o adapter ter ``check_gateway_status``, e
    agora os três (efí, stripe, mock) têm.
    """
    payment_data = (order.data or {}).get("payment") or {}
    method = str(payment_data.get("method") or "").lower()
    intent_ref = payment_data.get("intent_ref")
    # Só o que passou por GATEWAY volta dele. Crédito e débito do balcão não têm
    # webhook para conciliar: a maquininha é física e a prova é o papel dela.
    if method not in _GATEWAY_METHODS or not intent_ref:
        return "unpaid"

    adapter = _adapter_for_persisted_intent(intent_ref, method=method)
    if adapter is None:
        # An intent exists but its persisted provider route cannot be loaded.
        # That is uncertainty, never evidence that the customer did not pay.
        return "indeterminate"

    # ── A pergunta é de LEITURA, e a resposta não pode ter efeito colateral ──
    #
    # Aqui se perguntava com ``adapter.capture()``, e capture é verbo de escrita.
    # No adapter da Efí ele é "confere no gateway e, se CONCLUIDA, reconcilia" —
    # inofensivo. No ``payment_mock`` ele captura INCONDICIONALMENTE e devolve
    # sucesso. Com o mock configurado (que é o caso do staging), todo PIX que
    # vencia sem ninguém pagar era promovido a "pago" aqui: estoque baixado,
    # cozinha acionada, cliente avisado. E o gatilho não era nem o worker: era o
    # próprio cliente recarregando o acompanhamento, que chamava
    # ``resolve_timeouts_if_due`` a cada GET (hoje o GET só lê).
    #
    # ``check_gateway_status`` é o verbo de leitura, e o docstring dele no adapter
    # da Efí já dizia para que serve: "safety check before cancelling expired
    # intents". Ele existia e não estava sendo usado.
    check_gateway_status = getattr(adapter, "check_gateway_status", None)
    if check_gateway_status is None:
        # Adapter sem verbo de leitura não autoriza captura por dedução: inventar
        # pagamento é pior do que adiar o cancelamento por mais uma rodada.
        logger.warning(
            "payment.timeout_gateway_check_unsupported order=%s adapter=%s",
            order.ref,
            getattr(adapter, "__name__", adapter),
        )
        return "indeterminate"

    try:
        gateway_state = str(check_gateway_status(intent_ref) or "")
    except Exception:
        logger.warning("payment.timeout_gateway_check_failed order=%s", order.ref, exc_info=True)
        return "indeterminate"

    if gateway_state == "authorized":
        # Cartão em ``requires_capture``: o cliente fez a parte dele e o dinheiro
        # está reservado para a loja, mas ainda NÃO entrou. Aqui só se registra a
        # autorização — capturar é decisão do lifecycle (``_on_accepted``), que
        # cobra quando a loja aceita. Reconciliar não pode virar atalho para
        # cobrar antes do aceite: é exatamente a linha que o caso do pedido E54
        # ensinou a não cruzar.
        #
        # Registrar já muda tudo o que o cliente lê: sem isto o Payman segue em
        # ``pending``, o degrau da cascata continua sendo "Pagar com cartão", e
        # quem acabou de pagar no Stripe volta para uma tela que pede pagamento.
        return _record_gateway_authorization(order, intent_ref=intent_ref)
    if gateway_state == "declined":
        # Cartão recusado com a sessão ainda aberta: não há pagamento (o timeout
        # pode seguir), e o cliente precisa saber que o cartão não passou.
        try:
            record_card_decline(order)
        # silêncio-deliberado: a recusa é aviso de tela; não segura a resposta.
        except Exception:
            logger.warning("payment.card_decline_record_failed order=%s", order.ref, exc_info=True)
        return "unpaid"
    if gateway_state != "captured":
        # "pending"/"cancelled": o gateway respondeu e não há pagamento.
        # "not_found": o intent nunca existiu, então também não há pagamento —
        # e isto NÃO é incerteza, senão a directive de timeout tenta para sempre
        # um pedido que nunca teve cobrança.
        # Qualquer outra coisa ("error", status novo do provedor) é estado
        # incerto, e incerto espera.
        return "unpaid" if gateway_state in {"pending", "cancelled", "not_found"} else "indeterminate"

    # Só AQUI, já sabendo que o gateway tem captura, é que se escreve.
    #
    # E antes de escrever, perguntar se já não está escrito: o Payman admite UMA
    # captura por intent, então recapturar um intent já reconciliado devolve
    # ``invalid_transition``. Como o código lia qualquer falha que não fosse
    # "error" como "não pago", um pedido efetivamente PAGO era cancelado quando
    # outro caminho reconciliava primeiro. É a mesma perda de dinheiro do cliente
    # que este módulo existe para impedir, pela porta de trás.
    from shopman.payman import PaymentError, PaymentService

    try:
        already_captured_q = PaymentService.captured_total(intent_ref)
    except PaymentError:
        already_captured_q = 0

    card_funding = None
    if already_captured_q > 0:
        transaction_id = ""
        captured_amount_q = already_captured_q
    else:
        try:
            result = adapter.capture(intent_ref)
        except Exception:
            logger.warning("payment.timeout_gateway_capture_failed order=%s", order.ref, exc_info=True)
            return "indeterminate"

        if not result.success:
            # O gateway disse "captured" e a reconciliação não fechou: divergência
            # real, que não se resolve cancelando o pedido do cliente.
            logger.warning(
                "payment.timeout_gateway_capture_rejected order=%s error=%s",
                order.ref,
                result.error_code,
            )
            return "indeterminate"

        transaction_id = result.transaction_id
        captured_amount_q = result.amount_q
        card_funding = result.card_funding if isinstance(getattr(result, "card_funding", None), str) else None

    # Read classification from the durable Payman intent after reconciliation.
    # A gateway status/result is not allowed to declare its own financial mode.
    from shopman.shop.services.payment_provenance import confirmation_provenance

    provenance = confirmation_provenance(_payman_intent(intent_ref))

    # Pagou e o webhook se perdeu: promover ao caminho de pago. SOB LOCK +
    # re-check de captured_at — dois resolvers concorrentes (handler do
    # directive + resolve lazy no acesso) não podem despachar on_paid duas
    # vezes. Só quem carimba captured_at primeiro segue para o dispatch.
    from django.db import transaction
    from shopman.orderman.models import Order

    with transaction.atomic():
        locked = Order.objects.select_for_update().get(pk=order.pk)
        locked_payment = dict((locked.data or {}).get("payment") or {})
        if locked_payment.get("captured_at"):
            order.refresh_from_db()
            return "paid"  # outro resolver já promoveu — não duplicar
        locked_payment["transaction_id"] = transaction_id
        locked_payment["captured_at"] = timezone.now().isoformat()
        if card_funding:
            locked_payment["card_funding"] = card_funding
        locked_payment.update(provenance)
        locked_data = dict(locked.data or {})
        locked_data["payment"] = locked_payment
        locked.data = locked_data
        locked.save(update_fields=["data", "updated_at"])

    order.refresh_from_db()
    cancel_stale_intents(order, keep_intent_ref=intent_ref)
    order.emit_event(
        event_type="payment.captured",
        actor="payment.timeout_gateway_check",
        payload={"method": method, "amount_q": captured_amount_q or order_composition.effective_total_q(order)},
    )

    from shopman.shop.lifecycle import dispatch

    dispatch(order, "on_paid")
    return "paid"


# Intervalo mínimo entre duas perguntas ao gateway pelo MESMO pedido. Existe para
# o acompanhamento poder pedir a conferência (POST ``payment/check/``) a cada volta
# à aba sem transformar cada uma numa chamada de rede ao provedor. Curto de propósito: quem volta do
# checkout do Stripe tem que ver a verdade no primeiro carregamento, e a última
# pergunta desse pedido foi lá atrás, na criação do intent.
GATEWAY_RECHECK_SECONDS = 20


def _gateway_recheck_is_due(order) -> bool:
    payment = (order.data or {}).get("payment") or {}
    raw = payment.get("gateway_checked_at")
    if not raw:
        return True
    checked_at = parse_datetime(str(raw))
    if checked_at is None:
        return True
    if timezone.is_naive(checked_at):
        checked_at = timezone.make_aware(checked_at, timezone.get_current_timezone())
    return (timezone.now() - checked_at).total_seconds() >= GATEWAY_RECHECK_SECONDS


def _stamp_gateway_check(order) -> None:
    """Carimba a hora da pergunta, para o throttle. Best-effort por desenho.

    Falhar aqui não pode impedir a liquidação: o pior que acontece sem o carimbo
    é perguntar de novo cedo demais.
    """
    try:
        from shopman.shop.services.order_helpers import merge_order_data

        merge_order_data(order, {"gateway_checked_at": timezone.now().isoformat()}, block="payment")
    # O carimbo é só o throttle da pergunta ao gateway, e a liquidação não pode
    # parar por causa dele.
    # silêncio-deliberado: sem o carimbo, o pior que acontece é perguntar cedo demais.
    except Exception:
        logger.debug("payment.gateway_check_stamp degraded", exc_info=True)


def gateway_check_applies(order) -> bool:
    """Este pedido é dos que a conferência com o gateway cobre? Só LÊ.

    Cartão/link hospedado com intenção, pedido aberto (novo ou aceito) e ainda
    sem captura suficiente. É o que a tela do operador lê para saber se pede o
    comando de conferência (``reconcile_with_gateway_if_due``); o intervalo
    mínimo entre perguntas fica no comando, não aqui.
    """
    from shopman.orderman.models import Order

    payment = (order.data or {}).get("payment") or {}
    method = str(payment.get("method") or "").lower()
    if method not in HOSTED_CHECKOUT_METHODS or not payment.get("intent_ref"):
        return False
    if order.status not in {Order.Status.NEW, Order.Status.ACCEPTED}:
        return False
    return has_sufficient_captured_payment(order) is not True


def reconcile_with_gateway_if_due(order) -> bool:
    """Volta do gateway: perguntar se pagou, e liquidar se pagou. Retorna se mudou.

    ⚠️ **Isto é o que faltava para a volta do Stripe fazer sentido.** O
    ``success_url`` devolve o cliente para o acompanhamento, e o acompanhamento
    lia só o Payman — que só sabe o que o webhook contou. Webhook atrasado é
    corrida (o cliente chega antes); webhook quebrado é dano permanente
    (endpoint errado no painel, segredo de outro ambiente, 400 na assinatura).
    Nos dois casos o cliente pagava e continuava lendo "Pagar com cartão".

    A conferência do acompanhamento (o POST ``orders/<ref>/payment/check/``, que
    a tela pede ao abrir) e o ``reconcile_payments`` do worker fecham esse
    buraco: pedido de cartão aberto e não capturado pergunta ao gateway, no máximo a cada
    ``GATEWAY_RECHECK_SECONDS``. Não substitui o webhook (que é quem responde
    rápido e sem cliente na tela) — é o piso por baixo dele.

    **Só cartão, de propósito.** O PIX já tem rede: o cliente não sai do site, o
    webhook empurra por SSE, e no vencimento ``settle_from_gateway`` pergunta à
    Efí antes de cancelar. Estender a pergunta preguiçosa ao PIX poria uma
    chamada à Efí a cada 20s enquanto alguém encara o QR code, para cobrir um
    caso que já está coberto. O cartão é que não tinha rede nenhuma: o cliente
    SAI do site, e ao voltar não há sinal nenhum além desta conferência.
    """
    if not gateway_check_applies(order):
        return False
    if not _gateway_recheck_is_due(order):
        return False

    _stamp_gateway_check(order)
    try:
        state = settle_from_gateway(order)
    except Exception:
        logger.warning("payment.gateway_reconcile_failed order=%s", order.ref, exc_info=True)
        return False
    if state in {"paid", "authorized"}:
        order.refresh_from_db()
        return True
    return False


def mock_capture_allowed(method: str | None = None) -> bool:
    """A captura simulada está liberada NESTE ambiente, para ESTE método?

    Dono ÚNICO da pergunta — o endpoint (``storefront/api/payment.py``) e a
    projection do acompanhamento (``projections/order_tracking.py``) consultam
    esta função, e não cada um a sua fórmula.

    ⚠️ **Duas perguntas diferentes, dois interruptores.**
    ``SHOPMAN_ALLOW_MOCK_PAYMENT_ADAPTERS`` responde "este ambiente pode rodar com
    gateway simulado?", e existe para o check ``SHOPMAN_E003`` não reprovar o
    deploy de um staging sem credenciais. Ele **não** pode responder também
    "o cliente pode quitar o próprio pedido com um clique?" — enquanto respondia,
    a loja pública de staging (DEBUG=False, ALLOW_MOCK=true) mostrava o botão
    "Simular pagamento" na tela de Pix de qualquer visitante, e um clique
    disparava ``on_paid``: estoque baixado, cozinha acionada, produto entregue.

    Por isso a afordância de teste tem interruptor próprio,
    ``SHOPMAN_EXPOSE_MOCK_CAPTURE``, que nasce desligado. Ligar é decisão
    consciente de quem conduz uma rodada de testes, e desligar fecha a porta sem
    tocar em adapter nem arriscar o deploy.

    ⚠️ **E o método importa.** ``mock_confirm`` captura falando direto com o
    Payman, sem passar pelo adapter — então "simular" um pagamento cujo gateway é
    REAL grava captura local que o gateway não tem. Num ambiente híbrido (PIX no
    mock para o roteiro de teste, cartão no Stripe test para valer), o botão no
    pedido de cartão produziria exatamente essa divergência, destruindo a
    fidelidade que ir para o gateway real existe para comprar.

    Por isso, com ``method``, a resposta exige também que o adapter EFETIVO
    daquele método seja o simulado. ``get_adapter`` inclui a precedência de
    ``Shop.integrations`` sobre settings; ler só a env aqui poderia expor o botão
    sobre uma intent Efí quando o banco sobrescrevesse a configuração do deploy.
    """
    from django.conf import settings

    if not (settings.DEBUG or getattr(settings, "SHOPMAN_EXPOSE_MOCK_CAPTURE", False)):
        return False
    if method is None:
        return True
    adapter = get_adapter("payment", method=str(method).lower())
    return _gateway_for_adapter(adapter) == "mock"


def mock_confirm(order) -> bool:
    """DEV helper: simulate capture for local payment testing.

    Payman remains the canonical status source. This helper simulates the
    gateway side only: authorize/capture the intent, record display metadata,
    and dispatch the same paid lifecycle hook used by production webhooks.
    It must not move ``Order.status`` directly.
    """
    current_status = (get_payment_status(order) or "").lower()
    if current_status == "captured":
        return False
    if current_status == "unknown":
        logger.warning("mock_confirm: refusing unknown payment state for order %s", order.ref)
        return False

    from shopman.payman import PaymentError, PaymentService

    payment_data = dict((order.data or {}).get("payment", {}))
    intent_ref = payment_data.get("intent_ref")
    if not intent_ref:
        logger.warning("mock_confirm: refusing order %s without payment intent", order.ref)
        return False

    try:
        intent = PaymentService.get(intent_ref)
        if intent.status == "pending":
            PaymentService.authorize(intent_ref, gateway_id=f"mock_confirm_{intent_ref}")
            intent = PaymentService.get(intent_ref)
        if intent.status in ("pending", "authorized"):
            PaymentService.capture(intent_ref)
    except PaymentError as exc:
        logger.warning(
            "mock_confirm: payment transition failed: %s",
            exc,
            extra={"intent_ref": intent_ref, "order_ref": order.ref},
        )
        return False

    payment_data["captured_at"] = timezone.now().isoformat()
    data = dict(order.data or {})
    data["payment"] = payment_data
    order.data = data
    order.save(update_fields=["data", "updated_at"])

    method = payment_data.get("method", "pix")
    order.emit_event(
        event_type="payment.captured",
        actor="mock_payment",
        payload={"method": method, "amount_q": payment_data.get("amount_q", order.total_q)},
    )

    from shopman.shop.lifecycle import dispatch

    dispatch(order, "on_paid")

    return True


# ── helpers ──


def _extract_qr_data(intent: PaymentIntent) -> dict:
    """Extract QR code data from intent metadata or client_secret."""
    if intent.metadata:
        return intent.metadata

    if intent.client_secret:
        # Só o Pix chega aqui (ver `_persist_intent`), e para o Pix este JSON é
        # o QR. Voltar `{}` calado deixa o cliente na tela de pagamento sem
        # código para copiar e sem imagem para ler — a cobrança existe no
        # gateway e não há como pagá-la.
        try:
            return json.loads(intent.client_secret)
        except (json.JSONDecodeError, TypeError):
            logger.warning("payment.qr_data_unreadable intent=%s", intent.intent_ref, exc_info=True)

    return {}


class PaymentAttemptLookupUnavailable(Exception):
    """As tentativas anteriores de pagamento do pedido não puderam ser lidas."""


def _ensure_payment_idempotency_key(
    order,
    *,
    payment_data: dict,
    method: str,
    amount_q: int,
) -> str:
    """Return a stable key for this payment attempt and persist it when possible."""
    existing = str(payment_data.get("idempotency_key") or "").strip()
    if existing and _payment_idempotency_key_reusable(
        existing,
        order=order,
        method=method,
        amount_q=amount_q,
    ):
        return existing

    # Chave DETERMINÍSTICA (sem uuid): dois initiates concorrentes calculam a
    # mesma chave e convergem no MESMO intent via constraint do Payman — o
    # sufixo aleatório criava duas cobranças "irmãs" e o pedido apontava para
    # a que o cliente talvez não pagasse. A geração só avança quando a
    # tentativa anterior morreu (failed/cancelled), preservando o re-attempt.
    generation = _burned_intent_generations(order, method=method)
    key = f"order-payment:{order.ref}:{method}:{amount_q}:g{generation}"
    payment_data["idempotency_key"] = key

    def persist_into(target) -> None:
        data = dict(target.data or {})
        data["payment"] = {**payment_data, **(data.get("payment") or {}), "idempotency_key": key}
        target.data = data
        target.save(update_fields=["data", "updated_at"])

    from django.db import transaction
    from shopman.orderman.models import Order

    try:
        if isinstance(order, Order) and getattr(order, "pk", None) is not None:
            # Só o pagamento muda aqui. Gravar o ``data`` lido antes apagava o que outro
            # processo escreveu no meio, como a vaga da fila que acabou de passar.
            with transaction.atomic():
                locked = Order.objects.select_for_update().get(pk=order.pk)
                persist_into(locked)
            order.data = locked.data
        else:
            persist_into(order)
    except Exception:
        logger.warning("payment.idempotency_key_persist_failed order=%s", order.ref, exc_info=True)
    return key


def _burned_intent_generations(order, *, method: str) -> int:
    """Quantas tentativas de pagamento deste pedido/método já morreram."""
    try:
        from shopman.payman import PaymentIntent as PaymanIntent

        return PaymanIntent.objects.filter(
            order_ref=order.ref,
            method=method,
            status__in=[PaymanIntent.Status.FAILED, PaymanIntent.Status.CANCELLED],
        ).count()
    except Exception as exc:
        logger.warning("payment.generation_lookup_failed order=%s", order.ref, exc_info=True)
        # Devolver 0 aqui recalculava a chave da PRIMEIRA tentativa, que pode ser
        # justamente a que morreu: a mesma chave envenenada do item 17.
        raise PaymentAttemptLookupUnavailable(order.ref) from exc


def _payment_idempotency_key_reusable(
    key: str,
    *,
    order,
    method: str,
    amount_q: int,
) -> bool:
    """Return False when a stored key points to a terminal failed attempt."""
    try:
        from shopman.payman import PaymentIntent as PaymanIntent

        intent = PaymanIntent.objects.filter(idempotency_key=key).first()
    except Exception as exc:
        logger.warning("payment.idempotency_key_lookup_failed order=%s", order.ref, exc_info=True)
        # Isto devolvia True ("reusa a chave guardada") quando a busca falhava.
        # Se o intent daquela chave foi uma falha terminal, o retry reusava a
        # chave envenenada e o gateway repetia a falha guardada. Sem a busca, não
        # há como decidir: quem chama recusa a tentativa em vez de chutar.
        raise PaymentAttemptLookupUnavailable(order.ref) from exc

    if intent is None:
        return True
    if intent.order_ref != order.ref or intent.method != method or intent.amount_q != amount_q:
        logger.warning(
            "payment.idempotency_key_mismatch order=%s intent=%s key=%s",
            order.ref,
            intent.ref,
            key,
        )
        return False
    if intent.status in {"failed", "cancelled", "refunded"}:
        logger.info(
            "payment.idempotency_key_terminal_retry order=%s intent=%s status=%s",
            order.ref,
            intent.ref,
            intent.status,
        )
        return False
    return True


def _payman_intent(intent_ref: str):
    try:
        from shopman.payman import PaymentService

        return PaymentService.get(intent_ref)
    except Exception:
        logger.warning("payment.intent_route_lookup_failed intent=%s", intent_ref, exc_info=True)
        return None


def _gateway_for_adapter(adapter) -> str | None:
    raw_declared = getattr(adapter, "PAYMENT_GATEWAY", "")
    declared = raw_declared.strip().lower() if isinstance(raw_declared, str) else ""
    if declared:
        return declared
    path = str(getattr(adapter, "__name__", "") or "")
    for gateway, adapter_path in _PAYMENT_GATEWAY_ADAPTER_PATHS.items():
        if path == adapter_path:
            return gateway
    return None


def _pix_intent_needs_creation_resume(intent, *, expected_gateway: str | None) -> bool:
    """True only for an Efí Pix attempt whose payable artifact is incomplete.

    The adapter persists the intent, txid and Efí location before fetching the
    QR. A failed GET must therefore re-enter that adapter with the original
    idempotency key; merely attaching the pending row to the order strands a
    live charge with no way for the customer to pay it.
    """
    if intent is None or expected_gateway != "efi":
        return False
    if str(getattr(intent, "method", "") or "").lower() != "pix":
        return False
    if str(getattr(intent, "gateway", "") or "").lower() != "efi":
        return False
    if str(getattr(intent, "status", "") or "").lower() != "pending":
        return False
    return not bool((getattr(intent, "gateway_data", None) or {}).get("client_secret"))


def _hosted_intent_needs_creation_resume(intent) -> bool:
    """Cobrança hospedada pendente sem a sessão gravada: o adapter a retoma pela chave dela.

    Adotá-la como estava deixava o pedido com ``intent_ref`` e sem link, sem erro: o
    operador e o cliente ficavam sem ter onde pagar, e nada chamava o gateway de novo.
    """
    if intent is None or str(getattr(intent, "method", "") or "").lower() not in HOSTED_CHECKOUT_METHODS:
        return False
    if str(getattr(intent, "status", "") or "").lower() != "pending":
        return False
    return not (getattr(intent, "gateway_data", None) or {}).get("checkout_url")


def _hosted_intent_burned(intent_ref) -> bool:
    intent = _payman_intent(intent_ref) if intent_ref else None
    return intent is not None and str(intent.status or "").lower() in {"cancelled", "failed"}


def _forget_intent_presentation(order, payment_data: dict) -> None:
    for key in _INTENT_PRESENTATION_KEYS:
        payment_data.pop(key, None)
    data = dict(order.data or {})
    data["payment"] = {k: v for k, v in dict(data.get("payment") or {}).items() if k not in _INTENT_PRESENTATION_KEYS}
    order.data = data
    order.save(update_fields=["data", "updated_at"])


def _adapter_for_persisted_intent(intent_ref: str, *, method: str):
    """Route money operations by the intent's persisted gateway.

    A missing Payman row or unknown gateway is an uncertain money state, not
    permission to send an orphan reference to whichever provider happens to be
    configured today.  The persisted route always wins across flips/rollbacks.
    """
    # Persisted-provider routing is a Pix migration safety rule. Stripe/link
    # and custom methods keep their established registry semantics; forcing
    # them through the small Pix gateway map would disable valid adapters.
    if str(method or "").strip().lower() != "pix":
        if not payment_method_disabled(method):
            return get_adapter("payment", method=method)
        # Desligada para cobrança nova; a que já existe segue no gateway em que
        # nasceu, para ser consultada, cancelada e devolvida.
        persisted = _payman_intent(intent_ref)
        path = _PAYMENT_GATEWAY_ADAPTER_PATHS.get(str(getattr(persisted, "gateway", "") or "").strip().lower())
        return import_module(path) if path else None

    intent = _payman_intent(intent_ref)
    if intent is None:
        return None
    gateway = str(intent.gateway or "").strip().lower()
    if not gateway:
        # A late Pix received on an already-dead charge is booked as a new local
        # intent (the old unique ``gateway/gateway_id`` pair is occupied), but
        # refund still belongs to the provider of the persisted superseded
        # charge.  Follow that explicit ledger link; never infer from settings.
        gateway_data = intent.gateway_data or {}
        superseded_ref = str(gateway_data.get("superseded_intent_ref") or "")
        if (
            gateway_data.get("booked_by") == "pix_confirmation"
            and superseded_ref
            and superseded_ref != intent_ref
        ):
            return _adapter_for_persisted_intent(superseded_ref, method=method)
        return None
    if gateway == "efi" and not _efi_intent_environment_matches_runtime(intent):
        return None
    configured = get_adapter("payment", method=method)
    if _gateway_for_adapter(configured) == gateway:
        return configured
    adapter_path = _PAYMENT_GATEWAY_ADAPTER_PATHS.get(gateway)
    if not adapter_path:
        logger.error(
            "payment.intent_gateway_unknown intent=%s gateway=%s method=%s",
            intent_ref,
            gateway,
            method,
        )
        return None
    return import_module(adapter_path)


def _efi_intent_environment_matches_runtime(intent) -> bool:
    from django.conf import settings

    persisted = str((intent.gateway_data or {}).get("provider_environment") or "").strip().lower()
    current = "sandbox" if (getattr(settings, "SHOPMAN_EFI", {}) or {}).get("sandbox", True) else "production"
    if persisted == current:
        return True

    # An unmarked legacy Efí intent is not evidence that today's credentials
    # point at its origin. Financial verbs must wait for manual reconciliation
    # instead of guessing an environment and potentially touching another Cob.
    persisted_label = persisted or "desconhecido"

    logger.error(
        "payment.efi_environment_mismatch intent=%s order=%s persisted=%s current=%s",
        intent.ref,
        intent.order_ref,
        persisted_label,
        current,
    )
    try:
        from shopman.shop.services.observability import create_operator_alert

        create_operator_alert(
            type="payment_reconciliation_failed",
            severity="critical",
            message=(
                f"A cobrança Pix {intent.ref} do pedido {intent.order_ref} pertence ao ambiente Efí "
                f"{persisted_label}, mas a aplicação está em {current}. Nenhuma operação foi enviada; "
                "concilie no ambiente de origem."
            ),
            order_ref=intent.order_ref,
            dedupe_key=f"efi-environment-mismatch:{intent.ref}:{persisted_label}:{current}",
            intent_ref=intent.ref,
            persisted_environment=persisted_label,
            current_environment=current,
        )
    except Exception:
        logger.warning(
            "payment.efi_environment_mismatch_alert_failed intent=%s",
            intent.ref,
            exc_info=True,
        )
    return False


def _existing_active_intent(
    order,
    *,
    method: str,
    amount_q: int,
    gateway: str | None = None,
) -> PaymentIntent | None:
    """Return a reusable intent without crossing provider routes.

    A captured intent is a payment fact and remains reusable across a config
    change.  Pending/authorized intents are reusable only on the gateway that
    will receive the next operation.
    """
    try:
        from shopman.payman import PaymentService

        now = timezone.now()
        intents = (
            PaymentService.get_by_order(order.ref)
            .filter(method=method, amount_q=amount_q)
            .exclude(status__in={"failed", "cancelled", "refunded"})
            .order_by("-created_at", "-id")
        )
        candidates = list(intents)
        for intent in candidates:
            if intent.status == "captured":
                return _payment_intent_from_payman(intent)
        for intent in candidates:
            if gateway is not None and intent.gateway != gateway:
                continue
            if _hosted_intent_needs_creation_resume(intent):
                continue  # sem link não é cobrança viva: quem a retoma é o adapter, pela chave
            if intent.expires_at and intent.expires_at <= now:
                continue
            return _payment_intent_from_payman(intent)
    # Não é degradação barata: quem chama usa este retorno para decidir entre
    # REAPROVEITAR a cobrança viva do pedido ou abrir uma nova. Vazio por falha
    # de leitura vira segunda cobrança do mesmo pedido — e o cliente com dois
    # QR na mão pode pagar os dois. Em `logger.debug` isso não saía do processo.
    except Exception:
        logger.warning("payment.existing_intent_lookup_failed order=%s", order.ref, exc_info=True)
    return None


def _payment_intent_from_payman(intent) -> PaymentIntent:
    gateway_data = dict(intent.gateway_data or {})
    client_secret = gateway_data.get("client_secret")
    metadata = dict(gateway_data)
    if client_secret:
        try:
            parsed = json.loads(client_secret)
        except (TypeError, json.JSONDecodeError):
            parsed = {}
        if isinstance(parsed, dict):
            metadata.update(parsed)

    return PaymentIntent(
        intent_ref=intent.ref,
        status=intent.status,
        amount_q=intent.amount_q,
        currency=intent.currency,
        client_secret=client_secret,
        expires_at=intent.expires_at,
        gateway_id=intent.gateway_id,
        metadata=metadata,
    )


def _record_initiate_error(
    order,
    *,
    payment_data: dict,
    method: str,
    amount_q: int,
    error: str,
) -> None:
    from django.db import transaction
    from shopman.orderman.models import Order

    error_message = str(error or "Falha ao gerar pagamento.")[:200]

    def persist_into(target) -> bool:
        data = dict(target.data or {})
        current_payment = dict(data.get("payment") or {})
        intent_ref = str(current_payment.get("intent_ref") or payment_data.get("intent_ref") or "")
        try:
            paid_amount_q = int(current_payment.get("paid_amount_q") or 0)
        except (TypeError, ValueError):
            paid_amount_q = 0
        receipt_proves_payment = bool(current_payment.get("captured_at")) or (
            paid_amount_q >= int(amount_q or 0) > 0
        )
        if receipt_proves_payment or (intent_ref and _payman_intent_captured(intent_ref)):
            # Webhook won the race. An adapter exception from the older create
            # snapshot is no longer a payment failure. The Order receipt is
            # sufficient even in the narrow window before Payman capture.
            current_payment.pop("error", None)
            data["payment"] = current_payment
            target.data = data
            target.save(update_fields=["data", "updated_at"])
            return False
        data["payment"] = {
            **payment_data,
            **current_payment,
            "method": method,
            "amount_q": amount_q,
            "error": error_message,
        }
        target.data = data
        target.save(update_fields=["data", "updated_at"])
        return True

    if isinstance(order, Order) and getattr(order, "pk", None) is not None:
        with transaction.atomic():
            locked = Order.objects.select_for_update().get(pk=order.pk)
            recorded = persist_into(locked)
            order.data = locked.data
    else:
        recorded = persist_into(order)
    if not recorded:
        _ack_payment_failed_alerts(order)
        return
    _create_payment_failed_alert(order, method=method, error=error_message)
    # O pedido do PDV tem o operador como dono da cobrança (o mesmo sinal que cala o
    # ``payment_requested`` em ``lifecycle._on_accepted``): ele vê a recusa e gera de
    # novo ou recebe de outra forma, e o link remoto sai pelo fluxo do PDV quando
    # nasce. "Tente de novo por aqui" ao cliente abriria uma tentativa paralela.
    if (order.data or {}).get("origin_channel") != "pos":
        _notify_payment_failed(order)
        _hold_until_charge_deadline(order)


def _hold_until_charge_deadline(order) -> None:
    """O pedido sem operador (Loja, Concierge) cuja cobrança não nasceu ganha o prazo que ela teria.

    A venda do PDV arma o dela no claim; o Pix do balcão volta à forma anterior e não vence. O
    que falhar aqui, ``rearm_charge_deadlines`` arma no ciclo seguinte.
    """
    try:
        from shopman.shop.services import pos_sale_recovery

        pos_sale_recovery.hold_until_charge_deadline(order, just_failed=True)
    except Exception:
        logger.warning("payment.charge_deadline_schedule_failed order=%s", order.ref, exc_info=True)


def _create_payment_failed_alert(order, *, method: str, error: str) -> None:
    try:
        from shopman.shop.adapters import alert as alert_adapter

        debounce_cutoff = timezone.now() - timedelta(minutes=15)
        if alert_adapter.recent_exists(
            "payment_failed",
            debounce_cutoff,
            order_ref=order.ref,
        ):
            return
        alert_adapter.create(
            "payment_failed",
            "error",
            (
                f"Falha ao gerar pagamento {method.upper()} do pedido {order.ref}. "
                "Cliente mantido na tela de pagamento para tentar novamente. "
                f"Erro: {error}"
            ),
            order_ref=order.ref,
        )
    except Exception:
        logger.warning("payment_failed_alert_create_failed order=%s", order.ref, exc_info=True)


def _notify_payment_failed(order) -> None:
    try:
        from shopman.shop.services import notification

        notification.send(order, "payment_failed")
    except Exception:
        logger.warning("payment_failed_notification_queue_failed order=%s", order.ref, exc_info=True)


def _ack_payment_failed_alerts(order) -> None:
    try:
        from shopman.shop.adapters import alert as alert_adapter

        # Os dois irmãos acima (`_create_payment_failed_alert`,
        # `_notify_payment_failed`) já gritavam. Resolver pelo serviço auditado
        # evita o operador perseguir um pagamento que já entrou.
        alert_adapter.resolve(
            "payment_failed",
            order_ref=order.ref,
            actor="system:payment",
        )
    except Exception:
        logger.warning("payment_failed_alert_ack_failed order=%s", order.ref, exc_info=True)


def _embedded_payment_status(payment_data: dict) -> str | None:
    status = str(payment_data.get("status") or "").strip().lower()
    return status or None


#: O prazo que saiu da fila porque outro tomou o lugar (``Directive.error_code``).
DEADLINE_REPLACED = "superseded"


def _schedule_payment_timeout(order, intent: PaymentIntent) -> None:
    """Queue cancellation for unpaid digital payments at the gateway deadline."""
    try:
        from shopman.orderman.models import Directive

        from shopman.shop.directives import PAYMENT_TIMEOUT, create_deduped

        dedupe_key = f"{PAYMENT_TIMEOUT}:{order.ref}:{intent.intent_ref}"
        payload = {
            "order_ref": order.ref,
            "intent_ref": intent.intent_ref,
            "expires_at": intent.expires_at.isoformat(),
        }
        # Savepoint: a falha aqui não desfaz a cobrança que o chamador está gravando.
        with transaction.atomic():
            retire_replaced_deadlines(order, keep=dedupe_key)
            existing = Directive.objects.filter(
                topic=PAYMENT_TIMEOUT,
                dedupe_key=dedupe_key,
                status__in=[Directive.Status.QUEUED, Directive.Status.RUNNING],
            ).first()
            if existing:
                existing.payload = payload
                existing.available_at = intent.expires_at
                existing.save(update_fields=["payload", "available_at", "updated_at"])
                return

            create_deduped(
                PAYMENT_TIMEOUT,
                payload=payload,
                available_at=intent.expires_at,
                dedupe_key=dedupe_key,
            )
    except Exception:
        logger.warning("payment.timeout_schedule_failed order=%s", order.ref, exc_info=True)


def retire_replaced_deadlines(order, *, keep: str) -> None:
    """Um pedido tem um prazo de pagamento só: armado um novo, o de outra cobrança sai da fila.

    Menos no balcão: a venda do PDV tem despertador próprio, e o Pix do balcão volta à cobrança anterior.
    """
    from shopman.orderman.models import Directive

    from shopman.shop.directives import PAYMENT_TIMEOUT
    from shopman.shop.services import counter_pix

    if counter_pix.governs(order) or (order.data or {}).get("origin_channel") == "pos":
        return
    Directive.objects.filter(
        topic=PAYMENT_TIMEOUT, payload__order_ref=order.ref, status=Directive.Status.QUEUED,
    ).exclude(dedupe_key=keep).update(
        status=Directive.Status.DONE, error_code=DEADLINE_REPLACED, updated_at=timezone.now(),
    )


def _repayment_minutes_left(order) -> int | None:
    """Minutos até o prazo do novo pagamento, quando o pedido está nele."""
    import math

    repayment = ((getattr(order, "data", None) or {}).get("payment") or {}).get(REPAYMENT_KEY)
    if not isinstance(repayment, dict):
        return None
    deadline = parse_datetime(str(repayment.get("deadline_at") or ""))
    if deadline is None:
        return None
    return max(1, math.ceil((deadline - timezone.now()).total_seconds() / 60))


def _adapter_config(order, *, method: str) -> dict:
    from shopman.shop.config import ChannelConfig

    cfg = ChannelConfig.for_channel(order.channel_ref)

    config: dict = {}
    if method == "pix":
        config["pix_timeout_minutes"] = cfg.payment.timeout_minutes
        repayment_minutes = _repayment_minutes_left(order)
        if repayment_minutes is not None:
            # O Pix escolhido no lugar do cartão recusado vale até o MESMO prazo.
            config["pix_timeout_minutes"] = repayment_minutes
        from shopman.shop.services import counter_pix

        if _is_pos_remote_order(order) and not counter_pix.governs(order):
            # Pix de ENCOMENDA anotada no PDV: o cliente paga depois, de casa, e
            # o pedido pode ser para a semana que vem. O prazo do Pix de balcão
            # (minutos, cliente na frente do caixa) cancelava a encomenda antes
            # de ele abrir o celular. A cobrança remota da encomenda já tem prazo
            # decidido, o do LINK: ``min(agora + janela do canal, corte do
            # atendimento)``. O Pix segue o mesmo relógio (P2-26).
            config["pix_timeout_minutes"] = _link_deadline_minutes(order, cfg)
        # Constraint: o botão "Simular pagamento" (SHOPMAN_EXPOSE_MOCK_CAPTURE)
        # e o auto-confirm se contradizem — o timer de segundos sempre ganha a
        # corrida do dedo e anula a afordância manual em silêncio. Com o botão
        # exposto, quem confirma o Pix mock é a pessoa, nunca o relógio.
        if getattr(settings, "SHOPMAN_MOCK_PIX_AUTO_CONFIRM", False) and not getattr(
            settings, "SHOPMAN_EXPOSE_MOCK_CAPTURE", False
        ):
            config["mock_pix_auto_confirm"] = True
            config["mock_pix_confirm_delay_seconds"] = getattr(
                settings,
                "SHOPMAN_MOCK_PIX_CONFIRM_DELAY_SECONDS",
                10,
            )
    if method == "link":
        # ⚠️ O LINK CAPTURA SOZINHO, sempre. Não é botão de env: é a natureza da
        # forma. A venda do balcão já fechou quando a URL nasce — não existe um
        # "aceite" posterior da loja para justificar segurar a autorização, que
        # é o que o `manual` do cartão da loja online compra. Enquanto o link
        # herdava o `capture_method` do bloco `SHOPMAN_STRIPE` (`manual` por
        # padrão), o cliente pagava, o intent ficava `authorized`, a autorização
        # vencia no Stripe em ~7 dias e a padaria NUNCA recebia.
        config["capture_method"] = "automatic"
        # O prazo do link segue o CICLO DO ATENDIMENTO, não uma env: a janela é
        # do canal (`payment.link_timeout_minutes`) e o corte é o que a casa já
        # sabe do pedido — o início da janela combinada ou o fechamento da loja
        # no dia do compromisso. O adapter recebe os dois prontos e faz
        # `min(agora + janela, corte)` preso à régua do Stripe; ele não precisa
        # conhecer pedido nem calendário (`adapters/_payment_link`).
        config["link_timeout_minutes"] = cfg.payment.link_timeout_minutes
        cutoff = payment_deadline.service_cutoff(order)
        if cutoff is not None:
            config["link_expires_by"] = cutoff.isoformat()
    elif method in HOSTED_CHECKOUT_METHODS:
        # Cartão da loja online: a captura é decisão do lifecycle (`_on_accepted`
        # cobra quando a loja aceita), e o `manual` é o que permite recusar o
        # pedido sem ter cobrado.
        stripe_config = getattr(settings, "SHOPMAN_STRIPE", {}) or {}
        capture_method = str(stripe_config.get("capture_method") or "manual").strip().lower()
        config["capture_method"] = capture_method if capture_method in {"automatic", "manual"} else "manual"
        # O prazo do cartão é a janela de pagamento do canal, a mesma do Pix: o
        # pedido que nunca foi autorizado (recusado, abandonado na tela do
        # Stripe) vence, é cancelado pelo `payment.timeout` e devolve o estoque.
        # O adapter prende a janela ao piso de 30 min do Stripe.
        config["card_timeout_minutes"] = cfg.payment.timeout_minutes
    return config


def _is_pos_remote_order(order) -> bool:
    """Pedido do PDV que o cliente NÃO leva agora: encomenda, entrega, data futura."""
    from shopman.shop.services.order_helpers import is_counter_takeaway

    data = getattr(order, "data", None) or {}
    return data.get("origin_channel") == "pos" and not is_counter_takeaway(order)


def _link_deadline_minutes(order, cfg) -> int:
    """O prazo do link deste pedido, em minutos inteiros contados de agora.

    Arredonda para BAIXO: o Pix nunca vence depois do corte do atendimento.
    """
    from shopman.shop.adapters._payment_link import link_expires_at

    now = timezone.now()
    expires_at = link_expires_at(
        now,
        timeout_minutes=cfg.payment.link_timeout_minutes,
        expires_by=payment_deadline.service_cutoff(order, now=now),
    )
    return max(1, int((expires_at - now).total_seconds() // 60))


def _payman_intent_captured(intent_ref: str) -> bool:
    """Return True if the Payman intent is already captured. Fails silently."""
    try:
        from shopman.payman import PaymentService

        intent = PaymentService.get(intent_ref)
        return intent.status in ("captured", "paid", "refunded")
    except Exception:
        logger.exception("payment._payman_intent_captured: error checking intent_ref=%s", intent_ref)
        return False


def _payman_captured_balance_q(intent_ref: str) -> int | None:
    """Return captured funds still held, using Payman refund/chargeback books."""
    try:
        from shopman.payman import PaymentService

        return PaymentService.captured_total(intent_ref) - PaymentService.refunded_total(intent_ref) - PaymentService.chargeback_total(intent_ref)
    except Exception:
        logger.exception("payment._payman_captured_balance_q: error checking intent_ref=%s", intent_ref)
        return None


def _payman_refundable_amount(intent_ref: str) -> int | None:
    """Return remaining refundable captured balance, or None if unreadable."""
    balance_q = _payman_captured_balance_q(intent_ref)
    if balance_q is None:
        return None
    return max(0, balance_q)


def _payman_intent_refunded(intent_ref: str) -> bool:
    """Return True only if the Payman intent is fully refunded."""
    refundable_q = _payman_refundable_amount(intent_ref)
    if refundable_q is None:
        return False
    return refundable_q <= 0
