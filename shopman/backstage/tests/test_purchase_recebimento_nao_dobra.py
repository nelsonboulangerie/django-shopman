"""Compras: o recebimento não entra em dobro depois da limpeza de chaves (DEV-2026-1282).

A trava na ``IdempotencyKey`` some no ``cleanup_idempotency_keys``; a guarda lê o ``Move`` BUY.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.auth.models import User
from django.core.management import call_command
from django.utils import timezone
from shopman.buyman.models import Material, MaterialConversion, Supplier
from shopman.orderman.models import IdempotencyKey
from shopman.stockman.models import Move, Position, Quant
from shopman.stockman.models.enums import PositionKind

from shopman.backstage.services import purchase as purchase_service

CHAVE_VALIDA = "41260812345678000190550010000012341000123459"  # emitente = o CNPJ do fornecedor
COM_ESPACOS = " ".join(CHAVE_VALIDA[i : i + 4] for i in range(0, 44, 4))


@pytest.fixture
def operador(db):
    return User.objects.create_user("compras-op", password="pw", is_staff=True)


@pytest.fixture
def cenario(db):
    material = Material.objects.create(sku="FAR-T65", name="Farinha T65", unit="kg")
    fornecedor = Supplier.objects.create(ref="moinho-sp", name="Moinho São Paulo", document="12.345.678/0001-90")
    conversao = MaterialConversion.objects.create(
        material=material, supplier=fornecedor, label="saco 25 kg", to_base_factor=Decimal("25")
    )
    Position.objects.get_or_create(
        ref="estoque", defaults={"name": "Estoque", "kind": PositionKind.PHYSICAL, "is_saleable": False}
    )
    return material, fornecedor, conversao


def _payload(cenario, *, mode="invoice", note="", chave=None):
    material, fornecedor, conversao = cenario
    return {
        "mode": mode,
        "supplierRef": fornecedor.ref,
        "invoiceAccessKey": chave if chave is not None else (CHAVE_VALIDA if mode == "invoice" else ""),
        "note": note,
        "lines": [
            {
                "id": "l1",
                "materialSku": material.sku,
                "conversionId": str(conversao.pk),
                "purchaseQty": 2,
                "costInput": "360,00",
                "checked": True,
                "costConfirmed": True,
            }
        ],
    }


def _limpeza_do_dia_seguinte():
    """O cron diário roda depois que a trava passou das 24 horas dela."""
    ontem = timezone.now() - timedelta(hours=25)
    IdempotencyKey.objects.filter(scope=purchase_service.RECEIPT_IDEMPOTENCY_SCOPE).update(
        created_at=ontem, expires_at=ontem + timedelta(minutes=1)
    )
    call_command("cleanup_idempotency_keys")
    assert not IdempotencyKey.objects.filter(scope=purchase_service.RECEIPT_IDEMPOTENCY_SCOPE).exists()


def _tenta(payload, operador):
    """Confirma e devolve a recusa, ou None: o aceite falha por assertion, nunca por exceção."""
    try:
        purchase_service.confirm_receipt(payload, user=operador)
    except purchase_service.PurchaseError as recusa:
        return recusa
    return None


def _entradas(material) -> int:
    return Move.objects.filter(quant__sku=material.sku, kind=Move.Kind.BUY).count()


@pytest.mark.django_db
@pytest.mark.parametrize(("mode", "note"), [("invoice", ""), ("manual", "entrega da manhã")])
def test_a_mesma_entrada_nao_dobra_depois_da_limpeza_de_chaves(cenario, operador, mode, note):
    material, _f, _c = cenario
    purchase_service.confirm_receipt(_payload(cenario, mode=mode, note=note), user=operador)
    saldo = Quant.objects.get(sku=material.sku).quantity

    _limpeza_do_dia_seguinte()

    recusa = _tenta(_payload(cenario, mode=mode, note=note), operador)

    assert Quant.objects.get(sku=material.sku).quantity == saldo, "o estoque dobrou depois da limpeza"
    assert _entradas(material) == 1
    assert recusa is not None and recusa.code == "receipt_already_received"
    # A recusa diz o que aconteceu: quando e por quem a primeira entrada foi feita.
    assert "já entrou" in str(recusa)
    assert "compras-op" in str(recusa)


@pytest.mark.django_db
def test_a_entrada_gravada_por_um_processo_que_caiu_antes_do_recibo_nao_dobra(cenario, operador):
    """O processo caiu depois de gravar e antes de fechar a trava; passado o prazo, retoma."""
    material, _f, _c = cenario
    purchase_service.confirm_receipt(_payload(cenario), user=operador)
    IdempotencyKey.objects.filter(scope=purchase_service.RECEIPT_IDEMPOTENCY_SCOPE).update(
        status="in_progress", response_body=None, expires_at=timezone.now() - timedelta(minutes=1)
    )

    recusa = _tenta(_payload(cenario), operador)

    assert _entradas(material) == 1, "a retomada gravou a entrada outra vez"
    assert recusa is not None and recusa.code == "receipt_already_received"


@pytest.mark.django_db
@pytest.mark.parametrize("chave", ["", CHAVE_VALIDA])
def test_entrada_sem_nota_igual_na_semana_seguinte_entra(cenario, operador, monkeypatch, chave):
    """A entrada sem nota tem identidade do dia; a chave que sobrou na tela não conta."""
    material, _f, _c = cenario
    agora = timezone.now()
    monkeypatch.setattr(timezone, "now", lambda: agora - timedelta(days=7))
    purchase_service.confirm_receipt(_payload(cenario, mode="manual", chave=chave), user=operador)
    monkeypatch.undo()

    recusa = _tenta(_payload(cenario, mode="manual", chave=chave), operador)

    assert recusa is None, f"a entrada da semana seguinte foi recusada: {recusa}"
    assert _entradas(material) == 2


@pytest.mark.django_db
def test_a_mesma_nota_digitada_com_espacos_nao_entra_de_novo(cenario, operador):
    material, _f, _c = cenario
    purchase_service.confirm_receipt(_payload(cenario, chave=COM_ESPACOS), user=operador)

    recusa = _tenta(_payload(cenario), operador)

    assert _entradas(material) == 1, "a mesma NF entrou duas vezes"
    assert recusa is not None and recusa.code == "receipt_already_received"


@pytest.mark.django_db
def test_entrada_de_antes_com_a_chave_como_chegou_tambem_responde(cenario, operador):
    """A entrada gravada antes desta chave guardava a NF como chegou, com espaços."""
    from shopman.stockman import stock

    material, _f, _c = cenario
    stock.receive(
        Decimal("50"),
        material.sku,
        position=Position.objects.get(ref="estoque"),
        user=operador,
        kind=Move.Kind.BUY,
        purchase_invoice_access_key=COM_ESPACOS,
    )

    recusa = _tenta(_payload(cenario), operador)

    assert _entradas(material) == 1, "a mesma NF gravada antes entrou de novo"
    assert recusa is not None and recusa.code == "receipt_already_received"
