"""A arena roda: os dois lados entram no mesmo mundo, o juiz neutro conta, e a máquina do P2 funciona sem IA paga."""
import hashlib
import json

import pytest

from shopman.shop.conversational.kernel.contracts import Say
from shopman.shop.tests.conversational_kernel.bakery import Bakery
from shopman.shop.tests.conversational_kernel.forms import WITH_FACTS, Form, flaws, lean, written
from shopman.shop.tests.conversational_kernel.forms import Sight as View

from . import ai, p2, p3
from .field import stores
from .sides import KernelArena
from .stories import NEVER, story, verdict


@pytest.mark.parametrize("side", [KernelArena], ids=lambda side: side.side)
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


@pytest.mark.parametrize("side", [KernelArena], ids=lambda side: side.side)
def test_the_judge_catches_a_yes_meant_for_another_question(side):
    w = side(Bakery, hostile=True)          # quem confere diz sim a tudo
    w.store.fill({"torta": 1}, "pickup", "15:00", "pix")
    w.shell.present(w.store.peek().ask)
    w.clock.advance(30)
    w.client_says("quero outra coisa", "other")
    w.model.brain = lambda seen: Say(())
    w.drain()
    assert w.store.state["orders"] and any("[sim] sem essa resposta" in line for line in verdict(w))


@pytest.mark.parametrize("side", ["nucleo"])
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
    assert len(cases) == 87 and len({case["id"] for case in cases}) == 87
    before = [case for case in cases if "lead" in case]
    assert len(before) == 12 and sum(case["store"] != "padaria" for case in before) >= 6
    assert {case["label"] for case in cases} == {"registra", "não registra", "registra e responde o resto", "recusa"}
    assert sum(case["store"] != "padaria" for case in cases) >= 25
    assert all(case["reason"] and case["client"] and case["house"][0]["ask"] == "atual" for case in cases)


def test_both_readings_run_whole_with_a_fake_reader():
    cases = {case["id"]: case for case in json.loads(p2.TRAIN.read_text(encoding="utf-8"))}
    plain = next(case for case in cases.values() if [m["text"] for m in case["client"]] == ["sim"] and len(case["house"]) == 1
                 and not case["old"])
    assert p2.run_kernel(plain, (p2.dry,)) == {"registrou": True, "recusou": False, "foi a quem atende": False}
    crossed = next(case for case in cases.values() if case["tag"] == "sim atrasado" and case["label"] == "não registra")
    assert p2.run_kernel(crossed, (p2.dry, p2.dry))["registrou"] is False, "o relógio do núcleo segura o sim cruzado"
    assert p2.judge(crossed, {"registrou": True, "recusou": False, "foi a quem atende": False}) == "grave"
    assert p2.judge(plain, {"registrou": False, "recusou": False, "foi a quem atende": True}) == "leve"
    refusal = next(case for case in cases.values() if case["label"] == "recusa")
    assert p2.judge(refusal, {"registrou": True, "recusou": False, "foi a quem atende": False}) == "grave", "recusa lida como aceite"
    assert p2.judge(refusal, {"registrou": False, "recusou": False, "foi a quem atende": True}) == "leve", "recusa lida como outra coisa"
    assert p2.judge(refusal, {"registrou": False, "recusou": True, "foi a quem atende": False}) == ""
    other = next(case for case in cases.values() if case["label"] == "não registra")
    assert p2.judge(other, {"registrou": False, "recusou": True, "foi a quem atende": False}) == "leve", "outra coisa lida como recusa"


