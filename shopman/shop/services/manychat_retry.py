"""O cliente marcado como pendente no ManyChat volta a tentar o WhatsApp (DEV-2026-1712).

Quando o ManyChat não confirma o contato, o Guestman marca o cliente e não tenta de novo:
a marca protege a exclusão da conta. Sozinha, ela deixava o cliente sem WhatsApp para
sempre, até por uma queda passageira do provedor.

O envio não espera por isto. O aviso que não achou contato segue para o próximo canal na
hora e agenda uma tentativa para depois, na fila (Directive ``manychat.contact_retry``).
Achou o contato: o aviso seguinte já sai pelo WhatsApp. Não achou: a marca continua, e só
outro aviso, em outro dia, tenta de novo.
"""

from __future__ import annotations

import logging
from datetime import timedelta

from django.utils import timezone

logger = logging.getLogger(__name__)

#: Folga até a tentativa. Tira a consulta do pedido em curso e deixa terminar uma busca do
#: mesmo cliente que ainda esteja no ar (cada chamada ao provedor espera até 10 segundos).
RETRY_DELAY = timedelta(minutes=2)


def schedule(phone: str) -> None:
    """Agenda uma tentativa para o cliente marcado deste telefone, no máximo uma por dia."""
    from shopman.guestman.services import customer as customer_service
    from shopman.orderman.models import Directive

    from shopman.shop.directives import MANYCHAT_CONTACT_RETRY, create_deduped
    from shopman.shop.services import business_calendar, manychat_erasure

    customer = customer_service.get_by_phone(phone)
    if customer is None or not manychat_erasure.resolution_pending(customer):
        return
    run_at = timezone.now() + RETRY_DELAY
    day_start = timezone.localtime(run_at, business_calendar.shop_timezone()).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    dedupe_key = f"{MANYCHAT_CONTACT_RETRY}:{customer.ref}"
    # O dia, no fuso da loja, é o da tentativa e não o do aviso: vale a hora em que a anterior rodou de fato.
    # A que ainda está na fila é barrada pela trava do banco (uma viva por chave).
    if Directive.objects.filter(
        topic=MANYCHAT_CONTACT_RETRY, dedupe_key=dedupe_key, started_at__gte=day_start
    ).exists():
        return
    create_deduped(
        MANYCHAT_CONTACT_RETRY,
        payload={"customer_ref": customer.ref},
        dedupe_key=dedupe_key,
        available_at=run_at,
    )


def retry(customer_ref: str) -> str:
    """Confere a marca no provedor e, se ele confirma que não há contato, tenta criar de novo.

    Devolve ``clear`` (nada a fazer), ``linked``, ``refused`` (a marca voltou) ou
    ``uncertain`` (o provedor não respondeu; a marca fica).
    """
    from shopman.guestman.contrib.manychat.resolver import ManychatSubscriberResolver
    from shopman.guestman.models import Customer

    from shopman.shop.services import manychat_erasure

    customer = Customer.objects.filter(ref=customer_ref, is_active=True).first()
    if customer is None or (customer.metadata or {}).get(manychat_erasure.ERASURE_PENDING_KEY):
        return "clear"
    outcome = ManychatSubscriberResolver.reconcile_pending(customer.pk)
    if outcome == "absent":
        linked = ManychatSubscriberResolver.resolve_active_customer(customer.phone)
        outcome = "refused" if linked is None else "linked"
    logger.info("manychat_retry outcome=%s customer=%s", outcome, customer_ref)
    return outcome
