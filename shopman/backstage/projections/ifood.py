"""Operator-facing iFood facts, without creating local payment or cancellation effects."""

import logging

from shopman.utils.formatting import format_clock, format_local
from shopman.utils.monetary import format_money

from shopman.shop.policies.ifood_concluded import RemoteAnswer, remote_answer

logger = logging.getLogger(__name__)


def _amount(value) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError, OverflowError):
        # Valor do iFood gravado e torto: conta zero na tela.
        logger.warning("ifood.amount_unreadable value=%r", value)
        return 0


def cancellation_notice(order) -> str:
    if order.channel_ref != "ifood" or order.status in {"cancelled", "completed", "returned"}:
        return ""
    if remote_answer(order) in {RemoteAnswer.CANCELLED, RemoteAnswer.CONCLUDED}:
        return ""  # o fim já veio: o que a loja pediu não espera mais nada
    request = (order.data or {}).get("ifood_cancellation_request") or {}
    state = request.get("state")
    if state == "queued":
        return "Solicitação de cancelamento na fila. O pedido ainda não foi cancelado."
    if state == "sent":
        return "Cancelamento solicitado. Aguardando confirmação do iFood."
    if state == "refused":
        reason = str(request.get("refusal_reason") or "").strip().rstrip(".")
        because = f" Motivo do iFood: {reason}." if reason else ""
        return (
            f"O iFood recusou o cancelamento.{because} "
            "O pedido continua ativo: siga com ele ou tente cancelar de novo com outro motivo."
        )
    if state == "error":
        if request.get("retryable"):
            return "Falha temporária no envio ao iFood. A confirmação continua pendente."
        return "O cancelamento não foi aceito pelo iFood. O pedido continua ativo; confira o motivo e tente novamente."
    return ""


_METHOD_LABELS = {
    "CASH": "Dinheiro", "CREDIT": "Crédito", "DEBIT": "Débito", "PIX": "Pix",
    "MEAL_VOUCHER": "Vale-refeição", "FOOD_VOUCHER": "Vale-alimentação",
}


def _due_methods(payments) -> list[tuple[str, int, str]]:
    """As formas que se cobram na porta: (forma com bandeira, valor, troco)."""
    due = []
    for method in payments.get("methods") or []:
        if not isinstance(method, dict) or method.get("prepaid") is True:
            continue
        code = str(method.get("method") or "").upper()
        name = _METHOD_LABELS.get(code, "Outra forma")
        brand = str(method.get("brand") or "").strip()
        value = _amount(method.get("value_q"))
        how = f"{name}{' ' + brand if brand else ''}"
        change = ""
        change_for = _amount(method.get("change_for_q"))
        if code == "CASH" and change_for:
            change = f"; troco para R$ {format_money(change_for)}"
            if change_for >= value:
                change += f" (levar R$ {format_money(change_for - value)})"
        due.append((how, value, change))
    return due


def _settled_at_handoff_headline(order, payment: dict) -> str:
    """A frase do saldo que a casa JÁ recebeu no hand-off (o acerto do balcão).

    O iFood não reescreve o payload quando a casa recebe o saldo da retirada; o
    fato local é ``payment.cod_settled_at`` mais os tenders recebidos. Sem esta
    leitura, o detalhe continuaria mandando cobrar um dinheiro que já está na
    gaveta (#2345).
    """
    from shopman.shop.services.order_helpers import get_fulfillment_type

    tenders = [t for t in payment.get("tenders") or [] if isinstance(t, dict) and t.get("status") == "received"]
    received = sum(int(t.get("amount_q") or 0) for t in tenders)
    where = "na entrega" if get_fulfillment_type(order) == "delivery" else "no balcão"
    return f"Recebido {where}: R$ {format_money(received)}" if received else f"Recebido {where}"


