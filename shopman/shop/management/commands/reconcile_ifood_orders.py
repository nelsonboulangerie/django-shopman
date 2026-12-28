"""Aplica aos pedidos do iFood os fatos que já chegaram e ficaram esperando.

CFM, DSP e CON do iFood são gravados no pedido (``order.data["ifood"]``) mesmo
quando o pedido local ainda não chegou ao ponto; a aplicação acontecia só na
próxima transição local. Pedido em que ninguém mais mexe ficava parado para
sempre: o 3417 (12/11/2026) seguia "Em preparo" no Gestor quatro dias depois de
o iFood avisar que ele saiu e foi concluído.

Pedido de teste concluído no iFood fecha mesmo fora da janela (ver
``_stale_test_conclusion``). Roda no maintenance-worker. A regra é a mesma de sempre
(``ifood_events.reconcile_remote``): nunca inventa preparo, nunca pula a custódia
do entregador; só aplica o que os fatos já autorizam.

O dia que passou sem o fim vira fato aqui (``ifood_events.note_silence``). Um aviso aberto
por pedido atrasado, e só por ele: ``_behind_message`` abre, corrige o texto e fecha.
"""

from __future__ import annotations

from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone
from django.utils.dateparse import parse_datetime

#: Fato mais velho que isto não é aplicado sozinho: o pedido andaria agora e o
#: cliente receberia "saiu para entrega" horas depois de comer. Vira aviso, e
#: quem encerra é o operador.
APPLY_WINDOW = timedelta(hours=3)
ALERT_TYPE = "ifood_order_behind"


class Command(BaseCommand):
    help = "Aplica aos pedidos do iFood os fatos (confirmado, saiu, concluído) que ficaram esperando."

    def handle(self, *args, **options):
        from shopman.orderman.models import Order

        from shopman.shop.adapters import alert as alert_adapter
        from shopman.shop.services import ifood_events, ifood_ingest

        pending = Order.objects.filter(channel_ref=ifood_ingest.IFOOD_CHANNEL_REF).exclude(status__in=Order.TERMINAL_STATUSES)
        moved = 0
        now = timezone.now()
        caught_up = {ref: (pk, message) for pk, ref, message in alert_adapter.open_rows(ALERT_TYPE) if ref}
        for order in pending:
            ifood_events.note_silence(order, now=now)
            before = order.status
            if now - _latest_fact_at(order, default=now) <= APPLY_WINDOW or _stale_test_conclusion(order):
                ifood_events.reconcile_remote(order)
                order.refresh_from_db()
            if order.status != before:
                moved += 1
                self.stdout.write(f"reconcile_ifood_orders: {order.ref} {before} → {order.status}")
            if message := _behind_message(order, now=now):
                _keep_open(order, message, caught_up.pop(order.ref, None))
        if moved:
            self.stdout.write(f"reconcile_ifood_orders: {moved} pedido(s) alcançaram o iFood")
        # O que sobrou não está mais atrasado: encerrado aqui, inclusive por este ciclo, ou em dia.
        closed = sum(alert_adapter.resolve(ALERT_TYPE, order_ref=ref, actor="sistema: pedido em dia com o iFood") for ref in caught_up)
        if closed:
            self.stdout.write(f"reconcile_ifood_orders: {closed} aviso(s) de pedido que já não está atrasado fechado(s)")


def _stale_test_conclusion(order) -> bool:
    """Pedido de TESTE que o iFood concluiu fecha aqui a qualquer tempo.

    A janela existe pelo cliente que receberia "saiu para entrega" horas depois
    de comer; pedido de teste não avisa ninguém, não emite nota nem mexe em
    estoque (``is_test_order``). É assim que os presos de antes da regra saem da
    fila, no próximo ciclo depois do deploy, e de novo sem efeito se já saíram.
    """
    from shopman.shop.services.order_helpers import is_test_order

    return is_test_order(order) and bool(((order.data or {}).get("ifood") or {}).get("remote_concluded"))


def _seen_at(record):
    return parse_datetime(str((record or {}).get("observed_at") or ""))


