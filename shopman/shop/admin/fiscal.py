"""Admin fiscal: a nota (#3449) e as versões da tabela oficial (DEV-2026-1626), as duas só de leitura.

A nota de cada pedido mora no ``fiscalman.FiscalDocument`` (D-037). Quem grava
é só ``shopman.fiscalman.services``, pelos handlers fiscais: esta tela só acha a
nota pela referência do pedido ou pela chave de acesso, e não oferece nenhum
gesto que grave.

A versão da tabela só a ingestão escreve. O único gesto é pôr outra versão em uso: a retida que se conferiu, ou a
anterior quando a nova veio errada. Pede motivo e permissão própria.
"""

from __future__ import annotations

from django import forms
from django.contrib import admin, messages
from django.http import HttpResponse, HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.urls import reverse
from shopman.fiscalman import table_versions
from shopman.fiscalman.models import FiscalDocument, FiscalTableVersion
from unfold.admin import ModelAdmin
from unfold.decorators import action
from unfold.enums import ActionVariant
from unfold.forms import BaseDialogForm
from unfold.widgets import UnfoldAdminTextareaWidget

#: Quantos códigos de cada lista a ficha mostra; o resto vira "e mais N".
CODES_SHOWN = 60
CHANGE_LABELS = {  # um, vários
    "added": ("novo", "novos"),
    "gone": ("retirado", "retirados"),
    "changed": ("com texto ou vigência mudados", "com texto ou vigência mudados"),
}


@admin.register(FiscalDocument)
class FiscalDocumentAdmin(ModelAdmin):
    list_display = (
        "reference",
        "status",
        "access_key",
        "number",
        "series",
        "protocol_number",
        "authorized_at",
        "cancelled_at",
    )
    list_filter = ("status",)
    search_fields = ("reference", "access_key")
    ordering = ("-created_at", "-pk")
    actions = None

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class ReactivateTableForm(BaseDialogForm):
    reason = forms.CharField(
        label="Motivo", max_length=300, widget=UnfoldAdminTextareaWidget(attrs={"rows": 2}),
        help_text="Fica no histórico desta versão, com o seu nome e a hora.",
    )


@admin.register(FiscalTableVersion)
class FiscalTableVersionAdmin(ModelAdmin):
    list_display = ("table", "situation", "act", "read_on", "difference", "activated_on", "activated_by")
    list_filter = ("status",)
    ordering = ("-created_at", "-pk")
    actions = None
    actions_detail = ["put_in_use"]
    fields = ("table", "situation", "act", "source_url", "read_on", "activated_on", "activated_by", "difference", "codes", "sha256")
    readonly_fields = ("situation", "difference", "codes")

    def get_queryset(self, request):
        return super().get_queryset(request).defer("content")

    @admin.display(description="situação")
    def situation(self, obj) -> str:
        lost = obj.status == FiscalTableVersion.Status.CURRENT and obj != table_versions.current_version(obj.table)
        return "Substituída pela tabela do pacote" if lost else obj.get_status_display()

    @admin.display(description="diferença")
    def difference(self, obj) -> str:
        counts = ((len(obj.changes.get(key) or []), labels) for key, labels in CHANGE_LABELS.items())
        return ", ".join(f"{count} {one if count == 1 else many}" for count, (one, many) in counts if count)

    @admin.display(description="códigos")
    def codes(self, obj) -> str:
        parts = []
        for key, (_, label) in CHANGE_LABELS.items():
            if listed := obj.changes.get(key) or []:
                more = f" e mais {len(listed) - CODES_SHOWN}" if len(listed) > CODES_SHOWN else ""
                parts.append(f"{label.capitalize()}: {', '.join(listed[:CODES_SHOWN])}{more}.")
        return " ".join(parts)

    @action(
        description="Pôr em uso",
        url_path="put-in-use",
        icon="published_with_changes",
        variant=ActionVariant.WARNING,
        permissions=["reactivate"],
        dialog={
            "title": "Pôr esta versão em uso?",
            "description": "Os avisos de NCM do catálogo passam a seguir esta tabela em até um minuto. Nenhum produto muda.",
            "form_class": ReactivateTableForm,
            "form_submit_text": "Pôr em uso",
        },
    )
    def put_in_use(self, request, form, object_id):
        version = get_object_or_404(FiscalTableVersion.objects.defer("content"), pk=object_id)
        if version == table_versions.current_version(version.table):
            self.message_user(request, "Esta versão já está em uso.", messages.WARNING)
        else:
            version = table_versions.reactivate(version, by=request.user.get_username())
            self.log_change(request, version, f"Posta em uso. Motivo: {form.cleaned_data['reason'].strip()}")
            self.message_user(request, f"{version.get_table_display()} de {version.read_on:%d/%m/%Y} em uso.", messages.SUCCESS)
        url = reverse("admin:fiscalman_fiscaltableversion_change", args=[object_id])
        if request.headers.get("HX-Request"):  # o diálogo envia por HTMX
            return HttpResponse(status=204, headers={"HX-Redirect": url})
        return HttpResponseRedirect(url)

    def has_reactivate_permission(self, request, object_id=None) -> bool:
        return request.user.has_perm("fiscalman.reactivate_fiscaltableversion")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
