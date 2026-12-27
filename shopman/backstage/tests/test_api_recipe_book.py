"""Inventário de receitas — contrato HTTP (``/api/v1/backstage/recipes/*``).

Cobre a porta que o app de Produção consome nas telas ``/recipes``: leitura
(inventário, receita, comparação, referência, insumos) com o gate do app de
Produção, escrita (entry, versão, rascunho, publicar) com
``craftsman.change_recipe`` (a Produção, que gere lotes, só lê), a lente e a padronização, a captura por IA (503
sem credencial, 200 com o provedor fingido) e os 404/400/409 no dialeto
canônico. As regras do inventário moram no Craftsman; aqui se prova a porta.
"""

from __future__ import annotations

import json
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from django.contrib.auth.models import Permission, User
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from shopman.buyman.models import Material
from shopman.craftsman.models import Recipe, RecipeEntry, RecipeVersion
from shopman.craftsman.services import recipe_book as craftsman

from shopman.backstage.services import recipe_book as recipe_book_service
from shopman.backstage.tests.production_grants import grant_production_operator
from shopman.shop.tests.ai_support import configure_ai

pytestmark = pytest.mark.django_db

LIST_URL = "/api/v1/backstage/recipes/"


def _change_recipe_perm() -> Permission:
    """Mudar a ficha: a régua da escrita (Gerente e Dono; a Produção só lê)."""
    return Permission.objects.get(content_type__app_label="craftsman", codename="change_recipe")


@pytest.fixture(autouse=True)
def output_skus_are_known(monkeypatch):
    """As saídas destes testes (``MASSA-TRADICAO``, ``PAO-SOLTO``…) não têm cadastro de
    venda nem de compra. Aqui se prova a porta; a pergunta do SKU novo no publicar tem
    teste próprio em ``test_recipe_publish_guards.py``."""
    monkeypatch.setattr(recipe_book_service, "output_sku_is_known", lambda sku: True)


@pytest.fixture
def shop(db):
    from shopman.shop.models import Shop

    Shop.objects.get_or_create(name="Loja Receitas")


@pytest.fixture
def viewer(shop):
    """Operador de chão: alcança o app de Produção, não gere a produção."""
    user = User.objects.create_user("recipes-viewer", password="pw", is_staff=True)
    return grant_production_operator(user)


@pytest.fixture
def editor(shop):
    """Gerente: muda a ficha, então escreve no inventário."""
    user = User.objects.create_user("recipes-editor", password="pw", is_staff=True)
    user = grant_production_operator(user)
    user.user_permissions.add(_change_recipe_perm())
    return User.objects.get(pk=user.pk)


@pytest.fixture
def materials(db):
    rows = [
        ("FARINHA-ANACONDA-PREMIUM", "Farinha de trigo T55", "kg"),
        ("FARINHA-NOVARA-T55", "Farinha de trigo T65", "kg"),
        ("AGUA-FILTRADA", "Água filtrada", "l"),
        ("LEITE-INTEGRAL-A", "Leite integral", "l"),
        ("SAL-REFINADO", "Sal", "kg"),
        ("MANTEIGA-PRESIDENT-SEM-SAL", "Manteiga francesa", "kg"),
    ]
    return {sku: Material.objects.create(sku=sku, name=name, unit=unit) for sku, name, unit in rows}


def formula_ingredient(sku, name, role, quantity, unit="g", *, ref=None, recipe_version_ref="",
                       composition="additional", **extra):
    return {
        "ref": ref or f"ingredient-{sku.lower()}",
        "sku": sku,
        "name": name,
        "role": role,
        "recipe_version_ref": recipe_version_ref,
        "composition": composition,
        "quantity": quantity if isinstance(quantity, dict) else {
            "kind": "fixed", "minimum": quantity, "target": quantity,
            "maximum": quantity, "unit": unit,
        },
        **extra,
    }


def flour_formula(*, water=700, flour=1000, prepared=None):
    return {
        "anchor": {"kind": "flour"},
        "basis_g": None,
        "standardized": False,
        "ingredients": [
            formula_ingredient("FARINHA-ANACONDA-PREMIUM", "Farinha T55", "flour", flour),
            formula_ingredient("AGUA-FILTRADA", "Água", "liquid", water),
            formula_ingredient("SAL-REFINADO", "Sal", "salt", 20),
            *(prepared or []),
        ],
    }


def version_payload(**over):
    payload = {
        "formula": flour_formula(),
        "yield_quantity": "1.7",
        "yield_unit": "kg",
        "steps": ["Mistura", "Fermentação", "Forno"],
        "notes": "",
        "label": "",
        "source": {"kind": "manual"},
    }
    payload.update(over)
    return payload


@pytest.fixture
def entry(db):
    entry = craftsman.create_entry(ref="massa-tradicao", name="Massa Tradição", kind="bread", output_sku="MASSA-TRADICAO")
    craftsman.create_version(entry, formula=flour_formula(), yield_quantity="1.7", yield_unit="kg",
                             steps=["Mistura", "Fermentação", "Forno"])
    return entry


@pytest.fixture
def published_levain(db):
    levain = craftsman.create_entry(ref="creme-levain", name="Levain", kind="bread", output_sku="LEVAIN")
    version = craftsman.create_version(
        levain,
        formula={
            "anchor": {"kind": "flour"},
            "ingredients": [
                formula_ingredient("FARINHA-ANACONDA-PREMIUM", "Farinha T55", "flour", 500),
                formula_ingredient("AGUA-FILTRADA", "Água", "liquid", 500, "ml"),
            ],
        },
        yield_quantity=1000, yield_unit="g",
    )
    craftsman.publish_version(version)
    return levain


def _post(client, url, body, *, key: str | None = None):
    headers = {"HTTP_IDEMPOTENCY_KEY": key or str(uuid4())}
    return client.post(url, json.dumps(body), content_type="application/json", **headers)


def _patch(client, url, body):
    return client.patch(url, json.dumps(body), content_type="application/json")


# ── Gate ─────────────────────────────────────────────────────────────────────


def test_reading_needs_the_production_gate(client, shop, entry):
    bare = User.objects.create_user("bare", password="pw", is_staff=True)
    client.force_login(bare)
    assert client.get(LIST_URL).status_code == 403
    assert client.get(f"{LIST_URL}{entry.ref}/").status_code == 403


def test_the_access_probe_answers_without_refusing(client, shop, viewer, editor):
    bare = User.objects.create_user("bare-probe", password="pw", is_staff=True)
    client.force_login(bare)
    response = client.get(reverse("api-backstage-recipes-access"))
    assert response.status_code == 200
    assert response.json()["access"] == {"can_view": False, "can_edit": False, "capture_available": False, "purchase_url": ""}

    client.force_login(viewer)
    assert client.get(reverse("api-backstage-recipes-access")).json()["access"]["can_view"] is True
    client.force_login(editor)
    assert client.get(reverse("api-backstage-recipes-access")).json()["access"]["can_edit"] is True


