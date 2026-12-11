"""O resultado durável de cada volta do fantasma_alpha (DEV-2026-301, #4747).

Cada volta da sonda vira uma linha, com o dia local, a hora, o ``ok`` geral, as
conferências e as portas externas chamadas. O ``fantasma_alpha --resultado`` lê
esta tabela; o cache compartilhado deixou de ser o armazenamento porque não
garante a gravação atômica quando duas voltas se sobrepõem em processos
distintos.
"""

from __future__ import annotations

from django.db import models


class FantasmaAlphaRun(models.Model):
    day = models.DateField("dia local", db_index=True)
    ran_at = models.DateTimeField("hora da volta", db_index=True)
    ok = models.BooleanField("passou")
    checks = models.JSONField("conferências", default=list)
    external_calls = models.JSONField("portas externas", default=list)
    error = models.TextField("erro", blank=True, default="")

    class Meta:
        verbose_name = "volta do fantasma"
        verbose_name_plural = "voltas do fantasma"
        ordering = ("ran_at", "pk")
        indexes = [models.Index(fields=["day", "ran_at"], name="backstage_fantasma_dia_hora")]

    def __str__(self) -> str:
        return f"{self.day}: {'ok' if self.ok else 'falhou'}"
