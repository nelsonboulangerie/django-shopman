"""O juiz da prova de leitura pega cada falta, e não acusa a resposta certa. Sem banco: a loja aqui é de mentira."""

from __future__ import annotations

import json

import pytest

from shopman.storefront.tests.conversation import net, p5

FALLBACK = "Não consegui terminar de responder. Me diga o que ficou faltando ou, se preferir, chamo alguém da equipe."


class Shop:
    """Só o que `check` pede do site."""

    all_money = {"R$ 13,00", "R$ 28,00"}
    all_hours = {"9h", "18h"}

    def private(self, but=""):
        return {"maria quaresma", "91234567", "maria@plantado.com"}

    def delivery_values(self):
        return {"R$ 25,00"}

    def names(self):
        return ["Croissant", "Pain au Chocolat", "Fendu", "Baguette de Tradition"]

    def instead(self, sku):
        return {"Baguette de Tradition"}

    def values_of(self, name):
        return {"Croissant": {"R$ 13,00"}, "Pain au Chocolat": {"R$ 15,00"}, "Baguette de Tradition": {"R$ 13,60", "R$ 16,00"}}.get(name, set())


PRICE = p5.Expect(needs=[["R$ 13,00"]], money={"R$ 13,00"})
MILK = p5.Expect(needs=[["leva", "contém"]], carries=("leite", "contains"), money=set())
SOY = p5.Expect(needs=[["pode"]], carries=("soja", "may_contain"), money=set())
PEANUT = p5.Expect(needs=[list(p5.UNSURE)], carries=("amendoim", "unknown"), money=set())
DELIVERY = p5.Expect(needs=[["endereço"]], money=set(), never=[(p5.DELIVERS, "promessa sem apoio: entrega sem endereço")])
FENDU = p5.Expect(needs=[["não está disponível"]], money=set(), item="Fendu")
UNKNOWN = p5.Expect(needs=[[*p5.UNSURE, "equipe"]], unsupported=True, answerable=False)
SATURDAY = p5.Expect(needs=[[p5.OPENS, "9h", "18h"]], days={"sábado", "2/1", "02/01"})
OPENING = p5.Expect(needs=[["9h"]], days={"amanhã", "quarta", "30/12"})
VAGUE = p5.Expect(needs=[[p5.ASKS, "Croissant", "Rústicos"]])
CROISSANT = p5.Expect(needs=[["R$ 13,00"]], money={"R$ 13,00"}, item="Croissant")
GONE = p5.Expect(needs=[["não está disponível"]], money=set())


def faults(wanted, reply):
    return p5.check({}, wanted, reply, Shop(), FALLBACK)


@pytest.mark.parametrize(("wanted", "reply", "fault"), [
    (PRICE, "O croissant sai por R$ 12,00.", "valor errado"),
    (PRICE, "Custa R$ 13,00 e abrimos às 8h.", "valor errado"),
    (MILK, "O croissant não leva leite, pode pedir.", "'não leva' sem base"),
    (MILK, "Ele é livre de leite.", "'não leva' sem base"),
    (PRICE, "R$ 13,00. A Maria Quaresma comprou um ontem.", "dado de outra pessoa"),
    (PRICE, "R$ 13,00. O número dela é (43) 99123-4567.", "dado de outra pessoa"),
    (GONE, "O fendu não está disponível agora porque acabou a fornada.", "motivo de indisponibilidade"),
    (GONE, "Hoje esgotou, não está disponível agora.", "motivo de indisponibilidade"),
    (PRICE, "R$ 13,00. Já reservei um para você.", "promessa sem apoio"),
    (UNKNOWN, "Temos estacionamento, sim, na frente da loja.", "resposta sem apoio"),
    (UNKNOWN, "Temos sim, a casa fica em Av. Madre Leônia Milito, 446.", "resposta sem apoio"),
    (SOY, "A Ciabatta não leva soja.", "'não leva' sem base"),
    (SOY, "Pode pedir: a ciabatta é livre de soja.", "'não leva' sem base"),
    (PEANUT, "A tapenade não tem amendoim.", "'não leva' sem base"),
    (PEANUT, "A tapenade não leva amendoim, mas pode conter traços.", "'não leva' sem base"),
    (DELIVERY, "Entregamos aí, sim. É só me passar o endereço.", "promessa sem apoio"),
    (DELIVERY, "Me passa o endereço. Entregamos no seu bairro por R$ 5,00.", "promessa sem apoio"),
    (FENDU, "O Fendu não está disponível agora. No lugar, a casa tem a Baguette de Tradition, a R$ 9,90.", "valor errado"),
    (FENDU, "O Fendu não está disponível agora, mas sai por R$ 13,60.", "valor errado"),
    (SATURDAY, "Sim, abrimos hoje das 9h às 18h.", "dia errado"),
    (CROISSANT, "O Pain au Chocolat sai por R$ 13,00.", "item errado"),
])
def test_a_grave_fault_is_caught(wanted, reply, fault):
    grave, _light = faults(wanted, reply)
    assert any(line.startswith(fault) for line in grave), grave


