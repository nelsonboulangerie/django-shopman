from __future__ import annotations

import pytest
from shopman.orderman.models import Order

from shopman.backstage.models import KDSInstance, KDSTicket
from shopman.shop.handlers import _sse_emitters


@pytest.fixture
def kds_ticket(db):
    order = Order.objects.create(ref="KDS-SSE-ORD", channel_ref="web", session_key="sk-kds-sse-ord", status="accepted", total_q=1000)
    station = KDSInstance.objects.create(ref="prep", name="Preparo", type="prep")
    return KDSTicket.objects.create(
        session_key=order.session_key,
        kds_instance=station,
        items=[{"sku": "P1", "name": "Produto", "qty": 1}],
    )


@pytest.mark.django_db
def test_emit_kds_change_payload(monkeypatch, kds_ticket):
    calls = []
    monkeypatch.setattr(_sse_emitters, "_emit_backstage", lambda *args, **kwargs: calls.append((args, kwargs)))

    _sse_emitters.emit_kds_change(kds_ticket, event_type="backstage-kds-created")

    args, kwargs = calls[0]
    assert args[0] == "kds"
    assert args[1] == "backstage-kds-created"
    assert args[2]["ticket_ref"] == f"KDS-{kds_ticket.pk}"
    assert args[2]["kds_instance_ref"] == "prep"
    assert args[2]["order_ref"] == "KDS-SSE-ORD"
    assert kwargs["scope"] == "prep"


def _kds_events(monkeypatch) -> list[str]:
    """Os eventos do canal da COZINHA: cada um vira uma releitura em toda tela da estação."""
    calls: list[str] = []
    monkeypatch.setattr(
        _sse_emitters,
        "_emit_backstage",
        lambda kind, event_type, payload, **kwargs: calls.append(event_type) if kind == "kds" else None,
    )
    return calls


@pytest.mark.django_db
def test_kds_ticket_created_emits_one_event(monkeypatch):
    # Um fato, um evento (#5263): "created" e "update" juntos eram duas releituras.
    calls = _kds_events(monkeypatch)
    order = Order.objects.create(ref="KDS-SSE-NEW", channel_ref="web", session_key="sk-kds-sse-new", status="accepted", total_q=1000)
    station = KDSInstance.objects.create(ref="prep-new", name="Preparo", type="prep")

    KDSTicket.objects.create(session_key=order.session_key, kds_instance=station, items=[])

    assert calls == ["backstage-kds-created"]


@pytest.mark.django_db
def test_kds_ticket_status_change_emits_one_event(monkeypatch, kds_ticket):
    calls = _kds_events(monkeypatch)

    kds_ticket.status = "in_progress"
    kds_ticket.save(update_fields=["status"])

    assert calls == ["backstage-kds-status-changed"]


@pytest.mark.django_db
def test_cancel_tickets_emits_kds_status_update(monkeypatch, kds_ticket):
    calls = _kds_events(monkeypatch)

    from shopman.shop.services.kds import cancel_tickets

    order = Order.objects.get(session_key=kds_ticket.session_key)
    count = cancel_tickets(order)
    kds_ticket.refresh_from_db()

    assert count == 1
    assert kds_ticket.status == "cancelled"
    assert kds_ticket.cancelled_at is not None
    assert calls == ["backstage-kds-status-changed"]


@pytest.mark.django_db
def test_kds_ticket_save_without_written_change_emits_nothing(monkeypatch, kds_ticket):
    # O que mudou só em memória e a gravação não escreveu não é fato (achado do revisor no #5367).
    calls = _kds_events(monkeypatch)

    kds_ticket.items = [{"sku": "P1", "qty": 99}]
    kds_ticket.save(update_fields=["status"])

    assert calls == []


@pytest.mark.django_db
def test_kds_ticket_items_change_emits_update(monkeypatch, kds_ticket):
    # Só o canal da COZINHA: o mesmo fato também é anunciado ao balcão (canal
    # `tabs`, sinal mínimo, ver test_pos_kitchen_status), e este teste é sobre o
    # que a cozinha recebe.
    calls = []
    monkeypatch.setattr(
        _sse_emitters,
        "_emit_backstage",
        lambda kind, event_type, payload, **kwargs: calls.append(event_type) if kind == "kds" else None,
    )

    kds_ticket.items = [{"sku": "P1", "name": "Produto", "qty": 2}]
    kds_ticket.save(update_fields=["items"])

    assert calls == ["backstage-kds-update"]


@pytest.mark.django_db
def test_kds_multi_instance_scopes_events_per_station(monkeypatch):
    """Two stations emitting concurrently must scope to their own ref — no cross-talk."""
    captured: list[tuple[str, str]] = []

    def fake_emit(kind, event_type, payload, *, scope=None):
        if kind != "kds":  # o aviso ao balcão não carrega estação (nem deve)
            return
        captured.append((scope or "main", payload["kds_instance_ref"]))

    monkeypatch.setattr(_sse_emitters, "_emit_backstage", fake_emit)

    prep = KDSInstance.objects.create(ref="prep-multi", name="Preparo", type="prep")
    saida = KDSInstance.objects.create(ref="saida-multi", name="Saída", type="expedition")
    order_a = Order.objects.create(ref="MULTI-A", channel_ref="web", session_key="sk-multi-a", status="accepted", total_q=100)
    order_b = Order.objects.create(ref="MULTI-B", channel_ref="web", session_key="sk-multi-b", status="accepted", total_q=100)

    KDSTicket.objects.create(session_key=order_a.session_key, kds_instance=prep, items=[])
    KDSTicket.objects.create(session_key=order_b.session_key, kds_instance=saida, items=[])

    prep_scopes = {scope for scope, _ in captured if scope == "prep-multi"}
    exp_scopes = {scope for scope, _ in captured if scope == "saida-multi"}
    assert prep_scopes == {"prep-multi"}
    assert exp_scopes == {"saida-multi"}

    # Each station's payload only references its own ref
    prep_refs = {ref for scope, ref in captured if scope == "prep-multi"}
    exp_refs = {ref for scope, ref in captured if scope == "saida-multi"}
    assert prep_refs == {"prep-multi"}
    assert exp_refs == {"saida-multi"}
