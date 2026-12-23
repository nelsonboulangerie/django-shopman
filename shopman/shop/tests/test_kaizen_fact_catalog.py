"""Kaizen-first (Constituição §0, ADR-053): o catálogo de fatos diz o que cada modelo guarda.

Todo modelo do ``shopman.*`` está em ``docs/reference/fact-catalog.json`` com uma classe:

- ``fact``: o que aconteceu (evento, lançamento, tentativa, decisão). Ensina a casa.
- ``state``: a posição atual de uma entidade (pedido, turno, assinatura).
- ``rule``: configuração que decide o comportamento (preço, zona, alarme, promoção).
- ``reference``: cadastro (produto, cliente, estação).
- ``derived``: leitura materializada e recomputável (B.I., afinidade).
- ``infra``: mecânica técnica (fila, credencial, tentativa de entrega de mensagem).
- ``part``: linha de outra entidade (``of`` diz de qual); herda quem e quando dela.

E confere as invariantes que dá para conferir no modelo:

- **K1** fato tem quem (campo de ator, ou ``actor: "sistema: <por quê>"`` declarado) e quando;
- **K4** regra guarda a história (``HistoricalRecords``);
- **K5** fato tem leitor: o B.I., uma projection ou um alarme o cita.

Lacuna medida e não declarada reprova (modelo novo sem classe também). Dívida declarada que
deixou de existir reprova até sair do catálogo no PR que consertou. Cada dívida nomeia o WP.
"""

from __future__ import annotations

import json
import re
from functools import cache
from pathlib import Path

import pytest
from django.apps import apps
from django.db import models

pytestmark = pytest.mark.varredura

REPO_ROOT = Path(__file__).resolve().parents[3]
CATALOG = REPO_ROOT / "docs" / "reference" / "fact-catalog.json"
KINDS = frozenset({"fact", "state", "rule", "reference", "derived", "infra", "part"})
GAPS = frozenset({"K1-ator", "K1-tempo", "K4-historia", "K5-leitor"})
ACTOR_FIELD = re.compile(r"(^|_)(actor|operator|user|author|by)(_ref|_id|_name)?$")
READER_ROOTS = (
    "shopman/backstage/bi",
    "shopman/backstage/projections",
    "shopman/backstage/alert_specs.py",
    "shopman/storefront/projections",
    "shopman/shop/projections",
)


def load_catalog() -> dict[str, dict]:
    return json.loads(CATALOG.read_text())["models"]


def suite_models() -> dict[str, type[models.Model]]:
    """Modelos concretos do ``shopman.*``: sem proxy (mesma tabela) e sem a tabela de história."""
    found = {}
    for model in apps.get_models():
        meta = model._meta
        if not model.__module__.startswith("shopman.") or meta.proxy:
            continue
        if model.__name__.startswith("Historical") and hasattr(model, "instance_type"):
            continue
        found[meta.label] = model
    return found


def _concrete(model) -> list:
    return [f for f in model._meta.get_fields() if getattr(f, "concrete", False)]


def actor_fields(model) -> list[str]:
    return [f.name for f in _concrete(model) if ACTOR_FIELD.search(f.name)]


def time_fields(model) -> list[str]:
    return [f.name for f in _concrete(model) if isinstance(f, (models.DateTimeField, models.DateField))]


def has_history(model) -> bool:
    return hasattr(model, "history") and hasattr(model.history, "model")


@cache
def _reader_texts() -> tuple[tuple[str, str], ...]:
    texts = []
    for root in READER_ROOTS:
        path = REPO_ROOT / root
        files = [path] if path.is_file() else sorted(path.rglob("*.py")) if path.is_dir() else []
        for file in files:
            rel = file.relative_to(REPO_ROOT)
            if "tests" in rel.parts or "migrations" in rel.parts:
                continue
            texts.append((rel.as_posix(), file.read_text()))
    return tuple(texts)


