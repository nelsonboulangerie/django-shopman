"""O carimbo da transação de pagamento, que não tem JSON próprio (ver ``shop.fact_context``)."""

from __future__ import annotations

from django.db import models

_IMMUTABLE = "O carimbo de uma transação é imutável, como a transação."


class PaymentTransactionContextQuerySet(models.QuerySet):
    """Fecha a escrita em lote, que passaria por fora do ``save`` e do ``delete`` do modelo."""

    def update(self, **kwargs):
        raise ValueError(_IMMUTABLE)

    def delete(self):
        raise ValueError(_IMMUTABLE)


class PaymentTransactionContext(models.Model):
    """Quem, de que dispositivo e por causa de quê esta captura ou devolução aconteceu."""

    objects = PaymentTransactionContextQuerySet.as_manager()

    transaction = models.OneToOneField(
        "payman.PaymentTransaction", verbose_name="transação", on_delete=models.CASCADE, related_name="+", primary_key=True
    )
    actor_ref = models.CharField("quem", max_length=128, blank=True, default="")
    device_ref = models.CharField("dispositivo", max_length=64, blank=True, default="")
    correlation_id = models.CharField("correlação", max_length=64, db_index=True)
    causation_ref = models.CharField("causa", max_length=64, blank=True, default="")

    class Meta:
        app_label = "shop"
        verbose_name = "contexto da transação de pagamento"
        verbose_name_plural = "contextos das transações de pagamento"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValueError(_IMMUTABLE)
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError(_IMMUTABLE)

    def __str__(self) -> str:
        return f"Transação {self.transaction_id}: {self.actor_ref or self.causation_ref or 'sem autor'}"
