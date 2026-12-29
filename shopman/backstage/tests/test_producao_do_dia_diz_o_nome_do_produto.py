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


def test_o_nome_vem_do_produto_e_sem_produto_da_receita(le):
    Product.objects.create(sku="CRO", name="Croissant", base_price_q=900)
    for ref, sku, name, active in (
        ("cro", "CRO", "Croissant, massa folhada", True), ("levain", "MASSA", "Massa do levain", True),
        ("levain-velha", "MASSA", "Massa antiga", False),
    ):
        Recipe.objects.create(ref=ref, name=name, output_sku=sku, batch_size=1, is_active=active)
    producao = {sku: {"recipe_ref": sku, "output_sku": sku, "planned": 10, "finished": 8, "loss": 2} for sku in ("CRO", "MASSA", "SUMIU")}
    closing = le(producao)
    # Sem produto nem receita, a tela fica com o código.
    assert closing.get("production_names") == {"CRO": "Croissant", "MASSA": "Massa do levain"}
    assert closing["production_summary"] == producao


@pytest.mark.parametrize("torto", [["x"], "x", {"a": 1}, {"a": {"output_sku": ["x"]}}])
def test_registro_torto_abre_sem_nome(le, torto):
    assert le(torto).get("production_names") == {}
