"""Aceite da DEV-2026-265: o fluxo que parou vira aviso que chega a alguém (fatia 2 da #3960).

Dono, 03/12 (#3960): "Watchman, ou algo que o valha, deveria ter ciência de quando uma coisa pára
de funcionar". A fatia 1 (DEV-2026-230) cobre a porta que recusa; esta cobre a porta que se cala
(webhook sem entrega aceita há tantas horas de loja aberta) e o ``maintenance_worker`` que para,
vigiado pelo ``process_directives``. O aviso chega pelo mesmo canal (``OperatorAlert`` crítico,
e-mail crítico e sino do gerente) e some sozinho quando o fluxo volta. O contrato mora no
``## Contrato`` da frente.
"""

from __future__ import annotations

import importlib
import importlib.util
import logging
from datetime import UTC, datetime, timedelta

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.cache import cache
from django.core.management import call_command
from django.http import JsonResponse
from django.test import override_settings
from django.urls import include, path
from django.views.decorators.csrf import csrf_exempt
from shopman.utils.formatting import format_local

from shopman.backstage.models import OperatorAlert

pytestmark = pytest.mark.django_db

INICIO = datetime(2026, 12, 3, 17, 10, tzinfo=UTC)  # 14h10 na loja
PREFIXO_EFI = "Webhook efi falhou (sem entregas): "
MARCADOR_EFI = "\n\nDedupe: efi:sem_entregas"
MARCADOR_WORKER = "\n\nDedupe: directive_worker_stale:maintenance_worker"
CONDICAO = "flow_stopped"
TOPICO = "flow_watch.maintenance_worker"
ACAO_EFI = "Até lá, confira no app da Efí se o Pix caiu antes de entregar um pedido pago por Pix."
FECHO_DO_SINO = "Quem cuida do sistema também recebeu este aviso."
PROIBIDAS = ("—", "webhook", "servidor", "api", "token", "payload", "worker", "maintenance")


class Relogio:
    def __init__(self, agora: datetime):
        self.agora = agora

    def __call__(self) -> datetime:
        return self.agora

    def anda(self, **delta) -> None:
        self.agora = self.agora + timedelta(**delta)


@pytest.fixture(autouse=True)
def ambiente(settings):
    settings.SHOPMAN_EFI_WEBHOOK = {"webhook_token": "certo"}
    settings.SHOPMAN_ALERT_EMAIL = "avisos@example.com"
    settings.DEBUG = False
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def relogio(monkeypatch) -> Relogio:
    from django.utils import timezone

    r = Relogio(INICIO)
    monkeypatch.setattr(timezone, "now", r)
    return r


@pytest.fixture
def operacional(caplog):
    logger = logging.getLogger("shopman.operational")
    logger.addHandler(caplog.handler)
    previous = logger.level
    logger.setLevel(logging.INFO)
    yield caplog
    logger.removeHandler(caplog.handler)
    logger.setLevel(previous)


def _pessoa(nome: str, *, gerente: bool = True):
    user = get_user_model().objects.create_user(nome, password="x", is_staff=True, is_active=True)
    if gerente:
        user.user_permissions.add(Permission.objects.get(content_type__app_label="shop", codename="manage_orders"))
    return user


@pytest.fixture
def gerente():
    return _pessoa("gina")


@pytest.fixture
def gerente2():
    return _pessoa("gil")


@pytest.fixture
def balconista():
    return _pessoa("bia", gerente=False)


def _flow_watch():
    nome = "shopman.shop.services.flow_watch"
    assert importlib.util.find_spec(nome) is not None, f"contrato: {nome}"
    return importlib.import_module(nome)


def _loja(*, defaults=None, opening_hours: dict | None = None):
    from shopman.shop.models import Shop

    return Shop.objects.create(
        name="Loja",
        timezone="America/Sao_Paulo",
        opening_hours=opening_hours or {},
        defaults=defaults if defaults is not None else {},
    )


def _efi_ok(client):
    r = client.post(
        "/api/webhooks/efi/pix/?token=certo", data={"evento": "teste_webhook"}, content_type="application/json"
    )
    assert r.status_code == 200


def _efi_recusa(client):
    r = client.post("/api/webhooks/efi/pix/?token=errado", data={"pix": []}, content_type="application/json")
    assert r.status_code == 401


def _confere():
    from django.core.management import get_commands

    assert "check_stopped_flows" in get_commands(), "contrato: comando check_stopped_flows"
    call_command("check_stopped_flows")


def _ultima(provider: str):
    """A hora gravada da última entrega aceita do provedor, ou ``None`` sem linha."""
    from shopman.shop import models

    assert hasattr(models, "WatchedFlow"), "contrato: shopman.shop.models.WatchedFlow"
    linha = models.WatchedFlow.objects.filter(ref=f"webhook:{provider}").first()
    return linha.last_seen_at if linha is not None else None


def _silencios(provider: str = "efi"):
    return OperatorAlert.objects.filter(
        type="webhook_failed", message__startswith=f"Webhook {provider} falhou (sem entregas): "
    )


def _parados():
    return OperatorAlert.objects.filter(type="directive_worker_stale", message__endswith=MARCADOR_WORKER)


def _sinos(flow: str, user=None):
    from shopman.shop.models import UserNotification

    qs = UserNotification.objects.filter(source_condition=CONDICAO, source_ref=flow)
    return qs.filter(user=user) if user is not None else qs


def _um(qs):
    """O único registro da consulta: zero ou dois reprovam por asserção, não por exceção do ORM."""
    achados = list(qs[:2])
    assert len(achados) == 1, f"esperava um registro, achei {len(achados)}"
    return achados[0]


def _quando(instante: datetime) -> str:
    return format_local(instante, "%d/%m às {clock}")


def _registros(caplog, event: str):
    return [r for r in caplog.records if getattr(r, "event", None) == event]


def _sem_proibidas(sino) -> None:
    texto = f"{sino.title} {sino.message}".casefold()
    for palavra in PROIBIDAS:
        assert palavra not in texto, f"{palavra!r} no sino: {sino.title} | {sino.message}"


def _handler():
    from shopman.orderman import registry

    _flow_watch()
    handler = registry.get_directive_handler(TOPICO)
    assert handler is not None, f"contrato: handler registrado para {TOPICO}"
    return handler


