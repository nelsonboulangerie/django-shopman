"""Grava a partida de quem não é servidor web (o ``maintenance_worker``) em ``ServerStart``.

Os servidores web gravam a deles em ``config/asgi.py``. O worker chama este comando pelo nome ao subir,
porque ``shop`` não importa o ``backstage``. A queda fora de deploy vira aviso pela sonda do Watchman
``maintenance_worker_restarts``.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand

from shopman.backstage.services.server_starts import record_start


class Command(BaseCommand):
    help = "Grava a partida deste processo em ServerStart (o maintenance_worker chama ao subir)."

    def handle(self, *args, **options):
        record_start()
