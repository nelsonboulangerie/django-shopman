"""As recusas do envio por mudança na conta falam a língua da loja (#3286).

Entre a revisão e o selo do pedido a conta pode mudar: o titular é desativado
(outra aba pediu a exclusão, a loja desativou o cadastro), a sacola é anonimizada
pela exclusão da conta, ou a identidade que a sacola carrega deixa de ser a de
quem está logado. O Core recusa com a frase dele ("O titular desta sessão não
está mais ativo.", "A identidade do cliente precisa ser confirmada novamente.",
"Esta sessão foi anonimizada e não aceita dados pessoais."), e a API repassava
essa frase como ``detail``: o cliente lia texto de sistema num toast, sem saída.

A loja decide a frase pelo ``error_code`` (``checkout.map_order_error``) e a
tela oferece a ação que resolve: entrar de novo quando a identidade mudou,
falar com a loja quando a conta não pode mais comprar.
"""

from __future__ import annotations

import pytest
from django.utils import timezone
from shopman.guestman.models import Customer
from shopman.orderman.exceptions import CommitError

from shopman.shop.services import checkout as checkout_service
from shopman.storefront.tests._checkout_auth import authenticate_checkout
from shopman.storefront.tests._checkout_baseline import with_baseline
from shopman.storefront.tests._pickup_today import today_pickup_slot
from shopman.storefront.tests.api.test_storefront_surface import _seed_surface

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("service_hours_clock")]

# O que o Core diz e o cliente nunca pode ler.
SYSTEM_WORDS = ("Sessão", "sessão", "identidade", "titular", "anonimizada")

ACCOUNT_INACTIVE = "Sua conta não está ativa. O pedido não foi enviado."
IDENTITY_CHANGED = "Seus dados mudaram durante o envio. O pedido não foi enviado."
BAG_ANONYMIZED = (
    "Sua conta foi excluída e esta sacola não pode mais ser usada. "
    "O pedido não foi enviado."
)
BAG_LOCKED = "Esta sacola não pode ser alterada. O pedido não foi enviado."

ADDRESS = {
    "formatted_address": "Rua das Flores, 1 - Centro, Londrina - PR",
    "route": "Rua das Flores",
    "street_number": "1",
    "city": "Londrina",
    "state_code": "PR",
    "postal_code": "86050-270",
    "neighborhood": "Centro",
}


def _payload() -> dict:
    return {
        "name": "Ana",
        "payment_method": "cash",
        "phone": "+5543999990001",
        "fulfillment_type": "delivery",
        "delivery_address": "Rua das Flores, 1",
        "delivery_address_structured": ADDRESS,
        "delivery_date": timezone.localdate().isoformat(),
        "delivery_time_slot": today_pickup_slot(),
    }


@pytest.fixture(autouse=True)
def _fresh_rate_limit():
    from django.core.cache import cache

    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def bag(client):
    """Cliente logado com um pão na sacola, pronto para enviar."""
    from shopman.shop.models import DeliveryZone, Shop

    authenticate_checkout(client)
    _seed_surface()
    DeliveryZone.objects.create(
        shop=Shop.objects.first(),
        name="Centro",
        zone_type=DeliveryZone.ZONE_TYPE_CEP_PREFIX,
        match_value="860",
        fee_q=600,
    )
    added = client.put("/api/v1/cart/skus/PAO-FRANCES/", data={"qty": 1}, content_type="application/json")
    assert added.status_code == 200, added.content
    return client


def _send(client, payload: dict, **headers):
    return client.post("/api/v1/checkout/", data=payload, content_type="application/json", **headers)


def _cart_session_key(client) -> str:
    return client.session["cart_session_key"]


def _once(effect):
    fired = []

    def run():
        if not fired:
            fired.append(True)
            effect()

    return run


def _when_the_bag_is_read(monkeypatch, effect):
    """Roda ``effect`` logo depois de a loja ler a sacola, antes de gravar escolhas."""
    from shopman.storefront.api import views

    real = views._cart_data
    run = _once(effect)

    def read(request):
        cart = real(request)
        run()
        return cart

    monkeypatch.setattr(views, "_cart_data", read)


