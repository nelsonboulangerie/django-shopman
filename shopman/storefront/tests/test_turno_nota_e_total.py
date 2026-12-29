"""O CPF na nota, o total que mudou entre dois resumos, a quantidade grande e a hora que a tela mostra (DEV-2026-2037)."""
from datetime import timedelta

import pytest
from django.utils import timezone
from shopman.guestman.models import Customer
from shopman.orderman.models import Order
from shopman.stockman.models import Quant

from shopman.shop.models import Promotion
from shopman.storefront.concierge import tools
from shopman.storefront.concierge.turn_veil import Veil, secret
from shopman.storefront.tests.test_concierge_authority import _located
from shopman.storefront.tests.test_concierge_engine import SKU, conversation, ctx, customer, surface  # noqa: F401
from shopman.storefront.tests.test_turno_loja import shop  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("service_hours_clock")]
CPF, CNPJ, HOW = "529.982.247-25", "11.222.333/0001-81", "Sim! É só informar seu CPF antes de fechar o pedido."


def _bag(house, mode="pickup"):
    today = timezone.localdate().isoformat()
    assert house.run("set_item", {"item": SKU, "quantity": 4, "day": today}).ok and house.run("receive", {"mode": mode}).ok
    hour = next(options for name, options in house.scene().choices.items() if name.startswith("times:")).options[-1].ref
    assert house.run("receive", {"time": hour}).ok and house.run("pay", {"method": "pix"}).ok
    return house


def _tax(house):
    return (tools._open_session(house.ctx).data.get("fiscal") or {}).get("tax_id")


@pytest.mark.parametrize("mode", ["pickup", "delivery"])
@pytest.mark.parametrize(("said", "kind", "end", "digits"), [(f"cpf na nota: {CPF}", "CPF", "25", "52998224725"), ("52998224725", "CPF", "25", "52998224725"), (f"nota no cnpj {CNPJ}", "CNPJ", "81", "11222333000181"),
                                                            ("nota no 11222333000181", "CNPJ", "81", "11222333000181")])
def test_o_documento_vai_na_nota_na_entrega_e_na_retirada_e_so_o_final_aparece(shop, monkeypatch, mode, said, kind, end, digits):  # noqa: F811
    monkeypatch.setattr("shopman.shop.services.geocoding.forward_geocode_structured", lambda text: _located("Rua Santos", "350", "86020-040"))
    house = _bag(shop("oi"), mode)
    [read] = house.veil.hide_talk([said])
    assert not any(part in read for part in (digits, CPF, CNPJ)), read
    house.said = [said]
    noted = house.run("tax_id", {"number": "[documento omitido]"})
    assert noted.ok and _tax(house) == digits and f"{kind} na nota: final {end}" in noted.blocks[0].text and end not in noted.blocks[0].read.partition("na nota")[2], noted
    house.said = ["ok"]
    if mode == "delivery":
        assert house.run("receive", {"mode": "delivery", "address": "Rua Santos, 350", "complement": "casa"}).ok
    seen = house.run("review", {})
    assert _tax(house) == digits and f"{kind} na nota: final {end}" in seen.blocks[0].text and digits not in seen.blocks[0].text
    done = house.run("place_order", {k: v for k, v in seen.offer.items() if k != "do"})
    assert done.ok and f"{kind} na nota: final {end}." in done.blocks[0].text and Order.objects.get().data["fiscal"]["tax_id"] == digits, done
    assert not Customer.objects.filter(document=digits).exists()  # o cadastro só muda se ele pedir


def test_sem_numero_a_casa_diz_como_e_numero_errado_nao_entra(shop):  # noqa: F811
    house = _bag(shop("dá pra pôr cpf na nota?"))
    assert house.run("tax_id", {}).verbatim == HOW and not _tax(house)
    house.said = ["meu cpf é 529.982.247-26"]
    wrong = house.run("tax_id", {"number": "529.982.247-26"})
    assert not wrong.ok and "os números não conferem" in wrong.says and not _tax(house)
    house.said = ["pode ser qualquer um"]
    assert not house.run("tax_id", {"number": CPF}).ok and not _tax(house)  # a IA não inventa documento
    house.said = [f"{CPF} ou {CNPJ}"]
    assert house.run("tax_id", {"number": "[documento omitido]"}).blocks[0].asks and not _tax(house)
    house.said = [CPF]
    assert house.run("tax_id", {"number": CPF}).ok and house.run("receive", {"mode": "delivery"}).ok and house.run("receive", {"mode": "pickup"}).ok
    assert _tax(house) and house.run("tax_id", {"remove": "yes"}).ok and not _tax(house)


