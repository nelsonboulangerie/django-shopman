"""Salvar o produto no Admin não o marca como escrito à mão se ninguém mexeu no rótulo (DEV-2026-1707).

O form do Core marca ``nutrition_facts["auto_filled"] = False`` em todo salvamento que traga a tabela, e o Admin sempre a
traz. Com essa marca, a derivação da ficha (``shop/services/nutrition_from_recipe.py``) nunca mais escreve no produto:
marcar "Publicado" congelava a tabela e os ingredientes. Aqui a marca só cai quando a pessoa muda um número da tabela ou
o texto de ingredientes. A base é o Admin que o Core registrou, lida do site no ``ready()`` do backstage (mesmo padrão
de ``may_contain``).
"""

from __future__ import annotations

from dataclasses import fields as dataclass_fields

from django import forms
from django.contrib import admin
from shopman.offerman.nutrition import NutritionFacts

#: O que o cliente lê e a ficha escreve: os números da tabela e a lista de ingredientes.
LABEL_FIELDS = frozenset(f.name for f in dataclass_fields(NutritionFacts)) - {"auto_filled"} | {"ingredients_text"}


def build_recipe_nutrition_form(base_form_cls):
    class ProductRecipeNutritionAdminForm(base_form_cls):
        def clean(self):
            stored = dict(self.instance.nutrition_facts or {})
            cleaned = super().clean()
            if stored.get("auto_filled") and LABEL_FIELDS.isdisjoint(self.changed_data):
                cleaned["nutrition_facts"] = self.instance.nutrition_facts = stored
            return cleaned

    return ProductRecipeNutritionAdminForm


def install_recipe_nutrition_admin() -> None:
    """Compõe a regra sobre o Admin de Produto registrado. Idempotente."""
    from shopman.offerman.models import Product

    current = admin.site._registry.get(Product)
    if current is None or getattr(current, "_recipe_nutrition", False):
        return
    base = type(current)
    form = build_recipe_nutrition_form(getattr(base, "form", None) or forms.ModelForm)
    admin.site.unregister(Product)
    admin.site.register(Product, type(base.__name__, (base,), {"form": form, "_recipe_nutrition": True}))
