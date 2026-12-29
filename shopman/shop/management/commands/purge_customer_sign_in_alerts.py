"""Apaga o alerta de novo acesso do cliente quando o prazo de 180 dias vence."""

from __future__ import annotations

from django.core.management.base import BaseCommand

from shopman.shop.services.customer_sign_in import purge_expired


class Command(BaseCommand):
    help = "Apaga só o alerta de novo acesso do cliente com o prazo vencido; --dry-run só conta."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Conta o que sairia, sem apagar.")

    def handle(self, *args, **options):
        dry_run = options["dry_run"]
        count = purge_expired(dry_run=dry_run)
        self.stdout.write(f"{count} alerta(s) de acesso vencido(s) {'a apagar (ensaio)' if dry_run else 'apagado(s)'}")
