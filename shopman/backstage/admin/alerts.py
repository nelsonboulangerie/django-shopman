"""OperatorAlert admin — trilha readonly de alertas.

O reconhecimento operacional vive no Gestor (AlertsBell →
POST /api/v1/backstage/alerts/<pk>/ack/); o Admin só consulta a trilha.
"""

from __future__ import annotations

from django.contrib import admin
from shopman.utils import unfold_badge
from unfold.admin import ModelAdmin
from unfold.decorators import display

from shopman.backstage.models import OperatorAlert
from shopman.backstage.permissions import can_audit_cash
from shopman.backstage.projections.alerts import display_message


@admin.register(OperatorAlert)
class OperatorAlertAdmin(ModelAdmin):
    list_display = (
        "type",
        "severity_badge",
        "short_message",
        "order_ref",
        "acknowledged_badge",
        "acknowledged_by",
        "acknowledged_at",
        "resolved_by",
        "resolved_at",
        "created_at",
    )
    list_filter = ("type", "severity", "acknowledged")
    search_fields = ("message", "order_ref")
    readonly_fields = (
        "type",
        "severity",
        "message_display",
        "technical_detail",
        "order_ref",
        "acknowledged",
        "acknowledged_by",
        "acknowledged_at",
        "resolved_by",
        "resolved_at",
        "created_at",
    )
    list_per_page = 50
    ordering = ("-created_at",)
    list_fullwidth = True
    compressed_fields = True
    _request_user = None

    def get_queryset(self, request):
        """Só os alertas do público que a pessoa lê.

        A diferença do caixa (público ``finance``) é do dono: mostrar o esperado
        ao gerente quebra a contagem cega (dono, 08/10/2026). A régua é a mesma
        do sino do Gestor, ``visible_alert_audiences``.
        """
        from shopman.backstage.services.alerts import visible_alert_audiences

        return super().get_queryset(request).filter(
            audience__in=visible_alert_audiences(request.user)
        )

    def changelist_view(self, request, extra_context=None):
        self._request_user = request.user
        return super().changelist_view(request, extra_context)

    def change_view(self, request, object_id, form_url="", extra_context=None):
        self._request_user = request.user
        return super().change_view(request, object_id, form_url, extra_context)

    def get_fields(self, request, obj=None):
        """A mensagem crua não é campo de tela; o detalhe técnico é só do dono."""
        fields = [field for field in super().get_fields(request, obj) if field != "message"]
        if not can_audit_cash(request.user):
            fields = [field for field in fields if field != "technical_detail"]
        return fields

    def _is_owner(self) -> bool:
        return bool(self._request_user is not None and can_audit_cash(self._request_user))

    @admin.display(description="mensagem")
    def message_display(self, obj):
        return display_message(obj, owner=self._is_owner())

    @display(description="severidade")
    def severity_badge(self, obj):
        colors = {"warning": "yellow", "error": "red", "critical": "red"}
        return unfold_badge(obj.get_severity_display(), colors.get(obj.severity, "base"))

    @display(description="reconhecido")
    def acknowledged_badge(self, obj):
        if obj.resolved_at:
            return unfold_badge("resolvido", "green")
        if obj.acknowledged:
            return unfold_badge("reconhecido", "blue")
        return unfold_badge("pendente", "yellow")

    @display(description="mensagem")
    def short_message(self, obj):
        text = display_message(obj, owner=self._is_owner())
        return text[:80] + "…" if len(text) > 80 else text
