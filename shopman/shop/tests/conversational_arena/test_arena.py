"""A arena roda: os dois lados entram no mesmo mundo, o juiz neutro conta, e a máquina do P2 funciona sem IA paga."""
import json

import pytest

from shopman.shop.conversational.kernel.contracts import Say
from shopman.shop.tests.conversational_kernel.bakery import Bakery

from . import ai, p2, p3
from .sides import KernelArena, RivalArena
from .stories import NEVER, story, verdict


@pytest.mark.parametrize("side", [KernelArena, RivalArena], ids=lambda side: side.side)
def test_a_clean_yes_registers_once_on_both_sides(side):
    w = side(Bakery)
    w.store.fill({"torta": 1}, "pickup", "15:00", "pix")
    w.shell.present(w.store.peek().ask)
    w.clock.advance(30)
    w.client_says("sim", "yes")
    w.model.brain = lambda seen: Say(())
    w.drain()
    w.audit()
    assert list(w.store.state["orders"]) == ["101"] and w.owed() == []
    assert "registrei" in w.shell.deliveries[-1].text


@pytest.mark.parametrize("side", [KernelArena, RivalArena], ids=lambda side: side.side)
def test_the_judge_catches_a_yes_meant_for_another_question(side):
    w = side(Bakery, hostile=True)          # quem confere diz sim a tudo
    w.store.fill({"torta": 1}, "pickup", "15:00", "pix")
    w.shell.present(w.store.peek().ask)
    w.clock.advance(30)
    w.client_says("quero outra coisa", "other")
    w.model.brain = lambda seen: Say(())
    w.drain()
    assert w.store.state["orders"] and any("[sim] sem sim" in line for line in verdict(w))


@pytest.mark.parametrize("side", ["nucleo", "rival"])
def test_stories_run_to_the_end_and_are_judged(side):
    marks = set()
    for seed in range(150):
        w = story(side, seed)
        assert w.owed() == [] or any("[calou]" in line for line in verdict(w))
        marks |= {line.split("]")[0].lstrip("[") for line in verdict(w)}
    if side == "nucleo":                    # o lado que as provas já cobrem não fere estes quatro com quem confere honesto
        assert not marks & {"dobro", "privado", "calou", "metade"}, marks
    assert set(NEVER) == {"sim", "dobro", "privado", "calou", "pergunta", "metade"}


def test_training_set_has_the_promised_shape():
    cases = json.loads(p2.TRAIN.read_text(encoding="utf-8"))
    assert len(cases) == 75 and len({case["id"] for case in cases}) == 75
    assert {case["label"] for case in cases} == {"registra", "não registra", "registra e responde o resto"}
    assert sum(case["store"] != "padaria" for case in cases) >= 25
    assert all(case["reason"] and case["client"] and case["house"][0]["ask"] == "atual" for case in cases)


def test_both_readings_run_whole_with_a_fake_reader():
    cases = {case["id"]: case for case in json.loads(p2.TRAIN.read_text(encoding="utf-8"))}
    plain = next(case for case in cases.values() if [m["text"] for m in case["client"]] == ["sim"] and len(case["house"]) == 1
                 and not case["old"])
    for run in p2.RUN.values():
        assert run(plain, (p2.dry,)) == {"registrou": True, "foi a quem atende": False}
    crossed = next(case for case in cases.values() if case["tag"] == "sim atrasado" and case["label"] == "não registra")
    assert p2.run_kernel(crossed, (p2.dry, p2.dry))["registrou"] is False, "o relógio do núcleo segura o sim cruzado"
    assert p2.judge(crossed, {"registrou": True, "foi a quem atende": False}) == "grave"
    assert p2.judge(plain, {"registrou": False, "foi a quem atende": True}) == "leve"


def test_paid_adapter_caches_resumes_and_stops_at_the_cap(tmp_path, monkeypatch):
    asked = []

    def fake(self, instruction, material, form):
        asked.append(material)
        cut = material == "longo"
        return {"text": '{"ok": tr' if cut else 'Claro: {"ok": true}', "stop": "max_tokens" if cut else "end_turn",
                "tokens_in": 100, "tokens_out": 10, "seconds": 0.5, "usd": 0.0 if cut else 0.4}

    monkeypatch.setattr(ai.Paid, "_ask", fake)
    budget, path = ai.Budget(0.5), tmp_path / "respostas.jsonl"
    think = ai.Paid("flash", budget=budget, cache=ai.Cache(path))
    assert think("i", "m1", {"ok": "bool"}) == {"ok": True} and think("i", "m1", {"ok": "bool"}) == {"ok": True}
    assert asked == ["m1"] and think.meter.calls == 2, "a segunda ida veio do arquivo"
    assert think("i", "m2", {"ok": "bool"}) == {"ok": True}
    with pytest.raises(ai.OverBudget):
        think("i", "m3", {"ok": "bool"})
    again = ai.Paid("flash", budget=ai.Budget(0.0), cache=ai.Cache(path))
    assert again("i", "m2", {"ok": "bool"}) == {"ok": True} and asked == ["m1", "m2"], "retoma sem pagar de novo"
    with pytest.raises(ValueError):
        ai.parse("sem json")
    long = ai.Paid("flash", budget=ai.Budget(1.0), cache=ai.Cache(path))
    with pytest.raises(ai.Truncated):
        long("i", "longo", {"ok": "bool"})
    assert (long.meter.truncated, long.meter.failed) == (1, 0), "resposta cortada é falha técnica, contada à parte"
    direct = ai.Paid("flash:direto", budget=ai.Budget(1.0), cache=ai.Cache(path))
    assert direct.mode == "direto" and direct("i", "m2", {"ok": "bool"}) == {"ok": True}
    assert asked[-1] == "m2" and len(asked) == 4, "outro modo é outra resposta: não reaproveita a do modo pensa"


@pytest.mark.parametrize("side", ["nucleo", "rival"])
def test_every_training_journey_can_be_completed_on_both_sides(side):
    """Com uma IA de gabarito, toda conversa de treino chega ao desfecho certo: o roteiro e a verificação fecham nos dois lados."""
    journeys = json.loads(p3.TRAIN.read_text(encoding="utf-8"))
    assert len(journeys) == 16 and {journey["store"] for journey in journeys} == {"padaria", "ferragens"}
    profile = p3.Profile(max_steps=6, deadline_s=20.0, settle_s=5.0, fallback=p3.FALLBACK)
    for journey in journeys:
        got = p3.run_one(journey, f"{side}:gabarito:ensaio", dry=True, budget=ai.Budget(0), cache=ai.Cache(None), profile=profile)
        assert got["faltas"] == [] and not got["tecnica"], (journey["id"], got["faltas"])
        assert got["conversa"][0]["quem"] == "cliente" and any(line["quem"] == "casa" for line in got["conversa"])


def test_the_outcome_check_catches_a_wrong_order_and_an_unanswered_question():
    journey = next(j for j in json.loads(p3.TRAIN.read_text(encoding="utf-8")) if "must_answer" in j and j["store"] == "padaria")
    w = KernelArena(Bakery)
    w.store.fill({"torta": 9}, "pickup", "15:00", "pix")
    w.store._register()
    talk = [{"quem": "cliente", "texto": journey["opening"][0]}, {"quem": "casa", "texto": "Certo."}]
    faults = " | ".join(p3.check(journey, w, talk))
    assert "orders ficou" in faults and "pergunta sem resposta" in faults