def payment_headline(order) -> str:
    """O pagamento do iFood numa frase só, respondendo à pergunta do balcão: cobrar ou não?

    É a linha do pagamento no detalhe, no lugar de "iFood · Pago online" mais um
    "Nada a cobrar do cliente." logo abaixo, que diziam a mesma coisa duas vezes
    (dono, 14/11/2026: "porque a informação sobre pagamento do iFood ainda parece
    duplicada?"). Pago online é UMA linha: bandeira, banco e quem bancou o frete
    grátis não mudam nada no despacho (pedido 3417, 12/11). O desdobramento
    continua inteiro em ``Order.data["ifood"]`` para a conciliação. Só o que se
    cobra na porta ganha detalhe: forma, bandeira e troco.
    """
    if order.channel_ref != "ifood":
        return ""
    payment = (order.data or {}).get("payment") or {}
    if payment.get("cod_settled_at"):
        return _settled_at_handoff_headline(order, payment)
    payments = ((order.data or {}).get("ifood") or {}).get("payments") or {}
    prepaid = _amount(payments.get("prepaid_q"))
    pending = _amount(payments.get("pending_q"))
    if pending:
        due = _due_methods(payments)
        if len(due) == 1:
            how, _value, change = due[0]
            how = how[:1].lower() + how[1:]
            return f"Cobrar na entrega: R$ {format_money(pending)} em {how}{change}"
        return f"Cobrar na entrega: R$ {format_money(pending)}"
    if prepaid:
        return "Pago online no iFood: nada a cobrar"
    return "Pagamento não informado pelo iFood"


def payment_summary(order) -> tuple[str, ...]:
    """O que a frase do pagamento (:func:`payment_headline`) não diz sozinha.

    Vazio no caso comum (pago online, ou uma forma só na porta). Só o pagamento
    dividido ganha linhas: a parte já paga online e cada forma a cobrar.
    """
    if order.channel_ref != "ifood":
        return ()
    if ((order.data or {}).get("payment") or {}).get("cod_settled_at"):
        # O saldo já foi recebido no hand-off: não há o que desdobrar na porta.
        return ()
    payments = ((order.data or {}).get("ifood") or {}).get("payments") or {}
    prepaid = _amount(payments.get("prepaid_q"))
    pending = _amount(payments.get("pending_q"))
    if not pending:
        return ()
    lines = []
    if prepaid:
        lines.append(f"Já pago online no iFood: R$ {format_money(prepaid)}")
    due = _due_methods(payments)
    if len(due) > 1:
        lines.extend(f"{how}: R$ {format_money(value)}{change}" for how, value, change in due)
    return tuple(lines)


_FEE_LABELS = {
    "SMALL_ORDER_FEE": "Taxa de pedido mínimo do iFood",
    "SERVICE_FEE": "Taxa de serviço do iFood",
}


