"""O insumo feito aqui vai da saída da Produção para o estoque, e o próximo lote o acha (DEV-2026-1656).

Ficha ativa e nenhum cadastro de venda: a regra. A massa não fica na vitrine, onde a ficha
não consome e o fechamento a contaria; o pão, que se vende, continua indo para lá.
"""

from __future__ import annotations

from decimal import Decimal
from io import StringIO

import pytest
from django.contrib.auth.models import User
from django.core.management import call_command
from django.utils import timezone
from shopman.craftsman import craft
from shopman.craftsman.models import Recipe, RecipeItem
from shopman.offerman.models import Product
from shopman.stockman import stock
from shopman.stockman.models import Batch, Hold, HoldStatus, Move, Position, Quant
from shopman.stockman.services.movements import StockMovements

from shopman.backstage.models import DayClosing, OperatorAlert
from shopman.backstage.services import production
from shopman.backstage.services.exceptions import ProductionConflict
from shopman.shop.models import Shop

pytestmark = pytest.mark.django_db

MASSA, PAO, FARINHA = "MASSA-CAMPAGNE", "CPG", "FARINHA"


@pytest.fixture
def casa(db):
    Shop.objects.create(name="Casa")
    Position.objects.create(ref="vitrine", name="Vitrine", is_saleable=True)
    Position.objects.create(ref="producao", name="Produção", is_default=True)
    deposito = Position.objects.create(ref="deposito", name="Depósito")
    meta = {"output_unit": "g", "shelf_life_days": 1}
    massa = Recipe.objects.create(
        ref="massa", name="Massa Campagne", output_sku=MASSA, batch_size=Decimal("1000"), meta=meta,
    )
    RecipeItem.objects.create(recipe=massa, input_sku=FARINHA, quantity=Decimal("600"), unit="g")
    Product.objects.create(sku=PAO, name="Campagne", unit="un", base_price_q=2500, shelf_life_days=1)
    pao = Recipe.objects.create(ref="pao", name="Campagne", output_sku=PAO, batch_size=Decimal("10"))
    RecipeItem.objects.create(recipe=pao, input_sku=MASSA, quantity=Decimal("5000"), unit="g")
    stock.receive(quantity=Decimal("100000"), sku=FARINHA, position=deposito, reason="compra")
    return {MASSA: massa, PAO: pao}


def _fazer(casa, sku, qty, *, losses=0):
    """Planeja, inicia e finaliza, pelos mesmos serviços da tela."""
    wo = craft.plan(casa[sku], qty, date=timezone.localdate(), position_ref="producao")
    craft.start(wo, quantity=qty, position_ref="producao", expected_rev=0)
    wo.refresh_from_db()
    partition = [{"quantity": str(qty - losses), "quality_grade_ref": "standard"}] if qty > losses else []
    if losses:
        partition.append({"quantity": str(losses), "loss": True, "quality_defect_ref": "misshapen"})
    production.apply_finish(
        work_order_id=wo.pk, quantity=str(qty), actor="production:pessoa", expected_rev=wo.rev,
        idempotency_key=f"fim-{wo.pk}", partition=partition,
    )
    wo.refresh_from_db()
    return wo


def _corrigir(wo, sellable, losses, key="c1"):
    partition = [{"quantity": str(sellable), "quality_grade_ref": "standard"}] if sellable else []
    if losses:
        partition.append({"quantity": str(losses), "loss": True, "quality_defect_ref": "misshapen"})
    production.apply_quality_correction(
        work_order_id=wo.pk, partition=partition, reason="conferido", actor="production:gerente",
        expected_rev=wo.rev, idempotency_key=key,
    )
    wo.refresh_from_db()


def _onde(sku) -> dict[str, Decimal]:
    saldo: dict[str, Decimal] = {}
    for quant in Quant.objects.filter(sku=sku, target_date__isnull=True, _quantity__gt=0).select_related("position"):
        saldo[quant.position.ref] = saldo.get(quant.position.ref, Decimal("0")) + quant.quantity
    return saldo


def _avisos():
    return OperatorAlert.objects.filter(type="stock_discrepancy", resolved_at__isnull=True)


def _varrer():
    call_command("sweep_unrealized_production")


