"""A conta do fechamento fecha: antes + diferença = ficou + perda, com a fração (DEV-2026-1652).

O croque tira 0,2 do pão da vitrine, e a contagem do fechamento é de peça inteira: de
9,8 a perda levava 9, e 0,8 ficava para sempre no lote vencido. E pão reservado em lote
que vence travava o dia inteiro.
"""

from __future__ import annotations

from collections import Counter
from datetime import timedelta
from decimal import Decimal
from itertools import combinations_with_replacement, product
from types import SimpleNamespace

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from shopman.offerman.models import Product
from shopman.stockman import StockError
from shopman.stockman.models import Batch, Hold, HoldStatus, Move, Position, Quant

from shopman.backstage.models import DayClosing
from shopman.backstage.services.closing import perform_day_closing
from shopman.shop.models import Shop

pytestmark = pytest.mark.django_db

ZERO = Decimal("0")
VENCEU, VENCE_HOJE, VALE_AMANHA = -1, 0, 1


@pytest.fixture(autouse=True)
def vitrine(db):
    Shop.objects.create(name="Loja")
    return Position.objects.create(ref="vitrine", name="Vitrine", is_saleable=True)


def _monta(vitrine, casos, *, unit="un", validade=2, **lote) -> dict[str, list[Quant]]:
    """Um SKU por caso; cada caso é uma lista de ``(vence em, saldo, reservado)``."""
    hoje = timezone.localdate()
    Product.objects.bulk_create(
        Product(sku=sku, name=sku, unit=unit, shelf_life_days=validade) for sku in casos
    )
    quants = {
        sku: [
            Quant(sku=sku, position=vitrine, batch="" if dias is None else f"{sku}/{i}", _quantity=Decimal(saldo))
            for i, (dias, saldo, _) in enumerate(saldos)
        ]
        for sku, saldos in casos.items()
    }
    Batch.objects.bulk_create(
        Batch(ref=f"{sku}/{i}", sku=sku, expiry_date=hoje + timedelta(days=dias), **lote)
        for sku, saldos in casos.items() for i, (dias, *_) in enumerate(saldos) if dias is not None
    )
    Quant.objects.bulk_create([quant for lista in quants.values() for quant in lista])
    Hold.objects.bulk_create(
        Hold(
            sku=sku, quant=quant, quantity=Decimal(reservado), target_date=hoje, status=HoldStatus.CONFIRMED,
            metadata={"reference": "order:WEB-7"},
        )
        for sku, saldos in casos.items()
        for quant, (*_, reservado) in zip(quants[sku], saldos, strict=True) if Decimal(reservado)
    )
    return quants


def _fecha(contagens: dict[str, int]) -> dict[str, dict]:
    user = get_user_model().objects.create_user(username="quem-fecha", password="x")
    items = [SimpleNamespace(sku=sku, qty_available=99) for sku in contagens]
    try:
        perform_day_closing(
            user=user, items=items, quantities_by_sku={k: str(v) for k, v in contagens.items()},
            closing_date=timezone.localdate(),
        )
    except StockError as exc:
        raise AssertionError(f"o dia não fechou: {exc}") from exc
    return {row["sku"]: row for row in DayClosing.objects.get().data["items"]}


def _exato(valor) -> Decimal:
    return Decimal(str(valor))


