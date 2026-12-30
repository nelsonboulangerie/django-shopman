"""A promessa de quando: UM fato, escrito no servidor, para toda tela da loja.

Antes, cinco telas respondiam "quando fica pronto?" cada uma do seu jeito: o
cardápio só com o selo "Lista de espera", o produto com uma frase montada no
aparelho a partir do estado da loja em cache (que dizia "Disponível hoje" com a
casa fechada), a sacola com "Previsto para amanhã" só quando havia fornada
futura, o checkout com "sai amanhã" calculado no aparelho e "sai às 15:00" de
outro serviço (plano EXCELENCIA-STOREFRONT, seção 4.1, P1-01, P1-02, P2-12).

Aqui existe uma função só, :func:`promise_for`, e o card do cardápio, o detalhe
do produto e a linha da sacola leem dela. O dia e a hora vêm de
``shop/projections/ready_promise`` (:func:`ready_window`), que lê os mesmos
serviços que o checkout e o envio do pedido conferem: o dia da fornada
(``waitlist``), a hora de pronto (``product_readiness``) e a grade de horários
(``fulfillment_window``). O que a tela promete é o que o checkout oferece, e é o
mesmo dia que vai ao Google no ``pickupSla`` de cada item. Aqui só se escreve a
frase.

Três tipos (``kind``):

- ``ready`` (pronto): há pronto hoje e um horário hoje já serve. "Disponível
  agora". É o estado padrão, e a tela do produto não o diz: só fala quando
  difere (dono, 24/11/2026).
- ``batch`` (fornada): o item espera uma fornada, hoje mais tarde ou num dia
  planejado. "Disponível a partir das 15h", "Disponível amanhã, terça, a partir
  das 15h".
- ``preorder`` (encomenda): o item seria de hoje, mas hoje já não há horário
  (casa fechada, corte do dia, dia sem expediente), ou o dia da fornada é
  fechado. Fica para o próximo dia com horário, e a frase diz qual.

Sem promessa (``None``): item indisponível ou pausado, prontidão que não pôde
ser apurada (o checkout recusa todo horário nesse caso), fornada que não se
achou, ou nenhum dia com horário na busca. Nunca "hoje" por falta de dado.

Sobre o PRODUTO a loja fala de disponibilidade, nunca de prontidão: "Disponível
amanhã", não "Fica pronto amanhã" (dono, 24/11/2026; ``docs/reference/
suite-vocabulary.md``). "Fica pronto" segue só na frase sobre o PEDIDO.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, time

from shopman.utils.formatting import format_clock

from shopman.shop.projections.ready_promise import PromiseFacts, day_label_for, ready_window

KIND_READY = "ready"
KIND_BATCH = "batch"
KIND_PREORDER = "preorder"



@dataclass(frozen=True)
class PromiseProjection:
    """Quando o item está disponível, já escrito para a cliente.

    ``date`` é o dia (ISO) do primeiro horário em que a casa entrega o item;
    ``ready_at`` é a hora desse horário (``"HH:MM"``), a mesma que o checkout
    oferece como a mais cedo; ``day_label`` é o dia como a frase o diz ("hoje",
    "amanhã, terça", "quinta, 19/11"), para o botão "Encomendar para amanhã"
    não ter de recalcular; ``text`` é a frase inteira.
    """

    kind: str
    date: str
    ready_at: str
    day_label: str
    text: str

    @property
    def text_without_day(self) -> str:
        """A frase para quem já disse o dia: "Disponível a partir das 15h"."""
        return self.text.replace(f" {self.day_label},", "")


def promise_for(
    sku: str,
    facts: PromiseFacts,
    *,
    orderable: bool,
    planned_for: date | None = None,
    made_to_order: bool = False,
) -> PromiseProjection | None:
    """A promessa de ``sku``, ou ``None`` quando não há o que prometer.

    ``orderable`` é a decisão de venda que a própria tela já tomou (o botão
    Adicionar acende). ``planned_for`` é o dia da fornada que uma linha da
    sacola já reservou: ali a data é fato da reserva, não estimativa.
    """
    window = ready_window(sku, facts, orderable=orderable, planned_for=planned_for)
    if window is None:
        return None
    today = facts.today
    target, day, start, ready_at = window.target, window.day, window.start, window.ready_at

    day_label = _day_label(day, today=today)
    if day == today:
        now_clock = _local_clock(facts.now)
        if target == today and (ready_at is None or ready_at <= now_clock):
            text = "Preparado na hora" if made_to_order else "Disponível agora"
            return PromiseProjection(KIND_READY, day.isoformat(), _clock(start), day_label, text)
        return PromiseProjection(
            KIND_BATCH, day.isoformat(), _clock(start), day_label, f"Disponível a partir das {_hour(start)}"
        )

    kind = KIND_BATCH if day == target and target != today else KIND_PREORDER
    text = f"Disponível {day_label}, a partir das {_hour(start)}"
    return PromiseProjection(kind, day.isoformat(), _clock(start), day_label, text)


def promise_on_day(
    sku: str,
    facts: PromiseFacts,
    *,
    day: date,
    orderable: bool,
) -> PromiseProjection | None:
    """A promessa de ``sku`` no dia ``day`` que a cliente escolheu no cardápio (OC-33 B1).

    É :func:`promise_for` com o dia fixo (``planned_for=day``): a mesma prontidão
    e a mesma grade que o checkout oferece naquele dia. Só vale se o primeiro
    horário cair NO dia: item cuja hora de pronto passa do último horário do dia
    não é daquele dia, e fica sem promessa (``None``: indisponível no dia).

    A frase é a do dia já escolhido, que a barra "Para quinta, 26/11" já diz:
    disponível desde a abertura não diz nada (o padrão não se anuncia, dono,
    24/11/2026); depois da abertura, "A partir das 11h".
    """
    window = ready_window(sku, facts, orderable=orderable, planned_for=day)
    if window is None or window.day != day:
        return None
    opening = facts.grid(day)
    from_opening = bool(opening) and window.start <= opening[0]
    text = "" if from_opening else f"A partir das {_hour(window.start)}"
    # O dia escolhido é sempre depois de hoje (hoje é o cardápio sem data, X13):
    # o item espera a fornada DAQUELE dia.
    return PromiseProjection(
        KIND_BATCH, day.isoformat(), _clock(window.start), day_label(day, today=facts.today), text,
    )


def availability_with_promise(availability, promise: PromiseProjection | None, *, today: date):
    """O selo de exceção de acordo com a promessa: um fato só por item (DEV-2026-1235).

    ``planned_ok`` ("Lista de espera") diz que o de hoje não cobre e que o item
    espera uma fornada de outro dia. Quem decide o dia é a promessa, a mesma
    que o checkout oferece. A leitura do selo olha só a prateleira: sem pronto
    e com fornada de amanhã planejada, ela dizia ``planned_ok`` enquanto a
    fornada de HOJE, ainda no forno, cobria o pedido, e a promessa dizia hoje.
    A tela mostrava "Lista de espera" ao lado de "Disponível hoje" (cliente
    fantasma, 05 a 15/12, quatro produtos).

    Promessa de hoje é disponível: o selo de espera sai, e a frase da promessa
    ("Disponível a partir das 15h") diz a hora quando ela difere de agora.
    Sem promessa, ou com promessa de outro dia, o selo fica como está.
    """
    from shopman.shop.projections.types import Availability

    if availability == Availability.PLANNED_OK and promise is not None and promise.date == today.isoformat():
        return Availability.AVAILABLE
    return availability


def day_label(day: date, *, today: date) -> str:
    """O dia como a loja o diz: "hoje", "amanhã, terça", "quinta, 26/11"."""
    return _day_label(day, today=today)


def _local_clock(value) -> time:
    from django.utils import timezone

    local = timezone.localtime(value) if timezone.is_aware(value) else value
    return local.time().replace(second=0, microsecond=0)


def _clock(value: time) -> str:
    return value.strftime("%H:%M")  # hora-ok: contrato HH:MM de ready_at, lido por código


def _hour(value: time) -> str:
    """A hora da frase pelo formatador da casa: ``15:00`` → ``15h``; ``15:30`` → ``15h30``."""
    return format_clock(value)


def _day_label(day: date, *, today: date) -> str:
    return day_label_for(day, today=today)


# ── Dá para pedir? (OC-04) ─────────────────────────────────────────────

ORDERING_NOW = "now"
ORDERING_PREORDER = "preorder"
ORDERING_NONE = "none"


@dataclass(frozen=True)
class OrderingProjection:
    """Se a loja aceita pedido agora, e para quando, lido das promessas do cardápio.

    Não é regra nova: é o resumo das promessas que o card, o produto e a sacola
    já dizem (:func:`promise_for`). A frase da home e da sacola sai daqui, e por
    isso nunca oferece o que nenhum card oferece (U1 do laudo da Etapa II: às
    22h, com 0 de 31 itens podendo ir à sacola, a home dizia "Você já pode
    finalizar o pedido").

    - ``now``: ao menos um item tem horário HOJE (pronto, fornada de hoje, ou
      casa fechada que ainda abre hoje);
    - ``preorder``: há item para pedir, mas o primeiro horário é de outro dia;
      ``next_date`` é esse dia e ``day_label`` é como a frase o diz ("amanhã,
      terça", "quinta, 19/11");
    - ``none``: nenhum item do cardápio tem promessa. Ninguém consegue pôr nada
      na sacola, e a tela não oferece finalização.
    """

    state: str
    next_date: str | None = None
    day_label: str = ""


def ordering_from_promises(promises, *, today: date) -> OrderingProjection:
    """O resumo de um conjunto de promessas: o dia mais cedo em que algo se entrega.

    ``promises`` são as do cardápio inteiro (``None`` para o item sem promessa).
    O estado sai só das datas: o dia mais cedo é hoje (``now``), outro dia
    (``preorder``) ou não há nenhum (``none``).
    """
    days = sorted({p.date for p in promises if p is not None})
    if not days:
        return OrderingProjection(ORDERING_NONE)
    earliest = date.fromisoformat(days[0])
    state = ORDERING_NOW if earliest <= today else ORDERING_PREORDER
    return OrderingProjection(state, earliest.isoformat(), _day_label(earliest, today=today))
