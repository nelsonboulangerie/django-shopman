"""Backstage order mutation facade."""

from __future__ import annotations

from django.db import transaction
from shopman.orderman.exceptions import InvalidTransition

from shopman.backstage.services.exceptions import (
    CustomerNoticeError,
    OrderConflict,
    OrderEditError,
    OrderError,
    RescheduleError,
)
from shopman.shop.services import operator_orders, order_composition
from shopman.shop.services import payment as payment_service
from shopman.shop.services.operator_orders import OrderStateConflict

#: A recusa do Core que não é de estado (``InvalidTransition`` com outro ``code``).
_TRANSITION_REFUSALS = {
    "dispatched_requires_delivery": "Só pedido de entrega sai para entrega.",
    "delivery_requires_dispatch_before_completion": "Pedido de entrega só conclui depois de sair para entrega.",
}


#: Recusas do orquestrador (``shop.lifecycle``) que já trazem a frase de operador com a saída.
_OWN_COPY = frozenset({"payment_not_captured", "availability_not_approved", "ifood_cancellation_pending"})


def _refusal(exc: Exception, fallback: str = "Ação inválida") -> str:
    """A recusa em frase de operador, nunca o ``[code]`` cru do Core (O1; toast de 17/12/2026, IFOOD-261205-2013)."""
    if not isinstance(exc, InvalidTransition):
        return str(exc) or fallback
    from shopman.backstage.presentation.status import order_status_label

    current = (exc.context or {}).get("current_status")
    if exc.code == "invalid_transition" and current:
        what = f'Esta ação não vale mais: o pedido já está "{order_status_label(current)}".'
    elif exc.code in _OWN_COPY:
        return exc.message
    else:
        what = _TRANSITION_REFUSALS.get(exc.code, "Esta ação não vale para este pedido agora.")
    return f"{what} Atualize o pedido e siga pela ação que aparecer."


def find_order(ref: str):
    return operator_orders.find_order(ref)


def confirm_order(order, *, actor: str, expected_revision: str | None = None):
    try:
        return operator_orders.confirm_order(order, actor=actor, **({"expected_revision": expected_revision} if expected_revision is not None else {}))
    except OrderStateConflict as exc:
        raise OrderConflict(str(exc)) from exc
    except (ValueError, InvalidTransition) as exc:
        raise OrderError(_refusal(exc, "Não foi possível aceitar o pedido.")) from exc


def reject_order(order, *, reason: str, actor: str, rejected_by: str, reason_key: str = "", internal_note: str = "", expected_revision=None, prepared_identity=None):
    if not reason.strip():
        raise OrderError("Motivo obrigatório")
    try:
        return operator_orders.reject_order(
            order,
            reason=reason.strip(),
            actor=actor,
            rejected_by=rejected_by,
            reason_key=reason_key,
            internal_note=internal_note,
            **({"expected_revision": expected_revision} if expected_revision is not None else {}),
            **({"prepared_identity": prepared_identity} if prepared_identity is not None else {}),
        )
    except OrderStateConflict as exc:
        raise OrderConflict(str(exc)) from exc
    except (ValueError, InvalidTransition) as exc:
        raise OrderError(_refusal(exc)) from exc


def advance_order(order, *, actor: str, operator=None, change_out_raw: str | None = None, equipment=None, expected_revision=None, target_status=None, trip_ref: str | None = None, expedite_only: bool = False):
    """Avança o pedido; no despacho de entrega em dinheiro, leva o troco da gaveta.

    ``change_out_raw`` é o valor que o entregador leva (texto em reais; vazio é
    "não informado", e o shop decide se isso basta). Quando há valor, sai do
    turno ABERTO de quem despacha (``courier_out``). A falta de valor num pedido
    que pede troco vira ``ChangeOutRequired`` → ``OrderChangeOutRequired`` (409
    com a sugestão), para a tela perguntar, e para a API crua não passar calada.
    """
    from shopman.backstage.services.exceptions import POSError
    from shopman.backstage.services.pos import parse_money_to_q

    # ⚠️ `POSError` é IRMÃ de `OrderError`, não subclasse — e a view só captura
    # `OrderError`. Com o parser fora do try, digitar "12,,30" no diálogo "Troco
    # para o entregador" derrubava o servidor: 500, stacktrace no log, e a tela
    # dizendo "Falha na ação. Tente de novo." sem ninguém saber que foi o campo.
    #
    # O mesmo arquivo, logo abaixo, já comenta que a tela "merece o 400 com a
    # mensagem do pacote, não um 500" — para `CashError`. `POSError` ficou de fora.
    change_out_q = None
    if change_out_raw is not None and str(change_out_raw).strip() != "":
        try:
            change_out_q = parse_money_to_q(str(change_out_raw))
        except POSError as exc:
            raise OrderError(str(exc) or "Valor de troco inválido.") from exc
    # Quem espera o lote não inicia o preparo: a tela desliga o gesto, e o
    # comando recusa com a mesma frase (a régua é a da promessa, #2721).
    from shopman.backstage.projections.order_queue import batch_wait_refusal

    refusal = batch_wait_refusal(order)
    if refusal:
        raise OrderError(refusal)
    shift = None
    if operator is not None and change_out_q:
        from shopman.backstage.services import pos as pos_service

        shift = pos_service.current_shift()
    try:
        return operator_orders.advance_order(
            order, actor=actor, change_out_q=change_out_q, cash_shift=shift, equipment=list(equipment or []),
            expected_revision=expected_revision, target_status=target_status, trip_ref=trip_ref or None,
            undo_window=True, expedite_only=expedite_only,
        )
    except OrderStateConflict as exc:
        raise OrderConflict(str(exc)) from exc
    except operator_orders.ChangeOutRequired as exc:
        raise OrderChangeOutRequired(str(exc), suggested_q=exc.suggested_q) from exc
    except (ValueError, InvalidTransition) as exc:
        # Surface the specific, operator-facing reason (advance_block_reason),
        # like confirm/reject do — never swallow it into a generic message.
        raise OrderError(_refusal(exc)) from exc


