"""O QUANDO na venda na hora do PDV (DEV-2026-1673).

A regra do dono (17/12/2026): a casa vende pela fornada planejada e diz QUANDO. A
encomenda já dizia; na venda na hora, o pão que só existia no lote planejado ou em
produção aparecia igual ao que está na vitrine, com "Restam 36" no hover.

O tile recebe o que está pronto na vitrine (``shelf_left``) e o instante do lote de
hoje (``batch_ready_at``), a mesma hora da ficha da loja. Lote atrasado não traz
hora que já passou, nada fica esgotado por isso, e o custo não cresce com os itens.

A Produção é a da tela (``apply_start``/``apply_finish``) e o relógio é fixo.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from shopman.backstage.constants import POS_CHANNEL_REF
from shopman.backstage.projections import pos as pos_projection

pytestmark = pytest.mark.django_db

SP = ZoneInfo("America/Sao_Paulo")
SKU = "PCHOC"
# Quinta, 17/12/2026: casa aberta das 7h às 18h.
MEIO_DIA = datetime(2026, 12, 17, 12, 0, tzinfo=SP)
TREZE = datetime(2026, 12, 17, 13, 0, tzinfo=SP)
SLOTS = [
    {"ref": f"{hour:02d}-{minute:02d}", "label": f"{hour}h{minute:02d}", "starts_at": f"{hour:02d}:{minute:02d}"}
    for hour in range(8, 18) for minute in (0, 30)
]


def _frozen(at: datetime):
    return patch("django.utils.timezone.now", return_value=at.astimezone(ZoneInfo("UTC")))


@pytest.fixture
def casa(monkeypatch):
    from shopman.offerman.models import Listing
    from shopman.stockman.models import Position, PositionKind

    from shopman.backstage.services import production
    from shopman.shop.models import Channel, Shop

    monkeypatch.setattr(production, "check_finish_materials", lambda work_order: [])
    Shop.objects.create(
        name="Nelson", brand_name="Nelson", defaults={"pickup_slots": SLOTS},
        opening_hours={
            day: {"open": "07:00", "close": "18:00"}
            for day in ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday")
        },
    )
    Channel.objects.update_or_create(ref=POS_CHANNEL_REF, defaults={
        "name": "PDV", "is_active": True,
        "config": {"stock": {"check_on_commit": False, "allow_untracked": False, "safety_margin": 0}},
    })
    Listing.objects.create(ref=POS_CHANNEL_REF, name="PDV", is_active=True)
    Position.objects.create(
        ref="producao", name="Produção", kind=PositionKind.PHYSICAL, is_saleable=False, is_default=True,
    )
    Position.objects.create(ref="vitrine", name="Vitrine", kind=PositionKind.PHYSICAL, is_saleable=True)


def _produto(sku: str = SKU, *, unit: str = "un"):
    """Um pão do balcão com ficha, vendável pela fornada, e um lote de 90 min fechado ontem (o ritmo)."""
    from shopman.craftsman.models import Recipe, WorkOrder
    from shopman.offerman.models import Listing, ListingItem, Product

    product = Product.objects.create(
        sku=sku, name=sku.title(), unit=unit, base_price_q=900, availability_policy="planned_ok",
        is_published=True, is_sellable=True, metadata={"ready_from": "09:00"},
    )
    ListingItem.objects.create(listing=Listing.objects.get(ref=POS_CHANNEL_REF), product=product, price_q=900)
    recipe = Recipe.objects.create(ref=sku.lower(), name=sku, output_sku=sku, batch_size=Decimal("36"))
    inicio = TREZE - timedelta(days=1, hours=8)
    WorkOrder.objects.create(
        recipe=recipe, output_sku=sku, quantity=Decimal("36"), finished=Decimal("36"),
        status=WorkOrder.Status.FINISHED, target_date=inicio.date(),
        started_at=inicio, finished_at=inicio + timedelta(minutes=90),
    )
    return recipe


def _planejar(recipe):
    from django.utils import timezone
    from shopman.craftsman.service import CraftService as craft

    return craft.plan(recipe, quantity=Decimal("36"), date=timezone.localdate(), position_ref="producao")


def _iniciar(lote) -> None:
    from shopman.backstage.services import production

    lote.refresh_from_db()
    production.apply_start(
        work_order_id=lote.pk, quantity="36", actor="production:forneiro", expected_rev=lote.rev,
        idempotency_key=f"start-{lote.pk}",
    )


def _na_vitrine(quantity: str, sku: str = SKU) -> None:
    from shopman.stockman.models import Position
    from shopman.stockman.services.movements import StockMovements

    StockMovements.receive(quantity=Decimal(quantity), sku=sku, position=Position.objects.get(ref="vitrine"), reason="teste")


def _tile(sku: str = SKU) -> dict:
    [entry] = [row for row in pos_projection.build_pos_availability() if row["sku"] == sku]
    return entry


def _hora(entry: dict) -> str:
    return (entry.get("batch_ready_at") or "")[:16]


def test_so_a_fornada_cobre_o_tile_diz_a_partir_de_quando(casa):
    """Lote planejado que nem foi aberto, vitrine vazia, 13h: vendável, e a hora é 13h + 90 min."""
    recipe = _produto()
    with _frozen(TREZE):
        _planejar(recipe)
        tile = _tile()

    assert _hora(tile) == "2026-12-17T14:30"
    assert tile["shelf_left"] == 0
    assert tile["sold_out"] is False, "a venda nunca é bloqueada por esperar o lote"
    assert tile["units_left"] is None, "nada na vitrine: 'Restam 36' de pão que não saiu mentiria"


def test_o_lote_em_producao_conta_do_inicio_real(casa, django_capture_on_commit_callbacks):
    recipe = _produto()
    with _frozen(MEIO_DIA):
        lote = _planejar(recipe)
        with django_capture_on_commit_callbacks(execute=True):
            _iniciar(lote)
    with _frozen(TREZE):
        assert _hora(_tile()) == "2026-12-17T13:30"


def test_com_pao_na_vitrine_o_tile_sabe_quantas_ela_cobre(casa):
    """Duas na vitrine e um lote por sair: o tile recebe os dois fatos e o saldo segue o de sempre."""
    recipe = _produto()
    with _frozen(TREZE):
        _na_vitrine("2")
        antes = _tile()
        _planejar(recipe)
        tile = _tile()

    assert _hora(antes) == "", "sem lote aberto não há o que esperar"
    assert (tile.get("shelf_left"), _hora(tile)) == (2, "2026-12-17T14:30")
    assert tile["units_left"] == 38


def test_lote_atrasado_nao_diz_hora_que_ja_passou_e_segue_vendavel(casa, django_capture_on_commit_callbacks):
    """Aberto às 12h, 90 min de ritmo: às 14h a previsão (13h30) venceu."""
    recipe = _produto()
    with _frozen(MEIO_DIA):
        lote = _planejar(recipe)
        with django_capture_on_commit_callbacks(execute=True):
            _iniciar(lote)
    with _frozen(TREZE + timedelta(hours=1)):
        tile = _tile()

    assert tile.get("batch_ready_at") == ""
    assert tile["shelf_left"] == 0, "sem hora, o tile ainda sabe que só o lote cobre"
    assert tile["units_left"] is None
    assert tile["sold_out"] is False


def test_sem_previsao_o_tile_sabe_que_so_o_lote_cobre(casa):
    """Sem ritmo medido e com a hora declarada (9h) vencida: nenhuma hora, mas o lote está por sair."""
    from shopman.craftsman.models import WorkOrder

    recipe = _produto()
    WorkOrder.objects.all().delete()
    with _frozen(TREZE):
        _planejar(recipe)
        vazia = _tile()
        _na_vitrine("2")
        com_pronto = _tile()

    assert (vazia["batch_ready_at"], vazia["shelf_left"], vazia["sold_out"]) == ("", 0, False)
    assert (com_pronto["batch_ready_at"], com_pronto["shelf_left"], com_pronto["units_left"]) == ("", 2, 38)


def test_a_hora_que_nao_se_le_nao_cala_o_lote(casa):
    recipe = _produto()
    with _frozen(TREZE), patch(
        "shopman.shop.projections.ready_promise.lot_ready_instants", side_effect=RuntimeError("banco fora"),
    ):
        _planejar(recipe)
        tile = _tile()

    assert (tile["batch_ready_at"], tile["shelf_left"], tile["sold_out"]) == ("", 0, False)


def test_depois_do_ultimo_horario_de_retirada_vale_a_hora_do_lote(casa):
    """17h40: não há mais horário de retirada, mas o balcão vende até as 18h e o lote fecha às 19h10."""
    recipe = _produto()
    with _frozen(datetime(2026, 12, 17, 17, 40, tzinfo=SP)):
        _planejar(recipe)
        assert _hora(_tile()) == "2026-12-17T19:10"


def test_vendido_por_peso_com_pronto_na_vitrine_nao_espera_o_lote(casa):
    """800 g na vitrine atendem o próximo cliente: menos de 1 kg não é vitrine vazia."""
    recipe = _produto("BOLO-KG", unit="kg")
    with _frozen(TREZE):
        _planejar(recipe)
        vazia = _tile("BOLO-KG")
        _na_vitrine("0.8", "BOLO-KG")
        com_pronto = _tile("BOLO-KG")

    assert _hora(vazia) == "2026-12-17T14:30"
    assert com_pronto["batch_ready_at"] == ""


def test_a_projecao_inteira_diz_o_mesmo_que_o_aviso_de_estoque(casa):
    recipe = _produto()
    with _frozen(TREZE):
        _planejar(recipe)
        [product] = [p for p in pos_projection._load_products() if p.sku == SKU]
        tile = _tile()

    assert _hora(tile) == "2026-12-17T14:30"
    assert (product.shelf_left, product.batch_ready_at) == (tile["shelf_left"], tile["batch_ready_at"])


def test_a_hora_e_lida_em_bloco(casa):
    """Um lote ou doze: o mesmo número de consultas."""
    def consultas() -> int:
        with CaptureQueriesContext(connection) as ctx:
            linhas = pos_projection.build_pos_availability()
        assert all(_hora(row) for row in linhas), linhas
        return len(ctx.captured_queries)

    with _frozen(TREZE):
        _planejar(_produto("PAO-00"))
        pos_projection.build_pos_availability()
        um = consultas()
        for i in range(1, 12):
            _planejar(_produto(f"PAO-{i:02d}"))
        doze = consultas()

    assert doze == um, f"de {um} para {doze} consultas com mais lotes: a hora voltou a ser lida por item"
