"""Campo "Pode conter" na ficha do produto, ao lado de Alérgenos (DEV-2026-1635).

O que o produto CONTÉM é o atributo ``alergenos``, que o form do Core já edita. O que ele PODE conter pelo contato na
produção (a fôrma untada com óleo de soja) mora em ``Product.metadata["allergens_may_contain"]``; a régua e a gravação
são de :mod:`shopman.shop.services.attributes`. A base é o Admin que o Core registrou, lida do site no ``ready()`` do
backstage (mesmo padrão de ``scale_code``).
"""

from __future__ import annotations

from django import forms
from django.contrib import admin
from unfold.widgets import UnfoldAdminTextInputWidget

from shopman.shop.services import attributes

FIELD = "may_contain_text"


def build_may_contain_form(base_form_cls):
    class ProductMayContainAdminForm(base_form_cls):
        may_contain_text = forms.CharField(
            label="Pode conter",
            required=False,
            widget=UnfoldAdminTextInputWidget,
            help_text=(
                "Alérgeno que não é ingrediente, mas com que o produto pode ter contato na produção. Separe por "
                "vírgula. Ex.: soja. A loja mostra à parte e tira o produto do filtro de quem evita."
            ),
        )

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.fields[FIELD].initial = ", ".join(attributes.may_contain(self.instance))

        def clean(self):
            cleaned = super().clean()
            if FIELD not in cleaned:
                return cleaned
            values = [value.strip() for value in cleaned[FIELD].split(",") if value.strip()]
            self.instance.metadata = cleaned.get("metadata") or {}
            try:
                attributes.set_may_contain(self.instance, values, save=False)
            except attributes.AttributeError_ as exc:
                self.add_error(FIELD, str(exc))
            cleaned["metadata"] = self.instance.metadata
            return cleaned

    return ProductMayContainAdminForm


def build_may_contain_product_admin(base_admin_cls):
    may_contain_form = build_may_contain_form(getattr(base_admin_cls, "form", None) or forms.ModelForm)

    class ProductMayContainAdmin(base_admin_cls):
        form = may_contain_form

        def get_fieldsets(self, request, obj=None):
            fieldsets = []
            for name, opts in super().get_fieldsets(request, obj):
                fields = list(opts.get("fields") or ())
                if "allergens_text" in fields:
                    fields.insert(fields.index("allergens_text") + 1, FIELD)
                    opts = {**opts, "fields": tuple(fields)}
                fieldsets.append((name, opts))
            return fieldsets

    ProductMayContainAdmin.__name__ = base_admin_cls.__name__
    ProductMayContainAdmin.__qualname__ = base_admin_cls.__qualname__
    ProductMayContainAdmin._may_contain_field = True
    return ProductMayContainAdmin


def install_may_contain_admin() -> None:
    """Compõe o "Pode conter" sobre o Admin de Produto registrado. Idempotente."""
    from shopman.offerman.models import Product

    current = admin.site._registry.get(Product)
    if current is None or getattr(current, "_may_contain_field", False):
        return
    admin.site.unregister(Product)
    admin.site.register(Product, build_may_contain_product_admin(type(current)))
