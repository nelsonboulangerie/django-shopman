"""#5845: a falta da contagem sai primeiro do que venceu, depois na ordem da baixa normal, e a resposta diz de onde."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.auth.models import User
from django.urls import reverse
from django.utils import timezone
from shopman.buyman.models import Material
from shopman.stockman import Move, stock
from shopman.stockman.models import Batch, Hold, Position, Quant
from shopman.stockman.models.enums import HoldStatus

pytestmark = pytest.mark.django_db

LEITE = "LEITE-INTEGRAL"


@pytest.fixture
def lote(client):
    """Cria, na ordem das chamadas, um saldo do leite; ``vence_em`` em dias a partir de hoje, ``None`` sem lote."""
    client.force_login(User.objects.create_superuser("dono-da-contagem", password="pw"))
    Material.objects.create(sku=LEITE, name="Leite integral", unit="g")
    deposito = Position.objects.create(ref="deposito", name="Depósito", is_saleable=False, is_default=True)

    def cria(ref: str, qty: int, vence_em: int | None, position=deposito) -> Quant:
        if vence_em is not None:
            Batch.objects.create(ref=ref, sku=LEITE, expiry_date=_dia(vence_em))
        return stock.receive(Decimal(qty), LEITE, position=position, batch=ref, reason="Compra", kind=Move.Kind.BUY)

    return cria


def _dia(dias: int):
    return timezone.localdate() + timedelta(days=dias)


def _conta(client, qty: int, status: int = 200) -> dict:
    response = client.post(
        reverse("api-backstage-purchase-count-confirm"),
        data={"counts": [{"materialSku": LEITE, "countedQty": str(qty), "reason": "Contei a prateleira"}]},
        content_type="application/json",
    )
    assert response.status_code == status, response.content
    return response.json()


def _saldos() -> dict[str, int]:
    return {quant.batch: int(quant.quantity) for quant in Quant.objects.filter(sku=LEITE)}


def _reserva(quant: Quant, qty: int) -> Hold:
    return Hold.objects.create(
        sku=LEITE, quant=quant, quantity=Decimal(qty), target_date=timezone.localdate(), status=HoldStatus.CONFIRMED,
        metadata={"reference": "order:WEB-7"},
    )


@pytest.mark.parametrize(
    ("entradas", "contado", "ficou"),
    [
        pytest.param([("BOM", 600, 10), ("VELHO", 400, -5)], 600, {"BOM": 600, "VELHO": 0}, id="vencido-entrou-depois"),
        pytest.param([("VELHO", 400, -5), ("BOM", 600, 10)], 600, {"BOM": 600, "VELHO": 0}, id="vencido-entrou-antes"),
        pytest.param([("VELHO", 400, -5)], 100, {"VELHO": 100}, id="so-vencido"),
        pytest.param(
            [("BOM", 600, 10), ("V1", 100, -2), ("V2", 300, -9)], 650, {"BOM": 600, "V1": 50, "V2": 0}, id="dois-vencidos"
        ),
        pytest.param(
            [("LONGE", 500, 30), ("PERTO", 500, 0), ("VELHO", 400, -1)],
            700,
            {"LONGE": 500, "PERTO": 200, "VELHO": 0},
            id="falta-maior-que-o-vencido",
        ),
        pytest.param([("", 300, None), ("BOM", 500, 10)], 600, {"": 300, "BOM": 300}, id="sem-validade-sai-por-ultimo"),
        pytest.param([("A", 300, None), ("B", 500, None)], 400, {"A": 0, "B": 400}, id="nenhum-com-validade"),
        pytest.param([("BOM", 600, 10), ("VELHO", 400, -5)], 0, {"BOM": 0, "VELHO": 0}, id="contagem-zero"),
    ],
)
def test_a_falta_sai_do_vencido_e_depois_na_ordem_da_baixa(client, lote, entradas, contado, ficou):
    for entrada in entradas:
        lote(*entrada)

    _conta(client, contado)

    assert _saldos() == ficou


def test_o_vencido_da_vitrine_sai_antes_do_que_vale_no_deposito(client, lote):
    lote("BOM", 600, 10)
    lote("VELHO", 400, -5, Position.objects.create(ref="vitrine", name="Vitrine", is_saleable=True))

    _conta(client, 600)

    assert _saldos() == {"BOM": 600, "VELHO": 0}


def test_saldo_sem_lote_que_passou_da_validade_do_cadastro_sai_antes_do_que_vale(client, lote):
    velho = lote("", 400, None)
    lote("BOM", 600, 10)
    Material.objects.filter(sku=LEITE).update(shelf_life_days=10)
    Quant.objects.filter(pk=velho.pk).update(created_at=timezone.now() - timedelta(days=30))

    _conta(client, 600)

    assert _saldos() == {"": 0, "BOM": 600}


def test_a_resposta_e_o_livro_dizem_de_qual_saldo_saiu_e_quanto(client, lote):
    lote("BOM", 6000, 10)
    lote("VELHO", 1500, -5)

    body = _conta(client, 5500)

    assert body.get("taken") == [
        f"Leite integral: 1.500\u00a0g do lote vencido em {_dia(-5):%d/%m/%Y} (Depósito); "
        f"500\u00a0g do lote que vence em {_dia(10):%d/%m/%Y} (Depósito)"
    ]
    moves = Move.objects.filter(quant__sku=LEITE, kind=Move.Kind.ADJUST).select_related("user")
    assert [(move.quant.batch, move.delta) for move in moves] == [("VELHO", -1500), ("BOM", -500)]
    assert {(move.user.username, move.reason) for move in moves} == {("dono-da-contagem", "Ajuste: Contei a prateleira")}


def test_repetir_a_mesma_contagem_nao_baixa_de_novo(client, lote):
    lote("BOM", 600, 10)
    lote("VELHO", 400, -5)
    _conta(client, 600)
    antes = Move.objects.count()

    body = _conta(client, 600)

    assert (Move.objects.count(), body.get("taken")) == (antes, [])


def test_a_falta_passa_por_cima_do_reservado_e_sai_do_livre(client, lote):
    _reserva(lote("PERTO", 500, 2), 450)
    lote("LONGE", 500, 30)

    _conta(client, 700)

    assert _saldos() == {"PERTO": 450, "LONGE": 250}


def test_a_falta_que_cabe_no_vencido_livre_sai_dele_e_a_tela_diz_o_vencido_que_segue_reservado(client, lote):
    _reserva(lote("VELHO", 500, -5), 100)
    lote("BOM", 100, 10)

    body = _conta(client, 200)

    assert _saldos() == {"VELHO": 100, "BOM": 100}
    moves = Move.objects.filter(quant__sku=LEITE, kind=Move.Kind.ADJUST)
    assert [(move.quant.batch, move.delta) for move in moves] == [("VELHO", -400)]
    assert Hold.objects.active().get().quantity == 100
    assert body["hasExpired"] is True
    assert (
        f"Leite integral, 100\u00a0g, vencido desde {_dia(-5):%d/%m/%Y} (100\u00a0g em reserva para o pedido WEB-7: "
        "só sai depois de concluir ou cancelar a reserva)"
    ) in body["message"]


@pytest.mark.parametrize("vence_em", [10, -5])
def test_o_que_so_sairia_do_reservado_nao_baixa_e_a_mensagem_da_a_saida(client, lote, vence_em):
    lote("OUTRO", 100, 30)
    reserva = _reserva(lote("RESERVADO", 400, vence_em), 400)
    contado = 100 if vence_em < 0 else 300

    body = _conta(client, contado, status=400)

    assert _saldos() == {"OUTRO": 100, "RESERVADO": 400}, "nada baixa pela metade"
    assert "400\u00a0g em reserva para o pedido WEB-7" in body["detail"]
    assert "conclua ou cancele" in body["detail"]

    stock.release(reserva.hold_id)
    _conta(client, contado)
    assert sum(_saldos().values()) == contado
