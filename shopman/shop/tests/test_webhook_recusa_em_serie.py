"""Aceite da DEV-2026-230: recusa em série num webhook de entrada vira aviso que chega a alguém.

Dono, 03/12 (#3960): "Watchman, ou algo que o valha, deveria ter ciência de quando uma coisa pára
de funcionar". Jornada aprovada em 07/12 com a opção B, "B: e sino do gerente". Na quinta recusa
seguida (401, 403 ou 5xx) do mesmo provedor nasce o ``webhook_failed`` crítico no Admin (com o
e-mail de alerta crítico) e o aviso no sino de quem tem ``shop.manage_orders``; os dois somem
quando o provedor volta a entregar. O contrato mora no ``## Contrato`` da frente.
"""

from __future__ import annotations

import logging
import time
from datetime import UTC, datetime, timedelta

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.cache import cache
from django.http import JsonResponse
from django.test import override_settings
from django.urls import include, path
from django.views.decorators.csrf import csrf_exempt
from shopman.utils.formatting import format_local

from shopman.backstage.models import OperatorAlert

pytestmark = pytest.mark.django_db

INICIO = datetime(2026, 12, 2, 17, 10, tzinfo=UTC)  # 14h10 na loja
PREFIXO_EFI = "Webhook efi falhou (recusa em série): "
ACAO_CREDENCIAL = (
    "Confira o segredo deste webhook no painel do provedor e no cofre: o que ele manda não confere com o nosso."
)
CONDICAO = "webhook_rejection_series"
PROIBIDAS = ("\u2014", "webhook", "servidor", "api", "token", "payload")

ROTULOS = {
    "efi": ("Pix da Efí", "Até lá, confira no app da Efí se o Pix caiu antes de entregar um pedido pago por Pix."),
    "stripe": (
        "pagamentos com cartão da Stripe",
        "Até lá, confira no painel da Stripe se o pagamento entrou antes de entregar um pedido pago com cartão.",
    ),
    "ifood": ("pedidos do iFood", "Até lá, acompanhe os pedidos pelo Gestor de Pedidos do iFood."),
    "machine": ("corridas da Machine", "Até lá, acompanhe as corridas pelo app da Machine."),
    "concierge": ("mensagens do WhatsApp", "Até lá, responda os clientes pelo Live Chat do ManyChat."),
    "manychat": ("contatos do WhatsApp", "Não há o que fazer no balcão."),
}


class Relogio:
    def __init__(self, agora: datetime):
        self.agora = agora

    def __call__(self) -> datetime:
        return self.agora

    def anda(self, **delta) -> None:
        self.agora = self.agora + timedelta(**delta)


@pytest.fixture(autouse=True)
def ambiente(settings, monkeypatch):
    settings.SHOPMAN_EFI_WEBHOOK = {"webhook_token": "certo"}
    settings.MANYCHAT_WEBHOOK_SECRET = "segredo"
    settings.SHOPMAN_MACHINE = {**(getattr(settings, "SHOPMAN_MACHINE", None) or {}), "webhook_token": "certo"}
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


def _pessoa(nome: str, *, gerente: bool = True, ativo: bool = True):
    user = get_user_model().objects.create_user(nome, password="x", is_staff=True, is_active=ativo)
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
def gerente_inativo():
    return _pessoa("ivo", ativo=False)


@pytest.fixture
def balconista():
    return _pessoa("bia", gerente=False)


def _efi_recusa(client):
    r = client.post("/api/webhooks/efi/pix/?token=errado", data={"pix": []}, content_type="application/json")
    assert r.status_code == 401


def _efi_ok(client):
    r = client.post("/api/webhooks/efi/pix/?token=certo", data={"evento": "teste_webhook"}, content_type="application/json")
    assert r.status_code == 200


def _manychat_recusa(client):
    r = client.post(
        "/api/webhooks/manychat/webhook/", data="{}", content_type="application/json",
        HTTP_X_HUB_SIGNATURE_256="sha256=00",
    )
    assert r.status_code == 401


def _avisos(provider: str | None = None):
    qs = OperatorAlert.objects.filter(type="webhook_failed")
    if provider:
        qs = qs.filter(message__startswith=f"Webhook {provider} falhou (recusa em série): ")
    return qs


