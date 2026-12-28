"""As ações sobre pedidos, equipe e links (DEV-2026-1814): a loja decide, e toda recusa tem saída."""
from importlib.util import find_spec
from types import SimpleNamespace

import pytest
from shopman.orderman.models import Order, Session
from shopman.stockman.models import Quant

from shopman.shop.models import Shop
from shopman.storefront.concierge import tools
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401 - fixtures
    CHANNEL,
    SKU,
    conversation,
    ctx,
    customer,
    surface,
)

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("service_hours_clock")]
DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


@pytest.fixture
def shop(ctx, surface):  # noqa: F811
    store = Shop.load()
    store.opening_hours = {day: {"open": "07:00", "close": "19:00"} for day in DAYS}
    store.food_safety_notice = "Nossa cozinha usa trigo, leite, ovos e amendoim."
    store.save(update_fields=["opening_hours", "food_safety_notice"])
    Quant.objects.update(target_date=None)  # a fornada de hoje já saiu

    def build(*said):
        assert find_spec("shopman.storefront.concierge.turn_shop"), "a loja do turno ainda não mora no repositório"
        from shopman.storefront.concierge.turn_shop import ShopmanShop

        house = ShopmanShop(ctx, list(said) or ["oi"])
        house.scene()
        return house

    return build


def _place(house):
    assert house.run("set_item", {"item": SKU, "quantity": 4}).ok
    assert house.run("receive", {"mode": "pickup", "day": house._days[0].isoformat()}).ok
    slots = next(options for name, options in house.scene().choices.items() if "slots" in name)
    assert house.run("receive", {"slot": slots.options[-1].ref}).ok
    assert house.run("pay", {"method": "pix"}).ok and house.run("review", {}).ok
    assert house.run("place_order", {}).ok
    return Order.objects.get()


def _only_the_number(conversation):  # noqa: F811
    """Como a mensagem chega do WhatsApp hoje: o número é provado, a mensagem não traz identificador (ADR-050)."""
    conversation._commercial_authority, conversation._cart_authority = False, True


def test_a_ia_so_pode_pedir_as_formas_que_a_loja_oferece(shop, settings):
    def methods():
        return {a.name: a.args["method"].values for a in shop().actions() if "method" in a.args}

    assert methods() == {"pay": ("pix", "card"), "pay_order": ("pix", "card")}
    settings.SHOPMAN_PAYMENT_ADAPTERS = {**settings.SHOPMAN_PAYMENT_ADAPTERS, "card": "disabled"}
    assert methods() == {"pay": ("pix",), "pay_order": ("pix",)}


def test_a_alergia_tem_o_texto_da_casa_e_a_cozinha_le(shop, conversation):  # noqa: F811
    house = shop("tenho alergia a amendoim, posso comer o pão?")
    assert house.always() == ({"do": "allergy"},) and shop("quero 2 pães").always() == ()
    told = house.run("allergy", {"items": [SKU]})
    assert told.ok and "Pão Francês" in told.verbatim and "Nossa cozinha usa trigo, leite, ovos e amendoim." in told.verbatim
    conversation.refresh_from_db()
    assert "amendoim" in Session.objects.get(session_key=conversation.session_key).data["order_notes"]


def test_a_alergia_se_responde_a_quem_nao_provou_o_numero_sem_abrir_sacola(shop, ctx):  # noqa: F811
    ctx.conversation._cart_authority = ctx.conversation._commercial_authority = False
    assert shop("tenho alergia a amendoim").run("allergy", {}).verbatim
    assert not Session.objects.exists()


def test_a_pergunta_chega_inteira_a_equipe_sem_segredo_nem_contato(shop, conversation):  # noqa: F811
    asked = "vocês fazem pix para outra empresa? meu cpf é 529.982.247-25 e quero nota no nome dela"
    house = shop(asked)
    done = house.run("ask_team", {"words": asked})
    assert done.ok
    conversation.refresh_from_db()
    kept = str(conversation.flags)
    assert "nota no nome dela" in kept and "529.982.247-25" not in kept


def test_sem_a_prova_completa_o_link_e_o_publico(shop, ctx):  # noqa: F811
    _only_the_number(ctx.conversation)
    sent = shop().run("send_link", {"page": "menu"})
    assert sent.ok and sent.blocks[0].text == f"Abra por aqui: {tools.public_site_url('menu')}"
    missing = shop().run("send_link", {"page": "order"})
    assert not missing.ok and missing.says == "Não encontrei esse pedido."


@pytest.mark.django_db(transaction=True)
def test_so_com_o_numero_provado_o_pedido_se_registra_se_ve_e_se_paga_de_novo(shop, ctx, monkeypatch):  # noqa: F811
    from shopman.shop.adapters import payment_mock

    _only_the_number(ctx.conversation)
    works = payment_mock.create_intent
    monkeypatch.setattr(payment_mock, "create_intent", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("fora do ar")))
    order = _place(shop())
    assert not order.data["payment"].get("copy_paste")
    monkeypatch.setattr(payment_mock, "create_intent", works)
    paid = shop().run("pay_order", {"order": order.ref})  # o caminho que o recibo prometeu
    order.refresh_from_db()
    assert paid.ok and paid.blocks[-1].alone and paid.blocks[-1].text == order.data["payment"]["copy_paste"]
    assert shop().scene().facts[order.ref]


@pytest.mark.django_db(transaction=True)
def test_cancelar_pede_a_prova_completa_e_a_recusa_aponta_a_equipe(shop, ctx):  # noqa: F811
    house = shop()
    order = _place(house)
    assert house.refuses("cancel_order", {"order": order.ref}, house.scene()) == ""
    _only_the_number(ctx.conversation)
    assert "quem resolve é a equipe" in house.refuses("cancel_order", {"order": order.ref}, house.scene())
    assert "quem resolve é a equipe" in house.run("cancel_order", {"order": order.ref}).says
    order.refresh_from_db()
    assert order.status != "cancelled"


def test_a_equipe_chamada_recebe_a_conversa(shop):
    called = shop().run("call_person", {"reason": "reclamação do pedido"})
    assert called.handoff == "reclamação do pedido" and called.verbatim


def test_a_ultima_porta_antes_da_ia_cobre_o_que_e_pessoal_e_a_falha_fica_anotada(shop, ctx, monkeypatch):  # noqa: F811
    house, asked = shop(), []
    assert find_spec("shopman.storefront.concierge.turn_mind"), "a IA do turno ainda não mora no repositório"
    from shopman.shop import ai
    from shopman.shop.conversational.turn import Request
    from shopman.storefront.concierge.turn_mind import Mind

    def create(**request):
        asked.append(request)
        return SimpleNamespace(stop_reason="end_turn" if len(asked) == 1 else "max_tokens", usage=None, content=[SimpleNamespace(type="text", text="{}")])

    monkeypatch.setattr(ai, "anthropic_client", lambda purpose, **how: (SimpleNamespace(messages=SimpleNamespace(create=create)), "ia"))
    house.as_read("moro na Rua Santos, 350")
    mind = Mind(ctx.conversation, house.veil)
    request = Request(system="fixo", user="Sacola: 1 Pão (avisar (43) 99912-3456), rua santos, 350, CPF 123.456.789-09, dia 2026-12-29")
    assert (mind(request), mind(request), mind.failures) == ("{}", "", ["max_tokens"])
    assert asked[0]["messages"][0]["content"] == "Sacola: 1 Pão (avisar [telefone 1]), [endereço 1], CPF [documento 1], dia 2026-12-29"