def total_lines(order):
    """O que leva dos itens ao total do pedido iFood, linha por linha.

    No pedido 3417 (12/11/2026) os itens davam R$ 48,00 e o total R$ 49,20, sem
    nada na tela que explicasse a diferença: era uma taxa do iFood paga pelo
    cliente (``additionalFees``). A entrega grátis bancada pelo iFood fica de
    fora: sai do total e entra de novo, e não muda nada para quem despacha.
    Só entram linhas que mudam a conta; a soma fecha com ``orderAmount``.
    """
    from shopman.backstage.projections.order_pricing import OrderDiscountLineProjection

    if order.channel_ref != "ifood":
        return ()
    facts = (order.data or {}).get("ifood") or {}
    totals = facts.get("totals") or {}
    benefits = [b for b in facts.get("benefits") or [] if isinstance(b, dict)]
    lines = []

    delivery_benefits = sum(_amount(b.get("value_q")) for b in benefits if b.get("target") == "DELIVERY_FEE")
    delivery_net = _amount(totals.get("delivery_fee_q")) - delivery_benefits
    if delivery_net > 0:
        lines.append(OrderDiscountLineProjection(kind="delivery", label="Taxa de entrega", amount_display=f"+R$ {format_money(delivery_net)}"))

    fees = [f for f in facts.get("additional_fees") or [] if isinstance(f, dict) and _amount(f.get("value_q"))]
    if fees:
        for fee in fees:
            label = _FEE_LABELS.get(str(fee.get("type") or "").upper()) or str(fee.get("description") or "").strip() or "Taxa do iFood paga pelo cliente"
            lines.append(OrderDiscountLineProjection(kind="fee", label=label, amount_display=f"+R$ {format_money(_amount(fee.get('value_q')))}"))
    elif _amount(totals.get("additional_fees_q")):
        lines.append(OrderDiscountLineProjection(
            kind="fee", label="Taxa do iFood paga pelo cliente",
            amount_display=f"+R$ {format_money(_amount(totals.get('additional_fees_q')))}",
        ))

    by_sponsor = {"store": 0, "ifood": 0, "unknown": 0}
    for benefit in benefits:
        if benefit.get("target") == "DELIVERY_FEE":
            continue
        shares = [x for x in benefit.get("sponsorships") or [] if isinstance(x, dict)]
        if not shares:
            # Sem o desdobramento não se afirma quem paga: nem iFood, nem loja.
            by_sponsor["unknown"] += _amount(benefit.get("value_q"))
            continue
        for share in shares:
            key = "store" if str(share.get("sponsor") or "").upper() == "MERCHANT" else "ifood"
            by_sponsor[key] += _amount(share.get("value_q"))
    if by_sponsor["ifood"]:
        lines.append(OrderDiscountLineProjection(kind="discount", label="Desconto do iFood", amount_display=f"−R$ {format_money(by_sponsor['ifood'])}"))
    if by_sponsor["store"]:
        lines.append(OrderDiscountLineProjection(kind="discount", label="Desconto da loja", amount_display=f"−R$ {format_money(by_sponsor['store'])}"))
    if by_sponsor["unknown"]:
        lines.append(OrderDiscountLineProjection(kind="discount", label="Desconto (responsável não informado pelo iFood)", amount_display=f"−R$ {format_money(by_sponsor['unknown'])}"))
    if not benefits and _amount(totals.get("benefits_q")):
        lines.append(OrderDiscountLineProjection(kind="discount", label="Desconto (responsável não informado pelo iFood)", amount_display=f"−R$ {format_money(_amount(totals.get('benefits_q')))}"))
    return tuple(lines)


def _suggested_preparation(facts: dict):
    """A hora que o Preparo Inteligente do iFood sugeriu (``RECOMMENDED_PREPARATION_START``).

    O formato do ``metadata`` desse evento não está documentado aqui: vale a primeira
    data com fuso entre os valores dele. Sem data legível, nada aparece. É só leitura:
    o preparo continua abrindo pelo ``preparationStartDateTime``.
    """
    from django.utils import timezone
    from django.utils.dateparse import parse_datetime

    record = facts.get("recommended_preparation_start")
    metadata = record.get("metadata") if isinstance(record, dict) else None
    if not isinstance(metadata, dict):
        return None
    for value in metadata.values():
        if not isinstance(value, str):
            continue
        try:
            parsed = parse_datetime(value)
        except (TypeError, ValueError):
            # silêncio-deliberado: valor que não é data não é a sugestão de preparo; a busca segue nos outros
            continue
        if parsed is not None and timezone.is_aware(parsed):
            return parsed
    return None