def test_da_massa_ao_pao_e_ao_fechamento(casa):
    from shopman.backstage.projections.closing import build_day_closing
    from shopman.backstage.services.closing import perform_day_closing

    massa = _fazer(casa, MASSA, 6000)
    assert _onde(MASSA) == {"deposito": Decimal("6000")}
    lote = Quant.objects.get(sku=MASSA, position__ref="deposito").batch
    assert lote and Batch.objects.get(ref=lote).expiry_date, "lote e validade seguem com a massa"
    assert massa.meta["cost_snapshot"], "o custo congelado fica no lote de produção"

    _fazer(casa, PAO, 10)  # sem aprovar falta nenhuma: a massa está onde a ficha consome
    assert _onde(MASSA) == {"deposito": Decimal("1000")}
    assert _onde(PAO) == {"vitrine": Decimal("10")}, "o que tem cadastro de venda continua na vitrine"

    assert [item.sku for item in build_day_closing().items] == [PAO]
    perform_day_closing(
        user=User.objects.create_user("fecha", is_superuser=True), items=build_day_closing().items,
        quantities_by_sku={PAO: "10"}, closing_date=timezone.localdate(),
    )
    fechamento = DayClosing.objects.get().data
    assert [row["sku"] for row in fechamento["items"]] == [PAO]
    assert not fechamento.get("reconciliation_errors")
    assert _onde(MASSA) == {"deposito": Decimal("1000")}
    assert not _avisos().exists()


@pytest.mark.parametrize("causa", ["sem lugar de insumo", "transferência falha"])
def test_o_que_nao_foi_avisa_e_a_varredura_leva(casa, monkeypatch, causa):
    lugares = Position.objects.filter(is_saleable=False)
    with monkeypatch.context() as quebra:
        if causa == "sem lugar de insumo":
            lugares.update(kind="process")
        else:
            def _falha(*args, **kwargs):
                raise RuntimeError("banco caiu")

            quebra.setattr(StockMovements, "transfer", _falha)
        for vez in (1, 2):
            assert _fazer(casa, MASSA, 6000).status == "finished", "fechar o lote nunca trava pela guarda"
            _varrer()
            assert _onde(MASSA) == {"vitrine": Decimal(6000 * vez)}
            avisos = list(_avisos())
            assert len(avisos) == 1, "um aviso aberto por massa, com a quantidade de agora"
            assert f"Massa Campagne: {6000 * vez} g ficou na vitrine" in avisos[0].message
        gesto = "No Admin, em Posições" if causa == "sem lugar de insumo" else "chame o suporte técnico"
        assert gesto in avisos[0].message
        saida = StringIO()
        call_command("sweep_unrealized_production", "--dry-run", stdout=saida)
        prometeu = "a guardar" in saida.getvalue()
        assert prometeu is (causa == "transferência falha"), "sem lugar, a prévia não promete guardar"
    lugares.update(kind="physical")

    call_command("sweep_unrealized_production", "--dry-run")
    assert _onde(MASSA) == {"vitrine": Decimal("12000")}
    _varrer()
    assert _onde(MASSA) == {"deposito": Decimal("12000")}
    assert not _avisos().exists(), "guardado, o aviso se fecha"
    movimentos = Move.objects.count()
    _varrer()
    assert Move.objects.count() == movimentos


def test_a_varredura_so_olha_onde_o_core_poe_e_so_insumo_da_casa(casa):
    outra = Position.objects.create(ref="balcao", name="Balcão", is_saleable=True)
    vitrine = Position.objects.get(ref="vitrine")
    for sku, onde in ((MASSA, vitrine), (MASSA, outra), (PAO, vitrine), (FARINHA, vitrine)):
        stock.receive(quantity=Decimal("7"), sku=sku, position=onde, reason="teste")
    stock.receive(quantity=Decimal("9"), sku=MASSA, position=vitrine, target_date=timezone.localdate(), reason="plano")

    _varrer()

    assert _onde(MASSA) == {"deposito": Decimal("7"), "balcao": Decimal("7")}
    assert Quant.objects.get(sku=MASSA, target_date__isnull=False).position == vitrine, "plano não é saldo físico"
    assert _onde(PAO) == {"vitrine": Decimal("7")}
    assert _onde(FARINHA)["vitrine"] == Decimal("7"), "insumo comprado não é desta regra"


def test_a_previa_nao_grava_nem_com_a_leitura_quebrada(casa, monkeypatch):
    from shopman.shop.services import receiving_position

    vitrine = Position.objects.get(ref="vitrine")
    stock.receive(quantity=Decimal("100"), sku=MASSA, position=vitrine, reason="teste")

    def _falha(*args, **kwargs):
        raise RuntimeError("banco caiu")

    with monkeypatch.context() as quebra:
        quebra.setattr(receiving_position, "_free_quants", _falha, raising=False)
        call_command("sweep_unrealized_production", "--dry-run")
        assert not OperatorAlert.objects.exists()
        _varrer()
        assert "Massa Campagne: o saldo ficou na vitrine" in "".join(aviso.message for aviso in _avisos())


