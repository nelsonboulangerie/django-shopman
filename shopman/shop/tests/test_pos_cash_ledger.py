"""O shop grava a venda no livro-caixa (WP-3 do CASHMAN-PLAN, ADR-022).

Toda venda no terminal escreve UMA linha ``sale`` no livro do turno aberto do
operador: ``amount_q`` é o efeito em dinheiro na gaveta (zero para pix, cartão,
external e entrega paga na porta), ``payment_ref`` aponta o intent do dinheiro
no Payman, e o payload guarda método, recebido, troco e os intents por método.
Cancelar grava ``refund`` na gaveta de quem devolve; o acerto de entrega grava
``cod_settled`` na gaveta de quem recebeu. Nada disso é etiqueta no pedido.
"""

from __future__ import annotations

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import override_settings
from django.utils import timezone
from shopman.cashman import Entry
from shopman.cashman import services as cash
from shopman.orderman.models import Order
from shopman.payman import PaymentService
from shopman.payman.models import PaymentIntent

from shopman.shop.models import Channel, Shop
from shopman.shop.services import operator_orders
from shopman.shop.services import pos as pos_service
from shopman.shop.services.pos_intent import PosIntentError

pytestmark = pytest.mark.django_db

# O duplo-submit simultâneo se defende com `select_for_update` numa linha de
# `IdempotencyKey`, e trava de linha é coisa que só existe em banco de verdade:
# em SQLite as duas threads se estrangulam com "database table is locked" e o
# teste falha por limitação do banco, não por defeito do código. Mesmo idioma do
# `test_directive_dedupe` e dos outros testes de corrida do repositório.
requires_postgres = pytest.mark.skipif(
    "sqlite" in settings.DATABASES["default"]["ENGINE"],
    reason="Requires PostgreSQL for real concurrency testing",
)

_MOCK_ADAPTERS = override_settings(
    SHOPMAN_PAYMENT_ADAPTERS={
        "pix": "shopman.shop.adapters.payment_mock",
        "card": "shopman.shop.adapters.payment_mock",
        "cash": None,
        "external": None,
    }
)

_EFI_SANDBOX_ADAPTERS = override_settings(
    SHOPMAN_PAYMENT_ADAPTERS={
        "pix": "shopman.shop.adapters.payment_efi",
        "card": "shopman.shop.adapters.payment_stripe",
        "cash": None,
        "external": None,
    },
    SHOPMAN_EFI={
        "sandbox": True,
        "client_id": "",
        "client_secret": "",
        "certificate_path": "",
        "pix_key": "",
    },
)


class _Counter:
    """Um balcão: canal PDV, um item, um operador com turno aberto e fundo de R$ 100."""

    def __init__(self):
        from shopman.offerman.models import Product

        Shop.objects.create(name="Test Shop", brand_name="Test")
        Channel.objects.create(
            ref="pdv",
            name="PDV",
            is_active=True,
            config={
                "confirmation": {"mode": "immediate"},
                "payment": {"method": "cash", "timing": "external"},
                "stock": {"check_on_commit": False},
            },
        )
        Product.objects.create(sku="PAO", name="Pão", base_price_q=1200, is_published=True, is_sellable=True)
        self.operator = get_user_model().objects.create_user(username="marina", password="x")
        self.shift = cash.open_shift(operator=self.operator, float_q=10000)

    def close(self, *, client_request_id: str, shift=None, operator=None, **overrides):
        payload = {
            "items": [{"sku": "PAO", "name": "Pão", "qty": 1, "unit_price_q": 1200}],
            "customer_name": "Cliente",
            "payment_method": "cash",
            "client_request_id": client_request_id,
            "cash_shift_id": (shift or self.shift).pk,
        }
        payload.update(overrides)
        operator = operator or self.operator
        if "expected_total_q" not in payload:
            review = pos_service.review_sale(
                channel_ref="pdv",
                payload=payload,
                operator_username=operator.username,
            )
            payload["expected_total_q"] = review.total_q
        return pos_service.close_sale(
            channel_ref="pdv",
            payload=payload,
            actor=f"pos:{operator.username}",
            operator_username=operator.username,
        )

    def sale_lines(self, shift=None):
        return list(Entry.objects.filter(shift=shift or self.shift, kind=Entry.Kind.SALE).order_by("id"))


@pytest.fixture
def counter():
    return _Counter()


def _encomenda(**extra) -> dict:
    """O modo Encomendas: o único em que o PDV cobra por link (`link_requires_order_mode`)."""
    from shopman.guestman.models import Customer

    customer, _ = Customer.objects.get_or_create(ref="JORGE", defaults={"first_name": "Jorge"})
    return {
        "sales_mode": "order",
        "customer_ref": customer.ref,
        "fulfillment_type": "pickup",
        "delivery_date": timezone.localdate().isoformat(),
        **extra,
    }


# ── A linha `sale` ────────────────────────────────────────────────────────


def test_venda_em_dinheiro_grava_uma_linha_com_o_efeito_na_gaveta(counter):
    """Cliente entrega R$ 20 por R$ 12: entra R$ 12 na gaveta; troco fica no payload."""
    result = counter.close(
        client_request_id="c1",
        payment_tenders=[{"method": "cash", "amount_q": 2000, "collection": "terminal"}],
        tendered_q=2000,
    )

    (line,) = counter.sale_lines()
    intent = PaymentIntent.objects.get(order_ref=result.order_ref)
    assert line.amount_q == 1200
    assert line.order_ref == result.order_ref
    assert line.payment_ref == intent.ref
    assert line.operator == counter.operator
    assert line.payload["method"] == "cash"
    assert line.payload["received_q"] == 2000
    assert line.payload["change_q"] == 800
    assert line.payload["intents"] == {"cash": intent.ref}
    assert cash.balance(counter.shift) == 11200


@_MOCK_ADAPTERS
def test_venda_em_pix_passa_pelo_turno_sem_tocar_na_gaveta(counter):
    """Pix sozinho vai ao gateway; a linha existe (a venda é deste turno) com efeito zero."""
    result = counter.close(client_request_id="c2", payment_method="pix")

    (line,) = counter.sale_lines()
    order = Order.objects.get(ref=result.order_ref)
    assert line.amount_q == 0
    assert line.payload["method"] == "pix"
    assert line.payment_ref == order.data["payment"]["intent_ref"]
    assert cash.balance(counter.shift) == 10000
    # O PDV recebe o que exibir (QR do mock).
    assert result.payment.get("method") == "pix"


@_EFI_SANDBOX_ADAPTERS
def test_pix_acima_do_limite_e_bloqueado_antes_de_pedido_e_retry_em_dinheiro_funciona(counter):
    review = pos_service.review_sale(
        channel_ref="pdv",
        payload={
            "items": [{"sku": "PAO", "name": "Pão", "qty": 1, "unit_price_q": 1200}],
            "customer_name": "Cliente",
            "payment_method": "pix",
            "client_request_id": "pix-limit-retry",
            "cash_shift_id": counter.shift.pk,
        },
        operator_username=counter.operator.username,
    )
    warning = next(item for item in review.warnings if item["code"] == "pix_test_amount_limit")
    assert warning["context"]["current_amount_q"] == 1200
    assert warning["context"]["max_amount_q"] == 1000

    with pytest.raises(PosIntentError) as caught:
        counter.close(client_request_id="pix-limit-retry", payment_method="pix")

    assert caught.value.code == "pix_test_amount_limit"
    assert caught.value.context["actions"] == ["change_payment_method", "edit_cart"]
    assert not Order.objects.exists()
    assert not counter.sale_lines()

    result = counter.close(client_request_id="pix-limit-retry", payment_method="cash")
    assert Order.objects.filter(ref=result.order_ref).count() == 1
    assert len(counter.sale_lines()) == 1