class OrderRideRevisionChanged(OrderConflict):
    """Um pedido da corrida mudou depois que a tela foi lida (409 ``revision_changed``).

    ``errors`` aponta cada pedido que mudou, no dialeto canônico: a tela diz
    qual foi e recarrega, em vez de chamar com endereço ou troco que ninguém viu.
    """

    code = "revision_changed"

    def __init__(self, message: str, *, refs: list[str]):
        super().__init__(message)
        self.refs = list(refs)
        self.errors = {
            ref: [f"O pedido {operator_orders.short_ref(ref)} mudou depois que você abriu esta tela."]
            for ref in self.refs
        }


class OrderRideAlreadyCalled(Exception):
    """A corrida pedida já existe com estes mesmos pedidos: é sucesso, não recusa."""

    def __init__(self, message: str, *, ride_number: int | None, directive_id: int | None = None):
        super().__init__(message)
        self.ride_number = ride_number
        self.directive_id = directive_id


class OrderChangeOutRequired(OrderError):
    """O despacho precisa saber quanto de troco o entregador leva (409 + sugestão)."""

    code = "change_out_required"

    def __init__(self, message: str, *, suggested_q: int):
        super().__init__(message)
        self.suggested_q = int(suggested_q)


def cancel_order(order, *, reason: str, actor: str, reason_key: str = "", internal_note: str = "", expected_authority_revision: str | None = None, expected_revision=None, prepared_identity=None):
    """Cancela o pedido, ou levanta ``OrderConflict`` se o estado não permitir.

    ``cancellation.cancel`` devolve ``False`` sem levantar quando a máquina de
    estados recusa — é assinatura de serviço de domínio, não de superfície. A
    fronteira do backstage é o lugar de traduzir isso para o dialeto da tela:
    silenciar aqui devolvia ``200 {"ok": true}`` para um pedido que não foi
    cancelado, sem estorno e sem aviso ao marketplace.
    """
    try:
        cancelled = operator_orders.cancel_order(
            order,
            reason=reason,
            actor=actor,
            reason_key=reason_key,
            internal_note=internal_note,
            **({"expected_revision": expected_revision} if expected_revision is not None else {}),
            **({"prepared_identity": prepared_identity} if prepared_identity is not None else {}),
            **({"expected_authority_revision": expected_authority_revision} if expected_authority_revision is not None else {}),
        )
    except OrderStateConflict as exc:
        raise OrderConflict(str(exc)) from exc
    except (ValueError, InvalidTransition) as exc:
        raise OrderError(_refusal(exc)) from exc
    if not cancelled:
        order.refresh_from_db(fields=["status"])
        raise OrderConflict(f"Pedido em {order.get_status_display()} não pode ser cancelado.")
    return cancelled


def prepare_cancellation(order, reason_key):
    """Confere o código do iFood do motivo antes da transação local (só no iFood)."""
    from shopman.shop.services import ifood_callbacks

    code = ifood_callbacks.resolve_cancellation_code(reason_key) if order.channel_ref == "ifood" else ""
    return operator_orders._validate_operator_cancellation_code(order, code)


