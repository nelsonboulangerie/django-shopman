"""Courier dispatch handler — abre a corrida na Machine (Directive ``courier.dispatch``).

Enfileirado por ``courier.request_dispatch`` quando um pedido delivery fica
pronto (lifecycle ``on_ready`` com ``fulfillment.courier="auto"``), pelo
re-despacho manual do operador no gestor, ou por ``courier.request_group_dispatch``
(uma corrida, uma parada por pedido). Resultado remoto desconhecido exige
verificação; replay de aceite conhecido apenas recupera o vínculo local.
"""

from __future__ import annotations

import logging
from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from shopman.orderman.exceptions import DirectiveTerminalError
from shopman.orderman.models import Directive, Order

from shopman.shop.directives import COURIER_DISPATCH
from shopman.shop.policies.ifood_concluded import order_cancelled
from shopman.shop.services.observability import operational_event_on_commit

logger = logging.getLogger(__name__)

#: Quantas vezes a mesma chamada espera o limite da TaOn (HTTP 429) antes de
#: desistir e avisar o operador. Cada espera dura o que a TaOn pedir.
MAX_RATE_LIMIT_DEFERRALS = 5

#: Sem resultado confirmado, a tarefa espera isto (mais que o tempo limite da chamada) e
#: procura a corrida na lista da TaOn, até ``MAX_CHECKS`` vezes antes de pedir a uma pessoa. A
#: procura feita enquanto a corrida ainda pode abrir não conta: ela se repete no fim do prazo.
CHECK_DELAY_SECONDS = 20
MAX_CHECKS = 2


