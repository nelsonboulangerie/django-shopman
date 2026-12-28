"""O turno da Nice pelo motor do framework, atrás da chave e por classe de ação (N9a, #3199).

Aqui o motor do framework conversacional é montado com as portas e os livros do Shopman, e
``run`` decide, turno a turno, se a entrada sai pelo motor ou pelo caminho de hoje. Ninguém
chama ``run`` no turno vivo ainda: a troca no ``service.run_turn`` é o N9b.

As regras (decisão de 22/11/2026, "o motor fala"):

1. **A chave é da loja, por classe** (``Shop.conversational_live_*``, ADR-042), e todas nascem
   desligadas. Desligar "pedido" é o freio da escrita: informar e passar à equipe continuam.
2. **O motor só fala onde a casa tem a frase de hoje.** Os moldes da Nice (``nice_templates``)
   saem da copy da casa: a MESMA do caminho de hoje ou a frase nova que o dono aprovou na
   prévia ``previa-n9-frases`` (#3298). Molde sem frase aprovada fica fora, e o turno que
   precisaria dele cai no caminho de hoje, nunca numa frase genérica do pacote.
3. **Primeiro a sombra, depois o vivo.** O turno roda antes em ``environment=shadow`` (sem
   enviar, sem efeito, sem equipe). Só se todos os movimentos escolhidos são de classes
   ligadas e todos os moldes usados (``Composed.template_ids``) são da Nice, o turno roda de
   verdade, com o envio pelo mesmo caminho da resposta (``NiceChannel``). A mesma entrada dá a
   mesma decisão (K40), então o vivo repete o que a sombra conferiu.
4. **Nada derruba o turno.** Qualquer falha aqui devolve ``None``, e o caminho de hoje segue.
"""

from __future__ import annotations

import logging
from dataclasses import replace

from conversational_commerce.engine import Engine, Ports
from conversational_commerce.engine.moves import templates
from conversational_commerce.engine.state import Subject
from conversational_commerce.ports import TrustedContext
from conversational_commerce.reply import Template

logger = logging.getLogger(__name__)

#: Molde do motor → a chave de copy com a frase da Nice. As duas primeiras são a MESMA frase do
#: caminho de hoje (prévia de 22/11: "Igual"); as cinco seguintes são as frases novas que o dono
#: aprovou na prévia frase a frase (22/11, #3298). ``inform.price`` e ``cover_readings.prices`` ficam de
#: fora: em 28/12 o dono deu UMA frase para "quanto custa?" e "tem?" (``inform.item_available_ask``), e o
#: leitor manda as duas perguntas a ela. Preço, portanto, a Concierge diz.
NICE_TEMPLATE_COPY = {
    "acknowledge.got_it": "CONCIERGE_MEMORY_DECLINED",
    "acknowledge.thanks": "CONCIERGE_SMALL_TALK_THANKS",
    # O cumprimento (O7): a oferta de ajuda que a cortesia de hoje já diz ("Em que posso ajudar?").
    "acknowledge.greeting": "CONCIERGE_SMALL_TALK_OFFER",
    "ask_clarification.more": "CONCIERGE_ENGINE_ASK_MORE",
    "effect.failed": "CONCIERGE_ENGINE_EFFECT_FAILED",
    "handoff.routed": "CONCIERGE_ENGINE_HANDOFF_ROUTED",
    "handoff.routed_no_deadline": "CONCIERGE_ENGINE_HANDOFF_ROUTED_NO_DEADLINE",
    "handoff.not_accepted": "CONCIERGE_ENGINE_HANDOFF_NOT_ACCEPTED",
    # Aprovadas pelo dono em 23/11 (cartão do motor): o "total mudou" diz o total novo (substitui o
    # "Não" de 22/11, porque a frase de antes pedia o código), e o pedido registrado traz o link.
    "present_terms.changed": "CONCIERGE_ENGINE_TOTAL_CHANGED",
    "commit_order.done": "CONCIERGE_ENGINE_ORDER_PLACED",
    # Com os termos inteiros no motor (PR do Core, opção 1 aprovada em 23/11): a sacola e o resumo
    # com a frase de hoje; o resumo termina em "Posso registrar?" (aprovada no lugar do código).
    "change_cart.done": "CONCIERGE_ENGINE_CART_UPDATED",
    "present_terms.confirm": "CONCIERGE_ENGINE_TERMS_CONFIRM",
    # "Deixa pra lá" no resumo, sem efeito no turno: a MESMA frase do fechamento de hoje (#3388, "Igual").
    "acknowledge.terms_declined": "CONCIERGE_CLOSE_GAVE_UP",
    # A forma de pagamento escolhida pelo motor (cartão 5): "Combinado: Pix.", no molde do "Combinado".
    "set_payment.done": "CONCIERGE_ENGINE_PAYMENT_SET",
    # A entrega (cartão 2): as perguntas de hoje (o endereço, o que falta nele, o complemento) e o
    # "Combinado: entrega na Rua das Flores, 120." aprovado pelo dono em 23/11.
    "set_delivery_address.done": "CONCIERGE_ENGINE_ADDRESS_SET",
    "present_terms.needs_delivery_address": "CONCIERGE_CLOSE_ASK_ADDRESS",
    # O quando (#3482), com as perguntas de hoje do fechamento e na mesma ordem: o dia e retirar ou entregar.
    # O horário, com as opções do dia, está em ``PAYMENT_TEMPLATES`` (o espaço da casa troca de nome).
    "present_terms.needs_fulfillment_date": "CONCIERGE_CLOSE_ASK_DATE",
    "present_terms.needs_fulfillment_type": "CONCIERGE_CLOSE_ASK_FULFILLMENT",
    # A janela da entrega, depois do endereço: derivada da pergunta do horário (coordenação, 24/11).
    "present_terms.needs_delivery_window": "CONCIERGE_ENGINE_ASK_DELIVERY_WINDOW",
    "present_terms.needs_delivery_address_details": "CONCIERGE_ENGINE_ADDRESS_DETAILS",
    "present_terms.needs_delivery_complement": "CONCIERGE_ENGINE_ADDRESS_COMPLEMENT",
    # As recusas do endereço com as frases de hoje: fora da área (a frase do ``set_fulfillment`` e a
    # pergunta do endereço, como o fechamento junta) e endereço que não se localiza.
    "set_delivery_address.not_delivered": "CONCIERGE_ENGINE_ADDRESS_NOT_DELIVERED",
    "set_delivery_address.not_located": "CONCIERGE_ENGINE_ADDRESS_NOT_LOCATED",
    # O endereço sem a entrega combinada: a pergunta de hoje do fechamento, "retirada ou entrega?".
    "set_delivery_address.ask_mode": "CONCIERGE_CLOSE_ASK_FULFILLMENT",
    # O endereço do cadastro primeiro (dono, 25/09): a MESMA oferta de hoje (``address.saved_offer``), com uma
    # opção ou mais; o "não" a ela pergunta o endereço com a frase de hoje (#3421).
    "present_terms.needs_delivery_address_saved": "CONCIERGE_ENGINE_SAVED_ADDRESS_OFFER",
    "present_terms.needs_delivery_address_saved_many": "CONCIERGE_ENGINE_SAVED_ADDRESS_OFFER_MANY",
    "present_terms.needs_delivery_address_saved_declined": "CONCIERGE_CLOSE_ASK_ADDRESS",
    # O "outro" à oferta (#3454): a MESMA lista de hoje (``address.saved_listing``), cada endereço pela referência.
    "present_terms.needs_delivery_address_saved_options": "CONCIERGE_ENGINE_SAVED_ADDRESS_LIST",
    # A limitação: recusada em 22/11, com frase nova aprovada pelo dono em 23/11 (#3408). No ar, o efeito
    # recusado (sacola, recebimento, pagamento) refaz a decisão, e quem responde é este molde; a sombra
    # não executa efeito e não o vê, por isso ele precisa de frase da Nice (sem ela, sairia o inglês do pacote).
    "inform_limitation.offer_team": "CONCIERGE_ENGINE_OFFER_TEAM",
    # Os degraus de baixo dos efeitos (#3412): o efeito aconteceu, mas o que se diria depois dele não se leu.
    # Aprovadas pelo dono em 23/11 ("Pronto, a sacola foi atualizada." e "Pedido {order} registrado.
    # Acompanhar: {track}"); a do recebimento derivada das aprovadas, acatada por ele.
    "change_cart.done_receipt": "CONCIERGE_ENGINE_CART_UPDATED_SHORT",
    # A mudança com uma pergunta do fechamento no ar (#3488): decidida pela coordenação em 24/11 (a aprovada
    # acima, com o total novo).
    "change_cart.done_total": "CONCIERGE_ENGINE_CART_UPDATED_TOTAL",
    # A dúvida do verificador (ADR-051), aprovada pela coordenação em 24/11: a leitura nas palavras do "Combinado".
    "ask_clarification.confirm_reading": "CONCIERGE_ENGINE_CONFIRM_READING",
    "set_fulfillment.updated": "CONCIERGE_ENGINE_FULFILLMENT_UPDATED",
    "commit_order.done_order": "CONCIERGE_ENGINE_ORDER_PLACED_SHORT",
    # As esperas (#3328), aprovadas em 23/11 ("decidido, pode reverter"): o efeito ainda em andamento (o pedido
    # também: o ``commit_order`` pendente responde pelo ``effect.pending``) e o aviso de prazo vencido
    # (``Engine.tick``), com prazo novo ou sem ele.
    "effect.pending": "CONCIERGE_ENGINE_EFFECT_PENDING",
    "wait.overdue": "CONCIERGE_ENGINE_WAIT_OVERDUE",
    "wait.overdue_no_deadline": "CONCIERGE_ENGINE_WAIT_OVERDUE_NO_DEADLINE",
    # O horário (#3709, dono 29/11: "É um dado dinâmico... nada estático"): a frase é montada do calendário vivo
    # da casa (horário da ``Shop``, feriados e férias cadastrados, próxima abertura), sem texto fixo de horário.
    "inform.hours": "CONCIERGE_ENGINE_HOURS_OPEN",
    "inform.hours_closure_ahead": "CONCIERGE_ENGINE_HOURS_OPEN_CLOSURE",
    "inform.hours_closed": "CONCIERGE_ENGINE_HOURS_CLOSED",
    "inform.hours_closed_for": "CONCIERGE_ENGINE_HOURS_CLOSED_FOR",
    "inform.hours_closed_until": "CONCIERGE_ENGINE_HOURS_CLOSED_UNTIL",
    "inform.hours_on": "CONCIERGE_ENGINE_HOURS_ON",
    "inform.hours_on_closed": "CONCIERGE_ENGINE_HOURS_ON_CLOSED",
    "inform.hours_on_closed_for": "CONCIERGE_ENGINE_HOURS_ON_CLOSED_FOR",
    "inform.hours_on_closed_only": "CONCIERGE_ENGINE_HOURS_ON_CLOSED_ONLY",
    # O item dito que o cardápio não tem: diz que não tem, nunca "não entendi" (teste ao vivo de 02/12).
    "inform_limitation.not_on_menu": "CONCIERGE_ENGINE_NOT_ON_MENU",
    # "Tem X?" (O1, O1b, O1c) e "qual deles?" (O2), aprovados pelo dono em 01/12 (O6, "Aprovo todas"). O indisponível
    # e o fora de venda são as frases dele de 30/11 (``CONCIERGE_ASKED_UNAVAILABLE``, ``CONCIERGE_NOT_FOR_SALE``) nos
    # espaços do motor; "quantas unidades" é a pergunta de hoje da sacola; "Qual deles", a da escolha.
    "inform.item_available": "CONCIERGE_ENGINE_ITEM_AVAILABLE",
    "inform.item_available_from": "CONCIERGE_ENGINE_ITEM_AVAILABLE_FROM",
    "inform.item_available_ask": "CONCIERGE_ENGINE_ITEM_AVAILABLE_ASK",
    "inform.item_available_from_ask": "CONCIERGE_ENGINE_ITEM_AVAILABLE_FROM_ASK",
    "inform.item_unavailable": "CONCIERGE_ENGINE_ITEM_UNAVAILABLE",
    "inform.item_not_for_sale": "CONCIERGE_ENGINE_ITEM_NOT_FOR_SALE",
    "ask_clarification.which": "CONCIERGE_ENGINE_ASK_WHICH",
    "ask_clarification.which_of_three": "CONCIERGE_ENGINE_ASK_WHICH_OF_THREE",
    # O item que o cardápio não tem, com a sugestão (dono, 02/12): "quis dizer?" ou "não temos; temos X, quer?".
    "ask_clarification.did_you_mean": "CONCIERGE_ENGINE_DID_YOU_MEAN",
    "ask_clarification.not_on_menu_offer": "CONCIERGE_ENGINE_NOT_ON_MENU_OFFER",
    # A alternativa ao indisponível (O8, D-043), linhas 6 e 7 da mesma prévia: UMA, da mesma função, em mãos ou
    # a partir da hora de hoje.
    "recommend.substitute": "CONCIERGE_ENGINE_SUBSTITUTE",
    "recommend.substitute_from": "CONCIERGE_ENGINE_SUBSTITUTE_FROM",
    # Pagar de novo e montar de novo o pedido vencido (OC-12, DEV-2026-136): as frases de hoje da conversa, um molde
    # por desfecho do domínio, com o "Acompanhar" do pedido.
    "repay_order.retried": "CONCIERGE_ENGINE_REPAY_RETRIED",
    "repay_order.switched": "CONCIERGE_ENGINE_REPAY_SWITCHED",
    "repay_order.unchanged": "CONCIERGE_ENGINE_REPAY_UNCHANGED",
    "repay_order.still_failing": "CONCIERGE_ENGINE_REPAY_STILL_FAILING",
    "repay_order.expired": "CONCIERGE_ENGINE_REPAY_EXPIRED",
    "repay_order.expired_old_code": "CONCIERGE_ENGINE_REPAY_EXPIRED_OLD_CODE",
    "repay_order.expired_cancelled": "CONCIERGE_ENGINE_REPAY_EXPIRED_CANCELLED",
    "repay_order.expired_cancelled_old_code": "CONCIERGE_ENGINE_REPAY_EXPIRED_CANCELLED_OLD_CODE",
    "repay_order.cancelled": "CONCIERGE_ENGINE_REPAY_CANCELLED",
    "repay_order.already_paid": "CONCIERGE_ENGINE_REPAY_ALREADY_PAID",
    "repay_order.authorized": "CONCIERGE_ENGINE_REPAY_AUTHORIZED",
    "repay_order.not_awaiting_payment": "CONCIERGE_ENGINE_REPAY_NOT_AWAITING",
    "repay_order.method_not_accepted": "CONCIERGE_ENGINE_REPAY_METHOD_NOT_ACCEPTED",
    "repay_order.switch_refused": "CONCIERGE_ENGINE_REPAY_SWITCH_REFUSED",
    "repay_order.switch_needs_decline": "CONCIERGE_ENGINE_REPAY_SWITCH_NEEDS_DECLINE",
    "repeat_order.done": "CONCIERGE_ENGINE_REPEAT_DONE",
    "repeat_order.done_skipped": "CONCIERGE_ENGINE_REPEAT_DONE_SKIPPED",
    "repeat_order.done_receipt": "CONCIERGE_ENGINE_REPEAT_DONE_SHORT",
    "repeat_order.nothing_available": "CONCIERGE_ENGINE_REPEAT_NOTHING",
    # A pergunta frequente (O5): a frase É a resposta que a casa publicou no Admin, citada inteira; não há
    # redação, nem da IA nem da Nice.
    "inform.faq": "CONCIERGE_ENGINE_FAQ",
    # A situação do pedido ("saiu?", "falta pagar?"): as linhas da consulta de hoje (``tools.render_result``), pelo
    # formatador ``orders``; o pré-requisito do corte O7 (DEV-2026-137, "Não regrida!!!").
    "inform.orders": "CONCIERGE_ENGINE_ORDERS",
    # "Com quem eu falo?" (R8): a frase aprovada de hoje, com o nome da casa lido pela porta (política ``identity``).
    "inform.identity": "CONCIERGE_IDENTITY",
    # A passagem entre a conversa e o site (OC-18): as frases de antes do motor, com os espaços dele.
    "send_link.sent": "CONCIERGE_ENGINE_SITE_LINK",
    "send_link.sent_with_cart": "CONCIERGE_ENGINE_SITE_LINK_WITH_CART",
    "send_link.sent_cart_stays": "CONCIERGE_ENGINE_SITE_LINK_CART_STAYS",
    "send_link.sent_cart_there": "CONCIERGE_ENGINE_SITE_LINK_CART_THERE",
    "bring_cart.done": "CONCIERGE_ENGINE_CART_BROUGHT",
    "bring_cart.done_changed": "CONCIERGE_ENGINE_CART_BROUGHT_CHANGED",
    "bring_cart.done_receipt": "CONCIERGE_ENGINE_CART_BROUGHT_SHORT",
    "inform.cart_elsewhere": "CONCIERGE_ENGINE_CART_ELSEWHERE",
    "inform.cart_elsewhere_offer": "CONCIERGE_ENGINE_CART_ELSEWHERE_OFFER",
    "inform.stay_here_cart_elsewhere": "CONCIERGE_ENGINE_STAY_HERE_CART_ELSEWHERE",
    "inform.stay_here_cart_elsewhere_offer": "CONCIERGE_ENGINE_STAY_HERE_CART_ELSEWHERE_OFFER",
    "inform.stay_here_cart": "CONCIERGE_ENGINE_STAY_HERE_CART",
    "inform.cart_already_here": "CONCIERGE_ENGINE_CART_ALREADY_HERE",
    "inform.stay_here_ask": "CONCIERGE_ENGINE_STAY_HERE_ASK",
    "inform.no_cart_elsewhere": "CONCIERGE_ENGINE_NO_SITE_CART",
    # O código Pix, sozinho na mensagem seguinte (OC-05): a mensagem É o código, sem palavra da casa.
    "inform.copy_text": "CONCIERGE_ENGINE_COPY_TEXT",
}