@_EFI_SANDBOX_ADAPTERS
@pytest.mark.parametrize(
    ("delivery_fee_q", "effective_total_q", "blocked"),
    [(99, 999, False), (100, 1000, False), (101, 1001, True)],
)
def test_pos_pix_boundary_uses_composed_discount_and_delivery_total(
    counter,
    delivery_fee_q,
    effective_total_q,
    blocked,
):
    payload = {
        "items": [{
            "sku": "PAO",
            "name": "Pão",
            "qty": 1,
            "unit_price_q": 1200,
            "discount": {"type": "fixed", "value": 3, "reason": "cortesia"},
        }],
        "fulfillment_type": "delivery",
        "delivery_address": "Rua Teste, 1 - Centro",
        "delivery_address_structured": {"neighborhood": "Centro"},
        "delivery_fee_override_q": delivery_fee_q,
        "customer_name": "Cliente",
        "customer_phone": "+5543999990001",
        "payment_method": "pix",
        "client_request_id": f"pix-composed-{effective_total_q}",
        "cash_shift_id": counter.shift.pk,
    }

    review = pos_service.review_sale(
        channel_ref="pdv",
        payload=payload,
        operator_username=counter.operator.username,
    )
    payload["expected_total_q"] = review.total_q

    assert review.subtotal_q == 1200
    assert review.discount_q == 300
    assert review.delivery_fee_q == delivery_fee_q
    assert review.total_q == effective_total_q
    warnings = [item["code"] for item in review.warnings]
    assert ("pix_test_amount_limit" in warnings) is blocked
    if blocked:
        with pytest.raises(PosIntentError) as caught:
            pos_service.close_sale(
                channel_ref="pdv",
                payload=payload,
                actor=f"pos:{counter.operator.username}",
                operator_username=counter.operator.username,
            )
        assert caught.value.context["current_amount_q"] == effective_total_q
        assert not Order.objects.exists()


@_EFI_SANDBOX_ADAPTERS
def test_pix_misto_e_bloqueado_antes_do_commit(counter):
    payload = {
        "items": [{"sku": "PAO", "name": "Pão", "qty": 1, "unit_price_q": 1200}],
        "customer_name": "Cliente",
        "payment_method": "mixed",
        "payment_tenders": [
            {"method": "pix", "amount_q": 1000, "collection": "terminal"},
            {"method": "cash", "amount_q": 200, "collection": "terminal"},
        ],
        "client_request_id": "pix-mixed-limit",
        "cash_shift_id": counter.shift.pk,
    }

    review = pos_service.review_sale(
        channel_ref="pdv",
        payload=payload,
        operator_username=counter.operator.username,
    )
    assert any(item["code"] == "pix_test_mixed_payment_unsupported" for item in review.warnings)

    with pytest.raises(PosIntentError) as caught:
        counter.close(
            client_request_id="pix-mixed-limit",
            payment_method="mixed",
            payment_tenders=payload["payment_tenders"],
        )
    assert caught.value.code == "pix_test_mixed_payment_unsupported"
    assert not Order.objects.exists()
    assert not counter.sale_lines()


@pytest.mark.parametrize("forma", ["credit", "debit"])
def test_venda_so_em_cartao_do_balcao_liquida_sem_gateway(counter, forma):
    """⚠️ O BURACO SILENCIOSO DE RECEITA que este teste existe para impedir.

    Crédito e débito do balcão não passam por gateway: a maquininha é física, o
    cartão é passado fora do sistema e o operador atesta o que aconteceu. Isso só
    funciona porque os dois estão em ``PaymentIntent.METHODS_WITHOUT_GATEWAY``.

    Sem essa entrada, o desastre é mudo: ``gateway_only`` não casa (a forma não é
    pix nem card), a venda cai no ramo do terminal, e lá o ``PaymentService`` vê
    um método "de gateway" fora de venda mista e PULA o intent. A venda commita,
    a linha ``sale`` é gravada com ``amount_q`` zero — e não existe
    ``PaymentIntent`` nenhum. O dinheiro some do Payman, do fechamento de turno e
    do B.I., sem erro, sem alerta, sem nada na tela. O estorno viraria no-op pelo
    mesmo motivo.

    Por isso o teste afirma as DUAS coisas: a gaveta não se mexe (não é dinheiro)
    E o intent existe capturado (a receita foi registrada).
    """
    result = counter.close(
        client_request_id=f"cartao-{forma}",
        payment_tenders=[{"method": forma, "amount_q": 1200, "collection": "terminal"}],
    )

    (line,) = counter.sale_lines()
    intent = PaymentIntent.objects.get(order_ref=result.order_ref)

    # A gaveta não se mexe: cartão não é dinheiro em espécie.
    assert line.amount_q == 0
    assert cash.balance(counter.shift) == 10000
    # Mas a RECEITA existe, e aponta para o intent — é isto que somia.
    assert line.payload["method"] == forma
    assert line.payload["intents"] == {forma: intent.ref}
    assert line.payment_ref == intent.ref
    assert intent.method == forma
    assert intent.status == PaymentIntent.Status.CAPTURED
    assert intent.gateway == ""
    # E nenhuma prova remota é oferecida ao operador: não há QR nem link para
    # mostrar, porque não houve cobrança remota nenhuma.
    assert not result.payment.get("checkout_url")


def test_venda_mista_e_uma_linha_com_o_dinheiro_e_todos_os_intents(counter):
    result = counter.close(
        client_request_id="c3",
        payment_tenders=[
            {"method": "cash", "amount_q": 500, "collection": "terminal"},
            {"method": "external", "amount_q": 700, "collection": "terminal"},
        ],
    )

    (line,) = counter.sale_lines()
    intents = {i.method: i for i in PaymentIntent.objects.filter(order_ref=result.order_ref)}
    assert line.amount_q == 500
    assert line.payment_ref == intents["cash"].ref
    assert line.payload["method"] == "mixed"
    assert line.payload["intents"] == {"cash": intents["cash"].ref, "external": intents["external"].ref}
    assert cash.balance(counter.shift) == 10500


def test_venda_mista_com_nota_maior_registra_o_troco_que_o_operador_devolveu(counter):
    """Cartão R$ 7 + nota de R$ 20 por R$ 12: entram R$ 5, voltam R$ 15 de troco.

    O acerto abate o excedente da linha de dinheiro (é dela que sai o troco), e
    era só isso que sobrava: o pedido guardava `cash 500` e mais nada. A tela
    prometia troco, o registro não sabia de troco nenhum — recibo, gestor e
    leitura do turno mostravam uma venda de R$ 5 sem devolução. Agora o valor em
    mão e o troco ficam gravados, e a gaveta segue com o EFEITO LÍQUIDO.
    """
    result = counter.close(
        client_request_id="c3b",
        payment_tenders=[
            {"method": "external", "amount_q": 700, "collection": "terminal"},
            {"method": "cash", "amount_q": 2000, "collection": "terminal"},
        ],
    )

    payment = Order.objects.get(ref=result.order_ref).data["payment"]
    assert payment["tendered_q"] == 2000
    assert payment["change_q"] == 1500
    assert payment["cash_received_q"] == 500

    (line,) = counter.sale_lines()
    assert line.amount_q == 500
    assert line.payload["received_q"] == 2000
    assert line.payload["change_q"] == 1500
    assert cash.balance(counter.shift) == 10500


