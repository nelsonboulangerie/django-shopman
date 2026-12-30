"""Telefone digitado não encerra a sacola do dono do número (concierge, etapa 5, conserto 9).

O pedido selado encerra as outras sacolas abertas da mesma pessoa e devolve as reservas delas.
"A mesma pessoa" é quem PROVOU o número (``customer.ref`` na sacola): um telefone sem prova é só
texto, e qualquer um digita o de outro. Pela mesma razão, o endereço, a etiqueta e o nome que vêm no
pedido só entram na conta de quem provou.
"""
from __future__ import annotations

from datetime import timedelta

import pytest
from django.core.cache import cache
from django.test import Client
from django.utils import timezone
from shopman.guestman.models import Customer, CustomerAddress
from shopman.orderman.models import Order, Session

from shopman.shop.services import checkout, sessions
from shopman.shop.services import customer as customer_service
from shopman.storefront.tests._checkout_auth import authenticate_checkout
from shopman.storefront.tests._checkout_baseline import with_baseline
from shopman.storefront.tests._pickup_today import today_pickup_slot
from shopman.storefront.tests.api.test_storefront_surface import _seed_surface

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("service_hours_clock")]

ANA, BIA = "+5543999990001", "+5543999990002"


@pytest.fixture(autouse=True)
def _fresh_rate_limit():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def loja(db):
    _seed_surface()


def _navegador(phone: str | None = None, ref: str = "") -> tuple[Client, Session]:
    """Um navegador com um pão na sacola; com ``phone``, já entrou na conta."""
    client = Client()
    if phone:
        authenticate_checkout(client, phone=phone, ref=ref)
    added = client.put("/api/v1/cart/skus/PAO-FRANCES/", data={"qty": 1}, content_type="application/json")
    assert added.status_code == 200, added.content
    return client, Session.objects.get(session_key=client.session["cart_session_key"])


def _envia(client: Client, phone: str):
    payload = with_baseline(client, {
        "name": "Ana", "phone": phone, "payment_method": "cash", "fulfillment_type": "pickup",
        "delivery_date": timezone.localdate().isoformat(), "delivery_time_slot": today_pickup_slot(),
    })
    return client.post("/api/v1/checkout/", data=payload, content_type="application/json")


def _estado(session: Session) -> str:
    session.refresh_from_db()
    return session.state


def _da_conversa(session: Session, phone: str) -> None:
    """A sacola aberta como a conversa a deixa: o telefone é a alça dela."""
    Session.objects.filter(pk=session.pk).update(handle_type="phone", handle_ref=phone)


def test_no_site_o_telefone_digitado_nao_vale_nem_com_entrada_nem_sem(loja):
    _, da_bia = _navegador(BIA, "BIA")
    _da_conversa(da_bia, BIA)

    anonimo, _ = _navegador()
    assert _envia(anonimo, BIA).status_code == 403
    assert _estado(da_bia) == "open"

    ana, _ = _navegador(ANA, "ANA")
    enviado = _envia(ana, BIA)
    assert enviado.status_code == 201, enviado.content
    pedido = Order.objects.get(ref=enviado.json()["order_ref"])
    assert pedido.data["customer"]["phone"] == ANA, "vale o número provado, não o digitado"
    assert _estado(da_bia) == "open"


def test_no_site_quem_entrou_encerra_a_propria_sacola_do_outro_navegador(loja):
    _, antiga = _navegador(ANA, "ANA")
    ana, _ = _navegador(ANA, "ANA")
    enviado = _envia(ana, ANA)
    assert enviado.status_code == 201, enviado.content
    assert _estado(antiga) == "abandoned"


def _sela(session: Session, customer: dict, **more) -> None:
    checkout.process(
        session_key=session.session_key, channel_ref="web",
        data={"customer": customer, "fulfillment_type": "pickup", "payment": {"method": "cash"},
              "delivery_date": (timezone.localdate() + timedelta(days=1)).isoformat(), **more},
        idempotency_key=sessions.new_idempotency_key(),
        expected_total_q=sum(item["line_total_q"] for item in session.items), expected_revision=session.rev,
    )


def test_o_fechamento_sem_numero_provado_nao_encerra_a_sacola_de_ninguem(loja):
    _, da_bia = _navegador(BIA, "BIA")
    _da_conversa(da_bia, BIA)
    _, de_quem_digitou = _navegador()
    _sela(de_quem_digitou, {"name": "Alguém", "phone": BIA})
    assert _estado(de_quem_digitou) == "committed"
    assert _estado(da_bia) == "open"


def test_o_fechamento_de_quem_provou_encerra_a_sacola_que_so_tem_o_telefone(loja):
    dona = Customer.objects.create(ref="BIA", first_name="Bia", phone=BIA)
    _, antiga = _navegador()
    _da_conversa(antiga, BIA)
    _, nova = _navegador()
    _sela(nova, {"ref": dona.ref, "name": "Bia", "phone": BIA})
    assert _estado(antiga) == "abandoned"


RUA = "Rua das Flores, 45, Centro, Londrina - PR"
ENTREGA = {"fulfillment_type": "delivery", "delivery_address": RUA, "address_label": {"key": "home", "custom": ""},
           "delivery_address_structured": {"route": "Rua das Flores", "street_number": "45", "neighborhood": "Centro",
                                           "city": "Londrina", "state_code": "PR", "postal_code": "86020-000"}}


def _entrega(callbacks, customer: dict, *vezes) -> Order:
    """O pedido de entrega com tudo o que roda depois do commit; ``vezes``, o que a recuperação refaz."""
    _, sacola = _navegador()
    with callbacks(execute=True):
        _sela(sacola, customer, **ENTREGA)
    pedido = Order.objects.get()
    for refaz in vezes:
        refaz(pedido)
    return pedido


def _refaz(pedido: Order) -> None:
    checkout.recover_post_commit_side_effects(pedido.ref)
    customer_service.ensure(Order.objects.get(pk=pedido.pk))


@pytest.mark.parametrize("ja_tem", [False, True])
def test_a_entrega_de_quem_nao_provou_nao_muda_a_conta_do_numero(loja, django_capture_on_commit_callbacks, ja_tem):
    dona = Customer.objects.create(ref="BIA", first_name="", phone=BIA)
    if ja_tem:
        CustomerAddress.objects.create(customer=dona, label="other", formatted_address=RUA, is_default=True)
    pedido = _entrega(django_capture_on_commit_callbacks, {"name": "Alguém", "phone": BIA}, _refaz)
    assert pedido.data["delivery_address"] == RUA, "o pedido leva o endereço"
    dona.refresh_from_db()
    assert dona.first_name == ""
    assert list(dona.addresses.values_list("formatted_address", "label")) == ([(RUA, "other")] if ja_tem else [])


def test_o_numero_sem_conta_ganha_conta_e_nao_ganha_endereco(loja, django_capture_on_commit_callbacks):
    _entrega(django_capture_on_commit_callbacks, {"name": "Alguém", "phone": BIA}, _refaz)
    assert Customer.objects.get(phone=BIA).first_name == "Alguém" and not CustomerAddress.objects.exists()


def test_a_entrega_de_quem_provou_continua_guardando_o_endereco(loja, django_capture_on_commit_callbacks):
    dona = Customer.objects.create(ref="BIA", first_name="", phone=BIA)
    _entrega(django_capture_on_commit_callbacks, {"ref": "BIA", "name": "Bia", "phone": BIA})
    dona.refresh_from_db()
    assert dona.first_name == "Bia"
    assert list(dona.addresses.values_list("formatted_address", "label", "is_default")) == [(RUA, "home", True)]