#: A alergia (R3): as frases aprovadas de hoje (``allergens.reply_for``), na mesma ordem e com a mesma linha em
#: branco: a linha do produto citado (com os alérgenos declarados, ou a falta de lista), o aviso da casa (citado
#: do fato, inteiro) e a oferta da equipe. Os espaços de hoje viram os do motor.
SAFETY_OFFER_COPY = "CONCIERGE_ALLERGY_TEAM_OFFER"
SAFETY_TEMPLATES = {
    "inform.safety": (None, {}),
    "inform.safety_declared": ("CONCIERGE_ALLERGY_PRODUCT_DECLARED",
                               {"{product}": "{item_name}", "{allergens}": "{item_allergens}"}),
    "inform.safety_undeclared": ("CONCIERGE_ALLERGY_PRODUCT_UNDECLARED", {"{product}": "{item_name}"}),
}

#: O motivo do encaminhamento que é de outra mesa da casa (``handoff.reason``) → a intenção da triagem de hoje, que
#: diz o destino e a urgência (``triage.ROUTES``): vaga, parceria e fornecedor vão ao Admin sem acordar o balcão;
#: a encomenda especial, à equipe.
DESK_INTENTS = {"desk_special_order": "special_order", "desk_job": "job", "desk_partnership": "partnership",
                "desk_supplier": "supplier_offer"}

#: As frases da forma de pagamento: as MESMAS de hoje, com o espaço do motor (``{payment_method}``, as
#: opções do canal) no lugar de ``{options}``. A pergunta (``CONCIERGE_CLOSE_ASK_PAYMENT``) e a forma que
#: o canal não oferece (``CONCIERGE_CLOSE_NO_CASH``): a conversa oferece as formas do canal sem dinheiro
#: (``conversation_payment_methods``, D-003), e o leitor só lê pix, cartão e dinheiro (``model_reader.PAYMENTS``),
#: por isso a forma não oferecida que chega ao motor é o dinheiro.
PAYMENT_TEMPLATES = (
    ("present_terms.needs_payment_method", "CONCIERGE_CLOSE_ASK_PAYMENT", "{options}", "{payment_method}"),
    ("set_payment.not_offered", "CONCIERGE_CLOSE_NO_CASH", "{options}", "{payment_method}"),
    # O horário da retirada (#3482): a pergunta de hoje, com os horários do dia no lugar de ``{options}``.
    ("present_terms.needs_delivery_time_slot", "CONCIERGE_CLOSE_ASK_SLOT", "{options}", "{delivery_time_slot}"),
    # O "vou verificar" com a equipe (O7): a frase de hoje do WP-05, com o prazo do motor no lugar de ``{when}``.
    ("verify_with_staff.promise", "CONCIERGE_VERIFY_ASKED_LATER", "{when}", "{deadline}"),
    # A mudança no pedido que o domínio recusou com motivo ("tem um Pix esperando..."): o motivo dele, como o
    # caminho antigo dizia, no lugar do "não consigo" da limitação aprovada, e a mesma oferta da equipe.
    ("inform_limitation.change_refused", "CONCIERGE_ENGINE_OFFER_TEAM", "Isso eu não consigo fazer por aqui.",
     "{refusal}"),
)

