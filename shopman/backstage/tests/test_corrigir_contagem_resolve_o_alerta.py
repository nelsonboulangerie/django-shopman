"""A correção da contagem do dinheiro resolve o alerta que deixou de valer (#5280, DEV-2026-1281).

A correção da contagem de um caixa fechado (#5254) refaz o veredito da tolerância,
mas o ``cash_out_of_tolerance`` do veredito anterior ficava aberto, mesmo com a
contagem corrigida dentro da régua; e, se ela seguia fora, nascia um segundo
alerta ao lado do primeiro. Agora vale a mesma regra do cartão e do Pix (#5281): o
alerta antigo se resolve, e só nasce outro, com os números novos, se a contagem
corrigida segue fora. A nota de antes do ``alert_id`` acha o alerta dela pelo
tipo, pelo caixa na frase e pelo instante.
"""

from __future__ import annotations

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from shopman.cashman import services as cash
from shopman.cashman.models import Entry, Terminal

from shopman.backstage.models import OperatorAlert

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.channels("pdv")]

URL = "/api/v1/backstage/closing/count-correction/"
ALERT = "cash_out_of_tolerance"


@pytest.fixture
def gerencia(db):
    from shopman.doorman.models import PinCredential

    from shopman.shop.models import Shop

    Shop.objects.get_or_create(name="Test Shop", defaults={"brand_name": "Test"})
    user = get_user_model().objects.create_user(username="ana", password="x", is_staff=True)
    for app, codename in (("backstage", "perform_closing"), ("cashman", "adjust_shift"), ("cashman", "operate_pos")):
        user.user_permissions.add(Permission.objects.get(content_type__app_label=app, codename=codename))
    PinCredential.set_for(user, "4321")
    return get_user_model().objects.get(pk=user.pk)


@pytest.fixture
def caixa_com_falta(gerencia):
    """Fundo de R$ 100, venda de R$ 400 em dinheiro, contados R$ 480: faltam R$ 20 contra R$ 2,00 de régua."""
    shift = cash.open_shift(operator=gerencia, terminal=Terminal.default(), float_q=10000)
    cash.record(Entry.Kind.SALE, shift=shift, operator=gerencia, amount_q=40000, order_ref="PDV-1")
    cash.close_shift(shift, counted_q=48000, actor=gerencia)
    return shift


def _corrigir(client, user, shift, counted):
    client.force_login(user)
    return client.post(
        URL,
        {
            "shift_id": shift.pk,
            "counted": counted,
            "reason": "Nota achada sob a gaveta",
            "manager_approval": {"username": "ana", "pin": "4321"},
        },
        content_type="application/json",
    )


def _abertos():
    return OperatorAlert.objects.filter(type=ALERT, resolved_at__isnull=True)


def test_contagem_corrigida_dentro_da_regua_resolve_o_alerta(client, gerencia, caixa_com_falta):
    alerta = _abertos().get()

    assert _corrigir(client, gerencia, caixa_com_falta, "500,00").status_code == 200

    alerta.refresh_from_db()
    assert alerta.resolved_at is not None
    assert not _abertos().exists()


def test_contagem_corrigida_ainda_fora_deixa_um_alerta_so_com_os_numeros_novos(client, gerencia, caixa_com_falta):
    antigo = _abertos().get()

    assert _corrigir(client, gerencia, caixa_com_falta, "490,00").status_code == 200

    antigo.refresh_from_db()
    assert antigo.resolved_at is not None
    novo = _abertos().get()
    assert "corrigida" in novo.message
    assert "falta de R$ 10,00" in novo.message


def test_veredito_de_antes_do_alert_id_tambem_resolve_o_alerta(client, gerencia):
    from shopman.backstage.services import cash_tolerance

    shift = cash.open_shift(operator=gerencia, terminal=Terminal.default(), float_q=10000)
    cash.record(Entry.Kind.SALE, shift=shift, operator=gerencia, amount_q=40000, order_ref="PDV-1")
    cash.close_shift(shift, counted_q=50000, actor=gerencia)
    shift.refresh_from_db()
    assert not _abertos().exists()
    # O último veredito como o main de antes deste conserto o gravava: a nota, e logo
    # depois o alerta, que a nota não guarda.
    cash.record(
        Entry.Kind.NOTE, shift=shift, operator=gerencia, reason="Veredito da tolerância do caixa",
        payload={"event": "cash_tolerance", "within": False, "difference_q": -2000, "tolerance_q": 200,
                 "cash_received_q": 40000, "policy": {"percent": "0.5", "min_q": 200, "max_q": 1000}},
    )
    cash_tolerance._alert(shift, difference_q=-2000, tolerance_q=200)
    legado = _abertos().get()

    assert _corrigir(client, gerencia, shift, "490,00").status_code == 200

    legado.refresh_from_db()
    assert legado.resolved_at is not None
    novo = _abertos().get()
    assert "falta de R$ 10,00" in novo.message


def test_os_alertas_acumulados_no_livro_de_antes_se_resolvem(client, gerencia, caixa_com_falta):
    # No main de antes, cada correção ainda fora abria outro alerta ao lado dos
    # anteriores, com notas sem ``alert_id``; corrigida a contagem, nenhum vale mais.
    from shopman.backstage.services import cash_tolerance

    for _ in range(2):
        cash.record(
            Entry.Kind.NOTE, shift=caixa_com_falta, operator=gerencia, reason="Veredito da tolerância do caixa",
            payload={"event": "cash_tolerance", "within": False, "difference_q": -2000, "tolerance_q": 200,
                     "cash_received_q": 40000, "policy": {"percent": "0.5", "min_q": 200, "max_q": 1000}},
        )
        cash_tolerance._alert(caixa_com_falta, difference_q=-2000, tolerance_q=200)
    assert _abertos().count() == 3

    assert _corrigir(client, gerencia, caixa_com_falta, "500,00").status_code == 200

    assert not _abertos().exists()


def test_alerta_orfao_de_veredito_ja_dentro_no_livro_de_antes_se_resolve(client, gerencia, caixa_com_falta):
    # No main de antes, a correção para dentro gravava o veredito novo e deixava o alerta
    # do primeiro aberto; a próxima correção o resolve.
    cash.record(
        Entry.Kind.NOTE, shift=caixa_com_falta, operator=gerencia, reason="Veredito da tolerância do caixa",
        payload={"event": "cash_tolerance", "within": True, "difference_q": 0, "tolerance_q": 200,
                 "cash_received_q": 40000, "policy": {"percent": "0.5", "min_q": 200, "max_q": 1000}},
    )
    assert _abertos().count() == 1

    assert _corrigir(client, gerencia, caixa_com_falta, "500,00").status_code == 200

    assert not _abertos().exists()