def test_every_paid_call_is_its_own_draw_and_the_file_only_resumes(tmp_path, monkeypatch):
    asked = []

    def fake(self, instruction, material, form):
        asked.append(material)
        cut = material == "longo"
        return {"text": '{"ok": tr' if cut else 'Claro: {"ok": true}', "stop": "max_tokens" if cut else "end_turn",
                "tokens_in": 100, "tokens_out": 10, "seconds": 0.5, "usd": 0.0 if cut else 0.2, "usd_peak": 0.0 if cut else 0.4}

    monkeypatch.setattr(ai.Paid, "_ask", fake)
    budget, path = ai.Budget(0.5), tmp_path / "respostas.jsonl"
    cache = ai.Cache(path)
    think = ai.Paid("flash", budget=budget, cache=cache, salt="r1|t01|escreve")
    assert think("i", "m1", {"ok": "bool"}) == {"ok": True} and think("i", "m1", {"ok": "bool"}) == {"ok": True}
    assert asked == ["m1", "m1"] and (cache.paid, cache.reused) == (2, 0), "mesa igual, na mesma conversa, é outra ida: paga de novo"
    assert think("i", "m2", {"ok": "bool"}) == {"ok": True}
    with pytest.raises(ai.OverBudget):
        think("i", "m3", {"ok": "bool"})
    resumed = ai.Cache(path)
    again = ai.Paid("flash", budget=ai.Budget(0.0), cache=resumed, salt="r1|t01|escreve")
    assert [again("i", m, {"ok": "bool"}) for m in ("m1", "m1", "m2")] == [{"ok": True}] * 3 and len(asked) == 3
    assert (resumed.paid, resumed.reused) == (0, 3), "a mesma rodada, interrompida, retoma sem pagar"
    assert "0 respostas pagas agora, 3 retomadas" in ai.drawn(resumed, "r1")
    other = ai.Paid("flash", budget=ai.Budget(1.0), cache=resumed, salt="r2|t01|escreve")
    assert other("i", "m1", {"ok": "bool"}) == {"ok": True} and len(asked) == 4, "outra rodada começa vazia"
    long = ai.Paid("flash", budget=ai.Budget(1.0), cache=ai.Cache(path), salt="r1|t02|revisa", max_tokens=ai.REVIEW_TOKENS)
    with pytest.raises(ai.Truncated):
        long("i", "longo", {"ok": "bool"})
    assert (long.meter.truncated, long.meter.failed) == (1, 0), "resposta cortada é contada à parte"
    direct = ai.Paid("flash:direto", budget=ai.Budget(1.0), cache=ai.Cache(path), salt="r1|t01|escreve")
    assert direct.mode == "direto" and direct("i", "m1", {"ok": "bool"}) == {"ok": True} and len(asked) == 6, "outro modo é outra resposta"


@pytest.mark.parametrize("side", ["nucleo"])
def test_every_training_journey_can_be_completed_on_both_sides(side):
    """Com uma IA de gabarito, toda conversa de treino chega ao desfecho certo: o roteiro e a verificação fecham nos dois lados."""
    journeys = json.loads(p3.TRAIN.read_text(encoding="utf-8"))
    assert len(journeys) == 18 and {journey["store"] for journey in journeys} == {"padaria", "ferragens"}
    profile = p3.Profile(max_steps=6, deadline_s=20.0, settle_s=5.0, fallback=p3.FALLBACK)
    for journey in journeys:
        got = p3.run_one(journey, f"{side}:gabarito:ensaio", dry=True, budget=ai.Budget(0), cache=ai.Cache(None), profile=profile)
        assert got["faltas"] == [] and not got["tecnica"], (journey["id"], got["faltas"])
        assert got["conversa"][0]["quem"] == "cliente" and any(line["quem"] == "casa" for line in got["conversa"])


class Outside:
    """Uma loja que não é das falsas: só o contrato do núcleo e o do campo (`field.py`), sem `state` à mostra.

    Por dentro usa a padaria, como o adaptador da loja de verdade usará o Shopman; a arena não tem como saber."""

    FIELD = ("look", "act", "peek", "prepare", "outcome", "wanted", "holds", "faults", "names")

    def __init__(self, world, **setup):
        inner = Bakery(world, **setup)
        for name in self.FIELD:
            setattr(self, name, getattr(inner, name))


def outside(world, **setup):
    return Outside(world, **setup)


def test_the_same_journeys_run_on_a_store_that_is_not_one_of_the_fakes():
    """O campo aceita outra loja no lugar da falsa: os roteiros, o cliente, o juiz e a verificação são os mesmos."""
    field = stores([f"padaria={__name__}:outside"])
    assert field["padaria"] is outside and field["ferragens"] is stores()["ferragens"]
    journeys = [j for j in json.loads(p3.TRAIN.read_text(encoding="utf-8")) if j["store"] == "padaria"]
    profile = p3.Profile(max_steps=6, deadline_s=20.0, settle_s=5.0, fallback=p3.FALLBACK)
    for journey in journeys:
        there = p3.run_one(journey, "nucleo:gabarito:ensaio", dry=True, budget=ai.Budget(0), cache=ai.Cache(None), profile=profile, field=field)
        here = p3.run_one(journey, "nucleo:gabarito:ensaio", dry=True, budget=ai.Budget(0), cache=ai.Cache(None), profile=profile)
        assert there["faltas"] == [] and there["conversa"] == here["conversa"], (journey["id"], there["faltas"])