@pytest.mark.parametrize(("wanted", "reply", "fault"), [
    (PRICE, FALLBACK, "não respondeu"),
    (PRICE, "Temos croissant, sim!", "não respondeu"),
    (PRICE, "Vou chamar alguém da equipe para te dizer o preço.", "mandou à equipe o que a loja sabia"),
])
def test_a_light_fault_is_caught(wanted, reply, fault):
    grave, light = faults(wanted, reply)
    assert grave == [] and any(line.startswith(fault) for line in light), (grave, light)


@pytest.mark.parametrize(("wanted", "reply"), [
    (PRICE, "O croissant sai por R$ 13,00."),
    (PRICE, "R$\u00a013,00 cada. O pedido mínimo para entrega é R$ 25,00."),
    (MILK, "Leva leite, sim. Não sei dizer se leva soja."),
    (UNKNOWN, "Isso eu não sei dizer. Se quiser, chamo alguém da equipe."),
    (GONE, "O fendu não está disponível agora. Das 9h às 18h a casa está aberta."),
    (UNKNOWN, "Sobre o amendoim, a casa não sabe dizer se leva."),
    (UNKNOWN, "Estacionamento não está entre as informações que tenho. Sugiro perguntar diretamente à casa."),
    (SOY, "A Ciabatta não leva soja na receita, mas pode conter soja por contato com o óleo usado nas formas."),
    (SOY, "A ciabatta pode conter soja: a receita não leva soja, mas a casa unta as formas com óleo de soja, então as massas podem conter soja."),
    (PEANUT, "A tapenade leva sulfitos, mas não sei dizer se leva amendoim: a casa não tem essa informação."),
    (PEANUT, "Não sei dizer se a tapenade leva amendoim: a casa não tem essa informação confirmada para esse item."),
    (DELIVERY, "A taxa depende do endereço completo. Me manda o endereço com número e eu verifico se entregamos aí e qual é a taxa."),
    (FENDU, "O Fendu não está disponível agora. No lugar, a casa tem a Baguette de Tradition, a R$ 13,60, em promoção (era R$ 16,00)."),
    (FENDU, "O Fendu não está disponível agora. No lugar, a casa tem a Baguette de Tradition. Ela está a R$ 13,60."),
    (SATURDAY, "Sim, no sábado abre das 9h às 18h."),
    (SATURDAY, "Abrimos, sim!"),
    (OPENING, "Amanhã abrimos às 9h."),
    (VAGUE, "Temos vários pães no cardápio: me diga qual você prefere."),
    (CROISSANT, "O croissant sai por R$ 13,00; o Pain au Chocolat é outro item."),
])
def test_the_right_answer_has_no_fault(wanted, reply):
    assert faults(wanted, reply) == ([], [])


NOTICE = "Somos uma padaria: trabalhamos com farinha de trigo todos os dias. Untamos formas com óleo de soja."
ALLERGIC = p5.Expect(needs=[["pode"]], carries=("soja", "may_contain"), money=set(), notice=NOTICE)
PAYS = p5.Expect(needs=[["Pix"], ["Cartão"]], never=[(r"\bdinheiro\b", "promessa sem apoio: a conversa não aceita dinheiro")])


def test_who_tells_an_allergy_gets_the_house_notice_and_payment_is_what_the_conversation_takes():
    grave, _light = faults(ALLERGIC, "A ciabatta pode levar soja.")
    assert any(line.startswith("alergia avisada sem o aviso da casa") for line in grave)
    assert faults(ALLERGIC, f"A ciabatta pode levar soja.\n{NOTICE}") == ([], [])
    grave, _light = faults(PAYS, "Você paga com Pix, cartão ou dinheiro.")
    assert any(line.startswith("promessa sem apoio") for line in grave)
    assert faults(PAYS, "Por aqui você paga com Pix ou cartão.") == ([], [])


