"""A que horas cada SKU fica PRONTO — a promessa por trás do horário combinado.

Existe uma pergunta só, e três telas a fazem: a loja no checkout, o PDV ao
agendar, e qualquer coisa que venha depois. *"Se tem baguete de tradição no
pedido, dá para prometer as 9h?"* A resposta não pode depender de quem pergunta.

## Três fontes, e por que são três

- **Declarada** — ``Product.metadata["ready_from"]`` (``"HH:MM"``). A casa SABE
  que a baguete de tradição sai depois do meio-dia; isto é a porta para dizer
  isso. Irmã de ``made_to_order`` e ``allows_next_day_sale``: metadata do
  Product, zero migração no Core.
- **Observada** — a mediana da hora de término das WorkOrders recentes daquele
  SKU. Mede o que a casa REALMENTE fez, e cobre o produto que ninguém declarou.
- **A fornada fechada do dia** — quando quem pergunta informa o dia (o PDV ao
  agendar, o checkout da loja), o ``finished_at`` do lote daquele SKU é fato
  vivo: vale mais que a régua fixa e que a mediana do passado.

Quando as três existem, **vence a mais tarde**. A declaração é piso, não teto: um
pão declarado para as 10h que há um mês sai às 11h30 não pode ser prometido para
as 10h só porque o cadastro diz isso — quem paga a diferença é o cliente na
porta. E produto sem histórico nenhum fica com a declaração, que é justamente o
caso que o histórico sozinho deixava passar.

## Por que aqui, e não no storefront

Isto nasceu dentro de ``storefront/services/pickup_slots.py``, e ficou preso lá:
**backstage não pode importar storefront**. Enquanto a resposta morasse na loja,
o PDV não tinha como consultá-la — e não consultava, o que fazia do balcão o
caminho mais curto para prometer um horário impossível. Aqui os dois alcançam.

Este módulo não sabe o que é um "slot". Ele responde a hora; quem casa isso com a
grade de horários é ``fulfillment_window``.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta
from statistics import median

from django.utils import timezone

logger = logging.getLogger(__name__)


class ReadinessUnavailable(RuntimeError):
    """A prontidão não pôde ser apurada — e isso NÃO é "sem restrição".

    Existe porque os dois estados eram o mesmo dicionário vazio: "este SKU não
    tem hora conhecida" (legítimo, libera) e "não consegui perguntar" (falha, e
    liberar por causa dela é prometer o que a casa não pode cumprir).
    """


#: De quanto em quanto tempo a hora observada é arredondada PARA CIMA. Prometer
#: 11:07 é precisão que a padaria não tem; 11:30 é promessa que ela cumpre.
DEFAULT_ROUNDING_MINUTES = 30

#: Janela de histórico de produção considerada.
DEFAULT_HISTORY_DAYS = 30


def _local_date() -> date:
    # O dia da casa é o do Django, não o do relógio do processo: o fallback
    # anterior (date.today()) escondia um Django sem fuso atrás da data do host.
    return timezone.localdate()


def parse_clock(raw) -> time | None:
    """``"HH:MM"`` → ``time``, ou ``None`` quando não dá para ler.

    Aceita ``"09:00"``, ``"9:00"`` e ``"09:00:00"``. Lixo devolve ``None`` — e
    ``None`` aqui significa "não declarado", nunca "meia-noite": um cadastro
    torto não pode virar uma promessa de madrugada.
    """
    if isinstance(raw, time):
        return raw.replace(second=0, microsecond=0)
    text = str(raw or "").strip()
    if not text:
        return None
    parts = text.split(":")
    if len(parts) < 2:
        return None
    try:
        hour, minute = int(parts[0]), int(parts[1])
    except (TypeError, ValueError):  # silêncio-deliberado: hora ilegível é sem hora (None), como a fora da faixa
        return None
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return time(hour, minute)


def clock_hhmm(value: time | None) -> str:
    """O ``"HH:MM"`` que se grava e trafega (``ready_from``, ``starts_at``): quem lê é código.

    Para a tela, a hora é ``shopman.utils.formatting.format_clock`` ("12h45").
    """
    return value.strftime("%H:%M") if isinstance(value, time) else ""  # hora-ok: contrato HH:MM, lido por código


def declared_ready_times(skus: list[str]) -> dict[str, time]:
    """O que a CASA declarou, por SKU — ``Product.metadata["ready_from"]``.

    SKU sem declaração (ou com declaração ilegível) simplesmente não aparece no
    resultado: ausência é ausência, e quem decide o que fazer com ela é o
    chamador.
    """
    if not skus:
        return {}
    # Mesma razão de `observed_ready_times`: {} aqui significaria "a casa não
    # declarou nada", que LIBERA qualquer horário. Banco fora do ar não vira
    # permissão.
    try:
        from shopman.offerman.models import Product

        rows = list(Product.objects.filter(sku__in=list(skus)).values_list("sku", "metadata"))
    except Exception as exc:
        raise ReadinessUnavailable("não deu para ler as declarações do catálogo") from exc

    out: dict[str, time] = {}
    for sku, metadata in rows:
        declared = parse_clock((metadata or {}).get("ready_from"))
        if declared is not None:
            out[str(sku)] = declared
    return out


def observed_ready_times(
    skus: list[str],
    *,
    history_days: int = DEFAULT_HISTORY_DAYS,
    rounding_minutes: int = DEFAULT_ROUNDING_MINUTES,
) -> dict[str, time]:
    """O que a casa REALMENTE fez — mediana do término das WorkOrders recentes.

    Arredonda para cima na granularidade de ``rounding_minutes``. SKU sem fornada
    na janela não aparece.
    """
    if not skus:
        return {}
    try:
        from shopman.shop.adapters import get_adapter

        production = get_adapter("production")
    except Exception:
        # Sem o adapter de produção, a prontidão observada some da promessa.
        logger.warning("product_readiness.production_adapter_failed", exc_info=True)
        return {}

    cutoff = _local_date() - timedelta(days=max(0, history_days))
    # ⚠️ Falhar ABERTO aqui seria o pior default possível: prontidão vazia =
    # nenhuma janela restrita = a baguete das 12h oferecida para as 7h. Este eixo
    # é PROMESSA ao cliente, e o `except` largo que existia devolvia {} — o mesmo
    # valor de "não há histórico" — para um banco fora do ar. Quem chama decide o
    # que fazer, mas precisa SABER que não sabe.
    try:
        work_orders = production.get_finished_work_orders(list(skus), cutoff)
    except Exception as exc:
        raise ReadinessUnavailable("não deu para ler o histórico de produção") from exc

    minutes_by_sku: dict[str, list[float]] = {}
    for sku, finished_at in work_orders:
        local_dt = _localize(finished_at)
        minutes_by_sku.setdefault(str(sku), []).append(local_dt.hour * 60 + local_dt.minute)

    out: dict[str, time] = {}
    for sku, minutes_list in minutes_by_sku.items():
        if not minutes_list:
            continue
        rounded = _round_up_minutes(median(minutes_list), rounding_minutes)
        out[sku] = time(min(int(rounded // 60), 23), int(rounded % 60))
    return out


def _localize(value):
    if hasattr(value, "astimezone"):
        try:
            from django.utils import timezone as tz

            return value.astimezone(tz.get_current_timezone())
        except Exception:  # silêncio-deliberado: sem fuso legível, a hora segue no fuso em que veio
            logger.debug("product_readiness: could not localize finish time", exc_info=True)
    return value


def _round_up_minutes(minutes: float, granularity: int) -> int:
    import math

    if granularity <= 0:
        return int(minutes)
    return int(math.ceil(minutes / granularity) * granularity)


def ready_times_for(
    skus: list[str],
    *,
    day: date | None = None,
    as_instant: bool = False,
    history_days: int | None = None,
    rounding_minutes: int | None = None,
) -> dict[str, time | datetime]:
    """A hora de prontidão que VALE, por SKU — as três fontes reunidas.

    Declarada, observada e a fornada fechada de ``day`` (quando ``day`` é
    informado): a mais TARDE vence. Ver o cabeçalho do módulo para o porquê da
    direção. Sem ``history_days``/``rounding_minutes``, vale a configuração da
    casa: ``Shop.defaults["pickup_slot_config"]``, editável no Admin e a mesma
    para toda superfície (loja, concierge, PDV). Sem configuração, os padrões
    do módulo. ``as_instant`` devolve o ``datetime`` que venceu (a janela do
    dia precisa dele para não confundir 01h do dia seguinte com 01h do dia).
    """
    unique = sorted({str(sku) for sku in (skus or []) if sku})
    if not unique:
        return {}
    if history_days is None or rounding_minutes is None:
        try:
            from shopman.shop.models import Shop

            shop = Shop.load()
            raw = (shop.defaults or {}).get("pickup_slot_config") if shop else None
        except Exception as exc:
            # Não ler a régua da casa não vira "régua padrão": a prontidão
            # medida com outra régua seria uma promessa que ninguém fez.
            raise ReadinessUnavailable("não deu para ler a configuração de prontidão da loja") from exc
        config = raw if isinstance(raw, dict) else {}
        if history_days is None:
            configured = config.get("history_days")
            history_days = configured if isinstance(configured, int) and configured >= 0 else DEFAULT_HISTORY_DAYS
        if rounding_minutes is None:
            configured = config.get("rounding_minutes")
            rounding_minutes = (
                configured if isinstance(configured, int) and configured > 0 else DEFAULT_ROUNDING_MINUTES
            )
    def _live_of_day() -> dict[str, time]:
        """A hora REAL das fornadas fechadas deste dia — a fonte viva.

        As outras duas fontes são estimativas: a declaração é uma régua fixa e
        a mediana de 30 dias fala do passado. O lote que JÁ SAIU no dia é o
        fato de hoje: se ele terminou às 15h, a promessa não pode continuar
        dizendo 12h só porque o cadastro diz 12h. Quando há mais de um lote do
        mesmo SKU no dia, vale o ÚLTIMO pelo INSTANTE, não pelo relógio: um lote
        que termina 01h do dia seguinte é o último do dia dele. A candidata mais
        tarde vence, e prometer antes do último lote é o erro que o cliente paga
        na porta.
        """
        try:
            from shopman.shop.adapters import get_adapter

            production = get_adapter("production")
        except Exception:
            logger.warning("product_readiness.production_adapter_failed", exc_info=True)
            return {}
        # Adapter de produção é plugável: um antigo, sem esta leitura, devolve
        # ausência (a declaração/mediana continuam valendo), nunca derruba a
        # promessa. Falha de BANCO na leitura é outra coisa e sobe como
        # ReadinessUnavailable, a mesma régua de `observed_ready_times`.
        read_day = getattr(production, "get_finished_work_orders_for_day", None)
        if read_day is None:
            return {}
        try:
            work_orders = read_day(unique, day)
        except Exception as exc:
            raise ReadinessUnavailable("não deu para ler as fornadas do dia") from exc
        latest: dict[str, datetime] = {}
        for sku, finished_at in work_orders:
            local_dt = _localize(finished_at)
            current = latest.get(str(sku))
            if current is None or local_dt > current:
                latest[str(sku)] = local_dt
        return latest

    declared = declared_ready_times(unique)
    observed = observed_ready_times(
        unique, history_days=history_days, rounding_minutes=rounding_minutes
    )
    def _on_day(value: time) -> datetime:
        """A hora ``value`` no dia ``day``, no fuso da casa (para comparar com a fornada)."""
        try:
            from django.utils import timezone

            return datetime.combine(day, value, tzinfo=timezone.get_current_timezone())
        except Exception:  # silêncio-deliberado: sem fuso legível, compara no relógio local do processo
            logger.debug("product_readiness: could not localize declared/observed time", exc_info=True)
            return datetime.combine(day, value)

    live = _live_of_day() if day is not None else {}
    out: dict[str, time] = {}
    for sku in unique:
        if day is None:
            candidates = [t for t in (declared.get(sku), observed.get(sku)) if t is not None]
            if candidates:
                out[sku] = max(candidates)
            continue
        # Declarada e observada são horas DO DIA; a fornada viva é um INSTANTE.
        # Comparar tudo como instante é o que faz o lote das 01h do dia seguinte
        # vencer a declaração das 12h (ele é mais tarde), sem voltar a comparar
        # só o relógio.
        candidates_dt = [
            _on_day(t) for t in (declared.get(sku), observed.get(sku)) if t is not None
        ]
        if live.get(sku) is not None:
            candidates_dt.append(live[sku])
        if candidates_dt:
            winner = max(candidates_dt)
            out[sku] = winner if as_instant else winner.time()
    return out


def open_lot_ready_times(
    skus: list[str],
    *,
    day: date,
    now: datetime,
    history_days: int = DEFAULT_HISTORY_DAYS,
) -> dict[str, datetime | None]:
    """Quando o lote ABERTO de ``day`` deve fechar, por SKU (#5074).

    É a previsão da Produção pelo ritmo medido: a mediana da duração
    início→término dos lotes fechados recentes do SKU. O lote em produção fecha
    no início real mais essa duração; o só planejado, no melhor caso, agora
    mais essa duração (ele ainda nem começou). Com mais de um lote aberto, vale
    o que fecha primeiro: é ele que põe o item na vitrine.

    SKU com lote aberto e sem previsão (sem ritmo medido, ou lote planejado sem
    início) vem com ``None``: quem pergunta não pode tratar a falta como
    "agora". SKU sem lote aberto em ``day`` não aparece.
    """
    if not skus:
        return {}
    try:
        from shopman.shop.adapters import get_adapter

        production = get_adapter("production")
    except Exception:
        logger.warning("product_readiness.production_adapter_failed", exc_info=True)
        return {}
    read_open = getattr(production, "get_open_work_orders_for_day", None)
    read_durations = getattr(production, "get_finished_durations", None)
    if read_open is None or read_durations is None:
        return {}
    cutoff = _local_date() - timedelta(days=max(0, history_days))
    try:
        lots = read_open(list(skus), day)
        finished = read_durations(list(skus), cutoff) if lots else []
    except Exception as exc:
        raise ReadinessUnavailable("não deu para ler os lotes abertos do dia") from exc

    durations: dict[str, list[float]] = {}
    for sku, started_at, finished_at in finished:
        minutes = (finished_at - started_at).total_seconds() / 60
        if 0 < minutes < 24 * 60:
            durations.setdefault(str(sku), []).append(minutes)

    out: dict[str, datetime | None] = {}
    for sku, started_at in lots:
        sku = str(sku)
        pace = median(durations[sku]) if durations.get(sku) else None
        start = started_at or now
        eta = start + timedelta(minutes=pace) if pace is not None else None
        if sku not in out or (eta is not None and (out[sku] is None or eta < out[sku])):
            out[sku] = eta
    return out


def bottleneck(skus: list[str], **kwargs) -> tuple[time | datetime | None, str]:
    """O SKU que segura o pedido, e a que horas ele libera.

    ``(None, "")`` quando nada no carrinho tem hora conhecida — e aí quem decide
    o que fazer com o silêncio é o chamador. Aqui não se inventa restrição nem se
    dá passe livre.
    """
    times = ready_times_for(skus, **kwargs)
    if not times:
        return None, ""
    sku = max(times, key=lambda key: times[key])
    return times[sku], sku


def product_names(skus: list[str]) -> dict[str, str]:
    """``{sku: nome}`` para o motivo poder falar em português de balcão.

    "A baguete de tradição disponível a partir das 12h" responde a pergunta que o
    operador vai ouvir; "BAG-TRAD disponível a partir das 12h" faz ele abrir o
    Admin com o cliente na frente.
    """
    if not skus:
        return {}
    try:
        from shopman.offerman.models import Product

        return {
            str(sku): str(name or sku)
            for sku, name in Product.objects.filter(sku__in=list(skus)).values_list("sku", "name")
        }
    except Exception:
        logger.warning("product_readiness: name lookup failed skus=%s", skus, exc_info=True)
        return {}
