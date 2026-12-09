"""A vitrine pública só avisa quando o estado público de um SKU muda (#2784).

O canal ``shelf-<canal>`` leva o SKU, então não pode contar vendas: o aviso sai quando
muda o que qualquer visitante já vê (o estado do card, as últimas unidades, o dia da
promessa), e só para o canal que tem vitrine pública (registrado pelo storefront).
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from django.core.cache import cache

from shopman.shop.handlers import _sse_emitters
from shopman.shop.services import public_shelf


@pytest.fixture(autouse=True)
def _clean():
    cache.clear()
    before = set(public_shelf._PUBLIC_CHANNELS)
    public_shelf._PUBLIC_CHANNELS.clear()
    public_shelf.register_public_channel("web")
    yield
    public_shelf._PUBLIC_CHANNELS.clear()
    public_shelf._PUBLIC_CHANNELS.update(before)
    cache.clear()


def _shelf_events(send_event) -> list[tuple]:
    return [call.args for call in send_event.call_args_list if call.args[0].startswith("shelf-")]


def test_dez_vendas_que_nao_mudam_o_estado_publico_nao_geram_aviso():
    state = ("available", None, "2026-11-21")
    with (
        patch.object(public_shelf, "public_signature", return_value=state),
        patch.object(public_shelf, "bundles_using", return_value=[]),
        patch.object(_sse_emitters, "_channels_for_sku", return_value=["web", "balcao"]),
        patch("django_eventstream.send_event") as send_event,
    ):
        # A primeira leitura não tem lembrança: sai um aviso (barato), e fica lembrada.
        _sse_emitters._publish_for_sku("CRO", event_type="stock-update", payload={"sku": "CRO"})
        assert _shelf_events(send_event) == [("shelf-web", "shelf-update", {"sku": "CRO"})]
        send_event.reset_mock()

        for _ in range(10):
            _sse_emitters._publish_for_sku("CRO", event_type="stock-update", payload={"sku": "CRO"})

        assert _shelf_events(send_event) == []
        # O canal cru continua recebendo tudo (operador, menuboard).
        assert sum(1 for c in send_event.call_args_list if c.args[0] == "stock-web") == 10


def test_quando_o_estado_publico_muda_sai_um_aviso_com_o_sku():
    states = iter([
        ("available", None, "2026-11-21"),
        ("low_stock", 2, "2026-11-21"),
        ("low_stock", 2, "2026-11-21"),
        ("low_stock", 1, "2026-11-21"),
        ("unavailable", None, "2026-11-22"),
    ])
    with (
        patch.object(public_shelf, "public_signature", side_effect=lambda *a, **k: next(states)),
        patch.object(public_shelf, "bundles_using", return_value=[]),
        patch.object(_sse_emitters, "_channels_for_sku", return_value=["web"]),
        patch("django_eventstream.send_event") as send_event,
    ):
        for _ in range(5):
            _sse_emitters._publish_for_sku("CRO", event_type="stock-update", payload={"sku": "CRO"})

    # Cinco leituras, quatro estados diferentes: quatro avisos (a repetida não sai).
    assert _shelf_events(send_event) == [("shelf-web", "shelf-update", {"sku": "CRO"})] * 4


def test_o_pacote_que_usa_o_item_tem_aviso_com_o_proprio_sku():
    # O pão não muda de estado público, mas "restam 2 pacotes" vira "resta 1".
    signatures = {
        "PAO": [("available", None, "2026-11-21")] * 2,
        "PACOTE": [("low_stock", 2, "2026-11-21"), ("low_stock", 1, "2026-11-21")],
    }

    def signature(sku, **_):
        return signatures[sku].pop(0)

    with (
        patch.object(public_shelf, "public_signature", side_effect=signature),
        patch.object(public_shelf, "bundles_using", return_value=["PACOTE"]),
        patch.object(_sse_emitters, "_channels_for_sku", return_value=["web"]),
        patch("django_eventstream.send_event") as send_event,
    ):
        _sse_emitters._publish_for_sku("PAO", event_type="stock-update", payload={"sku": "PAO"})
        send_event.reset_mock()
        _sse_emitters._publish_for_sku("PAO", event_type="stock-update", payload={"sku": "PAO"})

    assert _shelf_events(send_event) == [("shelf-web", "shelf-update", {"sku": "PACOTE"})]


def test_canal_sem_vitrine_publica_nem_e_lido():
    with patch.object(public_shelf, "public_signature") as signature:
        changed = public_shelf.changed_channels("CRO", ["balcao", "ifood"])

    assert changed == []
    signature.assert_not_called()


def test_falha_ao_ler_conta_como_mudanca_e_nao_lembra():
    with patch.object(public_shelf, "public_signature", side_effect=RuntimeError("sem estoque")):
        assert public_shelf.changed_channels("CRO", ["web"]) == ["web"]
        assert public_shelf.changed_channels("CRO", ["web"]) == ["web"]


@pytest.mark.django_db
def test_lista_do_canal_mudou_avisa_a_vitrine_inteira():
    with patch("django_eventstream.send_event") as send_event:
        _sse_emitters._publish_surface_changed("web")

    assert ("shelf-web", "shelf-update", {}) in [c.args for c in send_event.call_args_list]


def _real_signature(basic, *, today_orderable: bool = True, next_batch=None):
    """``public_signature`` de verdade, com o estoque e a promessa fixados na borda.

    Os testes acima trocam a assinatura inteira por um valor; este lê o caminho do
    cardápio até o fim, que é onde o campo errado se escondia.
    """
    from datetime import date, datetime

    from shopman.shop.projections import catalog_context, ready_promise

    facts = ready_promise.PromiseFacts(
        now=datetime(2026, 11, 22, 10, 0),
        today=date(2026, 11, 22),
        next_batch={"CRO": next_batch} if next_batch else {},
        today_orderable={"CRO": today_orderable},
    )
    with (
        patch.object(catalog_context, "availability_for_sku", return_value={}),
        patch.object(catalog_context, "running_low_thresholds", return_value={"CRO": 3}),
        patch.object(catalog_context, "basic_availability", return_value=basic),
        patch.object(ready_promise, "read_promise_facts", return_value=facts),
    ):
        return public_shelf.public_signature("CRO", channel_ref="web")


def test_assinatura_le_o_estado_do_cardapio_e_as_ultimas_unidades():
    """A assinatura lia ``basic.state``, que não existe em ``BasicAvailability`` (o campo
    é ``status``): toda leitura falhava, o aviso saía a cada venda e o log só dizia
    ``public_shelf.signature_failed``."""
    from shopman.shop.projections.catalog_context import BasicAvailability

    assert _real_signature(BasicAvailability("low_stock", 2, True)) == ("low_stock", 2, "2026-11-22")
    # Fora das últimas unidades, a quantidade não entra: vender um não muda o card.
    assert _real_signature(BasicAvailability("available", 30, True)) == ("available", None, "2026-11-22")


def test_assinatura_sem_venda_hoje_leva_o_dia_da_fornada():
    from datetime import date

    from shopman.shop.projections.catalog_context import BasicAvailability

    signature = _real_signature(
        BasicAvailability("planned_ok", 8, True), today_orderable=False, next_batch=date(2026, 11, 23)
    )
    assert signature == ("planned_ok", None, "2026-11-23")


# ── Uma régua para "acabando" (#3376) ────────────────────────────────


def _sku_no_dia(sku: str, *, pronto: int, vendido: int = 0, percent: int | None = None) -> None:
    """``pronto`` na vitrine agora, ``vendido`` já saiu hoje; ``percent`` é a % própria do SKU."""
    from shopman.offerman.models import Product
    from shopman.stockman.models import Move, Position, PositionKind
    from shopman.stockman.services.movements import StockMovements

    metadata = {} if percent is None else {"running_low_percent": percent}
    Product.objects.create(sku=sku, name=sku, base_price_q=500, is_sellable=True, metadata=metadata)
    vitrine, _ = Position.objects.get_or_create(
        ref="vitrine", defaults={"name": "Vitrine", "kind": PositionKind.PHYSICAL, "is_saleable": True}
    )
    quant = StockMovements.receive(pronto + vendido, sku, position=vitrine, reason="teste", kind=Move.Kind.MAKE)
    if vendido:
        StockMovements.issue(vendido, quant, reason="venda de teste", kind=Move.Kind.SELL)


def _canais(**margens: int) -> None:
    from shopman.shop.models import Channel, Shop

    Shop.load() or Shop.objects.create(name="Nelson")
    for ref, margem in margens.items():
        Channel.objects.create(ref=ref, name=ref, config={"stock": {"safety_margin": margem}})


@pytest.mark.django_db
def test_ultimas_unidades_e_a_porcentagem_do_sku_e_a_margem_maior_mostra_antes():
    """O limiar é do SKU (50% de 20 = 10); o que se compara é o teto de cada canal."""
    _canais(web=0, remoto=12)
    _sku_no_dia("BRIOCHE", pronto=20, percent=50)

    assert public_shelf.public_signature("BRIOCHE", channel_ref="web")[:2] == ("available", None)
    assert public_shelf.public_signature("BRIOCHE", channel_ref="remoto")[:2] == ("low_stock", 8)


@pytest.mark.django_db
def test_ultimas_unidades_mede_o_que_resta_contra_o_que_o_dia_teve():
    """Restam 4 de 20 do dia: no padrão da loja (20%), o limiar é 4. Sem venda, 4 de 4 não acaba."""
    _canais(web=0)
    _sku_no_dia("BAGUETE", pronto=4, vendido=16)
    _sku_no_dia("CIABATTA", pronto=4)

    assert public_shelf.public_signature("BAGUETE", channel_ref="web")[:2] == ("low_stock", 4)
    assert public_shelf.public_signature("CIABATTA", channel_ref="web")[:2] == ("available", None)


def test_o_canal_nao_tem_mais_numero_fixo_de_ultimas_unidades():
    from shopman.shop.config import ChannelConfig

    with pytest.raises(ValueError, match="chave desconhecida low_stock_threshold"):
        ChannelConfig.from_dict({"stock": {"low_stock_threshold": 5}})


@pytest.mark.django_db
def test_a_referencia_do_dia_nao_conta_a_fornada_de_amanha():
    """4 prontos hoje e 100 datados para amanhã: a referência é 4, e 20% de 4 = 1."""
    from datetime import timedelta

    from django.utils import timezone
    from shopman.stockman.models import Move, Position
    from shopman.stockman.services.movements import StockMovements

    from shopman.shop.services import running_low

    _canais(web=0)
    _sku_no_dia("FOCACCIA", pronto=4)
    vitrine = Position.objects.get(ref="vitrine")
    amanha = timezone.localdate() + timedelta(days=1)
    StockMovements.receive(100, "FOCACCIA", position=vitrine, target_date=amanha, reason="teste", kind=Move.Kind.MAKE)

    assert running_low.day_thresholds(["FOCACCIA"]) == {"FOCACCIA": 1}


@pytest.mark.django_db
def test_quantidade_fracionaria_trunca_para_unidades_inteiras():
    """1,000 recebido e 0,250 vendido: o saldo 0,750 e a saída truncam para 0, e o limiar é 0."""
    from decimal import Decimal

    from shopman.offerman.models import Product
    from shopman.stockman.models import Move, Position, PositionKind
    from shopman.stockman.services.movements import StockMovements

    from shopman.shop.services import running_low

    _canais(web=0)
    Product.objects.create(sku="QUEIJO", name="Queijo", unit="kg", base_price_q=9000, is_sellable=True)
    vitrine, _ = Position.objects.get_or_create(
        ref="vitrine", defaults={"name": "Vitrine", "kind": PositionKind.PHYSICAL, "is_saleable": True}
    )
    quant = StockMovements.receive(Decimal("1.000"), "QUEIJO", position=vitrine, reason="teste", kind=Move.Kind.MAKE)
    StockMovements.issue(Decimal("0.250"), quant, reason="venda de teste", kind=Move.Kind.SELL)

    assert running_low.day_thresholds(["QUEIJO"]) == {"QUEIJO": 0}


@pytest.mark.django_db
@pytest.mark.parametrize("leitura", ["quant", "percents_for", "left_today"])
def test_estoque_que_nao_responde_nao_derruba_a_vitrine(leitura):
    """Qualquer leitura da régua que falha vira log e nenhum limiar: o selo some, a tela segue."""
    from django.db import DatabaseError
    from shopman.stockman.models import Quant

    from shopman.shop.services import running_low

    _canais(web=0)
    _sku_no_dia("SONHO", pronto=4)
    if leitura == "quant":
        alvo = patch.object(Quant.objects, "filter", side_effect=DatabaseError("fora"))
    else:
        alvo = patch.object(running_low, leitura, side_effect=DatabaseError("fora"))
    with alvo:
        assert running_low.day_thresholds(["SONHO"]) == {}
    if leitura != "quant":  # sem Quant, nem o teto do canal se lê; a régua é que não pode derrubar
        with alvo:
            assert public_shelf.public_signature("SONHO", channel_ref="web")[:2] == ("available", None)