def _vigia(status: str = "running"):
    from shopman.orderman.models import Directive

    return Directive.objects.create(topic=TOPICO, payload={}, status=status)


def _roda_vigia():
    """Uma volta do vigia perpétuo: a mesma Directive, tomada pelo worker, como em produção."""
    from shopman.orderman.models import Directive

    directive = Directive.objects.filter(topic=TOPICO).order_by("pk").first()
    if directive is None:
        directive = _vigia()
    else:
        directive.status = "running"
        directive.save(update_fields=["status"])
    _handler().handle(message=directive, ctx={})
    return directive


# ── De ponta a ponta: webhook calado ─────────────────────────────────────


def test_webhook_calado_abre_aviso_critico_email_fato_e_sino_e_a_entrega_fecha(
    client, relogio, operacional, gerente, gerente2, balconista
):
    from shopman.orderman.models import Directive

    from shopman.shop.directives import NOTIFICATION_SEND

    _efi_ok(client)
    relogio.anda(hours=23, minutes=59)
    _confere()
    assert not _silencios().exists()
    assert not _sinos("webhook:efi").exists()

    relogio.anda(minutes=1)
    _confere()

    aviso = _um(_silencios())
    assert aviso.severity == "critical"
    assert aviso.message.startswith(
        f"{PREFIXO_EFI}nenhuma entrega aceita desde {_quando(INICIO)}, e a loja já ficou aberta 24 h desde então."
    )
    assert aviso.message.endswith(MARCADOR_EFI)
    assert "Confira no painel do provedor se o webhook continua cadastrado e apontando para nós." in aviso.message
    assert 'desligue o vigia dela com {"efi": 0} em flow_watch.webhook_open_hours_by_provider' in aviso.message
    assert Directive.objects.filter(topic=NOTIFICATION_SEND, payload__alert_id=aviso.pk).count() == 1
    parou = _registros(operacional, "flow.stopped")
    assert len(parou) == 1
    assert parou[0].flow == "webhook:efi"
    assert parou[0].since == INICIO.isoformat()
    assert parou[0].threshold_hours == 24
    assert parou[0].levelno == logging.WARNING

    for pessoa in (gerente, gerente2):
        sino = _um(_sinos("webhook:efi", pessoa))
        assert sino.category == "system"
        assert sino.severity == "critical"
        assert sino.title == "Pix da Efí: nada chega ao sistema"
        assert sino.message.startswith(
            f"Desde {_quando(INICIO)}, nada chega de Pix da Efí, e a loja já ficou aberta 24 h desde então."
        )
        assert ACAO_EFI in sino.message
        assert FECHO_DO_SINO in sino.message
        _sem_proibidas(sino)
    assert not _sinos("webhook:efi", balconista).exists()

    relogio.anda(minutes=5)
    _confere()
    relogio.anda(minutes=5)
    _confere()
    assert _silencios().count() == 1
    assert _sinos("webhook:efi", gerente).count() == 1
    assert _sinos("webhook:efi", gerente2).count() == 1

    relogio.anda(minutes=1)
    _efi_ok(client)
    aviso.refresh_from_db()
    assert aviso.resolved_at is not None
    assert aviso.resolved_by == "sistema: webhook efi voltou a entregar"
    assert _um(_sinos("webhook:efi", gerente)).lifecycle == "resolved"
    assert _um(_sinos("webhook:efi", gerente2)).lifecycle == "resolved"
    assert [r.flow for r in _registros(operacional, "flow.resumed")] == ["webhook:efi"]


@csrf_exempt
def _ok(request):
    return JsonResponse({"ok": True}, status=200)


@csrf_exempt
def _redireciona(request):
    return JsonResponse({}, status=302)


@csrf_exempt
def _erro(request):
    return JsonResponse({}, status=500)


_PROVEDOR_LONGO = "p" * 73  # 80 do ref menos 8 de "webhook:" mais um: não cabe no campo


urlpatterns = [
    path("api/outra/acme/", _ok),
    path("api/webhooks/acme/events/", _ok),
    path("api/webhooks/acme/redirect/", _redireciona),
    path("api/webhooks/acme/erro/", _erro),
    path(f"api/webhooks/{_PROVEDOR_LONGO}/events/", _ok),
    path("", include("config.urls")),
]


def test_so_o_2xx_de_post_sob_webhooks_anota_movimento(client, relogio):
    flow_watch = _flow_watch()
    with override_settings(ROOT_URLCONF=__name__):
        _efi_recusa(client)
        assert client.get("/api/webhooks/efi/pix/").status_code == 200
        assert client.post("/api/outra/acme/", data="{}", content_type="application/json").status_code == 200
        assert (
            client.post("/api/webhooks/acme/redirect/", data="{}", content_type="application/json").status_code == 302
        )
        assert client.post("/api/webhooks/acme/erro/", data="{}", content_type="application/json").status_code == 500
        assert _ultima("acme") is None
        assert _ultima("efi") is None
        assert _ultima("outra") is None
        assert flow_watch.watched_providers() == []

        relogio.anda(hours=48)
        _confere()
        assert not OperatorAlert.objects.filter(message__contains="sem_entregas").exists()

        assert client.post("/api/webhooks/acme/events/", data="{}", content_type="application/json").status_code == 200
    assert _ultima("acme") == relogio.agora
    assert flow_watch.watched_providers() == ["acme"]

    relogio.anda(hours=24)
    _confere()
    assert _silencios("acme").count() == 1
    assert not _silencios("efi").exists()
    assert not _silencios("outra").exists()


def test_cache_perdido_depois_da_entrega_nao_apaga_o_rastro(client, relogio):
    _efi_ok(client)
    cache.clear()
    relogio.anda(hours=23, minutes=59)
    _confere()
    assert not _silencios().exists()
    relogio.anda(minutes=1)
    _confere()
    assert _silencios().count() == 1


