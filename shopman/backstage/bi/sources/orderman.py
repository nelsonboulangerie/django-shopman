"""O pedido nativo como venda canônica.

Cancelado e devolvido não são venda: saem da lista e voltam como contagem
(``cancelled``), porque número escondido é número que mente. A devolução
PARCIAL deixa o pedido ``completed`` (parte da venda ficou): o que voltou sai do
total e das linhas pelo registro que o gesto grava (``Order.data.returns``). Forma de
pagamento vem repartida por ``iter_order_payments`` — a mesma regra do
fechamento do dia, para que o B.I. e o caixa contem o mesmo dinheiro. Forma com
lançamento no Payman nunca passa do que ele guarda dela: estorno (devolução, encomenda
reduzida) e captura parcial (#5297, DEV-2026-1324).
"""

from __future__ import annotations

from django.utils import timezone

from shopman.backstage.bi.canonical import CanonicalPayment, CanonicalSale, CanonicalSaleLine
from shopman.shop.services import order_helpers

SOURCE = "shopman"


def _discount_by_kind(data: dict) -> tuple[tuple[tuple[str, int], ...], int]:
    """O desconto do pedido por TIPO de grupo, lido do snapshot do motor de preço.

    A fonte é 'pricing.discount.items[]' (cada registro traz 'discount_q' por
    unidade e 'qty') e o total é 'pricing.discount.savings.amount_q', que o MESMO
    motor grava. Os dois são lidos de campos diferentes de propósito: o teste do
    B.I. prova que a soma por tipo bate com o total registrado.
    """
    from decimal import Decimal, InvalidOperation

    from shopman.utils.monetary import monetary_mult

    discount = ((data or {}).get("pricing") or {}).get("discount") or {}
    totals: dict[str, int] = {}
    for record in discount.get("items") or []:
        kind = str(record.get("discount_kind") or "").strip()
        if not kind:
            continue
        try:
            qty = Decimal(str(record.get("qty", 1)))
        except (InvalidOperation, TypeError, ValueError):
            qty = Decimal("1")
        amount = monetary_mult(qty, int(record.get("discount_q", 0) or 0))
        totals[kind] = totals.get(kind, 0) + amount
    savings = discount.get("savings") or {}
    total = int(savings.get("amount_q") or 0) if isinstance(savings, dict) else 0
    if not total:
        # Sem o bloco 'savings' o total ainda é a soma dos tipos; não vira zero.
        total = sum(totals.values())
    return tuple(sorted(totals.items())), total


def _excluded_statuses():
    from shopman.orderman.models import Order

    return (Order.Status.CANCELLED, Order.Status.RETURNED)


def sold(orders):
    """Os pedidos que contam como venda: sem cancelado, devolvido, de teste nem pagamento simulado.

    A situação que vale para toda tela do B.I.; nenhuma refaz esta lista.
    """
    from shopman.shop.services.order_helpers import exclude_test_orders
    from shopman.shop.services.payment_provenance import exclude_provider_simulated_orders

    return exclude_test_orders(exclude_provider_simulated_orders(orders.exclude(status__in=_excluded_statuses())))


def read_no_shows(window, *, channel: str = "") -> dict[str, int]:
    """O não retirado na janela [início, fim), pelo bloco que o gesto grava (#2698).

    O pedido não retirado termina cancelado, e o B.I. o conta entre os cancelados,
    fora do faturamento. O que ele decidiu mora em ``Order.data["no_show"]``
    (``shop/services/no_show.py``): o pago, o que voltou ao cliente, o que ficou
    com a loja e as linhas que viraram perda, com o valor de venda delas. Mesmo
    recorte das vendas: o dia combinado na janela, sem pedido de teste.
    """
    from shopman.orderman.models import Order

    from shopman.shop.services.order_helpers import exclude_test_orders
    from shopman.shop.services.payment_provenance import exclude_provider_simulated_orders

    rows = order_helpers.in_agreed_days(
        Order.objects.filter(status=Order.Status.CANCELLED, data__has_key="no_show"), window,
    )
    if channel:
        rows = rows.filter(channel_ref=channel)
    totals = {"orders": 0, "paid_q": 0, "refund_q": 0, "retained_q": 0, "loss_q": 0}
    for data in exclude_test_orders(exclude_provider_simulated_orders(rows)).values_list("data", flat=True):
        block = (data or {}).get("no_show")
        if not isinstance(block, dict):
            continue
        totals["orders"] += 1
        for key in ("paid_q", "refund_q", "retained_q"):
            totals[key] += int(block.get(key) or 0)
        totals["loss_q"] += sum(
            int(line.get("value_q") or 0)
            for line in block.get("lines") or ()
            if isinstance(line, dict) and line.get("destiny") == "loss"
        )
    return totals


