"""O cartão e o Pix que o balcão recebeu fora da venda, escritos no livro do turno.

A venda do PDV já deixa a linha ``sale`` com os intents dela. O recebimento na
retirada, na entrega e no acerto da conta da casa só deixava linha em dinheiro
(``cod_settled``/``account_settled``, que o Cashman exige com valor positivo): o
cartão passava na maquininha do turno e o fechamento às cegas acusava sobra.

Aqui ele vira uma ``note`` (não mexe na gaveta) com os intents no ``payload``.
Quanto e como continuam sendo do Payman; o livro só diz QUAIS são deste turno.
"""

from __future__ import annotations

#: ``Entry.payload["event"]`` da nota.
NONCASH_RECEIVED_EVENT = "noncash_received"
#: ``Entry.payload["source"]``: onde o dinheiro foi recebido.
SOURCE_HANDOFF = "handoff"
SOURCE_HOUSE_ACCOUNT = "house_account"

_REASONS = {
    SOURCE_HANDOFF: "Cartão ou Pix recebido na retirada ou na entrega",
    SOURCE_HOUSE_ACCOUNT: "Cartão ou Pix recebido no acerto da conta da casa",
}


def record(shift, *, operator, source: str, intents: dict[str, str], order_ref: str = "", received_by: str = "") -> None:
    """Grava a nota do recebimento fora do dinheiro, na transação de quem recebeu."""
    if not intents:
        return
    from shopman.cashman import services as cash_ledger

    cash_ledger.record(
        "note",
        shift=shift,
        operator=operator,
        order_ref=order_ref,
        payment_ref=next(iter(intents.values())),
        reason=_REASONS[source],
        payload={
            "event": NONCASH_RECEIVED_EVENT,
            "source": source,
            "intents": dict(intents),
            "received_by": received_by,
        },
    )


__all__ = ["NONCASH_RECEIVED_EVENT", "SOURCE_HANDOFF", "SOURCE_HOUSE_ACCOUNT", "record"]
