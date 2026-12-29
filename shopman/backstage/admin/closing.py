"""DayClosing admin — readonly day-closing records."""

from __future__ import annotations

from django.conf import settings
from django.contrib import admin
from shopman.utils import unfold_badge_numeric, unfold_link
from unfold.admin import ModelAdmin
from unfold.decorators import display

from shopman.backstage.models import DayClosing
from shopman.backstage.permissions import can_audit_cash
from shopman.backstage.projections.closing import expired_material, read_closed_day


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

    def get_fields(self, request, obj=None):
        # Quem audita caixa vê o registro bruto; o resto lê as linhas da contagem e da
        # produção, onde não há campo para o caixa: o valor nem sai no HTML.
        data_field = "data" if can_audit_cash(request.user) else "operation_data_display"
        return ["date", "closed_by", "closed_at", "notes", data_field]

    def lookup_allowed(self, lookup, value, request):
        # ``?data__...__gt=100`` na lista responde sim ou não sobre o valor escondido.
        if lookup.split("__")[0] == "data" and not can_audit_cash(request.user):
            return False
        return super().lookup_allowed(lookup, value, request)

    @display(description="contagem e produção")
    def operation_data_display(self, obj):
        def qty(*values) -> str:
            return f"{sum(values):f}".replace(".", ",")

        lines, unreadable = read_closed_day(obj)
        blocks = {
            "Contagem": [
                # ``qty_loss`` é o nome antigo da soma das outras duas.
                f"{row['sku']}: contado {qty(row['qty_reported'])}, perda {qty(row['qty_expired'], row['qty_nonconforming'], row['qty_loss'])}"
                for row in lines["items"]
            ],
            "Insumos vencidos": [f"{row['name']}: {expired_material(row).outcome}" for row in lines["expired_materials"]],
            "Produção": [f"{row['recipe_ref']} ({row['output_sku']}): planejado {qty(row['planned'])}, feito {qty(row['finished'])}, perda {qty(row['loss'])}" for row in lines["production_summary"]],
            "Discrepâncias": [f"{row['sku']}: vendido {qty(row['sold'])}, disponível {qty(row['available'])}, déficit {qty(row['deficit'])}" for row in lines["reconciliation_errors"]],
        }
        text = ["\n".join([title, *rows]) for title, rows in blocks.items() if rows]
        if unreadable:
            text.append(f"{unreadable} linhas deste registro não puderam ser lidas." if unreadable > 1 else "1 linha deste registro não pôde ser lida.")
        return "\n\n".join(text) or "Nada contado nem produzido."

    @display(description="itens")
    def items_count_display(self, obj):
        return unfold_badge_numeric(str(len(read_closed_day(obj)[0]["items"])), "base")

    @display(description="discrepâncias")
    def errors_count_display(self, obj):
        count = len(read_closed_day(obj)[0]["reconciliation_errors"])
        return unfold_badge_numeric(str(count), "red" if count else "green")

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
