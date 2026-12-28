"""KDS adapter — wraps KDSInstance/KDSTicket CRUD with lazy imports.

Keeps shop/ free of direct shopman.backstage imports.
"""
from __future__ import annotations

from typing import Any


def get_active_prep_instances() -> list[Any]:
    """Active KDS instances excluding expedition (prep + picking stations)."""
    from shopman.backstage.models import KDSInstance

    return list(
        KDSInstance.objects.filter(is_active=True)
        .exclude(type="expedition")
        .prefetch_related("collections")
    )


def has_prep_instances() -> bool:
    """A loja usa a Cozinha: há estação de preparo ou separação cadastrada, ativa ou não."""
    from shopman.backstage.models import KDSInstance

    return KDSInstance.objects.exclude(type="expedition").exists()


def ticket_exists_for_order(order) -> bool:
    """A Cozinha tem, ou teve, trabalho deste pedido. O ticket cancelado não conta:
    é o comprovante do que ela deixou de fazer, e ninguém dá Pronto nele."""
    from shopman.backstage.models import KDSTicket

    return KDSTicket.objects.filter(session_key=order.session_key).exclude(status="cancelled").exists()


def fired_line_ids_for_session(session_key: str) -> set[str]:
    """Line ids already on a live (non-cancelled) ticket for this session_key.

    The durable fire-ledger: survives commit (tickets are keyed by session_key,
    not the Order). A cancelled line is absent — so it may re-fire (reprint).
    """
    from shopman.backstage.models import KDSTicket

    fired: set[str] = set()
    rows = (
        KDSTicket.objects.filter(session_key=session_key)
        .exclude(status="cancelled")
        .values_list("items", flat=True)
    )
    for items in rows:
        for item in items or []:
            line_id = item.get("line_id")
            if line_id:
                fired.add(line_id)
    return fired | inherited_fired_line_ids(session_key)


#: Linhas que já estão na cozinha num ticket de OUTRA sessão e passaram para esta.
#: Hoje só a venda feita sem conexão grava (``pos_offline_sale``): a comanda mudada
#: em outro dispositivo fecha só o que foi cobrado, e o resto segue numa comanda
#: nova; a linha já enviada não pode voltar à cozinha por ter trocado de sessão.
KDS_INHERITED_KEY = "kds_inherited_lines"


def inherited_fired_line_ids(session_key: str) -> set[str]:
    from shopman.orderman.models import Session

    data = Session.objects.filter(session_key=session_key).values_list("data", flat=True).first() or {}
    return {str(line_id) for line_id in (data.get(KDS_INHERITED_KEY) or []) if line_id}


def create_ticket(session_key: str, kds_instance, items: list) -> Any:
    from shopman.backstage.models import KDSTicket

    return KDSTicket.objects.create(
        session_key=session_key, kds_instance=kds_instance, items=items,
    )


