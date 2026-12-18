"""A encomenda aceita fica ligada ao lote da própria data (F-01 do #3365).

Regra do dono (18/11/2026, #2679): a encomenda se mede contra a fornada planejada PARA a
data dela; a sobra de hoje nunca lastreia a encomenda de amanhã. O alocador geral ligava a
encomenda de amanhã ao lote de HOJE quando ele foi criado antes (``first_planned``) ou tinha
data menor (``earliest_target``), e o vínculo salvo no aceite só era reescrito quando uma
trava media o lote de amanhã (#5511). Até lá, o pedido dizia esperar o lote de hoje.

Tudo pelo caminho real, como em ``test_iniciar_lote_leva_a_reserva``: a encomenda nasce do
commit (loja) ou do ``close_sale`` do PDV (a Caixa aceita na hora), e o vínculo é gravado
pelos receptores de sempre depois do commit.
"""

# As fixtures vêm do teste irmão e entram como parâmetro de cada teste.
# ruff: noqa: F811

from __future__ import annotations

import pytest
from shopman.orderman.models import Order

from shopman.backstage.tests.test_iniciar_lote_leva_a_reserva import (  # noqa: F401 (fixtures)
    DAY,
    _cancelar,
    _encomenda_do_pdv,
    _hoje,
    _iniciar,
    _pedido_da_loja,
    _planejar,
    balcao,
    ficha,
)
from shopman.shop.handlers.production_order_sync import (
    ORDER_AWAITING_WO_REFS_KEY,
    linked_order_refs,
)
from shopman.shop.models import Shop

pytestmark = pytest.mark.django_db


def _aceita(canal, balcao, qty, *, day) -> Order:
    """A encomenda nasce pelo canal e a Caixa a aceita."""
    order = _encomenda_do_pdv(balcao, qty, day=day) if canal == "pdv" else _pedido_da_loja(qty, day=day)
    if order.status != Order.Status.ACCEPTED:
        order.transition_status(Order.Status.ACCEPTED, actor="caixa")
    order.refresh_from_db()
    assert order.status == Order.Status.ACCEPTED
    return order


def _vinculo(order, *lotes) -> tuple[list[str], dict[str, bool]]:
    """O que o pedido diz esperar e, por lote, se o lote diz que o deve."""
    order.refresh_from_db()
    for lote in lotes:
        lote.refresh_from_db()
    return (
        list((order.data or {}).get(ORDER_AWAITING_WO_REFS_KEY) or ()),
        {lote.ref: order.ref in linked_order_refs(lote) for lote in lotes},
    )


@pytest.mark.parametrize("estrategia", ["first_planned", "earliest_target"])
@pytest.mark.parametrize("canal", ["loja", "pdv"])
def test_a_encomenda_de_amanha_aceita_liga_ao_lote_de_amanha_com_o_de_hoje_aberto(
    ficha, balcao, django_capture_on_commit_callbacks, canal, estrategia
):
    """Lote de hoje aberto (criado antes, com folga) + lote de amanhã + encomenda de amanhã
    aceita: o vínculo aponta para o lote de amanhã, nos dois lados."""
    shop = Shop.objects.get()
    shop.defaults = {**(shop.defaults or {}), "production": {"order_match": estrategia}}
    shop.save()
    hoje = _hoje()
    amanha = hoje + DAY
    lote_hoje = _planejar(ficha, 24, hoje)
    lote_amanha = _planejar(ficha, 30, amanha)
    with django_capture_on_commit_callbacks(execute=True):
        _iniciar(lote_hoje, 24)
    with django_capture_on_commit_callbacks(execute=True):
        order = _aceita(canal, balcao, 2, day=amanha)

    aguarda, ligado = _vinculo(order, lote_hoje, lote_amanha)
    assert aguarda == [lote_amanha.ref], "a encomenda de amanhã espera o lote de amanhã, não o de hoje"
    assert ligado == {lote_hoje.ref: False, lote_amanha.ref: True}


def test_sem_lote_da_data_fica_com_o_lote_anterior_ate_o_da_data_voltar(
    ficha, balcao, django_capture_on_commit_callbacks
):
    """Sem lote da data, o comportamento de antes: o lote aberto de data anterior a leva,
    para o pedido dizer qual produção espera; as travas desse lote não a contam (#3682).
    Planejado de novo o lote da data, o vínculo volta para ele. O PDV e a loja só aceitam
    encomenda com lote da data, então a data fica sem lote quando ele é cancelado depois."""
    hoje = _hoje()
    amanha = hoje + DAY
    lote_hoje = _planejar(ficha, 24, hoje)
    lote_amanha = _planejar(ficha, 30, amanha)
    with django_capture_on_commit_callbacks(execute=True):
        _iniciar(lote_hoje, 24)
    with django_capture_on_commit_callbacks(execute=True):
        order = _aceita("loja", balcao, 2, day=amanha)
    assert _vinculo(order, lote_hoje, lote_amanha) == ([lote_amanha.ref], {lote_hoje.ref: False, lote_amanha.ref: True})

    with django_capture_on_commit_callbacks(execute=True):
        _cancelar(lote_amanha)
    assert _vinculo(order, lote_hoje, lote_amanha) == ([lote_hoje.ref], {lote_hoje.ref: True, lote_amanha.ref: False})

    with django_capture_on_commit_callbacks(execute=True):
        de_novo = _planejar(ficha, 30, amanha)
    assert _vinculo(order, lote_hoje, de_novo) == ([de_novo.ref], {lote_hoje.ref: False, de_novo.ref: True})