def settle_delivery_cash(
    order, *, operator, amount_raw: str = "", actor: str, change_back_raw: str | None = None, equipment_back: bool = False, expected_revision=None,
    tenders: list[dict] | None = None,
):
    """Acerto no hand-off: entra no turno ABERTO (``cashman``) de quem recebeu.

    Na retirada, o recebimento acontece com o pedido pronto e precisa anteceder
    a conclusão. Na entrega, ``change_back_raw`` é o troco que voltou com o
    entregador (texto em reais; vazio = não informado).

    ``tenders`` (``[{method, amount_q}]``) é como o cliente pagou de fato, quando
    não foi como combinou: débito que virou crédito, cartão que virou dinheiro.
    ``None`` registra a forma combinada.
    """
    from shopman.cashman.exceptions import CashError

    from shopman.backstage.services import pos as pos_service
    from shopman.backstage.services.exceptions import POSError, POSTerminalAmbiguous
    from shopman.backstage.services.pos import parse_money_to_q

    # Mesma razão do `advance_order`: sem este try, um typo no campo de acerto
    # respondia 500 em vez do 400 com a mensagem do pacote.
    try:
        shift = pos_service.current_shift(strict=True)
        amount_q = parse_money_to_q(amount_raw) if str(amount_raw or "").strip() else None
        change_back_q = None
        if change_back_raw is not None and str(change_back_raw).strip() != "":
            change_back_q = parse_money_to_q(str(change_back_raw))
    except POSTerminalAmbiguous as exc:
        raise OrderConflict(str(exc)) from exc
    except POSError as exc:
        raise OrderError(str(exc) or "Valor inválido.") from exc
    try:
        return operator_orders.settle_delivery_cash(
            order,
            cash_shift=shift,
            actor=actor,
            amount_q=amount_q,
            change_back_q=change_back_q,
            equipment_back=equipment_back,
            tenders=tenders,
            **({"expected_revision": expected_revision} if expected_revision is not None else {}),
        )
    except OrderStateConflict as exc:
        raise OrderConflict(str(exc)) from exc
    except CashError as exc:
        # Dois acertos do mesmo pedido no mesmo turno (duplo toque no gestor) são
        # recusados pela constraint do livro; a tela merece o 400 com a mensagem
        # do pacote, não um 500.
        raise OrderError(exc.message) from exc
    except (ValueError, InvalidTransition) as exc:
        raise OrderError(_refusal(exc)) from exc


def courier_returned(order, *, actor: str, expected_revision=None, not_received=None, paid_with=None, approved_by: str = ""):
    """"Entregador voltou": fecha a saída inteira. O acerto entra no turno ABERTO de quem recebe.

    ``not_received`` (``{ref: motivo}``): os que voltaram com a sacola; a venda deles não entra
    no caixa. ``paid_with`` (``{ref: forma}``): os pagos em outra forma.
    """
    from shopman.cashman.exceptions import CashError

    from shopman.backstage.services import pos as pos_service
    from shopman.backstage.services.exceptions import POSError, POSTerminalAmbiguous

    needs_shift = any(
        operator_orders.courier_change(member).pending
        or (member.ref not in (not_received or {}) and member.status != member.Status.CANCELLED
            and payment_service.owed_q(member) != 0)
        for member in operator_orders.courier_return_members(order)
    )
    try:
        shift = pos_service.current_shift(strict=True) if needs_shift else None
    except POSTerminalAmbiguous as exc:
        raise OrderConflict(str(exc)) from exc
    except POSError as exc:
        raise OrderError(str(exc) or "Abra um turno de caixa para receber a entrega.") from exc
    try:
        return operator_orders.courier_returned(order, actor=actor, cash_shift=shift,
            not_received=not_received, paid_with=paid_with, approved_by=approved_by,
            **({"expected_revision": expected_revision} if expected_revision is not None else {}))
    except OrderStateConflict as exc:
        raise OrderConflict(str(exc)) from exc
    except CashError as exc:
        raise OrderError(exc.message) from exc
    except (ValueError, InvalidTransition) as exc:
        raise OrderError(_refusal(exc)) from exc


def undo_handoff(order, *, token: str, actor: str):
    """Desfazer de Entregar/Despachar, dentro da janela (``order_undo``)."""
    from shopman.shop.services import order_undo

    try:
        order_undo.undo_handoff(order, token=token, actor=actor)
    except order_undo.UndoRefused as exc:
        raise OrderConflict(str(exc)) from exc


def undo_auto_ready(order, *, token: str, actor: str, expected_revision=None):
    """Desfazer do pronto automático: reabre o ticket e volta o pedido ao preparo."""
    from shopman.shop.services import order_undo

    try:
        order_undo.undo_auto_ready(order, token=token, actor=actor, expected_revision=expected_revision)
    except (order_undo.UndoRefused, OrderStateConflict) as exc:
        raise OrderConflict(str(exc)) from exc
    except (ValueError, InvalidTransition) as exc:
        raise OrderError(_refusal(exc)) from exc


def mark_equipment_returned(order, *, actor: str, expected_revision=None):
    """O entregador devolveu a maquininha que levou neste pedido."""
    try:
        return operator_orders.mark_equipment_returned(order, actor=actor, **({"expected_revision": expected_revision} if expected_revision is not None else {}))
    except OrderStateConflict as exc:
        raise OrderConflict(str(exc)) from exc
    except ValueError as exc:
        raise OrderError(str(exc)) from exc


