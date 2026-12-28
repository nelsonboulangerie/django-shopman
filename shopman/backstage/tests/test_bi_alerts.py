"""Os primeiros alarmes do B.I.: régua como dado, baseline sem modelo, cooldown obrigatório.

Cobre as duas métricas (importação silenciosa; faturamento de ontem contra a
média do mesmo dia da semana), a abstenção declarada (dia fechado, baseline
curto), o disparo que vira OperatorAlert + BIAlertEvent, o cooldown que cala
sem esquecer, e as regras padrão do seed.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.core.management import call_command
from django.utils import timezone

from shopman.backstage.bi.alerts import evaluate_all, import_silence, revenue_vs_baseline
from shopman.backstage.models import (
    BIAlertEvent,
    BIAlertRule,
    HistoricalSale,
    ImportBatch,
    OperatorAlert,
)
from shopman.backstage.tests.support import historical_batch


def _day(days_ago: int):
    return timezone.localdate() - timedelta(days=days_ago)


def _sale(days_ago: int, total_q: int):
    local = timezone.localtime(timezone.now()).replace(hour=10, minute=0, second=0, microsecond=0)
    HistoricalSale.objects.create(
        batch=historical_batch("yooga"), source="yooga", external_id=HistoricalSale.objects.count() + 1,
        occurred_at=local - timedelta(days=days_ago), total_q=total_q,
    )


@pytest.fixture
def revenue_rule(db):
    return BIAlertRule.objects.create(
        ref="faturamento", label="Faturamento do dia abaixo do esperado",
        metric=BIAlertRule.Metric.DAILY_REVENUE_VS_BASELINE, severity="warning",
        cooldown_minutes=24 * 60, threshold_percent=70, baseline_weeks=4,
    )


@pytest.fixture
def silence_rule(db):
    return BIAlertRule.objects.create(
        ref="silencio", label="Importação do Yooga não chegou",
        metric=BIAlertRule.Metric.IMPORT_SILENCE, severity="warning",
        cooldown_minutes=60, source="yooga", expected_every_days=7,
    )


# ── Faturamento contra o mesmo dia da semana ─────────────────────────────────


@pytest.mark.django_db
def test_yesterday_below_the_same_weekday_average_fires(revenue_rule):
    for weeks_ago in (1, 2, 3, 4):
        _sale(1 + 7 * weeks_ago, 10000)  # quatro "ontens" de semanas passadas: R$ 100
    _sale(1, 5000)  # ontem: R$ 50 = 50% < 70%
    reading = revenue_vs_baseline(revenue_rule, today=timezone.localdate())
    assert reading.fired is True
    assert (reading.value, reading.baseline) == (5000.0, 10000.0)
    assert "50% do esperado" in reading.message


@pytest.mark.django_db
def test_short_baseline_abstains_instead_of_guessing(revenue_rule):
    _sale(8, 10000)
    _sale(15, 10000)
    _sale(1, 100)
    reading = revenue_vs_baseline(revenue_rule, today=timezone.localdate())
    assert reading.fired is False and reading.value is None
    assert "sem baseline" in reading.message


@pytest.mark.django_db
def test_yesterday_without_a_single_sale_on_an_open_day_is_a_loud_zero(revenue_rule):
    for weeks_ago in (1, 2, 3, 4):
        _sale(1 + 7 * weeks_ago, 10000)
    # nada ontem, e o calendário diz que a casa abre — zero é o pior caso, não ausência
    from shopman.backstage.services.day_similarity import untrustworthy_days

    yesterday = _day(1)
    if yesterday in untrustworthy_days(since=yesterday, until=yesterday):
        pytest.skip("ontem é dia fechado no calendário desta loja; o alarme se abstém de propósito")
    reading = revenue_vs_baseline(revenue_rule, today=timezone.localdate())
    assert reading.fired is True and reading.value == 0.0


# ── O que o operador lê, e o que só quem audita lê ───────────────────────────


@pytest.mark.django_db
def test_o_alerta_do_balconista_nao_carrega_reais(revenue_rule):
    """A mensagem íntegra dizia "faturou R$ 3.412,00 … (R$ 7.100,00 na média)".

    O `OperatorAlert` é servido sob um predicado que é um OR de TODAS as personas
    operacionais — e o grupo Caixa satisfaz dois deles. Isso contraria uma decisão
    escrita no próprio `setup_groups.py`: *"Dinheiro fica de fora… quem vê dinheiro
    é quem audita."* E a regra nasce ATIVA no seed, avaliada todo ciclo do worker.
    """
    for weeks_ago in (1, 2, 3, 4):
        _sale(1 + 7 * weeks_ago, 10000)
    _sale(1, 5000)

    evaluate_all()

    alerta = OperatorAlert.objects.latest("id")
    assert "R$" not in alerta.message, f"o balconista leu dinheiro: {alerta.message!r}"
    # Nem a proporção do faturamento (dono, 21/11/2026: nenhum panorama do quanto a
    # casa fatura a quem não audita): número nenhum na mensagem pública.
    assert "%" not in alerta.message, f"o balconista leu a proporção do faturamento: {alerta.message!r}"
    # E não perdeu a informação que é DELE: o dia fraco continua dito.
    assert "abaixo do esperado" in alerta.message
    assert "B.I." in alerta.message


@pytest.mark.django_db
def test_a_leitura_integra_continua_no_evento_que_e_gateado(revenue_rule):
    """Redigir a mensagem pública não pode custar o detalhe de quem PODE ver.

    O `BIAlertEvent` é o que o Admin mostra a quem tem a permissão — é lá que o
    valor em reais tem que continuar inteiro.
    """
    for weeks_ago in (1, 2, 3, 4):
        _sale(1 + 7 * weeks_ago, 10000)
    _sale(1, 5000)

    evaluate_all()

    evento = BIAlertEvent.objects.latest("id")
    assert "R$" in evento.message
    assert evento.value == 5000.0 and evento.baseline == 10000.0


@pytest.mark.django_db
def test_metrica_nova_com_dinheiro_sai_redigida_a_forca(revenue_rule):
    """Rede de segurança: falhar fechado quando ninguém escreveu a versão pública.

    O dia em que alguém acrescentar uma métrica que carrega reais e esquecer de
    redigir a mensagem pública, o operador perde o DETALHE — não a loja perde a
    fronteira. Aqui a métrica é simulada trocando o `metric` da regra por um que
    não tem versão pública própria.
    """
    from shopman.backstage.bi.alerts import Reading, _public_message

    regra = revenue_rule
    regra.metric = BIAlertRule.Metric.NATIVE_OVERRIDES_HISTORY
    leitura = Reading(value=1.0, baseline=None, fired=True, message="3 dias apagaram R$ 4.200,00")

    publica = _public_message(regra, leitura)

    assert "R$" not in publica
    assert regra.label in publica


# ── Importação silenciosa ────────────────────────────────────────────────────


@pytest.mark.django_db
def test_import_silence_fires_when_the_expected_batch_is_late_or_never_came(silence_rule):
    never = import_silence(silence_rule, now=timezone.now())
    assert never.fired is True and "nenhum lote" in never.message

    ImportBatch.objects.create(source="yooga", status="done", file_sha256="a" * 64)
    fresh = import_silence(silence_rule, now=timezone.now())
    assert fresh.fired is False

    late = import_silence(silence_rule, now=timezone.now() + timedelta(days=8))
    assert late.fired is True and late.value >= 8
    # Lote que FALHOU não conta como chegada.
    ImportBatch.objects.create(source="yooga", status="failed", file_sha256="b" * 64)
    assert import_silence(silence_rule, now=timezone.now() + timedelta(days=8)).fired is True


# ── O ciclo: avisa, registra, respeita o cooldown ────────────────────────────


@pytest.mark.django_db
def test_a_fired_rule_warns_the_operator_once_and_then_keeps_quiet(silence_rule):
    first = evaluate_all()
    assert (first.evaluated, first.fired, first.silenced) == (1, 1, 0)
    event = BIAlertEvent.objects.get()
    alert = OperatorAlert.objects.get()
    assert event.operator_alert == alert
    assert alert.type == "bi_import_silence" and alert.severity == "warning"
    assert alert.message.startswith("Importação do Yooga não chegou: ")
    silence_rule.refresh_from_db()
    assert silence_rule.last_fired_at is not None and silence_rule.last_reading["fired"] is True

    second = evaluate_all()  # dentro do cooldown de 60 min: mede, registra, não grita
    assert (second.fired, second.silenced) == (0, 1)
    assert OperatorAlert.objects.count() == 1 and BIAlertEvent.objects.count() == 1

    third = evaluate_all(now=timezone.now() + timedelta(hours=2))
    assert third.fired == 1
    # O mesmo estado: o disparo entra na história, e o aviso aberto continua um só.
    assert BIAlertEvent.objects.count() == 2 and OperatorAlert.objects.count() == 1


@pytest.mark.django_db
def test_o_aviso_de_estado_fecha_quando_a_leitura_volta_e_reabre_no_episodio_seguinte(silence_rule):
    evaluate_all()
    ImportBatch.objects.create(source="yooga", status="done", file_sha256="a" * 64)
    evaluate_all()
    assert OperatorAlert.objects.get().resolved_at is not None

    evaluate_all(now=timezone.now() + timedelta(days=9))
    assert OperatorAlert.objects.filter(resolved_at__isnull=True).count() == 1
    assert OperatorAlert.objects.count() == 2


@pytest.mark.django_db
def test_o_dia_fraco_e_um_aviso_por_dia(revenue_rule):
    for days_ago in (8, 15, 22, 29):
        _sale(days_ago, 100000)
        _sale(days_ago - 1, 100000)
    _sale(1, 1000)
    evaluate_all()
    BIAlertRule.objects.update(last_fired_at=timezone.now() - timedelta(days=2))
    evaluate_all()
    assert OperatorAlert.objects.count() == 2


@pytest.mark.django_db
def test_inactive_rules_are_not_evaluated(silence_rule):
    silence_rule.is_active = False
    silence_rule.save()
    assert evaluate_all().evaluated == 0
    assert OperatorAlert.objects.count() == 0


@pytest.mark.django_db
def test_command_and_worker_wiring(silence_rule, capsys):
    from shopman.shop.management.commands.maintenance_worker import MAINTENANCE_COMMANDS

    call_command("evaluate_bi_alerts")
    assert "1 avaliados, 1 disparados" in capsys.readouterr().out
    assert MAINTENANCE_COMMANDS.index("evaluate_bi_alerts") > MAINTENANCE_COMMANDS.index("refresh_bi_daily_series")


@pytest.mark.django_db
def test_seed_installs_the_default_rules_with_the_import_one_switched_off():
    from config.management.commands.seed import Command as Seed

    Seed()._seed_bi_alert_rules()
    Seed()._seed_bi_alert_rules()
    rules = {rule.ref: rule for rule in BIAlertRule.objects.all()}
    assert set(rules) == {
        "faturamento-abaixo-do-esperado", "importacao-yooga-silenciosa",
        "pedido-nativo-apagou-historico", "quebra-de-caixa-acumulada", "de-para-de-produto-pendente",
    }
    assert rules["faturamento-abaixo-do-esperado"].is_active is True
    assert rules["importacao-yooga-silenciosa"].is_active is False
    assert rules["quebra-de-caixa-acumulada"].metric in BIAlertRule.AUDIT_ONLY_METRICS
    for rule in rules.values():
        rule.full_clean()  # as regras padrão passam pela própria validação
        assert rule.cooldown_minutes >= 60


@pytest.mark.django_db
def test_rule_validation_demands_what_each_metric_needs(db):
    from django.core.exceptions import ValidationError

    with pytest.raises(ValidationError):
        BIAlertRule(ref="x", label="x", metric="import_silence", cooldown_minutes=10).full_clean()
    with pytest.raises(ValidationError):
        BIAlertRule(ref="y", label="y", metric="daily_revenue_vs_baseline", cooldown_minutes=10,
                    threshold_percent=150).full_clean()


# ── Alarmes 3–5 ──────────────────────────────────────────────────────────────


def _rule(ref, metric, **params):
    return BIAlertRule.objects.create(
        ref=ref, label=ref, metric=metric, severity="warning", cooldown_minutes=60, **params,
    )


@pytest.mark.django_db
def test_native_override_fires_from_the_persisted_guard_or_live():
    from shopman.orderman.models import Order

    from shopman.backstage.bi.alerts import native_overrides_history
    from shopman.backstage.bi.canonical import CONFLICT_MIN_HISTORICAL
    from shopman.backstage.bi.daily_series import refresh

    rule = _rule("guard", BIAlertRule.Metric.NATIVE_OVERRIDES_HISTORY,
                 lookback_days=7, max_native_orders=5, min_historical_dropped=CONFLICT_MIN_HISTORICAL)
    # Dia 3: um pedido de teste apaga 25 vendas do Yooga.
    local = timezone.localtime(timezone.now()).replace(hour=10, minute=0, second=0, microsecond=0)
    order = Order.objects.create(ref="TESTE", channel_ref="pdv", status=Order.Status.COMPLETED, total_q=100)
    Order.objects.filter(pk=order.pk).update(created_at=local - timedelta(days=3))
    for _ in range(25):
        _sale(3, 700)

    live = native_overrides_history(rule, today=timezone.localdate())
    assert live.fired is True and live.value == 25.0 and "1 nativo(s) apagaram 25" in live.message

    refresh(_day(6), _day(0))  # com a série materializada, lê o guard persistido
    persisted = native_overrides_history(rule, today=timezone.localdate())
    assert persisted.fired is True and persisted.value == 25.0


@pytest.mark.django_db
def test_native_override_stays_quiet_below_the_ruler():
    from shopman.backstage.bi.alerts import native_overrides_history

    rule = _rule("guard", BIAlertRule.Metric.NATIVE_OVERRIDES_HISTORY,
                 lookback_days=7, max_native_orders=5, min_historical_dropped=20)
    _sale(2, 700)
    reading = native_overrides_history(rule, today=timezone.localdate())
    assert reading.fired is False and reading.value == 0.0


@pytest.mark.django_db
def test_cash_variance_e_por_GAVETA_e_o_aviso_continua_cego():
    """A quebra soma por gaveta, e o operador comum não vê nome nem valor.

    Duas pessoas passaram pela mesma gaveta na janela, então a quebra é dela e
    de mais ninguém: somar "da Ana" quando a Bia também trabalhou ali seria
    inventar um culpado — a nota que sumiu não deixa lançamento.
    """
    from django.contrib.auth.models import User
    from shopman.cashman import services as cash
    from shopman.cashman.models import Terminal

    _rule("caixa", BIAlertRule.Metric.CASH_VARIANCE_BY_DRAWER, lookback_days=7, threshold_q=5000)
    ana = User.objects.create_user("caixa-ana", password="pw", is_staff=True)
    bia = User.objects.create_user("caixa-bia", password="pw", is_staff=True)
    terminal = Terminal.objects.create(ref="t1", label="Caixa 1")
    for operator, counted in ((ana, 2000), (bia, 9800)):  # fundo 100: −80,00 e −2,00
        shift = cash.open_shift(operator=operator, terminal=terminal, float_q=10000)
        cash.close_shift(shift, counted_q=counted, actor=operator)

    summary = evaluate_all()

    assert summary.fired == 1
    alert = OperatorAlert.objects.get(type="bi_cash_variance")
    # Cego para o balcão: sem nome, sem valor.
    assert "caixa-ana" not in alert.message and "82,00" not in alert.message
    assert "1 gaveta(s)" in alert.message
    # Para quem audita: a gaveta e o total dela — e NENHUM nome, porque duas
    # pessoas lançaram ali dentro da janela.
    event = BIAlertEvent.objects.get()
    assert "t1" in event.message and "−R$ 82,00" in event.message
    assert "caixa-ana" not in event.message and "caixa-bia" not in event.message


@pytest.mark.django_db
def test_a_quebra_de_hoje_volta_a_tela_mesmo_com_o_aviso_de_ontem_visto():
    """Um aviso por quebra que dura; a diferença nova não se esconde atrás do Visto da antiga."""
    from django.contrib.auth.models import User
    from shopman.cashman import services as cash
    from shopman.cashman.models import Terminal

    _rule("caixa", BIAlertRule.Metric.CASH_VARIANCE_BY_DRAWER, lookback_days=7, threshold_q=5000)
    ana = User.objects.create_user("caixa-ana", password="pw", is_staff=True)
    bia = User.objects.create_user("caixa-bia", password="pw", is_staff=True)
    terminal = Terminal.objects.create(ref="t1", label="Caixa 1")

    def fecha_com(quem, counted_q):
        shift = cash.open_shift(operator=quem, terminal=terminal, float_q=10000)
        cash.close_shift(shift, counted_q=counted_q, actor=quem)

    def aviso():
        return OperatorAlert.objects.filter(type="bi_cash_variance").order_by("pk").last()

    fecha_com(ana, 2000)
    evaluate_all()
    OperatorAlert.objects.update(acknowledged=True)

    # A Bia fecha certo: a gaveta deixa de ter um nome só, e a quebra é a mesma.
    fecha_com(bia, 10000)
    evaluate_all(now=timezone.now() + timedelta(hours=2))
    assert OperatorAlert.objects.count() == 1 and aviso().acknowledged is True, "a mesma quebra não volta a chamar"

    # Diferença nova: volta à tela na hora, sem esperar a pausa do aviso.
    fecha_com(ana, 4000)
    evaluate_all(now=timezone.now() + timedelta(hours=2, minutes=5))
    assert OperatorAlert.objects.count() == 1 and aviso().acknowledged is False
    assert "140,00" not in aviso().message

    # Saiu da janela, sem nenhum turno no lugar: o aviso não vive depois da causa.
    evaluate_all(now=timezone.now() + timedelta(days=9))
    assert aviso().resolved_at is not None


@pytest.mark.django_db
def test_diferenca_nova_e_turno_novo_nao_total_maior():
    """O total sobe e desce só com um dia saindo da janela: quem diz que há diferença nova é o turno."""
    from django.contrib.auth.models import User
    from shopman.cashman import services as cash
    from shopman.cashman.models import Shift, Terminal

    _rule("caixa", BIAlertRule.Metric.CASH_VARIANCE_BY_DRAWER, lookback_days=7, threshold_q=5000)
    ana = User.objects.create_user("caixa-ana", password="pw", is_staff=True)
    terminal = Terminal.objects.create(ref="t1", label="Caixa 1")

    def fecha_com(counted_q, *, dias_atras=0):
        shift = cash.open_shift(operator=ana, terminal=terminal, float_q=10000)
        cash.close_shift(shift, counted_q=counted_q, actor=ana)
        quando = timezone.now() - timedelta(days=dias_atras)
        Shift.objects.filter(pk=shift.pk).update(opened_at=quando, closed_at=quando)

    def vistos():
        return list(OperatorAlert.objects.filter(type="bi_cash_variance").values_list("acknowledged", flat=True))

    fecha_com(12000, dias_atras=6)  # sobra de R$ 20,00 no último dia da janela
    fecha_com(0)  # quebra de R$ 100,00: a gaveta soma -R$ 80,00
    evaluate_all()
    OperatorAlert.objects.update(acknowledged=True)

    evaluate_all(now=timezone.now() + timedelta(days=1))  # a sobra saiu: -R$ 100,00, a mesma quebra
    assert vistos() == [True]

    fecha_com(12000)  # sobra nova: o total cai para -R$ 80,00, e é diferença nova
    evaluate_all(now=timezone.now() + timedelta(days=1, minutes=5))
    assert vistos() == [False]


@pytest.mark.django_db
def test_regra_que_nao_opinou_nao_fecha_o_aviso(monkeypatch):
    """Sem amostra não há retorno à régua a afirmar: o aviso da curadoria segue aberto."""
    from shopman.backstage.bi import alerts
    from shopman.backstage.bi.alerts import Reading

    _rule("curadoria", BIAlertRule.Metric.CURATION_PENDING)
    leitura = {"agora": Reading(value=0.5, baseline=0.1, fired=True, message="metade sem de-para")}
    monkeypatch.setattr(alerts, "_measure", lambda rule, now: leitura["agora"])
    evaluate_all()
    leitura["agora"] = Reading(value=None, baseline=None, fired=False, message="não tem linhas de item")
    evaluate_all(now=timezone.now() + timedelta(days=2))
    assert OperatorAlert.objects.get(type="bi_curation_pending").resolved_at is None


@pytest.mark.django_db
def test_cash_variance_NOMEIA_quando_uma_pessoa_lancou_sozinha():
    """Quando o livro prova que só uma pessoa mexeu na gaveta, a quebra tem dono.

    É o dia comum de um balcão pequeno, e é a única circunstância em que
    atribuir é honesto — sem estatística e sem rateio.
    """
    from django.contrib.auth.models import User
    from shopman.cashman import services as cash
    from shopman.cashman.models import Terminal

    _rule("caixa", BIAlertRule.Metric.CASH_VARIANCE_BY_DRAWER, lookback_days=7, threshold_q=5000)
    ana = User.objects.create_user("caixa-ana", password="pw", is_staff=True)
    terminal = Terminal.objects.create(ref="t1", label="Caixa 1")
    shift = cash.open_shift(operator=ana, terminal=terminal, float_q=10000)
    cash.close_shift(shift, counted_q=2000, actor=ana)  # −80,00

    summary = evaluate_all()

    assert summary.fired == 1
    event = BIAlertEvent.objects.get()
    assert "t1 (caixa-ana)" in event.message and "−R$ 80,00" in event.message
    # E o aviso do balcão continua cego, mesmo com dono conhecido.
    alert = OperatorAlert.objects.get(type="bi_cash_variance")
    assert "caixa-ana" not in alert.message and "80,00" not in alert.message


@pytest.mark.django_db
def test_curation_pending_counts_lines_without_a_confirmed_alias():
    from decimal import Decimal

    from shopman.offerman.models import Product

    from shopman.backstage.bi.alerts import curation_pending
    from shopman.backstage.models import HistoricalSaleItem, ProductAlias

    rule = _rule("curadoria", BIAlertRule.Metric.CURATION_PENDING, source="yooga", threshold_percent=20)
    assert curation_pending(rule).fired is False  # sem lote, nada a curar

    batch = ImportBatch.objects.create(source="yooga", status="done", file_sha256="c" * 64)
    sale = HistoricalSale.objects.create(batch=batch, source="yooga", external_id=1,
                                         occurred_at=timezone.now(), total_q=300)
    for seq, sku in enumerate(("CT", "PC", "BA", ""), start=1):
        HistoricalSaleItem.objects.create(sale=sale, seq=seq, product_name=f"Produto {seq}", sku=sku,
                                          qty=Decimal("1"), unit_price_q=100, line_total_q=100)
    before = curation_pending(rule)
    assert before.fired is True and before.value == 100.0

    croissant = Product.objects.create(sku="CROISSANT", name="Croissant")
    ProductAlias.objects.create(source="yooga", external_sku="CT", product=croissant, status="confirmed")
    ProductAlias.objects.create(source="yooga", external_sku="PC", product=croissant, status="confirmed")
    ProductAlias.objects.create(source="yooga", external_sku="BA", product=croissant, status="confirmed")
    ProductAlias.objects.create(source="yooga", external_sku="", external_name="Produto 4", product=croissant)  # proposto: não conta
    after = curation_pending(rule)
    assert after.value == 25.0 and after.fired is True  # 1 de 4 (25%) > 20%
    ProductAlias.objects.filter(external_name="Produto 4").update(status="confirmed")
    assert curation_pending(rule).fired is False


@pytest.mark.django_db
def test_admin_hides_cash_audit_detail_from_non_auditors(client):
    from django.contrib.auth.models import Permission, User
    from django.contrib.contenttypes.models import ContentType
    from django.urls import reverse
    from shopman.cashman.models import Shift

    from shopman.shop.models import Shop

    Shop.objects.create(name="Loja")
    rule = _rule("caixa", BIAlertRule.Metric.CASH_VARIANCE_BY_DRAWER, lookback_days=7, threshold_q=5000)
    rule.last_reading = {"value": 1, "baseline": 5000, "fired": True, "message": "caixa-ana: −R$ 80,00"}
    rule.save()
    BIAlertEvent.objects.create(rule=rule, severity="warning", value=1, baseline=5000, message="caixa-ana: −R$ 80,00")

    manager = User.objects.create_user("gerente", password="pw", is_staff=True)
    manager.user_permissions.add(*Permission.objects.filter(codename__in=("view_bialertrule", "view_bialertevent")))
    client.force_login(manager)
    rules_page = client.get(reverse("admin:backstage_bialertrule_changelist")).content.decode()
    assert "caixa-ana" not in rules_page and "só para quem audita" in rules_page
    events_page = client.get(reverse("admin:backstage_bialertevent_changelist")).content.decode()
    assert "caixa-ana" not in events_page

    manager.user_permissions.add(Permission.objects.get(
        content_type=ContentType.objects.get_for_model(Shift), codename="audit_shift"))
    client.force_login(manager)
    assert "caixa-ana" in client.get(reverse("admin:backstage_bialertrule_changelist")).content.decode()
    assert "caixa-ana" in client.get(reverse("admin:backstage_bialertevent_changelist")).content.decode()


@pytest.mark.django_db(transaction=True)
def test_curation_reuses_weighted_distribution_but_reads_current_aliases(django_assert_num_queries):
    from django.core.cache import cache
    from django.db import connection
    from django.test.utils import CaptureQueriesContext
    from shopman.offerman.models import Product

    from shopman.backstage.bi.alerts import curation_pending
    from shopman.backstage.models import HistoricalSaleItem, ProductAlias

    cache.clear()
    rule = _rule("weighted-curation", BIAlertRule.Metric.CURATION_PENDING, source="yooga", threshold_percent=20)
    batch = ImportBatch.objects.create(source="yooga", status="done")
    sale = HistoricalSale.objects.create(batch=batch, source="yooga", external_id=991,
                                        occurred_at=timezone.now(), total_q=1000)
    HistoricalSaleItem.objects.bulk_create([
        HistoricalSaleItem(sale=sale, seq=i, sku="CT" if i < 10 else "", product_name="Croissant" if i < 10 else "Sem SKU",
                           qty=1, unit_price_q=100, line_total_q=100)
        for i in range(1, 11)
    ])
    product = Product.objects.create(sku="CRO", name="Croissant")
    alias = ProductAlias.objects.create(source="yooga", external_sku="CT", product=product, status="confirmed")
    first = curation_pending(rule)
    assert first.value == 10.0 and first.fired is False
    with CaptureQueriesContext(connection) as queries:
        assert curation_pending(rule) == first
    assert not any("backstage_historicalsaleitem" in q["sql"] for q in queries)
    # A confirmação é lida a cada avaliação, inclusive por update em massa.
    ProductAlias.objects.filter(pk=alias.pk).update(status="proposed")
    assert curation_pending(rule).value == 100.0
    ProductAlias.objects.filter(pk=alias.pk).update(status="confirmed")
    rule.threshold_percent = 5
    assert curation_pending(rule).fired is True
    ProductAlias.objects.create(source="yooga", external_sku="", external_name="Sem SKU", product=product, status="confirmed")
    assert curation_pending(rule).value == 0.0
    ProductAlias.objects.filter(pk=alias.pk).delete()
    assert curation_pending(rule).value == 90.0
    # Finalização da importação muda a identidade da distribuição.
    batch.finished_at = timezone.now()
    batch.save(update_fields=["finished_at"])
    with CaptureQueriesContext(connection) as queries:
        assert curation_pending(rule).value == 90.0
    assert any("backstage_historicalsaleitem" in q["sql"] for q in queries)
    # Novo lote: a distribuição anterior nunca é reaproveitada.
    ImportBatch.objects.create(source="yooga", status="done")
    assert curation_pending(rule).value is None
    cache.clear()


@pytest.mark.django_db(transaction=True)
def test_curation_cache_failure_falls_back_to_database(monkeypatch):
    from django.core.cache import cache

    from shopman.backstage.bi.alerts import curation_pending

    rule = _rule("no-cache-curation", BIAlertRule.Metric.CURATION_PENDING, source="yooga", threshold_percent=20)
    ImportBatch.objects.create(source="yooga", status="done")
    def unavailable(*args, **kwargs):
        raise ConnectionError("cache unavailable")
    monkeypatch.setattr(cache, "get", unavailable)
    monkeypatch.setattr(cache, "set", unavailable)
    assert curation_pending(rule).value is None


@pytest.mark.django_db(transaction=True)
def test_curation_does_not_publish_rolled_back_distribution():
    from django.core.cache import cache
    from django.db import transaction

    from shopman.backstage.bi.alerts import _curation_item_counts

    cache.clear()
    batch = ImportBatch.objects.create(source="yooga", status="done")
    with transaction.atomic():
        assert _curation_item_counts(batch) == []
        transaction.set_rollback(True)
    from unittest.mock import patch
    with patch.object(cache, "set", wraps=cache.set) as publish:
        assert _curation_item_counts(batch) == []
        publish.assert_called_once()
    cache.clear()
