"""O sino do Gestor guarda um aviso por problema, não um por ocorrência (#4767, #3093).

Medido em 27/12/2026: 71 avisos abertos de corrida sem pedido, um por corrida, e
dois críticos do iFood de 19/11 que falavam do mesmo 403 já dito em outro aviso.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch

import pytest
from django.core.cache import cache
from django.db import connection, connections
from django.utils import timezone

from shopman.backstage.models import OperatorAlert
from shopman.backstage.services.alerts import resolve_alert_pk
from shopman.shop.models import Shop
from shopman.shop.services import courier, ifood_merchant

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def shop(db):
    cache.clear()  # a trava por corrida (60 s) é do cache compartilhado
    return Shop.objects.create(name="Loja")


def _open():
    return list(OperatorAlert.objects.filter(type="courier_ride_unlinked", resolved_at__isnull=True).order_by("pk"))


def _the_only_open():
    alerts = _open()
    assert len(alerts) == 1
    return alerts[0]


def test_as_corridas_sem_pedido_do_dia_ficam_num_aviso_so():
    rides = [str(802581670 + n) for n in range(10)]
    for ride in rides:
        courier.alert_unlinked_ride(ride)
        courier.alert_unlinked_ride(ride)  # outra letra da mesma corrida

    alert = _the_only_open()
    assert "10 corridas" in alert.message
    assert [alert.message.count(f"número {ride} na central") for ride in rides] == [1] * 10


def test_corrida_nova_traz_de_volta_o_aviso_ja_visto():
    courier.alert_unlinked_ride("1001")
    OperatorAlert.objects.update(acknowledged=True, acknowledged_by="marina", acknowledged_at=timezone.now())

    courier.alert_unlinked_ride("1002")

    alert = _the_only_open()
    assert alert.acknowledged is False
    assert "número 1001 na central" in alert.message and "número 1002 na central" in alert.message


def test_aviso_fechado_nao_volta_e_a_corrida_seguinte_abre_outro():
    courier.alert_unlinked_ride("1001")
    resolve_alert_pk(_open()[0].pk, actor="marina")

    courier.alert_unlinked_ride("1001")
    assert _open() == []

    courier.alert_unlinked_ride("1002")
    alert = _the_only_open()
    assert "número 1002 na central" in alert.message and "1001" not in alert.message


def test_o_dia_seguinte_tem_o_seu_aviso():
    courier.alert_unlinked_ride("1001")
    OperatorAlert.objects.update(created_at=timezone.now() - timedelta(days=1))

    courier.alert_unlinked_ride("1002")

    assert len(_open()) == 2
    yesterday, today = _open()
    assert "1002" not in yesterday.message and "1001" not in today.message


def test_duas_corridas_ao_mesmo_tempo_nao_se_apagam():
    """A mensagem é relida com o aviso travado: quem escreveu no meio não some."""
    from shopman.shop.adapters import alert as alert_adapter

    courier.alert_unlinked_ride("1001")
    revise, nested = alert_adapter.revise, []

    def with_another_ride_first(pk, **kwargs):
        if not nested:
            nested.append(True)
            courier.alert_unlinked_ride("1002")
        return revise(pk, **kwargs)

    with patch.object(alert_adapter, "revise", side_effect=with_another_ride_first):
        courier.alert_unlinked_ride("1003")

    alert = _the_only_open()
    assert all(f"número {ride} na central" in alert.message for ride in ("1001", "1002", "1003"))


@pytest.mark.django_db(transaction=True)
@pytest.mark.skipif(connection.vendor != "postgresql", reason="a trava é do Postgres")
def test_as_duas_primeiras_corridas_do_dia_ao_mesmo_tempo_abrem_um_aviso(monkeypatch):
    """Ninguém abriu o aviso ainda, e as duas procuram antes de qualquer uma gravar."""
    from shopman.shop.adapters import alert as alert_adapter

    find, barrier = alert_adapter.open_pk, Barrier(2)

    def slow_find(alert_type):
        found = find(alert_type)
        time.sleep(0.4)  # a disputa é certa, e não sorte
        return found

    def ride_arrives(ride):
        try:
            barrier.wait(timeout=10)
            courier.alert_unlinked_ride(ride)
        finally:
            connections.close_all()

    monkeypatch.setattr(alert_adapter, "open_pk", slow_find)
    with ThreadPoolExecutor(max_workers=2) as pool:
        for job in [pool.submit(ride_arrives, ride) for ride in ("1001", "1002")]:
            job.result(timeout=30)

    alert = _the_only_open()
    assert "número 1001 na central" in alert.message and "número 1002 na central" in alert.message


@pytest.mark.parametrize("off", [True, False], ids=["canal desligado", "canal ligado"])
def test_o_mesmo_403_do_ifood_deixa_um_aviso_so(off):
    def stale(alert_type, severity, key):
        return OperatorAlert.objects.create(type=alert_type, severity=severity, message=f"aviso antigo\n\nDedupe: {key}")

    failed, pending = ifood_merchant.ALERT_SYNC_FAILED, ifood_merchant.ALERT_MODULE_PENDING
    old = [
        stale(failed, "critical", f"{failed}:status:403"),
        stale(failed, "critical", f"{failed}:store:403:off"),
        stale(failed, "error", f"{failed}:store:403:on"),
        stale(pending, "warning", f"{pending}:{'on' if off else 'off'}"),
    ]
    other_cause = [stale(failed, "error", f"{failed}:store:500:on"), stale(failed, "error", f"{failed}:status:400"),
                   stale(failed, "error", f"{failed}:pause:7:x")]

    with patch.object(ifood_merchant, "channel_off", return_value=off):
        ifood_merchant.alert_store_write_failed(ifood_merchant.MerchantAPIError("negado", status=403))
        ifood_merchant.alert_store_write_failed(ifood_merchant.MerchantAPIError("negado", status=403))

    still_open = set(OperatorAlert.objects.filter(resolved_at__isnull=True).values_list("pk", flat=True))
    assert not still_open & {alert.pk for alert in old}
    assert still_open >= {alert.pk for alert in other_cause}
    assert OperatorAlert.objects.filter(type=pending, resolved_at__isnull=True).count() == 1
