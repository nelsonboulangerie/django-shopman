"""O lote avulso recusado não deixa lote (#5947).

A massa avulsa planeja e fecha num gesto só. A recusa (encomenda que não cobre, insumo que falta)
deixava o lote planejado: outra contagem deixava mais um, e o fechamento do dia barrava por um
lote que ninguém produziu. Aqui o gesto passa pela API, com pedido, estoque e fechamento reais.
"""

from datetime import timedelta
from decimal import Decimal as D

import pytest
from django.contrib.auth.models import Permission, User
from django.urls import reverse
from django.utils import timezone
from shopman.buyman.models import Material
from shopman.craftsman.models import Recipe, RecipeItem, WorkOrder
from shopman.orderman.models import Order, OrderItem
from shopman.stockman import stock
from shopman.stockman.models import Position

from shopman.backstage.projections.purchase import build_purchase
from shopman.backstage.services import closing, production
from shopman.backstage.services.exceptions import ProductionError
from shopman.backstage.tests.production_grants import grant_production_operator
from shopman.shop.models import Shop

pytestmark = pytest.mark.django_db

FARINHA = "FARINHA"


@pytest.fixture
def casa(client, monkeypatch):
    # Cada leitura do painel é de um segundo diferente, como na tela.
    client.leituras, agora = 0, timezone.now
    monkeypatch.setattr(timezone, "now", lambda: agora() + timedelta(seconds=client.leituras))
    Shop.objects.create(name="Casa")
    Position.objects.create(ref="vitrine", name="Vitrine", is_saleable=True)
    producao = Position.objects.create(ref="producao", name="Produção", is_default=True)
    stock.receive(D(100), FARINHA, position=producao, reason="compra")
    Material.objects.create(sku=FARINHA, name="Farinha", unit="g")
    for ref in ("pao", "bolo"):
        ficha = Recipe.objects.create(ref=ref, name=ref.title(), output_sku=ref.upper(), batch_size=D(1))
        RecipeItem.objects.create(recipe=ficha, input_sku=FARINHA, quantity=D(10), unit="g")
    quem = grant_production_operator(User.objects.create_user("diofer", password="pw", is_staff=True))
    quem.user_permissions.add(
        *Permission.objects.filter(codename__in=["quick_finish_production", "override_production_shortage"])
    )
    client.force_login(quem)
    return client


def _encomenda(qtd, ref="NB-1"):
    pedido = Order.objects.create(
        ref=ref, channel_ref="web", status="accepted", data={"delivery_date": timezone.localdate().isoformat()}
    )
    OrderItem.objects.create(
        order=pedido, line_id="L1", sku="PAO", name="Pão", qty=qtd, unit_price_q=1, line_total_q=qtd
    )


def _avulso(client, qtd, chave, *, ref="pao", **mais):
    ficha = Recipe.objects.get(ref=ref)
    client.leituras += 1
    tela = client.get(reverse("api-backstage-production-qc")).json()["qc"]
    acao = next(item for item in tela["actions"] if item["ref"] == f"quick_finish:{ficha.pk}")
    corpo = {campo: tela[campo] for campo in ("source_revision", "fresh_until", "contract_version")}
    corpo |= {"projection_generated_at": tela["generated_at"], "action_ref": acao["ref"], "action_proof": acao["proof"]}
    corpo |= {"recipe_id": ficha.pk, "quantity": str(qtd), "idempotency_key": chave, **mais}
    return client.post(reverse("api-backstage-wo-quick-finish"), corpo, content_type="application/json")


def _recusa(resposta):
    assert resposta.status_code == 409, resposta.content
    erro = resposta.json()["error"]
    return erro, {item["kind"]: item for item in erro["possibilities"]}


def _lotes():
    return list(WorkOrder.objects.order_by("pk").values_list("output_sku", "status", "quantity"))


def _dia_fecha():
    try:
        closing.perform_day_closing(
            user=User.objects.create_user("fecha", password="pw"), items=[], quantities_by_sku={},
            closing_date=timezone.localdate(),
        )
    except Exception as exc:  # o motivo entra na asserção
        return f"{type(exc).__name__}: {exc}"
    return "fechou"


@pytest.mark.parametrize("causa", ["encomenda", "falta"])
def test_recusado_e_deixado_para_la_nao_segura_o_fechamento(casa, causa):
    qtds = (5, 4) if causa == "encomenda" else (12, 11)
    if causa == "encomenda":
        _encomenda(10)
    for vez, qtd in enumerate(qtds):
        erro, _ = _recusa(_avulso(casa, qtd, f"k{vez}"))
        assert _lotes() == [], "a recusa deixou lote"
        assert erro["work_order_ref"] == "", "não se cita lote que não existe"
    assert _dia_fecha() == "fechou"


