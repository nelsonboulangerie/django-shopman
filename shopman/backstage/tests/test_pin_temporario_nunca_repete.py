"""O PIN temporário nunca é o que a pessoa já tinha (#6067 saiu da fila por isto; DEV-2026-1856)."""

import secrets

import pytest
from django.contrib.auth import get_user_model
from shopman.doorman.models import PinCredential

from shopman.backstage.services import operator as operator_service

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize(
    "gera", [operator_service.reset_operator_pin, operator_service.issue_own_temp_pin], ids=["reset", "o próprio"]
)
def test_o_sorteio_que_repete_o_pin_atual_e_refeito(monkeypatch, gera):
    ana = get_user_model().objects.create_user("ana", password="x", is_staff=True)
    PinCredential.set_for(ana, "1234")
    sorteio = iter("1234" "1234" "5678")
    monkeypatch.setattr(secrets, "choice", lambda _: next(sorteio))

    temporario = gera(ana)

    credencial = PinCredential.objects.get(user=ana)
    assert not credencial.verify("1234"), "o PIN antigo seguiu abrindo depois da troca"
    assert temporario == "5678" and credencial.verify("5678") and credencial.must_change


def test_o_primeiro_pin_de_quem_nao_tinha_nenhum(monkeypatch):
    bia = get_user_model().objects.create_user("bia", password="x", is_staff=True)
    sorteio = iter("1234")
    monkeypatch.setattr(secrets, "choice", lambda _: next(sorteio))

    assert operator_service.issue_first_pin(bia) == "1234"
