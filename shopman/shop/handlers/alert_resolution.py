"""Alerta de pedido que a própria operação resolveu some sozinho.

O sino do Gestor só fecha o que o sistema resolve (``resolved_at``); "Visto"
registra ciência e não tira nada da lista. Até aqui quase nenhum alerta de
pedido era resolvido, então o contador só crescia: o pedido era aceito e
"pagamento esperando aceite" continuava lá; a nota autorizava e "NFC-e sem
emissão" continuava lá, e ainda mantinha o pedido em "NFC-e falhou".

Aqui mora a regra de "qual fato encerra qual alerta" que cabe no ciclo do
pedido. Os que dependem de um gesto específico ficam no serviço do gesto:
maquininha que volta (``operator_orders._stamp_equipment_back``), corrida
aceita (``courier``), nota reprocessada (``backstage.services.orders``) e
DANFE impressa (``backstage.services.order_danfe``).
"""

from __future__ import annotations

import logging
import re

from django.db import transaction
from django.utils import timezone

from shopman.shop.services.made_to_order import SHORTFALL_ALERT_TYPE, SHORTFALL_SETTLED, shortfall_alert_sku

logger = logging.getLogger(__name__)

#: A nota foi autorizada: a emissão que falhou, a saída sem nota, o pagamento
#: que barrava a nota e a nota prometida deixam de ser verdade.
RESOLVED_BY_AUTHORIZATION = (
    "fiscal_emit_failed",
    "fiscal_handoff_without_nfce",
    "fiscal_payment_mismatch",
    "fiscal_receipt_promised",
)

#: O pedido saiu de "novo" (aceito, recusado, cancelado): ninguém mais espera a
#: decisão da casa.
RESOLVED_BY_LEAVING_NEW = (
    "stale_new_order",
    "acceptance_deadline_failed",
    "payment_awaiting_confirmation",
    "card_authorization_expiring",
)

#: O pedido entrou em preparo (ou foi além): a Cozinha já sabe dele.
RESOLVED_BY_KITCHEN = ("preorder_activation_failed",)

#: A corrida da central: a entrega terminou ou o pedido acabou.
COURIER_TYPES = (
    "courier_dispatch_failed",
    "courier_not_attended",
    "courier_ride_cancelled",
)

#: O iFood deu o fim: "siga com ele", "tente cancelar de novo" e "marque a etapa no Portal" perdem o objeto.
IFOOD_ENDED_TYPES = (
    "ifood_accept_not_delivered", "ifood_cancellation_refused", "ifood_cancellation_not_delivered", "ifood_status_not_delivered",
)

#: Chegou ao cliente: o que era "antes de a sacola sair" perde o sentido. O
#: ``stock_hold_gap`` avisa que o item "pode faltar na separação": separado e
#: entregue, o aviso acabou (a venda acima do estoque já está no ledger). Idem o
#: "planeje mais N" do ``order_demand_over_plan``: encomenda entregue ou desfeita não pede plano (#5398).
RESOLVED_BY_DELIVERY = (
    *COURIER_TYPES, "danfe_print_failed", "preorder_activation_blocked_unpaid", "stock_hold_gap",
    "order_demand_over_plan", *RESOLVED_BY_KITCHEN,
)

#: Cancelado ou devolvido, o ``on_cancelled``/``on_returned`` estorna TODO intent
#: capturado do pedido, inclusive o Pix registrado à parte por ter caído numa
#: cobrança encerrada. "Confira e devolva pelo gateway" deixa de ser verdade, e
#: seguir a instrução devolveria duas vezes (beta 06/11, PIXEXP-01). Estorno que
#: falhar tem alerta próprio (``payment_refund_failed``).
RESOLVED_BY_REFUND = ("pix_on_closed_charge",)

#: Desfeito: nada mais vai sair, nem sacola, nem corrida, nem cozinha.
RESOLVED_BY_UNDO = (*RESOLVED_BY_LEAVING_NEW, *RESOLVED_BY_DELIVERY, *RESOLVED_BY_REFUND)

