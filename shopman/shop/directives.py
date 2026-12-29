"""
Directives — topic constants + queue helpers.

Topic constants: canonical names for all directive topics (single source of truth).
queue(): single entry point for creating Directives across services.
create_deduped(): create com dedupe_key sob a garantia do UNIQUE parcial do
Core (orderman_directive_live_dedupe_unique) — violação é dedupe-hit, não erro.
"""

import logging
from datetime import timedelta

from django.utils import timezone
from shopman.orderman.models import Directive

logger = logging.getLogger(__name__)

# ── Topic constants ──

# Lifecycle: missing post-commit phases, dispatched by the existing worker.
ORDER_LIFECYCLE_PHASE = "order.lifecycle_phase"
LIFECYCLE_PHASE_RECEIPT_SCOPE = "lifecycle:phase"

# Notification
NOTIFICATION_SEND = "notification.send"
NOTIFICATION_PUSH = "notification.push"
NOTIFICATION_PUSH_RECEIPT_SCOPE = "notification:push"

# Única classe de trabalho de pedido que pode ser cancelada quando o titular
# pede exclusão: entregas pessoais ainda não iniciadas. Todo outro topic ligado
# ao pedido é obrigação operacional por padrão (fiscal, pagamento, logística,
# lifecycle, fidelidade etc.) e deve continuar com o payload já anonimizado.
# A lista fechada evita que um topic novo seja cancelado por acidente.
PERSONAL_ORDER_DELIVERY_TOPICS = frozenset({NOTIFICATION_SEND, NOTIFICATION_PUSH})
STOCK_ALERT_DELIVER = "stock_alert.deliver"
# A reserva venceu: a vitrine relê o SKU no prazo (services/shelf_recheck.py, #2785).
STOCK_SHELF_RECHECK = "stock.shelf_recheck"
# O cliente que o ManyChat não confirmou tenta de novo, fora do envio (services/manychat_retry.py).
MANYCHAT_CONTACT_RETRY = "manychat.contact_retry"
STOCK_ALERT_DELIVERY_RECEIPT_SCOPE = "stock_alert:delivery"

# Receipts permanentes para a identidade de entrega. O envio original e os
# reenvios vivem em scopes distintos: o primeiro nunca volta a nascer depois de
# concluído; cada gesto explícito de reenvio ganha a própria chave sufixada.
NOTIFICATION_ORIGINAL_RECEIPT_SCOPE = "notification:original"
NOTIFICATION_RESEND_RECEIPT_SCOPE = "notification:resend"

CHECKOUT_CONVENIENCE = "checkout.convenience"

# Fulfillment
FULFILLMENT_CREATE = "fulfillment.create"
FULFILLMENT_UPDATE = "fulfillment.update"
# Rede de segurança: auto-conclui um pedido em entrega após ETA + folga, se nem
# o cliente ("Recebi") nem o operador ("Marcar entregue") fecharem o loop.
DELIVERY_AUTO_COMPLETE = "delivery.auto_complete"
# Desfazer de Entregar/Despachar: o toque do Gestor/Saída grava só o pedido de
# saída; esta directive grava a transição quando a janela vence
# (``services/order_undo.py``).
ORDER_HANDOFF_COMMIT = "order.handoff_commit"

# Courier (logística externa — Machine)
# Despacho da corrida ao marcar "pronto" (retry/idempotência via Directive) e
# heartbeat de polling do status (fallback do webhook, auto-reagendável).
COURIER_DISPATCH = "courier.dispatch"
COURIER_CANCEL = "courier.cancel"
COURIER_SYNC = "courier.sync"

# Confirmation
CONFIRMATION_TIMEOUT = "confirmation.timeout"
ORDER_STALE_NEW_ALERT = "order.stale_new_alert"

# Piloto automático de staging (nunca em produção — ver SHOPMAN_E012)
# Dá o próximo passo do operador num pedido de staging, para o testador ver a
# cascata inteira sem ninguém no backstage.
STAGING_AUTOPILOT = "staging.autopilot"

# Payment
PAYMENT_TIMEOUT = "payment.timeout"
PAYMENT_REFUND = "payment.refund"  # retry assíncrono de estorno com backoff
# Cartão autorizado esperando aceite: avisa antes de a autorização vencer no
# Stripe e, se vencer, cancela o pedido sem cobrança (services/card_authorization).
CARD_AUTHORIZATION_WATCH = "payment.card_authorization_watch"

# Production
# Heartbeat auto-reagendável: varre WOs started além da janela e planned
# esquecidas, criando OperatorAlerts sem depender de tela aberta.
PRODUCTION_LATE_CHECK = "production.late_check"
# O aviso do lote curto é comando confiável: fila e retentativa (``announce_short_lot``, #5649).
PRODUCTION_SHORT_LOT = "production.short_lot"
# A fornada que a sacola esperava ficou pronta: o aviso tem prazo, então tem fila,
# nova tentativa e registro (``handlers/_stock_receivers.CartArrivalNoticeHandler``).
CART_ARRIVAL_NOTICE = "stock.cart_arrival_notice"

