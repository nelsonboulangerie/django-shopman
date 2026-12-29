"""DayClosing admin — readonly day-closing records."""

from __future__ import annotations

import json

from django.conf import settings
from django.contrib import admin
from shopman.utils import unfold_badge_numeric, unfold_link
from unfold.admin import ModelAdmin
from unfold.decorators import display

from shopman.backstage.models import DayClosing
from shopman.backstage.permissions import can_audit_cash
from shopman.shop.models import QualityGrade

#: ``VALUE``: um valor solto, nunca lista ou dicionário. ``EACH``: a chave é um dado (a receita).
VALUE, HIDDEN, EACH = object(), object(), "*"


def _fields(*names: str) -> dict:
    return dict.fromkeys(names, VALUE)


def shared_shape() -> dict:
    """O que quem não audita o caixa lê de ``DayClosing.data``: a contagem e a produção.

    A forma é declarada inteira, em cada nível, e o que não está aqui não aparece: chave
    nova nasce escondida. O caixa e a conciliação são só do dono (29/12/2026: "Isso só pode
    ser visivel pelo DONO, absolutamente."); a gerência fecha o dia às cegas.
    """
    reserved = [_fields("order_ref", "qty")]
    quality = _fields(*QualityGrade.objects.values_list("ref", flat=True))
    made = {**_fields("recipe_ref", "output_sku", "planned", "finished", "loss"), "quality": quality}
    return {
        "items": [{**_fields(
            "sku", "qty_reported", "qty_before", "qty_applied", "qty_discrepancy", "qty_remaining",
            "qty_expired", "qty_nonconforming", "qty_kept", "qty_d1", "qty_loss", "qty_fraction_lost",
        ), "reserved": reserved}],
        "nothing_to_count": VALUE,
        "expired_materials": [{**_fields(
            "sku", "name", "unit", "qty_reported", "qty_before", "qty_expired", "qty_remaining",
        ), "reserved": reserved}],
        "reconciliation_errors": [_fields("sku", "sold", "available", "deficit")],
        "production_summary": {EACH: made},
        "production_by_version": {"caveats": [VALUE], "rows": [
            {**made, **_fields("version_ref", "versioned", "batches", "executed")},
        ]},
        "pending_production": [_fields("ref", "output_sku", "recipe_ref", "status", "quantity", "target_date")],
        "pending_production_release": {
            **_fields("approved_by", "approved_by_id", "requested_by", "reason", "at"), "work_orders": [VALUE],
        },
    }


def only_declared(value, shape):
    """``value`` só com o que ``shape`` declara, em qualquer profundidade; ``HIDDEN`` se nada cabe."""
    if shape is VALUE:
        return HIDDEN if isinstance(value, (dict, list)) else value
    if shape is HIDDEN or not isinstance(value, (type(shape), type(None))):
        return HIDDEN
    if value is None:
        return None
    if isinstance(shape, list):
        return [kept for item in value if (kept := only_declared(item, shape[0])) is not HIDDEN]
    rows = {key: only_declared(item, shape.get(key, shape.get(EACH, HIDDEN))) for key, item in value.items()}
    return {key: kept for key, kept in rows.items() if kept is not HIDDEN and (kept or EACH not in shape)}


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
        # Quem audita caixa vê o registro inteiro; o resto vê o fechamento sem o
        # dinheiro. Trocar o campo inteiro (em vez de esconder uma linha na tela)
        # garante que o valor nem sai no HTML.
        data_field = "data" if can_audit_cash(request.user) else "operation_data_display"
        return ["date", "closed_by", "closed_at", "notes", data_field]

    def lookup_allowed(self, lookup, value, request):
        # ``?data__...__gt=100`` na lista responde sim ou não sobre o valor escondido.
        if lookup.split("__")[0] == "data" and not can_audit_cash(request.user):
            return False
        return super().lookup_allowed(lookup, value, request)

    @display(description="dados")
    def operation_data_display(self, obj):
        data = obj.data if isinstance(obj.data, dict) else {"items": obj.data or []}
        return json.dumps(only_declared(data, shared_shape()), ensure_ascii=False, indent=2, sort_keys=True, default=str)

    @display(description="itens")
    def items_count_display(self, obj):
        data = obj.data if isinstance(obj.data, dict) else {"items": obj.data or []}
        return unfold_badge_numeric(str(len(data.get("items") or [])), "base")

    @display(description="discrepâncias")
    def errors_count_display(self, obj):
        data = obj.data if isinstance(obj.data, dict) else {}
        count = len(data.get("reconciliation_errors") or [])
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