def test_sino_que_levanta_no_2xx_nao_impede_o_fecho_nem_o_fato(client, relogio, operacional, gerente, monkeypatch):
    from shopman.shop.services.user_notifications import reconcile_user_notifications

    flow_watch = _flow_watch()
    _efi_ok(client)
    relogio.anda(hours=24)
    _confere()
    aviso = _um(_silencios())
    assert _um(_sinos("webhook:efi", gerente)).lifecycle != "resolved"
    original = flow_watch.resolve

    def _quebra(*args, **kwargs):
        raise RuntimeError("sino quebrou")

    monkeypatch.setattr(flow_watch, "resolve", _quebra)
    relogio.anda(minutes=1)
    _efi_ok(client)
    aviso.refresh_from_db()
    assert aviso.resolved_at is not None
    assert aviso.resolved_by == "sistema: webhook efi voltou a entregar"
    falhas = _registros(operacional, "flow_watch.check_failed")
    assert [r.flow for r in falhas] == ["webhook:efi"]
    assert all(r.levelno == logging.ERROR for r in falhas)
    assert [r.flow for r in _registros(operacional, "flow.resumed")] == ["webhook:efi"]

    monkeypatch.setattr(flow_watch, "resolve", original)
    reconcile_user_notifications(user=gerente)
    assert _um(_sinos("webhook:efi", gerente)).lifecycle == "resolved"


def test_fluxo_que_volta_sem_o_2xx_fecha_na_conferencia(relogio, operacional, gerente):
    flow_watch = _flow_watch()
    flow_watch.record_webhook_delivery("efi")
    relogio.anda(hours=24)
    assert flow_watch.check_webhooks() == 1
    aviso = _um(_silencios())
    relogio.anda(minutes=1)
    flow_watch.record_webhook_delivery("efi")
    assert flow_watch.check_webhooks() == 0
    aviso.refresh_from_db()
    assert aviso.resolved_at is not None
    assert aviso.resolved_by == "sistema: webhook efi voltou a entregar"
    assert _um(_sinos("webhook:efi", gerente)).lifecycle == "resolved"
    assert [r.flow for r in _registros(operacional, "flow.resumed")] == ["webhook:efi"]


def test_cache_perdido_com_o_aviso_aberto_mantem_aviso_e_sino(client, relogio, gerente):
    _efi_ok(client)
    relogio.anda(hours=24)
    _confere()
    aviso = _um(_silencios())
    cache.clear()
    relogio.anda(minutes=5)
    _confere()
    aviso.refresh_from_db()
    assert aviso.resolved_at is None
    assert _um(_sinos("webhook:efi", gerente)).lifecycle != "resolved"


def test_a_recusa_em_serie_que_nasce_depois_fecha_o_silencio(client, relogio, operacional, gerente):
    _efi_ok(client)
    relogio.anda(hours=24)
    _confere()
    aviso = _um(_silencios())
    for _ in range(5):
        _efi_recusa(client)
    serie = OperatorAlert.objects.filter(message__contains="Dedupe: efi:recusa_em_serie", resolved_at__isnull=True)
    assert serie.count() == 1
    relogio.anda(minutes=5)
    _confere()
    aviso.refresh_from_db()
    assert aviso.resolved_at is not None
    assert aviso.resolved_by == "sistema: a recusa em série do webhook efi já avisa"
    assert _um(_sinos("webhook:efi", gerente)).lifecycle == "resolved"
    assert serie.count() == 1
    assert not _registros(operacional, "flow.resumed")


def test_com_a_recusa_em_serie_aberta_o_silencio_nao_avisa_de_novo(client, relogio):
    _efi_ok(client)
    for _ in range(5):
        _efi_recusa(client)
    serie = OperatorAlert.objects.filter(message__contains="Dedupe: efi:recusa_em_serie", resolved_at__isnull=True)
    assert serie.count() == 1
    relogio.anda(hours=48)
    _confere()
    assert not _silencios().exists()


def test_anotar_que_levanta_nao_muda_o_status_e_nao_se_cala(client, monkeypatch, operacional):
    flow_watch = _flow_watch()

    def _quebra(provider):
        raise RuntimeError("anotação quebrou")

    monkeypatch.setattr(flow_watch, "record_webhook_delivery", _quebra)
    _efi_ok(client)
    falhas = _registros(operacional, "flow_watch.record_failed")
    assert falhas
    assert all(r.levelno == logging.ERROR and r.exc_info for r in falhas)


def test_observar_que_levanta_nao_impede_a_anotacao(client, relogio, monkeypatch):
    from shopman.shop.services import observability

    flow_watch = _flow_watch()

    def _quebra(*args, **kwargs):
        raise RuntimeError("observar quebrou")

    monkeypatch.setattr(observability, "observe_webhook_response", _quebra)
    _efi_ok(client)
    assert _ultima("efi") == relogio.agora
    assert flow_watch.watched_providers() == ["efi"]


# ── Pela função: limiares, loja aberta e anotação ────────────────────────


@pytest.mark.parametrize("cache_perdido", [False, True])
def test_limiar_por_provedor_e_zero_desliga_e_fecha(relogio, gerente, cache_perdido):
    flow_watch = _flow_watch()
    loja = _loja(defaults={"flow_watch": {"webhook_open_hours_by_provider": {"efi": 2}}})
    flow_watch.record_webhook_delivery("efi")
    relogio.anda(hours=1, minutes=59)
    assert flow_watch.check_webhooks() == 0
    assert not _silencios().exists()
    relogio.anda(minutes=1)
    assert flow_watch.check_webhooks() == 1
    aviso = _um(_silencios())
    assert "e a loja já ficou aberta 2 h desde então." in aviso.message

    if cache_perdido:
        cache.clear()
    loja.defaults = {"flow_watch": {"webhook_open_hours_by_provider": {"efi": 0}}}
    loja.save()
    assert flow_watch.check_webhooks() == 0
    aviso.refresh_from_db()
    assert aviso.resolved_at is not None
    assert aviso.resolved_by == "sistema: vigia do webhook efi desligado"
    assert _um(_sinos("webhook:efi", gerente)).lifecycle == "resolved"
    relogio.anda(hours=48)
    assert flow_watch.check_webhooks() == 0
    assert _silencios().filter(resolved_at__isnull=True).count() == 0


def test_limiar_geral_vale_para_todos(relogio):
    flow_watch = _flow_watch()
    _loja(defaults={"flow_watch": {"webhook_open_hours": 1}})
    flow_watch.record_webhook_delivery("efi")
    flow_watch.record_webhook_delivery("concierge")
    relogio.anda(hours=1)
    assert flow_watch.check_webhooks() == 2
    assert _silencios("efi").count() == 1
    assert _silencios("concierge").count() == 1