# Cozinha
# Despertador de um ticket: quando ele estoura a meta da estação e ainda está
# nela, a gerente recebe o atraso no bolso (``services/kds_alerts.py``).
KDS_TICKET_LATE = "kds.ticket_late"

# Preorder (encomenda com data futura)
# O trabalho físico (KDS/baixa) de um pedido para data futura só dispara NA
# data — esta directive é o despertador (available_at = meia-noite da data).
PREORDER_ACTIVATE = "preorder.activate"

# Estoque: insumo do item feito na hora (ADR-040)
# A venda baixa o insumo da ficha marcada ``made_to_order`` (uma vez por pedido,
# recibo permanente); o cancelamento acerta: o não preparado volta (RETURN), o
# preparado vira perda (WASTE). ``services/made_to_order.py``.
STOCK_CONSUME_MADE_TO_ORDER = "stock.consume_made_to_order"
STOCK_SETTLE_MADE_TO_ORDER_CANCELLATION = "stock.settle_made_to_order_cancellation"


# Fiscal
FISCAL_EMIT_NFCE = "fiscal.emit_nfce"
FISCAL_CANCEL_NFCE = "fiscal.cancel_nfce"
# A NFC-e em contingência ainda sem autorização da SEFAZ: conferida pela mesma ref
# até efetivar, com aviso no corte do dia (``services/fiscal_contingency.py``).
FISCAL_CONFIRM_CONTINGENCY = "fiscal.confirm_contingency"

# Accounting
ACCOUNTING_CREATE_PAYABLE = "accounting.create_payable"

# Loyalty
LOYALTY_EARN = "loyalty.earn"
LOYALTY_REDEEM = "loyalty.redeem"
LOYALTY_REVOKE = "loyalty.revoke"
LOYALTY_RESTORE = "loyalty.restore"

# Returns
RETURN_PROCESS = "return.process"

# Catalog projection
CATALOG_PROJECT_SKU = "catalog.project_sku"

# iFood status callback (push internal lifecycle → iFood order actions)
IFOOD_STATUS_CALLBACK = "ifood.status_callback"
IFOOD_HANDSHAKE_RESPONSE = "ifood.handshake_response"

# iFood Merchant (loja aberta): o Shopman grava no iFood o horário semanal e as
# interrupções do calendário (MERCHANT_SYNC, uma viva por vez), e cria/apaga a
# pausa pedida pelo gestor (MERCHANT_INTERRUPTION, uma por interrupção e estado).
IFOOD_MERCHANT_SYNC = "ifood.merchant_sync"
IFOOD_MERCHANT_INTERRUPTION = "ifood.merchant_interruption"

# Campanha (marketing operacional)
# ANNOUNCEMENT_PUBLISH   — publica em plataforma externa (IG, Facebook, Google Business).
# ANNOUNCEMENT_NOTIFY — dispara a audiência direta (WhatsApp), uma onda por directive
#                    (o VIP-first vira duas, com available_at diferente).
ANNOUNCEMENT_PUBLISH = "announcement.publish"
ANNOUNCEMENT_NOTIFY = "announcement.notify"
# CAMPAIGN_OCCUR — a OCASIÃO agendada chegou; crie o anúncio agora.
#
# A vassoura de manutenção não dispara: ela ARMA esta directive com `available_at` no
# instante exato do início da janela. Quem dispara é `process_directives --watch`, que
# roda a cada ~2 segundos — então a latência de armar (até 5 min, na hora anterior) é
# irrelevante e a de disparar é de segundos. Uma relâmpago das 17h30 sai às 17h30.
CAMPAIGN_OCCUR = "campaign.occur"


# Incidentes (DEV-2026-066): um alerta com remédio na lista fechada ganha uma
# directive que planeja, aciona o gesto do domínio e se reagenda para conferir.
# Uma viva por alerta (dedupe ``incident.act:<alert_id>``). Docs: incidents.md.
INCIDENT_ACT = "incident.act"

# Vigia do maintenance_worker (DEV-2026-265): perpétuo, roda no process_directives de
# 5 em 5 min e avisa quando o maintenance_worker passa do limite sem ciclo. Armado pelo
# ``check_stopped_flows``; uma viva por vez (``services/flow_watch.py``).
FLOW_WATCH_MAINTENANCE_WORKER = "flow_watch.maintenance_worker"

# ── Queue helper ──


def queue(topic, order, **extra):
    """
    Create a Directive for async processing.

    Always includes order_ref and channel_ref. Extra kwargs are
    merged into the payload.

    Usage:
        from shopman.shop import directives
        directives.queue("notification.send", order, template="order_accepted")
    """
    payload = {"order_ref": order.ref}
    if order.channel_ref:
        payload["channel_ref"] = order.channel_ref
    payload.update(extra)
    return Directive.objects.create(topic=topic, payload=payload)


