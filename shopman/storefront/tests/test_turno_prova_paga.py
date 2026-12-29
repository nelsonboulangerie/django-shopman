"""O que a prova com a IA de verdade corrigiu na loja (DEV-2026-2008): complemento inteiro, pacote, cupom, área de entrega e o que já foi dito uma vez."""
from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.utils import timezone
from shopman.offerman.models import Product
from shopman.orderman.models import Order, Session

from shopman.shop.models import Coupon, DeliveryZone, Promotion, Shop
from shopman.storefront.concierge import address as places
from shopman.storefront.concierge import order_amendment, tools
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401 - fixtures
    SKU,
    conversation,
    ctx,
    customer,
    outbox,
    surface,
)
from shopman.storefront.tests.test_turno_fatos_da_loja import _read
from shopman.storefront.tests.test_turno_ligacao import do, say, talk  # noqa: F401 - fixture
from shopman.storefront.tests.test_turno_loja import shop  # noqa: F401 - fixture
from shopman.storefront.tests.test_turno_roteiro import (  # noqa: F401 - fixture
    CI,
    REGISTER,
    REVIEW,
    _order,
    _summary,
    chat,
    put,
)
from shopman.storefront.tests.test_turno_verdade import _denied

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("service_hours_clock")]
START = "4 ciabattas pra amanhã às 15h, entrega na Rua Belo Horizonte 900, pix"
STREET = put(4), ("receive", {"mode": "delivery", "street": "[endereço omitido]", "time": "15:00"}), ("pay", {"method": "pix"})


def _complement():
    return Order.objects.get().data["delivery_address_structured"]["complement"]


@pytest.mark.parametrize("whole", ["apto 12, bloco b", "casa dos fundos", "sala 12, 3º andar, torre 2"])
def test_o_complemento_chega_inteiro_mesmo_que_a_ia_passe_so_um_pedaco(chat, whole):  # noqa: F811
    chat(START, do(*STREET, enough=False), say("Tem complemento?"))
    told = chat(whole, do(("receive", {"complement": "[endereço omitido]"}), ("review", {})), REVIEW)
    assert whole in told[-1] and told[-1].endswith("Posso registrar?"), told
    chat("sim", do(REGISTER))
    assert _complement() == whole


@pytest.mark.parametrize(("passed", "whole"), [([("receive", {"complement": "apto 12 bloco b"})], "apto 12 bloco b"), ([], "")])
def test_o_complemento_escrito_na_primeira_linha_entra_ou_a_casa_pergunta(chat, passed, whole):  # noqa: F811
    line = "4 ciabattas pra amanhã às 15h, entrega na Rua Belo Horizonte 900, perto da igreja, apto 12, bloco b, pix"
    told = chat(line, do(*STREET, *passed, ("review", {})), REVIEW)
    assert told[-1].endswith("Posso registrar?") if whole else "falta: complemento do endereço" in told[-1], told
    if whole:
        chat("sim", do(REGISTER))
        assert _complement() == whole


@pytest.mark.parametrize("said", ["é apto 5", "apto 3, perto da igreja", "apto 12. Bloco b"])
def test_o_complemento_vai_como_ele_escreveu_e_ele_confere_antes_do_sim(chat, said):  # noqa: F811
    chat(START, do(*STREET, enough=False), say("Tem complemento?"))
    told = chat(said, do(("receive", {"complement": "[endereço omitido]"}), ("review", {})), REVIEW)
    assert said in told[-1] and told[-1].endswith("Posso registrar?"), told
    chat("sim", do(REGISTER))
    assert _complement() == said


