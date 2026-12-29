"""E0: as dezoito conversas de `rastros.md` e as vizinhas, contra o núcleo de verdade, nos dois canais."""
import pytest

from .conversations import cases, run_proof

CASES = cases()


@pytest.mark.parametrize(("item", "variant"), [(item, variant) for _, item, variant in CASES], ids=[name for name, _, _ in CASES])
def test_conversation(item, variant):
    from shopman.shop.conversational.kernel.turn import turn

    run_proof(item, variant, turn)
