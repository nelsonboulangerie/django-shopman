"""Generate the order-queue contract mirror consumed by the orders-nuxt surface.

The contract's single source of truth is the projection dataclasses in
``shopman.backstage.projections.order_queue`` (plus the shared item/timeline
types in ``shopman.shop.projections.types``). The gestor used to hand-sync
those shapes in TypeScript — a fragile manual mirror. This command renders
them into a generated TypeScript module, so the surface imports (and narrows)
them instead of re-declaring them.

A drift test (``test_orders_schema_export``) regenerates the file in-memory
and compares it to disk, failing loudly when the two diverge. Run::

    python manage.py export_orders_schema

after touching the projection dataclasses.
"""

from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from shopman.backstage.contracts import render_contract_module, run_contract_export
from shopman.backstage.projections.catalog import (
    CatalogPricePreview,
    CatalogPricePreviewCell,
    CatalogPublicationCell,
    CatalogPublicationPreview,
    CatalogPublicationSkip,
)
from shopman.backstage.projections.catalog_bindings import (
    CatalogBindingReviewProjection,
    CatalogCollectionCategory,
    CatalogCurrentBinding,
    CatalogProductOption,
    CatalogRemoteCategory,
    CatalogReviewItem,
    CatalogSnapshotSummary,
)
from shopman.backstage.projections.channel_health import (
    ChannelHealthBoardProjection,
    ChannelHealthItem,
    ChannelHealthLink,
    ChannelHealthProjection,
)
from shopman.backstage.projections.courier_position import DeliveryCourierPositionProjection
from shopman.backstage.projections.customer_groups import (
    CustomerGroupAdvantageProjection,
    CustomerGroupFormOptionsProjection,
    CustomerGroupListProjection,
    CustomerGroupOptionProjection,
    CustomerGroupProjection,
)
from shopman.backstage.projections.customers import (
    CustomerAddressProjection,
    CustomerCandidateProjection,
    CustomerConsentProjection,
    CustomerDetailProjection,
    CustomerFilterOption,
    CustomerFormOptionProjection,
    CustomerFormOptionsProjection,
    CustomerIdentifierProjection,
    CustomerListProjection,
    CustomerOrderRowProjection,
    CustomerPriceTierProjection,
    CustomerRowProjection,
    MergeAuditListProjection,
    MergeAuditRowProjection,
    MergeFillProjection,
    MergeMoveProjection,
    MergePreviewProjection,
    MergeSideProjection,
)
from shopman.backstage.projections.deliveries import (
    DeliveriesProjection,
    DeliveryDriverProjection,
    DeliveryPointProjection,
    DeliveryRideProjection,
    DeliveryServiceOptionProjection,
    DeliveryStopProjection,
    FailedRideProjection,
    RidePlanProjection,
    RideSuggestionProjection,
)
from shopman.backstage.projections.feeds import (
    CatalogChannelProjection,
    ChannelPeriodOption,
    ChannelSwitchProjection,
    CollectionOptionProjection,
    FeedBoardProjection,
    FeedCollectionRef,
    FeedProjection,
    ManagerOptionProjection,
    MenuboardAutomaticProjection,
)
from shopman.backstage.projections.house_rides import DeliveryHouseRideProjection, HouseStopActionProjection
from shopman.backstage.projections.ifood_handshake import (
    IFoodNegotiationAlternative,
    IFoodNegotiationChoice,
    IFoodNegotiationProjection,
)
from shopman.backstage.projections.notification_receipts import (
    NotificationAttemptProjection,
    NotificationReceiptProjection,
)
from shopman.backstage.projections.order_attention import (
    MenuChannelProjection,
    MenuOutageProjection,
    QueueAwarenessProjection,
    SystemActionProjection,
)
from shopman.backstage.projections.order_history import (
    HistoryFacet,
    HistoryFacetOption,
    OrderHistoryProjection,
    OrderHistoryRowProjection,
)
from shopman.backstage.projections.order_pending import (
    CancelledMoneyProjection,
    OrderPendingActionProjection,
    OrderPendingProjection,
)
from shopman.backstage.projections.order_pricing import OrderDiscountLineProjection
from shopman.backstage.projections.order_promise import (
    OrderPromiseAlternativeProjection,
    OrderPromiseItemProjection,
    OrderPromiseProjection,
)
from shopman.backstage.projections.order_promise_resolution import (
    OrderPromiseChoiceProjection,
    OrderPromiseConcludeProjection,
    OrderPromiseContactProjection,
    OrderPromiseEditLineProjection,
    OrderPromiseNoticeProjection,
    OrderPromiseResolutionProjection,
)
from shopman.backstage.projections.order_queue import (
    AwaitingWorkOrderProjection,
    CancelReasonProjection,
    ContactRequestProjection,
    CourierReturnStopProjection,
    CustomerProfileProjection,
    EquipmentOptionProjection,
    EquipmentOutProjection,
    KitchenProgressProjection,
    KitchenStationProjection,
    OperatorOrderProjection,
    OrderCardProjection,
    RideCandidateProjection,
    TwoZoneQueueProjection,
    UndoProjection,
)
from shopman.backstage.projections.preorders import (
    CounterOrderProjection,
    PreorderCancelProjection,
    PreorderCardProjection,
    PreorderEditProjection,
    PreorderHandOverProjection,
    PreorderRescheduleProjection,
)
from shopman.backstage.services.courier_reminder import CourierReminderProjection
from shopman.shop.projections.types import Action, OrderItemProjection, TimelineEventProjection

