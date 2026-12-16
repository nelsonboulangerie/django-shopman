"""Saída de caixa: o saldo se confere SOB a trava do turno (DEV-2026-1248).

A recusa da saída maior que a gaveta (beta 05/11, PDV-01) lia o saldo antes de
trancar o turno; a trava só vinha no ``cashman.record``, depois. Duas saídas
simultâneas viam o mesmo saldo, as duas passavam e o livro ficava negativo.

O teste reproduz a corrida sem threads (a CI do trilho rápido roda em SQLite, que
não tem trava de linha): a outra saída é gravada no instante em que este pedido
pede a trava do turno, que é quando, no Postgres, ele esperaria a outra transação
terminar. Com a leitura sob a trava, o saldo lido já é o de depois da outra saída.
Na simulação a outra saída mora na mesma conexão, e a recusa desfaz as duas; por
isso o teste olha a recusa e a linha DESTA saída, não o saldo final.
"""

from __future__ import annotations

from unittest import mock

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.db.models.query import QuerySet
from shopman.cashman import services as cash
from shopman.cashman.models import Entry, Shift, Terminal
from shopman.doorman.models import PinCredential

from shopman.backstage.services.exceptions import POSError
from shopman.backstage.services.pos import register_cash_movement
from shopman.shop.models import Channel, Shop

pytestmark = pytest.mark.django_db


def _grant(user, codename: str) -> None:
    ct = ContentType.objects.get_for_model(Shift)
    user.user_permissions.add(Permission.objects.get(content_type=ct, codename=codename))


@pytest.fixture
def gaveta():
    Shop.objects.create(name="Guard Shop", brand_name="Guard")
    Channel.objects.create(ref="pdv", name="PDV", is_active=True, config={})
    User = get_user_model()
    operador = User.objects.create_user(username="guard-op", password="x", is_staff=True)
    _grant(operador, "operate_pos")
    gerente = User.objects.create_user(username="guard-mgr", password="x", is_staff=True)
    _grant(gerente, "adjust_shift")
    PinCredential.set_for(gerente, "4321")
    shift = cash.open_shift(operator=operador, terminal=Terminal.default(), float_q=10000)
    return shift, operador, gerente


def test_a_outra_saida_que_entrou_enquanto_esperava_a_trava_conta_no_saldo(gaveta):
    shift, operador, gerente = gaveta
    # A recusa acima do saldo é só de quem vê o saldo (o dono, #5239): os dois
    # assinantes auditam o caixa, e a leitura segue sob a trava.
    _grant(operador, "audit_shift")
    _grant(gerente, "audit_shift")
    operador = type(operador).objects.get(pk=operador.pk)
    gerente = type(gerente).objects.get(pk=gerente.pk)
    original = QuerySet.select_for_update
    corrida = {"gravada": False}

    def trava_com_a_outra_saida_ja_gravada(qs, *args, **kwargs):
        # A outra saída (outro dispositivo) terminou enquanto este pedido esperava a trava.
        if qs.model is Shift and not corrida["gravada"]:
            corrida["gravada"] = True
            Entry.objects.create(
                shift=shift, operator=operador, approved_by=gerente,
                kind=Entry.Kind.CASH_OUT, amount_q=-10000, reason="outra saída",
            )
        return original(qs, *args, **kwargs)

    recusa = None
    with mock.patch.object(QuerySet, "select_for_update", trava_com_a_outra_saida_ja_gravada):
        try:
            register_cash_movement(
                operator=operador, movement_type="sangria",
                amount_raw="100,00", reason="esta saída",
                manager_approval={"username": gerente.username, "pin": "4321"},
            )
        except POSError as exc:
            recusa = exc

    assert corrida["gravada"], "a saída não pediu a trava do turno"
    assert recusa is not None, "duas saídas da mesma nota passaram: o livro ficou negativo"
    assert "não tem esse valor" in str(recusa)
    assert not Entry.objects.filter(shift=shift, reason="esta saída").exists()


def test_saida_dentro_do_saldo_segue_gravando_as_duas_assinaturas(gaveta):
    shift, operador, gerente = gaveta

    movimento = register_cash_movement(
        operator=operador, movement_type="sangria",
        amount_raw="100,00", reason="depósito",
        manager_approval={"username": gerente.username, "pin": "4321"},
    )

    assert movimento.amount_q == -10000
    assert movimento.approved_by == gerente
    assert cash.balance(shift) == 0