def carry_lines_to_session(*, from_session_key: str, to_session_key: str, line_map: dict[str, str]) -> dict:
    """A linha que mudou de comanda leva junto o que a cozinha já tem dela.

    ``line_map`` é ``{line_id na origem: line_id no destino}`` (o kernel dá
    identidade nova à linha movida). Cada ticket VIVO da origem com linha movida:

    - se só tem linhas movidas, passa inteiro para o destino (mesmo ticket, mesmo
      estado, mesmo papel impresso): só troca a chave e os ``line_id``;
    - se tem linhas que ficam, divide: a origem fica com as suas e o destino
      ganha um ticket com as movidas, no MESMO estado, estação e hora do envio.
      O ticket do destino nasce por ``bulk_create`` de propósito: não é pedido
      novo, é o mesmo prato mudando de mesa, então não reimprime a Via Cozinha
      nem apita "pedido novo" na estação (os dois só reagem a ``post_save``); a
      tela recebe o evento de atualização, como o do ticket que encolheu, e o
      card diz de que comanda o prato veio (``known_ref``), com o aviso de
      mudança, até a estação dar Visto.

    O ticket cancelado fica na origem: é comprovante de um fato que já foi.
    Pré-condição: o chamador segura o lock das duas sessões (ordem global
    ``source -> ticket``). Devolve ``{"moved": n, "split": n}``.
    """
    from django.db import transaction

    from shopman.backstage.models import KDSTicket

    line_map = {str(old): str(new) for old, new in (line_map or {}).items() if old and new}
    if not line_map:
        return {"moved": 0, "split": 0}

    def relabel(item: dict) -> dict:
        return {**item, "line_id": line_map[str(item.get("line_id"))]}

    moved = split = 0
    twins: list = []
    with transaction.atomic():
        tickets = (
            KDSTicket.objects.select_for_update()
            .filter(session_key=from_session_key)
            .exclude(status="cancelled")
            .order_by("pk")
        )
        for ticket in tickets:
            items = ticket.items or []
            going = [it for it in items if str(it.get("line_id")) in line_map]
            if not going:
                continue
            staying = [it for it in items if str(it.get("line_id")) not in line_map]
            if not staying:
                ticket.session_key = to_session_key
                ticket.items = [relabel(it) for it in items]
                ticket.save(update_fields=["session_key", "items"])
                moved += 1
                continue
            ticket.items = staying
            ticket.save(update_fields=["items"])
            twin = KDSTicket(
                session_key=to_session_key,
                kds_instance_id=ticket.kds_instance_id,
                items=[relabel(it) for it in going],
                status=ticket.status,
                completed_at=ticket.completed_at,
                completed_by=ticket.completed_by,
                completed_via=ticket.completed_via,
                seen_at=ticket.seen_at,
                seen_by=ticket.seen_by,
                # O nome com que a cozinha conhece o prato: o card do destino diz
                # "Era a comanda <origem>" até alguém dar Visto (dono, 10/10/2026).
                known_ref=ticket.known_ref,
                known_notes=ticket.known_notes,
            )
            (twin,) = KDSTicket.objects.bulk_create([twin])
            # ``auto_now_add`` sobrescreve no insert: a hora do envio é a da origem.
            KDSTicket.objects.filter(pk=twin.pk).update(created_at=ticket.created_at)
            twin.created_at = ticket.created_at
            twins.append(twin)
            split += 1

    if twins:
        from shopman.shop.handlers._sse_emitters import emit_kds_change

        for twin in twins:
            emit_kds_change(twin)  # o emissor já adia a publicação para o commit
    return {"moved": moved, "split": split}


def unfire_session_lines(
    session_key: str,
    line_ids: list[str],
    fractions: dict[str, Any] | None = None,
) -> dict:
    """Un-fire specific lines for a session: remove them from their live tickets.

    Precondition: the caller holds the source Session/Order row lock.  KDS
    writers use one global order, ``source -> ticket``, to avoid deadlocks with
    POS tab commands.

    A ticket loses only the targeted line items; when that empties the ticket it
    is cancelled (status="cancelled"), otherwise the surviving courses keep their
    prep progress. The model save re-emits the KDS SSE event either way. Removing
    a line drops it from the fire-ledger, so it may be fired again (reprint =
    un-fire + fire). Returns ``{"cancelled": n, "trimmed": n}``.

    ``fractions`` (opcional, ``{line_id: fração}`` com 0 < fração < 1): a conta
    DIMINUIU uma linha que já está na cozinha (decisão do dono, 10/10/2026: diminuir
    cancela só a diferença). A linha fica no ticket vivo com o que sobra, e o
    comprovante cancelado leva só a diferença (a mesma fração de cada item da linha,
    o que cobre o combo). A linha continua no ledger: segue enviada.
    """
    from decimal import Decimal

    from django.db import transaction
    from django.utils import timezone

    from shopman.backstage.models import KDSTicket
    from shopman.shop.services.order_helpers import json_quantity

    targets = {str(lid) for lid in (line_ids or []) if str(lid)}
    partial: dict[str, Decimal] = {}
    for line_id, fraction in (fractions or {}).items():
        value = Decimal(str(fraction))
        if str(line_id) in targets and Decimal(0) < value < Decimal(1):
            partial[str(line_id)] = value
    cancelled = trimmed = 0
    if not targets:
        return {"cancelled": 0, "trimmed": 0}

    with transaction.atomic():
        tickets = (
            KDSTicket.objects.select_for_update()
            .filter(session_key=session_key)
            .exclude(status="cancelled")
        )
        for ticket in tickets:
            items = ticket.items or []
            removed = []
            kept = []
            for it in items:
                line_id = it.get("line_id")
                if line_id not in targets:
                    kept.append(it)
                    continue
                fraction = partial.get(line_id)
                if fraction is None:
                    removed.append(it)
                    continue
                qty = Decimal(str(it.get("qty") or 0))
                gone = qty * fraction
                # `partial_cancel`: o comprovante é de uma DIFERENÇA, pedida pelo balcão;
                # a linha segue viva no outro ticket (o selo do PDV não vira "Cancelado").
                removed.append({**it, "qty": json_quantity(gone), "partial_cancel": True})
                kept.append({**it, "qty": json_quantity(qty - gone)})
            if not removed:
                continue
            cancelled_at = timezone.now()
            if kept:
                # Não apague o fato operacional. Antes, um cancelamento parcial
                # apenas sumia do JSON do ticket vivo: o KDS não tinha card,
                # alerta nem gesto de ciência e deixava marcar Pronto no restante em
                # silêncio. O comprovante cancelado preserva somente os itens
                # retirados e usa o fluxo canônico de "Recebi o cancelamento" do board.
                ticket.items = kept
                ticket.save(update_fields=["items"])
                KDSTicket.objects.create(
                    session_key=session_key,
                    kds_instance=ticket.kds_instance,
                    items=removed,
                    status="cancelled",
                    cancelled_at=cancelled_at,
                )
                trimmed += 1
            else:
                ticket.status = "cancelled"
                ticket.cancelled_at = cancelled_at
                ticket.save(update_fields=["status", "cancelled_at"])
                cancelled += 1
    return {"cancelled": cancelled, "trimmed": trimmed}


