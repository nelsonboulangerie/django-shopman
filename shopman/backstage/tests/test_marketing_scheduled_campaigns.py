"""O card da campanha agendada diz o nome e a hora certos (#2444, MKT-29).

A decisão do dono em #2444 (c e d): campanha com data marcada se chama "Agendada" e,
enquanto ainda não saiu, mostra "Sai em <data> às <hora>", nunca "pendente". O defeito
mora na projection que serve a lista e na linha que a tela desenha a partir dela.
"""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.utils import timezone

from shopman.shop.models import AnnouncementTemplate, Campaign

pytestmark = pytest.mark.django_db

RULES_URL = "/api/v1/backstage/marketing/rules/"
ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def gestor():
    user = get_user_model().objects.create_user(
        username="agendada", password="x", is_staff=True
    )
    user.user_permissions.add(
        *Permission.objects.filter(codename="view_marketing")
    )
    return user


@pytest.fixture
def template():
    return AnnouncementTemplate.objects.create(
        name="Relâmpago", body="{{product_name}} disponível a partir das 10h!"
    )


def _scheduled_campaign(template, *, at):
    return Campaign.objects.create(
        name="Relâmpago das 17h30",
        trigger="schedule",
        template=template,
        platforms=["whatsapp"],
        schedule={"type": "once", "at": at.isoformat()},
    )


def test_scheduled_campaign_is_agendada_and_says_when_it_goes_out(client, gestor, template):
    at = timezone.localtime(timezone.now() + timedelta(days=1)).replace(microsecond=0)
    campaign = _scheduled_campaign(template, at=at)
    client.force_login(gestor)

    response = client.get(RULES_URL)

    assert response.status_code == 200
    body = next(item for item in response.json()["rules"] if item["pk"] == campaign.pk)
    assert body["trigger_label"] == "Agendada"
    label = body.get("next_run_label", "")
    assert label.startswith("Sai em "), label
    assert "pendente" not in label.lower()
    assert f"{at:%d/%m}" in label


def test_inactive_campaign_does_not_promise_a_next_run(client, gestor, template):
    at = timezone.localtime(timezone.now() + timedelta(days=1)).replace(microsecond=0)
    campaign = _scheduled_campaign(template, at=at)
    campaign.is_active = False
    campaign.save(update_fields=["is_active"])
    client.force_login(gestor)

    response = client.get(RULES_URL)

    assert response.status_code == 200
    body = next(item for item in response.json()["rules"] if item["pk"] == campaign.pk)
    assert body.get("next_run_label", "") == ""


def test_campaign_list_shows_the_next_run_instead_of_pending():
    source = (
        ROOT / "surfaces/marketing-nuxt/app/pages/settings/campaigns.vue"
    ).read_text(encoding="utf-8")

    assert "row.original.next_run_label" in source
    assert source.index("row.original.next_run_label") < source.index(
        "Ainda não disparou"
    )