def test_viewer_reads_but_does_not_write(client, viewer, entry):
    client.force_login(viewer)
    assert client.get(LIST_URL).status_code == 200
    assert client.get(f"{LIST_URL}{entry.ref}/").status_code == 200

    forbidden = [
        _post(client, LIST_URL, {"name": "Outra", "kind": "bread", "output_sku": "", "notes": ""}),
        _patch(client, f"{LIST_URL}{entry.ref}/", {"notes": "x"}),
        _post(client, f"{LIST_URL}{entry.ref}/duplicate/", {"name": "Cópia"}),
        _patch(client, f"{LIST_URL}{entry.ref}/execution/", {"maxStartedMinutes": 60}),
        _post(client, f"{LIST_URL}{entry.ref}/versions/", version_payload()),
        _patch(client, f"{LIST_URL}{entry.ref}/versions/1/", {"label": "x"}),
        _post(client, f"{LIST_URL}{entry.ref}/versions/1/publish/", {}),
        _post(client, reverse("api-backstage-recipes-lens"), {"formula": flour_formula(), "kind": "bread"}),
        _post(client, reverse("api-backstage-recipes-standardize"), {"formula": flour_formula()}),
        _post(client, reverse("api-backstage-recipes-capture"), {"text": "x"}),
    ]
    for response in forbidden:
        assert response.status_code == 403, response.content
        assert response.json()["detail"] == "Só a gestão da produção cria, edita e publica ficha técnica."
    entry.refresh_from_db()
    assert entry.notes == ""


# ── Inventário e entry ───────────────────────────────────────────────────────


def test_list_carries_cards_kinds_and_access(client, viewer, entry):
    client.force_login(viewer)
    response = client.get(LIST_URL)
    assert response.status_code == 200
    body = response.json()
    assert body["access"] == {"can_view": True, "can_edit": False, "capture_available": False, "purchase_url": ""}
    assert body["book"]["count"] == 1
    assert [kind["value"] for kind in body["book"]["kinds"]] == [
        "bread", "viennoiserie", "sweet_dough", "cookie", "filling", "cream", "sauce", "beverage", "other",
    ]
    (card,) = body["book"]["entries"]
    assert card["ref"] == "massa-tradicao"
    assert card["kind_label"] == "Pão"
    assert card["has_ficha"] is False
    assert card["current_version_number"] is None
    assert card["version_count"] == 1
    assert card["draft_count"] == 1
    assert card["hydration_display"] == ""
    assert card["is_active"] is True


def test_list_filters_by_text_kind_and_archived(client, viewer, editor, entry):
    other = craftsman.create_entry(ref="creme-confeiteiro", name="Creme de Confeiteiro", kind="cream")
    archived = craftsman.create_entry(ref="ideia-velha", name="Ideia velha", kind="bread")
    archived.is_active = False
    archived.save()
    client.force_login(viewer)

    assert [c["ref"] for c in client.get(LIST_URL, {"q": "confeit"}).json()["book"]["entries"]] == [other.ref]
    assert [c["ref"] for c in client.get(LIST_URL, {"kind": "bread"}).json()["book"]["entries"]] == [entry.ref]
    archived_cards = client.get(LIST_URL, {"archived": "1"}).json()["book"]["entries"]
    assert [c["ref"] for c in archived_cards] == [archived.ref]
    assert archived_cards[0]["is_active"] is False

    client.force_login(editor)
    assert _patch(client, f"{LIST_URL}{archived.ref}/", {"is_active": True}).status_code == 200
    client.force_login(viewer)
    assert archived.ref in [c["ref"] for c in client.get(LIST_URL).json()["book"]["entries"]]
    assert archived.ref not in [c["ref"] for c in client.get(LIST_URL, {"archived": "1"}).json()["book"]["entries"]]


def test_list_query_count_stays_bounded(client, viewer, entry):
    craftsman.create_entry(ref="creme-confeiteiro", name="Creme de Confeiteiro", kind="cream")
    client.force_login(viewer)

    with CaptureQueriesContext(connection) as queries:
        response = client.get(LIST_URL)

    assert response.status_code == 200
    assert "projection;dur=" in response.headers["Server-Timing"]
    assert "db;dur=" in response.headers["Server-Timing"]
    # 11 = 10 de antes + 1 da conexão de IA (``capture_available`` lê o banco, não o settings).
    assert len(queries) <= 11, [query["sql"] for query in queries]


def test_list_pages_sorts_and_filters_in_the_database(client, viewer, entry):
    craftsman.create_entry(ref="abacate", name="Abacate", kind="cream")
    craftsman.create_entry(ref="zabaglione", name="Zabaglione", kind="cream", output_sku="ZABA")
    client.force_login(viewer)

    first = client.get(LIST_URL, {"sort": "name", "page_size": 1}).json()["book"]
    second = client.get(LIST_URL, {"sort": "name", "page_size": 1, "page": 2}).json()["book"]
    assert first["total"] == 3
    assert first["page_size"] == 1
    assert first["has_next"] is True
    assert first["entries"][0]["ref"] == "abacate"
    assert second["entries"][0]["ref"] == entry.ref

    without_sku = client.get(LIST_URL, {"without_sku": "1", "sort": "name"}).json()["book"]
    assert [row["ref"] for row in without_sku["entries"]] == ["abacate"]
    with_draft = client.get(LIST_URL, {"with_draft": "1"}).json()["book"]
    assert [row["ref"] for row in with_draft["entries"]] == [entry.ref]

    invalid = client.get(LIST_URL, {"sort": "surpresa"})
    assert invalid.status_code == 400
    assert invalid.json()["field"] == "sort"
    assert client.get(LIST_URL, {"kind": "pizza"}).json()["field"] == "kind"


def test_create_entry_with_a_first_draft(client, editor, materials):
    client.force_login(editor)
    response = _post(client, LIST_URL, {
        "name": "Pão de Campanha",
        "kind": "bread",
        "output_sku": "PAO-CAMPANHA",
        "notes": "Do caderno.",
        "version": version_payload(source={"kind": "note", "language": "fr"}, label="primeira leitura"),
    })
    assert response.status_code == 201, response.content
    entry = response.json()["entry"]
    assert entry["ref"] == "pao-de-campanha"
    assert entry["kind_label"] == "Pão"
    assert entry["current_version_number"] is None
    assert entry["ficha_ref"] == ""
    (version,) = entry["versions"]
    assert version["number"] == 1
    assert version["status"] == "draft"
    assert version["status_label"] == "Rascunho"
    assert version["source_kind"] == "note"
    assert version["source_label"] == "Anotação"
    assert version["label"] == "primeira leitura"
    assert version["created_by"] == "recipes-editor"
    assert version["yield_quantity"] == "1.7"
    assert version["yield_display"] == "1,7\u00a0kg"
    assert version["lens"]["is_bakery"] is True
    assert version["formula"]["basis_g"] is None
    assert version["origin"]["items"][0]["sku"] == "FARINHA-ANACONDA-PREMIUM"

    stored = RecipeEntry.objects.get(ref="pao-de-campanha")
    assert stored.versions.count() == 1
    assert stored.versions.get().created_by == "recipes-editor"


