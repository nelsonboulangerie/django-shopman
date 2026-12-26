"""Desligar um canal pelo Admin vale: o worker não reaplica a janela antiga do Gestor."""

from __future__ import annotations

from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from shopman.shop.models import Channel, Shop
from shopman.shop.services import channel_switch


def test_canal_desligado_pelo_admin_continua_desligado(db, admin_client):
    shop = Shop.objects.create(name="Loja")
    ligado_pelo_gestor = (timezone.now() - timedelta(days=1)).isoformat()
    channel = Channel.objects.create(
        ref="whatsapp", name="WhatsApp", shop=shop, is_active=True,
        config={"activation": {"is_active": True, "before": False, "starts_at": ligado_pelo_gestor,
                               "ends_at": None, "at": ligado_pelo_gestor}},
    )

    response = admin_client.post(
        reverse("admin:shop_channel_change", args=[channel.pk]),
        {"ref": "whatsapp", "name": "WhatsApp", "shop": shop.pk, "display_order": 0,
         "history_change_reason": "fechado na abertura"},
    )
    assert response.status_code == 302
    channel_switch.apply_due()

    channel.refresh_from_db()
    assert channel.is_active is False
    assert channel_switch.effective_active(channel) is False
