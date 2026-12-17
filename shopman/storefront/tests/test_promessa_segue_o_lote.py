"""A promessa da loja segue o lote real (#5074, DEV-2026-1363).

Medido em 14/12 e 16/12 (tabela no #5393): às 13h, com o lote do Pain au
Chocolat ainda planejado ou em produção e nada na vitrine, a ficha do produto
dizia "Disponível agora". A frase saía do ``ready_from`` 09:00 do cadastro contra
o relógio; o estado do lote não entrava.

A regra (Chefe, das regras do dono): o item segue vendável (produção planejada é
vendável), e "agora" só vale com estoque físico. Enquanto o lote do dia não
fecha, a frase é "Disponível a partir das HH", e HH é o mais tarde entre a hora
declarada (piso, não teto) e a previsão do lote pelo ritmo medido. Sem previsão
e com a hora declarada vencida, não há promessa: o dado que falta fecha a
promessa. Depois do FINALIZAR, com vitrine, a frase volta ao padrão, que não se
anuncia.

A Produção aqui é a da tela (``apply_start``/``apply_finish``), o estoque mexido
pela ponte do Craftsman, e a projeção é a que a ficha da loja lê
(``build_product_detail``), com relógio fixo.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

from shopman.storefront.tests._pickup_slots import PICKUP_SLOTS

pytestmark = pytest.mark.django_db

SP = ZoneInfo("America/Sao_Paulo")
SKU = "PCHOC"
ACTOR = "production:forneiro"
# Quinta, 17/12/2026: casa aberta das 7h às 18h.
MADRUGADA = datetime(2026, 12, 17, 3, 30, tzinfo=SP)
MEIO_DIA = datetime(2026, 12, 17, 12, 0, tzinfo=SP)
TREZE = datetime(2026, 12, 17, 13, 0, tzinfo=SP)
NELSON = Path(__file__).resolve().parents[3] / "config" / "instances" / "nelson.json"


def _frozen(at: datetime):
    return patch("django.utils.timezone.now", return_value=at.astimezone(ZoneInfo("UTC")))


def _web_config() -> dict:
    descriptor = json.loads(NELSON.read_text())
    [entry] = [c for c in descriptor["bootstrap"]["channels"] if c["ref"] == "web"]
    overrides = entry["config"]["overrides"]
    return {key: overrides[key] for key in ("confirmation", "stock", "waitlist") if key in overrides}


@pytest.fixture
def ficha(monkeypatch):
    """O Pain au Chocolat do seed: ``ready_from`` 09:00, vendável pela fornada planejada."""
    from shopman.craftsman.models import Recipe
    from shopman.offerman.models import Listing, ListingItem, Product
    from shopman.stockman.models import Position, PositionKind

    from shopman.backstage.services import production
    from shopman.shop.models import Channel, Shop

    monkeypatch.setattr(production, "check_finish_materials", lambda work_order: [])
    Shop.objects.create(
        name="Nelson", brand_name="Nelson", defaults={"pickup_slots": PICKUP_SLOTS},
        opening_hours={
            day: {"open": "07:00", "close": "18:00"}
            for day in ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday")
        },
    )
    Channel.objects.update_or_create(ref="web", defaults={"name": "web", "is_active": True, "config": _web_config()})
    product = Product.objects.create(
        sku=SKU, name="Pain au Chocolat", unit="un", base_price_q=900, availability_policy="planned_ok",
        is_published=True, is_sellable=True, metadata={"ready_from": "09:00"},
    )
    listing, _ = Listing.objects.get_or_create(ref="web", defaults={"name": "Loja", "is_active": True})
    ListingItem.objects.create(listing=listing, product=product, price_q=900)
    Position.objects.create(
        ref="producao", name="Produção", kind=PositionKind.PHYSICAL, is_saleable=False, is_default=True,
    )
    Position.objects.create(ref="vitrine", name="Vitrine", kind=PositionKind.PHYSICAL, is_saleable=True)
    return Recipe.objects.create(ref="pchoc", name="Pain au Chocolat", output_sku=SKU, batch_size=Decimal("36"))


def _ritmo_medido(ficha, minutos: int = 90) -> None:
    """Um lote fechado ontem, do início ao término em ``minutos``: o ritmo que a Produção mediu."""
    from shopman.craftsman.models import WorkOrder

    inicio = TREZE - timedelta(days=1, hours=8)
    WorkOrder.objects.create(
        recipe=ficha, output_sku=SKU, quantity=Decimal("36"), finished=Decimal("36"),
        status=WorkOrder.Status.FINISHED, target_date=inicio.date(),
        started_at=inicio, finished_at=inicio + timedelta(minutes=minutos),
    )


def _planejar(ficha):
    from django.utils import timezone
    from shopman.craftsman.service import CraftService as craft

    return craft.plan(ficha, quantity=Decimal("36"), date=timezone.localdate(), position_ref="producao")


def _iniciar(lote) -> None:
    from shopman.backstage.services import production

    lote.refresh_from_db()
    production.apply_start(
        work_order_id=lote.pk, quantity="36", actor=ACTOR, expected_rev=lote.rev,
        idempotency_key=f"start-{lote.pk}",
    )


def _finalizar(lote) -> None:
    from shopman.backstage.services import production

    lote.refresh_from_db()
    production.apply_finish(
        work_order_id=lote.pk, quantity="36", actor=ACTOR, expected_rev=lote.rev,
        idempotency_key=f"finish-{lote.pk}", partition=[{"quantity": "36", "quality_grade_ref": "standard"}],
    )


def _ficha_da_loja():
    from django.core.cache import cache

    from shopman.storefront.presentation.product_detail import build_product_detail

    cache.clear()
    return build_product_detail(sku=SKU, channel_ref="web")


def _frase(detail) -> str:
    return detail.promise.text if detail.promise else ""


@pytest.mark.channels("web")
def test_as_13h_o_lote_planejado_diz_a_partir_de_quando_e_segue_vendavel(ficha):
    """Lote planejado, vitrine vazia, 13h: vendável, e a frase é a da previsão (13h + 90 min)."""
    _ritmo_medido(ficha)
    with _frozen(TREZE):
        _planejar(ficha)
        detail = _ficha_da_loja()

    assert detail.can_add_to_cart, "produção planejada é vendável"
    assert _frase(detail) == "Disponível a partir das 14h30"


@pytest.mark.channels("web")
def test_as_13h_o_lote_em_producao_diz_o_inicio_real_mais_o_ritmo(ficha, django_capture_on_commit_callbacks):
    """No forno desde 12h, 90 min de ritmo: "a partir das 13h30", nunca "agora"."""
    _ritmo_medido(ficha)
    with _frozen(MEIO_DIA):
        lote = _planejar(ficha)
        with django_capture_on_commit_callbacks(execute=True):
            _iniciar(lote)
    with _frozen(TREZE):
        detail = _ficha_da_loja()

    assert detail.can_add_to_cart
    assert _frase(detail) == "Disponível a partir das 13h30"


@pytest.mark.channels("web")
def test_depois_do_finalizar_com_vitrine_a_frase_volta_ao_padrao(ficha, django_capture_on_commit_callbacks):
    """Lote fechado, 36 na vitrine, 13h: o padrão ("agora"), que a ficha não anuncia."""
    _ritmo_medido(ficha)
    with _frozen(MEIO_DIA):
        lote = _planejar(ficha)
        with django_capture_on_commit_callbacks(execute=True):
            _iniciar(lote)
    with _frozen(TREZE):
        with django_capture_on_commit_callbacks(execute=True):
            _finalizar(lote)
        detail = _ficha_da_loja()

    assert detail.can_add_to_cart
    assert detail.promise is not None and detail.promise.kind == "ready"


@pytest.mark.channels("web")
def test_sem_previsao_e_com_a_hora_declarada_vencida_nao_ha_agora(ficha):
    """Nenhum ritmo medido, 13h, declarada 9h já passou: o dado que falta fecha a promessa."""
    with _frozen(TREZE):
        _planejar(ficha)
        detail = _ficha_da_loja()

    assert detail.can_add_to_cart, "a falta de previsão não tira o item da venda"
    assert detail.promise is None or detail.promise.kind != "ready", _frase(detail)


@pytest.mark.channels("web")
def test_de_madrugada_a_hora_declarada_e_piso(ficha):
    """3h30, lote planejado: a previsão (5h) perde para a declarada (9h), que é piso."""
    _ritmo_medido(ficha)
    with _frozen(MADRUGADA):
        _planejar(ficha)
        detail = _ficha_da_loja()

    assert detail.can_add_to_cart
    assert _frase(detail) == "Disponível a partir das 9h"


@pytest.mark.channels("web")
def test_a_sacola_diz_o_mesmo_que_a_ficha(ficha):
    """A linha reservada contra o lote planejado repete a frase da ficha: "a partir das", nunca "agora"."""
    from django.test import Client

    _ritmo_medido(ficha)
    with _frozen(TREZE):
        _planejar(ficha)
        client = Client()
        resp = client.put(f"/api/v1/cart/skus/{SKU}/", data=json.dumps({"qty": 1}), content_type="application/json")
        assert resp.status_code in (200, 201), resp.content[:400]
        cart = client.get("/api/v1/storefront/cart/").json()["cart"]
        detail = client.get(f"/api/v1/storefront/products/{SKU}/").json()["product"]

    [line] = [item for item in cart["items"] if item["sku"] == SKU]
    assert detail["promise"]["text"] == "Disponível a partir das 14h30"
    assert line["promise"]["text"] == detail["promise"]["text"], line["promise"]


@pytest.mark.channels("web")
def test_lote_atrasado_e_lote_sem_previsao(ficha, django_capture_on_commit_callbacks):
    """No forno desde 10h, 90 min de ritmo: às 13h a previsão (11h30) venceu e a declarada (9h) também. Sem "agora"."""
    _ritmo_medido(ficha)
    with _frozen(datetime(2026, 12, 17, 10, 0, tzinfo=SP)):
        lote = _planejar(ficha)
        with django_capture_on_commit_callbacks(execute=True):
            _iniciar(lote)
    with _frozen(TREZE):
        detail = _ficha_da_loja()

    assert detail.can_add_to_cart
    assert detail.promise is None, _frase(detail)


@pytest.mark.channels("web")
def test_lote_que_fecha_depois_do_ultimo_horario_vai_para_amanha_pela_declarada(
    ficha, django_capture_on_commit_callbacks
):
    """No forno desde 17h, 90 min: fecha 18h30, depois do último horário (casa até 18h). Amanhã, pela declarada."""
    _ritmo_medido(ficha)
    with _frozen(datetime(2026, 12, 17, 17, 0, tzinfo=SP)):
        lote = _planejar(ficha)
        with django_capture_on_commit_callbacks(execute=True):
            _iniciar(lote)
        detail = _ficha_da_loja()

    assert detail.can_add_to_cart
    assert _frase(detail) == "Disponível amanhã, sexta, a partir das 9h"


def test_o_horario_nunca_comeca_antes_do_lote():
    """Previsão 13h30 e meio segundo: o primeiro minuto cheio que serve é 13h31."""
    from datetime import date, time

    from shopman.shop.projections.ready_promise import PromiseFacts, _behind_open_lot

    facts = PromiseFacts(now=TREZE, today=date(2026, 12, 17))
    assert _behind_open_lot(None, datetime(2026, 12, 17, 13, 30, 0, 500000, tzinfo=SP), facts=facts) == time(13, 31)
    assert _behind_open_lot(None, datetime(2026, 12, 17, 13, 30, tzinfo=SP), facts=facts) == time(13, 30)


@pytest.mark.channels("web")
def test_o_lote_atrasado_nao_esconde_o_proximo(ficha, django_capture_on_commit_callbacks):
    """Às 13h: um lote no forno desde 10h (atrasado) e outro planejado (13h + 90 min). Vale o planejado."""
    _ritmo_medido(ficha)
    with _frozen(datetime(2026, 12, 17, 10, 0, tzinfo=SP)):
        atrasado = _planejar(ficha)
        with django_capture_on_commit_callbacks(execute=True):
            _iniciar(atrasado)
    with _frozen(TREZE):
        _planejar(ficha)
        detail = _ficha_da_loja()

    assert detail.can_add_to_cart
    assert _frase(detail) == "Disponível a partir das 14h30"