def fiscal_revision(order) -> str:
    from shopman.orderman.models import Directive

    from shopman.shop.directives import FISCAL_EMIT_NFCE
    from shopman.shop.services import fiscal as fiscal_service
    from shopman.shop.services.remote_mutations import mutation_fingerprint

    directive = Directive.objects.filter(topic=FISCAL_EMIT_NFCE, payload__order_ref=order.ref).order_by("-created_at", "-pk").first()
    data = order.data or {}
    return mutation_fingerprint({"version": 1, "ref": order.ref, "status": order.status, "total_q": order_composition.effective_total_q(order),
        "fiscal": data.get("fiscal"), "payment": data.get("payment"), "access_key": getattr(fiscal_service.note(order), "access_key", None),
        "customer": data.get("customer"), "fulfillment_type": data.get("fulfillment_type"),
        "delivery_address_structured": data.get("delivery_address_structured"),
        "directive": [directive.pk, directive.status, directive.attempts, directive.updated_at.isoformat()] if directive else None})


@transaction.atomic
def requeue_fiscal_emission(order, *, actor: str, expected_revision=None):
    try:
        from django.utils import timezone
        from shopman.orderman.models import Directive

        from shopman.shop.directives import FISCAL_EMIT_NFCE
        from shopman.shop.services import fiscal
    except Exception as exc:
        raise OrderError("Fiscal indisponível") from exc

    from shopman.orderman.models import Order

    Order.objects.select_for_update().get(pk=order.pk)
    order.refresh_from_db()
    # The worker claim also updates these rows. Keep retry eligibility stable.
    list(Directive.objects.select_for_update().filter(topic=FISCAL_EMIT_NFCE, payload__order_ref=order.ref).order_by("pk"))
    if expected_revision is not None and fiscal_revision(order) != expected_revision:
        raise OrderConflict("O estado fiscal mudou. Confira a emissão atual antes de reprocessar.")
    if fiscal.has_note(order):
        raise OrderError("NFC-e já autorizada.")
    if fiscal.is_zero_value_sale(order):
        # Reprocessar a cortesia só colhe a mesma recusa: a NFC-e exige pagamento.
        raise OrderError(fiscal.ZERO_VALUE_SALE_TEXT)
    # A mesma regra que decide emitir decide o requeue. Perguntar só ao toggle
    # (``fiscal.issue_document``) deixava irrecuperável a nota de cartão/pix e a
    # de fiado — casos em que o resolver emite sem o operador marcar nada.
    # ``emission_resolver`` (não ``emission_expected``): o requeue reergue uma
    # directive que JÁ existe — a presença do backend é problema do handler.
    if not fiscal.emission_resolver(order):
        raise OrderError("A regra fiscal não emite nota para este pedido.")
    if str(order.status) in ("cancelled", "returned"):
        raise OrderError("Pedido cancelado/devolvido não emite NFC-e.")

    directive = (
        Directive.objects.filter(topic=FISCAL_EMIT_NFCE, payload__order_ref=order.ref)
        .order_by("-created_at", "-pk")
        .first()
    )
    previous_error = ""
    if directive and directive.status == "failed":
        previous_error = directive.last_error
        try:
            directive.payload = fiscal.build_emission_payload(order)
        except ValueError as exc:
            raise OrderError(str(exc)) from exc
        directive.status = "queued"
        directive.error_code = ""
        directive.last_error = ""
        directive.available_at = timezone.now()
        # O reprocesso reabre a janela de retry inteira. Sem isto, a directive
        # que esgotou as tentativas voltava com ``attempts`` no teto: um
        # transiente a mais (Focus ainda instável) e ela morria de novo, sem
        # espera nenhuma. Volta para 1, não para 0: a tentativa que falhou
        # conta como a primeira, e o handler só consulta o Focus antes de
        # re-POSTar a partir da segunda (``attempts > 1``) — um POST anterior
        # pode ter autorizado a nota com a resposta perdida.
        directive.attempts = 1
        directive.save(update_fields=["payload", "status", "error_code", "last_error", "available_at", "attempts", "updated_at"])
    else:
        fiscal.emit(order)
    current = Directive.objects.filter(topic=FISCAL_EMIT_NFCE, payload__order_ref=order.ref).order_by("-created_at", "-pk").first()
    if current is None or current.status not in {"queued", "running"}:
        raise OrderError("A emissão não foi enfileirada. Confira a configuração fiscal antes de tentar novamente.")
    order.emit_event(event_type="fiscal_requeued", actor=actor, payload={"topic": FISCAL_EMIT_NFCE, "previous_error": previous_error})
    # O operador agiu: a nota voltou para a fila. O alerta de emissão falha
    # fecha, e o pedido deixa de aparecer como "NFC-e não autorizada" (é o
    # alerta aberto que ``fiscal_state`` lê). Se falhar de novo, o handler abre
    # um alerta novo.
    from shopman.shop.handlers.alert_resolution import resolve_on_commit

    resolve_on_commit(order.ref, ("fiscal_emit_failed",), actor=f"fiscal-requeue:{actor}")
    return current


