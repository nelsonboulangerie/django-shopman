"""Conta do cliente: quem pode comprar "em conta", quanto deve, e o acerto (WP-10 do CASHMAN-PLAN).

O fenômeno: alguns clientes antigos acertam por período (semanal, mensal). Não
se divulga; é por cliente, desligado por padrão, e só o Admin liga.

Três perguntas, três donos, sem tabela de saldo:

- **Elegibilidade** é do cliente (guestman): ``Customer.metadata.house_account``
  (bool), escrito pelo Admin. Este módulo só lê.
- **Limite** (opcional) também é do cliente: ``Customer.metadata.house_account_limit_q``
  (centavos), escrito pelo Admin. Ausente = sem limite, e nada muda. Com limite,
  a venda em conta que levaria o saldo acima dele não é recusada: pede o PIN do
  gerente no PDV (``over_limit`` diz quanto passa; quem cobra é o ``pos``).
- **Quanto deve** é do Payman: Σ dos intents ``account`` autorizados e não
  capturados do cliente (``PaymentService.account_balance_q``). Derivado.
- **O acerto** é deste orquestrador: captura os intents mais antigos até o
  valor (FIFO, intents inteiros; valor que não fecha é recusado) e, quando o cliente
  pagou em dinheiro, grava ``account_settled`` no turno de quem recebeu, uma
  linha por intent (``order_ref`` + ``payment_ref``), na MESMA transação: o
  dinheiro consta nos dois livros ou em nenhum. Em cartão ou Pix, o turno ganha
  uma ``note`` de efeito zero, e o fechamento às cegas espera o valor.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from django.db import transaction

logger = logging.getLogger(__name__)

#: Com que o cliente pode acertar a conta. Dinheiro entra na gaveta (livro);
#: pix/cartão/external são atestados no balcão (o intent ``account`` não tem
#: gateway; o método fica em ``gateway_data.settled_with``).
SETTLE_METHODS = ("cash", "pix", "credit", "debit", "external")


class HouseAccountError(ValueError):
    """Recusa legível do acerto/elegibilidade (a API traduz para 400)."""


def is_eligible(customer_ref: str | None) -> bool:
    """O cliente pode comprar em conta? Só com ``Customer.metadata.house_account`` verdadeiro."""
    ref = str(customer_ref or "").strip()
    if not ref:
        return False
    from shopman.guestman.models import Customer

    customer = Customer.objects.filter(ref=ref).only("metadata").first()
    if customer is None:
        return False
    return bool((customer.metadata or {}).get("house_account"))


def require_eligible(customer_ref: str | None) -> None:
    if not str(customer_ref or "").strip():
        raise HouseAccountError("Venda em conta exige o cliente identificado.")
    if not is_eligible(customer_ref):
        raise HouseAccountError("Este cliente não tem conta na casa.")


def limit_q(customer_ref: str | None) -> int | None:
    """O limite da conta do cliente, em centavos, ou ``None`` (sem limite).

    Só vale o inteiro positivo de ``Customer.metadata.house_account_limit_q``;
    qualquer outra coisa é "sem limite", que é o comportamento de antes.
    """
    ref = str(customer_ref or "").strip()
    if not ref:
        return None
    from shopman.guestman.models import Customer

    customer = Customer.objects.filter(ref=ref).only("metadata").first()
    if customer is None:
        return None
    raw = (customer.metadata or {}).get("house_account_limit_q")
    if raw is None or isinstance(raw, bool):
        return None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        # O limite gravado não se lê e vale "sem limite": a conta pode passar
        # do que a casa combinou com o cliente.
        logger.warning("house_account.limit_unreadable customer=%s raw=%r", ref, raw)
        return None
    return value if value > 0 else None


@dataclass(frozen=True)
class AccountLimitExcess:
    """A venda em conta passaria do limite: os números que a tela mostra ao gerente."""

    customer_ref: str
    balance_q: int  # o saldo devedor HOJE, antes desta venda
    limit_q: int
    charge_q: int  # o que esta venda põe na conta
    over_q: int  # quanto o saldo passaria do limite

    def as_dict(self) -> dict:
        return {
            "balance_q": self.balance_q,
            "limit_q": self.limit_q,
            "charge_q": self.charge_q,
            "over_q": self.over_q,
        }


def over_limit(customer_ref: str | None, charge_q: int) -> AccountLimitExcess | None:
    """Esta venda em conta levaria o saldo acima do limite? ``None`` quando não.

    Sem limite definido, ou sem nada indo para a conta, a resposta é ``None``:
    o limite é opcional e, ausente, nada muda. Exatamente no limite ainda cabe.
    """
    ref = str(customer_ref or "").strip()
    charge_q = int(charge_q or 0)
    if not ref or charge_q <= 0:
        return None
    limit = limit_q(ref)
    if limit is None:
        return None
    balance = balance_q(ref)
    over = balance + charge_q - limit
    if over <= 0:
        return None
    return AccountLimitExcess(customer_ref=ref, balance_q=balance, limit_q=limit, charge_q=charge_q, over_q=over)


def balance_q(customer_ref: str) -> int:
    from shopman.payman import PaymentService

    return PaymentService.account_balance_q(customer_ref)


@dataclass(frozen=True)
class AccountBalance:
    customer_ref: str
    customer_name: str
    balance_q: int
    intents: int
    oldest_at: str  # ISO; "" quando não há


def balances() -> list[AccountBalance]:
    """Todos os clientes com saldo em aberto, com nome resolvido no guestman."""
    from shopman.payman import PaymentService

    rows = PaymentService.account_balances()
    names: dict[str, str] = {}
    if rows:
        try:
            from shopman.guestman.models import Customer

            refs = [row["customer_ref"] for row in rows if row["customer_ref"]]
            names = {c.ref: c.name for c in Customer.objects.filter(ref__in=refs).only("ref", "first_name", "last_name")}
        except ImportError:
            names = {}
    return [
        AccountBalance(
            customer_ref=row["customer_ref"],
            customer_name=str(names.get(row["customer_ref"]) or row["customer_ref"]),
            balance_q=row["balance_q"],
            intents=row["intents"],
            oldest_at=row["oldest_at"].isoformat() if row.get("oldest_at") else "",
        )
        for row in rows
    ]


@dataclass(frozen=True)
class AccountSettlement:
    customer_ref: str
    method: str
    settled_q: int
    intent_refs: tuple[str, ...]
    remaining_q: int


def sales_covered(customer_ref: str, amount_q: int, *, lock: bool = False) -> list:
    """As vendas em aberto, da mais antiga para a mais nova, que somam EXATAMENTE ``amount_q``.

    Valor que não fecha em vendas inteiras, ou passa do que o cliente deve, é
    recusado antes de gravar, com os valores que servem: baixar menos do que se
    recebeu deixava dinheiro a mais no caixa e o cliente achando que pagou.
    """
    from shopman.payman import PaymentService
    from shopman.utils.monetary import format_money

    open_intents = PaymentService.account_open_intents(customer_ref)
    open_intents = list(open_intents.select_for_update() if lock else open_intents)
    if not open_intents:
        raise HouseAccountError("Este cliente não tem saldo em aberto.")
    covered: list = []
    total_q = 0
    for intent in open_intents:
        if total_q + intent.amount_q > amount_q:
            break
        covered.append(intent)
        total_q += intent.amount_q
    if total_q == amount_q:
        return covered
    options = [f"R$ {format_money(total_q)}"] if covered else []
    if len(covered) == len(open_intents):
        raise HouseAccountError(f"O valor passa do que o cliente deve. Receba {options[0]}.")
    options.append(f"R$ {format_money(total_q + open_intents[len(covered)].amount_q)}")
    raise HouseAccountError(
        "O acerto é por venda inteira, da mais antiga para a mais nova. "
        f"Receba {' ou '.join(options)}."
    )


def settle_account(
    customer_ref: str,
    amount_q: int,
    method: str,
    *,
    shift=None,
    actor,
    approved_by=None,
) -> AccountSettlement:
    """O cliente acertou (parte d)a conta: captura FIFO e, em dinheiro, a gaveta recebe.

    ``amount_q`` é o que se recebeu; capturam-se os intents mais antigos que somam
    esse valor, e o que não fecha em vendas inteiras é recusado sem gravar
    (:func:`sales_covered`). Em dinheiro, ``shift`` é o turno ABERTO de quem recebeu e cada
    intent capturado vira uma linha ``account_settled`` (``order_ref``,
    ``payment_ref``) no livro, na mesma transação. Sem segunda assinatura:
    entrada não exige PIN (suprimento também não).

    Fora do dinheiro, nada passa pela gaveta: o acerto chega aqui já assinado por
    um gerente (``approved_by``, conferido pelo PDV), e a assinatura fica no
    intent capturado (beta 07/11). A regra de 07/11 também dizia que nada disso se
    contava no fim do turno; o dono mudou essa parte em 28/12/2026: com o caixa
    aberto, o cartão e o Pix do acerto entram no valor esperado do turno que os
    recebeu (a nota da porta e da retirada, aqui com ``customer_ref``). "Outro"
    segue fora: não há relatório a bater.
    """
    from shopman.cashman import services as cash_ledger
    from shopman.payman import PaymentService

    ref = str(customer_ref or "").strip()
    if not ref:
        raise HouseAccountError("Informe o cliente.")
    method = str(method or "").strip().lower()
    if method not in SETTLE_METHODS:
        raise HouseAccountError("Método de acerto inválido.")
    amount_q = int(amount_q or 0)
    if amount_q <= 0:
        raise HouseAccountError("Informe o valor recebido.")
    open_shift = shift is not None and getattr(shift, "is_open", False)
    if method == "cash" and not open_shift:
        raise HouseAccountError("Abra um turno de caixa para receber o acerto em dinheiro.")

    actor_name = actor.get_username() if hasattr(actor, "get_username") else str(actor or "")
    with transaction.atomic():
        captured = sales_covered(ref, amount_q, lock=True)
        for intent in captured:
            PaymentService.capture(
                intent.ref,
                gateway_data={
                    "settled_with": method,
                    "settled_by": actor_name,
                    **({"approved_by": approved_by.get_username()} if approved_by is not None else {}),
                },
            )
        if method == "cash":
            for intent in captured:
                cash_ledger.record(
                    "account_settled",
                    shift=shift,
                    operator=actor if hasattr(actor, "get_username") else shift.opened_by,
                    amount_q=intent.amount_q,
                    order_ref=intent.order_ref,
                    payment_ref=intent.ref,
                    payload={"customer_ref": ref, "settled_by": actor_name},
                )
        elif open_shift and method != "external":
            from shopman.shop.services.operator_orders import HANDOFF_NONCASH_EVENT

            cash_ledger.record(
                "note",
                shift=shift,
                operator=actor if hasattr(actor, "get_username") else shift.opened_by,
                payload={
                    "event": HANDOFF_NONCASH_EVENT,
                    "customer_ref": ref,
                    "settled_by": actor_name,
                    "intents": {f"{method}:{index}": intent.ref for index, intent in enumerate(captured)},
                },
            )
    settled_q = sum(i.amount_q for i in captured)
    logger.info(
        "house_account.settled customer=%s method=%s settled_q=%s intents=%s",
        ref, method, settled_q, [i.ref for i in captured],
    )
    return AccountSettlement(
        customer_ref=ref,
        method=method,
        settled_q=settled_q,
        intent_refs=tuple(i.ref for i in captured),
        remaining_q=PaymentService.account_balance_q(ref),
    )
