"""Duas telas abrem a mesma gaveta: a segunda recebe o fundo que está no livro (DEV-2026-1751)."""

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.urls import reverse
from shopman.cashman.models import Entry, Shift, Terminal

from shopman.backstage.tests.support import trust_station
from shopman.shop.models import Shop

pytestmark = pytest.mark.django_db


@pytest.fixture
def abrir(client):
    Shop.objects.create(name="Loja")
    Terminal.objects.create(ref="balcao", label="Balcão")
    user = get_user_model().objects.create_user("ana", password="x", is_staff=True)
    user.user_permissions.add(Permission.objects.get(codename="operate_pos", content_type__app_label="cashman"))
    trust_station(client, "balcao")
    client.force_login(user)

    def _abrir(valor: str, chave: str) -> dict:
        resposta = client.post(
            reverse("api-backstage-pos-cash-open"),
            {"opening_amount": valor, "terminal_ref": "balcao", "client_request_id": chave},
            content_type="application/json",
        )
        assert resposta.status_code == 200, resposta.content
        return resposta.json()

    return _abrir


def test_a_segunda_tela_recebe_o_fundo_gravado_e_nao_o_digitado(abrir):
    assert abrir("80,00", "tela-1").get("float_q") == 8000

    segunda = abrir("100,00", "tela-2")

    assert segunda.get("float_q") == 8000
    assert Shift.objects.count() == 1
    assert Entry.objects.get(kind=Entry.Kind.FLOAT_IN).amount_q == 8000


def test_abrir_sem_fundo_responde_zero(abrir):
    assert abrir("0", "tela-1").get("float_q") == 0
