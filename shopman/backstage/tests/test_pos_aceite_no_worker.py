"""A venda responde ao operador e o aceite do balcão corre no worker (#6328, DEV-2026-1978).

Na queda, no worker parado, na cozinha que dá Pronto antes e no cancelamento antes do worker,
nada se perde nem acontece duas vezes; e a nota é do worker, antes do aceite.
"""

from __future__ import annotations

import json
from contextlib import nullcontext
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from shopman.cashman.models import Entry
from shopman.offerman.models import Collection, CollectionItem, Product
from shopman.orderman import dispatch, registry
from shopman.orderman.management.commands import process_directives
from shopman.orderman.models import Directive, Order, Session
from shopman.stockman import stock
from shopman.stockman.models import Move, Quant

from shopman.backstage.models import KDSInstance, KDSTicket, OperatorAlert
from shopman.backstage.tests.test_pos_fechar_venda_consultas import CLOSE_URL, balcao  # noqa: F401
from shopman.backstage.tests.test_pos_mixed_change_fiscal_integration import StubFiscalBackend
from shopman.shop import fact_context, lifecycle
from shopman.shop.fiscal import fiscal_pool
from shopman.shop.handlers.fiscal import NFCeEmitHandler
from shopman.shop.handlers.returns import ReturnService
from shopman.shop.services import kds, pos_sale_recovery
from shopman.shop.services import pos as pos_service
from shopman.shop.services.pos_intent import POS_SALE_INTENT_VERSION, pos_session_revision

pytestmark = pytest.mark.django_db

PHASE = "order.lifecycle_phase"
NOTE = "fiscal.emit_nfce"
PRECO = {"SP": 800, "CRO": 1200}

#: Eram 396 com o aceite dentro do fechamento; conta também os savepoints do teste.
CONSULTAS_NO_MAXIMO = 340


@pytest.fixture
def loja(balcao):  # noqa: F811
    cafes = Collection.objects.create(ref="cafes", name="Cafés")
    CollectionItem.objects.create(collection=cafes, product=Product.objects.get(sku="SP"), is_primary=True)
    KDSInstance.objects.get(ref="cafes").collections.add(cafes)
    return balcao


def comanda(tab: str, *, request_id: str, pronto: bool = False, skus: tuple = ("SP", "CRO")) -> dict:
    """A comanda com ``skus`` (um café e um pão), em dinheiro; devolve o corpo do fechamento."""
    session = pos_service.open_pos_tab(channel_ref="pdv", tab_ref=tab, actor="pos:marina", operator_username="marina")
    key = session.session_key
    payload = {
        "items": [{"line_id": f"{tab}-{sku}", "sku": sku, "name": sku, "qty": 1, "unit_price_q": PRECO[sku]} for sku in skus],
        "fulfillment_type": "pickup", "payment_method": "cash", "payment_collection": "terminal",
        "tab_ref": tab, "tab_session_key": key,
    }
    pos_service.save_pos_tab(channel_ref="pdv", payload=dict(payload), actor="pos:marina", operator_username="marina")
    if pronto:
        pos_service.fire_pos_tab(channel_ref="pdv", session_key=key, actor="pos:marina", operator_username="marina")
        for ticket in KDSTicket.objects.filter(session_key=key):
            kds.complete_ticket(ticket, actor="kds:cafes")
    return {
        **payload, "intent_version": POS_SALE_INTENT_VERSION, "client_request_id": request_id,
        "expected_total_q": sum(PRECO[sku] for sku in skus), "expected_revision": pos_session_revision(Session.objects.get(session_key=key)),
    }


@pytest.fixture
def vende(loja, django_capture_on_commit_callbacks):
    """Fecha a comanda. ``pronto``: a cozinha já entregou o café antes."""

    def sell(*, pronto: bool = False, request_id: str = "aceite-1") -> tuple[Order, list[str]]:
        body = comanda("77", request_id=request_id, pronto=pronto)
        with CaptureQueriesContext(connection) as ctx, django_capture_on_commit_callbacks(execute=True):
            response = loja.post(CLOSE_URL, data=json.dumps(body), content_type="application/json")
        assert response.status_code == 200, response.content
        return Order.objects.get(ref=response.json()["order_ref"]), [q["sql"] for q in ctx.captured_queries]

    return sell


