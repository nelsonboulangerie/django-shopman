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

O pedido que o iFood nunca encerrou (``ifood_events.went_silent``) também vira aviso.
"""

from __future__ import annotations

from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

#: Fato mais velho que isto não é aplicado sozinho: o pedido andaria agora e o
#: cliente receberia "saiu para entrega" horas depois de comer. Vira aviso, e
#: quem encerra é o operador.
APPLY_WINDOW = timedelta(hours=3)
ALERT_TYPE = "ifood_order_behind"


class Command(BaseCommand):
    help = "Aplica aos pedidos do iFood os fatos (confirmado, saiu, concluído) que ficaram esperando."

    def handle(self, *args, **options):
        from shopman.orderman.models import Order

        from shopman.shop.services import ifood_events, ifood_ingest

        pending = Order.objects.filter(channel_ref=ifood_ingest.IFOOD_CHANNEL_REF).exclude(status__in=Order.TERMINAL_STATUSES)
        moved = 0
        behind: set[str] = set()
        now = timezone.now()
        for order in pending:
            late = now - _latest_fact_at(order, default=now) > APPLY_WINDOW and not _stale_test_conclusion(order)
            if late or ifood_events.went_silent(order, now=now):
                if message := _behind_message(order, now=now):
                    behind.add(order.ref)
                    _alert_behind(order, message)
                continue
            before = order.status
            ifood_events.reconcile_remote(order)
            order.refresh_from_db()
            if _behind_message(order, now=now):
                behind.add(order.ref)  # ainda atrás: o aviso que já está aberto não fecha
            if order.status != before:
                moved += 1
                self.stdout.write(f"reconcile_ifood_orders: {order.ref} {before} → {order.status}")
        if moved:
            self.stdout.write(f"reconcile_ifood_orders: {moved} pedido(s) alcançaram o iFood")
        # Depois da reconciliação: o pedido que ela encerrou sai com o aviso fechado.
        closed = _resolve_caught_up(behind)
        if closed:
            self.stdout.write(f"reconcile_ifood_orders: {closed} aviso(s) de pedido que já não está atrasado fechado(s)")


def _resolve_caught_up(behind: set[str]) -> int:
    """Fecha o aviso do pedido que não está mais atrasado: encerrado aqui, ou andou até onde o iFood está.

    Nada o fechava (o do 3417 seguia aberto em 16/12/2026, o pedido concluído desde 19/11).
    """
    from shopman.shop.adapters import alert as alert_adapter

    refs = {ref for _pk, ref, _message in alert_adapter.open_rows(ALERT_TYPE) if ref} - behind
    return sum(alert_adapter.resolve(ALERT_TYPE, order_ref=ref, actor="sistema: pedido em dia com o iFood") for ref in refs)


def _stale_test_conclusion(order) -> bool:
    """Pedido de TESTE que o iFood concluiu fecha aqui a qualquer tempo.

    A janela existe pelo cliente que receberia "saiu para entrega" horas depois
    de comer; pedido de teste não avisa ninguém, não emite nota nem mexe em
    estoque (``is_test_order``). É assim que os presos de antes da regra saem da
    fila, no próximo ciclo depois do deploy, e de novo sem efeito se já saíram.
    """
    from shopman.shop.services.order_helpers import is_test_order

    return is_test_order(order) and bool(((order.data or {}).get("ifood") or {}).get("remote_concluded"))


def _latest_fact_at(order, *, default):
    from django.utils.dateparse import parse_datetime

    from shopman.shop.services.ifood_events import DELIVERED_STEP

    facts = (order.data or {}).get("ifood") or {}
    records = [facts.get(marker) for marker in ("remote_confirmed", "remote_dispatched", "remote_concluded")]
    records.append((facts.get("logistics") or {}).get(DELIVERED_STEP))
    seen = [parse_datetime(str((record or {}).get("observed_at") or "")) for record in records]
    seen = [moment for moment in seen if moment is not None]
    return max(seen) if seen else default


def _behind_message(order, *, now) -> str:
    """O que o iFood sabe e o pedido daqui ainda não, com o gesto; ``""`` se o pedido está em dia.

    Fato velho não é atraso: o agendado aceito de manhã para a noite tem o
    "confirmado" de horas atrás e segue no prazo. Atraso é o fato que o estado
    daqui ainda não alcançou, ou o fim que o iFood nunca avisou.
    """
    from shopman.orderman.models import Order

    from shopman.shop.services import ifood_events, operator_orders

    facts = (order.data or {}).get("ifood") or {}
    display = str(facts.get("display_id") or "").strip()
    name = f"{order.ref} (iFood #{display})" if display else order.ref
    here = f'O pedido {name} está "{order.get_status_display()}" aqui'
    in_house = order.status in (Order.Status.NEW, Order.Status.ACCEPTED, Order.Status.PREPARING, Order.Status.READY)
    if order.status in Order.TERMINAL_STATUSES:
        return ""  # encerrado, inclusive por este ciclo, não está atrás de ninguém
    if operator_orders.waits_for_courier(order):
        return ""  # "Entregador voltou" é o gesto, e o quadro já o pede
    if ifood_events.conclusion_fact(facts):
        there = "o iFood já concluiu"
    elif facts.get("remote_dispatched") and in_house:
        there = "o entregador do iFood já retirou"
    elif facts.get("remote_confirmed") and order.status == Order.Status.NEW:
        there = "o iFood já confirmou"
    elif ifood_events.went_silent(order, now=now):
        # Pedido pronto não se cancela em canal nenhum: o aviso não promete o que a tela recusa.
        way_out = "avance o pedido até o fim, no card ou no menu do pedido"
        if order.can_transition_to(Order.Status.CANCELLED):
            way_out += " se foi entregue, ou cancele se não foi"
        return (
            f"{here}, e o iFood não avisou o fim dele. Passado o dia, ele não avisa mais. "
            f"Confira no Portal do iFood o que houve e encerre aqui: {way_out}."
        )
    else:
        return ""
    return f"{here}, mas {there}. Encerre o pedido aqui para a fila bater com o iFood."


def _alert_behind(order, message: str) -> None:
    from shopman.shop.services.observability import create_operator_alert

    create_operator_alert(
        type=ALERT_TYPE,
        severity="warning",
        message=message,
        order_ref=order.ref,
        dedupe_key=f"{ALERT_TYPE}:{order.ref}",
        debounce_minutes=24 * 60,
    )