#: As frases de hoje do cancelamento e do acréscimo (O7 (a)), com os espaços do motor no lugar dos de hoje. O "não"
#: à mudança diz a MESMA frase do "não" ao cancelamento ("o pedido X segue como está"), que vale para o acréscimo.
#: A do acréscimo feito é a de hoje inteira: o ``{money}`` sai do recibo (``money_facts_text``).
RENAMED_TEMPLATES = (
    ("present_change.cancel_order", "CONCIERGE_CANCEL_CONFIRM", {"{order_ref}": "{order}", "{items}": "{order_items}"}),
    ("cancel_order.done", "CONCIERGE_CANCEL_DONE", {"{order_ref}": "{order}"}),
    ("acknowledge.change_declined", "CONCIERGE_CANCEL_KEPT", {"{order_ref}": "{order}"}),
    ("present_change.amend_order", "CONCIERGE_ADD_CONFIRM", {"{items}": "{added_items}", "ao {order}": "ao pedido {order}"}),
    ("present_change.amend_order_total", "CONCIERGE_ADD_CONFIRM_TOTAL",
     {"{items}": "{added_items}", "ao {order}": "ao pedido {order}"}),
    ("amend_order.done", "CONCIERGE_ADD_DONE", {"{items}": "{added_items}", "{order_ref}": "{order}"}),
    # O desconto (R7): só se anuncia, nunca se pergunta (dono, 02/12/2026: "desconto só se comunica").
    ("grant_discount.done", "CONCIERGE_DISCOUNT_APPLIED", {}),
)

#: Os moldes do pedido com a frase de hoje (prévia de 22/11, "Igual"; passo 4 do pedido pelo motor).
#: O recebimento é o MESMO "Combinado" do caminho de hoje (``CONCIERGE_CART_FULFILLMENT_NOTED``,
#: ``order_closing.noted``), com os espaços do motor no lugar de ``{how}`` e ``{when}``.
FULFILLMENT_TEMPLATES = {
    "set_fulfillment.done": ("{mode}", "{date}, {window}"),
    "set_fulfillment.done_day": ("{mode}", "{date}"),
    # Derivada das aprovadas (coordenação, 23/11): a hora sem janela da grade.
    "set_fulfillment.done_time": ("{mode}", "{date} às {time}"),
    "set_fulfillment.done_date": ("para", "{date}"),
    "set_fulfillment.done_mode": ("{mode}", ""),
}
FULFILLMENT_COPY = "CONCIERGE_CART_FULFILLMENT_NOTED"
#: A sacola de agora, como a consulta de hoje a mostra quando há sacola aberta (#3876).
CART_TEMPLATE_ID = "inform.cart_now"
CART_NOW_COPY, CART_NEXT_COPY = "CONCIERGE_CART_NOW", "CONCIERGE_CART_NEXT"

#: Quem atende, dito ao cliente. O dono do compromisso é um papel interno ("operator_on_duty",
#: a fila): o cliente lê só que pediu a alguém da equipe, nunca o nome do papel.
OWNER_TEXT = "alguém da equipe"


def owner_text(value) -> str:
    return OWNER_TEXT


def deadline_text(value) -> str:
    """O prazo em hora local, como a casa fala: "hoje às 15h", "amanhã às 7h10", "24/11 às 9h"."""
    from datetime import UTC, datetime, timedelta

    from django.utils import timezone

    moment = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if timezone.is_naive(moment):
        moment = timezone.make_aware(moment, UTC)
    local = timezone.localtime(moment)
    today = timezone.localdate()
    day = {today: "hoje", today + timedelta(days=1): "amanhã"}.get(local.date()) or local.strftime("%d/%m")
    from shopman.utils.formatting import format_clock

    return f"{day} às {format_clock(local)}"


def date_text(value) -> str:
    """O dia do recebimento como no "Combinado" de hoje: "hoje", "amanhã", "24/11"."""
    from datetime import date

    from .order_closing import day_word

    return day_word(date.fromisoformat(str(value)))


#: O dia da semana por extenso, com o artigo da frase ("no domingo", "na segunda").
_WEEKDAY_SPOKEN = ("na segunda", "na terça", "na quarta", "na quinta", "na sexta", "no sábado", "no domingo")


def _spoken_day(day) -> str:
    """O dia do expediente perguntado: "hoje, 2/12", "amanhã, 3/12", "no domingo, 6/12". Sem abreviação, e a data
    sempre igual (dia/mês sem zero), para a frase dizer as duas partes do mesmo jeito (coordenação, 02/12/2026)."""
    from datetime import timedelta

    from django.utils import timezone

    from shopman.shop.services.business_calendar import shop_timezone

    today = timezone.localtime(timezone=shop_timezone()).date()
    label = "hoje" if day == today else "amanhã" if day == today + timedelta(days=1) else _WEEKDAY_SPOKEN[day.weekday()]
    return f"{label}, {day.day}/{day.month}"


def weekday_text(value) -> str:
    """O dia perguntado no expediente: "no domingo, 6/12"."""
    from datetime import date

    return _spoken_day(date.fromisoformat(str(value)))


def reopens_text(value) -> str:
    """A próxima abertura depois do dia perguntado, do mesmo jeito do dia: "na segunda, 7/12, às 9h"."""
    from datetime import datetime

    from conversational_commerce.reply import UnresolvedReference
    from django.utils import timezone
    from shopman.utils.formatting import format_clock

    from shopman.shop.services.business_calendar import shop_timezone

    if not value:
        raise UnresolvedReference("reopens")
    moment = timezone.localtime(datetime.fromisoformat(str(value)), timezone=shop_timezone())
    return f"{_spoken_day(moment.date())}, às {format_clock(moment.strftime('%H:%M'))}"  # hora-ok: contrato HH:MM


def closed_day_text(value) -> str:
    """O fechamento cadastrado que fecha o dia perguntado: "na quinta, 3/12 (Feriado municipal)", "de 7/12 a 12/12
    (Férias coletivas)"."""
    from collections.abc import Mapping
    from datetime import date

    from conversational_commerce.reply import UnresolvedReference

    if not isinstance(value, Mapping) or not value.get("from") or not value.get("to"):
        raise UnresolvedReference("closed")
    starts, ends = date.fromisoformat(str(value["from"])), date.fromisoformat(str(value["to"]))
    when = _spoken_day(starts) if starts == ends else f"de {starts.day}/{starts.month} a {ends.day}/{ends.month}"
    label = str(value.get("label") or "").strip()
    return f"{when} ({label})" if label else when


def mode_text(value) -> str:
    from .order_closing import mode_word

    return mode_word(str(value))


def window_text(value) -> str:
    """A janela pela grade da casa ("slot-15" → "a partir das 15h"); ref que a grade não conhece não vaza."""
    from shopman.shop.services.fulfillment_window import window_label

    from .order_closing import window_phrase

    return window_phrase(window_label(str(value), for_customer=True))


def time_text(value) -> str:
    """ "16:00" → "16h", "16:30" → "16h30": a hora como a casa diz (``format_clock``)."""
    from shopman.utils.formatting import format_clock

    return format_clock(str(value))


def clock_text(value) -> str:
    """O horário do expediente ("09:00" → "9h"). Sem horário no fato, a verificação segura: nunca "None"."""
    from conversational_commerce.reply import UnresolvedReference
    from shopman.utils.formatting import format_clock

    if not value:
        raise UnresolvedReference("hours")
    return format_clock(str(value))


def next_open_text(value) -> str:
    """A próxima abertura, do calendário: "hoje às 9h", "amanhã às 9h", "qui. 10/12 às 9h" (com a data depois
    de amanhã, porque "quinta" no meio das férias não diz QUAL quinta)."""
    from datetime import datetime

    from conversational_commerce.reply import UnresolvedReference

    from shopman.shop.services.business_calendar import format_deadline

    text = format_deadline(datetime.fromisoformat(str(value))) if value else ""
    if not text:
        raise UnresolvedReference("next_open")
    return text


def closure_text(value) -> str:
    """O fechamento cadastrado: "amanhã, 30/11 (Feriado municipal)", "até 09/12 (Férias coletivas)"."""
    from collections.abc import Mapping

    from conversational_commerce.reply import UnresolvedReference
    from django.utils import timezone

    from shopman.shop.services.business_calendar import format_closure, shop_timezone

    if not isinstance(value, Mapping) or not value.get("from") or not value.get("to"):
        raise UnresolvedReference("closure")
    return format_closure(dict(value), today=timezone.localtime(timezone=shop_timezone()).date())


def money_text(value) -> str:
    """ "R$ 24,00": o dinheiro como a casa escreve (o neutro do pacote é "BRL 24.00")."""
    from collections.abc import Mapping

    from shopman.utils.monetary import format_money

    # O valor do fato chega como ``FrozenMap`` (um ``Mapping``, não um ``dict``).
    if not isinstance(value, Mapping) or "price_minor" not in value:
        raise ValueError("valor sem price_minor")
    return f"R$ {format_money(int(value['price_minor']))}"


def track_text(value) -> str:
    """Onde acompanhar o pedido: a página dele no site, a partir do número (nenhum fato novo).

    Leva a capacidade do pedido (``/pedido/<ref>~<selo>``, DEV-2026-093): abre no
    navegador do WhatsApp sem pedir a entrada de novo.
    """
    from .tools import _order_page_path_for_ref, _storefront_base_url

    return f"{_storefront_base_url()}{_order_page_path_for_ref(str(value))}"


#: As frases da consulta de hoje (``tools.render_result("order_status")``), as mesmas palavras.
ORDERS_NONE = "Não encontrei pedidos para este acesso."
ORDER_NOT_FOUND = "Não achei o pedido {order} para este cliente."


def orders_text(value) -> str:
    """A situação do pedido como a consulta de hoje a diz, linha por linha (``inform.orders``).

    "Pedido R1, de 17/11 às 9h: <título>. <mensagem> Total: R$ 24,00." e "Acompanhar: <endereço>", do fato da porta
    (``read_order`` com a frase do momento da página do pedido). Sem pedido, as frases de hoje."""
    from collections.abc import Mapping
    from datetime import datetime

    from shopman.utils.formatting import format_local

    from .tools import _sentence

    orders = value.get("orders") if isinstance(value, Mapping) else None
    if not isinstance(orders, (list, tuple)):
        raise ValueError("situação sem a lista de pedidos")
    if not orders:
        return ORDER_NOT_FOUND.format(order=value["asked"]) if value.get("asked") else ORDERS_NONE
    rows = []
    for order in orders:
        created = str(order.get("created_at") or "")
        when = (f", de {format_local(datetime.fromisoformat(created.replace('Z', '+00:00')), '%d/%m {clock}')}"
                if created else "")
        parts = [_sentence(order.get("title")), _sentence(order.get("message"))]
        if isinstance(order.get("total"), Mapping):
            parts.append(f"Total: {money_text(order['total'])}.")
        rows.append(f"Pedido {order['ref']}{when}: " + " ".join(part for part in parts if part))
        rows.extend(_conduct_rows(order))
        if order.get("order_url"):
            rows.append(f"Acompanhar: {order['order_url']}")
    return "\n".join(rows)