def test_o_aviso_so_fecha_quando_a_massa_sai_da_vitrine(casa):
    lugares = Position.objects.filter(is_saleable=False)
    lugares.update(kind="process")
    _fazer(casa, MASSA, 6000)
    _varrer()
    assert _avisos().count() == 1
    reserva = Hold.objects.create(
        sku=MASSA, quant=Quant.objects.get(sku=MASSA, position__ref="vitrine", target_date__isnull=True),
        quantity=Decimal("6000"), target_date=timezone.localdate(), status=HoldStatus.CONFIRMED,
    )
    lugares.update(kind="physical")

    _varrer()
    assert _onde(MASSA) == {"vitrine": Decimal("6000")}
    assert "Está em reserva" in _avisos().get().message

    reserva.status = HoldStatus.RELEASED
    reserva.save()
    _varrer()
    assert _onde(MASSA) == {"deposito": Decimal("6000")}
    assert not _avisos().exists()


def test_o_reservado_fica_com_a_reserva(casa):
    vitrine = Position.objects.get(ref="vitrine")
    quant = stock.receive(quantity=Decimal("100"), sku=MASSA, position=vitrine, reason="teste")
    reserva = Hold.objects.create(
        sku=MASSA, quant=quant, quantity=Decimal("30"), target_date=timezone.localdate(), status=HoldStatus.CONFIRMED,
    )
    _varrer()
    assert _onde(MASSA) == {"vitrine": Decimal("30"), "deposito": Decimal("70")}
    assert not _avisos().exists(), "reserva viva não é falha"

    reserva.status = HoldStatus.RELEASED
    reserva.save()
    _varrer()
    assert _onde(MASSA) == {"deposito": Decimal("100")}


@pytest.mark.parametrize("perda_antes", [0, 1000, 6000])
def test_a_qualidade_se_corrige_com_a_massa_ja_guardada(casa, perda_antes):
    wo = _fazer(casa, MASSA, 6000, losses=perda_antes)
    assert _onde(MASSA) == ({"deposito": Decimal(6000 - perda_antes)} if perda_antes < 6000 else {})
    for vez, perda in enumerate((500, 2000, 0)):  # reduz, aumenta e zera a perda, em correções seguidas
        _corrigir(wo, 6000 - perda, perda, key=f"c{vez}")
        assert _onde(MASSA) == {"deposito": Decimal(6000 - perda)}
        assert wo.finished == Decimal(6000 - perda)


@pytest.mark.parametrize("saida", ["usada no pão", "outro motivo", "outra natureza"])
def test_a_correcao_so_aceita_a_guarda(casa, saida):
    from shopman.shop.services import receiving_position

    wo = _fazer(casa, MASSA, 6000)
    assert _onde(MASSA) == {"deposito": Decimal("6000")}
    if saida == "usada no pão":
        _fazer(casa, PAO, 4)
    else:
        quant = Quant.objects.get(sku=MASSA, position__ref="deposito")
        kind, reason = (
            (Move.Kind.TRANSFER, "mudei de lugar") if saida == "outro motivo"
            else (Move.Kind.WASTE, receiving_position.IN_HOUSE_STORED_REASON)
        )
        StockMovements.issue(quantity=Decimal("10"), quant=quant, reason=reason, kind=kind)
        stock.receive(quantity=Decimal("10"), sku=MASSA, position=quant.position, batch=quant.batch, reason="voltou")
    antes = _onde(MASSA)

    with pytest.raises(ProductionConflict) as recusa:
        _corrigir(wo, 5000, 1000)

    causa = "stock_already_changed" if saida == "usada no pão" else "stock_already_moved"
    assert recusa.value.data["cause"] == causa
    assert _onde(MASSA) == antes


def test_a_guarda_nao_muda_numero_nenhum_do_bi(casa, monkeypatch):
    """Os mesmos relatórios, com e sem a guarda: venda, perda, consumo, ruptura e margem iguais."""
    from shopman.backstage.projections import bi_explore
    from shopman.backstage.projections.bi_production import build_bi_production
    from shopman.backstage.projections.purchase import _daily_use_map
    from shopman.shop.services import production as core

    hoje = timezone.localdate()
    shop = Shop.objects.get()
    shop.opening_hours = {
        day: {"open": "00:00", "close": "23:59"}
        for day in ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
    }
    shop.save()

    def _numeros():
        producao = build_bi_production(date_from=hoje, date_to=hoje)
        livro = {
            kind: sum(Move.objects.filter(quant__sku=MASSA, kind=kind).values_list("delta", flat=True), Decimal("0"))
            for kind in Move.Kind.values
        }
        metricas = {
            nome: bi_explore.build_bi_explore(metric=nome, by=spec.dimensions[0], date_from=hoje, date_to=hoje).rows
            for nome, spec in bi_explore.METRICS.items()
        }
        return producao, livro, metricas, _daily_use_map([MASSA])

    with monkeypatch.context() as sem_guarda:
        sem_guarda.setattr(core, "store_in_house_materials", lambda *args, **kwargs: {}, raising=False)
        _fazer(casa, MASSA, 6000)
        antes = _numeros()
    assert _onde(MASSA) == {"vitrine": Decimal("6000")}
    _varrer()
    assert _onde(MASSA) == {"deposito": Decimal("6000")}
    assert _numeros() == antes