def read_sales(window, *, by_created: bool = False) -> tuple[list[CanonicalSale], int]:
    """(vendas canônicas, pedidos cancelados/devolvidos) na janela [início, fim).

    A venda entra pelo DIA COMBINADO (:func:`order_helpers.agreed_day`), e
    ``CanonicalSale.day`` é esse dia; ``occurred_at`` segue sendo a hora em que o
    pedido foi feito. ``by_created`` é para quem pergunta pelo balcão, não pela
    venda (o troco do dia): recorta pela criação, como o caixa vê.
    """
    from shopman.orderman.models import Order

    from shopman.backstage.projections.bi_payments import payment_method_label
    from shopman.backstage.services.payments import iter_order_payments
    from shopman.shop.handlers.returns import returned_total_q
    from shopman.shop.services import fiscal, order_composition
    from shopman.shop.services.order_helpers import exclude_test_orders
    from shopman.shop.services.payment_provenance import exclude_provider_simulated_orders

    excluded = _excluded_statuses()
    sales: list[CanonicalSale] = []
    cancelled = 0
    # O pedido de teste do marketplace sai INTEIRO, não vira contagem de
    # cancelado: ele não é venda que a casa perdeu, é venda que nunca existiu.
    # O filtro de confirmação simulada ao lado só olha
    # ``data.payment.confirmation_mode``, chave que o iFood nunca grava.
    orders = (
        Order.objects.filter(created_at__range=window) if by_created
        else order_helpers.in_agreed_days(Order.objects.all(), window)
    )
    orders = exclude_test_orders(exclude_provider_simulated_orders(orders))
    rows = orders.values_list("id", "ref", "created_at", "total_q", "channel_ref", "status", "data")
    held = _held_by_method(orders.exclude(status__in=excluded).values("ref"))
    fees = delivery_fees(orders.exclude(status__in=excluded))
    for pk, ref, created_at, total_q, channel_ref, status, data in rows:
        if status in excluded:
            cancelled += 1
            continue
        local = timezone.localtime(created_at)
        data = data or {}
        # O faturamento é a venda da CASA, no pedido que VALE: a base da nota. No
        # iFood ficam de fora a taxa de serviço e a entrega que não foi nossa
        # (dono, 28/12/2026); na venda direta é o total do pedido com os ajustes.
        order = Order(ref=ref, channel_ref=channel_ref, total_q=total_q, data=data)
        paid_q = order_composition.effective_total_q(order)
        sale_value_q = max(0, fiscal.note_base_q(order))
        payment = data.get("payment") or {}
        total_q = sale_value_q - returned_total_q(data)
        payments = tuple(
            CanonicalPayment(
                method=entry.method,
                label=payment_method_label(entry.method),
                amount_q=entry.amount_q,
                pending=entry.pending,
            )
            for entry in iter_order_payments(data, paid_q)
        )
        if sale_value_q != paid_q:
            payments = _payments_of_the_house(payments, sale_value_q)
        if ref in held:
            payments = _net_of_refunds(payments, held[ref])
        # Duas assinaturas de dinheiro em espécie: o método da venda simples e
        # do dinheiro na entrega, e a parcela em espécie do pagamento misto
        # (método vira "mixed" e o dinheiro só aparece em `cash_received_q`).
        is_cash = any(entry.method == "cash" for entry in payments) or int(
            payment.get("cash_received_q") or 0
        ) > 0
        discount_by_kind, discount_kind_total_q = _discount_by_kind(data)
        sales.append(
            CanonicalSale(
                source=SOURCE,
                key=pk,
                ref=f"{SOURCE}:{ref}",
                occurred_at=local,
                day=local.date() if by_created else order_helpers.agreed_day(data, created_at),
                channel_key=channel_ref,
                is_delivery=data.get("fulfillment_type") == "delivery",
                total_q=total_q,
                delivery_fee_q=fees.get(ref, 0),
                payments=payments,
                payment_known=bool(payment.get("method")),
                is_cash=is_cash,
                change_q=None if payment.get("change_q") is None else int(payment["change_q"]),
                discount_by_kind=discount_by_kind,
                discount_kind_total_q=discount_kind_total_q,
            )
        )
    return sales, cancelled