#: O aviso ao cliente de uma etapa a caminho do fim que não chegou (``notification_failed``).
#: Pedido entregue ou desfeito, "confirme com o cliente que ele recebeu" perde o objeto. O tipo
#: não entra inteiro nos conjuntos: o aviso do próprio fim (cancelado, devolvido, reembolso,
#: nota, entregue) segue de gente depois que o pedido termina (#5402).
STAGE_NOTICES = (
    "order_received", "order_received_outside_hours", "order_accepted", "order_preparing", "order_ready",
    "order_ready_pickup", "order_ready_delivery", "order_dispatched", "order_delayed", "preorder_reminder",
    "payment_requested", "payment_link_sent", "payment_reminder", "payment.reminder", "payment_confirmed",
)


def _stage_notice_failed(alert_type: str, message: str) -> bool:
    """O aviso que falhou é de etapa: o nome entre aspas duplas, ou a chave entre simples (o antigo)."""
    if alert_type != "notification_failed":
        return False
    from shopman.shop.handlers.notification import notice_label

    text = message or ""
    return any(f'"{notice_label(key)}"' in text or f"'{key}'" in text for key in STAGE_NOTICES)


def resolve(order_ref: str, types, *, actor: str) -> None:
    """Resolve os alertas abertos destes tipos para o pedido. Nunca levanta.

    Pergunta uma vez quais estão abertos e só trava os que existem. O caso comum é
    nenhum: uma transação por tipo a cada etapa eram 69 idas ao banco para fechar uma
    venda do balcão sem aviso nenhum (medido em 28/12/2026).
    """
    from shopman.shop.adapters import alert as alert_adapter

    if not order_ref:
        return
    try:
        still_open = alert_adapter.open_types(types, order_ref=order_ref)
    except Exception:
        logger.exception("alert_resolution.failed", extra={"order_ref": order_ref})
        return
    for alert_type in types:
        if alert_type not in still_open:
            continue
        try:
            alert_adapter.resolve(alert_type, order_ref=order_ref, actor=actor)
        except Exception:
            logger.exception(
                "alert_resolution.failed",
                extra={"order_ref": order_ref, "alert_type": alert_type},
            )


def resolve_on_commit(order_ref: str, types, *, actor: str) -> None:
    transaction.on_commit(lambda: resolve(order_ref, types, actor=actor))


def on_order_changed(sender, order, event_type, actor=None, **kwargs) -> None:
    if event_type != "status_changed":
        return
    status = str(order.status)
    who = f"order-status:{actor or 'system'}"
    if status in {"cancelled", "returned"}:
        resolve_on_commit(order.ref, RESOLVED_BY_UNDO, actor=who)
    elif status in {"delivered", "completed"}:
        resolve_on_commit(order.ref, (*RESOLVED_BY_LEAVING_NEW, *RESOLVED_BY_DELIVERY), actor=who)
    elif status == "accepted":
        resolve_on_commit(order.ref, RESOLVED_BY_LEAVING_NEW, actor=who)
    elif status != "new":
        resolve_on_commit(order.ref, (*RESOLVED_BY_LEAVING_NEW, *RESOLVED_BY_KITCHEN), actor=who)


def on_nfce_authorized(sender, order=None, **kwargs) -> None:
    ref = getattr(order, "ref", "")
    if ref:
        resolve_on_commit(ref, RESOLVED_BY_AUTHORIZATION, actor="nfce-authorized")
        transaction.on_commit(lambda: _resolve_emit_integration_failure(ref))


def _resolve_emit_integration_failure(ref: str) -> None:
    """A nota deste pedido saiu: a falha de integração na emissão dele acabou (#3097).

    O aviso é por pedido no texto (``fiscal:emit_nfce:pedido <ref>: ...``), sem
    ``order_ref``; o marcador nas duas grafias que o código grava.
    """
    from shopman.shop.adapters import alert as alert_adapter

    for word in ("pedido", "Pedido"):
        try:
            alert_adapter.resolve_matching(
                "integration_failed",
                message_contains=f"Dedupe: fiscal:emit_nfce:{word} {ref}:",
                actor="nfce-authorized",
            )
        except Exception:
            logger.exception("alert_resolution.emit_integration_failed", extra={"order_ref": ref})


