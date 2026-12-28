"""Avaliação dos alarmes do B.I. contra a camada de leitura (BI-DATA-FOUNDATION-PLAN §7.2).

Um ciclo: para cada regra ativa, medir, comparar com a régua, respeitar o
cooldown, registrar o que viu e — se disparou — avisar pelo bus do operador
(``OperatorAlert``) e gravar o ``BIAlertEvent``. Nada aqui lê dado cru: a
série diária vem de ``sales_series.daily_sales`` (materializada quando há
cobertura), os lotes de ``ImportBatch``.

**Sem amostra a regra não opina.** Ontem fechado ou atrapalhado, baseline
com menos de ``MIN_BASELINE_SAMPLES`` dias parecidos, origem que nunca teve
lote E nunca foi esperada: ``Reading.fired=False`` com o motivo em
``message`` — o Admin mostra "não opinou, porque…", nunca um zero inventado.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, timedelta

from django.core.cache import cache
from django.db import transaction
from django.db.models import Count
from django.utils import timezone
from shopman.utils.formatting import format_local

logger = logging.getLogger(__name__)

#: Mesmo dia da semana com menos dias que isto no baseline não é baseline.
MIN_BASELINE_SAMPLES = 3


@dataclass(frozen=True)
class Reading:
    value: float | None
    baseline: float | None
    fired: bool
    message: str
    #: Só na quebra de caixa: os turnos da janela que fecharam com diferença. Turno novo aqui é diferença nova.
    variance_shifts: list[int] | None = None
    #: Destes, os das gavetas acima da régua.
    over_shifts: list[int] | None = None

    def as_json(self) -> dict:
        reading = {"value": self.value, "baseline": self.baseline, "fired": self.fired, "message": self.message}
        return reading if self.variance_shifts is None else {**reading, "variance_shifts": self.variance_shifts}


@dataclass
class CycleSummary:
    evaluated: int = 0
    fired: int = 0
    silenced: int = 0  # disparou, mas dentro do cooldown: não avisou de novo
    abstained: int = 0  # sem amostra para opinar


def evaluate_all(*, now=None) -> CycleSummary:
    """Avalia toda regra ativa. Falha de uma não derruba as outras (o worker continua)."""
    from shopman.backstage.models import BIAlertRule

    now = now or timezone.now()
    summary = CycleSummary()
    for rule in BIAlertRule.objects.filter(is_active=True).order_by("ref"):
        try:
            _evaluate(rule, now, summary)
        except Exception:
            logger.exception("bi.alerts: regra %s falhou na avaliação (ciclo continua)", rule.ref)
    return summary


def _measure(rule, now) -> Reading:
    from shopman.backstage.models import BIAlertRule

    Metric = BIAlertRule.Metric
    today = timezone.localtime(now).date()
    if rule.metric == Metric.IMPORT_SILENCE:
        return import_silence(rule, now=now)
    if rule.metric == Metric.DAILY_REVENUE_VS_BASELINE:
        return revenue_vs_baseline(rule, today=today)
    if rule.metric == Metric.NATIVE_OVERRIDES_HISTORY:
        return native_overrides_history(rule, today=today)
    if rule.metric == Metric.CASH_VARIANCE_BY_DRAWER:
        return cash_variance_by_drawer(rule, today=today)
    if rule.metric == Metric.CURATION_PENDING:
        return curation_pending(rule)
    return Reading(value=None, baseline=None, fired=False, message=f"métrica desconhecida: {rule.metric}")


def _evaluate(rule, now, summary: CycleSummary) -> None:
    reading = _measure(rule, now)
    summary.evaluated += 1
    if reading.value is None and not reading.fired:
        summary.abstained += 1

    fields = ["last_evaluated_at", "last_reading"]
    new_variance = _has_new_variance((rule.last_reading or {}).get("variance_shifts"), reading)
    rule.last_evaluated_at = now
    rule.last_reading = reading.as_json()
    if reading.fired:
        # Diferença nova no caixa não espera a pausa do aviso anterior.
        in_cooldown = not new_variance and rule.last_fired_at is not None and (
            now - rule.last_fired_at < timedelta(minutes=rule.cooldown_minutes)
        )
        if in_cooldown:
            summary.silenced += 1
        else:
            _fire(rule, reading, now, reopen=new_variance)
            rule.last_fired_at = now
            fields.append("last_fired_at")
            summary.fired += 1
    elif (reading.value is not None or reading.variance_shifts is not None) and (still_open := _open_alert(rule)):
        # A leitura voltou à régua, ou a quebra saiu da janela: o aviso fecha sozinho. Sem amostra
        # (``value`` vazio) as outras regras não opinam; no caixa, janela sem turno é janela sem quebra.
        from shopman.backstage.services.alerts import resolve_alert_pk

        resolve_alert_pk(still_open.pk, actor="sistema: a leitura do B.I. voltou à régua")
    # A história da regra é a régua que o gestor mudou; a leitura deste ciclo é
    # operação e não pode engordar a tabela a cada cinco minutos.
    rule.skip_history_when_saving = True
    rule.save(update_fields=fields)


#: O tipo de OperatorAlert por métrica — o bus do operador fala o vocabulário dele.
_ALERT_TYPE_BY_METRIC = {
    "import_silence": "bi_import_silence",
    "daily_revenue_vs_baseline": "bi_below_baseline",
    "native_overrides_history": "bi_source_conflict",
    "cash_variance_by_drawer": "bi_cash_variance",
    "curation_pending": "bi_curation_pending",
}

#: O que o operador lê quando a métrica é apuração de caixa: nem nome, nem
#: valor. O detalhe mora no BIAlertEvent, que o Admin só mostra a quem audita.
_CASH_AUDIT_PUBLIC_MESSAGE = (
    "quebra de caixa acumulada passou da régua em {count} gaveta(s) nos últimos {days} dias. "
    "Detalhe no B.I. › Caixa (quem audita)."
)

#: Idem para o faturamento: o dia fraco é informação de quem está no balcão, mas
#: nenhum número do faturamento é, para o Gerente e o Caixa, nem o valor em reais
#: nem a proporção do esperado. Dono, 21/11/2026: "não quero que eles saibam ou que
#: possam ter um panorama sobre o quanto está sendo faturado pela casa." A versão
#: gravada no alerta não tem número; quem lê o B.I. ou audita o caixa recebe a
#: proporção na hora de servir (``revenue_share_messages``), por papel.
#:
#: ⚠️ Não bastava mover a métrica para `AUDIT_ONLY_METRICS`: aí o GERENTE perderia
#: o aviso, e ele é justamente quem age sobre um dia fraco. A leitura íntegra
#: continua no `BIAlertEvent`, que já é gateado.
_REVENUE_PUBLIC_MESSAGE = "as vendas de {dia} ficaram abaixo do esperado. Detalhe no B.I. › Vendas."

#: A mesma leitura para quem PODE ter o panorama (lê o B.I. ou audita o caixa): a
#: proporção do esperado, como a decisão escrita sempre deu ao Dono. O alerta é
#: gravado com a versão sem número; o sino troca por esta na hora de servir, por
#: papel (``revenue_share_messages``).
_REVENUE_SHARE_MESSAGE = "o faturamento de {dia} ficou em {share:.0f}% do esperado. Detalhe no B.I. › Vendas."


def _revenue_day(message: str) -> str:
    """O dia sai da própria mensagem íntegra, que já o formata como "14/08 (sexta)"."""
    return message.split(" faturou")[0] if " faturou" in (message or "") else "o dia"


def revenue_share_messages(alert_pks) -> dict[int, str]:
    """``{pk do OperatorAlert: mensagem com a proporção}`` dos avisos de dia fraco.

    Uma consulta para o sino inteiro. Só quem chama sabe se o leitor pode ver o
    número (``can_view_bi`` ou ``can_audit_cash``); sem essa pergunta respondida,
    nada aqui deve ser servido.
    """
    from shopman.backstage.models import BIAlertEvent, BIAlertRule

    pks = [pk for pk in alert_pks if pk]
    if not pks:
        return {}
    messages: dict[int, str] = {}
    events = BIAlertEvent.objects.filter(
        operator_alert_id__in=pks, rule__metric=BIAlertRule.Metric.DAILY_REVENUE_VS_BASELINE,
    ).select_related("rule")
    for event in events:
        baseline = float(event.baseline or 0)
        share = (float(event.value or 0) / baseline * 100) if baseline else 0.0
        text = _REVENUE_SHARE_MESSAGE.format(dia=_revenue_day(event.message), share=share)
        messages[event.operator_alert_id] = f"{event.rule.label}: {text}"
    return messages

#: Marca de dinheiro na mensagem. O alerta de operador é servido sob um predicado
#: que é um OR de TODAS as personas operacionais — e o grupo Caixa satisfaz dois
#: deles. O `setup_groups` diz por escrito: "quem vê dinheiro é quem audita".
_MONEY_MARK = "R$"

#: Rede de segurança quando a métrica é nova e ninguém escreveu a versão pública.
#: Falhar fechado: o operador perde o detalhe, não a loja perde a fronteira.
_REDACTED_FALLBACK = "{label} disparou. Detalhe no B.I."


def _public_message(rule, reading: Reading) -> str:
    """A versão que vai para o bus do operador — sem valor em reais.

    O bus é servido sob um predicado que é um OR de todas as personas operacionais,
    e o grupo Caixa satisfaz dois deles. Mandar a leitura íntegra para lá contraria
    uma decisão escrita no próprio `setup_groups.py`: *"Dinheiro fica de fora, e não
    é esquecimento… quem vê dinheiro é quem audita."*

    A leitura íntegra NÃO se perde: ela continua no `BIAlertEvent`, que o Admin só
    mostra a quem tem a permissão.

    ⚠️ A última linha é rede, não decoração. Uma métrica nova que carregue reais na
    mensagem e ninguém tenha lembrado de redigir a versão pública sai redigida à
    força, com o operador perdendo o detalhe — em vez de a loja perder a fronteira.
    """
    from shopman.backstage.models import BIAlertRule

    if rule.metric in BIAlertRule.AUDIT_ONLY_METRICS:
        return _CASH_AUDIT_PUBLIC_MESSAGE.format(
            count=int(reading.value or 0), days=int(rule.lookback_days or 0),
        )

    if rule.metric == BIAlertRule.Metric.DAILY_REVENUE_VS_BASELINE:
        return _REVENUE_PUBLIC_MESSAGE.format(dia=_revenue_day(reading.message))

    if _MONEY_MARK in (reading.message or ""):
        return _REDACTED_FALLBACK.format(label=rule.label)

    return reading.message


def _has_new_variance(seen: list[int] | None, reading: Reading) -> bool:
    """Alguma gaveta acima da régua tem turno com diferença que a última leitura não viu?

    O total não serve de prova: ele sobe e desce só com um dia saindo da janela.
    """
    return seen is not None and bool(set(reading.over_shifts or []) - set(seen))


def _open_alert(rule):
    """O aviso ainda aberto desta regra, quando ela mede um ESTADO.

    O dia fraco é um fato por dia, e cada um tem o seu aviso. As outras métricas medem um
    estado que dura (a quebra dos últimos 7 dias): repetir o aviso a cada dia empilhava sete
    vezes a mesma quebra.
    """
    from shopman.backstage.models import BIAlertRule, OperatorAlert

    if rule.metric == BIAlertRule.Metric.DAILY_REVENUE_VS_BASELINE:
        return None
    return OperatorAlert.objects.filter(bi_alert_events__rule=rule, resolved_at__isnull=True).order_by("-pk").first()


def _fire(rule, reading: Reading, now, *, reopen: bool = False) -> None:
    from shopman.backstage.models import BIAlertEvent
    from shopman.backstage.services.alerts import create_alert
    from shopman.shop.adapters import alert as alert_adapter

    alert_type = _ALERT_TYPE_BY_METRIC[rule.metric]
    public_message = _public_message(rule, reading)
    text = f"{rule.label}: {public_message}"
    with transaction.atomic():
        operator_alert = _open_alert(rule)
        if operator_alert is None:
            operator_alert = create_alert(type=alert_type, severity=rule.severity, message=text)
        else:
            # O aviso segue a leitura; o Visto de ontem não vale para a diferença nova de hoje.
            alert_adapter.revise(operator_alert.pk, message=text, severity=rule.severity, reopen=reopen)
        BIAlertEvent.objects.create(
            rule=rule,
            severity=rule.severity,
            value=reading.value,
            baseline=reading.baseline,
            message=reading.message,
            operator_alert=operator_alert,
        )


# ── Métricas ────────────────────────────────────────────────────────────────


def import_silence(rule, *, now) -> Reading:
    """Dias desde o último lote concluído da origem, contra a cadência esperada."""
    from shopman.backstage.models import ImportBatch

    last = (
        ImportBatch.objects.filter(source=rule.source, status=ImportBatch.Status.DONE)
        .order_by("-imported_at")
        .values_list("imported_at", flat=True)
        .first()
    )
    expected = int(rule.expected_every_days or 0)
    if last is None:
        return Reading(
            value=None, baseline=float(expected), fired=True,
            message=f"nenhum lote de '{rule.source}' concluído até hoje; esperado a cada {expected} dias",
        )
    age_days = (now - last).total_seconds() / 86400
    if age_days > expected:
        return Reading(
            value=round(age_days, 1), baseline=float(expected), fired=True,
            message=(
                f"último lote de '{rule.source}' há {age_days:.0f} dias "
                f"({format_local(last, '%d/%m {clock}')}); esperado a cada {expected} dias"
            ),
        )
    return Reading(
        value=round(age_days, 1), baseline=float(expected), fired=False,
        message=f"último lote de '{rule.source}' há {age_days:.0f} dias, dentro do esperado",
    )


def revenue_vs_baseline(rule, *, today: date) -> Reading:
    """Faturamento de ontem contra a média do mesmo dia da semana nas últimas N semanas.

    Ontem, porque o dia de hoje ainda está acontecendo. Dias fechados ou
    atrapalhados (``untrustworthy_days``) não entram no baseline nem valem
    como "ontem" — fechado não é zero, e dia sem luz não ensina demanda.
    """
    from shopman.backstage.projections.sales_series import daily_sales
    from shopman.backstage.services.day_similarity import untrustworthy_days

    target = today - timedelta(days=1)
    weeks = int(rule.baseline_weeks or 0)
    since = target - timedelta(days=7 * weeks)
    excluded = untrustworthy_days(since=since, until=target)
    if target in excluded:
        return Reading(value=None, baseline=None, fired=False,
                       message=f"{target:%d/%m} foi dia fechado ou atrapalhado: sem leitura")

    series = daily_sales(since, target)
    samples = [
        series[day].revenue_q
        for day in (target - timedelta(days=7 * k) for k in range(1, weeks + 1))
        if day not in excluded and day in series and series[day].orders > 0
    ]
    if len(samples) < MIN_BASELINE_SAMPLES:
        return Reading(
            value=None, baseline=None, fired=False,
            message=f"só {len(samples)} {_weekday_name(target)}(s) parecido(s) nas últimas {weeks} semanas: sem baseline",
        )
    baseline = sum(samples) / len(samples)
    measured = float(series[target].revenue_q) if target in series else 0.0
    threshold = int(rule.threshold_percent or 0)
    share = (measured / baseline * 100) if baseline else 0.0
    if share < threshold:
        return Reading(
            value=measured, baseline=baseline, fired=True,
            message=(
                f"{target:%d/%m} ({_weekday_name(target)}) faturou {_brl(measured)}, "
                f"{share:.0f}% do esperado ({_brl(baseline)} na média de {len(samples)} "
                f"{_weekday_name(target)}s); régua: {threshold}%"
            ),
        )
    return Reading(
        value=measured, baseline=baseline, fired=False,
        message=f"{target:%d/%m}: {share:.0f}% do esperado, acima da régua de {threshold}%",
    )


def native_overrides_history(rule, *, today: date) -> Reading:
    """Dias recentes em que um punhado de pedidos nativos apagou muito histórico.

    Lê o guard persistido na série diária (``DailySalesFact.historical_dropped``);
    sem a série materializada para a janela, recompõe pela canônica. Um pedido
    de teste num dia antigo apaga ~110 vendas do Yooga daquele dia — a regra é
    certa, ficar mudo é que não era.
    """
    from shopman.backstage.bi.canonical import read_sales
    from shopman.backstage.bi.daily_series import materialized
    from shopman.backstage.models import DailySalesFact

    days = int(rule.lookback_days or 7)
    since, until = today - timedelta(days=days - 1), today
    max_native = int(rule.max_native_orders or 0)
    min_dropped = int(rule.min_historical_dropped or 0)

    if materialized(since, until) is not None:
        rows = DailySalesFact.objects.filter(
            date__range=(since, until), source="shopman", historical_dropped__gt=min_dropped,
            orders__lte=max_native,
        ).values_list("date", "orders", "historical_dropped")
        hits = [(day, orders, dropped) for day, orders, dropped in rows]
    else:
        window = read_sales(since, until)
        native_per_day: dict[date, int] = {}
        for sale in window.sales:
            if sale.source == "shopman":
                native_per_day[sale.day] = native_per_day.get(sale.day, 0) + 1
        hits = [
            (day, native_per_day[day], dropped)
            for day, dropped in sorted(window.historical_dropped.items())
            if native_per_day.get(day, 0) <= max_native and dropped > min_dropped
        ]
    if not hits:
        return Reading(value=0.0, baseline=float(min_dropped), fired=False,
                       message=f"nenhum dia nos últimos {days} em que pedido nativo apagou histórico acima da régua")
    worst = max(hits, key=lambda hit: hit[2])
    listing = "; ".join(f"{day:%d/%m}: {orders} nativo(s) apagaram {dropped}" for day, orders, dropped in hits)
    return Reading(
        value=float(worst[2]), baseline=float(min_dropped), fired=True,
        message=f"{len(hits)} dia(s) em que um pedido nativo apagou histórico: {listing}",
    )


def cash_variance_by_drawer(rule, *, today: date) -> Reading:
    """|Σ quebra| por GAVETA nos turnos fechados da janela, contra a régua em centavos.

    Por gaveta, e não por pessoa, porque a custódia é do terminal: várias pessoas
    trabalham dentro do mesmo turno e a nota que sumiu não deixa lançamento. Somar
    a quebra "da Joyce" quando três passaram pela gaveta seria inventar um culpado.

    O nome entra APENAS quando o livro prova que uma pessoa só lançou naquele
    turno (``sole_operator_key``) — aí a atribuição é exata, sem estatística. Num
    balcão pequeno esse é o dia comum, então o sinal não se perde.

    O valor é a CONTAGEM de gavetas acima da régua; o detalhe vai na mensagem do
    disparo, que o Admin só mostra a quem audita.
    """
    from shopman.backstage.bi.sources import cashman

    days = int(rule.lookback_days or 7)
    threshold = abs(int(rule.threshold_q or 0))
    since, until = today - timedelta(days=days - 1), today
    by_drawer: dict[str, int] = {}
    # Quem estava, por gaveta: vira nome na mensagem quando é uma pessoa só em
    # TODOS os turnos somados; some quando a janela mistura gente.
    quem: dict[str, set[str]] = {}
    shifts = 0
    with_variance: dict[int, str] = {}
    for shift in cashman.read_closed_shifts(since, until):
        shifts += 1
        gaveta = shift.terminal_key or "—"
        by_drawer[gaveta] = by_drawer.get(gaveta, 0) + (shift.difference_q or 0)
        if shift.difference_q:
            with_variance[shift.key] = gaveta
        sozinho = shift.sole_operator_key
        quem.setdefault(gaveta, set()).add(sozinho if sozinho else "")
    if not shifts:
        return Reading(value=None, baseline=float(threshold), fired=False, variance_shifts=[],
                       message=f"nenhum turno fechado nos últimos {days} dias: sem leitura")
    over = {gaveta: total for gaveta, total in by_drawer.items() if abs(total) > threshold}
    if not over:
        return Reading(value=0.0, baseline=float(threshold), fired=False, variance_shifts=sorted(with_variance),
                       message=f"{shifts} turno(s) em {days} dias; nenhuma gaveta acima da régua")

    def _rotulo(gaveta: str) -> str:
        nomes = quem.get(gaveta, set())
        # Um nome só, e nenhum turno compartilhado: a quebra tem dono provado.
        if len(nomes) == 1 and "" not in nomes:
            return f"{gaveta} ({next(iter(nomes))})"
        return gaveta

    detail = "; ".join(
        f"{_rotulo(gaveta)}: {'−' if total < 0 else '+'}{_brl(abs(total))}"
        for gaveta, total in sorted(over.items())
    )
    return Reading(
        value=float(len(over)), baseline=float(threshold), fired=True,
        variance_shifts=sorted(with_variance),
        over_shifts=sorted(key for key, gaveta in with_variance.items() if gaveta in over),
        message=f"{len(over)} gaveta(s) com quebra acumulada acima de {_brl(threshold)} em {days} dias: {detail}",
    )


def curation_pending(rule) -> Reading:
    """No último lote concluído da origem, a fatia de linhas sem de-para de produto confirmado."""
    from shopman.backstage.models import ImportBatch, ProductAlias

    batch = (
        ImportBatch.objects.filter(source=rule.source, status=ImportBatch.Status.DONE)
        .order_by("-imported_at")
        .first()
    )
    if batch is None:
        return Reading(value=None, baseline=None, fired=False,
                       message=f"nenhum lote concluído de '{rule.source}': nada a curar")
    confirmed_skus = set(
        ProductAlias.objects.confirmed().filter(source=rule.source).exclude(external_sku="")
        .values_list("external_sku", flat=True)
    )
    confirmed_names = set(
        ProductAlias.objects.confirmed().filter(source=rule.source, external_sku="")
        .values_list("external_name", flat=True)
    )
    # O lote concluído é imutável. Reutilizamos só a distribuição de linhas,
    # nunca a leitura do alarme: confirmar um alias ou mudar a régua vale já.
    counts = _curation_item_counts(batch)
    total = sum(count for _sku, _name, count in counts)
    pending = sum(
        count for sku, name, count in counts
        if not ((sku in confirmed_skus) if sku else ((name or "") in confirmed_names))
    )
    if not total:
        return Reading(value=None, baseline=None, fired=False,
                       message=f"lote #{batch.pk} de '{rule.source}' não tem linhas de item")
    share = pending / total * 100
    threshold = int(rule.threshold_percent or 0)
    message = (
        f"lote #{batch.pk} de '{rule.source}' ({timezone.localtime(batch.imported_at):%d/%m}): "
        f"{pending} de {total} linhas ({share:.0f}%) sem de-para de produto confirmado; régua {threshold}%"
    )
    return Reading(value=round(share, 1), baseline=float(threshold), fired=share > threshold, message=message)


def _brl(cents: float) -> str:
    """Centavos → "R$ 1.234,56", para a frase do alarme."""
    from shopman.utils.monetary import format_money

    return f"R$ {format_money(int(round(cents)))}"


_WEEKDAYS = ("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo")


def _weekday_name(day: date) -> str:
    return _WEEKDAYS[day.weekday()]


def _curation_item_counts(batch) -> list[tuple[str, str, int]]:
    """Uma distribuição por lote concluído, com peso de LINHAS, não de SKUs.

    A identidade inclui o término/contagens da importação. Rebuild cria outro
    lote; um novo lote muda a chave. O TTL limita retenção no Valkey existente.
    Em transação não publicamos dados que ainda podem sofrer rollback.
    """
    from shopman.backstage.models import HistoricalSaleItem

    finished = batch.finished_at.isoformat() if batch.finished_at else "unfinished"
    key = f"bi:curation-items:v1:{batch.pk}:{batch.imported_at.isoformat()}:{finished}:{batch.items_created}"
    try:
        counts = cache.get(key)
    except Exception:
        logger.warning("bi.curation: cache indisponível; lendo distribuição no banco", exc_info=True)
        counts = None
    if counts is not None:
        return counts
    counts = list(
        HistoricalSaleItem.objects.filter(sale__batch=batch).order_by()
        .values("sku", "product_name").annotate(lines=Count("pk"))
        .values_list("sku", "product_name", "lines")
    )

    def publish():
        try:
            cache.set(key, counts, timeout=24 * 60 * 60)
        except Exception:
            logger.warning("bi.curation: distribuição calculada sem cache", exc_info=True)

    transaction.on_commit(publish)
    return counts