def _assert_house_sentence(body: dict, expected: str) -> None:
    detail = body["detail"]
    assert detail == expected, detail
    assert not any(word in detail for word in SYSTEM_WORDS), detail
    assert "—" not in detail, detail


def test_conta_desativada_durante_o_envio_fala_a_frase_da_loja(bag, monkeypatch):
    """A conta deixa de estar ativa entre a revisão e o selo (outra aba desativou)."""
    client = bag
    payload = with_baseline(client, _payload())

    def deactivate():
        Customer.objects.filter(ref="CHECKOUT-TEST").update(is_active=False)

    _when_the_bag_is_read(monkeypatch, deactivate)

    resp = _send(client, payload)

    assert resp.status_code == 400, resp.content
    body = resp.json()
    _assert_house_sentence(body, ACCOUNT_INACTIVE)
    assert body["error_code"] == "customer_inactive"


def test_sacola_anonimizada_durante_o_envio_fala_a_frase_da_loja(bag, monkeypatch):
    """A exclusão da conta anonimiza a sacola entre a revisão e o selo."""
    from shopman.orderman.models import Session

    client = bag
    payload = with_baseline(client, _payload())

    def anonymize():
        Session.objects.filter(session_key=_cart_session_key(client), channel_ref="web").update(
            handle_type="anonymized",
            handle_ref="ANON-AO-LADO",
        )

    _when_the_bag_is_read(monkeypatch, anonymize)

    resp = _send(client, payload)

    assert resp.status_code == 400, resp.content
    body = resp.json()
    _assert_house_sentence(body, BAG_ANONYMIZED)
    assert body["error_code"] == "session_anonymized"
    # A sacola anonimizada não serve mais, e a API esquece a chave: o cardápio
    # precisa conseguir abrir uma sacola nova, e não bater na sessão de antes.
    assert "cart_session_key" not in client.session
    restarted = client.put(
        "/api/v1/cart/skus/PAO-FRANCES/",
        data={"qty": 1},
        content_type="application/json",
    )
    assert restarted.status_code == 200, restarted.content


def test_outra_conta_na_sacola_durante_o_envio_fala_a_frase_da_loja(bag, monkeypatch):
    """A sacola passa a apontar para outra conta antes do selo.

    A recusa do Core é ``customer_identity_mismatch``: o ref da sacola e o
    telefone de quem está logado não são do mesmo titular. A tela precisa dizer
    o que aconteceu e oferecer a entrada de novo.
    """
    from shopman.orderman.models import Session

    client = bag
    payload = with_baseline(client, _payload())
    outra = Customer.objects.create(
        ref="OUTRA-CONTA",
        first_name="Bia",
        phone="+5543988887777",
    )

    def change_the_owner():
        session = Session.objects.get(session_key=_cart_session_key(client), channel_ref="web")
        data = dict(session.data)
        data["customer"] = {**(data.get("customer") or {}), "ref": outra.ref}
        Session.objects.filter(pk=session.pk).update(data=data)

    _when_the_bag_is_read(monkeypatch, change_the_owner)

    resp = _send(client, payload)

    assert resp.status_code == 400, resp.content
    body = resp.json()
    _assert_house_sentence(body, IDENTITY_CHANGED)
    assert body["error_code"] == "customer_identity_mismatch"


@pytest.mark.parametrize(
    "code",
    ["customer_identity_changed", "customer_identity_ambiguous", "locked"],
    ids=["a_identidade_mudou_no_meio", "a_identidade_ficou_ambigua", "sacola_nao_editavel"],
)
def test_o_mapa_do_checkout_troca_a_frase_do_core_pela_da_loja(code):
    """Os códigos que só nascem em corrida (ou não nascem neste canal) também têm frase.

    ``customer_identity_changed`` é a irmã da corrida de ``_revalidate_session_customer``;
    ``locked`` não é alcançável no canal web (a sessão nasce com ``edit_policy="open"``),
    mas o mapa não pode devolver texto do Core se um dia chegar.
    """
    mapped = checkout_service.map_order_error(CommitError(code=code, message="texto do Core"))

    assert mapped is not None, code
    assert mapped.error_code == code
    assert mapped.detail == (IDENTITY_CHANGED if code.startswith("customer_identity_") else BAG_LOCKED), mapped.detail
