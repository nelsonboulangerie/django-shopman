"""O contrato estrutural da resposta: tudo o que foi perguntado, nada além, nada repetido.

Dono, 30/11/2026 (cláusulas pétreas): nunca afirmar algo falso, responder só o perguntado,
nenhuma oferta não pedida, indisponível sem motivo. "Útil" não é ter próximo passo.
"""

from __future__ import annotations

from conversational_commerce.reply import ReplyPart, check_reply, confer, text_only

AVAIL = ("fact", "availability:pain-de-campagne")
JUICE = ("fact", "item:suco-laranja")
LINE = "“Pain de Campagne” (R$ 22,00): Indisponível."
OWNER_WANTS = "“Pain de Campagne” (R$ 22,00) está indisponível hoje."

# O replay de 30/11: a linha do Pain de Campagne saiu duas vezes, e a segunda trazia o suco.
REPLAY = (
    ReplyPart("inform", need_id="n1", claims=(AVAIL,), text=LINE),
    ReplyPart("inform", need_id="n1", claims=(AVAIL, JUICE), initiative=True,
              text=LINE + " Temos “Suco de laranja” (R$ 16,00). Quer algum?"),
)


def _confer(parts, needs=("n1",), **kw):
    text = "\n\n".join(part.text for part in parts)
    return confer(customer="tem pain de campagne?", reply=text, held=False, by_construction=True,
                  contract=check_reply(needs, parts, **kw))


def test_the_replay_of_30_11_fails_the_contract():
    conference = _confer(REPLAY)
    assert conference.decision == "fallback"
    assert conference.failed == ("useful:unsolicited_initiative",)  # o primeiro; todos no registro
    record = conference.as_record()["contract"]
    assert {"code": "repeated_part", "need_id": "n1", "part": 1, "repeats": 0} in record
    assert {"code": "unsolicited_initiative", "need_id": "n1", "part": 1} in record


def test_unavailable_alone_passes_without_any_next_step():
    conference = _confer((ReplyPart("inform", need_id="n1", claims=(AVAIL,), text=OWNER_WANTS),))
    assert conference.decision == "send"
    assert conference.as_record() == {"decision": "send", "checks": {"acceptable": {"status": "pass"},
                                                                       "correct": {"status": "pass"},
                                                                       "useful": {"status": "pass"}}}


def test_every_need_read_in_the_turn_has_a_part():
    contract = check_reply(("n1", "n2"), (ReplyPart("inform", need_id="n1", claims=(AVAIL,)),))
    assert [(f.code, f.need_id) for f in contract.findings] == [("need_without_part", "n2")]


def test_initiative_only_with_an_eligible_recommend_for_its_need():
    offer = ReplyPart("recommend", need_id="n1", claims=(JUICE,))
    assert check_reply(("n1",), (offer,)).codes == ("unsolicited_initiative",)
    assert check_reply(("n1",), (offer,), recommend_eligible={"n2"}).codes == ("unsolicited_initiative",)
    assert check_reply(("n1",), (offer,), recommend_eligible={"n1"}).holds
    loose = ReplyPart("inform", claims=(JUICE,), initiative=True)  # oferta que não atende necessidade nenhuma
    assert check_reply((), (loose,), recommend_eligible={"n1"}).codes == ("unsolicited_initiative",)


def test_repetition_is_by_backing_or_by_literal_text_not_by_language():
    same_fact = (ReplyPart("inform", "n1", (AVAIL,), text="a"), ReplyPart("inform", "n2", (AVAIL,), text="b"))
    assert check_reply(("n1", "n2"), same_fact).codes == ("repeated_part",)
    same_text = (ReplyPart("inform", "n1", text="Ok.  "), ReplyPart("inform", "n2", text=" ok."))
    assert check_reply(("n1", "n2"), same_text).codes == ("repeated_part",)
    courtesy = (ReplyPart("acknowledge", claims=(("courtesy", None),), text="x"),
                ReplyPart("acknowledge", claims=(("courtesy", None),), text="y"))
    assert check_reply((), courtesy).holds  # cortesia não é afirmação


def test_text_without_structure_only_checks_literal_repetition():
    assert text_only(OWNER_WANTS).holds
    assert text_only(f"{LINE}\n\n{LINE}").codes == ("repeated_part",)
