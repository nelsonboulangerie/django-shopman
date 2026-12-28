"""O1: a recusa diz o que aconteceu, e o texto da exceção fica no log.

Cobre os três caminhos que ainda levavam texto genérico à tela no WP-OK-O1
(#3910): exceção não mapeada em /api/v1/, geocoding reverso e CatalogError do
Core. Também prova que as recusas de operador dos caminhos tocados nasceram com
nome e que a resposta leva ``error.code``.
"""

from __future__ import annotations

import json
from unittest.mock import Mock, patch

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
    default_500 = Mock(return_value=sentinel)
    monkeypatch.setattr("django.views.defaults.server_error", default_500)
    admin_request = RequestFactory().get("/admin/")
    assert server_error(admin_request) is sentinel
    default_500.assert_called_once_with(admin_request, template_name="500.html")


@pytest.mark.django_db
@pytest.mark.parametrize("payload", [
    {"status": "ZERO_RESULTS", "results": []},
    {"status": "OK", "results": []},
])
def test_geocoding_sem_resultado_fala_portugues_com_saida(payload):
    body = json.dumps(payload).encode()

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


@pytest.mark.parametrize(("code", "message"), [
    ("LISTING_NOT_FOUND", "Mudança aplicada, mas este canal não existe mais. Atualize a tela."),
    ("LISTING_NOT_ACTIVE", "Mudança aplicada, mas este canal está pausado. Ative o canal e sincronize de novo."),
    ("PROJECTION_BACKEND_NOT_CONFIGURED", "Mudança aplicada, mas este canal não tem vitrine externa configurada. Peça ao suporte técnico para configurar a vitrine externa."),
    ("CODIGO_NOVO", "Mudança aplicada, mas não foi possível sincronizar esta vitrine agora. Tente de novo."),
])
def test_catalog_error_do_core_e_traduzido_por_codigo(code, message, monkeypatch):
    from shopman.offerman.exceptions import CatalogError as OffermanCatalogError

    monkeypatch.setattr("shopman.offerman.conf.get_projection_backend", lambda ref: object())

    def falha(*args, **kwargs):
        raise OffermanCatalogError(code, listing_ref="salao")

    monkeypatch.setattr("shopman.offerman.service.CatalogService.project_listing", falha)

    with pytest.raises(CatalogError) as exc:
        _reconcile_if_projected("salao")

    assert str(exc.value) == message
    assert code not in str(exc.value)


def test_recipe_compare_invalid_version_e_recusa_nomeada():
    from shopman.backstage.projections.recipe_book import parse_version_ref

    with pytest.raises(OperatorRefusal):
        parse_version_ref("foo")


def test_invariantes_internas_continuam_value_error():
    import inspect

    from shopman.shop.services import operator_orders

    assert 'raise ValueError("Linhas movidas não conferem com o destino.")' in inspect.getsource(
        __import__("shopman.shop.services.pos", fromlist=["pos"])._carry_kitchen_state
    )
    assert 'raise ValueError("Comentário vazio")' in inspect.getsource(operator_orders.add_comment)
    assert 'raise ValueError("Unknown revision field")' in inspect.getsource(operator_orders.operational_revision)


def test_recusas_de_operador_nascem_com_nome():
    with pytest.raises(OperatorRefusal):
        normalize_tab_ref("")
    with pytest.raises(OperatorRefusal) as exc:
        _parse_qty("1O")
    assert exc.value.recovery == "Use um número inteiro, por exemplo 3."
    assert issubclass(PosIntentError, OperatorRefusal)


def test_fechamento_publica_o_recovery_da_quantidade_ilegivel(monkeypatch):
    from types import SimpleNamespace

    from django.test import RequestFactory

    from shopman.backstage.api import operations
    from shopman.backstage.api.operations import DayClosingView

    monkeypatch.setattr(operations.closing_service, "closing_day", lambda raw: None)
    monkeypatch.setattr(operations, "build_day_closing", lambda **kwargs: SimpleNamespace(already_closed=False, items=[]))

    def recusa(**kwargs):
        raise OperatorRefusal(
            "Quantidade inválida: '1O'. Use um número inteiro.",
            recovery="Use um número inteiro, por exemplo 3.",
        )

    monkeypatch.setattr(operations.closing_service, "perform_day_closing", recusa)
    request = RequestFactory().post("/api/v1/backstage/closing/", {})
    request.user = SimpleNamespace(get_username=lambda: "gerente")

    response = DayClosingView().post(request)

    assert response.status_code == 400
    assert response.data["error"]["code"] == "closing_refused"
    assert response.data["error"]["recovery"] == "Use um número inteiro, por exemplo 3."


