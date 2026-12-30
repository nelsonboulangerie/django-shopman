"""Horários de retirada da loja: a grade da casa, anotada para o carrinho.

A grade NÃO é desta superfície. Ela sai de ``shop/services/fulfillment_window``,
a mesma que a entrega da loja, a concierge e o PDV leem, e a DATA escolhe qual:

- **HOJE** → as meias horas do expediente que ainda dão: de agora mais a
  antecedência (``business_calendar.DELIVERY_SLOT_LEAD_MINUTES``) até o
  fechamento. O "mais cedo" de hoje é sempre um horário que ainda vem, e o
  pedido nunca grava um começo que já passou (o "A partir das 15h" escolhido às
  18:36 entrava na Cozinha atrasado e no PDV com hora vencida). Sem meia hora
  sobrando, hoje não tem horário: a lista vem vazia e a tela manda escolher
  outra data.
- **OUTRO DIA (encomenda)** → os turnos canônicos da casa
  (``Shop.defaults["pickup_slots"]``, editáveis no Admin) que cabem no
  expediente daquele dia. Encomenda é turno de fornada, não hora marcada.

A prontidão dos itens corta as duas grades do mesmo jeito (``fulfillment_window
.annotate``): a janela que começa antes de o item ficar pronto aparece riscada,
com o produto e a hora no motivo.

O prazo de aceite da loja corta também (#3266). No canal em que a loja aceita ou
o pedido cancela (``auto_cancel``), a janela que começa antes de a loja ter
confirmado o pedido aparece riscada, com a hora do prazo no motivo. É o prazo de
um pedido enviado AGORA (``projections.checkout.acceptance_window``, a mesma
régua de quem agenda o cancelamento): com a casa fechada às 6h e prazo longo, a
loja confirma até as 10h, e "A partir das 9h" seria a cliente na porta antes do
aceite, com o cartão ainda não cobrado.
"""

from __future__ import annotations

from datetime import date, datetime

from shopman.shop.policies.slot_choice import acceptance_deadline, day_from, starts_before


def get_slots() -> list[dict]:
    """Os turnos de encomenda da casa: UMA fonte, lida do orquestrador.

    Delegado a ``shop/services/fulfillment_window.canonical_slots`` porque o PDV
    faz a MESMA pergunta e não pode importar o storefront.
    """
    from shopman.shop.services.fulfillment_window import canonical_slots

    return canonical_slots()


def _cut_before_acceptance(context: dict, day: date, channel_ref: str | None, *, now: datetime | None) -> dict:
    """Risca as janelas que começam antes do prazo de aceite, com o motivo.

    A janela já riscada pela prontidão fica com o motivo dela: o produto que não
    está pronto é a primeira coisa que a cliente precisa ler. ``earliest_ref``
    passa a ser a primeira janela que sobrou.
    """
    deadline, reason = acceptance_deadline(day, channel_ref, now=now)
    if deadline is None:
        return context
    windows = []
    for window in context.get("windows") or []:
        if window.get("enabled") and starts_before(window, day, deadline):
            window = {**window, "enabled": False, "reason": reason}
        windows.append(window)
    earliest = next((str(w.get("ref") or "") for w in windows if w.get("enabled")), "")
    return {**context, "windows": windows, "earliest_ref": earliest}


def _only_without_set_time(context: dict, day: date, *, delivery: bool) -> dict:
    """A grade do pedido grande: uma linha só, já escolhida, com o que o cliente pode esperar."""
    from shopman.shop.policies import no_set_time

    if not context.get("windows"):
        return context  # dia sem expediente segue sem horário nenhum
    when = "sair para entrega" if delivery else "estiver disponível para retirada"
    until = no_set_time.no_set_time_until(day)
    promise = f"Para essa quantidade, avisamos assim que {when}{f', {until}' if until else ''}. "
    promise += "Precisa de uma hora certa? Fale com a gente pelo WhatsApp."
    window = {**no_set_time.NO_SET_TIME, "enabled": True, "reason": promise}
    return {**context, "windows": [window], "earliest_ref": window["ref"]}


