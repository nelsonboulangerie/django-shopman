"""WP-5 — avisos de preferência alimentar (conservador: só conflito claro)."""
from __future__ import annotations

from shopman.shop.policies.dietary import FREE, UNKNOWN
from shopman.storefront.presentation.dietary import dietary_notices


def _notices(prefs, *, dietary_info=(), allergens=(), status="informed"):
    label = {"allergens": tuple(allergens), "allergens_status": status, "allergens_may_contain": (), "dietary_info": tuple(dietary_info)}
    return dietary_notices(prefs, [(label, None)])


def dietary_warnings(prefs, **label):
    return _notices(prefs, **label).warnings


def test_no_warning_without_active_prefs():
    assert dietary_warnings(frozenset(), dietary_info=["100% vegetal"], allergens=["glúten"]) == ()


def test_warns_gluten_for_sem_gluten_pref():
    w = dietary_warnings({"sem_gluten"}, dietary_info=[], allergens=["glúten"])
    assert "Contém glúten" in w


def test_safe_tag_clears_restriction():
    # "sem lactose" no dietary_info limpa o aviso de lactose mesmo com trigger.
    w = dietary_warnings({"sem_lactose"}, dietary_info=["sem lactose"], allergens=["leite"])
    assert w == ()


def test_vegan_warns_on_animal_trigger_without_vegan_tag():
    w = dietary_warnings({"vegano"}, dietary_info=[], allergens=["leite"])
    assert "Não é vegano" in w


def test_vegan_tag_clears_warning():
    w = dietary_warnings({"vegano"}, dietary_info=["100% vegetal"], allergens=["leite"])
    assert w == ()


def test_no_false_positive_on_absence():
    # Produto sem dado dietético + pref vegano → NÃO avisa (não cria lobo).
    assert dietary_warnings({"vegano"}, dietary_info=[], allergens=[]) == ()


def test_multiple_prefs_accumulate():
    w = dietary_warnings({"sem_gluten", "sem_lactose"}, dietary_info=[], allergens=["glúten", "leite"])
    assert "Contém glúten" in w and "Contém lactose" in w


def test_the_spelling_the_recipe_brings_is_still_a_nut():
    # A ficha técnica amplia o vocabulário com a grafia do insumo (revisor do #5872).
    for name in ("castanha de caju", "Castanha-do-pará", "castanha portuguesa"):
        assert dietary_warnings({"sem_nozes"}, allergens=[name]) == (f"Contém {name}",)


def test_who_marked_nothing_the_filter_answers_goes_by_the_checked_list():
    for prefs in (frozenset(), {"sem_acucar"}):
        assert _notices(prefs) == ((), (), (), False, FREE)
        assert _notices(prefs, status="unknown") == ((), (), (), False, UNKNOWN)


def test_the_doubt_the_policy_knows_does_not_reach_the_store_yet():
    """A conversa já lê "não sei" para aveia; no cardápio isso é mudança visível, e o dono vê antes."""
    assert _notices({"sem_gluten"}, allergens=["aveia"]) == ((), (), (), False, FREE)
