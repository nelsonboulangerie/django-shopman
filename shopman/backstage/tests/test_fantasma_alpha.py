"""Aceite da DEV-2026-280: o fantasma do alpha (passo I8, fase 2 do esquema).

Uma vez por dia, dentro do alpha, a sonda faz o que o operador faz (abre o caixa, vende um
pão no PDV, leva o pedido até pronto pelo Gestor) e provoca duas paradas de mentira (webhook
calado e ``maintenance_worker`` parado) para ver se o Watchman percebe, tudo numa transação
desfeita. O contrato mora no ``## Contrato`` de ``docs/frentes/DEV-2026-280.md``.

A sonda ainda não existe: cada teste começa exigindo o módulo e o importa dentro da função,
para cair por asserção (e não por erro de coleta) até a tarefa 2.
"""

from __future__ import annotations

import importlib
import importlib.util
import logging
import socket
import urllib.request
from datetime import datetime
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import pytest
from django.apps import apps
from django.conf import settings as django_settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.cache import cache
from django.core.management import call_command, get_commands
from django.db import transaction as django_transaction
from django.test import override_settings

pytestmark = pytest.mark.django_db

SONDA = "shopman.backstage.services.fantasma_alpha"
LOGGER = "shopman.fantasma_alpha"
CONFERENCIAS = ["operador_venda_balcao", "watchman_webhook_calado", "watchman_worker_parado"]
MARCADOR_FANTASMA = "Dedupe: fantasma-alpha:sem_entregas"
MARCADOR_WORKER = "Dedupe: directive_worker_stale:maintenance_worker"
BATIMENTO = "shopman:worker_heartbeat:maintenance_worker"
TABELAS = (
    "orderman.Order", "orderman.OrderEvent", "orderman.Session", "orderman.IdempotencyKey",
    "orderman.Directive", "backstage.OperatorAlert", "auth.User", "shop.WatchedFlow",
    "shop.UserNotification", "cashman.Shift", "cashman.Entry", "guestman.Customer", "refs.Ref",
)
PORTAS = (
    "shopman.shop.services.critical_alerts.deliver_now",
    "requests.sessions.Session.request",
    "urllib.request.urlopen",
    "django.core.mail.EmailMessage.send",
)
TODO_DIA = {
    dia: {"open": "07:00", "close": "20:00"}
    for dia in ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
}
TZ = ZoneInfo(django_settings.TIME_ZONE)


def _em(dia: int, hora: int, minuto: int = 0) -> datetime:
    """Dezembro de 2026 no fuso do projeto: 6 domingo, 7 segunda, 8 terça, 9 quarta, 12 sábado."""
    return datetime(2026, 12, dia, hora, minuto, tzinfo=TZ)


TERCA_11, SABADO_1030, DOMINGO_11 = _em(8, 11), _em(12, 10, 30), _em(6, 11)
SEGUNDA_9, QUARTA_10, QUARTA_11 = _em(7, 9), _em(9, 10), _em(9, 11)


def _sonda():
    assert importlib.util.find_spec(SONDA) is not None, "sonda ausente"
    return importlib.import_module(SONDA)


def _comando(*args):
    assert importlib.util.find_spec(SONDA) is not None, "sonda ausente"
    assert "fantasma_alpha" in get_commands(), "contrato: comando fantasma_alpha"
    call_command("fantasma_alpha", *args)


def _contagens() -> dict[str, int]:
    return {label: apps.get_model(label).objects.count() for label in TABELAS}


def _nomes(resultado) -> list[str]:
    return [c["name"] for c in resultado["checks"]]


def _conferencia(resultado, nome: str) -> dict:
    achadas = [c for c in resultado["checks"] if c["name"] == nome]
    assert len(achadas) == 1, f"esperava uma conferência {nome}, achei {len(achadas)}"
    return achadas[0]


