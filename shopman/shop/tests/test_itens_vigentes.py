"""O pedido editado vale pelos itens novos em todo leitor; a lista do fim diz quem ainda lê os de nascença (DEV-2026-1745, #5979)."""

from __future__ import annotations

import ast
import re
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.utils import timezone
from shopman.offerman.models import Product
from shopman.orderman.models import Directive, Order, OrderItem

from shopman.backstage.projections.bi_delivery_cost import fees_for
from shopman.shop import dynamic_collections, lifecycle
from shopman.shop.adapters import baskets
from shopman.shop.policies import preorder_kitchen_policy
from shopman.shop.services import (
    customer_notice,
    customer_orders,
    fomo,
    fulfillment_window,
    notification,
    order_composition,
    order_edit,
    reschedule,
)
from shopman.shop.tests.test_order_edit import (  # noqa: F401
    BAGUETE,
    CROISSANT,
    _encomenda,
    _noop_sku_validator,
    _plan,
    casa,
    vitrine,
)
from shopman.storefront.presentation import reorder

pytestmark = pytest.mark.django_db


def _linha(sku: str, qty=1, total_q=900, line_id="") -> dict:
    return {"line_id": line_id or sku, "sku": sku, "name": sku.title(), "qty": qty, "unit_price_q": total_q,
            "line_total_q": total_q * qty, "meta": {}}


@pytest.fixture
def trocada(casa):  # noqa: F811
    """Nasceu com 2 baguetes; a edição deixou 3 croissants, 1 brioche e a entrega de R$ 9."""
    order = Order.objects.create(
        ref="ENC-TROCADA", channel_ref="web", status=Order.Status.ACCEPTED, total_q=2400,
        snapshot={"items": [_linha(BAGUETE, 2, 1200)]},
        data={"delivery_date": (timezone.localdate() + timedelta(days=3)).isoformat(), "delivery_time_slot": "slot-09"})
    OrderItem.objects.create(order=order, line_id=BAGUETE, sku=BAGUETE, name="Baguete", qty=2, unit_price_q=1200, line_total_q=2400)
    itens = [_linha(CROISSANT, 3), _linha("BRIOCHE"), _linha("__DELIVERY_FEE__")]
    order.data = {**order.data, order_composition.KEY: order_composition.record(
        order, items=itens, total_q=4500, source="pos_edit", event_id="e:1")}
    order.save(update_fields=["data"])
    return order


def test_o_lembrete_da_vespera_e_o_contexto_do_aviso_levam_os_itens_novos(trocada):
    lembrete = reschedule.schedule_preorder_reminder(trocada).payload["context"]["items_summary"]
    assert "3x Croissant" in lembrete and "Baguete" not in lembrete
    contexto = notification._build_context(trocada, {"order_ref": trocada.ref}, "order_ready")
    assert [item["sku"] for item in contexto["items"]][:2] == [CROISSANT, "BRIOCHE"]


def test_faltou_um_item_oferece_o_que_entrou_e_nao_o_que_saiu(trocada):
    assert {line.line_id for line in customer_notice.missing_lines(trocada)} >= {CROISSANT, "BRIOCHE"}
    assert BAGUETE not in {line.line_id for line in customer_notice.missing_lines(trocada)}


def test_a_revisao_do_aviso_muda_com_os_itens(trocada):
    antes = customer_notice.notice_revision(trocada)
    trocada.data[order_composition.KEY]["items"][0]["qty"] = 1
    assert customer_notice.notice_revision(trocada) != antes


def test_a_hora_de_ir_a_cozinha_sai_do_preparo_dos_itens_novos(trocada, monkeypatch):
    perguntados = []
    politica = SimpleNamespace(prep_minutes_for=lambda skus: perguntados.append(set(skus)) or 10, lead_minutes=5)
    monkeypatch.setattr(preorder_kitchen_policy, "resolve_preorder_kitchen_policy", lambda: politica)
    monkeypatch.setattr(fulfillment_window, "promised_at", lambda order: timezone.now() + timedelta(days=3))
    lifecycle.kitchen_release_at(trocada, timezone.localdate() + timedelta(days=3))
    assert perguntados and CROISSANT in perguntados[0] and BAGUETE not in perguntados[0]


def test_editar_so_os_itens_move_o_despertador_e_refaz_o_lembrete(vitrine, monkeypatch):  # noqa: F811
    _plan(BAGUETE, 3, 10, vitrine)
    order = _encomenda("ENC-ACORDA", qty=2)
    lifecycle._schedule_preorder_activation(order)
    reschedule.schedule_preorder_reminder(order)
    nova_hora = timezone.now() + timedelta(days=2)
    monkeypatch.setattr(lifecycle, "preorder_activation_at", lambda order: (nova_hora, timezone.localdate() + timedelta(days=3)))

    order_edit.edit(order, lines=[{"line_id": "L1", "sku": BAGUETE, "qty": 5}], actor="pos:marina")

    assert Directive.objects.get(topic="preorder.activate").available_at == nova_hora
    lembrete = Directive.objects.get(status="queued", payload__template="preorder_reminder")
    assert "5x" in lembrete.payload["context"]["items_summary"]