def test_limiar_geral_zero_desliga_todos_e_fecha(relogio, gerente):
    flow_watch = _flow_watch()
    loja = _loja(defaults={"flow_watch": {"webhook_open_hours": 1}})
    flow_watch.record_webhook_delivery("efi")
    flow_watch.record_webhook_delivery("acme")
    relogio.anda(hours=1)
    assert flow_watch.check_webhooks() == 2

    loja.defaults = {"flow_watch": {"webhook_open_hours": 0}}
    loja.save()
    assert flow_watch.check_webhooks() == 0
    for provider in ("efi", "acme"):
        aviso = _um(_silencios(provider))
        assert aviso.resolved_at is not None
        assert aviso.resolved_by == f"sistema: vigia do webhook {provider} desligado"
        assert _um(_sinos(f"webhook:{provider}", gerente)).lifecycle == "resolved"
    relogio.anda(hours=48)
    assert flow_watch.check_webhooks() == 0


@pytest.mark.parametrize(
    "defaults",
    [
        {"flow_watch": {"webhook_open_hours": "abc", "webhook_open_hours_by_provider": {"efi": "abc"}}},
        {"flow_watch": {"webhook_open_hours": -1, "webhook_open_hours_by_provider": {"efi": -1}}},
        {"flow_watch": {"webhook_open_hours": True, "webhook_open_hours_by_provider": {"efi": True}}},
        {"flow_watch": {"webhook_open_hours": 10**20, "webhook_open_hours_by_provider": {"efi": 10**20}}},
        {"flow_watch": []},
        {"flow_watch": {"webhook_open_hours_by_provider": []}},
    ],
    ids=["texto", "negativo", "bool", "enorme", "flow_watch-lista", "por-provedor-lista"],
)
def test_configuracao_torta_vale_o_padrao(relogio, defaults):
    flow_watch = _flow_watch()
    _loja(defaults=defaults)
    flow_watch.record_webhook_delivery("efi")
    relogio.anda(hours=23, minutes=59)
    assert flow_watch.check_webhooks() == 0
    relogio.anda(minutes=1)
    assert flow_watch.check_webhooks() == 1


@pytest.mark.parametrize("invalido", ["abc", -1, True, 10**20], ids=["texto", "negativo", "bool", "enorme"])
def test_entrada_torta_por_provedor_herda_o_limiar_geral(relogio, invalido):
    flow_watch = _flow_watch()
    _loja(defaults={"flow_watch": {"webhook_open_hours": 1, "webhook_open_hours_by_provider": {"efi": invalido}}})
    flow_watch.record_webhook_delivery("efi")
    relogio.anda(minutes=59)
    assert flow_watch.check_webhooks() == 0
    relogio.anda(minutes=1)
    assert flow_watch.check_webhooks() == 1


def test_limite_que_sobe_sem_entrega_nao_diz_que_voltou(relogio, operacional, gerente):
    flow_watch = _flow_watch()
    loja = _loja(defaults={"flow_watch": {"webhook_open_hours": 24}})
    flow_watch.record_webhook_delivery("efi")
    relogio.anda(hours=24)
    assert flow_watch.check_webhooks() == 1
    aviso = _um(_silencios())

    loja.defaults = {"flow_watch": {"webhook_open_hours": 48}}
    loja.save()
    relogio.anda(minutes=5)
    assert flow_watch.check_webhooks() == 0
    aviso.refresh_from_db()
    assert aviso.resolved_at is not None
    assert aviso.resolved_by == "sistema: limite do vigia do webhook efi mudou"
    assert _um(_sinos("webhook:efi", gerente)).lifecycle == "resolved"
    assert not _registros(operacional, "flow.resumed")


def test_provedor_que_levanta_nao_cala_os_outros(relogio, operacional, monkeypatch):
    from shopman.shop.services import business_calendar

    flow_watch = _flow_watch()
    flow_watch.record_webhook_delivery("acme")
    relogio.anda(minutes=1)
    flow_watch.record_webhook_delivery("efi")
    original = business_calendar.next_operational_deadline

    def _prazo(*args, **kwargs):
        if kwargs.get("now") == INICIO:
            raise RuntimeError("agenda quebrou para o acme")
        return original(*args, **kwargs)

    monkeypatch.setattr(business_calendar, "next_operational_deadline", _prazo)
    relogio.anda(hours=24)
    assert flow_watch.check_webhooks() == 1
    assert _silencios("efi").count() == 1
    falhas = _registros(operacional, "flow_watch.check_failed")
    assert [r.flow for r in falhas] == ["webhook:acme"]
    assert all(r.levelno == logging.ERROR for r in falhas)


TODO_DIA = {
    dia: {"open": "09:00", "close": "18:00"}
    for dia in ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
}


def test_o_silencio_se_conta_em_horas_de_loja_aberta(relogio):
    flow_watch = _flow_watch()
    _loja(defaults={"flow_watch": {"webhook_open_hours": 2}}, opening_hours=TODO_DIA)
    relogio.agora = datetime(2026, 12, 3, 20, 0, tzinfo=UTC)  # 17h na loja
    entrega = relogio.agora
    flow_watch.record_webhook_delivery("efi")

    relogio.agora = datetime(2026, 12, 4, 11, 59, tzinfo=UTC)  # 8h59 do dia seguinte
    assert flow_watch.check_webhooks() == 0
    relogio.agora = datetime(2026, 12, 4, 12, 59, tzinfo=UTC)  # 9h59
    assert flow_watch.check_webhooks() == 0
    relogio.agora = datetime(2026, 12, 4, 13, 0, tzinfo=UTC)  # 10h: uma hora ontem, uma hoje
    assert flow_watch.check_webhooks() == 1
    assert f"nenhuma entrega aceita desde {_quando(entrega)}," in _um(_silencios()).message


def test_sem_prazo_na_agenda_nao_avisa(relogio):
    flow_watch = _flow_watch()
    # 200 h de loja aberta passam de 14 expedientes de 9 h: a agenda não acha o prazo.
    _loja(defaults={"flow_watch": {"webhook_open_hours": 200}}, opening_hours=TODO_DIA)
    flow_watch.record_webhook_delivery("efi")
    relogio.anda(days=60)
    assert flow_watch.check_webhooks() == 0
    assert not _silencios().exists()


