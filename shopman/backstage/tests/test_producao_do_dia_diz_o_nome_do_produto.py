"""Fim do dia: a "Produção do dia" diz o nome do produto, e não só o código (29/12/2026)."""

from datetime import date

import pytest
from shopman.craftsman.models import Recipe
from shopman.offerman.models import Product

from shopman.backstage.models import DayClosing

from .test_day_closing_reconciliation import closing_user  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def le(client, closing_user):  # noqa: F811
    def closing(producao) -> dict:
        DayClosing.objects.create(date=date(2026, 12, 28), closed_by=closing_user, data={"items": [], "production_summary": producao})
        client.force_login(closing_user)
        response = client.get("/api/v1/backstage/closing/", {"closing_date": "2026-12-28"})
        assert response.status_code == 200
        return response.json()["closing"]

    return closing


def test_a_tabela_chega_pronta_e_a_linha_ilegivel_fica_de_fora_contada(le):
    Product.objects.create(sku="CRO", name="Éclair", base_price_q=900)
    for ref, sku, name, active in (("cro", "CRO", "Massa folhada", True), ("levain", "MASSA", "Massa do levain", True), ("velha", "MASSA", "Antiga", False)):
        Recipe.objects.create(ref=ref, name=name, output_sku=sku, batch_size=1, is_active=active)
    def linha(sku, **troca) -> dict:
        return {"recipe_ref": "x", "output_sku": sku, "planned": 10, "finished": 7.5, "loss": 2.5} | troca

    boas = {"a": linha("MASSA"), "b": linha("constructor"), "c": linha("CRO"), "d": linha("SUMIU")}
    tortas = ["x", None, {}, linha(["x"]), linha(3), linha(" "), linha("CRO", loss=None), linha("CRO", planned="10"), linha("CRO", finished=True)]
    closing = le(boas | {f"torta-{n}": torta for n, torta in enumerate(tortas)})
    nomes = [("b", "constructor", "constructor"), ("c", "CRO", "Éclair"), ("a", "MASSA", "Massa do levain"), ("d", "SUMIU", "SUMIU")]
    assert closing.get("production_lines") == [
        {"recipe_ref": ref, "sku": sku, "name": name, "planned": 10, "finished": 7.5, "loss": 2.5} for ref, sku, name in nomes]
    assert closing["production_unread"] == len(tortas)


@pytest.mark.parametrize("torto", [["x"], "x", 7])
def test_registro_torto_inteiro_abre_sem_linha_e_avisa(le, torto):
    closing = le(torto)
    assert (closing.get("production_lines"), closing.get("production_unread")) == ([], 1)
