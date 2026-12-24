"""A migração troca só o texto e a palavra de busca do Pain aux Raisins (DEV-2026-1613)."""

from importlib import import_module

from django.apps import apps
from shopman.offerman.models import Product

migration = import_module("shopman.backstage.migrations.0114_pain_aux_raisins_brioche")


def product(sku: str, text: str, *words: str) -> Product:
    item = Product.objects.create(
        sku=sku, name=f"Produto {sku}", short_description=text, base_price_q=1100,
        metadata={"fiscal": {"ncm": "19059090", "cest": "1706200"}},
    )
    item.keywords.add(*words)
    return item


def rows() -> dict[str, tuple[dict, list[str]]]:
    values = {row["sku"]: row for row in Product.objects.values()}
    return {p.sku: (values[p.sku], sorted(p.keywords.names())) for p in Product.objects.all()}


def test_troca_so_o_texto_e_a_palavra_do_brrsn(db):
    product("BRRSN", migration.OLD_TEXT, "folhado", "pain", "passas", "raisins")
    product("CN", "Folhado recheado, dobrado em meia-lua", "folhado", "chausson")
    expected = rows()
    expected["BRRSN"][0]["short_description"] = "Brioche em espiral com creme e passas"
    expected["BRRSN"] = (expected["BRRSN"][0], ["brioche", "pain", "passas", "raisins"])

    migration.forwards(apps, None)

    assert rows() == expected
    migration.forwards(apps, None)
    assert rows() == expected


def test_texto_e_palavras_ja_curados_ficam(db):
    product("BRRSN", "Caracol de brioche com passas", "brioche", "passas")
    before = rows()

    migration.forwards(apps, None)

    assert rows() == before


def test_brioche_ja_gravado_nao_duplica(db):
    product("BRRSN", migration.OLD_TEXT, "brioche", "folhado")

    migration.forwards(apps, None)

    assert rows()["BRRSN"][1] == ["brioche"]


def test_sem_o_produto_nao_cria_nada(db):
    migration.forwards(apps, None)

    assert rows() == {}