@transaction.atomic
def emit_fiscal_on_demand(order, *, actor: str, approved_by_username: str):
    """Emite a NFC-e que a regra da casa NÃO emitiu — emissão avulsa, com gerente.

    O desafio gerencial acontece ANTES (na view, por ``validate_manager_override``)
    e quem chega aqui é o aprovador VERIFICADO. A autorização fica gravada em
    ``Order.data["fiscal"]["issue_override"]`` e é ela que faz o
    ``emission_resolver`` dizer sim — para este pedido e só para ele. A emissão
    em si é o caminho de sempre (``fiscal.emit`` → Directive ``fiscal.emit_nfce``).

    Tudo na mesma transação: se a Directive não nasce (sem backend, pagamento
    abaixo do total), a autorização some junto e o pedido não fica com uma
    exceção gravada que não produziu nota nenhuma.
    """
    from django.utils import timezone
    from shopman.orderman.models import Directive, Order

    from shopman.shop.directives import FISCAL_EMIT_NFCE
    from shopman.shop.services import fiscal

    if not approved_by_username:
        raise OrderError("A emissão avulsa exige a autorização de um gerente.")

    Order.objects.select_for_update().get(pk=order.pk)
    order.refresh_from_db()
    refusal = fiscal.issue_override_refusal(order)
    if refusal:
        raise OrderError(refusal)

    data = dict(order.data or {})
    fiscal_data = dict(data.get("fiscal") or {})
    authorized_at = timezone.now().isoformat()
    fiscal_data[fiscal.ISSUE_OVERRIDE_KEY] = {
        "approved_by": approved_by_username,
        "requested_by": actor,
        "at": authorized_at,
    }
    data["fiscal"] = fiscal_data
    order.data = data
    order.save(update_fields=["data", "updated_at"])

    fiscal.emit(order)
    current = (
        Directive.objects.filter(topic=FISCAL_EMIT_NFCE, payload__order_ref=order.ref)
        .order_by("-created_at", "-pk")
        .first()
    )
    if current is None or current.status not in {"queued", "running"}:
        raise OrderError("A emissão não foi enfileirada. Confira a configuração fiscal antes de tentar novamente.")
    order.emit_event(
        event_type="fiscal_issue_override",
        actor=actor,
        payload={"topic": FISCAL_EMIT_NFCE, "approved_by": approved_by_username, "at": authorized_at},
    )
    return current


def save_kitchen_note(order, *, notes: str, expected_revision=None, actor="system"):
    return operator_orders.save_kitchen_note(order, notes=notes, expected_revision=expected_revision, actor=actor)


def save_volumes(order, *, volumes, expected_revision=None, actor="system", surface="orders"):
    try:
        return operator_orders.save_volumes(order, volumes=volumes, expected_revision=expected_revision, actor=actor, surface=surface)
    except OrderStateConflict as exc:
        raise OrderConflict(str(exc)) from exc
    except ValueError as exc:
        raise OrderError(str(exc)) from exc


def assign_order(order, *, operator_id: int, operator_name: str, actor: str, expected_revision=None):
    return operator_orders.assign_order(
        order, operator_id=operator_id, operator_name=operator_name, actor=actor, expected_revision=expected_revision
    )


def unassign_order(order, *, actor: str, expected_revision=None):
    return operator_orders.unassign_order(order, actor=actor, expected_revision=expected_revision)


def add_comment(order, *, note: str, actor: str, expected_revision=None):
    try:
        return operator_orders.add_comment(order, note=note, actor=actor, **({"expected_revision": expected_revision} if expected_revision is not None else {}))
    except OrderStateConflict as exc:
        raise OrderConflict(str(exc)) from exc
    except ValueError as exc:
        raise OrderError(str(exc) or "Comentário inválido") from exc


def reschedule_order(order, *, date, slot, reason: str, actor: str, expected_revision=None):
    """Troca a data/janela combinada (``shop.services.reschedule``) sob a revisão lida."""
    from shopman.orderman.models import Order

    from shopman.shop.services import reschedule as reschedule_service

    with transaction.atomic():
        locked = Order.objects.select_for_update().get(pk=order.pk)
        if expected_revision is not None and operator_orders.operational_revision(locked, field="schedule") != expected_revision:
            raise OrderConflict("A data do pedido mudou. Atualize o pedido antes de reagendar.")
        try:
            return reschedule_service.reschedule(locked, date=date, slot=slot, actor=actor, reason=reason)
        except reschedule_service.RescheduleRefused as exc:
            raise RescheduleError(exc.message, code=exc.code, field=exc.field) from exc


def customer_notice_options(order):
    """Os três avisos do "Avisar o cliente" (WP-G07), com o que cada um pede e a revisão lida."""
    from shopman.shop.services import customer_notice

    at_risk = _at_risk_by_line(order)
    return {
        "base_revision": customer_notice.notice_revision(order),
        "notices": [
            {
                "kind": option.kind,
                "label": option.label,
                "enabled": option.enabled,
                "reason": option.reason,
                "delay_choices": [
                    {"value": choice.value, "label": choice.label} for choice in option.delay_choices
                ],
                "lines": [
                    {
                        "line_id": line.line_id, "name": line.name, "qty": str(line.qty), "qty_display": line.qty_display,
                        "missing_qty": at_risk.get(line.line_id, ""),
                    }
                    for line in option.lines
                ],
            }
            for option in customer_notice.availability(order)
        ],
    }