def test_o_frete_do_bi_e_o_da_edicao(trocada):
    assert fees_for([trocada.ref]) == {trocada.ref: 900}


def test_pedir_de_novo_repete_o_que_ficou(trocada):
    assert [item.sku for item in reorder._snapshot_items(trocada)][:2] == [CROISSANT, "BRIOCHE"]
    assert [row["sku"] for row in customer_orders._reorder_display_items(trocada)][:2] == [CROISSANT, "BRIOCHE"]


def test_vendas_de_hoje_destaques_e_afinidade_contam_os_itens_novos(trocada):
    Product.objects.create(sku="BRIOCHE", name="Brioche", base_price_q=900, is_published=True, is_sellable=True)
    assert (fomo.sold_today(CROISSANT), fomo.sold_today(BAGUETE)) == (3, 0)
    mais_vendidos = dynamic_collections.FeaturedResolver()._top_selling_skus(10)
    assert CROISSANT in mais_vendidos and BAGUETE not in mais_vendidos
    cestas = list(baskets.native_orders(since=timezone.now() - timedelta(hours=1)))
    assert [cesta.skus >= {CROISSANT, "BRIOCHE"} and BAGUETE not in cesta.skus for cesta in cestas] == [True]


#: Quem ainda lê as linhas (ou o snapshot) de nascença, quantas vezes e por quê. Leitor novo
#: usa ``effective_items``; só entra aqui quem precisa do pedido como ele nasceu.
DE_NASCENCA = {
    "backstage/bi/sources/orderman.py": (1, "agrega no banco as linhas de quem não foi editado e soma o ajuste ao lado"),
    "backstage/projections/bi_delivery_cost.py": (1, "idem"),
    "backstage/projections/order_history.py": (1, "idem"),
    "backstage/projections/order_queue.py": (1, "idem"),
    "shop/dynamic_collections.py": (1, "idem"),
    "shop/services/fomo.py": (1, "idem"),
    "backstage/projections/alerts.py": (1, "nome do item como o iFood o mandou, para achar o vínculo"),
    "shop/services/ifood_item_sku.py": (1, "idem"),
    "shop/services/ifood_ingest.py": (1, "grava as linhas quando o pedido nasce"),
    "shop/lifecycle.py": (3, "disponibilidade conferida no nascimento, antes de existir edição"),
    "shop/services/stock.py": (3, "reserva e aviso à Produção no nascimento; o pedido editado lê o ajuste"),
    "shop/services/order_composition.py": (3, "é quem decide entre as linhas e o ajuste"),
    "shop/services/pos_offline_sale.py": (1, "linhas já pagas da comanda, no fechamento da venda"),
    "shop/services/account.py": (1, "apaga dado pessoal das linhas"),
    "shop/services/customer_orders.py": (1, "nome dos itens do pedido antigo sem linhas"),
    "storefront/presentation/reorder.py": (1, "pedido antigo sem snapshot"),
    "storefront/concierge/tools.py": (1, "resposta do pedido que a conversa acabou de fazer"),
    "shop/management/commands/fiscal_emit.py": (1, "saída de comando de diagnóstico"),
}

FORMAS = re.compile(
    r"^(order|locked|last)\.items\.(all|only|filter|count|values|values_list|exclude|first|exists)$"
    r"|^OrderItem\.objects$"
    r"|^\(?(getattr\(order, 'snapshot', None\)|order\.snapshot|locked\.snapshot)( or \{\})?\)?\.get\('items'"
)


def _leituras_de_nascenca(path: Path) -> int:
    achados = 0
    for no in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(no, ast.Attribute) and no.attr != "get" or isinstance(no, ast.Call) and getattr(no.func, "attr", "") == "get":
            achados += bool(FORMAS.search(ast.unparse(no)))
    return achados


def test_so_le_os_itens_de_nascenca_quem_esta_na_lista():
    raiz = Path(__file__).resolve().parents[2]
    fontes = {path.relative_to(raiz).as_posix(): path for pasta in ("shop", "backstage", "storefront")
              for path in (raiz / pasta).rglob("*.py")}
    achados = {nome: _leituras_de_nascenca(path) for nome, path in fontes.items()
               if "/tests/" not in nome and "/migrations/" not in nome}
    assert {nome: n for nome, n in achados.items() if n} == {nome: n for nome, (n, _motivo) in DE_NASCENCA.items()}
