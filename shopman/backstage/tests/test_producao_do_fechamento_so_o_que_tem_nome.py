"""A API do Fim do dia manda a produção em campos com nome: o que o registro tiver a mais não sai (29/12/2026)."""

from datetime import date

import pytest
from django.contrib.auth.models import User
from shopman.craftsman.models import Recipe
from shopman.offerman.models import Product

from shopman.backstage.models import DayClosing

from .test_day_closing_reconciliation import closing_user  # noqa: F401
from .test_fechamento_no_admin_so_mostra_o_permitido import MARCA, PLANTADO, _dados

pytestmark = pytest.mark.django_db


@pytest.fixture
def le(client, closing_user):  # noqa: F811
    def closing(pessoa: str, dados: dict) -> tuple[dict, str]:
        DayClosing.objects.create(date=date(2026, 12, 28), closed_by=closing_user, data=dados)
        client.force_login(User.objects.create_superuser("dono", password="x") if pessoa == "dono" else closing_user)
        response = client.get("/api/v1/backstage/closing/", {"closing_date": "2026-12-28"})
        assert response.status_code == 200
        return response.json()["closing"], response.content.decode()

    return closing


@pytest.mark.parametrize("pessoa", ["gerente", "dono"])
def test_a_marca_plantada_no_registro_nao_sai_pela_api(le, pessoa):
    Recipe.objects.create(ref="massa", name="Massa do levain", output_sku="SKU-massa", batch_size=1)
    Product.objects.create(sku="SKU-*", name="Croissant", base_price_q=900)
    closing, bruto = le(pessoa, _dados(PLANTADO) | PLANTADO)
    assert closing["already_closed"] is True
    assert closing["production_summary"] == {
        ref: {"recipe_ref": ref, "output_sku": f"SKU-{ref}", "name": name, "planned": 10, "finished": 8.5, "loss": 1.5}
        for ref, name in (("massa", "Massa do levain"), ("*", "Croissant"))
    }
    assert str(MARCA) not in bruto


@pytest.mark.parametrize("torto", [None, [], "x", {"a": 1}, {"a": {"recipe_ref": "b", "planned": 1}}])
def test_registro_torto_nao_derruba_a_tela(le, torto):
    assert le("gerente", _dados({}) | {"production_summary": torto})[0]["production_summary"] == {}
