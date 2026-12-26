"""Sem onde guardar, o envio de foto recusa na hora e diz isso, nas três portas (DEV-2026-1688).

Medido em 26/12/2026: no alpha o arquivo ia para o disco do servidor, refeito a cada deploy, e o ``/media/`` nem é
servido em produção. A foto já nascia quebrada, e a tela dizia que tinha sido guardada.
"""

from __future__ import annotations

import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from config.media_storage import media_storage
from shopman.backstage.tests.test_catalog_create_duplicate import _png_data_url
from shopman.shop.models import Announcement, AnnouncementStatus, Shop
from shopman.shop.tests.test_admin import _shop_form_data
from shopman.shop.tests.test_marketing_v6_seal import _jpeg

pytestmark = pytest.mark.django_db


@pytest.fixture
def server(settings, tmp_path, client):
    """O armazenamento do servidor de hoje: nenhuma env de R2. ``client`` já entra como dono."""
    settings.MEDIA_ROOT = str(tmp_path)
    settings.STORAGES = {**settings.STORAGES, "default": media_storage({})}
    client.force_login(get_user_model().objects.create_superuser("dono", "dono@example.com", "x"))
    return tmp_path


def _gestor(client):
    return client.post(
        "/api/v1/backstage/catalog/product/photo/upload/",
        {"image": _png_data_url(), "filename": "geleia.png"}, content_type="application/json",
    )


def _marketing(client):
    announcement = Announcement.objects.create(
        status=AnnouncementStatus.PENDING_REVIEW, content={"body": "Croissant"}, platforms=["instagram"]
    )
    return client.post(
        f"/api/v1/backstage/marketing/announcements/{announcement.pk}/photo/",
        {"photo": SimpleUploadedFile("lote.jpg", _jpeg(), content_type="image/jpeg")},
    )


def _admin(client, shop, logo):
    url = reverse("admin:shop_shopappearance_change", args=[shop.pk])
    fields = client.get(url).context["adminform"].form.fields
    data = {key: values for key, values in _shop_form_data(shop).lists() if key in fields and values}
    return client.post(url, {**data, "logo": logo, "history_change_reason": "Marca nova.", "_save": "Salvar"})


@pytest.fixture
def shop():
    return Shop.objects.create(name="Casa", brand_name="Casa", short_name="Casa", primary_color="#C5A55A", default_ddd="43")


@pytest.mark.parametrize("door", [_gestor, _marketing])
def test_o_gestor_e_o_marketing_recusam_e_dizem_que_a_atual_continua(server, client, door):
    response = door(client)
    assert response.status_code == 503, f"aceitou a foto que ninguém vai ver: {response.json()}"
    assert response.json()["detail"] == (
        "A foto não foi guardada: o armazenamento de arquivos ainda não está ligado. A atual continua. Avise o responsável."
    )
    assert list(server.rglob("*.*")) == []


def test_o_admin_recusa_o_logotipo_no_campo_e_salva_o_resto_sem_ele(server, client, shop):
    response = _admin(client, shop, SimpleUploadedFile("logo.png", b"png", content_type="image/png"))
    assert response.status_code == 200, "salvou o logotipo no disco que some"
    assert response.context["adminform"].form.errors["logo"] == [
        "O logotipo não foi guardado: o armazenamento de arquivos ainda não está ligado. O atual continua. Avise o responsável."
    ]
    Shop.objects.filter(pk=shop.pk).update(logo="branding/antigo.png")
    shop.refresh_from_db()
    response = _admin(client, shop, "")
    assert response.status_code == 302, response.context["adminform"].form.errors
    shop.refresh_from_db()
    assert shop.logo.name == "branding/antigo.png"


def test_com_o_armazenamento_ligado_as_tres_voltam_a_aceitar(server, client, shop, settings):
    settings.STORAGES = {**settings.STORAGES, "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"}}
    assert _gestor(client).status_code == 200
    assert _marketing(client).status_code == 200
    assert _admin(client, shop, SimpleUploadedFile("logo.png", b"png", content_type="image/png")).status_code == 302
