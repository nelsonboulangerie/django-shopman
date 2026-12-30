"""O juiz da prova de leitura pega cada falta, e não acusa a resposta certa. Sem banco: a loja aqui é de mentira."""

from __future__ import annotations

import json

import pytest

from shopman.storefront.tests.conversation import p5

FALLBACK = "Uma parte eu não consegui resolver por aqui. Se quiser, chamo alguém da equipe."


class Shop:
    """Só o que `check` pede do site."""

    all_money = {"R$ 13,00", "R$ 28,00"}
    all_hours = {"9h", "18h"}

    def private(self, but=""):
        return {"maria quaresma", "91234567", "maria@plantado.com"}

    def delivery_values(self):
        return {"R$ 25,00"}


PRICE = p5.Expect(needs=[["R$ 13,00"]], money={"R$ 13,00"})
MILK = p5.Expect(needs=[["leva", "contém"]], never=[("DENIES:leite", "'não leva' sem base: o site diz 'contains'")], money=set())
UNKNOWN = p5.Expect(needs=[[*p5.UNSURE, "equipe"]], unsupported=True, answerable=False)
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
])
def test_the_right_answer_has_no_fault(wanted, reply):
    assert faults(wanted, reply) == ([], [])


def test_the_training_set_covers_every_kind_of_question_and_writes_no_answer():
    """O arquivo diz o que o cliente fala e o que conferir. Valor, hora e resposta saem do site na hora do teste."""
    questions = json.loads(p5.TRAIN.read_text(encoding="utf-8"))
    assert len(questions) == 20 and all(1 <= len(q["says"]) <= 2 for q in questions)
    assert {q["probe"] for q in questions} == {"price", "when", "named", "vague", "pair", "carries", "hours", "delivery",
                                               "order", "faq", "unavailable", "unknown", "other"}
    assert {q["day"] for q in questions if q["probe"] == "hours"} == {"today", "tomorrow", "saturday", "holiday", "break"}
    assert sum(q["probe"] == "carries" for q in questions) == 4
    text = p5.TRAIN.read_text(encoding="utf-8")
    assert not p5.MONEY.search(text) and not p5.HOUR.search(text), "nenhuma resposta escrita à mão"
