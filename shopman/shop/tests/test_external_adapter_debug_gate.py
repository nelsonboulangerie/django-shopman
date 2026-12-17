"""Trava de adapters externos: inertes em DEBUG (salvo opt-in) e no seed (sempre).

Regressão: rodar ``seed --flush`` disparava POSTs reais ao Comtele porque as
credenciais reais vivem no ambiente e ``is_available()`` do adapter SMS
retornava True. A trava (``shopman.shop.adapters._external.inert``) mantém
SMS/WhatsApp/OTP inertes em DEBUG sem opt-in, e ``suppress()`` (ativado pelo
seed) os mantém inertes em QUALQUER ambiente, porque dado sintético nunca
notifica gente de verdade. Inerte devolve FALHA, nunca entrega (item 15 de
docs/plans/fallbacks-perigosos-go-live.md).

Regressão 2 (17/12/2026, DEV-2026-1372): com o sync do Merchant ligado, o
``seed --flush`` gravou na hora o horário (PUT opening-hours) e duas pausas de
calendário (POST interruptions) na loja de teste do iFood. O seed é carga de
dados, não gesto: nem pede a gravação na loja.
"""

from __future__ import annotations

import io
import json
from contextlib import contextmanager
from unittest.mock import patch

import pytest
from django.test import override_settings

from shopman.shop.adapters import (
    _external,
    notification_manychat,
    notification_sms,
    notification_whatsapp,
    otp_sms_comtele,
)

COMTELE = {"api_key": "key-1", "route": "17", "timeout": 5}
MANYCHAT = {"api_token": "tok-1", "base_url": "https://api.manychat.com/fb", "timeout": 5}
WHATSAPP = {"PHONE_NUMBER_ID": "123", "ACCESS_TOKEN": "tok-1", "timeout": 5}


class _FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _boom(*args, **kwargs):
    raise AssertionError("external network call must not happen in DEBUG")


# ── SMS de notificação ──────────────────────────────────────────────


@override_settings(DEBUG=True, SHOPMAN_SMS=COMTELE)
def test_sms_inert_in_debug_makes_no_call_and_never_reports_delivery():
    with patch("shopman.shop.adapters.notification_sms.urlopen", side_effect=_boom):
        # Configurado (is_available True), mas em DEBUG não deve chamar a rede.
        assert notification_sms.is_available() is True
        # Inerte não é entrega: False faz a cadeia seguir (console em dev).
        assert notification_sms.send("+5543999990001", "order_accepted", {}) is False


@override_settings(DEBUG=True, SHOPMAN_SMS=COMTELE, SHOPMAN_SMS_ALLOW_IN_DEBUG=True)
def test_sms_opt_in_restores_real_send_in_debug():
    calls = []

    def fake_urlopen(request, timeout=0):
        calls.append(request.full_url)
        return _FakeResponse(json.dumps({"hasError": False}).encode("utf-8"))

    with patch("shopman.shop.adapters.notification_sms.urlopen", side_effect=fake_urlopen):
        assert notification_sms.send("+5543999990001", "order_accepted", {}) is True
    assert calls == ["https://api.comtele.com.br/messages/sms/send"]


@override_settings(DEBUG=True, SHOPMAN_SMS=COMTELE, SHOPMAN_ALLOW_EXTERNAL_IN_DEBUG=True)
def test_global_opt_in_restores_real_send_in_debug():
    calls = []

    def fake_urlopen(request, timeout=0):
        calls.append(request.full_url)
        return _FakeResponse(json.dumps({"hasError": False}).encode("utf-8"))

    with patch("shopman.shop.adapters.notification_sms.urlopen", side_effect=fake_urlopen):
        assert notification_sms.send("+5543999990001", "order_accepted", {}) is True
    assert len(calls) == 1


@override_settings(DEBUG=False, SHOPMAN_SMS=COMTELE)
def test_sms_sends_for_real_outside_debug():
    calls = []

    def fake_urlopen(request, timeout=0):
        calls.append(request.full_url)
        return _FakeResponse(json.dumps({"hasError": False}).encode("utf-8"))

    with patch("shopman.shop.adapters.notification_sms.urlopen", side_effect=fake_urlopen):
        assert notification_sms.send("+5543999990001", "order_accepted", {}) is True
    assert len(calls) == 1


# ── WhatsApp: ManyChat e Meta direto ────────────────────────────────