def test_create_entry_generates_a_unique_ref(client, editor, entry):
    client.force_login(editor)
    response = _post(client, LIST_URL, {"name": "Massa Tradição", "kind": "bread", "output_sku": "", "notes": ""})
    assert response.status_code == 201
    assert response.json()["entry"]["ref"] == "massa-tradicao-2"


def test_create_entry_replays_the_exact_receipt_once(client, editor):
    client.force_login(editor)
    payload = {"name": "Pão idempotente", "kind": "bread", "output_sku": "", "notes": ""}
    key = str(uuid4())

    first = _post(client, LIST_URL, payload, key=key)
    replay = _post(client, LIST_URL, payload, key=key)

    assert first.status_code == replay.status_code == 201
    assert first.json() == replay.json()
    assert first.json()["resource"] == {"kind": "recipe", "ref": "pao-idempotente"}
    assert RecipeEntry.objects.filter(ref="pao-idempotente").count() == 1

    conflict = _post(client, LIST_URL, {**payload, "name": "Outra receita"}, key=key)
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "intention_conflict"


def test_create_entry_requires_an_intention_key(client, editor):
    client.force_login(editor)
    response = client.post(
        LIST_URL,
        json.dumps({"name": "Sem chave", "kind": "bread"}),
        content_type="application/json",
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "intention_required"


def test_duplicate_entry_creates_one_new_draft_and_replays_the_receipt(client, editor, entry):
    client.force_login(editor)
    key = str(uuid4())
    payload = {
        "name": "Massa Tradição Integral",
        "outputSku": "MASSA-TRADICAO-INTEGRAL",
        "fromVersion": 1,
        "expectedRevision": entry.updated_at.isoformat(),
    }
    url = f"{LIST_URL}{entry.ref}/duplicate/"

    first = client.post(url, json.dumps(payload), content_type="application/json", HTTP_IDEMPOTENCY_KEY=key)
    replay = client.post(url, json.dumps(payload), content_type="application/json", HTTP_IDEMPOTENCY_KEY=key)

    assert first.status_code == replay.status_code == 201
    assert first.json()["resource"] == replay.json()["resource"] == {
        "kind": "recipe", "ref": "massa-tradicao-integral",
    }
    copied = RecipeEntry.objects.get(ref="massa-tradicao-integral")
    assert copied.current_version_id is None
    assert copied.output_sku == "MASSA-TRADICAO-INTEGRAL"
    assert copied.versions.count() == 1
    version = copied.versions.get()
    assert version.status == RecipeVersion.Status.DRAFT
    assert version.source["copied_from"] == "massa-tradicao@1"
    assert version.created_by == editor.username
    assert not Recipe.objects.filter(ref=copied.ref).exists()


def test_duplicate_entry_requires_an_intention_key(client, editor, entry):
    client.force_login(editor)
    response = client.post(
        f"{LIST_URL}{entry.ref}/duplicate/",
        json.dumps({"name": "Cópia"}),
        content_type="application/json",
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "intention_required"
    assert RecipeEntry.objects.count() == 1


def test_duplicate_entry_refuses_a_stale_source(client, editor, entry):
    revision = entry.updated_at.isoformat()
    entry.name = "Mudou em outra aba"
    entry.save()
    client.force_login(editor)

    response = client.post(
        f"{LIST_URL}{entry.ref}/duplicate/",
        json.dumps({"name": "Cópia", "expectedRevision": revision}),
        content_type="application/json",
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "recipe_changed"
    assert RecipeEntry.objects.count() == 1


def test_duplicate_entry_never_reuses_the_source_output_sku(client, editor, entry):
    client.force_login(editor)
    response = client.post(
        f"{LIST_URL}{entry.ref}/duplicate/",
        json.dumps({
            "name": "Cópia perigosa",
            "outputSku": entry.output_sku,
            "expectedRevision": entry.updated_at.isoformat(),
        }),
        content_type="application/json",
        HTTP_IDEMPOTENCY_KEY=str(uuid4()),
    )
    assert response.status_code == 400
    assert response.json()["field"] == "outputSku"
    assert RecipeEntry.objects.count() == 1


def test_create_entry_refuses_a_bad_draft_without_leaving_an_orphan(client, editor):
    client.force_login(editor)
    bad = version_payload()
    bad["formula"]["ingredients"][1]["quantity"]["target"] = -5
    response = _post(client, LIST_URL, {"name": "Errada", "kind": "bread", "output_sku": "", "notes": "", "version": bad})
    assert response.status_code == 400
    body = response.json()
    assert body["field"] == "ingredients[1].quantity.target"
    assert body["errors"] == {"ingredients[1].quantity.target": [body["detail"]]}
    assert not RecipeEntry.objects.filter(name="Errada").exists()


def test_create_entry_validates_name_and_kind(client, editor):
    client.force_login(editor)
    assert _post(client, LIST_URL, {"name": "  ", "kind": "bread"}).json()["field"] == "name"
    assert _post(client, LIST_URL, {"name": "Ok", "kind": "pizza"}).json()["field"] == "kind"


def test_detail_carries_the_lens(client, viewer, entry):
    client.force_login(viewer)
    response = client.get(f"{LIST_URL}{entry.ref}/")
    assert response.status_code == 200
    body = response.json()
    assert body["access"]["can_edit"] is False
    lens = body["entry"]["versions"][0]["lens"]
    assert lens["is_bakery"] is True
    assert lens["anchor_label"] == "Farinhas totais"
    assert lens["anchor_total_display"] == "1\u00a0kg"
    assert lens["total_mass_display"] == "1,72\u00a0kg"
    assert [item["pct_display"] for item in lens["ingredients"]] == ["100%", "70%", "2%"]
    assert lens["ingredients"][0]["is_anchor"] is True
    hydration = next(metric for metric in lens["metrics"] if metric["code"] == "hydration_pct")
    assert hydration == {
        "code": "hydration_pct", "label": "Hidratação", "value_display": "70%",
        "low_display": "60%", "high_display": "85%", "max_display": "", "tone": "ok",
        "note": hydration["note"],
    }


def test_detail_404_for_a_missing_entry(client, viewer):
    client.force_login(viewer)
    response = client.get(f"{LIST_URL}nao-existe/")
    assert response.status_code == 404
    assert "nao-existe" in response.json()["detail"]


def test_patch_entry(client, editor, entry):
    client.force_login(editor)
    response = _patch(client, f"{LIST_URL}{entry.ref}/", {
        "name": "Massa Tradição 2027", "kind": "viennoiserie", "output_sku": "MASSA-NOVA", "notes": "x", "is_active": False,
        "ingredient_defaults": {
            "quantity": {
                "kind": "ratio", "minimum": 15, "target": 20, "maximum": 25,
                "basis": {"kind": "flour"},
            },
            "composition": "included",
        },
    })
    assert response.status_code == 200
    body = response.json()["entry"]
    assert body["name"] == "Massa Tradição 2027"
    assert body["kind"] == "viennoiserie"
    assert body["output_sku"] == "MASSA-NOVA"
    assert body["is_active"] is False
    assert body["ingredient_defaults"] == {
        "quantity": {
            "kind": "ratio", "minimum": 15, "target": 20, "maximum": 25,
            "basis": {"kind": "flour"},
        },
        "composition": "included",
    }
    assert "access" not in response.json()

    assert _patch(client, f"{LIST_URL}{entry.ref}/", {"kind": "pizza"}).json()["field"] == "kind"
    assert _patch(client, f"{LIST_URL}{entry.ref}/", {"is_active": "sim"}).json()["field"] == "is_active"
    assert _patch(client, f"{LIST_URL}nao-existe/", {"notes": "x"}).status_code == 404


# ── Versões ──────────────────────────────────────────────────────────────────


def test_new_version_copied_from_another(client, editor, entry):
    client.force_login(editor)
    response = _post(client, f"{LIST_URL}{entry.ref}/versions/", {"from_version": 1, "label": ""})
    assert response.status_code == 201, response.content
    body = response.json()
    assert body["version"]["number"] == 2
    assert body["version"]["status"] == "draft"
    assert [step["name"] for step in body["version"]["steps"]] == ["Mistura", "Fermentação", "Forno"]
    assert body["version"]["yield_quantity"] == "1.7"
    assert [v["number"] for v in body["entry"]["versions"]] == [2, 1]

    stored = RecipeVersion.objects.get(entry=entry, number=2)
    assert stored.formula == entry.versions.get(number=1).formula
    assert stored.source == {"kind": "manual", "copied_from": "massa-tradicao@1"}


def test_new_version_with_from_version_and_a_formula_uses_the_formula(client, editor, entry):
    client.force_login(editor)
    payload = version_payload(from_version=1, formula=flour_formula(water=750), yield_quantity="1.75")
    response = _post(client, f"{LIST_URL}{entry.ref}/versions/", payload)
    assert response.status_code == 201
    stored = RecipeVersion.objects.get(entry=entry, number=2)
    assert stored.formula["ingredients"][1]["quantity"]["target"] == 750
    assert stored.yield_quantity == Decimal("1.750")
    assert stored.source == {"kind": "manual"}


def test_new_version_replays_the_exact_receipt_for_the_same_intention(client, editor, entry):
    client.force_login(editor)
    url = f"{LIST_URL}{entry.ref}/versions/"
    payload = {"from_version": 1, "label": "Teste de forno"}

    first = _post(client, url, payload, key="stable-version-create")
    replay = _post(client, url, payload, key="stable-version-create")

    assert first.status_code == replay.status_code == 201
    assert replay.json() == first.json()
    assert replay.json()["resource"] == {"kind": "recipe-version", "ref": "massa-tradicao@2"}
    assert entry.versions.count() == 2


def test_new_version_refuses_reusing_an_intention_for_another_payload(client, editor, entry):
    client.force_login(editor)
    url = f"{LIST_URL}{entry.ref}/versions/"
    assert _post(client, url, {"from_version": 1, "label": "A"}, key="one-version-intention").status_code == 201

    conflict = _post(client, url, {"from_version": 1, "label": "B"}, key="one-version-intention")

    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "intention_conflict"
    assert entry.versions.count() == 2


def test_new_version_refuses_unknown_source_kind_and_missing_from_version(client, editor, entry):
    client.force_login(editor)
    bad_source = _post(client, f"{LIST_URL}{entry.ref}/versions/", version_payload(source={"kind": "dream"}))
    assert bad_source.status_code == 400
    assert bad_source.json()["field"] == "source.kind"
    assert _post(client, f"{LIST_URL}{entry.ref}/versions/", {"from_version": 9}).status_code == 404
    assert _post(client, f"{LIST_URL}{entry.ref}/versions/", {"yield_quantity": "1", "yield_unit": "kg"}).json()["field"] == "formula"


def test_patch_draft_steps_accepts_text_and_objects_and_serves_objects(client, editor, entry):
    client.force_login(editor)
    url = f"{LIST_URL}{entry.ref}/versions/1/"
    steps = [
        "Autólise",
        "",
        {"name": "Sova", "instructions": "Até o ponto de véu.", "target_seconds": 5400, "note": ""},
        {"name": "Fermentação", "temperature_celsius": 24.5},
        {"name": "Forno", "target_seconds": 1500, "temperature_celsius": 230},
    ]
    response = _patch(client, url, {"steps": steps})
    assert response.status_code == 200, response.content
    no_temperature = {"temperature_celsius": None, "temperature_display": ""}
    assert response.json()["version"]["steps"] == [
        {"name": "Autólise", "instructions": "", "target_seconds": None, "target_display": "", **no_temperature,
         "note": ""},
        {"name": "Sova", "instructions": "Até o ponto de véu.", "target_seconds": 5400,
         "target_display": "1 h 30 min", **no_temperature, "note": ""},
        {"name": "Fermentação", "instructions": "", "target_seconds": None, "target_display": "",
         "temperature_celsius": 24.5, "temperature_display": "24,5 °C", "note": ""},
        {"name": "Forno", "instructions": "", "target_seconds": 1500, "target_display": "25 min",
         "temperature_celsius": 230, "temperature_display": "230 °C", "note": ""},
    ]
    assert RecipeVersion.objects.get(entry=entry, number=1).steps == [
        {"name": "Autólise"},
        {"name": "Sova", "instructions": "Até o ponto de véu.", "target_seconds": 5400},
        {"name": "Fermentação", "temperature_celsius": 24.5},
        {"name": "Forno", "target_seconds": 1500, "temperature_celsius": 230},
    ]


def test_patch_draft_refuses_an_invalid_step_naming_it(client, editor, entry):
    client.force_login(editor)
    url = f"{LIST_URL}{entry.ref}/versions/1/"
    response = _patch(client, url, {"steps": ["Mistura", {"name": "Sova", "target_seconds": "90 min"}]})
    assert response.status_code == 400
    body = response.json()
    assert body["field"] == "steps"
    assert body["detail"].startswith("Etapa 2:")
    assert _patch(client, url, {"steps": {"name": "Sova"}}).json()["field"] == "steps"
    refused = _patch(client, url, {"steps": [{"name": "Forno", "temperature_celsius": "230 °C"}]})
    assert refused.status_code == 400
    assert refused.json()["detail"].startswith("Etapa 1: a temperatura")


def test_patch_draft_refuses_a_stale_revision_without_overwriting(client, editor, entry):
    client.force_login(editor)
    url = f"{LIST_URL}{entry.ref}/versions/1/"
    detail = client.get(f"{LIST_URL}{entry.ref}/").json()["entry"]
    revision = detail["versions"][0]["revision"]
    assert _patch(client, url, {"label": "Primeira aba", "expectedRevision": revision}).status_code == 200

    stale = _patch(client, url, {"label": "Segunda aba", "expectedRevision": revision})

    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "recipe_changed"
    assert RecipeVersion.objects.get(entry=entry, number=1).label == "Primeira aba"


def test_patch_draft_then_publish_makes_it_immutable(client, editor, entry):
    client.force_login(editor)
    url = f"{LIST_URL}{entry.ref}/versions/1/"
    response = _patch(client, url, {"label": "mais água", "formula": flour_formula(water=750), "notes": "teste"})
    assert response.status_code == 200
    assert response.json()["version"]["label"] == "mais água"
    hydration = next(m for m in response.json()["version"]["lens"]["metrics"] if m["code"] == "hydration_pct")
    assert hydration["value_display"] == "75%"

    assert _post(client, f"{url}publish/", {}).status_code == 200
    conflict = _patch(client, url, {"notes": "tarde demais"})
    assert conflict.status_code == 409
    assert conflict.json()["error"] == {"code": "version_not_draft"}
    assert _patch(client, f"{LIST_URL}{entry.ref}/versions/7/", {"notes": "x"}).status_code == 404


def test_publish_writes_the_sheet_and_the_list_shows_it(client, editor, entry):
    client.force_login(editor)
    response = _post(client, f"{LIST_URL}{entry.ref}/versions/1/publish/", {})
    assert response.status_code == 200, response.content
    body = response.json()["entry"]
    assert body["current_version_number"] == 1
    assert body["ficha_ref"] == "massa-tradicao"
    assert body["versions"][0]["status"] == "published"
    assert body["versions"][0]["published_at_display"] != ""

    recipe = Recipe.objects.get(ref="massa-tradicao")
    assert recipe.output_sku == "MASSA-TRADICAO"
    assert recipe.meta["version_ref"] == "massa-tradicao@1"
    assert {item.input_sku for item in recipe.items.all()} == {"FARINHA-ANACONDA-PREMIUM", "AGUA-FILTRADA", "SAL-REFINADO"}
    assert RecipeVersion.objects.get(entry=entry, number=1).meta["published_by"] == "recipes-editor"

    (card,) = client.get(LIST_URL).json()["book"]["entries"]
    assert card["has_ficha"] is True
    assert card["current_version_number"] == 1
    assert card["anchor_kind"] == "flour"
    assert card["hydration_display"] == "70%"
    assert card["draft_count"] == 0


def test_execution_settings_are_projected_and_saved_without_touching_the_formula(client, editor, entry):
    craftsman.publish_version(entry.versions.get(number=1), actor=editor.username)
    client.force_login(editor)
    detail = client.get(f"{LIST_URL}{entry.ref}/").json()["entry"]
    assert detail["execution"]["exists"] is True
    assert detail["execution"]["max_started_minutes"] is None

    response = _patch(client, f"{LIST_URL}{entry.ref}/execution/", {
        "expectedRevision": detail["execution"]["revision"],
        "maxStartedMinutes": 90,
        "capacityPerDay": "120,5",
        "requiresBatchTracking": True,
        "shelfLifeDays": 2,
        "shelfLifeReviewed": True,
    })

    assert response.status_code == 200, response.content
    execution = response.json()["entry"]["execution"]
    assert execution["max_started_minutes"] == 90
    assert execution["capacity_per_day"] == "120.5"
    assert execution["requires_batch_tracking"] is True
    assert execution["shelf_life_days"] == 2
    assert execution["shelf_life_reviewed"] is True
    assert execution["shelf_life_reviewed_by"] == editor.username
    recipe = Recipe.objects.get(ref=entry.ref)
    assert recipe.meta["version_ref"] == "massa-tradicao@1"
    assert recipe.items.count() == 3


def test_execution_settings_refuse_fractional_days_and_stale_forms(client, editor, entry):
    craftsman.publish_version(entry.versions.get(number=1), actor=editor.username)
    recipe = Recipe.objects.get(ref=entry.ref)
    revision = recipe.updated_at.isoformat()
    client.force_login(editor)

    fractional = _patch(client, f"{LIST_URL}{entry.ref}/execution/", {
        "expectedRevision": revision,
        "shelfLifeDays": "1,5",
    })
    assert fractional.status_code == 400
    assert fractional.json()["field"] == "shelfLifeDays"

    recipe.name = "Mudou em outra aba"
    recipe.save()
    stale = _patch(client, f"{LIST_URL}{entry.ref}/execution/", {
        "expectedRevision": revision,
        "maxStartedMinutes": 60,
    })
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "recipe_changed"
    recipe.refresh_from_db()
    assert "max_started_minutes" not in recipe.meta


def test_execution_settings_require_a_published_sheet(client, editor, entry):
    client.force_login(editor)
    response = _patch(client, f"{LIST_URL}{entry.ref}/execution/", {"maxStartedMinutes": 60})
    assert response.status_code == 404


def test_publish_without_sku_names_the_field(client, editor):
    knowledge = craftsman.create_entry(ref="ideia-de-pao", name="Ideia de pão", kind="bread")
    craftsman.create_version(knowledge, formula=flour_formula(), yield_quantity=1, yield_unit="kg")
    client.force_login(editor)
    response = _post(client, f"{LIST_URL}ideia-de-pao/versions/1/publish/", {})
    assert response.status_code == 400
    assert response.json()["field"] == "output_sku"
    assert not Recipe.objects.filter(ref="ideia-de-pao").exists()


def test_publish_with_an_unmatched_item_names_the_line(client, editor):
    entry = craftsman.create_entry(ref="pao-solto", name="Pão solto", kind="bread", output_sku="PAO-SOLTO")
    formula = flour_formula()
    formula["ingredients"][2] = formula_ingredient("", "sal grosso", "salt", 20, ref="ingredient-sal-grosso")
    craftsman.create_version(entry, formula=formula, yield_quantity=1, yield_unit="kg")
    client.force_login(editor)
    response = _post(client, f"{LIST_URL}pao-solto/versions/1/publish/", {})
    assert response.status_code == 400
    assert response.json()["field"] == "ingredients[2].sku"


def test_publish_twice_is_a_state_conflict(client, editor, entry):
    client.force_login(editor)
    url = f"{LIST_URL}{entry.ref}/versions/1/publish/"
    assert _post(client, url, {}).status_code == 200
    response = _post(client, url, {})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "version_not_draft"


def test_publish_replays_the_exact_receipt_for_the_same_intention(client, editor, entry):
    client.force_login(editor)
    url = f"{LIST_URL}{entry.ref}/versions/1/publish/"

    first = _post(client, url, {}, key="stable-publish")
    replay = _post(client, url, {}, key="stable-publish")

    assert first.status_code == replay.status_code == 200
    assert replay.json() == first.json()
    assert replay.json()["resource"] == {"kind": "recipe-version", "ref": "massa-tradicao@1"}
    assert Recipe.objects.filter(ref=entry.ref).count() == 1


def test_publish_refuses_stale_version_and_entry_revisions(client, editor, entry):
    client.force_login(editor)
    detail_url = f"{LIST_URL}{entry.ref}/"
    publish_url = f"{LIST_URL}{entry.ref}/versions/1/publish/"
    detail = client.get(detail_url).json()["entry"]
    version_revision = detail["versions"][0]["revision"]

    assert _patch(client, f"{LIST_URL}{entry.ref}/versions/1/", {
        "label": "Mudou", "expectedRevision": version_revision,
    }).status_code == 200
    stale_version = _post(client, publish_url, {
        "expectedRevision": version_revision,
        "expectedEntryRevision": detail["revision"],
    })
    assert stale_version.status_code == 409
    assert stale_version.json()["error"]["code"] == "recipe_changed"

    fresh = client.get(detail_url).json()["entry"]
    entry.name = "Mudou em outra aba"
    entry.save()
    stale_entry = _post(client, publish_url, {
        "expectedRevision": fresh["versions"][0]["revision"],
        "expectedEntryRevision": fresh["revision"],
    })
    assert stale_entry.status_code == 409
    assert stale_entry.json()["error"]["code"] == "recipe_changed"
    assert RecipeVersion.objects.get(entry=entry, number=1).status == RecipeVersion.Status.DRAFT


# ── Lente e padronização ─────────────────────────────────────────────────────


def test_lens_preview(client, editor, published_levain):
    client.force_login(editor)
    formula = flour_formula(prepared=[formula_ingredient(
        "LEVAIN", "Levain", "other", {
            "kind": "ratio", "minimum": 20, "target": 20, "maximum": 20,
            "basis": {"kind": "flour"},
        }, ref="ingredient-levain",
        recipe_version_ref="creme-levain@1", composition="included",
    )])
    response = _post(client, reverse("api-backstage-recipes-lens"), {"formula": formula, "kind": "bread"})
    assert response.status_code == 200, response.content
    lens = response.json()["lens"]
    assert lens["is_bakery"] is True
    levain = next(item for item in lens["ingredients"] if item["sku"] == "LEVAIN")
    assert levain["ref"] == "ingredient-levain"
    assert levain["quantity_display"] == "200\u00a0g"
    assert levain["quantity_rule_display"] == "Exata: 20% das farinhas"
    assert levain["recipe_version_ref"] == "creme-levain@1"
    assert levain["composition"] == "included"
    assert {item["sku"]: item["quantity_display"] for item in lens["final_mix"]} == {
        "FARINHA-ANACONDA-PREMIUM": "900\u00a0g", "AGUA-FILTRADA": "600\u00a0g", "SAL-REFINADO": "20\u00a0g",
    }
    assert [item["sku"] for item in lens["bom"]] == ["FARINHA-ANACONDA-PREMIUM", "AGUA-FILTRADA", "SAL-REFINADO", "LEVAIN"]


def test_lens_preview_tolerates_an_unfinished_row(client, editor):
    """O editor manda a fórmula a cada tecla: uma linha em branco não pode virar 400."""
    client.force_login(editor)
    formula = flour_formula()
    formula["ingredients"].append(formula_ingredient("", "", "other", 0, ref="ingredient-empty", note=""))
    response = _post(client, reverse("api-backstage-recipes-lens"), {"formula": formula, "kind": "bread"})
    assert response.status_code == 200
    assert len(response.json()["lens"]["ingredients"]) == 4

    bad = _post(client, reverse("api-backstage-recipes-lens"), {"formula": "x"})
    assert bad.status_code == 400
    assert bad.json()["field"] == "formula"


def test_standardize_to_the_house_basis(client, editor):
    client.force_login(editor)
    informed = flour_formula(flour=3000, water=2100)
    response = _post(client, reverse("api-backstage-recipes-standardize"), {"formula": informed, "basis_g": 1000, "kind": "bread"})
    assert response.status_code == 200, response.content
    body = response.json()
    assert body["formula"]["basis_g"] == 1000
    assert body["formula"]["standardized"] is True
    assert [item["quantity"]["target"] for item in body["formula"]["ingredients"]] == ["1000", "700", "6.667"]
    assert body["lens"]["basis_display"] == "1000\u00a0g"
    assert body["lens"]["standardized"] is True
    assert body["lens"]["anchor_total_display"] == "1\u00a0kg"

    without_flour = {
        "anchor": {"kind": "flour"},
        "ingredients": [formula_ingredient("AGUA-FILTRADA", "Água", "liquid", 1, "kg")],
    }
    refused = _post(client, reverse("api-backstage-recipes-standardize"), {"formula": without_flour})
    assert refused.status_code == 400
    assert refused.json()["field"] == "anchor"


# ── Comparação, referência, insumos ──────────────────────────────────────────


def test_compare_two_versions(client, viewer, entry):
    craftsman.create_version(entry, formula=flour_formula(water=750), yield_quantity="1.75", yield_unit="kg")
    client.force_login(viewer)
    response = client.get(reverse("api-backstage-recipes-compare"), {"a": "massa-tradicao@1", "b": "massa-tradicao@2"})
    assert response.status_code == 200, response.content
    compare = response.json()["compare"]
    assert compare["a_title"] == "Massa Tradição (versão 1)"
    assert compare["b_title"] == "Massa Tradição (versão 2)"
    water = next(row for row in compare["rows"] if row["sku"] == "AGUA-FILTRADA")
    assert water["a_display"] == "700\u00a0g"
    assert water["b_display"] == "750\u00a0g"
    assert water["delta_display"] == "+50\u00a0g"
    assert water["delta_pct_display"] == "+5%"
    assert water["tone"] == "ok"
    flour = next(row for row in compare["rows"] if row["sku"] == "FARINHA-ANACONDA-PREMIUM")
    assert flour["tone"] == "muted"
    metrics = {metric["label"]: metric for metric in compare["metrics"]}
    assert metrics["Hidratação"]["delta_display"] == "+5%"
    assert metrics["Rendimento"]["a_display"] == "1,7\u00a0kg"
    assert metrics["Rendimento"]["delta_display"] == "+0,05\u00a0kg"


def test_compare_validates_and_404s(client, viewer, entry):
    client.force_login(viewer)
    url = reverse("api-backstage-recipes-compare")
    assert client.get(url, {"a": "massa-tradicao@1"}).json()["field"] == "b"
    assert client.get(url, {"a": "massa-tradicao", "b": "massa-tradicao@1"}).status_code == 400
    assert client.get(url, {"a": "massa-tradicao@1", "b": "massa-tradicao@9"}).status_code == 404
    assert client.get(url, {"a": "nao-existe@1", "b": "massa-tradicao@1"}).status_code == 404


def test_reference_by_kind(client, viewer):
    client.force_login(viewer)
    bread = client.get(reverse("api-backstage-recipes-reference"), {"kind": "bread"}).json()["reference"]
    assert bread["kind_label"] == "Pão"
    ranges = {r["code"]: r for r in bread["ranges"]}
    assert ranges["hydration_pct"]["low_display"] == "60%"
    assert ranges["hydration_pct"]["high_display"] == "85%"
    assert ranges["salt_pct"]["max_display"] == "2,5%"

    cream = client.get(reverse("api-backstage-recipes-reference"), {"kind": "cream"}).json()["reference"]
    codes = {r["code"] for r in cream["ranges"]}
    assert "salt_pct" in codes and "hydration_pct" not in codes

    assert client.get(reverse("api-backstage-recipes-reference"), {"kind": "pizza"}).json()["field"] == "kind"


def test_ingredient_options_mix_materials_and_parts(client, viewer, materials, published_levain):
    client.force_login(viewer)
    url = reverse("api-backstage-recipes-ingredients")
    options = client.get(url, {"q": "lev"}).json()["options"]
    recipe_ingredient = next(option for option in options if option["sku"] == "LEVAIN")
    assert recipe_ingredient == {
        "sku": "LEVAIN", "name": "Levain", "unit": "g", "role": "other", "has_recipe": True,
        "recipe_version_ref": "creme-levain@1", "default_quantity": None,
        "default_composition": "additional",
    }

    flours = client.get(url, {"q": "farinha"}).json()["options"]
    assert {option["sku"] for option in flours} >= {"FARINHA-ANACONDA-PREMIUM", "FARINHA-NOVARA-T55"}
    assert all(option["has_recipe"] is False for option in flours)

    everything = client.get(url).json()["options"]
    assert [option["sku"] for option in everything][0] == "LEVAIN"
    assert len(everything) == 1 + len(materials)


# ── Captura ──────────────────────────────────────────────────────────────────

FRENCH_NOTE = "Pain de campagne\nFarine T65 1 kg\nEau 700 g\nSel 20 g\nLevain 200 g\nPétrir, cuire 45 min."

FRENCH_REPLY = {
    "name": "Pão de campanha",
    "kind": "bread",
    "language": "fr",
    "yield": {"quantity": 2, "unit": "un"},
    "items": [
        {"name": "Farinha de trigo T65", "original_text": "Farine T65 1 kg", "quantity": 1, "unit": "kg", "role": "flour", "note": ""},
        {"name": "Água", "original_text": "Eau 700 g", "quantity": 700, "unit": "g", "role": "liquid", "note": ""},
        {"name": "Sal", "original_text": "Sel 20 g", "quantity": 20, "unit": "g", "role": "salt", "note": ""},
        {"name": "Levain", "original_text": "Levain 200 g", "quantity": 200, "unit": "g", "role": "other", "note": ""},
        {"name": "Sementes de girassol", "original_text": "Graines", "quantity": None, "unit": "g", "role": "inclusion", "note": "q.b."},
    ],
    "steps": ["Sovar.", "Assar 45 min."],
    "notes": "",
}


class _FakeAnthropic:
    reply_text = json.dumps(FRENCH_REPLY, ensure_ascii=False)
    raise_exc: Exception | None = None

    def __init__(self, api_key):
        assert api_key
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        if type(self).raise_exc is not None:
            raise type(self).raise_exc
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=type(self).reply_text)])


