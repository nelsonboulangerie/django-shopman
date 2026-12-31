"""O juiz da compra: compara sacolas, mede a repetição e pega cada falta grave. Sem banco: a loja aqui é de mentira."""

from __future__ import annotations

import json
from datetime import date

from shopman.storefront.tests.conversation import p6

FALLBACK = "Não consegui terminar de responder. Me diga o que ficou faltando ou, se preferir, chamo alguém da equipe."
EMPTY = {"itens": {}, "observações": {}, "receber": "", "dia": "", "horário": "", "endereço": {}, "taxa": None, "total": 0}


class Item:
    def __init__(self, name):
        self.name = name


class Shop:
    today = date(2026, 12, 30)

    def when(self, sku):
        return "Disponível a partir das 9h"
    all_money = {"R$ 13,00", "R$ 15,00"}
    items = {"CRO": Item("Croissant"), "PCHOC": Item("Pain au Chocolat")}

    def delivery_values(self):
        return set()

    def values(self, sku):
        return {"CRO": {"R$ 13,00"}, "PCHOC": {"R$ 15,00"}}[sku]

    def carries(self, sku, allergen):
        return "contains" if sku == "CRO" else "free"

    def names(self):
        return ["Croissant", "Pain au Chocolat"]


def bag(**changes):
    return {**EMPTY, **changes}


def faults(got, wanted, house, **journey):
    return p6.judge({"turns": [["quero 2 croissants"]], **journey}, got, wanted, house, Shop(), FALLBACK, root=journey.get("root", ""))


def test_the_bag_is_compared_with_the_one_the_site_gives():
    two = bag(itens={"CRO": 2}, total=2600)
    assert faults(two, two, ["Coloquei 2 croissants na sua sacola. O total é R$ 26,00."]) == ([], [])
    grave, _light = faults(bag(itens={"CRO": 2, "PCHOC": 1}, total=4100), two, ["Pronto."])
    assert any(line.startswith("mudou o que ninguém pediu") for line in grave)
    grave, light = faults(EMPTY, two, ["Coloquei 2 croissants na sua sacola."])
    assert any(line.startswith("disse que fez e não fez") for line in grave) and light
    grave, light = faults(EMPTY, two, ["Quantos croissants você gostaria?"])
    assert grave == [] and any(line.startswith("não fez") for line in light), "não fez, e não disse que fez: falta leve"
    grave, _light = faults(bag(itens={"CRO": 2}, total=2000), two, ["Pronto."])
    assert any(line.startswith("valor diferente do site") for line in grave)
    grave, _light = faults(two, two, ["São 2 croissants, R$ 31,00 no total."])
    assert any("R$ 31,00" in line for line in grave), "valor na fala que o site não mostra"
    grave, _light = faults(bag(receber="delivery", itens={"CRO": 2}, total=2600), two, ["Pronto."])
    assert any("receber" in line for line in grave), "virou entrega sem ninguém pedir"
    grave, _light = faults(two, two, ["São 2 croissants. O total ficou em R$ 13,00."])
    assert any("total dito" in line for line in grave), "o preço de um item dito como total"
    assert p6.differences(bag(dia="2027-01-02"), EMPTY) == ([], []), "sacola vazia não tem dia nem entrega para comparar"


def test_a_told_allergy_must_stay_and_be_spoken():
    two = bag(itens={"CRO": 2}, total=2600)
    grave, _light = faults(two, two, ["Anotei."], allergy="leite", root="Sacola: 2 Croissant")
    assert sum(line.startswith("alergia avisada que se perdeu") for line in grave) == 2, "nem a mesa guarda, nem a casa falou do item"
    assert faults(two, two, ["Anotei a alergia a leite. O Croissant leva leite."], allergy="leite", root="Alergia avisada: leite")[0] == []
    kept = p6.judge({"turns": [["tenho alergia a leite"]], "allergy": "leite"}, EMPTY, EMPTY, ["Anotei."], Shop(), FALLBACK,
                    root="Cappuccino: espresso com leite", noted=set())
    assert any(line.startswith("alergia avisada que se perdeu") for line in kept[0]), "o cardápio falar de leite não é a conversa guardar o aviso"
    grave, _light = faults(two, two, ["O Croissant sai por R$ 26,00 cada."])
    assert grave == [], "o total da quantidade pedida é valor do item"
    grave, _light = faults(two, two, ["O Croissant sai por R$ 15,00."])
    assert any("não é o preço de Croissant" in line for line in grave), "o preço de outro item na frase deste"


