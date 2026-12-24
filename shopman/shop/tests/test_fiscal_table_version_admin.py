"""As versões da tabela oficial no Admin: só se lê, e pôr outra em uso pede permissão e motivo (DEV-2026-1626)."""

from __future__ import annotations

from datetime import date

import pytest
from django.contrib import admin
from django.contrib.admin.models import LogEntry
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.urls import reverse
from shopman.fiscalman import table_versions
from shopman.fiscalman.models import FiscalTableVersion

from shopman.shop.models import Shop

pytestmark = pytest.mark.django_db
HEADER = "ncm\tvalid_from\tvalid_until\tdescription\n"


def _url(name: str, *args) -> str:
    assert admin.site.is_registered(FiscalTableVersion), "a versão da tabela não tem tela no Admin"
    return reverse(f"admin:fiscalman_fiscaltableversion_{name}", args=args)


@pytest.fixture(autouse=True)
def _forget():
    yield
    table_versions.forget()


@pytest.fixture
def versions(db):
    Shop.objects.create(name="Nelson")

    def make(status, digest, **extra):
        return FiscalTableVersion.objects.create(
            table="ncm", status=status, act="Resolução Gecex nº 999/2027", source_url="https://portalunico.siscomex.gov.br/x",
            read_on=date(2027, 1, 4), sha256=digest * 64, content=f"{HEADER}18069000\t2026-01-01\t\tTabela inteira\n", **extra)

    current = make("current", "a", activated_on=date(2027, 1, 4), changes={"added": ["18069010"], "gone": [], "changed": []})
    held = make("suspect", "b", changes={"added": [], "gone": [f"{n:08d}" for n in range(61)], "changed": ["18069000"]})
    return current, held


def _login(client, persona):
    call_command("setup_groups", verbosity=0)
    user = get_user_model().objects.create_user(username=f"tabela-{persona}", password="x", is_staff=True)
    user.groups.add(Group.objects.get(name=persona))
    client.force_login(user)
    return user


def _put_in_use(client, version, **data):
    detail = client.get(_url("change", version.pk)).content.decode()
    return detail, client.post(_url("put_in_use", version.pk), {"_form_submitted": "1", **data})


def test_the_owner_reads_the_difference_and_puts_the_held_version_in_use(client, versions):
    assert admin.site.is_registered(FiscalTableVersion), "a versão da tabela não tem tela no Admin"
    current, held = versions
    owner = _login(client, "Dono")
    assert "1 novo<" in client.get(_url("changelist")).content.decode().replace("\n", "").replace(" <", "<")
    page, response = _put_in_use(client, held, reason="Conferi com o contador")
    assert "61 retirados, 1 com texto" in page and "e mais 1" in page and "Tabela inteira" not in page
    assert response.status_code in {204, 302}
    held.refresh_from_db()
    current.refresh_from_db()
    assert (held.status, held.activated_by, current.status) == ("current", owner.username, "replaced")
    assert "Conferi com o contador" in LogEntry.objects.get(object_id=str(held.pk)).change_message


def test_a_version_that_lost_to_the_package_says_so_and_can_come_back(client, versions):
    assert admin.site.is_registered(FiscalTableVersion), "a versão da tabela não tem tela no Admin"
    current, _ = versions
    FiscalTableVersion.objects.filter(pk=current.pk).update(activated_on=date(2026, 1, 1))
    _login(client, "Dono")
    assert "Substituída pela tabela do pacote" in client.get(_url("changelist")).content.decode()
    page, _ = _put_in_use(client, current, reason="A do pacote veio errada")
    assert "Substituída pela tabela do pacote" in page and table_versions.current_version("ncm") == current
    assert "Substituída pela tabela" not in client.get(_url("change", current.pk)).content.decode()


def test_without_a_reason_nothing_changes(client, versions):
    assert admin.site.is_registered(FiscalTableVersion), "a versão da tabela não tem tela no Admin"
    _login(client, "Dono")
    _put_in_use(client, versions[1], reason="")
    versions[1].refresh_from_db()
    assert versions[1].status == "suspect" and not LogEntry.objects.exists()


def test_the_manager_reads_and_does_not_change(client, versions):
    assert admin.site.is_registered(FiscalTableVersion), "a versão da tabela não tem tela no Admin"
    current, held = versions
    _login(client, "Gerente")
    page, response = _put_in_use(client, held, reason="Quero")
    assert "61 retirados" in page and "put-in-use" not in page and response.status_code == 403
    assert client.get(_url("add")).status_code == 403
    assert client.post(_url("change", current.pk), {"act": "Outro"}).status_code == 403
    assert client.post(_url("delete", current.pk), {"post": "yes"}).status_code == 403
    held.refresh_from_db()
    current.refresh_from_db()
    assert (current.status, current.act, held.status) == ("current", "Resolução Gecex nº 999/2027", "suspect")


def test_a_version_that_does_not_exist_answers_404(client, versions):
    _login(client, "Dono")
    assert client.post(_url("put_in_use", 999999), {"_form_submitted": "1", "reason": "Conferi"}).status_code == 404