@pytest.fixture
def provider(monkeypatch, settings):
    _FakeAnthropic.raise_exc = None
    monkeypatch.setattr("anthropic.Anthropic", _FakeAnthropic)
    configure_ai("sk-ant-teste", model="claude-opus-5")
    return _FakeAnthropic


def test_capture_is_503_without_a_credential(client, editor, settings):
    configure_ai("")
    client.force_login(editor)
    response = _post(client, reverse("api-backstage-recipes-capture"), {"text": FRENCH_NOTE})
    assert response.status_code == 503
    assert "Conexões de IA" in response.json()["detail"]
    assert client.get(reverse("api-backstage-recipes-access")).json()["access"]["capture_available"] is False


def test_capture_needs_a_note_or_a_photo(client, editor, provider):
    client.force_login(editor)
    response = _post(client, reverse("api-backstage-recipes-capture"), {"text": "  ", "image": {"data_base64": ""}})
    assert response.status_code == 400
    assert response.json()["field"] == "text"


def test_capture_reads_a_french_note_and_matches_the_ingredients(client, editor, materials, published_levain, provider):
    client.force_login(editor)
    assert client.get(reverse("api-backstage-recipes-access")).json()["access"]["capture_available"] is True

    response = _post(client, reverse("api-backstage-recipes-capture"), {"text": FRENCH_NOTE, "language_hint": "fr"})
    assert response.status_code == 200, response.content
    draft = response.json()["draft"]
    assert draft["name"] == "Pão de campanha"
    assert draft["kind"] == "bread"
    assert draft["language"] == "fr"
    assert draft["yield_quantity"] == "2"
    assert draft["yield_unit"] == "un"
    assert draft["steps"] == ["Sovar.", "Assar 45 min."]

    items = {item["name"]: item for item in draft["items"]}
    flour = items["Farinha de trigo T65"]
    assert flour["sku"] == "FARINHA-NOVARA-T55"
    assert flour["role"] == "flour"
    assert flour["quantity"] == "1"
    assert flour["unit"] == "kg"
    assert flour["match_confidence"].endswith("%")
    assert flour["candidates"][0]["sku"] == "FARINHA-NOVARA-T55"
    assert flour["original_text"] == "Farine T65 1 kg"

    levain = items["Levain"]
    assert levain["sku"] == "LEVAIN"
    # Fermento natural não é fermento biológico: fica fora da métrica de fermento.
    assert levain["role"] == "other"
    assert any(
        c["sku"] == "LEVAIN" and c["has_recipe"] and c["recipe_version_ref"] == "creme-levain@1"
        for c in levain["candidates"]
    )

    seeds = items["Sementes de girassol"]
    assert seeds["sku"] == ""
    assert seeds["quantity"] == ""
    assert seeds["match_confidence"] == ""

    formula = draft["formula"]
    assert formula["anchor"] == {"kind": "flour"}
    assert formula["standardized"] is False
    assert formula["basis_g"] is None
    assert [
        (line["sku"], line["quantity"]["target"], line["quantity"]["unit"])
        for line in formula["ingredients"]
    ] == [
        ("FARINHA-NOVARA-T55", "1000", "g"), ("AGUA-FILTRADA", "700", "g"), ("SAL-REFINADO", "20", "g"), ("LEVAIN", "200", "g"),
    ]


