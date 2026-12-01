"""A conferência antes do envio: correta, útil e aceitável; o juiz que cai nunca vira "passou"."""

from __future__ import annotations

from conversational_commerce.reply import JudgeVerdict, ReplyPart, check_reply, confer, conferred


class Judge:
    def __init__(self, answer=None, *, boom=False):
        self.answer, self.boom, self.calls = answer, boom, []

    def judge(self, *, customer, reply, previous=""):
        self.calls.append((customer, reply, previous))
        if self.boom:
            raise TimeoutError("juiz fora")
        return JudgeVerdict(self.answer, 0.9)


def base(**kw):
    return {"customer": "tem croissant?", "reply": "Croissant: Indisponível.",
            "held": False, "by_construction": True, "contract": OK, **kw}


OK = check_reply(("n1",), (ReplyPart("inform", "n1", (("fact", "croissant"),)),))
UNANSWERED = check_reply(("n1", "n2"), (ReplyPart("inform", "n1", (("fact", "croissant"),)),))


def test_template_reply_without_next_step_passes_without_judge():
    assert confer(**base()).decision == "send"  # "Indisponível." sozinho é resposta completa


def test_held_by_house_rules_is_not_acceptable():
    c = confer(**base(held=True))
    assert c.decision == "fallback" and "acceptable:held" in c.failed


def test_a_reply_that_breaks_the_contract_is_not_useful_even_by_construction():
    assert confer(**base(contract=UNANSWERED)).failed == ("useful:need_without_part",)


def test_drafted_reply_is_never_correct_while_the_judge_is_in_shadow():
    assert confer(**base(by_construction=False)).failed == ("correct:unconferred",)
    shadow = confer(**base(by_construction=False), judge=Judge("answers"))
    assert shadow.failed == ("correct:unconferred",) and shadow.judge.answer == "answers"  # registrado, sem decidir


def test_an_enforced_judge_decides_and_a_fallen_one_is_never_a_pass():
    enforce = {"judge_mode": "enforce"}
    fallen = confer(**base(by_construction=False), judge=Judge(boom=True), **enforce)
    assert fallen.decision == "fallback" and fallen.failed == ("correct:unconferred",)
    assert confer(**base(by_construction=False), judge=Judge("answers"), **enforce).decision == "send"
    assert confer(**base(), judge=Judge("off_target"), **enforce).failed == ("useful:judge_off_target",)
    assert confer(**base(), judge=Judge("contradicts"), **enforce).failed == ("correct:judge_contradicts",)


def test_the_judge_in_shadow_never_fails_a_template_reply():
    assert confer(**base(), judge=Judge("off_target")).decision == "send"
    assert confer(**base(), judge=Judge("contradicts")).decision == "send"


def test_a_fallen_judge_does_not_block_a_template_reply():
    assert confer(**base(), judge=Judge(boom=True)).decision == "send"


def test_shadow_sends_the_candidate_and_enforce_sends_the_safe_alternative():
    c = confer(**base(contract=UNANSWERED))
    safe = lambda conference: "Vou verificar e te respondo."  # noqa: E731
    assert conferred(c, candidate="X", safe=safe) == "X"
    assert conferred(c, candidate="X", safe=safe, mode="enforce") == "Vou verificar e te respondo."
    ok = confer(**base())
    assert conferred(ok, candidate="X", safe=safe, mode="enforce") == "X"


def test_record_is_plain_data():
    record = confer(**base(), judge=Judge("answers")).as_record()
    assert record == {"decision": "send", "checks": {"acceptable": {"status": "pass"}, "correct": {"status": "pass"},
                                                     "useful": {"status": "pass"}},
                      "judge": {"answer": "answers", "confidence": 0.9, "mode": "shadow"}}