def operation_summary(order) -> tuple[str, ...]:
    if order.channel_ref != "ifood":
        return ()
    from django.utils import timezone
    from django.utils.dateparse import parse_datetime

    from shopman.shop.services import ifood_schedule
    from shopman.shop.services.order_helpers import get_fulfillment_type

    facts = (order.data or {}).get("ifood") or {}
    lines = []
    if pickup_code_label(order):
        lines.append(pickup_code_label(order).replace(" · ", ": "))
    if get_fulfillment_type(order) == "delivery":
        provider = str(facts.get("delivered_by") or "").upper()
        if provider == "IFOOD":
            # Quem leva é o iFood, e quem escolhe o entregador também. Depois do
            # primeiro fato da corrida, o selo do cabeçalho diz quem é e onde está
            # (``logistics_label``); antes dele, esta linha diz que é o iFood que
            # designa, em vez de parecer que falta um passo aqui.
            if not logistics_label(order):
                lines.append("Entregador do iFood: o iFood designa perto da hora de sair")
        else:
            lines.append({"MERCHANT": "Entrega própria da loja"}.get(provider, "Responsável pela entrega não informado pelo iFood"))
    takeout = _takeout_local(order)
    if takeout is not None:
        lines.append(f"Retirada prevista: {format_local(takeout, '%d/%m/%Y às {clock}')}")
    if str(facts.get("order_timing") or "").upper() == "SCHEDULED":
        lines.append("Pedido agendado no iFood")
        raw_schedule = facts.get("schedule")
        schedule = raw_schedule if isinstance(raw_schedule, dict) else {}
        for key, label in (("preparation_start_at", "Início do preparo"), ("delivery_start_at", "Início da janela"), ("delivery_end_at", "Fim da janela")):
            value = schedule.get(key)
            try:
                dt = parse_datetime(str(value)) if value else None
            except (ValueError, TypeError):
                dt = None
            if dt is not None and timezone.is_aware(dt):
                lines.append(f"{label}: {format_local(dt, '%d/%m/%Y às {clock}')}")
        suggested = _suggested_preparation(facts)
        if suggested is not None:
            lines.append(f"Preparo sugerido pelo iFood: {format_local(suggested, '%d/%m/%Y às {clock}')}")
        reason = ifood_schedule.block_reason(order)
        if reason:
            lines.append(reason)
    return tuple(lines)


# ── O que cabe no CARD ─────────────────────────────────────────────────────────
# As funções acima montam a evidência COMPLETA, e é isso que o detalhe precisa.
# No card elas viravam doze linhas para um pedido de dois itens: o desdobramento
# por bandeira, o CEP, o responsável pela entrega e três linhas de janela. Nada
# disso ajuda a escolher qual pedido pegar — e o card do iFood ficava com o dobro
# da altura do card do PDV, quebrando a leitura em varredura da fila.


_LOGISTICS_STEPS = (
    # (fato, rótulo) do mais adiantado para o mais antigo: vale o primeiro presente.
    ("DELIVERY_DROP_CODE_VALIDATION_SUCCESS", "Entregue ao cliente"),
    ("ARRIVED_AT_DESTINATION", "Entregador chegou ao cliente"),
    ("COLLECTED", "Saiu com o entregador do iFood"),
    ("ARRIVED_AT_ORIGIN", "Entregador do iFood na loja"),
    ("DELIVERY_PICKUP_CODE_REQUESTED", "Entregador do iFood na loja"),
    ("GOING_TO_ORIGIN", "Entregador a caminho da loja"),
    ("ASSIGN_DRIVER", "Entregador do iFood designado"),
)


_TIMELINE_STEPS = {
    "ASSIGN_DRIVER": "Entregador do iFood designado",
    "GOING_TO_ORIGIN": "Entregador a caminho da loja",
    "ARRIVED_AT_ORIGIN": "Entregador do iFood na loja",
    "DELIVERY_PICKUP_CODE_REQUESTED": "Entregador do iFood na loja",
    "COLLECTED": "Saiu com o entregador do iFood",
    "ARRIVED_AT_DESTINATION": "Entregador chegou ao cliente",
    "DELIVERY_DROP_CODE_VALIDATION_SUCCESS": "Entregue ao cliente",
}
_TIMELINE_REMOTE = {
    "remote_dispatched": "Saiu para entrega no iFood",
    "remote_concluded": "Concluído no iFood",
}