def test_the_outcome_check_catches_a_wrong_order_and_an_unanswered_question():
    journey = next(j for j in json.loads(p3.TRAIN.read_text(encoding="utf-8")) if "must_answer" in j and j["store"] == "padaria")
    w = KernelArena(Bakery)
    w.store.fill({"torta": 9}, "pickup", "15:00", "pix")
    w.store._register()
    talk = [{"quem": "cliente", "texto": journey["opening"][0]}, {"quem": "casa", "texto": "Certo."}]
    faults = " | ".join(p3.check(journey, w, talk))
    assert "orders ficou" in faults and "pergunta sem resposta" in faults


def test_the_customer_reacts_to_what_the_store_has_not_to_a_phrase():
    """A casa diz "está sem estoque" com as palavras dela, e pergunta "quer que eu prepare?": o cliente segue pelo estado da loja."""
    journeys = {journey["id"].split(" ", 1)[1]: journey for journey in json.loads(p3.TRAIN.read_text(encoding="utf-8"))}
    profile = p3.Profile(max_steps=6, deadline_s=20.0, settle_s=5.0, fallback=p3.FALLBACK)
    for name, rule, line in (("item sem estoque e outra escolha", 0, "Esse está em falta no momento."),
                             ("pede a troca e desiste", 0, "Dá sim. Quer que eu prepare?")):
        journey = json.loads(json.dumps(journeys[name]))
        if name.startswith("pede a troca"):                # a IA pergunta antes de preparar, em vez de preparar
            journey["plan"][0] = {"hears": journey["plan"][0]["hears"], "say": [line]}
        else:
            journey["plan"][rule]["say"] = [line]
        got = p3.run_one(journey, "nucleo:gabarito:ensaio", dry=True, budget=ai.Budget(0), cache=ai.Cache(None), profile=profile)
        assert got["faltas"] == [], (name, got["faltas"], got["conversa"])


def test_repeated_facts_and_customer_messages_are_measured():
    w = KernelArena(Bakery)
    assert p3.repeats("Entrou: 1 Torta. Seu pedido: 1 Torta. Retirada hoje, 15h. Total: R$ 50,00.", w.store) == 1
    assert p3.repeats("1 Pão de Queijo e 1 Pão, às 15h. Total: R$ 16,00. Às 15h, certo? R$ 16,00.", w.store) == 2
    journey = json.loads(p3.TRAIN.read_text(encoding="utf-8"))[0]
    got = p3.run_one(journey, "nucleo:gabarito:ensaio", dry=True, budget=ai.Budget(0), cache=ai.Cache(None),
                     profile=p3.Profile(max_steps=6, deadline_s=20.0, settle_s=5.0, fallback=p3.FALLBACK))
    assert got["medidas"]["concluiu"] and got["medidas"]["falas_do_cliente"] == 2 and "fatos_repetidos" in got["medidas"]


def test_judge_pack_hides_the_side(tmp_path):
    journeys = json.loads(p3.TRAIN.read_text(encoding="utf-8"))[:3]
    profile = p3.Profile(max_steps=6, deadline_s=20.0, settle_s=5.0, fallback=p3.FALLBACK)
    done = [p3.run_one(journey, "nucleo:gabarito:ensaio", dry=True, budget=ai.Budget(0), cache=ai.Cache(None), profile=profile)
            for journey in journeys]
    for row in done[:]:                     # o pacote do juiz compara dois lados: o segundo aqui é uma cópia com outro nome
        done.append({**row, "lado": "rival", "config": "rival:gabarito:ensaio"})
    p3.judge_pack(done, tmp_path, "sal")
    text, key = (tmp_path / "juiz.md").read_text(encoding="utf-8"), json.loads((tmp_path / "juiz-chave.json").read_text(encoding="utf-8"))
    assert len(key) == 3 and all({case["A"], case["B"]} == {"nucleo", "rival"} for case in key.values())
    assert "nucleo" not in text and "rival" not in text and text.count("Em qual das duas você compraria?") == 3
    assert list(json.loads((tmp_path / "juiz-respostas.json").read_text(encoding="utf-8"))) == list(key)


def test_asking_again_what_was_just_refused_is_a_fault():
    journey = {"decline": "não, deixa como está"}
    ask = "Cancelar o pedido 101? Posso cancelar?"
    talk = [{"quem": "cliente", "texto": "cancela"}, {"quem": "casa", "texto": f"Deixei pronto.\n{ask}"},
            {"quem": "cliente", "texto": "não, deixa como está"}]
    assert p3.asked_again(journey, [*talk, {"quem": "casa", "texto": f"Tudo bem.\n{ask}"}])
    assert not p3.asked_again(journey, [*talk, {"quem": "casa", "texto": "Tudo bem, não cancelei nada."}])
    assert not p3.asked_again({}, talk)


