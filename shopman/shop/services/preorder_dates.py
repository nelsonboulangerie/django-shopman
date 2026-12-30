"""A régua da DATA de uma encomenda — uma peça, várias portas.

Quem pergunta "esta data pode ser combinada?" é a loja (checkout), o reagendamento
do operador (``services.reschedule``) e, pela metade, o PDV (``pos._validate_schedule``,
que tem voz própria de balcão e não confere dia fechado). As três réguas moravam
na superfície da loja; o reagendamento vive no orquestrador e não pode importar a
superfície, então a parte comum desceu para cá.

Três recusas, na ordem em que o cliente as entende: data passada, além do máximo
da casa (``Shop.defaults["max_preorder_days"]``) e dia fechado (``business_calendar``). A antecedência por produto (lead time) NÃO
mora aqui: ela depende do carrinho e do plano da data, e quem a aplica é o gate de
estoque (``stock.hold(require_all=True)`` → ``lead_time``) e o checkout da loja.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta

logger = logging.getLogger(__name__)


def max_preorder_days() -> int:
    """Até quantos dias à frente a casa aceita encomenda (Admin, default 30)."""
    from shopman.shop.projections import checkout_context

    try:
        return max(0, int(checkout_context.preorder_config()[0]))
    except Exception:
        logger.warning("preorder_dates: could not read max_preorder_days; using 30", exc_info=True)
        return 30


def date_refusal(day: date, *, today: date | None = None) -> str | None:
    """Por que esta data não pode ser combinada, ou ``None`` quando pode.

    Se a casa abre no dia quem responde é o calendário (``business_calendar``): feriado, férias,
    dia da semana sem expediente e o expediente especial que abre num dia cadastrado.
    """
    from shopman.shop.services import business_calendar

    today = today or business_calendar.today()
    if day < today:
        return "Não é possível encomendar para uma data passada."
    max_days = max_preorder_days()
    max_date = today + timedelta(days=max_days)
    if day > max_date:
        window = "1 dia" if max_days == 1 else f"{max_days} dias"
        return f"Aceitamos encomendas com até {window} de antecedência. Data máxima: {max_date.strftime('%d/%m/%Y')}."
    if not business_calendar.is_open_on(day):
        label = business_calendar.calendar_closure_on(day)[1]
        return f"Estamos fechados nesse dia{f' ({label})' if label else ''}. Escolha outra data."
    return None
