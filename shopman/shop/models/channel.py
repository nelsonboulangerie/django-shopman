"""
Channel model — canal de venda (PDV, e-commerce, iFood, etc.)

Vive no framework ao lado de Shop. O `ref` conecta o canal a Listings,
ChannelConfig e qualquer recurso do framework por convenção de nomes.
"""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext_lazy as _
from shopman.utils.refs import RefField
from simple_history.models import HistoricalRecords


class Channel(models.Model):
    """
    Canal de origem do pedido (PDV, e-commerce, iFood, etc.)

    O `ref` é o identificador agnóstico que conecta o canal a qualquer
    recurso do framework (ChannelConfig, Listing, etc.) por convenção de nomes.

    O `config` armazena overrides de ChannelConfig para este canal.
    Cascata: canal.config ← shop.defaults ← defaults hardcoded.
    """

    class CommercePolicy(models.TextChoices):
        """Até onde a interação comercial vai neste canal.

        Enum e não booleano de propósito: existem superfícies com compra parcial
        (catálogo de WhatsApp que gera intenção de compra por mensagem), e um
        booleano mentiria no meio. ``intent`` **não** existe enquanto não houver
        implementação — mas a forma admite o terceiro valor sem quebra semântica
        (ADR-018 §3).
        """

        DISPLAY = "display", _("somente exibição")
        ORDER = "order", _("venda completa")

    ref = RefField(ref_type="CHANNEL", verbose_name=_("código"), max_length=64, unique=True, db_index=False)
    name = models.CharField(_("nome"), max_length=128, blank=True, default="")
    commerce_policy = models.CharField(
        _("política comercial"),
        max_length=16,
        choices=CommercePolicy.choices,
        default=CommercePolicy.ORDER,
        db_index=True,
        help_text=_(
            "'Venda completa': recebe pedido. 'Somente exibição': mostra catálogo com "
            "preço e nunca transaciona (menuboard, catálogo do Google/Meta). O preço "
            "vem do canal apontado em configuração."
        ),
    )
    shop = models.ForeignKey(
        "shop.Shop",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="channels",
        verbose_name=_("loja"),
    )
    config = models.JSONField(
        _("configuração"),
        default=dict,
        blank=True,
        help_text=_(
            "Override de ChannelConfig para este canal. "
            "Mesmo schema do ChannelConfig.to_dict(). "
            "Apenas as chaves presentes sobrescrevem os defaults da loja."
        ),
    )
    display_order = models.PositiveIntegerField(_("ordem de exibição"), default=0, db_index=True)
    is_active = models.BooleanField(_("ativo"), default=True)
    created_at = models.DateTimeField(_("criado em"), auto_now_add=True)

    history = HistoricalRecords()

    class Meta:
        app_label = "shop"
        verbose_name = _("canal")
        verbose_name_plural = _("canais")
        ordering = ("display_order", "id")

    def __str__(self) -> str:
        return self.name or self.ref

    def get_config(self):
        """Retorna ChannelConfig resolvido para este canal.

        Cascata:
          1. Defaults hardcoded (ChannelConfig())
          2. Shop.defaults (nível loja)
          3. self.config (nível canal)
        """
        from shopman.shop.config import ChannelConfig, deep_merge

        base = ChannelConfig.defaults()

        shop = self.shop
        if shop is None:
            from shopman.shop.models.shop import Shop
            shop = Shop.load()

        if shop and shop.defaults:
            base = deep_merge(base, shop.defaults)

        if self.config:
            base = deep_merge(base, self.config)

        config = ChannelConfig.from_dict(base)
        config.validate()
        return config

    def clean(self):
        super().clean()
        try:
            self.get_config()
        except ValueError as exc:
            raise ValidationError({"config": str(exc)}) from exc