def _sinos(provider: str, user=None):
    from shopman.shop.models import UserNotification

    qs = UserNotification.objects.filter(source_condition=CONDICAO, source_ref=f"webhook:{provider}")
    return qs.filter(user=user) if user is not None else qs


def _texto(aviso) -> str:
    """O texto do aviso, sem o marcador `Dedupe:` que `create_operator_alert` acrescenta."""
    return aviso.message.split("\n\nDedupe:", 1)[0]


def _quando(instante: datetime) -> str:
    return format_local(instante, "%d/%m às {clock}")


def _observe(provider: str, status: int) -> None:
    from shopman.shop.services import observability

    observe = getattr(observability, "observe_webhook_response", None)
    assert callable(observe), "contrato: observability.observe_webhook_response(provider, status_code)"
    observe(provider, status)


def _um(qs):
    """O único registro da consulta: zero ou dois reprovam por asserção, não por exceção do ORM."""
    achados = list(qs[:2])
    assert len(achados) == 1, f"esperava um registro, achei {len(achados)}"
    return achados[0]


def _modulo_do_sino():
    import importlib
    import importlib.util

    nome = "shopman.shop.services.webhook_rejection_alerts"
    assert importlib.util.find_spec(nome) is not None, f"contrato: {nome}"
    return importlib.import_module(nome)


def _falha_na_primeira(original):
    """A primeira chamada levanta; as seguintes chamam o original."""
    vezes = {"n": 0}

    def _chamada(*args, **kwargs):
        vezes["n"] += 1
        if vezes["n"] == 1:
            raise RuntimeError("falha de propósito")
        return original(*args, **kwargs)

    return _chamada


def _registros(caplog, event: str):
    return [r for r in caplog.records if getattr(r, "event", None) == event]


def test_quinta_recusa_abre_aviso_critico_email_fato_e_sino(
    client, relogio, operacional, gerente, gerente2, gerente_inativo, balconista
):
    from shopman.orderman.models import Directive

    from shopman.shop.directives import NOTIFICATION_SEND

    for _ in range(4):
        _efi_recusa(client)
        relogio.anda(minutes=1)
    assert not _avisos().exists()
    assert not _sinos("efi").exists()

    _efi_recusa(client)

    aviso = _um(_avisos())
    assert aviso.severity == "critical"
    assert aviso.message.startswith(PREFIXO_EFI)
    assert "5 recusas seguidas" in aviso.message
    assert "401" in aviso.message
    assert f"desde {_quando(INICIO)}" in aviso.message
    assert _texto(aviso).endswith(ACAO_CREDENCIAL)
    assert Directive.objects.filter(topic=NOTIFICATION_SEND, payload__alert_id=aviso.pk).count() == 1

    serie = _registros(operacional, "webhook.rejection_series")
    assert len(serie) == 1
    for campo in ("provider", "status_code", "count", "since"):
        assert getattr(serie[-1], campo, None) not in (None, "")
    assert serie[-1].provider == "efi"

    for pessoa in (gerente, gerente2):
        sino = _um(_sinos("efi", pessoa))
        assert sino.category == "system"
        assert sino.severity == "critical"
        assert sino.title == "Pix da Efí: o sistema parou de receber"
        assert sino.message.startswith(f"Desde {_quando(INICIO)}, o sistema recusa o que chega de Pix da Efí.")
        assert ROTULOS["efi"][1] in sino.message
        assert sino.message.endswith(
            "Quem cuida do sistema também recebeu este aviso. Ele some sozinho quando voltar a entrar."
        )
    assert not _sinos("efi", balconista).exists()
    assert not _sinos("efi", gerente_inativo).exists()

    recusas = _registros(operacional, "webhook.rejected")
    assert [r.count for r in recusas] == [1, 2, 3, 4, 5]


VAPID = {"VAPID_PRIVATE_KEY": "k" * 40, "VAPID_PUBLIC_KEY": "p" * 40, "VAPID_CLAIMS_EMAIL": "ops@example.com"}


