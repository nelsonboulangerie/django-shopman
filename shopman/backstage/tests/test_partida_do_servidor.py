"""O servidor que sobe de novo sem deploy deixa o fato gravado (DEV-2026-1686).

Em 26/12/2026, à 1h14, a plataforma trocou o ``web-operator`` sozinha, e nenhum registro ficou.
"""

from __future__ import annotations

import runpy
import socket
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from django.apps import apps
from django.utils import timezone

from shopman.backstage.models import OperatorAlert
from shopman.shop.services import business_calendar

pytestmark = pytest.mark.django_db
FIRST, SWAPPED, NEXT_DEPLOY = "web-operator-77dd8684fc-zs5kf", "web-operator-77dd8684fc-8vkf5", "web-operator-5b8ddb6bf-z8htp"


@pytest.fixture
def boot(monkeypatch):
    """Sobe o servidor como o daphne sobe: carrega ``config.asgi`` na máquina ``host``."""
    monkeypatch.setattr("config.gc_tuning.tune_gc_after_boot", lambda: None)
    clock = SimpleNamespace(now=timezone.make_aware(datetime(2026, 12, 26, 10, 0)), shop_open=True)
    monkeypatch.setattr(timezone, "now", lambda: clock.now)
    monkeypatch.setattr(
        business_calendar, "current_business_state", lambda *, now=None, shop=None: SimpleNamespace(is_open=clock.shop_open)
    )

    def _boot(host, *, shop_open=True, after=timedelta(hours=1)):
        clock.now, clock.shop_open = clock.now + after, shop_open
        monkeypatch.setattr(socket, "gethostname", lambda: host)
        runpy.run_module("config.asgi")

    return _boot


def _starts():
    assert "serverstart" in apps.all_models["backstage"], "o servidor sobe e nada fica gravado"
    return list(apps.get_model("backstage", "ServerStart").objects.order_by("started_at"))


def _alerts():
    return list(OperatorAlert.objects.filter(type="server_restarted"))


def test_subiu_de_novo_no_mesmo_deploy_e_fora_de_deploy_e_a_versao_nova_nao(boot):
    for host in (FIRST, SWAPPED, NEXT_DEPLOY, NEXT_DEPLOY):  # a última: a mesma máquina, reiniciada
        boot(host, shop_open=False)
    assert [(start.host, start.out_of_deploy) for start in _starts()] == [
        (FIRST, False), (SWAPPED, True), (NEXT_DEPLOY, False), (NEXT_DEPLOY, True),
    ]
    assert timezone.localtime(_starts()[1].started_at).strftime("%d/%m %H:%M") == "26/12 12:00"
    assert _alerts() == [], "avisou com a loja fechada"


def test_o_outro_servidor_nao_se_confunde_com_este(boot):
    boot(FIRST)
    boot("web-storefront-77dd8684fc-g5wc2")
    boot("web-storefront-77dd8684fc-aaaaa")
    assert [(start.component, start.out_of_deploy) for start in _starts()] == [
        ("web-operator", False), ("web-storefront", False), ("web-storefront", True),
    ]
    assert _alerts() == [], "o aviso é do servidor do Gestor, do PDV e da Cozinha"


def test_com_a_loja_aberta_avisa_uma_vez_no_dia(boot):
    boot(FIRST)
    boot(SWAPPED)
    boot(FIRST)
    assert [start.out_of_deploy for start in _starts()] == [False, True, True]
    assert [alert.severity for alert in _alerts()] == ["warning"]
    assert "subiu de novo às 12h, com a loja aberta" in _alerts()[0].message
    boot(SWAPPED, after=timedelta(days=1))
    assert len(_alerts()) == 2


def test_o_aviso_chega_ao_gerente_com_botao_e_fecha_quando_o_dia_vira(boot, monkeypatch):
    from shopman.backstage.projections.alerts import alert_home
    from shopman.backstage.services.alerts import list_active_alerts
    from shopman.shop.handlers.alert_resolution import resolve_alerts_ended_by_fact

    boot(FIRST)
    boot(SWAPPED)
    assert [alert.type for alert in list_active_alerts(scope="orders")] == ["server_restarted"]
    assert alert_home("server_restarted") == ("orders", "/", "Conferir os pedidos")
    OperatorAlert.objects.update(created_at=timezone.now())
    resolve_alerts_ended_by_fact()
    assert [alert.resolved_at for alert in _alerts()] == [None], "fechou no mesmo dia"
    tomorrow = timezone.now() + timedelta(days=1)
    monkeypatch.setattr(timezone, "now", lambda: tomorrow)
    resolve_alerts_ended_by_fact()
    assert _alerts()[0].resolved_at is not None


def test_maquina_sem_o_deploy_no_nome_fica_gravada_e_nao_julga(boot):
    boot("a1b2c3d4e5f6")
    boot("a1b2c3d4e5f6")
    assert [(start.component, start.host, start.out_of_deploy) for start in _starts()] == [
        ("desconhecido", "a1b2c3d4e5f6", False)
    ] * 2


def test_o_registro_que_falha_nao_impede_o_servidor_de_subir(boot, monkeypatch):
    boot(FIRST)
    assert len(_starts()) == 1
    monkeypatch.setattr(business_calendar, "current_business_state", lambda **kwargs: 1 / 0)
    boot(SWAPPED)
    assert len(_starts()) == 1


def test_em_desenvolvimento_nao_registra(boot, settings):
    settings.DEBUG = True
    boot(FIRST)
    assert _starts() == []