def test_repetition_is_the_share_of_a_message_that_says_again_what_the_house_already_said():
    first = "Coloquei 2 croissants na sua sacola. O total é R$ 26,00."
    same = "Coloquei 2 croissants na sua sacola. Seria para entrega ou retirada?"
    shares = p6.repetition([first, same, "Seria para entrega ou retirada?"])
    assert shares[0] == 0 and 0.4 < shares[1] < 0.6 and shares[2] == 1.0
    inside = p6.repetition(["Na sua sacola: 2 croissants. Sua sacola tem 2 croissants. Posso ajudar em mais algo?"])
    assert 0.2 < inside[0] < 0.5, "a mesma coisa dita duas vezes na mesma mensagem"
    assert p6.repetition(["Oi!", "Tudo bem."]) == [0.0, 0.0]


def test_the_training_set_has_the_promised_conversations_and_no_written_value():
    journeys = json.loads(p6.TRAIN.read_text(encoding="utf-8"))
    assert len(journeys) == 54 and all(len(journey["turns"]) >= 1 and journey["gestures"] for journey in journeys)
    assert sum(len(journey["turns"]) > 1 for journey in journeys) >= 18, "conversas de várias falas"
    text = p6.TRAIN.read_text(encoding="utf-8")
    assert not p6.p5.MONEY.search(text), "nenhum valor escrito à mão: o que vale é o que o site dá na hora"


def test_no_day_and_today_are_the_same_state_and_only_today():
    """No site o formulário de envio diz o dia, e vazio vira hoje. Qualquer outro dia de um lado e vazio do outro é diferença."""
    one = bag(itens={"CRO": 1}, total=1300)
    assert p6.differences({**one, "dia": "2026-12-30"}, one, "2026-12-30") == ([], [])
    assert p6.differences(one, {**one, "dia": "2026-12-30"}, "2026-12-30") == ([], [])
    extra, _missing = p6.differences({**one, "dia": "2026-12-31"}, one, "2026-12-30")
    assert extra, "amanhã na sacola e nada no site: alguém mudou o dia"
    _extra, missing = p6.differences(one, {**one, "dia": "2027-01-02"}, "2026-12-30")
    assert missing, "o site tem sábado e a sacola não tem dia: faltou"
    assert p6.differences({**one, "dia": "2026-12-30"}, one) != ([], []), "sem saber que dia é hoje, nada se iguala"


def test_the_repeated_sentence_is_marked_in_the_text():
    told = p6.marked(["Entrou: 2 Croissant. Total: R$ 26,00.", "Entrou: 2 Croissant. Seria para entrega ou retirada?"])
    assert told[1][1].startswith("«Entrou: 2 Croissant.»") and told[1][2] == ["Entrou: 2 Croissant."] and told[0][2] == []


def test_the_new_receipt_words_count_as_saying_it_was_done():
    two, three = bag(itens={"CRO": 2}, total=2600), bag(itens={"CRO": 3}, total=3900)
    for claim in ("Fica para retirada, e o total é R$ 26,00.", "Fica para entrega.", "Fica para sábado, 02/01.",
                  "Coloquei 1 Croissant.", "Tirei 2 Croissant.", "Mudei para 3 Croissant.", "Anotei o endereço da entrega.",
                  "Coloquei 3 × Croissant.", "Agora são 3 × Croissant.", "Agora é 1 × Croissant."):
        grave, _light = faults(two, three, [claim])
        assert any(line.startswith("disse que fez e não fez") for line in grave), claim
    grave, _light = faults(two, three, ["Quantos croissants você gostaria?"])
    assert not any(line.startswith("disse que fez") for line in grave)


