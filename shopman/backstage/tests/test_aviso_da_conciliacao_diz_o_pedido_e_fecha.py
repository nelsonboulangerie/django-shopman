"""O aviso da conciliação diz o pedido e o gesto que resolve, e fecha quando a conta do dia bate (#3089)."""

from __future__ import annotations

import contextlib
from datetime import timedelta
from io import StringIO

import pytest
from django.core.management import CommandError, call_command
from django.utils import timezone
from shopman.cashman import services as cash
from shopman.orderman.models import Directive, IdempotencyKey, Order

from shopman.backstage.models import DayClosing, OperatorAlert
from shopman.backstage.projections.pos import build_pos
from shopman.backstage.services import pos as pos_service
from shopman.backstage.tests.test_financial_reconciliation import _paid_order
from shopman.backstage.tests.test_pos_cash_refund import _approval, _sell, counter  # noqa: F401
from shopman.shop.services import operator_orders

pytestmark = pytest.mark.django_db
KIND = "payment_reconciliation_failed"


def _cycle(*, days_ago=0, **options):
    day = (timezone.localdate() - timedelta(days=days_ago)).isoformat()
    with contextlib.suppress(CommandError):  # a conta que não bate sai assim, e não é o que se mede aqui
        call_command("reconcile_financial_day", date=day, stdout=StringIO(), **options)


def _open():
    return list(OperatorAlert.objects.filter(type=KIND, resolved_at__isnull=True).order_by("pk"))


def _only() -> OperatorAlert:
    assert len(_open()) == 1
    return _open()[0]


def _old_alert(counts, *, day=None):
    text = f"Reconciliação financeira.\n\nDedupe: financial-day:{day or timezone.localdate()}:{counts}"
    return OperatorAlert.objects.create(type=KIND, severity="critical", message=text)


def _close_day(users):
    DayClosing.objects.create(date=timezone.localdate(), closed_by=users.objects.create_user("f"), data={})


def _cancelled_sale(counter, ref, on_commit):  # noqa: F811
    order = _sell(counter, ref)
    with on_commit(execute=True):
        operator_orders.cancel_order(order, reason="customer_requested", actor="gestor:pablo", reason_key="customer_request")
    return order


def test_venda_de_turno_fechado_se_devolve_na_sessao_de_caixa(counter, django_capture_on_commit_callbacks):  # noqa: F811
    first, second = (_cancelled_sale(counter, ref, django_capture_on_commit_callbacks) for ref in ("a1", "a2"))
    cash.close_shift(counter["shift"], counted_q=12400, actor=counter["operator"])
    _cycle()

    assert all(part in _only().message for part in (first.ref, second.ref, "Sessão de caixa"))
    cash.open_shift(operator=counter["operator"], float_q=5000)
    listed = build_pos(operator=counter["operator"]).cash_runtime.pending_cash_refunds
    assert {item.order_ref for item in listed} == {first.ref, second.ref}
    pos_service.refund_cash(operator=counter["operator"], order_ref=first.ref, amount_q=1200, manager_approval=_approval())

    _cycle(days_ago=1)  # o worker já está em outro dia; este segue aberto, só com o que falta
    assert second.ref in _only().message and first.ref not in _only().message
    pos_service.refund_cash(operator=counter["operator"], order_ref=second.ref, amount_q=1200, manager_approval=_approval())
    _cycle(days_ago=1)
    assert _open() == []


def test_o_texto_e_de_gente_e_o_numero_fica_no_detalhe_tecnico():
    _paid_order(ref="WEB-1", status=Order.Status.CANCELLED, total_q=4321)
    _cycle()
    alert = _only()
    text = alert.message.split("\n\nDedupe:")[0]
    assert "WEB-1" in text and "Sessão de caixa" not in text  # cobrança online não se devolve no balcão
    assert not [bad for bad in ("\u2014", "\u2013", "4321", "43,21", "terminal_order", "crítica") if bad in text]
    assert "terminal_order_with_captured_balance" in alert.technical_detail and "4321" in alert.technical_detail


