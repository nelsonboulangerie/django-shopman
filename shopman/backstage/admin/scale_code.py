"""Campo "Código na balança" na ficha do produto vendido por peso (#5251).

A balança etiquetadora tem cadastro próprio: imprime o código do produto NELA, e o
PDV liga esse código ao SKU pela tabela ``Shop.defaults.pos.scale_label.codes``
(``weighed_sale.scale_label_format``). Esta tela é só a porta da tabela, no lugar em
que o gerente já cuida do produto: a aba Configuração, ao lado da unidade (kg). A
régua (código que cabe na etiqueta, produto vendido por peso, código de um produto
só) e a gravação, com o motivo no histórico da loja, são de
:mod:`shopman.shop.services.weighed_sale`.

Por que a ficha do produto e não a página PDV e alertas: o gerente tem
``change_product`` e só vê a página da loja, e o PDV, ao recusar uma etiqueta,
manda o gerente corrigir o código. O tamanho dos campos da etiqueta, que é do
equipamento, fica na página PDV e alertas.

A base é o Admin que o Core REGISTROU, lida do site no ``ready()`` do backstage
(mesmo padrão de ``product_options``).
"""

from __future__ import annotations

from django import forms
from django.contrib import admin, messages
from django.db import transaction
from unfold.widgets import UnfoldAdminTextInputWidget

from shopman.shop.services import weighed_sale

SCALE_CODE_FIELD = "scale_code"
SCALE_REASON_FIELD = "scale_code_reason"


def build_scale_code_form(base_form_cls):
    """``base_form_cls`` + o código na balança e o motivo da mudança."""

    class ProductScaleCodeAdminForm(base_form_cls):
        scale_code = forms.CharField(
            label="Código na balança",
            required=False,
            max_length=20,
            widget=UnfoldAdminTextInputWidget,
            help_text=(
                "O número deste produto no cadastro da balança etiquetadora, ex.: 12. Com ele, "
                "o PDV lê a etiqueta e lança a peça. Só para produto vendido por peso (unidade kg). "
                "Em branco: a etiqueta deste produto é recusada no PDV."
            ),
        )
        scale_code_reason = forms.CharField(
            label="Por que mudou o código na balança",
            required=False,
            max_length=100,
            widget=UnfoldAdminTextInputWidget,
            help_text="Obrigatório quando o código muda. Fica no histórico da loja, com quem mudou e quando.",
        )

        scale_code_changed = False
        scale_code_key = ""
        scale_previous_sku = ""
        scale_sku_renamed_reason = None

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            sku = getattr(self.instance, "sku", "") if getattr(self.instance, "pk", None) else ""
            if sku and SCALE_CODE_FIELD in self.fields:
                self.fields[SCALE_CODE_FIELD].initial = weighed_sale.scale_code_of(sku)

        def clean(self):
            cleaned = super().clean()
            if SCALE_CODE_FIELD not in self.fields:
                return cleaned
            # O ModelForm só copia os dados para a instância depois do clean: aqui o
            # ``instance.sku`` ainda é o SKU de antes, e uma troca de SKU leva o código junto.
            self.scale_previous_sku = (getattr(self.instance, "sku", "") or "") if self.instance.pk else ""
            sku = (cleaned.get("sku") or self.scale_previous_sku).strip()
            unit = cleaned.get("unit", getattr(self.instance, "unit", None))
            try:
                self.scale_code_key = weighed_sale.check_scale_code(
                    sku, cleaned.get(SCALE_CODE_FIELD), unit=unit, previous_sku=self.scale_previous_sku
                )
            except weighed_sale.ScaleCodeRefused as exc:
                self.add_error(SCALE_CODE_FIELD, str(exc))
                return cleaned
            previous = weighed_sale.scale_code_of(self.scale_previous_sku) if self.scale_previous_sku else ""
            code_changed = self.scale_code_key != previous
            # Trocar o SKU com o código ligado também muda a tabela (o código passa ao SKU novo).
            self.scale_code_changed = code_changed or bool(previous and sku != self.scale_previous_sku)
            if self.scale_sku_renamed_reason is None and not code_changed and self.scale_code_changed:
                self.scale_sku_renamed_reason = f"O SKU {self.scale_previous_sku} passou a ser {sku}."
            if code_changed and not (cleaned.get(SCALE_REASON_FIELD) or "").strip():
                self.add_error(
                    SCALE_REASON_FIELD,
                    "Diga por que o código na balança mudou: fica no histórico da loja.",
                )
            return cleaned

    return ProductScaleCodeAdminForm


