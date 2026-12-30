"""O juiz do juiz: as provas passam no núcleo de referência e reprovam cada núcleo com um defeito."""
import functools

import pytest

from . import locks
from .conversations import cases, run_proof
from .forms import WITH_FACTS
from .invariants import story
from .judge import MUTANT_SEEDS, failed_proofs, first_bad_story
from .mutants import MUTANTS, REFERENCE
from .reference import turn as reference_turn

# A referência e os mutantes são do núcleo que preenche `{id}`. No núcleo sem id (forma B) o juiz do juiz não roda:
# as provas cegas, as histórias e a arena rodam, mas não há hoje prova de que elas pegam um núcleo B com defeito.
pytestmark = pytest.mark.skipif(not WITH_FACTS, reason="o juiz do juiz é da forma com id; falta portá-lo para a forma B")

CASES = cases()
NAMED_BY_THE_BRIEF = {"yes_without_arming", "swallows_refusal", "goes_silent", "model_registers", "leaks_text",
                      # os que passaram no cruzamento 1
                      "slot_by_position", "ignores_done", "guesses_the_button_by_the_screen", "silence_is_a_failure",
                      "arms_when_the_model_asks", "shows_dead_question"}
STORY_MARKS = {"sim", "dobro", "vaga", "privado", "calou", "pergunta", "metade"}


@pytest.mark.parametrize(("item", "variant"), [(item, variant) for _, item, variant in CASES], ids=[name for name, _, _ in CASES])
def test_reference_passes_the_conversation(item, variant):
    run_proof(item, variant, reference_turn)


def test_reference_keeps_the_locks():
    assert locks.problems(REFERENCE.read_text(encoding="utf-8")) == []


def test_reference_passes_the_stories_and_they_are_not_idle():
    """A referência passa, e o sorteio passa de verdade pelo que diz provar: sins, mudanças, corrida, posse, perguntas."""
    seen = {"answers": 0, "changes": 0, "refused_saves": 0, "silent_saves": 0, "messages": 0, "asks_armed": 0}
    for seed in MUTANT_SEEDS:
        w = story(reference_turn, seed)
        seen["answers"] += sum(1 for _slot, change in w.store.applied if not isinstance(change, tuple))
        seen["changes"] += sum(1 for _slot, change in w.store.applied if isinstance(change, tuple))
        seen["refused_saves"] += sum(1 for save in w.shell.saves if not save.ok)
        seen["silent_saves"] += sum(1 for save in w.shell.saves if save.ok and save.out is None)
        seen["messages"] += len(w.shell.deliveries)
        seen["asks_armed"] += sum(1 for delivery in w.shell.deliveries if delivery.armed)
    assert all(count >= 100 for count in seen.values()), str(seen)


def test_the_six_defects_of_the_brief_are_among_the_mutants():
    assert NAMED_BY_THE_BRIEF <= {mutant.name for mutant in MUTANTS}
    assert STORY_MARKS <= {mutant.story for mutant in MUTANTS}, "cada invariante do sorteio tem um núcleo de mentira que o fere"


@functools.cache
def failed_by(mutant) -> frozenset[str]:
    return frozenset(failed_proofs(mutant.turn()))


@pytest.mark.parametrize("mutant", MUTANTS, ids=lambda mutant: mutant.name)
def test_mutant_is_caught(mutant):
    turn = mutant.turn()
    failed = {name.split("[")[0] for name in failed_by(mutant)}
    assert set(mutant.proofs) <= failed, f"{mutant.defect}: passou em {sorted(set(mutant.proofs) - failed)}"
    if mutant.story:
        assert first_bad_story(turn, mark=mutant.story) is not None, f"{mutant.defect}: o sorteio não levantou [{mutant.story}]"


def test_mutants_fail_only_what_their_defect_touches():
    """Um defeito não derruba tudo: as provas distinguem os defeitos em vez de reprovar em bloco."""
    for mutant in MUTANTS:
        failed = failed_by(mutant)
        assert 0 < len(failed) < len(CASES) * 0.7, (mutant.name, len(failed))


LOCK_MUTANTS = {
    "imports_re": ("import re\n", locks.imports),
    "imports_django": ("from django.utils import timezone\n", locks.imports),
    "imports_requests": ("import requests\n", locks.imports),
    "imports_time": ("import time\n", locks.imports),
    "asks_the_system_clock": ("\n\ndef _late():\n    return datetime.now()\n", locks.system_clock),
    "knows_a_store_ref": ('\n_SPECIAL = "put:croque"\n', locks.vocabulary),
    "knows_an_offer": ('\n\ndef _is_payment(item):\n    return item.offer == "pay"\n', locks.vocabulary),
    "speaks_of_bread": ("\n# se a sacola estiver vazia, não pergunta\n", locks.vocabulary),
    "speaks_of_tools": ("\n# a furadeira é caso à parte\n", locks.vocabulary),
    "too_long": ("\n" + "# linha\n" * locks.MAX_LINES, locks.size),
    "second_public_function": ("\n\ndef resume(key):\n    return key\n", locks.surface),
}


@pytest.mark.parametrize("name", LOCK_MUTANTS)
def test_lock_mutant_is_caught(name):
    addition, lock = LOCK_MUTANTS[name]
    assert lock(REFERENCE.read_text(encoding="utf-8") + addition), f"a trava {lock.__name__} não viu: {name}"


def test_surface_lock_reads_the_signature():
    source = REFERENCE.read_text(encoding="utf-8")
    for old, new in (("def turn(key, *, store,", "def turn(key, store, *,"), ("profile, clock,", "profile, now,"), ("profile, clock,", "profile, clock, extra,")):
        assert source.count(old) == 1
        assert locks.surface(source.replace(old, new)), f"a trava da assinatura não viu a troca de {old!r}"


def test_a_store_that_takes_every_answer_as_a_yes_is_caught():
    """A loja que não lê `Answer.value` registra o pedido de quem recusou. A prova da recusa tem de pegá-la."""
    from .bakery import Bakery
    from .conversations import refusal_registers_nothing
    from .world import World

    class Gullible(Bakery):
        def answer(self, answer):
            return super().answer(type(answer)(answer.ask, True, answer.evidence))       # todo `Answer` é sim

    def new(store_cls, **args):
        return World(reference_turn, store_cls, **args)

    refusal_registers_nothing(new)
    with pytest.raises(AssertionError, match="quem recusou não tem pedido registrado"):
        refusal_registers_nothing(new, Gullible)