def timeline_facts(order) -> list[tuple]:
    """O que o iFood contou do pedido, com hora, para a linha do tempo do Gestor.

    O andamento do entregador e o encerramento lá chegam como fatos em
    ``Order.data["ifood"]`` (não como eventos do pedido): sem isto, a linha do
    tempo parava no último gesto da loja enquanto o iFood conduzia (dono,
    14/11/2026). Devolve ``(quando, rótulo, detalhe)``; fatos sem hora ficam de
    fora, e dois passos seguidos com o mesmo rótulo viram um.
    """
    from django.utils.dateparse import parse_datetime

    if order.channel_ref != "ifood":
        return []
    facts = (order.data or {}).get("ifood") or {}
    logistics = facts.get("logistics") if isinstance(facts.get("logistics"), dict) else {}
    found = []
    for step, label in _TIMELINE_STEPS.items():
        record = logistics.get(step)
        if isinstance(record, dict):
            detail = courier_name(order) if step == "ASSIGN_DRIVER" else ""
            found.append((record.get("observed_at"), label, detail))
    for marker, label in _TIMELINE_REMOTE.items():
        record = facts.get(marker)
        if isinstance(record, dict):
            found.append((record.get("observed_at"), label, ""))
    out = []
    for raw, label, detail in found:
        try:
            when = parse_datetime(str(raw or ""))
        except (TypeError, ValueError):
            when = None
        if when is not None:
            out.append((when, label, detail))
    out.sort(key=lambda item: item[0])
    deduped = []
    for item in out:
        if deduped and deduped[-1][1] == item[1]:
            continue
        deduped.append(item)
    return deduped


def courier_name(order) -> str:
    """O nome do entregador que o iFood designou, ou vazio antes disso."""
    facts = (order.data or {}).get("ifood") or {}
    logistics = facts.get("logistics") if isinstance(facts.get("logistics"), dict) else {}
    assigned = logistics.get("ASSIGN_DRIVER") if isinstance(logistics.get("ASSIGN_DRIVER"), dict) else {}
    meta = assigned.get("metadata") if isinstance(assigned.get("metadata"), dict) else {}
    return str(meta.get("workerName") or meta.get("driverName") or "").strip()


def logistics_label(order) -> str:
    """Onde está o entregador do iFood, numa frase, pelo último fato recebido.

    Com entregador do iFood, depois do aceite quem conduz é o iFood (dono,
    12/11/2026): o Gestor mostra o andamento no lugar de pedir "Pronto".
    Vazio fora do iFood, sem entregador do iFood ou sem nenhum fato ainda.
    """
    if order.channel_ref != "ifood":
        return ""
    facts = (order.data or {}).get("ifood") or {}
    if str(facts.get("delivered_by") or "").upper() != "IFOOD":
        return ""
    if remote_answer(order) == RemoteAnswer.CANCELLED:
        return "Cancelado no iFood"
    # Aqui a pergunta é QUAL passo mostrar: o código validado diz "Entregue ao cliente", abaixo.
    if order.status in {"completed"} or facts.get("remote_concluded"):
        return "Concluído no iFood"
    logistics = facts.get("logistics") if isinstance(facts.get("logistics"), dict) else {}
    if facts.get("remote_dispatched") and not any(
        logistics.get(step) for step in ("DELIVERY_DROP_CODE_VALIDATION_SUCCESS", "ARRIVED_AT_DESTINATION")
    ):
        return "Saiu com o entregador do iFood"
    for step, label in _LOGISTICS_STEPS:
        if logistics.get(step):
            if step == "ASSIGN_DRIVER":
                name = courier_name(order)
                if name:
                    return f"{label}: {name}"
            return label
    return ""


def pickup_code_label(order) -> str:
    """O código com o nome do que ele é: na entrega, quem o diz é o ENTREGADOR.

    Na entrega pelo iFood o ``pickupCode`` é o código que o entregador informa
    para coletar a sacola; "Código de retirada" fazia parecer código do cliente.
    """
    code = pickup_code(order)
    if not code:
        return ""
    from shopman.shop.services.order_helpers import get_fulfillment_type

    if get_fulfillment_type(order) == "delivery":
        return f"Código do entregador · {code}"
    return f"Código de retirada · {code}"


def pickup_code(order) -> str:
    """O código que o cliente diz no balcão. Vai ao card com rótulo próprio.

    Sem rótulo ele competia com o número do pedido — dois números de quatro
    dígitos, e o exibido era justamente o que o iFood não usa para nomear nada.
    """
    if order.channel_ref != "ifood":
        return ""
    return str(((order.data or {}).get("ifood") or {}).get("pickup_code") or "").strip()


