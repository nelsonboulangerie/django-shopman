"""B.I. › Caixa › Meios de pagamento: cada real no dia em que entrou ou voltou, com ou sem fechamento.

Lia o registro do fechamento, que congela na hora de fechar: o Pix da noite e o estorno do dia seguinte
não apareciam em dia nenhum, e a cobrança ainda na rua entrava como forma de pagamento.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone
from shopman.orderman.models import Order

from shopman.backstage.models import DayClosing
from shopman.backstage.projections.bi_cash import build_bi_cash
from shopman.backstage.services.closing import perform_day_closing
from shopman.shop.services import payment as payment_service
from shopman.shop.tests.test_estorno_na_maquininha import _Balcao, _cancelar

pytestmark = pytest.mark.django_db


def _meios(de, ate) -> dict[str, int]:
    return {row.method: row.amount_q for row in build_bi_cash(date_from=de, date_to=ate).payment_methods}


def _fecha(balcao) -> DayClosing:
    perform_day_closing(user=balcao.manager, items=[], quantities_by_sku={}, nothing_to_count=True)
    return DayClosing.objects.get()


def test_o_que_entra_depois_do_fechamento_aparece_no_mesmo_dia():
    balcao, hoje = _Balcao(), timezone.localdate()
    balcao.vender(client_request_id="antes", payment_method="credit")
    _fecha(balcao)
    balcao.vender(client_request_id="depois", payment_method="debit")

    assert _meios(hoje, hoje) == {"credit": 1200, "debit": 1200}


def test_o_estorno_do_dia_seguinte_desconta_uma_vez_no_dia_dele(monkeypatch, django_capture_on_commit_callbacks):
    balcao, hoje = _Balcao(), timezone.localdate()
    order = balcao.vender(client_request_id="estorno", payment_method="cash", tendered_q=1200)
    _fecha(balcao)
    _cancelar(order, django_capture_on_commit_callbacks)

    agora, amanha = timezone.now, hoje + timedelta(days=1)
    monkeypatch.setattr(timezone, "now", lambda: agora() + timedelta(days=1))
    assert payment_service.refund_cash(order, shift=balcao.shift, actor=balcao.operator) == 1200

    assert _meios(hoje, hoje) == {"cash": 1200}, "o dia da venda não muda"
    assert _meios(amanha, amanha) == {"cash": -1200}
    assert _meios(hoje, amanha) == {"cash": 0}


def test_cobranca_ainda_na_rua_nao_e_dinheiro_recebido():
    balcao, hoje = _Balcao(), timezone.localdate()
    balcao.vender(client_request_id="paga", payment_method="credit")
    na_rua = {"method": "cash", "amount_q": 3000, "collection": "on_delivery", "status": "pending"}
    Order.objects.create(
        ref="NA-RUA", channel_ref="pdv", status=Order.Status.DISPATCHED, total_q=3000,
        data={"payment": {"method": "cash", "collection": "on_delivery", "tenders": [na_rua]}},
    )
    registro = _fecha(balcao).data["cash_shift_summary"]["payment_method_totals"]
    assert registro["cod_pending_q"] == 3000, "o fechamento guarda a cobrança na rua à parte"

    assert _meios(hoje, hoje) == {"credit": 1200}