@override_settings(**VAPID)
def test_o_sino_chega_ao_celular(client, relogio, gerente, django_capture_on_commit_callbacks):
    import json
    from unittest.mock import patch

    from shopman.orderman.models import Directive

    from shopman.shop.handlers.notification_push import NotificationPushHandler
    from shopman.shop.models import PushSubscription

    PushSubscription.objects.create(
        user=gerente, endpoint="https://fcm.googleapis.com/fcm/send/gerente", p256dh="chave", auth="auth",
        surface_ref="orders", device_label="Celular da gerente", categories=["system"],
    )
    with django_capture_on_commit_callbacks(execute=True):
        for _ in range(5):
            _efi_recusa(client)
            relogio.anda(minutes=1)
    sino = _um(_sinos("efi", gerente))
    directive = Directive.objects.filter(topic="notification.push").order_by("pk").last()
    assert directive is not None
    with patch("shopman.shop.handlers.notification_push.webpush") as webpush:
        NotificationPushHandler().handle(message=directive, ctx={})
    payload = json.loads(webpush.call_args.kwargs["data"])
    assert payload["title"] == sino.title
    assert payload["body"]
    assert payload["severity"] == "critical"


def test_dez_recusas_ainda_um_aviso_e_um_sino(client, relogio, gerente, operacional):
    from shopman.orderman.models import Directive

    from shopman.shop.directives import NOTIFICATION_SEND

    for _ in range(10):
        _efi_recusa(client)
        relogio.anda(minutes=1)
    assert _avisos("efi").count() == 1
    assert _sinos("efi", gerente).count() == 1
    assert Directive.objects.filter(topic=NOTIFICATION_SEND).count() == 1
    assert len(_registros(operacional, "webhook.rejection_series")) == 1


def test_dois_provedores_de_camadas_diferentes_cada_um_com_o_seu(client, relogio, gerente):
    for _ in range(5):
        _efi_recusa(client)
        _manychat_recusa(client)
        relogio.anda(minutes=1)
    assert _avisos("efi").count() == 1
    assert _avisos("manychat").count() == 1
    assert _sinos("efi", gerente).count() == 1
    assert _sinos("manychat", gerente).count() == 1


def test_nao_contam_get_head_rota_inexistente_e_fora_de_webhooks(client, relogio, gerente):
    for _ in range(5):
        assert client.get("/api/webhooks/machine/").status_code == 401
        assert client.head("/api/webhooks/machine/").status_code == 401
        assert client.post("/api/webhooks/inexistente/", data="{}", content_type="application/json").status_code == 404
        fora = client.post("/api/v1/backstage/notifications/", data="{}", content_type="application/json")
        assert fora.status_code in (401, 403)
        relogio.anda(minutes=1)
    assert not OperatorAlert.objects.exists()
    from shopman.shop.models import UserNotification

    assert not UserNotification.objects.filter(source_condition=CONDICAO).exists()


def test_2xx_fecha_aviso_e_sino_e_a_serie_recomeca(client, relogio, gerente):
    for _ in range(5):
        _efi_recusa(client)
        relogio.anda(minutes=1)
    aviso = _um(_avisos("efi"))

    _efi_ok(client)

    aviso.refresh_from_db()
    assert aviso.resolved_at is not None
    assert aviso.resolved_by == "sistema: webhook efi voltou a entregar"
    assert _um(_sinos("efi", gerente)).lifecycle == "resolved"

    for _ in range(4):
        _efi_recusa(client)
    assert _avisos("efi").filter(resolved_at__isnull=True).count() == 0
    _efi_recusa(client)
    assert _avisos("efi").filter(resolved_at__isnull=True).count() == 1
    assert _sinos("efi", gerente).filter(lifecycle="unseen").count() == 1


def test_5xx_conta_com_a_acao_do_nosso_lado(client, relogio, monkeypatch):
    from rest_framework.response import Response

    from shopman.shop.webhooks import efi

    monkeypatch.setattr(efi.EfiPixWebhookView, "post", lambda self, request: Response(status=500))
    for _ in range(5):
        r = client.post("/api/webhooks/efi/pix/?token=certo", data={"pix": []}, content_type="application/json")
        assert r.status_code == 500
        relogio.anda(minutes=1)
    aviso = _um(_avisos("efi"))
    assert _texto(aviso).endswith("A falha é do nosso lado: veja o log do webhook efi.")


def test_vigia_que_levanta_nao_muda_o_status_e_nao_se_cala(client, monkeypatch, operacional):
    from shopman.shop.services import observability

    def _quebra(provider, status_code):
        raise RuntimeError("vigia quebrou")

    monkeypatch.setattr(observability, "observe_webhook_response", _quebra, raising=False)
    _efi_recusa(client)
    _efi_ok(client)
    falhas = _registros(operacional, "webhook_watch.failed")
    assert falhas
    assert all(r.levelno == logging.ERROR and r.exc_info for r in falhas)