def test_anotacao_regrava_so_depois_de_um_minuto_e_registra_uma_vez(relogio):
    flow_watch = _flow_watch()
    from shopman.shop.models import WatchedFlow

    flow_watch.record_webhook_delivery("efi")
    relogio.anda(seconds=59)
    flow_watch.record_webhook_delivery("efi")
    assert _ultima("efi") == INICIO
    relogio.anda(seconds=1)
    flow_watch.record_webhook_delivery("efi")
    assert _ultima("efi") == INICIO + timedelta(seconds=60)
    relogio.anda(seconds=10)
    cache.clear()
    flow_watch.record_webhook_delivery("efi")
    assert _ultima("efi") == INICIO + timedelta(seconds=70)
    flow_watch.record_webhook_delivery("stripe")
    assert WatchedFlow.objects.filter(ref="webhook:efi").count() == 1
    assert flow_watch.watched_providers() == ["efi", "stripe"]


def test_com_a_vez_tomada_a_conferencia_nao_cria_e_solta_cria(relogio, gerente):
    from shopman.orderman import worker_heartbeat

    flow_watch = _flow_watch()
    flow_watch.record_webhook_delivery("efi")
    worker_heartbeat.beat("maintenance_worker")
    relogio.anda(hours=24)

    cache.set("flow_watch:alerting:webhook:efi", 1, 60)
    assert flow_watch.check_webhooks() == 0
    assert not _silencios().exists()
    assert not _sinos("webhook:efi", gerente).exists()
    cache.delete("flow_watch:alerting:webhook:efi")
    assert flow_watch.check_webhooks() == 1
    assert _silencios().count() == 1

    cache.set("flow_watch:alerting:worker:maintenance_worker", 1, 60)
    assert flow_watch.check_maintenance_worker() == 0
    assert not _parados().exists()
    cache.delete("flow_watch:alerting:worker:maintenance_worker")
    assert flow_watch.check_maintenance_worker() == 1
    assert _parados().count() == 1


@pytest.mark.parametrize(
    ("horas", "abre_em"), [(8760, timedelta(hours=8760)), (8761, timedelta(hours=24))], ids=["teto", "acima"]
)
def test_teto_das_horas(relogio, horas, abre_em):
    flow_watch = _flow_watch()
    _loja(defaults={"flow_watch": {"webhook_open_hours": horas}})
    flow_watch.record_webhook_delivery("efi")
    relogio.agora = INICIO + abre_em - timedelta(minutes=1)
    assert flow_watch.check_webhooks() == 0
    relogio.agora = INICIO + abre_em
    assert flow_watch.check_webhooks() == 1


@pytest.mark.parametrize(("minutos", "abre_em"), [(10080, 10080), (10081, 60)], ids=["teto", "acima"])
def test_teto_dos_minutos(relogio, minutos, abre_em):
    from shopman.orderman import worker_heartbeat

    flow_watch = _flow_watch()
    _loja(defaults={"flow_watch": {"maintenance_worker_minutes": minutos}})
    worker_heartbeat.beat("maintenance_worker")
    relogio.agora = INICIO + timedelta(minutes=abre_em - 1)
    assert flow_watch.check_maintenance_worker() == 0
    relogio.agora = INICIO + timedelta(minutes=abre_em)
    assert flow_watch.check_maintenance_worker() == 1


def test_rotulo_e_acao_de_outros_provedores(relogio, gerente):
    flow_watch = _flow_watch()
    flow_watch.record_webhook_delivery("concierge")
    flow_watch.record_webhook_delivery("acme")
    relogio.anda(hours=24)
    flow_watch.check_webhooks()

    concierge = _um(_sinos("webhook:concierge", gerente))
    assert concierge.title == "Mensagens do WhatsApp: nada chega ao sistema"
    assert "Até lá, responda os clientes pelo Live Chat do ManyChat." in concierge.message
    acme = _um(_sinos("webhook:acme", gerente))
    assert acme.title == "Acme: nada chega ao sistema"
    assert acme.message.startswith(f"Desde {_quando(INICIO)}, nada chega de acme,")
    assert "Não há o que fazer no balcão." in acme.message
    for sino in (concierge, acme):
        _sem_proibidas(sino)


def test_aviso_resolvido_no_admin_fecha_o_sino_na_leitura(relogio, gerente):
    from shopman.backstage.services.alerts import resolve_alerts_matching
    from shopman.shop.services.user_notifications import reconcile_user_notifications

    flow_watch = _flow_watch()
    flow_watch.record_webhook_delivery("efi")
    relogio.anda(hours=24)
    flow_watch.check_webhooks()
    assert _um(_sinos("webhook:efi", gerente)).lifecycle == "unseen"
    resolve_alerts_matching("webhook_failed", message_contains="Dedupe: efi:sem_entregas", actor="gina")
    reconcile_user_notifications(user=gerente)
    assert _um(_sinos("webhook:efi", gerente)).lifecycle == "resolved"


# ── O maintenance_worker, vigiado pelo process_directives ────────────────


def test_maintenance_worker_parado_abre_aviso_e_sino_e_volta_fecha(relogio, operacional, gerente):
    from shopman.orderman import worker_heartbeat

    worker_heartbeat.beat("maintenance_worker")
    relogio.anda(minutes=59)
    _roda_vigia()
    assert not _parados().exists()

    relogio.anda(minutes=1)
    _roda_vigia()
    aviso = _um(_parados())
    assert aviso.severity == "critical"
    assert aviso.message.startswith(f"O maintenance_worker não roda um ciclo desde {_quando(INICIO)} (limite: 60 min).")
    parou = _registros(operacional, "flow.stopped")
    assert [r.flow for r in parou] == ["worker:maintenance_worker"]
    assert parou[0].threshold_minutes == 60
    assert parou[0].levelno == logging.WARNING
    sino = _um(_sinos("worker:maintenance_worker", gerente))
    assert sino.title == "Rotinas automáticas do sistema: paradas"
    assert sino.severity == "critical"
    assert sino.message.startswith(f"Desde {_quando(INICIO)}, as rotinas automáticas do sistema não rodam:")
    assert "Não há o que fazer no balcão." in sino.message
    _sem_proibidas(sino)

    relogio.anda(minutes=5)
    _roda_vigia()
    assert _parados().count() == 1
    assert _sinos("worker:maintenance_worker", gerente).count() == 1

    relogio.anda(minutes=1)
    worker_heartbeat.beat("maintenance_worker")
    _roda_vigia()
    aviso.refresh_from_db()
    assert aviso.resolved_at is not None
    assert aviso.resolved_by == "sistema: o maintenance_worker voltou a rodar"
    assert _um(_sinos("worker:maintenance_worker", gerente)).lifecycle == "resolved"
    assert [r.flow for r in _registros(operacional, "flow.resumed")] == ["worker:maintenance_worker"]