def _at_risk_by_line(order) -> dict[str, str]:
    """Quanto falta de cada linha, quando falta só parte dela: a mesma conta do aviso de promessa em risco.

    A promessa mede o produto, e o pedido pode levá-lo em duas linhas: o que falta
    preenche as linhas na ordem do pedido. A linha que falta inteira fica de fora:
    sem quantidade, o aviso já fala dela toda.
    """
    from decimal import Decimal

    from shopman.backstage.projections import order_promise
    from shopman.shop.services import order_composition

    promise = order_promise.read_for([order]).get(order.ref)
    left = {
        item.sku: Decimal(item.missing_qty.replace(",", "."))
        for item in (promise.items if promise is not None else ())
        if item.at_risk and item.missing_qty
    }
    out = {}
    for line in order_composition.effective_items(order):
        missing = min(line.qty, left.get(line.sku, Decimal("0")))
        if missing <= 0:
            continue
        left[line.sku] -= missing
        if missing < line.qty:
            out[line.line_id] = format(missing.normalize(), "f")  # "1", nunca "1.000", que a tela leria como mil
    return out


def preview_customer_notice(order, *, kind: str, eta: str = "", lines=None) -> dict:
    """A mensagem da escolha, como o cliente a lê. Nada é gravado nem enviado."""
    from shopman.shop.services import customer_notice

    if kind not in customer_notice.KINDS:
        raise CustomerNoticeError("Escolha um dos três avisos.", code="customer_notice_kind", field="kind")
    try:
        note = customer_notice.note_for(order, kind, eta=eta, lines=lines)
    except customer_notice.CustomerNoticeRefused as exc:
        raise CustomerNoticeError(str(exc), code=exc.code, field=exc.field) from exc
    return {"kind": kind, "status_note": note, "message": customer_notice.message(order, kind, note)}


def notify_customer(order, *, kind: str, eta: str = "", lines=None, expected_revision=None):
    """Envia o aviso escolhido pelo caminho de notificação do ``shop`` e devolve a Directive."""
    from shopman.orderman.models import Order

    from shopman.shop.services import customer_notice

    if kind not in customer_notice.KINDS:
        raise CustomerNoticeError("Escolha um dos três avisos.", code="customer_notice_kind", field="kind")
    with transaction.atomic():
        locked = Order.objects.select_for_update().get(pk=order.pk)
        if expected_revision is not None and customer_notice.notice_revision(locked) != expected_revision:
            raise OrderConflict("O pedido mudou. Atualize o pedido e confira a mensagem antes de enviar.")
        try:
            note = customer_notice.note_for(locked, kind, eta=eta, lines=lines)
        except customer_notice.CustomerNoticeRefused as exc:
            raise CustomerNoticeError(str(exc), code=exc.code, field=exc.field) from exc
        directive = customer_notice.send(locked, kind, note)
    return directive, customer_notice.message(order, kind, note)


def preview_order_edit(order, *, lines=None, notes=None, fulfillment=None, schedule=None):
    """A prévia da edição (``shop.services.order_edit.plan``): nada é gravado."""
    from shopman.shop.services import order_edit

    try:
        return order_edit.plan(order, lines=lines, notes=notes, fulfillment=fulfillment, schedule=schedule)
    except order_edit.EditRefused as exc:
        raise OrderEditError(exc.message, code=exc.code, field=exc.field) from exc


def edit_order(
    order, *, lines=None, notes=None, fulfillment=None, schedule=None, actor: str, approved_by=None,
    expected_revision=None,
):
    """Edita a encomenda (``shop.services.order_edit``) sob a revisão que a tela leu."""
    from shopman.orderman.models import Order

    from shopman.shop.services import order_edit

    with transaction.atomic():
        locked = Order.objects.select_for_update().get(pk=order.pk)
        if expected_revision is not None and operator_orders.operational_revision(locked, field="edit") != expected_revision:
            raise OrderConflict("A encomenda mudou. Atualize a encomenda antes de salvar as alterações.")
        try:
            return order_edit.edit(
                locked, lines=lines, notes=notes, fulfillment=fulfillment, schedule=schedule,
                actor=actor, approved_by=approved_by,
            )
        except order_edit.EditRefused as exc:
            raise OrderEditError(exc.message, code=exc.code, field=exc.field) from exc


def recent_history(*, limit: int = 20):
    return operator_orders.recent_history(limit=limit)


