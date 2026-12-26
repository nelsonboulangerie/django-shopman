"""O pedido editado vale pelo total novo em todo leitor; a lista do fim diz quem ainda lê o selado (DEV-2026-1694)."""

from __future__ import annotations

import ast
from decimal import Decimal
from pathlib import Path

import pytest
from shopman.guestman.contrib.loyalty.service import LoyaltyService
from shopman.guestman.models import Customer
from shopman.orderman.models import Directive, Order, OrderItem

from shopman.backstage.services.orders import fiscal_revision
from shopman.shop.conversational.commerce_read import order_version
from shopman.shop.fiscal_resolvers import above_amount_q
from shopman.shop.handlers.loyalty import LoyaltyEarnHandler, _return_share
from shopman.shop.services import cancellation, courier, loyalty, operator_orders, order_composition
from shopman.shop.services.notification import _build_context
from shopman.shop.views.fiscal_danfe import build_danfe

CLIENTE = "CLI-VIGENTE"
pytestmark = pytest.mark.django_db


def _editar(order, total_q: int) -> None:
    linha = {"line_id": "L1", "sku": "PAO", "name": "Pão", "qty": 1, "unit_price_q": total_q, "line_total_q": total_q, "meta": {}}
    order.data = {**order.data, order_composition.KEY: order_composition.record(
        order, items=[linha], total_q=total_q, source="pos_edit", event_id=f"e:{total_q}")}
    order.save(update_fields=["data"])


def _encomenda(*, status=Order.Status.COMPLETED, selado_q=5000, vigente_q=3000, **data):
    order = Order.objects.create(ref="ENC-VIGENTE", channel_ref="pdv", status=status, total_q=selado_q, snapshot={},
                                 data={"customer_ref": CLIENTE, **data})
    OrderItem.objects.create(order=order, line_id="L1", sku="PAO", name="Pão", qty=Decimal("1"),
                             unit_price_q=selado_q, line_total_q=selado_q)
    _editar(order, vigente_q)
    return order


@pytest.fixture
def cliente(db):
    Customer.objects.create(ref=CLIENTE, first_name="Ana", phone="+5543999990001")
    LoyaltyService.enroll(CLIENTE)


def _creditar(order):
    aviso = Directive.objects.create(topic="loyalty.earn", payload={"order_ref": order.ref})
    LoyaltyEarnHandler().handle(message=aviso, ctx={})
    return LoyaltyService.get_balance(CLIENTE)


@pytest.mark.parametrize(("vigente_q", "pontos"), [(3000, 30), (8000, 80)])
def test_os_pontos_saem_do_total_que_o_cliente_pagou(cliente, vigente_q, pontos):
    assert _creditar(_encomenda(vigente_q=vigente_q)) == pontos


def test_a_devolucao_parcial_tira_a_parte_do_total_vigente(cliente):
    order = _encomenda(returns=[{"refund_total_q": 1500}])
    assert _return_share(order, 0, 30) == 15


def test_a_encomenda_que_zerou_nao_agenda_ponto():
    loyalty.earn(_encomenda(vigente_q=0))
    assert not Directive.objects.filter(topic="loyalty.earn").exists()


def test_o_danfe_mostra_o_total_dos_itens_que_mostra():
    documento = build_danfe(_encomenda().ref)
    assert documento.total_display == documento.items[0].total_display


def test_o_aviso_ao_cliente_leva_o_total_vigente():
    contexto = _build_context(_encomenda(), {"order_ref": "ENC-VIGENTE"}, "order_ready")
    assert (contexto["total_q"], contexto["order_total_display"]) == (3000, "R$ 30,00")


def test_a_regra_fiscal_por_valor_le_o_total_vigente():
    assert above_amount_q(4000)(_encomenda()) is False


@pytest.mark.parametrize("base", ["conversa", "corrida", "cancelamento", "acerto", "avanço", "nota"])
def test_a_base_do_gesto_muda_quando_a_encomenda_muda(base):
    """A tela que leu o total de antes da edição não confirma o gesto com ele."""
    leitura = {
        "conversa": order_version,
        "corrida": courier.dispatch_revision,
        "cancelamento": cancellation.authority_revision,
        "acerto": lambda order: operator_orders.cash_settlement_revision(order, None),
        "avanço": lambda order: operator_orders.operational_revision(order, field="advance"),
        "nota": fiscal_revision,
    }[base]
    order = _encomenda(status=Order.Status.PREPARING)
    antes = leitura(order)
    _editar(order, 4500)
    assert leitura(order) != antes


#: Quem ainda lê ``order.total_q`` selado, quantas vezes e por quê. Leitor novo usa
#: ``effective_total_q``; só entra aqui quem precisa do valor de nascença.
SELADO = {
    "shop/services/order_composition.py": (2, "é quem decide entre o selado e o vigente"),
    "shop/services/ifood_events.py": (1, "registra o total local de antes da mudança do iFood"),
    "shop/services/customer.py": (2, "histórico do cliente, gravado quando o pedido nasce"),
    "shop/services/pos.py": (7, "fechamento da venda, antes de existir edição"),
    "shop/services/payment.py": (2, "recebimento no fechamento da venda e o confirmador simulado"),
    "shop/services/operator_orders.py": (1, "base da edição, que leva o ajuste inteiro ao lado"),
    "shop/services/no_show.py": (1, "base do não retirado, que leva as linhas vigentes ao lado"),
    "shop/management/commands/fiscal_emit.py": (1, "saída de comando de diagnóstico"),
    "backstage/projections/order_return.py": (1, "base da devolução, que leva o ajuste ao lado"),
    "backstage/services/gateway_smoke.py": (11, "pedido de teste do gateway, nunca editado"),
    "storefront/concierge/tools.py": (1, "resposta do pedido que a conversa acabou de fazer"),
}


FORMAS = {"order.total_q", "locked.total_q", "getattr(order, 'total_q', 0)", "getattr(locked, 'total_q', 0)"}


def _leituras_do_selado(path: Path) -> int:
    nos = ast.walk(ast.parse(path.read_text(encoding="utf-8")))
    return sum(ast.unparse(no) in FORMAS for no in nos
               if getattr(no, "attr", "") == "total_q" or getattr(getattr(no, "func", None), "id", "") == "getattr")


def test_so_le_o_total_selado_quem_esta_na_lista():
    raiz = Path(__file__).resolve().parents[2]
    fontes = {path.relative_to(raiz).as_posix(): path for pasta in ("shop", "backstage", "storefront")
              for path in (raiz / pasta).rglob("*.py")}
    achados = {nome: _leituras_do_selado(path) for nome, path in fontes.items()
               if "/tests/" not in nome and "/migrations/" not in nome}
    assert {nome: n for nome, n in achados.items() if n} == {nome: n for nome, (n, _motivo) in SELADO.items()}
