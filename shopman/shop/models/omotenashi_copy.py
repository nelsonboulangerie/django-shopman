"""OmotenashiCopy — admin-editable overrides for interface copy.

Code-level defaults live in `shopman.shop.omotenashi.copy.OMOTENASHI_DEFAULTS`.
This model lets operators customise any entry without a code change. The
resolver in that module falls back to the code default whenever a row is
missing or inactive, so the app is never broken by an empty table.
"""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver
from simple_history.models import HistoricalRecords

from shopman.shop.omotenashi.unavailable import (
    ITEM_COPY_KEYS,
    REASONS,
    TITLE_COPY_KEYS,
    UNAVAILABLE_COPY_FIELDS,
    is_only_the_phrase,
    says_only_the_phrase,
    says_only_the_phrase_with_item,
)


class OmotenashiCopy(models.Model):
    key = models.CharField(
        "chave",
        max_length=64,
        db_index=True,
        help_text="Identificador da cópia (ex: CART_EMPTY, PAYMENT_CONFIRMED).",
    )
    moment = models.CharField(
        "momento",
        max_length=16,
        default="*",
        help_text='Momento do dia ("manha", "almoco", "tarde", "fechando", "fechado", "madrugada") ou "*" para qualquer.',
    )
    audience = models.CharField(
        "público",
        max_length=16,
        default="*",
        help_text='Perfil da pessoa ("anon", "new", "returning", "vip") ou "*" para qualquer.',
    )
    title = models.CharField("título", max_length=120, blank=True)
    message = models.TextField("mensagem", blank=True)
    active = models.BooleanField("ativa", default=True)

    created_at = models.DateTimeField(verbose_name="criado em", auto_now_add=True)
    updated_at = models.DateTimeField(verbose_name="atualizado em", auto_now=True)

    history = HistoricalRecords()

    class Meta:
        verbose_name = "texto da interface"
        verbose_name_plural = "textos da interface"
        ordering = ("key", "moment", "audience")
        constraints = [
            models.UniqueConstraint(
                fields=("key", "moment", "audience"),
                name="uniq_omotenashi_copy_triplet",
            ),
        ]
        indexes = [models.Index(fields=("key", "active"))]

    def __str__(self) -> str:
        return f"{self.key} [{self.moment}/{self.audience}]"

    def clean(self) -> None:
        # An active override must actually override something. Desactivate the row
        # (or delete it) if you want the code default to take over.
        if self.active and not (self.title or self.message):
            raise ValidationError(
                "Uma cópia ativa precisa de título ou mensagem. "
                "Para voltar ao padrão do código, desative esta linha."
            )
        # Ao cliente, item que não se vende agora diz só a frase do dono, sem o
        # motivo (#3939, #4217). O campo mostrado vazio cai no texto do código.
        # No selo e na folha, o título inteiro é a frase (#4237); na Conversa, a
        # mensagem é o nome do item mais a frase (#4229): assim o motivo livre,
        # fora da lista, também não passa.
        shown = UNAVAILABLE_COPY_FIELDS.get(self.key)
        if self.active and shown:
            shown_text = getattr(self, shown)
            if self.key in TITLE_COPY_KEYS:
                said = is_only_the_phrase
            elif self.key in ITEM_COPY_KEYS:
                said = says_only_the_phrase_with_item
            else:
                said = says_only_the_phrase
            if any(REASONS.search(text) for text in (self.title, self.message)) or (
                shown_text and not said(shown_text)
            ):
                raise ValidationError(
                    'Ao cliente, item que não se vende agora diz só "não está disponível agora", '
                    "sem o motivo (esgotado, pausado, fora de venda). No título do selo e da folha, "
                    "essa frase é o texto inteiro. Reescreva com a frase ou desative esta linha.",
                    code="unavailable_says_reason",
                )


# ── Cache invalidation ─────────────────────────────────────────────────
#
# Cada processo guarda as linhas num memo local, conferido contra uma versão no
# cache compartilhado. Toda gravação troca a versão (depois do commit), e assim
# a edição feita no Admin (``web-operator``) chega à loja (``web-storefront``)
# no request seguinte, sem deploy.


@receiver(post_save, sender=OmotenashiCopy)
@receiver(post_delete, sender=OmotenashiCopy)
def _invalidate_copy_cache(sender, **kwargs):
    from shopman.shop.omotenashi.copy import invalidate_cache
    invalidate_cache()
