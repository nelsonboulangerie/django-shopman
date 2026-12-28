"""#5845: a falta da contagem sai primeiro do que venceu, depois na ordem da baixa normal, e a resposta diz de onde."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from itertools import product

import pytest
from django.contrib.auth.models import User
from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from shopman.buyman.models import Material
from shopman.stockman import Move, stock
from shopman.stockman.models import Batch, Hold, Position, Quant
from shopman.stockman.models.enums import HoldStatus

from shopman.backstage.services.purchase import PurchaseError
from shopman.backstage.services.purchase_count import submit_count

pytestmark = pytest.mark.django_db

LEITE = "LEITE-INTEGRAL"


@pytest.fixture
def lote(client):
    """Cria um saldo do leite que vence em ``vence_em`` dias: pela data do lote ou, sem lote, pela idade no cadastro."""
    client.force_login(User.objects.create_superuser("dono-da-contagem", password="pw"))
    Material.objects.create(sku=LEITE, name="Leite integral", unit="g", shelf_life_days=10)
    deposito = Position.objects.create(ref="deposito", name="Depósito", is_saleable=False, is_default=True)

    def cria(ref: str, qty: int, vence_em: int, position=deposito, com_lote=True) -> Quant:
        if com_lote:
            Batch.objects.create(ref=ref, sku=LEITE, expiry_date=_dia(vence_em))
        quant = stock.receive(Decimal(qty), LEITE, position=position, batch=ref, reason="Compra", kind=Move.Kind.BUY)
        if not com_lote:
            Quant.objects.filter(pk=quant.pk).update(created_at=timezone.now() + timedelta(days=vence_em - 10))
        return quant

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


@pytest.mark.parametrize("fatia", range(4))
def test_toda_combinacao_de_saldo_reserva_e_falta_segue_a_regra(lote, fatia):
    """Até 3 saldos de 2 g, vencidos ou bons, com lote ou sem, reserva de 0 a 2, e toda falta possível.

    A posição na lista é a ordem de saída: vencido com lote, vencido sem lote, bom com lote, bom sem lote.
    Em quatro fatias que correm ao mesmo tempo: num teste só eram 122 s de um processo (#6035).
    """
    saldos = list(product((True, False), (True, False), (0, 1, 2)))
    listas = [lista for n in (1, 2, 3) for lista in product(saldos, repeat=n)]
    listas = [lista for lista in listas if list(lista) == sorted(lista, key=lambda saldo: saldo[:2], reverse=True)]
    for lista in sorted(listas, key=lambda lista: sum(reserva for *_, reserva in lista))[fatia::4]:
        with transaction.atomic():
            # Com lote, o que sai primeiro é criado por último: quem manda é a data, não a ordem de entrada.
            for i in sorted(range(len(lista)), key=lambda i: -i if lista[i][1] else i):
                vencido, com_lote, reserva = lista[i]
                quant = lote(str(i), 2, i - 5 if vencido else 10 + i * com_lote, com_lote=com_lote)
                if reserva:
                    _reserva(quant, reserva)
            for falta in range(2 * len(lista) + 1):
                with transaction.atomic():
                    _confere(lista, falta)
                    transaction.set_rollback(True)
            transaction.set_rollback(True)


def _confere(lista, falta: int) -> None:
    caso = f"saldos (vencido, com lote, reserva) {lista}, falta {falta}"
    vencidos = sum(vencido for vencido, *_ in lista)
    preso = any(reserva for *_, reserva in lista[:vencidos])
    livre = [2 - reserva for *_, reserva in lista]
    recusa = falta > sum(livre[:vencidos] if preso else livre)
    ficou, resta = [2] * len(lista), 0 if recusa else falta
    for i, qty in enumerate(livre):
        ficou[i] -= min(qty, resta)
        resta -= min(qty, resta)

    conta = {"materialSku": LEITE, "countedQty": str(2 * len(lista) - falta), "reason": "Contei"}
    try:
        _, texto, avisou, *_ = submit_count({"counts": [conta]}, user=User.objects.get())
    except PurchaseError as exc:
        texto, avisou = str(exc), None

    saldos = [_saldos()[str(i)] for i in range(len(lista))]
    assert saldos == ficou, caso
    baixas = Move.objects.filter(kind=Move.Kind.ADJUST).order_by("quant__batch")
    assert [int(baixa.delta) for baixa in baixas] == [qty - 2 for qty in ficou if qty < 2], caso
    assert all(qty >= reserva for qty, (*_, reserva) in zip(saldos, lista, strict=True)), caso
    assert not any(saldos[:vencidos]) or set(saldos[vencidos:]) <= {2}, caso
    if recusa:
        assert avisou is None and "em reserva para o pedido WEB-7" in texto and "conclua ou cancele" in texto, caso
    else:
        assert sum(saldos) == 2 * len(lista) - falta, caso
        assert (avisou, "em reserva para o pedido WEB-7" in texto) == (any(ficou[:vencidos]), preso), caso


def test_a_resposta_e_o_livro_dizem_de_onde_saiu_e_repetir_nao_baixa_de_novo(client, lote):
    lote("BOM", 6000, 10)
    lote("VELHO", 1500, -5, Position.objects.create(ref="vitrine", name="Vitrine", is_saleable=True))

    body = _conta(client, 5500)

    assert body.get("taken") == [
        f"Leite integral: 1.500\u00a0g do lote vencido em {_dia(-5):%d/%m/%Y} (Vitrine); "
        f"500\u00a0g do lote que vence em {_dia(10):%d/%m/%Y} (Depósito)"
    ]
    moves = Move.objects.filter(quant__sku=LEITE, kind=Move.Kind.ADJUST).select_related("user")
    assert [(move.quant.batch, move.delta) for move in moves] == [("VELHO", -1500), ("BOM", -500)]
    assert {(move.user.username, move.reason) for move in moves} == {("dono-da-contagem", "Ajuste: Contei a prateleira")}
    assert (_conta(client, 5500)["taken"], moves.count()) == ([], 2)


def test_a_falta_que_cabe_no_vencido_livre_sai_dele_e_a_tela_diz_o_vencido_que_segue_reservado(client, lote):
    _reserva(lote("VELHO", 500, -5), 100)
    lote("BOM", 100, 10)

    body = _conta(client, 200)

    assert _saldos() == {"VELHO": 100, "BOM": 100}
    assert Move.objects.get(kind=Move.Kind.ADJUST).delta == -400
    assert body["hasExpired"] is True
    assert (
        f"Leite integral, 100\u00a0g, vencido desde {_dia(-5):%d/%m/%Y} (100\u00a0g em reserva para o pedido WEB-7: "
        "só sai depois de concluir ou cancelar a reserva)"
    ) in body["message"]


def test_o_vencido_reservado_nao_esconde_o_vencido_livre_que_vem_depois(client, lote):
    _reserva(lote("VELHO1", 100, -5), 100)
    lote("VELHO2", 300, -2)
    lote("BOM", 100, 10)

    _conta(client, 300)

    assert _saldos() == {"VELHO1": 100, "VELHO2": 100, "BOM": 100}


def test_o_vencido_pela_validade_do_cadastro_que_segue_reservado_aparece_no_aviso(client, lote):
    _reserva(lote("", 500, -20, com_lote=False), 100)
    lote("BOM", 100, 10)

    body = _conta(client, 200)

    assert body["hasExpired"] is True
    assert f"100\u00a0g, vencido desde {_dia(-20):%d/%m/%Y} (100\u00a0g em reserva para o pedido WEB-7" in body["message"]
    assert body["taken"] == [f"Leite integral: 400\u00a0g vencido em {_dia(-20):%d/%m/%Y} (Depósito)"]
