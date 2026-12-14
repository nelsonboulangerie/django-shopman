"""Os grupos RBAC do deployment, aplicados a partir do descritor da Instância.

O job de release roda `migrate && setup_groups` em todo deploy. Este comando lia
uma lista própria de 13 grupos escrita em Python, e o descritor
(`config/instances/<ref>.json`, seção `rbac_personas`) declarava os mesmos grupos:
duas fontes para a mesma pergunta, e numa Instância que não fosse a Nelson o
release instalava os grupos da Nelson por cima dos dela.

Agora a fonte é uma só: as personas do descritor configurado em
`SHOPMAN_INSTANCE_DESCRIPTOR`. A lista de permissões de cada persona, e o porquê
de cada uma, mora no descritor e no guia `docs/guides/rbac-personas.md`.

Continua `set`, não `add`: dono também TIRA. Permissão retirada do descritor sai
do banco no próximo deploy, e o log diz qual saiu. ⚠️ A contrapartida é a mesma
de antes: concessão feita à mão no Admin num grupo declarado é revogada no
próximo deploy. Grupo que o descritor não declara não é tocado.

Ao final, a mesma porta instala os grupos comerciais ausentes
(`setup_commercial_groups`), reaproveitando o hook de release que já existe.

O release é a única porta que roda em todo deploy com o banco vivo, então é ele
que arma o vigia do `maintenance_worker` (`flow_watch.ensure_maintenance_watch`,
idempotente). Sem isso, o vigia só existiria depois do primeiro ciclo do próprio
processo vigiado. Erro ao armar vira log e não derruba o deploy.

Ver `shopman/shop/tests/test_group_permission_parity.py`, que falha se uma
permission gateando superfície não for concedida a ninguém.
"""

import logging

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError

from config.instance_descriptors import (
    UnsafeDescriptor,
    configured_descriptor,
    sync_personas,
)

logger = logging.getLogger("shopman.operational")


class Command(BaseCommand):
    help = (
        "Aplica as personas RBAC do descritor da Instância, os grupos comerciais "
        "ausentes e garante o vigia do maintenance_worker armado."
    )

    def handle(self, *args, **options):
        from django.contrib.auth.models import Group
        from django.db import transaction

        try:
            descriptor = configured_descriptor()
            with transaction.atomic():
                reports = sync_personas(descriptor["bootstrap"]["rbac_personas"])
        except (OSError, KeyError, ValueError, UnsafeDescriptor) as exc:
            raise CommandError(f"setup_groups: {exc}") from exc

        self.stdout.write(f"Instância: {descriptor['instance']['ref']}")
        for report in reports:
            verb = "criado" if report["created"] else "atualizado"
            # A contagem sai do BANCO, não da lista declarada.
            count = Group.objects.get(name=report["name"]).permissions.count()
            line = f"  {report['name']}: {verb} ({count} permissões)"
            if report["revoked"]:
                line += f"; revogadas: {', '.join(report['revoked'])}"
            self.stdout.write(line)

        # O banco vivo não roda `seed`. Este hook de release é a porta
        # idempotente que garante os grupos comerciais iniciais sem reverter as
        # edições feitas depois pelo Gestor.
        call_command("setup_commercial_groups", stdout=self.stdout)
        self._arm_maintenance_watch()
        self.stdout.write(self.style.SUCCESS("setup_groups: OK"))

    def _arm_maintenance_watch(self) -> None:
        """Arma o vigia do maintenance_worker se não há um vivo.

        O release roda em todo deploy com o banco vivo: armar aqui tira o vigia do
        primeiro ciclo do processo vigiado. Erro do vigia nunca derruba o deploy.
        """
        from shopman.shop.services import flow_watch

        try:
            armed = flow_watch.ensure_maintenance_watch()
        except Exception:
            logger.exception("flow_watch.arm_failed", extra={"event": "flow_watch.arm_failed"})
            self.stderr.write(
                self.style.WARNING("setup_groups: vigia do maintenance_worker não armou; veja o log.")
            )
            return
        self.stdout.write(f"Vigia do maintenance_worker: armado agora={armed}.")
