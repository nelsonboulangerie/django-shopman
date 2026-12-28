"""Quem fecha o dia dá baixa no insumo da casa vencido, e só no vencido (#5904)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.utils import timezone
from shopman.stockman.models import Batch, Hold, HoldStatus, Move, Quant

from shopman.backstage.models import DayClosing
from shopman.backstage.projections.bi_production import build_bi_production

from .test_massa_que_vence_vira_perda import _vencer, pessoa  # noqa: F401
from .test_massa_vai_para_o_estoque import MASSA, PAO, _fazer, casa  # noqa: F401

pytestmark = pytest.mark.django_db

FECHAMENTO = "/api/v1/backstage/closing/"


@pytest.fixture
def gerente(client):
    call_command("setup_groups")
    user = User.objects.create_user("gil", password="pw", first_name="Gil", is_staff=True)
    user.groups.add(Group.objects.get(name="Gerente"))
    client.force_login(user)
    return user


def _tela(client) -> dict:
    return client.get(FECHAMENTO).json()["closing"]


def _desfecho(client) -> str:
    return _tela(client)["expired_materials"][0]["outcome"].replace("\xa0", " ")


def _fechar(client, **vencido) -> dict:
    corpo = {"closing_date": timezone.localdate().isoformat(), "quantities": {PAO: "10"}, "expired_materials": vencido}
    resposta = client.post(FECHAMENTO, corpo, content_type="application/json")
    assert resposta.status_code == 200, resposta.content
    registro = DayClosing.objects.get().data
    assert "expired_materials" in registro, "o fechamento guarda o que foi dito do vencido"
    return registro


def _saldo() -> Decimal:
    return sum((quant.quantity for quant in Quant.objects.filter(sku=MASSA)), Decimal("0"))


def test_o_gerente_confirma_o_vencido_e_ele_sai_como_perda_uma_vez(client, pessoa, gerente, casa):  # noqa: F811
    velha = _fazer(casa, MASSA, 1000)
    lote = _vencer().batch
    _fazer(casa, MASSA, 7000)
    _fazer(casa, PAO, 10)
    call_command("sweep_unrealized_production")

    tela = _tela(client)
    assert [item["sku"] for item in tela["items"]] == [PAO], "a vitrine continua só com o que se vende"
    assert tela.get("expired_materials") == [{"sku": MASSA, "name": "Massa Campagne", "unit": "g", "outcome": ""}], (
        "o vencido aparece, sem saldo nem custo"
    )
    antes = _saldo()
    registro = _fechar(client, **{MASSA: "5000"})

    [baixa] = Move.objects.filter(quant__sku=MASSA, metadata__source="in_house_count")
    assert (baixa.delta, baixa.kind, baixa.quant.batch, baixa.user) == (-1000, Move.Kind.WASTE, lote, gerente)
    assert (baixa.metadata["work_order_ref"], baixa.metadata["cost_q"]) == (velha.ref, 600)
    assert _saldo() == antes - 1000, "a massa na validade não sai, nem com número a mais"
    assert Quant.objects.get(sku=MASSA, _quantity__gt=0).batch != lote
    [linha] = registro["expired_materials"]
    assert (linha["qty_reported"], linha["qty_before"], linha["qty_expired"], linha["qty_remaining"]) == (5000, 1000, 1000, 0)
    assert [row["sku"] for row in registro["items"]] == [PAO], "grama não entra na conta de peças"
    assert _desfecho(client) == "Baixou 1 kg."

    [perda] = build_bi_production().stock_losses
    assert (perda.kind_label, perda.cause, perda.who, perda.cost_q) == (
        "Venceu", "Baixado no fechamento do dia", "Gil", 600,
    )


def test_a_massa_que_ainda_vale_hoje_nao_aparece(client, gerente, casa):  # noqa: F811
    _fazer(casa, MASSA, 1000)
    Batch.objects.filter(sku=MASSA).update(expiry_date=timezone.localdate())
    assert _tela(client).get("expired_materials") == []


@pytest.mark.parametrize("vencido", [{MASSA: "0"}, {}])
def test_zero_ou_sem_resposta_fecha_o_dia_e_o_saldo_fica_dito(client, gerente, casa, vencido):  # noqa: F811
    _fazer(casa, MASSA, 1000)
    _vencer()
    antes = _saldo()
    [linha] = _fechar(client, **vencido)["expired_materials"]
    assert _saldo() == antes, "nada sai pelo saldo do sistema"
    assert linha["qty_reported"] == (0 if vencido else None) and linha["qty_remaining"] == int(antes)
    assert _desfecho(client).startswith("Nada baixado. Ficou no estoque ")


def test_o_reservado_nao_sai_nem_trava_o_dia(client, gerente, casa):  # noqa: F811
    _fazer(casa, MASSA, 1000)
    quant = _vencer()
    Hold.objects.create(
        sku=MASSA, quant=quant, quantity=Decimal("300"), target_date=timezone.localdate(),
        status=HoldStatus.CONFIRMED, expires_at=timezone.now() + timedelta(hours=1),
    )
    [linha] = _fechar(client, **{MASSA: "1000"})["expired_materials"]
    assert (linha["qty_expired"], linha["qty_remaining"], linha["reserved"]) == (700, 300, [{"order_ref": "", "qty": 300}])
    assert _desfecho(client) == "Baixou 700 g. Ficou no estoque 300 g, com 300 g em reserva."