def build_scale_code_product_admin(base_admin_cls):
    """``base_admin_cls`` + o código na balança ao lado da unidade."""
    base_form = getattr(base_admin_cls, "form", None) or forms.ModelForm
    scale_form = build_scale_code_form(base_form)

    class ProductScaleCodeAdmin(base_admin_cls):
        form = scale_form

        def get_fieldsets(self, request, obj=None):
            fieldsets = []
            placed = False
            for name, opts in super().get_fieldsets(request, obj):
                fields = list(opts.get("fields") or ())
                if not placed and "unit" in fields:
                    at = fields.index("unit") + 1
                    fields[at:at] = [(SCALE_CODE_FIELD, SCALE_REASON_FIELD)]
                    opts = {**opts, "fields": tuple(fields)}
                    placed = True
                fieldsets.append((name, opts))
            return fieldsets

        def save_model(self, request, obj, form, change):
            changed = getattr(form, "scale_code_changed", False)
            reason = (form.cleaned_data.get(SCALE_REASON_FIELD) or "").strip() or (
                getattr(form, "scale_sku_renamed_reason", None) or ""
            )
            if changed and not getattr(obj, "_change_reason", None):
                # O histórico do produto também diz o porquê da mudança.
                obj._change_reason = reason[:100]
            try:
                # Um savepoint só para o produto e a tabela: a recusa desfaz os dois e o
                # resto da requisição (mensagem, redirect) segue numa transação sã.
                with transaction.atomic():
                    super().save_model(request, obj, form, change)
                    if changed:
                        weighed_sale.link_scale_code(
                            obj.sku,
                            form.scale_code_key,
                            reason=reason,
                            previous_sku=getattr(form, "scale_previous_sku", ""),
                        )
            except weighed_sale.ScaleCodeRefused as exc:
                # A conferência do form já trava a loja até aqui; se ainda assim outro
                # gravou o código no meio, nada desta gravação fica e a tela diz o porquê.
                request._scale_code_refused = True
                messages.error(request, f"Nada foi salvo. {exc}")

        def save_related(self, request, form, formsets, change):
            if getattr(request, "_scale_code_refused", False):
                return  # o produto não foi gravado: as listas dele também não
            return super().save_related(request, form, formsets, change)

        def log_change(self, request, obj, message):
            if getattr(request, "_scale_code_refused", False):
                return None
            return super().log_change(request, obj, message)

        def log_addition(self, request, obj, message):
            if getattr(request, "_scale_code_refused", False):
                return None
            return super().log_addition(request, obj, message)

        def message_user(self, request, message, level=messages.INFO, *args, **kwargs):
            if getattr(request, "_scale_code_refused", False) and level == messages.SUCCESS:
                return  # a gravação foi desfeita: o "alterado com sucesso" mentiria
            return super().message_user(request, message, level, *args, **kwargs)

    ProductScaleCodeAdmin.__name__ = base_admin_cls.__name__
    ProductScaleCodeAdmin.__qualname__ = base_admin_cls.__qualname__
    ProductScaleCodeAdmin._scale_code_field = True
    return ProductScaleCodeAdmin


def install_scale_code_admin() -> None:
    """Compõe o código na balança sobre o Admin de Produto registrado. Idempotente."""
    from shopman.offerman.models import Product

    current = admin.site._registry.get(Product)
    if current is None or getattr(current, "_scale_code_field", False):
        return
    admin.site.unregister(Product)
    admin.site.register(Product, build_scale_code_product_admin(type(current)))