@csrf_exempt
def _acme(request):
    return JsonResponse({"detail": "Não autorizado"}, status=401)


@csrf_exempt
def _com_conversor(request, provider):
    return JsonResponse({"detail": "Não autorizado"}, status=401)


urlpatterns = [
    path("api/webhooks/acme/events/", _acme),
    path("api/webhooks/<slug:provider>/hooks/", _com_conversor),
    path("", include("config.urls")),
]


def test_webhook_novo_tambem_e_vigiado(client, relogio, gerente):
    with override_settings(ROOT_URLCONF=__name__):
        for _ in range(5):
            assert client.post("/api/webhooks/acme/events/", data="{}", content_type="application/json").status_code == 401
            relogio.anda(minutes=1)
    assert _avisos("acme").count() == 1
    sino = _um(_sinos("acme", gerente))
    assert sino.title == "Acme: o sistema parou de receber"
    assert "Não há o que fazer no balcão." in sino.message


def test_rota_com_conversor_usa_o_valor_e_nao_o_padrao(client, relogio):
    with override_settings(ROOT_URLCONF=__name__):
        for _ in range(5):
            assert client.post("/api/webhooks/beta/hooks/", data="{}", content_type="application/json").status_code == 401
            relogio.anda(minutes=1)
    assert _avisos("beta").count() == 1
    assert not OperatorAlert.objects.filter(message__contains="<slug").exists()


def test_webhook_failed_continua_fora_do_painel_do_gerente():
    from shopman.backstage.services.alerts import SYSTEM_TYPES

    assert "webhook_failed" in SYSTEM_TYPES


@pytest.mark.parametrize(
    "status, acao",
    [(403, ACAO_CREDENCIAL), *((s, "A falha é do nosso lado: veja o log do webhook efi.") for s in (501, 503, 599))],
)
def test_403_e_toda_a_faixa_5xx_contam(relogio, status, acao):
    for _ in range(5):
        _observe("efi", status)
        relogio.anda(minutes=1)
    aviso = _um(_avisos("efi"))
    assert str(status) in aviso.message
    assert _texto(aviso).endswith(acao)


def test_204_tambem_quebra_a_serie(relogio):
    for _ in range(4):
        _observe("efi", 401)
    _observe("efi", 204)
    _observe("efi", 401)
    assert not _avisos().exists()


def test_outros_status_nao_contam_nem_quebram_a_serie(relogio):
    for status in (401, 401, 401, 401):
        _observe("efi", status)
        relogio.anda(minutes=1)
    for status in (400, 404, 413, 415, 429, 302, 101):
        _observe("efi", status)
        relogio.anda(minutes=1)
    assert not _avisos().exists()
    _observe("efi", 401)
    assert _avisos("efi").count() == 1


@pytest.mark.parametrize("intervalo, avisos", [(timedelta(minutes=60), 1), (timedelta(minutes=60, seconds=1), 0)])
def test_borda_de_60_minutos(relogio, intervalo, avisos):
    for _ in range(4):
        _observe("efi", 401)
    relogio.agora += intervalo
    _observe("efi", 401)
    assert _avisos("efi").count() == avisos


def test_cache_perdido_recomeca_e_o_aviso_nasce_depois(relogio):
    for _ in range(4):
        _observe("efi", 401)
    cache.clear()
    _observe("efi", 401)
    assert not _avisos().exists()
    for _ in range(4):
        _observe("efi", 401)
    assert _avisos("efi").count() == 1


def test_aviso_aberto_cache_perdido_e_2xx_fecha(relogio, gerente):
    for _ in range(5):
        _observe("efi", 401)
    cache.clear()
    _observe("efi", 200)
    assert _um(_avisos("efi")).resolved_at is not None
    assert _um(_sinos("efi", gerente)).lifecycle == "resolved"


def test_recusas_apagadas_pelo_2xx_ficam_como_fato(relogio, operacional):
    for _ in range(4):
        _observe("efi", 401)
        relogio.anda(minutes=1)
    _observe("efi", 200)
    assert not _avisos().exists()
    recusas = _registros(operacional, "webhook.rejected")
    assert len(recusas) == 4
    assert [r.count for r in recusas] == [1, 2, 3, 4]
    for r in recusas:
        assert r.levelno == logging.WARNING
        assert r.provider == "efi"
        assert r.status_code == 401
        assert r.since not in (None, "")


