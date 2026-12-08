"""A hora do último movimento de um fluxo vigiado (DEV-2026-265, #3960).

O ``flow_watch`` anota aqui a última entrega aceita de cada webhook de entrada
(``ref = "webhook:<provider>"``) e confere o silêncio contra as horas de loja aberta.
Fica no banco, e não no cache, porque o rastro não pode sumir com o cache: um
provedor que se calou depois de um cache perdido seria esquecido para sempre.
"""

from __future__ import annotations

from django.db import models
from shopman.utils.formatting import format_local


class WatchedFlow(models.Model):
    ref = models.CharField("fluxo", max_length=80, unique=True)
    last_seen_at = models.DateTimeField("último movimento")

    class Meta:
        app_label = "shop"
        verbose_name = "fluxo vigiado"
        verbose_name_plural = "fluxos vigiados"
        ordering = ("ref",)

    def __str__(self) -> str:
        return f"{self.ref}: {format_local(self.last_seen_at, '%d/%m/%Y às {clock}')}"
