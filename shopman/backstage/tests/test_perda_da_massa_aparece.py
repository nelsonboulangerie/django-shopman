"""A perda da massa aparece no B.I. da Produção uma vez, e o vencido parado avisa (#5904, parte 2)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.utils import timezone
from shopman.craftsman.models import Recipe
from shopman.stockman import stock
from shopman.stockman.models import Batch, Position

from shopman.backstage.models import OperatorAlert
from shopman.backstage.projections.bi_production import build_bi_production

from .test_massa_que_vence_vira_perda import _conta, _envelhecer, _vencer, pessoa  # noqa: F401
from .test_massa_vai_para_o_estoque import MASSA, PAO, _fazer, casa  # noqa: F401

pytestmark = pytest.mark.django_db


def _varrer(*args):
    call_command("sweep_unrealized_production", *args)


def _abertos():
    return list(OperatorAlert.objects.filter(type="in_house_stock_expired", resolved_at__isnull=True))


def _parado(numero: int) -> None:
    """Um creme de 2 dias, 50 g sem lote no depósito há 9 dias."""
    sku = f"CREME-{numero:02d}"
    Recipe.objects.create(
        ref=sku.lower(), name=f"Creme {numero:02d}", output_sku=sku, batch_size=Decimal("1"),
        meta={"output_unit": "g", "shelf_life_days": 2},
    )
    deposito = Position.objects.get(ref="deposito")
    _envelhecer(stock.receive(quantity=Decimal("50"), sku=sku, position=deposito, reason="seed"), 9)


def test_o_quadro_separa_o_que_venceu_da_diferenca_e_da_sobra(client, pessoa, casa):  # noqa: F811
    velho = _fazer(casa, MASSA, 1000)
    lote = _vencer().batch
    _fazer(casa, MASSA, 7000)
    _fazer(casa, PAO, 10)
    antes = build_bi_production()
    assert getattr(antes, "stock_losses", None) == (), "sem contagem, o quadro existe e está vazio"
    assert _conta(client, "1800").status_code == 200
    assert _conta(client, "1900", motivo="achei mais").status_code == 200

    bi = build_bi_production()
    linhas = {row.kind: row for row in bi.stock_losses}
    assert len(bi.stock_losses) == 3
    venceu = linhas["expired"]
    assert (venceu.kind_label, venceu.cause, venceu.who, venceu.lot) == ("Venceu", "azedou", "Ana", lote)
    assert (venceu.name, venceu.cost_q) == ("Massa Campagne", 600)
    assert (linhas["difference"].kind_label, linhas["difference"].cost_q) == ("Diferença de contagem", 120)
    assert (linhas["surplus"].kind_label, linhas["surplus"].cost_q) == ("Sobra de contagem", None)
    assert {k: v.quantity_display.replace("\xa0", " ") for k, v in linhas.items()} == {
        "expired": "1 kg", "difference": "200 g", "surplus": "100 g",
    }, "nunca negativa"

    assert [day.loss for day in bi.days] == [day.loss for day in antes.days], "a perda do dia é da fornada, em peça"
    [massa] = [row for row in bi.batch_margins if row.ref == velho.ref]
    assert (massa.recipe, massa.total_q, massa.margin_q) == ("Massa Campagne", 600, None), "a linha e o custo ficam"
    assert massa.lot_status == "material"


def test_a_massa_que_ja_acabou_nao_mostra_margem_negativa(pessoa, casa):  # noqa: F811
    massa = _fazer(casa, MASSA, 5000)
    pao = _fazer(casa, PAO, 10)
    linhas = {row.ref: row for row in build_bi_production().batch_margins}
    assert (linhas[massa.ref].margin_q, linhas[massa.ref].total_q) == (None, 3000)
    assert linhas[pao.ref].lot_status != "material", "o pão continua como antes"


def test_um_aviso_so_para_a_casa_e_ele_volta_quando_vence_outro(client, pessoa, casa):  # noqa: F811
    for numero in range(15):
        _parado(numero)
    _varrer("--dry-run")
    assert not _abertos(), "a prévia não grava"
    _varrer()
    assert len(_abertos()) == 1, "o vencido parado aparece para alguém, num aviso só"
    [aviso] = _abertos()
    assert "Creme 00, 50 g" in aviso.message and "e mais 10" in aviso.message
    OperatorAlert.objects.filter(pk=aviso.pk).update(acknowledged=True)
    for _ in range(3):
        _varrer()
    [mesmo] = _abertos()
    assert (mesmo.pk, mesmo.rev, mesmo.acknowledged) == (aviso.pk, aviso.rev, True), "sem novidade, não repete"

    _parado(15)
    _varrer()
    [volta] = _abertos()
    assert volta.pk == aviso.pk and not volta.acknowledged and "e mais 11" in volta.message

    assert _conta(client, "0", sku="CREME-00").status_code == 200
    [menos] = _abertos()
    assert "Creme 00," not in menos.message and "e mais 10" in menos.message


def test_outro_lote_do_mesmo_dia_volta_e_cada_dia_tem_a_sua_quantia(pessoa, casa):  # noqa: F811
    hoje, deposito = timezone.localdate(), Position.objects.get(ref="deposito")

    def vencido(lote, dias, quantia):
        Batch.objects.create(ref=lote, sku=MASSA, expiry_date=hoje - timedelta(days=dias))
        stock.receive(quantity=Decimal(quantia), sku=MASSA, position=deposito, batch=lote, reason="teste")
        _varrer()

    vencido("L1", 1, "1000")
    OperatorAlert.objects.filter(pk__in=[aviso.pk for aviso in _abertos()]).update(acknowledged=True)
    vencido("L2", 1, "500")
    assert [aviso.acknowledged for aviso in _abertos()] == [False], "mais um lote volta para quem já viu"
    vencido("L3", 2, "2000")
    [aviso] = _abertos()
    for dias, quantia in ((2, "2.000 g"), (1, "1.500 g")):
        assert f"Massa Campagne, {quantia}, valia até {hoje - timedelta(days=dias):%d/%m/%Y}" in aviso.message


def test_so_recebe_o_aviso_quem_abre_a_contagem(client, casa):  # noqa: F811
    from shopman.backstage.services.alerts import visible_alert_audiences

    call_command("setup_groups")
    publico = OperatorAlert.audience_for_type("in_house_stock_expired")
    recebem = set()
    for grupo in Group.objects.all():
        user = User.objects.create_user(f"do-grupo-{grupo.pk}", password="pw", is_staff=True)
        user.groups.add(grupo)
        if publico in visible_alert_audiences(user):
            recebem.add(grupo.name)
            assert user.has_perm("backstage.audit_stock"), grupo.name
    assert recebem == {"Dono"}
    dono = User.objects.get(groups__name="Dono")
    dono.groups.add(Group.objects.get(name="Gerente"))
    client.force_login(dono)
    assert client.get("/api/v1/backstage/purchase/count/").status_code == 200, "e o botão abre"


def test_o_aviso_fecha_na_contagem_que_tira_o_vencido(client, pessoa, casa):  # noqa: F811
    _fazer(casa, MASSA, 1000)
    _varrer()
    assert not _abertos(), "massa na validade não avisa"
    _vencer()
    _varrer()
    assert [aviso.message.split(", valia")[0] for aviso in _abertos()] == [
        "Insumo feito aqui vencido no estoque: Massa Campagne, 1.000 g"
    ]
    assert _conta(client, "0").status_code == 200
    assert not _abertos()
