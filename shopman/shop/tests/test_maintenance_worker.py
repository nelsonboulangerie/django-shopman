"""maintenance_worker roda os "crons" do deployment em ciclo.

O worker é o coração operacional: resgata PIX pago com webhook perdido
(reconcile_payments), re-despacha pedido órfão em NEW (sweep_stuck_orders),
libera holds vencidos, limpa sessions/planejamento. Cobertura:

* cada tarefa do ciclo executa via ``--once`` e produz o efeito real esperado
  (cenários mínimos reais; só a fronteira ``lifecycle.dispatch`` é mockada,
  como em test_sweep_stuck_orders);
* exceção numa tarefa loga e NÃO derruba o ciclo nem impede as demais;
* o loop respeita ``--once`` (sem sleep) e o intervalo (floor de 30s).
"""

from __future__ import annotations

import contextlib
import logging
import sys
from datetime import date, timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import call, patch

import pytest
from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone
from shopman.orderman import worker_heartbeat
from shopman.orderman.models import Order, Session
from shopman.payman.models import PaymentIntent
from shopman.stockman.models import Hold, HoldStatus, Quant

from shopman.shop.management.commands.maintenance_worker import (
    FAST_INTERVAL_SECONDS,
    MAINTENANCE_COMMANDS,
    MAINTENANCE_WORKER,
    MARKETING_DELIVERY_BATCH,
    MARKETING_DELIVERY_LEASE_SECONDS,
    MARKETING_DELIVERY_WORKER_ID,
)
from shopman.shop.management.commands.maintenance_worker import Command as WorkerCommand

# ``transaction=True`` não é preferência de estilo: sem ele estes testes só
# passam em SQLite, e passam pelo motivo errado.
#
# `_run_cycle` começa com `close_old_connections()` — higiene obrigatória de um
# management command em loop, que não tem fronteira de request e por isso nunca
# recicla sozinho a conexão persistente do Postgres (o porquê está escrito no
# próprio worker). Num teste `django_db` comum o corpo roda dentro de um bloco
# atômico, então `get_autocommit()` diverge do configurado e o Django **fecha a
# conexão** — no Postgres o teste morre com "the connection is closed"; no SQLite
# em memória o `close()` é um no-op deliberado (fechar destruiria o banco), e o
# teste sobrevive.
#
# Resultado: a suíte ficava verde exatamente porque o banco de teste escondia o
# comportamento que o worker existe para executar. Sem transação de fora, o ciclo
# roda como roda em produção.
pytestmark = pytest.mark.django_db(transaction=True)

WORKER_LOGGER = "shopman.shop.management.commands.maintenance_worker"


@contextlib.contextmanager
def _capture_worker_logs(caplog, level=logging.ERROR):
    """Captura records do worker mesmo com ``propagate=False`` no logger ``shopman``.

    O ``caplog`` do pytest instala seu handler na raiz; o settings de produção põe
    ``propagate=False`` no logger ``shopman`` (config/settings.py), então os records
    do worker param antes da raiz e nunca chegam ao ``caplog``. Anexar o handler do
    ``caplog`` direto no logger do worker captura independente de propagação — vale
    igual local e no CI.
    """
    worker_logger = logging.getLogger(WORKER_LOGGER)
    with caplog.at_level(level, logger=WORKER_LOGGER):
        worker_logger.addHandler(caplog.handler)
        # Determinismo do count: com o handler do caplog anexado direto no logger
        # do worker, propagação ligada faria o MESMO record ser capturado de novo
        # pelo handler-raiz do caplog (record duplicado → count 2 em vez de 1). O
        # estado ambiente de propagate varia por ambiente/ordem (era flake de CI);
        # forçar False aqui garante captura única pelo handler direto, invariante.
        prev_propagate = worker_logger.propagate
        worker_logger.propagate = False
        try:
            yield
        finally:
            worker_logger.propagate = prev_propagate
            worker_logger.removeHandler(caplog.handler)


def _run_once():
    call_command("maintenance_worker", "--once", stdout=StringIO())


def _order(ref, *, status=Order.Status.NEW, data=None, age_minutes=30):
    o = Order.objects.create(
        ref=ref, channel_ref="web", status=status, total_q=1000, data=data or {}
    )
    if age_minutes:
        old = timezone.now() - timedelta(minutes=age_minutes)
        Order.objects.filter(pk=o.pk).update(created_at=old)  # bypassa auto_now_add
    return o


# ── (a) Cada tarefa do ciclo executa e produz o efeito esperado ──────────────


