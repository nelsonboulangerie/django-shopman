"""DEV-2026-2035: buscar "Maria Santos" acha a Maria Santos, no PDV e na tela Clientes, pela mesma função.
Os testes com nome em português são os casos das leituras do PR #6430; o da "Ana" fixa a ordem."""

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


def _by_definition(customers: list[Customer], query: str) -> list[str]:
    """A regra escrita do jeito mais ingênuo, sem banco."""
    words = {_fold(word) for word in query.split()}
    digits = "".join(char for char in query if char.isdigit())
    hits = []
    for row in customers:
        name = "".join(" " if char.isspace() else char for char in f"{row.first_name} {row.last_name}").strip()
        parts = _fold(name).split()
        starts = all(any(part.startswith(word) for part in parts) for word in words)
        reasons = [
            words <= set(parts),
            starts or (len(words) == 1 and next(iter(words)) in _fold(name)),
            any(query.lower() in field.lower() for field in (row.ref, row.document, row.phone, row.email)),
            len(digits) >= 4 and (digits in row.document or digits in row.phone),
        ]
        if any(reasons):
            hits.append((reasons.index(True), len(name), _fold(name), row.ref))
    return [ref for *_, ref in sorted(hits)]


def test_drawn_searches_match_the_plain_definition_on_both_screens():
    """Nome pulado, trocado, cortado ou repetido, espaço esquisito, código e telefone; muitos para 8 vagas."""
    draw = random.Random(2035)
    pool = ["Ana", "Mariana", "Maria", "João", "Joana", "José", "Antônio", "da", "Silva", "Sá", "Santos", "Conceição", "Lima"]
    for index in range(120):
        first, last = (
            draw.choice([" ", " ", "  ", "\t", "\xa0", "\r\n", "\u2009"]).join(draw.choices(pool, k=size))
            for size in (draw.randint(1, 3), draw.randint(0, 2))
        )
        _customer(
            f"CLI-{8700 + index}", first, last, phone=f"+55439{draw.choice([8700, 8765, 9912])}{8700 + index * 7}",
            document=draw.choice(["", f"8765{index:07d}"]), email=draw.choice(["", f"{_fold(draw.choice(pool))}{index}@x.com"]),
        )
    customers = list(Customer.objects.all())
    for turn in range(240):
        someone = draw.choice(customers)
        phone = someone.phone[-9:]
        words = [word[draw.choice([0, 0, 0, 1]) * (len(word) > 2):][: draw.choice([2, 3, 20])] for word in draw.choices(pool, k=draw.randint(1, 3))]
        query = [
            draw.choice([" ", "  ", "\t"]).join(draw.choice([str, str.upper, _fold])(word) for word in words * draw.choice([1, 1, 2, 60])),
            draw.choice([someone.ref, someone.ref.lower(), someone.ref[2:], someone.email or someone.ref]),
            draw.choice([phone, phone[:4], phone[-4:], f"(43) {phone[:5]}-{phone[5:]}", f"{phone[:2]}-{phone[2:5]}"]),
        ][turn % 3]
        expected = _by_definition(customers, query.strip())
        assert _pos(query) == expected[:8], query
        assert build_customer_list(query).total == len(expected), query


def test_palavra_interna():
    _customer("CLI-X", "Mariana", "Silva")
    assert _pos("Ana Silva") == []


def test_espacos():
    for index in range(8):
        _customer(f"CLI-A{index}", "Maria Clara", "Silva")
    _customer("CLI-Z", "Maria  Silva")
    assert _pos("Maria Silva")[:1] == ["CLI-Z"]


def test_palavras_repetidas():
    _customer("CLI-A", "João", "Silva")  # a repetida conta uma vez: os mesmos, na mesma ordem
    _customer("CLI-Z", "João Paulo", "João Silva")
    assert _pos("João João Silva") == _pos("João Silva") == ["CLI-A", "CLI-Z"]


def test_ultima_palavra_e_repeticao():
    _customer("CLI-X", "Maria", "Silva")
    assert _pos("Maria " * 20 + "Oliveira") == []
    assert _pos("Maria " * 60 + "Silva") == ["CLI-X"]


def test_prefixos_distintos_da_mesma_palavra_acima_do_limite():
    name = "Maria Aparecida Oliveira Silva Santos Pereira Fernandes Gomes"
    _customer("CLI-Y", name)
    query = " ".join(dict.fromkeys(word[:size] for word in name.split() for size in range(2, len(word) + 1)))
    assert _pos(query) == _pos(query[3:]) == ["CLI-Y"]
    assert _pos(f"{query} sobra") == []
    for pasted in ("x" * 5000, "1" * 5000, "Maria Souza " * 420):  # texto colado: responde, e não acha ninguém
        assert _pos(pasted) == [], pasted[:12]


def test_decima_terceira_palavra():
    for index in range(8):
        _customer(f"CLI-{index}", "Maria Aparecida Oliveira")
    _customer("CLI-Z", "Maria Aparecida Oliveira", "Silva")
    assert _pos("Ma Mar Mari Maria Ap Apa Apar Apare Aparec Oli Oliv Oliveira Silva") == ["CLI-Z"]


def test_documento_e_palavra_longa():
    _customer("CLI-X", "Maria" * 12, document="12345678901")
    assert _pos("1234" + " " * 250 + "9999999") == _pos("Maria" * 12 + "x") == []


def test_telefone_formatado_nao_casa_com_digitos_do_email():
    for index in range(8):
        _customer(f"CLI-A{index}", "Outra", email=f"ana1234{index}@teste.com")
    _customer("CLI-Z", "Vera", phone="+5543988881234", document="11122233344", email="vera@teste.com")
    assert build_customer_list("(12) 34").total == 1
    for query in ("(12) 34", "88881", "111.222.333-44", "vera@teste", "CLI-Z"):
        assert _pos(query) == ["CLI-Z"], query


def test_codigo_exato_sobrevive_ao_corte():
    for index in range(8):
        _customer(f"AAA-{index}", "Ana", phone=f"+554398765{index:04d}")
    _customer("CLI-8765", "Vera", "Lima")
    assert _pos("CLI-8765")[:1] == ["CLI-8765"]


def test_ana_vem_antes_de_quem_so_tem_ana_no_email():
    for index in range(8):
        _customer(f"AAA-{index}", "Bia", email=f"{('joana', 'mariana')[index % 2]}{index}@teste.com")
    _customer("CLI-ANA", "Ana", "Lima")
    assert _pos("Ana")[:1] == ["CLI-ANA"]


def test_nome_colado_com_tabulacao():
    _customer("CLI-Z", "Maria\tSilva")
    assert _pos("Maria Silva") == ["CLI-Z"]


@override_settings(SHOPMAN_SURFACE_URLS={"gestor": "https://gestor.example.test/"})
def test_the_suite_search_shows_the_best_match_among_the_few_it_lists(client):
    _customer("CLI-CERTA", "Maria", "Santos")
    for index in range(6):
        _customer(f"CLI-NOVA{index}", "Maria Clara", "Santos")
    client.force_login(User.objects.create_superuser("operador", password="pw"))
    (group,) = client.get("/api/v1/backstage/search/", {"q": "maria santos"}).json()["search"]["groups"]
    assert group["results"][0]["key"] == "customer:CLI-CERTA"