def test_nada_novo_nao_escreve_e_o_pedido_novo_troca_o_aviso_e_avisa_de_novo(settings):
    settings.SHOPMAN_ALERT_EMAIL = "dono@example.com"
    _paid_order(ref="WEB-1", status=Order.Status.CANCELLED)
    _cycle()
    first = _only()
    _cycle()
    assert (_only().pk, _only().rev) == (first.pk, first.rev)
    OperatorAlert.objects.filter(pk=first.pk).update(acknowledged=True)
    Directive.objects.all().delete()
    IdempotencyKey.objects.filter(scope="operator_critical_email").delete()  # já passou a janela do e-mail
    _paid_order(ref="WEB-2", status=Order.Status.CANCELLED)
    _cycle()
    grown = _only()
    assert "WEB-1" in grown.message and "WEB-2" in grown.message and not grown.acknowledged
    assert Directive.objects.filter(payload__event="operator_critical").count() == 1


def test_o_aviso_de_antes_do_deploy_da_lugar_a_um_novo_sem_visto(monkeypatch):
    _paid_order(ref="WEB-1", status=Order.Status.CANCELLED)
    old = [_old_alert("0:1"), _old_alert("2:1")]
    settled = _old_alert("1:0", day=timezone.localdate() - timedelta(days=40))
    with monkeypatch.context() as broken:
        broken.setattr("shopman.shop.adapters.alert.create", None)  # o banco falhou
        _cycle(days_ago=1)
    assert _open() == old  # o novo não nasceu: o antigo não some
    assert OperatorAlert.objects.get(pk=settled.pk).resolved_by.startswith("sistema")
    OperatorAlert.objects.update(acknowledged=True)
    _paid_order(ref="WEB-2", status=Order.Status.CANCELLED)
    _cycle(days_ago=1)
    alert = _only()
    assert alert.pk not in {row.pk for row in old} and not alert.acknowledged
    assert all(part in alert.message for part in ("WEB-1", "WEB-2", "Falta o fechamento do dia"))


@pytest.mark.parametrize("counts", ["0:1", "2:1", "ilegível"])
def test_o_aviso_antigo_que_pode_ser_de_fechamento_espera_o_fechamento(counts, django_user_model):
    old = _old_alert(counts)
    _cycle()
    assert _only().pk == old.pk
    _close_day(django_user_model)
    _cycle()
    assert _open() == []


def test_onze_pedidos_no_dinheiro_do_dia_chegam_inteiros_ao_aviso(counter):  # noqa: F811
    for n in range(1, 12):
        ref = f"L{n:02d}"
        Order.objects.create(ref=ref, channel_ref="pdv", status=Order.Status.ACCEPTED, total_q=100, data={"payment": {}})
        cash.record("sale", shift=counter["shift"], operator=counter["operator"], amount_q=100, order_ref=ref)
    _cycle()
    assert "L10 e mais 1" in _only().message and "L11" in _only().technical_detail


def test_so_fecha_o_que_e_da_conciliacao_e_so_quando_ela_vale():
    other = OperatorAlert.objects.create(type=KIND, severity="critical", message="Falhou.\n\nDedupe: refund:WEB-9").pk
    unreadable = _old_alert("1:0", day="2026-99-99").pk
    ours = _old_alert("1:0").pk
    _cycle(dry_run=True)
    _cycle(no_alert=True)
    assert {alert.pk for alert in _open()} == {other, unreadable, ours}
    _cycle()
    assert {alert.pk for alert in _open()} == {other, unreadable}


def test_o_aviso_por_falta_do_fechamento_so_fecha_com_o_fechamento(django_user_model):
    _cycle(require_closing=True)
    _cycle(days_ago=1)
    assert "Falta o fechamento do dia" in _only().message
    _close_day(django_user_model)
    _cycle(days_ago=1)
    assert _open() == []