def test_cycle_releases_expired_holds():
    quant = Quant.objects.create(sku="PAO", _quantity=Decimal("5"))
    expired = Hold.objects.create(
        sku="PAO",
        quant=quant,
        quantity=Decimal("2"),
        target_date=date.today(),
        status=HoldStatus.PENDING,
        expires_at=timezone.now() - timedelta(minutes=5),
    )
    active = Hold.objects.create(
        sku="PAO",
        quant=quant,
        quantity=Decimal("1"),
        target_date=date.today(),
        status=HoldStatus.PENDING,
        expires_at=timezone.now() + timedelta(hours=1),
    )

    _run_once()

    expired.refresh_from_db()
    active.refresh_from_db()
    assert expired.status == HoldStatus.RELEASED
    assert expired.resolved_at is not None
    assert active.status == HoldStatus.PENDING


def test_cycle_removes_stale_sessions():
    stale = Session.objects.create(session_key="S-STALE", channel_ref="web")
    Session.objects.filter(pk=stale.pk).update(
        updated_at=timezone.now() - timedelta(hours=72)  # bypassa auto_now
    )
    fresh = Session.objects.create(session_key="S-FRESH", channel_ref="web")

    _run_once()

    assert not Session.objects.filter(pk=stale.pk).exists()
    assert Session.objects.filter(pk=fresh.pk).exists()


def test_cycle_removes_stale_planning_quants():
    yesterday = date.today() - timedelta(days=1)
    ghost = Quant.objects.create(sku="GHOST", target_date=yesterday, _quantity=Decimal("5"))
    planned = Quant.objects.create(
        sku="PLANNED", target_date=date.today() + timedelta(days=1), _quantity=Decimal("5")
    )

    _run_once()

    assert not Quant.objects.filter(pk=ghost.pk).exists()
    assert Quant.objects.filter(pk=planned.pk).exists()


def test_cycle_zeroes_dead_production_residue():
    from shopman.craftsman.contrib.stockman.handlers import STARTED_BATCH
    from shopman.craftsman.models import Recipe, WorkOrder
    from shopman.stockman.models import Position, PositionKind

    producao = Position.objects.create(
        ref="producao-mw", name="Produção", kind=PositionKind.PROCESS, is_saleable=False
    )
    recipe = Recipe.objects.create(
        ref="rc-mw-dead", name="Pão", output_sku="PAO-MW-DEAD", batch_size=Decimal("1")
    )
    yesterday = date.today() - timedelta(days=1)
    # WO morta (void sem o ajuste do handler) deixou resíduo started de ontem…
    dead = Quant.objects.create(
        sku="PAO-MW-DEAD", position=producao, target_date=yesterday,
        batch=STARTED_BATCH, _quantity=Decimal("7"),
    )
    WorkOrder.objects.create(
        recipe=recipe, output_sku="PAO-MW-DEAD", quantity=Decimal("7"),
        status=WorkOrder.Status.VOID, target_date=yesterday,
    )
    # …e a WO ainda viva de ontem segue intocável (finish tardio possível).
    live = Quant.objects.create(
        sku="PAO-MW-LIVE", position=producao, target_date=yesterday,
        batch=STARTED_BATCH, _quantity=Decimal("4"),
    )
    live_recipe = Recipe.objects.create(
        ref="rc-mw-live", name="Broa", output_sku="PAO-MW-LIVE", batch_size=Decimal("1")
    )
    WorkOrder.objects.create(
        recipe=live_recipe, output_sku="PAO-MW-LIVE", quantity=Decimal("4"),
        status=WorkOrder.Status.STARTED, target_date=yesterday,
    )

    _run_once()

    dead.refresh_from_db()
    live.refresh_from_db()
    assert dead.quantity == 0
    assert live.quantity == Decimal("4")


def test_cycle_rescues_paid_order_with_lost_webhook():
    # PIX capturado no Payman, mas o webhook nunca chegou: o pedido ficou em NEW.
    # O marcador on_commit=done mantém o sweep_stuck_orders fora do caminho —
    # aqui o resgate tem que vir do reconcile_payments.
    order = _order(
        "ORD-LOST-WEBHOOK",
        data={
            "lifecycle": {"on_commit": "done"},
            "payment": {"intent_ref": "PI-LOST"},
        },
        age_minutes=180,
    )
    PaymentIntent.objects.create(
        ref="PI-LOST",
        order_ref=order.ref,
        method=PaymentIntent.Method.PIX,
        status=PaymentIntent.Status.CAPTURED,
        amount_q=1000,
    )

    with patch("shopman.shop.lifecycle.dispatch") as dispatch:
        _run_once()

    dispatch.assert_called_once()
    dispatched_order, phase = dispatch.call_args.args
    assert dispatched_order.ref == order.ref
    assert phase == "on_paid"


def test_cycle_skips_order_with_pending_intent():
    order = _order(
        "ORD-STILL-PENDING",
        data={
            "lifecycle": {"on_commit": "done"},
            "payment": {"intent_ref": "PI-PENDING"},
        },
        age_minutes=180,
    )
    PaymentIntent.objects.create(
        ref="PI-PENDING",
        order_ref=order.ref,
        method=PaymentIntent.Method.PIX,
        status=PaymentIntent.Status.PENDING,
        amount_q=1000,
    )

    with patch("shopman.shop.lifecycle.dispatch") as dispatch:
        _run_once()

    dispatch.assert_not_called()
    order.refresh_from_db()
    assert order.status == Order.Status.NEW


