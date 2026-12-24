"""#5843: a contagem não põe a sobra em lote vencido, e diz o saldo que ficou vencido."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.auth.models import User
from django.urls import reverse
from django.utils import timezone
from shopman.buyman.models import Material, Supplier
from shopman.craftsman.contrib.stockman.handlers import consumable_quants
from shopman.offerman.models import Product
from shopman.stockman import Move, stock
from shopman.stockman.models import Batch, Position, Quant

from shopman.shop.services import made_to_order

pytestmark = pytest.mark.django_db

LEITE = "LEITE-INTEGRAL"


@pytest.fixture
def deposito(client):
    client.force_login(User.objects.create_superuser("dono-da-contagem", password="pw"))
    Material.objects.create(sku=LEITE, name="Leite integral", unit="g", shelf_life_days=10)
    Position.objects.create(ref="vitrine", name="Vitrine", is_saleable=True)
    return Position.objects.create(ref="deposito", name="Depósito", is_saleable=False, is_default=True)


def _lote(ref: str, qty: str, vence_em: int, position, sku: str = LEITE) -> Quant:
    """Um lote que vence daqui a ``vence_em`` dias (negativo: já venceu)."""
    Batch.objects.create(ref=ref, sku=sku, expiry_date=timezone.localdate() + timedelta(days=vence_em))
    return stock.receive(Decimal(qty), sku, position=position, batch=ref, reason="Compra", kind=Move.Kind.BUY)


def _conta(client, qty: str, sku: str = LEITE) -> dict:
    response = client.post(
        reverse("api-backstage-purchase-count-confirm"),
        data={"counts": [{"materialSku": sku, "countedQty": qty, "reason": "Contei a prateleira"}]},
        content_type="application/json",
    )
    assert response.status_code == 200, response.content
    return response.json()


def _tiravel(sku: str = LEITE) -> tuple[Decimal, Decimal]:
    """O que a venda do feito na hora e a fornada conseguem tirar do insumo."""
    return tuple(
        sum((quant.quantity for quant in read(sku)), Decimal("0"))
        for read in (made_to_order._consumable_quants, consumable_quants)
    )


def test_sobra_com_todos_os_lotes_vencidos_fica_disponivel_para_a_venda(client, deposito):
    vencido = _lote("LEITE-VELHO", "400", -5, deposito)

    _conta(client, "1000")

    vencido.refresh_from_db()
    assert vencido.quantity == Decimal("400"), "a sobra não entra no lote vencido"
    assert _tiravel() == (Decimal("600"), Decimal("600"))
    assert Move.objects.filter(quant__sku=LEITE).latest("pk").kind == Move.Kind.ADJUST


def test_sobra_entra_no_lote_que_vale_mesmo_quando_o_vencido_chegou_depois(client, deposito):
    vale = _lote("LEITE-BOM", "300", 0, deposito)  # vence hoje: hoje ainda vale
    _lote("LEITE-VELHO", "400", -1, deposito)

    _conta(client, "1000")

    vale.refresh_from_db()
    assert vale.quantity == Decimal("600")
    assert Quant.objects.filter(sku=LEITE).count() == 2


@pytest.mark.parametrize("lote", ["", "LEITE-DATA-LONGA"])
def test_sobra_nao_entra_em_saldo_que_passou_da_validade_do_cadastro(client, deposito, lote):
    Batch.objects.create(ref="LEITE-DATA-LONGA", sku=LEITE, expiry_date=timezone.localdate() + timedelta(days=90))
    velho = Quant.objects.create(sku=LEITE, position=deposito, batch=lote)
    stock.adjust(velho, Decimal("400"), "saldo antigo, de antes do lote")
    Quant.objects.filter(pk=velho.pk).update(created_at=timezone.now() - timedelta(days=30))

    _conta(client, "1000")

    velho.refresh_from_db()
    assert velho.quantity == Decimal("400")


def test_sobra_da_revenda_com_lote_vencido_volta_a_loja(client, deposito):
    from shopman.stockman.services.availability import availability_for_sku

    Material.objects.create(sku="GELEIA", name="Geleia", unit="un")
    Product.objects.create(sku="GELEIA", name="Geleia", unit="un", base_price_q=4200)
    _lote("GELEIA-VELHA", "2", -3, Position.objects.get(ref="vitrine"), sku="GELEIA")

    body = _conta(client, "5", sku="GELEIA")

    assert availability_for_sku("GELEIA")["total_available"] == Decimal("3")
    assert "Geleia, 2\u00a0un, vencido desde" in body["message"], "o vencido da vitrine também se diz"


@pytest.mark.parametrize(
    ("contado", "ficou", "dias", "ajuste"),
    [("10000", "10.000", 30, "1 ajuste"), ("25218,5", "25.218,5", 40, "sem divergência")],  # o de 40 dias sai antes
)
def test_a_resposta_diz_o_saldo_que_ficou_em_lote_vencido(client, deposito, contado, ficou, dias, ajuste):
    _lote("LEITE-A", "20000", -30, deposito)
    _lote("LEITE-B", "5218.5", -40, deposito)
    desde = timezone.localdate() - timedelta(days=dias)

    body = _conta(client, contado)

    assert ajuste in body["message"]
    assert "a venda e a produção não usam: Leite integral, " in body["message"]
    assert f"{ficou}\u00a0g, vencido desde {desde:%d/%m/%Y}" in body["message"]
    assert body["hasExpired"] is True


def test_sem_lote_vencido_a_resposta_segue_como_era(client, deposito):
    _lote("LEITE-BOM", "300", 0, deposito)
    Material.objects.create(sku="OVOS", name="Ovos", unit="un")
    _lote("OVOS-VELHO", "30", -9, deposito, sku="OVOS")  # vencido, mas não foi contado

    body = _conta(client, "200")

    assert body["message"] == "Contagem registrada: 1 ajuste lançado no estoque."
    assert not body.get("hasExpired")


def test_jogou_fora_e_contou_de_novo_o_vencido_sai(client, deposito):
    _lote("LEITE-VELHO", "400", -5, deposito)
    assert "Se jogou fora, conte de novo só o que está na validade." in _conta(client, "1000")["message"]

    assert "vencido" not in _conta(client, "600")["message"]
    assert _tiravel() == (Decimal("600"), Decimal("600"))


def test_lancou_a_compra_em_uso_e_contou_de_novo_o_vencido_sai(client, deposito):
    _lote("LEITE-VELHO", "25000", -5, deposito)
    Supplier.objects.create(ref="laticinio", name="Laticínio")
    assert "lance a compra em Receber e conte de novo" in _conta(client, "10000")["message"]

    linha = {"id": "l1", "materialSku": LEITE, "purchaseQty": "10000", "costInput": "", "checked": True,
             "expiryDate": (timezone.localdate() + timedelta(days=8)).isoformat()}
    entrada = client.post(
        reverse("api-backstage-purchase-confirm-receipt"),
        data={"mode": "manual", "supplierRef": "laticinio", "note": "sem nota", "lines": [linha]},
        content_type="application/json",
    )
    assert entrada.status_code == 200, entrada.content

    assert "vencido" not in _conta(client, "10000")["message"]
    assert _tiravel() == (Decimal("10000"), Decimal("10000"))
