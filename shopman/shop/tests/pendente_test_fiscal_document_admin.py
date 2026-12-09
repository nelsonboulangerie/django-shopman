"""A tela só de leitura do documento fiscal no Admin (#3449).

A nota de cada pedido mora no ``fiscalman.FiscalDocument`` (D-037). O Gerente e
o Dono acham a nota de um pedido pela referência ou pela chave, filtram pela
situação, e nada ali grava: quem escreve o documento é só
``shopman.fiscalman.services``.
"""

from __future__ import annotations

import pytest
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import RequestFactory
from django.urls import reverse
from shopman.fiscalman import services as fiscal_documents
from shopman.fiscalman.contracts import FiscalCancellationResult
from shopman.fiscalman.models import FiscalDocument
from shopman.orderman.models import Order

from shopman.shop.models import Shop
from shopman.shop.tests.fiscal_document_support import access_key_for, authorized_note

pytestmark = pytest.mark.django_db

CHANGELIST = "admin:fiscalman_fiscaldocument_changelist"


def _url(name: str, *args) -> str:
    """A rota do Admin da nota; sem o ``FiscalDocument`` registrado, falha dizendo isso."""
    assert admin.site.is_registered(FiscalDocument), "o FiscalDocument não tem tela no Admin"
    return reverse(name, args=args)


@pytest.fixture
def notes(db):
    Shop.objects.create(name="Nelson")
    live = Order.objects.create(ref="PDV-NOTA-1", channel_ref="pdv", status="completed", total_q=1200)
    undone = Order.objects.create(ref="PDV-NOTA-2", channel_ref="pdv", status="cancelled", total_q=800)
    authorized_note(live, access_key=access_key_for(live.ref))
    authorized_note(undone, access_key=access_key_for(undone.ref))
    fiscal_documents.record_cancelled(
        undone.ref, FiscalCancellationResult(success=True, protocol_number="135250000000999"),
    )
    return live, undone


@pytest.fixture
def root(client):
    user = get_user_model().objects.create_superuser(username="root-nota", password="x")
    client.force_login(user)
    return user


def _refs(response) -> set[str]:
    return {doc.reference for doc in response.context["cl"].result_list}


def test_finds_the_note_by_the_order_reference(client, root, notes):
    response = client.get(_url(CHANGELIST), {"q": "PDV-NOTA-1"})

    assert response.status_code == 200
    assert _refs(response) == {"PDV-NOTA-1"}


def test_finds_the_note_by_the_access_key(client, root, notes):
    response = client.get(_url(CHANGELIST), {"q": access_key_for("PDV-NOTA-2")})

    assert _refs(response) == {"PDV-NOTA-2"}


def test_filters_by_the_situation(client, root, notes):
    response = client.get(_url(CHANGELIST), {"status__exact": FiscalDocument.Status.CANCELLED})

    assert _refs(response) == {"PDV-NOTA-2"}


def test_nothing_is_written_from_the_admin(client, root, notes):
    live, _undone = notes
    document = FiscalDocument.objects.get(reference=live.ref)

    assert client.get(_url("admin:fiscalman_fiscaldocument_add")).status_code == 403
    # O formulário inteiro e válido: se a tela aceitasse alteração, gravaria.
    changed = client.post(
        _url("admin:fiscalman_fiscaldocument_change", document.pk),
        {
            "kind": document.kind,
            "reference": live.ref,
            "status": FiscalDocument.Status.CANCELLED,
            "access_key": "",
            "protocol_number": "",
            "xml_url": "",
            "danfe_url": "",
            "qrcode_url": "",
            "cancellation_protocol": "",
        },
    )
    assert changed.status_code == 403
    assert client.get(_url("admin:fiscalman_fiscaldocument_delete", document.pk)).status_code == 403
    client.post(_url("admin:fiscalman_fiscaldocument_delete", document.pk), {"post": "yes"})

    document.refresh_from_db()
    assert document.status == FiscalDocument.Status.AUTHORIZED
    assert document.access_key == access_key_for(live.ref)
    model_admin = admin.site._registry[FiscalDocument]
    request = RequestFactory().get("/admin/")
    request.user = root
    assert not model_admin.has_change_permission(request, document)
    assert not model_admin.has_delete_permission(request, document)


def test_the_list_offers_no_action(client, root, notes):
    response = client.get(_url(CHANGELIST))

    assert response.context["action_form"] is None


def test_the_menu_offers_the_notes_in_their_own_group(root):
    from shopman.backstage.admin.navigation import get_sidebar_navigation

    request = RequestFactory().get("/admin/")
    request.user = root
    fiscal = next((group for group in get_sidebar_navigation(request) if group["title"] == "Fiscal"), None)
    assert fiscal is not None, "o menu do Admin não tem o grupo Fiscal"

    item = next((item for item in fiscal["items"] if item["title"] == "Notas fiscais"), None)
    assert item is not None, "o grupo Fiscal não oferece as Notas fiscais"
    assert item["link"] == _url(CHANGELIST)


@pytest.mark.parametrize("persona", ["Gerente", "Dono"])
def test_the_persona_finds_the_note(client, notes, persona):
    call_command("setup_groups", verbosity=0)
    user = get_user_model().objects.create_user(username=f"nota-{persona}", password="x", is_staff=True)
    user.groups.add(Group.objects.get(name=persona))
    client.force_login(user)

    response = client.get(_url(CHANGELIST), {"q": "PDV-NOTA-1"})

    assert response.status_code == 200
    assert _refs(response) == {"PDV-NOTA-1"}

    document = FiscalDocument.objects.get(reference="PDV-NOTA-1")
    ficha = client.get(_url("admin:fiscalman_fiscaldocument_change", document.pk))

    assert ficha.status_code == 200
