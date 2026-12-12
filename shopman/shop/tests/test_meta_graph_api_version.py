"""Contrato da versão da Graph API da Meta.

A Meta remove a v21.0 em 21/01/2027. O default do projeto e o fallback dos três
adapters têm de apontar para a versão estável vigente (v27.0, publicada em
04/11/2026): https://developers.facebook.com/docs/graph-api/changelog
"""

from __future__ import annotations

import io
import json
from unittest import mock

from django.conf import settings
from django.test import override_settings

from shopman.shop.adapters import catalog_projection_meta, marketing_delivery_meta
from shopman.shop.adapters import notification_whatsapp as wa

_VIGENTE = "v27.0"


def test_settings_default_aponta_para_a_versao_vigente():
    assert settings.SHOPMAN_META["api_version"] == _VIGENTE
    assert settings.SHOPMAN_WHATSAPP["GRAPH_VERSION"] == _VIGENTE


def test_catalogo_sem_versao_no_descritor_usa_a_vigente():
    assert catalog_projection_meta._api_version({}) == _VIGENTE


def test_marketing_sem_versao_no_descritor_usa_a_vigente():
    with override_settings(SHOPMAN_MARKETING_META={}):
        assert marketing_delivery_meta._config()["api_version"] == _VIGENTE


def test_whatsapp_sem_versao_no_descritor_usa_a_vigente():
    captured = {}

    class _Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(request, timeout=None):
        captured["url"] = request.full_url
        return _Resp(json.dumps({"messages": [{"id": "wamid.ABC"}]}).encode())

    cfg = {"PHONE_NUMBER_ID": "123", "ACCESS_TOKEN": "tok", "timeout": 5}
    with mock.patch.object(wa, "urlopen", fake_urlopen):
        result = wa._api_call({"messaging_product": "whatsapp"}, cfg)

    assert result["success"] is True
    assert captured["url"] == "https://graph.facebook.com/v27.0/123/messages"


def test_descritor_com_versao_explicita_vence_o_default():
    assert catalog_projection_meta._api_version({"api_version": "v99.0"}) == "v99.0"

    with override_settings(SHOPMAN_MARKETING_META={"api_version": "v99.0"}):
        assert marketing_delivery_meta._config()["api_version"] == "v99.0"

    captured = {}

    class _Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(request, timeout=None):
        captured["url"] = request.full_url
        return _Resp(json.dumps({"messages": [{"id": "wamid.ABC"}]}).encode())

    cfg = {
        "PHONE_NUMBER_ID": "123",
        "ACCESS_TOKEN": "tok",
        "GRAPH_VERSION": "v99.0",
        "timeout": 5,
    }
    with mock.patch.object(wa, "urlopen", fake_urlopen):
        wa._api_call({"messaging_product": "whatsapp"}, cfg)

    assert captured["url"] == "https://graph.facebook.com/v99.0/123/messages"
