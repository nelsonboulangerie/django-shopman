"""Dispara os workflows agendados do GitHub na cadência que prometem (#5405).

Roda no ciclo do ``maintenance_worker``. A lista e a cadência moram em
``settings.GITHUB_ACTIONS_DISPATCH``; a regra, em ``shopman.backstage.services.workflow_dispatch``.
Sem a credencial ``GITHUB_ACTIONS_DISPATCH_TOKEN``, volta calado.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand

from shopman.backstage.services import workflow_dispatch


class Command(BaseCommand):
    help = "Dispara pelo workflow_dispatch os workflows do GitHub cuja vez chegou."

    def handle(self, *args, **options):
        for workflow, result in workflow_dispatch.dispatch_due().items():
            self.stdout.write(f"workflow_dispatch: {workflow}={result}")