def test_criacao_que_falha_tenta_de_novo_na_recusa_seguinte(relogio, monkeypatch, gerente):
    from shopman.shop.adapters import alert as alert_adapter

    monkeypatch.setattr(alert_adapter, "create", _falha_na_primeira(alert_adapter.create))
    for _ in range(5):
        _observe("efi", 401)
    assert not _avisos().exists()
    assert not _sinos("efi").exists()
    _observe("efi", 401)
    assert _avisos("efi").count() == 1
    assert _sinos("efi", gerente).count() == 1


def test_vez_ja_tomada_nao_cria_outro(relogio):
    cache.add("webhook_rejections:efi:alerting", 1, timeout=3660)
    for _ in range(5):
        _observe("efi", 401)
    assert not _avisos().exists()


def test_troca_de_classe_revisa_a_acao(relogio):
    for _ in range(5):
        _observe("efi", 500)
        relogio.anda(minutes=1)
    assert _texto(_um(_avisos("efi"))).endswith("A falha é do nosso lado: veja o log do webhook efi.")
    _observe("efi", 401)
    aviso = _um(_avisos("efi"))
    assert _texto(aviso).endswith(ACAO_CREDENCIAL)
    assert "Dedupe: efi:recusa_em_serie" in aviso.message


def test_serie_nao_depende_do_timeout_padrao_do_cache(relogio):
    caches = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "aceite-230", "TIMEOUT": 1}}
    with override_settings(CACHES=caches):
        from django.core.cache import cache as curto

        curto.clear()
        for _ in range(4):
            _observe("efi", 401)
        time.sleep(2)
        relogio.anda(minutes=10)
        _observe("efi", 401)
        assert _avisos("efi").count() == 1


def test_caminho_feliz_sem_serie_nao_escreve(relogio, monkeypatch):
    from django.core.cache import cache as padrao
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    escritas = []
    for nome in ("set", "add", "incr", "delete", "touch"):
        monkeypatch.setattr(padrao, nome, lambda *a, _nome=nome, **k: escritas.append(_nome))
    with CaptureQueriesContext(connection) as banco:
        _observe("efi", 200)
        _observe("efi", 204)
    assert escritas == []
    # Sem aviso aberto, o banco só responde "há aviso aberto?": nada se cria, se resolve ou se trava.
    assert [q["sql"].split()[0] for q in banco.captured_queries] == ["SELECT", "SELECT"]
    assert not OperatorAlert.objects.exists()


@pytest.mark.parametrize("provider", ["stripe", "ifood", "machine", "concierge", "manychat"])
def test_rotulo_e_acao_de_cada_provedor(relogio, gerente, provider):
    rotulo, acao = ROTULOS[provider]
    for _ in range(5):
        _observe(provider, 401)
    sino = _um(_sinos(provider, gerente))
    assert sino.title == f"{rotulo[0].upper()}{rotulo[1:]}: o sistema parou de receber"
    assert sino.message.startswith(f"Desde {_quando(INICIO)}, o sistema recusa o que chega de {rotulo}.")
    assert acao in sino.message
    texto = f"{sino.title} {sino.message}".casefold()
    for palavra in PROIBIDAS:
        assert palavra not in texto


def test_aviso_resolvido_no_admin_fecha_o_sino_na_leitura(relogio, gerente):
    from shopman.backstage.services.alerts import resolve_alerts_matching
    from shopman.shop.services.user_notifications import reconcile_user_notifications

    for _ in range(5):
        _observe("efi", 401)
    resolve_alerts_matching("webhook_failed", message_contains="Dedupe: efi:recusa_em_serie", actor="gina")
    reconcile_user_notifications(user=gerente)
    assert _um(_sinos("efi", gerente)).lifecycle == "resolved"

    relogio.anda(minutes=1)
    _observe("efi", 401)
    assert _avisos("efi").filter(resolved_at__isnull=True).count() == 1
    assert _sinos("efi", gerente).filter(lifecycle="unseen").count() == 1


