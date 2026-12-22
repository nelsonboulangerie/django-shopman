"""O papel do comprovante de caixa no livro: o que o balcão provou, nem mais nem menos (#5652).

É dinheiro, e o livro é o que a auditoria lê. Três invariantes:

- papel entregue à fila sem confirmação da impressora entra como ``sent``, nunca ``printed``;
- toda resposta do balcão entra no livro (a segunda via que falhou também), e a leitura é a
  do estado mais forte: a falha depois do papel impresso não apaga o papel;
- o fechamento diz cada caso com a sua frase, e o papel que só se confirmou depois do
  fechamento diz a hora.

Tudo pelo caminho de verdade: o POST do balcão, a conferência do comprovante e o fechamento do dia.
"""

from __future__ import annotations

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.urls import reverse
from shopman.cashman import services as cash
from shopman.cashman.models import Entry, Shift, Terminal

from shopman.backstage.projections.cash_receipt import build_receipt_verification
from shopman.backstage.projections.closing import build_day_closing
from shopman.backstage.services.receipt_verify import code_for

pytestmark = pytest.mark.django_db


@pytest.fixture
def balcao(client):
    from shopman.backstage.tests.pos_test_runtime import bind_station
    from shopman.shop.models import Shop

    Shop.objects.create(name="Loja")
    user = get_user_model().objects.create_user(username="marina", password="x", is_staff=True)
    gerente = get_user_model().objects.create_user(username="joyce", password="x", is_staff=True)
    user.user_permissions.add(
        Permission.objects.get(content_type=ContentType.objects.get_for_model(Shift), codename="operate_pos")
    )
    shift = cash.open_shift(operator=user, terminal=Terminal.default(), float_q=10000)
    saida = cash.record(
        Entry.Kind.CASH_OUT, shift=shift, operator=user, approved_by=gerente, amount_q=-5000, reason="pagamento do gás"
    )
    client.force_login(user)
    bind_station(client, shift.terminal.ref)
    return client, saida


def _diz(client, saida, **body):
    return client.post(
        reverse("api-backstage-pos-cash-receipt", args=[saida.pk]), data=body, content_type="application/json"
    )


def _papeis(saida) -> list[str]:
    return [r.payload["status"] for r in saida.children.filter(kind=Entry.Kind.RECEIPT_RESULT).order_by("at", "id")]


def _causas(saida):
    cash.close_shift(saida.shift, counted_q=5000, actor=saida.operator)
    return build_day_closing().cash_review[0].causes


def test_papel_sem_confirmacao_entra_como_sent_e_nunca_como_printed(balcao):
    client, saida = balcao

    resposta = _diz(client, saida, status="sent", job_id="42", paper_reason="a impressora não informa o papel")

    assert resposta.status_code == 200, resposta.content
    assert _papeis(saida) == ["sent"]
    fato = saida.children.get(kind=Entry.Kind.RECEIPT_RESULT).payload
    assert fato["job_id"] == "42"
    assert fato["paper_reason"] == "a impressora não informa o papel"
    assert fato["reprint"] is False
    assert build_receipt_verification(code_for(saida.pk)).receipt_status == "Enviado, sem confirmação"


def test_segunda_via_que_falha_depois_do_impresso_fica_na_trilha_e_nao_rebaixa_a_leitura(balcao):
    client, saida = balcao

    _diz(client, saida, status="printed", job_id="41")
    _diz(client, saida, status="failed", detail="sem papel na bobina", reprint=True)

    assert _papeis(saida) == ["printed", "failed"], "a segunda via que falhou sumiu da trilha"
    assert saida.children.filter(payload__reprint=True).count() == 1
    assert build_receipt_verification(code_for(saida.pk)).receipt_status == "Impresso"
    assert _causas(saida) == ()


def test_enviado_sem_confirmacao_vence_a_falha_que_vem_depois(balcao):
    client, saida = balcao

    assert _diz(client, saida, status="sent").status_code == 200
    _diz(client, saida, status="failed", detail="o programa da impressora não respondeu", reprint=True)

    assert _papeis(saida) == ["sent", "failed"]
    assert build_receipt_verification(code_for(saida.pk)).receipt_status == "Enviado, sem confirmação"


def test_o_fechamento_diz_enviado_sem_confirmacao_e_nao_sem_comprovante(balcao):
    client, saida = balcao

    assert _diz(client, saida, status="sent").status_code == 200
    causas = _causas(saida)

    assert [c.kind for c in causas] == ["cash_out_receipt_unconfirmed"]
    causa = causas[0]
    assert "enviado à impressora sem confirmação de papel" in causa.detail
    assert "sem comprovante" not in causa.label + causa.detail


def test_o_papel_confirmado_depois_do_fechamento_diz_a_hora(balcao):
    from shopman.utils.formatting import format_clock

    client, saida = balcao
    cash.close_shift(saida.shift, counted_q=5000, actor=saida.operator)

    assert _diz(client, saida, status="printed").status_code == 200
    causas = build_day_closing().cash_review[0].causes

    impresso = saida.children.get(kind=Entry.Kind.RECEIPT_RESULT)
    assert [c.kind for c in causas] == ["cash_out_receipt_late"]
    assert f"confirmado depois do fechamento, às {format_clock(impresso.at)}" in causas[0].detail