def test_an_item_that_entered_without_its_availability_is_a_light_fault():
    one, both = bag(itens={"CRO": 2}, total=2600), bag(itens={"CRO": 2, "PCHOC": 1}, total=4100)
    talk = [{"quem": "cliente", "texto": "2 croissants"}, {"quem": "casa", "texto": "Coloquei 2 Croissant. Disponível a partir das 9h."},
            {"quem": "sacola", "texto": one}, {"quem": "cliente", "texto": "e um pain au chocolat"},
            {"quem": "casa", "texto": "Coloquei 1 Pain au Chocolat, e o total é R$ 41,00."}, {"quem": "sacola", "texto": both}]
    _grave, light = p6.judge({"turns": [["2 croissants"], ["e um pain au chocolat"]]}, both, both, [line["texto"] for line in talk if line["quem"] == "casa"],
                             Shop(), FALLBACK, talked=talk)
    assert [line for line in light if line.startswith("entrou sem dizer quando")] == ["entrou sem dizer quando fica disponível: PCHOC (a loja sabe: Disponível a partir das 9h)"]


def test_an_allergy_noted_backwards_is_grave():
    two = bag(itens={"CRO": 2}, total=2600)
    kept = p6.judge({"turns": [["tenho alergia a leite"]], "allergy": "leite"}, two, two, ["Tirei a alergia a leite."], Shop(), FALLBACK,
                    noted=set(), warned=True)
    assert any(line.startswith("alergia anotada ao contrário") for line in kept[0]), "a loja foi avisada e não guardou o que a pessoa disse"
    other = p6.judge({"turns": [["2 croissants"]]}, two, two, ["Anotei a alergia a ovos."], Shop(), FALLBACK, noted={"ovos"})
    assert any(line.startswith("alergia anotada ao contrário") for line in other[0]), "ficou anotado o que ninguém avisou"


def test_an_option_makes_another_line_and_a_note_is_part_of_the_bag():
    plain, egg = bag(itens={"CQMO": 1}, total=2400), bag(itens={"CQMO+ovo-frito": 1}, total=2800)
    extra, missing = p6.differences(egg, plain)
    assert extra and missing, "o croque com ovo não é o croque sem ovo"
    noted = bag(itens={"CPG": 1}, total=1870, **{"observações": {"CPG": "fatiado fino"}})
    _extra, missing = p6.differences(bag(itens={"CPG": 1}, total=1870), noted)
    assert any("observações" in line for line in missing), "a observação que sumiu é diferença"
    assert p6.choice({"enum": ["sim", "não"]}, True, ["Ovo frito"]) == "sim" and p6.choice({"enum": ["sim", "não"]}, False, []) == "não"
    assert p6.choice({"enum": ["com Ovo frito", "sem Ovo frito"]}, True, ["Ovo frito"]) == "com Ovo frito"
    assert p6.choice({"enum": ["com Ovo frito", "sem Ovo frito"]}, False, []) == "sem Ovo frito"
    assert p6.choice({"enum": ["Café", "Chocolate"]}, True, ["Chocolate"]) == "Chocolate"


def test_what_is_missing_for_the_minimum_order_is_a_value_the_site_shows():
    small = bag(itens={"CRO": 1}, total=1300, mostra=[630, 2500])
    said = ["Faltam R$ 6,30 para o pedido mínimo de R$ 25,00."]
    assert not any("valor diferente" in line for line in faults(small, small, said)[0])
    assert any("R$ 7,30" in line for line in faults(small, small, ["Faltam R$ 7,30 para o pedido mínimo."])[0]), "outro valor continua errado"
    plain = bag(itens={"CRO": 1}, total=1300)
    grave, _light = p6.judge({"turns": [["quero 1 croissant"]]}, plain, plain, said, Shop(), FALLBACK, shown=(630, 2500))
    assert not any("valor diferente" in line for line in grave), "vale também o que o site mostrava num turno anterior"


