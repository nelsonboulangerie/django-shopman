"""A API do Fim do dia manda a produção em campos com nome: o que o registro tiver a mais não sai (29/12/2026)."""

import pytest

from .test_fechamento_no_admin_so_mostra_o_permitido import MARCA, _dados, pessoa, registro  # noqa: F401

pytestmark = pytest.mark.django_db

URL = "/api/v1/backstage/closing/"


def _le(client, dia) -> tuple[dict, str]:
    response = client.get(URL, {"closing_date": dia.isoformat()})
    assert response.status_code == 200
    return response.json()["closing"], response.content.decode()


@pytest.mark.parametrize("papeis", [("Gerente",), ("Dono", "Gerente")])
def test_a_marca_plantada_no_registro_nao_sai_pela_api(client, pessoa, registro, papeis):  # noqa: F811
    pessoa(*papeis)
    closing, bruto = _le(client, registro.date)
    assert closing["already_closed"] is True
    assert closing["production_summary"] == {
        ref: {"recipe_ref": ref, "output_sku": f"SKU-{ref}", "planned": 10, "finished": 8.5, "loss": 1.5}
        for ref in ("massa-27", "*", "finished")
    }
    assert closing["reconciliation_errors"] == [{"sku": "BRIOCHE", "sold_qty": 12, "available_qty": 10, "deficit_qty": 2}]
    assert str(MARCA) not in bruto


@pytest.mark.parametrize("torto", [None, [], "x", {"a": 1}, {"a": {"recipe_ref": "b", "planned": 1}}])
def test_registro_antigo_ou_torto_nao_derruba_a_tela(client, pessoa, registro, torto):  # noqa: F811
    registro.data = _dados() | {"production_summary": torto, "reconciliation_errors": ["solto", str(MARCA)]}
    registro.save()
    pessoa("Gerente")
    closing, _bruto = _le(client, registro.date)
    assert (closing["production_summary"], closing["reconciliation_errors"]) == ({}, [])