def test_cycle_sweeps_stuck_new_order():
    # Órfão em NEW sem marcador (crash pós-commit); jovem demais para o
    # reconcile (cutoff 2h), velho o bastante para o sweeper (15 min).
    order = _order("ORD-ORPHAN", data={}, age_minutes=30)

    with patch("shopman.shop.lifecycle.dispatch") as dispatch:
        _run_once()

    dispatch.assert_called_once()
    dispatched_order, phase = dispatch.call_args.args
    assert dispatched_order.ref == order.ref
    assert phase == "on_commit"


# ── (b) Falha numa tarefa não derruba o ciclo ────────────────────────────────


def test_task_failure_logs_and_cycle_continues(caplog):
    # A PRIMEIRA tarefa do ciclo quebra de verdade (release_expired explode);
    # as demais ainda têm que rodar — a session stale abaixo deve sumir.
    stale = Session.objects.create(session_key="S-AFTER-FAILURE", channel_ref="web")
    Session.objects.filter(pk=stale.pk).update(
        updated_at=timezone.now() - timedelta(hours=72)
    )

    with (
        patch(
            "shopman.stockman.stock.release_expired",
            side_effect=RuntimeError("boom"),
        ),
        _capture_worker_logs(caplog),
    ):
        _run_once()

    assert not Session.objects.filter(pk=stale.pk).exists()
    # Robusto a ruído/duplicata de captura (a ordem de coleta de testes pode variar):
    # asserta o record ESPECÍFICO da falha esperada, não a contagem total de logs do
    # worker (que era frágil e flakava no CI).
    failures = [
        r
        for r in caplog.records
        if r.name == WORKER_LOGGER and "release_expired_holds" in r.getMessage()
    ]
    assert failures, "esperava um log de falha de release_expired_holds"
    assert "ciclo continua" in failures[0].getMessage()
    assert failures[0].exc_info is not None  # logger.exception preserva o traceback


def test_every_task_failing_still_completes_the_cycle(caplog):
    with (
        patch(
            "shopman.shop.management.commands.maintenance_worker.call_command",
            side_effect=RuntimeError("boom"),
        ) as cc,
        _capture_worker_logs(caplog),
    ):
        _run_once()

    assert cc.call_count == len(MAINTENANCE_COMMANDS)
    logged = [r.getMessage() for r in caplog.records if r.name == WORKER_LOGGER]
    # Cada comando que falhou tem que ter sido logado (o ciclo não para no 1º erro).
    # Presença por comando, não contagem total — imune a duplicata de captura / ruído
    # de ordem de coleta (o exato `== len` flakava no CI).
    for command in MAINTENANCE_COMMANDS:
        # A entrada pode ser `(nome, kwargs)` — o log carrega só o nome.
        nome = command[0] if isinstance(command, tuple) else command
        assert any(nome in message for message in logged), f"faltou log de {nome}"


# ── (b1) Divergência financeira repetida: o worker não grita ─────────────────
#
# O `reconcile_financial_day` re-reconcilia ontem a cada ciclo e, enquanto a
# divergência estiver aberta, levanta o MESMO CommandError. Em 22/09 foram 178
# eventos no Sentry para uma divergência que já era OperatorAlert com dedupe; a
# memória em processo que veio depois esquecia a cada deploy. O grito agora é
# do comando, uma vez por OperatorAlert aberto (ver
# `shopman/backstage/tests/test_financial_reconciliation.py`); aqui é rastro.

RECONCILE = "reconcile_financial_day"


def _call_command_que_diverge(mensagens):
    """`call_command` falso: só a reconciliação falha, com a próxima mensagem da fila."""

    def fake(command, **kwargs):
        if command == RECONCILE:
            raise CommandError(mensagens.pop(0))

    return fake


def _gritos(caplog, command):
    return [
        r for r in caplog.records
        if r.name == WORKER_LOGGER and command in r.getMessage() and r.levelno >= logging.ERROR
    ]


def _avisos(caplog, command):
    return [
        r for r in caplog.records
        if r.name == WORKER_LOGGER and command in r.getMessage() and r.levelno == logging.WARNING
    ]


def test_divergencia_financeira_no_worker_e_rastro_mesmo_no_primeiro_ciclo(caplog):
    """Nem o primeiro ciclo de um processo novo grita: restart/deploy não repete."""
    ontem = "Reconciliação financeira de 2026-09-21 encontrou divergências."
    hoje = "Reconciliação financeira de 2026-09-22 encontrou divergências."
    mensagens = [ontem, ontem, hoje, hoje]
    with (
        patch(
            "shopman.shop.management.commands.maintenance_worker.call_command",
            side_effect=_call_command_que_diverge(mensagens),
        ),
        _capture_worker_logs(caplog, level=logging.WARNING),
    ):
        for _ in range(4):
            # Um worker novo a cada ciclo = um deploy entre cada ciclo.
            WorkerCommand()._run_cycle()

    assert not _gritos(caplog, RECONCILE)
    avisos = _avisos(caplog, RECONCILE)
    assert len(avisos) == 4
    assert all(r.exc_info is None for r in avisos)
    assert "2026-09-22" in avisos[-1].getMessage()