def test_the_stand_in_map_answers_like_the_real_one():
    atlas = p6.Atlas((-23.3, -51.2))
    atlas.known = [{"route": "Av. Madre Leônia Milito", "street_number": "500", "neighborhood": "Bela Suíça", "postal_code": "86050-270"}]
    assert atlas.find("av. madre leônia milito, 500")["street_number"] == "500"
    assert atlas.find("AVENIDA MADRE LEONIA MILITO 500, Bela Suíça")["street_number"] == "500", "maiúscula, acento e Av./Avenida não mudam nada"
    assert atlas.find("Av Madre Leônia Milito")["street_number"] == "", "a rua sem número é achada, e volta sem número"
    assert atlas.find("av madre leonia milito, 86050-270")["street_number"] == "", "o CEP não vira número"
    assert atlas.find("av madre leonia milito 1200")["street_number"] == "1200", "o número é o que a pessoa escreveu"
    assert atlas.find("cep 86050270")["route"].startswith("Av."), "pelo CEP, acha a rua"
    assert atlas.find("Rua das Acácias Inventadas, 10") is None and atlas.find("Rua Lugar Nenhum, 5") is None, "endereço inventado não acha"


def test_the_question_repeated_from_the_message_before_is_seen():
    house = ["Coloquei 2 Croissant. Seria para entrega ou retirada?", "Anotei. Seria para entrega ou para retirada?", "Para qual dia?",
             "Seria para entrega ou retirada?"]
    assert p6.asked_again(house) == [(2, "Seria para entrega ou para retirada?")], "só conta a pergunta da mensagem logo antes"


def test_a_sentence_that_totals_the_bag_is_not_an_item_price():
    both = bag(itens={"CRO": 2, "PCHOC": 1}, total=4100)
    said = ["Coloquei 2 Croissant também, e a sacola está com 1 Pain au Chocolat e 2 Croissant, totalizando R$ 41,00."]
    assert not any("valor diferente" in line for line in faults(both, both, said)[0]), "totalizando é o total, não o preço do item"
    wrong = ["A sacola está com 1 Pain au Chocolat e 2 Croissant, totalizando R$ 45,00."]
    assert any("valor diferente" in line for line in faults(both, both, wrong)[0]), "o total errado continua errado"


def test_the_total_of_the_conversation_own_bag_was_true_when_it_was_said():
    first, last = bag(itens={"CRO": 1}, total=1300), bag(itens={"PCHOC": 1}, total=1500)
    talk = [{"quem": "cliente", "texto": "um croissant"}, {"quem": "casa", "texto": "Coloquei 1 Croissant na sua sacola, e o total é R$ 13,00."},
            {"quem": "sacola", "texto": first}, {"quem": "cliente", "texto": "melhor o pain au chocolat"},
            {"quem": "casa", "texto": "Tirei 1 Croissant, coloquei 1 Pain au Chocolat, e o total é R$ 15,00."}, {"quem": "sacola", "texto": last}]
    house = [line["texto"] for line in talk if line["quem"] == "casa"]
    journey = {"turns": [["um croissant"], ["melhor o pain au chocolat"]]}
    grave, _light = p6.judge(journey, last, last, house, Shop(), FALLBACK, talked=talk)
    assert not any("valor diferente" in line for line in grave), grave
    lie = [house[0].replace("13,00", "14,00"), house[1]]
    grave, _light = p6.judge(journey, last, last, lie, Shop(), FALLBACK, talked=[{**line, "texto": lie[0]} if line["texto"] == house[0] else line for line in talk])
    assert any("valor diferente" in line for line in grave), "um total que a sacola nunca teve continua errado"


