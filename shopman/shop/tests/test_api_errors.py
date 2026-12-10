"""Dialeto canônico de erro HTTP (``shopman/shop/api_errors.py``).

O EXCEPTION_HANDLER converte ValidationError de serializer para
``{detail, field, errors}`` — o shape que os fronts leem (``data.detail`` +
roteamento por ``data.field``). As demais exceções DRF passam intactas pelo
handler default (já carregam ``detail``).
"""

from __future__ import annotations

from rest_framework import exceptions, serializers

from shopman.shop.api_errors import (
    exception_handler,
    public_error_detail,
    validation_error_payload,
)


class _CheckoutLikeSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=120)
    phone = serializers.CharField(max_length=32)
    qty = serializers.IntegerField(required=False, min_value=0, max_value=99)


def _validation_exc(data: dict) -> exceptions.ValidationError:
    serializer = _CheckoutLikeSerializer(data=data)
    assert not serializer.is_valid()
    return exceptions.ValidationError(serializer.errors)


def test_field_error_becomes_detail_field_errors():
    exc = _validation_exc({"name": "Ana"})  # phone ausente
    response = exception_handler(exc, context={})

    assert response.status_code == 400
    assert response.data["field"] == "phone"
    assert response.data["detail"] == response.data["errors"]["phone"][0]
    assert isinstance(response.data["errors"]["phone"], list)


def test_serializer_messages_are_pt_br():
    # LANGUAGE_CODE=pt-br + locale pt_BR do DRF: a mensagem do validator chega
    # traduzida ao cliente, nunca em inglês.
    exc = _validation_exc({"name": "Ana", "phone": "43999", "qty": 1000000})
    response = exception_handler(exc, context={})

    assert response.data["field"] == "qty"
    assert "igual a 99" in response.data["detail"]
    assert "Ensure" not in response.data["detail"]


def test_first_field_wins_and_all_fields_are_preserved():
    exc = _validation_exc({})
    response = exception_handler(exc, context={})

    # `field` = primeiro campo na ordem do serializer; o mapa completo fica em errors.
    assert response.data["field"] == "name"
    assert set(response.data["errors"]) == {"name", "phone"}


def test_non_field_error_has_detail_without_field():
    response = exception_handler(exceptions.ValidationError("Carrinho expirou."), context={})

    assert response.status_code == 400
    assert response.data["detail"] == "Carrinho expirou."
    assert "field" not in response.data
    assert response.data["errors"]["non_field_errors"] == ["Carrinho expirou."]


def test_nested_errors_flatten_to_dotted_paths():
    payload = validation_error_payload(
        {
            "delivery_address_structured": {"cep": ["CEP inválido."]},
            "items": [{}, {"sku": ["SKU obrigatório."]}],
        }
    )

    assert payload["field"] == "delivery_address_structured.cep"
    assert payload["detail"] == "CEP inválido."
    assert payload["errors"]["delivery_address_structured.cep"] == ["CEP inválido."]
    assert payload["errors"]["items.1.sku"] == ["SKU obrigatório."]


def test_status_and_shape_preserved_for_other_drf_exceptions():
    # NotAuthenticated/NotFound já saem {"detail": ...} do handler default — o
    # dialeto exige apenas que detail exista, e ele existe.
    for exc, status in (
        (exceptions.NotAuthenticated(), 401),
        (exceptions.NotFound(), 404),
    ):
        response = exception_handler(exc, context={})
        assert response.status_code == status
        assert "detail" in response.data


def test_throttle_exposes_human_detail_and_machine_readable_wait():
    response = exception_handler(exceptions.Throttled(wait=2385.2), context={})

    assert response.status_code == 429
    assert response.data == {
        "detail": "Muitas tentativas em pouco tempo. Aguarde antes de tentar novamente.",
        "retry_after_seconds": 2386,
    }
    assert response.headers["Retry-After"] == "2386"


def test_sessao_caida_carrega_codigo_de_erro():
    # Sem código, a tela precisaria casar a mensagem em português para saber que
    # o caminho é login. `detail` e status ficam onde estavam — só o superset entra.
    response = exception_handler(exceptions.NotAuthenticated(), context={})

    assert response.data["error"]["code"] == "not_authenticated"
    assert response.data["detail"] == response.data["error"]["message"]
    assert "credenciais" in response.data["detail"].lower()


def test_recusa_de_permissao_comum_continua_sem_codigo():
    # Assert-NEGATIVO: nada foi alargado. É a AUSÊNCIA de `error` que diz ao front
    # "não há nada a oferecer aqui" — se todo 403 ganhasse código, a tela mandaria
    # o operador digitar senha para uma recusa que senha não resolve.
    response = exception_handler(exceptions.PermissionDenied(), context={})

    assert response.status_code == 403
    assert "error" not in response.data
    assert "detail" in response.data


def test_recusa_nomeada_continua_publicando_o_proprio_codigo():
    # O `station_locked` que já existia não pode ter sido afetado pela entrada do
    # NotAuthenticated no mesmo ramo.
    exc = exceptions.PermissionDenied("Estação travada.", code="station_locked")
    response = exception_handler(exc, context={})

    assert response.data["error"]["code"] == "station_locked"


def test_non_drf_exception_returns_none_for_handler500_path():
    # O 500 de /api/v1/ é do handler500 (JSON) e o alerta é do got_request_exception;
    # o handler do DRF não transforma a exceção em resposta aqui.
    assert exception_handler(RuntimeError("bug"), context={}) is None


def test_public_error_detail_keeps_business_refusal_text():
    from shopman.shop.services.refusals import OperatorRefusal

    assert public_error_detail(OperatorRefusal("Informe uma referência de comanda."), "Falha.") == (
        "Informe uma referência de comanda."
    )


def test_public_error_detail_hides_bare_value_error_text():
    # `ValueError` cru é o tipo do Python e do framework; só a recusa nomeada fala.
    assert public_error_detail(ValueError("invalid literal for int()"), "Falha.") == "Falha."


def test_public_error_detail_hides_core_error_code_and_english():
    from shopman.offerman.exceptions import CatalogError

    assert public_error_detail(CatalogError("SKU_NOT_FOUND"), "Falha.") == "Falha."


def test_public_error_detail_keeps_cash_message_without_the_code():
    from shopman.cashman.exceptions import CashError

    assert public_error_detail(CashError("SHIFT_NOT_OPEN", "Abra o caixa."), "Falha.") == "Abra o caixa."
    assert public_error_detail(CashError("SHIFT_NOT_OPEN"), "Falha.") == "Falha."


def test_public_error_detail_hides_core_error_that_is_only_a_code():
    from shopman.orderman.exceptions import OrderError

    assert public_error_detail(OrderError("no_handler"), "Falha.") == "Falha."
    assert public_error_detail(OrderError("missing_sku", "Falta o SKU."), "Falha.") == "Falta o SKU."


def test_public_error_detail_hides_backstage_order_error_text():
    from shopman.backstage.services.exceptions import OrderError

    assert public_error_detail(OrderError("Falha ao mudar o pedido."), "Falha.") == "Falha."


def test_public_error_detail_hides_unexpected_exception_text():
    from django.db import IntegrityError

    leaked = IntegrityError('duplicate key value violates unique constraint "orderman_session_pkey"')
    assert public_error_detail(leaked, "Falha ao salvar comanda.") == "Falha ao salvar comanda."
    assert public_error_detail(RuntimeError("/srv/app/secret.py"), "Falha.") == "Falha."