def test_excecao_inesperada_da_reconciliacao_grita_sempre(caplog):
    """Só a divergência (CommandError) vira rastro; o defeito de verdade grita."""
    worker = WorkerCommand()

    def fake(command, **kwargs):
        if command == RECONCILE:
            raise RuntimeError("banco caiu")

    with (
        patch("shopman.shop.management.commands.maintenance_worker.call_command", side_effect=fake),
        _capture_worker_logs(caplog, level=logging.WARNING),
    ):
        worker._run_cycle()
        worker._run_cycle()

    gritos = _gritos(caplog, RECONCILE)
    assert len(gritos) == 2
    assert all(r.exc_info is not None for r in gritos)
    assert not _avisos(caplog, RECONCILE)


def test_command_error_de_outro_comando_segue_gritando_sempre(caplog):
    worker = WorkerCommand()

    def fake(command, **kwargs):
        if command == "sweep_stuck_orders":
            raise CommandError("configuração ausente")

    with (
        patch("shopman.shop.management.commands.maintenance_worker.call_command", side_effect=fake),
        _capture_worker_logs(caplog, level=logging.WARNING),
    ):
        worker._run_cycle()
        worker._run_cycle()

    assert len(_gritos(caplog, "sweep_stuck_orders")) == 2


# ── (b2) Entrega de Marketing: dentro do ciclo, sem componente próprio ───────
#
# A etapa final da entrega (destino `queued` → adapter → provedor) não tem worker
# próprio na DigitalOcean: roda aqui, uma passada por ciclo. Estes testes travam as
# três promessas dessa decisão — logo depois da outbox, calada com a flag desligada, e
# incapaz de derrubar o ciclo quando explode.

DELIVERY = "process_marketing_delivery"
DELIVERY_CYCLE = "shopman.shop.management.commands.process_marketing_delivery.Command._cycle"


def _entry_name(entry) -> str:
    return entry[0] if isinstance(entry, tuple) else entry


def _delivery_entry():
    (entry,) = [e for e in MAINTENANCE_COMMANDS if _entry_name(e) == DELIVERY]
    return entry


def test_marketing_delivery_runs_right_after_the_outbox_in_one_bounded_pass():
    names = [_entry_name(entry) for entry in MAINTENANCE_COMMANDS]

    # Depois da outbox, no mesmo ciclo: a outbox publica a Directive, o dispatch por
    # signal enfileira os destinos no commit e a entrega já os encontra.
    assert names.index(DELIVERY) == names.index("process_marketing_outbox") + 1
    _name, options = _delivery_entry()
    assert options == {
        "quiet_disabled": True,
        "quiet_idle": True,
        "worker_id": MARKETING_DELIVERY_WORKER_ID,
        "limit": MARKETING_DELIVERY_BATCH,
        "lease_seconds": MARKETING_DELIVERY_LEASE_SECONDS,
        "with_reconciliation": True,
    }
    # Passada única: `--watch` prenderia o ciclo inteiro dentro da entrega, e
    # `--with-outbox` publicaria a outbox duas vezes por ciclo.
    assert "watch" not in options
    assert "with_outbox" not in options


def test_marketing_delivery_pass_reaches_the_cycle_with_the_worker_options(settings):
    settings.SHOPMAN_MARKETING_DELIVERY_CONSUMER_ENABLED = True

    with (
        patch(
            "shopman.shop.management.commands.maintenance_worker.MAINTENANCE_COMMANDS",
            (_delivery_entry(),),
        ),
        patch(DELIVERY_CYCLE, return_value=False) as cycle,
    ):
        _run_once()

    cycle.assert_called_once_with(
        worker_id="maintenance_worker:marketing-delivery",
        limit=20,
        lease_seconds=300,
        with_outbox=False,
        with_reconciliation=True,
        force=False,
    )


def test_marketing_delivery_disabled_is_silent_and_never_reaches_the_ledger(
    settings, capsys, caplog
):
    settings.SHOPMAN_MARKETING_DELIVERY_CONSUMER_ENABLED = False

    with (
        patch(DELIVERY_CYCLE) as cycle,
        _capture_worker_logs(caplog, level=logging.WARNING),
    ):
        _run_once()

    cycle.assert_not_called()
    printed = capsys.readouterr()
    assert "Delivery worker de Marketing desativado" not in printed.out + printed.err
    assert "Marketing delivery" not in printed.out + printed.err
    assert not [r for r in caplog.records if DELIVERY in r.getMessage()]


