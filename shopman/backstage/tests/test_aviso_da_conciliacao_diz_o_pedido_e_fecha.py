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
    """Um ciclo do worker. A conta que não bate sai como CommandError, e isso não é o que se mede aqui."""
    day = (timezone.localdate() - timedelta(days=days_ago)).isoformat()
    with contextlib.suppress(CommandError):
        call_command("reconcile_financial_day", date=day, stdout=StringIO(), **options)


def _open():
    return list(OperatorAlert.objects.filter(type=KIND, resolved_at__isnull=True).order_by("pk"))


def _only() -> OperatorAlert:
    alerts = _open()
    assert len(alerts) == 1
    return alerts[0]


def _old_alert(counts, *, day=None):
    text = f"Reconciliação financeira.\n\nDedupe: financial-day:{day or timezone.localdate()}:{counts}"
    return OperatorAlert.objects.create(type=KIND, severity="critical", message=text)


def _cancelled_sale(counter, ref, on_commit):  # noqa: F811
    order = _sell(counter, ref)
    with on_commit(execute=True):
        operator_orders.cancel_order(order, reason="customer_requested", actor="gestor:pablo", reason_key="customer_request")
    return order


def test_venda_de_turno_fechado_se_devolve_na_sessao_de_caixa(counter, django_capture_on_commit_callbacks):  # noqa: F811
    first, second = (_cancelled_sale(counter, ref, django_capture_on_commit_callbacks) for ref in ("a1", "a2"))
    cash.close_shift(counter["shift"], counted_q=12400, actor=counter["operator"])
    _cycle()

    alert = _only()
    assert all(part in alert.message for part in (first.ref, second.ref, "Sessão de caixa"))

    # O gesto que o aviso cita existe para quem abrir o caixa depois.
    cash.open_shift(operator=counter["operator"], float_q=5000)
    pending = build_pos(operator=counter["operator"]).cash_runtime.pending_cash_refunds
    assert {item.order_ref for item in pending} == {first.ref, second.ref}
    pos_service.refund_cash(operator=counter["operator"], order_ref=first.ref, manager_approval=_approval())

    # O worker já está em outro dia; este segue divergente, aberto, e só com o que falta.
    _cycle(days_ago=1)
    alert = _only()
    assert second.ref in alert.message and first.ref not in alert.message

    pos_service.refund_cash(operator=counter["operator"], order_ref=second.ref, manager_approval=_approval())
    _cycle(days_ago=1)
    assert _open() == []
    assert OperatorAlert.objects.get(pk=alert.pk).resolved_by.startswith("sistema")


def test_o_texto_e_de_gente_e_o_numero_fica_no_detalhe_tecnico():
    _paid_order(ref="WEB-1", status=Order.Status.CANCELLED, total_q=4321)
    _cycle()
    alert = _only()
    text = alert.message.split("\n\nDedupe:")[0]
    assert "WEB-1" in text
    # Cobrança online não se devolve no balcão: o texto não manda a pessoa ao lugar errado.
    assert "Sessão de caixa" not in text
    assert not [bad for bad in ("\u2014", "\u2013", "4321", "43,21", "terminal_order", "crítica") if bad in text]
    assert "terminal_order_with_captured_balance" in alert.technical_detail and "4321" in alert.technical_detail


def test_contagem_nova_nao_abre_segundo_aviso_e_o_pedido_novo_avisa_de_novo(settings):
    settings.SHOPMAN_ALERT_EMAIL = "dono@example.com"
    _paid_order(ref="WEB-1", status=Order.Status.CANCELLED)
    _cycle()
    first = _only()
    _cycle()
    same = _only()
    assert (same.pk, same.rev) == (first.pk, first.rev)  # nada mudou, nada se escreve

    OperatorAlert.objects.filter(pk=first.pk).update(acknowledged=True)
    Directive.objects.all().delete()
    IdempotencyKey.objects.filter(scope="operator_critical_email").delete()  # já passou a janela do e-mail
    _paid_order(ref="WEB-2", status=Order.Status.CANCELLED)
    _cycle()
    grown = _only()
    assert grown.pk == first.pk and "WEB-2" in grown.message and not grown.acknowledged
    assert Directive.objects.filter(payload__event="operator_critical").count() == 1


def test_o_aviso_de_antes_do_deploy_e_reconhecido_e_o_dia_fica_com_um_so():
    _paid_order(ref="WEB-1", status=Order.Status.CANCELLED)
    _old_alert("0:1")
    newest = _old_alert("2:1")
    settled = _old_alert("1:0", day=timezone.localdate() - timedelta(days=40))
    _cycle()
    alert = _only()
    assert alert.pk == newest.pk and "WEB-1" in alert.message
    assert OperatorAlert.objects.get(pk=settled.pk).resolved_at is not None


def test_so_fecha_o_que_e_da_conciliacao_e_so_quando_ela_vale():
    texts = ("Estorno recusado.\n\nDedupe: refund:WEB-9", "Pix sem confirmação.")
    others = {OperatorAlert.objects.create(type=KIND, severity="critical", message=text).pk for text in texts}
    ours = _old_alert("1:0").pk
    _cycle(dry_run=True)
    _cycle(no_alert=True)
    assert {alert.pk for alert in _open()} == {*others, ours}
    _cycle()
    assert {alert.pk for alert in _open()} == others


def test_o_aviso_por_falta_do_fechamento_so_fecha_com_o_fechamento(django_user_model):
    _cycle(require_closing=True)
    _cycle(days_ago=1)
    alert = _only()
    assert "Falta o fechamento do dia" in alert.message
    DayClosing.objects.create(date=timezone.localdate(), closed_by=django_user_model.objects.create_user("f"), data={})
    _cycle(days_ago=1)
    assert _open() == []