def payment_form_text(value) -> str:
    """A forma de pagar como entra na frase de pagar de novo: "Pix", "cartão" (``tools.PAYMENT_FORM_WORDS``)."""
    from .tools import PAYMENT_FORM_WORDS

    if str(value) not in PAYMENT_FORM_WORDS:
        raise ValueError(f"forma sem palavra da casa: {value!r}")
    return PAYMENT_FORM_WORDS[str(value)]


def skipped_text(value) -> str:
    """O que ficou de fora do pedido remontado, pelo nome do cardápio: "Croissant, Baguete"."""
    from shopman.offerman.models import Product

    from .tools import _display_name

    skus = [sku for sku in str(value).split(",") if sku]
    names = dict(Product.objects.filter(sku__in=skus).values_list("sku", "name"))
    return ", ".join(_display_name(names.get(sku) or sku) for sku in skus)


def _conduct_rows(order) -> list[str]:
    """O Pix e as ações do pedido, nas linhas da consulta de hoje (OC-05, OC-10, X3): o aviso do código (que vai
    sozinho na mensagem seguinte, ``inform.copy_text``), a página que se abre e o que a Nice faz pela conversa."""
    from datetime import datetime

    from django.utils import timezone
    from shopman.utils.formatting import format_local

    from .tools import (
        AMEND_OFFER,
        CONVERSATION_EQUIVALENTS,
        OFFER_GESTURES,
        PIX_CODE_FOLLOWS,
        PIX_SENT_AGAIN,
        _opens_as_page,
        _storefront_base_url,
    )

    rows = []
    sent = str(order.get("pix_sent_at") or "")
    if sent and order.get("pix_code"):
        moment = datetime.fromisoformat(sent.replace("Z", "+00:00"))
        when = (format_local(moment, "às {clock}") if timezone.localdate(moment) == timezone.localdate()
                else format_local(moment, "em %d/%m, às {clock}"))
        rows.append(PIX_SENT_AGAIN.format(when=when))
    elif order.get("pix_code"):
        rows.append(PIX_CODE_FOLLOWS)
    actions = [dict(action) for action in order.get("actions") or ()]
    for action in actions:
        if action.get("ref") in OFFER_GESTURES:
            continue  # cancelar sai junto das alterações, numa linha só (abaixo)
        if _opens_as_page(action):
            href = str(action["href"])
            if href.startswith("/") and not href.startswith("//"):
                href = _storefront_base_url() + href
            rows.append(f"{action['label']}: {href}")
        elif CONVERSATION_EQUIVALENTS.get(action.get("ref")):
            rows.append(CONVERSATION_EQUIVALENTS[action["ref"]])
    offers = sorted((a["ref"] for a in actions if a.get("ref") in OFFER_GESTURES), key=lambda ref: ref == "cancel_order")
    if len(offers) == 1:
        rows.append(CONVERSATION_EQUIVALENTS[offers[0]])
    elif offers:
        gestures = [OFFER_GESTURES[ref] for ref in offers]
        rows.append(AMEND_OFFER.format(gestures=", ".join(gestures[:-1]) + " ou " + gestures[-1]))
    return rows


def method_text(value) -> str:
    """A forma escolhida como a casa a escreve: "Pix", "Cartão (link seguro)"."""
    from .tools import PAYMENT_LABELS

    if str(value) not in PAYMENT_LABELS:
        raise ValueError("forma de pagamento que a casa não conhece")
    return PAYMENT_LABELS[str(value)]


def payment_options_text(value) -> str:
    """As formas do canal para a pergunta: "Pix ou Cartão (link seguro)".

    Sem os números do fechamento de hoje ("1) Pix; 2) …"): pelo motor, o "1" não é lido como a
    primeira opção (o leitor não vê a pergunta), e lista numerada que não se responde por número
    seria promessa falsa.
    """
    if not isinstance(value, (list, tuple)) or not value:
        raise ValueError("opções sem lista")
    labels = [method_text(option) for option in value]
    return labels[0] if len(labels) == 1 else f"{', '.join(labels[:-1])} ou {labels[-1]}"


def done_text(value) -> str:
    """O recibo de sucesso dito como a casa diz: "Pronto"."""
    return "Pronto" if str(value) == "success" else str(value)


def noted_text(value) -> str:
    """O recebimento anotado, dito como a casa diz o "Combinado" do recebimento."""
    return "Combinado" if str(value) == "success" else str(value)


def reading_words(value) -> str:
    """A leitura em dúvida nas palavras do "Combinado" (ADR-051): "retirada amanhã às 16h", "para amanhã", "Pix".

    Só o recebimento e a forma de pagamento se dizem de volta. Outro ato (o endereço, que nunca vem em texto na
    leitura; a sacola) não tem palavras aprovadas: ``UnresolvedReference``, a verificação segura a mensagem e
    responde o caminho de hoje.
    """
    from collections.abc import Mapping

    from conversational_commerce.reply import UnresolvedReference

    acts = value.get("acts") if isinstance(value, Mapping) else None
    said = []
    for act in acts or ():
        fields = dict(act.get("fields") or {})
        if act.get("act") == "choose_fulfillment":
            words = [mode_text(fields["mode"])] if fields.get("mode") else (["para"] if fields.get("date") else [])
            if fields.get("date"):
                words.append(date_text(fields["date"]))
            if fields.get("time"):
                words.append(f"às {time_text(fields['time'])}")
            if words:
                said.append(" ".join(words))
                continue
        elif act.get("act") == "choose_payment" and fields.get("method"):
            said.append(method_text(fields["method"]))
            continue
        raise UnresolvedReference(str(act.get("act")))
    if not said:
        raise UnresolvedReference("reading")
    return ", ".join(said)


def items_text(value) -> str:
    """As linhas da sacola como hoje (``tools.render_result``): "2 × “Croissant”: R$ 24,00"."""
    from decimal import Decimal

    from .tools import _display_name

    rows = []
    for line in value:
        quantity = Decimal(str(line["quantity"]))
        shown = int(quantity) if quantity == quantity.to_integral_value() else quantity
        rows.append(f"{shown} × {_display_name(line.get('name') or line['ref'])}: {money_text(line['line_total'])}")
    return "\n".join(rows)


def elsewhere_text(value) -> str:
    """Onde a sacola está, como a Nice dizia (``tools.cart_moved_away``): "no site", ou "no canal X"."""
    from .tools import _storefront_ref

    return "no site" if str(value) == _storefront_ref() else f"no canal {value}"


def count_text(value) -> str:
    """Quanto há na sacola de lá, como a cliente conta: "2 itens", "1 item", "2 produtos" (``items_phrase``)."""
    from types import SimpleNamespace

    from shopman.shop.projections.cart import items_phrase

    return items_phrase(SimpleNamespace(items_count=value.get("items"), lines_count=value.get("lines")))


def arrived_text(value) -> str:
    """A sacola do site chegou: a frase de chegada de sempre (``cart_arrival``)."""
    from .cart_arrival import ARRIVED, ARRIVED_AGAIN

    return ARRIVED_AGAIN if str(value) == "again" else ARRIVED


def changes_text(value) -> str:
    """O que mudou na passagem, uma linha por diferença, como a chegada de sempre (``cart_arrival``)."""
    from shopman.storefront.presentation.cart import transfer_difference_lines

    from .effect_site import changes_of

    return "\n".join(f"• {line}" for line in transfer_difference_lines(changes_of(value)))


def fulfillment_text(value) -> str:
    """O começo da linha do recebimento: "Retirada" ou "Entrega" (o dia e a janela vêm das condições)."""
    from collections.abc import Mapping

    mode = value.get("mode") if isinstance(value, Mapping) else None
    return {"pickup": "Retirada", "delivery": "Entrega"}.get(str(mode), "")


def _no_address(ref) -> dict:
    """Sem conversa, nenhuma referência de endereço se resolve (o motor segura a mensagem)."""
    from conversational_commerce.reply import UnresolvedReference

    raise UnresolvedReference(str(ref))


def address_resolver(conversation):
    """O endereço da entrega pela referência, SÓ o da sacola desta conversa (spec 06, formatador de referência).

    Devolve o endereço estruturado gravado na sacola; outra referência, sacola sem endereço ou leitura
    que falha levantam ``UnresolvedReference``, e a verificação segura a mensagem. O texto existe só aqui,
    no envio.
    """
    from conversational_commerce.reply import UnresolvedReference

    def resolve(ref) -> dict:
        from shopman.orderman.models import Session

        from shopman.shop.conversational.commerce_read import address_ref

        key = getattr(conversation, "session_key", "") or ""
        if not key or not str(ref).startswith(f"address:{key}:"):
            raise UnresolvedReference(str(ref))
        try:
            session = Session.objects.filter(session_key=key).first()
        except Exception as exc:  # noqa: BLE001 - a fonte que falha segura a mensagem
            raise UnresolvedReference(str(ref)) from exc
        data = (session.data if session is not None else None) or {}
        if str(ref) != address_ref(key, data):
            raise UnresolvedReference(str(ref))  # o endereço mudou desde a referência: nunca diz o novo no lugar
        structured = data.get("delivery_address_structured")
        if not isinstance(structured, dict) or not data.get("delivery_address"):
            raise UnresolvedReference(str(ref))
        return {**structured, "formatted_address": str(data["delivery_address"])}

    return resolve


def address_text(resolve):
    """ "Rua das Flores, 120": a rua e o número, como o cliente reconhece o endereço que deu."""
    def text(value) -> str:
        from .tools import _display_text

        found = resolve(value)
        street = ", ".join(part for part in (str(found.get("route") or ""), str(found.get("street_number") or ""))
                           if part)
        return _display_text(street or found["formatted_address"])

    return text