def _hosts_permitidos() -> set[str]:
    """O banco e o Redis da suíte (o gate de runtime roda em PostgreSQL + Redis)."""
    hosts = {"localhost", "127.0.0.1", "::1"}
    hosts |= {str(db["HOST"]) for db in django_settings.DATABASES.values() if db.get("HOST")}
    redis_url = getattr(django_settings, "REDIS_URL", "") or ""
    if redis_url and urlparse(redis_url).hostname:
        hosts.add(urlparse(redis_url).hostname)
    for host in list(hosts):
        try:
            hosts.add(socket.gethostbyname(host))
        except OSError:
            pass
    return hosts


@pytest.fixture(autouse=True)
def sem_rede(monkeypatch):
    """Nenhum socket sai para fora: a porta que escapar do gravador cai aqui."""
    permitidos = _hosts_permitidos()
    original = socket.socket.connect

    def connect(self, address):
        if isinstance(address, tuple) and str(address[0]) not in permitidos:
            raise ConnectionRefusedError(f"rede recusada no teste: {address!r}")
        return original(self, address)

    monkeypatch.setattr(socket.socket, "connect", connect)


@pytest.fixture(autouse=True)
def alpha(monkeypatch):
    """O alpha mínimo: loja, canal pdv, um pão com preço, gerente com o sino e o batimento."""
    from shopman.offerman.models import Product
    from shopman.orderman import worker_heartbeat

    from shopman.shop.models import Channel, Shop

    monkeypatch.setenv("SHOPMAN_ADR015_FORCE", "0")
    cache.clear()
    Shop.objects.create(
        name="Nelson", brand_name="Nelson", timezone=django_settings.TIME_ZONE, opening_hours=TODO_DIA
    )
    Channel.objects.create(
        ref="pdv",
        name="PDV",
        is_active=True,
        config={
            "confirmation": {"mode": "immediate"},
            "payment": {"method": "cash", "timing": "external"},
            "stock": {"check_on_commit": False},
        },
    )
    Product.objects.create(sku="PAO", name="Pão", base_price_q=1200, is_published=True, is_sellable=True)
    gerente = get_user_model().objects.create_user("gina", password="x", is_staff=True, is_active=True)
    gerente.user_permissions.add(Permission.objects.get(content_type__app_label="shop", codename="manage_orders"))
    worker_heartbeat.beat("maintenance_worker")
    with override_settings(SHOPMAN_ENVIRONMENT="staging"):
        yield gerente
    cache.clear()


@pytest.fixture
def log_da_sonda(caplog):
    """O logger ``shopman`` não propaga em settings: o handler do caplog entra direto."""
    logger = logging.getLogger(LOGGER)
    anterior = (logger.level, logger.propagate)
    logger.addHandler(caplog.handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    yield caplog
    logger.removeHandler(caplog.handler)
    logger.setLevel(anterior[0])
    logger.propagate = anterior[1]


def _linhas(caplog, nivel: int) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == LOGGER and r.levelno == nivel]


# ── Portões ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize("force", [False, True], ids=["cadencia", "force"])
@pytest.mark.parametrize("go_live", ["0", "1"], ids=["antes", "go_live"])
def test_fora_de_staging_pula_sem_escrever(monkeypatch, force, go_live):
    sonda = _sonda()
    monkeypatch.setenv("SHOPMAN_ADR015_FORCE", go_live)
    antes = _contagens()
    with override_settings(SHOPMAN_ENVIRONMENT="production"):
        resultado = sonda.run(now=TERCA_11, force=force)
    assert resultado["ran"] is False
    assert resultado["skipped"] == "environment"
    assert resultado["checks"] == []
    assert resultado["external_calls"] == []
    assert _contagens() == antes
    assert cache.get("fantasma-alpha:2026-12-08") is None


@pytest.mark.parametrize("force", [False, True], ids=["cadencia", "force"])
def test_com_go_live_pula(monkeypatch, force):
    sonda = _sonda()
    monkeypatch.setenv("SHOPMAN_ADR015_FORCE", "1")
    antes = _contagens()
    resultado = sonda.run(now=TERCA_11, force=force)
    assert (resultado["ran"], resultado["skipped"], resultado["checks"]) == (False, "go_live", [])
    assert _contagens() == antes
    assert cache.get("fantasma-alpha:2026-12-08") is None


