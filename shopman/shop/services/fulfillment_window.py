"""A janela combinada do pedido — o encontro entre o expediente e a fornada.

Duas perguntas moram aqui, e as duas precisam da MESMA resposta em toda
superfície:

1. *Quais janelas eu posso oferecer para o dia X, com este carrinho?* → ``annotate``
2. *Esta janela que chegou no payload pode ser aceita?* → ``validate``

A prontidão vem de ``product_readiness`` (a que horas cada SKU fica pronto). Uma
janela só é oferecível quando **começa** depois de tudo estar pronto: prometer
11:30 para um pão que só fica disponível às 12h é quebrar contrato na porta, e o cliente que
chega às 11:30 tem razão.

## Duas grades, e a data escolhe qual

- **HOJE** → as meias horas do expediente (``business_calendar.delivery_slots_for``).
  É a janela de quem vai buscar ou de quem vai entregar hoje, e ela precisa da
  granularidade fina: "14:00 às 14:30" é o que o operador combina com o
  entregador.
- **OUTRO DIA (encomenda)** → os slots canônicos da casa
  (``Shop.defaults["pickup_slots"]``: *A partir das 9h / 12h / 15h*, editáveis
  no Admin). Encomenda não é hora marcada, é fornada: o cliente escolhe o TURNO,
  e é assim que a loja já pergunta. Oferecer meia hora para daqui a três dias
  seria uma precisão que a padaria não tem como cumprir — e faria a loja e o
  balcão prometerem coisas diferentes sobre o mesmo pedido.

A prontidão corta as DUAS grades do mesmo jeito. A mediana do histórico é mais
precisa que o slot (11:37), mas na hora da encomenda ela é arredondada PARA CIMA
até o slot que a cobre (11:37 → *A partir das 12h*).

## Por que anotar em vez de filtrar

A janela impossível **aparece**, desabilitada, com o motivo em português de
balcão: *"A Baguette de Tradition disponível a partir das 12h."* Sumir com ela deixa o operador
sem resposta para a pergunta que o cliente faz ("e às 9h não dá?"), e ele acaba
prometendo por fora do sistema.

## O que fecha a porta, e o que não fecha

``validate`` recusa **só** o eixo da prontidão — o único em que a casa promete
algo que não pode cumprir. A grade do expediente molda o que se OFERECE
(``annotate``), não o que se aceita: transformá-la em recusa faria a dona no
balcão às 18h05 não conseguir agendar a retirada de amanhã, e faria uma loja com
``opening_hours`` em branco recusar toda venda com horário. Ver a docstring de
``validate``.

E o silêncio não vira restrição: SKU sem prontidão conhecida (nem declarada, nem
observada) não segura nada — não há o que prometer errado sobre uma hora que
ninguém sabe. É a declaração (``Product.metadata["ready_from"]``) que existe
justamente para tirar produto desse limbo.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, time

from shopman.utils.formatting import format_clock

from shopman.shop.policies.no_set_time import NO_SET_TIME, is_no_set_time

logger = logging.getLogger(__name__)


def slot_start(slot: dict) -> time | None:
    """A que horas esta janela COMEÇA.

    Duas grades, dois formatos, e por isso a hora sai do próprio slot:
    ``starts_at`` quando ele traz (os canônicos: ``{"ref": "slot-09",
    "starts_at": "09:00"}``), senão o ref, que nas meias horas já é o par de
    horas (``"14:00-14:30"``) e por isso se lê sozinho — inclusive num pedido
    antigo, depois de a casa mudar o expediente.

    ⚠️ Ler só o ref quebraria os canônicos em silêncio: ``"slot-09"`` partido no
    hífen dá ``"slot"``, que não é hora nenhuma — a janela passaria a não ter
    início e NENHUM corte de prontidão se aplicaria a ela.

    ⚠️ E um canônico SEM ``starts_at`` (só o ref, como chega do payload de um
    pedido cuja data virou hoje) resolve pela configuração da casa. A grade de
    hoje é de meias horas e não o conhece; sem esta volta, ``validate`` lia
    ``None`` e recusava "slot-09" como "não reconhecido" — a encomenda feita
    ontem para hoje não fechava no balcão.
    """
    from shopman.shop.services.product_readiness import parse_clock

    if not isinstance(slot, dict):
        return None
    declared = parse_clock(slot.get("starts_at"))
    if declared is not None:
        return declared
    ref = str(slot.get("ref") or "").strip()
    inicio = parse_clock(ref.split("-")[0])
    if inicio is not None:
        return inicio
    for canonico in canonical_slots():
        if str(canonico.get("ref") or "") == ref:
            return parse_clock(canonico.get("starts_at"))
    return None


def canonical_slots() -> list[dict]:
    """Os slots de ENCOMENDA da casa — ``Shop.defaults["pickup_slots"]``.

    Editáveis no Admin (5 linhas de ref/rótulo/início). Esta é a ÚNICA fonte:
    o storefront lê daqui também. Dois vocabulários para o mesmo pedido seria o
    cliente ouvindo "12:00 às 12:30" no telefone e lendo "a partir das 12h" no
    acompanhamento — e ninguém sabendo qual das duas a casa vai cumprir.

    Mora em ``shop`` e não no storefront porque **backstage não importa
    storefront**: era isso que deixava o balcão sem acesso à grade da loja.

    Lista vazia quando a casa não configurou turno nenhum ou a leitura falha.
    É de propósito: um turno inventado (9h/12h/15h) prometeria fornada que a
    padaria pode não ter. Sem grade, a encomenda fica sem turno até o Admin
    configurar ``pickup_slots``.
    """
    try:
        from shopman.shop.models import Shop

        shop = Shop.load()
        if shop:
            slots = (shop.defaults or {}).get("pickup_slots")
            if slots:
                return [s for s in slots if isinstance(s, dict) and s.get("ref")]
    except Exception:
        # A leitura da fonte viva falhou: sem grade é seguro; inventar turno não.
        logger.error("fulfillment_window: could not load canonical slots; no preorder slots", exc_info=True)
    return []


def hour_pair(slot_ref: str) -> tuple[time, time] | None:
    """``"14:00-14:30"`` → as duas pontas; qualquer outra coisa → ``None``.

    A meia hora do expediente se lê SOZINHA porque o ref dela É o par de horas
    — inclusive num pedido antigo, depois de a casa ter mudado o expediente.
    Já o canônico partido no hífen dá ``"slot"``, que não é hora nenhuma: por
    isso as duas pontas precisam ler como relógio para o par valer.
    """
    from shopman.shop.services.product_readiness import parse_clock

    inicio, _, fim = str(slot_ref or "").strip().partition("-")
    if not fim:
        return None
    hora_inicio, hora_fim = parse_clock(inicio), parse_clock(fim)
    if hora_inicio is None or hora_fim is None:
        return None
    return hora_inicio, hora_fim


def window_label(slot_ref: str | None, *, for_customer: bool = False) -> str:
    """Rótulo humano da janela combinada — tolerando os DOIS vocabulários da chave.

    ``Order.data["delivery_time_slot"]`` carrega duas grades (data-schemas):
    encomenda usa o ref canônico (``"slot-09"``), venda do dia no PDV usa o par
    de horas (``"14:00-14:30"``). Quem mostra ao cliente — tela, papel, aviso —
    **não pode escolher uma das duas**: "slot-09" impresso na filipeta é
    identificador vazando na cara de quem vem buscar o pão.

    Quem decide é a FORMA do ref, não o tipo de recebimento. Ler pelo
    ``fulfillment_type`` erra na encomenda de ENTREGA (ref canônico num pedido
    de entrega) e na retirada de hoje no balcão (par de horas numa retirada).

    Ref que nenhuma das duas grades conhece (a casa tirou a janela do Admin, ou
    o dado nasceu errado) grita no log como erro e sai com a frase de quem lê:
    a equipe (Gestor, Cozinha, PDV, Admin, ficha) lê "horário não reconhecido",
    o cliente (acompanhamento, notificação, Concierge, exportação da conta)
    lê "horário a confirmar", com ``for_customer=True``; o cliente não lê
    frase de erro do sistema (coordenação, 17/11/2026, #2555). Nunca o ref cru ("manha" na tela é identificador vazando), e
    nunca em branco (em branco o compromisso some e o card diria "sem horário
    combinado", que é falso: houve um combinado, só não se sabe ler).
    """
    ref = str(slot_ref or "").strip()
    if not ref:
        return ""
    par = hour_pair(ref)
    if par is not None:
        return f"{format_clock(par[0])} às {format_clock(par[1])}"
    for slot in (*canonical_slots(), NO_SET_TIME):
        if str(slot.get("ref") or "") == ref:
            return str(slot.get("label") or "").strip() or ref
    logger.error("fulfillment_window: slot ref %r is not in the house grid", ref)
    return "horário a confirmar" if for_customer else "horário não reconhecido"


def window_start_time(slot_ref: str | None) -> time | None:
    """A que horas a janela COMEÇA — a chave de ordenação de um lote de pedidos.

    Mesmo par de vocabulários de :func:`window_label`. ``None`` quando o pedido
    não combinou janela (ou o ref não resolve): ausência de hora é "não
    combinado", nunca meia-noite — ordenar um pedido sem janela como se fosse
    de madrugada o jogaria para o topo do painel sem motivo.
    """
    ref = str(slot_ref or "").strip()
    if not ref:
        return None
    par = hour_pair(ref)
    if par is not None:
        return par[0]
    for slot in canonical_slots():
        if str(slot.get("ref") or "") == ref:
            return slot_start(slot)
    return None


def promised_at(source) -> datetime | None:
    """A hora prometida ao cliente: o começo da janela combinada, no dia combinado.

    Pedido (ou sessão) com ``delivery_time_slot`` resolve pela mesma régua de
    :func:`window_start_time`, no dia de ``delivery_date`` (sem ele, o dia da
    venda: a meia hora do PDV para hoje). iFood agendado promete o início da
    janela de entrega dele. ``None`` quando não houve hora combinada: encomenda
    "a combinar" não tem hora, e inventar uma seria prometer pelo cliente.
    """
    from django.utils import timezone

    from shopman.shop.services import ifood_schedule
    from shopman.shop.services.order_helpers import get_commitment_date

    if source is None:
        return None
    if ifood_schedule.is_scheduled(source):
        return ifood_schedule.delivery_start(source)
    data = getattr(source, "data", None) or {}
    start = window_start_time(data.get("delivery_time_slot"))
    if start is None:
        return None
    day = get_commitment_date(source)
    if day is None:
        created_at = getattr(source, "created_at", None)
        if created_at is None:
            return None
        day = timezone.localtime(created_at).date()
    return timezone.make_aware(datetime.combine(day, start))


def window_end(source) -> datetime | None:
    """A hora em que a janela combinada TERMINA, no dia combinado: o prazo da entrega.

    Só a meia hora tem fim (``"14:00-14:30"`` → 14h30); o turno da encomenda
    (*A partir das 12h*) é aberto por desenho e devolve ``None``, como o pedido
    sem hora combinada. iFood agendado termina onde o iFood disse
    (``delivery_end_at``). É a régua de quem não pode juntar uma entrega que
    chegaria depois do prometido (``ride_plan``, #2875).
    """
    from django.utils import timezone

    from shopman.shop.services import ifood_schedule
    from shopman.shop.services.order_helpers import get_commitment_date

    if source is None:
        return None
    if ifood_schedule.is_scheduled(source):
        return ifood_schedule.delivery_end(source)
    data = getattr(source, "data", None) or {}
    par = hour_pair(str(data.get("delivery_time_slot") or "").strip())
    if par is None:
        return None
    day = get_commitment_date(source)
    if day is None:
        created_at = getattr(source, "created_at", None)
        if created_at is None:
            return None
        day = timezone.localtime(created_at).date()
    return timezone.make_aware(datetime.combine(day, par[1]))


def _grid_for(day: date, *, now: datetime | None = None, shop=None) -> list[dict]:
    """A grade que vale para ``day``: meia hora hoje, slot canônico no resto.

    ⚠️ Dia FECHADO não tem grade nenhuma, e isso vale para as duas. A meia hora
    já nascia vazia (``delivery_slots_for`` lê o expediente), mas o slot canônico
    é configuração da casa e não sabe de calendário: sem esta guarda, uma
    encomenda para um domingo em que a loja não abre voltaria com "A partir das
    09h" oferecido — promessa que ninguém tem como cumprir, para um dia em que
    não há ninguém na padaria.
    """
    from shopman.shop.services import business_calendar

    if day == _local_today(now=now, shop=shop):
        return list(business_calendar.delivery_slots_for(day, now=now, shop=shop))
    try:
        if not business_calendar.is_open_on(day, shop=shop):
            return []
        janela = business_calendar.selling_hours_for(day, shop=shop)
    except Exception:
        # Sem calendário não dá para saber se o dia está fechado: a grade sai
        # inteira, e alguém precisa ficar sabendo que ela saiu no escuro.
        logger.warning("fulfillment_window: could not read the calendar for %s", day, exc_info=True)
        return canonical_slots()

    slots = canonical_slots()
    if janela is None:
        return slots
    # ⚠️ O slot canônico é configuração da casa e não sabe do expediente DAQUELE
    # dia. Numa loja que fecha às 11h, "A partir das 15h" seria oferecido para
    # uma padaria vazia. Fica só o que cabe entre abrir e fechar.
    abre, fecha = janela
    dentro = []
    for slot in slots:
        inicio = slot_start(slot)
        if inicio is None or (abre <= inicio < fecha):
            dentro.append(slot)
    return dentro


def _local_today(*, now: datetime | None = None, shop=None) -> date:
    """Hoje pelo relógio da LOJA — um tablet com fuso errado agendaria para ontem."""
    from django.utils import timezone

    if now is not None:
        return timezone.localtime(now).date() if timezone.is_aware(now) else now.date()
    return timezone.localdate()


def delivery_windows_for(day: date, *, now: datetime | None = None, shop=None) -> list[dict]:
    """A grade de ENTREGA que o cliente escolhe sozinho: a mesma no site e no WhatsApp.

    Meia hora para hoje, turno canônico para encomenda (``_grid_for``). É a
    ÚNICA fonte das janelas de entrega das superfícies de cliente: a loja
    (``finalizar``) e a concierge leem daqui, e o servidor confere contra daqui
    (``delivery_window_error``). Duas grades, uma em cada superfície, seriam o
    cliente combinando "14:00 às 14:30" pelo WhatsApp e não achando o horário no
    site, ou o contrário.

    Lista vazia: não há entrega neste dia (fechado, feriado, ou o expediente de
    hoje já não comporta a antecedência mínima).
    """
    return [
        {"ref": str(slot.get("ref") or ""), "label": str(slot.get("label") or "").strip() or str(slot.get("ref") or "")}
        for slot in _grid_for(day, now=now, shop=shop)
        if slot.get("ref")
    ]


DELIVERY_WINDOW_PASSED = "Esse horário de entrega já não dá para hoje. Escolha um horário mais tarde ou outra data."
DELIVERY_WINDOW_UNKNOWN = "Esse horário não está na lista de entrega desse dia. Escolha um dos horários da lista."


def delivery_window_error(day: date, window_ref: str, *, now: datetime | None = None, shop=None) -> str | None:
    """Erro em português de balcão quando a janela de entrega NÃO está na grade.

    Vale para o que o CLIENTE escolhe sozinho (site e concierge). Diferente de
    ``validate``, aqui o expediente fecha a porta: o cliente não tem a dona do
    lado para combinar fora da grade, e uma janela que a casa não oferece é
    promessa que ninguém assumiu.

    - Janela em branco passa: "a combinar" (mesma regra de ``validate``).
    - Janela de hoje que a grade já cortou (passou, ou cai dentro da antecedência
      mínima) → ``DELIVERY_WINDOW_PASSED``.
    - Qualquer outro ref fora da grade do dia (o "slot-09" de retirada num dia
      de hoje, um par de horas inventado, um turno numa data sem expediente)
      → ``DELIVERY_WINDOW_UNKNOWN``.

    A prontidão dos itens NÃO é conferida aqui: ela é de ``validate``, no commit,
    para toda superfície.
    """
    ref = str(window_ref or "").strip()
    if not ref:
        return None
    if ref in {w["ref"] for w in delivery_windows_for(day, now=now, shop=shop)}:
        return None
    if day == _local_today(now=now, shop=shop):
        from datetime import timedelta

        from django.utils import timezone

        # As meias horas do dia INTEIRO: lidas a partir da véspera, o relógio não
        # corta nada. Se o ref está nelas e não na grade de agora, foi o relógio
        # que o tirou.
        eve = datetime.combine(day - timedelta(days=1), time(12, 0))
        if timezone.is_naive(eve):
            eve = timezone.make_aware(eve)
        from shopman.shop.services import business_calendar

        if ref in {w.get("ref") for w in business_calendar.delivery_slots_for(day, now=eve, shop=shop)}:
            return DELIVERY_WINDOW_PASSED
    return DELIVERY_WINDOW_UNKNOWN


#: Frase única para "não consegui apurar a prontidão". Não é "sem restrição".
UNKNOWN_READINESS = "Não deu para conferir o preparo agora. Tente de novo."


def readiness_for(
    skus: list[str], *, day: date | None = None, as_instant: bool = False
) -> tuple[time | datetime | None, str, str]:
    """``(hora, sku, nome)`` do item que segura o pedido — ou ``(None, "", "")``.

    O nome vem junto porque o motivo tem que falar do PRODUTO. "BF disponível
    a partir das 12h" manda o operador abrir o Admin com o cliente na frente.

    ``day`` faz a leitura incluir a fornada JÁ FECHADA daquele dia: é a fonte
    viva que vence a declaração fixa e a mediana do passado.

    ⚠️ Propaga ``ReadinessUnavailable``. "Não sei a hora deste SKU" e "não
    consegui perguntar" são estados DIFERENTES, e o primeiro libera enquanto o
    segundo não pode. Quem chama trata os dois separado.
    """
    from shopman.shop.services import product_readiness

    ready_at, sku = product_readiness.bottleneck(skus, day=day, as_instant=as_instant)
    if ready_at is None:
        return None, "", ""
    try:
        name = product_readiness.product_names([sku]).get(sku, sku)
    except Exception:
        logger.debug("fulfillment_window: could not name the bottleneck", exc_info=True)
        name = sku
    return ready_at, sku, name


def annotate(
    day: date,
    skus: list[str] | None = None,
    *,
    now: datetime | None = None,
    shop=None,
    channel_ref: str | None = None,
    on_lot: list[str] | None = None,
) -> dict:
    """As janelas de ``day``, anotadas para este carrinho.

    Devolve::

        {
            "windows": [{"ref", "label", "enabled", "reason"}, …],
            "earliest_ref": "12:00-12:30",   # a primeira oferecível, ou ""
            "ready_at": "12:00",             # a prontidão que manda, ou ""
            "bottleneck_sku": "BF",
            "bottleneck_name": "Baguette de Tradition",
        }

    A grade sai de ``_grid_for``: meia hora para HOJE, slot canônico para
    encomenda. ``is_today`` volta junto para a tela poder dizer a frase certa.

    ``windows`` vazio significa "não há expediente neste dia" — fechado, feriado,
    ou (para hoje) o expediente já acabou. Todas as janelas desabilitadas com
    motivo de preparo significa outra coisa bem diferente: **há** expediente, mas
    este carrinho não cabe neste dia. Quem consome precisa saber distinguir os
    dois para dizer a frase certa.

    ``channel_ref``: quem monta a janela de um canal (checkout, Concierge, PDV)
    corta HOJE também pela promessa do item que espera o lote aberto
    (``ready_promise.lot_floor``), a mesma hora que a ficha e a sacola dizem: o
    horário oferecido nunca começa antes dela (#5417). ``on_lot``: os itens que
    quem pergunta já sabe que esperam o lote (as linhas da sacola). A promessa é
    previsão, por isso molda o que se OFERECE e não entra em ``validate``.
    """
    from shopman.shop.services.product_readiness import ReadinessUnavailable, clock_hhmm

    is_today = day == _local_today(now=now, shop=shop)
    raw = _grid_for(day, now=now, shop=shop)
    try:
        ready_at, sku, name = readiness_for(list(skus or []), day=day, as_instant=True)
    except ReadinessUnavailable:
        # Não deu para apurar: NENHUMA janela é oferecida, e a tela diz por quê.
        # Oferecer todas seria transformar uma falha de leitura em permissão.
        logger.warning("fulfillment_window: readiness unavailable for %s", skus, exc_info=True)
        return {
            "windows": [
                {**slot, "enabled": False, "reason": UNKNOWN_READINESS} for slot in raw
            ],
            "earliest_ref": "",
            "ready_at": "",
            "bottleneck_sku": "",
            "bottleneck_name": "",
            "is_today": is_today,
            "grid": "half_hour" if is_today else "canonical",
            "readiness_unavailable": True,
        }

    if is_today and channel_ref and skus:
        from shopman.shop.projections.ready_promise import lot_floor

        floor = lot_floor(list(skus), channel_ref=channel_ref, now=now, on_lot=on_lot)
        if floor is not None and (ready_at is None or floor[0] > ready_at):
            from shopman.shop.services.product_readiness import product_names

            ready_at, sku = floor
            name = product_names([sku]).get(sku, sku)
    why = ""
    ready_clock = ready_at.time() if isinstance(ready_at, datetime) else ready_at
    if ready_at is not None:
        why = f"{name} disponível a partir das {format_clock(ready_at)}."
        from django.utils import timezone

        later = timezone.localtime(ready_at).date() if timezone.is_aware(ready_at) else ready_at.date()
        if is_today and later > day:
            # Pronto só depois de hoje: a frase diz o dia, e a hora solta (que a
            # tela leria como de hoje) não sai.
            from shopman.shop.projections.ready_promise import day_label_for

            why = f"{name} disponível {day_label_for(later, today=day)}, a partir das {format_clock(ready_at)}."
            ready_clock = None

    windows: list[dict] = []
    earliest_ref = ""
    for slot in raw:
        ref = str(slot.get("ref") or "")
        start = slot_start(slot)
        enabled = True
        reason = ""
        # O corte é o mesmo nas duas grades. Numa meia hora ele apaga
        # "09:00 às 09:30"; num slot canônico apaga "A partir das 9h". A
        # mediana precisa (11:37) vira o slot que a cobre porque a comparação é
        # com o INÍCIO da janela — 09:00 < 11:37 apaga, 12:00 >= 11:37 fica.
        # A comparação é de INSTANTES: um lote que termina 01h do dia seguinte
        # é mais tarde que qualquer janela do dia e apaga todas.
        start_dt = (
            datetime.combine(day, start, tzinfo=ready_at.tzinfo)
            if ready_at is not None and start is not None
            else None
        )
        if ready_at is not None and start_dt is not None and start_dt < ready_at:
            enabled = False
            reason = why
        if enabled and not earliest_ref:
            earliest_ref = ref
        windows.append({**slot, "enabled": enabled, "reason": reason})

    return {
        "windows": windows,
        "earliest_ref": earliest_ref,
        "ready_at": clock_hhmm(ready_clock),
        "bottleneck_sku": sku,
        "bottleneck_name": name,
        # Qual grade veio: a tela fala "horário" numa e "turno" na outra.
        "is_today": is_today,
        "grid": "half_hour" if is_today else "canonical",
    }


def validate(
    day: date,
    window_ref: str,
    skus: list[str] | None = None,
    *,
    now: datetime | None = None,
    shop=None,
) -> str | None:
    """Erro em português de balcão, ou ``None`` quando a janela pode ser aceita.

    ## Dois eixos, e só um deles fecha a porta

    **Prontidão fecha.** Prometer 09:00 para um pão que só fica disponível às 12h é quebra de
    contrato com quem aparece às 9h. Não há gesto do operador que conserte isso
    depois, então a recusa é no commit e vale para toda superfície.

    **O expediente NÃO fecha.** A grade de meias horas do ``business_calendar``
    existe para dizer o que a casa OFERECE — a antecedência mínima, o
    fechamento, o dia sem escala. Transformá-la em recusa aqui é outra coisa: a
    dona no balcão às 18h05 combinando a retirada de amanhã, o operador acertando
    uma hora fora da grade com um cliente conhecido, e — pior — uma loja com
    ``opening_hours`` em branco, onde a grade é vazia e TODA venda com horário
    seria recusada. Nenhum desses é promessa quebrada; são a casa exercendo a
    própria agenda no próprio balcão.

    Janela em branco passa: "a combinar" é resposta legítima, e exigir hora aqui
    inventaria uma fricção que a casa não tem. Ref em formato livre ("manhã")
    também passa — sem eixo de hora não há o que conferir.
    """
    ref = str(window_ref or "").strip()
    if not ref or is_no_set_time(ref):
        return None
    context = annotate(day, skus, now=now, shop=shop)

    # A hora de início vem da GRADE do dia, não do ref cru. Um canônico
    # ("slot-09") não carrega hora no nome: quem sabe que ele começa às 09:00 é
    # a configuração da casa. Só quando o ref não está na grade é que ele tenta
    # se explicar sozinho — o que funciona para a meia hora ("14:00-14:30") e é
    # justamente o caso do pedido antigo, depois de a casa mudar o expediente.

    conhecido = next((w for w in context["windows"] if w.get("ref") == ref), None)
    start = slot_start(conhecido) if conhecido else slot_start({"ref": ref})

    # ⚠️ Janela de HOJE que já começou NÃO é recusada, e a decisão é deliberada.
    #
    # A auditoria adversarial pediu a recusa (uma fila offline reenviando o
    # rascunho da manhã às 17h). Mas a suíte do repo mostrou o preço: uma comanda
    # aberta às 13h40 com "14:00 às 14:30", fechada às 14h35 — almoço movimentado,
    # cliente que voltou para pegar mais um pão — seria RECUSADA com o cliente na
    # frente, e o operador sem gesto para salvar a venda.
    #
    # É o mesmo eixo do expediente: a grade de hoje já não OFERECE a janela
    # passada (`delivery_slots_for` corta pela antecedência), e isso basta. Uma
    # janela vencida num pedido de hoje é cosmética — o KDS e a baixa disparam na
    # hora de qualquer jeito. Só a PRONTIDÃO fecha a porta.

    if context.get("readiness_unavailable"):
        # Falha FECHADO. Uma venda recusada se refaz em segundos; um horário
        # prometido errado só aparece com o cliente na porta.
        return UNKNOWN_READINESS

    ready_at, _sku, name = readiness_for(list(skus or []), day=day, as_instant=True)
    if ready_at is None:
        # Nada no carrinho tem hora conhecida: não há promessa a proteger, e
        # inventar restrição a partir do silêncio recusaria venda por nada.
        return None

    if start is None:
        # ⚠️ Ref que a grade não conhece E que não se lê como hora, com o
        # carrinho tendo prontidão: RECUSA.
        #
        # Isto já passou livre, e o caminho era constrangedor: "09:00-09:30" era
        # recusado, mas "09:00 às 09:30" — o RÓTULO que a própria tela mostra —
        # passava e era gravado. A guarda era derrotável pela string que o
        # sistema exibe. Uma fila offline, um cliente novo ou um copiar-colar
        # bastavam.
        #
        # "A combinar" continua livre porque ele é a AUSÊNCIA de ref (tratada
        # bem antes, no `if not ref`), não um ref ilegível.
        return (
            "Horário combinado não reconhecido. Escolha um da lista "
            f"({name} disponível a partir das {format_clock(ready_at)})."
        )

    start_dt = datetime.combine(day, start, tzinfo=ready_at.tzinfo)
    if start_dt >= ready_at:
        return None

    erro = f"{name} disponível a partir das {format_clock(ready_at)}."
    earliest = context.get("earliest_ref")
    if earliest:
        label = next(
            (w.get("label") for w in context["windows"] if w.get("ref") == earliest), earliest
        )
        return f"{erro} Escolha {label} ou mais tarde."
    return f"{erro} Escolha outra data."
