"""DEV-2026-2035: buscar "Maria Santos" acha a Maria Santos, no PDV e na tela Clientes.

O PDV comparava a frase inteira com o nome e com o sobrenome em separado, não
achava ninguém e oferecia cadastro novo. As duas telas leem a mesma função.
"""

from __future__ import annotations

import random
import unicodedata

import pytest
from django.contrib.auth.models import User
from django.test import override_settings
from shopman.guestman.models import Customer

from shopman.backstage.projections.customers import build_customer_list
from shopman.backstage.projections.pos import build_pos_customer_search

pytestmark = pytest.mark.django_db


def _customer(ref: str, first: str, last: str = "", **fields) -> None:
    Customer.objects.create(ref=ref, first_name=first, last_name=last, **fields)


def _pos(query: str, limit: int = 8) -> list[str]:
    return [row.ref for row in build_pos_customer_search(query, limit=limit)]


def _fold(text: str) -> str:
    return "".join(char for char in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(char))


def _by_definition(names: dict[str, str], query: str) -> list[str]:
    """A regra escrita do jeito mais ingênuo, sem banco."""
    words = {_fold(word) for word in query.split()}

    def found(name: str) -> bool:
        starts = all(any(part.startswith(word) for part in _fold(name).split()) for word in words)
        return starts or (len(words) == 1 and next(iter(words)) in _fold(name))

    hits = [(not words <= set(_fold(name).split()), len(name), _fold(name), ref) for ref, name in names.items() if found(name)]
    return [ref for *_, ref in sorted(hits)]


def test_drawn_names_match_the_plain_definition_on_both_screens():
    """Nome do meio pulado, ordem trocada, pedaço de palavra, espaço a mais, acento e caixa."""
    draw = random.Random(2035)
    pool = ["Ana", "Mariana", "Maria", "João", "Joana", "José", "Antônio", "da", "Silva", "Sá", "Santos", "Conceição", "Lima"]
    names = {}
    for index in range(80):
        first, last = (" ".join(draw.choices(pool, k=size)) for size in (draw.randint(1, 2), draw.randint(0, 2)))
        names[f"{index:03d}"] = f"{first} {last}".strip()
        _customer(f"{index:03d}", first, last)

    for _ in range(150):
        words = draw.choices(pool, k=draw.randint(1, 3))
        words = [word[draw.choice([0, 0, 0, 1]):][: draw.choice([2, 3, 20])] for word in words]
        query = draw.choice([" ", "  "]).join(draw.choice([str, str.upper, _fold])(word) for word in words)
        if len(query) < 2:
            continue
        expected = _by_definition(names, query)
        assert _pos(query, limit=999) == expected, query
        assert build_customer_list(query).total == len(expected), query


# Os cinco casos da leitura do PR #6430, com os nomes do revisor.


def test_palavra_interna():
    _customer("CLI-X", "Mariana", "Silva")
    assert _pos("Ana Silva") == []


def test_espacos():
    for index in range(8):
        _customer(f"CLI-A{index}", "Maria Clara", "Silva")
    _customer("CLI-Z", "Maria  Silva")
    assert _pos("Maria Silva")[:1] == ["CLI-Z"]


def test_palavras_repetidas():
    """Palavra repetida na busca conta uma vez: acha os mesmos que "João Silva", na mesma ordem."""
    _customer("CLI-A", "João", "Silva")
    _customer("CLI-Z", "João Paulo", "João Silva")
    assert _pos("João João Silva") == _pos("João Silva") == ["CLI-A", "CLI-Z"]


def test_ultima_palavra():
    _customer("CLI-X", "Maria", "Silva")
    assert _pos("Maria " * 20 + "Oliveira") == []
    assert _pos("Maria " * 20 + "Silva") == ["CLI-X"]
    assert _pos("Maria " * 60) == []  # longo demais não acha ninguém, em vez de ignorar o fim


def test_telefone_formatado_nao_casa_com_digitos_do_email():
    for index in range(8):
        _customer(f"CLI-A{index}", "Outra", email=f"ana1234{index}@teste.com")
    _customer("CLI-Z", "Vera", phone="+5543988881234", document="11122233344", email="vera@teste.com")
    assert build_customer_list("(12) 34").total == 1
    for query in ("(12) 34", "88881", "111.222.333-44", "vera@teste", "CLI-Z"):
        assert _pos(query) == ["CLI-Z"], query


@override_settings(SHOPMAN_SURFACE_URLS={"gestor": "https://gestor.example.test/"})
def test_the_suite_search_shows_the_best_match_among_the_few_it_lists(client):
    _customer("CLI-CERTA", "Maria", "Santos")
    for index in range(6):
        _customer(f"CLI-NOVA{index}", "Maria Clara", "Santos")
    client.force_login(User.objects.create_superuser("operador", password="pw"))

    (group,) = client.get("/api/v1/backstage/search/", {"q": "maria santos"}).json()["search"]["groups"]

    assert group["results"][0]["key"] == "customer:CLI-CERTA"