def connect() -> None:
    from shopman.orderman.signals import order_changed

    from shopman.shop.signals import nfce_authorized

    order_changed.connect(
        on_order_changed,
        dispatch_uid="shopman.shop.alert_resolution.on_order_changed",
        weak=False,
    )
    nfce_authorized.connect(
        on_nfce_authorized,
        dispatch_uid="shopman.shop.alert_resolution.on_nfce_authorized",
        weak=False,
    )


#: O marcador que ``create_operator_alert`` grava no fim da mensagem da etapa travada.
_PHASE_STUCK_MARKER = re.compile(r"Dedupe: lifecycle_phase_stuck:(?P<ref>[^:\s]+):(?P<phase>on_\w+)")


def resolve_superseded_phase_alerts() -> int:
    """Fecha a "etapa travada" cuja etapa não deve mais nada. Retroativo de propósito.

    O fato é do domínio (``lifecycle``): a etapa concluiu (marcador ``done``), ou foi
    superada (``phase_superseded``: pedido de teste, ou o preparo que chegou com o
    pedido já fechado). Desde o #3039 esses casos nem abrem alerta; aqui fecham os que
    nasceram antes (os nove de 18 e 19/11/2026, #3029), e qualquer outro que a etapa
    supere depois. Quem fecha aparece como o sistema, com o motivo.

    O caso real (pedido de verdade, etapa que não pode mais rodar) fica aberto: é
    travamento, e quem decide é gente.
    """
    from shopman.orderman.models import Order

    from shopman.shop import lifecycle
    from shopman.shop.adapters import alert as alert_adapter

    closed = 0
    for pk, order_ref, message in alert_adapter.open_rows("lifecycle_phase_stuck"):
        found = _PHASE_STUCK_MARKER.search(message or "")
        if not found:
            continue
        ref = order_ref or found.group("ref")
        phase = found.group("phase")
        order = Order.objects.filter(ref=ref).first()
        if order is None:
            continue
        if lifecycle.phase_complete(order, phase):
            why = "etapa concluída depois"
        elif lifecycle.phase_superseded(order, phase):
            why = "pedido de teste" if lifecycle.is_test_order(order) else f"pedido já {order.status}, etapa superada"
        else:
            continue
        try:
            closed += alert_adapter.resolve_pk(pk, actor=f"sistema: {why}")
        except Exception:
            logger.exception("alert_resolution.superseded_failed", extra={"alert_pk": pk, "order_ref": ref})
    return closed


#: Tipos que o código não cria mais: o aviso aberto é resto de versão antiga, e
#: ninguém mais tem o gesto que o fecharia.
RETIRED_TYPES = frozenset({"customer_cancellation_requested"})

#: O fato do lote que encerra cada aviso de produção (o mesmo de
#: ``production_alerts._RESOLVED_ALERT_TYPES_BY_ACTION``, lido do estado do lote).
_WORK_ORDER_ACTION_BY_STATUS = {"started": "started", "finished": "finished", "void": "voided"}
_WORK_ORDER_STATE_WORDS = {"started": "aberto", "finished": "fechado", "void": "cancelado"}


def _is_seed_order(order) -> bool:
    """Pedido que o ``seed`` criou: marca no snapshot ou na chave de sessão."""

    return bool((order.snapshot or {}).get("seed")) or str(order.session_key or "").startswith("seed-")


def _is_seed_work_order(work_order) -> bool:
    return str(work_order.source_ref or "").startswith("seed:") or bool((work_order.meta or {}).get("seed"))