def _takeout_local(order):
    """Quando o cliente vem buscar o pedido IMEDIATO de retirada (``takeout_at``).

    No agendado quem diz a hora é a janela do agendamento; repetir aqui seria
    dizer duas vezes. Valor sem fuso ou malformado não vira hora na tela.
    """
    from django.utils import timezone
    from django.utils.dateparse import parse_datetime

    from shopman.shop.services.order_helpers import get_fulfillment_type

    if order.channel_ref != "ifood" or get_fulfillment_type(order) == "delivery":
        return None
    facts = (order.data or {}).get("ifood") or {}
    if str(facts.get("order_timing") or "").upper() == "SCHEDULED":
        return None
    try:
        dt = parse_datetime(str(facts.get("takeout_at") or ""))
    except (ValueError, TypeError):
        # Hora de retirada do iFood gravada e torta: o card fica sem ela.
        logger.warning("ifood.takeout_at_unreadable", exc_info=True)
        return None
    return timezone.localtime(dt) if dt is not None and timezone.is_aware(dt) else None


def schedule_label(order) -> str:
    """O agendamento em UMA linha: "Agendado · Hoje 21:09–22:09".

    No pedido imediato de retirada, a hora em que o cliente vem: "Retirada às
    19:40". Vazio no imediato sem essa hora. A data só aparece quando não é
    hoje — em pedido para hoje ela é ruído, e quem lê a fila já sabe que dia é.
    """
    if order.channel_ref != "ifood":
        return ""
    facts = (order.data or {}).get("ifood") or {}
    if str(facts.get("order_timing") or "").upper() != "SCHEDULED":
        takeout = _takeout_local(order)
        if takeout is None:
            return ""
        from django.utils import timezone

        day = "" if takeout.date() == timezone.localdate() else f" {takeout:%d/%m}"
        return f"Retirada{day} às {format_clock(takeout)}"

    from django.utils import timezone
    from django.utils.dateparse import parse_datetime

    schedule = facts.get("schedule") if isinstance(facts.get("schedule"), dict) else {}

    def _local(key):
        try:
            dt = parse_datetime(str(schedule.get(key) or ""))
        except (ValueError, TypeError):
            # Janela de entrega do iFood gravada e torta: o card fica sem ela.
            logger.warning("ifood.schedule_unreadable key=%s", key, exc_info=True)
            return None
        return timezone.localtime(dt) if dt is not None and timezone.is_aware(dt) else None

    start, end = _local("delivery_start_at"), _local("delivery_end_at")
    if start is None:
        return "Agendado"
    today = timezone.localdate()
    day = "Hoje" if start.date() == today else start.strftime("%d/%m")
    window = f"{format_clock(start)}–{format_clock(end)}" if end is not None else f"a partir de {format_clock(start)}"
    return f"Agendado · {day} {window}"


def remote_ahead_label(order) -> str:
    """O iFood já passou deste ponto — dito como instrução, não como segundo status.

    O card mostra o status LOCAL ("Em preparo"). Quando o iFood está à frente, uma
    linha só diz o que ele já sabe e o que falta fazer aqui. Sem ela, o pedido
    1416 seguia "Em preparo" um minuto depois de encerrado no iFood (21/09/2026) e
    parecia pedir trabalho que ninguém precisava mais.
    """
    if order.channel_ref != "ifood" or order.status in {"completed", "cancelled", "returned"}:
        return ""
    answer = remote_answer(order)
    if answer == RemoteAnswer.CANCELLED:
        return ""  # quem fala é o bloqueio do avanço
    if answer == RemoteAnswer.CONCLUDED:
        return "Concluído no iFood · Finalize aqui"
    facts = (order.data or {}).get("ifood") or {}
    ifood_courier = str(facts.get("delivered_by") or "").upper() == "IFOOD"
    if facts.get("remote_dispatched") and (
        order.status in {"new", "accepted"} or (order.status == "preparing" and not ifood_courier)
    ):
        # Em preparo o DSP fecha sozinho (``ifood_events._collected_by_ifood_courier``);
        # antes do preparo nada é inventado, e quem conduz é o operador.
        return "Retirado pelo entregador do iFood · Marque Pronto"
    return ""
