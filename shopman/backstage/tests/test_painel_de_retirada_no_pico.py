"""No sábado cheio, o painel de retirada não perde quem espera no salão (DEV-2026-1971).

O painel lia só os 48 pedidos e as 48 vendas abertas mais recentes, e só depois tirava o que
não é dele. Entregas prontas, encomendas para outro dia e sacolas abertas na loja online
enchiam a conta, e o pedido do cliente que olhava a TV não aparecia.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone
from shopman.orderman.models import Order, Session

from shopman.backstage.models import KDSInstance, KDSTicket
from shopman.backstage.projections.kds import build_kds_customer_status

pytestmark = pytest.mark.django_db

#: Mais do que o painel lia de cada vez.
MUITOS = 60


@pytest.fixture(autouse=True)
def meio_dia(monkeypatch):
    noon = timezone.localtime().replace(hour=12, minute=0, second=0, microsecond=0)
    monkeypatch.setattr(timezone, "now", lambda: noon)


def _order(ref: str, status: str, **data) -> Order:
    order = Order.objects.create(
        ref=ref, channel_ref="web", session_key=f"sk-{ref}", status=status, total_q=1000,
        data={"fulfillment_type": "pickup", **data},
    )
    if status == Order.Status.READY:
        Order.objects.filter(pk=order.pk).update(ready_at=timezone.now())
    return order


def _refs(orders) -> list[str]:
    return [order.ref for order in orders]


def test_entregas_prontas_nao_tiram_do_painel_quem_esta_em_preparo():
    _order("WEB-RETIRA", Order.Status.PREPARING)
    for n in range(MUITOS):
        _order(f"WEB-ENTREGA-{n}", Order.Status.READY, fulfillment_type="delivery")

    assert _refs(build_kds_customer_status().preparing) == ["WEB-RETIRA"], "o cliente do salão sumiu da TV"


def test_encomendas_de_outro_dia_nao_tiram_do_painel_quem_ja_pode_retirar():
    """No Postgres, quem ainda não tem hora de pronto vinha primeiro e enchia a conta."""
    _order("WEB-PRONTO", Order.Status.READY)
    amanha = (timezone.localdate() + timedelta(days=1)).isoformat()
    for n in range(MUITOS):
        _order(f"WEB-ENCOMENDA-{n}", Order.Status.ACCEPTED, delivery_date=amanha)

    assert _refs(build_kds_customer_status().ready) == ["WEB-PRONTO"]


def test_sacolas_abertas_na_loja_nao_tiram_do_painel_a_comanda_na_cozinha():
    station = KDSInstance.objects.create(ref="cafes", name="Cafés", type="prep")
    Session.objects.create(
        session_key="sk-comanda", channel_ref="pdv", state="open", handle_type="pos_tab", handle_ref="00001012",
        data={"tab_ref": "00001012", "fired_lines": ["L1"]},
    )
    Session.objects.filter(session_key="sk-comanda").update(updated_at=timezone.now() - timedelta(minutes=10))
    KDSTicket.objects.create(
        session_key="sk-comanda", kds_instance=station, status="in_progress",
        items=[{"sku": "CAFE", "name": "Café", "qty": 1, "line_id": "L1"}],
    )
    for n in range(MUITOS):
        Session.objects.create(session_key=f"sk-sacola-{n}", channel_ref="web", state="open", data={})

    assert _refs(build_kds_customer_status().preparing) == ["1012"], "a comanda na cozinha sumiu da TV"


def test_a_tv_continua_mostrando_so_o_que_cabe():
    for n in range(MUITOS):
        _order(f"WEB-{n}", Order.Status.READY)

    assert len(build_kds_customer_status(limit=24).ready) == 24