def work_order_alert_end(alert_type: str, work_order) -> str:
    """O fato do lote que encerra este aviso de produção, ou ``""`` quando ele é de gente.

    Uma regra só para os dois lados: :func:`resolve_alerts_ended_by_fact` fecha o
    aviso aberto por ela, e o heartbeat ``production.late_check`` não cria o aviso
    que ela já encerra. Antes o heartbeat recriava a cada 15 minutos o aviso do lote
    do seed que o resolvedor fechava 5 minutos depois (cerca de 6 mil por dia no
    alpha, #5175).
    """
    from shopman.shop.handlers.production_alerts import _RESOLVED_ALERT_TYPES_BY_ACTION

    if _is_seed_work_order(work_order):
        return "lote do seed"
    action = _WORK_ORDER_ACTION_BY_STATUS.get(work_order.status, "")
    if alert_type in _RESOLVED_ALERT_TYPES_BY_ACTION.get(action, ()):
        return f"lote já {_WORK_ORDER_STATE_WORDS[work_order.status]}"
    return ""


def _closed_lot_fact(alert_type: str, work_order, message: str) -> str:
    """O fato que encerra o aviso sobre o que o lote FECHADO baixou (#3082).

    Fechar o lote não o desmente: a sub-baixa fecha quando o estoque de cada insumo que
    faltou é acertado depois do lote (entrou ou foi contado). O insumo sem custo tem aviso
    próprio, que se fecha em ``production_cost.tell_cost_gaps``.
    """
    from shopman.shop.adapters import stock
    from shopman.shop.handlers.production_alerts import shortfall_skus

    if alert_type == "production_stock_shortfall":
        skus = shortfall_skus(message)
        since = work_order.finished_at
        if skus and since and all(stock.balance_corrected_since(sku, since) for sku in skus):
            return "estoque do insumo acertado depois do lote"
    return ""


_IFOOD_UNHANDLED_MARKER = re.compile(r"Dedupe: ifood_event_unhandled:(?P<code>\S+)")


def _note_cancelled(order) -> bool:
    from shopman.shop.services import fiscal

    document = fiscal.note(order)
    return document is not None and document.status == document.Status.CANCELLED


def _fulfill_failure_end(order, message: str, created_at) -> str:
    """A baixa que mandou contar ou registrar o lote acabou (#5407, #5409).

    Saiu depois; cada SKU sem baixa foi contado, ou teve lote registrado na Produção, depois do
    aviso; ou o SKU é feito na hora e a reserva nunca teve lote, e não havia o que baixar (ADR-040).
    """
    from shopman.shop.adapters import stock
    from shopman.shop.services.made_to_order import made_to_order_recipes
    from shopman.shop.services.stock import FULFILL_COUNT_ASK, FULFILL_LOT_ASK, FULFILL_PURCHASE_ASK

    holds = [entry for entry in (order.data or {}).get("hold_ids") or [] if entry.get("hold_id")]
    asks = (FULFILL_COUNT_ASK, FULFILL_LOT_ASK, FULFILL_PURCHASE_ASK)
    if not any(ask in (message or "") for ask in asks) or not holds or not created_at:
        return ""
    skus = stock.unfulfilled_hold_skus(holds)
    if not skus:
        return "baixa feita depois do aviso"
    if skus <= (stock.lotless_hold_skus(holds) & set(made_to_order_recipes(skus))):
        return "item feito na hora, sem lote a baixar"
    if all(stock.counted_since(sku, created_at) for sku in skus):
        return "itens contados depois do aviso"
    if FULFILL_LOT_ASK not in message:
        return ""
    settled = all(stock.counted_since(sku, created_at) or stock.lot_made_since(sku, created_at) for sku in skus)
    return "lote registrado na Produção depois do aviso" if settled else ""


