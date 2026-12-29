"""DEV-2026-2035: buscar "Maria Santos" acha a Maria Santos, no PDV e na tela Clientes.

O PDV comparava a frase inteira com o nome e com o sobrenome em separado, não
achava ninguém e oferecia cadastro novo. As duas telas leem a mesma função.
"""

from __future__ import annotations

import pytest
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import override_settings
from shopman.guestman.models import Customer

from shopman.shop.models import Shop

pytestmark = pytest.mark.django_db


@pytest.fixture
def staff(client):
    cache.clear()
    Shop.objects.create(name="Loja")
    client.force_login(User.objects.create_superuser("operador", password="pw"))
    return client


def _customer(ref: str, first: str, last: str = "", **fields) -> None:
    Customer.objects.create(ref=ref, first_name=first, last_name=last, **fields)


def _pos(client, query: str) -> list[str]:
    response = client.post("/api/v1/backstage/pos/customer/search/", {"q": query}, content_type="application/json")
    assert response.status_code == 200
    return [row["ref"] for row in response.json()["results"]]


def _customers_screen(client, query: str) -> list[str]:
    response = client.get("/api/v1/backstage/customers/", {"q": query})
    assert response.status_code == 200
    return [row["ref"] for row in response.json()["list"]["items"]]


@pytest.mark.parametrize("search", [_pos, _customers_screen])
@pytest.mark.parametrize("query", [
    "José Santos",  # nome do meio pulado
    "José Antônio dos Santos",
    "Santos José",
    "  josé    santos ",
    "JOSE ANTONIO",
    "jose sant",
    "ntônio dos San",  # trecho contíguo, como a tela Clientes já achava
])
def test_the_whole_name_finds_the_customer(staff, search, query):
    _customer("CLI-JOSE", "José Antônio", "dos Santos")
    _customer("CLI-OUTRO", "José", "Rosantos")
    _customer("CLI-ANA", "Ana", "Lima")

    assert search(staff, query) == ["CLI-JOSE"]


@pytest.mark.parametrize("search", [_pos, _customers_screen])
def test_a_word_that_is_nobodys_finds_nobody(staff, search):
    """Quem não tem cadastro segue sem resultado: a tela oferece o cadastro novo."""
    _customer("CLI-MARIA", "Maria", "Santos")

    assert search(staff, "Maria Oliveira") == []
    assert search(staff, "Maria antos") == []


def test_the_best_match_comes_first_and_survives_the_limit(staff):
    for index in range(9):
        _customer(f"CLI-A{index}", "Maria Clara", f"Santos {index}")
    _customer("CLI-B1", "Mariana", "Santos")
    _customer("CLI-Z9", "Maria", "Santos")

    found = _pos(staff, "maria santos")

    assert len(found) == 8
    assert found[0] == "CLI-Z9"
    assert "CLI-B1" not in found


def test_whoever_matches_by_name_comes_before_whoever_matches_by_contact(staff):
    _customer("CLI-A1", "Joana", "Lima", email="maria@example.com")
    _customer("CLI-A2", "Rosamaria", "Lima")
    _customer("CLI-B1", "Mariana", "Lima")
    _customer("CLI-C1", "Ana Maria", "Lima")
    _customer("CLI-D1", "Maria")

    assert _pos(staff, "maria") == ["CLI-D1", "CLI-C1", "CLI-B1", "CLI-A1", "CLI-A2"]


def test_phone_document_and_email_still_find_as_before(staff):
    _customer(
        "CLI-VERA", "Vera", "Lima", phone="+5543988887777", document="11122233344", email="vera@example.com",
    )

    for query in ("98888", "(43) 98888-7777", "111.222.333-44", "11122233", "vera@example", "CLI-VERA"):
        assert _pos(staff, query) == ["CLI-VERA"], query
    assert _pos(staff, "988") == []


def test_the_typed_code_comes_before_whoever_only_has_its_digits(staff):
    for index in range(8):
        _customer(f"AAA-{index}", "Pessoa", str(index), phone=f"+554398765{index:04d}")
    _customer("CLI-8765", "Vera", "Lima")

    assert _pos(staff, "CLI-8765")[0] == "CLI-8765"


@override_settings(SHOPMAN_SURFACE_URLS={"gestor": "https://gestor.example.test/"})
def test_the_suite_search_shows_the_best_match_among_the_few_it_lists(staff):
    _customer("CLI-CERTA", "Maria", "Santos")
    for index in range(6):
        _customer(f"CLI-NOVA{index}", "Maria Clara", f"Santos {index}")

    groups = staff.get("/api/v1/backstage/search/", {"q": "maria santos"}).json()["search"]["groups"]
    (customers,) = [group for group in groups if group["type"] == "customers"]

    assert customers["results"][0]["key"] == "customer:CLI-CERTA"