@pytest.mark.parametrize("quando", [TERCA_11, SABADO_1030], ids=["terca_11h", "sabado_10h30"])
def test_na_janela_sem_force_a_volta_roda(quando):
    resultado = _sonda().run(now=quando)
    assert resultado["ran"] is True
    assert resultado["skipped"] == ""
    assert _nomes(resultado)[:3] == CONFERENCIAS


@pytest.mark.parametrize("quando", [DOMINGO_11, SEGUNDA_9], ids=["domingo_11h", "segunda_9h"])
def test_fora_da_janela_pula_pela_cadencia(quando):
    antes = _contagens()
    resultado = _sonda().run(now=quando)
    assert (resultado["ran"], resultado["skipped"], resultado["checks"]) == (False, "cadence", [])
    assert _contagens() == antes


def test_a_segunda_volta_do_mesmo_dia_pula_sem_conferir():
    sonda = _sonda()
    assert sonda.run(now=TERCA_11)["ran"] is True
    segunda = sonda.run(now=TERCA_11)
    assert (segunda["ran"], segunda["skipped"], segunda["checks"]) == (False, "cadence", [])


def test_force_nao_le_nem_grava_a_chave_do_dia():
    sonda = _sonda()
    assert sonda.run(now=QUARTA_10, force=True)["ran"] is True
    assert cache.get("fantasma-alpha:2026-12-09") is None
    # A volta forçada deixa a linha do dia: ela é o "já rodou hoje" da cadência (DEV-2026-1536).
    resultado = sonda.run(now=QUARTA_11)
    assert (resultado["ran"], resultado["skipped"]) == (False, "cadence")


def test_rollback_false_sem_a_permissao_de_teste_levanta():
    sonda = _sonda()
    antes = _contagens()
    with pytest.raises(ValueError):
        sonda.run(force=True, rollback=False)
    assert _contagens() == antes


# ── A volta ──────────────────────────────────────────────────────────────


@override_settings(FANTASMA_ALPHA_ALLOW_COMMIT=True)
def test_volta_gravada_vende_leva_a_pronto_e_o_watchman_percebe(alpha):
    from shopman.cashman.models import Shift
    from shopman.orderman.models import Order

    from shopman.backstage.models import OperatorAlert
    from shopman.shop.models import UserNotification

    resultado = _sonda().run(force=True, rollback=False)

    assert resultado["ran"] is True
    assert resultado["skipped"] == ""
    assert _nomes(resultado) == CONFERENCIAS
    assert [c["ok"] for c in resultado["checks"]] == [True, True, True], resultado["checks"]
    assert resultado["external_calls"] == []
    venda = _conferencia(resultado, "operador_venda_balcao")["detail"]
    assert venda["final_status"] == "ready"

    pedido = Order.objects.get(ref=venda["order_ref"])
    assert pedido.status == "ready"
    assert pedido.channel_ref == "pdv"
    assert Shift.objects.filter(opened_by__username="fantasma-alpha", status="open").exists()
    assert get_user_model().objects.get(username="fantasma-alpha").has_usable_password() is False

    calado = OperatorAlert.objects.filter(type="webhook_failed", message__contains=MARCADOR_FANTASMA)
    assert calado.count() == 1
    assert calado.get().resolved_at is not None
    parado = OperatorAlert.objects.filter(type="directive_worker_stale", message__contains=MARCADOR_WORKER)
    assert parado.filter(resolved_at__isnull=True).count() == 1
    assert UserNotification.objects.filter(user=alpha, source_ref="worker:maintenance_worker").exists()