def _synthetic_reason(alert_type: str, ref: str, message: str = "", created_at=None) -> str:
    """O fato que encerra o aviso, ou ``""`` quando ele é de gente."""

    if alert_type in RETIRED_TYPES:
        return "tipo que o código não cria mais"
    if alert_type == "server_restarted":
        # O aviso é do dia: há no máximo um, e uma subida de amanhã abre outro (DEV-2026-1686).
        past = created_at and timezone.localdate(created_at) < timezone.localdate()
        return "o dia da subida já acabou" if past else ""
    if alert_type == "ifood_event_unhandled":
        from shopman.shop.services import ifood_events

        found = _IFOOD_UNHANDLED_MARKER.search(message or "")
        if found and ifood_events.is_known_code(found.group("code")):
            return "evento do iFood que já tem destino escrito"
        return ""
    if alert_type == SHORTFALL_ALERT_TYPE:
        # Um aviso por insumo, sem pedido: fechar é o que deixa a falta seguinte avisar (#3547).
        from shopman.shop.adapters import stock

        sku = shortfall_alert_sku(message)
        if sku and created_at and stock.balance_corrected_since(sku, created_at):
            return SHORTFALL_SETTLED
        return ""
    if not ref:
        return ""
    if ref.startswith("WO-"):
        from shopman.craftsman.models import WorkOrder

        work_order = WorkOrder.objects.filter(ref=ref).first()
        if work_order is None:
            return "lote que não existe mais"
        return work_order_alert_end(alert_type, work_order) or _closed_lot_fact(alert_type, work_order, message)
    from shopman.orderman.models import Order

    from shopman.shop import lifecycle
    from shopman.shop.services import ifood_item_sku
    from shopman.shop.services.stock import unknown_sku_alert_sku

    order = Order.objects.filter(ref=ref).first()
    if order is None:
        return ""
    if lifecycle.is_test_order(order):
        return "pedido de teste"
    if _is_seed_order(order):
        return "pedido do seed"
    if alert_type == "fiscal_cancel_failed" and _note_cancelled(order):
        return "NFC-e já cancelada"
    if alert_type == "ifood_event_failed":
        from shopman.shop.services import ifood_events

        return ifood_events.failed_event_end(message, order)
    if alert_type == "stock_unknown_sku" and ifood_item_sku.bound_now(order, unknown_sku_alert_sku(message)):
        return "item do iFood já ligado a um produto da casa"
    if alert_type == "stock_fulfill_failed" and (why := _fulfill_failure_end(order, message, created_at)):
        return why
    status = str(order.status)
    stage_notice = _stage_notice_failed(alert_type, message)
    if status in {"delivered", "completed"} and (stage_notice or alert_type in (*RESOLVED_BY_LEAVING_NEW, *RESOLVED_BY_DELIVERY)):
        return "pedido já entregue"
    if status in {"cancelled", "returned"} and (stage_notice or alert_type in RESOLVED_BY_UNDO):
        return "pedido já desfeito"
    if status != "new" and alert_type in RESOLVED_BY_LEAVING_NEW:
        return "pedido já saiu de novo"
    return ""


def resolve_alerts_ended_by_fact() -> int:
    """Fecha o aviso que um fato já encerrou. Retroativo de propósito.

    - objeto de ensaio: pedido de teste ou do seed, lote do seed;
    - estado que já encerrou o aviso: pedido entregue ou desfeito, lote aberto,
      fechado ou cancelado. É a mesma regra que o ciclo aplica na hora
      (:func:`on_order_changed`, ``production_alerts``), valendo para os avisos
      que nasceram antes dela; e o aviso ao cliente de uma etapa (``STAGE_NOTICES``);
    - tipo que o código não cria mais, e evento do iFood que já ganhou destino escrito;
    - cancelamento da NFC-e que falhou e depois saiu (a nota já consta cancelada);
    - insumo que faltou na venda e teve o estoque acertado depois;
    - item do iFood que ganhou vínculo; baixa falha que saiu depois, ou cujas reservas sem baixa foram contadas;
    - evento do iFood que quebrou, com o pedido já onde o evento o levaria (``ifood_events.failed_event_end``).

    No padrão do
    :func:`resolve_superseded_phase_alerts`: quem fecha aparece como o sistema,
    com o motivo.

    O que não tem fato fica aberto: pedido de verdade, lote real esquecido,
    aviso sem objeto. Pedido que não existe mais também fica: a ref pode não ser
    de pedido, e na dúvida o aviso é de gente.
    """
    from shopman.shop.adapters import alert as alert_adapter

    closed = 0
    for pk, alert_type, order_ref, message, created_at in alert_adapter.open_rows_with_ref():
        try:
            why = _synthetic_reason(alert_type, str(order_ref or ""), message, created_at)
            if why:
                closed += alert_adapter.resolve_pk(pk, actor=f"sistema: {why}")
        except Exception:
            logger.exception("alert_resolution.synthetic_failed", extra={"alert_pk": pk, "order_ref": order_ref})
    return closed