def _held_by_method(refs) -> dict[str, dict[str, int]]:
    """O que o Payman guarda de cada pedido por forma: capturado menos estornado (a fonte do fechamento)."""
    from django.db.models import Sum
    from shopman.payman.models import PaymentTransaction

    held: dict[str, dict[str, int]] = {}
    rows = (
        PaymentTransaction.objects.filter(intent__order_ref__in=refs, type__in=("capture", "refund"))
        .values_list("intent__order_ref", "intent__method", "type").annotate(total=Sum("amount_q"))
    )
    for ref, method, kind, total in rows:
        by_method = held.setdefault(ref, {})
        by_method[method] = by_method.get(method, 0) + (1 if kind == "capture" else -1) * int(total or 0)
    return held


def _net_of_refunds(payments, held: dict[str, int]) -> tuple:
    """Cada forma nunca acima do que o Payman guarda dela: o estorno sai por onde voltou.

    A encomenda reduzida já vale pelo total ajustado, e o estorno dela não sai de novo.
    """
    from dataclasses import replace

    held = dict(held)
    net = []
    for payment in payments:
        if payment.method in held:
            amount_q = max(0, min(payment.amount_q, held[payment.method]))
            held[payment.method] -= amount_q
            payment = replace(payment, amount_q=amount_q)
        net.append(payment)
    return tuple(net)


def delivery_fees(orders) -> dict[str, int]:
    """A taxa de entrega que é da casa, por ref. Pedido sem taxa não aparece.

    No canal da casa é a linha de frete que vale (a do ajuste, quando houve). No
    iFood não há linha: a taxa sai do detalhamento que a nota lê
    (``fiscal_intermediary.seller_amounts``), e só é da casa quando a entrega foi nossa.
    """
    from django.db.models import Q, Sum
    from shopman.orderman.models import Order, OrderItem

    from shopman.shop import fiscal_intermediary
    from shopman.shop.services import order_composition
    from shopman.shop.services.order_edit import DELIVERY_FEE_SKU

    adjusted = order_composition.adjusted_order_ids(orders.values_list("pk", flat=True))
    fees = dict(
        OrderItem.objects.filter(order_id__in=orders.values("pk"))
        .exclude(order_id__in=adjusted)
        .filter(Q(sku=DELIVERY_FEE_SKU) | Q(meta__type="delivery_fee"))
        .order_by().values_list("order__ref").annotate(total=Sum("line_total_q"))
    )
    refs = dict(Order.objects.filter(pk__in=adjusted).values_list("pk", "ref"))
    for pk, items in order_composition.effective_items_by_order_id(adjusted).items():
        fees[refs[pk]] = sum(
            item.line_total_q for item in items
            if item.sku == DELIVERY_FEE_SKU or item.meta.get("type") == "delivery_fee"
        )
    for order in orders.filter(channel_ref__in=fiscal_intermediary.READABLE_BREAKDOWN_CHANNELS):
        freight_q = (fiscal_intermediary.seller_amounts(order) or {}).get("freight_q") or 0
        if freight_q:
            fees[order.ref] = freight_q - fiscal_intermediary.house_discounts(order)["freight_q"]
    return {ref: int(fee_q) for ref, fee_q in fees.items() if fee_q}