def _latest_fact_at(order, *, default):
    from shopman.shop.services.ifood_events import DELIVERED_STEP

    facts = (order.data or {}).get("ifood") or {}
    records = [facts.get(marker) for marker in ("remote_confirmed", "remote_dispatched", "remote_concluded")]
    records.append((facts.get("logistics") or {}).get(DELIVERED_STEP))
    return max((moment for record in records if (moment := _seen_at(record)) is not None), default=default)


def _behind_message(order, *, now) -> str:
    """O pedido está atrás do iFood? O motivo e o gesto que o resolve; ``""`` se está em dia.

    Fato velho não é atraso (o agendado aceito de manhã para a noite segue no prazo). Atraso
    é o fato mais antigo que o pedido daqui não alcançou em ``APPLY_WINDOW``, ou o fim que não veio.
    O cancelado lá que não coube aqui tem o aviso próprio, e o de ensaio não tem nenhum:
    outro ciclo o fecharia, e os dois ficariam abrindo e fechando para sempre (#5175).
    """
    from shopman.shop.handlers.alert_resolution import rehearsal_order_end
    from shopman.shop.services import ifood_events

    end, status = ifood_events.known_end(order), order.Status
    if order.status in order.TERMINAL_STATUSES or end == "cancelled" or rehearsal_order_end(order):
        return ""
    facts = (order.data or {}).get("ifood") or {}
    ahead = []  # (o que o iFood já sabe, desde quando, até onde o pedido daqui precisa andar)
    if end == "concluded":
        record = facts.get("remote_concluded") or facts["logistics"][ifood_events.DELIVERED_STEP]
        ahead.append(("o iFood já concluiu", _seen_at(record), "avance o pedido até concluir"))
    if facts.get("remote_dispatched") and order.status in (status.NEW, status.ACCEPTED, status.PREPARING, status.READY):
        ahead.append(("o entregador do iFood já retirou", _seen_at(facts["remote_dispatched"]), "avance o pedido até a saída"))
    if facts.get("remote_confirmed") and order.status == status.NEW:
        ahead.append(("o iFood já confirmou", _seen_at(facts["remote_confirmed"]), ""))
    display = str(facts.get("display_id") or "").strip()
    name = f"{order.ref} (iFood #{display})" if display else order.ref
    here = f'O pedido {name} está "{order.get_status_display()}" aqui'
    if any(since is None or now - since > APPLY_WINDOW for _there, since, _forward in ahead):
        there, _since, forward = ahead[0]
        return f"{here}, mas {there}. {_way_out(order, forward, may_cancel=False)}"
    if end != "silent":
        return ""
    return (
        f"{here}, e o iFood não avisou o fim dele. Passado o dia, ele não avisa mais. Confira no Portal do iFood "
        f"o que houve. {_way_out(order, 'avance o pedido até concluir', may_cancel=True)}"
    )


def _way_out(order, forward: str, *, may_cancel: bool) -> str:
    """O gesto que encerra, pela mesma regra que a tela usa para aceitar ou recusar cada botão."""
    from shopman.shop.services import operator_orders
    from shopman.shop.services.cancellation import operator_cancel_policy

    if order.status == order.Status.NEW:
        blocked = operator_orders.confirmation_block_reason(order)
        forward = "aceite o pedido" + (f" e {forward}" if forward else "")
    else:
        block = operator_orders.gestor_advance_block(order)
        blocked = operator_orders.advance_block_message(block, order)
    cancels = may_cancel and operator_cancel_policy(order).allowed
    if blocked:
        return blocked + (" Se ele não foi entregue, cancele o pedido aqui." if cancels else "")
    return f"Para a fila bater com o iFood, {forward}" + (" se ele foi entregue, ou cancele se não foi." if cancels else ".")


def _keep_open(order, message: str, opened: tuple[int, str] | None) -> None:
    """Um aviso por pedido, com o texto de agora: o gesto muda quando o pedido anda."""
    from shopman.shop.adapters import alert as alert_adapter
    from shopman.shop.services.observability import create_operator_alert

    if opened is None:
        create_operator_alert(type=ALERT_TYPE, severity="warning", message=message, order_ref=order.ref, stamp_dedupe=False)
    elif opened[1] != message:
        alert_adapter.revise(opened[0], message=message)