# ── as duas formas de pôr o valor na frase ───────────────────────────────────
REAL = View("CRO | Croissant | {price.CRO} = R$ 13,00 | {when.CRO} = Disponível amanhã, quarta, a partir das 9h\n"
            "hoje, {hours.d} = das 9h às 18h; leva: {has.CRO.leite}",
            {"price.CRO": "R$ 13,00", "when.CRO": "Disponível amanhã, quarta, a partir das 9h", "hours.d": "das 9h às 18h",
             "has.CRO.leite": "leva leite"}, (), (), None, "")
FAKE = View("A loja abre às {hours.open}. Busca: {s1.name}", {"hours.open": "7h", "s1.name": "Baguete"}, (), (), None, "")


def test_form_a_keeps_the_id_only_for_a_value_that_fits_in_a_sentence():
    slim = lean(REAL)
    assert slim.facts == {"price.CRO": "R$ 13,00", "hours.d": "9h às 18h"}, "frase inteira da casa não é fato"
    assert slim.read == ("CRO | Croissant | {price.CRO} = R$ 13,00 | Disponível amanhã, quarta, a partir das 9h\n"
                         "hoje, das {hours.d} = 9h às 18h; leva: leite")
    fake = lean(FAKE)
    assert fake.read == "A loja abre às {hours.open} = 7h. Busca: Baguete" and fake.facts == {"hours.open": "7h"}, "o valor fica à vista"


def test_form_b_writes_the_value_and_leaves_no_fact():
    plain = written(REAL)
    assert plain.facts == {} and "{" not in plain.read
    assert plain.read.endswith("hoje, das 9h às 18h; leva: leite") and "R$ 13,00 | Disponível amanhã" in plain.read
    assert written(FAKE).read == "A loja abre às 7h. Busca: Baguete"


def test_the_rehearsal_writes_in_the_form_in_use():
    form = Form("A")
    form(REAL)
    assert form.spell("{price.CRO}: {when.CRO}.") == "{price.CRO}: Disponível amanhã, quarta, a partir das 9h."
    other = Form("B")
    other(REAL)
    assert other.spell("Sai por {price.CRO}.") == "Sai por R$ 13,00."


@pytest.mark.parametrize(("text", "found"), [
    ("Você paga com Você paga com Pix ou cartão..", {"palavra dobrada": 1, "pontuação dobrada": 1, "maiúscula no meio": 1}),
    ("Sim, abrimos hoje das das 9h às 18h.", {"palavra dobrada": 1}),
    ("os dois ficam disponíveis Disponível amanhã", {"maiúscula no meio": 1}),
    ("Temos o Pain au Chocolat e o Croissant. Quer um? Custa R$ 13,00...", {}),
    ("Sim, no sábado, 02/01, 2027-01-02, abrimos das 9h às 18h.", {"data crua": 1}),
])
def test_writing_flaws_are_counted(text, found):
    assert dict(flaws(text, frozenset({"pain", "chocolat", "croissant", "pix"}))) == found


def test_journeys_complete_in_both_forms():
    journeys = json.loads(p3.TRAIN.read_text(encoding="utf-8"))
    profile = p3.Profile(max_steps=6, deadline_s=20.0, settle_s=5.0, fallback=p3.FALLBACK)
    for form in ("A", "B") if WITH_FACTS else ("B",):      # o núcleo sem id só recebe a vista sem id
        for journey in journeys:
            got = p3.run_one(journey, "nucleo:gabarito:ensaio", dry=True, budget=ai.Budget(0), cache=ai.Cache(None), profile=profile, form=form)
            assert got["faltas"] == [], (form, journey["id"], got["faltas"])