def courier_dispatch(order, *, actor: str, expected_revision=None, operator=None, change_out_raw: str | None = None, equipment=None,
                     ride_number: int | None = None):
    """Chama o entregador da TaOn: registra a custódia que sai com ele e abre a corrida.

    A custódia (troco da gaveta, maquininha da casa) é a do despacho do Gestor,
    pelas mesmas peças (``operator_orders.record_partner_custody``), na MESMA
    transação do pedido de corrida: se a corrida não pode ser pedida, nada sai
    da gaveta. A coleta (``E``) depois não lança nada de novo.
    """
    from django.db import transaction

    from shopman.backstage.services.exceptions import POSError
    from shopman.backstage.services.pos import parse_money_to_q
    from shopman.shop.services import courier

    change_out_q = None
    if change_out_raw is not None and str(change_out_raw).strip() != "":
        try:
            change_out_q = parse_money_to_q(str(change_out_raw))
        except POSError as exc:
            raise OrderError(str(exc) or "Valor de troco inválido.") from exc
    shift = None
    if operator is not None and change_out_q:
        from shopman.backstage.services import pos as pos_service

        shift = pos_service.current_shift()
    try:
        with transaction.atomic():
            # Mesma ordem de lock do despacho do Gestor: o turno antes do pedido.
            if shift is not None:
                shift = type(shift).objects.select_for_update().get(pk=shift.pk)
            # A corrida primeiro: as recusas dela (iFood, estado, corrida ativa,
            # revisão) valem antes de perguntar pelo troco.
            directive = courier.redispatch(order, actor=actor, expected_revision=expected_revision, ride_number=ride_number)
            operator_orders.record_partner_custody(
                order, actor=actor, change_out_q=change_out_q, cash_shift=shift, equipment=list(equipment or []),
            )
            return directive
    except OrderStateConflict as exc:
        raise OrderConflict(str(exc)) from exc
    except operator_orders.ChangeOutRequired as exc:
        raise OrderChangeOutRequired(str(exc), suggested_q=exc.suggested_q) from exc
    except ValueError as exc:
        raise OrderError(str(exc) or "Não foi possível despachar a corrida.") from exc


def courier_group_dispatch(orders, *, actor: str, operator=None, change_out_raw: dict | None = None, machine: str = "",
                           expected_revisions: dict[str, str] | None = None, ride_number: int | None = None):
    """Uma corrida da TaOn para vários pedidos, com a custódia de cada um.

    A corrida conjunta é uma saída (``trip_ref``, a mesma do despacho do
    Gestor): o troco sai da gaveta pedido a pedido, como na chamada de um só,
    e a maquininha é UMA para a corrida (``machine``), reservada pelo primeiro
    pedido de cartão e compartilhada pelos outros. Tudo na transação do pedido
    de corrida: se um pedido recusa (troco sem valor, maquininha que acabou de
    sair), nada sai da gaveta e a corrida não é pedida.

    ``expected_revisions`` é o que a tela leu de cada pedido
    (``courier.dispatch_revision``), conferido com os pedidos travados antes de
    gravar: o pedido que mudou recusa com :class:`OrderRideRevisionChanged`. A
    corrida que já existe com estes mesmos pedidos levanta
    :class:`OrderRideAlreadyCalled`, que quem chama trata como feito.
    """
    from shopman.backstage.services.exceptions import POSError
    from shopman.backstage.services.pos import parse_money_to_q
    from shopman.shop.services import courier

    change_out_q: dict[str, int] = {}
    for ref, raw in (change_out_raw or {}).items():
        if raw is None or str(raw).strip() == "":
            continue
        try:
            change_out_q[str(ref)] = parse_money_to_q(str(raw))
        except POSError as exc:
            code = operator_orders.short_ref(ref)
            raise OrderError(f"Troco do pedido {code}: {exc or 'valor inválido.'}") from exc
    shift = None
    if operator is not None and any(change_out_q.values()):
        from shopman.backstage.services import pos as pos_service

        shift = pos_service.current_shift()
    try:
        with transaction.atomic():
            if shift is not None:
                shift = type(shift).objects.select_for_update().get(pk=shift.pk)
            directive = courier.request_group_dispatch(
                orders, actor=actor, expected_revisions=expected_revisions, ride_number=ride_number,
            )
            trip = str(directive.payload["order_ref"])
            # Uma maquininha que já saiu numa chamada anterior de um destes
            # pedidos (corrida que não abriu) é a maquininha da corrida.
            shared = next((device for device in (operator_orders.trip_machine(order.ref) for order in orders) if device),
                          None)
            for order in orders:
                code = operator_orders.short_ref(order.ref)
                wants_machine = operator_orders.partner_custody_asks(order)["needs_machine"]
                try:
                    recorded = operator_orders.record_partner_custody(
                        order, actor=actor, change_out_q=change_out_q.get(order.ref), cash_shift=shift,
                        equipment=[machine] if machine and shared is None and wants_machine else [],
                        trip_ref=trip, shared_device=shared,
                    )
                except operator_orders.ChangeOutRequired as exc:
                    raise OrderChangeOutRequired(
                        f"O pedido {code} pede troco: diga quanto o entregador leva.", suggested_q=exc.suggested_q,
                    ) from exc
                except OrderStateConflict as exc:
                    raise OrderStateConflict(f"Pedido {code}: {exc}") from exc
                except ValueError as exc:
                    raise ValueError(f"Pedido {code}: {exc}") from exc
                if recorded.get("device_ref") and shared is None:
                    shared = {"device_ref": recorded["device_ref"], "device_label": recorded.get("device_label", "")}
            return directive
    except courier.RideRevisionChanged as exc:
        raise OrderRideRevisionChanged(str(exc), refs=exc.refs) from exc
    except courier.RideAlreadyCalled as exc:
        raise OrderRideAlreadyCalled(str(exc), ride_number=exc.ride_number, directive_id=exc.directive_id) from exc
    except OrderStateConflict as exc:
        raise OrderConflict(str(exc)) from exc
    except ValueError as exc:
        raise OrderError(str(exc) or "Não foi possível chamar a corrida.") from exc


