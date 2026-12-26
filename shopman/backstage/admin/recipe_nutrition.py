"""Salvar o produto no Admin só o desliga da ficha se a pessoa mexeu no rótulo, e há como religar (DEV-2026-1707).

O form do Core marca ``nutrition_facts["auto_filled"] = False`` sempre que a tabela vem preenchida, e o Admin sempre a manda.
Aqui vale uma regra só: nada mudou no rótulo, fica o que estava gravado; algo mudou e há ficha, o rótulo é da pessoa até ela
ligar "Acompanhar a ficha técnica". Compõe o Admin que o Core registrou, no ``ready()`` do backstage, como ``may_contain``.
"""

from __future__ import annotations

from django import forms
from django.contrib import admin
from shopman.craftsman.services.recipes import get_active_recipe_for_output_sku
from shopman.offerman.nutrition import NUTRIENT_FIELDS
from unfold.widgets import UnfoldBooleanSwitchWidget

from shopman.shop.services.nutrition_from_recipe import fill_nutrition_from_recipe
from shopman.shop.services.recipe_bom import expand_recipe_items, item_quantity_grams

FIELD = "follows_recipe"
#: O que o cliente lê e a ficha escreve: os números da tabela e a lista de ingredientes.
LABEL_FIELDS = frozenset({*NUTRIENT_FIELDS, "serving_size_g", "servings_per_container", "ingredients_text"})
NO_TABLE = "A ficha não tem tabela nutricional. Para acompanhar só os ingredientes, apague os números da tabela e salve com o botão ligado."


def _recipe_gives_table(product) -> bool:
    items = [] if product.is_bundle else expand_recipe_items(get_active_recipe_for_output_sku(product.sku))
    return any((item.meta or {}).get("nutrition") and item_quantity_grams(item) is not None for item in items)


def build_recipe_nutrition_form(base_form_cls):
    class ProductRecipeNutritionAdminForm(base_form_cls):
        follows_recipe = forms.BooleanField(
            label="Acompanhar a ficha técnica",
            required=False,
            widget=UnfoldBooleanSwitchWidget,
            help_text=(
                "Ligado, os ingredientes e a tabela nutricional mudam junto com a ficha. "
                "Se você mudar um deles aqui, desliga ao salvar. Ligar de novo refaz os dois pela ficha."
            ),
        )

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            facts = self.instance.nutrition_facts or {}
            self.fields[FIELD].initial = bool(facts.get("auto_filled", not facts))
            if not get_active_recipe_for_output_sku(self.instance.sku):
                del self.fields[FIELD]

        def clean(self):
            stored = dict(self.instance.nutrition_facts or {})
            cleaned = super().clean()
            if FIELD in self.changed_data and cleaned[FIELD]:
                if set(NUTRIENT_FIELDS) & set(cleaned["nutrition_facts"]) and not _recipe_gives_table(self.instance):
                    self.add_error(FIELD, NO_TABLE)
                    return cleaned
                facts = {"auto_filled": True}  # número da pessoa não vira número da ficha: `save_model` refaz a tabela
            elif LABEL_FIELDS.isdisjoint(self.changed_data) and FIELD not in self.changed_data:
                facts = stored
            elif FIELD in self.fields:
                facts = {**cleaned["nutrition_facts"], "auto_filled": False}
            else:
                return cleaned
            cleaned["nutrition_facts"] = self.instance.nutrition_facts = facts
            return cleaned

    return ProductRecipeNutritionAdminForm


def build_recipe_nutrition_product_admin(base_admin_cls):
    class ProductRecipeNutritionAdmin(base_admin_cls):
        form = build_recipe_nutrition_form(getattr(base_admin_cls, "form", None) or forms.ModelForm)
        _recipe_nutrition = True

        def get_fieldsets(self, request, obj=None):
            fieldsets = super().get_fieldsets(request, obj)
            if obj and get_active_recipe_for_output_sku(obj.sku):
                return [
                    (name, {**opts, "fields": (FIELD, *opts["fields"])} if "ingredients_text" in opts["fields"] else opts)
                    for name, opts in fieldsets
                ]
            return fieldsets

        def save_model(self, request, obj, form, change):
            super().save_model(request, obj, form, change)
            if FIELD in form.changed_data and form.cleaned_data[FIELD]:
                fill_nutrition_from_recipe(obj)

    ProductRecipeNutritionAdmin.__name__ = base_admin_cls.__name__
    return ProductRecipeNutritionAdmin


def install_recipe_nutrition_admin() -> None:
    """Compõe a regra sobre o Admin de Produto registrado. Idempotente."""
    from shopman.offerman.models import Product

    current = admin.site._registry.get(Product)
    if current is None or getattr(current, "_recipe_nutrition", False):
        return
    admin.site.unregister(Product)
    admin.site.register(Product, build_recipe_nutrition_product_admin(type(current)))