def test_pix_numa_venda_mista_e_atestado_no_balcao(counter):
    """Pix dentro de mista não passa por gateway (QR estático): o intent nasce
    atestado, e a reconciliação vê que foi o balcão, não o gateway.

    P1-7: o atestado é um GESTO, com autor e hora. O operador confirma "Recebi o
    Pix" (``pix_confirmed``) e o servidor carimba quem e quando na linha do
    pedido e no intent; a palavra solta não liquida mais nada.
    """
    result = counter.close(
        client_request_id="c4",
        payment_tenders=[
            {"method": "cash", "amount_q": 200, "collection": "terminal"},
            {"method": "pix", "amount_q": 1000, "collection": "terminal", "pix_confirmed": True},
        ],
    )

    pix = PaymentIntent.objects.get(order_ref=result.order_ref, method="pix")
    assert pix.status == PaymentIntent.Status.CAPTURED
    assert pix.gateway == ""
    assert pix.gateway_data["asserted_at_terminal"] is True
    assert pix.gateway_data["pix_confirmed_by"] == "marina"
    assert pix.gateway_data["pix_confirmed_at"]
    order = Order.objects.get(ref=result.order_ref)
    (pix_line,) = [t for t in order.data["payment"]["tenders"] if t["method"] == "pix"]
    assert pix_line["pix_confirmed_by"] == "marina"
    assert pix_line["pix_confirmed_at"]
    assert pix_line["amount_q"] == 1000
    (line,) = counter.sale_lines()
    assert line.amount_q == 200


def test_pix_numa_venda_mista_sem_confirmacao_e_recusado_antes_do_commit(counter):
    """P1-7: Pix no misto não liquida pela palavra do operador.

    Sem o gesto "Recebi o Pix", o servidor recusa antes de nascer pedido, intent
    ou linha no livro do turno. O dinheiro da outra linha não segura a venda.
    """
    with pytest.raises(PosIntentError) as caught:
        counter.close(
            client_request_id="c4-sem-gesto",
            payment_tenders=[
                {"method": "cash", "amount_q": 200, "collection": "terminal"},
                {"method": "pix", "amount_q": 1000, "collection": "terminal"},
            ],
        )

    assert caught.value.code == "pix_mixed_unconfirmed"
    assert caught.value.field == "payment_tenders.1.pix_confirmed"
    assert caught.value.focus == "payment"
    assert "—" not in caught.value.message + caught.value.recovery
    assert not Order.objects.exists()
    assert not PaymentIntent.objects.exists()
    assert counter.sale_lines() == []


def test_pix_dividido_sozinho_continua_indo_ao_gateway_sem_gesto(counter):
    """Dividir a conta só em Pix não é misto: é Pix da venda inteira, pelo gateway."""
    with _MOCK_ADAPTERS:
        result = counter.close(
            client_request_id="c4-pix-dividido",
            payment_tenders=[
                {"method": "pix", "amount_q": 600, "collection": "terminal"},
                {"method": "pix", "amount_q": 600, "collection": "terminal"},
            ],
        )
    order = Order.objects.get(ref=result.order_ref)
    assert order.data["payment"].get("intent_ref")
    assert not PaymentIntent.objects.filter(order_ref=result.order_ref, gateway="").exists()


def test_entrega_paga_na_porta_e_venda_deste_turno_sem_dinheiro_ainda(counter):
    result = counter.close(
        client_request_id="c5",
        fulfillment_type="delivery",
        payment_collection="on_delivery",
        delivery_address="Rua das Flores, 1",
        customer_phone="+5543999990001",
    )

    (line,) = counter.sale_lines()
    assert line.amount_q == 0
    assert line.payload["collection"] == "on_delivery"
    assert line.payment_ref == ""
    assert not PaymentIntent.objects.filter(order_ref=result.order_ref).exists()


def test_repetir_a_venda_nao_duplica_a_linha(counter):
    first = counter.close(client_request_id="c6", tendered_q=1200)
    second = counter.close(client_request_id="c6", tendered_q=1200)

    assert first.order_ref == second.order_ref
    assert len(counter.sale_lines()) == 1


# ── Sem turno não há venda; e o pedido não carrega etiqueta de turno ─────


def test_sem_turno_aberto_a_venda_e_recusada_antes_do_commit(counter):
    other = get_user_model().objects.create_user(username="sem-turno", password="x")
    before = Order.objects.count()

    with pytest.raises(PosIntentError) as exc:
        counter.close(client_request_id="c7", cash_shift_id=None, operator=other)
    assert exc.value.code == "cash_shift_required"
    assert exc.value.status == 409
    assert Order.objects.count() == before


def test_turno_fechado_tambem_recusa(counter):
    cash.close_shift(counter.shift, counted_q=10000, actor=counter.operator)
    with pytest.raises(PosIntentError) as exc:
        counter.close(client_request_id="c8")
    assert exc.value.code == "cash_shift_required"


def test_o_pedido_nao_carrega_etiqueta_de_turno(counter):
    """A atribuição da venda ao turno É a linha do livro; o pedido só sabe o terminal."""
    result = counter.close(
        client_request_id="c9",
        payment_tenders=[{"method": "cash", "amount_q": 1200, "collection": "terminal"}],
        pos_terminal_ref="pdv-main",
    )

    order = Order.objects.get(ref=result.order_ref)
    assert "cash_shift_id" not in (order.data.get("pos") or {})
    assert order.data["pos"]["terminal_ref"] == "pdv-main"
    for tender in order.data["payment"]["tenders"]:
        assert "cash_shift_id" not in tender


# ── Devolução: o dinheiro sai da gaveta de agora ─────────────────────────


def test_cancelar_venda_em_dinheiro_grava_refund_na_gaveta_de_quem_devolve(counter, django_capture_on_commit_callbacks):
    result = counter.close(client_request_id="c10", tendered_q=1200)
    (sale_line,) = counter.sale_lines()

    with django_capture_on_commit_callbacks(execute=True):
        pos_service.cancel_recent_order(order_ref=result.order_ref, actor="pos:marina")

    refund = Entry.objects.get(shift=counter.shift, kind=Entry.Kind.REFUND)
    assert refund.amount_q == -1200
    assert refund.parent == sale_line
    assert refund.order_ref == result.order_ref
    assert refund.payment_ref == sale_line.payment_ref
    assert cash.balance(counter.shift) == 10000
    intent = PaymentService.get(sale_line.payment_ref)
    assert intent.status == PaymentIntent.Status.REFUNDED