@pytest.mark.parametrize("cache_perdido, recusas", [(False, 1), (True, 5)])
def test_sino_que_falha_sai_depois_um_por_gerente(relogio, monkeypatch, gerente, gerente2, cache_perdido, recusas):
    """A recusa seguinte entrega o sino; com o cache perdido, a série nova adota o aviso aberto."""
    webhook_rejection_alerts = _modulo_do_sino()
    monkeypatch.setattr(webhook_rejection_alerts, "notify", _falha_na_primeira(webhook_rejection_alerts.notify))
    for _ in range(5):
        _observe("efi", 401)
    assert _avisos("efi").count() == 1
    assert not _sinos("efi").exists()
    if cache_perdido:
        cache.clear()
    for _ in range(recusas):
        _observe("efi", 401)
    assert _avisos("efi").count() == 1
    assert _sinos("efi", gerente).count() == 1
    assert _sinos("efi", gerente2).count() == 1


# ── Saída (DEV-2026-1304): o provedor recusa a NOSSA credencial ──────────

SAIDA = "Integração WhatsApp (ManyChat) recusa a nossa credencial (recusa em série): "


def _manychat_envia(monkeypatch, status: int) -> dict:
    """Um envio pelo adapter genérico de notificação, com o ManyChat respondendo ``status``."""
    from io import BytesIO
    from urllib.error import HTTPError

    from shopman.shop.adapters import notification_manychat as adapter

    def _urlopen(request, timeout=None):
        if status >= 300:
            raise HTTPError(request.full_url, status, "recusa", {}, BytesIO(b"{}"))
        return BytesIO(b'{"status": "success"}')

    monkeypatch.setattr(adapter, "urlopen", _urlopen)
    return adapter._api_call("/sending/sendContent", {"subscriber_id": 1}, {"api_token": "t"})


def _falhas_abertas():
    return OperatorAlert.objects.filter(type="integration_failed", resolved_at__isnull=True)


def test_saida_recusada_em_serie_abre_aviso_critico_email_e_sino_e_o_2xx_fecha(monkeypatch, relogio, gerente):
    from shopman.orderman.models import Directive

    from shopman.shop.directives import NOTIFICATION_SEND

    for _ in range(4):
        _manychat_envia(monkeypatch, 401)
        relogio.anda(minutes=1)
    assert not _falhas_abertas().exists()

    _manychat_envia(monkeypatch, 401)

    aviso = _um(_falhas_abertas())
    assert aviso.severity == "critical"
    assert _texto(aviso).startswith(f"{SAIDA}5 recusas seguidas, a última com 401, desde {_quando(INICIO)}.")
    assert "Dedupe: saida:manychat:recusa_em_serie" in aviso.message
    assert Directive.objects.filter(topic=NOTIFICATION_SEND, payload__alert_id=aviso.pk).count() == 1
    sino = _um(_sinos("saida:manychat", gerente))
    assert (sino.severity, sino.title) == ("critical", "Mensagens do WhatsApp: o sistema parou de enviar")
    assert "Live Chat do ManyChat" in sino.message
    assert not any(palavra in sino.message.casefold() for palavra in PROIBIDAS)

    _manychat_envia(monkeypatch, 200)

    aviso.refresh_from_db()
    assert aviso.resolved_by == "sistema: WhatsApp (ManyChat) voltou a aceitar a nossa credencial"
    assert _um(_sinos("saida:manychat", gerente)).lifecycle == "resolved"


def test_saida_so_conta_401_e_403_e_nao_colide_com_a_entrada(monkeypatch, relogio):
    from shopman.shop.services import observability

    for status in (400, 422, 429, 500) * 2:
        _manychat_envia(monkeypatch, status)
    assert not _falhas_abertas().exists()

    for _ in range(5):
        _manychat_envia(monkeypatch, 403)
    aviso = _um(_falhas_abertas())

    # O fecho por prefixo e o 2xx da ENTRADA do ManyChat não fecham a série da saída.
    observability.record_integration_success("manychat")
    observability.observe_webhook_response("manychat", 200)
    aviso.refresh_from_db()
    assert aviso.resolved_at is None
    assert not _avisos().exists()



# PR 3b (#5327): a saída dos adapters de pagamento entra na mesma série, pelo transporte de cada um.
PAGAMENTO = {
    "efi": ("Pix (Efí)", "Cobranças Pix à Efí: o sistema parou de enviar", "app da Efí"),
    "stripe": ("Cartão online (Stripe)", "Cobranças de cartão à Stripe: o sistema parou de enviar", "painel da Stripe"),
}


