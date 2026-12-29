"""Os efeitos da Concierge como sítio do executor do framework (N6; a sacola, #3198).

O executor (``shopman/shop/conversational/commerce_execute.py``) abre a transação, chama
``lock``, entrega o estado à ``EffectGuard`` e só então chama ``apply``. Este sítio não
inventa efeito nenhum: chama os executores que já existem, com as conferências deles.

| Ação do framework | Efeito que já existe | Alvo |
|---|---|---|
| ``change_cart`` | ``tools.set_item`` (quantidade absoluta; zero tira) | a sacola (``session_key``) |
| ``set_fulfillment`` | ``tools.set_fulfillment`` e a grade de horários (retirada); o dia pela régua do checkout | a sacola |
| ``set_delivery_address`` | ``tools.set_fulfillment`` (entrega), com o texto ORIGINAL lido pela referência da fala | a sacola |
| ``set_payment`` | a escrita da forma que a revisão da casa faz (``review_order``), só as formas do canal sem dinheiro | a sacola |
| ``commit_order`` | ``tools.place_order`` (revisão ``quote_token``, confirmação posterior, ``run_idempotent_mutation``) | a sacola (``session_key``) |
| ``grant_discount`` | ``discount.handle_request`` → ``discount._grant`` | a sacola |
| ``cancel_order`` | ``cancellation._execute`` | o pedido do cliente |
| ``amend_order`` | ``order_addition.apply`` | o pedido do cliente |

``lock`` reusa o ponto do N2 (#2625): ``effect_authority.lock_turn_authority`` trava a linha
da conversa, a mesma que ``service.mark_handoff`` trava antes de subir o ``turn_fence``, e
reconfere a posse. A época de posse que a guarda confere é esse ``turn_fence``. A sacola é
travada também, e a versão dela é a ``Session.rev``; pedido não tem versão no Orderman, e o
efeito reconfere o estado dele (``self_cancellable``, a cotação nova do acréscimo).

A sacola ainda não existe no primeiro pedido pelo motor: o alvo é a sacola NOVA da conversa
(``ports.new_cart_ref``), e ela nasce no efeito (``set_item``, ``_ensure_session``), nunca na leitura.

O sítio é do turno: nasce com o ``ToolContext`` da conversa reivindicada. Ligá-lo no turno
da Nice é o N9.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from conversational_commerce.contracts import ActionCommand
from conversational_commerce.contracts.errors import ErrorCode
from conversational_commerce.ports import PortError, TrustedContext

from shopman.shop.conversational.commerce_execute import TERMS_REF, Done, Reading

from .ports import new_cart_ref
from .tools import ToolContext

ACTIONS = ("change_cart", "set_fulfillment", "set_delivery_address", "set_payment", "commit_order",
           "grant_discount", "cancel_order", "amend_order", "repay_order", "repeat_order", "send_link",
           "bring_cart")
#: A passagem entre a conversa e o site (OC-18): o alvo é a sacola da conversa, que o efeito lê e o serviço de
#: passagem (``session_transfer``) confere; nenhuma versão a travar aqui (a revisão é do serviço).
PASSAGE_ACTIONS = frozenset({"send_link", "bring_cart"})
#: A recusa da passagem no vocabulário do framework.
BRING_REFUSALS = {
    "not_authorized": ErrorCode.IDENTITY_INSUFFICIENT,
    "source_changed": ErrorCode.REVISION_CONFLICT,
    "nothing_available": ErrorCode.FACT_UNAVAILABLE,
    "no_cart": ErrorCode.FACT_UNAVAILABLE,
    "transfer_disabled": ErrorCode.CAPABILITY_MISSING,
}
CART_ACTIONS = frozenset({"change_cart", "set_fulfillment", "set_delivery_address", "set_payment", "commit_order",
                          "grant_discount", "repeat_order"})
#: As ações que podem cair na sacola nova da conversa (as outras pedem sacola com item).
NEW_CART_ACTIONS = frozenset({"change_cart", "set_fulfillment", "set_payment", "repeat_order"})
#: As ações cujo alvo é o próprio sujeito da conversa: o domínio escolhe o pedido dele (pagar de novo, OC-12).
SUBJECT_ACTIONS = frozenset({"repay_order"})
#: O desfecho do ``tools.repay_order`` (OC-12) no vocabulário do movimento ``repay_order`` do framework.
REPAY_OUTCOMES = {
    "ready": "unchanged", "retried": "retried", "switched_to_pix": "switched", "refused": "switch_refused",
    "payment_expired_cancelled": "expired_cancelled", "payment_expired": "expired", "order_cancelled": "cancelled",
    "already_paid": "already_paid", "card_authorized": "authorized", "not_awaiting_payment": "not_awaiting_payment",
    "method_not_accepted": "method_not_accepted", "pix_to_card": "switch_refused", "card_to_pix": "switch_refused",
    "card_to_pix_after_decline": "switch_needs_decline",
}
#: Com o Pix, o prazo vencido avisa que o código antigo não se paga (o aviso da página).
OLD_CODE_OUTCOMES = frozenset({"expired", "expired_cancelled"})
#: O uso único da concessão do motor no registro (ADR-050, emenda de 24/11): a chave é a concessão.
ENGINE_GRANT_SCOPE = "concierge.engine_grant"
#: O que o comando ``set_fulfillment`` aceita: só o que o cliente disse.
FULFILLMENT_FIELDS = frozenset({"date", "mode", "time"})
_CLOCK = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")

#: O código de recusa do ``place_order`` no vocabulário do framework.
ORDER_REFUSALS = {
    "identity_required": ErrorCode.IDENTITY_INSUFFICIENT,
    "invalid_input": ErrorCode.INVALID_CONTENT,
    "invalid_payment_method": ErrorCode.INVALID_CONTENT,
    "quote_stale": ErrorCode.TERMS_CHANGED,
    "revision_conflict": ErrorCode.REVISION_CONFLICT,
    "confirmation_required": ErrorCode.CONFIRMATION_REQUIRED,
    # A concessão do motor já usada num registro (ADR-050, emenda de 24/11): vale uma vez só.
    "confirmation_used": ErrorCode.AUTHORITY_REVOKED,
    "intent_conflict": ErrorCode.IDEMPOTENCY_CONFLICT,
    "in_progress": ErrorCode.EFFECT_PENDING,
    "no_cart": ErrorCode.FACT_UNAVAILABLE,
    "authority_unavailable": ErrorCode.AUTHORITY_REVOKED,
}
DISCOUNT_REFUSALS = {"no_cart": ErrorCode.FACT_UNAVAILABLE}
#: O código de recusa do ``set_item``. O resto (estoque, escolha que se faz pela loja) é o
#: produto indisponível agora: fato, não erro de quem pediu.
#: A recusa do ``set_fulfillment`` da casa. O resto (validação de dia ou horário, modo que o canal
#: não oferece) é o recebimento que a casa não atende.
FULFILLMENT_REFUSALS = {
    "invalid_fulfillment": ErrorCode.INVALID_CONTENT,
    "invalid_date": ErrorCode.INVALID_CONTENT,
    "no_cart": ErrorCode.FACT_UNAVAILABLE,
    "revision_conflict": ErrorCode.REVISION_CONFLICT,
}
CART_REFUSALS = {
    "missing_sku": ErrorCode.INVALID_CONTENT,
    "unknown_sku": ErrorCode.INVALID_CONTENT,
    "invalid_qty": ErrorCode.INVALID_CONTENT,
}


def _current_epoch(ctx: TrustedContext, command: ActionCommand) -> int:
    """A época de posse VIGENTE do episódio que decidiu o comando, lida na fonte (o ``ShopmanStore``).

    A época é a do episódio do motor: sobe quando a equipe assume e quando devolve (``workflow.machine``,
    ``OWNER_CHANGE``). Não é a cerca do turno da casa (``turn_fence``, que sobe a cada mensagem), e nunca
    é a do próprio comando: a guarda do Core compara as duas, e um comando decidido antes de uma troca de
    posse (retomado num turno seguinte, N13) sai ``authority_revoked``. Episódio que não se lê: revogado.
    """
    from shopman.shop.conversational.store import ShopmanStore

    episode_id = getattr(command, "episode_id", None)
    episode = ShopmanStore().load_episode(ctx, episode_id) if episode_id else None
    if episode is None:
        raise PortError(ErrorCode.AUTHORITY_REVOKED, "o episódio que decidiu o comando não se lê")
    return int(episode.ownership.epoch)


@dataclass
class ConciergeEffectSite:
    """Pedido, desconto, cancelamento e acréscimo da conversa de ``tool_context``."""

    tool_context: ToolContext
    actions: tuple[str, ...] = ACTIONS

    def lock(self, ctx: TrustedContext, command: ActionCommand) -> Reading:
        from shopman.orderman.models import Session

        from .effect_authority import lock_turn_authority
        from .service import TurnRevoked
        from .subject_order import subject_order

        conversation = self.tool_context.conversation
        if command.action in PASSAGE_ACTIONS:
            from .tools import CART_LEVEL

            try:
                # A passagem pede a autoridade de sacola (ADR-050, #3529): a ferramenta confere o resto (o link
                # de conta só com a autoridade comercial completa; a sacola trazida, pelo serviço de passagem).
                lock_turn_authority(conversation, channel_ref=None, level=CART_LEVEL)
            except TurnRevoked as revoked:
                raise PortError(ErrorCode.AUTHORITY_REVOKED, f"a posse da conversa mudou ({revoked})") from revoked
            return Reading(ownership_epoch=_current_epoch(ctx, command))
        cart = command.action in CART_ACTIONS
        try:
            current = lock_turn_authority(conversation, channel_ref=self.tool_context.channel_ref if cart else None)
        except TurnRevoked as revoked:
            raise PortError(ErrorCode.AUTHORITY_REVOKED, f"a posse da conversa mudou ({revoked})") from revoked
        epoch = _current_epoch(ctx, command)
        target = command.targets[0]
        if cart and command.action in NEW_CART_ACTIONS and target == new_cart_ref(conversation.pk):
            # A sacola nova desta conversa: nasce no efeito. Se outra parte do turno já a criou,
            # o efeito cai nela, a mesma sacola presa ao telefone.
            return Reading(ownership_epoch=epoch, versions={target: 0})
        if command.action in SUBJECT_ACTIONS:
            from .ports import subject_of

            if target != subject_of(conversation.pk):
                raise PortError(ErrorCode.OBJECT_FORBIDDEN, "sujeito que não é o da conversa")
            return Reading(ownership_epoch=epoch)
        if not cart:
            order = subject_order(conversation, order_ref=target).order
            if order is None:
                raise PortError(ErrorCode.OBJECT_FORBIDDEN, "pedido que não é do cliente da conversa")
            # A versão que os termos da mudança citam (``commerce_read.quote_change``): o pedido mudado entre a
            # pergunta e o "sim" tem outra, e o "sim" não autoriza (v2 4.7, propriedade 4).
            from shopman.shop.conversational.commerce_read import order_version

            return Reading(ownership_epoch=epoch, versions={target: order_version(order)})
        if not current.session_key or target != current.session_key:
            raise PortError(ErrorCode.OBJECT_FORBIDDEN, "sacola que não é a da conversa")
        session = (
            Session.objects.select_for_update()
            .filter(session_key=target, channel_ref=self.tool_context.channel_ref)
            .first()
        )
        if session is None:
            raise PortError(ErrorCode.OBJECT_FORBIDDEN, "sacola que não é a da conversa")
        terms_ref = str((current.quote or {}).get("token") or "") or None if command.action == "commit_order" else None
        rev = self._repriced_rev(session) if command.action == "commit_order" else session.rev
        if command.action == "grant_discount":
            # A versão que os termos do desconto citam (``quote_change``): positiva, como a do contrato.
            rev = max(1, int(rev or 0))
        return Reading(ownership_epoch=epoch, versions={target: rev}, terms_ref=terms_ref)

    def _repriced_rev(self, session) -> int:
        """A revisão dos termos no registro: a sacola é repreçada AGORA (o Happy Hour acabou, o lote, o cupom
        venceu, sem ninguém mexer nela), antes da guarda. Total igual: os termos que o cliente viu, a revisão da
        oferta. Total diferente: a revisão nova, e a guarda do Core recusa o "sim"; o repreço fica gravado (a trava
        é fora da transação do efeito), e o motor diz o total novo (coordenação, 24/11)."""
        from shopman.shop.conversational.commerce_read import terms_total
        from shopman.shop.services import cart as cart_service

        before = terms_total(session)
        fresh = cart_service.reprice(session_key=session.session_key, channel_ref=self.tool_context.channel_ref)
        if fresh is None or terms_total(fresh) == before:
            return session.rev
        return fresh.rev

    def apply(self, ctx: TrustedContext, command: ActionCommand) -> Done:
        from .service import TurnRevoked

        try:
            return getattr(self, f"_{command.action}")(command)
        except TurnRevoked:
            # A conferência do próprio efeito (o N2) recusou: nada nasceu.
            return Done(False, refusal=ErrorCode.AUTHORITY_REVOKED.value)

    # ── os efeitos ───────────────────────────────────────────────────────────
    def _change_cart(self, command: ActionCommand) -> Done:
        from . import tools

        lines = command.parameters.get("lines")
        if not isinstance(lines, (list, tuple)) or not lines:
            return Done(False, refusal=ErrorCode.INVALID_CONTENT.value)
        for line in lines:
            sku, quantity = line.get("item"), line.get("quantity")
            if not isinstance(sku, str) or not sku or not isinstance(quantity, str) or not quantity.isdigit():
                return Done(False, refusal=ErrorCode.INVALID_CONTENT.value)
        # Todas as linhas na mesma transação do executor: uma recusa desfaz as anteriores (tudo ou nada).
        for line in lines:
            result = tools.set_item(self.tool_context, line["item"], int(line["quantity"]))
            if not result.get("ok"):
                code = CART_REFUSALS.get(str(result.get("code") or ""), ErrorCode.FACT_UNAVAILABLE)
                return Done(False, refusal=code.value)
        # ``effect``: o que o molde do pacote cita (``change_cart.done``, faceta ``effect``).
        # A sacola nova nasce no ``set_item``: o recibo aponta a de verdade, nunca o alvo provisório.
        session = tools._open_session(self.tool_context)
        cart = str(session.session_key) if session is not None else command.targets[0]
        return Done(True, domain_refs={"effect": cart, "cart": cart, "items": ",".join(line["item"] for line in lines)})

    def _set_fulfillment(self, command: ActionCommand) -> Done:
        """O dia, retirada ou entrega, e a hora: aplica o que veio e guarda o resto.

        Retirada passa pelo ``tools.set_fulfillment`` (o mesmo do fechamento de hoje), com a
        janela da grade que cobre a hora dita. O dia sem modo, e a entrega (cujo endereço vem
        depois, no fechamento), passam pela régua de encomenda do checkout e pela operação
        canônica da sessão. O recibo diz o recebimento DEPOIS do efeito: ``date``, ``mode``,
        ``time`` e a ``window`` (a janela da grade, quando há).
        """
        from shopman.shop.policies.preorder_date import preorder_date_errors
        from shopman.shop.services import cart as cart_service
        from shopman.shop.services import sessions as session_service

        from . import tools
        from .order_closing import _fulfillment_types, _match_slot

        said = dict(command.parameters)
        if not said or set(said) - FULFILLMENT_FIELDS or not all(isinstance(v, str) and v for v in said.values()):
            return Done(False, refusal=ErrorCode.INVALID_CONTENT.value)
        try:
            day = date.fromisoformat(said["date"]).isoformat() if "date" in said else ""
        except ValueError:
            return Done(False, refusal=ErrorCode.INVALID_CONTENT.value)
        clock = _CLOCK.match(said.get("time", "")) if "time" in said else None
        if "time" in said and clock is None:
            return Done(False, refusal=ErrorCode.INVALID_CONTENT.value)
        unavailable = Done(False, refusal=ErrorCode.FULFILLMENT_UNAVAILABLE.value)
        ctx = self.tool_context
        types = _fulfillment_types(ctx.channel_ref)
        if "mode" in said and said["mode"] not in types:
            return unavailable
        session = tools._ensure_session(ctx)
        data = dict(session.data or {})
        day = day or str(data.get("delivery_date") or "")
        kind = said.get("mode") or str(data.get("fulfillment_type") or "")
        if not kind and len(types) == 1:
            kind = types[0]
        if not kind and clock is not None and "pickup" in types:
            kind = "pickup"  # hora dita sem modo é a de buscar (a mesma leitura do fechamento de hoje)
        slot = ""
        if clock is not None:
            day = day or tools._today_iso()
            listing = tools.execute("list_fulfillment_slots", {"delivery_date": day,
                                                               "fulfillment_type": kind or "pickup"}, ctx)
            slots = list(listing.get(f"{kind or 'pickup'}_slots") or [])
            chosen = _match_slot(slots, int(clock.group(1)) * 60 + int(clock.group(2)))
            if chosen is None or not chosen.get("available", chosen.get("enabled", True)):
                return unavailable
            slot = str(chosen.get("ref") or "")
        elif day == str(data.get("delivery_date") or "") and kind == str(data.get("fulfillment_type") or ""):
            slot = str(data.get("delivery_time_slot") or "")
        if kind == "pickup":
            result = tools.execute("set_fulfillment", {"fulfillment_type": "pickup", "delivery_date": day,
                                                       "slot_ref": slot}, ctx)
            if not result.get("ok"):
                code = FULFILLMENT_REFUSALS.get(str(result.get("error") or result.get("code") or ""),
                                                ErrorCode.FULFILLMENT_UNAVAILABLE)
                return Done(False, refusal=code.value)
        else:
            if day and preorder_date_errors(day, cart_lines=list(session.items or []), channel_ref=ctx.channel_ref,
                                            session_key=session.session_key):
                return unavailable
            if kind == "delivery":
                cart_service.set_delivery_draft(session_key=session.session_key, channel_ref=ctx.channel_ref,
                                                fulfillment_type="delivery")
            if day:
                session_service.modify_session(
                    session_key=session.session_key, channel_ref=ctx.channel_ref,
                    ops=[{"op": "set_data", "path": "delivery_date", "value": day},
                         {"op": "set_data", "path": "delivery_time_slot", "value": slot}])
        if clock is not None and day and slot:
            # A hora que o cliente disse, com o dia e a janela que ela escolheu: o resumo a ecoa enquanto os
            # dois forem os mesmos (``commerce_read._fulfillment_conditions``). A janela segue sendo o que se grava.
            session_service.modify_session(
                session_key=session.session_key, channel_ref=ctx.channel_ref,
                ops=[{"op": "set_data", "path": "delivery_time_said",
                      "value": {"time": said["time"], "date": day, "slot": slot}}])
        refs = {"effect": session.session_key, "cart": session.session_key}
        refs.update({key: value for key, value in (("date", day), ("mode", kind), ("window", slot),
                                                   ("time", said.get("time", ""))) if value})
        return Done(True, domain_refs=refs)

    def _set_delivery_address(self, command: ActionCommand) -> Done:
        """O endereço da entrega, lido AQUI, no texto original da fala (P17: nunca pela IA, nunca em contrato).

        O comando traz só a referência protegida da fala (``source``). A leitura é a da casa
        (``address_parts``): o endereço inteiro, ou a parte que faltava (número, CEP, bairro, complemento).
        Grava pelo ``tools.set_fulfillment`` de hoje (a geocodificação, a área de entrega, a régua da nota),
        mantendo o dia e a janela já combinados. O recibo traz só ``address_ref``, opaca.
        """
        from shopman.shop.conversational.commerce_read import address_ref

        from . import tools
        from .ports import resolve_text, shared_location_of

        source = command.parameters.get("source")
        if set(command.parameters) != {"source"} or not isinstance(source, str) or not source:
            return Done(False, refusal=ErrorCode.INVALID_CONTENT.value)
        ctx = self.tool_context
        session = tools._open_session(ctx)
        data = dict((session.data if session is not None else None) or {})
        if session is None or data.get("fulfillment_type") != "delivery":
            # O endereço vem com a entrega: sem ela, o motor pergunta "retirada ou entrega?" (``ask_mode``).
            return Done(False, refusal=ErrorCode.FACT_UNAVAILABLE.value)
        # Só o trecho de endereço da fala: "apto 12, e põe mais um croissant" grava "apto 12" (o croissant é da
        # sacola, outro movimento do turno, e nunca vai para a etiqueta nem para a nota).
        if source.startswith(SAVED_PREFIX):
            said = self._saved_choice(source, str(session.session_key))  # o "sim" ao endereço do cadastro
            if not said:
                # O endereço oferecido mudou ou saiu do cadastro: não se grava outro no lugar.
                return Done(False, refusal=ErrorCode.REVISION_CONFLICT.value)
        elif shared_location_of(source):
            said = {"use_shared_location": True}
        else:
            text = address_of(resolve_text(source))
            said = self._saved_by_name(text, data) or address_parts(text, data.get("delivery_address_structured"))
        if not said:
            return Done(False, refusal=ErrorCode.INVALID_CONTENT.value)
        result = tools.set_fulfillment(
            ctx, fulfillment_type="delivery", delivery_date=str(data.get("delivery_date") or ""),
            slot_ref=str(data.get("delivery_time_slot") or ""), **said)
        if not result.get("ok") or result.get("code") in {"saved_address_offer", "saved_addresses"}:
            # Só "não localizei" tem frase própria (``set_delivery_address.not_located``); o resto é o
            # efeito que falhou (dia ou janela que deixou de valer, sem localização enviada), e quem responde
            # é a limitação comum. Nunca ``fact_unavailable``, que é a falta da entrega (``ask_mode``).
            located = str(result.get("error") or "") != "address_not_located"
            return Done(False, refusal=(ErrorCode.PROVIDER_UNAVAILABLE if located else ErrorCode.INVALID_CONTENT).value)
        if result.get("delivery_out_of_zone"):
            return Done(False, refusal=ErrorCode.FULFILLMENT_UNAVAILABLE.value)  # fora da área: nada fica gravado
        cart = str(session.session_key)
        written = tools._open_session(ctx)  # o endereço como ficou gravado: a referência é dele
        recorded = dict((written.data if written is not None else None) or {})
        return Done(True, domain_refs={"effect": cart, "cart": cart, "address_ref": address_ref(cart, recorded)})

    def _saved_list(self) -> list:
        from .address import saved_addresses

        return saved_addresses(self.tool_context.conversation.customer_ref or "")

    def _saved_choice(self, source: str, cart: str) -> dict:
        """O endereço do cadastro pela referência OFERECIDA: só o desta sacola e do cliente desta conversa, e só se
        o endereço ainda é o que o cliente viu (o resumo casa). Grava pelo id, nunca pelo "padrão" de agora."""
        from shopman.shop.conversational.commerce_read import parse_saved_address_ref, saved_address_digest

        parsed = parse_saved_address_ref(source, cart)
        if parsed is None:
            return {}
        pk, digest = parsed
        chosen = next((saved for saved in self._saved_list() if str(saved.pk) == pk), None)
        if chosen is None or saved_address_digest(cart, chosen) != digest:
            return {}  # o endereço mudou (ou saiu do cadastro) depois da oferta
        return {"saved_address_pk": chosen.pk}

    def _saved_by_name(self, text: str, data: dict) -> dict:
        """ "O do trabalho": sem endereço na sacola, a etiqueta de UM endereço do cadastro, dita na fala, escolhe ele.

        Duas etiquetas na fala, ou nenhuma, não escolhem nada: a fala é lida como endereço novo.
        """
        from .address import _fold, saved_tag

        if not text or (data.get("delivery_address_structured") or {}).get("formatted_address"):
            return {}
        words = set(re.findall(r"\w+", _fold(text)))
        named = [saved for saved in self._saved_list()
                 if saved_tag(saved) and set(re.findall(r"\w+", _fold(saved_tag(saved)))) <= words]
        return {"saved_address_label": saved_tag(named[0])} if len(named) == 1 else {}

    def _set_payment(self, command: ActionCommand) -> Done:
        """A forma de pagamento na sacola, como a revisão da casa a grava (a mesma do fechamento de hoje).

        Só as formas do canal, sem dinheiro (D-003): o motor só propõe a que o fato ``requirements``
        oferece, e o sítio confere de novo. O recibo diz a forma gravada (``method``).
        """
        from . import tools
        from .order_closing import _methods

        said = dict(command.parameters)
        method = said.get("method")
        if set(said) != {"method"} or not isinstance(method, str) or not method:
            return Done(False, refusal=ErrorCode.INVALID_CONTENT.value)
        if method not in _methods(self.tool_context.channel_ref):
            return Done(False, refusal=ErrorCode.INVALID_CONTENT.value)
        # A MESMA escrita que a revisão da casa faz com a forma escolhida (``review_order``), pela
        # operação canônica da sessão (sobe a revisão da sacola: o "sim" de antes cai, N07). Direto,
        # e não pelo ``review_order``, porque ele não grava nada com a sacola vazia ("pago no pix" antes do item).
        session = tools._ensure_session(self.tool_context)
        session = tools._set_session_data(self.tool_context, session.session_key, {"payment": {"method": method}})
        cart = str(session.session_key)
        return Done(True, domain_refs={"effect": cart, "cart": cart, "method": method})

    def _commit_order(self, command: ActionCommand) -> Done:
        from . import tools

        parameters = command.parameters
        token, method = parameters.get(TERMS_REF), parameters.get("payment_method")
        notes = parameters.get("order_notes") or ""
        if not parameters:
            # O "sim" do motor: a confirmação é presa aos termos pelo hash e pela revisão da sacola
            # (o ``lock`` e a guarda já conferiram que é a mesma). A casa revisa a sacola de novo, com
            # a forma de pagamento que já está nela (ou a única do canal), e grava por essa revisão.
            review = tools.execute("review_order", {}, self.tool_context)
            if not (review.get("ok") and review.get("ready") and review.get("quote_token")):
                # O pedido não está completo (sem pagamento escolhido, sem recebimento): nada nasce.
                return Done(False, refusal=ErrorCode.INVALID_CONTENT.value)
            token, method = str(review["quote_token"]), str(review.get("payment_method") or "")
        if not isinstance(token, str) or not token or not isinstance(method, str) or not isinstance(notes, str):
            return Done(False, refusal=ErrorCode.INVALID_CONTENT.value)
        if not parameters:
            result = self._place_by_engine(command, token, method, notes)
        else:
            result = tools.place_order(self.tool_context, token, method, notes)
        if result.get("ok") and result.get("order_ref"):
            order = str(result["order_ref"])
            return Done(True, domain_refs={"effect": order, "order": order})
        code = ORDER_REFUSALS.get(str(result.get("code") or ""), ErrorCode.PROVIDER_UNAVAILABLE)
        return Done(False, refusal=code.value)

    def _place_by_engine(self, command: ActionCommand, token: str, method: str, notes: str) -> dict:
        """O registro pelo "sim" do motor (ADR-050, emenda de 24/11): a casa aceita a confirmação do motor no lugar
        do código, presa à revisão feita neste efeito. A concessão vale UMA vez: o registro é uma mutação única pela
        concessão; o mesmo comando repete o resultado, e outro comando com a mesma concessão é recusado."""
        from shopman.shop.services import remote_mutations

        from . import tools

        grant = str(getattr(command, "grant_id", "") or "")
        if not grant:
            return {"ok": False, "code": "confirmation_required"}
        proof = tools.EngineConfirmation(pk=getattr(self.tool_context.conversation, "_inbound_max_id", None),
                                         grant_id=grant, quote_token=token)

        def place() -> tuple[dict, int]:
            with tools.engine_confirmed(proof):
                placed = tools.place_order(self.tool_context, token, method, notes)
            return placed, 200 if placed.get("ok") else 409

        try:
            used = remote_mutations.run_idempotent_mutation(
                scope=ENGINE_GRANT_SCOPE, key=grant, execute=place,
                fingerprint=remote_mutations.fingerprint({"command": command.command_id}))
        except remote_mutations.RemoteMutationConflict:
            return {"ok": False, "code": "confirmation_used"}
        return dict(used.response_body)

    def _grant_discount(self, command: ActionCommand) -> Done:
        from . import discount

        outcome = discount.handle_request(
            conversation=self.tool_context.conversation,
            channel_ref=self.tool_context.channel_ref,
            customer_text=str(command.parameters.get("customer_text") or ""),
        )
        if outcome.code == "granted" and outcome.coupon_code:
            return Done(True, domain_refs={"coupon": outcome.coupon_code, "cart": command.targets[0]})
        return Done(False, refusal=DISCOUNT_REFUSALS.get(outcome.code, ErrorCode.CAPABILITY_MISSING).value)

    def _send_link(self, command: ActionCommand) -> Done:
        """O link do site que a cliente pediu (OC-18), pela ferramenta de sempre (``send_web_link``).

        Com sacola aqui, o link leva a OFERTA dela (oferecer não a tira daqui: quem a leva é a troca do link).
        Sem sacola e sem a autoridade comercial completa, o link seria um acesso à conta: vai o endereço público
        (ADR-050, #3529). O recibo diz o link e o que aconteceu com a sacola (``send_link`` do framework).
        """
        from . import tools
        from .service import transfer_bridge_channel

        ctx = self.tool_context
        cart = tools.view_cart(ctx)
        has_cart = bool(cart.get("ok") and not cart.get("empty") and cart.get("lines"))
        there = tools.site_cart(ctx) is not None
        if not transfer_bridge_channel():
            # Sem a ponte, nada passa nem se cunha: o endereço público, e a sacola segue aqui.
            url = tools.public_site_url()
            return Done(True, domain_refs={"effect": url, "url": url, "cart": "stays" if has_cart else "none"})
        if not has_cart and not getattr(ctx.conversation, "_commercial_authority", False):
            url = tools.public_site_url()
            return Done(True, domain_refs={"effect": url, "url": url, "cart": "there" if there else "none"})
        result = tools.execute("send_web_link", {"destination": "checkout" if has_cart else "menu"}, ctx)
        if not result.get("ok"):
            code = BRING_REFUSALS.get(str(result.get("error") or ""), ErrorCode.PROVIDER_UNAVAILABLE)
            return Done(False, refusal=code.value)
        carried = "carried" if result.get("cart_carried") else "stays" if has_cart else "there" if there else "none"
        return Done(True, domain_refs={"effect": str(result["url"]), "url": str(result["url"]), "cart": carried})

    def _bring_cart(self, command: ActionCommand) -> Done:
        """A sacola do site vem para a conversa (a oferta inversa, OC-18), pelo serviço de passagem.

        Oferta e aceite no mesmo turno (``tools.bring_site_cart``): o serviço decide dono, revisão e reserva, e
        com sacola aqui os itens entram nela. O que mudou na passagem vai no recibo como referência opaca
        (``changes``), que a casa diz pelo formatador dela.
        """
        from . import tools

        result = tools.bring_site_cart(self.tool_context)
        if not result.get("ok"):
            code = BRING_REFUSALS.get(str(result.get("error") or ""), ErrorCode.PROVIDER_UNAVAILABLE)
            return Done(False, refusal=code.value)
        session = tools._open_session(self.tool_context)
        cart = str(session.session_key) if session is not None else command.targets[0]
        refs = {"effect": cart, "cart": cart, "arrived": "again" if result.get("replayed") else "1"}
        if result.get("differences") and not result.get("replayed"):
            refs["changes"] = changes_ref(result["differences"])
        return Done(True, domain_refs=refs)

    def _cancel_order(self, command: ActionCommand) -> Done:
        from . import cancellation

        state = {"order_ref": command.targets[0], "request": str(command.parameters.get("request") or "")}
        outcome = cancellation._execute(self.tool_context.conversation, state)
        if outcome.code == "cancelled" and outcome.order_ref:
            return Done(True, domain_refs={"effect": outcome.order_ref, "order": outcome.order_ref})
        return Done(False, refusal=ErrorCode.REVISION_CONFLICT.value)

    def _amend_order(self, command: ActionCommand) -> Done:
        from . import order_addition

        parameters = command.parameters
        # O que o cliente viu e confirmou (``Offer.parameters`` do motor): as linhas e o total novo cotado.
        pending = {"order_ref": command.targets[0],
                   "add": [{"sku": entry.get("item") or entry.get("sku"), "qty": entry.get("quantity") or entry.get("qty"),
                            "name": entry.get("name") or ""} for entry in parameters.get("add") or ()],
                   "total_q": parameters.get("total_minor", parameters.get("total_q"))}
        outcome = order_addition.apply(self.tool_context.conversation, pending)
        if outcome.code == "added" and outcome.order_ref:
            # O dinheiro do acréscimo vai no recibo, em fatos sem espaço (o contrato é de identificadores); a frase
            # é a do balcão (``order_edit.money_phrase``), dita pela Nice (``turn_framework.money_facts_text``).
            money = ",".join(f"{key}={value}" for key, value in (getattr(outcome, "money", None) or {}).items())
            return Done(True, domain_refs={"effect": outcome.order_ref, "order": outcome.order_ref,
                                           **({"money": money} if money else {})})
        # ``asked`` é a cotação de agora, diferente da confirmada: os termos mudaram.
        code = ErrorCode.TERMS_CHANGED if outcome.code == "asked" else ErrorCode.REVISION_CONFLICT
        return Done(False, refusal=code.value)


    def _repay_order(self, command: ActionCommand) -> Done:
        """Pagar de novo ou de outra forma (OC-12), pelo mesmo serviço da página do pedido (``tools.repay_order``).

        O recibo diz o desfecho e o pedido; o código Pix que vale (refeito ou o mesmo) vai numa mensagem própria,
        como no pedido registrado pelo motor. O pedido vencido e cancelado oferece remontá-lo (``offers``).
        """
        from shopman.orderman.models import Order

        from . import tools

        method = str(command.parameters.get("method") or "")
        result = tools.repay_order(self.tool_context, method=method)
        ref = str(result.get("order_ref") or "")
        code = str(result.get("code") or "")
        if not result.get("ok") or not ref or code not in REPAY_OUTCOMES:
            return Done(False, refusal=ErrorCode.FACT_UNAVAILABLE.value)
        outcome = REPAY_OUTCOMES[code]
        if outcome in {"retried", "switched"} and not result.get("payable"):
            outcome = "still_failing"  # a cobrança não nasceu de novo: o cliente tenta daqui a pouco
        order = Order.objects.filter(ref=ref).first()
        current = str((((order.data or {}) if order is not None else {}).get("payment") or {}).get("method") or "")
        current = current.lower()
        if outcome in OLD_CODE_OUTCOMES and current == "pix":
            outcome = f"{outcome}_old_code"
        wanted = "pix" if outcome == "switched" else method
        if outcome in {"switch_refused", "switch_needs_decline"}:
            wanted = wanted or ("pix" if current != "pix" else "card")
        refs = {"order": ref, "outcome": outcome,
                **({"wanted": wanted} if wanted else {}), **({"current": current} if current else {}),
                **({"offers": "repeat_order"} if outcome.startswith("expired_cancelled") else {}),
                # A cobrança de pé (refeita, trocada ou a mesma): a reclamação de pagamento da fala está resolvida,
                # como no caminho de hoje; recusada, ela segue com a oferta da equipe.
                **({"settles": "complain"} if result.get("payable") else {})}
        self.tool_context.extra_replies.extend([*tools.copy_texts(result), *_card_links(result)])
        return Done(True, domain_refs=refs)

    def _repeat_order(self, command: ActionCommand) -> Done:
        """Remontar na sacola o pedido vencido sem pagamento (OC-12), pela recompra da loja (``tools.repeat_order``).

        Só o pedido que a Nice ofereceu (o mais recente cancelado pelo prazo de pagar); o que não se vende mais fica
        de fora, pela referência (``skipped``), e o nome sai na frase.
        """
        from shopman.orderman.models import Order

        from . import tools

        result = tools.repeat_order(self.tool_context)
        ref = str(result.get("order_ref") or "")
        if not result.get("ok") or not ref or result.get("code") not in {"repeated", "nothing_available"}:
            return Done(False, refusal=ErrorCode.FACT_UNAVAILABLE.value)
        session = tools._open_session(self.tool_context)
        cart = str(session.session_key) if session is not None else command.targets[0]
        if result["code"] == "nothing_available":
            return Done(True, domain_refs={"order": ref, "outcome": "nothing_available", "cart": cart})
        order = Order.objects.filter(ref=ref).first()
        asked = [str(item.sku) for item in order.items.all()] if order is not None else []
        in_cart = {str(line.get("sku")) for line in (session.items or [])} if session is not None else set()
        skipped = ",".join(dict.fromkeys(sku for sku in asked if sku not in in_cart))
        return Done(True, domain_refs={"order": ref, "outcome": "repeated", "cart": cart,
                                       **({"skipped": skipped} if skipped else {})})


def _card_links(result: dict) -> list[str]:
    """O link do cartão que vale ("Pagar com cartão: <link>"), como a consulta o mostra, numa mensagem própria.

    A frase do desfecho diz o que aconteceu e onde acompanhar; o caminho de pagar com cartão é a página do gateway,
    a mesma linha da consulta de hoje (``tools.render_result``), nunca um endereço de API (X3).
    """
    from . import tools

    lines = []
    for entry in result.get("orders") or []:
        for action in entry.get("actions") or []:
            if action.get("enabled") and action.get("ref") == "pay_card" and tools._opens_as_page(action):
                href = str(action["href"])
                if href.startswith("/") and not href.startswith("//"):
                    href = tools._storefront_base_url() + href
                lines.append(f"{action['label']}: {href}")
    return lines


#: A referência opaca de um endereço do cadastro (``commerce_read.saved_address_ref``).
SAVED_PREFIX = "saved-address:"
_CEP = re.compile(r"^\d{5}-?\d{3}$")
_NUMBER = re.compile(r"^(?:n[º°o.]?\s*)?(\d{1,6}[a-z]?|s/?n|sem n[uú]mero)$")
#: Fala que traz um logradouro (o tipo e o nome) ou um CEP: é endereço novo, nunca complemento.
#: Sobre o texto dobrado (sem acento, minúsculo): "na verdade e rua y, 50", "av. brasil 1200", "86010-000".
_NEW_ADDRESS = re.compile(
    r"\b(?:rua|avenida|av|alameda|travessa|rodovia|estrada|praca|largo)\.?\s+\w|\b\d{5}-?\d{3}\b")
#: O número de uma casa ou apartamento: nem hora ("15h"), nem data, nem pedaço de telefone ou de CPF.
_HOUSE_NUMBER = r"\d{1,5}[a-gi-z]?\b(?!\s*h|[\s./()-]{0,2}\d)"
_UNIT_WORDS = (r"ap|apt|apto|apartamento|bl|bloco|torre|casa|sala|loja|conjunto|cj|lote|lt|quadra|qd|quarto|su[ií]te|kitnet"
               r"|flat|box|galp[aã]o|barrac[aã]o|ch[aá]cara|escrit[oó]rio|consult[oó]rio")
#: A parte do complemento com o valor dela: "apto 12", "bloco b", "2º andar".
_UNIT = re.compile(
    rf"\b(?:{_UNIT_WORDS})(?![a-zà-ú])\.?\s*(?:(?:é|n[º°o.]?|n[uú]mero)\s*)*(?:{_HOUSE_NUMBER}|[a-z]\b)"
    r"|\b\d{1,2}\s*[ºª°oa]?\s*andar\b", re.IGNORECASE)
#: O que também é complemento sem valor ("fundos", "sem complemento"), e o ponto de referência com o que o descreve.
_COMPLEMENT = re.compile(
    rf"{_UNIT.pattern}|\b(?:(?:sem |não tem |nao tem )?complemento|\w+ andar|{_UNIT_WORDS}|fundos|t[eé]rreo|sobrado)\b"
    r"|\b(?:edif[ií]cio|pr[eé]dio|condom[ií]nio|residencial|hotel|empresa|cl[ií]nica|port[aã]o|portaria|porteiro|recep[cç][aã]o"
    rf"|interfone|campainha|esquina|perto|pr[oó]ximo|(?:em )?frente|(?:ao |do )?lado|refer[eê]ncia)\b[^,;\d]*(?:{_HOUSE_NUMBER})?", re.IGNORECASE)
#: Rua com o número, sem o tipo ("vou tá na madre leônia, 620"): lida depois de tirar o complemento da fala.
_STREET_SAID = re.compile(
    r"\b(?!(?:d[aeo]s?|[ao]s|n[ao]|ao|eh|ou|dia|ate|pra|pro|com|tem|sem|numero|telefone|tel|fone|celular|cpf|whats\w*)\b)[a-z]{2,}"
    rf"[\W_]+(?:(?:n[o.]?|numero)\s*)?{_HOUSE_NUMBER}")
#: Telefone e documento no meio da resposta: o complemento acaba antes deles.
_PERSONAL = re.compile(r"\W*(?:\b(?:meu |o )?(?:telefone|tel|fone|celular|whats\w*|cpf|cnpj)\b|\d[\d .()/-]{7,}\d).*", re.IGNORECASE)


#: Onde uma fala se divide em trechos: vírgula, ponto e vírgula, exclamação, interrogação, "e", "mas".
#: O ponto fica de fora ("Av. Brasil" é um trecho só).
_CLAUSE_SEP = re.compile(r"(\s*[,;!?]\s*|\s+(?:e|mas)\s+)", re.IGNORECASE)
#: A resposta curta de sim ou não ("sim", "pode", "esse mesmo", "não"): é resposta, não endereço.
_YES_NO = re.compile(r"^(?:sim|s|pode|pode ser|ok|claro|isso|isso mesmo|esse|esse mesmo|este|nao|n)\b")
#: Trecho que pede outra coisa, pelas palavras da casa (sobre o texto dobrado): mexer na sacola, agradecer.
_OTHER_CUE = re.compile(
    r"\b(?:poe|ponha|coloca|coloque|bota|adiciona|acrescenta|inclui|mais|menos|tira|remove|troca|quero|queria|"
    r"gostaria|manda|traz|vou querer|obrigad\w*|valeu)\b")
MASK = "[endereço omitido]"


def changes_ref(differences) -> str:
    """O que mudou na passagem como referência opaca do recibo (sem espaço): JSON em base64 de URL."""
    import base64
    import json

    raw = json.dumps(list(differences), ensure_ascii=False, separators=(",", ":"), default=str)
    return base64.urlsafe_b64encode(raw.encode()).decode()


def changes_of(ref) -> list:
    """O inverso de ``changes_ref``; a referência que não se lê não vira linha nenhuma."""
    import base64
    import json

    try:
        found = json.loads(base64.urlsafe_b64decode(str(ref).encode()).decode())
    except (ValueError, TypeError):
        return []
    return found if isinstance(found, list) else []


def _product_words() -> frozenset[str]:
    """As palavras dos nomes do cardápio (dobradas, de 4 letras ou mais): "croissant", "campanha"."""
    from shopman.offerman.models import Product

    from .address import _fold

    names = Product.objects.filter(is_sellable=True).values_list("name", flat=True)
    return frozenset(word for name in names for word in re.findall(r"\w{4,}", _fold(str(name))))


def _other_clause(piece: str, products: frozenset[str]) -> bool:
    """O trecho pede outra coisa que não o endereço: um ato da regra local, uma palavra do fechamento
    (desistir, fechar, pagar, retirar, entregar), um verbo de sacola ou um produto do cardápio."""
    from .address import _fold
    from .order_closing import _CARD_RE, _CASH_RE, _DELIVERY_RE, _GIVE_UP_RE, _PICKUP_RE, _PIX_RE, _START_RE
    from .turn_framework import NiceRules

    folded = _fold(piece)
    rules = (_GIVE_UP_RE, _START_RE, _PIX_RE, _CARD_RE, _CASH_RE, _PICKUP_RE, _DELIVERY_RE, _OTHER_CUE, _YES_NO)
    words = re.findall(r"\w{4,}", folded)
    named = any(word in products or word.rstrip("s") in products for word in words)  # "croissants"
    return bool(NiceRules().read(piece)) or any(rule.search(folded) for rule in rules) or named


def address_clauses(text: str) -> list[tuple[str, bool | None]]:
    """A fala em trechos, na ordem: ``(trecho, é_endereço)``; o separador vem como ``(sep, None)``.

    "apto 12, e põe mais um croissant" → ``[("apto 12", True), (", e ", None), ("põe mais um croissant", False)]``.
    """
    products = _product_words()
    found: list[tuple[str, bool | None]] = []
    for index, piece in enumerate(_CLAUSE_SEP.split(str(text or ""))):
        if index % 2:
            found.append((piece, None))
        elif piece.strip():
            found.append((piece.strip(), not _other_clause(piece, products)))
    return found


def address_of(text: str) -> str:
    """Só os trechos de endereço da fala ("apto 12, e põe mais um croissant" → "apto 12")."""
    return ", ".join(piece for piece, is_address in address_clauses(text) if is_address)


def masked_for_reading(text: str) -> str:
    """A fala com cada trecho de endereço trocado pela máscara: é o que a IA lê (P17)."""
    clauses = address_clauses(text)
    out: list[str] = []
    for index, (piece, is_address) in enumerate(clauses):
        if is_address is None:
            before = clauses[index - 1][1] if index else None
            after = clauses[index + 1][1] if index + 1 < len(clauses) else None
            if before and after:
                continue  # entre dois trechos de endereço: some na máscara única
            out.append(piece)
        elif is_address:
            if MASK not in out[-1:]:
                out.append(MASK)
        else:
            out.append(piece)
    return "".join(out)


def complement_said(text: str, *, asked: bool) -> str:
    """Só o que tem forma de complemento na fala ("não é 3 não, é apto 5" → "apto 5"), com as palavras dele.

    Sem a pergunta do complemento no ar (``asked``), só a parte com valor ("apto 12") vale: "casa" sozinha não é.
    """
    if not asked and not _UNIT.search(text):
        return ""
    found = []
    for piece in re.split(r"\s*[,;]\s*", text):
        piece = _PERSONAL.sub("", piece)
        form = _COMPLEMENT.search(piece)
        if form or (asked and re.fullmatch(r"\d{1,5} ?[a-z]?", piece, re.IGNORECASE)):
            found.append(piece[form.start() if form else 0:].strip())
    return ", ".join(found)


def address_parts(text: str, structured) -> dict:
    """A leitura da casa do que o cliente escreveu para o endereço (``tools.set_fulfillment``).

    Sem endereço na sacola, o texto é o endereço inteiro. Com endereço, a resposta ao que faltava:
    o CEP, o número (ou "sem número") ou o bairro (quando só ele falta). Fala com rua ou CEP é endereço novo,
    inteiro, nunca complemento, e complemento é só o que tem forma de complemento. Perguntado o complemento,
    a fala que não é nem um nem outro não grava nada: a pergunta volta.
    """
    from shopman.shop.conversational.commerce_read import _address_requirements

    from .address import _NO_COMPLEMENT, _fold

    text = " ".join(str(text or "").split())
    if not text:
        return {}
    if not isinstance(structured, dict) or not structured.get("formatted_address"):
        return {"address": text}
    pending = _address_requirements({"delivery_address_structured": structured})
    folded = _fold(text)
    words = pending.get("delivery_address_details") or []
    if words and _CEP.match(folded.replace(" ", "")):
        return {"postal_code": text}
    if words and _NUMBER.match(folded):
        return {"street_number": text}
    if _NEW_ADDRESS.search(folded) or _STREET_SAID.search(_fold(_COMPLEMENT.sub(",", text))):
        return {"address": text}  # "na verdade é Rua Y, 50", "vou tá na madre leônia, 620, apto 8"
    asked = "delivery_complement" in pending
    if complement := text if asked and folded in _NO_COMPLEMENT else complement_said(text, asked=asked):
        return {"complement": complement}
    if asked:
        return {}
    if words == ["o bairro"] and not any(ch.isdigit() for ch in text):
        return {"neighborhood": text}
    return {"address": text}