def test_capture_provider_failure_is_502(client, editor, provider):
    provider.raise_exc = RuntimeError("boom")
    provider.reply_text = "isso não é JSON"
    provider.raise_exc = None
    client.force_login(editor)
    response = _post(client, reverse("api-backstage-recipes-capture"), {"text": FRENCH_NOTE})
    assert response.status_code == 502
    assert "JSON" in response.json()["detail"]
    provider.reply_text = json.dumps(FRENCH_REPLY, ensure_ascii=False)


def test_publish_writes_the_sheet_in_the_materials_unit(client, editor, materials):
    """A fórmula fala em grama e mililitro; o insumo é cadastrado em kg ou L, e a ficha fala a unidade do cadastro."""
    entry = craftsman.create_entry(ref="pao-em-gramas", name="Pão em gramas", kind="bread", output_sku="PAO-EM-GRAMAS")
    formula = flour_formula()
    formula["ingredients"][1] = formula_ingredient("AGUA-FILTRADA", "Água", "liquid", 700, "ml")
    craftsman.create_version(entry, formula=formula, yield_quantity="1.7", yield_unit="kg")
    client.force_login(editor)
    response = _post(client, f"{LIST_URL}pao-em-gramas/versions/1/publish/", {})
    assert response.status_code == 200, response.content
    items = {item.input_sku: (item.quantity, item.unit) for item in Recipe.objects.get(ref="pao-em-gramas").items.all()}
    assert items == {
        "FARINHA-ANACONDA-PREMIUM": (Decimal("1"), "kg"),
        "AGUA-FILTRADA": (Decimal("0.7"), "L"),
        "SAL-REFINADO": (Decimal("0.02"), "kg"),
    }


