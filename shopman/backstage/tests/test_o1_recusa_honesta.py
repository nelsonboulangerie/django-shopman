"""Aceite pendente: a recusa honesta (O1) no `main` de hoje.

Cada teste mede um comportamento que o operador vê e falha por asserção
enquanto o conserto não chega. O nome final é ``test_o1_recusa_honesta.py``,
entregue pela execução com ``git mv``, sem mudar um byte.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from django.test import RequestFactory

ROOT = Path(__file__).resolve().parents[3]


def test_500_fora_de_view_drf_fala_json_em_api():
    from config import urls

    assert getattr(urls, "handler500", "") == "shopman.shop.api_errors.server_error"

    from shopman.shop import api_errors

    assert hasattr(api_errors, "server_error")
    assert api_errors.exception_handler(RuntimeError("bug"), context={}) is None
    response = api_errors.server_error(RequestFactory().get("/api/v1/backstage/pos/"))
    assert response.status_code == 500
    assert json.loads(response.content) == {"detail": api_errors.UNAVAILABLE_DETAIL}

    default_500 = Mock(return_value=object())
    with patch("django.views.defaults.server_error", default_500):
        api_errors.server_error(RequestFactory().get("/admin/"))
    default_500.assert_called_once()


def test_geocoding_sem_chave_fala_portugues_com_saida():
    from shopman.shop.services.geocoding import GeocodingError, reverse_geocode

    with patch("shopman.shop.services.geocoding.server_api_key", return_value=""):
        with pytest.raises(GeocodingError) as exc:
            reverse_geocode(-23.310001, -51.160001)
    assert str(exc.value) == "A localização não está disponível agora. Digite o endereço."


def test_geocoding_translada_status_cru_do_google():
    from django.core.cache import cache

    from shopman.shop.services.geocoding import GeocodingError, reverse_geocode

    cache.clear()
    body = json.dumps({"status": "ZERO_RESULTS", "results": []}).encode()
    with (
        patch("shopman.shop.services.geocoding.server_api_key", return_value="chave"),
        patch("shopman.shop.services.geocoding.urllib.request.urlopen") as urlopen,
    ):
        urlopen.return_value.__enter__.return_value.read.return_value = body
        with pytest.raises(GeocodingError) as exc:
            reverse_geocode(-23.310002, -51.160002)
    assert str(exc.value) == "Não encontramos o endereço desta localização. Digite o endereço."
    assert "ZERO_RESULTS" not in str(exc.value)


def test_catalog_error_do_core_sai_traduzido_por_codigo():
    from shopman.offerman.exceptions import CatalogError as OffermanCatalogError

    from shopman.backstage.services.catalog import _reconcile_if_projected
    from shopman.backstage.services.exceptions import CatalogError

    def falha(*args, **kwargs):
        raise OffermanCatalogError("LISTING_NOT_ACTIVE", listing_ref="salao")

    with (
        patch("shopman.offerman.conf.get_projection_backend", return_value=object()),
        patch("shopman.offerman.service.CatalogService.project_listing", side_effect=falha),
    ):
        with pytest.raises(CatalogError) as exc:
            _reconcile_if_projected("salao")
    assert str(exc.value) == "Mudança aplicada, mas este canal está pausado. Ative o canal e sincronize de novo."
    assert "LISTING_NOT_ACTIVE" not in str(exc.value)


def test_texto_de_excecao_generica_nao_chega_ao_detail():
    from shopman.cashman.exceptions import CashError

    from shopman.shop.api_errors import FALLBACK_DETAIL, public_error_detail

    assert (
        public_error_detail(ValueError("invalid literal for int() with base 10: 'abc'"), FALLBACK_DETAIL)
        == FALLBACK_DETAIL
    )
    assert public_error_detail(CashError("SHIFT_NOT_OPEN", "Abra o caixa."), FALLBACK_DETAIL) == "Abra o caixa."


def test_order_error_do_core_e_do_backstage_nao_vazam_codigo():
    from shopman.orderman.exceptions import OrderError as CoreOrderError

    from shopman.shop.api_errors import FALLBACK_DETAIL, public_error_detail

    assert public_error_detail(CoreOrderError("no_handler"), FALLBACK_DETAIL) == FALLBACK_DETAIL
    assert public_error_detail(CoreOrderError("missing_sku", "Falta o SKU."), FALLBACK_DETAIL) == "Falta o SKU."

    from shopman.backstage.services.exceptions import OrderError as BackstageOrderError

    assert public_error_detail(BackstageOrderError("Falha ao mudar o pedido."), FALLBACK_DETAIL) == FALLBACK_DETAIL


def test_recusa_nomeada_de_catalogo_leva_error_code():
    import importlib.util

    assert importlib.util.find_spec("shopman.shop.services.refusals") is not None

    from shopman.backstage.api.catalog import _not_applied
    from shopman.backstage.services.exceptions import CatalogError

    body = _not_applied(CatalogError("Produto não encontrado."))
    assert body["detail"] == "Produto não encontrado."
    assert body.get("error", {}).get("code") == "catalog_refused"


def test_guarda_o1_enxerga_texto_em_boolop_e_ifexp():
    import ast

    from scripts.check_refusal_has_detail import _is_text_of

    assert _is_text_of(ast.parse('str(exc) or "fallback"', mode="eval").body, {"exc"}) is True
    assert _is_text_of(ast.parse('str(exc) if cond else "fallback"', mode="eval").body, {"exc"}) is True


@pytest.mark.django_db
def test_excecao_inesperada_vira_alerta_e_500_json():
    from django.core.signals import got_request_exception

    from shopman.backstage.models import OperatorAlert
    from shopman.shop.services import unhandled_errors

    unhandled_errors.reset_local_gate()
    try:
        raise ValueError("total do pedido inválido")
    except ValueError:
        got_request_exception.send(sender=None, request=RequestFactory().get("/api/v1/boom/"))

    assert OperatorAlert.objects.filter(type="unhandled_exception").exists()

    from config import urls

    assert getattr(urls, "handler500", "") == "shopman.shop.api_errors.server_error"


def test_codigo_generico_cede_ao_codigo_do_dominio():
    import importlib.util

    assert importlib.util.find_spec("shopman.shop.services.refusals") is not None

    from shopman.shop.services.refusals import OperatorRefusal, named_error_payload

    payload = named_error_payload(OperatorRefusal("Quantidade inválida."), code="closing_refused")
    assert payload["code"] == "closing_refused"


def test_guarda_o1_nao_tem_divida_na_baseline():
    baseline = json.loads((ROOT / "scripts/constitution-baseline.json").read_text())["refusal_has_detail"]
    dividas = [k for k, e in baseline.items() if e["classe"] == "violacao"]
    excecoes = [k for k, e in baseline.items() if e["classe"] == "excecao"]
    assert dividas == []
    assert len(excecoes) == 8