def conditions_text(value, resolve=_no_address) -> str:
    """O resto do recebimento e o pagamento, como no resumo de hoje.

    ": segunda-feira, 23/11, a partir das 15h" (o dia e a janela da grade da casa); na entrega, o
    endereço e a taxa em linhas próprias; e "Pagamento: Pix.". Sem dia, sem o dia.
    """
    from shopman.shop.services.fulfillment_window import window_label

    from .tools import PAYMENT_LABELS, _summary_when

    found = dict(value or {})
    text = ""
    if found.get("fulfillment_date"):
        slot = found.get("fulfillment_window")
        label = window_label(str(slot), for_customer=True) if slot else ""
        if found.get("fulfillment_time"):
            # A hora que o cliente disse, dentro da janela gravada: "às 16h", não "a partir das 15h" (24/11).
            label = f"às {time_text(found['fulfillment_time'])}"
        text = f": {_summary_when(str(found['fulfillment_date']), label)}"
    if found.get("delivery_address"):
        from .tools import _display_text

        text += f"\n{_display_text(resolve(found['delivery_address'])['formatted_address'])}"
    if found.get("delivery_fee"):
        text += f"\nEntrega: {money_text({'price_minor': int(found['delivery_fee'])})}"
    method = PAYMENT_LABELS.get(str(found.get("payment_method") or ""), "")
    if method:
        text += f"\nPagamento: {method}."
    return text


def money_facts_text(value) -> str:
    """O dinheiro do acréscimo feito, na frase do balcão (``order_edit.money_phrase``), a partir dos fatos que o
    recibo leva (``total=…,kind=…``)."""
    from shopman.shop.services.order_edit import money_phrase

    facts = dict(part.split("=", 1) for part in str(value).split(",") if "=" in part)
    return money_phrase(facts) if "total" in facts else ""


def nice_formatters(conversation=None, *, resolve_address=None) -> dict:
    """Os formatadores da Nice. Com a conversa, os de referência resolvem o endereço DELA (e só dela).

    ``resolve_address``: outro resolvedor da referência do endereço, para o ensaio (o mundo de memória não tem
    sacola gravada); no ar, nunca.
    """
    from functools import partial

    from conversational_commerce.engine.format import DEFAULT_FORMATTERS

    # O dinheiro do pacote, em reais ("before" e "after": o total de antes e o de agora do desconto).
    money = dict.fromkeys(("price", "price_a", "price_b", "total", "before", "after", "balance"),
                          money_text)
    return {**DEFAULT_FORMATTERS, **money, "track": track_text, "done": done_text, "noted": noted_text,
            "items": items_text, "orders": orders_text,
            "fulfillment": fulfillment_text, "conditions": conditions_text, "owner": owner_text,
            "deadline": deadline_text,
            "date": date_text, "day": weekday_text, "reopens": reopens_text, "closed": closed_day_text,
            "opens": clock_text, "closes": clock_text, "next_open": next_open_text, "closure": closure_text,
            "available_from": clock_text, "money": money_facts_text,
            "mode": mode_text, "window": window_text, "time": time_text,
            "method": method_text, "payment_method": payment_options_text,
            "wanted": payment_form_text, "current": payment_form_text, "skipped": skipped_text, "reading": reading_words,
            "delivery_address_details": address_words_text, "delivery_time_slot": pickup_slots_text(conversation),
            "delivery_window": delivery_windows_text(conversation),
            "elsewhere": elsewhere_text, "count": count_text, "subtotal": money_text, "arrived": arrived_text,
            "changes": changes_text,
            **_address_formatters(conversation, partial, resolve_address)}


def labels_in_sentence(labels: list[str], *, before: str = "", closes: bool = False) -> str:
    """Os rótulos da grade encaixados numa frase, pela posição do espaço (regra do dono, coordenação 24/11).

    Em início de frase (no começo do texto, ou depois de ".", "?" ou "!"), o primeiro rótulo vai com maiúscula;
    no meio, minúsculo; os demais, sempre minúsculos. ``closes``: a lista termina a frase sem pontuação, e ganha
    o ponto final. O rótulo da grade e o site não mudam.
    """
    from .order_closing import spoken_hours

    opens = not before.strip() or before.rstrip()[-1] in ".?!"
    lowered = [spoken[:1].lower() + spoken[1:] for spoken in (spoken_hours(label) for label in labels)]
    if opens and lowered:
        lowered[0] = lowered[0][:1].upper() + lowered[0][1:]
    text = lowered[0] if len(lowered) == 1 else f"{', '.join(lowered[:-1])} ou {lowered[-1]}"
    return f"{text}." if closes and not text.endswith((".", "?", "!")) else text


def _slot_position(key: str, slot: str) -> dict:
    """Onde o espaço está na frase da Nice: o texto antes dele e se ele a termina (para ``labels_in_sentence``)."""
    from .service import copy_message

    text = (copy_message(key) or "").strip()
    index = text.find(slot)
    if index < 0:
        return {}
    return {"before": text[:index], "closes": not text[index + len(slot):].strip()}


def delivery_windows_text(conversation):
    """As janelas de entrega do dia, as mesmas da loja on-line (``annotate_delivery_windows_for_checkout``), sem
    números. Sem janela que sirva, segura (``UnresolvedReference``) e o caminho de hoje responde."""
    def text(value) -> str:
        from collections.abc import Mapping

        from conversational_commerce.reply import UnresolvedReference
        from shopman.orderman.models import Session

        from shopman.storefront.services.pickup_slots import annotate_delivery_windows_for_checkout

        if isinstance(value, (list, tuple)):
            labels = [str(label) for label in value if label]
        else:
            day = str(value.get("date") or "") if isinstance(value, Mapping) else ""
            if not day or conversation is None:
                raise UnresolvedReference("janela sem dia")
            session = Session.objects.filter(session_key=getattr(conversation, "session_key", "") or "").first()
            skus = [str(item.get("sku")) for item in ((session.items if session is not None else None) or [])]
            windows = annotate_delivery_windows_for_checkout(skus, delivery_date=day,
                                                             channel_ref=conversation.channel_ref).get("windows") or []
            labels = [str(w.get("label")) for w in windows if w.get("enabled") and w.get("label")]
        if not labels:
            raise UnresolvedReference("nenhuma janela no dia")
        return labels_in_sentence(labels, **_slot_position("CONCIERGE_ENGINE_ASK_DELIVERY_WINDOW", "{delivery_window}"))

    return text


def pickup_slots_text(conversation):
    """Os horários de retirada do dia, como a pergunta de hoje os oferece: os da grade anotada do checkout que
    a sacola ainda alcança, sem números ("9h às 12h ou 15h às 18h"; o "1" não se lê como a primeira opção).

    Sem horário que sirva, levanta ``UnresolvedReference``: a mensagem segura e o caminho de hoje diz que não há
    horário no dia. A lista já pronta (o fato do ensaio, de memória) se diz como veio.
    """
    def text(value) -> str:
        from collections.abc import Mapping

        from conversational_commerce.reply import UnresolvedReference
        from shopman.orderman.models import Session

        from shopman.storefront.services.pickup_slots import annotate_slots_for_checkout

        if isinstance(value, (list, tuple)):
            labels = [str(label) for label in value if label]
        else:
            day = str(value.get("date") or "") if isinstance(value, Mapping) else ""
            if not day or conversation is None:
                raise UnresolvedReference("horário sem dia")
            session = Session.objects.filter(session_key=getattr(conversation, "session_key", "") or "").first()
            skus = [str(item.get("sku")) for item in ((session.items if session is not None else None) or [])]
            annotated = annotate_slots_for_checkout(skus, delivery_date=day, channel_ref=conversation.channel_ref)
            labels = [str(slot.get("label")) for slot in annotated.get("pickup_slots", [])
                      if slot.get("enabled") and slot.get("label")]
        if not labels:
            raise UnresolvedReference("nenhum horário no dia")
        return labels_in_sentence(labels, **_slot_position("CONCIERGE_CLOSE_ASK_SLOT", "{options}"))

    return text


def address_words_text(value) -> str:
    """ "o número (ou S/N) e o CEP": o que falta no endereço, como a pergunta de hoje (``address.question``)."""
    from shopman.shop.services.delivery_fiscal_identity import join_words

    if not isinstance(value, (list, tuple)) or not value:
        raise ValueError("lacunas sem lista")
    return join_words([str(word) for word in value])


def _address_formatters(conversation, partial, resolve_address=None) -> dict:
    resolve = resolve_address or (address_resolver(conversation) if conversation is not None else _no_address)
    return {"address": address_text(resolve), "conditions": partial(conditions_text, resolve=resolve),
            "delivery_address_saved": saved_address_text(conversation),
            "delivery_address_saved_options": saved_addresses_text(conversation)}


def _saved_of(conversation, ref: str):
    """O endereço do cadastro pela referência opaca: só o desta conversa (a referência presa à sacola dela, o
    cadastro do cliente dela) e só se ainda é o que a referência resume. Qualquer outra coisa levanta
    ``UnresolvedReference``, e a mensagem segura (spec 06)."""
    from conversational_commerce.reply import UnresolvedReference

    from shopman.shop.conversational.commerce_read import parse_saved_address_ref, saved_address_digest

    from .address import saved_addresses, short_line

    key = getattr(conversation, "session_key", "") or ""
    parsed = parse_saved_address_ref(ref, key) if conversation is not None else None
    if parsed is None:
        raise UnresolvedReference(ref)
    chosen = next((saved for saved in saved_addresses(conversation.customer_ref or "")
                   if str(saved.pk) == parsed[0]), None)
    if chosen is not None and saved_address_digest(key, chosen) != parsed[1]:
        chosen = None  # o endereço mudou: nunca se diz outro no lugar
    if chosen is None or not short_line(chosen):
        raise UnresolvedReference(ref)
    return chosen


def saved_address_text(conversation):
    """O endereço do cadastro que a oferta diz ("Rua X, 120 - Centro"), pela referência opaca da primeira opção.
    O texto existe só no envio."""
    def text(value) -> str:
        from .address import short_line

        options = list(value) if isinstance(value, (list, tuple)) else [value]
        return short_line(_saved_of(conversation, str(options[0]) if options else ""))

    return text


def saved_addresses_text(conversation):
    """Todos os endereços do cadastro que o fato oferece, como a lista de hoje (``address.saved_listing``): a
    etiqueta (se houver) e a rua, separados por ponto e vírgula. Um que não se resolve segura a mensagem inteira."""
    def text(value) -> str:
        from .address import saved_tag, short_line

        options = list(value) if isinstance(value, (list, tuple)) else [value]
        rows = []
        for ref in options:
            saved = _saved_of(conversation, str(ref))
            rows.append(f"{saved_tag(saved)}: {short_line(saved)}" if saved_tag(saved) else short_line(saved))
        if not rows:
            from conversational_commerce.reply import UnresolvedReference

            raise UnresolvedReference("")
        return "; ".join(rows)

    return text

ENVIRONMENT = "live"


