"""Orquestração fina do inventário de receitas sobre o Craftsman.

O que mora aqui é o que a porta HTTP precisa e o Craftsman não tem por que
saber: ler o corpo da requisição, gerar o ``ref`` a partir do nome, copiar uma
versão de origem ao criar outra, e traduzir ``RecipeBookError`` para
``RecipeBookServiceError`` (mensagem, campo e código, já no dialeto da porta).
Nenhuma regra do inventário é repetida: validar fórmula, numerar versão,
publicar na ficha e comparar versões continuam em
``shopman.craftsman.services.recipe_book``.
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import math
import re
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation
from typing import Any

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.text import slugify
from shopman.craftsman.exceptions import RecipeBookError
from shopman.craftsman.models import ProductionMode, Recipe, RecipeEntry, RecipeItem, RecipeVersion
from shopman.craftsman.recipe_steps import normalize_steps
from shopman.craftsman.services import recipe_book as craftsman
from shopman.utils import units

from shopman.backstage.services import recipe_external_references as external_references
from shopman.backstage.services.exceptions import (
    RecipeBookServiceError,
    RecipeEntryNotFound,
    RecipeSheetNotFound,
    RecipeVersionNotFound,
)
from shopman.backstage.services.recipe_capture import CapturedRecipe, read_recipe

logger = logging.getLogger(__name__)

#: ``source.kind`` que uma versão pode declarar (§2).
SOURCE_KINDS = ("manual", "note", "photo", "ficha", "import")
#: O que o corpo de ``POST versions/`` e ``PATCH versions/<n>/`` pode trazer.
_VERSION_FIELDS = ("formula", "yield_quantity", "yield_unit", "steps", "notes", "label")
_MAX_REF_LENGTH = RecipeEntry._meta.get_field("ref").max_length or 50
#: "O que mudou" da versão escrita a partir da ficha em uso.
SHEET_VERSION_LABEL = "Como a produção faz hoje"
#: Recusas do Craftsman que não nomeiam campo mas têm um dono na tela.
_FIELD_BY_CODE = {"ENTRY_WITHOUT_SKU": "output_sku", "ANCHOR_EMPTY": "anchor"}


# ── Tradução de erro ─────────────────────────────────────────────────────────


@contextmanager
def translating_errors():
    """``RecipeBookError`` do Craftsman e ``ValidationError`` do modelo viram ``RecipeBookServiceError``."""
    try:
        yield
    except RecipeBookError as exc:
        field = str(exc.data.get("field") or "") or _FIELD_BY_CODE.get(exc.code, "")
        raise RecipeBookServiceError(exc.message, field=field, code=exc.code) from exc
    except ValidationError as exc:
        field, detail = _first_validation_message(exc)
        raise RecipeBookServiceError(detail, field=field, code="FORMULA_INVALID") from exc


def _first_validation_message(exc: ValidationError) -> tuple[str, str]:
    if hasattr(exc, "message_dict"):
        for field, messages in exc.message_dict.items():
            for message in messages:
                return ("" if field == "__all__" else field), str(message)
    messages = list(getattr(exc, "messages", []) or [])
    return "", str(messages[0]) if messages else "Dados inválidos."


def _fail(detail: str, *, field: str = "", code: str = "INVALID_PAYLOAD") -> RecipeBookServiceError:
    return RecipeBookServiceError(detail, field=field, code=code)


# ── Leitura do corpo ─────────────────────────────────────────────────────────


def _text(data: dict, key: str, *, default: str = "") -> str:
    value = data.get(key, default)
    if value is None:
        return default
    if not isinstance(value, str):
        raise _fail(f"O campo {key} precisa ser texto.", field=key)
    return value.strip()


#: Faixa plausível da temperatura de uma etapa, do congelador ao forno a lenha.
#: Fora dela é erro de digitação (``9999 °C`` publicava; beta 05/11/2026, PROD-19).
#: A tela usa a mesma (``STEP_TEMPERATURE_RANGE`` em ``presentation/recipeBook.ts``).
STEP_TEMPERATURE_RANGE = (-40, 450)


def _steps(value: Any, *, field: str = "steps") -> list[dict]:
    """Etapas na forma única (``shopman.craftsman.recipe_steps``).

    Aceita objeto ``{name, instructions?, target_seconds?, temperature_celsius?, note?}`` ou texto puro
    (vira ``{"name": ...}``); um texto só é lido uma etapa por linha. Linha
    vazia é sobra de textarea e sai; objeto inválido é recusado apontando a etapa.
    """
    if value is None:
        return []
    if isinstance(value, str):
        value = value.splitlines()
    if not isinstance(value, list):
        raise _fail("As etapas precisam ser uma lista.", field=field)
    value = [step for step in value if not (isinstance(step, str) and not step.strip())]
    try:
        steps = normalize_steps(value)
    except ValidationError as exc:
        _, detail = _first_validation_message(exc)
        raise _fail(detail, field=field) from exc
    low, high = STEP_TEMPERATURE_RANGE
    for number, step in enumerate(steps, start=1):
        celsius = step.get("temperature_celsius")
        if celsius is not None and not low <= celsius <= high:
            raise _fail(f"Etapa {number}: use uma temperatura entre {low} e {high} °C.", field=field)
    return steps


def _kind(value: Any, *, allow_empty: bool) -> str:
    """Tipo da receita. Vazio vira ``other`` ao criar; ao editar, vazio é pergunta sem resposta."""
    kind = str(value or "").strip()
    if not kind:
        if allow_empty:
            return RecipeEntry.Kind.OTHER
        raise _fail("Informe o tipo da receita.", field="kind")
    if kind not in RecipeEntry.Kind.values:
        raise _fail(
            f"Tipo de receita desconhecido; use um de: {', '.join(RecipeEntry.Kind.values)}.", field="kind",
        )
    return kind


def _source(value: Any) -> dict | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise _fail("A origem precisa ser um objeto com kind.", field="source")
    kind = str(value.get("kind") or "manual").strip()
    if kind not in SOURCE_KINDS:
        raise _fail(f"Origem desconhecida; use uma de: {', '.join(SOURCE_KINDS)}.", field="source.kind")
    return {**value, "kind": kind}


def _origin(value: Any) -> dict | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise _fail("A receita como foi informada precisa ser um objeto.", field="origin")
    return dict(value)


def _formula(value: Any, *, required: bool) -> dict | None:
    if value is None:
        if required:
            raise _fail("Informe a fórmula da versão.", field="formula")
        return None
    if not isinstance(value, dict):
        raise _fail("A fórmula precisa ser um objeto.", field="formula")
    return value


def _ingredient_defaults(value: Any) -> dict:
    """Validate the copied-on-use defaults of a recipe-backed ingredient."""
    if value in (None, {}):
        return {}
    if not isinstance(value, dict):
        raise _fail("O padrão de uso precisa ser um objeto.", field="ingredient_defaults")
    composition = str(value.get("composition") or "").strip()
    if composition not in {"additional", "included"}:
        raise _fail(
            "Composição precisa ser additional ou included.",
            field="ingredient_defaults.composition",
        )
    quantity = value.get("quantity")
    if not isinstance(quantity, dict):
        raise _fail("Informe a quantidade padrão.", field="ingredient_defaults.quantity")
    kind = str(quantity.get("kind") or "").strip()
    if kind not in {"fixed", "ratio"}:
        raise _fail("Quantidade precisa ser fixed ou ratio.", field="ingredient_defaults.quantity.kind")

    def number(key: str, *, required: bool = False) -> Decimal | None:
        raw = quantity.get(key)
        if raw in (None, ""):
            if required:
                raise _fail("Informe o alvo da quantidade.", field=f"ingredient_defaults.quantity.{key}")
            return None
        try:
            parsed = Decimal(str(raw))
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise _fail("Informe um número válido.", field=f"ingredient_defaults.quantity.{key}") from exc
        if not parsed.is_finite() or parsed < 0 or (required and parsed == 0):
            raise _fail("A quantidade precisa ser positiva.", field=f"ingredient_defaults.quantity.{key}")
        return parsed

    minimum, target, maximum = number("minimum"), number("target", required=True), number("maximum")
    assert target is not None
    if minimum is not None and minimum > target:
        raise _fail("O mínimo não pode superar o alvo.", field="ingredient_defaults.quantity.minimum")
    if maximum is not None and target > maximum:
        raise _fail("O máximo não pode ficar abaixo do alvo.", field="ingredient_defaults.quantity.maximum")
    normalized_quantity: dict[str, Any] = {
        "kind": kind,
        "minimum": None if minimum is None else str(minimum),
        "target": str(target),
        "maximum": None if maximum is None else str(maximum),
    }
    if kind == "fixed":
        unit = str(quantity.get("unit") or "").strip()
        if unit not in {"g", "kg", "ml", "L", "un"}:
            raise _fail("Selecione uma unidade válida.", field="ingredient_defaults.quantity.unit")
        normalized_quantity["unit"] = unit
    else:
        basis = quantity.get("basis")
        if not isinstance(basis, dict) or basis.get("kind") not in {"flour", "total", "ingredient"}:
            raise _fail("Selecione a base do percentual.", field="ingredient_defaults.quantity.basis")
        normalized_basis = {"kind": str(basis["kind"])}
        if basis["kind"] == "ingredient":
            sku = str(basis.get("sku") or "").strip()
            if not sku:
                raise _fail(
                    "Selecione o ingrediente-base.", field="ingredient_defaults.quantity.basis.sku"
                )
            normalized_basis["sku"] = sku
        normalized_quantity["basis"] = normalized_basis
    return {"quantity": normalized_quantity, "composition": composition}


# ── Ref ──────────────────────────────────────────────────────────────────────


def unique_ref(name: str, *, wanted: str = "") -> str:
    """``slugify`` do nome (ou do ref pedido) com sufixo numérico quando já existe."""
    base = slugify(wanted or name)[:_MAX_REF_LENGTH].strip("-")
    if not base:
        raise _fail("Não foi possível gerar um identificador a partir do nome.", field="ref" if wanted else "name")
    candidate = base
    suffix = 2
    while RecipeEntry.objects.filter(ref=candidate).exists():
        tail = f"-{suffix}"
        candidate = f"{base[: _MAX_REF_LENGTH - len(tail)]}{tail}"
        suffix += 1
    return candidate


# ── Entry ────────────────────────────────────────────────────────────────────


def create_entry_from_payload(data: dict, *, actor: str = "") -> tuple[RecipeEntry, RecipeVersion | None]:
    """``POST recipes/``: a entry e, quando ``version`` veio junto, o primeiro rascunho.

    Tudo ou nada: um rascunho inválido não deixa uma entry órfã para trás.
    """
    if not isinstance(data, dict):
        raise _fail("O corpo precisa ser um objeto.")
    name = _text(data, "name")
    if not name:
        raise _fail("Informe o nome da receita.", field="name")
    kind = _kind(data.get("kind"), allow_empty=True)
    output_sku = canonical_output_sku(_text(data, "output_sku"))
    notes = _text(data, "notes")
    ingredient_defaults = _ingredient_defaults(data.get("ingredient_defaults")) if "ingredient_defaults" in data else {}
    version_data = data.get("version")
    if version_data is not None and not isinstance(version_data, dict):
        raise _fail("A versão precisa ser um objeto.", field="version")

    try:
        with transaction.atomic(), translating_errors():
            entry = craftsman.create_entry(
                ref=unique_ref(name, wanted=_text(data, "ref")),
                name=name,
                kind=kind,
                output_sku=output_sku,
                notes=notes,
            )
            if ingredient_defaults:
                entry.meta = {**(entry.meta or {}), "ingredient_defaults": ingredient_defaults}
                entry.save(update_fields=["meta", "updated_at"])
            version = None
            if version_data is not None:
                version = create_version_from_payload(entry, version_data, actor=actor)
    except IntegrityError as exc:
        raise _fail("Já existe uma receita com essa referência. Tente novamente.", field="ref") from exc
    return entry, version


def patch_entry(entry: RecipeEntry, data: dict) -> RecipeEntry:
    """``PATCH recipes/<ref>/``: nome, tipo, SKU, observações, arquivamento e referências externas.

    ``external_references`` substitui a lista INTEIRA (a tela manda a lista
    com o item a mais ou a menos); a forma é de ``recipe_external_references``.
    """
    if not isinstance(data, dict):
        raise _fail("O corpo precisa ser um objeto.")
    with transaction.atomic():
        entry = (
            RecipeEntry.objects.select_for_update(of=("self",))
            .select_related("current_version")
            .get(pk=entry.pk)
        )
        _assert_revision(entry, data)
        return _patch_entry_locked(entry, data)


def _patch_entry_locked(entry: RecipeEntry, data: dict) -> RecipeEntry:
    if "name" in data:
        name = _text(data, "name")
        if not name:
            raise _fail("Informe o nome da receita.", field="name")
        entry.name = name
    if "kind" in data:
        entry.kind = _kind(data.get("kind"), allow_empty=False)
    if "output_sku" in data:
        entry.output_sku = canonical_output_sku(_text(data, "output_sku"))
    if "notes" in data:
        entry.notes = _text(data, "notes")
    if "is_active" in data:
        value = data.get("is_active")
        if not isinstance(value, bool):
            raise _fail("Arquivar ou desarquivar aceita apenas sim ou não.", field="is_active")
        entry.is_active = value
    if "ingredient_defaults" in data:
        defaults = _ingredient_defaults(data.get("ingredient_defaults"))
        meta = dict(entry.meta or {})
        if defaults:
            meta["ingredient_defaults"] = defaults
        else:
            meta.pop("ingredient_defaults", None)
        entry.meta = meta
    if external_references.FIELD in data:
        references = external_references.validate(data.get(external_references.FIELD))
        meta = dict(entry.meta or {})
        if references:
            meta[external_references.META_KEY] = references
        else:
            meta.pop(external_references.META_KEY, None)
        entry.meta = meta
    with translating_errors():
        entry.full_clean()
        entry.save()
    return entry


#: Rendimento escrito como texto: dígitos e, no máximo, UM separador decimal.
_YIELD_TEXT = re.compile(r"^\d+(?:[.,]\d+)?$")


def _yield_input(value: Any) -> Any:
    """O rendimento como a porta aceita: número JSON, ou texto de máquina sem notação científica.

    A tela manda número (o campo é o ``NuxtInputNumber`` pt-BR). Texto continua
    aceito com UM separador decimal (``1.5``, ``1,5``), porque é o formato que a
    própria API devolve. Fora disso a porta recusa em vez de adivinhar: ``1,5e3``
    virava 1500 e ``1.500,0`` não tem leitura única (beta 05/11/2026, PROD-03).
    """
    if isinstance(value, bool):
        raise _fail("O rendimento precisa ser um número.", field="yield_quantity")
    if isinstance(value, (int, float, Decimal)):
        if isinstance(value, float) and not math.isfinite(value):
            raise _fail("O rendimento precisa ser um número.", field="yield_quantity")
        return value
    text = str(value).strip()
    if not _YIELD_TEXT.match(text):
        raise _fail(
            "Escreva o rendimento só com algarismos e, se precisar, uma vírgula (ex.: 1500 ou 1,5).",
            field="yield_quantity",
        )
    return text


def _assert_revision(row, data: dict, *, field: str = "expectedRevision") -> None:
    expected = str(data.get(field) or "").strip()
    if expected and expected != row.updated_at.isoformat():
        raise _fail(
            "A receita mudou desde que você abriu. Atualize e confira antes de salvar.",
            field=field,
            code="RECIPE_CHANGED",
        )


def version_revision(version: RecipeVersion) -> str:
    """Revisão estável do rascunho sem exigir uma coluna nova no Core."""
    payload = {
        "status": version.status,
        "label": version.label or "",
        "yield_quantity": str(version.yield_quantity),
        "yield_unit": version.yield_unit,
        "formula": version.formula or {},
        "steps": version.steps or [],
        "notes": version.notes or "",
        "published_at": version.published_at.isoformat() if version.published_at else "",
        "meta": version.meta or {},
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _assert_version_revision(version: RecipeVersion, data: dict, *, field: str = "expectedRevision") -> None:
    expected = str(data.get(field) or "").strip()
    if expected and expected != version_revision(version):
        raise _fail(
            "O rascunho mudou desde que você abriu. Atualize e confira antes de salvar.",
            field=field,
            code="RECIPE_CHANGED",
        )


def _integer_setting(value: Any, *, field: str, minimum: int, maximum: int) -> int | None:
    if value in (None, ""):
        return None
    if isinstance(value, bool):
        raise _fail(f"{field} precisa ser um número inteiro.", field=field)
    try:
        parsed = Decimal(str(value).replace(",", "."))
    except (InvalidOperation, ValueError):
        raise _fail(f"{field} precisa ser um número inteiro.", field=field) from None
    if not parsed.is_finite() or parsed != parsed.to_integral_value() or not minimum <= parsed <= maximum:
        raise _fail(f"{field} precisa estar entre {minimum} e {maximum}.", field=field)
    return int(parsed)


def _decimal_setting(value: Any, *, field: str) -> str | None:
    if value in (None, ""):
        return None
    if isinstance(value, bool):
        raise _fail(f"{field} precisa ser um número maior que zero.", field=field)
    try:
        parsed = Decimal(str(value).replace(",", "."))
    except (InvalidOperation, ValueError):
        raise _fail(f"{field} precisa ser um número maior que zero.", field=field) from None
    if not parsed.is_finite() or parsed <= 0 or parsed > Decimal("999999999"):
        raise _fail(f"{field} precisa ser um número maior que zero.", field=field)
    return format(parsed.normalize(), "f")


def _boolean_setting(data: dict, field: str, *, default: bool) -> bool:
    value = data.get(field, default)
    if not isinstance(value, bool):
        raise _fail(f"{field} aceita apenas sim ou não.", field=field)
    return value


@transaction.atomic
def update_execution(entry: RecipeEntry, data: dict, *, actor: str) -> Recipe:
    """Edita apenas a operação da ficha; fórmula e BOM continuam vindo da versão."""
    if not isinstance(data, dict):
        raise _fail("O corpo precisa ser um objeto.")
    recipe = Recipe.objects.select_for_update().filter(ref=entry.ref, is_active=True).first()
    if recipe is None:
        raise RecipeEntryNotFound("Publique uma versão antes de configurar a ficha de execução.")
    _assert_revision(recipe, data)
    recipe.meta = apply_execution_settings(dict(recipe.meta or {}), data, actor=actor)
    apply_production_mode(recipe, data)
    with translating_errors():
        recipe.full_clean()
        recipe.save()
    return recipe


def apply_production_mode(recipe: Recipe, data: dict) -> None:
    """``productionMode`` do corpo vira ``Recipe.production_mode`` (ADR-040).

    Faz parte da operação da ficha, no mesmo dialeto camelCase dela: "Em lote"
    é planejado e sai por ordem de produção; "Na hora" é puxado pela venda, vai
    à estação de preparo e a venda baixa os insumos. Ausente no corpo, fica.
    """
    if "productionMode" not in data:
        return
    mode = str(data.get("productionMode") or "").strip()
    if mode not in ProductionMode.values:
        raise _fail("Escolha Em lote ou Na hora.", field="productionMode")
    recipe.production_mode = mode


def apply_execution_settings(meta: dict, data: dict, *, actor: str) -> dict:
    """Aplica as chaves de operação presentes no corpo ao ``meta`` e o devolve.

    A mesma conta serve à ficha publicada pelo inventário (``update_execution``)
    e ao cadastro direto da ficha: um só lugar decide o que ``max_started_minutes``,
    ``capacity_per_day``, rastreio de lote, validade revisada e ciclo de produção
    escrevem — e o que apagam quando o corpo pede vazio.
    """
    if "maxStartedMinutes" in data:
        value = _integer_setting(data.get("maxStartedMinutes"), field="maxStartedMinutes", minimum=1, maximum=10080)
        if value is None:
            meta.pop("max_started_minutes", None)
        else:
            meta["max_started_minutes"] = value
    if "capacityPerDay" in data:
        value = _decimal_setting(data.get("capacityPerDay"), field="capacityPerDay")
        if value is None:
            meta.pop("capacity_per_day", None)
        else:
            meta["capacity_per_day"] = value
    if "requiresBatchTracking" in data:
        enabled = _boolean_setting(data, "requiresBatchTracking", default=False)
        if enabled:
            meta["requires_batch_tracking"] = True
        else:
            meta.pop("requires_batch_tracking", None)
    if "shelfLifeDays" in data:
        days = _integer_setting(data.get("shelfLifeDays"), field="shelfLifeDays", minimum=0, maximum=3650)
        if days is None:
            meta.pop("shelf_life_days", None)
        else:
            meta["shelf_life_days"] = days
    else:
        days = _integer_setting(meta.get("shelf_life_days"), field="shelfLifeDays", minimum=0, maximum=3650)

    if "shelfLifeReviewed" in data:
        reviewed = _boolean_setting(data, "shelfLifeReviewed", default=False)
        if reviewed:
            if days is None:
                raise _fail("Informe a validade antes de confirmar a revisão.", field="shelfLifeDays")
            already_reviewed = bool(
                _integer_setting(
                    meta.get("shelf_life_reviewed_days"),
                    field="shelfLifeDays",
                    minimum=0,
                    maximum=3650,
                ) == days
                and meta.get("shelf_life_reviewed_by")
                and meta.get("shelf_life_reviewed_at")
            )
            if not already_reviewed:
                meta.update({
                    "shelf_life_reviewed_days": days,
                    "shelf_life_reviewed_by": actor,
                    "shelf_life_reviewed_at": timezone.now().isoformat(),
                    "shelf_life_source": "manager_review",
                })
            meta.pop("shelf_life_review_required", None)
        else:
            for key in ("shelf_life_reviewed_days", "shelf_life_reviewed_by", "shelf_life_reviewed_at"):
                meta.pop(key, None)
    elif _integer_setting(
        meta.get("shelf_life_reviewed_days"),
        field="shelfLifeDays",
        minimum=0,
        maximum=3650,
    ) != days:
        for key in ("shelf_life_reviewed_days", "shelf_life_reviewed_by", "shelf_life_reviewed_at"):
            meta.pop(key, None)

    if "productionLifecycle" in data:
        from shopman.shop.production_lifecycle import production_lifecycle_choices

        lifecycle = str(data.get("productionLifecycle") or "").strip()
        choices = production_lifecycle_choices()
        allowed = {str(value) for value, _label in choices}
        if lifecycle and lifecycle not in allowed:
            raise _fail("Escolha um ciclo de produção disponível.", field="productionLifecycle")
        default = str(choices[0][0]) if choices else ""
        if lifecycle and lifecycle != default:
            meta["production_lifecycle"] = lifecycle
        else:
            meta.pop("production_lifecycle", None)

    return meta


@transaction.atomic
def duplicate_entry(entry: RecipeEntry, data: dict, *, actor: str) -> tuple[RecipeEntry, RecipeVersion]:
    """Cria outra receita com um rascunho copiado; nunca clona uma ficha ativa."""
    if not isinstance(data, dict):
        raise _fail("O corpo precisa ser um objeto.")
    entry = (
        RecipeEntry.objects.select_for_update(of=("self",))
        .select_related("current_version")
        .get(pk=entry.pk)
    )
    _assert_revision(entry, data)
    raw_number = data.get("fromVersion")
    if raw_number in (None, ""):
        source = entry.current_version or entry.versions.order_by("-number").first()
    else:
        number = _integer_setting(raw_number, field="fromVersion", minimum=1, maximum=999999)
        source = entry.versions.filter(number=number).first()
    if source is None:
        raise RecipeVersionNotFound(f"A receita '{entry.ref}' não tem versão para duplicar.")

    name = _text(data, "name")
    if not name:
        raise _fail("Informe o nome da cópia.", field="name")
    output_sku = _text(data, "outputSku").upper()
    if output_sku and output_sku.casefold() == entry.output_sku.casefold():
        raise _fail("A cópia precisa produzir outro SKU ou ficar sem SKU por enquanto.", field="outputSku")
    try:
        with transaction.atomic(), translating_errors():
            copied = craftsman.create_entry(
                ref=unique_ref(name, wanted=_text(data, "ref")),
                name=name,
                kind=entry.kind,
                output_sku=output_sku,
                notes=entry.notes or "",
            )
    except IntegrityError as exc:
        raise _fail("Já existe uma receita com essa referência. Tente novamente.", field="ref") from exc
    with translating_errors():
        version = craftsman.create_version(
            copied,
            formula=dict(source.formula or {}),
            yield_quantity=source.yield_quantity,
            yield_unit=source.yield_unit,
            origin=dict(source.origin or {}),
            source={"kind": "manual", "copied_from": source.version_ref},
            steps=list(source.steps or []),
            notes=source.notes or "",
            label=f"Cópia de {entry.name}",
            created_by=actor,
        )
    return copied, version


# ── Versão ───────────────────────────────────────────────────────────────────


def _version_fields_from(version: RecipeVersion) -> dict:
    return {
        "formula": dict(version.formula or {}),
        "yield_quantity": version.yield_quantity,
        "yield_unit": version.yield_unit,
        "steps": list(version.steps or []),
        "notes": version.notes or "",
        "label": "",
    }


@transaction.atomic
def create_version_from_payload(entry: RecipeEntry, data: dict, *, actor: str = "") -> RecipeVersion:
    """``POST recipes/<ref>/versions/``: um rascunho novo, do zero ou copiado de ``from_version``.

    Com ``from_version``, a versão de origem é a base e o corpo sobrescreve o
    que trouxer; sem a fórmula no corpo, a cópia é integral. Sem
    ``from_version``, fórmula, rendimento e unidade são obrigatórios.
    """
    if not isinstance(data, dict):
        raise _fail("A versão precisa ser um objeto.", field="version")
    entry = RecipeEntry.objects.select_for_update().get(pk=entry.pk)
    _assert_revision(entry, data)
    base: dict = {}
    source = _source(data.get("source"))
    from_version = data.get("from_version")
    if from_version not in (None, ""):
        if isinstance(from_version, bool) or not str(from_version).strip().isdigit():
            raise _fail("from_version precisa ser o número de uma versão.", field="from_version")
        origin_version = entry.versions.filter(number=int(from_version)).first()
        if origin_version is None:
            raise RecipeVersionNotFound(f"A receita '{entry.ref}' não tem a versão {from_version}.")
        base = _version_fields_from(origin_version)
        if source is None:
            source = {"kind": "manual", "copied_from": origin_version.version_ref}

    formula = _formula(data.get("formula"), required=not base)
    if formula is None:
        formula = base["formula"]
    yield_quantity = data.get("yield_quantity", base.get("yield_quantity"))
    if yield_quantity in (None, ""):
        raise _fail("Informe o rendimento da fórmula.", field="yield_quantity")
    yield_quantity = _yield_input(yield_quantity)
    yield_unit = str(data.get("yield_unit") or base.get("yield_unit") or "").strip()
    if not yield_unit:
        raise _fail("Informe a unidade do rendimento.", field="yield_unit")
    steps = _steps(data["steps"]) if "steps" in data and data["steps"] is not None else list(base.get("steps") or [])
    notes = _text(data, "notes") if "notes" in data else str(base.get("notes") or "")
    label = _text(data, "label") if "label" in data else ""

    with translating_errors():
        return craftsman.create_version(
            entry,
            formula=formula,
            yield_quantity=yield_quantity,
            yield_unit=yield_unit,
            origin=_origin(data.get("origin")),
            source=source,
            steps=steps,
            notes=notes,
            label=label,
            created_by=actor,
        )


@transaction.atomic
def update_draft_from_payload(version: RecipeVersion, data: dict) -> RecipeVersion:
    """``PATCH recipes/<ref>/versions/<n>/``: só os campos presentes no corpo."""
    if not isinstance(data, dict):
        raise _fail("O corpo precisa ser um objeto.")
    version = RecipeVersion.objects.select_for_update().select_related("entry").get(pk=version.pk)
    _assert_version_revision(version, data)
    changes: dict[str, Any] = {}
    if "formula" in data:
        changes["formula"] = _formula(data.get("formula"), required=True)
    if "yield_quantity" in data:
        if data.get("yield_quantity") in (None, ""):
            raise _fail("Informe o rendimento da fórmula.", field="yield_quantity")
        changes["yield_quantity"] = _yield_input(data.get("yield_quantity"))
    if "yield_unit" in data:
        unit = str(data.get("yield_unit") or "").strip()
        if not unit:
            raise _fail("Informe a unidade do rendimento.", field="yield_unit")
        changes["yield_unit"] = unit
    if "steps" in data:
        changes["steps"] = _steps(data.get("steps"))
    if "notes" in data:
        changes["notes"] = _text(data, "notes")
    if "label" in data:
        changes["label"] = _text(data, "label")
    unknown = sorted(set(data) - set(_VERSION_FIELDS) - {"expectedRevision"})
    if unknown and not changes:
        raise _fail(f"Nenhum campo do rascunho no corpo (recebido: {', '.join(unknown)}).")
    with translating_errors():
        return craftsman.update_draft(version, **changes)


@transaction.atomic
def publish(version: RecipeVersion, data: dict | None = None, *, actor: str = ""):
    """``POST .../publish/``: escreve a ficha de execução e vira a versão atual.

    Leva junto o perfil de cada insumo (``Material.metadata``: alérgenos, dieta,
    nutrição, densidade) para o ``RecipeItem.meta`` de linha nova. Sem isso uma
    receita nova publicada não teria de onde tirar o rótulo do PDP (ADR-008)
    nem a ponte volume/massa do leite ao publicar.

    O Core recria as linhas pela fórmula. O que é só da ficha, editado pela casa em
    :func:`update_sheet_from_payload`, volta em :func:`_keep_what_only_the_sheet_knows`.
    """
    data = data if isinstance(data, dict) else {}
    entry = RecipeEntry.objects.select_for_update().get(pk=version.entry_id)
    version = RecipeVersion.objects.select_for_update().get(pk=version.pk)
    _assert_version_revision(version, data)
    _assert_revision(entry, data, field="expectedEntryRevision")
    _assert_formula_has_ingredients(version)
    _assert_output_sku_publishable(entry, data)
    _assert_yield_in_product_unit(entry, version)
    sheet = Recipe.objects.select_for_update().filter(ref=entry.ref).first()
    old_lines = list(sheet.items.all()) if sheet else []
    known_notes = _formula_notes(entry.current_version)
    before = _sheet_reading(sheet) if _written_over_an_old_base(version, entry.current_version, sheet) else None
    with translating_errors():
        sheet = craftsman.publish_version(
            version, actor=actor, default_item_meta=material_profiles_for(version.formula or {}),
        )
        _keep_what_only_the_sheet_knows(sheet, old_lines, known_notes=known_notes, new_notes=_formula_notes(version))
        # A impressão digital conta o opcional: refeita com a ficha já inteira.
        published = RecipeVersion.objects.get(pk=version.pk)
        published.meta = {**published.meta, "execution_digest": craftsman.execution_digest(sheet)}
        published.save(update_fields=["meta"])
    if before is not None and data.get("replace_sheet") is not True:
        # A pergunta sai do que a publicação acabou de escrever; sem o sim, tudo se desfaz.
        changes = _sheet_changes(before, _sheet_reading(sheet), _ingredient_names(entry.current_version, version))
        if changes:
            raise _fail(
                "Esta versão não partiu da ficha que a produção usa hoje. Publicar muda a ficha em uso: "
                + "; ".join(changes) + ".",
                code="SHEET_WOULD_CHANGE",
            )
    return sheet


def _formula_notes(version: RecipeVersion | None) -> dict[str, str]:
    lines = ((version.formula or {}).get("ingredients") or []) if version is not None else []
    return {str(line.get("sku") or ""): line["note"].strip() for line in lines if str(line.get("note") or "").strip()}


def _keep_what_only_the_sheet_knows(sheet: Recipe, old_lines: list[RecipeItem], *, known_notes: dict, new_notes: dict) -> None:
    """Aproveitamento, nota e insumo opcional sobrevivem à publicação.

    A nota da fórmula nova vale. Sem ela, a nota da ficha fica, a não ser que a fórmula
    em uso a tivesse: aí alguém a apagou na tela. O opcional nunca entra na fórmula, e
    só sai pela tela da ficha, ou quando a fórmula passa a usar o insumo.
    """
    old = {line.input_sku: line for line in old_lines}
    lines = {line.input_sku: line for line in sheet.items.all()}
    for sku, line in lines.items():
        before = old.get(sku)
        kept = str((before.meta or {}).get("note") or "") if before and sku not in known_notes else ""
        note = new_notes.get(sku) or kept
        if note and (line.meta or {}).get("note") is None:
            line.meta = {**(line.meta or {}), "note": note}
        line.usable_factor = before.usable_factor if before else line.usable_factor
        line.full_clean()
        line.save(update_fields=["usable_factor", "meta"])
    for before in old_lines:
        if before.is_optional and before.input_sku not in lines:
            before.pk, before.recipe, before.sort_order = None, sheet, sheet.items.count()
            before._state.adding = True
            before.full_clean()
            before.save()


def sheet_notice(current: RecipeVersion | None, sheet: Recipe | None) -> str:
    """O aviso da tela quando a versão publicada não é, ou não prova ser, a ficha em uso."""
    if sheet is None or not sheet.is_active:
        return ""
    if current is None:
        return "A produção usa uma ficha, e esta receita não tem versão publicada que a mostre."
    if not craftsman.execution_in_sync(current, sheet):
        return f"A ficha que a produção usa foi alterada fora desta tela. A versão {current.number} não mostra a alteração."
    if not (current.meta or {}).get("execution_digest"):
        return f"Não há registro de que a versão {current.number} é igual à ficha que a produção usa."
    return ""


@transaction.atomic
def bring_sheet_in_use(entry: RecipeEntry, *, actor: str) -> None:
    """A saída do aviso: a ficha em uso vira a versão publicada. A ficha não muda."""
    sheet = Recipe.objects.filter(ref=entry.ref, is_active=True).first()
    if sheet is None:
        raise _fail("Esta receita não tem ficha em uso na produção.", code="SHEET_NOT_IN_USE")
    version_from_sheet(sheet, reason=f"Trazida da ficha em uso na produção por {actor}.")
    if sheet_notice(RecipeEntry.objects.get(pk=entry.pk).current_version, sheet):
        raise _fail("A ficha em uso não diz em que unidade rende. Informe a unidade na ficha, no Admin.", code="SHEET_WITHOUT_UNIT")


def _written_over_an_old_base(version: RecipeVersion, current: RecipeVersion | None, sheet: Recipe | None) -> bool:
    """Esta versão deixou de partir da ficha em uso, ou nunca partiu?"""
    if sheet is None or not sheet.is_active:
        return False
    return bool(sheet_notice(current, sheet)) or (version.source or {}).get("copied_from") != current.version_ref


def _sheet_reading(sheet: Recipe) -> dict[str, Any]:
    """Os campos da impressão digital (``execution_digest``): o que manda na produção."""
    items = sheet.items.order_by("sort_order", "input_sku")
    return {
        "output_sku": sheet.output_sku,
        "yield": (sheet.batch_size, product_yield_unit(sheet.output_sku) or str((sheet.meta or {}).get("output_unit") or "")),
        "steps": list(sheet.steps or []),
        "items": {item.input_sku: (item.quantity, item.unit) for item in items},
        "optional": {item.input_sku for item in items if item.is_optional},
    }


def _sheet_changes(before: dict, after: dict, names: dict[str, str]) -> list[str]:
    changes = []
    if before["output_sku"] != after["output_sku"]:
        changes.append(f"a ficha deixa de produzir {before['output_sku']} e passa a produzir {after['output_sku']}")
    if not _same_amount(before["yield"], after["yield"]):
        changes.append(f"o rendimento passa de {_amount(before['yield'])} para {_amount(after['yield'])}")
    old, new = before["items"], after["items"]
    for sku in [*old, *(sku for sku in new if sku not in old)]:
        name = names.get(sku, sku)
        if sku not in new:
            changes.append(f"{name} sai ({_amount(old[sku])})")
        elif sku not in old:
            changes.append(f"{name} entra ({_amount(new[sku])})")
        elif not _same_amount(old[sku], new[sku]):
            changes.append(f"{name} passa de {_amount(old[sku])} para {_amount(new[sku])}")
        if sku in old and sku in new and (sku in before["optional"]) != (sku in after["optional"]):
            changes.append(f"{name} {'passa a ser' if sku in after['optional'] else 'deixa de ser'} opcional")
    if before["steps"] != after["steps"]:
        changes.append("o modo de preparo muda")
    return changes


def _same_amount(old: tuple[Decimal, str], new: tuple[Decimal, str]) -> bool:
    if not units.same_dimension(old[1], new[1]):
        return old == new
    return units.convert(new[0], new[1], old[1]).quantize(Decimal("0.001")) == old[0].quantize(Decimal("0.001"))


def _amount(amount: tuple[Decimal, str]) -> str:
    quantity, unit = amount
    return f"{quantity.normalize():f} {unit}".replace(".", ",").strip()


def _ingredient_names(*versions: RecipeVersion | None) -> dict[str, str]:
    lines = [line for version in versions if version for line in (version.formula or {}).get("ingredients") or []]
    return {str(line.get("sku") or ""): str(line["name"]) for line in lines if line.get("name")}


@transaction.atomic
def version_from_sheet(sheet: Recipe, *, reason: str) -> RecipeVersion | None:
    """A ficha mudou fora da tela (migração, comando): a versão publicada passa a ser ela.

    Lê a ficha em uso e não a escreve. A versão anterior fica no histórico, e rascunho
    de gente não se toca. ``None`` quando não há o que fazer: a versão já é a ficha, com
    a impressão digital que prova isso, ou a ficha não declara a unidade da saída.
    """
    sheet = Recipe.objects.get(pk=sheet.pk)
    entry = RecipeEntry.objects.select_for_update().filter(ref=sheet.ref).first()
    current = entry.current_version if entry is not None else None
    identity = {"name": sheet.name, "output_sku": sheet.output_sku}
    before = {}
    # Rascunho de gente aberto: o nome e o SKU da entrada esperam quem o abriu.
    if entry is not None and not entry.versions.filter(status=RecipeVersion.Status.DRAFT).exists():
        before = {field: getattr(entry, field) for field, value in identity.items() if getattr(entry, field) != value}
    in_sync = current is not None and (current.meta or {}).get("execution_digest") and craftsman.execution_in_sync(current, sheet)
    if in_sync and not before:
        return None

    # O Core lê a ficha inteira só na primeira vez de cada ``ref``. Quem já tem entrada é
    # lido com um ``ref`` provisório, e a versão lida muda para a entrada de verdade.
    reading = copy.copy(sheet)
    if entry is not None:
        reading.ref = f"{sheet.ref[:40]}--em-uso"
    read = craftsman.bootstrap_entry_from_recipe(reading)
    if read is None:
        return None
    version = read.current_version
    optional = ", ".join(f"{item.input_sku} {item.quantity.normalize():f} {item.unit}" for item in sheet.items.filter(is_optional=True))
    version.label = SHEET_VERSION_LABEL
    version.notes = f"{reason}\n\nOpcional na ficha, fora da fórmula: {optional}." if optional else reason
    version.source = {"kind": "ficha", "recipe_ref": sheet.ref}
    if entry is None:
        version.save(update_fields=["label", "notes", "source"])
    else:
        if before:
            version.notes += "\n\nAntes na tela: " + ", ".join(value or "sem SKU" for value in before.values()) + "."
        entry.versions.filter(status=RecipeVersion.Status.PUBLISHED).update(status=RecipeVersion.Status.SUPERSEDED)
        version.entry = entry
        version.number = max(entry.versions.values_list("number", flat=True), default=0) + 1
        version.save()
        read.delete()
        entry.current_version = version
        for field in before:
            setattr(entry, field, identity[field])
        entry.save(update_fields=["current_version", "updated_at", *before])
    if (sheet.meta or {}).get("version_ref"):
        # Só o carimbo, e sem ``save``: o sinal da ficha refaria alérgeno e nutrição.
        Recipe.objects.filter(pk=sheet.pk).update(meta={**sheet.meta, "version_ref": version.version_ref})
    return version


def _assert_formula_has_ingredients(version: RecipeVersion) -> None:
    """Fórmula sem ingrediente não vira ficha de produção (beta 05/11/2026, PROD-02)."""
    if not (version.formula or {}).get("ingredients"):
        raise _fail("Adicione ao menos um ingrediente antes de publicar.", field="formula", code="FORMULA_EMPTY")


def output_sku_is_known(sku: str) -> bool:
    """O SKU já existe em algum cadastro da casa: venda, compra ou outra ficha (de saída ou de insumo).

    O pré-preparo (``MASSA-TRADICAO``) não tem cadastro de venda nem de compra:
    ele existe porque uma ficha o produz ou o consome.
    """
    from shopman.buyman.models import Material
    from shopman.offerman.models import Product

    sku = str(sku or "").strip()
    if not sku:
        return False
    return (
        Product.objects.filter(sku__iexact=sku).exists()
        or Material.objects.filter(sku__iexact=sku).exists()
        or Recipe.objects.filter(output_sku__iexact=sku).exists()
        or RecipeItem.objects.filter(input_sku__iexact=sku).exists()
    )


def canonical_output_sku(value: Any) -> str:
    """O SKU de saída como a casa o escreve: o do cadastro que já existe, ou em maiúsculas.

    ``xyz-nao-existe`` e ``XYZ-NAO-EXISTE`` são o mesmo SKU para quem digita; para a
    ficha eram dois, e a troca da ficha em uso passava sem ninguém ver (PROD-01).
    """
    from shopman.buyman.models import Material
    from shopman.offerman.models import Product

    sku = str(value or "").strip()
    if not sku:
        return ""
    for model, column in ((Product, "sku"), (Material, "sku"), (Recipe, "output_sku")):
        known = model.objects.filter(**{f"{column}__iexact": sku}).values_list(column, flat=True).first()
        if known:
            return known
    return sku.upper()


def _assert_output_sku_publishable(entry: RecipeEntry, data: dict) -> None:
    """Publicar não troca a ficha em uso nem cria SKU novo sem a pessoa dizer que é isso (PROD-01/02).

    Duas perguntas, cada uma com a sua confirmação no corpo:

    - ``replace_active``: o SKU já tem OUTRA ficha em uso na produção. Publicar esta
      tira aquela de uso (``_write_recipe`` do Craftsman desativa as outras do SKU).
    - ``new_output_sku``: o SKU não existe em cadastro nenhum da casa. Publicar
      assim cria um item que só a produção conhece (o pré-preparo novo é o caso
      legítimo; o SKU digitado errado é o outro).
    """
    sku = str(entry.output_sku or "").strip()
    if not sku:
        return  # o Craftsman recusa com ENTRY_WITHOUT_SKU
    in_use = (
        Recipe.objects.filter(output_sku__iexact=sku, is_active=True).exclude(ref=entry.ref).order_by("pk").first()
    )
    if in_use is not None:
        if data.get("replace_active") is not True:
            raise _fail(
                f"O SKU {sku} já tem a ficha {in_use.name} em uso na produção. "
                "Publicar esta receita tira aquela ficha de uso.",
                field="output_sku",
                code="SKU_ALREADY_IN_USE",
            )
        return
    if data.get("new_output_sku") is not True and not output_sku_is_known(sku):
        raise _fail(
            f"O SKU {sku} não existe no Catálogo, no Compras nem em outra receita. "
            "Publicar assim cria um item que só a produção conhece.",
            field="output_sku",
            code="OUTPUT_SKU_UNKNOWN",
        )


def product_yield_unit(sku: str) -> str:
    """A unidade em que a ficha do produto tem de render: a da venda. Vazio para massa e pré-preparo.

    A produção soma ao estoque o que a ficha rende. Rendimento de "280 g" num pão
    vendido por peça faz a ordem de 10 pães pedir 10 g de massa.
    """
    from shopman.offerman.models import Product

    from shopman.shop.services.sku_namespace import units_agree

    sku = str(sku or "").strip()
    unit = Product.objects.filter(sku__iexact=sku).values_list("unit", flat=True).first() if sku else None
    return next((choice for choice in RecipeVersion.YieldUnit.values if unit and units_agree(choice, unit)), unit or "")


def yield_unit_ask(unit: str) -> str:
    """O que a tela pede quando o rendimento não está na unidade em que o produto se vende."""
    asks = {
        "": "",
        "un": "Este produto é vendido por peça. Diga quantas peças a receita rende.",
        "kg": "Este produto é vendido por quilo. Diga quantos quilos a receita rende.",
    }
    if unit and unit not in RecipeVersion.YieldUnit.values:
        return f"Este produto está cadastrado em {unit}, e receita nenhuma rende nessa unidade. Corrija a unidade dele no Catálogo."
    return asks.get(unit, f"Este produto é vendido em {unit}. Diga o rendimento em {unit}.")


def _assert_yield_in_product_unit(entry: RecipeEntry, version: RecipeVersion) -> None:
    """Rascunho pode estar em outra unidade; a ficha que a produção usa, não."""
    unit = product_yield_unit(entry.output_sku)
    if unit and unit != version.yield_unit:
        raise _fail(yield_unit_ask(unit), field="yield_unit", code="YIELD_UNIT_MISMATCH")


#: O que do cadastro do insumo viaja para a linha da ficha ao publicar.
_MATERIAL_PROFILE_KEYS = ("allergens", "diet", "nutrition", "density_g_per_ml")


def material_profiles_for(formula: dict) -> dict[str, dict]:
    """``sku`` → perfil do insumo (só as chaves que a ficha lê), para os SKUs da fórmula.

    O ``label`` é o nome que o cliente lê no texto de ingredientes: o que o cadastro declara
    ou, sem ele, o nome do insumo. Linha nova sem rótulo publicaria o código do insumo.
    """
    from shopman.buyman.models import Material

    skus = {
        str(line.get("sku") or "").strip()
        for line in list(formula.get("ingredients") or [])
        if str(line.get("sku") or "").strip()
    }
    if not skus:
        return {}
    profiles: dict[str, dict] = {}
    for material in Material.objects.filter(sku__in=skus):
        metadata = material.metadata or {}
        profile = {key: metadata[key] for key in _MATERIAL_PROFILE_KEYS if key in metadata}
        profiles[material.sku] = {**profile, "label": metadata.get("label") or material.name}
    return profiles


# ── Lente e padronização ─────────────────────────────────────────────────────


def standardize_formula(formula: Any, basis_g: Any = 1000) -> dict:
    """A fórmula reescrita para a âncora somar ``basis_g`` (padrão da casa: 1000 g)."""
    formula = _formula(formula, required=True)
    with translating_errors():
        craftsman.validate_formula(formula)
        return craftsman.standardize(formula, basis_g if basis_g not in (None, "") else 1000)


# ── Captura ──────────────────────────────────────────────────────────────────


def capture(text: str = "", image: dict | None = None, language_hint: str = "") -> CapturedRecipe:
    """Lê uma anotação (``text``) ou uma foto (``image = {data_base64, media_type}``)."""
    image = image if isinstance(image, dict) else {}
    return read_recipe(
        text=text or "",
        image_base64=str(image.get("data_base64") or ""),
        image_media_type=str(image.get("media_type") or ""),
        language_hint=language_hint or "",
    )


# ── Localização (404 por tipo) ───────────────────────────────────────────────


def get_entry(ref: str) -> RecipeEntry:
    """A entry pelo ``ref``. ``RecipeEntryNotFound`` quando não existe (404 na porta)."""
    entry = RecipeEntry.objects.filter(ref=ref).select_related("current_version").first()
    if entry is None:
        raise RecipeEntryNotFound(f"Receita '{ref}' não existe no inventário.")
    return entry


def get_version(entry: RecipeEntry, number: int) -> RecipeVersion:
    """A versão ``number`` da entry. ``RecipeVersionNotFound`` quando não existe (404 na porta)."""
    version = entry.versions.filter(number=number).first()
    if version is None:
        raise RecipeVersionNotFound(f"A receita '{entry.ref}' não tem a versão {number}.")
    return version


# ── Ficha de execução (craftsman.Recipe + RecipeItem) ────────────
#
# O Admin sempre permitiu criar e editar a ficha à mão; estas funções levam o
# MESMO gesto para a Produção. A paridade com o Admin vem de passar pelo caminho
# canônico do modelo: Recipe.full_clean/save (ficha ativa única por SKU, SKU de
# saída válido, batch_size positivo, etapas normalizadas) e RecipeItem.full_clean
# (unidade do cadastro, quantidade > 0, aproveitamento em (0, 1]). Uma diferença
# DELIBERADA: o invariante de massa é revalidado DEPOIS dos itens gravados,
# enquanto o Admin só o vê na próxima gravação da ficha. Ficha errada desconta
# estoque errado; aqui se recusa na hora.


def unique_sheet_ref(name: str, *, wanted: str = "") -> str:
    """slugify do nome (ou do ref pedido) com sufixo numérico quando já existe."""
    base = slugify(wanted or name)[:_MAX_REF_LENGTH].strip("-")
    if not base:
        raise _fail("Não foi possível gerar um identificador a partir do nome.", field="ref" if wanted else "name")
    candidate = base
    suffix = 2
    while Recipe.objects.filter(ref=candidate).exists():
        tail = f"-{suffix}"
        candidate = f"{base[: _MAX_REF_LENGTH - len(tail)]}{tail}"
        suffix += 1
    return candidate


def get_sheet(ref: str) -> Recipe:
    """A ficha pelo ref. RecipeSheetNotFound quando não existe (404 na porta)."""
    recipe = Recipe.objects.filter(ref=ref).first()
    if recipe is None:
        raise RecipeSheetNotFound(f"Ficha '{ref}' não existe no cadastro.")
    return recipe


def recipe_revision(recipe: Recipe) -> str:
    """Impressão digital da ficha inteira, itens incluídos.

    Recipe.updated_at não muda quando um RecipeItem é gravado, então ele
    sozinho não serve de base para a trava de concorrência: a revisão soma os
    itens, que é onde mora o risco de duas telas se sobrescreverem.
    """
    payload = {
        "name": recipe.name,
        "output_sku": recipe.output_sku,
        "batch_size": str(recipe.batch_size),
        "is_active": bool(recipe.is_active),
        "production_mode": str(recipe.production_mode),
        "steps": recipe.steps or [],
        "meta": recipe.meta or {},
        "items": [
            [
                item.input_sku,
                str(item.quantity),
                item.unit,
                str(item.usable_factor),
                item.sort_order,
                bool(item.is_optional),
                item.meta or {},
            ]
            for item in recipe.items.order_by("sort_order", "input_sku")
        ],
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _assert_sheet_revision(recipe: Recipe, data: dict, *, field: str = "expectedRevision") -> None:
    expected = str(data.get(field) or "").strip()
    if expected and expected != recipe_revision(recipe):
        raise _fail(
            "A ficha mudou desde que você abriu. Atualize e confira antes de salvar.",
            field=field,
            code="RECIPE_CHANGED",
        )


def _positive_decimal(value: Any, *, field: str, label: str) -> Decimal:
    if value in (None, "") or isinstance(value, bool):
        raise _fail(f"{label} precisa ser maior que zero.", field=field)
    try:
        parsed = Decimal(str(value).replace(",", "."))
    except (InvalidOperation, ValueError):
        raise _fail(f"{label} precisa ser um número.", field=field) from None
    if not parsed.is_finite() or parsed <= 0 or parsed > Decimal("999999999"):
        raise _fail(f"{label} precisa ser maior que zero.", field=field)
    return parsed.quantize(Decimal("0.001"))


def _usable_factor(value: Any, *, field: str) -> Decimal:
    if value in (None, ""):
        return Decimal("1")
    if isinstance(value, bool):
        raise _fail("O aproveitamento precisa ser um número entre 0 e 1.", field=field)
    try:
        parsed = Decimal(str(value).replace(",", "."))
    except (InvalidOperation, ValueError):
        raise _fail("O aproveitamento precisa ser um número entre 0 e 1.", field=field) from None
    if not parsed.is_finite() or parsed <= 0 or parsed > 1:
        raise _fail("O aproveitamento precisa estar entre 0 e 1.", field=field)
    return parsed.quantize(Decimal("0.0001"))


def _sheet_batch_size(value: Any) -> Decimal:
    return _positive_decimal(value, field="batch_size", label="O rendimento base")


def _sheet_is_active(value: Any, *, default: bool) -> bool:
    if value is None:
        return default
    if not isinstance(value, bool):
        raise _fail("Ativa aceita apenas sim ou não.", field="is_active")
    return value


def _item_lines(data: dict) -> list[dict]:
    """Lê, valida e normaliza a lista de ingredientes do corpo (vazia é permitida)."""
    from shopman.craftsman.models import RecipeItem, normalize_recipe_item_unit

    raw = data.get("items")
    if raw is None:
        raise _fail("A ficha precisa da lista de ingredientes.", field="items")
    if not isinstance(raw, list):
        raise _fail("Os ingredientes precisam ser uma lista.", field="items")
    lines: list[dict] = []
    seen: set[str] = set()
    for index, entry in enumerate(raw):
        field = f"items[{index}]"
        if not isinstance(entry, dict):
            raise _fail("Cada ingrediente precisa ser um objeto.", field=field)
        sku = _text(entry, "input_sku")
        if not sku:
            raise _fail("Informe o insumo da linha.", field=f"{field}.input_sku")
        if sku in seen:
            raise _fail(f"O insumo {sku} aparece mais de uma vez na ficha.", field=f"{field}.input_sku")
        seen.add(sku)
        unit = normalize_recipe_item_unit(str(entry.get("unit") or ""))
        if unit not in RecipeItem.Unit.values:
            raise _fail("Unidade inválida para cálculo da ficha técnica.", field=f"{field}.unit")
        sort_order = entry.get("sort_order")
        if sort_order in (None, ""):
            sort_order = index
        elif isinstance(sort_order, bool) or not str(sort_order).strip().isdigit():
            raise _fail("A ordem precisa ser um número inteiro.", field=f"{field}.sort_order")
        else:
            sort_order = int(sort_order)
        is_optional = entry.get("is_optional", False)
        if not isinstance(is_optional, bool):
            raise _fail("Opcional aceita apenas sim ou não.", field=f"{field}.is_optional")
        lines.append({
            "input_sku": sku,
            "quantity": _positive_decimal(entry.get("quantity"), field=f"{field}.quantity", label="A quantidade"),
            "unit": unit,
            "usable_factor": _usable_factor(entry.get("usable_factor"), field=f"{field}.usable_factor"),
            "sort_order": sort_order,
            "is_optional": is_optional,
            "note": _text(entry, "note"),
        })
    return lines


def _sync_sheet_items(recipe: Recipe, lines: list[dict]) -> None:
    """Substitui os itens da ficha pelos do corpo, preservando o meta que a tela não edita."""
    from shopman.craftsman.models import RecipeItem

    existing = {item.input_sku: item for item in recipe.items.all()}
    keep = [line["input_sku"] for line in lines]
    recipe.items.exclude(input_sku__in=keep).delete()
    for index, line in enumerate(lines):
        item = existing.get(line["input_sku"])
        meta = dict(item.meta or {}) if item is not None else {}
        if line["note"]:
            meta["note"] = line["note"]
        else:
            meta.pop("note", None)
        if item is None:
            item = RecipeItem(recipe=recipe, input_sku=line["input_sku"])
        item.quantity = line["quantity"]
        item.unit = line["unit"]
        item.usable_factor = line["usable_factor"]
        item.sort_order = line["sort_order"]
        item.is_optional = line["is_optional"]
        item.meta = meta
        try:
            item.full_clean()
        except ValidationError as exc:
            attribute, message = _first_validation_message(exc)
            suffix = f".{attribute}" if attribute else ""
            raise _fail(message, field=f"items[{index}]{suffix}") from exc
        item.save()


@transaction.atomic
def create_sheet_from_payload(data: dict, *, actor: str = "") -> Recipe:
    """POST sheets/: cria a ficha de execução do zero, com os itens numa transação."""
    if not isinstance(data, dict):
        raise _fail("O corpo precisa ser um objeto.")
    name = _text(data, "name")
    if not name:
        raise _fail("Informe o nome da ficha.", field="name")
    output_sku = _text(data, "output_sku").upper()
    if not output_sku:
        raise _fail("Informe o SKU de saída.", field="output_sku")
    lines = _item_lines(data)
    recipe = Recipe(
        ref=unique_sheet_ref(name, wanted=_text(data, "ref")),
        name=name,
        output_sku=output_sku,
        batch_size=_sheet_batch_size(data.get("batch_size")),
        steps=_steps(data.get("steps")),
        is_active=_sheet_is_active(data.get("is_active"), default=True),
        meta=apply_execution_settings({}, data, actor=actor),
    )
    apply_production_mode(recipe, data)
    try:
        with translating_errors():
            recipe.full_clean()
            recipe.save()
            _sync_sheet_items(recipe, lines)
            # O invariante de massa só enxerga os itens com a ficha já gravada.
            recipe.full_clean()
    except IntegrityError as exc:
        raise _fail("Já existe uma ficha com essa referência. Tente novamente.", field="ref") from exc
    return recipe


@transaction.atomic
def update_sheet_from_payload(sheet: Recipe, data: dict, *, actor: str = "") -> Recipe:
    """PATCH sheets/<ref>/: edita a identidade, os itens e a operação da ficha."""
    if not isinstance(data, dict):
        raise _fail("O corpo precisa ser um objeto.")
    recipe = Recipe.objects.select_for_update().get(pk=sheet.pk)
    _assert_sheet_revision(recipe, data)
    if "name" in data:
        name = _text(data, "name")
        if not name:
            raise _fail("Informe o nome da ficha.", field="name")
        recipe.name = name
    if "output_sku" in data:
        output_sku = _text(data, "output_sku").upper()
        if not output_sku:
            raise _fail("Informe o SKU de saída.", field="output_sku")
        recipe.output_sku = output_sku
    if "batch_size" in data:
        recipe.batch_size = _sheet_batch_size(data.get("batch_size"))
    if "steps" in data:
        recipe.steps = _steps(data.get("steps"))
    if "is_active" in data:
        recipe.is_active = _sheet_is_active(data.get("is_active"), default=recipe.is_active)
    recipe.meta = apply_execution_settings(dict(recipe.meta or {}), data, actor=actor)
    apply_production_mode(recipe, data)
    lines = _item_lines(data) if "items" in data else None
    try:
        with translating_errors():
            recipe.full_clean()
            recipe.save()
            if lines is not None:
                _sync_sheet_items(recipe, lines)
            # Revalida com os itens novos: a gravação do pai valida os antigos.
            recipe.full_clean()
    except IntegrityError as exc:
        raise _fail("Já existe uma ficha ativa para este SKU. Inative a ficha anterior.", field="output_sku") from exc
    return recipe


@transaction.atomic
def duplicate_sheet(sheet: Recipe, data: dict, *, actor: str = "") -> Recipe:
    """POST sheets/<ref>/duplicate/: copia a ficha INTEIRA (itens e meta) como inativa.

    Nasce inativa de propósito: é uma cópia em revisão, e o SKU de saída costuma
    ser o mesmo, que a ficha ativa única proíbe enquanto ficha ativa. A revisão de
    validade não viaja (o carimbo de quem revisou é da ficha original), então a
    cópia pede nova confirmação.
    """
    if not isinstance(data, dict):
        raise _fail("O corpo precisa ser um objeto.")
    source = Recipe.objects.prefetch_related("items").get(pk=sheet.pk)
    _assert_sheet_revision(source, data)
    name = _text(data, "name")
    if not name:
        raise _fail("Informe o nome da cópia.", field="name")
    output_sku = _text(data, "output_sku").upper() or source.output_sku
    meta = dict(source.meta or {})
    for key in ("shelf_life_reviewed_by", "shelf_life_reviewed_at"):
        meta.pop(key, None)
    meta = apply_execution_settings(meta, data, actor=actor)
    copy = Recipe(
        ref=unique_sheet_ref(name, wanted=_text(data, "ref")),
        name=name,
        output_sku=output_sku,
        batch_size=source.batch_size,
        steps=list(source.steps or []),
        is_active=_sheet_is_active(data.get("is_active"), default=False),
        production_mode=source.production_mode,
        meta=meta,
    )
    apply_production_mode(copy, data)
    source_items = list(source.items.order_by("sort_order", "input_sku"))
    try:
        with translating_errors():
            copy.full_clean()
            copy.save()
            for index, item in enumerate(source_items):
                clone = RecipeItem(
                    recipe=copy,
                    input_sku=item.input_sku,
                    quantity=item.quantity,
                    unit=item.unit,
                    usable_factor=item.usable_factor,
                    sort_order=index,
                    is_optional=item.is_optional,
                    meta=dict(item.meta or {}),
                )
                clone.full_clean()
                clone.save()
            copy.full_clean()
    except IntegrityError as exc:
        raise _fail("Já existe uma ficha com essa referência. Tente novamente.", field="ref") from exc
    return copy
