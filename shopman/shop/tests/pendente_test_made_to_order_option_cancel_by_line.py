"""O cancelamento acerta o adicional pela LINHA que o levou, não pelo SKU (reparo do #1950).

O adicional (``meta["options"]``, "+ Ovo frito") é escolha de uma linha. Duas
linhas do mesmo produto podem ter adicionais diferentes e sair em tickets
diferentes do KDS (a comanda que pede o segundo croque depois). O acerto do
cancelamento (``settle_cancellation``) lê o preparo por SKU e aplica ao adicional a
proporção do SKU inteiro: com um croque com ovo já preparado e um croque sem ovo
ainda não começado, devolve metade do ovo que foi frito; no caso inverso, perde
metade do ovo que nunca saiu da geladeira. A regra do dono (20/10/2026) é "antes
ou depois de preparado": o ovo segue o preparo da linha dele.

A ficha (insumo do produto) é igual em toda unidade do SKU e segue pela régua do SKU. O
adicional sem linha provada no KDS (movimento antigo, ou linha fora dos tickets) também.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from django.utils import timezone
from shopman.craftsman.models import ProductionMode, Recipe, RecipeItem
from shopman.orderman.models import Order, OrderItem
from shopman.stockman import stock
from shopman.stockman.models import Position, Quant
from shopman.stockman.models.enums import PositionKind

from shopman.backstage.models import KDSInstance, KDSTicket
from shopman.shop.services import made_to_order

pytestmark = pytest.mark.django_db

# line_id de forma livre, como o do pedido real: nunca a posição da linha nem um número.
L1 = "L-AAA"
L2 = "L-BBB"
L_MEIO = "L-MMM"
L_COMBO = "L-CMB"

OVO_FRITO = {
    "group": "adicionais", "group_label": "Adicionais", "ref": "ovo-frito", "name": "Ovo frito",
    "qty": 1, "unit_price_q": 400, "consumes": [{"sku": "OVOS", "qty": "50", "unit": "g"}],
}


@pytest.fixture(autouse=True)
def catalogo(db):
    from shopman.offerman.models import Product

    from shopman.shop.models import Channel

    Channel.objects.create(ref="pdv", name="PDV", is_active=True)
    for sku in ("CQMO", "CROQF"):
        Product.objects.create(sku=sku, name=sku, base_price_q=500, is_published=True, is_sellable=True)
    ficha = Recipe.objects.create(
        ref="croqf", name="croqf", output_sku="CROQF", batch_size=Decimal("1"),
        is_active=True, production_mode=ProductionMode.MADE_TO_ORDER,
    )
    RecipeItem.objects.create(recipe=ficha, input_sku="FARI", quantity=Decimal("100"), unit="g", sort_order=0)
    position = Position.objects.create(
        ref="deposito-linha", name="Depósito", kind=PositionKind.PHYSICAL, is_saleable=False,
    )
    stock.receive(quantity=Decimal("1000"), sku="OVOS", position=position, reason="compra")
    stock.receive(quantity=Decimal("1000"), sku="FARI", position=position, reason="compra")


def _pedido_com_dois_croques(
    ref: str, *, sku: str = "CQMO", qtys: tuple = (1, 1), ovo_na: str = L1,
) -> Order:
    """Duas linhas do mesmo croque; só a linha ``ovo_na`` leva o ovo frito (a outra, sem adicional).

    O ``line_id`` é o da linha (forma livre, ``L1``/``L2``), nunca a posição dela.
    """
    rows = [
        (n, {"options": [OVO_FRITO]} if n == ovo_na else {}, q)
        for n, q in ((L1, qtys[0]), (L2, qtys[1]))
    ]
    order = Order.objects.create(
        ref=ref, channel_ref="pdv", session_key=f"SESS-{ref}", status=Order.Status.ACCEPTED,
        total_q=1400, data={},
        snapshot={"items": [{"line_id": n, "sku": sku, "qty": _qty_json(q), "meta": meta} for n, meta, q in rows]},
    )
    for n, meta, q in rows:
        OrderItem.objects.create(
            order=order, line_id=n, sku=sku, name=sku, qty=q, unit_price_q=500,
            line_total_q=int(500 * Decimal(str(q))), meta=meta,
        )
    return order


def _qty_json(qty) -> int | str:
    """A quantidade como o pedido e o KDS a guardam em JSON: inteiro, ou texto quando fracionária."""
    value = Decimal(str(qty))
    return int(value) if value == value.to_integral_value() else format(value.normalize(), "f")


def _ticket(order: Order, line_id: str | None, *, preparado: bool, sku: str = "CQMO", qty=1) -> KDSTicket:
    station, _ = KDSInstance.objects.get_or_create(ref="cozinha-linha", defaults={"name": "Cozinha", "type": "prep"})
    estado = (
        {"status": "done", "completed_at": timezone.now()}
        if preparado
        else {"status": "cancelled", "cancelled_at": timezone.now()}
    )
    return KDSTicket.objects.create(
        session_key=order.session_key, kds_instance=station,
        items=[{"sku": sku, "qty": _qty_json(qty), **({"line_id": line_id} if line_id else {})}], **estado,
    )


def _saldo(sku: str) -> Decimal:
    return sum((q.quantity for q in Quant.objects.filter(sku=sku)), Decimal("0"))


def _saldo_de_ovos() -> Decimal:
    return _saldo("OVOS")


def _cancelar(order: Order) -> dict:
    Order.objects.filter(pk=order.pk).update(status=Order.Status.CANCELLED)
    order.refresh_from_db()
    return made_to_order.settle_cancellation(order)


@pytest.mark.parametrize(
    ("ovo_preparado", "devolvido", "perdido", "saldo_final"),
    [
        # O croque com ovo já foi frito; o sem ovo nem começou: o ovo é perda inteira.
        (True, {}, {"OVOS": "50.000"}, Decimal("950")),
        # O croque com ovo nem começou; o sem ovo já foi feito: o ovo volta inteiro.
        (False, {"OVOS": "50.000"}, {}, Decimal("1000")),
    ],
    ids=["ovo_frito_vira_perda", "ovo_nao_usado_volta"],
)
def test_o_adicional_segue_o_preparo_da_linha_dele(ovo_preparado, devolvido, perdido, saldo_final):
    order = _pedido_com_dois_croques("LINHA-1" if ovo_preparado else "LINHA-2")
    made_to_order.consume(order)
    assert _saldo_de_ovos() == Decimal("950")
    _ticket(order, L1, preparado=ovo_preparado)
    _ticket(order, L2, preparado=not ovo_preparado)
    Order.objects.filter(pk=order.pk).update(status=Order.Status.CANCELLED)
    order.refresh_from_db()

    settlement = made_to_order.settle_cancellation(order)

    assert settlement["returned"] == devolvido
    assert settlement["wasted"] == perdido
    assert _saldo_de_ovos() == saldo_final


def test_o_adicional_da_linha_comecada_e_cancelada_no_meio_e_perda():
    # A regra de "preparado" é a de hoje: começar já gasta o insumo. A cozinha começou o
    # croque com ovo e o pedido caiu no meio (ticket cancelado com started_at); o sem ovo
    # nem começou. O ovo já foi para a chapa: é perda inteira, não volta.
    order = _pedido_com_dois_croques("LINHA-MEIO")
    made_to_order.consume(order)
    assert _saldo_de_ovos() == Decimal("950")
    station, _ = KDSInstance.objects.get_or_create(ref="cozinha-linha", defaults={"name": "Cozinha", "type": "prep"})
    KDSTicket.objects.create(
        session_key=order.session_key, kds_instance=station,
        items=[{"sku": "CQMO", "qty": 1, "line_id": L1}],
        status="cancelled", started_at=timezone.now(), cancelled_at=timezone.now(),
    )
    _ticket(order, L2, preparado=False)

    settlement = _cancelar(order)

    assert settlement["returned"] == {}
    assert settlement["wasted"] == {"OVOS": "50.000"}
    assert _saldo_de_ovos() == Decimal("950")


@pytest.mark.parametrize(
    ("qty_do_ticket_nao_preparado", "devolvido", "perdido", "saldo_final"),
    [
        # A linha tem 2 croques com ovo (100 g): um já foi frito, o outro nem começou.
        # A fração é a da linha: metade do ovo volta, metade é perda.
        (1, {"OVOS": "50.000"}, {"OVOS": "50.000"}, Decimal("950")),
        # O ticket não preparado diz 3, a linha só tem 2: nunca volta mais que o ovo inteiro.
        (3, {"OVOS": "100.000"}, {}, Decimal("1000")),
    ],
    ids=["linha_de_2_parcialmente_preparada", "ticket_maior_que_a_linha_nao_passa_do_ovo_inteiro"],
)
def test_a_fracao_do_adicional_e_a_da_quantidade_da_linha(
    qty_do_ticket_nao_preparado, devolvido, perdido, saldo_final,
):
    order = _pedido_com_dois_croques("LINHA-Q", qtys=(2, 1))
    made_to_order.consume(order)
    assert _saldo_de_ovos() == Decimal("900")
    _ticket(order, L1, preparado=True, qty=1)
    _ticket(order, L1, preparado=False, qty=qty_do_ticket_nao_preparado)
    _ticket(order, L2, preparado=True)

    settlement = _cancelar(order)

    assert settlement["returned"] == devolvido
    assert settlement["wasted"] == perdido
    assert _saldo_de_ovos() == saldo_final


def test_a_venda_congela_a_linha_no_movimento_e_o_acerto_le_o_congelado():
    from shopman.stockman.models import Move

    order = _pedido_com_dois_croques("LINHA-CONGELADA", qtys=(2, 1))
    made_to_order.consume(order)
    ovo = Move.objects.get(quant__sku="OVOS", metadata__source=made_to_order.SOURCE_SALE)
    assert (ovo.metadata.get("line_id"), ovo.metadata.get("line_qty")) == (L1, "2")
    # Depois da baixa, a linha 1 passa a dizer 1 croque (no snapshot e no item). O
    # acerto lê a linha que a venda congelou no movimento (2 croques, 100 g), não a de agora.
    snapshot = order.snapshot
    snapshot["items"][0]["qty"] = 1
    Order.objects.filter(pk=order.pk).update(snapshot=snapshot)
    OrderItem.objects.filter(order=order, line_id=L1).update(qty=1, line_total_q=500)
    _ticket(order, L1, preparado=True, qty=1)
    _ticket(order, L1, preparado=False, qty=1)
    _ticket(order, L2, preparado=True)

    settlement = _cancelar(order)

    assert settlement["returned"] == {"OVOS": "50.000"}
    assert settlement["wasted"] == {"OVOS": "50.000"}
    assert _saldo_de_ovos() == Decimal("950")


@pytest.mark.parametrize(
    ("linha_preparada", "linha_nao_preparada"),
    [(L1, L2), (None, None), (None, L2)],
    ids=["ticket_com_line_id", "ticket_antigo_sem_line_id", "preparado_sem_line_id_e_nao_preparado_com"],
)
def test_o_movimento_antigo_sem_linha_segue_pela_regua_do_sku(linha_preparada, linha_nao_preparada):
    # A ausência de line_id não é uma linha: o movimento antigo não se casa com o ticket
    # antigo (sem line_id) como se os dois fossem a mesma linha vazia.
    order = _pedido_com_dois_croques(f"LINHA-ANTIGA-{linha_preparada}-{linha_nao_preparada}")
    # Movimento gravado antes do reparo (o ledger é imutável): sem line_id nem line_qty.
    made_to_order._issue_sale(
        "OVOS", Decimal("50"), reason="Consumo de venda (adicional Ovo frito)",
        metadata={
            "source": made_to_order.SOURCE_SALE, "order_ref": order.ref, "sold_sku": "CQMO",
            "sold_qty": "2", "option_group": "adicionais", "option_ref": "ovo-frito",
        },
    )
    assert _saldo_de_ovos() == Decimal("950")
    _ticket(order, linha_preparada, preparado=True)
    _ticket(order, linha_nao_preparada, preparado=False)

    settlement = _cancelar(order)

    # Régua do SKU: 1 dos 2 croques não começou, então metade do ovo volta.
    assert settlement["returned"] == {"OVOS": "25.000"}
    assert settlement["wasted"] == {"OVOS": "25.000"}
    assert _saldo_de_ovos() == Decimal("975")


def test_a_ficha_segue_pela_regua_do_sku_e_o_adicional_pela_linha():
    order = _pedido_com_dois_croques("LINHA-FICHA", sku="CROQF")
    made_to_order.consume(order)
    assert _saldo("FARI") == Decimal("800")
    assert _saldo_de_ovos() == Decimal("950")
    _ticket(order, L1, preparado=True, sku="CROQF")
    _ticket(order, L2, preparado=False, sku="CROQF")

    settlement = _cancelar(order)

    # Ficha: 1 dos 2 croques não começou, metade da farinha volta (régua do SKU).
    # Adicional: o ovo é da linha 1, que foi preparada, então é perda inteira.
    assert settlement["returned"] == {"FARI": "100.000"}
    assert settlement["wasted"] == {"FARI": "100.000", "OVOS": "50.000"}
    assert _saldo("FARI") == Decimal("900")
    assert _saldo_de_ovos() == Decimal("950")


@pytest.mark.parametrize("tickets", ["sem_line_id", "so_da_outra_linha"])
def test_a_linha_do_adicional_fora_dos_tickets_segue_pela_regua_do_sku(tickets):
    order = _pedido_com_dois_croques(f"LINHA-{tickets}")
    made_to_order.consume(order)
    if tickets == "sem_line_id":
        # Ticket de antes do line_id: o item só diz o SKU.
        _ticket(order, None, preparado=False)
        _ticket(order, None, preparado=True)
    else:
        # A linha 1 não está em nenhum item de ticket; só a linha 2 aparece.
        _ticket(order, L2, preparado=False)

    settlement = _cancelar(order)

    # Régua do SKU: 1 dos 2 croques não começou, metade do ovo volta.
    assert settlement["returned"] == {"OVOS": "25.000"}
    assert settlement["wasted"] == {"OVOS": "25.000"}
    assert _saldo_de_ovos() == Decimal("975")


@pytest.mark.parametrize(
    ("ovo_preparado", "devolvido", "perdido", "saldo_final"),
    [
        # O croque com ovo (linha 2) já foi frito; o da linha 1 nem começou: perda inteira.
        (True, {}, {"OVOS": "50.000"}, Decimal("950")),
        # O croque com ovo (linha 2) nem começou; o da linha 1 já foi feito: o ovo volta inteiro.
        (False, {"OVOS": "50.000"}, {}, Decimal("1000")),
    ],
    ids=["ovo_da_linha_2_frito_vira_perda", "ovo_da_linha_2_nao_usado_volta"],
)
def test_o_adicional_fora_da_linha_1_segue_o_preparo_da_linha_dele(
    ovo_preparado, devolvido, perdido, saldo_final,
):
    order = _pedido_com_dois_croques(f"LINHA-OVO-2-{ovo_preparado}", ovo_na=L2)
    made_to_order.consume(order)
    assert _saldo_de_ovos() == Decimal("950")
    _ticket(order, L1, preparado=not ovo_preparado)
    _ticket(order, L2, preparado=ovo_preparado)

    settlement = _cancelar(order)

    assert settlement["returned"] == devolvido
    assert settlement["wasted"] == perdido
    assert _saldo_de_ovos() == saldo_final


def test_a_venda_grava_a_linha_do_adicional_fora_da_linha_1():
    from shopman.stockman.models import Move

    order = _pedido_com_dois_croques("LINHA-GRAVA-2", qtys=(1, 3), ovo_na=L2)
    made_to_order.consume(order)
    ovo = Move.objects.get(quant__sku="OVOS", metadata__source=made_to_order.SOURCE_SALE)
    assert (ovo.metadata.get("line_id"), ovo.metadata.get("line_qty")) == (L2, "3")


@pytest.mark.parametrize("componente_comecado", ["CQMO", "CROQF"], ids=["primeiro_comecado", "segundo_comecado"])
def test_o_adicional_do_combo_segue_a_regua_do_sku_e_vira_perda_inteira(componente_comecado):
    from shopman.offerman.models import Product

    Product.objects.create(sku="COMBO", name="Combo", base_price_q=900, is_published=True, is_sellable=True)
    order = Order.objects.create(
        ref=f"LINHA-COMBO-{componente_comecado}", channel_ref="pdv", session_key=f"SESS-COMBO-{componente_comecado}",
        status=Order.Status.ACCEPTED, total_q=900, data={},
        snapshot={"items": [{"line_id": L_COMBO, "sku": "COMBO", "qty": 1, "meta": {"options": [OVO_FRITO]}}]},
    )
    OrderItem.objects.create(
        order=order, line_id=L_COMBO, sku="COMBO", name="COMBO", qty=1, unit_price_q=900,
        line_total_q=900, meta={"options": [OVO_FRITO]},
    )
    made_to_order.consume(order)
    assert _saldo_de_ovos() == Decimal("950")
    # O KDS grava o combo como componentes: SKU do componente, line_id da linha do combo.
    # Um componente já começou, o outro não. O SKU do combo não sai em nenhum ticket.
    for componente in ("CQMO", "CROQF"):
        _ticket(order, L_COMBO, preparado=componente == componente_comecado, sku=componente)

    settlement = _cancelar(order)

    # Sem o SKU do combo no ticket, vale a régua do SKU (conservadora): perda inteira.
    assert settlement["returned"] == {}
    assert settlement["wasted"] == {"OVOS": "50.000"}
    assert _saldo_de_ovos() == Decimal("950")


def test_a_linha_de_quantidade_fracionaria_acerta_pela_quantidade_exata():
    from shopman.stockman.models import Move

    # A linha do ovo tem 2,5 (125 g de ovo); 0,5 nunca começou. A fração exata é 0,5 / 2,5:
    # 25 g voltam, 100 g são perda. Congelar a linha como 2 devolveria 31,25 g. (2,5 e não
    # 1,5: um terço não fecha em grama inteiro, e o arredondamento fica fora desta frente.)
    order = _pedido_com_dois_croques("LINHA-FRACAO", qtys=(Decimal("2.5"), 1))
    made_to_order.consume(order)
    assert _saldo_de_ovos() == Decimal("875")
    ovo = Move.objects.get(quant__sku="OVOS", metadata__source=made_to_order.SOURCE_SALE)
    assert Decimal(ovo.metadata.get("line_qty") or "0") == Decimal("2.5")
    # Os tickets saem fora da ordem das linhas: a linha não é a posição do ticket.
    _ticket(order, L2, preparado=True)
    _ticket(order, L1, preparado=False, qty=Decimal("0.5"))
    _ticket(order, L1, preparado=True, qty=Decimal("2"))

    settlement = _cancelar(order)

    assert settlement["returned"] == {"OVOS": "25.000"}
    assert settlement["wasted"] == {"OVOS": "100.000"}
    assert _saldo_de_ovos() == Decimal("900")


def test_unprepared_quantities_segue_devolvendo_o_nao_preparado_por_sku():
    # Quem já chama ``unprepared_quantities`` recebe o mesmo dicionário de hoje, por SKU,
    # mesmo com os tickets em linhas diferentes (e um ticket antigo, sem line_id).
    order = _pedido_com_dois_croques("LINHA-POR-SKU", qtys=(2, 3))
    _ticket(order, L2, preparado=False, qty=2)
    _ticket(order, L1, preparado=False, qty=1)
    _ticket(order, L1, preparado=True, qty=1)
    _ticket(order, None, preparado=False, qty=1)
    _ticket(order, L2, preparado=False, sku="CROQF", qty=1)

    assert made_to_order.unprepared_quantities(order) == {"CQMO": Decimal("4"), "CROQF": Decimal("1")}



# A matriz do contrato (12): L-AAA (1 croque com ovo, 50 g), L-MMM (1 croque sem ovo, nunca
# começado) e L-BBB (2 croques com ovo, 100 g), todos CQMO. Quantidades diferentes: trocar as
# linhas erra. Célula: (primeira preparada, segunda preparada, devolvido, perdido, saldo final).
MATRIZ = {
    "P-P": (True, True, {}, {"OVOS": "150.000"}, Decimal("850")),
    "P-N": (True, False, {"OVOS": "100.000"}, {"OVOS": "50.000"}, Decimal("950")),
    "N-P": (False, True, {"OVOS": "50.000"}, {"OVOS": "100.000"}, Decimal("900")),
    "N-N": (False, False, {"OVOS": "150.000"}, {}, Decimal("1000")),
}


def _vende_a_matriz(ref: str, primeira_preparada: bool, segunda_preparada: bool) -> Order:
    rows = [(L1, {"options": [OVO_FRITO]}, 1), (L_MEIO, {}, 1), (L2, {"options": [OVO_FRITO]}, 2)]
    order = Order.objects.create(
        ref=ref, channel_ref="pdv", session_key=f"SESS-{ref}", status=Order.Status.ACCEPTED,
        total_q=2000, data={},
        snapshot={"items": [{"line_id": n, "sku": "CQMO", "qty": q, "meta": meta} for n, meta, q in rows]},
    )
    for n, meta, q in rows:
        OrderItem.objects.create(
            order=order, line_id=n, sku="CQMO", name="CQMO", qty=q, unit_price_q=500,
            line_total_q=500 * q, meta=meta,
        )
    made_to_order.consume(order)
    assert _saldo_de_ovos() == Decimal("850")
    # Os tickets saem fora da ordem das linhas.
    _ticket(order, L2, preparado=segunda_preparada, qty=2)
    _ticket(order, L_MEIO, preparado=False)
    _ticket(order, L1, preparado=primeira_preparada)
    return order


@pytest.mark.parametrize("celula", list(MATRIZ))
def test_cada_linha_com_adicional_segue_so_o_preparo_do_par_dela(celula):
    # Contrato (12): o resultado de cada linha depende só do preparo do par (line_id, sku)
    # dela. Duas linhas do MESMO SKU, as duas com o ovo, e uma sem adicional entre elas.
    primeira_preparada, segunda_preparada, devolvido, perdido, saldo_final = MATRIZ[celula]
    order = _vende_a_matriz(f"LINHA-MATRIZ-{celula}", primeira_preparada, segunda_preparada)

    settlement = _cancelar(order)

    assert settlement["returned"] == devolvido
    assert settlement["wasted"] == perdido
    assert _saldo_de_ovos() == saldo_final


@pytest.mark.parametrize("celula", ["P-N", "N-P"])
def test_o_acerto_le_a_linha_do_movimento_e_do_ticket_nunca_a_do_pedido(celula):
    # Contrato (13): as únicas entradas do acerto por linha são o Move.metadata da venda e os
    # itens de ticket. Depois da venda, as linhas do pedido trocam de ordem e de line_id; os
    # movimentos e os tickets ficam como estavam. O resultado é o da mesma célula sem a troca.
    primeira_preparada, segunda_preparada, devolvido, perdido, saldo_final = MATRIZ[celula]
    order = _vende_a_matriz(f"LINHA-TROCA-{celula}", primeira_preparada, segunda_preparada)
    novos = {L1: "L-ZZZ", L_MEIO: "L-YYY", L2: "L-XXX"}
    snapshot = order.snapshot
    snapshot["items"] = [{**item, "line_id": novos[item["line_id"]]} for item in reversed(snapshot["items"])]
    Order.objects.filter(pk=order.pk).update(snapshot=snapshot)
    for antigo, novo in novos.items():
        OrderItem.objects.filter(order=order, line_id=antigo).update(line_id=novo)

    settlement = _cancelar(order)

    assert settlement["returned"] == devolvido
    assert settlement["wasted"] == perdido
    assert _saldo_de_ovos() == saldo_final
