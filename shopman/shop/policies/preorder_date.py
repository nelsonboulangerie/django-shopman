"""A data de uma encomenda, com a sacola: pode ser combinada, ou por que não.

Três réguas, na ordem em que o cliente as entende, e uma porta só para as três
(OC-14: uma regra comercial, um lugar):

1. a régua da DATA da casa (``services.preorder_dates.date_refusal``): passada,
   além do máximo, dia fechado;
2. um pedido, uma data (``policies.order_date_before_batch``): a sacola presa a
   uma fornada que só sai depois da data escolhida;
3. a antecedência por produto (lead time), que depende do carrinho e do plano
   da data.

Quem pergunta é a Concierge, antes de gravar o recebimento, no orçamento e na
hora de fechar o pedido. O gate de commit recusa de qualquer jeito; dizer aqui é
dizer antes da cotação, com o item e o dia.
"""

from __future__ import annotations

from datetime import date

from shopman.shop.services import business_calendar

DATE_UNREADABLE = "Não entendi a data. Escolha de novo."


def chosen_day(raw: str | None, *, today: date | None = None) -> tuple[date | None, str | None]:
    """O dia que a cliente escolheu no "Para quando?" do cardápio (OC-33 B1).

    Devolve ``(dia, recusa)``. Vazio ou HOJE é ``(None, None)``: hoje é o
    cardápio de sempre, sem data (X13). Data ilegível ou que a casa não combina
    (passada, além do máximo, dia fechado: ``preorder_dates.date_refusal``) volta com a
    frase da recusa, para a tela dizer por quê. A loja pergunta isto ao ler o
    cardápio do dia e ao pôr o primeiro item na sacola daquele dia.
    """
    from shopman.shop.services.preorder_dates import date_refusal

    text = str(raw or "").strip()
    if not text:
        return None, None
    try:
        day = date.fromisoformat(text)
    except ValueError:  # silêncio-deliberado: a recusa volta ao cliente com a frase
        return None, DATE_UNREADABLE
    today = today or business_calendar.today()
    if day == today:
        return None, None
    refusal = date_refusal(day, today=today)
    if refusal:
        return None, refusal
    return day, None


def cart_day_refusal(day: date, *, today: date | None = None) -> str | None:
    """Por que a sacola inteira não pode passar para ``day`` (OC-33 B1, o "Trocar"), ou ``None``.

    A régua da data da casa (passada, além do máximo, fechado) e, para hoje, se ainda há
    horário: com a loja já fechada ou ainda aberta, a frase é a do checkout.
    """
    from shopman.shop.services.preorder_dates import date_refusal

    today = today or business_calendar.today()
    refusal = date_refusal(day, today=today)
    if refusal or day != today:
        return refusal
    from shopman.shop.services import fulfillment_window

    if fulfillment_window.delivery_windows_for(today):
        return None
    if business_calendar.current_business_state().closure_source == "after_close":
        return "Já encerramos o atendimento de hoje. Escolha outra data."
    return "Não há mais horário para hoje. Escolha outra data."


def cart_day_change_refusal(*, day_label: str, items: list[dict]) -> dict[str, str]:
    """A frase de quando a troca de dia deixaria item de fora (OC-33 B1, o "Trocar").

    ``items``: o ``name`` e o ``available_qty`` de cada item que não dá inteiro no dia novo. Do que
    dá em parte se diz quanto: "não está disponível" com 28 no dia é mentira. Nada mudou ainda: a
    cliente escolhe diminuir, seguir sem eles ou manter o dia que tinha.
    """
    from shopman.shop.services.delivery_fiscal_identity import join_words

    # Forma neutra: a casa não sabe o gênero de cada produto ("a baguete", "o pão").
    some = join_words([f"{item['available_qty']} {item['name']}" for item in items if item["available_qty"] > 0])
    without = "sem esse item" if len(items) == 1 else "sem esses itens"
    if len(items) == 1:
        title = f"Para {day_label}, consigo até {some}" if some else f"{items[0]['name']} não está disponível para {day_label}"
    else:
        title = f"Estes itens não estão disponíveis {'na quantidade pedida ' if some else ''}para {day_label}"
    if not some:
        return {"title": title, "detail": f"Você pode seguir para {day_label} {without}, ou manter o dia que tinha."}
    detail = f"Você pode diminuir a quantidade, seguir para {day_label} {without}, ou manter o dia que tinha."
    return {"title": title, "detail": detail if len(items) == 1 else f"Consigo até {some}. {detail}"}