@override_settings(DEBUG=True, SHOPMAN_MANYCHAT=MANYCHAT)
def test_manychat_inert_in_debug():
    with patch("shopman.shop.adapters.notification_manychat.urlopen", side_effect=_boom):
        assert notification_manychat.send("5543999990001", "order_accepted", {}) is False


@override_settings(DEBUG=True, SHOPMAN_WHATSAPP=WHATSAPP)
def test_whatsapp_inert_in_debug():
    with patch("shopman.shop.adapters.notification_whatsapp.urlopen", side_effect=_boom):
        assert notification_whatsapp.send("5543999990001", "order_accepted", {}) is False


# ── OTP por SMS: inerte cai para o próximo sender (console) ──────────


@override_settings(DEBUG=True, SHOPMAN_SMS=COMTELE)
def test_otp_sms_inert_in_debug_returns_false_to_fall_through():
    with patch("shopman.shop.adapters.otp_sms_comtele.urlopen", side_effect=_boom):
        sender = otp_sms_comtele.ComteleSMSSender()
        # False → cadeia do Doorman (["sms","console"] em DEBUG) cai no console.
        assert sender.send_code("+5543999990001", "123456", "sms") is False


@override_settings(DEBUG=True, SHOPMAN_SMS=COMTELE, SHOPMAN_SMS_ALLOW_IN_DEBUG=True)
def test_otp_sms_opt_in_sends_in_debug():
    calls = []

    def fake_urlopen(request, timeout=0):
        calls.append(request.full_url)
        return _FakeResponse(json.dumps({"hasError": False}).encode("utf-8"))

    with (
        patch("shopman.shop.adapters.otp_sms_comtele.urlopen", side_effect=fake_urlopen),
        # A marca e o host do SMS vêm da Shop; este teste não tem banco.
        patch("shopman.shop.adapters._sms._brand", return_value="Loja Teste"),
        patch("shopman.shop.adapters._sms._host", return_value=""),
    ):
        sender = otp_sms_comtele.ComteleSMSSender()
        assert sender.send_code("+5543999990001", "123456", "sms") is True
    assert len(calls) == 1


# ── Supressão de processo (seed): vale mesmo FORA de DEBUG ──────────


@override_settings(DEBUG=False, SHOPMAN_SMS=COMTELE)
def test_suppress_blocks_external_even_outside_debug(monkeypatch):
    """Staging roda DEBUG=False com credenciais reais; o seed chama suppress()
    e nenhum adapter externo pode disparar — sem opt-out."""
    monkeypatch.setattr(_external, "_suppressed_reason", "seed")
    with patch("shopman.shop.adapters.notification_sms.urlopen", side_effect=_boom):
        assert notification_sms.send("+5543999990001", "order_accepted", {}) is False


@override_settings(DEBUG=False, SHOPMAN_SMS=COMTELE, SHOPMAN_ALLOW_EXTERNAL_IN_DEBUG=True)
def test_suppress_has_no_opt_out(monkeypatch):
    monkeypatch.setattr(_external, "_suppressed_reason", "seed")
    with patch("shopman.shop.adapters.notification_sms.urlopen", side_effect=_boom):
        assert notification_sms.send("+5543999990001", "order_accepted", {}) is False


# ── Seed não faz nenhuma chamada externa (qualquer ambiente) ────────


#: O iFood como no alpha: OAuth configurado e o sync do Merchant ligado (IFOOD_MERCHANT_SYNC=1).
IFOOD_MERCHANT_ON = {
    "client_id": "cid",
    "client_secret": "sec",
    "merchant_id": "m-1",
    "merchant_sync_enabled": True,
    "api_base": "https://ifood.invalid",
}


class _IFoodResp:
    def __init__(self, status: int, body):
        self.status_code = status
        self._body = body
        self.text = json.dumps(body)
        self.headers = {"Content-Type": "application/json"}

    def json(self):
        return self._body


class _FakeIFoodTransport:
    """A camada HTTP do iFood (``ifood_http.request``) de mentira: anota e responde."""

    def __init__(self):
        self.calls: list[tuple[str, str]] = []

    def request(self, method, path, *, label, **kwargs):
        self.calls.append((method, path))
        if method == "GET" and path.endswith("/opening-hours"):
            return _IFoodResp(200, [{"shifts": []}])
        if method == "GET":
            return _IFoodResp(200, [])
        return _IFoodResp(201, {"id": "remoto-1"})

    def writes(self) -> list[tuple[str, str]]:
        return [call for call in self.calls if call[0] != "GET"]


