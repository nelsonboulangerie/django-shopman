"""Invariantes do núcleo de verdade em milhares de histórias sorteadas com semente fixa."""
from .invariants import stories
from .judge import STORY_SEEDS


def test_no_story_breaks_an_invariant():
    from shopman.shop.conversational.kernel.turn import turn

    stories(turn, STORY_SEEDS)
