"""Receptor resiliente que estoura vira alerta, e a fornada segue (#5646, DEV-2026-1501).

O ``resilient_receiver`` engole a exceção da cauda não-crítica de
``production_changed`` para não derrubar a fornada já commitada. Até aqui o único
rastro era um ``logger.exception``: o aviso "Promessa em risco" do lote curto não
nascia, e ninguém sabia. Agora a exceção engolida tem o mesmo destino do 500
(``services.unhandled_errors``): um ``OperatorAlert`` com o receptor, o objeto e a
causa no detalhe técnico, deduplicado pelo local do erro, lido pela ponte de
incidentes da Engenharia.

Desde #5649 o receptor só enfileira ``production.short_lot``: o erro aqui é a fila que não aceita a tarefa.
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest
from django.dispatch import Signal

from shopman.backstage.models import OperatorAlert
from shopman.shop import directives
from shopman.shop.handlers import _stock_receivers
from shopman.shop.handlers._resilient import resilient_receiver
from shopman.shop.services import unhandled_errors

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _reset_gate():
    unhandled_errors.reset_local_gate()
    yield
    unhandled_errors.reset_local_gate()


def _fila_estoura(*args, **kwargs):
    raise RuntimeError("fila sem conexão")


def _finish(work_order_ref: str = "WO-5646"):
    return _stock_receivers.on_production_finished(
        sender=None,
        product_ref="PAO-FRANCES",
        date=date(2026, 12, 21),
        action="finished",
        work_order=SimpleNamespace(ref=work_order_ref),
    )


def test_receptor_do_lote_curto_que_estoura_vira_alerta(monkeypatch, django_capture_on_commit_callbacks):
    monkeypatch.setattr(directives, "create_deduped", _fila_estoura)

    with django_capture_on_commit_callbacks(execute=True):
        assert _finish() is None  # engolido: a fornada não leva 500

    alerts = list(OperatorAlert.objects.filter(type=unhandled_errors.ALERT_TYPE))
    assert len(alerts) == 1, "o receptor estourou e nenhum alerta nasceu"
    detail = alerts[0].technical_detail
    assert "shopman.shop.handlers._stock_receivers.on_production_finished" in detail  # o receptor
    assert "fornada WO-5646" in detail and "produto PAO-FRANCES" in detail  # o objeto
    assert "RuntimeError: fila sem conexão" in detail  # a causa
    assert alerts[0].message == unhandled_errors.PUBLIC_MESSAGE  # a operação lê a frase da casa


def test_o_mesmo_erro_repetido_vira_um_alerta_so(monkeypatch, django_capture_on_commit_callbacks):
    monkeypatch.setattr(directives, "create_deduped", _fila_estoura)

    with django_capture_on_commit_callbacks(execute=True):
        _finish("WO-1")
        _finish("WO-2")
    unhandled_errors.reset_local_gate()  # outro processo: quem segura é o portão do banco
    with django_capture_on_commit_callbacks(execute=True):
        _finish("WO-3")

    assert OperatorAlert.objects.filter(type=unhandled_errors.ALERT_TYPE).count() == 1


def test_o_alerta_que_falha_nao_derruba_a_cadeia(monkeypatch, django_capture_on_commit_callbacks):
    """Avisar nunca é pior que o erro avisado: o receptor seguinte roda mesmo assim."""

    def alerta_quebrado(*args, **kwargs):
        raise RuntimeError("banco fora")

    monkeypatch.setattr(unhandled_errors, "record_unhandled_exception", alerta_quebrado)
    signal = Signal()
    order: list[str] = []

    @resilient_receiver
    def cauda(sender, **kwargs):
        order.append("cauda")
        raise ValueError("cosmético")

    def depois(sender, **kwargs):
        order.append("depois")

    signal.connect(cauda, dispatch_uid="l167-cauda", weak=False)
    signal.connect(depois, dispatch_uid="l167-depois", weak=False)

    with django_capture_on_commit_callbacks(execute=True):
        signal.send(sender=None, action="finished")

    assert order == ["cauda", "depois"]
    assert not OperatorAlert.objects.exists()