@pytest.mark.parametrize("invalido", ["abc", -1, True], ids=["texto", "negativo", "bool"])
def test_minutos_tortos_valem_o_padrao(relogio, invalido):
    from shopman.orderman import worker_heartbeat

    flow_watch = _flow_watch()
    _loja(defaults={"flow_watch": {"maintenance_worker_minutes": invalido}})
    worker_heartbeat.beat("maintenance_worker")
    relogio.anda(minutes=59)
    assert flow_watch.check_maintenance_worker() == 0
    relogio.anda(minutes=1)
    assert flow_watch.check_maintenance_worker() == 1


def test_batimento_perdido_com_o_aviso_aberto_mantem_aviso_e_sino(relogio, gerente):
    from shopman.orderman import worker_heartbeat

    worker_heartbeat.beat("maintenance_worker")
    relogio.anda(minutes=60)
    _roda_vigia()
    aviso = _um(_parados())
    cache.clear()
    relogio.anda(minutes=5)
    _roda_vigia()
    aviso.refresh_from_db()
    assert aviso.resolved_at is None
    assert _um(_sinos("worker:maintenance_worker", gerente)).lifecycle != "resolved"


def test_sem_batimento_ou_com_limiar_zero_o_vigia_nao_avisa(relogio):
    from shopman.orderman import worker_heartbeat

    relogio.anda(hours=3)
    _roda_vigia()
    assert not _parados().exists()

    _loja(defaults={"flow_watch": {"maintenance_worker_minutes": 0}})
    worker_heartbeat.beat("maintenance_worker")
    relogio.anda(hours=3)
    _roda_vigia()
    assert not _parados().exists()


def test_limiar_zero_do_worker_fecha_o_aviso_aberto(relogio, gerente):
    from shopman.orderman import worker_heartbeat

    loja = _loja()
    worker_heartbeat.beat("maintenance_worker")
    relogio.anda(minutes=60)
    _roda_vigia()
    aviso = _um(_parados())

    loja.defaults = {"flow_watch": {"maintenance_worker_minutes": 0}}
    loja.save()
    relogio.anda(minutes=5)
    _roda_vigia()
    aviso.refresh_from_db()
    assert aviso.resolved_at is not None
    assert aviso.resolved_by == "sistema: vigia do maintenance_worker desligado"
    assert _um(_sinos("worker:maintenance_worker", gerente)).lifecycle == "resolved"


def test_limite_do_worker_que_sobe_sem_batimento_nao_diz_que_voltou(relogio, operacional, gerente):
    from shopman.orderman import worker_heartbeat

    loja = _loja()
    worker_heartbeat.beat("maintenance_worker")
    relogio.anda(minutes=60)
    _roda_vigia()
    aviso = _um(_parados())

    loja.defaults = {"flow_watch": {"maintenance_worker_minutes": 120}}
    loja.save()
    relogio.anda(minutes=5)
    _roda_vigia()
    aviso.refresh_from_db()
    assert aviso.resolved_at is not None
    assert aviso.resolved_by == "sistema: limite do vigia do maintenance_worker mudou"
    assert _um(_sinos("worker:maintenance_worker", gerente)).lifecycle == "resolved"
    assert not _registros(operacional, "flow.resumed")


def test_limiar_do_worker_configurado_e_enorme(relogio):
    from shopman.orderman import worker_heartbeat

    loja = _loja(defaults={"flow_watch": {"maintenance_worker_minutes": 5}})
    worker_heartbeat.beat("maintenance_worker")
    relogio.anda(minutes=6)
    _roda_vigia()
    aviso = _um(_parados())
    assert aviso.message.startswith(f"O maintenance_worker não roda um ciclo desde {_quando(INICIO)} (limite: 5 min).")

    aviso.delete()
    loja.defaults = {"flow_watch": {"maintenance_worker_minutes": 10**20}}
    loja.save()
    worker_heartbeat.beat("maintenance_worker")
    relogio.anda(minutes=59)
    _roda_vigia()
    assert not _parados().exists()
    relogio.anda(minutes=1)
    _roda_vigia()
    assert _um(_parados()).message.startswith(
        f"O maintenance_worker não roda um ciclo desde {_quando(relogio.agora - timedelta(minutes=60))} (limite: 60 min)."
    )


# ── O ciclo concluído e as partidas, vigiados de fora do worker (#5737) ──


#: O cão de guarda do worker, mudo: o teste não dorme nem mata o processo.
_CaoMudo = type("_CaoMudo", (), {"__init__": lambda self, name: None, "start": lambda self: self, "stop": lambda self: None})


@pytest.fixture
def worker(monkeypatch):
    """O worker de verdade, sem o laço: `parte` é uma partida, `ciclo` um ciclo inteiro, `batida` um passo rápido."""
    from shopman.shop.management.commands import maintenance_worker as mw

    monkeypatch.setattr(mw, "MAINTENANCE_COMMANDS", [])
    monkeypatch.setattr(mw, "Watchdog", _CaoMudo)
    monkeypatch.setattr(mw.Command, "_loop", lambda self, interval, once: None)

    class Worker:
        parte = staticmethod(lambda: mw.Command().handle(interval=300, once=False))
        ciclo = staticmethod(lambda: mw.Command()._run_cycle())
        batida = staticmethod(lambda: mw.Command()._beat())

    return Worker


