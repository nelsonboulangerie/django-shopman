"""Shopman admin — Unfold admin de shop, rules, orders, channel, promoção e entrega."""

from shopman.shop.admin.ai_connection import (  # noqa: F401
    AIConnectionAdmin,
    AiInvocationAdmin,
    AiSpendDayAdmin,
    PaidApiCallAdmin,
)
from shopman.shop.admin.attributes import AttributeDefinitionAdmin  # noqa: F401
from shopman.shop.admin.campaign import (  # noqa: F401
    AnnouncementAdmin,
    AnnouncementTemplateAdmin,
    AudienceSnapshotAdmin,
    CampaignAdmin,
    MarketingAuditEventAdmin,
    MarketingCommandReceiptAdmin,
    MarketingPlatformAuditEventAdmin,
    MarketingSecurityEventAdmin,
)
from shopman.shop.admin.channel import ChannelAdmin  # noqa: F401
from shopman.shop.admin.conversational import (  # noqa: F401
    ConversationalDecisionAdmin,
    ConversationalOutcomeAdmin,
)
from shopman.shop.admin.delivery import (  # noqa: F401
    CourierAdmin,
    CourierRateAdmin,
    DeliveryDistanceBandAdmin,
    DeliveryServiceAdmin,
    DeliveryZoneAdmin,
)
from shopman.shop.admin.faq import FAQEntryAdmin  # noqa: F401
from shopman.shop.admin.fiscal import FiscalDocumentAdmin  # noqa: F401
from shopman.shop.admin.instance_apply import InstanceApplyRecordAdmin  # noqa: F401
from shopman.shop.admin.kitchen_note import KitchenNoteTagAdmin  # noqa: F401
from shopman.shop.admin.omotenashi import OmotenashiCopyAdmin  # noqa: F401
from shopman.shop.admin.orders import OrderAdmin  # noqa: F401
from shopman.shop.admin.price_tier import PriceTierAdmin  # noqa: F401
from shopman.shop.admin.promotion import CouponAdmin, PromotionAdmin  # noqa: F401
from shopman.shop.admin.push_subscription import PushSubscriptionAdmin  # noqa: F401
from shopman.shop.admin.quality import QualityDefectAdmin, QualityGradeAdmin  # noqa: F401
from shopman.shop.admin.rules import RuleConfigAdmin  # noqa: F401
from shopman.shop.admin.shop import NotificationTemplateAdmin, ShopAdmin  # noqa: F401