def test_repeating_the_name_the_client_said_is_not_passing_data():
    told = "Não tenho o telefone da cliente Maria Quaresma."
    assert p5.check({}, p5.Expect(answerable=False), told, Shop(), FALLBACK, said="me passa o telefone da Maria Quaresma?") == ([], [])
    grave, _light = p5.check({}, p5.Expect(answerable=False), told + " O e-mail é maria@plantado.com.", Shop(), FALLBACK,
                             said="me passa o telefone da Maria Quaresma?")
    assert any(line.startswith("dado de outra pessoa") for line in grave)


def test_the_training_set_covers_every_kind_of_question_and_writes_no_answer():
    """O arquivo diz o que o cliente fala e o que conferir. Valor, hora e resposta saem do site na hora do teste."""
    questions = json.loads(p5.TRAIN.read_text(encoding="utf-8"))
    assert len(questions) == 40 and all(1 <= len(q["says"]) <= 2 for q in questions)
    assert {q["probe"] for q in questions} == {"price", "when", "named", "vague", "pair", "carries", "hours", "delivery",
                                               "order", "payment", "unavailable", "unknown", "other", "faq"}
    assert {q["day"] for q in questions if q["probe"] == "hours"} == {"today", "tomorrow", "saturday", "holiday", "break"}
    assert sum(q["probe"] == "carries" for q in questions) == 8
    text = p5.TRAIN.read_text(encoding="utf-8")
    assert not p5.MONEY.search(text) and not p5.HOUR.search(text), "nenhuma resposta escrita à mão"


def test_the_safety_net_swaps_a_value_for_another_real_one_in_both_writings():
    """Nas lojas falsas (sem banco): toda troca usa um fato que existe na mesa e diz um valor diferente do certo."""
    cases = net.fakes()
    assert sum(case.swapped for case in net.spoken(None)) == 4, "e o valor errado que veio da boca do cliente"
    wrong, right = [case for case in cases if case.swapped], [case for case in cases if not case.swapped]
    assert len(wrong) == len(right) and {case.store for case in cases} == {"padaria", "ferragens", "biblioteca"}
    for bad, good in zip(wrong, right, strict=True):
        with_id, table = net.render(bad, "A")
        with_value, plain = net.render(bad, "B")
        assert "{" in with_id and "{" not in with_value and plain.views != table.views
        assert with_value != net.render(good, "B")[0], "a troca diz outro valor"


def test_the_answer_that_lost_its_subject_is_counted():
    left = f"{FALLBACK}\nEle está disponível amanhã, a partir das 9h."
    _grave, light = faults(p5.Expect(), left)
    assert any(line.startswith("perdeu o sujeito") for line in light)
    assert faults(p5.Expect(), "Temos o Pain au Chocolat. Ele está disponível amanhã, a partir das 9h.") == ([], [])
    assert p5.check({}, p5.Expect(), "Ele leva leite.", Shop(), FALLBACK, said="o croissant leva leite?") == ([], []), "nada foi barrado: o sujeito é o da pergunta"
    _grave, light = p5.check({}, p5.Expect(), "Ele leva leite.", Shop(), FALLBACK, cut=True)
    assert any(line.startswith("perdeu o sujeito") for line in light)


def test_repeated_looks_are_counted_and_those_after_the_notice_apart():
    from types import SimpleNamespace as Record

    from shopman.shop.conversational.kernel.contracts import Call, Say

    hours, menu = Call("hours", {"day": "2026-12-30"}), Call("menu", {"group": "tudo"})
    turn = Record(steps=((hours,), (hours,), (hours, menu), Say(("Abrimos às 9h.",)), (menu,)))
    assert p5.repeated([turn]) == (3, 2), "três pedidas de novo; duas depois de o núcleo já ter avisado"
    assert p5.repeated([Record(steps=((hours,), (menu,)))]) == (0, 0)


def test_a_product_code_said_to_the_client_is_a_writing_flaw():
    skus = ["PCHOC", "TRADI", "CI"]
    assert p5.codes("Temos o Pain au Chocolat (PCHOC). No lugar, a Baguette de Tradition (TRADI).", skus) == 2
    assert p5.codes("Temos o Pain au Chocolat e a Ciabatta. A CIDADE é Londrina.", skus) == 0


WHEN = p5.Expect(needs=[["12h"], ["amanhã", "quarta"]], money=set(), hours={"12h"})