def test_recusa_de_catalogo_leva_error_code():
    body = _not_applied(CatalogError("Produto não encontrado."))

    assert body["detail"] == "Produto não encontrado."
    assert body["error"] == {"code": "catalog_refused", "message": "Produto não encontrado."}


def test_falha_do_caixa_nao_publica_base_error_e_nomeia_cash_error():
    from shopman.cashman.exceptions import CashError
    from shopman.utils.exceptions import BaseError

    from shopman.backstage.api.operations import _falha_do_caixa

    sistema = _falha_do_caixa(BaseError("SKU_NOT_FOUND"), "Falha segura.")
    assert sistema.status_code == 500
    assert sistema.data["detail"] == "Falha segura."

    recusa = _falha_do_caixa(CashError("SHIFT_NOT_OPEN", "Abra o caixa."), "Falha segura.")
    assert recusa.status_code == 400
    assert recusa.data == {
        "detail": "Abra o caixa.",
        "error": {"code": "SHIFT_NOT_OPEN", "message": "Abra o caixa."},
    }


def test_recipe_compare_view_devolve_o_codigo_da_recusa():
    from types import SimpleNamespace

    from shopman.backstage.api.recipe_book import RecipeCompareView

    response = RecipeCompareView().get(SimpleNamespace(query_params={"a": "foo", "b": "bar"}))

    assert response.status_code == 400
    assert response.data["error"]["code"] == "recipe_compare_refused"
    assert response.data["error"]["message"]
    assert response.data["error"].get("recovery") == "Use <ref>@<n>."


@pytest.mark.django_db
def test_cancelamento_recusado_devolve_o_codigo_order_refused(client, monkeypatch):
    from django.contrib.auth.models import Permission, User
    from django.contrib.contenttypes.models import ContentType
    from django.urls import reverse
    from shopman.orderman.models import Order

    from shopman.backstage.services import orders as orders_service
    from shopman.shop.models import Shop
    from shopman.shop.services.operator_orders import operational_revision

    Shop.objects.create(name="Loja O1")
    user = User.objects.create_user("o1-orders", password="pw", is_staff=True)
    user.user_permissions.add(
        Permission.objects.get(
            content_type=ContentType.objects.get(app_label="shop", model="shop"),
            codename="manage_orders",
        )
    )
    order = Order.objects.create(
        ref="ORD-O1-REFUSED",
        channel_ref="web",
        status="accepted",
        total_q=1500,
        data={"customer": {"name": "Ana"}, "payment": {"method": "cash"}},
    )
    client.force_login(user)

    def recusa(order, reason_key):
        raise OperatorRefusal("O motivo mudou no marketplace. Atualize a lista e tente de novo.")

    monkeypatch.setattr(orders_service, "prepare_cancellation", recusa)

    response = client.post(
        reverse("api-backstage-order-cancel", args=[order.ref]),
        data={
            "reason_key": "out_of_stock",
            "expected_actor_id": user.pk,
            "base_revision": operational_revision(order),
            "idempotency_key": "o1-order-refused",
        },
        content_type="application/json",
    )

    assert response.status_code == 400
    payload = response.json()
    assert payload["error"]["code"] == "order_refused"
    assert payload["error"]["message"] == "O motivo mudou no marketplace. Atualize a lista e tente de novo."


def test_recipe_compare_view_aponta_o_campo_invalido(monkeypatch):
    from types import SimpleNamespace

    from shopman.backstage.api.recipe_book import RecipeCompareView
    from shopman.backstage.projections import recipe_book as projections

    def resolve(value):
        projections.parse_version_ref(value)
        return SimpleNamespace()

    monkeypatch.setattr(projections, "resolve_version", resolve)

    response = RecipeCompareView().get(
        SimpleNamespace(query_params={"a": "massa-tradicao@1", "b": "bar"})
    )

    assert response.status_code == 400
    assert response.data["field"] == "b"
    assert response.data["error"]["code"] == "recipe_compare_refused"
    assert response.data["errors"] == {"b": [response.data["detail"]]}


def test_recipe_compare_recusa_numero_unicode(monkeypatch):
    from types import SimpleNamespace

    from shopman.backstage.api.recipe_book import RecipeCompareView
    from shopman.backstage.projections import recipe_book as projections

    def resolve(value):
        projections.parse_version_ref(value)
        return SimpleNamespace()

    monkeypatch.setattr(projections, "resolve_version", resolve)

    try:
        response = RecipeCompareView().get(
            SimpleNamespace(query_params={"a": "massa@1", "b": "massa@²"})
        )
    except ValueError as exc:
        raise AssertionError("a referência inválida escapou como ValueError") from exc

    assert response.status_code == 400
    assert response.data["field"] == "b"
    assert response.data["error"]["recovery"] == "Use <ref>@<n>."
