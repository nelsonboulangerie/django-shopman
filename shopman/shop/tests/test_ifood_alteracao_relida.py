"""A alteração do cliente no iFood que não pôde ser relida na hora é refeita sozinha.

A releitura que falhava (borda do iFood, queda curta) ficava para sempre em
``blocked:fetch_failed``: a cozinha seguia com os itens originais, e o aviso mandava
"ajustar à mão" um pedido que a casa não deixa editar.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

import pytest
from django.test import override_settings
from shopman.orderman import dispatch
from shopman.orderman.models import Directive, Order

from shopman.backstage.models import OperatorAlert
from shopman.shop.services import ifood_events, ifood_orders, order_composition
from shopman.shop.tests.test_ifood_order_patched_reconciliation import (
    PAO,
    _ifood_order,
    _ingest,
    _line,
    _patch_event,
    _world,
)

pytestmark = pytest.mark.django_db

TOPICO = "ifood.order_reread"
FORA_DO_AR = {"side_effect": ifood_orders.IFoodOrderFetchError("HTTP 503")}


def _relido(quantidade: int) -> dict:
    return {"return_value": _ifood_order([_line(PAO, "Pão francês", quantidade)])}


def _chega_alteracao(event_id: str = "evt-p2", **fetch) -> None:
    with (
        patch.object(ifood_events, "acknowledge", return_value=True),
        patch.object(ifood_orders, "fetch_order", **(fetch or FORA_DO_AR)),
    ):
        ifood_events.process_events([_patch_event(event_id=event_id)])


def _roda_a_fila(**fetch) -> None:
    """Uma volta do worker: cada tarefa à espera roda uma vez, pelo dispatch do Core."""
    tarefas = list(Directive.objects.filter(topic=TOPICO, status="queued"))
    if not tarefas:
        return
    from shopman.shop.handlers.ifood_order_reread import IFoodOrderRereadHandler

    with (
        patch("shopman.orderman.registry.get_directive_handler", return_value=IFoodOrderRereadHandler()),
        patch.object(ifood_orders, "fetch_order", **fetch),
    ):
        for tarefa in tarefas:
            dispatch._process_directive(tarefa)


def _quantidade(order) -> Decimal:
    order.refresh_from_db()
    return {item.sku: item.qty for item in order_composition.effective_items(order)}[PAO]


def _registros(order) -> list[dict]:
    order.refresh_from_db()
    return order.data["ifood"]["patches"]


def _avisos():
    return OperatorAlert.objects.filter(type="ifood_order_patched", resolved_at__isnull=True)


@pytest.fixture
def pedido():
    _world()
    return _ingest()


def test_a_releitura_que_falhou_e_refeita_e_o_aviso_vira_o_resultado(pedido):
    _chega_alteracao()
    assert "ajuste à mão" not in _avisos().get().message

    _roda_a_fila(**FORA_DO_AR)
    assert _registros(pedido)[0]["reconciliation"] == "blocked:fetch_failed"
    assert _avisos().get().severity == "error"

    _roda_a_fila(**_relido(4))

    assert _quantidade(pedido) == Decimal("4")
    assert order_composition.effective_total_q(pedido) == 2000
    assert pedido.data["ifood"]["totals"]["order_amount_q"] == 2000
    registro = _registros(pedido)[0]
    assert registro["reconciled"] is True and registro["previous_financials"]["totals"]
    aviso = _avisos().get()
    assert aviso.severity == "warning"
    assert "foi atualizado" in aviso.message
    assert not Directive.objects.filter(topic=TOPICO, status="queued").exists()


def test_esgotadas_as_tentativas_o_aviso_so_oferece_o_que_da_para_fazer(pedido):
    _chega_alteracao()
    for _ in range(10):
        _roda_a_fila(**FORA_DO_AR)

    assert [tarefa.status for tarefa in Directive.objects.filter(topic=TOPICO)] == ["failed"]
    assert _registros(pedido)[0]["reconciled"] is False
    aviso = _avisos().get()
    assert "portal do iFood" in aviso.message
    assert "tenta de novo sozinho" not in aviso.message
    assert "ajuste à mão" not in aviso.message


def test_a_alteracao_que_chega_durante_a_releitura_nao_e_desfeita_pela_leitura_velha(pedido):
    _chega_alteracao("evt-1")

    def le_o_velho_enquanto_chega_a_nova(_order_id):
        _chega_alteracao("evt-2", **_relido(6))
        return _ifood_order([_line(PAO, "Pão francês", 4)])

    _roda_a_fila(side_effect=le_o_velho_enquanto_chega_a_nova)

    assert _quantidade(pedido) == Decimal("6")


def test_a_alteracao_seguinte_relida_resolve_a_que_esperava(pedido):
    _chega_alteracao("evt-1")
    _chega_alteracao("evt-2", **_relido(6))

    assert [r["reconciled"] for r in _registros(pedido)] == [True, True]
    assert _avisos().get().severity == "warning"

    _roda_a_fila(**_relido(6))
    assert _quantidade(pedido) == Decimal("6")
    assert _avisos().count() == 1


def test_o_pedido_encerrado_na_espera_nao_e_mexido_e_o_aviso_diz(pedido):
    _chega_alteracao()
    Order.objects.filter(pk=pedido.pk).update(status="completed")

    _roda_a_fila(**_relido(4))

    assert _quantidade(pedido) == Decimal("2")
    assert _registros(pedido)[0]["reconciliation"] == "blocked:terminal"
    assert "já está encerrado" in _avisos().get().message


@override_settings(SHOPMAN_IFOOD={"client_id": "c", "client_secret": "s"})
def test_com_o_ifood_ligado_a_fila_tem_quem_a_atenda():
    from shopman.shop import handlers

    with (
        patch.object(handlers.registry, "register_directive_handler") as registrar,
        patch("shopman.orderman.signals.order_changed.connect"),
    ):
        handlers._register_ifood_status_callbacks()

    assert TOPICO in {chamada.args[0].topic for chamada in registrar.call_args_list}
