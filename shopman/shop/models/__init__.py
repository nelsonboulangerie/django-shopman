"""Shopman models — Shop, Channel, RuleConfig, Promotion, Coupon, entrega, Campaign."""

from .affinity import ProductAffinity
from .ai_connection import AIConnection, AIProtocol
from .ai_invocation import AiInvocation, AiOutcome, AiSpendDay
from .attributes import (
    AttributeDefinition,
    AttributePurpose,
    AttributeSource,
    AttributeType,
)
from .campaign import (
    Announcement,
    AnnouncementDeliveryState,
    AnnouncementStatus,
    AnnouncementTemplate,
    AudienceSnapshot,
    AudienceSnapshotMember,
    Campaign,
    DeliveryAttempt,
    DeliveryReconciliation,
    DeliveryTarget,
    MarketingAISuggestion,
    MarketingAISuggestionEvent,
    MarketingAuditEvent,
    MarketingCommandReceipt,
    MarketingConfirmation,
    MarketingContentArtifact,
    MarketingOutbox,
    MarketingPlatformAuditEvent,
    MarketingQuotaUsage,
    MarketingSafetyState,
    MarketingSecurityEvent,
    MarketingTestReceipt,
    Trigger,
)
from .catalog_binding import CatalogBinding, CatalogSnapshot
from .catalog_sync import CatalogImageUpload, CatalogSyncState, SyncStatus
from .channel import Channel
from .channel_addon import ChannelAddon, ChannelAddonGroup
from .concierge import (
    Conversation,
    ConversationBinding,
    ConversationMessage,
    OutboundAttempt,
)
from .contact_release import ContactRelease, ReleasedContactKind
from .conversational import (
    ConversationalCommitment,
    ConversationalDecision,
    ConversationalEpisode,
    ConversationalOutcome,
    ConversationalRecord,
    ConversationalWork,
)
from .delivery import DeliveryDistanceBand, DeliveryZone
from .delivery_service import Courier, CourierLink, CourierRate, DeliveryService
from .fact_context import PaymentTransactionContext
from .faq import FAQEntry
from .ifood_merchant import (
    IFoodInterruption,
    IFoodInterruptionKind,
    IFoodInterruptionState,
    IFoodStoreStatus,
)
from .instance_apply import InstanceApplyRecord
from .kitchen_note import KitchenNoteTag
from .omotenashi_copy import OmotenashiCopy
from .operator_passkey import OperatorPasskey
from .paid_api_call import PaidApiCall, PaidApiOutcome
from .privacy import (
    PrivacyRequestOperation,
    PrivacyRequestReceipt,
    PrivacyRequestState,
)
from .promotion import Coupon, Promotion
from .push_subscription import (
    PUSH_CATEGORIES,
    PUSH_SURFACE_CATEGORIES,
    PushSubscription,
    PushSurface,
)
from .quality import QualityDefect, QualityGrade
from .rules import RuleConfig
from .settings_proxies import (
    ShopAppearance,
    ShopIntegrations,
    ShopLoyalty,
    ShopMenu,
    ShopOperation,
    ShopOrdering,
    ShopPos,
    ShopProduction,
    ShopPurchase,
    ShopSearch,
)
from .shop import NotificationTemplate, Shop
from .usd_brl_quote import UsdBrlQuote
from .user_notification import (
    NotificationCategory,
    NotificationEventType,
    NotificationLifecycle,
    NotificationSeverity,
    UserNotification,
    UserNotificationEvent,
)
from .watched_flow import WatchedFlow

__all__ = [
    "Shop",
    "WatchedFlow",
    "AIConnection",
    "AIProtocol",
    "AiInvocation",
    "UsdBrlQuote",
    "AiOutcome",
    "AiSpendDay",
    "PaidApiCall",
    "PaymentTransactionContext",
    "PaidApiOutcome",
    "AttributeDefinition",
    "AttributePurpose",
    "AttributeSource",
    "AttributeType",
    "ProductAffinity",
    "Conversation",
    "ConversationBinding",
    "ConversationMessage",
    "OutboundAttempt",
    "ContactRelease",
    "ConversationalCommitment",
    "ConversationalDecision",
    "ConversationalEpisode",
    "ConversationalOutcome",
    "ConversationalRecord",
    "ConversationalWork",
    "ReleasedContactKind",
    "Channel",
    "Promotion",
    "Coupon",
    "PrivacyRequestOperation",
    "PrivacyRequestReceipt",
    "PrivacyRequestState",
    "DeliveryZone",
    "DeliveryDistanceBand",
    "DeliveryService",
    "Courier",
    "CourierRate",
    "CourierLink",
    "FAQEntry",
    "KitchenNoteTag",
    "IFoodInterruption",
    "IFoodInterruptionKind",
    "IFoodInterruptionState",
    "IFoodStoreStatus",
    "InstanceApplyRecord",
    "CatalogBinding",
    "CatalogSnapshot",
    "CatalogSyncState",
    "CatalogImageUpload",
    "ChannelAddon",
    "ChannelAddonGroup",
    "SyncStatus",
    "NotificationTemplate",
    "QualityDefect",
    "QualityGrade",
    "RuleConfig",
    "OmotenashiCopy",
    "ShopAppearance",
    "ShopSearch",
    "ShopOperation",
    "ShopMenu",
    "ShopOrdering",
    "ShopLoyalty",
    "ShopPurchase",
    "ShopPos",
    "ShopProduction",
    "ShopIntegrations",
    "Campaign",
    "DeliveryTarget",
    "DeliveryAttempt",
    "DeliveryReconciliation",
    "Announcement",
    "AnnouncementDeliveryState",
    "AnnouncementTemplate",
    "AnnouncementStatus",
    "AudienceSnapshot",
    "AudienceSnapshotMember",
    "MarketingAuditEvent",
    "MarketingAISuggestion",
    "MarketingAISuggestionEvent",
    "MarketingCommandReceipt",
    "MarketingConfirmation",
    "MarketingContentArtifact",
    "MarketingOutbox",
    "MarketingPlatformAuditEvent",
    "MarketingQuotaUsage",
    "MarketingSafetyState",
    "MarketingSecurityEvent",
    "MarketingTestReceipt",
    "Trigger",
    "UserNotification",
    "UserNotificationEvent",
    "NotificationCategory",
    "NotificationEventType",
    "NotificationLifecycle",
    "NotificationSeverity",
    "PUSH_CATEGORIES",
    "PUSH_SURFACE_CATEGORIES",
    "PushSubscription",
    "PushSurface",
    "OperatorPasskey",
]
