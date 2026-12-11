"""Aceite do lote Recusa em série (#4406): duas respostas no recomeço contam as duas.

Quando a série de um provedor passa da janela de 60 min, duas recusas simultâneas leem o
mesmo ``last`` vencido. O recomeço apagava a conta duas vezes e as duas terminavam em 1;
esta prova exige a conta 2 e o aviso nascendo na quinta recusa depois do recomeço.
"""

from __future__ import annotations

import logging
from datetime import timedelta

import pytest
from django.core.cache import cache
from django.utils import timezone

from shopman.backstage.models import OperatorAlert
from shopman.shop.services import observability

pytestmark = pytest.mark.django_db

BASE = "webhook_rejections:corrida-recomeco"
PROVEDOR = "corrida-recomeco"


class _StaleReadCache:
    """O cache de verdade, mas a leitura do ``last`` devolve o que outra resposta leu antes."""

    def __init__(self, real, key, value):
        self._real, self._key, self._value = real, key, value

    def get(self, key, *args, **kwargs):
        return self._value if key == self._key else self._real.get(key, *args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._real, name)


def _recusas(operacional):
    return [registro for registro in operacional.records if getattr(registro, "event", None) == "webhook.rejected"]


@pytest.fixture
def operacional(caplog):
    logger = logging.getLogger("shopman.operational")
    logger.addHandler(caplog.handler)
    previous = logger.level
    logger.setLevel(logging.WARNING)
    yield caplog
    logger.removeHandler(caplog.handler)
    logger.setLevel(previous)


def test_duas_respostas_no_recomeco_contam_as_duas_e_o_aviso_nasce_na_quinta(operacional, monkeypatch):
    cache.clear()
    timeout = observability._rejection_timeout()
    vencido = timezone.now() - observability.WEBHOOK_REJECTION_GAP - timedelta(minutes=1)
    cache.set(BASE, vencido, timeout=timeout)
    cache.set(f"{BASE}:count", 4, timeout=timeout)
    cache.set(f"{BASE}:first", vencido, timeout=timeout)

    with monkeypatch.context() as stale_read:
        stale_read.setattr(observability, "cache", _StaleReadCache(cache, BASE, vencido))
        observability.observe_webhook_response(PROVEDOR, 401)
        observability.observe_webhook_response(PROVEDOR, 401)

    assert [registro.count for registro in _recusas(operacional)] == [1, 2]

    for _ in range(3):
        observability.observe_webhook_response(PROVEDOR, 401)

    assert [registro.count for registro in _recusas(operacional)] == [1, 2, 3, 4, 5]
    assert OperatorAlert.objects.filter(
        type="webhook_failed",
        message__contains=f"Webhook {PROVEDOR} falhou (recusa em série)",
    ).count() == 1
    cache.clear()


def test_segunda_leitura_vencida_nao_reescreve_o_inicio_da_serie(monkeypatch):
    """A segunda resposta do recomeço usa o primeiro instante eleito, não o seu próprio."""
    cache.clear()
    provider = "corrida-inicio"
    keys = observability._rejection_keys(provider)
    vencido = timezone.now() - observability.WEBHOOK_REJECTION_GAP - timedelta(minutes=1)
    inicio = vencido + observability.WEBHOOK_REJECTION_GAP + timedelta(minutes=2)
    segunda = inicio + timedelta(seconds=30)
    cache.set(keys["last"], vencido, timeout=observability._rejection_timeout())

    with monkeypatch.context() as stale_read:
        stale_read.setattr(observability, "cache", _StaleReadCache(cache, keys["last"], vencido))
        stale_read.setattr(observability.timezone, "now", lambda: inicio)
        observability._webhook_rejected(provider, 401, "credencial")
        stale_read.setattr(observability.timezone, "now", lambda: segunda)
        observability._webhook_rejected(provider, 401, "credencial")

    assert cache.get(keys["first"]) == inicio
    cache.clear()
