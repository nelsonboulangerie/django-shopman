"""Lote da data já produzido: vende o que ficou livre dele, e a mais, ninguém (DEV-2026-2033).

Dono, 29/12/2026: "nem por remanejamento. As quantidades já estão consolidadas". É sobre quantidade
A MAIS: o pão que o lote tem e ninguém encomendou segue à venda para o dia dele, em toda porta. Uma
unidade acima disso não entra em nenhuma, nem com o PIN do gerente.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from django.utils import timezone
from shopman.craftsman import craft
from shopman.craftsman.models import Recipe
from shopman.offerman.models import Listing, ListingItem, Product, ProductComponent
from shopman.orderman.exceptions import ValidationError
from shopman.orderman.models import Order, Session
from shopman.stockman.models import Batch, Hold, Quant

from shopman.backstage.projections.pos import build_pos_schedule
from shopman.backstage.services import production
from shopman.shop.models import Channel
from shopman.shop.projections import catalog_context
from shopman.shop.services import availability, order_edit, pos, reschedule
from shopman.shop.services import stock as stock_service
from shopman.shop.services.pos_intent import PosIntentError
from shopman.shop.tests import test_pos_encomenda_acima_do_plano_bloqueia as plano
from shopman.shop.tests._payment import with_payment
from shopman.shop.tests.test_pos_encomenda_acima_do_plano_bloqueia import _cache_limpo, joyce  # noqa: F401
from shopman.shop.tests.test_pos_encomenda_sem_plano import grade  # noqa: F401
from shopman.shop.tests.test_pos_scheduled_order import balcao  # noqa: F401
from shopman.shop.tests.test_preorder_closed_store_commit import _commit

pytestmark = pytest.mark.django_db
RECUSAS = (PosIntentError, ValidationError, order_edit.EditRefused, reschedule.RescheduleRefused)


def _dia(n: int = 1):
    return timezone.localdate() + timedelta(days=n)


def _recusa(acao) -> str:
    """A frase da recusa, ou vazio quando vendeu."""
    try:
        acao()
    except RECUSAS as exc:
        return exc.message
    return ""


@pytest.fixture
def casa(grade, joyce, monkeypatch, django_capture_on_commit_callbacks):  # noqa: F811
    """PDV e Loja sobre o mesmo Croissant, solto e em caixa de dez, com 10 na vitrine de hoje."""
    monkeypatch.setattr(production, "check_finish_materials", lambda work_order: [])  # a ficha aqui não tem insumo
    # Vale até o dia seguinte, como a Tradição e o Ciabatta: assado hoje, é o pão de amanhã.
    Product.objects.filter(sku="CR").update(shelf_life_days=1)
    croissant = Product.objects.get(sku="CR")
    kit = Product.objects.create(sku="KIT", name="Caixa", base_price_q=8000, is_published=True, is_sellable=True)
    ProductComponent.objects.create(parent=kit, component=croissant, qty=Decimal("10"))
    Channel.objects.create(ref="web", name="Loja", is_active=True, config={})
    web = Listing.objects.create(ref="web", name="Loja", is_active=True)
    for listing, product in ((web, croissant), (web, kit), (Listing.objects.get(ref="pdv"), kit)):
        ListingItem.objects.create(listing=listing, product=product, price_q=900)

    def ja(acao):
        with django_capture_on_commit_callbacks(execute=True):
            return acao()

    class Casa:
        def planeja(self, qty, day):
            return ja(lambda: craft.plan(Recipe.objects.get(ref="ficha-cr"), qty, date=day, position_ref="loja"))

        def produz(self, wo, qty=42):
            """Pela tela da Produção: é o fechamento dela que grava o lote com a data dele."""
            wo.refresh_from_db()
            ja(lambda: production.apply_start(
                work_order_id=wo.pk, quantity=str(qty), actor="t", expected_rev=wo.rev, idempotency_key=f"i{wo.pk}",
            ))
            wo.refresh_from_db()
            ja(lambda: production.apply_finish(
                work_order_id=wo.pk, quantity=str(qty), actor="t", expected_rev=wo.rev, idempotency_key=f"f{wo.pk}",
                partition=[{"quantity": str(qty), "quality_grade_ref": "standard"}],
            ))

        def pedido(self, qty, day, *, sku="CR", chave="enc", pin=False) -> dict:
            payload = {**plano._encomenda(grade[1], qty=qty), "delivery_date": day.isoformat(), "client_request_id": chave}
            payload["items"][0].update({"sku": sku, "name": {"CR": "Croissant", "KIT": "Caixa"}[sku]})
            if pin:
                payload["manager_approval"] = plano._carimbo(joyce, grade[0], plano._review(grade[0], dict(payload)))
            return payload

        def pdv(self, payload) -> Order:
            return Order.objects.get(ref=ja(lambda: plano._fechar(grade[0], payload)).order_ref)

        def loja(self, qty, day, *, sku="CR"):
            item = {"line_id": "L1", "sku": sku, "name": "Item", "qty": qty, "unit_price_q": 900}
            data = with_payment("web", {"delivery_date": day.isoformat()})
            Session.objects.create(session_key="S", channel_ref="web", state="open", rev=1, items=[item], data=data)
            return _commit("S", "web", "KEY-S")

        def edita(self, order, qty):
            line = {**order_edit.product_lines(order)[0], "qty": qty}
            return order_edit.edit(order, lines=[line], actor="t", approved_by=joyce, notify_customer=False)

        def avisos(self, payload) -> str:
            return " ".join(w["message"] for w in plano._review(grade[0], payload).warnings)

    return Casa()


#: Lote de 42 com 10 já encomendados: restam 32 (na remarcação, 42: o pedido que chega vem de outro dia).
VALIDADE = {"dura um dia": 1, "só no dia em que sai": 0}
PORTAS = {"pdv": (32, 33), "pdv-caixa": (3, 4), "loja": (32, 33), "loja-caixa": (3, 4), "edicao": (42, 43), "remarcacao": (42, 43)}


def _abre_a_porta(casa, porta, qty, *, validade=1) -> str:
    """Lote de 42 para amanhã, produzido depois de o pedido "antes" entrar; tenta ``qty`` pela porta.

    O lote de depois de amanhã também já saiu, e o pão dele valeria amanhã: ninguém o leva por isso.
    """
    Product.objects.filter(sku="CR").update(shelf_life_days=validade)
    casa.produz(casa.planeja(20, _dia(2)), 20)
    lote = casa.planeja(42, _dia())
    remarca = porta == "remarcacao"
    aberto = casa.pdv(casa.pedido(qty if remarca else 10, _dia(3 if remarca else 1), chave="antes"))
    casa.produz(lote)
    return _recusa({
        "pdv": lambda: casa.pdv(casa.pedido(qty, _dia())),
        "pdv-caixa": lambda: casa.pdv(casa.pedido(qty, _dia(), sku="KIT")),
        "loja": lambda: casa.loja(qty, _dia()),
        "loja-caixa": lambda: casa.loja(qty, _dia(), sku="KIT"),
        "edicao": lambda: casa.edita(aberto, qty),
        "remarcacao": lambda: reschedule.reschedule(aberto, date=_dia().isoformat(), slot="", actor="t", notify=False),
    }[porta])


@pytest.mark.parametrize("validade", VALIDADE.values(), ids=VALIDADE)
@pytest.mark.parametrize("porta", PORTAS)
def test_vende_ate_o_que_o_lote_tem_livre(casa, porta, validade):
    cabe, _passa = PORTAS[porta]

    assert _abre_a_porta(casa, porta, cabe, validade=validade) == ""

    amanha = Hold.objects.filter(sku="CR", target_date=_dia()).active()
    vendido = sum(hold.quantity for hold in amanha)
    assert vendido == (40 if "caixa" in porta else 42)
    assert not amanha.filter(quant=None).exists(), "tudo preso ao pão que existe, nada a produzir"


@pytest.mark.parametrize("validade", VALIDADE.values(), ids=VALIDADE)
@pytest.mark.parametrize("porta", PORTAS)
def test_uma_a_mais_que_o_livre_ninguem_vende(casa, porta, validade):
    _cabe, passa = PORTAS[porta]
    resta = {"edicao": "restam 32 além do que este pedido já tem", "remarcacao": "restam 42"}.get(porta, "restam 32")

    frase = _abre_a_porta(casa, porta, passa, validade=validade)

    nome = "Item" if porta == "loja" else "Croissant"
    assert f"O lote de {nome} de {_dia():%d/%m} já foi produzido e {resta}. Diminua a quantidade ou combine outra data." in frase
    assert Order.objects.count() == 1
    assert not Hold.objects.filter(sku="CR", target_date=_dia(), quant=None).active().exists()


def test_nem_com_o_pin_do_gerente(casa):
    """A liberação acima do plano, assinada com o lote em aberto, não vale depois de ele sair."""
    lote = casa.planeja(42, _dia())
    casa.pdv(casa.pedido(10, _dia(), chave="antes"))
    assinado = casa.pedido(60, _dia(), pin=True)
    casa.produz(lote)

    assert "já foi produzido e restam 32." in _recusa(lambda: casa.pdv(assinado))
    assert Order.objects.count() == 1


def test_sem_nada_livre_a_frase_so_diz_que_o_lote_saiu(casa):
    lote = casa.planeja(42, _dia())
    casa.pdv(casa.pedido(42, _dia(), chave="antes"))
    casa.produz(lote)

    frase = f"O lote de Croissant de {_dia():%d/%m} já foi produzido. Combine outra data."
    assert _recusa(lambda: casa.pdv(casa.pedido(1, _dia()))) == frase
    assert frase in casa.avisos(casa.pedido(1, _dia()))
    assert "CR" in build_pos_schedule(delivery_date=_dia().isoformat(), skus=["CR"])["sold_out_skus"]


def test_remarcar_pedido_que_nunca_reservou_segue_a_mesma_conta(casa):
    lote = casa.planeja(42, _dia())
    aberto = casa.pdv(casa.pedido(43, _dia(2), chave="antes"))
    data = dict(aberto.data)
    data.pop("hold_ids")
    Order.objects.filter(pk=aberto.pk).update(data=data)
    casa.produz(lote)

    assert "restam 42" in _recusa(
        lambda: reschedule.reschedule(aberto, date=_dia().isoformat(), slot="", actor="t", notify=False)
    )


@pytest.mark.parametrize("validade", VALIDADE.values(), ids=VALIDADE)
def test_as_telas_dizem_o_mesmo_numero_antes_de_fechar(casa, validade):
    Product.objects.filter(sku="CR").update(shelf_life_days=validade)
    casa.produz(casa.planeja(42, _dia()))
    casa.produz(casa.planeja(20, _dia(2)), 20)
    grade_do_dia = build_pos_schedule(delivery_date=_dia().isoformat(), skus=["CR"])

    assert "CR" not in grade_do_dia["sold_out_skus"] and "CR" not in grade_do_dia["unplanned_skus"]
    for sku, cabe, passa in (("CR", 42, 43), ("KIT", 4, 5)):
        assert "Croissant" not in casa.avisos(casa.pedido(cabe, _dia(), sku=sku))
        assert "O lote de Croissant" in casa.avisos(casa.pedido(passa, _dia(), sku=sku))
        assert availability.check(sku, cabe, channel_ref="web", target_date=_dia())["ok"]
        assert not availability.check(sku, passa, channel_ref="web", target_date=_dia())["ok"]
        assert not availability.reserve(sku, passa, session_key="S", channel_ref="web", target_date=_dia())["ok"]
        assert availability.reserve(sku, cabe, session_key="S", channel_ref="web", target_date=_dia())["ok"]
        Hold.objects.filter(metadata__reference="S").delete()


def test_a_sobra_de_hoje_nao_conta_para_amanha(casa):
    """Dez croissants na vitrine de hoje e um lote de hoje já pronto: para amanhã, só o lote de amanhã."""
    casa.produz(casa.planeja(30, _dia(0)), 30)
    casa.produz(casa.planeja(5, _dia()), 5)

    assert "restam 5." in _recusa(lambda: casa.pdv(casa.pedido(6, _dia())))
    assert _recusa(lambda: casa.pdv(casa.pedido(5, _dia()))) == ""


def test_pedido_que_ja_existe_nao_perde_nada(casa):
    lote = casa.planeja(42, _dia())
    payload = casa.pedido(60, _dia(), pin=True)
    order = casa.pdv(dict(payload))
    casa.produz(lote, 60)

    assert _recusa(lambda: casa.pdv(casa.pedido(1, _dia(), chave="nova"))), "o lote saiu e está todo prometido"
    assert casa.pdv(dict(payload)).ref == order.ref
    assert _recusa(lambda: order_edit.edit(order, notes="sem sacola", actor="t", notify_customer=False)) == ""
    assert _recusa(lambda: casa.edita(order, 59)) == ""


def test_hoje_e_lote_parte_planejado_seguem_como_antes(casa):
    casa.produz(casa.planeja(42, _dia(0)))
    casa.produz(casa.planeja(30, _dia()), 30)
    casa.planeja(20, _dia())

    assert _recusa(lambda: casa.pdv(casa.pedido(60, _dia(0), chave="hoje"))) == ""
    assert "acima do plano" not in casa.avisos(casa.pedido(20, _dia()))
    assert _recusa(lambda: casa.pdv(casa.pedido(21, _dia()))), "vale o plano (20), sem somar as 30 produzidas"
    assert _recusa(lambda: casa.pdv(casa.pedido(20, _dia()))) == ""


def test_a_caixa_que_nao_se_monta_aparece_esgotada(casa):
    casa.produz(casa.planeja(42, _dia()))
    casa.pdv(casa.pedido(32, _dia(), chave="antes"))
    assert "KIT" not in build_pos_schedule(delivery_date=_dia().isoformat(), skus=["KIT"])["sold_out_skus"]

    casa.pdv(casa.pedido(1, _dia(), chave="outro"))

    esgotados = build_pos_schedule(delivery_date=_dia().isoformat(), skus=["KIT"])["sold_out_skus"]
    assert "KIT" in esgotados and "CR" not in esgotados, "restam 9: vende solto, e a caixa leva dez"


@pytest.mark.parametrize("validade", VALIDADE.values(), ids=VALIDADE)
def test_entre_a_revisao_e_a_gravacao_o_livre_se_mede_de_novo(casa, monkeypatch, validade):
    """Duas vendas de 30 num lote de 42: a que grava depois não passa, mesmo que as duas tenham começado juntas."""
    Product.objects.filter(sku="CR").update(shelf_life_days=validade)
    casa.produz(casa.planeja(42, _dia()))
    confere, vez = pos._validate_schedule, []

    def outra_grava_antes(payload):
        if not vez:
            vez.append(1)
            casa.pdv(casa.pedido(30, _dia(), chave="outra"))
        confere(payload)

    monkeypatch.setattr(pos, "_validate_schedule", outra_grava_antes)

    assert "já foi produzido e restam 12." in _recusa(lambda: casa.pdv(casa.pedido(30, _dia())))
    assert Order.objects.count() == 1


def test_o_lote_que_sai_menor_antes_da_gravacao_vale(casa, monkeypatch):
    lote, confere = casa.planeja(42, _dia()), pos._validate_schedule

    def sai_antes(payload):
        casa.produz(lote, 20)
        confere(payload)

    monkeypatch.setattr(pos, "_validate_schedule", sai_antes)

    assert "restam 20." in _recusa(lambda: casa.pdv(casa.pedido(30, _dia())))


@pytest.mark.parametrize("validade", VALIDADE.values(), ids=VALIDADE)
def test_a_entrega_da_baixa_no_pao_do_lote(casa, validade):
    """O item que só vale no dia em que sai, assado na véspera, também sai do estoque quando o pedido é entregue."""
    Product.objects.filter(sku="CR").update(shelf_life_days=validade)
    casa.produz(casa.planeja(42, _dia()))
    order = casa.pdv(casa.pedido(30, _dia()))
    assert _recusa(lambda: casa.edita(order, 29)) == ""
    order.refresh_from_db()

    stock_service.fulfill(order)

    lote = Batch.objects.get(sku="CR", production_date=_dia())
    assert sum(quant.quantity for quant in Quant.objects.filter(sku="CR", batch=lote.ref)) == 13


def test_a_sacola_que_esperava_o_lote_leva_o_pao_dele(casa):
    """O lote sai com a sacola aberta e o resto todo prometido: o que ela guardava continua dela."""
    lote = casa.planeja(42, _dia())
    assert availability.reserve("CR", 5, session_key="S", channel_ref="web", target_date=_dia())["ok"]
    casa.pdv(casa.pedido(37, _dia(), chave="antes"))
    casa.produz(lote)

    assert _recusa(lambda: casa.loja(5, _dia())) == ""


def test_a_vaga_no_lote_que_saiu_menor_nao_vira_pao(casa):
    """A sacola guardava 5 de um lote de 8, e saíram 3: leitura e envio dizem 3."""
    lote = casa.planeja(8, _dia())
    assert availability.reserve("CR", 5, session_key="S", channel_ref="web", target_date=_dia())["ok"]
    casa.produz(lote, 3)

    leitura = catalog_context.orderable_for_skus(["CR"], channel_ref="web", session_key="S", target_date=_dia())["CR"]
    assert leitura["total_promisable"] == 3
    assert "já foi produzido e restam 3." in _recusa(lambda: casa.loja(5, _dia()))
    Session.objects.filter(session_key="S").delete()
    assert _recusa(lambda: casa.loja(3, _dia())) == ""