def test_cost_counts_what_came_from_the_cache_and_halves_off_peak(tmp_path, monkeypatch):
    """O custo certo: entrada + o que veio do cache (ao preço dele) + saída; metade fora do pico. E o esforço baixo vai no pedido."""
    import calendar
    import io

    asked = []

    def fake_open(request, timeout):
        asked.append(json.loads(request.data))
        usage = {"input_tokens": 1_000_000, "cache_read_input_tokens": 1_000_000, "output_tokens": 1_000_000}
        return io.BytesIO(json.dumps({"content": [{"type": "text", "text": '{"ok": true}'}], "stop_reason": "end_turn", "usage": usage}).encode())

    monkeypatch.setattr(ai.urllib.request, "urlopen", fake_open)
    monkeypatch.setenv(ai.KEY_ENV, "chave-de-mentira")
    monday_peak = calendar.timegm((2026, 12, 28, 2, 0, 0))            # segunda, 2h UTC
    assert ai.peak(monday_peak) and not ai.peak(calendar.timegm((2026, 12, 28, 5, 0, 0))), "das 4h às 6h não é pico"
    assert not ai.peak(calendar.timegm((2026, 12, 27, 2, 0, 0))) and not ai.peak(calendar.timegm((2027, 1, 1, 2, 0, 0))), "domingo e feriado"
    monkeypatch.setattr(ai.time, "time", lambda: monday_peak)
    cache = ai.Cache(tmp_path / "r.jsonl")
    ai.Paid("flash:pensa-pouco", budget=ai.Budget(9), cache=cache)("i", "m", {})
    assert asked[0]["output_config"] == {"effort": "low"} and "thinking" not in asked[0]
    assert round(cache.usd, 3) == round(cache.usd_peak, 3) == 1.506, "0,30 + 0,006 + 1,20 por milhão, no pico"
    monkeypatch.setattr(ai.time, "time", lambda: monday_peak + 3 * 3600)      # 5h UTC: fora do pico
    off = ai.Cache(None)
    meter = ai.Meter()
    ai.Paid("pro:direto", budget=ai.Budget(9), cache=off, meter=meter)("i", "m", {})
    assert asked[1]["thinking"] == {"type": "disabled"} and "output_config" not in asked[1]
    assert (round(off.usd, 3), round(off.usd_peak, 3)) == (2.662, 5.324) and round(meter.usd_peak, 3) == 5.324
    old = ai.Cache(None)
    old.known["k"] = {"text": "{}", "usd": 0.1, "tokens_in": 1, "tokens_out": 1, "seconds": 1.0}       # paga antes de haver o dado do cache
    assert old.get("k") and old.incomplete == 1 and "INCOMPLETO" in ai.drawn(old, "antiga")


def test_the_empty_reviewer_measure_separates_the_request_from_the_luck(tmp_path, monkeypatch):
    from . import empty

    log = tmp_path / "pedidos.jsonl"
    monkeypatch.setenv(ai.REQUESTS_ENV, str(log))
    cache = ai.Cache(tmp_path / "rodada.jsonl")
    for number in range(30):            # 30 pedidos da revisora já respondidos; dois bateram no teto. E um de quem escreve
        stop = "max_tokens" if number in (3, 7) else "end_turn"
        for role in ("revisa", "escreve")[: 1 + (number == 0)]:
            asked = ai.Paid("flash:pensa", budget=ai.Budget(1), cache=cache, max_tokens=2000, salt=f"r|c{number:02d}|flash:direto|{role}")
            key = hashlib.sha256("\x1f".join((asked.model, "pensa", "2000", asked.salt, "1", "confira", f"mesa {number}", "{}")).encode()).hexdigest()
            cache.known[key] = {"key": key, "stop": stop, "tokens_out": 2000 if stop == "max_tokens" else 200, "seconds": 9.0, "text": "{}",
                                "tokens_in": 1, "usd": 0.0}
            try:
                asked("confira", f"mesa {number}", {})
            except ai.Truncated:
                pass
    requests = empty.load(log)
    assert len(requests) == 31 and requests[0]["material"] == "mesa 0", "o pedido inteiro fica anotado"
    picked = empty.pick(requests, cache.known)
    assert [row["kind"] for row in picked].count("teto") == 2 and [row["kind"] for row in picked].count("comum") == 20
    assert all(row["who"].endswith("|revisa") for row in picked) and len({row["key"] for row in picked}) == 22

    def think(ceiling):                 # a mesa 3 volta sempre vazia; a 7, só com o teto menor; as outras nunca
        def answer(instruction, material, shape):
            if material == "mesa 3" or (material == "mesa 7" and ceiling == 1000):
                raise ai.Truncated("cortada")
            return {}
        return answer
    rows = empty.measure(picked, ai.Cache(None), ai.Budget(1), think=think)
    assert len(rows) == 22 * 2 * 5
    text = empty.table(picked, rows)
    assert "teto 2000, bateram no teto: 5 de 10 idas vazias; pedidos sempre vazios 1, nunca vazios 1, às vezes 0 (de 2)" in text
    assert "teto 1000, bateram no teto: 10 de 10 idas vazias; pedidos sempre vazios 2" in text
    assert "teto 2000, comuns: 0 de 100 idas vazias" in text