#: O marcador que o ``unhandled_errors`` grava na última linha do detalhe técnico.
_UNHANDLED_DEDUPE = re.compile(r"^Dedupe: (?P<key>unhandled_exception:\S+)\s*$", re.MULTILINE)
#: O Release ID da imagem no ar: ``AAAAMMDD-HHMM-<sha curto>``, com a hora do commit em UTC.
_RELEASE_STAMP = re.compile(r"^(?P<stamp>\d{8}-\d{4})-[0-9a-f]{7}$")


def release_committed_at(release_id: str):
    """A hora (UTC) do commit da versão no ar, lida do Release ID; ``None`` sem identidade."""
    from datetime import UTC, datetime

    found = _RELEASE_STAMP.match(str(release_id or ""))
    if not found:
        return None
    try:
        return datetime.strptime(found.group("stamp"), "%Y%m%d-%H%M").replace(tzinfo=UTC)
    except ValueError:
        logger.warning("alert_resolution.release_id_invalid release_id=%s", release_id)
        return None


def resolve_unhandled_exceptions_gone() -> int:
    """Fecha o 500 que não voltou depois de uma versão nova no ar. Retroativo de propósito (#5330).

    O fato é a versão no ar: o Release ID da imagem diz a hora do commit, e código commitado
    depois do último disparo só entrou no ar depois dele. A repetição dentro da janela do
    dedupe não vira linha, então a versão tem de ser posterior ao último disparo mais a
    janela; aí, se o erro tivesse voltado, haveria linha nova do mesmo dedupe. Sem linha
    nova, o código que errava saiu do ar: o aviso fecha, com a versão no motivo.

    O mesmo erro que volta abre aviso novo pelo caminho de sempre: o aviso resolvido nasceu
    fora da janela e não cala o novo. Imagem sem identidade (build local) não é fato: nada
    fecha. Aviso sem o marcador de dedupe fica para gente.
    """
    from datetime import timedelta

    from shopman.watchman.release import current_release

    from shopman.shop.adapters import alert as alert_adapter
    from shopman.shop.services.unhandled_errors import ALERT_TYPE, dedupe_window_minutes

    release_id = current_release().release_id
    committed_at = release_committed_at(release_id)
    if committed_at is None:
        return 0
    since = committed_at - timedelta(minutes=dedupe_window_minutes())

    # Os abertos e os fechados desde o corte: toda linha nascida depois dele está aqui.
    rows = [
        (pk, created_at, resolved_at is None, found.group("key") if (found := _UNHANDLED_DEDUPE.search(detail or "")) else "")
        for pk, created_at, resolved_at, detail in alert_adapter.rows_with_detail(ALERT_TYPE, resolved_since=since)
    ]
    still_failing = {key for _pk, created_at, _open, key in rows if key and created_at >= since}

    closed = 0
    for pk, _created_at, is_open, key in rows:
        if not is_open or not key or key in still_failing:
            continue
        try:
            closed += alert_adapter.resolve_pk(pk, actor=f"sistema: o erro não voltou desde a versão {release_id}")
        except Exception:
            logger.exception("alert_resolution.unhandled_gone_failed", extra={"alert_pk": pk})
    return closed