def readers(model) -> list[str]:
    word = re.compile(rf"\b{re.escape(model.__name__)}\b")
    return [rel for rel, text in _reader_texts() if word.search(text)]


def gaps(model, entry: dict) -> set[str]:
    """As lacunas medidas de um modelo, pela classe dele no catálogo."""
    found: set[str] = set()
    kind = entry["kind"]
    if kind == "fact":
        actor = str(entry.get("actor") or "")
        declared = actor.startswith("sistema:") or actor in {f.name for f in _concrete(model)}
        if not (actor_fields(model) or declared):
            found.add("K1-ator")
        if not time_fields(model):
            found.add("K1-tempo")
        if not (readers(model) or entry.get("readers")):
            found.add("K5-leitor")
    elif kind == "rule" and not has_history(model):
        found.add("K4-historia")
    return found


def test_every_suite_model_is_classified_and_nothing_stale():
    catalog = load_catalog()
    current = suite_models()
    unclassified = sorted(set(current) - set(catalog))
    stale = sorted(set(catalog) - set(current))
    assert not unclassified, (
        "Modelo sem classe no catálogo de fatos (Kaizen-first, ADR-053). Diga o que ele guarda em "
        f"docs/reference/fact-catalog.json: {unclassified}"
    )
    assert not stale, f"Entrada do catálogo sem modelo: apague de docs/reference/fact-catalog.json: {stale}"


def test_catalog_entries_are_well_formed():
    catalog = load_catalog()
    problems = []
    for label, entry in sorted(catalog.items()):
        if entry.get("kind") not in KINDS:
            problems.append(f"{label}: kind {entry.get('kind')!r} fora de {sorted(KINDS)}")
        if entry.get("kind") == "part" and entry.get("of") not in catalog:
            problems.append(f"{label}: part precisa de 'of' com um modelo do catálogo")
        for gap, wp in (entry.get("debt") or {}).items():
            if gap not in GAPS or not str(wp).startswith("WP-"):
                problems.append(f"{label}: dívida {gap!r} precisa ser uma de {sorted(GAPS)} e nomear o WP")
        for rel in entry.get("readers") or []:
            if not (REPO_ROOT / rel).exists():
                problems.append(f"{label}: leitor declarado {rel} não existe")
    assert not problems, "\n".join(problems)


def test_measured_gaps_match_declared_debt():
    catalog = load_catalog()
    grew, stale = [], []
    for label, model in sorted(suite_models().items()):
        entry = catalog.get(label)
        if entry is None:
            continue
        measured = gaps(model, entry)
        declared = set((entry.get("debt") or {}).keys())
        grew += [f"{label}: {gap}" for gap in sorted(measured - declared)]
        stale += [f"{label}: {gap}" for gap in sorted(declared - measured)]
    assert not grew, (
        "Lacuna Kaizen nova (K1 fato sem quem/quando, K4 regra sem história, K5 fato sem leitor). "
        "Conserte, ou declare a dívida com o WP no catálogo:\n" + "\n".join(grew)
    )
    assert not stale, "Dívida resolvida ainda declarada: apague do catálogo:\n" + "\n".join(stale)


def test_as_cinco_regras_do_core_guardam_historia():
    """K4-historia no Core: as cinco regras de ``packages/`` ganham história e saem da dívida."""
    cinco = (
        "guestman.PriceTier",
        "guestman.PriceTierAdvantage",
        "offerman.Listing",
        "buyman.SupplierMaterialCost",
        "stockman.StockAlert",
    )
    current = suite_models()
    catalog = load_catalog()
    sem_historia = [label for label in cinco if not has_history(current[label])]
    assert not sem_historia, (
        "Regra do Core sem história (K4, autorização do dono em 10/12/2026): " + ", ".join(sem_historia)
    )
    com_divida = [label for label in cinco if "K4-historia" in (catalog[label].get("debt") or {})]
    assert not com_divida, (
        "Dívida K4-historia resolvida ainda declarada no catálogo: " + ", ".join(com_divida)
    )