def courier_dispatch_again(order, *, actor: str, expected_revision=None):
    """"Chamar de novo": libera a chamada sem resposta da TaOn e chama outra."""
    from shopman.shop.services import courier

    try:
        return courier.release_unresolved_dispatch(order, actor=actor, expected_revision=expected_revision)
    except OrderStateConflict as exc:
        raise OrderConflict(str(exc)) from exc
    except ValueError as exc:
        raise OrderError(str(exc) or "Não foi possível chamar de novo.") from exc


def courier_cancel(order, *, actor: str, reason_id=None, expected_revision=None):
    """Cancela a corrida ativa na central de entregas."""
    from shopman.shop.services import courier

    try:
        return courier.cancel_ride(order, actor=actor, reason_id=reason_id, expected_revision=expected_revision)
    except OrderStateConflict as exc:
        raise OrderConflict(str(exc)) from exc
    except ValueError as exc:
        raise OrderError(str(exc) or "Não foi possível cancelar a corrida.") from exc


def courier_custody(order, *, actor: str, expected_revision=None, operator=None, change_out_raw: str | None = None,
                    equipment=None) -> dict:
    """"Separar de novo": a custódia da corrida que a TaOn retomou (#2500).

    As MESMAS peças da chamada (``operator_orders.record_partner_custody``): o troco
    sai da gaveta no turno de quem separa e a maquininha é reservada. Só vale
    enquanto a corrida viva pede a custódia que não está com ela
    (``courier.custody_to_separate``).
    """
    from django.db import transaction

    from shopman.backstage.services.exceptions import POSError
    from shopman.backstage.services.pos import parse_money_to_q
    from shopman.shop.services import courier

    change_out_q = None
    if change_out_raw is not None and str(change_out_raw).strip() != "":
        try:
            change_out_q = parse_money_to_q(str(change_out_raw))
        except POSError as exc:
            raise OrderError(str(exc) or "Valor de troco inválido.") from exc
    shift = None
    if operator is not None and change_out_q:
        from shopman.backstage.services import pos as pos_service

        shift = pos_service.current_shift()
    try:
        with transaction.atomic():
            if shift is not None:
                shift = type(shift).objects.select_for_update().get(pk=shift.pk)
            locked = type(order).objects.select_for_update().get(pk=order.pk)
            if expected_revision is not None and courier.dispatch_revision(locked) != expected_revision:
                raise OrderConflict("O pedido ou a corrida mudou. Confira o contexto antes de separar.")
            if courier.custody_to_separate(locked) is None:
                raise OrderError("Esta corrida não pede o troco nem a maquininha agora. Atualize o pedido.")
            recorded = operator_orders.record_partner_custody(
                locked, actor=actor, change_out_q=change_out_q, cash_shift=shift, equipment=list(equipment or []),
            )
            locked.emit_event(event_type="courier_custody_separated", actor=actor,
                              payload={"change_out_q": recorded.get("change_out_q", 0),
                                       "device_ref": recorded.get("device_ref", "")})
            return recorded
    except operator_orders.ChangeOutRequired as exc:
        raise OrderChangeOutRequired(str(exc), suggested_q=exc.suggested_q) from exc
    except ValueError as exc:
        raise OrderError(str(exc) or "Não foi possível separar o troco e a maquininha.") from exc


def courier_close_here(order, *, outcome: str, actor: str, expected_revision=None) -> list[str]:
    """"Encerrar aqui": a corrida que a central nunca fechou (#2736)."""
    from shopman.shop.services import courier

    try:
        return courier.close_here(order, outcome=outcome, actor=actor, expected_revision=expected_revision)
    except OrderStateConflict as exc:
        raise OrderConflict(str(exc)) from exc
    except ValueError as exc:
        raise OrderError(str(exc) or "Não foi possível encerrar a corrida.") from exc


def courier_quote(order) -> dict:
    """Cotação avulsa da entrega ("só cotar", sem abrir corrida)."""
    from shopman.utils.monetary import format_money

    from shopman.shop.services import courier

    if not courier.can_quote(order):
        raise OrderError("Confira o estado do pedido e da corrida antes de cotar.")
    estimate = courier.estimate_for_order(order)
    if estimate is None:
        raise OrderError(
            "Cotação indisponível. Verifique o endereço do pedido e a "
            "conexão com a central de entregas."
        )
    return {
        "value_q": estimate["value_q"],
        "value_display": f"R$ {format_money(int(estimate['value_q']))}",
        "minutes": estimate["minutes"],
        "km": estimate["km"],
        "with_return": bool(estimate.get("with_return")),
    }