def test_devolver_por_outro_turno_aponta_a_venda_mas_nao_o_parent(counter, django_capture_on_commit_callbacks):
    """O turno da venda já fechou e a gaveta reabriu: o dinheiro sai do turno de
    AGORA; ``parent`` só liga linhas do mesmo livro, então fica vazio e o
    ``order_ref`` liga as duas.

    Antes o teste abria uma segunda gaveta e contava com a devolução cair nela
    por ordem alfabética: era o silêncio da DEV-2026-1247 (com duas gavetas, a
    venda sem gaveta registrada agora recusa; ver ``test_estorno_gaveta_ambigua``).
    """
    result = counter.close(client_request_id="c11", tendered_q=1200)
    manager = get_user_model().objects.create_user(username="pablo", password="x")
    cash.close_shift(counter.shift, counted_q=11200, actor=counter.operator)

    other_shift = cash.open_shift(operator=manager, float_q=0)

    with django_capture_on_commit_callbacks(execute=True):
        pos_service.cancel_recent_order(order_ref=result.order_ref, actor="pos:pablo")

    refund = Entry.objects.get(kind=Entry.Kind.REFUND)
    assert refund.shift == other_shift
    assert refund.parent is None
    assert cash.balance(other_shift) == -1200
    assert cash.balance(counter.shift) == 11200


def test_devolver_dinheiro_com_a_GAVETA_fechada_e_recusado_e_o_pedido_fica(counter):
    """Dinheiro não sai de gaveta fechada — senão sairia sem linha no livro.

    O teste exigia "operador sem turno", de quando o turno era da pessoa: bastava
    outro usuário pedir o cancelamento para cair na recusa. Agora a pergunta é
    sobre a GAVETA, e quem a responde é o estado dela — por isso o turno é
    fechado aqui antes de tentar. Com a gaveta aberta, qualquer pessoa do balcão
    devolve, e é assim que o balcão funciona.
    """
    from shopman.cashman import services as cash
    from shopman.cashman.models import Terminal

    result = counter.close(client_request_id="c12", tendered_q=1200)
    operador = get_user_model().objects.create_user(username="sem-turno", password="x")
    turno = cash.open_shift_for_terminal(Terminal.default())
    cash.close_shift(turno, counted_q=0, actor=operador)

    with pytest.raises(ValueError, match="Abra o caixa"):
        pos_service.cancel_recent_order(order_ref=result.order_ref, actor="pos:sem-turno")

    assert Order.objects.get(ref=result.order_ref).status != Order.Status.CANCELLED
    assert not Entry.objects.filter(kind=Entry.Kind.REFUND).exists()


@_MOCK_ADAPTERS
def test_cancelar_venda_em_pix_nao_precisa_de_turno_nem_mexe_na_gaveta(counter, django_capture_on_commit_callbacks):
    result = counter.close(client_request_id="c13", payment_method="pix")
    get_user_model().objects.create_user(username="sem-turno", password="x")

    with django_capture_on_commit_callbacks(execute=True):
        pos_service.cancel_recent_order(order_ref=result.order_ref, actor="pos:sem-turno")

    assert Order.objects.get(ref=result.order_ref).status == Order.Status.CANCELLED
    assert not Entry.objects.filter(kind=Entry.Kind.REFUND).exists()


# ── Acerto de entrega: o turno que RECEBEU ────────────────────────────────


def _cod_order(ref: str, total_q: int = 3000) -> Order:
    return Order.objects.create(
        ref=ref,
        channel_ref="pdv",
        status=Order.Status.DISPATCHED,
        total_q=total_q,
        data={
            "fulfillment_type": "delivery",
            "payment": {
                "method": "cash",
                "collection": "on_delivery",
                "amount_q": total_q,
                "tenders": [{"method": "cash", "amount_q": total_q, "collection": "on_delivery", "status": "pending"}],
            },
        },
    )


def test_acerto_de_entrega_grava_cod_settled_no_turno_de_quem_recebeu(counter):
    order = _cod_order("COD-1")

    amount = operator_orders.settle_delivery_cash(order, cash_shift=counter.shift, actor="pos:marina")

    assert amount == 3000
    line = Entry.objects.get(shift=counter.shift, kind=Entry.Kind.COD_SETTLED)
    intent = PaymentIntent.objects.get(order_ref="COD-1")
    assert line.amount_q == 3000
    assert line.payment_ref == intent.ref
    assert intent.status == PaymentIntent.Status.CAPTURED
    assert intent.gateway_data["collection"] == "on_delivery"
    order.refresh_from_db()
    payment = order.data["payment"]
    assert payment["intent_ref"] == intent.ref
    assert payment["cod_settled_by"] == "pos:marina"
    assert "cod_cash_shift_id" not in payment and "cod_terminal_ref" not in payment
    assert payment["tenders"][0]["intent_ref"] == intent.ref
    assert "cash_shift_id" not in payment["tenders"][0]
    assert cash.balance(counter.shift) == 13000


def test_pagamento_na_retirada_e_capturado_no_gestor_antes_da_conclusao(counter):
    order = Order.objects.create(
        ref="PICKUP-PAY-1",
        channel_ref="pdv",
        status=Order.Status.READY,
        total_q=3000,
        data={
            "fulfillment_type": "pickup",
            "payment": {
                "method": "cash",
                "collection": "on_delivery",
                "amount_q": 3000,
                "tenders": [{
                    "method": "cash", "amount_q": 3000,
                    "collection": "on_delivery", "status": "pending",
                }],
            },
        },
    )

    operator_orders.settle_delivery_cash(order, cash_shift=counter.shift, actor="pos:marina")

    order.refresh_from_db()
    intent = PaymentIntent.objects.get(order_ref=order.ref)
    assert intent.status == PaymentIntent.Status.CAPTURED
    assert order.data["payment"]["cod_settled_at"]
    assert order.data["payment"]["tenders"][0]["status"] == "received"
    assert Entry.objects.get(order_ref=order.ref, kind=Entry.Kind.COD_SETTLED).amount_q == 3000

    operator_orders.advance_order(order, actor="pos:marina")
    order.refresh_from_db()
    assert order.status == Order.Status.COMPLETED


def test_acerto_exige_turno_aberto_e_nao_repete(counter):
    order = _cod_order("COD-2")
    with pytest.raises(ValueError, match="turno"):
        operator_orders.settle_delivery_cash(order, cash_shift=None, actor="pos:marina")

    operator_orders.settle_delivery_cash(order, cash_shift=counter.shift, actor="pos:marina")
    order.refresh_from_db()
    with pytest.raises(ValueError, match="já foi acertado"):
        operator_orders.settle_delivery_cash(order, cash_shift=counter.shift, actor="pos:marina")
    assert Entry.objects.filter(kind=Entry.Kind.COD_SETTLED).count() == 1


# ── O troco da entrega sai e volta pelo livro (WP-9) ──────────────────────


def _delivery_cash_order(ref: str, *, total_q: int = 3000, change_for_q: int | None = None) -> Order:
    payment = {
        "method": "cash",
        "collection": "on_delivery",
        "amount_q": total_q,
        "tenders": [{"method": "cash", "amount_q": total_q, "collection": "on_delivery", "status": "pending"}],
    }
    if change_for_q is not None:
        payment["change_for_q"] = change_for_q
    return Order.objects.create(
        ref=ref,
        channel_ref="pdv",
        status=Order.Status.READY,
        total_q=total_q,
        data={"fulfillment_type": "delivery", "payment": payment},
    )


