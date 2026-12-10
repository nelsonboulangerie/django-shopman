"""Motivo obrigatório nas mudanças das regras que guardam história (K4).

O simple_history grava o quê, quem e quando; sem esta borda, o porquê fica vazio.
O campo nasce no formulário do Admin, não no modelo, porque `history_change_reason`
mora só na tabela histórica. Regra nova que ganhe `HistoricalRecords` entra aqui
com uma linha no Admin.
"""

from __future__ import annotations

from django import forms
from django.contrib.admin.utils import flatten_fieldsets
from simple_history.admin import SimpleHistoryAdmin
from unfold.widgets import UnfoldAdminTextareaWidget

REASON_FIELD = "history_change_reason"
REASON_LABEL = "motivo da alteração"
REASON_HELP = "Fica no histórico da regra, junto com quem alterou e quando."


class HistoryReasonAdminMixin(SimpleHistoryAdmin):
    """Pede o porquê e o entrega ao simple_history antes do save."""

    def _history_reason_field(self) -> forms.CharField:
        return forms.CharField(
            label=REASON_LABEL,
            required=True,
            max_length=100,
            help_text=REASON_HELP,
            widget=UnfoldAdminTextareaWidget(attrs={"rows": 2}),
        )

    def get_form(self, request, obj=None, change=False, **kwargs):
        if kwargs.get("fields") is None and "fields" not in kwargs:
            kwargs["fields"] = flatten_fieldsets(self.get_fieldsets(request, obj))
        if kwargs.get("fields") is not None:
            # O campo do motivo não é do modelo: entra no formulário depois que o
            # ModelForm é montado, nunca na lista que o Django valida contra ele.
            kwargs["fields"] = [field for field in kwargs["fields"] if field != REASON_FIELD]
        form = super().get_form(request, obj, change=change, **kwargs)
        if REASON_FIELD not in form.base_fields:
            form.base_fields[REASON_FIELD] = self._history_reason_field()
        return form

    def get_fields(self, request, obj=None):
        fields = list(super().get_fields(request, obj))
        if self.fieldsets is None and REASON_FIELD not in fields:
            fields.append(REASON_FIELD)
        return fields

    def get_fieldsets(self, request, obj=None):
        fieldsets = tuple(super().get_fieldsets(request, obj))
        if self.fieldsets is None:
            # O `get_fields` acima já incluiu o motivo no bloco único.
            return fieldsets
        if any(REASON_FIELD in (opts.get("fields") or ()) for _, opts in fieldsets):
            return fieldsets
        return (
            *fieldsets,
            (
                "Por que mudou",
                {
                    "fields": (REASON_FIELD,),
                    "description": (
                        "O histórico guarda o que mudou, quem mudou e quando. "
                        "Este campo guarda o porquê."
                    ),
                },
            ),
        )

    def save_model(self, request, obj, form, change):
        obj._change_reason = str(form.cleaned_data.get(REASON_FIELD) or "").strip()
        super().save_model(request, obj, form, change)