def _payments_of_the_house(payments, house_q: int) -> tuple:
    """As formas somando a venda da casa, como na nota: o que a casa recebe, e o resto pela plataforma.

    O que falta cobrar na porta fica inteiro: é o que o entregador tem de trazer, com a taxa da plataforma.
    """
    from dataclasses import replace

    if sum(payment.amount_q for payment in payments) == house_q:
        return payments
    kept, left_q = [], house_q
    for payment in payments:
        if payment.pending or payment.method != "external":
            kept.append(payment if payment.pending else replace(payment, amount_q=min(left_q, payment.amount_q)))
            left_q = max(0, left_q - kept[-1].amount_q)
    if left_q:
        from shopman.backstage.projections.bi_payments import payment_method_label

        kept.append(CanonicalPayment("external", payment_method_label("external"), left_q, pending=False))
    return tuple(payment for payment in kept if payment.amount_q)


def read_lines(window) -> list[CanonicalSaleLine]:
    """As linhas dos pedidos que contam como venda (cancelado/devolvido fora, devolução parcial descontada)."""
    from shopman.orderman.models import Order

    return _lines_of(order_helpers.in_agreed_days(Order.objects.all(), window))


def read_lines_for_refs(refs) -> list[CanonicalSaleLine]:
    """As linhas dos pedidos destas refs que contam como venda, criados quando for.

    Quem parte do lote (a margem da fornada) acha o pedido pela baixa, não pela
    data de criação: a encomenda de quinta atendida pela fornada de sábado é venda
    da fornada de sábado em qualquer filtro de datas (#3427).
    """
    from shopman.orderman.models import Order

    return _lines_of(Order.objects.filter(ref__in=list(refs)))


def _lines_of(orders) -> list[CanonicalSaleLine]:
    from shopman.orderman.models import OrderItem

    from shopman.shop.handlers.returns import returned_by_line
    from shopman.shop.services import order_composition

    # Totais e ranking leem o mesmo conjunto de vendas reais.
    eligible = sold(orders)
    # Pedido + ajustes: o pedido que o cliente alterou tem as linhas dele lidas
    # do ajuste. Ler as duas fontes somaria o item removido ao item que ficou.
    adjusted = order_composition.adjusted_order_ids(eligible.values_list("pk", flat=True))
    rows = (
        OrderItem.objects.filter(order_id__in=eligible.values("pk"))
        .exclude(order_id__in=adjusted)
        .values_list("order_id", "line_id", "sku", "name", "qty", "line_total_q")
    )
    # A devolução parcial tira da linha a quantidade e o valor que voltaram.
    returned = {
        order_id: returned_by_line(data)
        for order_id, data in eligible.filter(data__has_key="returns").values_list("pk", "data")
    }
    lines = [
        _net_line(order_id, line_id, sku or "", name or "", qty, line_total_q, returned)
        for order_id, line_id, sku, name, qty, line_total_q in rows
    ]
    for order_id, items in order_composition.effective_items_by_order_id(adjusted).items():
        lines.extend(
            _net_line(order_id, item.line_id, item.sku, item.name, item.qty, item.line_total_q, returned)
            for item in items
        )
    return [line for line in lines if line is not None]


def _net_line(order_id, line_id, sku, name, qty, line_total_q, returned) -> CanonicalSaleLine | None:
    """A linha menos o que voltou dela; a que voltou inteira sai do ranking."""
    back_qty, back_q = returned.get(order_id, {}).get(line_id, (0, 0))
    if back_qty and back_qty >= qty:
        return None
    return CanonicalSaleLine(
        source=SOURCE,
        sale_key=order_id,
        product_ref=sku,
        external_sku="",
        name=name,
        category="",
        qty=qty - back_qty,
        line_total_q=line_total_q - back_q,
    )