#: A marca, no payload, da directive que só o ``directive-worker`` executa.
WORKER_ONLY = "worker_only"
#: Tópico que chama o emissor da nota: é sempre do worker, com ou sem a marca. Vale também para
#: a nota reprocessada e para a atrasada que o Core puxa de carona no despacho de outra.
WORKER_ONLY_TOPICS = frozenset({FISCAL_EMIT_NFCE, FISCAL_CANCEL_NFCE, FISCAL_CONFIRM_CONTINGENCY})
#: Com que nome o despacho do Core, no processo que cria a directive, chama o handler.
_INLINE_ACTOR = "signal_dispatch"
#: Quanto a hora da directive marcada fica à frente. Só poupa a ida e volta de
#: :func:`return_to_worker` quando a transação é curta; quem garante é a marca.
_WORKER_ONLY_DELAY = timedelta(seconds=3)


def _for_the_worker(kwargs: dict) -> None:
    kwargs["payload"] = {**kwargs["payload"], WORKER_ONLY: True}
    kwargs.setdefault("available_at", timezone.now() + _WORKER_ONLY_DELAY)


def return_to_worker(message, ctx) -> bool:
    """Devolve à fila a directive do worker (marca ou tópico) que o despacho do Core ia rodar no request.

    Vale para todo handler (``fact_context`` a chama antes de ``handle``) e não olha o
    relógio: a transação que cria a directive pode durar mais que a hora dela. A tentativa
    devolvida não conta, e o desfecho do despacho é descartado porque a ficha mudou
    (``orderman.claims.save_if_claimed``).
    """
    payload = getattr(message, "payload", None)
    marked = isinstance(payload, dict) and payload.get(WORKER_ONLY)
    if (ctx or {}).get("actor") != _INLINE_ACTOR or not (marked or message.topic in WORKER_ONLY_TOPICS):
        return False
    now = timezone.now()
    Directive.objects.filter(pk=message.pk, status="running", attempts=message.attempts).update(
        status="queued", attempts=message.attempts - 1, started_at=None, available_at=now, updated_at=now,
    )
    return True


def create_deduped(topic, *, payload, dedupe_key, available_at=None):
    """Create a Directive com dedupe_key, tratando corrida como dedupe-hit.

    O check-then-create dos criadores continua como fast path (log amigável,
    zero INSERT), mas a garantia vem do UNIQUE parcial do Core: no máximo uma
    directive viva (queued/running) por (topic, dedupe_key). Sob corrida, o
    segundo INSERT viola a constraint — aqui isso vira ``None`` (dedupe-hit),
    nunca exceção.

    O ``transaction.atomic()`` interno é um savepoint: quando o caller está
    dentro de uma transação, o IntegrityError não a envenena.
    """
    from django.db import IntegrityError, transaction

    kwargs = {"topic": topic, "payload": payload, "dedupe_key": dedupe_key}
    if available_at is not None:
        kwargs["available_at"] = available_at
    try:
        with transaction.atomic():
            return Directive.objects.create(**kwargs)
    except IntegrityError:
        logger.info("directives.dedupe_hit topic=%s dedupe_key=%s", topic, dedupe_key)
        return None


def create_persistently_deduped(
    topic,
    *,
    payload,
    dedupe_key,
    receipt_scope,
    available_at=None,
    worker_only=False,
):
    """Cria uma Directive uma única vez para uma identidade durável.

    A constraint parcial de :class:`Directive` protege apenas tarefas vivas. Isso
    é correto para o contrato genérico, mas insuficiente para uma notificação:
    duas requisições podem atravessar o pré-check enquanto a primeira tarefa
    termina e criar dois envios externos. ``IdempotencyKey`` fornece a identidade
    permanente e concorrente; receipt e Directive são gravados na mesma transação,
    portanto nunca sobra claim sem tarefa quando o INSERT falha.

    Uma Directive histórica anterior ao receipt também é adotada: criamos o
    receipt apontando para ela e não recriamos o efeito. Isso mantém o rollout
    compatível com filas existentes.
    """
    from django.db import transaction
    from shopman.orderman.models import IdempotencyKey

    with transaction.atomic():
        receipt, created = IdempotencyKey.objects.get_or_create(
            scope=receipt_scope,
            key=dedupe_key,
            defaults={
                "status": "done",
                "expires_at": None,
                "response_body": {"topic": topic},
            },
        )
        if not created:
            logger.info(
                "directives.persistent_dedupe_hit topic=%s dedupe_key=%s",
                topic,
                dedupe_key,
            )
            return None

        existing = (
            Directive.objects.filter(topic=topic, dedupe_key=dedupe_key)
            .order_by("pk")
            .first()
        )
        if existing is not None:
            receipt.response_body = {"topic": topic, "directive_pk": existing.pk}
            receipt.save(update_fields=["response_body"])
            return None

        kwargs = {"topic": topic, "payload": payload, "dedupe_key": dedupe_key}
        if available_at is not None:
            kwargs["available_at"] = available_at
        if worker_only:
            _for_the_worker(kwargs)
        directive = Directive.objects.create(**kwargs)
        receipt.response_body = {"topic": topic, "directive_pk": directive.pk}
        receipt.save(update_fields=["response_body"])
        return directive