def test_publish_weighs_water_in_grams_against_a_material_sold_by_litre(client, editor, materials):
    """O padeiro pesa a água (700 g sobre 1000 g de farinha); o insumo é litro. Água a 1,0 g/ml é física."""
    entry = craftsman.create_entry(ref="pao-agua-em-g", name="Pão água em g", kind="bread", output_sku="PAO-AGUA-G")
    craftsman.create_version(entry, formula=flour_formula(), yield_quantity="1.7", yield_unit="kg")
    client.force_login(editor)
    response = _post(client, f"{LIST_URL}pao-agua-em-g/versions/1/publish/", {})
    assert response.status_code == 200, response.content
    water = Recipe.objects.get(ref="pao-agua-em-g").items.get(input_sku="AGUA-FILTRADA")
    assert (water.quantity, water.unit) == (Decimal("0.7"), "L")


def test_publish_refuses_a_mass_line_for_a_liquid_without_declared_density_and_names_the_row(client, editor, materials):
    """Leite em grama contra insumo em litro só atravessa com densidade declarada; sem ela, recusa apontando a linha."""
    entry = craftsman.create_entry(ref="pao-de-leite", name="Pão de leite", kind="bread", output_sku="PAO-DE-LEITE")
    formula = flour_formula()
    formula["ingredients"][1] = formula_ingredient("LEITE-INTEGRAL-A", "Leite", "liquid", 680)
    craftsman.create_version(entry, formula=formula, yield_quantity="1.6", yield_unit="kg")
    client.force_login(editor)
    response = _post(client, f"{LIST_URL}pao-de-leite/versions/1/publish/", {})
    assert response.status_code == 400, response.content
    assert response.json()["field"] == "ingredients[1].quantity.unit"
    assert "(L)" in response.json()["detail"]
    assert not Recipe.objects.filter(ref="pao-de-leite").exists()

    # Com a densidade declarada na linha, a mesma fórmula publica em litro.
    formula["ingredients"][1]["density_g_per_ml"] = "1.03"
    version = craftsman.update_draft(entry.versions.get(number=1), formula=formula)
    response = _post(client, f"{LIST_URL}pao-de-leite/versions/{version.number}/publish/", {})
    assert response.status_code == 200, response.content
    milk = Recipe.objects.get(ref="pao-de-leite").items.get(input_sku="LEITE-INTEGRAL-A")
    assert (milk.quantity, milk.unit) == (Decimal("0.66"), "L")