def test_marketing_delivery_failure_logs_and_the_cycle_goes_on(settings, caplog):
    settings.SHOPMAN_MARKETING_DELIVERY_CONSUMER_ENABLED = True

    with (
        patch(DELIVERY_CYCLE, side_effect=RuntimeError("provedor explodiu")) as cycle,
        patch(
            "shopman.shop.management.commands.maintenance_worker.call_command",
            wraps=call_command,
        ) as cc,
        _capture_worker_logs(caplog),
    ):
        _run_once()

    cycle.assert_called_once()
    # Todas as tarefas rodaram, inclusive as que vêm DEPOIS da entrega.
    ran = [c.args[0] for c in cc.call_args_list]
    assert ran == [_entry_name(entry) for entry in MAINTENANCE_COMMANDS]
    failures = [
        r for r in caplog.records
        if r.name == WORKER_LOGGER and f"{DELIVERY} falhou (ciclo continua)" in r.getMessage()
    ]
    assert failures, "esperava o log da falha da entrega de Marketing"
    assert failures[0].exc_info is not None


# ── (c) Loop: --once, intervalo e floor ──────────────────────────────────────


class _StopLoop(Exception):
    """Escape determinístico do loop infinito nos testes (via time.sleep mockado)."""


def test_once_runs_one_cycle_in_order_and_never_sleeps():
    with (
        patch("shopman.shop.management.commands.maintenance_worker.call_command") as cc,
        patch("shopman.shop.management.commands.maintenance_worker.time.sleep") as sleep,
    ):
        _run_once()

    sleep.assert_not_called()
    assert cc.call_args_list == [
        # Primeiro: o fim de um período do toggle de canal religa antes do resto.
        call("apply_channel_switches"),
        call("release_expired_holds"),
        call("cleanup_stale_sessions"),
        call("sweep_orphan_holds"),
        call("cleanup_stale_planning"),
        # Depois de liberar reservas: reserva que expira sai por update em massa,
        # sem signal, então é aqui que a volta do produto é percebida.
        call("reconcile_shelf_outages"),
        # Rede de segurança do envio ao Google e à Meta (o envio é na hora).
        call("sync_platform_catalogs"),
        call("stamp_business_days"),
        call("detect_operation_episodes"),
        call("sweep_stale_oven_runs"),
        # A série diária materializada do B.I. acompanha o dia (P3 da fundação).
        call("refresh_bi_daily_series"),
        call("evaluate_bi_alerts"),
        # A cabeça do snapshot público do cardápio sara aqui: o GET só lê.
        call("refresh_catalog_structure"),
        call("expire_stale_announcements"),
        # Experimento de versão vencido: o aviso sai do worker, nunca do GET (OC-20).
        call("alert_expired_experiments"),
        call("process_marketing_outbox", quiet_disabled=True),
        call(
            "process_marketing_delivery",
            quiet_disabled=True,
            quiet_idle=True,
            worker_id="maintenance_worker:marketing-delivery",
            limit=20,
            lease_seconds=300,
            with_reconciliation=True,
        ),
        call("dispatch_due_announcements"),
        call("arm_scheduled_campaigns"),
        call("reconcile_payments"),
        # Depois dos pagamentos sararem: o dia de ontem reconcilia inteiro e
        # divergência vira OperatorAlert (dedupe/debounce no serviço).
        call("reconcile_financial_day"),
        call("sweep_stuck_orders"),
        # A venda só Pix do PDV sem prazo do estoque ganha o prazo de novo.
        call("sweep_pos_charge_deadlines"),
        # Só no alpha: a fornada diária da TRADI (cadência e portão no comando).
        call("bake_alpha_tradi_daily"),
        # O mesmo resgate do lado da produção: fornada concluída cujo ledger
        # de estoque não fechou volta a ser realizada.
        call("sweep_unrealized_production"),
        # Depois do resgate: resíduo de processo de WO morta é zerado pelo
        # ledger — só quando nenhuma WO viva nem ledger aberto o reivindica.
        call("sweep_dead_production_stock"),
        call("sweep_waitlist_windows"),
        call("recover_concierge"),
        call("concierge_verification_sweep"),
        call("concierge_handoff_sweep"),
        call("concierge_reading_check"),
        call("concierge_inbound_sweep"),
        call("concierge_corpus_copy"),
        call("cleanup_concierge_observations"),
        # A decisão em sombra: depois da limpeza, nunca decide sobre o que acabou de vencer.
        # Os prazos do motor: atrás das chaves da Shop e da frase da Nice para o aviso.
        call("concierge_engine_tick"),
        # A PTAX final dos dias com gasto de IA: o B.I. só lê a cotação.
        call("record_usd_brl_quotes"),
        # Piloto de intenções: depois da limpeza, nunca sorteia o que acabou de vencer.
        call("run_intent_pilot"),
        call("check_directive_health"),
        # O alerta pessoal cuja causa acabou sem o signal do produtor (era o GET do sino).
        call("reconcile_user_notifications"),
        call("check_stock_alert_delivery_sla"),
        # Checagem de ESTADO, não de evento: produto que já está invisível hoje
        # porque a coleção dele foi desativada. A cadência do sino (um alerta por
        # estado, não um por ciclo) é do comando, não do worker.
        call("check_catalog_visibility"),
        call("check_allergen_gaps"),
        call("check_ingredient_text_gaps"),
        call("check_discount_hours"),
        call("check_integration_drift"),
        call("check_geoip_freshness"),
        # A loja no iFood contra a casa: calado quando IFOOD_MERCHANT_SYNC está fora.
        call("check_ifood_store"),
        # Fato do iFood parado no pedido: aplica se recente, avisa se velho.
        call("reconcile_ifood_orders"),
        call("check_stopped_flows"),
        # O disparo dos workflows do GitHub antes dos checks: a recusa vira aviso no mesmo ciclo (#5405).
        call("dispatch_github_workflows"),
        call("check_watchman_alerts", group="network"),
        call("fantasma_alpha", processo_proprio=True),
        call("act_on_incidents"),
        call("check_card_machines_out"),
        call("sweep_danfe_print_jobs"),
        call("sweep_kitchen_print_jobs"),
        # A DANFE do balcão composta e sem resposta da tela vira alerta.
        call("sweep_pos_print_outcomes"),
        call("sweep_cash_receipts"),
        call("sweep_drawer_pulse_jobs"),
        call("sweep_cash_drawer_gates"),
        # Percebe quem PAROU de comprar: o insight do cliente é recalculado a
        # cada pedido DELE, então só quem sumiu precisa de varredura. Está no
        # ciclo de 5 min mas carrega a própria janela (madrugada) e o próprio
        # teto de lote — sem esse portão interno, entrar aqui significaria
        # varrer a base inteira 288 vezes por dia.
        call("recalculate_customer_insights"),
        # Caro e diário: quem segura a cadência é o próprio comando, que recusa
        # recalcular a afinidade com a tabela mais nova que 20h.
        call("compute_product_affinity"),
        # Higiene de fim de ciclo: sem relação de ordem com nada acima.
        # ⚠️ A única com OPÇÃO: no worker a conferência de parâmetro legal
        # existe para ALERTAR o gestor, não só para imprimir.
        call("conferir_parametros_legais", vencidos=True, alertar=True),
        call("check_fiscal_sources"),
        call("purge_sign_in_audit"),
    ]