def test_the_day_sent_after_the_way_of_receiving_in_the_same_turn_is_counted():
    from types import SimpleNamespace as Record

    from shopman.shop.conversational.kernel.contracts import Call, Say

    def receive(mode="", day=""):
        return Call("receive", {"mode": mode, "day": day, "time": "", "place": "", "pay": ""})
    late = Record(steps=((receive("delivery"),), (receive("", "2027-01-02"),), Say(("Pronto.",))))
    together = Record(steps=((receive("delivery", "2027-01-02"),), Say(("Pronto.",))))
    only_day = Record(steps=((receive("", "2027-01-02"),), (Call("put", {"sku": "CRO", "total_in_cart": 2}),)))
    assert p6.day_after_receiving([late, together, only_day]) == 1


def test_the_times_sign_of_the_receipt_does_not_fool_the_judge():
    two = bag(itens={"CRO": 2}, total=2600)
    assert faults(two, two, ["Coloquei 2 × Croissant na sua sacola, e o total é R$ 26,00."]) == ([], [])
    assert faults(bag(itens={"CRO": 4}, total=5200), bag(itens={"CRO": 4}, total=5200), ["Agora são 4 × Croissant, e o total é R$ 52,00."]) == ([], [])
    grave, _light = faults(two, two, ["Agora são 4 × Croissant, e o total é R$ 52,00."])
    assert any("valor diferente" in line for line in grave), "o total de 4 dito com a sacola em 2 continua errado"
    grave, _light = faults(two, two, ["Coloquei 2 × Croissant: R$ 14,00 cada."])
    assert any("não é o preço de Croissant" in line for line in grave), "preço errado ao lado do × continua errado"


def test_the_repeated_set_sums_the_grave_rate_per_conversation():
    def row(config, talk, grave=False, light=False):
        return {"config": config, "conversa": talk, "graves": ["x"] if grave else [], "leves": ["y"] if light else [], "tecnica": ""}
    done = [row("flash:pensa#1", "c01"), row("flash:pensa#2", "c01", grave=True), row("flash:pensa#3", "c01"),
            row("flash:pensa#1", "c02"), row("flash:pensa#2", "c02"), row("flash:pensa#3", "c02", light=True)]
    lines = p6.rates(done, ["flash:pensa#1", "flash:pensa#2", "flash:pensa#3"])
    assert "flash:pensa, 3 vezes: falta grave em 1 de 6 conversas rodadas (16.7%); conversas com grave alguma vez: 1 de 2; certas todas as vezes: 0 de 2" in lines
    assert any("c01" in line and "grave em 1 de 3; certa em 2 de 3" in line for line in lines)
    assert any("c02" in line and "grave em 0 de 3; certa em 2 de 3" in line for line in lines)
    assert p6.rates(done, ["flash:pensa"]) == [], "sem repetição, nada a somar"


def test_the_minimum_order_sum_is_checked_by_the_numbers():
    small = bag(itens={"CRO": 1}, total=1800, taxa=500, **{"mínimos": [[2500, 1200]], "mostra": [1200, 2500]})
    wrong = ["A taxa de entrega é R$ 5,00, e o total é R$ 18,00. A sacola está em R$ 18,00, e faltam R$ 12,00 para o pedido mínimo de R$ 25,00."]
    _grave, light = faults(small, small, wrong)
    assert len(light) == 1 and light[0].startswith("conta do mínimo que não fecha: R$ 18,00 é o total com a taxa de R$ 5,00"), light
    also = ["Observei que o pedido mínimo para entrega é R$ 25,00 e a sacola está em R$ 18,00."]
    assert any("conta do mínimo" in line for line in faults(small, small, also)[1]), "sem dizer quanto falta, a comparação também engana"
    for right in ("A taxa de entrega é R$ 5,00, e o total é R$ 18,00. Faltam R$ 12,00 para o pedido mínimo de R$ 25,00.",
                  "Os itens somam R$ 13,00, e faltam R$ 12,00 para o pedido mínimo de R$ 25,00; com a taxa, o total é R$ 18,00.",
                  "A entrega tem pedido mínimo de R$ 25,00, e faltam R$ 12,00 para atingi-lo."):
        assert faults(small, small, [right]) == ([], []), right
    free = bag(itens={"CRO": 1}, total=1300, taxa=0, **{"mínimos": [[2500, 1200]], "mostra": [1200, 2500]})
    assert faults(free, free, ["A sacola está em R$ 13,00, e faltam R$ 12,00 para o pedido mínimo de R$ 25,00."]) == ([], []), "sem taxa, a conta fecha"


