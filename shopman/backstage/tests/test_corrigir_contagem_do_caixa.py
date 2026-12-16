"""Corrigir a contagem de um caixa fechado tem gesto (DEV-2026-1259).

O Cashman tem a correção auditada da contagem (``correct_count``: lançamento
``count_correction`` com motivo e segunda assinatura), mas nada fora dos testes a
chamava: a gerência que achava a nota de R$ 20 sob a gaveta depois de fechar não tinha
onde dizer. O gesto mora no Fim do dia do PDV, onde a gerência revê os caixas fechados:
quem fecha o dia diz quanto havia DE FATO (o valor recontado, nunca a diferença), com
o motivo e o PIN de um gerente. A resposta não diz diferença nem veredito: a contagem
segue cega para quem conta.
"""

from __future__ import annotations

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from shopman.cashman import services as cash
from shopman.cashman.models import Entry, Terminal

from shopman.backstage.projections.closing import build_day_closing

pytestmark = [pytest.mark.django_db, pytest.mark.channels("pdv")]

URL = "/api/v1/backstage/closing/count-correction/"


@pytest.fixture
def loja(db):
    from shopman.shop.models import Shop

    Shop.objects.get_or_create(name="Test Shop", defaults={"brand_name": "Test"})


@pytest.fixture
def gerencia(loja):
    from shopman.doorman.models import PinCredential

    user = get_user_model().objects.create_user(username="ana", password="x", is_staff=True)
    for app, codename in (("backstage", "perform_closing"), ("cashman", "adjust_shift"), ("cashman", "operate_pos")):
        user.user_permissions.add(Permission.objects.get(content_type__app_label=app, codename=codename))
    PinCredential.set_for(user, "4321")
    return get_user_model().objects.get(pk=user.pk)


@pytest.fixture
def caixa_fechado(gerencia):
    """Fundo de R$ 100, venda de R$ 400 em dinheiro, contados R$ 480 (faltaram R$ 20)."""
    shift = cash.open_shift(operator=gerencia, terminal=Terminal.default(), float_q=10000)
    cash.record(Entry.Kind.SALE, shift=shift, operator=gerencia, amount_q=40000, order_ref="PDV-1")
    cash.close_shift(shift, counted_q=48000, actor=gerencia)
    return shift


def _corrigir(client, user, shift, **body):
    client.force_login(user)
    payload = {
        "shift_id": shift.pk,
        "counted": "500,00",
        "reason": "Nota de R$ 20 achada sob a gaveta",
        "manager_approval": {"username": "ana", "pin": "4321"},
        **body,
    }
    return client.post(URL, payload, content_type="application/json")


def test_a_gerencia_corrige_a_contagem_do_caixa_fechado_com_motivo_e_assinatura(client, gerencia, caixa_fechado):
    response = _corrigir(client, gerencia, caixa_fechado)

    assert response.status_code == 200, response.content
    # O valor recontado vale como contagem; a correção aponta para a contagem e leva as duas assinaturas.
    assert cash.counted(caixa_fechado) == 50000
    correcao = Entry.objects.get(shift=caixa_fechado, kind=Entry.Kind.COUNT_CORRECTION)
    assert correcao.amount_q == 2000
    assert correcao.operator == gerencia
    assert correcao.approved_by == gerencia
    assert correcao.reason == "Nota de R$ 20 achada sob a gaveta"
    # Cega: a resposta não traz diferença, esperado nem veredito.
    corpo = response.json()
    assert not {"difference_q", "expected_q", "verdict", "difference_display"} & set(corpo)


def test_repetir_o_mesmo_valor_nao_dobra_a_correcao(client, gerencia, caixa_fechado):
    assert _corrigir(client, gerencia, caixa_fechado).status_code == 200

    de_novo = _corrigir(client, gerencia, caixa_fechado)

    assert de_novo.status_code == 409
    assert de_novo.json()["detail"] == "É o mesmo valor da contagem registrada. Nada a corrigir."
    assert Entry.objects.filter(shift=caixa_fechado, kind=Entry.Kind.COUNT_CORRECTION).count() == 1


def test_sem_motivo_a_correcao_recusa_e_diz_o_campo(client, gerencia, caixa_fechado):
    response = _corrigir(client, gerencia, caixa_fechado, reason="  ")

    assert response.status_code == 409
    assert response.json()["field"] == "reason"
    assert not Entry.objects.filter(shift=caixa_fechado, kind=Entry.Kind.COUNT_CORRECTION).exists()


def test_sem_o_pin_do_gerente_a_correcao_pede_a_assinatura(client, gerencia, caixa_fechado):
    response = _corrigir(client, gerencia, caixa_fechado, manager_approval={})

    # O mesmo desafio dos outros gestos do fechamento: 422 com o código que abre o diálogo do gerente.
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "manager_approval_required"
    assert not Entry.objects.filter(shift=caixa_fechado, kind=Entry.Kind.COUNT_CORRECTION).exists()


def test_quem_nao_fecha_o_dia_nao_corrige(client, gerencia, caixa_fechado):
    balconista = get_user_model().objects.create_user(username="joyce", password="x", is_staff=True)
    balconista.user_permissions.add(Permission.objects.get(content_type__app_label="cashman", codename="operate_pos"))

    response = _corrigir(client, balconista, caixa_fechado)

    assert response.status_code == 403
    assert not Entry.objects.filter(shift=caixa_fechado, kind=Entry.Kind.COUNT_CORRECTION).exists()


def test_zero_e_contagem_nao_campo_em_branco(client, gerencia, caixa_fechado):
    response = _corrigir(client, gerencia, caixa_fechado, counted=0, reason="O dinheiro já tinha ido ao cofre")

    assert response.status_code == 200, response.content
    assert cash.counted(caixa_fechado) == 0


def test_o_fim_do_dia_mostra_o_contado_e_a_correcao_sem_a_diferenca(client, gerencia, caixa_fechado):
    assert _corrigir(client, gerencia, caixa_fechado).status_code == 200

    revisao = build_day_closing(operator=gerencia).cash_review[0]

    assert revisao.shift_id == caixa_fechado.pk
    assert getattr(revisao, "counted_display", None) == "R$ 500,00"
    assert "por ana: Nota de R$ 20 achada sob a gaveta." in getattr(revisao, "correction_display", "")
    # A gerência não audita: diferença e veredito seguem vazios para ela.
    assert revisao.difference_display == ""
    assert revisao.verdict == ""
