"""
Return handler + service — devoluções.

Inline de shopman.returns.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from shopman.orderman.exceptions import DirectiveTerminalError, DirectiveTransientError
from shopman.orderman.models import Directive, Order

from shopman.shop.directives import RETURN_PROCESS

logger = logging.getLogger(__name__)


#: O estorno da devolução não voltou ao cliente agora, mas já tem dono, e repetir a
#: devolução não ajuda: o gateway recusou (o aviso do sino e o "Tentar o estorno de
#: novo" do Gestor), o gateway não respondeu (a directive ``payment.refund`` retenta
#: com a mesma chave), ou o dinheiro volta pela gaveta ou pela maquininha (as listas
#: do PDV). Ver :meth:`ReturnService.process_refund`.
REFUND_GATEWAY_REFUSED = "gateway_refused"
REFUND_GATEWAY_UNCONFIRMED = "gateway_unconfirmed"
REFUND_PENDING_COUNTER = "pending_counter_refund"
REFUND_HANDED_OFF = frozenset({REFUND_GATEWAY_REFUSED, REFUND_GATEWAY_UNCONFIRMED, REFUND_PENDING_COUNTER})


def _order_refunded_q(order: Order) -> int:
    """Quanto o Payman diz que já voltou ao cliente, somando todas as cobranças do pedido."""
    from shopman.payman import PaymentService

    return sum(PaymentService.refunded_total(intent.ref) for intent in PaymentService.get_by_order(order.ref))


def _refund_not_returned_reason(order: Order) -> str:
    """Por que o estorno pedido não voltou (todo ou em parte), lido de onde ele ficou."""
    from shopman.shop.directives import PAYMENT_REFUND
    from shopman.shop.services import payment as payment_service

    if Directive.objects.filter(
        topic=PAYMENT_REFUND, payload__order_ref=order.ref, status__in=("queued", "running"),
    ).exists():
        return REFUND_GATEWAY_UNCONFIRMED
    if payment_service.gateway_refund_owed_q(order) > 0:
        return REFUND_GATEWAY_REFUSED
    return REFUND_PENDING_COUNTER


@dataclass
class ReturnResult:
    """Resultado da iniciação de devolução."""

    success: bool
    return_type: str = ""
    refund_total_q: int = 0
    items_returned: list[dict] = field(default_factory=list)
    directive_id: int | None = None
    error: str | None = None


def _return_records(data: dict | None) -> list[dict]:
    return [record for record in (data or {}).get("returns") or [] if isinstance(record, dict)]


def returned_total_q(data: dict | None) -> int:
    """Quanto as devoluções registradas (``Order.data.returns``) tiram do que o pedido vale."""
    return sum(int(record.get("refund_total_q") or 0) for record in _return_records(data))


def returned_by_line(data: dict | None) -> dict[str, tuple[Decimal, int]]:
    """Quantidade e valor que já voltaram de cada linha, somando as devoluções registradas."""
    totals: dict[str, tuple[Decimal, int]] = {}
    for record in _return_records(data):
        for item in record.get("items") or []:
            if not isinstance(item, dict) or not item.get("line_id"):
                continue
            qty, value_q = totals.get(item["line_id"], (Decimal("0"), 0))
            totals[item["line_id"]] = (
                qty + Decimal(str(item.get("qty") or "0")), value_q + int(item.get("refund_q") or 0),
            )
    return totals


def returned_qty_by_line(order: Order) -> dict[str, Decimal]:
    """O que já voltou de cada linha, somando as devoluções registradas (``Order.data.returns``)."""
    return {line_id: qty for line_id, (qty, _value_q) in returned_by_line(order.data).items()}


class ReturnService:
    """Service para devoluções de pedidos."""

    @classmethod
    @transaction.atomic
    def initiate_return(
        cls, order: Order, items: list[dict], reason: str, actor: str, *, approved_by: str = "",
    ) -> ReturnResult:
        """Registra a devolução e enfileira o estoque e o estorno (``return.process``).

        ``approved_by`` é o Gerente que assinou (o ``username`` verificado pelo
        PIN, nunca o nome que veio no corpo); vai para o registro e o evento.
        """
        from shopman.orderman.exceptions import InvalidTransition

        order = Order.objects.select_for_update().get(pk=order.pk)

        valid_statuses = [Order.Status.DELIVERED, Order.Status.COMPLETED]
        if ((order.data or {}).get("dispatch") or {}).get("courier_back_at"):
            # Saiu e voltou com o entregador sem o cliente receber: a sacola está na loja.
            valid_statuses.append(Order.Status.DISPATCHED)
        if order.status not in valid_statuses:
            raise InvalidTransition(
                code="invalid_transition",
                message=f"Devolução só é permitida para pedidos com status delivered ou completed, atual: {order.status}",
                context={"current_status": order.status, "valid_statuses": [s.value for s in valid_statuses]},
            )

        # Pedido + ajustes: devolver linha que o cliente já tinha tirado, ou
        # recusar linha que ele acrescentou, seria devolver o pedido errado.
        from shopman.shop.services import order_composition
        from shopman.shop.services.order_edit import DELIVERY_FEE_SKU

        # A taxa de entrega não é mercadoria: não volta ao estoque e não entra na
        # conta do "devolveu tudo" (com ela na lista, pedido de entrega nunca era
        # devolução total).
        order_items_by_line = {
            item.line_id: item
            for item in order_composition.effective_items(order)
            if str(item.sku or "") != DELIVERY_FEE_SKU
            and (item.meta if isinstance(item.meta, dict) else {}).get("type") != "delivery_fee"
        }
        already_returned = returned_qty_by_line(order)
        items_detail = []
        refund_total_q = 0
        if not items:
            return ReturnResult(success=False, error="Escolha ao menos um item para devolver.")
        if len({item_req["line_id"] for item_req in items}) != len(items):
            return ReturnResult(success=False, error="O mesmo item veio duas vezes na devolução.")

        for item_req in items:
            line_id = item_req["line_id"]
            qty = Decimal(str(item_req["qty"]))

            if line_id not in order_items_by_line:
                return ReturnResult(success=False, error=f"Item não encontrado no pedido: {line_id}")

            order_item = order_items_by_line[line_id]
            if qty <= 0:
                return ReturnResult(success=False, error=f"Quantidade de devolução inválida ({qty}) para o item {line_id}")
            if qty > order_item.qty:
                return ReturnResult(success=False, error=f"Quantidade de devolução ({qty}) excede quantidade do pedido ({order_item.qty}) para item {line_id}")
            # Uma segunda devolução do mesmo item só leva o que ainda não voltou:
            # sem isto, devolver 2 de 3 duas vezes estornava 4.
            returnable = order_item.qty - already_returned.get(line_id, Decimal("0"))
            if qty > returnable:
                return ReturnResult(
                    success=False,
                    error=f"Do item {order_item.name or order_item.sku} só {format(returnable.normalize(), 'f')} ainda pode voltar.",
                )

            refund_q = int(order_item.unit_price_q * qty)
            refund_total_q += refund_q
            items_detail.append({"line_id": line_id, "sku": order_item.sku, "qty": str(qty), "refund_q": refund_q})

        # Total é quando nada mais fica com o cliente, nesta devolução ou somando as
        # anteriores: 10 croissants devolvidos em 3 e depois 7 também desfazem a venda.
        requested = {item_req["line_id"]: Decimal(str(item_req["qty"])) for item_req in items}
        is_total = all(
            already_returned.get(line_id, Decimal("0")) + requested.get(line_id, Decimal("0")) >= item.qty
            for line_id, item in order_items_by_line.items()
        )

        return_type = "total" if is_total else "partial"

        return_record = {
            "timestamp": timezone.now().isoformat(), "actor": actor, "approved_by": approved_by, "reason": reason,
            "type": return_type, "items": items_detail, "refund_total_q": refund_total_q,
            "refund_processed": False, "stock_receipt_version": 1, "stock_processed": False,
        }

        if "returns" not in order.data:
            order.data["returns"] = []
        order.data["returns"].append(return_record)
        order.save(update_fields=["data", "updated_at"])

        order.emit_event(
            event_type="return_initiated", actor=actor,
            payload={
                "reason": reason, "return_type": return_type, "items": items_detail,
                "refund_total_q": refund_total_q, "approved_by": approved_by,
            },
        )

        if is_total:
            order.transition_status(Order.Status.RETURNED, actor=actor)
        else:
            # A devolução total revoga os pontos no ``_on_returned``; a parcial tira
            # só a parte dela, uma vez por devolução.
            from shopman.shop.services import loyalty

            loyalty.revoke(order, reason="partial_return", return_index=len(order.data["returns"]) - 1)

        directive = Directive.objects.create(
            topic=RETURN_PROCESS,
            payload={
                "order_ref": order.ref, "items": items_detail, "reason": reason,
                "refund_total_q": refund_total_q, "return_index": len(order.data["returns"]) - 1,
            },
        )

        return ReturnResult(
            success=True, return_type=return_type, refund_total_q=refund_total_q,
            items_returned=items_detail, directive_id=directive.pk,
        )

    @classmethod
    def return_everything(cls, order: Order, *, reason: str, actor: str, approved_by: str = "") -> ReturnResult:
        """A devolução total do que ainda está com o pedido: a sacola voltou inteira."""
        from shopman.shop.services import order_composition
        from shopman.shop.services.order_edit import DELIVERY_FEE_SKU

        already = returned_qty_by_line(order)
        items = [
            {"line_id": item.line_id, "qty": str(item.qty - already.get(item.line_id, Decimal("0")))}
            for item in order_composition.effective_items(order)
            if str(item.sku or "") != DELIVERY_FEE_SKU
            and (item.meta if isinstance(item.meta, dict) else {}).get("type") != "delivery_fee"
            and item.qty > already.get(item.line_id, Decimal("0"))
        ]
        return cls.initiate_return(order, items, reason, actor, approved_by=approved_by)

    @classmethod
    @transaction.atomic
    def process_refund(cls, order: Order, amount_q: int, actor: str, *, refund_reference: str = "") -> dict:
        from shopman.shop.services import payment as payment_service

        result = {"refund": None, "fiscal": None}

        payment_data = order.data.get("payment") or {}
        if payment_service.pays_only_on_account(payment_data):
            # Venda só em conta: nada foi pago, e a devolução tira o valor da conta
            # do cliente (#2606). A régua de quem pode passou antes
            # (``order_return.return_block_reason``: a conta em aberto).
            payment_service.reduce_account_debt(
                order, amount_q, idempotency_key=refund_reference or f"return:{order.ref}",
            )
            result["refund"] = {"success": True, "amount_q": amount_q, "on_account": True}
        elif payment_data.get("intent_ref") or payment_service._pays_on_account(payment_data):
            # A venda mista com conta da casa passa por aqui mesmo sem ``intent_ref``:
            # o ``refund`` tira da conta primeiro e devolve só o resto (#3151).
            try:
                # Devolução PARCIAL estorna só o valor devolvido — nunca o
                # saldo capturado inteiro. ``refund_reference`` (por índice de
                # devolução) torna o estorno idempotente: um retry após crash
                # entre o gateway e o save da flag NÃO estorna de novo.
                #
                # O ``refund`` não levanta quando o dinheiro NÃO volta: na recusa
                # do gateway ele abre o aviso, sem resposta ele enfileira o retry,
                # e gaveta e maquininha ficam nas listas do PDV. Quem diz quanto
                # voltou é o Payman, antes e depois: o evento ``refund_processed``
                # (que o Gestor e a loja do cliente mostram) só nasce com dinheiro
                # que de fato voltou, e com o valor dele.
                refunded_before_q = _order_refunded_q(order)
                refund_key = refund_reference or f"return:{order.ref}"
                payment_service.refund(order, amount_q=amount_q, idempotency_key=refund_key)
                returned_q = max(0, _order_refunded_q(order) - refunded_before_q)
                # O que saiu da conta da casa (venda mista) não é dinheiro que volta.
                from_account_q = payment_service.account_debt_reduced_q(order, refund_key) or 0
                money_q = max(0, amount_q - from_account_q)
                if returned_q > 0:
                    order.emit_event(
                        event_type="refund_processed",
                        actor=actor,
                        payload={"amount_q": returned_q, "success": True},
                    )
                if returned_q >= money_q:
                    result["refund"] = {"success": True, "amount_q": returned_q + from_account_q}
                else:
                    reason = _refund_not_returned_reason(order)
                    logger.warning(
                        "process_refund: estorno da devolução não voltou order=%s pedido_q=%s voltou_q=%s motivo=%s",
                        order.ref, amount_q, returned_q, reason,
                    )
                    result["refund"] = {"success": False, "amount_q": returned_q, "reason": reason}
            except Exception as exc:
                logger.exception("process_refund: payment refund failed for %s", order.ref)
                result["refund"] = {"success": False, "error": str(exc)}
        else:
            # Venda mista do balcão não grava ``payment.intent_ref``: o que foi
            # pela maquininha ainda precisa do aviso de "Estornar na maquininha"
            # (o ``refund`` acima já o dá quando roda).
            payment_service.announce_card_machine_refund(order)

        # Fiscal NÃO é cancelado aqui. Devolução TOTAL transiciona o pedido a
        # RETURNED e o lifecycle (_on_returned → fiscal.cancel) enfileira o
        # cancelamento idempotente — um único caminho, com retry e alerta.
        # Cancelar a nota inteira numa devolução PARCIAL seria fiscalmente
        # errado (venda parcialmente mantida): abre a pendência da nota de
        # estorno da parte devolvida (``fiscal.open_return_note``).
        return result


class ReturnHandler:
    """Directive handler para processamento de devoluções. Topic: return.process"""

    topic = RETURN_PROCESS

    def handle(self, *, message: Directive, ctx: dict) -> None:
        try:
            self._handle(message=message, ctx=ctx)
        except Exception as exc:
            logger.warning("return.processing_pending directive=%s", message.pk, exc_info=True)
            from shopman.orderman.dispatch import MAX_ATTEMPTS

            if isinstance(exc, DirectiveTerminalError) or message.attempts >= MAX_ATTEMPTS:
                from shopman.shop.services.observability import create_operator_alert

                ref = (message.payload or {}).get("order_ref", "")
                create_operator_alert(
                    type="lifecycle_phase_stuck", severity="critical", order_ref=ref,
                    message=(
                        f"A devolução do pedido {ref} não terminou: o estoque e o estorno podem não ter "
                        "saído. O suporte recebeu este aviso por e-mail; até ele conferir, não refaça a "
                        f"devolução à mão. Detalhe técnico: {exc}"
                    ),
                    dedupe_key=f"return_processing:{message.pk}",
                )
            raise

    def _handle(self, *, message: Directive, ctx: dict) -> None:
        from shopman.shop.adapters import get_adapter

        payload = message.payload
        order_ref = payload["order_ref"]
        items = payload["items"]
        refund_total_q = payload["refund_total_q"]
        return_index = payload.get("return_index", 0)

        try:
            order = Order.objects.get(ref=order_ref)
        except Order.DoesNotExist as exc:
            raise DirectiveTerminalError(f"Order not found: {order_ref}") from exc

        # Stock and its receipt are one local commit. Refund/provider I/O starts
        # only after releasing this lock; failure must not receive goods twice.
        with transaction.atomic():
            order = Order.objects.select_for_update().get(pk=order.pk)
            returns = order.data.get("returns", [])
            if not isinstance(return_index, int) or isinstance(return_index, bool) or not 0 <= return_index < len(returns):
                raise DirectiveTerminalError("Return record missing")
            record = returns[return_index]
            if record.get("refund_processed"):
                return
            if record.get("stock_receipt_version") != 1:
                raise DirectiveTerminalError("Legacy return has no reliable stock receipt; reconcile before retry")
            if record.get("items") != items or record.get("refund_total_q") != refund_total_q:
                raise DirectiveTerminalError("Return payload does not match the authorized record")
            if not record.get("stock_processed"):
                stock_adapter = get_adapter("stock")
                if stock_adapter is None:
                    raise DirectiveTransientError("Stock adapter unavailable")
                for item in items:
                    stock_adapter.receive_return(
                        sku=item["sku"], qty=Decimal(str(item["qty"])),
                        reference=order_ref, reason=f"Devolução pedido {order_ref}",
                    )
                record["stock_processed"] = True
                order.data["returns"] = returns
                order.save(update_fields=["data", "updated_at"])

        try:
            result = ReturnService.process_refund(
                order=order,
                amount_q=refund_total_q,
                actor="return.process",
                refund_reference=f"return:{order_ref}:{return_index}",
            )
            refund = result.get("refund")
            # O estorno que não voltou mas já tem dono (recusa no sino e no Gestor, retry
            # da directive ``payment.refund``, listas do PDV) encerra a etapa da devolução:
            # repetir não devolve nada e só terminaria em "devolução travada". Fora isso,
            # o estorno que não se confirmou retém o recibo do estoque e retenta.
            if refund is not None and refund.get("success") is False and refund.get("reason") not in REFUND_HANDED_OFF:
                raise DirectiveTransientError("Refund not confirmed; stock receipt retained")
        except Exception as exc:
            raise DirectiveTransientError(f"Refund processing failed: {exc}") from exc

        with transaction.atomic():
            order = Order.objects.select_for_update().get(pk=order.pk)
            returns = order.data.get("returns", [])
            returns[return_index]["refund_processed"] = True
            order.data["returns"] = returns
            order.save(update_fields=["data", "updated_at"])

        self._open_partial_return_note(order, returns, return_index)

    @staticmethod
    def _open_partial_return_note(order, returns: list, return_index: int) -> None:
        """Devolução parcial com NFC-e autorizada: a pendência da nota de estorno.

        A nota inteira nunca se cancela aqui (a venda continua valendo em parte);
        quem desfaz a parte devolvida é a nota de estorno, levada ao contador.
        """
        if return_index >= len(returns):
            return
        if returns[return_index].get("type") != "partial":
            return
        from shopman.shop.services import fiscal

        fiscal.open_return_note(order, return_index=return_index)


__all__ = [
    "ReturnHandler", "ReturnService", "ReturnResult", "returned_by_line", "returned_qty_by_line", "returned_total_q",
]