def _pagamento_chama(monkeypatch, provider: str, status: int) -> None:
    """Uma chamada de saída à Efí (token OAuth e API) ou pelo SDK do Stripe, com o provedor respondendo ``status``."""
    from io import BytesIO
    from unittest.mock import MagicMock
    from urllib.error import HTTPError

    import stripe

    from shopman.shop.adapters import payment_efi, payment_stripe

    def _urlopen(request, context=None, timeout=None):
        if status >= 300:
            raise HTTPError(request.full_url, status, "recusa", {}, BytesIO(b"{}"))
        return BytesIO(b'{"access_token": "tok"}')

    efi = {"client_id": "cid", "client_secret": "cs", "certificate_path": "/nao/existe.pem", "sandbox": True}
    monkeypatch.setattr(payment_efi.ssl, "create_default_context", MagicMock)
    monkeypatch.setattr(payment_efi, "urlopen", _urlopen)
    monkeypatch.setattr(payment_efi, "_get_config", lambda: efi)
    for nome in ("api_key", "api_version", "default_http_client", "max_network_retries"):
        monkeypatch.setattr(stripe, nome, getattr(stripe, nome))
    corpo = b'{"error": {"message": "recusa"}}' if status >= 300 else b'{"id": "pi_1", "object": "payment_intent"}'
    monkeypatch.setattr(payment_stripe, "_get_config", lambda: {"secret_key": "sk_test_recusa"})
    monkeypatch.setattr(stripe.RequestsClient, "request", lambda self, m, u, h, post_data=None: (corpo, status, {}))
    try:
        if provider == "efi":
            payment_efi._request("GET", "/v2/cob/txid-teste")
        else:
            payment_stripe._get_stripe().PaymentIntent.retrieve("pi_1")
    except (HTTPError, stripe.StripeError):
        assert status >= 300


@pytest.mark.parametrize("provider", ["efi", "stripe"])
def test_pagamento_recusado_em_serie_na_saida_abre_aviso_critico_email_e_sino_e_o_2xx_fecha(
    monkeypatch, relogio, gerente, provider
):
    from shopman.orderman.models import Directive

    from shopman.shop.directives import NOTIFICATION_SEND

    rotulo, titulo, onde = PAGAMENTO[provider]
    for _ in range(4):
        _pagamento_chama(monkeypatch, provider, 401)
        relogio.anda(minutes=1)
    assert not _falhas_abertas().exists()

    _pagamento_chama(monkeypatch, provider, 401)

    aviso = _um(_falhas_abertas())
    assert aviso.severity == "critical"
    assert _texto(aviso).startswith(
        f"Integração {rotulo} recusa a nossa credencial (recusa em série): 5 recusas seguidas, a última com 401, "
        f"desde {_quando(INICIO)}."
    )
    assert f"Dedupe: saida:{provider}:recusa_em_serie" in aviso.message
    assert Directive.objects.filter(topic=NOTIFICATION_SEND, payload__alert_id=aviso.pk).count() == 1
    sino = _um(_sinos(f"saida:{provider}", gerente))
    assert (sino.severity, sino.title) == ("critical", titulo)
    assert onde in sino.message
    assert not any(palavra in sino.message.casefold() for palavra in PROIBIDAS)

    _pagamento_chama(monkeypatch, provider, 200)

    aviso.refresh_from_db()
    assert aviso.resolved_by == f"sistema: {rotulo} voltou a aceitar a nossa credencial"
    assert _um(_sinos(f"saida:{provider}", gerente)).lifecycle == "resolved"


@pytest.mark.parametrize("provider", ["efi", "stripe"])
def test_pagamento_na_saida_so_conta_401_e_403_e_nao_colide_com_a_entrada(monkeypatch, relogio, provider):
    from shopman.shop.services import observability

    for status in (400, 404, 422) * 2:
        _pagamento_chama(monkeypatch, provider, status)
    assert not _falhas_abertas().exists()

    for _ in range(5):
        _pagamento_chama(monkeypatch, provider, 403)
    aviso = _um(_falhas_abertas())

    # O fecho por prefixo e o 2xx do webhook de ENTRADA do mesmo provedor não fecham a série da saída.
    observability.record_integration_success(provider)
    observability.observe_webhook_response(provider, 200)
    aviso.refresh_from_db()
    assert aviso.resolved_at is None