def run_worker(passes: int = 3) -> None:
    """O mesmo de ``pos_test_runtime``: a prova vermelho-verde leva só este arquivo ao código de antes."""
    for _ in range(passes):
        Directive.objects.filter(status="queued").exclude(topic="fiscal.emit_nfce").update(available_at=timezone.now())
        call_command("process_directives", limit=100, verbosity=0)


def _accept(order) -> Directive:
    directive = Directive.objects.filter(topic=PHASE, dedupe_key=f"lifecycle.phase:{order.ref}:on_accepted").first()
    assert directive is not None, "o aceite não foi entregue ao worker"
    return directive


def _assert_tudo_uma_vez(order, *, status: str) -> None:
    order.refresh_from_db()
    assert order.status == status
    assert Quant.objects.get(sku="CRO").quantity == 19
    assert Quant.objects.get(sku="CAFE-GRAO").quantity == 993
    assert Move.objects.filter(metadata__source="sale", metadata__order_ref=order.ref).count() == 1
    assert Entry.objects.filter(kind=Entry.Kind.SALE, order_ref=order.ref).count() == 1
    assert KDSTicket.objects.filter(session_key=order.session_key).count() == 1
    assert not Directive.objects.filter(topic=PHASE, status__in=("failed", "queued")).exists()
    assert not OperatorAlert.objects.filter(type="lifecycle_phase_stuck").exists()


def test_a_resposta_traz_a_venda_o_caixa_e_a_cozinha_e_deixa_o_aceite_na_fila(vende):
    order, sql = vende()

    assert order.status == Order.Status.ACCEPTED, "o operador esperou o aceite inteiro para ver o troco"
    assert Entry.objects.filter(kind=Entry.Kind.SALE, order_ref=order.ref).count() == 1
    ticket = KDSTicket.objects.get(session_key=order.session_key)
    assert [item["sku"] for item in ticket.items] == ["SP"]
    assert order.data["hold_ids"], "o pão vendido precisa estar reservado antes de o worker passar"
    assert _accept(order).status == "queued"

    run_worker()
    _assert_tudo_uma_vez(order, status=Order.Status.PREPARING)


def test_a_comanda_com_o_cafe_pronto_conclui_no_worker_sem_alerta(vende):
    order, sql = vende(pronto=True)
    assert len(sql) <= CONSULTAS_NO_MAXIMO, f"fechar a venda fez {len(sql)} consultas (teto {CONSULTAS_NO_MAXIMO})"

    run_worker()

    _assert_tudo_uma_vez(order, status=Order.Status.COMPLETED)
    walked = list(order.events.filter(type="status_changed").order_by("seq").values_list("payload__new_status", flat=True))
    assert walked == ["accepted", "preparing", "ready", "completed"]


def test_queda_no_meio_do_aceite_desfaz_tudo_e_a_nova_tentativa_nao_dobra(vende):
    order, _sql = vende(pronto=True)

    # O estoque já baixou quando o processo cai, no passo seguinte da mesma fase.
    with patch("shopman.shop.lifecycle._mark_preparing_after_physical_work_dispatch", side_effect=RuntimeError("caiu")):
        run_worker(passes=1)
    order.refresh_from_db()
    assert order.status == Order.Status.ACCEPTED
    assert Quant.objects.get(sku="CRO").quantity == 20, "meia fase ficou gravada: a baixa sem o andar do pedido"
    assert _accept(order).status == "queued"

    run_worker()
    _assert_tudo_uma_vez(order, status=Order.Status.COMPLETED)


def test_queda_antes_da_via_da_cozinha_o_worker_manda_a_via(vende):
    with patch("shopman.shop.services.kds.dispatch", side_effect=RuntimeError("caiu")):
        try:
            order, _sql = vende()
        except RuntimeError as exc:
            raise AssertionError("a queda na via da Cozinha derrubou a resposta da venda") from exc
    assert not KDSTicket.objects.filter(session_key=order.session_key).exists()

    run_worker()
    _assert_tudo_uma_vez(order, status=Order.Status.PREPARING)


