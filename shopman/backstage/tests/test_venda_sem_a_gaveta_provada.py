"""A venda em dinheiro que o livro não prova ter passado com a gaveta fechada vira alerta (#5697).

Pela entrada real: a venda fecha pelo serviço do PDV (o fato da gaveta vai à linha ``sale``) e a
varredura do ``maintenance_worker`` lê o livro. Num balcão que abre a gaveta por software, a venda
com a gaveta lida fechada não acusa; sem o fato, lida aberta ou não lida, acusa uma vez por caixa
e falta, com o gesto de quem recebe.
"""

from __future__ import annotations

import pytest
from django.core.management import call_command
from django.utils import timezone

from shopman.backstage.models import OperatorAlert
from shopman.shop.management.commands.maintenance_worker import MAINTENANCE_COMMANDS
from shopman.shop.tests.test_pos_cash_ledger import _Counter

pytestmark = pytest.mark.django_db

FECHADA = {"lock": "armed", "reading": "closed", "cause": "read_closed", "age_ms": 900}
ABERTA = {"lock": "armed", "reading": "open", "cause": "manager_override", "age_ms": 1200}
NAO_LIDA = {"lock": "armed", "reading": "unknown", "cause": "not_checked", "age_ms": 0}
TRAVA_DESLIGADA = {"lock": "off", "reading": "unknown", "cause": "never_measured", "age_ms": 0}


@pytest.fixture
def balcao():
    """Um balcão com gaveta pelo agente local (``can_kick``)."""
    counter = _Counter()
    terminal = counter.shift.terminal
    terminal.metadata = {"hardware": {"cash_drawer": {"adapter": "agent", "token": "tok-gaveta"}}}
    terminal.save(update_fields=["metadata"])
    return counter


def _varre():
    """O passo do ciclo do ``maintenance_worker`` que lê o livro."""
    assert "sweep_cash_drawer_gates" in MAINTENANCE_COMMANDS, "a varredura da gaveta não está no ciclo do worker"
    call_command("sweep_cash_drawer_gates")


def _alertas():
    return list(OperatorAlert.objects.filter(type="pos_cash_sale_drawer_unproven").order_by("pk"))


def _vende(counter, ref, gate=None):
    extra = {"drawer_gate": gate} if gate is not None else {}
    return counter.close(client_request_id=ref, **extra)


def test_venda_com_a_gaveta_lida_fechada_nao_acusa(balcao):
    _vende(balcao, "pos:boa-1", FECHADA)

    _varre()

    assert _alertas() == []


@pytest.mark.parametrize(
    "gate, falta, gesto",
    [
        (None, "missing", "Recarregue o PDV no balcão desse caixa."),
        (ABERTA, "open", "Confira com quem liberou o motivo e se a gaveta já fechou."),
        (NAO_LIDA, "unknown", "recarregue o PDV no balcão desse caixa."),
        (TRAVA_DESLIGADA, "unknown", "toque em Ligar a trava"),
    ],
)
def test_venda_sem_a_gaveta_provada_fechada_acusa_com_o_gesto(balcao, gate, falta, gesto):
    result = _vende(balcao, "pos:falta-1", gate)

    _varre()

    (alerta,) = _alertas()
    assert alerta.technical_detail == f"cash_shift={balcao.shift.pk};drawer={falta};"
    assert alerta.audience == "operations"
    assert alerta.resolved_at is None
    assert result.order_ref in alerta.message
    assert "marina" in alerta.message
    assert gesto in alerta.message
    assert "—" not in alerta.message and "–" not in alerta.message


def test_um_alerta_por_caixa_e_falta_mesmo_fechado_a_mao(balcao):
    _vende(balcao, "pos:falta-1")
    _vende(balcao, "pos:falta-2")
    _vende(balcao, "pos:aberta-1", ABERTA)
    _varre()
    OperatorAlert.objects.filter(type="pos_cash_sale_drawer_unproven").update(resolved_at=timezone.now())

    _vende(balcao, "pos:falta-3")
    _varre()

    assert sorted(a.technical_detail.split(";")[1] for a in _alertas()) == ["drawer=missing", "drawer=open"]


def test_balcao_de_gaveta_com_chave_nao_acusa():
    counter = _Counter()  # sem gaveta por software: a tela nem manda o fato
    _vende(counter, "pos:chave-1")

    _varre()

    assert _alertas() == []
