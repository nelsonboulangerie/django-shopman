"""O1: a recusa diz o que aconteceu, e o texto da exceção fica no log.

Cobre os três caminhos que ainda levavam texto genérico à tela no WP-OK-O1
(#3910): exceção não mapeada em /api/v1/, geocoding reverso e CatalogError do
Core. Também prova que as recusas de operador dos caminhos tocados nasceram com
nome e que a resposta leva ``error.code``.
"""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest
from django.test import RequestFactory

from shopman.backstage.api.catalog import _not_applied
from shopman.backstage.services.catalog import _reconcile_if_projected
from shopman.backstage.services.closing import _parse_qty
from shopman.backstage.services.exceptions import CatalogError
from shopman.shop.api_errors import UNAVAILABLE_DETAIL, server_error
from shopman.shop.services.geocoding import GeocodingError, reverse_geocode
from shopman.shop.services.pos import normalize_tab_ref
from shopman.shop.services.pos_intent import PosIntentError
from shopman.shop.services.refusals import OperatorRefusal


def test_handler500_aponta_para_o_server_error_json():
    from config import urls

    assert urls.handler500 == "shopman.shop.api_errors.server_error"


def test_server_error_fala_json_em_api_e_segue_o_django_fora(monkeypatch):
    request = RequestFactory().get("/api/v1/backstage/pos/")
    response = server_error(request)

    assert response.status_code == 500
    assert json.loads(response.content) == {"detail": UNAVAILABLE_DETAIL}

    sentinel = object()
    chamadas = []

    def default_500(request, template_name="500.html"):
        chamadas.append((request.path, template_name))
        return sentinel

    monkeypatch.setattr("django.views.defaults.server_error", default_500)
    assert server_error(RequestFactory().get("/admin/")) is sentinel
    assert chamadas == [("/admin/", "500.html")]


@pytest.mark.django_db
def test_geocoding_sem_resultado_fala_portugues_com_saida():
    body = json.dumps({"status": "ZERO_RESULTS", "results": []}).encode()

    with (
        patch("shopman.shop.services.geocoding.server_api_key", return_value="chave"),
        patch("shopman.shop.services.geocoding.urllib.request.urlopen") as urlopen,
    ):
        urlopen.return_value.__enter__.return_value.read.return_value = body
        with pytest.raises(GeocodingError) as exc:
            reverse_geocode(-23.31, -51.16)

    assert str(exc.value) == "Não encontramos o endereço desta localização. Digite o endereço."
    assert "ZERO_RESULTS" not in str(exc.value)


@pytest.mark.django_db
def test_geocoding_status_ok_sem_resultado_fala_portugues_com_saida():
    body = json.dumps({"status": "OK", "results": []}).encode()

    with (
        patch("shopman.shop.services.geocoding.server_api_key", return_value="chave"),
        patch("shopman.shop.services.geocoding.urllib.request.urlopen") as urlopen,
    ):
        urlopen.return_value.__enter__.return_value.read.return_value = body
        with pytest.raises(GeocodingError) as exc:
            reverse_geocode(-23.31, -51.16)

    assert str(exc.value) == "Não encontramos o endereço desta localização. Digite o endereço."


@pytest.mark.django_db
def test_geocoding_sem_chave_fala_portugues_com_saida():
    with patch("shopman.shop.services.geocoding.server_api_key", return_value=""):
        with pytest.raises(GeocodingError) as exc:
            reverse_geocode(-23.31, -51.16)

    assert str(exc.value) == "A localização não está disponível agora. Digite o endereço."


@pytest.mark.django_db
def test_geocoding_falha_de_transporte_fala_portugues_com_saida():
    with (
        patch("shopman.shop.services.geocoding.server_api_key", return_value="chave"),
        patch("shopman.shop.services.geocoding.urllib.request.urlopen", side_effect=OSError("timeout")),
    ):
        with pytest.raises(GeocodingError) as exc:
            reverse_geocode(-23.31, -51.16)

    assert str(exc.value) == "A localização não está disponível agora. Digite o endereço."


def test_catalog_error_do_core_e_traduzido_por_codigo(monkeypatch):
    from shopman.offerman.exceptions import CatalogError as OffermanCatalogError

    monkeypatch.setattr("shopman.offerman.conf.get_projection_backend", lambda ref: object())

    def falha(*args, **kwargs):
        raise OffermanCatalogError("LISTING_NOT_ACTIVE", listing_ref="salao")

    monkeypatch.setattr("shopman.offerman.service.CatalogService.project_listing", falha)

    with pytest.raises(CatalogError) as exc:
        _reconcile_if_projected("salao")

    assert str(exc.value) == "Este canal está pausado. Ative o canal e tente de novo."
    assert "LISTING_NOT_ACTIVE" not in str(exc.value)


def test_recusas_de_operador_nascem_com_nome():
    with pytest.raises(OperatorRefusal):
        normalize_tab_ref("")
    with pytest.raises(OperatorRefusal):
        _parse_qty("1O")
    assert issubclass(PosIntentError, OperatorRefusal)


def test_recusa_de_catalogo_leva_error_code():
    body = _not_applied(CatalogError("Produto não encontrado."))

    assert body["detail"] == "Produto não encontrado."
    assert body["error"] == {"code": "catalog_refused", "message": "Produto não encontrado."}