@pytest.mark.parametrize(("text", "kept"), [(f"sem fatiar, cpf na nota {CPF}", "sem fatiar"), (f"CPF na nota: {CPF}. Embrulhar separado", "Embrulhar separado"), ("avisar no (43) 99912-3456", "avisar no (43) 99912-3456"),
                                            (CPF, None), ("cpf na nota", None)])
def test_documento_nunca_entra_na_observacao(shop, text, kept):  # noqa: F811
    house = _bag(shop("oi"))
    for item in ({}, {"item": SKU}):
        told = house.run("note", {"text": text, **item})
        session = tools._open_session(house.ctx)
        noted = (session.items[0].get("meta") or {}).get("notes") if item else session.data.get("order_notes")
        assert (noted or None) == kept and told.ok is bool(kept), (noted, told)


def test_o_cnpj_que_confere_nao_e_segredo_e_o_numero_longo_continua_sendo():
    assert not secret("nota no 11222333000181") and secret("nota no 11222333000182") and secret("4111 1111 1111 1111")


def test_o_resumo_novo_diz_de_quanto_para_quanto_e_por_que(shop):  # noqa: F811
    now = timezone.now()
    promotion = Promotion.objects.create(ref="manha", name="Manhã", type="percent", value=50, valid_from=now - timedelta(days=1), valid_until=now + timedelta(days=1))
    house = _bag(shop("oi"))
    seen = house.run("review", {})
    assert "Total: R$ 1,80" in seen.blocks[0].text and "O total mudou" not in seen.blocks[0].text
    Promotion.objects.filter(pk=promotion.pk).update(valid_until=now - timedelta(hours=1))
    again = house.run("place_order", {k: v for k, v in seen.offer.items() if k != "do"})
    assert not again.ok and again.blocks[0].text == "O total mudou de R$ 1,80 para R$ 3,60: a promoção terminou." and again.blocks[1].text.startswith("Seu pedido:") and not Order.objects.exists(), again
    assert "O total mudou" not in house.run("review", {}).blocks[0].text  # disse uma vez
    assert house.run("set_item", {"item": SKU, "quantity": 5}).ok and "O total mudou" not in house.run("review", {}).blocks[0].text  # quem mudou foi ele


@pytest.mark.parametrize(("there", "asks"), [("10", False), ("500", True), (None, True)])
def test_duzentos_de_um_item_quem_responde_e_o_estoque_ou_a_equipe(shop, monkeypatch, there, asks):  # noqa: F811
    house = shop("quero 200 pães franceses pra hoje")
    monkeypatch.setattr(house, "_stock_on", lambda sku, day: there and int(there))
    told = house.run("set_item", {"item": SKU, "quantity": 200, "day": timezone.localdate().isoformat()})
    assert "99" not in told.says + (told.verbatim or "")
    assert ("perguntei à equipe" in (told.verbatim or "")) is asks and (asks or "só há 10" in told.says and not told.ok), told


@pytest.mark.parametrize("mode", ["pickup", "delivery"])
def test_todo_horario_que_a_tela_mostra_e_aceito_de_volta_igual(shop, mode):  # noqa: F811
    Quant.objects.update(target_date=None)
    house, tried = shop("oi"), 0
    for day in house._days:
        if not house._slots(day, mode) or not house.run("receive", {"mode": mode, "day": day.isoformat()}).ok:
            continue
        assert house._session() and house._session().items or house.run("set_item", {"item": SKU, "quantity": 1, "day": day.isoformat()}).ok
        for slot in house._slots(day, mode):
            label = str(slot["label"])
            for said in (label, label[:1].lower() + label[1:], str(slot["ref"])):
                told = house.run("receive", {"mode": mode, "time": said})
                assert told.ok and house._session().data["delivery_time_slot"] == str(slot["ref"]), (said, told)
                tried += 1
    assert tried > 5


def test_falar_de_pix_e_fato_na_leitura_e_nao_escolhe_a_forma(shop):  # noqa: F811
    for said in ("aceitam pix?", "Pix então"):
        house = _bag(shop(said))
        tools._set_session_data(house.ctx, house._session().session_key, {"payment": {}})
        assert Veil().hide_talk([said])[0] and not (house._session().data.get("payment") or {}).get("method")
        house.scene()
        assert not (tools._open_session(house.ctx).data.get("payment") or {}).get("method")