def scrub_customer_notes(session_keys, order_refs=()) -> int:
    """Tira o texto do cliente dos tickets e das Vias Cozinha destas vendas.

    É a parte da Cozinha na exclusão da conta: o ticket leva uma cópia da observação de
    cada item, das notas do pedido e do nome da comanda (o número dela e o do pedido ficam),
    e a Via Cozinha congela o ticket (documento e bytes do papel). O que foi preparado, quando
    e por quem fica. ``update`` de propósito: não é mudança de pedido, não avisa estação nem
    reimprime. Devolve quantos registros mudaram.
    """
    from shopman.backstage.models import KDSTicket, PrintJob
    from shopman.shop.services.pos import is_numeric_tab_ref

    keys = [str(key) for key in session_keys if key]
    if not keys:
        return 0

    def clean(items):
        return [{**item, "notes": ""} if isinstance(item, dict) and item.get("notes") else item for item in items or []]

    changed = 0
    tickets = KDSTicket.objects.filter(session_key__in=keys)
    for pk, items, known_ref, known_notes in tickets.values_list("pk", "items", "known_ref", "known_notes"):
        cleaned = clean(items)
        kept_ref = known_ref if known_ref in order_refs or is_numeric_tab_ref(known_ref) else ""
        # Em branco, igual ao pedido depois da limpeza: a estação não anuncia nota mudada.
        kept_notes = dict.fromkeys(known_notes, "") if isinstance(known_notes, dict) else known_notes
        if (cleaned, kept_ref, kept_notes) != (items, known_ref, known_notes):
            KDSTicket.objects.filter(pk=pk).update(items=cleaned, known_ref=kept_ref, known_notes=kept_notes)
            changed += 1

    jobs = PrintJob.objects.filter(kind=PrintJob.Kind.KITCHEN_TICKET, document__session_key__in=keys)
    # Papel que ainda não saiu não sai mais: o pedido já terminou e os bytes vão embora.
    jobs.filter(status=PrintJob.Status.QUEUED).update(status=PrintJob.Status.CANCELLED)
    for pk, document in jobs.exclude(payload_size=0).values_list("pk", "document"):
        PrintJob.objects.filter(pk=pk).update(
            document={**document, "items": clean(document.get("items"))}, payload=b"", payload_size=0,
        )
        changed += 1
    return changed


def cancel_open_tickets(order) -> int:
    """Cancel all open tickets for order. Returns count cancelled."""
    return cancel_open_tickets_for_session(order.session_key)