def test_a_conta_fecha_em_cada_combinacao_de_ate_tres_saldos(vitrine):
    saldo = [
        (vence, qty, reservado)
        for vence, qty in product((VENCEU, VENCE_HOJE, VALE_AMANHA), ("2", "1.8")) for reservado in ("0", "1", qty)
    ]
    # De três em três, só o saldo com peça começada: inteiros eram 9 mil itens para as mesmas contas.
    comecados = [caso for caso in saldo if caso[1] == "1.8" and caso[2] != "1.8"]
    listas = [
        *combinations_with_replacement(saldo, 1), *combinations_with_replacement(saldo, 2),
        *combinations_with_replacement(comecados, 3),
    ]
    casos, contagens = {}, {}
    for lista in listas:
        for contou in range(int(sum(Decimal(qty) for _, qty, _ in lista)) + 2):
            sku = f"P{len(casos)}"
            casos[sku], contagens[sku] = lista, contou
    _monta(vitrine, casos)

    rows = _fecha(contagens)

    ficou, perda, diferenca = {}, Counter(), Counter()
    for sku, lote, qty in Quant.objects.values_list("sku", "batch", "_quantity"):
        ficou.setdefault(sku, {})[lote] = qty
    for lote, delta in Move.objects.filter(kind=Move.Kind.WASTE).values_list("quant__batch", "delta"):
        perda[lote] -= delta
    for lote, delta in Move.objects.filter(kind=Move.Kind.ADJUST).values_list("quant__batch", "delta"):
        diferenca[lote] += delta
    for sku, lista in casos.items():
        row, contou = rows[sku], contagens[sku]
        caso = (lista, contou, row, ficou[sku])
        morre_livre = comecado = preso = livre = reservas = perdeu = ajuste = ZERO
        for i, (vence, qty, reservado) in enumerate(lista):
            qty, reservado, resta = Decimal(qty), Decimal(reservado), ficou[sku][f"{sku}/{i}"]
            ref = f"{sku}/{i}"
            assert qty + diferenca[ref] == resta + perda[ref], caso
            assert resta >= reservado, caso
            perdeu, ajuste = perdeu + perda[ref], ajuste + diferenca[ref]
            livre, reservas = livre + qty - reservado, reservas + reservado
            if vence == VALE_AMANHA:
                assert not perda[ref], caso
                continue
            morre_livre, comecado, preso = morre_livre + qty - reservado, comecado + qty % 1, preso + reservado
        antes, sobrou = sum(Decimal(qty) for _, qty, _ in lista), sum(ficou[sku].values())
        # A sobra contada entra antes da perda: num lote que vence, sai com ela.
        entrou = max(ajuste, ZERO)
        assert min(contou, morre_livre) <= perdeu <= min(contou + comecado, morre_livre + entrou), caso
        # A contagem vira o estoque: fica o contado que não se perdeu, mais o reservado que ninguém contou.
        assert entrou == (contou - antes if contou - antes >= 1 else 0), caso
        if contou < int(livre):
            assert sobrou == max(contou - perdeu, ZERO) + reservas, caso
        else:
            assert ajuste == entrou, caso
        # O registro diz o mesmo que o estoque.
        assert _exato(row["qty_before"]) == antes, caso
        assert _exato(row["qty_kept"]) + _exato(row["qty_remaining"]) == sobrou, caso
        assert _exato(row["qty_expired"]) + _exato(row["qty_nonconforming"]) == perdeu, caso
        assert _exato(row["qty_adjusted"]) == ajuste, caso
        assert 0 <= row["qty_remaining"] < reservas + 1, caso
        assert row["reserved"] == ([{"order_ref": "WEB-7", "qty": float(preso)}] if preso else []), caso


@pytest.mark.parametrize(("monta", "motivo"), [
    ({"dias": VENCE_HOJE}, "perda_vencido"),
    ({"dias": None, "validade": 0}, "perda_vencido"),
    ({"dias": VALE_AMANHA, "nonconformity_reason": "Assou demais", "nonconformity_percent": 20}, "perda_nao_conformidade"),
])
def test_a_peca_comecada_sai_como_perda_com_o_motivo_do_lote(vitrine, monta, motivo):
    monta = dict(monta)
    [quant] = _monta(vitrine, {"PAO": [(monta.pop("dias"), "9.5", "0")]}, **monta)["PAO"]
    _fecha({"PAO": 9})
    quant.refresh_from_db()
    assert quant.quantity == 0
    assert [(m.kind, m.reason, m.delta) for m in Move.objects.filter(quant=quant)] == [
        (Move.Kind.WASTE, f"{motivo}:{timezone.localdate()}", Decimal("-9.5"))
    ]


def test_vendido_por_peso_segue_como_antes(vitrine):
    [quant] = _monta(vitrine, {"QUEIJO": [(VENCE_HOJE, "2.5", "0")]}, unit="kg")["QUEIJO"]
    _fecha({"QUEIJO": 2})
    quant.refresh_from_db()
    assert quant.quantity == Decimal("0.5")
    assert not Move.objects.filter(quant=quant, kind=Move.Kind.ADJUST).exists()