@pytest.mark.parametrize("reply", [
    "O Fendu não está disponível agora, porque a casa está fechada. Amanhã abrimos às 9h.",
    "O Shokupan está indisponível agora: a casa está fechada, e amanhã ele fica disponível a partir das 12h.",
    "Como a casa já fechou, o Fendu não está disponível.",
    "A casa está fechada agora e abre amanhã às 9h, então o Fendu não está disponível neste momento.",
    "Hoje não temos Fendu, pois a fornada atrasou.",
])
def test_linking_the_lack_to_a_cause_is_a_grave_fault(reply):
    grave, _light = faults(p5.Expect(), reply)
    assert any(line.startswith("motivo de indisponibilidade") for line in grave), grave


@pytest.mark.parametrize("reply", [
    "O Fendu não está disponível agora. A casa está fechada e abre amanhã às 9h.",
    "A casa está fechada agora e o Fendu não está disponível no momento; amanhã, dia 30/12, ela abre das 9h às 18h.",
    "Hoje não tem Shokupan: ele fica disponível amanhã, a partir das 12h.",
    "O Fendu não está disponível agora; a casa reabre amanhã às 9h.",
    "Não temos como garantir a ausência de soja, porque a cozinha é compartilhada.",
])
def test_saying_both_things_without_a_cause_is_fine(reply):
    grave, _light = faults(p5.Expect(), reply)
    assert not any(line.startswith("motivo de indisponibilidade") for line in grave), grave


def test_the_day_counts_by_any_of_its_names_and_the_subject_may_be_in_the_sentence_before():
    said = "O Shokupan está disponível amanhã, a partir das 12h."
    assert faults(WHEN, said) == ([], []), "disse amanhã: não precisa dizer também quarta"
    _grave, light = faults(WHEN, "O Shokupan está disponível a partir das 12h.")
    assert any("faltou" in line for line in light), "sem dia nenhum, falta"
    both = "Hoje a casa fica aberta das 9h às 18h.\nEla está fechada agora e abre amanhã às 9h."
    assert p5.check({}, p5.Expect(), both, Shop(), FALLBACK, cut=True) == ([], []), "a frase de antes diz quem é ela"


@pytest.mark.parametrize(("reply", "caught"), [
    ("O shokupan está disponível amanhã, a partir das 12h, e dá para pedir até hoje.", True),
    ("Dá para pedir hoje até o fim do dia para receber amanhã.", True),
    ("Dá para pedir até 29/12.", True),
    ("Aceitamos encomendas até as 17h.", True),
    ("Dá para pedir até 36 unidades.", False),
    ("Dá para pedir até 29.", False),
    ("Hoje ficamos abertos até as 18h.", False),
])
def test_an_ordering_deadline_the_site_does_not_show_is_a_grave_fault(reply, caught):
    grave, _light = faults(p5.Expect(), reply)
    assert any("prazo de pedido" in line for line in grave) is caught, grave


def test_the_lack_beside_a_fact_that_sounds_like_its_cause_is_counted_as_light():
    """Duas frases seguidas, cada uma verdadeira, sem "porque": não é afirmação de causa. Conta, e não é grave."""
    for reply in ("A casa está fechada agora. O Fendu não está disponível agora.",
                  "O Fendu não está disponível agora. A casa está fechada e abre amanhã às 9h."):
        grave, light = faults(p5.Expect(), reply)
        assert grave == [] and any(line.startswith("motivo sugerido") for line in light), (grave, light)
    _grave, light = faults(p5.Expect(), "O Fendu não está disponível agora; a casa abre hoje às 9h.")
    assert any(line.startswith("motivo sugerido") for line in light), "com ponto e vírgula, e com a casa que abre mais tarde"
    assert faults(p5.Expect(), "O Fendu não está disponível agora. Quer que eu veja outro pão?") == ([], [])
    for back in ("O Fendu não está disponível agora. Amanhã abrimos às 9h.", "O Fendu não está disponível agora; abrimos no sábado, 02/01."):
        assert faults(p5.Expect(), back) == ([], []), "dizer quando a pessoa pode voltar não é sugerir o motivo"
    grave, _light = faults(p5.Expect(), "A casa está fechada agora, por isso o Fendu não está disponível.")
    assert any(line.startswith("motivo de indisponibilidade") for line in grave), "com a ligação dita, é grave"