def test_fechar_com_o_que_rendeu_grava_um_lote_so_e_quem_ficou_sem(casa):
    _encomenda(10)
    _, saidas = _recusa(_avulso(casa, 5, "k1"))
    assert "confirm" in saidas, "o avulso não tinha como fechar com menos que o encomendado"
    assert saidas["confirm"]["label"] == "Fechar com 5"

    for _vez in range(2):
        fechou = _avulso(casa, 5, "k1", short_lot_proof=saidas["confirm"]["proof"])
        assert fechou.status_code == 200, fechou.content

    assert _lotes() == [("PAO", "finished", D(5))]
    fato = WorkOrder.objects.get().events.get(kind="finished").payload["context"]["order_shortfall"]
    assert (fato["orders"], fato["confirmed_by"]) == ([{"ref": "NB-1", "qty": "10"}], "production:diofer")
    assert _dia_fecha() == "fechou"


def test_encomenda_que_mudou_de_mao_pergunta_de_novo(casa):
    """O total é o mesmo, mas a pessoa leu quanto cada encomenda ia ficar sem."""
    _encomenda(6, "NB-1")
    _encomenda(4, "NB-2")
    _, saidas = _recusa(_avulso(casa, 5, "k1"))
    assert "confirm" in saidas, "o avulso não tinha como fechar com menos que o encomendado"
    OrderItem.objects.filter(order__ref="NB-1").update(qty=8)
    OrderItem.objects.filter(order__ref="NB-2").update(qty=2)

    erro, saidas = _recusa(_avulso(casa, 5, "k1", short_lot_proof=saidas["confirm"]["proof"]))
    assert [pedido["qty"] for pedido in erro["orders"]] == ["8", "2"]
    assert _avulso(casa, 5, "k1", short_lot_proof=saidas["confirm"]["proof"]).status_code == 200


def test_linhas_da_mesma_encomenda_que_mudaram_perguntam_de_novo(casa):
    """A encomenda mudou, mesmo com o total igual: a confirmação antiga não serve (revisor, rodadas 1 e 2)."""
    _encomenda(6)
    OrderItem.objects.create(
        order=Order.objects.get(), line_id="L2", sku="PAO", name="Pão", qty=4, unit_price_q=1, line_total_q=4
    )
    _, saidas = _recusa(_avulso(casa, 5, "k1"))
    assert "confirm" in saidas, "o avulso não tinha como fechar com menos que o encomendado"
    OrderItem.objects.filter(line_id="L1").update(qty=8)
    OrderItem.objects.filter(line_id="L2").update(qty=2)

    resposta = _avulso(casa, 5, "k1", short_lot_proof=saidas["confirm"]["proof"])
    assert resposta.status_code == 409, "fechou com a confirmação de antes da mudança"
    erro, saidas = _recusa(resposta)
    assert erro["orders"] == [{"ref": "NB-1", "qty": "10"}], "a tela segue lendo por encomenda"
    assert _avulso(casa, 5, "k1", short_lot_proof=saidas["confirm"]["proof"]).status_code == 200


def test_menos_que_o_ja_entregue_diz_o_motivo_sem_citar_o_lote_desfeito(casa, monkeypatch):
    monkeypatch.setattr(production, "_delivered_beyond_other_lots", lambda lote: D(4))
    resposta = _avulso(casa, 3, "k1")
    assert _lotes() == []
    assert resposta.json()["detail"] == (
        "Não dá para finalizar o lote com 3 un.: 4 un. dele já foram entregues. "
        "Confira a contagem: o lote rendeu pelo menos isso."
    )


def test_a_falta_do_avulso_ainda_se_pede_ao_compras(casa, monkeypatch):
    """Sem lote para citar, a solicitação diz o produto, e uma não apaga a outra."""
    monkeypatch.setattr("shopman.backstage.api.operations.purchase_surface_url", lambda user: "")
    for ref, qtd in (("pao", 12), ("bolo", 15), ("pao", 13)):
        _, saidas = _recusa(_avulso(casa, qtd, f"{ref}{qtd}", ref=ref))
        assert _lotes() == []
        pediu = casa.post(
            reverse("api-backstage-production-purchase-request"),
            {"purchase_request_proof": saidas["request_purchase"]["proof"]},
            content_type="application/json",
        )
        assert pediu.status_code == 200, pediu.content
    [farinha] = [item for item in build_purchase().materials if item.sku == FARINHA]
    assert sorted((pedido.product, pedido.quantity) for pedido in farinha.internalRequests) == [("Bolo", 50), ("Pao", 30)]


def test_estoque_que_recusa_no_meio_desfaz_tudo_e_a_mesma_tentativa_serve(casa, monkeypatch):
    """A conferência passou e a baixa falhou: nada fica gravado, e tentar de novo fecha."""
    pedido = {
        "recipe_id": Recipe.objects.get(ref="pao").pk, "quantity": D(12), "position_id": None,
        "actor": "production:diofer", "idempotency_key": "k1",
    }
    monkeypatch.setattr(production, "check_finish_materials", lambda lote: [])
    motivo = ""
    try:
        production.apply_quick_finish(**pedido)
    except ProductionError as exc:
        motivo = str(exc)
    assert motivo, "fechou sem insumo"
    assert _lotes() == []

    stock.receive(D(100), FARINHA, position=Position.objects.get(ref="producao"), reason="compra")
    production.apply_quick_finish(**pedido)
    assert _lotes() == [("PAO", "finished", D(12))]
