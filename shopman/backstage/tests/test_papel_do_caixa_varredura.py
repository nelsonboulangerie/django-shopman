"""O comprovante de caixa que o balcão nunca respondeu vira alerta, uma vez por lançamento (#5652).

A tela pode morrer entre a impressão e o registro (aba fechada, rede caída, agente
pendurado). O servidor não esquece: o passo rápido do ``maintenance_worker`` acha a
saída ou entrada de caixa sem NENHUM resultado do papel e avisa o gerente. Um alerta
por lançamento, para sempre; qualquer resposta do balcão o fecha; o histórico antigo
não alerta. O livro não muda: "o balcão não disse" já é a ausência de filho.
"""

from __future__ import annotations

import base64
from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone
from shopman.cashman import services as cash
from shopman.cashman.models import Entry, Shift, Terminal

from shopman.backstage.models import OperatorAlert
from shopman.backstage.services.receipt_verify import code_for
from shopman.shop.management.commands.maintenance_worker import FAST_COMMANDS

pytestmark = pytest.mark.django_db


@pytest.fixture
def balcao(client):
    from shopman.backstage.tests.pos_test_runtime import bind_station
    from shopman.shop.models import Shop

    Shop.objects.create(name="Loja")
    user = get_user_model().objects.create_user(username="marina", password="x", is_staff=True)
    user.user_permissions.add(
        Permission.objects.get(content_type=ContentType.objects.get_for_model(Shift), codename="operate_pos")
    )
    shift = cash.open_shift(operator=user, terminal=Terminal.default(), float_q=10000)
    client.force_login(user)
    bind_station(client, shift.terminal.ref)
    return client, shift


def _lancamento(shift, *, ha: timedelta, kind=Entry.Kind.CASH_OUT):
    gerente, _ = get_user_model().objects.get_or_create(username="joyce", defaults={"is_staff": True})
    amount = -5000 if kind == Entry.Kind.CASH_OUT else 2000
    return cash.record(
        kind, shift=shift, operator=shift.opened_by, approved_by=gerente if kind == Entry.Kind.CASH_OUT else None,
        amount_q=amount, reason="pagamento do gás", at=timezone.now() - ha,
    )


def _passo_rapido():
    """O que o worker roda a cada 30 s entre os ciclos."""
    for command in FAST_COMMANDS:
        call_command(command)


def _alertas(entry):
    return OperatorAlert.objects.filter(message__contains=code_for(entry.pk))


def _diz(client, entry, **body):
    return client.post(
        reverse("api-backstage-pos-cash-receipt", args=[entry.pk]), data=body, content_type="application/json"
    )


def test_comprovante_sem_resposta_vira_alerta_uma_vez_por_lancamento(balcao):
    _, shift = balcao
    saida = _lancamento(shift, ha=timedelta(minutes=5))
    entrada = _lancamento(shift, ha=timedelta(minutes=5), kind=Entry.Kind.CASH_IN)

    _passo_rapido()

    assert _alertas(saida).count() == 1
    assert _alertas(entrada).count() == 1
    alerta = _alertas(saida).get()
    assert alerta.resolved_at is None
    assert "R$ 50,00" in alerta.message and "marina" in alerta.message
    assert "Segunda via" in alerta.message and "Relatório de caixa" in alerta.message
    assert "—" not in alerta.message

    # Para sempre: nem o alerta aberto nem o fechado à mão deixam nascer outro.
    _passo_rapido()
    from shopman.shop.adapters import alert as alert_adapter

    alert_adapter.resolve_pk(alerta.pk, actor="joyce")
    _passo_rapido()
    assert _alertas(saida).count() == 1
    # E o livro não muda: a ausência de filho segue sendo "o balcão não disse".
    assert not saida.children.exists()


def test_qualquer_resultado_do_balcao_fecha_o_alerta(balcao):
    client, shift = balcao
    saida = _lancamento(shift, ha=timedelta(minutes=5))
    _passo_rapido()
    assert _alertas(saida).filter(resolved_at__isnull=True).count() == 1

    resposta = _diz(client, saida, status="failed", detail="sem papel na bobina")

    assert resposta.status_code == 200, resposta.content
    assert _alertas(saida).get().resolved_at is not None
    _passo_rapido()
    assert _alertas(saida).count() == 1


def test_so_o_recente_sem_resposta_alerta_e_nunca_o_historico(balcao, monkeypatch):
    client, shift = balcao
    no_prazo = _lancamento(shift, ha=timedelta(seconds=30))
    respondido = _lancamento(shift, ha=timedelta(minutes=5))
    assert _diz(client, respondido, status="sent").status_code == 200
    ontem = _lancamento(shift, ha=timedelta(hours=25))
    sem_resposta = _lancamento(shift, ha=timedelta(minutes=5))

    _passo_rapido()

    assert _alertas(sem_resposta).count() == 1
    assert not _alertas(no_prazo).exists()
    assert not _alertas(respondido).exists()
    assert not _alertas(ontem).exists()

    # O lançamento de antes da varredura existir é história, não aviso.
    from shopman.backstage.services import cash_paper

    antes = _lancamento(shift, ha=timedelta(minutes=10))
    monkeypatch.setattr(cash_paper, "NOT_BEFORE", antes.at + timedelta(seconds=1))
    _passo_rapido()
    assert not _alertas(antes).exists()


def test_o_trabalho_de_impressao_leva_o_id_do_lancamento(balcao):
    client, shift = balcao
    saida = _lancamento(shift, ha=timedelta(minutes=1))

    corpo = client.get(reverse("api-backstage-pos-cash-receipt", args=[saida.pk])).json()

    assert corpo["title"] == f"comprovante:sangria:{saida.pk}"
    assert base64.b64decode(corpo["payload_b64"])