def test_o_worker_vivo_que_nao_conclui_o_ciclo_avisa_o_gestor_e_o_ciclo_fecha(relogio, worker, gerente, operacional):
    """22/12: o relay calou às 17h45 e o aviso veio às 18h40; o batimento seguia nos passos rápidos."""
    worker.parte()
    worker.ciclo()
    for _ in range(30):  # 15 min de passos rápidos, nenhum ciclo concluído
        relogio.anda(seconds=30)
        worker.batida()
    _roda_vigia()
    assert not _parados().exists()

    relogio.anda(seconds=30)
    worker.batida()
    _roda_vigia()
    aviso = _um(_parados())
    assert aviso.message.startswith(f"O maintenance_worker não conclui um ciclo desde {_quando(INICIO)} (limite: 15 min)")
    sino = _um(_sinos("worker:maintenance_worker", gerente))
    assert sino.message.startswith(f"Desde {_quando(INICIO)}, as rotinas automáticas do sistema começam e não terminam:")
    _sem_proibidas(sino)
    parou = _registros(operacional, "flow.stopped")  # o fato diz o gatilho: o último ciclo concluído, 15 min
    assert [(r.since, r.threshold_minutes) for r in parou] == [(INICIO.isoformat(), 15)]

    relogio.anda(minutes=1)
    worker.ciclo()
    _roda_vigia()
    aviso.refresh_from_db()
    assert aviso.resolved_at is not None
    assert _um(_sinos("worker:maintenance_worker", gerente)).lifecycle == "resolved"


def test_duas_partidas_em_30_min_sem_ciclo_concluido_avisam(relogio, worker, gerente, operacional, monkeypatch):
    worker.parte()
    worker.batida()  # o ciclo começa (o batimento sai na entrada) e o processo morre no meio
    relogio.anda(minutes=4)
    worker.parte()
    worker.batida()
    relogio.anda(minutes=1)
    _roda_vigia()
    aviso = _um(_parados())
    assert aviso.message.startswith(f"O maintenance_worker partiu 2 vezes desde {_quando(INICIO)} sem concluir um ciclo")
    assert _um(_sinos("worker:maintenance_worker", gerente)).message.startswith(
        f"Desde {_quando(INICIO)}, as rotinas automáticas do sistema reiniciam sem terminar uma volta:"
    )
    assert [r.threshold_minutes for r in _registros(operacional, "flow.stopped")] == [30]

    relogio.anda(minutes=4)  # o mesmo ciclo termina, sem batimento novo no fim: voltou, não "o limite mudou"
    monkeypatch.setattr("shopman.orderman.worker_heartbeat.beat", lambda name: None)
    worker.ciclo()
    _roda_vigia()
    aviso.refresh_from_db()
    assert aviso.resolved_by == "sistema: o maintenance_worker voltou a rodar"
    assert [r.flow for r in _registros(operacional, "flow.resumed")] == ["worker:maintenance_worker"]


def test_sem_ciclo_concluido_o_aviso_das_partidas_nao_fecha_quando_elas_saem_da_janela(
    relogio, worker, gerente, monkeypatch
):
    """#5768: o aviso fecha com um ciclo concluído depois dele; a prova que envelhece não o fecha."""
    worker.parte()
    worker.batida()
    relogio.anda(minutes=4)
    worker.parte()
    worker.batida()
    relogio.anda(minutes=1)
    _roda_vigia()
    aviso = _um(_parados())

    for _ in range(6):  # t10 a t35: o processo bate nos passos rápidos e nenhum ciclo conclui
        relogio.anda(minutes=5)
        worker.batida()
        _roda_vigia()
    relogio.anda(minutes=1)  # t36: as duas partidas já saíram da janela de 30 min
    worker.batida()
    _roda_vigia()
    aviso.refresh_from_db()
    assert aviso.resolved_at is None, "o aviso fechou porque as partidas envelheceram, sem ciclo concluído"
    assert _um(_sinos("worker:maintenance_worker", gerente)).lifecycle != "resolved"

    relogio.anda(minutes=1)
    monkeypatch.setattr("shopman.orderman.worker_heartbeat.beat", lambda name: None)
    worker.ciclo()
    _roda_vigia()
    aviso.refresh_from_db()
    assert aviso.resolved_by == "sistema: o maintenance_worker voltou a rodar"


def test_deploys_saudaveis_nao_avisam(relogio, worker, gerente):
    for _ in range(3):  # três deploys em 30 min, cada partida conclui o primeiro ciclo
        worker.parte()
        worker.ciclo()
        relogio.anda(minutes=10)
        worker.batida()
        _roda_vigia()
    assert not _parados().exists()
    assert not _sinos("worker:maintenance_worker", gerente).exists()


def test_o_vigia_volta_a_fila_mesmo_quando_a_conferencia_levanta(relogio, monkeypatch, operacional):
    flow_watch = _flow_watch()

    def _quebra(*args, **kwargs):
        raise RuntimeError("conferência quebrou")

    monkeypatch.setattr(flow_watch, "check_maintenance_worker", _quebra)
    directive = _roda_vigia()
    directive.refresh_from_db()
    assert directive.status == "queued"
    assert directive.attempts == 0
    assert directive.available_at == INICIO + timedelta(minutes=5)
    falhas = _registros(operacional, "flow_watch.check_failed")
    assert [r.flow for r in falhas] == ["worker:maintenance_worker"]
    assert all(r.levelno == logging.ERROR for r in falhas)


def test_a_duplicata_do_vigia_nao_confere(relogio):
    from shopman.orderman import worker_heartbeat

    worker_heartbeat.beat("maintenance_worker")
    relogio.anda(hours=2)
    _vigia(status="queued")
    duplicata = _vigia()
    _handler().handle(message=duplicata, ctx={})
    assert not _parados().exists()


def test_check_stopped_flows_arma_o_vigia_uma_vez_e_roda_no_ciclo(relogio):
    from shopman.orderman.models import Directive

    from shopman.shop.management.commands.maintenance_worker import MAINTENANCE_COMMANDS

    _confere()
    vigia = _um(Directive.objects.filter(topic=TOPICO))
    assert vigia.status == "queued"
    assert vigia.available_at == INICIO + timedelta(minutes=5)
    _confere()
    assert Directive.objects.filter(topic=TOPICO).count() == 1
    _handler()

    nomes = [entrada[0] if isinstance(entrada, tuple) else entrada for entrada in MAINTENANCE_COMMANDS]
    assert "check_stopped_flows" in nomes
    assert nomes.index("check_stopped_flows") == nomes.index("reconcile_ifood_orders") + 1


def test_armar_que_levanta_nao_cala_a_conferencia_dos_webhooks(relogio, monkeypatch, operacional):
    flow_watch = _flow_watch()

    def _quebra():
        raise RuntimeError("armar quebrou")

    monkeypatch.setattr(flow_watch, "ensure_maintenance_watch", _quebra)
    flow_watch.record_webhook_delivery("efi")
    relogio.anda(hours=24)
    _confere()
    assert _silencios().count() == 1
    falhas = _registros(operacional, "flow_watch.arm_failed")
    assert falhas
    assert all(r.levelno == logging.ERROR for r in falhas)


