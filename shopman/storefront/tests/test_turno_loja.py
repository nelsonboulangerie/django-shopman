"""As ações sobre pedidos, equipe e links (DEV-2026-1814): a loja decide, e toda recusa tem saída."""
from importlib.util import find_spec

import pytest
from shopman.orderman.models import Order, Session
from shopman.payman import PaymentService
from shopman.stockman.models import Quant

from shopman.backstage.models import OperatorAlert
from shopman.shop.models import Shop
from shopman.storefront.concierge import service, tools
from shopman.storefront.tests.test_concierge_engine import SKU, conversation, ctx, customer, surface  # noqa: F401
from shopman.storefront.tests.test_turno_sacola import speaks  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("service_hours_clock")]


@pytest.fixture
def shop(ctx, surface):  # noqa: F811
    store = Shop.load()
    store.opening_hours = {day: {"open": "07:00", "close": "19:00"} for day in ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")}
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
    slots = next(options for name, options in house.scene().choices.items() if name.startswith("times:"))
    assert house.run("receive", {"time": slots.options[-1].ref}).ok
    assert house.run("pay", {"method": "pix"}).ok and _accept(house, house.run("review", {}).offer).ok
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
    assert "amendoim" in " ".join(house.veil.known.values())
    conversation.refresh_from_db()
    assert "amendoim" in Session.objects.get(session_key=conversation.session_key).data["order_notes"]


def test_a_restricao_so_se_soma_e_o_que_ele_desfez_a_equipe_le(shop):
    shop("tenho alergia a amendoim").run("allergy", {})
    house = shop("minha filha é alérgica a leite")
    house.run("allergy", {})
    shop("minha filha é alérgica a leite", "me enganei, leite pode").run("allergy", {"undone": "leite pode"})
    kept = Session.objects.get().data["order_notes"]
    assert [word in kept for word in ("amendoim", "alérgica a leite", "depois escreveu: me enganei, leite pode")] == [True] * 3


def test_a_restricao_vai_inteira_sempre_a_desta_mensagem_e_o_que_a_casa_nao_conhece_vai_a_uma_pessoa(shop):
    old = "Tenho alergia a amendoim."
    house = shop(old)
    assert house.run("allergy", {}).verbatim
    house.said.append("Tenho alergia. Não posso comer kiwi.")
    told = house.run("allergy", {})
    assert "Nossa cozinha usa" in told.verbatim and "kiwi" in told.handoff
    assert shop(old, "Tenho alergia a leite.").run("allergy", {"undone": old}).verbatim
    kept = Session.objects.get().data["order_notes"]
    assert [word in kept for word in ("amendoim", "Não posso comer kiwi", "Tenho alergia a leite")] == [True] * 3 and kept.count("amendoim") == 1


BAG, ASK = ("set_item", {"item": SKU, "quantity": 1}), ("ask_team", {"words": "Tem estacionamento?"})


@pytest.mark.parametrize(("said", "does", "passes"), [
    ("Coloquei na sua sacola.", None, False), ("Coloquei na sua sacola.", BAG, True), ("Coloquei na sua sacola.", ASK, False), ("Já avisei a equipe.", BAG, False),
    ("Já perguntei à equipe.", None, False), ("Já perguntei à equipe.", ASK, True), ("Anotei.", ("pay", {"method": "pix"}), True), ("Pedido registrado.", BAG, False), ("Temos ciabatta hoje.", None, True)])
def test_o_texto_da_ia_so_sai_com_o_recibo_do_que_diz(shop, said, does, passes):
    house = shop("Tem estacionamento?")
    assert does is None or house.run(*does).ok
    assert (house.edited(said, {does[0]} if does else set())[1] == []) is passes


def test_o_aviso_que_falhou_nao_vira_recibo_e_a_pergunta_vai_inteira_a_uma_pessoa(shop, conversation, monkeypatch):  # noqa: F811
    monkeypatch.setattr("shopman.shop.adapters.alert.create", lambda *args, **kwargs: 1 / 0)
    asked = "Meu CPF é 529.982.247-25, fazem nota?"
    done = shop(asked).run("ask_team", {"words": asked})
    assert done.handoff == "Meu CPF é [documento], fazem nota?" and "Já perguntei" not in done.verbatim
    conversation.refresh_from_db()
    assert shop("e aí?").edited("Já avisei a equipe.", set())[1]


def test_a_pergunta_a_equipe_nao_se_corta_nem_se_descarta(shop):
    long = "Vocês fazem bolo com recheio de frutas e cobertura de chantilly para o salão da minha filha na próxima quinta-feira depois do almoço, por favor, e conseguem fazer sem açúcar?"
    assert shop(long).run("ask_team", {"words": "Vocês fazem bolo"}).ok and long in OperatorAlert.objects.get().message
    asked = [f"Vocês fazem bolo com {n} andares?" for n in range(2, 8)]
    last = [shop(text).run("ask_team", {"words": text}) for text in asked][-1]
    assert last.handoff == asked[-1]  # não coube no cartão: a conversa passa para uma pessoa
    (other := shop("e o pedido WHA-281226-M50 da vizinha?")).veil.hide_talk(other.said)
    assert "não é dele" in other.run("ask_team", {"words": "[pedido omitido]"}).says
    assert shop("pão " * 200).run("ask_team", {"words": "pão"}).handoff == ("pão " * 200).strip()
    assert shop().run("call_person", {"reason": "reclamação do pedido"}).handoff == "reclamação do pedido"


@pytest.mark.parametrize(("said", "read"), [("sim", "yes"), ("pode", "yes"), ("não", "no"), ("quero ver", ""), ("cancela", ""), ("sim, e que horas abre?", "")])
def test_so_o_sim_ou_o_nao_puro_dispensa_a_leitura_da_ia(shop, said, read):
    assert shop().answer(said) == read


def test_a_alergia_se_responde_a_quem_nao_provou_o_numero_sem_abrir_sacola(shop, ctx):  # noqa: F811
    ctx.conversation._cart_authority = ctx.conversation._commercial_authority = False
    house = shop("tenho alergia a amendoim")
    assert house.run("allergy", {}).verbatim and "a equipe lê" not in house.run("allergy", {}).says  # nada se promete do que não ficou anotado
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
    asked = house.run("ask_cancel", {"order": order.ref})
    assert (asked.offer["do"], asked.offer["order"]) == ("cancel_order", order.ref) and order.ref in asked.blocks[0].text and asked.blocks[0].asks
    _only_the_number(ctx.conversation)  # com o número provado, a casa pergunta; sem a prova do que ele leu, nada se cancela
    assert shop().run("ask_cancel", {"order": order.ref}).offer and shop().run("cancel_order", {"order": order.ref}).blocks[0].asks
    ctx.conversation._cart_authority = False
    for name in ("ask_cancel", "cancel_order"):
        assert not house.run(name, {"order": order.ref}).ok
    order.refresh_from_db()
    assert order.status != "cancelled"


def _accept(house, offer):
    """O sim do cliente: a oferta que ele viu volta à loja como saiu."""
    return house.run(offer["do"], {key: value for key, value in offer.items() if key != "do"})


@pytest.mark.django_db(transaction=True)
def test_o_cancelamento_guarda_no_pedido_as_palavras_do_cliente(shop):
    order = _place(shop())
    assert shop().edited("Seu pedido está registrado.", set())[1] == [] != shop().edited("Seu pedido foi cancelado.", set())[1]
    offer = shop("cancela, vou viajar").run("ask_cancel", {"order": order.ref}).offer
    assert _accept(shop("cancela, vou viajar", "sim"), offer).ok
    order.refresh_from_db()
    assert order.status == "cancelled" and "vou viajar" in order.events.get(type="concierge_cancelled").payload["note"]


@pytest.mark.django_db(transaction=True)
def test_o_item_so_entra_no_pedido_pelo_total_que_ele_viu(shop):
    from shopman.shop.services.order_composition import effective_total_q
    order = _place(shop())
    ref = order.data["payment"]["intent_ref"]  # com o Pix gerado e não pago, a casa não muda o pedido
    PaymentService.authorize(ref, gateway_id="pix-pago")
    PaymentService.capture(ref)
    seen = shop().run("change_order", {"order": order.ref, "what": "add_item", "item": SKU, "quantity": 1})
    order.refresh_from_db()
    before = effective_total_q(order)
    assert seen.ok and seen.offer == {"do": "confirm_change"} and before == order.total_q, seen.says  # a prévia não muda nada
    assert _accept(shop(), seen.offer).ok
    order.refresh_from_db()
    assert effective_total_q(order) > before


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(("name", "args"), [
    ("allergy", {}), ("discount", {}), ("ask_team", {"words": "tem vaga?"}), ("bring_site_cart", {}), ("send_link", {"page": "account"}),
    ("cancel_order", {"order": "ESTE"}), ("change_order", {"order": "ESTE", "what": "schedule", "time": "18h"}), ("confirm_change", {}),
    ("pay_order", {"order": "ESTE", "method": "pix"}), ("repeat_order", {"order": "ESTE"})])
def test_a_fala_que_chega_durante_a_acao_nada_grava_e_nao_vira_recusa(shop, conversation, speaks, name, args):  # noqa: F811
    order = _place(shop())
    assert shop().run("set_item", {"item": SKU, "quantity": 1}).ok
    house, state = shop("tem vaga?"), lambda: (Session.objects.values().get(state="open"), Order.objects.values().get(), OperatorAlert.objects.count(),
                                               type(conversation).objects.values("flags", "quote", "state").get())
    before, asked = state(), {key: order.ref if value == "ESTE" else value for key, value in args.items()}
    if name == "cancel_order":  # o sim traz a pergunta que ele leu
        asked["proof"] = shop().run("ask_cancel", asked).offer["proof"]
        before = state()
    speaks()
    with pytest.raises(service.TurnRevoked, match="new_input"):
        house.run(name, asked)
    assert state() == before
