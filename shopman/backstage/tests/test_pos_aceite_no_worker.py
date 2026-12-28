"""A venda responde ao operador e o aceite do balcão corre no worker (#6328, DEV-2026-1978).

A resposta garante pedido gravado, dinheiro no caixa, pão reservado, via na Cozinha e nota na
fila. A baixa do estoque, o insumo e o andar do pedido vêm da directive ``order.lifecycle_phase``.
Trava o que isso não pode custar: na queda, no worker parado, na cozinha que dá Pronto antes e no
cancelamento antes do worker, nada se perde nem acontece duas vezes.
"""

from __future__ import annotations

import json
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from shopman.cashman.models import Entry
from shopman.offerman.models import Collection, CollectionItem, Product
from shopman.orderman import dispatch
from shopman.orderman.models import Directive, Order, Session
from shopman.stockman.models import Move, Quant

from shopman.backstage.models import KDSInstance, KDSTicket, OperatorAlert
from shopman.backstage.tests.test_pos_fechar_venda_consultas import CLOSE_URL, balcao  # noqa: F401
from shopman.shop.services import kds
from shopman.shop.services import pos as pos_service
from shopman.shop.services.pos_intent import POS_SALE_INTENT_VERSION, pos_session_revision

pytestmark = pytest.mark.django_db

PHASE = "order.lifecycle_phase"

#: A mesma comanda fez 396 idas ao banco com o aceite dentro do fechamento. O teto conta
#: as consultas e os savepoints, que no teste tomam o lugar das transações.
CONSULTAS_NO_MAXIMO = 340


@pytest.fixture
def loja(balcao):  # noqa: F811
    cafes = Collection.objects.create(ref="cafes", name="Cafés")
    CollectionItem.objects.create(collection=cafes, product=Product.objects.get(sku="SP"), is_primary=True)
    KDSInstance.objects.get(ref="cafes").collections.add(cafes)
    return balcao


def comanda(tab: str, *, request_id: str, pronto: bool = False) -> dict:
    """Um café e um pão na comanda, em dinheiro; devolve o corpo do fechamento."""
    session = pos_service.open_pos_tab(channel_ref="pdv", tab_ref=tab, actor="pos:marina", operator_username="marina")
    key = session.session_key
    payload = {
        "items": [
            {"line_id": f"{tab}-1", "sku": "SP", "name": "Espresso", "qty": 1, "unit_price_q": 800},
            {"line_id": f"{tab}-2", "sku": "CRO", "name": "Croissant", "qty": 1, "unit_price_q": 1200},
        ],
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
        "expected_total_q": 2000, "expected_revision": pos_session_revision(Session.objects.get(session_key=key)),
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
    directive = _accept(order)
    assert directive.status == "queued"
    assert directive.available_at > timezone.now()

    run_worker()
    _assert_tudo_uma_vez(order, status=Order.Status.PREPARING)


def test_a_transacao_lenta_nao_traz_o_aceite_para_dentro_da_venda(vende, monkeypatch):
    """No alpha a venda leva 4 s: quem segura o aceite fora dela é a marca, e não a hora."""
    with monkeypatch.context() as slow:
        slow.setattr(dispatch, "timezone", SimpleNamespace(now=lambda: timezone.now() + timedelta(minutes=1)))
        order, _sql = vende(pronto=True)

    directive = _accept(order)
    assert order.status == Order.Status.ACCEPTED, "o aceite rodou dentro da venda"
    assert (directive.status, directive.attempts) == ("queued", 0)

    run_worker()
    _assert_tudo_uma_vez(order, status=Order.Status.COMPLETED)


def test_duas_vendas_na_fila_do_worker_saem_uma_vez_cada(vende):
    first, _sql = vende(pronto=True, request_id="venda-1")
    second, _sql = vende(pronto=True, request_id="venda-2")

    run_worker()

    assert first.ref != second.ref
    for order in (first, second):
        assert Order.objects.get(pk=order.pk).status == Order.Status.COMPLETED
        assert Entry.objects.filter(kind=Entry.Kind.SALE, order_ref=order.ref).count() == 1
    assert Quant.objects.get(sku="CRO").quantity == 18
    assert Quant.objects.get(sku="CAFE-GRAO").quantity == 986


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


def test_a_cozinha_que_da_pronto_antes_do_worker_nao_deixa_o_pao_sem_baixa(vende, django_capture_on_commit_callbacks):
    order, _sql = vende()
    with django_capture_on_commit_callbacks(execute=True):
        kds.complete_ticket(KDSTicket.objects.get(session_key=order.session_key), actor="kds:cafes")

    run_worker()

    _assert_tudo_uma_vez(order, status=Order.Status.COMPLETED)


@pytest.mark.parametrize(("pronto", "grao"), [(False, 1000), (True, 993)])
def test_cancelar_antes_do_worker_devolve_o_pao_e_o_cafe_feito_e_perda(
    vende, django_capture_on_commit_callbacks, pronto, grao,
):
    order, _sql = vende(pronto=pronto)
    with django_capture_on_commit_callbacks(execute=True):
        pos_service.cancel_recent_order(order_ref=order.ref, actor="pos:marina")

    run_worker()

    order.refresh_from_db()
    assert order.status == Order.Status.CANCELLED
    from shopman.stockman import stock

    assert Quant.objects.get(sku="CRO").quantity == 20
    assert stock.available("CRO") == 20, "a reserva da venda cancelada ficou presa"
    assert Quant.objects.get(sku="CAFE-GRAO").quantity == grao
    refunds = Entry.objects.filter(kind=Entry.Kind.REFUND, order_ref=order.ref)
    assert refunds.count() == 1
    assert not Directive.objects.filter(topic=PHASE, status="failed").exists()
    assert not OperatorAlert.objects.filter(type="lifecycle_phase_stuck").exists()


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

    # O worker volta: a directive atrasada encontra a fase feita.
    run_worker()
    _assert_tudo_uma_vez(order, status=Order.Status.COMPLETED)


def test_a_nota_da_venda_e_pedida_ao_worker_e_nao_ao_emissor_dentro_da_venda(vende):
    with patch("shopman.shop.services.fiscal.emit") as emit:
        vende(pronto=True)

    emit.assert_called_once()
    assert emit.call_args.kwargs == {"worker_only": True}