def nice_templates() -> dict[str, Template]:
    """Os moldes da Nice, com a frase da copy de hoje. A copy que não vira molde válido fica fora."""
    from .service import copy_message

    package = templates()
    found: dict[str, Template] = {}
    for template_id, key in NICE_TEMPLATE_COPY.items():
        base = package[template_id]
        text = (copy_message(key) or "").strip()
        try:
            found[template_id] = Template(template_id, f"nice:{key}", base.move, text, dict(base.slots))
        except ValueError:
            logger.warning("concierge.turn_framework.template_refused template=%s key=%s", template_id, key)
    found.update(_order_templates(package, copy_message))
    found.update(_safety_templates(package, copy_message))
    for template_id, key, renames in RENAMED_TEMPLATES:
        text = (copy_message(key) or "").strip()
        for today, engine in renames.items():
            text = text.replace(today, engine)
        try:
            base = package[template_id]
            found[template_id] = Template(template_id, f"nice:{key}", base.move, text, dict(base.slots))
        except (KeyError, ValueError):
            logger.warning("concierge.turn_framework.template_refused template=%s key=%s", template_id, key)
    for template_id, key, today_slot, slot in PAYMENT_TEMPLATES:
        text = (copy_message(key) or "").strip()
        if today_slot not in text:
            continue
        try:
            base = package[template_id]
            found[template_id] = Template(template_id, f"nice:{key}", base.move, text.replace(today_slot, slot),
                                          dict(base.slots))
        except (KeyError, ValueError):
            logger.warning("concierge.turn_framework.template_refused template=%s key=%s", template_id, key)
    return found


def _safety_templates(package, copy_message) -> dict[str, Template]:
    """Os moldes da alergia com as frases aprovadas de hoje. Frase que perdeu um espaço fica fora (o turno segura)."""
    offer = (copy_message(SAFETY_OFFER_COPY) or "").strip()
    found: dict[str, Template] = {}
    for template_id, (line_key, slots) in SAFETY_TEMPLATES.items():
        line = (copy_message(line_key) or "").strip() if line_key else ""
        if not offer or (line_key and not all(today in line for today in slots)):
            continue
        for today, slot in slots.items():
            line = line.replace(today, slot)
        text = "\n\n".join(part for part in (line, "{notice}", offer) if part)
        base = package[template_id]
        try:
            found[template_id] = Template(template_id, f"nice:{line_key or SAFETY_OFFER_COPY}", base.move, text,
                                          dict(base.slots))
        except ValueError:
            logger.warning("concierge.turn_framework.template_refused template=%s key=%s", template_id, line_key)
    return found


def handoff_triage(reason: str | None):
    """A triagem do encaminhamento, para o cartão ir ao lugar certo: outra mesa (``desk_<mesa>``) ou o pedido de pessoa
    (``customer_request``, o título dele); ``None`` nos outros motivos, que seguem o cartão de "cliente esperando
    atendente"."""
    from .triage import DEFAULT_LABELS, ROUTES, Triage

    if str(reason or "") == "customer_request":
        # O pedido de pessoa: o cartão diz que ela pediu a equipe (o título por intenção, ``handoff_cards``).
        from .triage import NOW, TEAM

        return Triage(intent="human", urgency=NOW, destination=TEAM,
                      summary="Cliente pediu para falar com alguém da equipe", source="framework")
    intent = DESK_INTENTS.get(str(reason or ""))
    if intent is None:
        return None
    destination, urgency = ROUTES[intent]
    return Triage(intent=intent, urgency=urgency, destination=destination,
                  summary=f"A Concierge encaminhou: {DEFAULT_LABELS.get(intent, intent)}.", source="framework")


def _order_templates(package, copy_message) -> dict[str, Template]:
    """Os moldes do pedido com a frase de hoje. Copy que não vira molde válido fica fora (e o turno, no caminho de hoje).

    O molde da casa tem os MESMOS espaços do pacote (``Engine.__post_init__``). Por isso o "total
    mudou" de hoje, que não diz o total, não vira molde: o do pacote mostra ``{total}``.
    """
    import re

    found: dict[str, Template] = {}
    # "O que pedi?" com a sacola aberta (#3876): a MESMA resposta de hoje (``intents``, STATUS com sacola), feita das
    # frases aprovadas: "Sua sacola de agora:", as linhas e o total da sacola, e "Quer mais alguma coisa?…".
    now, following = ((copy_message(key) or "").strip() for key in (CART_NOW_COPY, CART_NEXT_COPY))
    if now and following and package.get(CART_TEMPLATE_ID) is not None:
        try:
            found[CART_TEMPLATE_ID] = Template(CART_TEMPLATE_ID, f"nice:{CART_NOW_COPY}", "inform",
                                               f"{now}\n{{items}}\nTotal: {{total}}\n{following}",
                                               dict(package[CART_TEMPLATE_ID].slots))
        except ValueError:
            logger.warning("concierge.turn_framework.template_refused template=%s key=%s", CART_TEMPLATE_ID, CART_NOW_COPY)
    noted = (copy_message(FULFILLMENT_COPY) or "").strip()
    for template_id, (how, when) in FULFILLMENT_TEMPLATES.items():
        base = package.get(template_id)
        text = re.sub(r"\s+([.,])", r"\1", noted.replace("{how}", how).replace("{when}", when)).strip()
        if base is None or "{how}" not in noted or "{when}" not in noted:
            continue
        try:
            found[template_id] = Template(template_id, f"nice:{FULFILLMENT_COPY}", base.move, text, dict(base.slots))
        except ValueError:
            logger.warning("concierge.turn_framework.template_refused template=%s key=%s", template_id, FULFILLMENT_COPY)
    return found


class NiceRules:
    """As regras locais da Nice no lugar das de teste do pacote (que são em inglês).

    O motor lê a mensagem por estas regras só no portão (cortesia sozinha não chama o leitor) e
    na queda (teto de chamadas, leitor fora). É a MESMA leitura por regra do caminho de hoje
    (``intents.local_acts``), no vocabulário fechado do framework (``ports.ACT_MAP``). Só dá
    o nome do ato: produto, quantidade e dia vêm do leitor da Nice (``model_reader.NiceReader``).
    """

    def read(self, text: str) -> tuple[str, ...]:
        from .channel_reading import channel_acts
        from .local_reader import local_acts
        from .ports import ACT_MAP

        passage = tuple(act["act"] for act in channel_acts(text or ""))
        if passage:
            return passage  # a passagem lida responde sozinha (OC-18), como o leitor local
        found = tuple(dict.fromkeys(ACT_MAP.get(act.act, "unknown") for act in local_acts(text or "")))
        return tuple(act for act in found if act != "unknown")

    def risk_acts(self, text: str) -> tuple[str, ...]:
        return tuple(act for act in self.read(text) if act == "complain")


def subject_for(conversation):
    """O sujeito do turno: a conversa, com a sacola dela. Identidade nunca acima do transporte."""
    from .ports import new_cart_ref, open_cart_key, subject_of

    def subject(ctx: TrustedContext, event) -> Subject:
        # Sem sacola ainda, o alvo é a sacola nova da conversa: o primeiro pedido pelo motor tem
        # onde cair, e ela só nasce no efeito (nunca na leitura nem na sombra).
        # A sacola fechada (aceita no site, virou pedido, venceu) não é mais o alvo: o próximo pedido cai na sacola
        # nova. Só se lê aqui; quem esquece o ponteiro é a ferramenta da sacola (``tools._open_session``).
        return Subject(subject_ref=subject_of(conversation.pk), identity_evidence=tuple(event.identity_evidence),
                       cart_ref=open_cart_key(conversation) or new_cart_ref(conversation.pk))

    return subject


def _sells_now(conversation) -> bool:
    """O canal da conversa está ligado no Gestor (``channel_switch``); sem canal conhecido, vale a regra de sempre."""
    from shopman.shop.services.channel_switch import is_channel_active

    from .service import config

    channel_ref = str(getattr(conversation, "channel_ref", "") or config().get("channel_ref") or "")
    return not channel_ref or is_channel_active(channel_ref)


def build_engine(conversation, *, environment: str = ENVIRONMENT, channel=None,
                 classes: frozenset[str] | None = None, said: str = "") -> Engine | None:
    """O motor com as portas e os livros duráveis do Shopman para esta conversa, ou ``None``.

    ``classes``: as classes de ação do perfil; sem elas, as que a loja ligou (``profile.live_classes``).
    ``said``: a fala do turno, para saber de qual pedido o cliente fala (``subject_order``).
    """
    from shopman.shop.conversational.clock import ShopmanClock
    from shopman.shop.conversational.commerce_execute import ShopmanCommerceExecute
    from shopman.shop.conversational.commerce_read import ShopmanCommerceRead
    from shopman.shop.conversational.ledgers import (
        commitment_ledger,
        exposure_ledger,
        memory_store,
        receipt_ledger,
    )
    from shopman.shop.conversational.outcomes import ShopmanOutcomes
    from shopman.shop.conversational.store import ShopmanStore
    from shopman.storefront.presentation.allergen_language import AllergenLanguage
    from shopman.storefront.presentation.public_information import PublicFAQKnowledge

    from .effect_site import ConciergeEffectSite
    from .model_reader import NiceReader
    from .order_changes import NiceOrderChanges
    from .ports import (
        ConversationCartsElsewhere,
        ConversationOwnership,
        nice_channel,
        present_order,
        resolve_text,
        subject_of,
    )
    from .profile import build_profile, live_classes
    from .staff_port import NiceStaff
    from .tools import ToolContext

    channel = channel or nice_channel()
    if channel is None:
        return None
    classes = live_classes() if classes is None else classes
    if not _sells_now(conversation):
        # O canal desligado no Gestor: a Nice segue respondendo, mas não monta pedido, não fecha, não dá desconto e
        # não mexe em pedido feito (a classe "pedido" sai do perfil; o motor diz a limitação). O commit recusaria
        # de qualquer jeito; aqui a conversa não chega a prometer.
        classes = frozenset(classes) - {"order"}
    profile = build_profile(environment=environment, classes=classes)
    ctx = TrustedContext(tenant=profile.tenant, environment=environment, subject=subject_of(conversation.pk))
    if conversation.pk and conversation.state == conversation.State.ACTIVE:
        _back_from_the_team(conversation, ctx)
    bodies: dict[str, str] = {}
    channel = replace(channel, bodies=bodies, handoffs=[])
    channel_ref = conversation.channel_ref or "whatsapp"
    ports = Ports(
        channel=channel, model=NiceReader(),
        commerce_read=ShopmanCommerceRead(channel_ref=channel_ref, ownership=ConversationOwnership(),
                                          knowledge_source=PublicFAQKnowledge(), order_presenter=present_order,
                                          safety_language=AllergenLanguage(),
                                          order_changes=NiceOrderChanges(conversation, channel_ref, said),
                                          elsewhere_source=ConversationCartsElsewhere(conversation, channel_ref)),
        commerce_execute=ShopmanCommerceExecute(site=ConciergeEffectSite(
            ToolContext(conversation=conversation, channel_ref=channel_ref))),
        staff=NiceStaff(), store=ShopmanStore(), clock=ShopmanClock(ctx), outcomes=ShopmanOutcomes())
    return Engine(ports, profile, rules=NiceRules(), resolve_content=resolve_text, subject_of=subject_for(conversation),
                  house_templates=nice_templates(), house_voice_only=True, bodies=bodies,
                  formatters=nice_formatters(conversation),
                  ledger=receipt_ledger(ctx), commitments=commitment_ledger(ctx),
                  memory=memory_store(ctx, subject_of(conversation.pk)), exposures=exposure_ledger(ctx))


