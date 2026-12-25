"""O insumo feito aqui que sobra sai do estoque pela Contagem (#5904).

A massa que vence no depósito não volta para a ficha. Ela aparece na Contagem do Compras sem
cadastro de compra, e a falta guarda quem, quando, quanto, lote, motivo e custo.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.auth.models import User
from django.db import models
from django.urls import reverse
from django.utils import timezone
from shopman.buyman.models import Material, Supplier, SupplierMaterialCost
from shopman.craftsman import craft
from shopman.craftsman.models import Recipe
from shopman.stockman import Move, stock
from shopman.stockman.models import Batch, Hold, HoldStatus, Position, Quant

from shopman.backstage.services import production

from .test_massa_vai_para_o_estoque import FARINHA, MASSA, PAO, _fazer, casa  # noqa: F401

pytestmark = pytest.mark.django_db


@pytest.fixture
def pessoa(client, casa):  # noqa: F811
    """Quem conta, e a farinha a R$ 10,00 o quilo: 600 g dela fazem 1.000 g de massa."""
    farinha = Material.objects.create(sku=FARINHA, name="Farinha", unit="g")
    fornecedor = Supplier.objects.create(ref="moinho", name="Moinho")
    SupplierMaterialCost.objects.create(supplier=fornecedor, material=farinha, cost_q=1000, is_preferred=True)
    pessoa = User.objects.create_superuser("ana", password="pw", first_name="Ana")
    client.force_login(pessoa)
    return pessoa


def _lista(client) -> dict[str, dict]:
    corpo = client.get(reverse("api-backstage-purchase-count")).json()
    return {item["sku"]: item for item in corpo["count"]["items"]}


def _conta(client, qty: str, sku: str = MASSA, motivo: str = "azedou"):
    return client.post(
        reverse("api-backstage-purchase-count-confirm"),
        data={"counts": [{"materialSku": sku, "countedQty": qty, "reason": motivo}]},
        content_type="application/json",
    )


def _vencer(sku: str = MASSA) -> Quant:
    """O lote do depósito passou da validade ontem."""
    quant = Quant.objects.get(sku=sku, position__ref="deposito", _quantity__gt=0)
    Batch.objects.filter(ref=quant.batch).update(expiry_date=timezone.localdate() - timedelta(days=1))
    return quant


def _envelhecer(quant, dias: int) -> None:
    """O movimento é imutável para o sistema; o teste o data de antes, por fora da trava."""
    models.QuerySet.update(Move.objects.filter(quant=quant), timestamp=timezone.now() - timedelta(days=dias))


def test_a_massa_vencida_sai_pela_contagem_como_perda(client, pessoa, casa):  # noqa: F811
    from shopman.backstage.projections.purchase import _daily_use_map

    lote = _fazer(casa, MASSA, 6000)
    _fazer(casa, PAO, 10)  # usa 5.000 g: sobram 1.000 g
    quant = _vencer()
    assert _lista(client).get(MASSA) == {
        "sku": MASSA, "name": "Massa Campagne", "unit": "g", "category": "Feito na casa",
        "isActive": True, "systemQty": 1000.0,
    }
    uso = _daily_use_map([MASSA])
    assert _conta(client, "0", motivo="").status_code == 400, "a falta exige motivo"
    corpo = _conta(client, "0").json()
    assert not corpo["hasExpired"] and "do lote vencido" in corpo["taken"][0]

    perda = Move.objects.get(quant=quant, reason="Ajuste: azedou")
    assert (perda.kind, perda.delta, perda.user) == (Move.Kind.WASTE, Decimal("-1000"), pessoa)
    assert perda.metadata == {"source": "in_house_count", "work_order_ref": lote.ref, "cost_q": 600}
    assert _daily_use_map([MASSA]) == uso, "perda não é uso"
    assert MASSA not in _lista(client), "sem saldo, sai da lista"
    assert not Material.objects.filter(sku=MASSA).exists(), "massa não ganha cadastro de compra"


def test_o_vencido_sai_primeiro_e_o_resto_e_diferenca_de_contagem(client, pessoa, casa):  # noqa: F811
    velho_lote = _fazer(casa, MASSA, 1000)
    velho = _vencer()
    novo_lote = _fazer(casa, MASSA, 2000)
    assert _conta(client, "1800", motivo="pão feito sem dar baixa").status_code == 200
    velho.refresh_from_db()
    assert velho.quantity == 0
    saidas = Move.objects.filter(metadata__source="in_house_count")
    assert {(m.kind, m.delta, m.metadata["work_order_ref"], m.metadata["cost_q"]) for m in saidas} == {
        (Move.Kind.WASTE, Decimal("-1000"), velho_lote.ref, 600),
        (Move.Kind.ADJUST, Decimal("-200"), novo_lote.ref, 120),
    }


def test_a_sobra_nao_vira_perda_nem_lote_novo(client, pessoa, casa):  # noqa: F811
    _fazer(casa, MASSA, 6000)
    lotes = set(Batch.objects.values_list("ref", flat=True))
    assert _conta(client, "6300", motivo="achei mais").status_code == 200
    quant = Quant.objects.get(sku=MASSA, position__ref="deposito")
    assert quant.quantity == Decimal("6300"), "a sobra entra no lote mais novo que ainda vale"

    _vencer()
    corpo = _conta(client, "6400", motivo="achei outra").json()
    assert corpo["hasExpired"] and not corpo["expiredToReceive"]
    assert "Receber" not in corpo["message"], "massa não se compra"
    sem_lote = Quant.objects.get(sku=MASSA, position__ref="deposito", batch="")
    assert sem_lote.quantity == Decimal("100"), "sem lote que valha, entra sem lote e sem validade inventada"
    assert set(Batch.objects.values_list("ref", flat=True)) == lotes
    assert not Move.objects.filter(kind=Move.Kind.WASTE).exists()
    assert not Move.objects.filter(metadata__source="in_house_count").exists()


def test_saldo_sem_lote_vence_pela_ficha_e_sem_custo_diz_que_nao_sabe(client, pessoa, casa):  # noqa: F811
    deposito = Position.objects.get(ref="deposito")
    quant = stock.receive(quantity=Decimal("700"), sku=MASSA, position=deposito, reason="saldo de abertura")
    _envelhecer(quant, 5)
    corpo = _conta(client, "800", motivo="achei mais")
    assert corpo.status_code == 200 and corpo.json()["hasExpired"], "a sobra não renova o que já venceu"

    assert _conta(client, "0").status_code == 200
    perda = Move.objects.get(quant=quant, delta__lt=0)
    assert (perda.kind, perda.metadata["cost_q"], perda.metadata["work_order_ref"]) == (Move.Kind.WASTE, None, "")


def test_mudar_de_lugar_nao_renova_a_validade(client, pessoa, casa):  # noqa: F811
    producao, deposito = Position.objects.get(ref="producao"), Position.objects.get(ref="deposito")
    _envelhecer(stock.receive(quantity=Decimal("700"), sku=MASSA, position=producao, reason="saldo de abertura"), 5)
    stock.transfer(Decimal("700"), MASSA, producao, deposito, reason="mudança de lugar")
    assert _conta(client, "0").status_code == 200
    assert Move.objects.get(metadata__source="in_house_count").kind == Move.Kind.WASTE


def test_a_fornada_planejada_para_hoje_nao_se_conta(client, pessoa, casa):  # noqa: F811
    craft.plan(casa[MASSA], Decimal("1000"), date=timezone.localdate(), position_ref="producao")
    assert MASSA not in _lista(client)
    assert _conta(client, "0").status_code == 200
    assert not Move.objects.filter(quant__sku=MASSA, reason__startswith="Ajuste: ").exists()


def test_o_reservado_nao_sai_e_a_contagem_diz(client, pessoa, casa):  # noqa: F811
    _fazer(casa, MASSA, 1000)
    quant = _vencer()
    Hold.objects.create(
        sku=MASSA, quant=quant, quantity=Decimal("400"), target_date=timezone.localdate(), status=HoldStatus.PENDING,
    )
    resposta = _conta(client, "0")
    assert resposta.status_code == 400 and "em reserva" in resposta.json()["detail"]
    assert not Move.objects.filter(metadata__source="in_house_count").exists()


def _massa_velha(wo, pessoa) -> str:  # noqa: F811
    sku = production.register_old_dough(
        work_order_id=wo.pk, quantity="500", unit="g", expiry_date=timezone.localdate(),
        actor="production:ana", user=pessoa, idempotency_key=f"mv-{wo.pk}",
    )["sku"]
    Batch.objects.filter(sku=sku).update(expiry_date=timezone.localdate() - timedelta(days=1))
    return sku


def test_a_massa_velha_guarda_a_fornada_e_o_custo_que_da_para_ratear(client, pessoa, casa):  # noqa: F811
    massa = _fazer(casa, MASSA, 6000)
    pao = _fazer(casa, PAO, 10)
    esperado = {_massa_velha(massa, pessoa): (massa.ref, 300), _massa_velha(pao, pessoa): (pao.ref, None)}
    itens = _lista(client)
    assert PAO not in itens, "o pão se vende: não é insumo"
    for sku, (ref, custo) in esperado.items():
        assert sku in itens and itens[sku]["name"].startswith("Massa velha de")
        assert _conta(client, "0", sku=sku).status_code == 200
        perda = Move.objects.get(quant__sku=sku, delta__lt=0)
        assert (perda.kind, perda.metadata["work_order_ref"], perda.metadata["cost_q"]) == (Move.Kind.WASTE, ref, custo)


def test_contar_o_vencido_vale_como_contagem(client, pessoa, casa):  # noqa: F811
    from shopman.shop.adapters.stock import balance_corrected_since, counted_since

    _fazer(casa, MASSA, 1000)
    _vencer()
    agora = timezone.now()
    assert _conta(client, "200").status_code == 200
    assert balance_corrected_since(MASSA, agora) and counted_since(MASSA, agora)


def test_ficha_desligada_com_saldo_segue_visivel_salvo_se_hoje_se_compra(client, pessoa, casa):  # noqa: F811
    _envelhecer(
        stock.receive(quantity=Decimal("50"), sku=MASSA, position=Position.objects.get(ref="deposito"), reason="seed"), 9
    )
    Recipe.objects.filter(output_sku=MASSA).update(is_active=False)
    assert MASSA in _lista(client) and not _lista(client)[MASSA]["isActive"]
    from shopman.shop.services.in_house_stock import expired_stock, in_house_materials

    assert [quant.sku for quant, _until in expired_stock(in_house_materials())] == [MASSA]
    Material.objects.create(sku=MASSA, name="Massa comprada", unit="g")
    assert MASSA not in in_house_materials(), "ficha desligada e cadastro de compra: hoje se compra"
    assert _lista(client)[MASSA]["category"] == "Insumos"
    Recipe.objects.filter(output_sku=MASSA).update(is_active=True)
    assert _lista(client)[MASSA]["category"] == "Feito na casa", "a ficha ativa manda"