def test_publish_carries_the_material_profile_into_new_sheet_lines(client, editor, materials):
    """O cadastro do insumo (densidade, alérgenos, dieta, nutrição) viaja para o RecipeItem.meta da linha nova.

    É a densidade do cadastro que leva o leite pesado em grama até o litro; e é o
    perfil dele que dá ao PDP alérgeno e nutrição de uma receita recém-publicada.
    """
    materials["LEITE-INTEGRAL-A"].metadata = {
        "density_g_per_ml": 1.03, "allergens": ["leite"], "diet": "vegetarian",
        "nutrition": {"energy_kcal": 61}, "supplier_note": "não viaja",
    }
    materials["LEITE-INTEGRAL-A"].save()
    entry = craftsman.create_entry(ref="pao-de-leite-2", name="Pão de leite", kind="bread", output_sku="PAO-DE-LEITE-2")
    formula = flour_formula()
    formula["ingredients"][1] = formula_ingredient("LEITE-INTEGRAL-A", "Leite", "liquid", 680)
    craftsman.create_version(entry, formula=formula, yield_quantity="1.6", yield_unit="kg")
    client.force_login(editor)
    response = _post(client, f"{LIST_URL}pao-de-leite-2/versions/1/publish/", {})
    assert response.status_code == 200, response.content
    milk = Recipe.objects.get(ref="pao-de-leite-2").items.get(input_sku="LEITE-INTEGRAL-A")
    assert (milk.quantity, milk.unit) == (Decimal("0.66"), "L")
    assert milk.meta == {
        "density_g_per_ml": 1.03, "allergens": ["leite"], "diet": "vegetarian", "nutrition": {"energy_kcal": 61},
        "label": materials["LEITE-INTEGRAL-A"].name,
    }