@override_settings(FANTASMA_ALPHA_ALLOW_COMMIT=True)
def test_aviso_aberto_do_worker_antes_da_volta_vale_como_percepcao_sem_duplicar(alpha):
    """Um ``directive_worker_stale`` real já aberto: o retorno 0 do vigia é a percepção, não falha."""
    from shopman.backstage.models import OperatorAlert
    from shopman.shop.models import UserNotification
    from shopman.shop.services import flow_watch

    aviso = OperatorAlert.objects.create(
        type=flow_watch.WORKER_ALERT,
        severity="critical",
        message="O maintenance_worker não roda.\n\n" + flow_watch.WORKER_MARKER,
    )
    abertos = OperatorAlert.objects.filter(
        type=flow_watch.WORKER_ALERT, message__contains=flow_watch.WORKER_MARKER, resolved_at__isnull=True,
    )
    assert abertos.count() == 1

    resultado = _sonda().run(force=True, rollback=False)

    parado = _conferencia(resultado, "watchman_worker_parado")
    assert parado["ok"] is True, parado["detail"]
    assert parado["detail"]["alert_pk"] == aviso.pk
    depois = abertos.count()
    assert depois == 1, "a volta duplicou o aviso que já estava aberto"
    aviso.refresh_from_db()
    assert aviso.resolved_at is None
    assert UserNotification.objects.filter(user=alpha, source_ref=flow_watch.WORKER_FLOW).exists()


def test_volta_desfeita_pelo_run_nao_deixa_linha():
    antes = _contagens()
    resultado = _sonda().run(force=True)
    assert _nomes(resultado) == CONFERENCIAS
    assert all(c["ok"] for c in resultado["checks"]), resultado["checks"]
    assert resultado["external_calls"] == []
    assert _contagens() == antes


def test_volta_desfeita_pelo_comando_nao_deixa_linha_e_escreve_o_resumo(log_da_sonda):
    antes = _contagens()
    _comando("--force")
    assert _contagens() == antes
    resumo = _linhas(log_da_sonda, logging.INFO)
    assert len([linha for linha in resumo if linha.startswith("fantasma_alpha: volta")]) == 1
    assert _linhas(log_da_sonda, logging.WARNING) == []


def test_sobra_depois_de_desfazer_vira_conferencia_transacao_desfeita(monkeypatch):
    sonda = _sonda()

    class SemDesfazer:
        """A ``transaction`` da sonda com o ``set_rollback`` que não desfaz nada."""

        def __getattr__(self, nome):
            return getattr(django_transaction, nome)

        @staticmethod
        def set_rollback(*args, **kwargs):
            return None

    monkeypatch.setattr(sonda, "transaction", SemDesfazer())
    resultado = sonda.run(force=True)
    assert _nomes(resultado)[:3] == CONFERENCIAS
    assert _conferencia(resultado, "transacao_desfeita")["ok"] is False


def test_conferencia_que_falha_sai_sozinha_e_as_outras_seguem(monkeypatch):
    from shopman.shop.services import pos

    sonda = _sonda()

    def quebra(*args, **kwargs):
        raise RuntimeError("caixa emperrado")

    monkeypatch.setattr(pos, "close_sale", quebra)
    resultado = sonda.run(force=True)
    assert _nomes(resultado) == CONFERENCIAS
    venda = _conferencia(resultado, "operador_venda_balcao")
    assert venda["ok"] is False
    assert "RuntimeError" in str(venda["detail"])
    assert "caixa emperrado" in str(venda["detail"])
    assert _conferencia(resultado, "watchman_webhook_calado")["ok"] is True
    assert _conferencia(resultado, "watchman_worker_parado")["ok"] is True


def test_sem_batimento_o_worker_parado_falha_com_sem_batimento():
    sonda = _sonda()
    cache.delete(BATIMENTO)
    resultado = sonda.run(force=True)
    parado = _conferencia(resultado, "watchman_worker_parado")
    assert parado["ok"] is False
    assert "sem batimento" in str(parado["detail"])
    assert _conferencia(resultado, "operador_venda_balcao")["ok"] is True