def test_despacho_com_troco_exige_o_valor_e_grava_courier_out(counter):
    """O cliente paga R$ 50 num pedido de R$ 30: a loja sugere R$ 20. Avançar sem
    dizer quanto o entregador leva é recusado (409 na API); com o valor, a linha
    ``courier_out`` nasce no turno de quem despacha e a gaveta mostra o desfalque."""
    order = _delivery_cash_order("DLV-1", change_for_q=5000)
    assert operator_orders.change_out_suggested_q(order) == 2000

    with pytest.raises(operator_orders.ChangeOutRequired) as exc:
        operator_orders.advance_order(order, actor="marina")
    assert exc.value.suggested_q == 2000
    order.refresh_from_db()
    assert order.status == Order.Status.READY

    status = operator_orders.advance_order(order, actor="marina", change_out_q=2000, cash_shift=counter.shift)

    assert status == Order.Status.DISPATCHED
    line = Entry.objects.get(kind=Entry.Kind.COURIER_OUT, order_ref="DLV-1")
    assert (line.amount_q, line.shift_id, line.operator, line.approved_by) == (-2000, counter.shift.pk, counter.operator, None)
    assert line.payload == {"change_for_q": 5000, "suggested_q": 2000, "dispatched_by": "marina"}
    assert cash.balance(counter.shift) == 8000
    change = operator_orders.courier_change(order)
    assert (change.out_q, change.back_q, change.pending) == (2000, None, True)


def test_despacho_sem_troco_nao_pergunta_e_sem_turno_nao_leva(counter):
    plain = _delivery_cash_order("DLV-2")
    assert operator_orders.advance_order(plain, actor="marina") == Order.Status.DISPATCHED
    assert not Entry.objects.filter(kind=Entry.Kind.COURIER_OUT).exists()

    asks = _delivery_cash_order("DLV-3", change_for_q=5000)
    with pytest.raises(ValueError, match="turno"):
        operator_orders.advance_order(asks, actor="marina", change_out_q=2000, cash_shift=None)
    asks.refresh_from_db()
    assert asks.status == Order.Status.READY
    # "Levou sem troco" é resposta válida: zero explícito despacha sem linha.
    assert operator_orders.advance_order(asks, actor="marina", change_out_q=0) == Order.Status.DISPATCHED
    assert not Entry.objects.filter(kind=Entry.Kind.COURIER_OUT).exists()
    # Pediu troco abaixo do total (erro de digitação): nada a levar.
    below = _delivery_cash_order("DLV-4", change_for_q=1000)
    assert operator_orders.change_out_suggested_q(below) == 0


def test_o_entregador_sai_com_vinte_de_dois_pedidos_e_volta_com_cinco(counter):
    """A fixture do plano: R$ 15 + R$ 5 saem com o entregador (gaveta 100 → 80);
    o acerto de A devolve R$ 5 de troco e a venda (80 → 80+30+5 = 115); o acerto
    de B diz que voltou zero (115 → 145). Em cada passo, Σ do livro é a gaveta."""
    a = _delivery_cash_order("DLV-A", change_for_q=5000)
    b = _delivery_cash_order("DLV-B", change_for_q=4000)
    operator_orders.advance_order(a, actor="marina", change_out_q=1500, cash_shift=counter.shift)
    operator_orders.advance_order(b, actor="marina", change_out_q=500, cash_shift=counter.shift)
    assert cash.balance(counter.shift) == 8000

    with pytest.raises(ValueError, match="quanto de troco voltou"):
        operator_orders.settle_delivery_cash(a, cash_shift=counter.shift, actor="marina")
    with pytest.raises(ValueError, match="maior do que saiu"):
        operator_orders.settle_delivery_cash(a, cash_shift=counter.shift, actor="marina", change_back_q=1600)
    a.refresh_from_db()
    assert not a.data["payment"].get("cod_settled_at")

    operator_orders.settle_delivery_cash(a, cash_shift=counter.shift, actor="marina", change_back_q=500)
    assert cash.balance(counter.shift) == 11500
    out_a = Entry.objects.get(kind=Entry.Kind.COURIER_OUT, order_ref="DLV-A")
    back_a = Entry.objects.get(kind=Entry.Kind.COURIER_IN, order_ref="DLV-A")
    assert (back_a.amount_q, back_a.parent_id, back_a.payload["courier_out_id"]) == (500, out_a.pk, out_a.pk)
    assert operator_orders.courier_change(a).back_q == 500
    assert not operator_orders.courier_change(a).pending

    operator_orders.settle_delivery_cash(b, cash_shift=counter.shift, actor="marina", change_back_q=0)
    assert cash.balance(counter.shift) == 14500
    back_b = Entry.objects.get(kind=Entry.Kind.COURIER_IN, order_ref="DLV-B")
    assert back_b.amount_q == 0
    assert operator_orders.courier_change(b).back_q == 0

    # Pedido que não levou troco não aceita "voltou".
    c = _delivery_cash_order("DLV-C")
    operator_orders.advance_order(c, actor="marina")
    with pytest.raises(ValueError, match="não levou troco"):
        operator_orders.settle_delivery_cash(c, cash_shift=counter.shift, actor="marina", change_back_q=100)


def test_troco_que_volta_noutro_turno_aponta_o_pedido_mas_nao_o_parent(counter):
    order = _delivery_cash_order("DLV-X", change_for_q=5000)
    operator_orders.advance_order(order, actor="marina", change_out_q=2000, cash_shift=counter.shift)
    cash.close_shift(counter.shift, counted_q=8000, actor=counter.operator)
    ana = get_user_model().objects.create_user(username="ana", password="x")
    evening = cash.open_shift(operator=ana, float_q=5000)

    operator_orders.settle_delivery_cash(order, cash_shift=evening, actor="ana", change_back_q=700)

    back = Entry.objects.get(kind=Entry.Kind.COURIER_IN, order_ref="DLV-X")
    out = Entry.objects.get(kind=Entry.Kind.COURIER_OUT, order_ref="DLV-X")
    assert (back.shift_id, back.parent_id, back.payload["courier_out_id"]) == (evening.pk, None, out.pk)
    assert cash.balance(evening) == 5000 + 3000 + 700
    by_order = operator_orders.courier_change_by_order(["DLV-X", "nunca"])
    assert by_order == {"DLV-X": (2000, 700)}


# ── A venda em voo quando o turno fecha ───────────────────────────────────
#
# O PDV valida o turno no começo de ``close_sale``; a linha do livro nasce
# centenas de milissegundos depois, com o pedido já commitado. Se o gerente
# fecha o turno nesse intervalo, ``record`` recusa com ``SHIFT_NOT_OPEN`` (de
# propósito) e o ``atomic`` desfaz junto a liquidação no Payman. Antes disto o
# ``except Exception`` engolia tudo: a tela imprimia "Pedido criado" e o
# dinheiro sumia dos DOIS livros, sem uma issue sequer na reconciliação do dia.
#
# ⚠️ O vizinho ``test_turno_fechado_tambem_recusa`` afirma o caso fácil (turno
# já fechado ANTES do começo) e por isso ficou verde o tempo todo. O que faltava
# é o turno fechando NO MEIO, por outra conexão — que é como acontece.


