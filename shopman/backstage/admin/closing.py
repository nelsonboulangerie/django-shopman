"""DayClosing admin — readonly day-closing records."""

from __future__ import annotations

from django.conf import settings
from django.contrib import admin
from django.utils.html import format_html
from shopman.utils import unfold_badge_numeric, unfold_link
from unfold.admin import ModelAdmin
from unfold.decorators import display

from shopman.backstage.models import DayClosing
from shopman.backstage.permissions import can_audit_cash


def _rows(data, key: str) -> list[dict] | None:
    """As linhas do registro, cada uma com o ``sku`` que o esquema pede; ``None`` se não dá para ler."""
    if isinstance(data, list):  # o registro antigo era só a lista de itens
        data = {"items": data}
    rows = data.get(key, []) if isinstance(data, dict) else None
    skus = [row.get("sku") if isinstance(row, dict) else None for row in rows] if isinstance(rows, list) else [None]
    return rows if all(isinstance(sku, str) and sku.strip() for sku in skus) else None


@admin.register(DayClosing)
class DayClosingAdmin(ModelAdmin):
    list_display = ("date", "closed_by", "closed_at", "items_count_display", "errors_count_display", "operation_link_display")
    list_filter = ("closed_by",)
    date_hierarchy = "date"
    # ``closed_by`` é FK para User — buscar nele direto quebra a busca global
    # inteira com FieldError (icontains em relação). Atravesse até o texto.
    search_fields = ("closed_by__username", "closed_by__first_name", "closed_by__last_name")
    readonly_fields = ("date", "closed_by", "closed_at", "notes", "data", "operation_data_display")
    compressed_fields = True
    list_fullwidth = True

    def get_list_display(self, request):
        hidden = () if can_audit_cash(request.user) else ("items_count_display", "errors_count_display")  # contam ``data``
        return [column for column in self.list_display if column not in hidden]

    def get_fields(self, request, obj=None):
        # ``data`` guarda o caixa e a conciliação: só quem audita caixa o recebe, e inteiro.
        data_field = "data" if can_audit_cash(request.user) else "operation_data_display"
        return ["date", "closed_by", "closed_at", "notes", data_field]

    def lookup_allowed(self, lookup, value, request):
        # ``?data__...__gt=100`` na lista responde sim ou não sobre o valor escondido.
        if lookup.split("__")[0] == "data" and not can_audit_cash(request.user):
            return False
        return super().lookup_allowed(lookup, value, request)

    @display(description="dados")
    def operation_data_display(self, obj):
        text = "Os dados deste fechamento ficam com quem confere o caixa."
        link = self.operation_link_display(obj)
        return text if link == "-" else format_html("{} A produção do dia está em {}.", text, link)

    @display(description="itens")
    def items_count_display(self, obj):
        rows = _rows(obj.data, "items")
        return "-" if rows is None else unfold_badge_numeric(str(len(rows)), "base")

    @display(description="discrepâncias")
    def errors_count_display(self, obj):
        rows = _rows(obj.data, "reconciliation_errors")
        return "-" if rows is None else unfold_badge_numeric(str(len(rows)), "red" if rows else "green")

    @display(description="operação")
    def operation_link_display(self, obj):
        # Relatórios vivem no /reports do Produção (WP-ADM-7d); sem base URL
        # configurada não há link morto.
        base = (getattr(settings, "SHOPMAN_PRODUCTION_BASE_URL", "") or "").rstrip("/")
        if not base:
            return "-"
        url = f"{base}/reports?date_from={obj.date.isoformat()}&date_to={obj.date.isoformat()}"
        return unfold_link(url, "Relatório", icon="table_chart")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_view_permission(self, request, obj=None):
        return request.user.has_perm("backstage.perform_closing")
