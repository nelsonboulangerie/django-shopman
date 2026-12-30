"""Duas portas vendem o mesmo pão ao mesmo tempo, em duas conexões (DEV-2026-2033).

O livre do lote já produzido se mede com o saldo travado, na transação que grava e reserva. O SQLite não tem trava de
linha: isto só se prova no Postgres.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from django.db import close_old_connections, connection, connections
from shopman.offerman.models import Product
from shopman.orderman.models import Order
from shopman.stockman.models import Hold

from shopman.shop.attribute_defaults import ensure_definitions
from shopman.shop.models import QualityGrade
from shopman.shop.services import pos
from shopman.shop.tests.test_lote_produzido_fecha import (  # noqa: F401
    VALIDADE,
    _cache_limpo,
    _dia,
    _recusa,
    balcao,
    casa,
    grade,
    joyce,
)

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif(connection.vendor != "postgresql", reason="Exige duas conexões independentes no PostgreSQL"),
]


@pytest.fixture(autouse=True)
def _o_que_nasce_em_migracao(db):
    """Os atributos e o grau padrão: o caso anterior esvaziou o banco."""
    ensure_definitions()
    QualityGrade.objects.update_or_create(ref="standard", defaults={"label": "Padrão", "rank": 30, "is_default": True, "is_active": True})


def _juntas(*vendas) -> list[str]:
    def sozinha(venda):
        close_old_connections()
        try:
            return _recusa(venda)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(len(vendas)) as fila:
        return [feita.result(60) for feita in [fila.submit(sozinha, venda) for venda in vendas]]


@pytest.mark.parametrize("validade", VALIDADE.values(), ids=VALIDADE)
@pytest.mark.parametrize("portas", ["dois balcões", "balcão e Loja"])
def test_o_mesmo_pao_se_vende_uma_vez(casa, monkeypatch, portas, validade):  # noqa: F811
    Product.objects.filter(sku="CR").update(shelf_life_days=validade)
    casa.produz(casa.planeja(42, _dia()))
    confere, largada = pos._validate_schedule, Barrier(2)

    def conferiu_tudo(payload):        # o balcão já passou por tudo o que se confere antes da transação
        confere(payload)
        largada.wait(20)

    monkeypatch.setattr(pos, "_validate_schedule", conferiu_tudo)

    def loja():
        largada.wait(20)
        casa.loja(30, _dia())

    outra = loja if portas == "balcão e Loja" else lambda: casa.pdv(casa.pedido(30, _dia(), chave="outra"))
    frases = _juntas(lambda: casa.pdv(casa.pedido(30, _dia())), outra)

    assert sorted(map(bool, frases)) == [False, True], frases
    assert "já foi produzido e restam 12." in "".join(frases)
    vivas = Hold.objects.filter(sku="CR", target_date=_dia()).active()
    assert Order.objects.count() == 1
    assert sum(hold.quantity for hold in vivas) == 30 and not vivas.filter(quant=None).exists()
