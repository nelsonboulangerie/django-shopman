"""Admin fiscal: a nota (#3449) e as versões da tabela oficial (DEV-2026-1626), as duas só de leitura.

A nota de cada pedido mora no ``fiscalman.FiscalDocument`` (D-037). Quem grava
é só ``shopman.fiscalman.services``, pelos handlers fiscais: esta tela só acha a
nota pela referência do pedido ou pela chave de acesso, e não oferece nenhum
gesto que grave.

A versão da tabela só a ingestão escreve. O único gesto é pôr outra versão em uso: a retida que se conferiu, ou a
anterior quando a nova veio errada. Pede motivo e permissão própria.
"""

from __future__ import annotations

from datetime import datetime

from django import forms
from django.contrib import admin, messages
from django.http import HttpResponse, HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.urls import reverse
from shopman.fiscalman import table_versions
from shopman.fiscalman.models import FiscalDocument, FiscalTableVersion
from shopman.utils.formatting import format_local
from unfold.admin import ModelAdmin
from unfold.decorators import action
from unfold.enums import ActionVariant
from unfold.forms import BaseDialogForm
from unfold.widgets import UnfoldAdminTextareaWidget

from shopman.shop.services import fiscal_sources

#: Quantos códigos de cada lista a ficha mostra; o resto vira "e mais N".
CODES_SHOWN = 60
CHANGE_LABELS = {  # um, vários
    "added": ("novo", "novos"),
    "gone": ("retirado", "retirados"),
    "changed": ("com texto ou vigência mudados", "com texto ou vigência mudados"),
}

OUTCOME_LABELS = {
    "same": "Deu certo: veio igual à tabela em uso",
    "applied": "Deu certo: mudou e entrou em uso",
    "suspect": "Mudou demais: não entrou sozinha, e ficou na lista abaixo para alguém conferir",
    "refused": "Mudou, mas alguém já pôs outra versão no lugar desta",
    "older": "Veio mais antiga que a tabela em uso",
}
NOT_READ = "Ainda não leu desde a última limpeza"
WHEN = "%d/%m/%Y às {clock}"


def _difference(counts: dict[str, int]) -> str:
    listed = ((counts.get(key) or 0, labels) for key, labels in CHANGE_LABELS.items())
    return ", ".join(f"{count} {one if count == 1 else many}" for count, (one, many) in listed if count)


def _reading_result(table: str, reading: fiscal_sources.Reading) -> str:
    """No que a leitura deu, sempre com a data da tabela que vale: a leitura nova nem sempre entra em uso."""
    last, said = reading.last, []
    if reading.unfinished_at:
        said.append(f"A leitura de {format_local(reading.unfinished_at, WHEN)} começou e ainda não terminou.")
    if last and not last["reached"]:
        said.append(f"Falhou: {last['reason']}.")
    elif last and last.get("outcome") == "unreadable":
        said.append(f"Falhou: respondeu num formato que não sei ler ({last['reason']}).")
    elif last:
        text = OUTCOME_LABELS.get(last.get("outcome"), "Respondeu, sem registro do que mudou")
        difference = _difference(last.get("changes") or {})
        said.append(f"{text} ({difference})." if difference else f"{text}.")
    return " ".join([*said, f"Em uso, a tabela lida em {table_versions.last_read_on(table):%d/%m/%Y}."])


def last_readings_table() -> dict:
    """A última leitura de cada tabela, no formato do componente de tabela do Unfold."""
    rows = []
    for table, label in FiscalTableVersion.Table.choices:
        if not fiscal_sources.enabled():
            rows.append([label, "Nunca", "Só a loja no ar lê a fonte oficial.", "-"])
            continue
        reading = fiscal_sources.reading(table)
        when = format_local(datetime.fromisoformat(reading.last["at"]), WHEN) if reading.last else NOT_READ
        rows.append([label, when, _reading_result(table, reading),
                     format_local(reading.next_at, WHEN) if reading.next_at else "Em poucos minutos"])
    return {"headers": ["Tabela", "Última leitura", "Resultado", "Próxima leitura"], "rows": rows}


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
    list_before_template = "admin/shop/fiscal_table_readings.html"
    fields = ("table", "situation", "act", "source_url", "read_on", "activated_on", "activated_by", "difference", "codes", "sha256")
    readonly_fields = ("situation", "difference", "codes")

    def get_queryset(self, request):
        return super().get_queryset(request).defer("content")

    def changelist_view(self, request, extra_context=None):
        return super().changelist_view(request, {**(extra_context or {}), "last_readings": last_readings_table()})

    @admin.display(description="situação")
    def situation(self, obj) -> str:
        lost = obj.status == FiscalTableVersion.Status.CURRENT and obj != table_versions.current_version(obj.table)
        return "Substituída pela tabela do pacote" if lost else obj.get_status_display()

    @admin.display(description="diferença")
    def difference(self, obj) -> str:
        return _difference({key: len(codes or ()) for key, codes in obj.changes.items()})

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
            "description": "Os avisos do Catálogo passam a seguir esta tabela em até um minuto. Nenhum produto muda.",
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