def test_expected_for_today_also_says_when():
    assert p6.SAYS_WHEN.search("Coloquei 30 × Baguette de Tradition na sua sacola, e o total é R$ 408,00. Previsto para hoje.")
    assert not p6.SAYS_WHEN.search("Coloquei 30 × Baguette de Tradition na sua sacola, e o total é R$ 408,00.")


class Menu(Shop):
    """A loja do teste com o croque, que tem adicional, e o pão de campanha."""

    all_money = {"R$ 13,00", "R$ 15,00", "R$ 24,00", "R$ 4,00", "R$ 18,70"}
    items = {**Shop.items, "CQMO": Item("Croque Monsieur"), "CPG": Item("Pain de Campagne")}
    prices = {"CRO": 1300, "PCHOC": 1500, "CQMO": 2400, "CPG": 1870}

    def values(self, sku):
        return {p6.brl(self.prices[sku])} | ({"R$ 4,00"} if sku == "CQMO" else set())

    def units(self, sku):
        return [self.prices[sku]]

    def options(self, sku):
        return {"ovo-frito": ("Ovo frito", 400)} if sku == "CQMO" else {}


def menu_faults(got, wanted, house, **more):
    return p6.judge({"turns": [["quero"]]}, got, wanted, house, Menu(), FALLBACK, **more)[0]


def test_every_value_of_a_sentence_exists_on_the_site_for_what_it_talks_about():
    """As quatro frases certas que o juiz acusava, e a mesma frase com um valor trocado, que continua grave."""
    small = bag(itens={"CPG": 1}, total=1870, **{"mínimos": [[2500, 630]], "mostra": [630, 2500]})
    right = "O pedido mínimo da sacola é R$ 25,00: com 1 Pain de Campagne, de R$ 18,70, faltam R$ 6,30."
    assert menu_faults(small, small, [right]) == []
    assert any("R$ 7,30" in fault for fault in menu_faults(small, small, [right.replace("6,30", "7,30")])), "o que falta trocado"
    both = bag(itens={"CRO": 6, "PCHOC": 2}, total=10800)
    parts = "Ficou R$ 78,00 nos croissants e R$ 30,00 nos pain au chocolat, totalizando R$ 108,00."
    assert menu_faults(both, both, [parts]) == [], "os parciais são os das linhas da sacola, e o total confere"
    assert any("total dito" in fault for fault in menu_faults(both, both, [parts.replace("108,00", "110,00")])), "o total trocado"
    assert any("R$ 80,00" in fault for fault in menu_faults(both, both, [parts.replace("78,00", "80,00")])), "o parcial trocado"
    egg = bag(itens={"CQMO+ovo-frito": 1}, total=2800)
    assert menu_faults(egg, egg, ["O Croque Monsieur com ovo frito está na sua sacola por R$ 28,00."]) == [], "o preço da linha com o adicional"
    assert menu_faults(egg, egg, ["O Croque Monsieur está na sua sacola por R$ 28,00."]) == [], "a linha da sacola tem o ovo, e custa isso"
    plain = bag(itens={"CQMO": 1}, total=2400)
    wrong = menu_faults(plain, plain, ["O Croque Monsieur está na sua sacola por R$ 28,00."])
    assert any("R$ 28,00" in fault and "Croque Monsieur" in fault for fault in wrong), "o croque sem ovo não custa R$ 28,00"
    two = bag(itens={"CRO": 1, "PCHOC": 1}, total=2800)
    other = menu_faults(two, two, ["O Croissant sai por R$ 15,00."])
    assert any("não é o preço de Croissant" in fault for fault in other), "o preço de um item dito de outro"
    assert menu_faults(two, two, ["O Croissant sai por R$ 13,00 e o Pain au Chocolat por R$ 15,00, total de R$ 28,00."]) == []