def cancel_open_tickets_for_session(session_key: str) -> int:
    """Cancel open tickets after the caller locked their Session/Order source."""
    from django.db import transaction
    from django.utils import timezone

    from shopman.backstage.models import KDSTicket

    with transaction.atomic():
        tickets = list(
            KDSTicket.objects
            .select_for_update()
            .filter(session_key=session_key, status__in=["pending", "in_progress"])
        )
        cancelled_at = timezone.now()
        for ticket in tickets:
            ticket.status = "cancelled"
            ticket.cancelled_at = cancelled_at
            ticket.save(update_fields=["status", "cancelled_at"])
        return len(tickets)


def complete_open_tickets_for_session(session_key: str, *, actor: str, via: str) -> int:
    """Conclui os tickets abertos, depois de o chamador travar a origem.

    Salva um a um (não ``update``): o ``post_save`` é o que avisa as telas por
    SSE e o que o balcão usa para tirar o selo "Na cozinha".
    """
    from django.db import transaction
    from django.utils import timezone

    from shopman.backstage.models import KDSTicket

    with transaction.atomic():
        tickets = list(
            KDSTicket.objects
            .select_for_update()
            .filter(session_key=session_key, status__in=["pending", "in_progress"])
        )
        completed_at = timezone.now()
        for ticket in tickets:
            ticket.status = "done"
            ticket.completed_at = completed_at
            ticket.completed_by = str(actor or "")[:150]
            ticket.completed_via = via
            ticket.save(update_fields=["status", "completed_at", "completed_by", "completed_via"])
        return len(tickets)


def reopen_done_tickets(session_key: str, ticket_ids, *, actor: str) -> list[int]:
    """Volta ao preparo os tickets concluídos indicados (desfazer do pronto automático).

    O chamador já travou a origem. Salva um a um, pelo mesmo motivo de
    ``complete_open_tickets_for_session``: o ``post_save`` avisa as telas.
    """
    from django.db import transaction

    from shopman.backstage.models import KDSTicket

    reopened = []
    with transaction.atomic():
        for ticket in KDSTicket.objects.select_for_update().filter(
            pk__in=list(ticket_ids or []), session_key=session_key, status="done",
        ):
            # O Pronto desfeito fica guardado no ticket (``KDSTicket.reopenings``).
            ticket.save(update_fields=ticket.undo_completion(actor=actor))
            reopened.append(ticket.pk)
    return reopened


def stations_holding(session_key: str) -> list[str]:
    """As estações (``ref``) que têm ticket desta venda: são as telas que mostram o pedido."""
    from shopman.backstage.models import KDSTicket

    if not session_key:
        return []
    return sorted(
        set(
            KDSTicket.objects.filter(session_key=session_key)
            .exclude(kds_instance__type="expedition")
            .values_list("kds_instance__ref", flat=True)
        )
    )


def get_tickets(order):
    from shopman.backstage.models import KDSTicket

    return KDSTicket.objects.filter(session_key=order.session_key)


def get_ticket_statuses(session_keys) -> list[tuple[str, str]]:
    """[(session_key, status)] dos tickets destas vendas (comanda ou pedido)."""
    from shopman.backstage.models import KDSTicket

    return list(KDSTicket.objects.filter(session_key__in=list(session_keys)).values_list("session_key", "status"))


def get_ticket_model():
    """Return KDSTicket model for signal wiring without direct surface imports."""
    from shopman.backstage.models import KDSTicket

    return KDSTicket


def active_ticket_count(kds_instance_id) -> int:
    from shopman.backstage.models import KDSTicket

    return KDSTicket.objects.filter(
        kds_instance_id=kds_instance_id,
        status__in=["pending", "in_progress"],
    ).count()


def get_ticket(ticket_pk) -> Any:
    """O ticket com a estação, ou ``None`` (avisos da Cozinha, ``kds_alerts``)."""
    from shopman.backstage.models import KDSTicket

    return KDSTicket.objects.select_related("kds_instance").filter(pk=ticket_pk).first()


def get_instance(instance_pk) -> Any:
    from shopman.backstage.models import KDSInstance

    return KDSInstance.objects.filter(pk=instance_pk).first()


def instances_followed_by(user_id: int) -> list[Any]:
    """Estações que guardam este operador entre quem as leva no bolso."""
    from shopman.backstage.models import KDSInstance

    key = str(int(user_id))
    return [
        instance
        for instance in KDSInstance.objects.filter(is_active=True).exclude(type="expedition")
        if key in ((instance.config or {}).get("followers") or {})
    ]