def test_a_volta_nao_grava_batimento_nem_entrega_de_webhook(monkeypatch):
    """A sonda observa o batimento e o webhook: não renova um nem grava entrega do outro."""
    from shopman.orderman import worker_heartbeat

    from shopman.shop.services import flow_watch

    chamadas: list[str] = []

    def anota(nome: str):
        def porta(*args, **kwargs):
            chamadas.append(nome)
            return None

        return porta

    monkeypatch.setattr(worker_heartbeat, "beat", anota("worker_heartbeat.beat"))
    monkeypatch.setattr(flow_watch, "record_webhook_delivery", anota("flow_watch.record_webhook_delivery"))
    batimento_antes = worker_heartbeat.last_beat(flow_watch.WORKER)
    assert batimento_antes is not None, "o preparo grava o batimento"

    resultado = _sonda().run(force=True)

    assert resultado["ran"] is True
    assert all(c["ok"] for c in resultado["checks"]), resultado["checks"]
    assert chamadas == [], "a sonda tocou uma porta que devia só observar"
    assert worker_heartbeat.last_beat(flow_watch.WORKER) == batimento_antes
    assert cache.get("flow_watch:recorded:fantasma-alpha") is None


def _chama_porta(porta: str) -> None:
    """Chama a porta como o código de verdade a chamaria (rede recusada pelo ``sem_rede``)."""
    if porta == PORTAS[0]:
        from shopman.shop.services import critical_alerts

        critical_alerts.deliver_now(None)
    elif porta == PORTAS[1]:
        import requests

        requests.get("http://192.0.2.1/fantasma", timeout=1)
    elif porta == PORTAS[2]:
        urllib.request.urlopen("http://192.0.2.1/fantasma", timeout=1)
    else:
        from django.core.mail import EmailMessage

        EmailMessage("fantasma", "corpo", "a@example.com", ["b@example.com"]).send()


@pytest.mark.parametrize("porta", PORTAS, ids=["deliver_now", "requests", "urlopen", "email"])
def test_porta_chamada_na_volta_fica_anotada_e_nao_sai(monkeypatch, porta):
    """A conferência do webhook chama a porta ao abrir o aviso; o gravador a anota e não a chama.

    A porta entra pelo ``post_save`` do aviso, nunca trocando ``create_operator_alert`` por
    nome: o módulo importado pela primeira vez no meio da volta (o ``production_promise``)
    guardava a troca depois do teste, e o lote curto seguinte perdia o aviso (#5641).
    """
    from django.core import mail
    from django.db.models.signals import post_save

    from shopman.backstage.models import OperatorAlert

    sonda = _sonda()

    def chama_a_porta(sender, created, **kwargs):
        if created:
            _chama_porta(porta)

    post_save.connect(chama_a_porta, sender=OperatorAlert, weak=False)
    caixa_antes = len(mail.outbox)
    try:
        resultado = sonda.run(force=True)
    finally:
        post_save.disconnect(chama_a_porta, sender=OperatorAlert)
    assert resultado["external_calls"], resultado
    assert set(resultado["external_calls"]) == {porta}
    assert len(mail.outbox) == caixa_antes
    assert _conferencia(resultado, "watchman_webhook_calado")["ok"] is True


# ── O comando ────────────────────────────────────────────────────────────


def test_comando_escreve_uma_linha_por_conferencia_que_falhou(log_da_sonda):
    cache.delete(BATIMENTO)
    _comando("--force")
    avisos = _linhas(log_da_sonda, logging.WARNING)
    assert len(avisos) == 1, avisos
    assert avisos[0].startswith("fantasma_alpha: falhou watchman_worker_parado:")
    assert "sem batimento" in avisos[0]
    assert any(linha.startswith("fantasma_alpha: volta") for linha in _linhas(log_da_sonda, logging.INFO))


def test_comando_pulado_nao_escreve_nada(log_da_sonda):
    with override_settings(SHOPMAN_ENVIRONMENT="production"):
        _comando()
        _comando("--force")
    assert [r for r in log_da_sonda.records if r.name == LOGGER] == []
