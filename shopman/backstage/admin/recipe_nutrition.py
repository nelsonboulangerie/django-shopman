"""Salvar o produto no Admin só o desliga da ficha se a pessoa mexeu no rótulo (DEV-2026-1707).

O form do Core marca ``nutrition_facts["auto_filled"] = False`` quando a tabela vem preenchida, sem olhar se ela mudou, e o
Admin sempre a manda. Com essa marca, a derivação da ficha (``shop/services/nutrition_from_recipe.py``) nunca mais escreve no
produto: marcar "Publicado" congelava a tabela e os ingredientes. E, sem tabela preenchida, a marca não caía nem quando a pessoa
reescrevia os ingredientes ou apagava a tabela, e a próxima ficha salva desfazia o gesto. Aqui vale uma regra só: nada mudou no
rótulo, fica o que estava gravado; algo mudou e há ficha, o rótulo passa a ser da pessoa. A base é o Admin que o Core registrou,
lida do site no ``ready()`` do backstage (mesmo padrão de ``may_contain``).
"""

from __future__ import annotations

from dataclasses import fields as dataclass_fields

from django import forms
from django.contrib import admin
from shopman.craftsman.services.recipes import get_active_recipe_for_output_sku
from shopman.offerman.nutrition import NutritionFacts

#: O que o cliente lê e a ficha escreve: os números da tabela e a lista de ingredientes.
LABEL_FIELDS = frozenset(f.name for f in dataclass_fields(NutritionFacts)) - {"auto_filled"} | {"ingredients_text"}


def build_recipe_nutrition_form(base_form_cls):
    class ProductRecipeNutritionAdminForm(base_form_cls):
        def clean(self):
            stored = dict(self.instance.nutrition_facts or {})
            cleaned = super().clean()
            if LABEL_FIELDS.isdisjoint(self.changed_data):
                facts = stored
            elif get_active_recipe_for_output_sku(self.instance.sku):
                facts = {**cleaned["nutrition_facts"], "auto_filled": False}
            else:
                return cleaned
            cleaned["nutrition_facts"] = self.instance.nutrition_facts = facts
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