def _run_loop_on_a_fake_clock(*args, cycle_seconds=0.0, cycles=2):
    """Roda o loop num relógio de mentira até o ciclo ``cycles + 1`` começar.

    O sono avança o relógio; o ciclo custa ``cycle_seconds`` (cobrados na primeira
    tarefa dele). Devolve ``(início de cada ciclo, sonos, chamadas com a hora)``.
    """
    clock = {"t": 0.0}
    starts: list[float] = []
    calls: list[tuple[str, float]] = []
    naps: list[float] = []

    def _call(name, *a, **kw):
        if name == MAINTENANCE_COMMANDS[0]:
            starts.append(clock["t"])
            if len(starts) > cycles:
                raise KeyboardInterrupt  # BaseException: atravessa o isolamento do ciclo
            clock["t"] += cycle_seconds
        calls.append((name, clock["t"]))

    def _sleep(seconds):
        naps.append(seconds)
        clock["t"] += seconds

    with (
        patch("shopman.shop.management.commands.maintenance_worker.call_command", side_effect=_call),
        patch(
            "shopman.shop.management.commands.maintenance_worker.time.monotonic",
            side_effect=lambda: clock["t"],
        ),
        patch("shopman.shop.management.commands.maintenance_worker.time.sleep", side_effect=_sleep),
        pytest.raises(KeyboardInterrupt),
    ):
        call_command("maintenance_worker", *args, stdout=StringIO())
    return starts, naps, calls


def test_loop_sleeps_the_remainder_of_the_interval():
    """O ciclo começa a cada `intervalo`, não a cada `intervalo + duração do ciclo`.

    ⚠️ Este teste ANTES exigia `sleep(300)` cheio: ele codificava o defeito. O período
    real era `intervalo + duração do ciclo`, então "a cada 5 minutos" era falso para todos
    os crons da vassoura, e a deriva se acumulava. Doeu quando o agendamento de campanha
    passou a depender do relógio.

    O relógio é injetado para o teste ser exato: com ciclo de 90s e intervalo de 300s, o
    sono entre dois ciclos soma 210s (em cochilos, por causa dos passos rápidos), e o
    ciclo seguinte começa aos 300s, não aos 390s.
    """
    starts, naps, _calls = _run_loop_on_a_fake_clock(cycle_seconds=90.0)

    assert starts == [0.0, 300.0, 600.0]
    assert abs(sum(naps) - 2 * 210.0) < 0.01, naps