def _close_shift_in_another_connection(shift_pk: int, operator_pk: int, counted_q: int) -> None:
    """Fecha o turno como o gerente fecha: outra conexão, outra transação."""
    from django.db import connections

    try:
        from shopman.cashman.models import Shift

        shift = Shift.objects.get(pk=shift_pk)
        cash.close_shift(shift, counted_q=counted_q, actor=get_user_model().objects.get(pk=operator_pk))
    finally:
        connections.close_all()


@requires_postgres
@pytest.mark.django_db(transaction=True)
def test_venda_que_chega_depois_do_fechamento_grita_em_vez_de_evaporar(monkeypatch):
    import threading

    counter = _Counter()
    settle_original = pos_service.payment_service.settle_terminal_tenders
    a_caminho = threading.Event()
    fechado = threading.Event()

    def _settle_com_o_gerente_fechando(order):
        # Estamos DENTRO do atomic da liquidação, exatamente onde a corrida mora.
        a_caminho.set()
        assert fechado.wait(timeout=10)
        return settle_original(order)

    monkeypatch.setattr(pos_service.payment_service, "settle_terminal_tenders", _settle_com_o_gerente_fechando)

    def _gerente():
        assert a_caminho.wait(timeout=10)
        _close_shift_in_another_connection(counter.shift.pk, counter.operator.pk, counted_q=10000)
        fechado.set()

    gerente = threading.Thread(target=_gerente)
    gerente.start()
    try:
        with pytest.raises(PosIntentError) as exc:
            counter.close(client_request_id="voo-1", tendered_q=1200)
    finally:
        gerente.join(timeout=10)

    # 1. O operador SABE. O erro nomeia o pedido e proíbe refazer a venda.
    assert exc.value.code == "cash_shift_closed_mid_sale"
    assert exc.value.status == 409
    order = Order.objects.get(channel_ref="pdv")
    assert order.ref in exc.value.message
    assert "NÃO refaça" in exc.value.recovery

    # 2. A cobrança existe: o dinheiro está na gaveta, o pedido tem de dizer isso.
    assert PaymentIntent.objects.filter(order_ref=order.ref, status=PaymentIntent.Status.CAPTURED).exists()

    # 3. O turno fechado guarda o rastro, com pedido e valor. Não move saldo (a
    #    contagem está congelada), mas nomeia o que conferir na gaveta.
    counter.shift.refresh_from_db()
    assert not counter.shift.is_open
    # O fechamento também grava o veredito da tolerância (outra nota, só para
    # quem audita); a nota da venda tardia é a que nomeia o pedido.
    (nota,) = [
        n for n in Entry.objects.filter(shift=counter.shift, kind=Entry.Kind.NOTE)
        if (n.payload or {}).get("event") != "cash_tolerance"
    ]
    assert nota.payload["order_ref"] == order.ref
    assert nota.payload["cash_q"] == 1200
    assert not counter.sale_lines()

    # 4. E alguém é avisado: ninguém lê o livro de um turno fechado por acaso.
    from shopman.backstage.models import OperatorAlert

    alerta = OperatorAlert.objects.get(type="cash_sale_after_shift_close")
    assert (alerta.severity, alerta.order_ref) == ("critical", order.ref)


# ── Duplo-submit simultâneo: a chave do cliente tem de valer no banco ─────
#
# ``_existing_sale_by_client_request_id`` era read-then-write sem lock, e os ops
# de troca da comanda eram montados de um estado lido antes. Duas requests com a
# MESMA chave passavam as duas: carrinho dobrado (R$ 24 numa compra de R$ 12) ou
# dois pedidos. O vizinho ``test_repetir_a_venda_nao_duplica_a_linha`` repete em
# SEQUÊNCIA, que sempre funcionou, e por isso não pegava nada.


@requires_postgres
@pytest.mark.django_db(transaction=True)
def test_dois_submits_simultaneos_com_a_mesma_chave_viram_uma_venda_so():
    import threading

    from django.db import connections

    counter = _Counter()
    rodadas = 8
    for rodada in range(rodadas):
        chave = f"simultaneo-{rodada}"
        resultados: list = []
        erros: list = []
        largada = threading.Barrier(2)

        # Os argumentos vêm por parâmetro (e não pelo closure) porque a thread
        # sobrevive à volta do laço: com closure, a rodada seguinte trocaria a
        # chave debaixo de uma thread ainda viva.
        def _submete(largada=largada, chave=chave, resultados=resultados, erros=erros):
            try:
                largada.wait(timeout=10)
                resultados.append(counter.close(client_request_id=chave, tendered_q=1200))
            except Exception as exc:  # o par perdedor pode legitimamente falhar
                erros.append(exc)
            finally:
                connections.close_all()

        threads = [threading.Thread(target=_submete) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=20)

        assert not erros, f"rodada {rodada}: {erros}"
        from django.db.models import Q

        pedidos = list(
            Order.objects.filter(Q(data__client_request_id=chave) | Q(data__pos__client_request_id=chave))
        )
        assert len(pedidos) == 1, f"rodada {rodada}: {len(pedidos)} pedidos para uma chave"
        assert pedidos[0].total_q == 1200, f"rodada {rodada}: carrinho dobrado ({pedidos[0].total_q})"
        assert {r.order_ref for r in resultados} == {pedidos[0].ref}
        assert len(Entry.objects.filter(kind=Entry.Kind.SALE, order_ref=pedidos[0].ref)) == 1


@override_settings(
    SHOPMAN_PAYMENT_ADAPTERS={
        "pix": "shopman.shop.adapters.payment_mock",
        "link": "shopman.shop.adapters.payment_mock",
        "cash": None,
        "external": None,
    }
)
def test_venda_em_link_entrega_a_url_e_fica_aguardando(counter):
    """O LINK tem que CHEGAR na mão do operador — senão o fluxo morre no clique.

    Ele é a forma do pedido remoto: sem maquininha, com gateway, e o dinheiro
    chega quando o cliente paga. O que o balcão precisa é da URL para mandar.

    ⚠️ Duas coisas quebravam isto, e as duas eram invisíveis pelo botão:
    o adapter do Stripe gravava TODA cobrança como `card` (um literal cravado
    que ninguém via enquanto só o cartão da loja o usava), e o simulador só
    sabia produzir artefato de Pix — o link nascia sem `checkout_url` e a tela
    não tinha o que mostrar.

    E o intent fica PENDING: link não é dinheiro recebido, é dinheiro
    prometido. É isso que separa esta venda de uma em crédito/débito.
    """
    result = counter.close(
        client_request_id="link-1",
        # O contato é obrigatório no link (ver `_require_contact_if_payment_link`):
        # a URL existe para ser ENVIADA a alguém.
        customer_phone="43999990000",
        payment_tenders=[{"method": "link", "amount_q": 1200, "collection": "terminal"}],
        **_encomenda(),
    )

    # A URL chega ao operador — é o que ele copia e manda.
    assert result.payment.get("method") == "link"
    assert result.payment.get("checkout_url", "").startswith("http")

    intent = PaymentIntent.objects.get(order_ref=result.order_ref)
    assert intent.method == "link", "o adapter gravava tudo como `card`"
    assert intent.status == PaymentIntent.Status.PENDING, "link não é recebido, é prometido"

    # A gaveta não se mexe, e a venda é deste turno.
    (line,) = counter.sale_lines()
    assert line.amount_q == 0
    assert cash.balance(counter.shift) == 10000


