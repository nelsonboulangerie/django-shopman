"""O comprovante de caixa que o balcão nunca respondeu vira alerta, uma vez por lançamento (#5652).

Pelo passo rápido do ``maintenance_worker``: qualquer resposta do balcão fecha o alerta, o
histórico antigo não alerta e o livro não muda.
"""

from __future__ import annotations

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
    for entrada in FAST_COMMANDS:
        command, kwargs = entrada if isinstance(entrada, tuple) else (entrada, {})
        call_command(command, **kwargs)


def _alertas(entry):
    return OperatorAlert.objects.filter(type="cash_receipt_unanswered", technical_detail=f"cash_entry={entry.pk};")


def _diz(client, entry, **body):
    return client.post(
        reverse("api-backstage-pos-cash-receipt", args=[entry.pk]), data=body, content_type="application/json"
    )


def test_comprovante_sem_resposta_vira_alerta_uma_vez_por_lancamento(balcao, settings):
    _, shift = balcao
    saida = _lancamento(shift, ha=timedelta(minutes=5))
    entrada = _lancamento(shift, ha=timedelta(minutes=5), kind=Entry.Kind.CASH_IN)

    _passo_rapido()

    assert _alertas(saida).count() == 1
    assert _alertas(entrada).count() == 1
    alerta = _alertas(saida).get()
    assert alerta.resolved_at is None
    assert alerta.message.startswith("Saída de caixa das ") and "marina" in alerta.message
    assert "impressora do balcão" in alerta.message and "Segunda via" in alerta.message
    # Caixa cego: o aviso não diz valor; e a identidade é o id, não o código assinado.
    assert "R$" not in alerta.message and code_for(saida.pk) not in alerta.message
    assert "—" not in alerta.message

    # Para sempre: nem o alerta aberto, nem o giro da SECRET_KEY, nem o fechado à mão deixam nascer outro.
    settings.SECRET_KEY_FALLBACKS, settings.SECRET_KEY = [settings.SECRET_KEY], "outra-chave-de-teste"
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


def test_resultado_que_chega_enquanto_o_alerta_nasce_nao_deixa_alerta_aberto(balcao, monkeypatch):
    client, shift = balcao
    saida = _lancamento(shift, ha=timedelta(minutes=5))
    _passo_rapido()
    assert _alertas(saida).count() == 1, "a varredura não alertou"
    OperatorAlert.objects.all().delete()  # o mesmo lançamento, de novo na corrida

    from shopman.backstage.services import cash_paper

    original = cash_paper._alert

    def responde_no_meio(entry, key):
        assert _diz(client, entry, status="printed").status_code == 200
        return original(entry, key)

    monkeypatch.setattr(cash_paper, "_alert", responde_no_meio)
    _passo_rapido()

    assert not _alertas(saida).filter(resolved_at__isnull=True).exists()


def test_quem_recebe_o_alerta_alcanca_o_destino(balcao):
    from shopman.backstage.projections.alerts import alert_home
    from shopman.backstage.services.alerts import visible_alert_audiences
    from shopman.shop.models import Channel, Shop

    Channel.objects.create(ref="pdv", name="Balcão", is_active=True)
    client, shift = balcao
    gerente = shift.opened_by
    gerente.user_permissions.add(
        Permission.objects.get(content_type=ContentType.objects.get_for_model(Shop), codename="manage_orders")
    )
    gerente = get_user_model().objects.get(pk=gerente.pk)
    saida = _lancamento(shift, ha=timedelta(minutes=5))
    _passo_rapido()

    assert _alertas(saida).count() == 1, "a varredura não alertou"
    alerta = _alertas(saida).get()
    assert alerta.audience in visible_alert_audiences(gerente)
    surface, path, _label = alert_home(alerta.type)
    assert (surface, path) == ("pos", "/")
    client.force_login(gerente)
    assert client.get(reverse("api-backstage-pos")).status_code == 200


def test_o_trabalho_de_impressao_leva_o_id_do_lancamento(balcao):
    client, shift = balcao
    saida = _lancamento(shift, ha=timedelta(minutes=1))

    corpo = client.get(reverse("api-backstage-pos-cash-receipt", args=[saida.pk])).json()
    assert corpo["title"] == f"comprovante:sangria:{saida.pk}"