def test_a_cycle_slower_than_the_interval_does_not_sleep():
    """Ciclo que não cabe no intervalo é sinal de manutenção não dando conta.

    Não dormir nada é o comportamento certo (o próximo ciclo começa já), e o warning
    existe para o silêncio não esconder a saturação.
    """
    clock = {"t": 0.0}

    def _cycle_costs_400s(*args, **kwargs):
        clock["t"] += 400.0 / len(MAINTENANCE_COMMANDS)

    # ⚠️ `_StopLoop` deriva de `Exception`, e `_run_cycle` engole `Exception` de propósito
    # (um cron quebrado não pode derrubar o worker). Para escapar de um loop que NÃO
    # dorme, o sinal tem de vir de `BaseException` — daí o KeyboardInterrupt.
    cycles = {"n": 0}

    def _cycle_then_stop(*args, **kwargs):
        _cycle_costs_400s()
        cycles["n"] += 1
        if cycles["n"] > len(MAINTENANCE_COMMANDS):
            raise KeyboardInterrupt

    with (
        patch(
            "shopman.shop.management.commands.maintenance_worker.call_command",
            side_effect=_cycle_then_stop,
        ),
        patch(
            "shopman.shop.management.commands.maintenance_worker.time.monotonic",
            side_effect=lambda: clock["t"],
        ),
        patch(
            "shopman.shop.management.commands.maintenance_worker.time.sleep",
        ) as sleep,
        pytest.raises(KeyboardInterrupt),
    ):
        call_command("maintenance_worker", stdout=StringIO())

    sleep.assert_not_called()


@pytest.mark.parametrize(("requested", "effective"), [(5, 30), (60, 60)])
def test_interval_respects_floor_of_30_seconds(requested, effective):
    starts, _naps, _calls = _run_loop_on_a_fake_clock("--interval", str(requested), cycles=1)

    assert starts == [0.0, float(effective)]


def _nap_on_a_fake_clock(command, deadline, *, steps=None, on_sleep=None):
    """Roda ``_nap_until`` num relógio de mentira; ``on_sleep(t)`` antes de cada cochilo."""
    clock = {"t": 0.0}

    def _sleep(seconds):
        if on_sleep:
            on_sleep(clock["t"])
        clock["t"] += seconds

    def _steps(_commands):
        clock["t"] += steps() if steps else 0.0

    with (
        patch("shopman.shop.management.commands.maintenance_worker.time.monotonic", side_effect=lambda: clock["t"]),
        patch("shopman.shop.management.commands.maintenance_worker.time.sleep", side_effect=_sleep),
        patch.object(command, "_run_commands", side_effect=_steps) as run_commands,
    ):
        command._nap_until(deadline)
    return run_commands


def _beat_present():
    return worker_heartbeat.last_beat(MAINTENANCE_WORKER) is not None


def test_o_batimento_perdido_no_cache_volta_no_passo_rapido_seguinte():
    """FLUSHDB do ensaio de 21/12 (#5375): a chave volta no cochilo seguinte (30 s), não no ciclo (300 s)."""
    seen: list[tuple[float, bool]] = []

    def _on_sleep(t):
        if not seen:
            cache.clear()
        seen.append((t, _beat_present()))

    _nap_on_a_fake_clock(WorkerCommand(), 300.0, on_sleep=_on_sleep)

    assert seen[0] == (0.0, False)
    assert seen[1] == (float(FAST_INTERVAL_SECONDS), True), seen[:3]


def test_o_batimento_perdido_durante_os_passos_rapidos_volta_quando_eles_acabam():
    seen: list[tuple[float, bool]] = []

    steps = lambda: cache.clear() or 5.0  # noqa: E731
    _nap_on_a_fake_clock(WorkerCommand(), 60.0, steps=steps, on_sleep=lambda t: seen.append((t, _beat_present())))

    assert seen[1] == (35.0, True), seen  # passos dos 30 aos 35 s, chave perdida no meio


def test_cache_fora_nao_impede_os_passos_rapidos(caplog):
    with (
        patch("shopman.orderman.worker_heartbeat.beat", side_effect=ConnectionError("Valkey fora")),
        _capture_worker_logs(caplog, level=logging.WARNING),
    ):
        run_commands = _nap_on_a_fake_clock(WorkerCommand(), 61.0)

    assert run_commands.call_count == 2  # Via Cozinha e DANFE seguem sem o cache
    assert "batimento não gravado (ConnectionError)" in caplog.text


def test_cache_fora_nao_impede_o_ciclo(caplog):
    """Com o Valkey fora, o ciclo parava no batimento e nenhuma rotina rodava até ele voltar."""
    worker = WorkerCommand()
    with (
        patch("shopman.orderman.worker_heartbeat.beat", side_effect=ConnectionError("Valkey fora")),
        patch.object(worker, "_run_commands") as run_commands,
        _capture_worker_logs(caplog, level=logging.WARNING),
    ):
        try:
            worker._run_cycle()
        except ConnectionError:
            pass  # o defeito: a conferência abaixo o acusa

    assert run_commands.call_count == 1
    assert "batimento não gravado (ConnectionError)" in caplog.text