#: ⚠️ As duas recusas que protegem o link — e a receita.
#:
#: A primeira é buraco de dinheiro: em venda MISTA o `settle_terminal_tenders`
#: liquida toda forma de gateway com `asserted_at_terminal=True`. O link seria
#: CAPTURADO como se o dinheiro tivesse entrado, e nenhuma URL seria gerada —
#: venda paga, cliente sem link, dinheiro que nunca chega. Só a venda sozinha
#: passa por `initiate()`, que é quem cria a cobrança remota.
#:
#: A segunda é de fluxo: o link é uma URL que alguém precisa RECEBER. Sem
#: contato, a venda fecha aguardando um pagamento que ninguém vai pedir.
_LINK_ADAPTERS = override_settings(
    SHOPMAN_PAYMENT_ADAPTERS={
        "pix": "shopman.shop.adapters.payment_mock",
        "link": "shopman.shop.adapters.payment_mock",
        "cash": None,
        "external": None,
    }
)


@_LINK_ADAPTERS
def test_link_com_outra_forma_e_recusado_antes_do_commit(counter):
    with pytest.raises(PosIntentError) as exc:
        counter.close(
            client_request_id="link-misto",
            customer_phone="43999990000",
            payment_tenders=[
                {"method": "cash", "amount_q": 200, "collection": "terminal"},
                {"method": "link", "amount_q": 1000, "collection": "terminal"},
            ],
            **_encomenda(),
        )
    assert exc.value.code == "link_requires_full_payment"


@_LINK_ADAPTERS
def test_link_sem_contato_e_recusado(counter):
    with pytest.raises(PosIntentError) as exc:
        counter.close(
            client_request_id="link-sem-contato",
            customer_name="Seu Jorge",  # ⚠️ nome NÃO é contato
            payment_tenders=[{"method": "link", "amount_q": 1200, "collection": "terminal"}],
            **_encomenda(),
        )
    assert exc.value.code == "link_requires_customer_contact"


@_LINK_ADAPTERS
def test_link_com_telefone_passa(counter):
    r = counter.close(
        client_request_id="link-com-tel",
        customer_phone="43999990000",
        payment_tenders=[{"method": "link", "amount_q": 1200, "collection": "terminal"}],
        **_encomenda(),
    )
    assert r.payment.get("checkout_url", "").startswith("http")


@_LINK_ADAPTERS
def test_link_com_email_tambem_passa(counter):
    r = counter.close(
        client_request_id="link-com-email",
        customer_email="jorge@casa.com",
        payment_tenders=[{"method": "link", "amount_q": 1200, "collection": "terminal"}],
        **_encomenda(),
    )
    assert r.payment.get("checkout_url", "").startswith("http")


#: ⚠️ A terceira recusa: o link é do modo Encomendas. No Balcão o cliente está na
#: frente e leva o pão agora, mas a venda de link nunca é entrega de balcão
#: (`is_counter_takeaway`): ela ficava aberta esperando o pagamento e o recibo
#: dizia "A nota fiscal sai na retirada" de um pão já entregue (PDV-260930-R62).
@_LINK_ADAPTERS
@pytest.mark.parametrize("modo", [{"sales_mode": "counter"}, {}], ids=["balcao", "sem-modo"])
def test_link_no_balcao_e_recusado_antes_do_commit(counter, modo):
    with pytest.raises(PosIntentError) as exc:
        counter.close(
            client_request_id="link-balcao",
            customer_phone="43999990000",
            payment_tenders=[{"method": "link", "amount_q": 1200, "collection": "terminal"}],
            **modo,
        )
    assert exc.value.code == "link_requires_order_mode"
    assert exc.value.focus == "payment"
    assert "—" not in exc.value.message and "—" not in exc.value.recovery
    assert not Order.objects.exists(), "a recusa é antes do commit: nenhum pedido nasce"
    assert counter.sale_lines() == []


@_LINK_ADAPTERS
def test_a_trava_do_modo_e_do_link_e_de_mais_ninguem(counter):
    # Pix, cartão e dinheiro seguem valendo no Balcão: a regra é do link.
    r = counter.close(
        client_request_id="pix-balcao",
        sales_mode="counter",
        payment_tenders=[{"method": "pix", "amount_q": 1200, "collection": "terminal"}],
    )
    assert r.order_ref


@_LINK_ADAPTERS
@override_settings(DEBUG=True)
def test_a_tela_so_oferece_o_link_no_modo_encomendas():
    # A gêmea na TELA da trava do modo: a projeção é do terminal e o modo é da
    # venda, então cada forma diz em quais modos aparece e a tela filtra.
    from shopman.backstage.projections.pos import _payment_methods

    modos = {m.ref: m.sales_modes for m in _payment_methods()}
    assert modos["link"] == ("order",)
    for ref in ("cash", "pix", "credit", "debit"):
        assert modos[ref] == ("counter", "order"), ref


@_LINK_ADAPTERS
@override_settings(DEBUG=True)
def test_o_link_so_aparece_na_tela_com_gateway_de_pe():
    from shopman.backstage.projections.pos import _payment_methods

    assert "link" in {m.ref for m in _payment_methods()}


@override_settings(SHOPMAN_PAYMENT_ADAPTERS={"link": ""})
def test_sem_adapter_de_link_o_balcao_nao_oferece_o_botao():
    # A gêmea na TELA da recusa do commit: se o Validar vai negar, o botão nem
    # pode existir. Sem esta prova, um deploy sem gateway devolve ao operador um
    # botão que só falha depois que o cliente já está esperando a URL.
    from shopman.backstage.projections.pos import _payment_methods

    assert "link" not in {m.ref for m in _payment_methods()}
    assert "cash" in {m.ref for m in _payment_methods()}


def test_a_regra_do_contato_e_do_link_e_de_mais_ninguem(counter):
    # Dinheiro anônimo é A venda do balcão. Exigir contato ali seria a regra do
    # link vazando para toda venda.
    r = counter.close(
        client_request_id="dinheiro-anonimo",
        payment_tenders=[{"method": "cash", "amount_q": 1200, "collection": "terminal"}],
    )
    assert r.order_ref


@pytest.mark.parametrize("method", ["credit", "debit"])
def test_delivery_card_settles_only_when_confirmed_and_never_adds_cash(counter, method):
    order = _cod_order(f"COD-{method}")
    order.data["payment"]["method"] = method
    order.data["payment"]["tenders"][0]["method"] = method
    order.save()
    assert not PaymentIntent.objects.filter(order_ref=order.ref).exists()
    operator_orders.settle_delivery_cash(order, cash_shift=counter.shift, actor="pos:marina")
    assert PaymentIntent.objects.get(order_ref=order.ref).status == PaymentIntent.Status.CAPTURED
    assert cash.balance(counter.shift) == 10000
    assert not Entry.objects.filter(kind=Entry.Kind.COD_SETTLED).exists()
    with pytest.raises(ValueError, match="já foi acertado"):
        operator_orders.settle_delivery_cash(order, cash_shift=counter.shift, actor="pos:marina")


