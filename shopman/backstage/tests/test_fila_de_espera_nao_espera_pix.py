"""O pedido na fila de espera não aparece como "Aguardando Pix" no Gestor (#5185).

Política da casa (28/08/2026): a fornada de hoje não cobra para guardar a vaga. O
pedido da loja que entra na fila nasce sem cobrança e a cobrança nasce quando o
cliente confirma a vaga (``policies.waitlist_charge``).

Medido em 14/12/2026 no ``main``: nas duas etapas da fila (``fermata``, esperando o
lote, e ``confirming``, a vez é do cliente), sem cobrança nenhuma, o cartão dizia
``awaits_online_payment`` e o painel o recolhia na faixa "Aguardando pagamento",
com a linha "Aguardando Pix há N min". Quem opera lia que faltava pagamento quando
a verdade era "espera o lote" e, depois, "a vez é do cliente".

Pronto é: nas duas etapas o pedido não espera dinheiro online; o cartão fica em
Novos com o selo da fila e o aceite desligado com o motivo da fila, sem pedir
ninguém (nada a fazer até a vaga se confirmar) e sem contar no "para aceitar" da
Central. Depois que o cliente confirma, a cobrança existe e o Pix volta a ser a
verdade.
"""

from __future__ import annotations

import pytest
from django.contrib.auth.models import Permission, User
from django.contrib.contenttypes.models import ContentType
from django.test import override_settings

from shopman.backstage.projections import hub
from shopman.backstage.projections.order_queue import build_two_zone_queue
from shopman.backstage.tests import test_fila_de_hoje_cobra_na_confirmacao as fila_de_hoje
from shopman.backstage.tests.test_fila_de_hoje_cobra_na_confirmacao import (
    _cobrancas,
    _fechar,
    _hoje,
    _iniciar,
    _pedir,
    _planejar,
)
from shopman.shop.policies import order_payment
from shopman.shop.services import waitlist

pytestmark = pytest.mark.django_db

#: A casa como o teste da cobrança na confirmação a monta: canais da loja, baguete e ficha.
ficha = fila_de_hoje.ficha

ESPERA_O_LOTE = "Na fila de espera: o pedido espera o lote ficar pronto. Nada foi cobrado do cliente."


@pytest.fixture
def gestor(ficha):
    user = User.objects.create_user("gestor-fila", password="pw", is_staff=True)
    user.user_permissions.add(Permission.objects.get(
        content_type=ContentType.objects.get(app_label="shop", model="shop"), codename="manage_orders",
    ))
    return User.objects.get(pk=user.pk)


def _cartao(user, ref: str):
    queue = build_two_zone_queue(user=user)
    return {card.ref: card for card in queue.intake}[ref]


def _para_aceitar(user) -> list[str]:
    with override_settings(SHOPMAN_SURFACE_URLS={"gestor": "https://gestor.example.test/"}):
        return [item.key for item in hub.collect_operator_queue(user).items if item.kind == "order_to_accept"]


def _motivo_do_aceite(card) -> str:
    [confirm] = [action for action in card.actions if action.ref == "confirm"]
    assert confirm.enabled is False
    return confirm.reason


def _sem_espera_de_pix(user, order, *, selo: str) -> None:
    card = _cartao(user, order.ref)
    assert _cobrancas(order) == 0, "na fila nada foi cobrado"
    assert order_payment.awaits_online_payment(order) is False, "sem cobrança, o pedido não espera o Pix"
    assert card.awaits_online_payment is False, "o cartão fica em Novos, fora da faixa 'Aguardando pagamento'"
    assert card.attention == "", "nada a fazer até a vaga se confirmar: não toca nem entra na Fila"
    assert card.waitlist_label == selo
    assert card.can_confirm is False
    assert "Pix" not in _motivo_do_aceite(card)
    assert not any(order.ref in key for key in _para_aceitar(user)), "ninguém consegue aceitar ainda"


def test_esperando_o_lote_o_pedido_nao_espera_pix(ficha, gestor, django_capture_on_commit_callbacks):
    _planejar(ficha, _hoje())
    order = _pedir("web", 4, django_capture_on_commit_callbacks)
    assert waitlist.state_for(order) == waitlist.FERMATA

    _sem_espera_de_pix(gestor, order, selo="Na fila de espera")
    assert _motivo_do_aceite(_cartao(gestor, order.ref)) == ESPERA_O_LOTE


def test_a_vez_e_do_cliente_e_o_pedido_nao_espera_pix(ficha, gestor, django_capture_on_commit_callbacks):
    lote = _planejar(ficha, _hoje())
    order = _pedir("web", 4, django_capture_on_commit_callbacks)
    with django_capture_on_commit_callbacks(execute=True):
        _iniciar(lote)
    with django_capture_on_commit_callbacks(execute=True):
        _fechar(lote)
    order.refresh_from_db()
    assert waitlist.state_for(order) == waitlist.CONFIRMING

    _sem_espera_de_pix(gestor, order, selo="Aguardando o cliente confirmar")
    assert "a vez é do cliente" in _motivo_do_aceite(_cartao(gestor, order.ref))


def test_confirmada_a_vaga_a_cobranca_existe_e_o_pix_volta_a_ser_a_verdade(
    ficha, gestor, django_capture_on_commit_callbacks,
):
    lote = _planejar(ficha, _hoje())
    order = _pedir("web", 4, django_capture_on_commit_callbacks)
    with django_capture_on_commit_callbacks(execute=True):
        _iniciar(lote)
    with django_capture_on_commit_callbacks(execute=True):
        _fechar(lote)
    with django_capture_on_commit_callbacks(execute=True):
        assert waitlist.confirm(order) is True
    order.refresh_from_db()
    assert waitlist.state_for(order) == waitlist.CONFIRMED
    assert _cobrancas(order) == 1

    card = _cartao(gestor, order.ref)
    assert order_payment.awaits_online_payment(order) is True
    assert card.awaits_online_payment is True, "a cobrança nasceu: agora sim espera o Pix"
    assert card.attention == ""