def outra_mao(loja, mao: str, order, body) -> list:
    """Os gestos, um por transação, de quem mexe no pedido enquanto o aceite espera."""
    def pronto():
        for ticket in KDSTicket.objects.filter(session_key=order.session_key, status__in=("pending", "in_progress")):
            kds.complete_ticket(ticket, actor="kds:cafes")

    def devolver():
        items = [{"line_id": item.line_id, "qty": item.qty} for item in order.items.all()]
        assert ReturnService.initiate_return(order, items, "erro", "pos:marina").success

    return {
        "cancelar": [lambda: pos_service.cancel_recent_order(order_ref=order.ref, actor="pos:marina")],
        "reenviar": [lambda: loja.post(CLOSE_URL, data=json.dumps(body), content_type="application/json")],
        "avancar": [pronto], "devolver": [pronto, devolver],
    }[mao]


def _retrato(order) -> dict:
    order.refresh_from_db()
    return {
        "pedido": order.status,
        "estoque": {s: sum(Quant.objects.filter(sku=s).values_list("quantity", flat=True)) for s in ("CRO", "CAFE-GRAO")},
        "livre": stock.available("CRO"), "vias": list(KDSTicket.objects.order_by("pk").values_list("status", flat=True)),
        "caixa": sorted(Entry.objects.values_list("kind", "amount_q")),
        "travadas": Directive.objects.filter(topic=PHASE, status="failed").count(),
        "alertas": OperatorAlert.objects.filter(type="lifecycle_phase_stuck").count(),
    }


@pytest.mark.parametrize("skus", [("CRO",), ("SP",), ("SP", "CRO")])
@pytest.mark.parametrize("quando", ["antes", "depois"])
@pytest.mark.parametrize("mao", ["cancelar", "devolver", "avancar", "reenviar"])
def test_outra_mao_no_pedido_da_o_mesmo_do_aceite_dentro_da_venda(loja, django_capture_on_commit_callbacks, skus, quando, mao):
    """O gabarito é o aceite de antes, dentro da venda; "durante" é da prova em PostgreSQL."""
    retratos = []
    for na_venda in (True, False):
        with transaction.atomic(), (
            patch.object(lifecycle, "hand_counter_accept_to_worker", return_value=False) if na_venda else nullcontext()
        ):
            body = comanda("77", request_id="maos", skus=skus)
            with django_capture_on_commit_callbacks(execute=True):
                response = loja.post(CLOSE_URL, data=json.dumps(body), content_type="application/json")
            order = Order.objects.get(ref=response.json()["order_ref"])
            if quando == "depois":
                run_worker()
            for gesto in outra_mao(loja, mao, order, body):
                with django_capture_on_commit_callbacks(execute=True):
                    gesto()
            run_worker()
            retratos.append(_retrato(order))
            transaction.set_rollback(True)
    assert retratos[1] == retratos[0]


def test_worker_parado_a_venda_aparece_o_alerta_sai_e_a_vassoura_faz_o_aceite(vende, django_capture_on_commit_callbacks):
    from shopman.orderman import worker_heartbeat

    order, _sql = vende(pronto=True)
    assert pos_service.recent_sale_cancellable(order)
    old = timezone.now() - timedelta(minutes=20)
    Directive.objects.filter(pk=_accept(order).pk).update(available_at=old)
    Order.objects.filter(pk=order.pk).update(updated_at=old)

    with patch.object(worker_heartbeat, "last_beat", return_value=old):
        call_command("check_directive_health", verbosity=0)
    assert OperatorAlert.objects.filter(type="directive_worker_stale", resolved_at__isnull=True).exists()

    with django_capture_on_commit_callbacks(execute=True):
        call_command("sweep_stuck_orders", verbosity=0)
    order.refresh_from_db()
    assert order.status == Order.Status.COMPLETED
    assert Quant.objects.get(sku="CRO").quantity == 19
    # O worker volta e encontra a fase feita.
    run_worker()
    _assert_tudo_uma_vez(order, status=Order.Status.COMPLETED)


@pytest.fixture
def emissor(settings, monkeypatch):
    """Toda venda pede nota, e o emissor autoriza na hora; devolve os pedidos que ele recebeu."""
    settings.SHOPMAN_FISCAL_EMISSION_RESOLVER = "shopman.shop.fiscal_resolvers.always"
    backend, posts = StubFiscalBackend(), []
    authorize = backend.emit
    monkeypatch.setattr(backend, "emit", lambda **note: posts.append(note["reference"]) or authorize(**note), raising=False)
    monkeypatch.setattr(fiscal_pool, "_backends", [backend])
    monkeypatch.setitem(registry._registry._directive_handlers, NOTE, NFCeEmitHandler(backend))
    fact_context.follow_directives()
    return posts


