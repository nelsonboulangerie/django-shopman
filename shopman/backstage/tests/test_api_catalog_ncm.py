"""O NCM digitado no Catálogo: texto oficial e CEST possíveis, lidos no servidor (#5831)."""

from __future__ import annotations

import pytest
from shopman.fiscalman.cest_table import cest_options, ncm_description

from shopman.backstage.tests import test_api_catalog_surface as fixtures

operator = fixtures.operator
plain_staff = fixtures.plain_staff
shop = fixtures.shop
pytestmark = pytest.mark.django_db

URL = "/api/v1/backstage/catalog/ncm/{}/"


def _get(client, ncm: str):
    return client.get(URL.format(ncm))


def test_ncm_em_vigor_diz_o_texto_oficial_e_os_cest(client, operator):
    client.force_login(operator)
    response = _get(client, "19059090")

    assert response.status_code == 200, "o Catálogo não tem onde ler o NCM"
    body = response.json()
    assert body["description"] == ncm_description("19059090") != ""
    assert body["warnings"] == []
    assert {option["cest"] for option in body["cest_options"]} == {entry.cest for entry in cest_options("19059090")}
    assert any(option["cest"] == "1703101" for option in body["cest_options"])
    assert all(option["description"] and option["annex"] for option in body["cest_options"])


def test_o_cest_de_porta_a_porta_vem_marcado_e_por_ultimo(client, operator):
    client.force_login(operator)
    # 3303.00.20, água-de-colônia: está no anexo de perfumaria e no de porta a porta.
    response = _get(client, "33030020")

    assert response.status_code == 200, "o Catálogo não tem onde ler o NCM"
    options = response.json()["cest_options"]
    flags = [option["door_to_door"] for option in options]
    assert {option["annex"] for option in options if option["door_to_door"]} == {"XXVI"}
    assert "XXVI" not in {option["annex"] for option in options if not option["door_to_door"]}
    assert False in flags and flags == sorted(flags)


def test_ncm_que_nao_existe_avisa_sem_recusar(client, operator):
    client.force_login(operator)
    response = _get(client, "19059099")

    assert response.status_code == 200, "o Catálogo não tem onde ler o NCM"
    body = response.json()
    assert body["description"] == ""
    assert "19059099" in body["warnings"][0]
    assert not any("—" in warning for warning in body["warnings"])


@pytest.mark.parametrize("ncm", ["1905", "1905909", "190590900", "1905.90.90", "abcdefgh"])
def test_formato_torto_recusa_dizendo_o_formato(client, operator, ncm):
    client.force_login(operator)
    response = _get(client, ncm)

    assert response.status_code == 400
    assert response.json() == {
        "detail": "NCM deve ter 8 dígitos.", "field": "ncm", "errors": {"ncm": ["NCM deve ter 8 dígitos."]},
    }


def test_so_quem_gere_o_catalogo_le(client, plain_staff):
    assert _get(client, "19059090").status_code in (401, 403)
    client.force_login(plain_staff)
    assert _get(client, "19059090").status_code == 403