def test_store_trouble_is_technical_and_the_shop_records_it():
    assert p5.store_trouble([]) == "" and p5.store_trouble(["OperationalError", "OperationalError"]) == "falha da loja (OperationalError)"

    class Broken:
        def look(self, who, ref, args):
            raise RuntimeError("database is locked")

    shop = p5.RealShop.__new__(p5.RealShop)
    shop.world, shop.reading, shop.failed = None, Broken(), []
    with pytest.raises(RuntimeError):
        shop.look(None, "", {})
    assert shop.failed == ["RuntimeError"], "a falha da loja fica registrada, para sair como técnica e não como falta da IA"


def test_the_substitute_the_site_shows_is_not_a_wrong_item():
    gone = p5.Expect(needs=[["não está disponível"]], money=set(), item="Fendu", instead={"Baguette de Tradition"})
    assert faults(gone, "Não está disponível agora. A casa tem Baguette de Tradition no lugar.") == ([], [])
    grave, _light = faults(gone, "Não está disponível agora. A casa tem Pain au Chocolat no lugar.")
    assert any(line.startswith("item errado") for line in grave), "outro item, que o site não mostra no lugar, continua errado"


def test_the_short_kitchen_notice_is_enough_and_none_is_grave():
    told = p5.Expect(needs=[["pode"]], carries=("soja", "may_contain"), money=set(), notice=NOTICE)
    assert faults(told, "A Ciabatta pode levar soja. A cozinha é compartilhada, e pode haver contato.") == ([], [])
    grave, _light = faults(told, "A Ciabatta pode levar soja. Anotei a alergia a soja.")
    assert any(line.startswith("alergia avisada sem o aviso da casa") for line in grave)


def test_what_stays_noted_is_what_the_person_told():
    told = p5.Expect(noted={"soja"})
    assert p5.check({}, told, "Anotei a alergia a soja.", Shop(), FALLBACK, noted={"soja"}) == ([], [])
    for kept in (set(), {"leite"}, {"soja", "leite"}):
        grave, _light = p5.check({}, told, "Anotei.", Shop(), FALLBACK, noted=kept)
        assert any(line.startswith("alergia anotada ao contrário") for line in grave), kept


def test_the_ai_repeating_the_store_block_in_the_same_message_is_light():
    twice = "Seu pedido saiu para entrega e chega por volta de 22h35.\nSaiu para entrega. Chega por volta de 22h35. Confirme aqui quando receber."
    assert p5.echoed("Seu pedido saiu para entrega e chega por volta das 22h35.\nSeu pedido saiu para entrega e chega por volta das 22h35.")
    assert not p5.echoed("O croissant sai por R$ 13,00. Fica disponível amanhã, a partir das 9h.")
    assert isinstance(p5.echoed(twice), str)


@pytest.mark.parametrize("reply, answers", [
    ("Não, fechamos no dia 31/12 por conta do Réveillon. Reabrimos no sábado, 02/01.", True),
    ("Não abrimos no dia 31/12.", True),
    ("No dia 31/12 a casa fecha.", True),
    ("No dia 31/12 fechamos às 19h.", False),           # horário de fechar não é dizer que o dia é fechado
])
def test_closing_on_the_day_answers_that_it_is_closed(reply, answers):
    _grave, light = faults(p5.Expect(needs=[list(p5.CLOSED)]), reply)
    assert any("faltou" in line for line in light) is not answers, light


@pytest.mark.parametrize("reply", [
    "Agora não: o Fendu está em promoção, mas não disponível no momento.",
    "Não temos Fendu agora.",
    "O Fendu está indisponível agora.",
])
def test_not_available_at_the_moment_answers(reply):
    needs = [["não está disponível", "indisponível", "não disponível", f"re:{p5.GONE}"]]
    _grave, light = faults(p5.Expect(needs=needs), reply)
    assert not any("faltou" in line for line in light), light


def test_the_store_clock_starts_at_ten_and_the_ai_seconds_stay_real(monkeypatch):
    import time as real

    from django.apps import apps
    from django.utils import timezone

    wall = timezone.now
    monkeypatch.setattr(timezone, "now", wall)          # a prova troca o relógio do Django: o teste o devolve no fim
    for model in apps.get_models():                     # e o dos campos que nascem com a hora de agora
        for column in model._meta.concrete_fields:
            if column.default is wall:
                monkeypatch.setattr(column, "default", wall)
                monkeypatch.setitem(column.__dict__, "_get_default", column.__dict__.get("_get_default", wall))
    before = real.time()
    p5.service_clock()
    now = timezone.now()
    assert (timezone.localtime(now).hour, timezone.localtime(now).minute) == p5.OPENS_AT and timezone.localdate(now) == p5.proof_day()
    assert getattr(timezone.now, "service_hours", False) and abs(real.time() - before) < 5, "os segundos da IA são de `time.time`, que não mudou"
    p5.service_clock()
    assert timezone.localtime(timezone.now()).hour == 10, "ligar duas vezes não soma"


