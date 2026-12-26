"""Cada partida de um servidor Django (DEV-2026-1686).

Em 26/12/2026, à 1h14, o ``web-operator`` subiu de novo sem deploy, e só se soube lendo o log, que some no deploy
seguinte. Quem escreve é o próprio servidor ao subir (``services/server_starts.py``), uma linha por partida.
"""

from __future__ import annotations

from django.db import models
from django.utils import timezone


class ServerStart(models.Model):
    started_at = models.DateTimeField("subiu em", default=timezone.now, db_index=True)
    component = models.CharField("servidor", max_length=40)
    host = models.CharField("instância", max_length=80, help_text="O nome que a plataforma dá à máquina.")
    build = models.CharField("versão", max_length=40, blank=True, default="")
    out_of_deploy = models.BooleanField(
        "fora de deploy", help_text="Subiu mais de 5 minutos depois da primeira partida do mesmo deploy: a plataforma o trocou sozinha."
    )
    shop_open = models.BooleanField("loja aberta")

    class Meta:
        verbose_name = "partida de servidor"
        verbose_name_plural = "partidas de servidor"
        ordering = ["-started_at"]

    def __str__(self) -> str:
        return f"{self.component} ({self.host}) em {self.started_at}"