def preorder_date_errors(
    delivery_date: str,
    *,
    cart_lines=None,
    channel_ref: str | None = None,
    session_key: str = "",
) -> dict[str, str]:
    """``{"delivery_date": frase}`` quando a data não pode ser combinada; ``{}`` quando pode.

    Data ilegível não é recusa desta régua (quem lê a data recusa o formato).
    """
    from datetime import date as date_type

    errors: dict[str, str] = {}
    today = business_calendar.today()
    try:
        chosen_date = date_type.fromisoformat(delivery_date)
    except ValueError:  # silêncio-deliberado: data ilegível não é recusa desta régua; quem lê a data recusa o formato
        return errors

    # Passada, além do máximo e dia fechado: a mesma régua do reagendamento do
    # operador (``shop.services.preorder_dates``).
    from shopman.shop.services.preorder_dates import date_refusal

    refusal = date_refusal(chosen_date, today=today)
    if refusal:
        errors["delivery_date"] = refusal
        return errors

    # Um pedido, uma data: a sacola presa a uma fornada que só sai depois da
    # data escolhida.
    if session_key:
        from shopman.shop.policies.order_date_before_batch import order_date_before_batch_refusal

        batch_refusal = order_date_before_batch_refusal(
            session_key, chosen_date, list(cart_lines or []), channel_ref=channel_ref,
        )
        if batch_refusal is not None:
            errors["delivery_date"] = batch_refusal.message
            return errors

    lead_time_error = _lead_time_refusal(
        chosen_date,
        today=today,
        cart_lines=cart_lines,
        channel_ref=channel_ref,
        session_key=session_key,
    )
    if lead_time_error:
        errors["delivery_date"] = lead_time_error
    return errors


def _lead_time_refusal(
    chosen_date,
    *,
    today,
    cart_lines,
    channel_ref: str | None,
    session_key: str,
) -> str | None:
    """Encomenda dentro do lead time de cada produto do carrinho.

    O gate vale só para DEMANDA: data futura sem cobertura (fornada planejada /
    estoque válido na data) para a quantidade pedida. Encomenda com plano
    existente e compra do estoque físico de hoje passam direto — a regra do
    dono é sobre registrar demanda que a produção não alcança.
    """
    if not cart_lines or chosen_date <= today:
        return None

    from shopman.shop.services import availability, lead_time
    from shopman.shop.services.session_room import session_room

    room = session_room(session_key, channel_ref=channel_ref)
    for sku, (qty, name) in _demand(cart_lines).items():
        hours = lead_time.effective_lead_time_hours(sku, channel_ref)
        if hours <= 0:
            continue
        earliest = lead_time.earliest_allowed_date(sku, channel_ref)
        if chosen_date >= earliest:
            continue

        # A data está cedo demais para DEMANDA — mas fornada planejada (ou
        # estoque válido na data) honra o compromisso e passa.
        if room.line_qty(sku, on=chosen_date) >= qty:
            continue  # a linha já está reservada para a data
        decision = availability.check(
            sku, qty, channel_ref=channel_ref, target_date=chosen_date, session_key=session_key,
        )
        if decision["ok"] and decision.get("is_tracked") is not False:
            continue

        return (
            f"{name} precisa de {hours}h de antecedência. "
            f"A primeira data possível é {earliest.strftime('%d/%m')}."
        )
    return None


def _demand(cart_lines) -> dict:
    """``{sku: (quantidade, nome)}`` do que a sacola pede, com as linhas do mesmo produto somadas.

    A taxa de entrega é linha da sacola, mas não é produto. A quantidade é ``Decimal``: meio quilo não é zero.
    """
    from decimal import Decimal

    from shopman.shop.policies.order_date_before_batch import line_value

    wanted: dict = {}
    for line in cart_lines:
        sku = line_value(line, "sku")
        if not sku or sku == "__DELIVERY_FEE__" or (line_value(line, "meta") or {}).get("type") == "delivery_fee":
            continue
        before, name = wanted.get(sku, (Decimal("0"), ""))
        wanted[sku] = (before + Decimal(str(line_value(line, "qty") or 0)), name or line_value(line, "name") or sku)
    return wanted