def _clock(monkeypatch, module, seconds):
    monkeypatch.setattr(module, "timezone", SimpleNamespace(now=lambda: timezone.now() + timedelta(seconds=seconds)))


@pytest.mark.django_db(transaction=True)
def test_a_nota_e_a_primeira_da_fila_mesmo_na_venda_lenta_e_nunca_sai_dentro_dela(loja, emissor, monkeypatch):
    """Transações de verdade. O despacho acha tudo vencido, e o worker passa antes de a nota existir."""
    body, settle, seen = comanda("77", request_id="ordem", pronto=True), pos_sale_recovery.settle, []

    def slow_settle(order_ref):
        answer = settle(order_ref)
        _clock(monkeypatch, process_directives, 20)
        call_command("process_directives", verbosity=0)
        seen.append(Order.objects.get(ref=order_ref).status)
        return answer

    _clock(monkeypatch, dispatch, 60)
    monkeypatch.setattr(pos_sale_recovery, "settle", slow_settle)
    order = Order.objects.get(ref=loja.post(CLOSE_URL, data=json.dumps(body), content_type="application/json").json()["order_ref"])

    note, accept = Directive.objects.get(topic=NOTE), _accept(order)
    assert (seen, emissor) == (["accepted"], []), "o worker fez o aceite antes da nota, ou a venda chamou o emissor"
    assert [(d.status, d.attempts) for d in (note, accept)] == [("queued", 0)] * 2
    assert note.available_at < accept.available_at

    _clock(monkeypatch, process_directives, 60)
    call_command("process_directives", verbosity=0)
    note.refresh_from_db()
    accept.refresh_from_db()
    assert note.status == accept.status == "done"
    assert note.started_at < accept.started_at, "com as duas vencidas, o worker pegou o aceite primeiro"
    monkeypatch.undo()
    run_worker()
    _assert_tudo_uma_vez(order, status=Order.Status.COMPLETED)


@pytest.mark.django_db(transaction=True)
def test_reenviar_o_fechamento_nunca_adia_o_aceite(loja, emissor, monkeypatch):
    body, horas = comanda("77", request_id="reenvio"), []
    for depois in (0, 2, 40):
        if depois:
            _clock(monkeypatch, pos_service, depois)
        response = loja.post(CLOSE_URL, data=json.dumps(body), content_type="application/json")
        horas.append(_accept(Order.objects.get(ref=response.json()["order_ref"])).available_at)
    assert horas == [horas[0]] * 3


@pytest.mark.django_db(transaction=True)
def test_a_venda_cancelada_antes_da_via_nao_deixa_ticket_na_cozinha(loja):
    send, body = kds.dispatch, comanda("77", request_id="via")

    def cancel_first(order):
        pos_service.cancel_recent_order(order_ref=order.ref, actor="pos:marina")
        return send(order)

    with patch.object(kds, "dispatch", cancel_first):
        loja.post(CLOSE_URL, data=json.dumps(body), content_type="application/json")
    run_worker()
    assert Order.objects.get().status == Order.Status.CANCELLED
    assert not KDSTicket.objects.exclude(status="cancelled").exists()


@pytest.mark.parametrize("cancelada", [False, True])
def test_o_aceite_que_falha_nao_desfaz_a_venda_e_a_venda_desfeita_nao_ganha_nota(
    vende, emissor, django_capture_on_commit_callbacks, cancelada,
):
    order, _sql = vende(pronto=True)
    if cancelada:
        with django_capture_on_commit_callbacks(execute=True):
            pos_service.cancel_recent_order(order_ref=order.ref, actor="pos:marina")
    Directive.objects.filter(topic=NOTE).update(available_at=timezone.now())

    with patch("shopman.shop.lifecycle._mark_preparing_after_physical_work_dispatch", side_effect=RuntimeError("caiu")):
        run_worker(passes=6)

    order.refresh_from_db()
    assert order.status == (Order.Status.CANCELLED if cancelada else Order.Status.ACCEPTED)
    assert _accept(order).status == ("done" if cancelada else "failed")
    assert emissor == ([] if cancelada else [order.ref]), "nota de venda que não vale, ou venda paga sem nota"