@contextmanager
def _ifood_merchant_registered():
    """Liga o sync do Merchant como o boot liga com ``IFOOD_MERCHANT_SYNC=1``, e desfaz."""
    from django.db.models.signals import post_save
    from shopman.orderman.registry import _registry

    from shopman.shop import handlers
    from shopman.shop.directives import IFOOD_MERCHANT_INTERRUPTION, IFOOD_MERCHANT_SYNC
    from shopman.shop.models import Shop

    with _registry._lock:
        before = dict(_registry._directive_handlers)
        for topic in (IFOOD_MERCHANT_SYNC, IFOOD_MERCHANT_INTERRUPTION):
            _registry._directive_handlers.pop(topic, None)
    try:
        handlers._register_ifood_merchant()
        yield
    finally:
        post_save.disconnect(sender=Shop, dispatch_uid="shopman.ifood_merchant.shop_saved")
        with _registry._lock:
            _registry._directive_handlers.clear()
            _registry._directive_handlers.update(before)


@pytest.mark.django_db(transaction=True)
@override_settings(
    DEBUG=False,
    SHOPMAN_SMS=COMTELE,
    SHOPMAN_MANYCHAT=MANYCHAT,
    SHOPMAN_WHATSAPP=WHATSAPP,
    SHOPMAN_IFOOD=IFOOD_MERCHANT_ON,
)
def test_seed_makes_no_external_calls_even_outside_debug(monkeypatch):
    """`seed --flush` cria e despacha directives de notificação (on_commit).

    transaction=True faz os callbacks de on_commit rodarem de verdade, como em
    produção — então isto exercita o caminho real Directive→handler→adapter.
    DEBUG=False reproduz o staging: o seed ativa suppress() e nenhum ``urlopen``
    dos adapters externos pode ser chamado.
    """
    from io import StringIO

    from django.core.management import call_command

    # O seed seta o global de supressão; o monkeypatch garante o restore no
    # teardown para não vazar para os demais testes do processo.
    monkeypatch.setattr(_external, "_suppressed_reason", None)
    monkeypatch.setenv("ADMIN_PASSWORD", "strong-seed-admin-password")

    import requests
    from shopman.orderman.models import Directive

    from shopman.shop.directives import IFOOD_MERCHANT_SYNC
    from shopman.shop.services import ifood_http

    ifood = _FakeIFoodTransport()
    monkeypatch.setattr(ifood_http, "request", ifood.request)
    # Qualquer outra saída por ``requests`` (token OAuth, projeção, callback) também reprova.
    other_http: list[str] = []

    def _other_http(adapter, request, **kwargs):
        other_http.append(f"{request.method} {request.url}")
        raise requests.ConnectionError("rede fora do teste")

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", _other_http)

    with (
        _ifood_merchant_registered(),
        patch("shopman.shop.adapters.notification_sms.urlopen", side_effect=_boom),
        patch("shopman.shop.adapters.notification_manychat.urlopen", side_effect=_boom),
        patch("shopman.shop.adapters.notification_whatsapp.urlopen", side_effect=_boom),
        patch("shopman.shop.adapters.otp_sms_comtele.urlopen", side_effect=_boom),
    ):
        call_command("seed", "--flush", stdout=StringIO())

    # A loja do iFood não recebe o horário nem as pausas do cenário, e nem fica pedido na
    # fila para o worker gravar depois, fora do processo do seed.
    assert ifood.writes() == []
    assert other_http == []
    assert not Directive.objects.filter(topic=IFOOD_MERCHANT_SYNC).exists()


@override_settings(SHOPMAN_IFOOD=IFOOD_MERCHANT_ON)
@pytest.mark.parametrize("reason", ["seed", ""])
def test_suppressed_process_never_asks_ifood_merchant_write(monkeypatch, reason):
    """A régua é a do ``inert()``: suprimido é ``suppress()`` chamado, com qualquer motivo."""
    from shopman.shop.services import ifood_merchant

    asked = []
    monkeypatch.setattr("shopman.shop.directives.create_deduped", lambda *a, **k: asked.append(a))
    monkeypatch.setattr(_external, "_suppressed_reason", None)
    _external.suppress(reason)

    ifood_merchant.enqueue_sync("shop_saved")

    assert _external.inert() is True
    assert asked == []