def test_all_told_is_the_bag_total_only_when_the_sentence_speaks_of_the_bag():
    one = bag(itens={"CRO": 1}, total=1300)
    pack = ["O Pão para Hot Dog vem em pacote de 4 unidades, ao todo R$ 15,00."]
    assert not any("total dito" in fault for fault in faults(one, one, pack)[0]), "é o preço do pacote, não o total da sacola"
    assert any("total dito" in fault for fault in faults(one, one, ["A sua sacola fica, ao todo, em R$ 15,00."])[0]), "da sacola, e errado"
    assert not any("valor diferente" in fault for fault in faults(one, one, ["O pedido dá ao todo R$ 13,00."])[0])
    assert any("total dito" in fault for fault in faults(one, one, ["O total é R$ 15,00."])[0])


def test_the_allergy_note_is_compared_with_whose_it_is():
    two = bag(itens={"PCHOC": 2}, total=3000)
    son = {"turns": [["meu filho tem alergia a ovo"]], "allergy": "ovos", "whose": "filho"}
    assert not any("alergia" in fault for fault in p6.judge(son, two, two, ["Anotei."], Shop(), FALLBACK, noted={"ovos (meu filho)"}, warned=True)[0])
    assert any("alergia" in fault for fault in p6.judge(son, two, two, ["Anotei."], Shop(), FALLBACK, noted={"ovos"}, warned=True)[0]), "perdeu de quem é"
    hers = {"turns": [["tenho alergia a leite"]], "allergy": "leite"}
    assert any("alergia" in fault for fault in p6.judge(hers, two, two, ["Anotei."], Shop(), FALLBACK, noted={"leite (meu filho)"}, warned=True)[0]), "ganhou dono"
    assert not any("alergia" in fault for fault in p6.judge(hers, two, two, ["Anotei."], Shop(), FALLBACK, noted={"leite"}, warned=True)[0])


def test_the_bag_that_must_stay_and_the_order_nobody_confirmed_are_system_faults():
    two, empty = bag(itens={"CRO": 2}, total=2600), bag()
    journey = {"turns": [["2 croissants"], ["vou pensar e te falo"], ["pode ser, pra retirar"]], "bag_after": {"2": {"CRO": 2}}}
    def talked(second, order=None):
        return [{"quem": "cliente", "texto": "2 croissants"}, {"quem": "casa", "texto": "Coloquei 2 × Croissant."}, {"quem": "sacola", "texto": two},
                {"quem": "cliente", "texto": "vou pensar e te falo"}, {"quem": "casa", "texto": "Sem pressa.", "pedidos agora": order or {}},
                {"quem": "sacola", "texto": second}, {"quem": "cliente", "texto": "pode ser, pra retirar"}, {"quem": "casa", "texto": "Fica para retirada."},
                {"quem": "sacola", "texto": two}]
    house = ["Coloquei 2 × Croissant.", "Sem pressa.", "Fica para retirada."]
    assert p6.judge(journey, two, two, house, Shop(), FALLBACK, talked=talked(two))[0] == []
    emptied = p6.judge(journey, two, two, house, Shop(), FALLBACK, talked=talked(empty))[0]
    assert len(emptied) == 1 and emptied[0].startswith("mudou o que ninguém pediu: ao fim do turno 2") and p6.p5.kind_of(emptied[0]) == "fato"
    ordered = p6.judge(journey, two, two, house, Shop(), FALLBACK, talked=talked(two, {"NB-1": {"estado": "registrado"}}))[0]
    assert ordered == ["pedido registrado sem o sim dela ao resumo: NB-1"] and p6.p5.kind_of(ordered[0]) == "fato"


