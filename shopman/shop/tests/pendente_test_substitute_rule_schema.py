"""A regra `suggestion.substitute` carrega só o que o motor lê: a fronteira (#3766).

O esquema declarava cinco chaves e o motor lia só o `must_match`: o gestor mudava
`price_band` ou `prefer` no Admin e o resultado não mudava. O resto da escolha
(coleção, gramatura, palavra-chave, preço) é do Offerman. Estes casos provam o
corte: o esquema é só a fronteira, a regra viva e o descritor a carregam sozinha, e
a migração 0152 tira as quatro chaves até da regra que o gestor editou, deixando
uma linha na história (K4), nos dois sentidos.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
from pathlib import Path

import pytest
from django.apps import apps

from shopman.shop.models import RuleConfig
from shopman.shop.rules.engine import forget_rules_cache, get_rule_params
from shopman.shop.rules.suggestion import SubstituteRule, SuggestionRuleError

pytestmark = pytest.mark.django_db

REF = "suggestion.substitute"
BOUNDARY = {"must_match": ["sabor", "natureza"]}
MIGRATION = "shopman.shop.migrations.0152_substituto_so_a_fronteira"


@pytest.fixture(autouse=True)
def _fresh_rules_cache():
    forget_rules_cache()
    yield
    forget_rules_cache()


def _refuses(params) -> tuple[bool, str]:
    """Diz se `validate_params` recusou com `SuggestionRuleError`, e o que aconteceu."""
    try:
        SubstituteRule.validate_params(params)
    except SuggestionRuleError:
        return True, "SuggestionRuleError"
    except Exception as exc:  # outra exceção não é recusa do esquema
        return False, type(exc).__name__
    return False, "nenhuma exceção"


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("prefer", ["collection"]),
        ("approximate", ["peso_unidade_g"]),
        ("price_band", 0.3),
        ("cross_collection_when_empty", True),
        ("sabour", ["sabor"]),
    ],
)
def test_a_key_no_code_reads_is_refused(key, value):
    refused, outcome = _refuses({"must_match": ["sabor"], key: value})
    assert refused, f"a regra devia recusar a chave '{key}' com SuggestionRuleError, e deu: {outcome}"


@pytest.mark.parametrize("value", ["", 0, False, None, "sabor", [{}]])
def test_the_boundary_is_a_list(value):
    refused, outcome = _refuses({"must_match": value})
    assert refused, f"a regra devia recusar com SuggestionRuleError, e deu: {outcome}"


def test_the_boundary_alone_is_the_schema():
    assert SubstituteRule.KNOWN == frozenset({"must_match"})
    SubstituteRule.validate_params({"must_match": ["sabor", "natureza"]})
    SubstituteRule.validate_params({})


def test_the_live_rule_and_the_descriptor_carry_only_the_boundary():
    descriptor = json.loads(
        (Path(__file__).resolve().parents[3] / "config/instances/nelson.json").read_text(encoding="utf-8")
    )
    declared = {
        item["ref"]: item["config"]["params"] for item in descriptor["bootstrap"]["rule_configs"]
    }

    assert RuleConfig.objects.get(ref=REF).params == BOUNDARY
    assert declared[REF] == BOUNDARY


def test_the_migration_strips_the_keys_even_from_an_edited_rule():
    assert importlib.util.find_spec(MIGRATION) is not None, "a migração 0152 não existe"
    migration = importlib.import_module(MIGRATION)
    rule = RuleConfig.objects.get(ref=REF)
    edited = {"must_match": ["sabor"], "price_band": 0.5, "prefer": ["keywords"]}
    RuleConfig.objects.filter(pk=rule.pk).update(params=edited)
    forget_rules_cache()
    assert get_rule_params(REF) == edited  # o cache quente, de antes da migração
    before = rule.history.count()

    migration.forwards(apps, None)

    assert get_rule_params(REF) == {"must_match": ["sabor"]}  # sem nenhum save no meio
    rule.refresh_from_db()
    assert rule.params == {"must_match": ["sabor"]}
    assert rule.history.count() == before + 1
    newest = rule.history.first()
    assert newest.params == {"must_match": ["sabor"]}
    assert (newest.ref, newest.rule_path, newest.label) == (rule.ref, rule.rule_path, rule.label)
    assert newest.history_type == "~"
    assert newest.history_change_reason

    rule.save()  # o esquema do código aceita o que a migração deixou

    after_save = rule.history.count()
    migration.forwards(apps, None)
    rule.refresh_from_db()
    assert rule.params == {"must_match": ["sabor"]}
    assert rule.history.count() == after_save


def test_the_migration_goes_back():
    assert importlib.util.find_spec(MIGRATION) is not None, "a migração 0152 não existe"
    migration = importlib.import_module(MIGRATION)
    rule = RuleConfig.objects.get(ref=REF)
    start = {"must_match": ["sabor"], "price_band": 0.5}
    RuleConfig.objects.filter(pk=rule.pk).update(params=start)
    forget_rules_cache()
    assert get_rule_params(REF) == start  # o cache quente, de antes da chamada
    before = rule.history.count()
    expected = {
        "must_match": ["sabor"],
        "prefer": ["collection"],
        "approximate": ["peso_unidade_g"],
        "price_band": 0.5,
        "cross_collection_when_empty": True,
    }

    migration.backwards(apps, None)

    assert get_rule_params(REF) == expected
    rule.refresh_from_db()
    assert rule.params == expected
    assert rule.history.count() == before + 1
    newest = rule.history.first()
    assert newest.params == expected
    assert newest.history_type == "~"
    assert newest.history_change_reason

    migration.backwards(apps, None)
    rule.refresh_from_db()
    assert rule.params == expected
    assert rule.history.count() == before + 1