#: O recuo da casa depois de um efeito feito cuja resposta segurou: diz só o que o recibo sustenta (foi
#: anotado) e promete a confirmação, que a equipe cumpre pelo cartão (``EFFECT_HELD_ALERT``).
EFFECT_HELD_COPY = "CONCIERGE_ENGINE_EFFECT_HELD"
EFFECT_HELD_ALERT = "concierge_effect_unconfirmed"
#: O prazo da promessa "já te confirmo": o cartão conta até ele no sino do Gestor.
EFFECT_HELD_MINUTES = 10


def send_voiced_parts(conversation, result, voice: frozenset[str]) -> bool:
    """Rede de segurança: depois do efeito, a parte cujo molde não tem frase da Nice CAI, e o resto sai. A resposta
    inteira que parou porque o cliente escreveu no meio (``revoked``) também sai: a sacola já mudou.

    Só quando o único achado é esse (``template_not_in_voice``) e há parte com voz. Qualquer outro achado
    (referência que não resolve, número sem lastro) segura a mensagem inteira, e quem responde é o recuo.
    """
    from . import house_rules, service

    reply = getattr(result, "reply", None)
    findings = list(reply.verification.findings) if reply is not None else []
    stopped = getattr(result, "outcome", "") == "revoked" and type(conversation).objects.filter(pk=conversation.pk, state="active").exists()
    if reply is None or not (findings or stopped) or any(f.code != "template_not_in_voice" for f in findings):
        return False
    voiced = [part for part in reply.verification.parts if part.template_id in voice]
    if not voiced:
        return False
    actions = {command.action for command in result.commands}
    receipts = frozenset({house_rules.ORDER} if "commit_order" in actions else {house_rules.CART})
    decision = getattr(result.decision, "decision_id", "") or ""
    logger.warning("concierge.turn_framework.voiced_parts conversation=%s dropped=%s", conversation.pk,
                   [part.template_id for part in reply.verification.parts if part.template_id not in voice])
    sent = service.send_out_of_turn(conversation, "\n\n".join(part.text for part in voiced), receipts=receipts,
                                    send_key=f"voiced:{decision}")
    return sent is not None


def send_house_extras(conversation, result, engine) -> None:
    """As mensagens que a casa monta ao lado do efeito, como no caminho de hoje (``ToolContext.extra_replies``).

    O pedido com Pix: o ``place_order`` põe o copia-e-cola numa mensagem SEPARADA, para o cliente copiar sem
    ruído (``tools._placed_result``). Pelo motor, quem chama o ``place_order`` é o sítio, com o contexto dele, e
    a resposta do motor é só o texto do molde; sem isto, o Pix ficava no contexto e o cliente nunca o recebia.
    Saem depois da resposta, pelo envio de hoje, uma chave por mensagem (o reenvio nunca duplica).
    """
    from . import house_rules, service

    site = getattr(getattr(engine.ports, "commerce_execute", None), "site", None)
    extras = [str(text) for text in getattr(getattr(site, "tool_context", None), "extra_replies", None) or []
              if str(text or "").strip()]
    decision = getattr(result.decision, "decision_id", "") or ""
    for index, text in enumerate(extras):
        sent = service.send_out_of_turn(conversation, text, receipts=frozenset({house_rules.ORDER}),
                                        send_key=f"extra:{decision}:{index}")
        if sent is None:
            logger.warning("concierge.turn_framework.extra_unsent conversation=%s index=%s", conversation.pk, index)


def answer_after_effect(conversation, result) -> None:
    """Efeito feito e resposta segurada: o cliente ouve o recuo, e a equipe recebe o cartão com prazo."""
    from datetime import timedelta

    from django.utils import timezone

    from shopman.shop.services.observability import create_operator_alert

    from . import house_rules, service

    actions = sorted({command.action for command in result.commands})
    decision = getattr(result.decision, "decision_id", "") or ""
    # O cartão antes da frase que promete a equipe: se o processo cair entre os dois, a promessa não fica sem ninguém.
    create_operator_alert(
        type=EFFECT_HELD_ALERT, severity="warning",
        message=(f"A Concierge fez {', '.join(actions)} e não conseguiu confirmar ao cliente. "
                 "Confirme os detalhes por aqui."),
        stamp_dedupe=False, order_ref=getattr(conversation, "last_order_ref", "") or "",
        conversation_id=conversation.pk, owner_role="atendimento",
        respond_by=timezone.now() + timedelta(minutes=EFFECT_HELD_MINUTES),
    )
    text = (service.copy_message(EFFECT_HELD_COPY) or "").strip()
    sent = None
    if text:
        receipts = frozenset({house_rules.ORDER} if "commit_order" in actions else {house_rules.CART})
        sent = service.send_out_of_turn(conversation, text, receipts=receipts, send_key=f"held:{decision}")
    if sent is None:
        logger.warning("concierge.turn_framework.held_after_effect_unsent conversation=%s", conversation.pk)


def _findings(result) -> list[str]:
    reply = getattr(result, "reply", None)
    return [f.code for f in reply.verification.findings] if reply is not None else []


def _raw(message) -> dict:
    return {**(message.envelope or {}), "message_ref": message.pk}


def _bubbles(conversation, inbound) -> list[dict]:
    """As bolhas do turno, na ordem, para o RECEBER do motor, que as lê como UMA fala (a rajada, O3).

    Sem identificador de mensagem (ADR-050), o reenvio técnico do provedor não se distingue da mesma frase
    repetida: a repetição idêntica seguida entra uma vez, a mesma regra do caminho de hoje (``collapse_repeats``).
    """
    from .turn_outcome import collapse_repeats

    messages = list(inbound) if isinstance(inbound, (list, tuple)) else [inbound]
    kept = collapse_repeats(messages, limited=bool(getattr(conversation, "_limited_event_assurance", False)),
                            text=lambda message: message.text or "")
    return [_raw(message) for message in kept]


def _reading_record(reader, result) -> dict:
    """O que o turno leu e decidiu, sem redação: por qual leitor (``ia``, ``portao``, ``regra_local:<motivo>``), o
    ato do portão do Jev, os atos lidos (com os campos), as leituras alternativas, as quedas do motor, os
    movimentos escolhidos e os moldes da resposta."""
    understanding = getattr(result, "understanding", None)
    reply = getattr(result, "reply", None)

    def field(obj, name):
        return obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)

    def acts_of(acts) -> list[dict]:
        return [{"act": field(act, "act"), "fields": dict(field(act, "fields") or {})} for act in acts or ()]

    return {
        "path": getattr(reader, "last_path", "") or "",
        "gate": getattr(reader, "last_gate", "") or "",
        "acts": acts_of(getattr(understanding, "acts", None)),
        "alternatives": [acts_of(field(alt, "acts")) for alt in getattr(understanding, "alternatives", None) or ()],
        "fallbacks": list(getattr(result, "fallbacks", ()) or ()),
        "moves": list(result.chosen_moves) if getattr(result, "decision", None) is not None else [],
        "templates": list(getattr(reply, "template_ids", ()) or ()),
    }


def _record_reading(inbound, reader, result) -> None:
    """Grava na entrada o que o turno leu e decidiu (``envelope["reader"]``).

    Ao vivo, 02/12: "campagne!" e "croissant, ainda tem??" saíram "não entendi bem" com a IA lendo "ok", e nada na
    conversa dizia o que ela leu nem por que o motor perguntou. Diagnóstico: nunca derruba o turno.
    """
    from shopman.shop.models import ConversationMessage

    try:
        record = _reading_record(reader, result)
        messages = list(inbound) if isinstance(inbound, (list, tuple)) else [inbound]
        for message in messages:
            envelope = {**(message.envelope or {}), "reader": record}
            message.envelope = envelope
            ConversationMessage.objects.filter(pk=message.pk).update(envelope=envelope)
    except Exception:  # noqa: BLE001 - o registro é diagnóstico; o turno segue
        logger.warning("concierge.turn_framework.reading_record_failed", exc_info=True)


def run(conversation, inbound, *, channel=None, interrupted=None):
    """O turno da Nice pelo motor (O7, D-045: só o novo), ou ``None`` quando nada chegou ao cliente. Nunca levanta.

    ``inbound``: a mensagem do turno, ou as que chegaram juntas (a rajada), que o motor lê como uma fala.

    Feito é o turno que o motor respondeu E enviou (``answered`` com exposição). Efeito feito com a resposta
    segurada também é feito: sai o recuo da casa, lastreado no recibo, e o cartão para a equipe. Segurado sem
    efeito, revogado (``interrupted``: a conversa mudou de dono no meio), envio falhado ou motor que caiu:
    ``None``, e quem chama se abstém pelo caminho nobre (``service.run_turn``: a equipe, com aviso e cartão).
    """
    from . import turn_resume
    from .ports import MESSAGE_PREFIX

    try:
        messages = list(inbound) if isinstance(inbound, (list, tuple)) else [inbound]
        live = build_engine(conversation, environment=ENVIRONMENT, channel=channel, said=_said(messages))
        if live is None:
            return None
        ctx, bubbles = live.ports.clock.ctx, _bubbles(conversation, messages)
        fallen = turn_resume.look(live, _episodes_of(conversation, ctx), conversation, bubbles)
        if fallen.step == turn_resume.LOST:
            return None
        if fallen.step in (turn_resume.READ, turn_resume.TELL):
            live.ports.store.release_events(ctx, [f"{MESSAGE_PREFIX}{ref}" for ref in fallen.refs])
        if fallen.step == turn_resume.READ:
            return _turn(live, conversation, messages, bubbles, interrupted)
        before = [bubble for bubble in bubbles if bubble["message_ref"] in fallen.refs]
        result = _turn(live, conversation, messages, before, interrupted, reader=turn_resume.Situation(fallen.act)
                       ) if fallen.step == turn_resume.TELL else fallen
        new = {bubble["message_ref"] for bubble in bubbles if bubble["message_ref"] > max(fallen.refs)}
        rest = [message for message in messages if message.pk in new]
        if fallen.step == turn_resume.TEAM:
            conversation._framework_handoff = fallen.handoff_reason
        elif result is not None and rest:
            # O que chegou depois do turno que caiu é uma fala nova, e se lê agora, na mesma volta.
            return run(conversation, rest, channel=channel, interrupted=interrupted)
        return result
    except Exception:  # noqa: BLE001 — o motor que cai nunca derruba o turno: quem chama se abstém pela equipe
        logger.warning("concierge.turn_framework.failed conversation=%s", getattr(conversation, "pk", None),
                       exc_info=True)
        return None