# ── (d) Tarefa pendurada não congela o ciclo; processo pendurado morre ───────
#
# O5 do laudo de 23/10: ~45 comandos em série, sem prazo. Uma tarefa pendurada
# (HTTP sem timeout, lock no banco) segurava o ciclo inteiro e o heartbeat junto.


def test_hung_task_is_interrupted_logged_and_the_cycle_goes_on(caplog, monkeypatch):
    import time as real_time

    from shopman.shop.management.commands import maintenance_worker as worker

    monkeypatch.setattr(worker, "COMMAND_TIMEOUT_SECONDS", 0.2)
    monkeypatch.setattr(worker, "COMMAND_TIMEOUTS", {})
    pendurado = MAINTENANCE_COMMANDS[0]
    chamados = []

    def fake(command, *args, **kwargs):
        chamados.append(command)
        if command == pendurado:
            # Engolir `Exception` não salva a tarefa do prazo: ele é BaseException.
            try:
                real_time.sleep(30)
            except Exception:
                pass

    started = real_time.monotonic()
    with (
        patch("shopman.shop.management.commands.maintenance_worker.call_command", side_effect=fake),
        _capture_worker_logs(caplog),
    ):
        _run_once()
    elapsed = real_time.monotonic() - started

    assert elapsed < 10, elapsed
    assert len(chamados) == len(MAINTENANCE_COMMANDS)
    estouros = [r for r in caplog.records if "estourou o prazo" in r.getMessage()]
    assert len(estouros) == 1
    assert estouros[0].levelno == logging.ERROR
    assert pendurado in estouros[0].getMessage()


def test_time_limit_restores_a_timer_that_was_already_armed():
    import signal

    from shopman.shop.management.commands.maintenance_worker import _time_limit

    disparos = []
    anterior = signal.signal(signal.SIGALRM, lambda *a: disparos.append(1))
    try:
        signal.setitimer(signal.ITIMER_REAL, 50)
        with _time_limit(5):
            pass
        restante, _ = signal.getitimer(signal.ITIMER_REAL)
        assert 40 < restante <= 50
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, anterior)
    assert disparos == []


def test_loop_runs_under_a_watchdog_fed_before_each_task_and_stopped_on_exit():
    with (
        patch("shopman.shop.management.commands.maintenance_worker.Watchdog") as watchdog_cls,
        patch("shopman.shop.management.commands.maintenance_worker.call_command"),
        patch(
            "shopman.shop.management.commands.maintenance_worker.time.sleep",
            side_effect=_StopLoop(),
        ),
        pytest.raises(_StopLoop),
    ):
        call_command("maintenance_worker", stdout=StringIO())

    watchdog = watchdog_cls.return_value.start.return_value
    # Um sinal na abertura do ciclo, um por tarefa e um antes de dormir.
    assert watchdog.feed.call_count == len(MAINTENANCE_COMMANDS) + 2
    watchdog.stop.assert_called_once()


def test_once_runs_without_a_watchdog():
    with (
        patch("shopman.shop.management.commands.maintenance_worker.Watchdog") as watchdog_cls,
        patch("shopman.shop.management.commands.maintenance_worker.call_command"),
    ):
        _run_once()

    watchdog_cls.assert_not_called()


def test_o_passo_que_sobe_o_pico_de_memoria_vira_fato(caplog):
    """#5715: a memória passou de 90% e ninguém sabia qual passo pesava; o passo que sobe o pico diz quanto."""
    mb = 1024 * 1024 if sys.platform == "darwin" else 1024  # a unidade do `ru_maxrss` em cada sistema
    picos = iter([200 * mb, 0, 200 * mb, 0, 200 * mb, 0, 260 * mb, 64 * mb])  # processo e filhos, antes e depois
    fake = lambda who: type("Uso", (), {"ru_maxrss": next(picos)})()  # noqa: E731
    operacional = logging.getLogger("shopman.operational")
    operacional.addHandler(caplog.handler)
    try:
        with (
            patch("resource.getrusage", fake),
            patch("shopman.shop.management.commands.maintenance_worker.call_command"),
            caplog.at_level(logging.INFO, logger="shopman.operational"),
        ):
            WorkerCommand()._run_commands(["leve", "pesado"])
    finally:
        operacional.removeHandler(caplog.handler)
    fatos = [r for r in caplog.records if getattr(r, "event", None) == "maintenance_worker.rss_peak"]
    assert [(r.command, r.peak_mb, r.grew_mb, r.children_grew_mb) for r in fatos] == [("pesado", 260.0, 60.0, 64.0)]
