"""Admin só de leitura do documento fiscal (#3449).

A nota de cada pedido mora no ``fiscalman.FiscalDocument`` (D-037). Quem grava
é só ``shopman.fiscalman.services``, pelos handlers fiscais: esta tela só acha a
nota pela referência do pedido ou pela chave de acesso, e não oferece nenhum
gesto que grave.
"""

from __future__ import annotations

from django.contrib import admin
from shopman.fiscalman.models import FiscalDocument
from unfold.admin import ModelAdmin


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