#: Generated artifact, relative to the repository root (``BASE_DIR``).
OUTPUT_RELATIVE_PATH = Path("surfaces/orders-nuxt/app/generated/ordersContract.ts")

#: Every dataclass exported to the surface, dependencies first.
CONTRACT_DATACLASSES = (
    CatalogPricePreviewCell,
    CatalogPricePreview,
    CatalogPublicationCell,
    CatalogPublicationSkip,
    CatalogPublicationPreview,
    Action,
    IFoodNegotiationChoice,
    IFoodNegotiationAlternative,
    IFoodNegotiationProjection,
    CatalogSnapshotSummary,
    CatalogProductOption,
    CatalogCurrentBinding,
    CatalogRemoteCategory,
    CatalogCollectionCategory,
    CatalogReviewItem,
    CatalogBindingReviewProjection,
    FeedCollectionRef,
    ChannelPeriodOption,
    ChannelSwitchProjection,
    ManagerOptionProjection,
    MenuboardAutomaticProjection,
    FeedProjection,
    CatalogChannelProjection,
    CollectionOptionProjection,
    FeedBoardProjection,
    ChannelHealthItem,
    ChannelHealthLink,
    ChannelHealthProjection,
    ChannelHealthBoardProjection,
    OrderItemProjection,
    OrderDiscountLineProjection,
    TimelineEventProjection,
    NotificationAttemptProjection,
    NotificationReceiptProjection,
    AwaitingWorkOrderProjection,
    CancelReasonProjection,
    CourierReturnStopProjection,
    EquipmentOptionProjection,
    EquipmentOutProjection,
    RideCandidateProjection,
    ContactRequestProjection,
    CustomerProfileProjection,
    UndoProjection,
    KitchenStationProjection,
    KitchenProgressProjection,
    CourierReminderProjection,
    OrderPromiseAlternativeProjection,
    OrderPromiseItemProjection,
    OrderPromiseProjection,
    OrderPromiseContactProjection,
    OrderPromiseNoticeProjection,
    OrderPromiseEditLineProjection,
    OrderPromiseConcludeProjection,
    OrderPromiseChoiceProjection,
    OrderPromiseResolutionProjection,
    OrderCardProjection,
    PreorderCardProjection,
    PreorderHandOverProjection,
    PreorderCancelProjection,
    PreorderRescheduleProjection,
    PreorderEditProjection,
    CounterOrderProjection,
    OrderPendingActionProjection,
    OrderPendingProjection,
    CancelledMoneyProjection,
    OperatorOrderProjection,
    SystemActionProjection,
    MenuOutageProjection,
    MenuChannelProjection,
    QueueAwarenessProjection,
    TwoZoneQueueProjection,
    CustomerFilterOption,
    CustomerFormOptionProjection,
    CustomerFormOptionsProjection,
    CustomerPriceTierProjection,
    CustomerRowProjection,
    CustomerListProjection,
    CustomerIdentifierProjection,
    CustomerOrderRowProjection,
    CustomerCandidateProjection,
    CustomerAddressProjection,
    CustomerConsentProjection,
    CustomerDetailProjection,
    CustomerGroupOptionProjection,
    CustomerGroupAdvantageProjection,
    CustomerGroupFormOptionsProjection,
    CustomerGroupProjection,
    CustomerGroupListProjection,
    MergeSideProjection,
    MergeMoveProjection,
    MergeFillProjection,
    MergePreviewProjection,
    MergeAuditRowProjection,
    MergeAuditListProjection,
    HistoryFacetOption,
    HistoryFacet,
    OrderHistoryRowProjection,
    OrderHistoryProjection,
    DeliveryPointProjection,
    DeliveryStopProjection,
    DeliveryDriverProjection,
    DeliveryCourierPositionProjection,
    HouseStopActionProjection,
    DeliveryHouseRideProjection,
    DeliveryRideProjection,
    RideSuggestionProjection,
    DeliveryServiceOptionProjection,
    RidePlanProjection,
    FailedRideProjection,
    DeliveriesProjection,
)


def output_path() -> Path:
    return Path(settings.BASE_DIR) / OUTPUT_RELATIVE_PATH


def render_orders_contract_ts() -> str:
    """Render the generated TypeScript contract mirror (deterministic)."""
    return render_contract_module(
        source=(
            "shopman/backstage/projections/order_queue.py"
            " + shopman/shop/projections/types.py + shopman/backstage/projections/catalog.py + shopman/backstage/projections/feeds.py + shopman/backstage/projections/channel_health.py"
            " + shopman/backstage/projections/customers.py + shopman/backstage/projections/preorders.py"
            " + shopman/backstage/projections/customer_groups.py"
            " + shopman/backstage/projections/notification_receipts.py"
            " + shopman/backstage/projections/order_history.py"
            " + shopman/backstage/projections/order_attention.py"
            " + shopman/backstage/projections/deliveries.py"
            " + shopman/backstage/projections/house_rides.py"
            " + shopman/backstage/projections/order_pending.py"
            " + shopman/backstage/projections/order_promise.py"
            " + shopman/backstage/projections/order_promise_resolution.py"
        ),
        command="export_orders_schema",
        dataclasses=CONTRACT_DATACLASSES,
    )


class Command(BaseCommand):
    help = "Generate the order-queue contract mirror (TypeScript) from the projections."

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--check",
            action="store_true",
            help="Exit non-zero if the generated file is stale (do not write).",
        )

    def handle(self, *args, **options) -> None:
        run_contract_export(
            self,
            relative_path=OUTPUT_RELATIVE_PATH,
            rendered=render_orders_contract_ts(),
            check=bool(options.get("check")),
        )