def _said(messages) -> str:
    return "\n".join(str(message.text or "") for message in messages)


def _turn(live, conversation, inbound, bubbles, interrupted, *, reader=None):
    """Um turno do motor sobre ``bubbles``, com o que a casa diz ao lado dele. ``None``: nada chegou ao cliente."""
    if reader is not None:
        live.ports = replace(live.ports, model=reader)
    result = live.turn(live.ports.clock.ctx, bubbles, interrupted=interrupted)
    _record_reading(inbound, live.ports.model, result)
    if result.outcome != "answered" or getattr(result, "exposure", None) is None:
        if any(receipt.status == "success" for receipt in result.receipts):
            # O efeito aconteceu e a mensagem segurou (o porteiro de voz, uma referência que não resolve, o
            # verificador que segura). Nunca termina em silêncio nem refaz o efeito: o recuo da casa, lastreado
            # só no recibo, e um cartão para a equipe cumprir.
            logger.warning("concierge.turn_framework.held_after_effect conversation=%s outcome=%s findings=%s",
                           conversation.pk, result.outcome, _findings(result))
            if not send_voiced_parts(conversation, result, frozenset(live.house_templates)):
                answer_after_effect(conversation, result)
            send_house_extras(conversation, result, live)
            return result
        logger.warning("concierge.turn_framework.not_sent conversation=%s outcome=%s fallbacks=%s findings=%s",
                       conversation.pk, result.outcome, list(result.fallbacks), _findings(result))
        return None
    send_house_extras(conversation, result, live)
    handoffs = list(getattr(live.ports.channel, "handoffs", None) or [])
    if handoffs:
        # A resposta ("Solicitei atendimento a alguém da equipe…") já saiu; o serviço entrega a conversa à
        # equipe ao fechar o turno (``service.run_turn``), uma vez só.
        conversation._framework_handoff = handoffs[0]
    return result


#: O aviso de prazo vencido sai pelos moldes ``wait.*`` (``Engine.tick``, ``only=("wait",)``).
TICK_MOVE = "wait"


def tick_templates_missing() -> tuple[str, ...]:
    """Os moldes do aviso de prazo sem frase da Nice. Enquanto houver um, o tick não fala."""
    approved = set(NICE_TEMPLATE_COPY)
    return tuple(sorted(t.template_id for t in templates().values()
                        if t.move == TICK_MOVE and t.template_id not in approved))


def _due_conversations(ctx: TrustedContext) -> list[int]:
    """As conversas com compromisso do motor aberto e vencido, no inquilino e ambiente do turno vivo."""
    from conversational_commerce.contracts import Commitment
    from django.utils import timezone

    from shopman.shop.conversational.store import _scope, instant
    from shopman.shop.models import Conversation, ConversationalCommitment, ConversationalEpisode


    now = instant(timezone.now())
    episodes = set()
    for row in ConversationalCommitment.objects.filter(**_scope(ctx), is_open=True).exclude(episode_id=""):
        deadline = getattr(Commitment.from_document(row.commitment).deadline, "at", None)
        if deadline and str(deadline) <= now:
            episodes.add(row.episode_id)
    subjects = set(ConversationalEpisode.objects.filter(**_scope(ctx), episode_id__in=episodes)
                   .values_list("subject", flat=True))
    pks = sorted({pk for subject in subjects for pk in _conversations_of_subject(subject)})
    # A frase do encaminhamento promete "te aviso por aqui até {deadline}": com a conversa na equipe e NINGUÉM
    # tendo assumido, o aviso sai (a Nice nunca afirma falso). Se alguém da equipe assumiu, o tick cala.
    found = Conversation.objects.filter(pk__in=pks, state__in=(Conversation.State.ACTIVE, Conversation.State.HANDOFF))
    return [conversation.pk for conversation in found
            if conversation.state == Conversation.State.ACTIVE or not team_took_over(conversation)]


def team_took_over(conversation) -> bool:
    """Alguém da equipe assumiu o atendimento depois do encaminhamento: o cartão de "cliente esperando atendente"
    (``concierge_handoff``) reconhecido ou resolvido por uma pessoa.

    É o único sinal que a casa registra: a resposta pelo Live Chat do provedor não chega aqui. Sem ele, o prazo
    prometido ao cliente vale, e o aviso sai."""
    from shopman.shop.adapters import alert as alert_adapter

    pk = ((conversation.flags or {}).get("alerts") or {}).get("concierge_handoff")
    return bool(pk) and alert_adapter.handled_since(int(pk), conversation.handoff_at)


def _conversations_of_subject(subject: str) -> set[int]:
    """As conversas do sujeito do episódio: ``binding:<canal>:<assinante>`` (o vínculo de transporte, como o
    motor o chave, ``workflow.correlation.subject_key``), ou ``conversation:<pk>``."""
    from shopman.shop.models import ConversationBinding

    from .ports import SUBJECT_PREFIX

    if subject.startswith(SUBJECT_PREFIX) and subject[len(SUBJECT_PREFIX):].isdigit():
        return {int(subject[len(SUBJECT_PREFIX):])}
    kind, _, rest = subject.partition(":")
    channel, _, subscriber = rest.partition(":")
    if kind != "binding" or not channel or not subscriber:
        return set()
    return set(ConversationBinding.objects.filter(transport_channel=channel, subject=subscriber)
               .values_list("conversation_id", flat=True))


def _subjects_of(conversation) -> set[str]:
    """Os sujeitos dos episódios desta conversa: cada vínculo de transporte, e a própria conversa."""
    from shopman.shop.models import ConversationBinding

    from .ports import subject_of

    return {f"binding:{channel}:{subscriber}" for channel, subscriber in ConversationBinding.objects.filter(
        conversation=conversation).values_list("transport_channel", "subject")} | {subject_of(conversation.pk)}


#: O caminho da máquina do episódio (``workflow.machine``) até a automação voltar a atender.
_BACK_FROM_THE_TEAM = {"awaiting_handoff": ("handoff_accepted", "returned"), "human_owned": ("returned",)}


def _back_from_the_team(conversation, ctx: TrustedContext) -> None:
    """A conversa está com a Concierge e o episódio do motor ainda com a equipe: ele volta também, na época nova.

    Sem isto o episódio seguia "esperando a equipe" para sempre (a espera aberta o mantém vivo), e nenhum efeito cabe
    nesse estado: quem um dia falou com a equipe não comprava mais pela conversa. A pergunta de antes não vale na volta
    (C08). A promessa de resposta da equipe não muda aqui: o prazo dela segue avisando uma vez (K22).
    """
    from conversational_commerce.ports import Transition
    from conversational_commerce.workflow import EpisodeEvent, transition

    from shopman.shop.conversational.clock import ShopmanClock
    from shopman.shop.conversational.store import ShopmanStore

    clock, store = ShopmanClock(ctx), ShopmanStore()
    for subject in sorted(_subjects_of(conversation)):
        seen = store.latest_episode(ctx, subject)
        episode, record_id = seen, clock.new_id("eprec")
        for kind in _BACK_FROM_THE_TEAM.get(seen.state, ()) if seen is not None else ():
            episode = transition(episode, EpisodeEvent(kind=kind, at=clock.now(), holder_ref="team",
                                                       cause_id=f"return:{conversation.pk}"),
                                 expected_version=episode.version, record_id=record_id)
        if episode is not seen:
            episode = replace(episode, version=seen.version + 1)  # os passos numa gravação só, como no motor
            store.commit_transition(ctx, Transition(episode=episode, expected_version=seen.version), (episode,), ())


def _episodes_of(conversation, ctx) -> set[str]:
    """Os episódios desta conversa: os de cada vínculo de transporte, e os da própria conversa."""
    from shopman.shop.conversational.store import _scope
    from shopman.shop.models import ConversationalEpisode

    return set(ConversationalEpisode.objects.filter(**_scope(ctx), subject__in=_subjects_of(conversation))
               .values_list("episode_id", flat=True))


def _only_this_conversation(engine, conversation) -> None:
    """O livro do motor carrega todo compromisso aberto do inquilino; o tick desta conversa só vê os dela."""
    mine = _episodes_of(conversation, engine.ports.clock.ctx)
    ledger = engine.commitments
    ledger.entries = {cid: entry for cid, entry in ledger.entries.items() if entry.commitment.episode_id in mine}


def tick(*, channel=None) -> dict:
    """Os prazos do motor vencidos, conversa a conversa: avisa o cliente UMA vez (K22), pelo envio de hoje.

    Roda no ``maintenance_worker`` (``concierge_engine_tick``). Não faz nada com as classes
    desligadas, nem enquanto algum molde do aviso (``wait.*``) não tem frase da Nice: aviso em
    frase genérica do pacote nunca sai (condição 1 da decisão de 22/11/2026). Cada conversa tem
    o próprio motor, com o contexto e o envio dela; a falha numa não derruba as outras.
    """
    from shopman.shop.models import Conversation

    from .profile import build_profile, live_classes

    counts = {"conversations": 0, "notices": 0, "failed": 0, "skipped": ""}
    if not live_classes():
        counts["skipped"] = "classes_off"
        return counts
    missing = tick_templates_missing()
    if missing:
        counts["skipped"] = f"no_nice_template:{','.join(missing)}"
        return counts
    profile = build_profile(environment=ENVIRONMENT)
    # A busca dos vencidos é do inquilino inteiro: contexto sem sujeito (``subject=""`` o contrato recusa, e o tick
    # caía na primeira vez que podia falar, #3328).
    for pk in _due_conversations(TrustedContext(tenant=profile.tenant, environment=ENVIRONMENT)):
        conversation = Conversation.objects.filter(pk=pk).first()
        if conversation is None:
            continue
        counts["conversations"] += 1
        try:
            engine = build_engine(conversation, environment=ENVIRONMENT, channel=channel)
            if engine is None:
                continue
            _only_this_conversation(engine, conversation)
            results = engine.tick(engine.ports.clock.ctx)
            counts["notices"] += sum(1 for result in results if getattr(result, "reply", None) is not None)
        except Exception:  # noqa: BLE001 — uma conversa que falha não derruba o tick das outras
            counts["failed"] += 1
            logger.warning("concierge.turn_framework.tick_failed conversation=%s", pk, exc_info=True)
    return counts