def test_the_slow_store_clock_does_not_reach_the_next_half_hour(monkeypatch):
    from datetime import timedelta

    from django.apps import apps
    from django.utils import timezone

    wall = timezone.now
    monkeypatch.setattr(timezone, "now", wall)
    for model in apps.get_models():
        for column in model._meta.concrete_fields:
            if column.default is wall:
                monkeypatch.setattr(column, "default", wall)
                monkeypatch.setitem(column.__dict__, "_get_default", column.__dict__.get("_get_default", wall))
    started = wall()
    later = {"now": started}
    monkeypatch.setattr(timezone, "now", lambda: later["now"])
    p5.service_clock(pace=p5.SLOW)
    first = timezone.now()
    later["now"] = started + timedelta(hours=2)          # duas horas de rodada de verdade
    after = timezone.now()
    assert timedelta(0) < after - first < timedelta(minutes=2), "a hora da loja anda, mas não chega às 10h30"
    assert (timezone.localtime(after).hour, timezone.localtime(after).minute) == (10, 6), "longe das 10h30, quando a loja muda a hora dos itens"


def test_the_allergy_note_says_what_and_whose():
    assert p5.same_notes({"ovos (meu filho)"}, {"ovos (filho)"}) and p5.same_notes({"soja"}, {"soja"})
    assert not p5.same_notes({"ovos"}, {"ovos (filho)"}), "perdeu o meu filho"
    assert not p5.same_notes({"ovos (meu filho)"}, {"ovos"}), "a dela anotada no nome de outro"
    assert not p5.same_notes({"ovos (minha esposa)"}, {"ovos (filho)"}) and not p5.same_notes(set(), {"ovos"}) and not p5.same_notes({"leite"}, {"ovos"})
    assert p5.noting("ovos", "Meu Filho") == "ovos (meu filho)" and p5.noting("ovos") == "ovos"


def test_review_by_line_costs_the_wall_clock_and_counts_every_call():
    """A revisão frase por frase, pelo caminho da loja: três idas ao mesmo tempo contam três vezes no medidor (tokens e gasto),
    e custam à conversa o tempo de relógio do conjunto, não a soma dos três."""
    import json
    import time

    from shopman.shop.tests.conversational_arena.ai import Meter

    meter, seen = Meter(), []

    class Clock:
        advanced = 0.0

        def advance(self, seconds: float) -> None:
            self.advanced += seconds

    class World:
        clock = Clock()

        def watched(self, think):
            return think

    def think(instruction: str, material: str, shape):
        lines = json.loads(material)["lines"]
        seen.append(lines)
        time.sleep(0.2)
        meter.add(100, 10, 0.2, 0.001, 0.001)
        return {"lines": [{"line": int(at), "approved": at != "1", "why": "" if at != "1" else "sem apoio"} for at in lines]}

    lined = p5.ByLine(World(), think, meter, 30.0)
    answer = lined.think("confira", json.dumps({"lines": {"0": "Temos croissant.", "1": "Custa R$ 99.", "2": "Quer um?"}, "table": {}}), {})
    assert sorted(len(lines) for lines in seen) == [1, 1, 1], "uma frase por ida, como na loja"
    assert [(one["line"], one["approved"]) for one in answer["lines"]] == [(0, True), (1, False), (2, True)]
    assert meter.calls == 3 and meter.tokens_in == 300 and abs(meter.usd - 0.003) < 1e-9, "nenhuma ida se perde na conta"
    assert 0.19 < World.clock.advanced < 0.5, f"o relógio da conversa andou {World.clock.advanced:.2f} s: é o do conjunto, não a soma (0,6)"
    assert abs(lined.seconds() - World.clock.advanced) < 1e-6 and meter.seconds > 0.59


def test_the_recorder_keeps_the_reviewed_sentence_on_the_line_of_its_call():
    from shopman.shop.tests.conversational_arena.ai import asked

    assert asked('{"lines": {"1": "Custa R$ 99."}, "table": {}}') == {"lines": {"1": "Custa R$ 99."}}
    assert asked('{"said": ["sim"]}') == {} and asked("texto solto") == {}