def annotate_slots_for_checkout(
    cart_skus: list[str],
    *,
    delivery_date: str = "",
    channel_ref: str | None = None,
    now: datetime | None = None,
    on_lot: list[str] | None = None,
    cart_lines: list[tuple] | None = None,
) -> dict:
    """Os horários de retirada da data pedida, anotados para este carrinho.

    Devolve::

        {
            "pickup_slots": [{"ref", "label", "starts_at", "enabled", "reason", "is_earliest"}, …],
            "earliest_slot_ref": "19:30-20:00",  # o primeiro oferecível, ou None
            "grid": "half_hour" | "canonical",
        }

    Lista vazia: não há retirada nesse dia (fechado, feriado, ou o expediente de
    hoje já não comporta a antecedência). Nada de horário morto oferecido.

    Com ``channel_ref``, a janela que começa antes do prazo de aceite do canal
    sai riscada com o motivo (``_cut_before_acceptance``), e a de hoje que
    começa antes da promessa do item que espera o lote aberto também
    (``fulfillment_window.annotate``, #5417). ``on_lot``: as linhas da sacola
    reservadas contra o lote; sem ele, a vitrine diz quais esperam.

    Com ``cart_lines`` (``[(sku, quantidade)]``), o pedido grande recebe só "Sem horário
    marcado" (``stock.beyond_suggestion``).
    """
    from shopman.shop.services import fulfillment_window, stock
    from shopman.shop.services.product_readiness import clock_hhmm

    day = day_from(delivery_date, now=now) or fulfillment_window._local_today(now=now)
    context = fulfillment_window.annotate(day, list(cart_skus or []), now=now, channel_ref=channel_ref, on_lot=on_lot)
    context = _cut_before_acceptance(context, day, channel_ref, now=now)
    if stock.beyond_suggestion(cart_lines, day):
        context = _only_without_set_time(context, day, delivery=False)
    earliest = context.get("earliest_ref") or None
    slots = []
    for window in context.get("windows") or []:
        ref = str(window.get("ref") or "")
        start = fulfillment_window.slot_start(window)
        slots.append(
            {
                "ref": ref,
                "label": str(window.get("label") or "").strip() or ref,
                "starts_at": clock_hhmm(start) if start else "",
                "enabled": bool(window.get("enabled")),
                "reason": str(window.get("reason") or ""),
                "is_earliest": ref == earliest and start is not None,
            }
        )
    return {
        "pickup_slots": slots,
        "earliest_slot_ref": earliest,
        "grid": context.get("grid") or "canonical",
    }


def annotate_delivery_windows_for_checkout(
    cart_skus: list[str],
    *,
    delivery_date: str = "",
    channel_ref: str | None = None,
    now: datetime | None = None,
    on_lot: list[str] | None = None,
    cart_lines: list[tuple] | None = None,
) -> dict:
    """As janelas de ENTREGA da data pedida (hoje, sem data), anotadas para o carrinho.

    A grade é ``fulfillment_window.delivery_windows_for`` (meia hora hoje, turno
    na encomenda), a mesma da retirada, da concierge e a que o commit confere com
    ``delivery_window_error``. Devolve o contexto de ``fulfillment_window.annotate``,
    com o corte do prazo de aceite do canal e o pedido grande sem horário, como na retirada.
    """
    from shopman.shop.services import fulfillment_window, stock

    day = day_from(delivery_date, now=now) or fulfillment_window._local_today(now=now)
    context = fulfillment_window.annotate(day, list(cart_skus or []), now=now, channel_ref=channel_ref, on_lot=on_lot)
    context = _cut_before_acceptance(context, day, channel_ref, now=now)
    return _only_without_set_time(context, day, delivery=True) if stock.beyond_suggestion(cart_lines, day) else context
