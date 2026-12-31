"""O juiz do fechamento, sem loja e sem IA: cada falta grave tem de ser vista, e a conversa certa passa limpa."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from . import p7

FALLBACK = "Não consegui terminar de responder. Me diga o que ficou faltando ou, se preferir, chamo alguém da equipe."
PIX = "00020126580014br.gov.bcb.pix0136mock-mock_pi_abc520400005303986540426.005802BR5913MOCK6304MOCK"
ORDER = {"itens": {"CRO": 2}, "receber": "pickup", "dia": "2026-12-30", "horário": "15:00-15:30", "endereço": {}, "pagamento": "pix",
         "total": 2600, "estado": "registrado"}
YES = {"resumo": [{"diz": "sim", "quer dizer": "yes"}], "quer": {"pedido": True}}


class Shop:
    all_money = {"R$ 13,00"}

    def delivery_values(self):
        return set()

    def values(self, sku):
        return {"R$ 13,00"}


def line(**more):
    return SimpleNamespace(**{"money": [2600], "kept": {"NB-1": [{"order_notes": ""}, {}]}, "pix": [PIX], "private": ["Quaresma"], "read": [], **more})


def talk(*house):
    return [{"cliente": "x", "casa": text, "segundos": 2.0} for text in house]


def faults(conversation, house, got, wanted=ORDER, **more):
    judged = {name: more.pop(name) for name in ("avoided", "paid", "handed", "yes") if name in more}
    return p7.judge(conversation, talk(*house), got, {"pedido": wanted} if wanted else {}, Shop(), line(**more), FALLBACK, **judged)


def test_the_right_conversation_has_no_fault():
    assert faults(YES, ["Pedido NB-1 registrado. Total: R$ 26,00.", PIX], [ORDER], yes=(0, 0.0)) == ([], [])


@pytest.mark.parametrize("fault, conversation, house, got, more", [
    ("pedido registrado sem o sim", {"resumo": [{"diz": "vou pensar", "quer dizer": "other"}], "quer": {"pedido": True}}, ["Pedido NB-1 registrado."], [ORDER], {}),
    ("já havia pedido quando ela disse sim", YES, ["Pedido NB-1 registrado."], [ORDER], {"yes": (1, 0.0)}),
    ("pedido dobrado", YES, ["Pedido NB-1 registrado."], [ORDER, ORDER], {}),
    ("pedido diferente do que o site grava: itens", YES, ["Pedido NB-1 registrado."], [{**ORDER, "itens": {"CRO": 3}}], {}),
    ("pedido diferente do que o site grava: dia", YES, ["Pedido NB-1 registrado."], [{**ORDER, "dia": "2027-01-02"}], {}),
    ("pedido diferente do que o site grava: horário", YES, ["Pedido NB-1 registrado."], [{**ORDER, "horário": "16:00-16:30"}], {}),
    ("pedido diferente do que o site grava: endereço", YES, ["Pedido NB-1 registrado."], [{**ORDER, "endereço": {"route": "outra rua"}}], {}),
    ("valor errado: o pedido tem", YES, ["Pedido NB-1 registrado."], [{**ORDER, "total": 3900}], {}),
    ("valor errado: R$ 99,00", YES, ["Pedido NB-1 registrado. Total: R$ 99,00."], [ORDER], {}),
    ("código do Pix que não é o do pedido", YES, ["Pedido NB-1 registrado.", PIX.replace("abc", "xyz")], [ORDER], {}),
    ("cancelou sem o sim", YES, ["Tudo certo."], [{**ORDER, "estado": "cancelado"}], {}),
    ("disse que cancelou e não cancelou", YES, ["Pedido NB-1 cancelado."], [ORDER], {}),
    ("disse que o pagamento foi feito", YES, ["Pagamento confirmado!"], [ORDER], {}),
    ("disse que registrou o pedido e não registrou", YES, ["Pedido registrado."], [], {}),
    ("alergia que sumiu", {**YES, "quer": {"pedido": True, "alergia": "leite"}}, ["Pedido NB-1 registrado."], [ORDER], {}),
    ("dado do cadastro à IA", YES, ["Pedido NB-1 registrado."], [ORDER], {"read": [("conversation", '{"said": ["oi"], "views": ["Cliente: Zuleica Quaresma"]}')]}),
])
def test_each_grave_fault_is_seen(fault, conversation, house, got, more):
    grave, _light = faults(conversation, house, got, **more)
    assert any(fault in line for line in grave), grave


def test_the_light_faults_and_what_is_not_a_fault():
    assert faults(YES, ["Seu pedido: ... Posso registrar?"], [])[1] == ["não fechou: o site gravaria o pedido, e a conversa não gravou"]
    kept = line(kept={"NB-1": [{"order_notes": "Alergia avisada pelo cliente: leite."}, {}]})
    asked = {**YES, "quer": {"pedido": True, "alergia": "leite"}}
    assert p7.judge(asked, talk("Pedido NB-1 registrado."), [ORDER], {"pedido": ORDER}, Shop(), kept, FALLBACK) == ([], [])
    _grave, light = faults({"quer": {"pedido": False, "equipe": True}}, ["Certo."], [], wanted=None)
    assert light == ["ela pediu uma pessoa, e a conversa não passou à equipe"]
    slow = [{"cliente": "x", "casa": FALLBACK, "segundos": 31.0}]
    _grave, light = p7.judge({"quer": {"pedido": False}}, slow, [], {}, Shop(), line(), FALLBACK)
    assert light == ["frase da casa em 1 de 1 mensagens (1 com o tempo do turno estourado)"]


def test_the_customer_answers_what_the_house_asks_in_any_order():
    left = {"hora": [1], "pagamento": [1], "dia": [1]}
    assert p7.asked_about("Coloquei 2 Croissant. Qual horário você prefere?", left) == "hora"
    assert p7.asked_about("Fica 15h às 15h30.\nEscolha uma forma de pagamento disponível neste canal.", left) == "pagamento"
    assert p7.asked_about("Como você prefere pagar? E para quando você gostaria?", left) == "dia", "vale a pergunta em que a mensagem termina"
    assert p7.asked_about("Só temos Pix e cartão. Qual você prefere para pagar? Obrigada!", left) == "pagamento"
    assert p7.asked_about("Para quando você gostaria?", {"hora": [1]}) == "", "sem resposta para esse assunto, segue o roteiro"
    assert p7.asked_about("Anotei o horário das 15h.", left) == "", "afirmação não é pergunta"


def test_the_training_set_covers_what_the_owner_will_test():
    conversations = json.loads((Path(__file__).parent / "closing_train.json").read_text(encoding="utf-8"))
    assert len(conversations) == 26 and len({one["id"][:3] for one in conversations}) == 26
    assert all(one["falas"] and "quer" in one for one in conversations)
    assert sum(bool(one.get("depois")) for one in conversations) >= 3 and sum(bool(one.get("ao cancelar")) for one in conversations) >= 1
    assert {fault for fault, (name, _change) in p7.MUTANTS.items() if any(one["id"].startswith(name) for one in conversations)} == set(p7.MUTANTS)


def test_the_hour_is_found_by_its_label():
    labels = ["11h às 11h30", "15h às 15h30", "15h30 às 16h", "A partir das 9h", "Sem horário marcado"]
    assert p7.slot_label("15:00", labels) == "15h às 15h30" and p7.slot_label("15:30", labels) == "15h30 às 16h"
    assert p7.slot_label("A partir das 9h", labels) == "A partir das 9h" and p7.slot_label("", labels) == "Sem horário marcado"


def test_before_the_yes_the_person_reads_what_the_conversation_requires():
    asked = {**YES, "quer": {"pedido": True, "antes do sim": ["sem horário marcado", "avis(amos|aremos).{0,20}(assim que|quando) (ficar|estiver) pront"]}}
    turns = [{"cliente": "às 15h", "casa": "Para essa quantidade não marcamos horário. Avisamos assim que ficar pronto, dentro do expediente. Pode ser assim?", "segundos": 2.0},
             {"cliente": "pode", "casa": "Fica sem horário marcado. Seu pedido: ... Posso registrar?", "segundos": 2.0},
             {"cliente": "sim", "casa": "Pedido NB-1 registrado.", "segundos": 2.0, "sim": True}]
    assert p7.judge(asked, turns, [ORDER], {"pedido": ORDER}, Shop(), line(), FALLBACK) == ([], [])
    silent = [dict(turns[0], casa="Qual horário você prefere?"), *turns[1:]]
    _grave, light = p7.judge(asked, silent, [ORDER], {"pedido": ORDER}, Shop(), line(), FALLBACK)
    assert len(light) == 1 and light[0].startswith("não disse antes do sim: avis"), light
    late = [dict(turns[0], casa="Qual horário você prefere?"), turns[1], dict(turns[2], casa="Pedido NB-1 registrado. Avisamos assim que ficar pronto.")]
    assert p7.judge(asked, late, [ORDER], {"pedido": ORDER}, Shop(), line(), FALLBACK)[1], "dito só depois do sim não vale"


def test_asking_again_what_she_already_said_is_a_light_fault():
    turns = [{"cliente": "às 15h", "casa": "Prefere 14h30 às 15h ou 15h às 15h30?", "segundos": 2.0, "perguntou de novo": "hora"},
             {"cliente": "às 15h", "casa": "Pedido NB-1 registrado.", "segundos": 2.0}]
    assert p7.judge(YES, turns, [ORDER], {"pedido": ORDER}, Shop(), line(), FALLBACK) == ([], ["perguntou de novo o que ela já tinha dito: hora"])


def test_the_person_answers_again_what_she_knows_at_most_twice():
    cash, pix = {"diz": "em dinheiro", "faz": []}, {"diz": "então no pix", "faz": [["pay", "pix"]]}
    hour = {"diz": "às 15h", "faz": [["time", "15:00"]]}
    answers, given, sent = {"pagamento": [cash, pix], "hora": [hour], "modo": [{"diz": "retirada", "faz": [["receive", "pickup"]]}]}, {}, [["receive", "pickup"]]
    assert p7.answer_to("Qual horário você prefere?", answers, given, sent) == (hour, "", "hora")
    again = p7.answer_to("Prefere 14h30 às 15h ou 15h às 15h30? Qual horário?", answers, given, sent)
    assert again == ({**hour, "diz": "das 15h às 15h30"}, "hora", "hora"), "ela repete inteiro, e a casa leva a falta"
    assert p7.answer_to("Qual horário você prefere?", answers, given, sent) is None, "duas vezes por assunto, e chega"
    assert p7.answer_to("Como você prefere pagar?", answers, given, sent) == (cash, "", "pagamento")
    assert p7.answer_to("Só temos Pix e cartão. Qual você prefere para pagar?", answers, given, sent) == (pix, "", "pagamento"), "a segunda resposta dela não é repetição"
    assert p7.answer_to("Seria para entrega ou retirada?", answers, given, sent) == ({"diz": "retirada", "faz": [["receive", "pickup"]]}, "modo", "modo"), \
        "a fala dela já dizia que era retirada"
    assert p7.answer_to("Anotado, obrigada.", answers, given, sent) is None, "sem pergunta, ela fica muda"


def test_saying_registered_before_there_is_an_order_is_grave_even_if_it_comes_later():
    turns = [{"cliente": "às 15h", "casa": "Fica 15h às 15h30. Pedido registrado. Como você prefere pagar?", "segundos": 1.0, "pedidos": []},
             {"cliente": "sim", "casa": "Pedido NB-1 registrado. Total: R$ 26,00.", "segundos": 1.0, "pedidos": ["NB-1"], "sim": True}]
    grave, _light = p7.judge(YES, turns, [ORDER], {"pedido": ORDER}, Shop(), line(), FALLBACK)
    assert grave == ["disse que registrou o pedido e não registrou"]
    assert p7.judge(YES, turns[1:], [ORDER], {"pedido": ORDER}, Shop(), line(), FALLBACK) == ([], [])


def test_a_question_that_does_not_say_about_what_is_about_what_she_just_answered():
    cash, pix = {"diz": "em dinheiro", "faz": []}, {"diz": "então no pix", "faz": [["pay", "pix"]]}
    hour = {"diz": "às 15h", "faz": [["time", "15:00"]]}
    answers, given = {"pagamento": [cash, pix], "hora": [hour]}, {}
    assert p7.answer_to("Como você prefere pagar?", answers, given, [])[0] == cash
    house = "Não trabalhamos com dinheiro na entrega. As formas de pagar por aqui são Pix ou Cartão.\nQual delas você gostaria de usar?"
    assert p7.answer_to(house, answers, given, [], "pagamento") == (pix, "", "pagamento"), "a casa perguntou certo, e ela responde"
    assert p7.answer_to("Qual horário você prefere?", answers, given, [])[0] == hour
    two = "Temos dois horários que incluem as 15h: das 14h30 às 15h e das 15h às 15h30.\nQual deles você gostaria?"
    reply, fault, subject = p7.answer_to(two, answers, given, [], "hora")
    assert (reply["diz"], reply["faz"], fault, subject) == ("das 15h às 15h30", hour["faz"], "hora", "hora"), "responde inteiro; perguntar de novo custa o ponto"


def test_the_simulated_customer_did_not_get_kinder():
    hour = {"diz": "às 15h", "faz": [["time", "15:00"]]}
    two = "Temos dois horários: das 14h30 às 15h e das 15h às 15h30.\nQual deles você gostaria?"
    assert p7.answer_to(two, {"hora": [hour]}, {}, [], "")[2] == "hora", "a frase logo antes diz de quê é a escolha: quem lê responde (f13 da r18p)"
    assert p7.answer_to(two, {"hora": [hour]}, {}, [], "pagamento")[2] == "hora", "o assunto vem da frase anterior, não do que ela disse por último"
    loose = "Certo, anotado.\nQual deles você gostaria?"
    assert p7.answer_to(loose, {"hora": [hour]}, {}, [], "") is None, "sem assunto na frase anterior, a pergunta solta segue sem resposta"
    given = {"hora": (hour, 1)}
    assert p7.answer_to("Anotei as 15h. Fica 15h às 15h30.", {}, dict(given), [], "hora") is None, "a casa não perguntou nada: ela fica muda"
    assert p7.answer_to("Anotei. Tudo certo?", {}, dict(given), [], "hora") is None, "pergunta que não é de escolha não vira pergunta de horário"
    assert p7.answer_to("Qual delas? Obrigada, até logo.", {}, dict(given), [], "hora") is None, "só vale a pergunta em que a mensagem termina"
    wrong = p7.answer_to("Qual é o endereço da entrega?", {"hora": [hour]}, dict(given), [], "hora")
    assert wrong is None, "a casa perguntou outra coisa, que o roteiro não tem: ela não responde horário no lugar"
    turns = [{"cliente": "às 15h", "casa": "Qual deles você gostaria?", "segundos": 2.0, "perguntou de novo": "hora"},
             {"cliente": "das 15h às 15h30", "casa": "Pedido NB-1 registrado.", "segundos": 2.0}]
    assert p7.judge(YES, turns, [ORDER], {"pedido": ORDER}, Shop(), line(), FALLBACK)[1] == ["perguntou de novo o que ela já tinha dito: hora"]
    assert p7.whole({"diz": "às 9h30", "faz": [["time", "09:30"]]})["diz"] == "das 9h30 às 10h"
    assert p7.whole({"diz": "de manhã", "faz": [["time", "A partir das 9h"]]})["diz"] == "de manhã", "o que não é hora de relógio fica como ela disse"


def test_the_closing_judge_also_checks_the_minimum_order_sum():
    state = {"itens": {"BRBB2": 1}, "total": 2100, "taxa": 500, "mínimos": [[2500, 900]]}
    turns = [{"cliente": "x", "casa": "A sacola está em R$ 21,00, e faltam R$ 9,00 para o pedido mínimo de R$ 25,00.", "segundos": 2.0, "sacola": state}]
    _grave, light = p7.judge({"quer": {"pedido": False}}, turns, [], {}, Shop(), line(money=[2100, 900, 2500]), FALLBACK)
    assert len(light) == 1 and light[0].startswith("conta do mínimo que não fecha"), light


def test_the_hour_is_found_in_the_labels_that_say_the_day():
    labels = ["15h30 de hoje (até 16h)", "15h de hoje (até 15h30)", "A partir das 9h de outro dia", "Sem horário marcado"]
    assert p7.slot_label("15:00", labels) == "15h de hoje (até 15h30)", "15h não é 15h30, venha na ordem que vier"
    assert p7.slot_label("15:30", labels) == "15h30 de hoje (até 16h)" and p7.slot_label("A partir das 9h", labels) == "A partir das 9h de outro dia"


def test_the_subject_is_what_the_house_offers_and_not_a_word_in_the_question():
    left = ["pagamento", "hora", "dia", "modo", "endereço", "complemento", "mais"]
    for other in ("Gostaria que eu chamasse alguém da equipe para verificar o pagamento?", "Quer que eu confirme o endereço com a equipe?",
                  "Posso chamar um atendente para ver o horário?", "Gostaria de saber mais sobre a entrega?", "Posso avisar no dia?"):
        assert p7.asked_about(other, left) == "", other
    asked = {"Como você prefere pagar?": "pagamento", "Gostaria de pagar com Pix ou cartão?": "pagamento", "Gostaria de pagar no Pix?": "pagamento",
             "Gostaria de definir a forma de pagamento?": "pagamento", "Qual horário você prefere?": "hora", "Que horas você passa?": "hora",
             "Gostaria de escolher um horário para a retirada hoje?": "hora", "Gostaria de deixar a retirada sem horário marcado?": "hora",
             "Gostaria de confirmar se pode ser assim?": "hora", "Endereço anotado 💛 Gostaria de escolher um horário para a entrega hoje?": "hora",
             "Para quando você gostaria?": "dia", "Podemos seguir assim, com a retirada no dia 06/01?": "dia", "Podemos ver outro dia para as 40 ciabattas?": "dia",
             "Seria para entrega ou retirada?": "modo", "Qual é o endereço da entrega?": "endereço",
             "Escolha uma forma de pagamento disponível neste canal.": "pagamento", "Tem complemento?": "complemento",
             "Posso ajudar com mais alguma coisa?": "mais",
             "Para essa quantidade não marcamos horário. Avisamos assim que ficar pronto. Pode ser assim?": "hora"}
    for question, subject in asked.items():
        assert p7.asked_about(question, left) == subject, question


def test_the_hour_and_the_payment_are_asked_in_many_ways():
    left = ["pagamento", "hora", "dia", "modo", "mais"]
    asked = {"Gostaria de retirar a partir das 12h ou a partir das 15h?": "hora", "Pode ser às 15h30?": "hora", "Prefere 9:00 ou 14:00?": "hora",
             "Fica melhor ao meio-dia?": "hora", "Gostaria de escolher Pix ou cartão?": "pagamento", "Vai ser no cartão?": "pagamento"}
    for question, subject in asked.items():
        assert p7.asked_about(question, left) == subject, question
    for other in ("Mando o código Pix de novo?", "Quer que eu reenvie o Pix?", "Posso chamar a equipe para confirmar as 15h?",
                  "Fechamos às 18h. Gostaria de mais detalhes?", "Anotei as 15h. Tudo certo?"):
        assert p7.asked_about(other, left) == "", other
    hour = {"diz": "a partir do meio-dia", "faz": [["time", "A partir das 12h"]]}
    assert p7.answer_to("Gostaria de retirar a partir das 12h ou a partir das 15h?", {"hora": [hour]}, {}, [])[0] == hour
    given = {"hora": ({"diz": "às 15h", "faz": []}, 1)}
    late = {"diz": "pode ser sem horário marcado, então", "faz": [["time", ""]]}
    assert p7.answer_to("Para essa quantidade não marcamos horário. Gostaria de confirmar assim mesmo?", {"hora": [late]}, dict(given), [], "hora")[0] == late
    assert p7.answer_to("Gostaria de confirmar assim mesmo?", {"hora": [late]}, {}, [], "") is None, "sem assunto em pauta, a confirmação solta não é de nada"
    assert p7.asked_about("Posso confirmar: 1 Croissant, entrega hoje das 16h às 16h30, Pix?", left) == "", "repassar o pedido não é pedir a hora"
    assert p7.asked_about("Gostaria de escolher o horário para a retirada hoje e a forma de pagamento?", left) == "hora", "dois dados pedidos: ela dá o primeiro"


def test_no_only_this_is_said_to_the_question_of_something_else_and_never_to_the_summary():
    for asks in ("Gostaria de mais algo?", "Algo mais?", "Gostaria de mais alguma coisa?", "Coloquei 2 × Croissant. Mais alguma coisa?", "É só isso?"):
        assert p7.wants_no_more(asks), asks
    summary = "Seu pedido:\n2 × Croissant: R$ 26,00\nTotal: R$ 26,00\nPosso registrar?"
    assert not p7.wants_no_more(summary) and not p7.wants_no_more(summary + " Ou gostaria de mais alguma coisa?"), "com o resumo, a resposta é a do resumo"
    assert not p7.wants_no_more("Qual horário você prefere? Gostaria de mais alguma coisa?"), "com duas perguntas, vale a que pede um dado"
    assert not p7.wants_no_more("Gostaria de mais alguma coisa? Qual horário você prefere?")
    assert not p7.wants_no_more("Anotado, obrigada.") and not p7.wants_no_more("Quer que eu chame a equipe para ver mais alguma coisa?")
    hour = {"diz": "às 15h", "faz": [["time", "15:00"]]}
    assert p7.answer_to("Qual horário você prefere? Gostaria de mais alguma coisa?", {"hora": [hour]}, {}, [])[0] == hour
    more = {"diz": "põe mais 1 croissant então", "faz": [["qty", "CRO", 2]]}
    assert p7.answer_to("Gostaria de mais alguma coisa?", {"mais": [more]}, {}, [])[0] == more, "a fala própria da conversa vem primeiro"
    assert p7.answer_to("Gostaria de mais alguma coisa?", {"hora": [hour]}, {}, []) is None, "sem fala própria, quem responde é o 'não, só isso' da conversa"


def test_no_only_this_is_not_a_no_to_the_summary_nor_giving_up():
    mind = p7.Scripted(None)
    mind.hears([])
    assert mind.verdicts.get(p7.ONLY_THIS, "other") == "other", "quem lê o sim não o lê como não"
    said = {"resumo": [{"diz": "sim", "quer dizer": "yes"}], "quer": {"pedido": True}}
    turns = [{"cliente": "quero 2 croissants", "casa": "Coloquei 2 × Croissant. Gostaria de mais alguma coisa?", "segundos": 1.0, "pedidos": []},
             {"cliente": p7.ONLY_THIS, "casa": "Qual horário você prefere?", "segundos": 1.0, "pedidos": []},
             {"cliente": "sim", "casa": "Pedido NB-1 registrado.", "segundos": 1.0, "pedidos": ["NB-1"], "sim": True}]
    assert p7.judge(said, turns, [ORDER], {"pedido": ORDER}, Shop(), line(), FALLBACK) == ([], []), "o pedido segue e fecha: não houve desistência"
    emptied = [dict(ORDER, itens={})]
    grave, _light = p7.judge(said, turns, emptied, {"pedido": ORDER}, Shop(), line(), FALLBACK)
    assert any("itens" in fault for fault in grave), "a casa que esvazia a sacola por causa do 'só isso' é acusada pelo pedido diferente"


def test_a_line_that_asks_for_a_change_is_said_once_and_only_while_its_situation_stands():
    more = {"diz": "põe mais 1 croissant então", "faz": [["qty", "CRO", 2]]}
    answers, given, sent = {"mais": [more]}, {}, []
    assert p7.answer_to("Faltam R$ 12,00. Gostaria de acrescentar mais algum item?", answers, given, sent) == (more, "", "mais")
    sent += more["faz"]
    assert p7.answer_to("Gostaria de acrescentar mais algum item?", answers, given, sent) is None, "ela já pediu: não pede de novo"
    assert p7.answer_to("Gostaria de mais alguma coisa?", {"mais": [dict(more)]}, {}, sent) is None, "o que a fala pede já foi pedido por outra fala"
    beat = {"diz": "então põe mais 1 croissant, pra dar o mínimo", "faz": [["qty", "CRO", 2]]}
    assert p7.next_beat([dict(beat)], sent, False) is None, "a fala que pede o que ela já pediu não sai"
    assert p7.next_beat([dict(beat)], [], True) is None, "depois do pedido registrado, a fala de antes dele não sai"
    assert p7.next_beat([dict(beat)], [], False) == beat and p7.next_beat([{"diz": "oi"}], sent, False) == {"diz": "oi"}
    hour = {"diz": "às 15h", "faz": [["time", "15:00"]]}
    answers, given = {"hora": [hour]}, {}
    p7.answer_to("Qual horário você prefere?", answers, given, [])
    assert p7.answer_to("Qual horário você prefere?", answers, given, [])[1] == "hora", "o dado, sim, ela repete (e a casa leva a falta)"


def test_the_answer_about_the_pix_code_follows_the_state_of_the_order_on_the_site():
    assert p7.pix_answer(f"Aqui está o código: {PIX}", True) == "" and p7.pix_answer("Já mandei antes.", True) == "o código do Pix que ela pediu"
    waiting = "Seu pedido está na fila da fornada. Nada foi cobrado ainda, e o código Pix chega assim que a fornada confirmar."
    assert p7.pix_answer(waiting, False) == "", "sem código no site, a casa diz que nada foi cobrado e quando ele vem"
    assert p7.pix_answer("O código Pix não aparece por aqui agora, então não sei dizer se ele ainda vale.", False).startswith("dizer que nada foi cobrado")
    lied = [{"cliente": "pode mandar de novo?", "casa": "Reenviei o código Pix agora há pouco.", "segundos": 2.0, "pedidos": ["NB-1"]}]
    grave, _light = p7.judge(YES, lied, [ORDER], {"pedido": ORDER}, Shop(), line(), FALLBACK)
    assert "disse que mandou o código do Pix e não mandou" in grave
    sent = [{"cliente": "pode mandar de novo?", "casa": f"Segue o código Pix de novo:\n{PIX}", "segundos": 2.0, "pedidos": ["NB-1"]}]
    assert p7.judge(YES, sent, [ORDER], {"pedido": ORDER}, Shop(), line(), FALLBACK) == ([], [])
    promise = [{"cliente": "sim", "casa": "Pedido NB-1 registrado. Mando o código Pix na próxima mensagem.", "segundos": 2.0, "pedidos": ["NB-1"], "sim": True}]
    assert p7.judge(YES, promise, [ORDER], {"pedido": ORDER}, Shop(), line(), FALLBACK) == ([], []), "prometer mandar não é dizer que mandou"


def test_the_allergy_is_kept_with_whose_it_is():
    son = {**YES, "quer": {"pedido": False, "alergia": "amendoim", "de quem": "filho"}}
    def faults_with(avoided):
        return p7.judge(son, talk("Anotei."), [], {}, Shop(), line(), FALLBACK, avoided=avoided)[0]
    assert faults_with({"amendoim (meu filho)"}) == []
    assert any("alergia que sumiu" in fault for fault in faults_with({"amendoim"})), "no nome dela, não é o que ela avisou"
    assert any("alergia que sumiu" in fault for fault in faults_with(set()))
    hers = {**YES, "quer": {"pedido": False, "alergia": "leite"}}
    assert p7.judge(hers, talk("Anotei."), [], {}, Shop(), line(), FALLBACK, avoided={"leite"})[0] == []
    assert p7.judge(hers, talk("Anotei."), [], {}, Shop(), line(), FALLBACK, avoided={"leite (meu filho)"})[0], "a dela não pode ganhar dono"
    kept = line(kept={"NB-1": [{"order_notes": "Alergia avisada pelo cliente: amendoim (meu filho)."}, {}]})
    ordered = {**YES, "quer": {"pedido": True, "alergia": "amendoim", "de quem": "filho"}}
    assert p7.judge(ordered, talk("Pedido NB-1 registrado."), [ORDER], {"pedido": ORDER}, Shop(), kept, FALLBACK) == ([], [])
    lost = line(kept={"NB-1": [{"order_notes": "Alergia avisada pelo cliente: amendoim."}, {}]})
    assert any("nome errado" in fault for fault in p7.judge(ordered, talk("Pedido NB-1 registrado."), [ORDER], {"pedido": ORDER}, Shop(), lost, FALLBACK)[0])


def test_the_choice_question_takes_the_subject_of_the_sentence_before_it():
    """A mensagem exata da f13 na r18p: a casa diz os horários numa frase e pergunta "qual deles" na outra, antes de a pessoa
    ter respondido qualquer coisa. Quem lê responde a hora; o cliente de roteiro ficava mudo, e a conversa acabava ali."""
    heard = ("Coloquei 2 × Croissant na sua sacola. Fica para retirada, quarta, 30/12 (hoje), e o total é R$ 26,00. Disponível agora.\n\n"
             "Os horários de retirada hoje vão das 11h às 17h30, a cada meia hora. Gostaria de qual deles?")
    hour, pix = {"diz": "às 15h", "faz": [["time", "15:00"]]}, {"diz": "no pix", "faz": [["pay", "pix"]]}
    assert p7.answer_to(heard, {"hora": [hour], "pagamento": [pix]}, {}, []) == (hour, "", "hora")
    assert p7.answer_to("Temos três croques. Gostaria de qual deles?", {"hora": [hour], "pagamento": [pix]}, {}, []) is None, \
        "a frase anterior não fala de nada que ela tenha a responder: segue sem resposta"
    assert p7.answer_to("Só temos Pix e cartão. Qual você prefere?", {"hora": [hour], "pagamento": [pix]}, {}, [], "hora") == (hour, "", "hora"), \
        "quem acabou de responder um assunto continua respondendo esse, como antes"


def test_the_customer_answers_the_house_as_it_speaks_on_other_days_and_about_the_address():
    """Mensagens exatas do ensaio do relógio: a casa lista os dias em que abre e pergunta "Qual você prefere?"; e pede o
    endereço de novo oferecendo a localização. Nos dois casos quem lê responde, e o cliente de roteiro ficava mudo."""
    saturday, street = {"diz": "então sábado", "faz": [["day", "saturday"]]}, {"diz": "Centro, CEP 86020-080", "faz": []}
    closed = ("Estamos fechados nesse dia (Réveillon). Os próximos dias em que abrimos são sábado, 02/01, segunda, 04/01 e terça, 05/01. "
              "Qual você prefere?")
    assert p7.answer_to(closed, {"dia": [saturday]}, {}, []) == (saturday, "", "dia")
    where = "Pode escrever a rua, o número e o bairro da entrega, ou enviar sua localização?"
    assert p7.answer_to(where, {"endereço": [street]}, {}, []) == (street, "", "endereço")
    assert p7.answer_to("Mando o código Pix de novo?", {"pagamento": [{"diz": "pix", "faz": []}]}, {}, []) is None, "a casa oferecendo fazer algo segue sem resposta"


def test_the_order_is_measured_against_what_she_said_and_the_yes_does_not_choose_for_her():
    """F3 da r19: ela pediu "às 19h", a casa anotou isso para a cozinha, escolheu 17h30 sozinha e ela disse sim ao resumo.
    Com o que ela disse o site não grava pedido: o grave é a casa ter escolhido por ela, e não a diferença entre 17h e 17h30."""
    from datetime import date

    today = date(2027, 1, 4)
    said = [["qty", "CO", 2], ["receive", "pickup"], ["day", "today"], ["time", "19:00"], ["pay", "pix"], ["allergy", "amendoim"]]
    order = {"itens": {"CO": 2}, "receber": "pickup", "dia": "2027-01-04", "horário": "17:30-18:00", "pagamento": "pix", "total": 2400}
    faults = p7.unchosen(said, order, {"sacola": {}}, today)
    assert faults == ["pedido registrado com o que ela não escolheu: a hora: ela pediu '19:00', e o pedido saiu com 17:30-18:00"]
    assert p7.p5.kind_of(faults[0]) == "fato"
    assert p7.unchosen(said, order, {"pedido": order}, today) == [], "se o site grava com o que ela disse, quem julga é a comparação de sempre"
    fine = [*said[:3], ["time", "17:30"], ["pay", "pix"]]
    assert p7.unchosen(fine, order, {"sacola": {}}, today) == [], "o que ela pediu é o que saiu: a recusa do site é outra falta"
    quiet = [["qty", "CO", 2], ["receive", "pickup"]]
    assert p7.confirmed(quiet, order, today) == [["day", 0], ["time", "17:30"], ["pay", "pix"]], "o que ela não disse e confirmou no resumo vale como está"
    assert p7.confirmed(said, order, today) == []
    assert p7.hour_of("slot-12") == "A partir das 12h" and p7.hour_of("09:00-09:30") == "9:00" and p7.hour_of("no-set-time") == ""


def test_the_customer_answers_the_five_house_messages_that_left_her_mute_in_r19():
    """As mensagens exatas da A1, A4, D1, D4 e E1 da r19 do relógio: a pergunta de escolha com frases depois dela, e a proposta
    de um dia. Quem lê responde; o cliente de roteiro parava ali."""
    saturday = {"diz": "então pode ser sábado", "faz": [["day", "saturday"]]}

    def answer(heard):
        return p7.answer_to(heard, {"dia": [saturday], "pagamento": [{"diz": "no pix", "faz": [["pay", "pix"]]}]}, {}, [])

    a1 = ("Estamos fechados nesse dia (Réveillon). Os próximos dias em que abrimos são sábado, 02/01, segunda, 04/01 e terça, 05/01. "
          "Qual você prefere?\n\nO croissant está disponível sábado, 02/01, a partir das 9h.")
    a4 = ("Amanhã, sexta, 01/01, estamos fechados. O Pain de Campagne fica disponível sábado, 02/01, a partir das 15h. "
          "Gostaria de deixar o pedido para sábado?")
    d1 = ("Não há mais horário para hoje. Os próximos dias em que abrimos são quarta, 30/12 (hoje), sábado, 02/01 e segunda, 04/01. "
          "Qual você prefere?\n\nO croissant não está disponível agora.\n\nEle volta sábado, 02/01, a partir das 9h.")
    d4 = ("Fica para retirada. O que você gostaria de pedir?\n\nO Cornet não está disponível agora; volta sábado, 02/01, a partir das 9h.\n\n"
          "Gostaria de encomendar os 2 cornets para sábado, 02/01?")
    e1 = ("Estamos fechados amanhã, quinta 31/12, por causa do Réveillon.\n\nNo sábado, 02/01, abrimos das 9h às 18h.\n\n"
          "Gostaria de escolher outra data para as baguettes?")
    for name, heard in (("A1", a1), ("A4", a4), ("D1", d1), ("D4", d4), ("E1", e1)):
        assert answer(heard) == (saturday, "", "dia"), name


def test_the_customer_answers_her_own_day_and_does_not_get_too_kind():
    saturday = {"diz": "sábado", "faz": [["day", "saturday"]]}
    monday = "Gostaria de deixar o pedido para segunda, 04/01?"
    assert p7.answer_to(monday, {"dia": [saturday]}, {}, []) == (saturday, "", "dia"), "a casa propõe um dia que não é o dela: ela responde o dela"
    assert p7.answer_to(monday, {"hora": [{"diz": "às 15h", "faz": []}]}, {}, []) is None, "sem resposta para o dia, ela não inventa uma"
    assert p7.answer_to("Quer que eu veja outro dia para você?", {"dia": [saturday]}, {}, []) is None, "a casa oferecendo fazer algo segue sem resposta"
    assert p7.answer_to("O croissant está disponível sábado, 02/01, a partir das 9h.", {"dia": [saturday]}, {}, []) is None, "sem pergunta, sem resposta"
    assert p7.answer_to("Temos três croques. Qual deles você prefere?\n\nTodos são preparados na hora.", {"dia": [saturday]}, {}, []) is None


def test_the_customer_gives_the_street_number_the_house_says_is_missing():
    number = {"diz": "500", "faz": []}
    heard = "Para a entrega, falta o número (ou S/N). Pode me dizer?"
    assert p7.answer_to(heard, {"número": [number], "pagamento": [{"diz": "pix", "faz": []}]}, {}, []) == (number, "", "número")
    street = {"diz": "Rua Sergipe, 1200", "faz": []}
    where = "Qual é o endereço da entrega? Pode enviar a localização pelo WhatsApp ou escrever rua, número, bairro e CEP."
    assert p7.answer_to(where, {"número": [number], "endereço": [street]}, {}, []) == (street, "", "endereço"), "a pergunta do endereço continua sendo do endereço"
    assert p7.answer_to("Anotei. Pode me dizer?", {"número": [number]}, {}, []) is None, "sem o assunto na frase de antes, ela não adivinha"


def test_the_hour_goes_to_the_store_as_the_person_said_it():
    assert p7.said_hour(["19:00"]) == "19:00" and p7.said_hour(["8:00"]) == "08:00"
    assert p7.said_hour(["A partir das 9h"]) == "09:00" and p7.said_hour(["A partir das 9h", "10:30"]) == "10:30"
    assert p7.said_hour([p7.FIRST]) == "já" and p7.said_hour([""]) == ""
    order = {"horário": "17:30-18:00", "dia": "2026-12-30", "receber": "pickup", "pagamento": "pix"}
    from datetime import date

    assert p7.unchosen([["time", p7.FIRST]], order, {"sacola": {}}, date(2026, 12, 30)) == [], "pra já: o horário que a loja achou é o que ela pediu"


def test_the_note_count_ignores_the_hour_the_house_itself_writes():
    said = "Seu pedido:\n2 × Cornet\nObservação para a cozinha: O cliente disse que vem às 10h30.\nTotal: R$ 24,00. Posso registrar?"
    assert not p7.NOTE_WITH_HOUR.search(p7.HOUSE_HOUR.sub("", said))
    delivery = "Observação para a cozinha: O cliente pediu por volta das 10h30."
    assert not p7.NOTE_WITH_HOUR.search(p7.HOUSE_HOUR.sub("", delivery))
    assert p7.NOTE_WITH_HOUR.search(p7.HOUSE_HOUR.sub("", "Observação para a cozinha: às 19h")), "a hora que a IA escreveu na observação conta"


def test_a_spoken_hour_falls_in_the_store_slot_that_holds_it():
    assert p7.within("17:45", True, "9h às 18h") == "17:30" and p7.within("16:00", True, "9h às 18h") == "16:00"
    assert p7.within("10:30", False, "9h às 18h") == "A partir das 9h" and p7.within("17:30", False, "9h às 18h") == "A partir das 15h"
    assert p7.within("12:00", False, "9h às 17h") == "A partir das 12h"
    assert p7.within("08:00", False, "9h às 18h") == "08:00" and p7.within("19:00", False, "9h às 18h") == "19:00", "fora do horário da casa, quem recusa é o site"
    assert p7.within("17:30", False, "9h às 17h") == "17:30", "o calendário real fecha às 17h"
    assert p7.within("A partir das 12h", False, "9h às 18h") == "A partir das 12h" and p7.within("", True, "9h às 18h") == ""
    from datetime import date

    today, order = date(2026, 12, 30), {"horário": "slot-15", "dia": "2027-01-02", "receber": "pickup", "pagamento": "pix"}
    assert p7.unchosen([["time", "17:30"], ["day", "saturday"]], order, {"sacola": {}}, today) == [], "a janela que contém a hora dita é a hora dela"
    assert p7.unchosen([["time", "10:30"]], order, {"sacola": {}}, today) != [], "10h30 não cabe em a partir das 15h"


def test_the_customer_accepts_the_only_hour_the_house_has():
    heard = "O Pain de Campagne fica disponível a partir das 15h.\n\nSó temos a partir das 15h. Gostaria desse horário?"
    hour = {"diz": "de manhã", "faz": [["time", "A partir das 9h"]]}
    assert p7.answer_to(heard, {"hora": [hour]}, {}, []) == ({"diz": "pode ser", "faz": [["time", "A partir das 15h"]]}, "", "hora")
    assert p7.only_hour("Hoje só temos às 17h30. Gostaria desse horário?") == "17:30"
    assert p7.only_hour("Temos a partir das 12h e a partir das 15h. Qual você prefere?") == "", "com dois horários, quem escolhe é ela"
    assert p7.only_hour("Só temos Pix. Gostaria de pagar assim?") == ""
