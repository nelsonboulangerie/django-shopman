"""Tarefas de fundo no Admin: a auditoria do Core e o reprocesso da que falhou de vez.

A tela do Core (``orderman.admin.DirectiveAdmin``) é auditoria e não EXECUTA tarefa
nenhuma (a régua escrita no
DirectiveAdmin do Core). O reprocesso também não executa: devolve a tarefa à
fila, e quem roda é o worker, pela régua do handler, como em qualquer nova tentativa.
É intervenção excepcional (ADR-052: o Admin fica com elas), com a permissão de mudar
a tarefa, a confirmação no diálogo (POST, nunca GET) e o fato no histórico dela:
quem (o usuário do LogEntry), quando (a hora dele) e por quê (o motivo digitado).
"""

from __future__ import annotations

from django import forms
from django.contrib import admin, messages
from django.db import transaction
from django.http import HttpResponse, HttpResponseRedirect
from django.urls import reverse
from shopman.orderman.admin import DirectiveAdmin as _CoreDirectiveAdmin
from shopman.orderman.models import Directive
from unfold.decorators import action
from unfold.enums import ActionVariant
from unfold.forms import BaseDialogForm
from unfold.widgets import UnfoldAdminTextareaWidget

from shopman.backstage.services import directive_requeue

#: Quem reprocessa: a permissão de mudar a tarefa, que nenhum grupo recebe por padrão.
REPROCESS_PERMISSION = "orderman.change_directive"


class ReprocessDirectiveForm(BaseDialogForm):
    """O motivo é obrigatório: é o "por quê" do fato que fica no histórico."""

    form_before_template = "admin_console/directive_requeue/dialog.html"

    reason = forms.CharField(
        label="Por que reprocessar",
        max_length=300,
        widget=UnfoldAdminTextareaWidget(attrs={"rows": 2}),
        help_text="Fica no histórico da tarefa, com o seu nome e a hora.",
    )

    def get_before_template_context(self, request, object_id=None) -> dict:
        directive = Directive.objects.filter(pk=object_id).first() if object_id else None
        return {"recusa": directive_requeue.refusal(directive), "directive": directive}


admin.site.unregister(Directive)


@admin.register(Directive)
class DirectiveAdmin(_CoreDirectiveAdmin):
    actions_detail = [*_CoreDirectiveAdmin.actions_detail, "reprocess_detail_action"]

    @action(
        description="Reprocessar",
        url_path="reprocess",
        icon="replay",
        variant=ActionVariant.WARNING,
        # Sem ponto de propósito (ver ``MergeAuditAdmin.has_undo_permission``): permissão
        # pontuada faz o system check do Unfold consultar o banco antes do ``migrate``.
        permissions=["reprocess"],
        dialog={
            "title": "Reprocessar esta tarefa?",
            "description": "",
            "form_class": ReprocessDirectiveForm,
            "form_submit_text": "Reprocessar",
        },
    )
    def reprocess_detail_action(self, request, form, object_id):
        url = reverse("admin:orderman_directive_change", args=[object_id])
        reason = form.cleaned_data["reason"].strip()
        try:
            with transaction.atomic():
                directive, before = directive_requeue.requeue(object_id, reason=reason)
                self.log_change(
                    request,
                    directive,
                    f"Reprocessada. Motivo: {reason}. Antes: {before['attempts']} tentativas, "
                    f"erro: {before['last_error'][:200] or 'sem texto'}.",
                )
        except directive_requeue.RequeueRefused as exc:
            self.message_user(request, str(exc), messages.ERROR)
            return _back(request, url)
        self.message_user(
            request,
            f"Tarefa #{directive.pk} de volta à fila. Ela roda em alguns segundos e o resultado aparece aqui.",
            messages.SUCCESS,
        )
        return _back(request, url)

    def has_reprocess_permission(self, request, object_id=None) -> bool:
        return request.user.has_perm(REPROCESS_PERMISSION)


def _back(request, url: str) -> HttpResponse:
    """Volta à tarefa com a mensagem junto (o diálogo envia por HTMX; ver ``merges._de_volta_para_a_lista``)."""
    if request.headers.get("HX-Request"):
        response = HttpResponse(status=204)
        response["HX-Redirect"] = url
        return response
    return HttpResponseRedirect(url)