@pytest.mark.parametrize(("passed", "then"), [("endereço proposto", "Rua Santos, 350"), ("[endereço omitido]", "qual é o da entrega?")])  # a proposta no ar; ou a marca, que já são duas ruas
def test_outra_rua_no_lugar_do_complemento_so_troca_com_o_sim(chat, passed, then):  # noqa: F811
    chat(START, do(*STREET, enough=False), say("Tem complemento?"))
    [told] = chat("vou estar na Santos, 350", do(("receive", {"complement": "[endereço omitido]"})), REVIEW)
    assert told.endswith("Gostaria de trocar a entrega para Rua Santos, 350?"), told
    [told] = chat("sim", do(("receive", {"mode": "delivery", "address": passed})), REVIEW)
    assert then in told and "Belo Horizonte" not in told and '"address": "endereço proposto"' in _read(chat) and "Santos" not in _read(chat), told


def test_o_pacote_se_conta_em_unidades_antes_do_sim(chat):  # noqa: F811
    Product.objects.filter(sku=CI).update(name="Ciabatta pc. 4un.")
    assert "(4 pacotes com 4: 16 unidades)" in _summary(chat)


def _coupon(code="AMIGO10"):
    now = timezone.now()
    promotion = Promotion.objects.create(name="Amigos", type="percent", value=10, valid_from=now - timedelta(days=1), valid_until=now + timedelta(days=30))
    return Coupon.objects.create(code=code, promotion=promotion)


def test_o_cupom_que_ele_escreveu_entra_pelas_portas_da_loja(chat):  # noqa: F811
    _coupon()
    told = chat("4 ciabattas pra amanhã, tenho o cupom amigo10", do(put(4), ("discount", {"code": "amigo10"})), say("Anotado."))
    assert "R$ 54,00" in "\n".join(told), told
    told = chat("e o cupom NATAL?", do(("discount", {"code": "NATAL"}), enough=False), say(""), say(""))
    assert "não vale para esta compra" in "\n".join(told), told


def test_cupom_que_ele_nao_escreveu_a_loja_nao_aplica(chat):  # noqa: F811
    _coupon()
    told = "\n".join(chat("4 ciabattas pra amanhã, tem desconto?", do(put(4), ("discount", {"code": "AMIGO10"}), enough=False), say("Qual é o cupom?")))
    assert "R$ 60,00" in told and "Subtotal" not in told and "não escreveu esse código" in _read(chat)


def test_o_bairro_fora_da_area_recebe_a_recusa_certa_antes_do_endereco_inteiro(chat):  # noqa: F811
    DeliveryZone.objects.create(shop=Shop.load(), name="Longe", zone_type=DeliveryZone.ZONE_TYPE_NEIGHBORHOOD, match_value="Warta", mode="exclude", fee_q=0, is_active=True)
    chat("4 ciabattas pra amanhã", do(put(4)), say("Anotado."))
    told = chat("entrega na Warta?", do(("receive", {"mode": "delivery", "neighborhood": "Warta"}), enough=False), say(""), say(""))
    assert "fora da área de entrega" in "\n".join(told), told
    assert "fora da área de entrega" in _denied(chat, "Atendemos o seu endereço.", entrega="atende")


def test_a_equipe_se_anuncia_uma_vez(chat):  # noqa: F811
    first = "\n".join(chat("vocês fazem bolo de casamento?", do(("ask_team", {"words": "vocês fazem bolo de casamento?"}), enough=False), say("")))
    again = "\n".join(chat("e de aniversário?", do(("ask_team", {"words": "e de aniversário?"}), enough=False), say("Incluí a pergunta.")))
    assert "Já perguntei à equipe" in first and "Já perguntei" not in again and "não anuncie de novo" in _read(chat)


def test_a_mudanca_que_a_loja_manda_para_a_equipe_chega_a_ela(chat, monkeypatch):  # noqa: F811
    from shopman.storefront.concierge import verification

    order = _order(chat)
    monkeypatch.setattr(order_amendment, "propose", lambda *a, **k: SimpleNamespace(lead="Isso quem muda é a equipe.", lines=[], confirm_code="", code="refused", team=True, copies=[]))
    chat("muda a entrega para outro lugar", do(("change_order", {"order": order.ref, "what": "schedule", "day": ""})), say(""), say(""))
    chat.conversation.refresh_from_db()
    assert verification.current(chat.conversation)