# ── As bordas que a ficha aprovada não prometia (DEV-2026-1083, #4486) ────


def _provedores_das_rotas() -> set[str]:
    """O primeiro segmento de cada rota sob ``api/webhooks/``: o provedor que o vigia anota."""
    from django.urls import get_resolver

    prefixo = "api/webhooks/"
    achados: set[str] = set()

    def _anda(resolver, ate: str = "") -> None:
        for padrao in resolver.url_patterns:
            caminho = ate + str(padrao.pattern)
            if hasattr(padrao, "url_patterns"):
                _anda(padrao, caminho)
            elif caminho.startswith(prefixo):
                provedor = caminho[len(prefixo) :].split("/", 1)[0].lstrip("^")
                if provedor and not provedor.startswith("<"):
                    achados.add(provedor)

    _anda(get_resolver())
    return achados


def test_provedor_das_rotas_cabe_no_ref_do_fluxo_vigiado(relogio):
    from shopman.shop.models import WatchedFlow

    limite = WatchedFlow._meta.get_field("ref").max_length - len("webhook:")
    provedores = _provedores_das_rotas()
    assert provedores, "contrato: há rotas sob api/webhooks/"
    longos = sorted(provedor for provedor in provedores if len(provedor) > limite)
    assert not longos, (
        f"provedor de rota maior que {limite} caracteres: {longos}; o ref do WatchedFlow cortaria o nome"
    )


def test_limiar_geral_zero_vence_o_limiar_por_provedor(relogio, gerente):
    """``webhook_open_hours: 0`` desliga todos: um limiar por provedor esquecido não reacende o vigia."""
    flow_watch = _flow_watch()
    loja = _loja(
        defaults={"flow_watch": {"webhook_open_hours": 2, "webhook_open_hours_by_provider": {"efi": 2}}}
    )
    flow_watch.record_webhook_delivery("efi")
    relogio.anda(hours=2)
    assert flow_watch.check_webhooks() == 1
    aviso = _um(_silencios())

    loja.defaults = {"flow_watch": {"webhook_open_hours": 0, "webhook_open_hours_by_provider": {"efi": 2}}}
    loja.save()
    assert flow_watch.check_webhooks() == 0
    aviso.refresh_from_db()
    assert aviso.resolved_at is not None
    assert aviso.resolved_by == "sistema: vigia do webhook efi desligado"
    assert _um(_sinos("webhook:efi", gerente)).lifecycle == "resolved"


def test_watched_providers_ordena_pelo_nome_e_nao_pela_criacao(relogio):
    flow_watch = _flow_watch()
    flow_watch.record_webhook_delivery("stripe")
    relogio.anda(seconds=61)
    flow_watch.record_webhook_delivery("efi")
    assert flow_watch.watched_providers() == ["efi", "stripe"]


def test_aviso_que_nao_nasce_nao_abre_sino_nem_fato_e_a_vez_solta(
    relogio, operacional, gerente
):
    from unittest.mock import patch

    flow_watch = _flow_watch()
    flow_watch.record_webhook_delivery("efi")
    relogio.anda(hours=24)

    # O banco do aviso piscou: quebra a camada de baixo, e o código de verdade decide.
    with patch("shopman.shop.adapters.alert.create", side_effect=RuntimeError("banco piscou")) as grava:
        assert flow_watch.check_webhooks() == 0
    assert grava.call_count == 1
    assert not _silencios().exists()
    assert not _sinos("webhook:efi", gerente).exists()
    assert not _registros(operacional, "flow.stopped")
    assert cache.get("flow_watch:alerting:webhook:efi") is None

    assert flow_watch.check_webhooks() == 1
    assert _silencios().count() == 1
    assert _um(_sinos("webhook:efi", gerente))


def test_o_vigia_volta_a_fila_depois_de_uma_conferencia_boa(relogio):
    from shopman.orderman import worker_heartbeat

    worker_heartbeat.beat("maintenance_worker")
    directive = _roda_vigia()
    directive.refresh_from_db()
    assert directive.status == "queued"
    assert directive.attempts == 0
    assert directive.available_at == INICIO + timedelta(minutes=5)
    assert not _parados().exists()


def test_check_stopped_flows_com_vigia_em_running_nao_arma_outro(relogio):
    from shopman.orderman.models import Directive

    _confere()
    vigia = _um(Directive.objects.filter(topic=TOPICO))
    vigia.status = "running"
    vigia.save(update_fields=["status"])
    _confere()
    assert Directive.objects.filter(topic=TOPICO).count() == 1
    assert Directive.objects.get(pk=vigia.pk).status == "running"


# ── A lacuna que restou da auditoria #4485 ───────────────────────────────


def test_post_200_de_provedor_maior_que_o_ref_nao_grava_ref_invalido(client, relogio, operacional):
    """Um provedor que não cabe no ``ref`` não pode ser anotado em silêncio.

    O ``WatchedFlow.ref`` comporta 80 caracteres; o caminho ``/api/webhooks/<provider>/``
    aceita um segmento maior. Antes, o 2xx gravava ``webhook:<provider>`` acima do limite
    (no PostgreSQL o banco recusava a linha e o fluxo ficava fora do vigia); agora a
    anotação recusa antes de gravar e o middleware registra ``flow_watch.record_failed``,
    sem mudar o 200.
    """
    from shopman.shop.models import WatchedFlow

    flow_watch = _flow_watch()
    limite = WatchedFlow._meta.get_field("ref").max_length - len("webhook:")
    provider = "p" * (limite + 1)
    with override_settings(ROOT_URLCONF=__name__):
        resposta = client.post(f"/api/webhooks/{provider}/events/", data="{}", content_type="application/json")

    assert resposta.status_code == 200
    assert not WatchedFlow.objects.filter(ref__startswith="webhook:").exists()
    assert provider not in flow_watch.watched_providers()
    assert cache.get(f"flow_watch:recorded:{provider}") is None
    falhas = _registros(operacional, "flow_watch.record_failed")
    assert [registro.provider for registro in falhas] == [provider]
    assert all(registro.levelno == logging.ERROR for registro in falhas)