class CourierDispatchHandler:
    """Abre a solicitação de entrega no adapter courier e grava a corrida no pedido."""

    topic = COURIER_DISPATCH

    def handle(self, *, message: Directive, ctx: dict) -> None:
        from shopman.shop.adapters.courier_machine import CourierError, CourierRateLimited, scrub
        from shopman.shop.services import courier, delivery_services
        from shopman.shop.services.order_helpers import get_fulfillment_type
        from shopman.shop.services.remote_mutations import mutation_fingerprint

        message.refresh_from_db()
        payload = message.payload or {}
        # Uma corrida pode levar vários pedidos (``courier.request_group_dispatch``):
        # ``order_refs`` na ordem pedida; a corrida de um pedido só não tem a lista.
        refs = [str(ref) for ref in payload.get("order_refs") or [payload.get("order_ref")] if ref]
        orders = self._orders(refs)
        if not orders:
            return
        receipt = payload.get("dispatch_attempt", {})
        state = receipt.get("state")
        if state == "accepted":
            self._adopt(orders, message, receipt["courier_ref"])
            return
        if state == "checking":
            self._settle_check(orders, message)
            return
        if state == "started" and self._check_later(message):
            return
        if state in {"started", "unknown"} or (not state and message.attempts > 1):
            self._unknown(orders, message, "Tentativa anterior sem resultado confirmado.")
        if state in {"not_applied", "inert", "released"}:
            return
        if len(orders) != len(refs):
            self._give_up(orders, message, "um pedido da corrida não existe mais")
            return
        if any(get_fulfillment_type(order) != "delivery" or order.status not in courier.RIDE_ORDER_STATUSES
               or order_cancelled(order) for order in orders):
            self._give_up(orders, message, "um pedido da corrida mudou antes de o entregador ser chamado")
            return
        if not all(courier.house_dispatches(order) for order in orders):
            # Entrega do marketplace (ou de dono desconhecido): nunca abre corrida
            # paga, nem com a tarefa já na fila antes da marca chegar.
            self._give_up(orders, message, "a entrega não é da casa")
            return
        if any(courier.has_active_ride(order) for order in orders):
            return
        adapter = delivery_services.courier_backend()
        if adapter is None:
            self._set_attempt(message, "inert")
            return
        if payload.get("recheck") and self._previous_ride_found(orders, message, payload["recheck"]):
            return
        if len(orders) == 1:
            base = courier.dispatch_revision(orders[0])
            solo = courier.estimate_for_order(orders[0])
            if solo is not None:
                courier.store_estimate(orders[0], solo, expected_revision=base)
        else:
            # A cotação da ROTA inteira, no principal (o primeiro da corrida): é ela que a
            # tela mostra como custo, nunca a cotação sozinha que o pedido tinha (J13).
            from shopman.shop.services.operator_orders import OrderStateConflict

            ride_estimate = courier.estimate_for_ride(orders)
            if ride_estimate is not None:
                try:
                    courier.store_estimate(orders[0], ride_estimate,
                                           expected_revision=courier.dispatch_revision(orders[0]))
                except OrderStateConflict:
                    # A cotação é informativa: o pedido mudou no meio, a corrida sai igual.
                    logger.warning("courier.ride_estimate_not_stored order=%s", orders[0].ref)
        try:
            body = courier.build_machine_payload(*orders)
        except ValueError as exc:
            self._give_up(orders, message, str(exc), keep_single_custody=True)
            raise DirectiveTerminalError(str(exc)) from exc

        # Claim the exact attempt locally, then release all locks before I/O.
        with transaction.atomic():
            orders = list(Order.objects.select_for_update().filter(pk__in=[o.pk for o in orders]).order_by("pk"))
            orders = sorted(orders, key=lambda order: refs.index(order.ref))
            message = Directive.objects.select_for_update().get(pk=message.pk)
            current = (message.payload or {}).get("dispatch_attempt", {})
            if current.get("state") == "deferred":
                # A TaOn limitou as chamadas na tentativa anterior e NADA foi
                # aberto lá: esta é a mesma chamada, de novo, do zero.
                current = {}
            if current.get("state") == "accepted":
                self._adopt(orders, message, current["courier_ref"])
                return
            if current.get("state") in {"not_applied", "inert", "released"}:
                return
            other = next((task for task in (courier.unresolved_dispatch(order, exclude_pk=message.pk)
                                            for order in orders) if task is not None), None)
            if other is not None and not current:
                self._set_attempt(message, "not_applied", blocked_by=other.pk)
                blocked_elsewhere = True
            else:
                blocked_elsewhere = False
            blocked = bool(current) or other is not None
            if not blocked:
                if any(order.status not in courier.RIDE_ORDER_STATUSES or courier.has_active_ride(order)
                       or order_cancelled(order) for order in orders):
                    self._give_up(orders, message, "um pedido da corrida mudou antes de o entregador ser chamado")
                    return
                # Use the freshly locked orders, never the pre-estimate snapshot.
                body = courier.build_machine_payload(*orders)
                # A observação que vai à TaOn fica no recibo: a corrida aberta
                # guarda a cobrança que o entregador leva (``courier.charge_outdated``).
                notes = {order.ref: courier.ride_note(body, order.ref) for order in orders}
                stops = [str(stop.get("id_externo") or "") for stop in body.get("paradas") or []]
                self._set_attempt(message, "started", fingerprint=mutation_fingerprint(body), started_at=timezone.now().isoformat(),
                    note=notes[orders[0].ref], notes=notes, stops=stops)
        if blocked_elsewhere:
            raise DirectiveTerminalError("Outro despacho exige verificação; esta tarefa não chamou a central.")
        if blocked:
            self._unknown(orders, message, "Outro processo ou tentativa já iniciou este despacho.")

        if not self._still_mine(message):
            return
        try:
            result = adapter.dispatch(body)
        except CourierRateLimited as exc:
            self._keep_answer(message, exc)
            if self._defer_rate_limited(message, exc.retry_after):
                return
            self._give_up(orders, message, str(exc), keep_single_custody=True)
            raise DirectiveTerminalError(str(exc)) from exc
        except CourierError as exc:
            self._keep_answer(message, exc)
            if exc.outcome_unknown:
                if self._check_later(message):
                    return
                self._unknown(orders, message, str(exc))
            reasons = exc.answer.reasons if exc.answer is not None else ()
            refusal = courier.not_opened_message(orders[0], reasons) if reasons else ""
            self._give_up(orders, message, refusal or str(exc), keep_single_custody=True, complete=bool(refusal))
            raise DirectiveTerminalError(refusal or str(exc)) from exc
        except Exception as exc:
            logger.warning("courier.dispatch_unknown orders=%s directive=%s", ",".join(refs), message.pk, exc_info=True)
            self._unknown(orders, message, scrub(str(exc), body))
        if result.inert:
            self._set_attempt(message, "inert")
            return
        if not result.courier_ref:
            self._unknown(orders, message, "A central não devolveu a referência da solicitação.")
        # Persist acceptance before local adoption. If adoption fails, retry only
        # links this known ride; it never creates another remote solicitation.
        self._set_attempt(message, "accepted", courier_ref=result.courier_ref)
        self._adopt(orders, message, result.courier_ref)

    def _check_later(self, message) -> bool:
        """A MESMA tarefa volta à fila para procurar a corrida; ``False`` quando quem confere é uma pessoa."""
        from shopman.shop.services import delivery_services

        checks = int(((message.payload or {}).get("dispatch_attempt") or {}).get("checks") or 0) + 1
        if checks > MAX_CHECKS or not hasattr(delivery_services.courier_backend(), "find_rides"):
            return False
        return self._requeue(message, CHECK_DELAY_SECONDS, state="checking", checks=checks)

    @staticmethod
    def _find_rides(orders, message, since) -> tuple[list[str], bool]:
        """As corridas destes pedidos na lista da TaOn, fora as que eles já conhecem."""
        from shopman.shop.services import courier, delivery_services

        receipt = (message.payload or {}).get("dispatch_attempt") or {}
        refs = [str(ref) for ref in receipt.get("stops") or []] or [order.ref for order in orders]
        blocks = [courier.get_block(order) for order in orders]
        known = {str(ride.get("ride_ref") or "") for block in blocks for ride in (block, *(block.get("attempts") or []))}
        since = parse_datetime(str(since or "")) or message.created_at
        return delivery_services.courier_backend().find_rides(refs, since=since, exclude=known)

    def _previous_ride_found(self, orders, message, recheck) -> bool:
        """Antes de abrir outra corrida paga, procura a da chamada que ficou em dúvida (``recheck``).

        Achou: vincula e não abre outra. Sem prova de que ela não existe, só abre se
        uma pessoa já conferiu (``confirmed``); senão, pede a conferência.
        """
        rides, complete = self._find_rides(orders, message, recheck.get("since"))
        logger.warning("courier.dispatch_rechecked directive=%s rides=%s complete=%s", message.pk, rides, complete)
        if len(rides) == 1 and rides[0]:
            self._set_attempt(message, "accepted", courier_ref=rides[0])
            self._adopt(orders, message, rides[0])
            return True
        if rides or not (complete or recheck.get("confirmed")):
            self._unknown(orders, message, f"Corridas deste pedido achadas na lista: {len(rides)}.")
        return False

    def _settle_check(self, orders, message) -> None:
        """Procura a corrida na lista da TaOn: achou, vincula; não há, libera; não leu, pede a conferência."""
        from shopman.shop.services import courier

        started_at = ((message.payload or {}).get("dispatch_attempt") or {}).get("started_at")
        rides, complete = self._find_rides(orders, message, started_at)
        logger.warning("courier.dispatch_checked directive=%s rides=%s complete=%s", message.pk, rides, complete)
        message.refresh_from_db()
        if ((message.payload or {}).get("dispatch_attempt") or {}).get("state") != "checking":
            return  # alguém liberou a chamada enquanto a lista era lida
        if len(rides) == 1 and rides[0]:
            self._set_attempt(message, "accepted", courier_ref=rides[0])
            self._adopt(orders, message, rides[0])
            return
        if wait := courier.call_in_flight_seconds(message.payload["dispatch_attempt"]):
            # A corrida ainda pode abrir: não estar na lista agora não prova nada.
            self._requeue(message, wait, state="checking")
            return
        if complete and not rides:
            explanation = f"A {courier.service_name(orders[0])} não confirmou a corrida, e ela não está na lista. Chame de novo."
            self._give_up(orders, message, explanation, keep_single_custody=True, complete=True)
            raise DirectiveTerminalError(explanation)
        if not rides and self._check_later(message):
            return
        self._unknown(orders, message, f"Corridas deste pedido achadas na lista: {len(rides)}.")

    def _still_mine(self, message) -> bool:
        """Logo antes da chamada paga: esta tentativa ainda é desta tarefa e ainda está no prazo de sair?

        "Chamar de novo" pode ter liberado a tentativa enquanto o worker estava
        parado. E a chamada que sairia tarde volta à fila sem sair: é esse prazo
        que deixa a tela saber quando nada mais pode estar no ar
        (``courier.call_in_flight_seconds``).
        """
        from shopman.shop.services import courier

        started_at = ((message.payload or {}).get("dispatch_attempt") or {}).get("started_at")
        with transaction.atomic():
            message.payload = Directive.objects.select_for_update().get(pk=message.pk).payload
            receipt = (message.payload or {}).get("dispatch_attempt") or {}
            if receipt.get("state") != "started" or receipt.get("started_at") != started_at:
                logger.warning("courier.dispatch_not_mine directive=%s state=%s", message.pk, receipt.get("state"))
                return False
            late = (timezone.now() - parse_datetime(started_at)).total_seconds()
            if late <= courier.CALL_STARTS_WITHIN_SECONDS:
                return True
            logger.warning("courier.dispatch_too_late directive=%s late=%s", message.pk, late)
            self._requeue(message, 0)
            return False

    def _requeue(self, message, seconds: int, *, state: str = "deferred", **receipt) -> bool:
        """A MESMA tarefa volta à fila (``deferred``: nada foi aberto na TaOn). ``False`` se a tentativa já não é dela."""
        if not self._set_attempt(message, state, **receipt):
            return False
        message.status = Directive.Status.QUEUED
        message.available_at = timezone.now() + timedelta(seconds=seconds)
        message.save(update_fields=["status", "available_at", "updated_at"])
        return True

    def _defer_rate_limited(self, message, retry_after: int) -> bool:
        """HTTP 429: a TaOn não abriu nada. Devolve a tarefa à fila pelo prazo que ela pediu.

        O recibo sai de ``started`` para ``deferred`` (a chamada não foi
        aplicada, então repetir não arrisca corrida em dobro) e a mesma tarefa
        tenta de novo; o operador não vê falha nem precisa tocar em nada.
        ``False`` quando já esperou vezes demais: aí é falha de verdade.
        """
        deferrals = int(((message.payload or {}).get("dispatch_attempt") or {}).get("deferrals") or 0) + 1
        if deferrals > MAX_RATE_LIMIT_DEFERRALS:
            return False
        self._requeue(message, retry_after, deferrals=deferrals)
        logger.warning("courier.dispatch_rate_limited directive=%s retry_after=%s deferrals=%s",
                       message.pk, retry_after, deferrals)
        return True

    @staticmethod
    def _orders(refs: list[str]) -> list:
        """Os pedidos da tarefa, na ordem da tarefa (os que ainda existem)."""
        by_ref = {order.ref: order for order in Order.objects.filter(ref__in=refs)}
        return [by_ref[ref] for ref in refs if ref in by_ref]

    def _give_up(self, orders, message, explanation: str, *, keep_single_custody: bool = False,
                 complete: bool = False) -> None:
        """A tarefa desiste sem abrir corrida: o troco e a maquininha voltam, e o operador sabe.

        Sem isto a custódia registrada na chamada ficava "fora" sem corrida
        nenhuma (troco faltando na gaveta, maquininha presa), e a tela calada.
        O pedido cancelado já devolveu a dele no cancelamento e não recebe aviso.
        ``keep_single_custody``: a falha da TaOn numa corrida de um pedido só
        mantém a custódia para o "Chamar entregador" de novo (a mesma saída); na
        corrida com várias paradas ela volta, porque a próxima chamada pode
        separar os pedidos. ``complete``: a explicação já diz o que fazer.
        """
        from shopman.shop.services import courier

        if not self._set_attempt(message, "not_applied"):
            return
        live = [order for order in orders if order.status in courier.RIDE_ORDER_STATUSES]
        if not (keep_single_custody and len(orders) == 1):
            for order in live:
                courier._return_custody(order, actor="courier.dispatch", reason="dispatch_not_applied")
        callable_again = [order for order in live if not order_cancelled(order)]
        self._record_terminal_failure(callable_again, explanation, alert="{message}" if complete else "")

    @classmethod
    def _keep_answer(cls, message, exc) -> None:
        """A resposta que não abriu a corrida fica no recibo e no log, já limpa pelo adapter."""
        trace = exc.answer.trace if exc.answer is not None else ""
        logger.warning("courier.dispatch_not_confirmed directive=%s unknown=%s response=%s",
                       message.pk, exc.outcome_unknown, trace or "sem resposta")
        cls._set_attempt(message, "started", provider_response=trace)

    @staticmethod
    def _set_attempt(message, state, **values) -> bool:
        """Grava o estado da tentativa. ``False``: ela foi liberada por uma pessoa, e só um aceite ainda se escreve."""
        with transaction.atomic():
            locked = Directive.objects.select_for_update().get(pk=message.pk)
            payload = dict(locked.payload or {})
            receipt = dict(payload.get("dispatch_attempt") or {})
            if receipt.get("state") == "released" and state != "accepted":
                message.payload = payload
                return False
            if state in ("started", "accepted"):
                receipt.pop("provider_response", None)  # a resposta velha não explica a chamada nova nem a que abriu
            receipt.update(state=state, updated_at=timezone.now().isoformat(), **values)
            payload["dispatch_attempt"] = receipt
            locked.payload = payload
            locked.save(update_fields=["payload", "updated_at"])
            message.payload = payload
            operational_event_on_commit("operator.effect.state", directive_id=locked.pk, effect=locked.topic,
                resource_ref=payload.get("order_ref"), worker_attempt=locked.attempts, state=state,
                external_ref=receipt.get("courier_ref"), started_at=receipt.get("started_at"), recorded_at=receipt["updated_at"],
                unknown_reason="acceptance_unconfirmed" if state == "unknown" else "")
            return True

    def _unknown(self, orders, message, detail):
        explanation = "Despacho sem resultado confirmado. Confira na central antes de abrir outra corrida. " + detail
        if self._set_attempt(message, "unknown"):
            self._record_terminal_failure(orders, explanation, alert=(
                "Não sabemos se a corrida abriu. Procure o pedido na lista de corridas da {service}: "
                "se ela estiver lá, o entregador já vem."))
        raise DirectiveTerminalError(explanation)

    def _adopt(self, orders, message, courier_ref):
        """Grava a corrida aberta em cada pedido dela; só o primeiro agenda a leitura.

        O pedido que já tem outra corrida aberta fica com ela, e esta vai para o
        histórico dele: são duas corridas pagas, e só uma pessoa cancela a que sobrou.
        """
        from shopman.shop.services import courier, delivery_services

        receipt = (message.payload or {}).get("dispatch_attempt") or {}
        notes = receipt.get("notes") if isinstance(receipt.get("notes"), dict) else {}
        # A ordem das paradas que foi à TaOn (recibo); sem ela, a da tarefa.
        stops = [str(ref) for ref in receipt.get("stops") or [] if ref] or [order.ref for order in orders]
        actor = str((message.payload or {}).get("actor") or "courier.dispatch")
        service_ref = delivery_services.new_ride_service_ref()
        doubled = []
        with transaction.atomic():
            locked = list(Order.objects.select_for_update().filter(pk__in=[o.pk for o in orders]).order_by("pk"))
            for order in locked:
                block = dict(courier.get_block(order))
                known = {block.get("ride_ref"), *[attempt.get("ride_ref") for attempt in block.get("attempts", [])]}
                if courier_ref in known:
                    continue
                if courier.has_active_ride(order):
                    doubled.append(order)
                    block["attempts"] = [*(block.get("attempts") or []), {
                        "ride_ref": courier_ref, "status": "D", "requested_at": str(receipt.get("started_at") or ""),
                        **({"service": service_ref} if service_ref else {}), **({"ride_orders": stops} if len(stops) > 1 else {})}]
                    courier._save_block(order, block, emit={"kind": "second_ride"})
                    continue
                opened_at = timezone.now().isoformat()
                block.update(provider="machine", ride_ref=courier_ref, status="D", status_at={"D": opened_at},
                    requested_at=opened_at, last_event_at=opened_at, last_source="dispatch")
                if service_ref:
                    block["service"] = service_ref
                if len(stops) > 1:
                    block["ride_orders"] = stops
                else:
                    block.pop("ride_orders", None)
                note = str(notes.get(order.ref) or (receipt.get("note") if len(locked) == 1 else "") or "")
                if note:
                    block["door_charge_note"] = note
                else:
                    block.pop("door_charge_note", None)
                block.pop("error", None)
                courier._save_block(order, block, emit={"kind": "dispatched", "status": "D"})
                order.emit_event(event_type="courier_ride_opened", actor=actor,
                                 payload={"ride_ref": courier_ref, **({"ride_orders": stops} if len(stops) > 1 else {})})
            locked = [order for order in locked if order not in doubled]
            if locked:
                # A leitura é da corrida, não do pedido: uma batida só, que aplica a
                # todos. Sempre agendada: sem polling (só webhook) ela é lenta, mas
                # existe (``courier.sync_interval``).
                seconds = courier.sync_interval(courier.get_block(locked[0]))
                courier.schedule_sync(locked[0], delay_seconds=min(seconds, courier.FIRST_SYNC_SECONDS))
        for order in doubled:
            self._alert_second_ride(order, courier_ref)
        self._settle_orders_that_left(locked, courier_ref)

    @staticmethod
    def _alert_second_ride(order, courier_ref) -> None:
        from shopman.shop.adapters import alert as alert_adapter
        from shopman.shop.services import courier
        from shopman.shop.services.operator_orders import short_ref

        service, kept = courier.service_name(order), courier.get_block(order).get("ride_ref")
        logger.error("courier.second_ride order=%s kept=%s extra=%s", order.ref, kept, courier_ref)
        try:
            alert_adapter.create(
                "integration_failed", "critical",
                f"O pedido {short_ref(order.ref)} ficou com duas corridas abertas na {service}. A {kept} é a que está no pedido. "
                f"Cancele a {courier_ref} no painel da {service}: ela também pode ser cobrada.", order_ref=order.ref)
        except Exception:
            logger.warning("courier.alert_failed order=%s", order.ref, exc_info=True)

    def _settle_orders_that_left(self, orders, courier_ref) -> None:
        """A corrida abriu na central enquanto um pedido dela saía da espera.

        O vínculo fica gravado (é o fato: a corrida existe e é desta chamada),
        mas a corrida não pode seguir aberta e paga para um pedido cancelado:

        - nenhum pedido vivo: a corrida inteira é cancelada na central, uma vez
          (``courier.cancel_ride``, dedupe por corrida), e o aviso diz o que foi feito;
        - corrida com pedidos vivos e um cancelado: cada cancelado segue o
          caminho de sempre (``courier.on_order_cancelled``: devolve o troco
          dele e avisa para tirar a parada, sem derrubar a corrida dos outros);
        - pedido que mudou sem ser cancelado (entregue por outro caminho): o
          aviso de conferência de antes.
        """
        from shopman.shop.adapters import alert as alert_adapter
        from shopman.shop.adapters.courier_machine import CANCEL_INTENT_ORDER_CANCELLED
        from shopman.shop.services import courier
        from shopman.shop.services.operator_orders import OrderStateConflict, short_ref

        cancelled = [order for order in orders if order_cancelled(order)]
        alive = [order for order in orders if not order_cancelled(order)]
        for order in alive:
            if order.status not in courier.RIDE_ORDER_STATUSES:
                self._record_terminal_failure([order], "A central aceitou a corrida enquanto o pedido mudou. Confira a corrida vinculada antes de agir.")
        if not cancelled:
            return
        if alive:
            for order in cancelled:
                courier.on_order_cancelled(order)
            return
        lead = cancelled[0]
        if courier.get_block(lead).get("ride_ref") != courier_ref:
            return
        codes = [short_ref(order.ref) for order in cancelled]
        subject = (f"O pedido {codes[0]} foi cancelado" if len(codes) == 1
                   else f"Os pedidos {', '.join(codes[:-1])} e {codes[-1]} foram cancelados")
        # O nome do serviço da corrida, como o cadastro diz (#3139).
        service = courier.service_name(lead)
        opening = f"enquanto a {service} abria a corrida"
        try:
            courier.cancel_ride(lead, actor="courier.dispatch", intent=CANCEL_INTENT_ORDER_CANCELLED)
            severity = "warning"
            message = f"{subject} {opening}. Pedimos à {service} o cancelamento da corrida."
        except OrderStateConflict:  # silêncio-deliberado: o cancelamento desta corrida já está pedido, o worker cuida dele
            return
        except ValueError:
            severity = "critical"
            message = f"{subject} {opening}. Cancele a corrida pela central da {service}."
        try:
            if not alert_adapter.recent_exists("integration_failed", None, order_ref=lead.ref,
                                               message_contains=opening):
                alert_adapter.create("integration_failed", severity, message, order_ref=lead.ref)
        except Exception:
            logger.warning("courier.alert_failed order=%s", lead.ref, exc_info=True)

    @staticmethod
    def _record_terminal_failure(orders, message: str, *, alert: str = "") -> None:
        for order in orders:
            CourierDispatchHandler._record_order_failure(order, message, alert=alert)

    @staticmethod
    @transaction.atomic
    def _record_order_failure(order, message: str, *, alert: str = "") -> None:
        """``alert``: a frase do aviso quando ela difere de "não abriu, chame de novo"."""
        from django.utils import timezone

        from shopman.shop.adapters import alert as alert_adapter
        from shopman.shop.services import courier

        order = Order.objects.select_for_update().get(pk=order.pk)
        block = dict(courier.get_block(order))
        block["error"] = {"message": message[:500], "at": timezone.now().isoformat()}
        courier._save_block(order, block, emit={"kind": "dispatch_failed"})
        try:
            alert_adapter.create(
                "courier_dispatch_failed",
                "critical",
                f"Pedido {order.ref}: " + alert.format(message=message[:500], service=courier.service_name(order))
                if alert else
                f"A corrida do pedido {order.ref} não abriu na central ({message[:200]}). "
                "Abra o pedido e chame o entregador de novo.",
                order_ref=order.ref,
            )
        except Exception:
            logger.warning("courier.alert_failed order=%s", order.ref, exc_info=True)


__all__ = ["CourierDispatchHandler"]
