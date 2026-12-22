"""O aviso do lote curto não se perde (#5649): a falha volta para a fila do worker. A prova é o banco."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import Mock

import pytest
from django.core.management import call_command
from django.db import connection
from django.utils import timezone
from shopman.craftsman.service import CraftService as craft
from shopman.orderman.models import Directive, OrderEvent

from shopman.backstage.models import OperatorAlert
from shopman.shop.tests.integration.test_production_void_announces_lost_order import _encomenda, _reserva_no_lote

pytestmark = pytest.mark.django_db

TOPIC = "production.short_lot"


def test_aviso_do_lote_curto_que_estoura_nasce_na_retentativa(recipe, croissant, position_loja, today, monkeypatch, django_capture_on_commit_callbacks):
    import shopman.craftsman.contrib.stockman.handlers  # noqa: F401

    from shopman.shop.services import production_promise
    real, calls = production_promise.announce_short_lot, []

    def flaky(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("o banco piscou no meio do aviso")
        return real(*args, **kwargs)
    monkeypatch.setattr(production_promise, "announce_short_lot", flaky)
    order = _encomenda("ENC-REPESCA", day=today)
    wo = craft.plan(recipe, quantity=Decimal("10"), date=today)
    _reserva_no_lote(croissant, "8", reference="order:ENC-REPESCA", day=today)
    with django_capture_on_commit_callbacks(execute=True):
        craft.finish(wo, finished=Decimal("6"), actor="test")
    assert len(calls) == 1, "o aviso do lote curto não rodou depois do fechamento"
    assert not OrderEvent.objects.filter(order=order, type="production_hold_short").exists()
    directive = Directive.objects.filter(topic=TOPIC, status="queued").first()
    assert directive is not None, "o aviso estourou e nenhuma tarefa ficou para tentar de novo"
    assert directive.payload == {"work_order_ref": wo.ref, "sku": croissant.sku, "date": today.isoformat()}
    Directive.objects.filter(pk=directive.pk).update(available_at=timezone.now())  # passou o backoff
    call_command("process_directives", "--topic", TOPIC)
    assert Directive.objects.get(pk=directive.pk).status == "done"
    event = OrderEvent.objects.get(order=order, type="production_hold_short")
    assert (event.payload["reason"], event.payload["work_order_ref"]) == ("production_short", wo.ref)
    assert "faltam 8 un." in OperatorAlert.objects.get(type="order_promise_lost", order_ref="ENC-REPESCA").message
    from shopman.shop.handlers._stock_receivers import ProductionShortLotHandler  # depois da prova: no main não existe
    ProductionShortLotHandler().handle(message=directive, ctx={})  # de novo: idempotente
    assert OrderEvent.objects.filter(order=order, type="production_hold_short").count() == 1
    assert OperatorAlert.objects.filter(type="order_promise_lost", order_ref="ENC-REPESCA").count() == 1


def test_fato_que_nao_se_grava_deixa_a_tarefa_para_a_retentativa(recipe, croissant, position_loja, today, monkeypatch, django_capture_on_commit_callbacks):
    import shopman.craftsman.contrib.stockman.handlers  # noqa: F401

    from shopman.shop.services import production_promise

    monkeypatch.setattr(production_promise, "_emit_fact", Mock(side_effect=RuntimeError("banco indisponível")))
    _encomenda("ENC-FATO-PENDENTE", day=today)
    wo = craft.plan(recipe, quantity=Decimal("10"), date=today)
    _reserva_no_lote(croissant, "8", reference="order:ENC-FATO-PENDENTE", day=today)
    with django_capture_on_commit_callbacks(execute=True):
        craft.finish(wo, finished=Decimal("6"), actor="test")
    assert Directive.objects.filter(topic=TOPIC, status="queued").count() == 1, "o fato não se gravou e a tarefa acabou"


@pytest.mark.django_db(transaction=True)
def test_a_tarefa_do_aviso_nasce_na_transacao_do_fechamento(recipe, ingredient, position_loja, today, monkeypatch):
    import shopman.craftsman.contrib.stockman.handlers  # noqa: F401
    from shopman.stockman import stock
    from shopman.stockman.models import Position, PositionKind

    from shopman.shop import directives
    from shopman.shop.services import production

    deposito = Position.objects.create(ref="deposito-5649", name="Depósito", kind=PositionKind.PHYSICAL, is_saleable=False)
    stock.receive(quantity=Decimal("10"), sku=ingredient.sku, position=deposito, reason="compra")
    dentro, original = [], directives.create_deduped
    monkeypatch.setattr(directives, "create_deduped", lambda *a, **k: dentro.append(connection.in_atomic_block) or original(*a, **k))
    wo = craft.plan(recipe, quantity=Decimal("10"), date=today)
    production.finish_work_order(work_order_id=wo.pk, quantity=Decimal("6"), actor="test")
    assert dentro == [True]


@pytest.mark.parametrize("sinal", [False, True])  # o sinal do finish perdido, ou o caminho normal
def test_fornada_curta_sem_tarefa_e_repescada_pelo_heartbeat(recipe, croissant, position_loja, today, django_capture_on_commit_callbacks, sinal):
    import shopman.craftsman.contrib.stockman.handlers  # noqa: F401
    from shopman.craftsman.signals import production_changed

    from shopman.shop.handlers._stock_receivers import on_production_finished
    from shopman.shop.handlers.production_alerts import ensure_late_check_scheduled

    ensure_late_check_scheduled()  # quem arma é o seed; a batida se rearma sozinha
    order = _encomenda("ENC-DUAS-FORNADAS", day=today)
    curta, cheia = (craft.plan(recipe, quantity=Decimal("10"), date=today) for _ in range(2))
    _reserva_no_lote(croissant, "18", reference="order:ENC-DUAS-FORNADAS", day=today)
    if not sinal:
        production_changed.disconnect(on_production_finished)  # o processo caiu antes do sinal
    try:
        with django_capture_on_commit_callbacks(execute=True):
            craft.finish(cheia, finished=Decimal("10"), actor="test")  # a cheia fecha antes da curta
        with django_capture_on_commit_callbacks(execute=True):
            craft.finish(curta, finished=Decimal("6"), actor="test")
    finally:
        production_changed.connect(on_production_finished, weak=False)
    assert Directive.objects.filter(topic=TOPIC).exists() is sinal
    for _ in range(2):  # a batida de verdade, duas vezes: a segunda não dobra nada
        for topic in ("production.late_check", TOPIC):
            Directive.objects.filter(topic=topic, status="queued").update(available_at=timezone.now())
            call_command("process_directives", "--topic", topic)
        assert Directive.objects.filter(topic=TOPIC, status="done", payload__work_order_ref=curta.ref).count() == 1
        event = OrderEvent.objects.get(order=order, type="production_hold_short")
        assert event.payload["work_order_ref"] == curta.ref  # a falta é da curta, não da cheia
        assert OperatorAlert.objects.filter(type="order_promise_lost", order_ref="ENC-DUAS-FORNADAS").count() == 1
    assert Directive.objects.filter(topic="production.late_check", status="queued").count() == 1