def test_delivery_mixed_settlement_keeps_only_cash_in_drawer(counter):
    order = _cod_order("COD-MIXED")
    order.data["payment"].update({
        "method": "mixed", "change_for_q": 2000,
        "tenders": [
            {"method": "cash", "amount_q": 1000, "collection": "on_delivery", "status": "pending"},
            {"method": "credit", "amount_q": 2000, "collection": "on_delivery", "status": "pending"},
        ],
    })
    order.save()
    assert operator_orders.change_out_suggested_q(order) == 1000
    operator_orders.settle_delivery_cash(order, cash_shift=counter.shift, actor="pos:marina")
    assert PaymentIntent.objects.filter(order_ref=order.ref, status=PaymentIntent.Status.CAPTURED).count() == 2
    line = Entry.objects.get(kind=Entry.Kind.COD_SETTLED)
    assert line.amount_q == 1000
    assert PaymentIntent.objects.get(ref=line.payment_ref).method == "cash"
    assert cash.balance(counter.shift) == 11000


def test_delivery_machine_return_does_not_settle_payment(counter):
    order = _cod_order("COD-MACHINE")
    order.data["payment"]["method"] = "credit"
    order.data["payment"]["tenders"][0]["method"] = "credit"
    order.data["dispatch"] = {"equipment": ["card_machine"], "equipment_out_at": "2026-09-11T12:00:00Z"}
    order.save()
    operator_orders.mark_equipment_returned(order, actor="pos:marina")
    assert not PaymentIntent.objects.filter(order_ref=order.ref).exists()
    assert not order.data["payment"].get("cod_settled_at")
    with pytest.raises(ValueError, match="Selecione a maquininha"):
        operator_orders._clean_equipment(order, [])


@pytest.mark.parametrize("method", ["cash", "credit", "debit", "mixed"])
def test_pos_delivery_records_pending_tenders_and_cash_change(counter, method):
    tenders = ([{"method": "cash", "amount_q": 2000, "collection": "on_delivery"},
                {"method": "credit", "amount_q": 200, "collection": "on_delivery"}]
               if method == "mixed" else [])
    result = counter.close(
        client_request_id=f"delivery-{method}", fulfillment_type="delivery",
        payment_collection="on_delivery", payment_method=method,
        payment_tenders=tenders, tendered_q=2000 if method == "cash" else None,
        delivery_address="Rua das Flores, 1", customer_phone="+5543999990001",
    )
    order = Order.objects.get(ref=result.order_ref)
    payment = order.data["payment"]
    assert all(t["status"] == "pending" for t in payment["tenders"])
    assert not PaymentIntent.objects.filter(order_ref=order.ref).exists()
    assert counter.sale_lines()[0].amount_q == 0
    if method in {"cash", "mixed"}:
        assert payment["change_for_q"] == 2000
        assert operator_orders.change_out_suggested_q(order) == (1000 if method == "mixed" else 800)
    channel = Channel.objects.get(ref="pdv")
    channel.config["fulfillment"] = {"equipment": ["card_machine"]}
    channel.save()
    order.transition_status(Order.Status.ACCEPTED)
    order.transition_status(Order.Status.READY)
    change = operator_orders.change_out_suggested_q(order)
    from shopman.backstage.models import DeliveryDevice

    device = DeliveryDevice.objects.create(label="Maquininha", identification=f"LAB-{method}")
    operator_orders.advance_order(
        order, actor="pos:marina", cash_shift=counter.shift, change_out_q=change,
        equipment=[f"card_machine:{device.ref}"] if method != "cash" else [],
    )
    operator_orders.settle_delivery_cash(order, cash_shift=counter.shift, actor="pos:marina", change_back_q=change)
    assert order.data["payment"]["cod_settled_at"]


@pytest.mark.parametrize("method", ["pix", "card", "link"])
def test_pos_delivery_refuses_online_gateway_as_manual_future_payment(counter, method):
    with pytest.raises(PosIntentError):
        counter.close(
            client_request_id=f"delivery-invalid-{method}", fulfillment_type="delivery",
            payment_collection="on_delivery", payment_method=method,
            delivery_address="Rua das Flores, 1", customer_phone="+5543999990001",
        )
    assert not PaymentIntent.objects.exists()



def test_equipment_return_from_stale_order_preserves_payment_confirmation(counter):
    order = _cod_order("COD-STALE-EQUIPMENT")
    order.data["dispatch"] = {"equipment": ["card_machine"], "equipment_out_at": "2026-09-11T12:00:00Z"}
    order.save()
    stale = Order.objects.get(pk=order.pk)
    operator_orders.settle_delivery_cash(order, cash_shift=counter.shift, actor="pos:marina")
    operator_orders.mark_equipment_returned(stale, actor="pos:marina")
    order.refresh_from_db()
    assert order.data["payment"]["cod_settled_at"]
    assert order.data["dispatch"]["equipment_back_at"]
    with pytest.raises(ValueError, match="já foi acertado"):
        operator_orders.settle_delivery_cash(stale, cash_shift=counter.shift, actor="pos:marina")
    assert PaymentIntent.objects.filter(order_ref=order.ref).count() == 1


# ── P1-7: encomenda já na cozinha não fecha com cobrança digital pendente ────


def _preorder_tab_fired(counter) -> str:
    """Comanda de encomenda do dia, combinada para pagar na retirada, já na cozinha."""
    from shopman.backstage.models import KDSInstance, POSTab
    from shopman.backstage.projections.pos import build_open_tab

    POSTab.objects.create(ref="00002001", label="2001")
    KDSInstance.objects.create(ref="cozinha", name="Cozinha", type="picking")
    session_key = build_open_tab(pos_service.open_pos_tab(
        channel_ref="pdv", tab_ref="2001", actor="pos:marina", operator_username="marina",
    ))["tab_session_key"]
    pos_service.save_pos_tab(
        channel_ref="pdv",
        payload={
            "items": [{"line_id": "L-1", "sku": "PAO", "name": "Pão", "qty": 1, "unit_price_q": 1200}],
            "tab_ref": "2001",
            "tab_session_key": session_key,
            "payment_method": "cash",
            "payment_collection": "on_delivery",
            **_encomenda(),
        },
        actor="pos:marina", operator_username="marina",
    )
    fired = pos_service.fire_pos_tab(
        channel_ref="pdv", session_key=session_key, actor="pos:marina", operator_username="marina",
    )
    assert fired.fired_lines == ("L-1",)
    return session_key


@_MOCK_ADAPTERS
def test_encomenda_ja_na_cozinha_nao_fecha_com_pix_pendente(counter):
    """Mandou à cozinha combinando pagar na retirada e, na hora de fechar, trocou
    para Pix: a cozinha já trabalha e a cobrança ficaria pendente. Recusado; em
    dinheiro, fecha."""
    session_key = _preorder_tab_fired(counter)
    base = {
        "items": [{"line_id": "L-1", "sku": "PAO", "name": "Pão", "qty": 1, "unit_price_q": 1200}],
        "tab_ref": "2001",
        "tab_session_key": session_key,
        "customer_phone": "+5543999990001",
        **_encomenda(),
    }

    for method in ("pix", "link"):
        with pytest.raises(PosIntentError) as caught:
            counter.close(client_request_id=f"fired-{method}", **base, payment_method=method)
        assert caught.value.code == "preorder_fired_unpaid"
        assert caught.value.focus == "payment"
        assert "—" not in caught.value.message + caught.value.recovery
    assert not Order.objects.exists()

    result = counter.close(client_request_id="fired-cash", **base, payment_method="cash")
    assert Order.objects.filter(ref=result.order_ref).exists()