def test_o_aviso_de_alergia_inteiro_sai_uma_vez(chat):  # noqa: F811
    store = Shop.load()
    store.food_safety_notice = "Nossa cozinha usa trigo, leite e ovos."
    store.save(update_fields=["food_safety_notice"])
    Product.objects.filter(sku=CI).update(metadata={"allergens": ["leite"]})
    ask = do(("allergy", {"items": [CI]}))
    first, again = ("\n".join(chat(said, ask, say(""))) for said in ("minha filha tem alergia a leite", "e a ciabatta, com a alergia a leite dela?"))
    assert "Nossa cozinha usa" in first and "Nossa cozinha usa" not in again and "Ciabatta" in again
    assert "Nossa cozinha usa" in "\n".join(chat("e eu tenho alergia a ovo", do(("allergy", {})), say("")))  # alimento novo: o aviso inteiro


def test_o_sim_repetido_depois_do_registro_mostra_o_pedido_uma_vez(chat):  # noqa: F811
    order = _order(chat)
    told = "\n".join(chat("sim", REVIEW, say(""), say("")))
    assert told.count(order.ref) == 1 and Order.objects.count() == 1, told


def test_a_tela_conta_os_minutos_do_pix_e_so_diz_que_mandou_o_codigo_quando_mandou(chat):  # noqa: F811
    order = _order(chat)
    assert order.ref in _denied(chat, "O código já foi para você.", pagamento="enviado")
    assert "(faltam " in _read(chat) and "minutos)" in _read(chat)
    chat.claims[:] = [{"pagamento": "enviado"}]
    assert "Enviamos agora mesmo." in chat("me manda o pix", do(("pay_order", {"order": order.ref}), enough=False), say("Enviamos agora mesmo."))[0]


def test_a_cozinha_le_so_a_alergia_e_nada_do_que_limita_se_perde(shop):  # noqa: F811
    Product.objects.filter(sku=SKU).update(name="Ciabatta")
    house = shop()
    assert house.run("set_item", {"item": SKU, "quantity": 2, "day": str(timezone.localdate())}).ok
    for said in ("oi! quero 2 ciabatta pra hoje 16h, retiro aí\nmeu filho é alérgico a leite, tá?", "coloca 1 ciabatta também\nela tem leite?", "põe mais 1 ciabatta sem kiwi",
                 "tem alergia. não come nada com corante", "coloca 1 ciabatta também\nela tem leite?"):
        house.said = [said]
        house.run("allergy", {})
    assert Session.objects.get().data["order_notes"] == (
        'Alergia ou restrição citada pelo cliente: "meu filho é alérgico a leite, tá?; ela tem leite?; põe mais 1 ciabatta sem kiwi; tem alergia; não come nada com corante".')


def test_a_rua_que_a_localizacao_deu_aparece_para_ele_conferir(chat, monkeypatch):  # noqa: F811
    monkeypatch.setattr(tools, "_shared_location", lambda _: (-23.31, -51.16))
    monkeypatch.setattr(places, "_from_pin", lambda *pin: {
        "route": "Rua Santos", "street_number": "350", "neighborhood": "Centro", "city": "Londrina", "state_code": "PR", "postal_code": "86020-040", "latitude": -23.31, "longitude": -51.16})
    told = chat("te mandei a localização", do(put(4), ("receive", {"mode": "delivery", "address": "location"}), enough=False), say("Certo."))
    assert "Pela sua localização: Rua Santos" in told[-1] and told[-1].count("?") == 1, told


@pytest.mark.parametrize("name", ["", "Ana Souza"])
def test_sem_o_nome_do_cliente_a_ia_sabe_que_nice_e_ela(chat, name):  # noqa: F811
    type(chat.conversation).objects.filter(pk=chat.conversation.pk).update(customer_name=name)
    chat("obrigada", say("Por nada."))
    assert ("Nice é o seu nome" in _read(chat)) is not bool(name) and ("customer.name" in _read(chat)) is bool(name)