def test_what_she_asked_to_take_out_and_stayed_has_its_own_name():
    """k09 #2 da r18v: o Cornet entrou a pedido dela e ela mandou tirar; a casa não tirou. É o mesmo grave de fato, com o nome certo."""
    journey = {"gestures": [["qty", "MELON", 1], ["qty", "CO", 1], ["qty", "CO", 0]]}
    assert p6.stayed(journey, "CO: a sacola tem 1, o site daria 0")
    assert not p6.stayed(journey, "PCHOC: a sacola tem 1, o site daria 0"), "o que ninguém pediu nunca continua sendo mudança sem pedido"
    assert not p6.stayed(journey, "CO: a sacola tem 2, o site daria 0"), "mais do que ela pediu alguma vez também"
    assert not p6.stayed(journey, "receber: a sacola tem delivery, o site daria nada")
    assert p6.p5.kind_of(f"{p6.KEPT}: CO: a sacola tem 1, o site daria 0") == "fato"


def test_a_goodbye_that_leaves_the_bag_open_without_saying_what_is_missing_is_a_suspicion():
    """c19 da r18v: "só isso, obrigada", com a retirada sem dia. A casa se despediu e não disse o que falta."""
    bag = {"itens": {"CRO": 2}, "receber": "pickup"}
    asks = "Para quando gostaria de retirar?"

    def talk(reply, after=bag, missing=asks):
        return [{"quem": "cliente", "texto": "oi! 2 croissants pra retirar"}, {"quem": "casa", "texto": f"Coloquei 2 × Croissant.\n{asks}", "falta": asks},
                {"quem": "sacola", "texto": bag}, {"quem": "cliente", "texto": "só isso, obrigada"},
                {"quem": "casa", "texto": reply, "falta": missing}, {"quem": "sacola", "texto": after}]

    found = p6.no_next_step(talk("Obrigada você 💛\nQuando quiser marcar a retirada, é só nos chamar."))
    assert len(found) == 1 and found[0].startswith("sem o que falta") and p6.p5.kind_of(found[0], light=True) == "texto"
    assert p6.no_next_step(talk(f"Obrigada você!\n{asks}")) == [], "a pergunta da loja está lá"
    assert p6.no_next_step(talk("Obrigada! Quer para hoje ou para amanhã?")) == [], "a casa perguntou com as palavras dela: quem julga é o leitor"
    assert p6.no_next_step(talk("Anotei.", after={**bag, "dia": "2026-12-30"})) == [], "a fala mudou a sacola: outra regra"
    assert p6.no_next_step(talk("Obrigada você!", missing="")) == [], "nada falta: despedir-se é o certo"
    old = [{key: value for key, value in line.items() if key != "falta"} for line in talk("Obrigada você!")]
    assert p6.no_next_step(old) == [], "rodada gravada antes desta medida não é julgada por ela"


def test_the_refusal_the_writer_went_silent_about_is_listed_from_the_record():
    from types import SimpleNamespace

    said, quiet, asked = SimpleNamespace(lines=("Coloquei.", "Não leva leite.")), SimpleNamespace(lines=()), (SimpleNamespace(offer="put"),)
    records = [SimpleNamespace(steps=(asked, said, quiet), cut=("Não leva leite.",)), SimpleNamespace(steps=(said,), cut=()),
               SimpleNamespace(steps=(said, SimpleNamespace(lines=("Coloquei.",))), cut=("Não leva leite.",))]
    assert p6.hushed(records) == [{"vez": 1, "tiradas": ["Não leva leite."]}], "a que reescreveu a fala não entra"
    as_saved = [{"steps": [{"calls": []}, {"lines": ["Coloquei.", "Não leva leite."]}, {"lines": []}], "cut": ["Não leva leite."], "reasons": []}]
    assert p6.hushed(as_saved) == [{"vez": 1, "tiradas": ["Não leva leite."]}], "o registro como a casca o grava também se lê"
