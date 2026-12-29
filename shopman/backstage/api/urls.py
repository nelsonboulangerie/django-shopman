"""Backstage API URL configuration."""

from __future__ import annotations

from django.urls import path

from shopman.backstage.api.purchase_csv import PurchaseCsvView
from shopman.backstage.api.purchase_supplier_bulk import PurchaseSupplierBulkView
from shopman.shop.eventstream import events as eventstream_view

from .alerts import (
    AlertAckView,
    AlertListView,
    ConciergeHandoffGiveBackView,
    ConciergeVerificationAnswerView,
    ConciergeVerificationPromoteView,
    ConciergeVerificationTakeOverView,
)
from .backup import BackupExportView
from .bi import (
    BIAiView,
    BICashView,
    BIChangeView,
    BIConsumptionProfilesView,
    BICustomersView,
    BIDeliveryCostView,
    BIDeliveryTimingView,
    BIExploreView,
    BIForecastView,
    BIOverShortCarryView,
    BIOverShortView,
    BIPreorderKitchenView,
    BIProductionView,
    BISalesView,
    BIScenariosView,
)
from .catalog import (
    CatalogAiAssistView,
    CatalogBulkPriceView,
    CatalogBulkView,
    CatalogCellsView,
    CatalogCellView,
    CatalogMatrixView,
    CatalogNcmView,
    CatalogProductArchiveView,
    CatalogProductCreateView,
    CatalogProductDetailView,
    CatalogProductDraftView,
    CatalogProductDuplicateView,
    CatalogProductImportView,
    CatalogProductOptionsView,
    CatalogProductPhotoUploadView,
    CatalogProductPhotoView,
    CatalogProductPurchaseView,
    CatalogProductsDuplicateView,
    CatalogProductSheetView,
    CatalogProductView,
    CatalogReorderCollectionsView,
    CatalogReorderItemsView,
    CatalogResyncView,
    CatalogSocialView,
    CatalogSyncStatusView,
)
from .catalog_bindings import (
    CatalogBindingConfirmView,
    CatalogBindingReviewView,
    CatalogCategoryView,
    CatalogSnapshotImportView,
)
from .channel_addons import ChannelAddonsView
from .channel_health import ChannelHealthView
from .customer_groups import CustomerGroupDetailView, CustomerGroupListView, CustomerGroupMembersView
from .customers import (
    CustomerAddressDetailView,
    CustomerAddressListView,
    CustomerBulkView,
    CustomerDetailView,
    CustomerDuplicateView,
    CustomerListView,
    CustomerMergeListView,
    CustomerMergePreviewView,
    CustomerMergeUndoView,
    CustomerMergeView,
)
from .feeds import (
    ChannelAttentionView,
    FeedAutomaticView,
    FeedBoardView,
    FeedCollectionsView,
    FeedRotationView,
    FeedSwitchView,
)
from .house_couriers import (
    HouseCourierRideView,
    HouseCourierShiftView,
    HouseCouriersView,
    HouseRideGestureView,
    HouseRideSlipView,
)
from .hub import HubView
from .ifood_reviews import (
    IFoodReviewDetailView,
    IFoodReviewListView,
    IFoodReviewReplyView,
    IFoodReviewSummaryView,
)
from .ifood_store import (
    IFoodInterruptionDetailView,
    IFoodInterruptionsView,
    IFoodMerchantsView,
    IFoodMerchantView,
    IFoodOpeningHoursView,
    IFoodOpeningHoursWriteView,
    IFoodStoreView,
    IFoodWidgetView,
)
from .incidents import IncidentsView
from .kds import (
    KDSBoardView,
    KDSCustomerStatusView,
    KDSHistoryView,
    KDSIndexView,
    KDSPrintedTicketDoneView,
    KDSPrintedTicketReprintView,
    KDSPrintedTicketScanView,
    KDSStationFollowView,
    KDSStationSeenView,
    KDSStationSettingsView,
    KDSTicketAcknowledgeView,
    KDSTicketChangesSeenView,
    KDSTicketDoneView,
    KDSTicketRecallView,
    KDSTicketStartView,
)
from .marketing import (
    AnnouncementApproveView,
    AnnouncementCancelView,
    AnnouncementDeliveryActionsView,
    AnnouncementDetailV2View,
    AnnouncementDetailView,
    AnnouncementReconcileDeliveriesView,
    AnnouncementRejectView,
    AnnouncementRescheduleView,
    AnnouncementRetryDeliveriesView,
    AnnouncementRewriteView,
    AnnouncementSuggestionDispositionView,
    AnnouncementTemplateDetailView,
    AnnouncementTemplateListView,
    AudienceCountView,
    CampaignBoardV2View,
    CampaignBoardView,
    CampaignDetailView,
    CampaignFireView,
    CampaignHistoryV2View,
    CampaignHistoryView,
    CampaignListView,
    CampaignOptionsView,
    MarketingDecisionQueueView,
    MarketingDualControlView,
    MarketingFreezeView,
    MarketingOfferDetailView,
    MarketingOfferListView,
    MarketingStepUpView,
    MarketingUnfreezeView,
    PlatformsView,
    PreviewView,
    WhatsAppTemplateView,
    WhatsAppTestSendView,
)
from .marketing_seal import (
    MarketingAnnouncementPhotoView,
    MarketingDeviceStepUpOptionsView,
    MarketingDeviceStepUpView,
    MarketingSecondControlRequestView,
    MarketingSecondControlView,
    OperatorPasskeyRegistrationOptionsView,
    OperatorPasskeyRegistrationView,
)
from .notifications import (
    NotificationAcknowledgeView,
    NotificationActionView,
    NotificationListV2View,
    NotificationListView,
    NotificationPushSubscriptionView,
    NotificationReadView,
    NotificationSeenBatchView,
)
from .operation_checklists import (
    OperationChecklistBoardView,
    OperationChecklistCompleteView,
    OperationChecklistStartView,
    OperationTaskCompleteView,
    OperationTaskSuperviseView,
)
from .operations import (
    CourierTicketEscposView,
    DayClosingCountCorrectionView,
    DayClosingNotPickedUpView,
    DayClosingView,
    DeliveriesCountView,
    DeliveriesView,
    DeliveryDriverPhotoView,
    LockedOrderAlertView,
    OperationEpisodeAnswerView,
    OperatorBadgeLostView,
    OperatorEligibleView,
    OperatorLockView,
    OperatorLoginView,
    OperatorLogoutView,
    OperatorPinChangeView,
    OperatorPinResetView,
    OperatorSessionView,
    OperatorUnlockPasswordView,
    OperatorUnlockView,
    OrderAdvanceView,
    OrderAssignView,
    OrderBoardLayoutView,
    OrderCancelView,
    OrderCommentView,
    OrderConfirmView,
    OrderCourierBackView,
    OrderCourierCancelView,
    OrderCourierCloseHereView,
    OrderCourierCustodyView,
    OrderCourierDispatchAgainView,
    OrderCourierDispatchView,
    OrderCourierQuoteView,
    OrderCourierReminderDismissView,
    OrderCourierRideQuoteView,
    OrderCourierRideView,
    OrderCustomerContactResolveView,
    OrderCustomerNoticePreviewView,
    OrderCustomerNoticeView,
    OrderDanfeEscposView,
    OrderDetailView,
    OrderEditPreviewView,
    OrderEditView,
    OrderEquipmentBackView,
    OrderIFoodAcceptRetryView,
    OrderIFoodEvidenceView,
    OrderIFoodHandshakeView,
    OrderNoShowPreviewView,
    OrderNoShowView,
    OrderNotesView,
    OrderPaymentCheckView,
    OrderPromiseResolutionView,
    OrderQueueView,
    OrderRailCountsView,
    OrderRefundPreviewView,
    OrderRefundRetryView,
    OrderRefundView,
    OrderRejectView,
    OrderRequeueFiscalView,
    OrderRescheduleView,
    OrderResendPaymentLinkView,
    OrderRetentionReceiptEscposView,
    OrderReturnPreviewView,
    OrderReturnView,
    OrderSettleDeliveryCashView,
    OrderStationReadyView,
    OrderStationRecallView,
    OrderStationReprintView,
    OrderTicketBatchEscposView,
    OrderTicketBatchView,
    OrderTicketEscposView,
    OrderUnassignView,
    OrderUndoHandoffView,
    OrderUndoReadyView,
    OrderVolumeCheckView,
    OrderVolumesView,
    POSAccountBalancesView,
    POSAccountSettleView,
    POSCancelRecentSaleView,
    POSCardMachineRefundView,
    POSCashCloseView,
    POSCashDrawerBlindView,
    POSCashDrawerBlockView,
    POSCashDrawerLeftOpenView,
    POSCashDrawerLockOffView,
    POSCashDrawerOpenView,
    POSCashDrawerPulseView,
    POSCashDrawerUnlockAttemptView,
    POSCashDrawerUnlockView,
    POSCashOpenView,
    POSCashReceiptView,
    POSCashRefundView,
    POSCashReportView,
    POSChangeRequestCancelView,
    POSChangeRequestServeView,
    POSChangeRequestView,
    POSCloseSaleView,
    POSCustomerContactReleaseView,
    POSCustomerLookupView,
    POSCustomerMergeView,
    POSCustomerProfileView,
    POSCustomerResolveView,
    POSCustomerSearchView,
    POSDanfeEscposView,
    POSDeliveryFeeView,
    POSEmitFiscalView,
    POSManagerApprovalCheckView,
    POSMovementView,
    POSPayAnotherWayView,
    POSPaymentStatusView,
    POSPreorderCounterPixView,
    POSPreorderDetailView,
    POSPreorderEditSessionView,
    POSPreorderHandOverView,
    POSPreorderListView,
    POSPreorderPaymentCheckView,
    POSPreorderRedoTabView,
    POSPreorderSearchView,
    POSPreorderSwapView,
    POSPrintOutcomeView,
    POSRecentSalesView,
    POSResendFiscalEmailView,
    POSResendPaymentLinkView,
    POSReviewSaleView,
    POSSaleReceiptEscposView,
    POSScheduleView,
    POSSendPaymentNoticeView,
    POSTabClearView,
    POSTabCreateView,
    POSTabFireView,
    POSTabMoveLinesView,
    POSTabOpenView,
    POSTabRenameView,
    POSTabReserveNextFreeView,
    POSTabSaveView,
    POSTabUnfireView,
    POSView,
    ProductionBlindCodeAllocationView,
    ProductionBlindMapView,
    ProductionBoardView,
    ProductionForecastView,
    ProductionKDSView,
    ProductionManagementView,
    ProductionMiseEnPlaceView,
    ProductionPurchaseRequestView,
    ProductionQCView,
    ProductionReportsView,
    ProductionShortageAuthorizationView,
    ProductionWeighingView,
    StationProvisionView,
    WorkOrderFinishView,
    WorkOrderFormulaDeviationView,
    WorkOrderOldDoughView,
    WorkOrderOvenArmView,
    WorkOrderOvenConcludeView,
    WorkOrderPlanView,
    WorkOrderQualityCorrectionView,
    WorkOrderQualityReviewBatchView,
    WorkOrderQualityReviewView,
    WorkOrderQuickFinishView,
    WorkOrderStartView,
    WorkOrderVoidView,
)
from .operator_capacity import OperatorCapacityView
from .order_history import OrderHistoryView
from .pos_offline_queue import POSOfflineQueueView
from .pos_settings import POSSettingsView
from .print_jobs import (
    PrintAgentAckView,
    PrintAgentClaimView,
    PrintAgentOriginsView,
    PrintAgentPairView,
    PrintAgentReleaseSourceView,
    PrintAgentReleaseView,
    ProductionPrintJobBrowserResultView,
    ProductionPrintJobConfirmView,
    ProductionPrintJobReprintView,
    ProductionPrintJobRetryView,
    ProductionPrintJobStatusView,
    ProductionWeighingPrintJobCreateView,
)
from .product_promise import CatalogPromiseView, ProductPromiseView
from .production_checklist import ProductionPrepChecklistView
from .purchase import (
    PurchaseBoardView,
    PurchaseConfirmReceiptView,
    PurchaseContactView,
    PurchaseConversionDetailView,
    PurchaseConversionView,
    PurchaseCostBatchView,
    PurchaseCostView,
    PurchaseCountConfirmView,
    PurchaseCountView,
    PurchaseMaterialDetailView,
    PurchaseMaterialDuplicateView,
    PurchaseMaterialView,
    PurchaseMinStockView,
    PurchaseOpeningView,
    PurchaseReceiptVolumesView,
    PurchaseRejectReceiptView,
    PurchaseRequestCancelView,
    PurchaseRequestSendView,
    PurchaseSaleView,
    PurchaseScanInvoiceView,
    PurchaseSupplierContactView,
    PurchaseSupplierDetailView,
    PurchaseSupplierDuplicateView,
    PurchaseSupplierView,
)
from .recipe_book import (
    DailyLimitDecisionView,
    DailyLimitsView,
    FormulaLensView,
    FormulaStandardizeView,
    IngredientOptionsView,
    RecipeBookAccessView,
    RecipeBookListView,
    RecipeCaptureView,
    RecipeCompareView,
    RecipeDuplicateView,
    RecipeEntryView,
    RecipeExecutionView,
    RecipeFavoriteView,
    RecipeReferenceView,
    RecipeReviewQueueView,
    RecipeSheetDuplicateView,
    RecipeSheetInUseView,
    RecipeSheetListView,
    RecipeSheetView,
    RecipeVersionCreateView,
    RecipeVersionPublishView,
    RecipeVersionRatingView,
    RecipeVersionReviewView,
    RecipeVersionView,
)
from .saved_views import SavedViewDetailView, SavedViewListView
from .search import SuiteSearchView
from .seating import POSSeatingView
from .sign_ins import SignInListView
from .support import (
    SupportCapabilitiesView,
    SupportTicketDecisionView,
    SupportTicketDetailView,
    SupportTicketLinkDevView,
    SupportTicketListCreateView,
    SupportTicketMessageView,
    SupportTicketTriageView,
)
from .telemetry import ClientErrorView, ClientPwaUpdateView, MarketingVitalView
from .tenant import OperatorTenantView
from .timer_tags import ProductionTimerTagsView
from .workstations import WorkstationDetailView, WorkstationDeviceView, WorkstationListView

urlpatterns = [
    # Cofre de dados curados — persona GESTOR (perm fina backstage.export_backup)
    path("backup/export/", BackupExportView.as_view(), name="api-backstage-backup-export"),
    # Telemetria — erro de cliente das superfícies de operador (operator-kit)
    path("client-error/", ClientErrorView.as_view(), name="api-backstage-client-error"),
    # Telemetria — troca de versão do app instalado (PWA), relatada no boot seguinte
    path(
        "client-pwa-update/",
        ClientPwaUpdateView.as_view(),
        name="api-backstage-client-pwa-update",
    ),
    path(
        "marketing/telemetry/vital/",
        MarketingVitalView.as_view(),
        name="api-backstage-marketing-vital",
    ),
    # Central — launcher do operador (surfaces/hub-nuxt)
    path("hub/", HubView.as_view(), name="api-backstage-hub"),
    # Busca da suíte: o campo do cabeçalho dos oito apps e a barra da Central
    path("search/", SuiteSearchView.as_view(), name="api-backstage-search"),
    # Rotina diária: configurar e auditar continua no Admin; executar e conferir
    # acontece na superfície do Gestor.
    path(
        "operation-checklists/",
        OperationChecklistBoardView.as_view(),
        name="api-backstage-operation-checklists",
    ),
    path(
        "operation-checklists/start/",
        OperationChecklistStartView.as_view(),
        name="api-backstage-operation-checklists-start",
    ),
    path(
        "operation-checklists/<int:run_id>/complete/",
        OperationChecklistCompleteView.as_view(),
        name="api-backstage-operation-checklists-complete",
    ),
    path(
        "operation-checklists/<int:run_id>/tasks/<int:task_id>/complete/",
        OperationTaskCompleteView.as_view(),
        name="api-backstage-operation-task-complete",
    ),
    path(
        "operation-checklists/<int:run_id>/tasks/<int:task_id>/supervise/",
        OperationTaskSuperviseView.as_view(),
        name="api-backstage-operation-task-supervise",
    ),
    # KDS
    path("kds/", KDSIndexView.as_view(), name="api-backstage-kds-index"),
    path("kds/pickup/", KDSCustomerStatusView.as_view(), name="api-backstage-kds-customer"),
    # Push do painel de retirada: canal público ``pickup-board``, efêmero e de
    # corpo vazio. O painel refaz o GET acima no evento (ADR-016).
    path(
        "kds/pickup/events/",
        eventstream_view,
        {"channels": ["pickup-board"]},
        name="api-backstage-kds-customer-events",
    ),
    path("kds/<slug:ref>/", KDSBoardView.as_view(), name="api-backstage-kds-board"),
    path("kds/<slug:ref>/history/", KDSHistoryView.as_view(), name="api-backstage-kds-history"),
    path("kds/<slug:ref>/seen/", KDSStationSeenView.as_view(), name="api-backstage-kds-station-seen"),
    path("kds/<slug:ref>/settings/", KDSStationSettingsView.as_view(), name="api-backstage-kds-station-settings"),
    path("kds/<slug:ref>/follow/", KDSStationFollowView.as_view(), name="api-backstage-kds-station-follow"),
    path("kds/tickets/<int:ticket_pk>/start/", KDSTicketStartView.as_view(), name="api-backstage-kds-ticket-start"),
    path("kds/tickets/<int:ticket_pk>/done/", KDSTicketDoneView.as_view(), name="api-backstage-kds-ticket-done"),
    path("kds/tickets/<int:ticket_pk>/recall/", KDSTicketRecallView.as_view(), name="api-backstage-kds-ticket-recall"),
    path(
        "kds/tickets/<int:ticket_pk>/changes/seen/",
        KDSTicketChangesSeenView.as_view(),
        name="api-backstage-kds-ticket-changes-seen",
    ),
    path(
        "kds/tickets/<int:ticket_pk>/acknowledge/",
        KDSTicketAcknowledgeView.as_view(),
        name="api-backstage-kds-ticket-acknowledge",
    ),
    path(
        "kds/printed-tickets/scan/",
        KDSPrintedTicketScanView.as_view(),
        name="api-backstage-kds-printed-ticket-scan",
    ),
    path(
        "kds/printed-tickets/<int:ticket_pk>/done/",
        KDSPrintedTicketDoneView.as_view(),
        name="api-backstage-kds-printed-ticket-done",
    ),
    path(
        "kds/printed-tickets/<int:ticket_pk>/reprint/",
        KDSPrintedTicketReprintView.as_view(),
        name="api-backstage-kds-printed-ticket-reprint",
    ),
    # Operations — read views
    path("pos/", POSView.as_view(), name="api-backstage-pos"),
    # PDV › Ajustes › Salão: a planta das mesas, com o registro de cada mudança.
    path("pos/seating/", POSSeatingView.as_view(), name="api-backstage-pos-seating"),
    path("pos/settings/", POSSettingsView.as_view(), name="api-backstage-pos-settings"),
    # A fila de vendas guardadas deste dispositivo, para o fechamento do caixa (DEV-2026-298).
    path("pos/offline-queue/", POSOfflineQueueView.as_view(), name="api-backstage-pos-offline-queue"),
    # Operador (PIN/crachá) — genérico, compartilhado por todas as surfaces (inclui POS)
    path("operator/login/", OperatorLoginView.as_view(), name="api-backstage-operator-login"),
    path("operator/session/", OperatorSessionView.as_view(), name="api-backstage-operator-session"),
    # Nome da casa ("Nelson") para o nome dos PWAs de operador — público, sem sessão
    path("operator/tenant/", OperatorTenantView.as_view(), name="api-backstage-operator-tenant"),
    path("operator/eligible/", OperatorEligibleView.as_view(), name="api-backstage-operator-eligible"),
    path("operator/unlock/", OperatorUnlockView.as_view(), name="api-backstage-operator-unlock"),
    # "Entrar com senha" na trava: só quem não tem PIN; num posto, só o Dono (06/11).
    path(
        "operator/unlock/password/",
        OperatorUnlockPasswordView.as_view(),
        name="api-backstage-operator-unlock-password",
    ),
    path("operator/lock/", OperatorLockView.as_view(), name="api-backstage-operator-lock"),
    # Sair deste dispositivo: encerra a sessão (o vínculo de posto fica).
    path("operator/logout/", OperatorLogoutView.as_view(), name="api-backstage-operator-logout"),
    # "Perdi meu crachá": ativo, pela própria pessoa, sem esperar uso indevido.
    path("operator/badge/lost/", OperatorBadgeLostView.as_view(), name="api-backstage-operator-badge-lost"),
    path("operator/pin/change/", OperatorPinChangeView.as_view(), name="api-backstage-operator-pin-change"),
    path("operator/pin/reset/", OperatorPinResetView.as_view(), name="api-backstage-operator-pin-reset"),
    # Provisionamento da ESTAÇÃO: uma vez por dispositivo, por quem gere operadores.
    path("operator/station/", StationProvisionView.as_view(), name="api-backstage-operator-station"),
    # O cadastro de postos de trabalho (Gestor › Postos), pela mesma permissão.
    path("workstations/", WorkstationListView.as_view(), name="api-backstage-workstations"),
    path("workstations/<slug:ref>/", WorkstationDetailView.as_view(), name="api-backstage-workstation"),
    path(
        "workstations/<slug:ref>/devices/<str:device_id>/",
        WorkstationDeviceView.as_view(),
        name="api-backstage-workstation-device",
    ),
    # Capacidade do contêiner dos apps de operação (BFF operator-kit → /health/capacity)
    path("operator/capacity/", OperatorCapacityView.as_view(), name="api-backstage-operator-capacity"),
    # A antessala da Produção — a MESMA view de `operator/session/`, montada sob o
    # prefixo da Produção.
    #
    # Não é duplicação: é o que torna o prefixo de rota um discriminador COMPLETO.
    # A trava da estação autônoma (`station_trust.is_production_surface`) só
    # resolve a conta do totem sob `/api/v1/backstage/production/`, e a antessala
    # é a primeira coisa que o kiosk pergunta ("estou travado?"). Deixá-la no
    # caminho compartilhado forçaria uma de duas saídas ruins: ou o totem se
    # resolve num caminho que o PDV também usa — e aí o balcão com o mesmo cookie
    # lê `locked: false` com o nome do totem e a pessoa perde a tela de PIN — ou o
    # kiosk lê `locked: true` para sempre e a chave do Admin não liga nada.
    path("production/session/", OperatorSessionView.as_view(), name="api-backstage-production-session"),
    path("production/", ProductionBoardView.as_view(), name="api-backstage-production"),
    path("production/kds/", ProductionKDSView.as_view(), name="api-backstage-production-kds"),
    path("production/qc/", ProductionQCView.as_view(), name="api-backstage-production-qc"),
    path(
        "production/timer-tags/",
        ProductionTimerTagsView.as_view(),
        name="api-backstage-production-timer-tags",
    ),
    path("production/forecast/", ProductionForecastView.as_view(), name="api-backstage-production-forecast"),
    path(
        "production/mise-en-place/",
        ProductionMiseEnPlaceView.as_view(),
        name="api-backstage-production-mise-en-place",
    ),
    path(
        "production/mise-en-place/marks/",
        ProductionPrepChecklistView.as_view(),
        name="api-backstage-production-prep-checklist",
    ),
    path(
        "production/weighing/",
        ProductionWeighingView.as_view(),
        name="api-backstage-production-weighing",
    ),
    path(
        "production/weighing/blind-codes/",
        ProductionBlindCodeAllocationView.as_view(),
        name="api-backstage-production-weighing-blind-codes",
    ),
    path(
        "production/weighing/print-jobs/",
        ProductionWeighingPrintJobCreateView.as_view(),
        name="api-backstage-production-print-job-create",
    ),
    path(
        "production/weighing/print-jobs/<uuid:job_ref>/",
        ProductionPrintJobStatusView.as_view(),
        name="api-backstage-production-print-job",
    ),
    path(
        "production/weighing/print-jobs/<uuid:job_ref>/retry/",
        ProductionPrintJobRetryView.as_view(),
        name="api-backstage-production-print-job-retry",
    ),
    path(
        "production/weighing/print-jobs/<uuid:job_ref>/reprint/",
        ProductionPrintJobReprintView.as_view(),
        name="api-backstage-production-print-job-reprint",
    ),
    path(
        "production/weighing/print-jobs/<uuid:job_ref>/confirm/",
        ProductionPrintJobConfirmView.as_view(),
        name="api-backstage-production-print-job-confirm",
    ),
    path(
        "production/weighing/print-jobs/<uuid:job_ref>/browser-result/",
        ProductionPrintJobBrowserResultView.as_view(),
        name="api-backstage-production-print-job-browser-result",
    ),
    path("print-agent/pair/", PrintAgentPairView.as_view(), name="api-backstage-print-agent-pair"),
    path("print-agent/jobs/claim/", PrintAgentClaimView.as_view(), name="api-backstage-print-agent-claim"),
    path("print-agent/release/", PrintAgentReleaseView.as_view(), name="api-backstage-print-agent-release"),
    path("print-agent/origins/", PrintAgentOriginsView.as_view(), name="api-backstage-print-agent-origins"),
    path(
        "print-agent/release/source/",
        PrintAgentReleaseSourceView.as_view(),
        name="api-backstage-print-agent-release-source",
    ),
    path(
        "print-agent/jobs/<uuid:job_ref>/ack/",
        PrintAgentAckView.as_view(),
        name="api-backstage-print-agent-ack",
    ),
    # Produção — persona GESTOR (perm fina backstage.view_production_reports)
    path(
        "production/reports/",
        ProductionReportsView.as_view(),
        name="api-backstage-production-reports",
    ),
    path(
        "production/management/",
        ProductionManagementView.as_view(),
        name="api-backstage-production-management",
    ),
    path(
        "production/weighing/blind-map/",
        ProductionBlindMapView.as_view(),
        name="api-backstage-production-blind-map",
    ),
    # Inventário de receitas (RECIPE-INVENTORY-PLAN §8) — app de Produção, telas /recipes.
    # As rotas fixas vêm ANTES de recipes/<slug:ref>/: "lens" também é um slug válido.
    path("recipes/access/", RecipeBookAccessView.as_view(), name="api-backstage-recipes-access"),
    path("recipes/lens/", FormulaLensView.as_view(), name="api-backstage-recipes-lens"),
    path("recipes/standardize/", FormulaStandardizeView.as_view(), name="api-backstage-recipes-standardize"),
    path("recipes/compare/", RecipeCompareView.as_view(), name="api-backstage-recipes-compare"),
    path("recipes/reference/", RecipeReferenceView.as_view(), name="api-backstage-recipes-reference"),
    path("recipes/ingredients/", IngredientOptionsView.as_view(), name="api-backstage-recipes-ingredients"),
    path("recipes/capture/", RecipeCaptureView.as_view(), name="api-backstage-recipes-capture"),
    path("recipes/", RecipeBookListView.as_view(), name="api-backstage-recipes"),
    # A fila de conferência: rota fixa ANTES de recipes/<slug:ref>/ ("review" também é slug).
    path("recipes/review/", RecipeReviewQueueView.as_view(), name="api-backstage-recipes-review"),
    path("recipes/limits/", DailyLimitsView.as_view(), name="api-backstage-recipes-limits"),
    path("recipes/limits/<slug:ref>/", DailyLimitDecisionView.as_view(), name="api-backstage-recipes-limit"),
    # Ficha de execução: rotas fixas ANTES de recipes/<slug:ref>/ ("sheets" também é slug).
    path("recipes/sheets/", RecipeSheetListView.as_view(), name="api-backstage-recipe-sheets"),
    path("recipes/sheets/<slug:ref>/", RecipeSheetView.as_view(), name="api-backstage-recipe-sheet"),
    path(
        "recipes/sheets/<slug:ref>/duplicate/",
        RecipeSheetDuplicateView.as_view(),
        name="api-backstage-recipe-sheet-duplicate",
    ),
    path("recipes/<slug:ref>/", RecipeEntryView.as_view(), name="api-backstage-recipe"),
    path("recipes/<slug:ref>/duplicate/", RecipeDuplicateView.as_view(), name="api-backstage-recipe-duplicate"),
    path("recipes/<slug:ref>/execution/", RecipeExecutionView.as_view(), name="api-backstage-recipe-execution"),
    path("recipes/<slug:ref>/sheet-in-use/", RecipeSheetInUseView.as_view(), name="api-backstage-recipe-sheet-in-use"),
    path("recipes/<slug:ref>/favorite/", RecipeFavoriteView.as_view(), name="api-backstage-recipe-favorite"),
    path("recipes/<slug:ref>/versions/", RecipeVersionCreateView.as_view(), name="api-backstage-recipe-versions"),
    path("recipes/<slug:ref>/versions/<int:number>/", RecipeVersionView.as_view(), name="api-backstage-recipe-version"),
    path(
        "recipes/<slug:ref>/versions/<int:number>/review/",
        RecipeVersionReviewView.as_view(),
        name="api-backstage-recipe-version-review",
    ),
    path(
        "recipes/<slug:ref>/versions/<int:number>/rating/",
        RecipeVersionRatingView.as_view(),
        name="api-backstage-recipe-version-rating",
    ),
    path(
        "recipes/<slug:ref>/versions/<int:number>/publish/",
        RecipeVersionPublishView.as_view(),
        name="api-backstage-recipe-version-publish",
    ),
    # Compras — recebimento/reposição sobre Buyman + Stockman.
    path("purchase/", PurchaseBoardView.as_view(), name="api-backstage-purchase"),
    path(
        "purchase/receipts/scan-invoice/",
        PurchaseScanInvoiceView.as_view(),
        name="api-backstage-purchase-scan-invoice",
    ),
    path(
        "purchase/receipts/confirm/",
        PurchaseConfirmReceiptView.as_view(),
        name="api-backstage-purchase-confirm-receipt",
    ),
    path(
        "purchase/receipts/volumes/",
        PurchaseReceiptVolumesView.as_view(),
        name="api-backstage-purchase-receipt-volumes",
    ),
    path(
        "purchase/receipts/reject/",
        PurchaseRejectReceiptView.as_view(),
        name="api-backstage-purchase-reject-receipt",
    ),
    path("purchase/costs/", PurchaseCostView.as_view(), name="api-backstage-purchase-costs"),
    path(
        "purchase/costs/batch/",
        PurchaseCostBatchView.as_view(),
        name="api-backstage-purchase-costs-batch",
    ),
    path(
        "purchase/materials/min-stock/",
        PurchaseMinStockView.as_view(),
        name="api-backstage-purchase-min-stock",
    ),
    path(
        "purchase/materials/<str:material_sku>/sale/",
        PurchaseSaleView.as_view(),
        name="api-backstage-purchase-sale",
    ),
    path(
        "purchase/materials/<str:material_sku>/opening/",
        PurchaseOpeningView.as_view(),
        name="api-backstage-purchase-opening",
    ),
    # Cadastro da Base. A ordem importa: `min-stock` e os subgestos de um SKU
    # vêm antes do detalhe, senão "min-stock" casaria com <material_sku>.
    path("purchase/<str:entity>/csv/", PurchaseCsvView.as_view(), name="api-backstage-purchase-csv"),
    path("purchase/materials/", PurchaseMaterialView.as_view(), name="api-backstage-purchase-materials"),
    path(
        "purchase/materials/<str:material_sku>/duplicate/",
        PurchaseMaterialDuplicateView.as_view(),
        name="api-backstage-purchase-material-duplicate",
    ),
    path(
        "purchase/materials/<str:material_sku>/",
        PurchaseMaterialDetailView.as_view(),
        name="api-backstage-purchase-material",
    ),
    path("purchase/suppliers/batch/", PurchaseSupplierBulkView.as_view(), name="api-backstage-purchase-supplier-bulk"),
    path("purchase/suppliers/", PurchaseSupplierView.as_view(), name="api-backstage-purchase-suppliers"),
    path(
        "purchase/suppliers/<str:ref>/duplicate/",
        PurchaseSupplierDuplicateView.as_view(),
        name="api-backstage-purchase-supplier-duplicate",
    ),
    path(
        "purchase/suppliers/<str:ref>/contacts/",
        PurchaseSupplierContactView.as_view(),
        name="api-backstage-purchase-supplier-contacts",
    ),
    path(
        "purchase/suppliers/<str:ref>/",
        PurchaseSupplierDetailView.as_view(),
        name="api-backstage-purchase-supplier",
    ),
    path(
        "purchase/contacts/<int:contact_id>/",
        PurchaseContactView.as_view(),
        name="api-backstage-purchase-contact",
    ),
    path(
        "purchase/conversions/<int:conversion_id>/",
        PurchaseConversionDetailView.as_view(),
        name="api-backstage-purchase-conversion",
    ),
    # Contagem de insumos — auditoria de estoque, restrita a gestor/dono.
    path("purchase/count/", PurchaseCountView.as_view(), name="api-backstage-purchase-count"),
    path(
        "purchase/count/confirm/",
        PurchaseCountConfirmView.as_view(),
        name="api-backstage-purchase-count-confirm",
    ),
    path(
        "purchase/conversions/",
        PurchaseConversionView.as_view(),
        name="api-backstage-purchase-conversions",
    ),
    path(
        "purchase/requests/<str:material_sku>/send/",
        PurchaseRequestSendView.as_view(),
        name="api-backstage-purchase-request-send",
    ),
    path(
        "purchase/requests/<str:material_sku>/cancel/",
        PurchaseRequestCancelView.as_view(),
        name="api-backstage-purchase-request-cancel",
    ),
    # B.I. — persona gestor (perm fina backstage.view_bi, ADR-021)
    path("bi/production/", BIProductionView.as_view(), name="api-backstage-bi-production"),
    path("bi/ai/", BIAiView.as_view(), name="api-backstage-bi-ai"),
    path("bi/delivery-cost/", BIDeliveryCostView.as_view(), name="api-backstage-bi-delivery-cost"),
    path("bi/delivery-timing/", BIDeliveryTimingView.as_view(), name="api-backstage-bi-delivery-timing"),
    path("bi/preorder-kitchen/", BIPreorderKitchenView.as_view(), name="api-backstage-bi-preorder-kitchen"),
    path("bi/over-short/", BIOverShortView.as_view(), name="api-backstage-bi-over-short"),
    path("bi/over-short/carry/", BIOverShortCarryView.as_view(), name="api-backstage-bi-over-short-carry"),
    path("bi/sales/", BISalesView.as_view(), name="api-backstage-bi-sales"),
    path("bi/cash/", BICashView.as_view(), name="api-backstage-bi-cash"),
    path("bi/customers/", BICustomersView.as_view(), name="api-backstage-bi-customers"),
    path("bi/explore/", BIExploreView.as_view(), name="api-backstage-bi-explore"),
    path(
        "bi/consumption-profiles/",
        BIConsumptionProfilesView.as_view(),
        name="api-backstage-bi-consumption-profiles",
    ),
    path("bi/forecast/", BIForecastView.as_view(), name="api-backstage-bi-forecast"),
    path("bi/change/", BIChangeView.as_view(), name="api-backstage-bi-change"),
    # Leituras salvas (favoritos do painel de filtros), por pessoa e por tela; o B.I.
    # guarda os cenários do explorador aqui (``bi``/``explore``).
    path("saved-views/", SavedViewListView.as_view(), name="api-backstage-saved-views"),
    path("saved-views/<int:pk>/", SavedViewDetailView.as_view(), name="api-backstage-saved-view"),
    path("bi/scenarios/", BIScenariosView.as_view(), name="api-backstage-bi-scenarios"),
    path("closing/", DayClosingView.as_view(), name="api-backstage-closing"),
    path("closing/not-picked-up/", DayClosingNotPickedUpView.as_view(), name="api-backstage-closing-not-picked-up"),
    path(
        "closing/count-correction/",
        DayClosingCountCorrectionView.as_view(),
        name="api-backstage-closing-count-correction",
    ),
    path(
        "closing/episodes/<int:episode_id>/",
        OperationEpisodeAnswerView.as_view(),
        name="api-backstage-closing-episode",
    ),
    path("orders/", OrderQueueView.as_view(), name="api-backstage-orders"),
    # A arrumação das colunas do Gestor neste posto (SUITE-UX §16).
    # ⚠️ ANTES de `orders/<str:ref>/…`: `board-layout` casaria com `<str:ref>`.
    path("orders/board-layout/", OrderBoardLayoutView.as_view(), name="api-backstage-order-board-layout"),
    path("orders/locked-alert/", LockedOrderAlertView.as_view(), name="api-backstage-locked-order-alert"),
    path("orders/rail-counts/", OrderRailCountsView.as_view(), name="api-backstage-order-rail-counts"),
    path("deliveries/", DeliveriesView.as_view(), name="api-backstage-deliveries"),
    path("deliveries/count/", DeliveriesCountView.as_view(), name="api-backstage-deliveries-count"),
    # Os entregadores da casa: quem leva, enviar a corrida e a escala de hoje (M3, #2526).
    path("deliveries/couriers/", HouseCouriersView.as_view(), name="api-backstage-house-couriers"),
    path("deliveries/couriers/ride/", HouseCourierRideView.as_view(), name="api-backstage-house-courier-ride"),
    path("deliveries/couriers/<str:ref>/shift/", HouseCourierShiftView.as_view(),
         name="api-backstage-house-courier-shift"),
    # A via impressa da rota, com o QR do link (#2406). ANTES do gesto: "slip" casaria com <gesture>.
    path("deliveries/couriers/rides/<str:ride>/slip/", HouseRideSlipView.as_view(),
         name="api-backstage-house-ride-slip"),
    # Os gestos do balcão na corrida da casa (M3b, #2898): depart, deliver, resend, release.
    path("deliveries/couriers/rides/<str:ride>/<str:gesture>/", HouseRideGestureView.as_view(),
         name="api-backstage-house-ride-gesture"),
    path("deliveries/<str:ride>/driver-photo/", DeliveryDriverPhotoView.as_view(),
         name="api-backstage-delivery-driver-photo"),
    # A loja no iFood: status conferido + pausa do gestor (menu de mais opções).
    path("ifood/store/", IFoodStoreView.as_view(), name="api-backstage-ifood-store"),
    path("ifood/widget/", IFoodWidgetView.as_view(), name="api-backstage-ifood-widget"),
    path("ifood/merchants/", IFoodMerchantsView.as_view(), name="api-backstage-ifood-merchants"),
    path("ifood/merchant/", IFoodMerchantView.as_view(), name="api-backstage-ifood-merchant"),
    path("ifood/interruptions/", IFoodInterruptionsView.as_view(), name="api-backstage-ifood-interruptions"),
    path(
        "ifood/interruptions/<str:interruption_id>/",
        IFoodInterruptionDetailView.as_view(),
        name="api-backstage-ifood-interruption",
    ),
    path("ifood/opening-hours/", IFoodOpeningHoursView.as_view(), name="api-backstage-ifood-opening-hours"),
    path(
        "ifood/opening-hours/write/",
        IFoodOpeningHoursWriteView.as_view(),
        name="api-backstage-ifood-opening-hours-write",
    ),
    # Avaliações dos clientes no iFood (módulo Review). `summary/` ANTES de `<id>/`.
    path("ifood/reviews/", IFoodReviewListView.as_view(), name="api-backstage-ifood-reviews"),
    path("ifood/reviews/summary/", IFoodReviewSummaryView.as_view(), name="api-backstage-ifood-review-summary"),
    path("ifood/reviews/<str:review_id>/", IFoodReviewDetailView.as_view(), name="api-backstage-ifood-review"),
    path(
        "ifood/reviews/<str:review_id>/reply/",
        IFoodReviewReplyView.as_view(),
        name="api-backstage-ifood-review-reply",
    ),
    # Catalog matrix (produto × superfície)
    path(
        "catalog/channels/<str:ref>/review/",
        CatalogBindingReviewView.as_view(),
        name="api-backstage-catalog-binding-review",
    ),
    path(
        "catalog/channels/<str:ref>/snapshots/",
        CatalogSnapshotImportView.as_view(),
        name="api-backstage-catalog-snapshot-import",
    ),
    path(
        "catalog/channels/<str:ref>/bindings/",
        CatalogBindingConfirmView.as_view(),
        name="api-backstage-catalog-binding-confirm",
    ),
    path(
        "catalog/channels/<str:ref>/categories/",
        CatalogCategoryView.as_view(),
        name="api-backstage-catalog-category",
    ),
    path(
        "catalog/channels/<str:ref>/addons/",
        ChannelAddonsView.as_view(),
        name="api-backstage-catalog-addons",
    ),
    # Clientes do Gestor. `merge/` e `merges/` antes de `<ref>/`: um ref nunca
    # se chama "merge", mas a ordem não deveria depender disso.
    path("customers/", CustomerListView.as_view(), name="api-backstage-customers"),
    path("customers/bulk/", CustomerBulkView.as_view(), name="api-backstage-customers-bulk"),
    path("customers/groups/", CustomerGroupListView.as_view(), name="api-backstage-customer-groups"),
    path("customers/groups/<str:ref>/", CustomerGroupDetailView.as_view(), name="api-backstage-customer-group-detail"),
    path(
        "customers/groups/<str:ref>/members/",
        CustomerGroupMembersView.as_view(),
        name="api-backstage-customer-group-members",
    ),
    path("customers/merge/preview/", CustomerMergePreviewView.as_view(), name="api-backstage-customers-merge-preview"),
    path("customers/merge/", CustomerMergeView.as_view(), name="api-backstage-customers-merge"),
    path("customers/merges/", CustomerMergeListView.as_view(), name="api-backstage-customers-merges"),
    path(
        "customers/merges/<str:audit_id>/undo/",
        CustomerMergeUndoView.as_view(),
        name="api-backstage-customers-merge-undo",
    ),
    path("customers/<str:ref>/", CustomerDetailView.as_view(), name="api-backstage-customer-detail"),
    path(
        "customers/<str:ref>/duplicate/",
        CustomerDuplicateView.as_view(),
        name="api-backstage-customer-duplicate",
    ),
    path(
        "customers/<str:ref>/addresses/",
        CustomerAddressListView.as_view(),
        name="api-backstage-customer-addresses",
    ),
    path(
        "customers/<str:ref>/addresses/<int:address_id>/",
        CustomerAddressDetailView.as_view(),
        name="api-backstage-customer-address-detail",
    ),
    path("catalog/", CatalogMatrixView.as_view(), name="api-backstage-catalog"),
    path("catalog/cell/", CatalogCellView.as_view(), name="api-backstage-catalog-cell"),
    path("catalog/cells/", CatalogCellsView.as_view(), name="api-backstage-catalog-cells"),
    path("catalog/products/archive/", CatalogProductArchiveView.as_view(), name="api-backstage-catalog-products-archive"),
    path("catalog/products/options/", CatalogProductOptionsView.as_view(), name="api-backstage-catalog-products-options"),
    path("catalog/products/sheet/", CatalogProductSheetView.as_view(), name="api-backstage-catalog-products-sheet"),
    path("catalog/products/duplicate/", CatalogProductsDuplicateView.as_view(), name="api-backstage-catalog-products-duplicate"),
    path("catalog/product/", CatalogProductView.as_view(), name="api-backstage-catalog-product"),
    # ⚠️ ANTES de `catalog/product/<str:sku>/`: `create` e `duplicate` casariam com `<str:sku>`.
    path("catalog/product/create/", CatalogProductCreateView.as_view(), name="api-backstage-catalog-product-create"),
    path("catalog/product/duplicate/", CatalogProductDuplicateView.as_view(), name="api-backstage-catalog-product-duplicate"),
    path("catalog/product/draft/", CatalogProductDraftView.as_view(), name="api-backstage-catalog-product-draft"),
    path("catalog/product/import/", CatalogProductImportView.as_view(), name="api-backstage-catalog-product-import"),
    path("catalog/product/photo/", CatalogProductPhotoView.as_view(), name="api-backstage-catalog-product-photo"),
    path("catalog/product/photo/upload/", CatalogProductPhotoUploadView.as_view(), name="api-backstage-catalog-product-photo-upload"),
    path("catalog/product/<str:sku>/", CatalogProductDetailView.as_view(), name="api-backstage-catalog-product-detail"),
    path(
        "catalog/product/<str:sku>/purchase/",
        CatalogProductPurchaseView.as_view(),
        name="api-backstage-catalog-product-purchase",
    ),
    path("catalog/ncm/<str:ncm>/", CatalogNcmView.as_view(), name="api-backstage-catalog-ncm"),
    path("catalog/bulk/", CatalogBulkView.as_view(), name="api-backstage-catalog-bulk"),
    path("catalog/bulk-price/", CatalogBulkPriceView.as_view(), name="api-backstage-catalog-bulk-price"),
    path(
        "catalog/reorder-collections/",
        CatalogReorderCollectionsView.as_view(),
        name="api-backstage-catalog-reorder-collections",
    ),
    path("catalog/reorder-items/", CatalogReorderItemsView.as_view(), name="api-backstage-catalog-reorder-items"),
    path("catalog/sync-status/", CatalogSyncStatusView.as_view(), name="api-backstage-catalog-sync-status"),
    path("catalog/resync/", CatalogResyncView.as_view(), name="api-backstage-catalog-resync"),
    path("catalog/social/", CatalogSocialView.as_view(), name="api-backstage-catalog-social"),
    path("catalog/ai-assist/", CatalogAiAssistView.as_view(), name="api-backstage-catalog-ai-assist"),
    # A promessa do catálogo (WP-FICHA-DE-PRODUTO-E-PROMESSA bloco C): leitura de
    # frescor dos fatos que vêm da ficha. Persona GESTOR, e só leitura.
    path("catalog/promise/", CatalogPromiseView.as_view(), name="api-backstage-catalog-promise"),
    path("catalog/promise/<str:sku>/", ProductPromiseView.as_view(), name="api-backstage-catalog-promise-detail"),
    # Feeds (menuboard/Google/Meta)
    path("feeds/", FeedBoardView.as_view(), name="api-backstage-feeds"),
    path("feeds/switch/", FeedSwitchView.as_view(), name="api-backstage-feeds-switch"),
    path("channels/attention/", ChannelAttentionView.as_view(), name="api-backstage-channels-attention"),
    path("feeds/collections/", FeedCollectionsView.as_view(), name="api-backstage-feeds-collections"),
    path("feeds/rotation/", FeedRotationView.as_view(), name="api-backstage-feeds-rotation"),
    path("feeds/automatic/", FeedAutomaticView.as_view(), name="api-backstage-feeds-automatic"),
    # O checklist vivo de cada canal (o que falta para funcionar, e onde resolve).
    path("channels/health/", ChannelHealthView.as_view(), name="api-backstage-channel-health"),
    path("incidents/", IncidentsView.as_view(), name="api-backstage-incidents"),
    # Histórico do Gestor: pedidos fechados, filtrados no servidor.
    # ⚠️ ANTES de `orders/<str:ref>/…`: `history` casaria com `<str:ref>`.
    path("orders/history/", OrderHistoryView.as_view(), name="api-backstage-order-history"),
    # Order tickets (Via Pedido) — o lote do que a tela das Encomendas mostra.
    # ⚠️ ANTES de `orders/<str:ref>/…`: `tickets` casaria com `<str:ref>`.
    path("orders/tickets/", OrderTicketBatchView.as_view(), name="api-backstage-order-tickets"),
    path(
        "orders/tickets/escpos/",
        OrderTicketBatchEscposView.as_view(),
        name="api-backstage-order-tickets-escpos",
    ),
    # Orders — operator actions
    # Antes do detalhe: "volume-check" não é ref de pedido.
    path("orders/volume-check/", OrderVolumeCheckView.as_view(), name="api-backstage-order-volume-check"),
    path("orders/courier-ride/", OrderCourierRideView.as_view(), name="api-backstage-order-courier-ride"),
    path("orders/courier-ride/quote/", OrderCourierRideQuoteView.as_view(),
         name="api-backstage-order-courier-ride-quote"),
    path("orders/<str:ref>/", OrderDetailView.as_view(), name="api-backstage-order-detail"),
    path(
        "orders/<str:ref>/payment/check/",
        OrderPaymentCheckView.as_view(),
        name="api-backstage-order-payment-check",
    ),
    path(
        "orders/<str:ref>/ticket-escpos/",
        OrderTicketEscposView.as_view(),
        name="api-backstage-order-ticket-escpos",
    ),
    path(
        "orders/<str:ref>/retention-receipt-escpos/",
        OrderRetentionReceiptEscposView.as_view(),
        name="api-backstage-order-retention-receipt-escpos",
    ),
    path(
        "orders/<str:ref>/danfe-escpos/",
        OrderDanfeEscposView.as_view(),
        name="api-backstage-order-danfe-escpos",
    ),
    path(
        "orders/<str:ref>/courier-ticket-escpos/",
        CourierTicketEscposView.as_view(),
        name="api-backstage-order-courier-ticket-escpos",
    ),
    path("orders/<str:ref>/advance/", OrderAdvanceView.as_view(), name="api-backstage-order-advance"),
    path("orders/<str:ref>/undo-handoff/", OrderUndoHandoffView.as_view(), name="api-backstage-order-undo-handoff"),
    path("orders/<str:ref>/undo-ready/", OrderUndoReadyView.as_view(), name="api-backstage-order-undo-ready"),
    path("orders/<str:ref>/confirm/", OrderConfirmView.as_view(), name="api-backstage-order-confirm"),
    path(
        "orders/<str:ref>/ifood-handshake-evidence/",
        OrderIFoodEvidenceView.as_view(),
        name="api-backstage-order-ifood-handshake-evidence",
    ),
    path(
        "orders/<str:ref>/ifood-handshake/",
        OrderIFoodHandshakeView.as_view(),
        name="api-backstage-order-ifood-handshake",
    ),
    path(
        "orders/<str:ref>/ifood-accept-retry/",
        OrderIFoodAcceptRetryView.as_view(),
        name="api-backstage-order-ifood-accept-retry",
    ),
    path("orders/<str:ref>/reject/", OrderRejectView.as_view(), name="api-backstage-order-reject"),
    path("orders/<str:ref>/cancel/", OrderCancelView.as_view(), name="api-backstage-order-cancel"),
    path("orders/<str:ref>/return/", OrderReturnView.as_view(), name="api-backstage-order-return"),
    path("orders/<str:ref>/return/preview/", OrderReturnPreviewView.as_view(), name="api-backstage-order-return-preview"),
    path(
        "orders/<str:ref>/promise-resolution/",
        OrderPromiseResolutionView.as_view(),
        name="api-backstage-order-promise-resolution",
    ),
    path("orders/<str:ref>/no-show/", OrderNoShowView.as_view(), name="api-backstage-order-no-show"),
    path("orders/<str:ref>/no-show/preview/", OrderNoShowPreviewView.as_view(), name="api-backstage-order-no-show-preview"),
    path("orders/<str:ref>/refund-retry/", OrderRefundRetryView.as_view(), name="api-backstage-order-refund-retry"),
    path("orders/<str:ref>/refund/", OrderRefundView.as_view(), name="api-backstage-order-refund"),
    path("orders/<str:ref>/refund/preview/", OrderRefundPreviewView.as_view(), name="api-backstage-order-refund-preview"),
    path(
        "orders/<str:ref>/settle-delivery-cash/",
        OrderSettleDeliveryCashView.as_view(),
        name="api-backstage-order-settle-delivery-cash",
    ),
    # A maquininha voltou com o entregador: fecha a custódia dela no pedido.
    path(
        "orders/<str:ref>/equipment-back/", OrderEquipmentBackView.as_view(), name="api-backstage-order-equipment-back"
    ),
    path("orders/<str:ref>/courier-back/", OrderCourierBackView.as_view(), name="api-backstage-order-courier-back"),
    path("orders/<str:ref>/courier-close-here/", OrderCourierCloseHereView.as_view(), name="api-backstage-order-courier-close-here"),
    path("orders/<str:ref>/courier-custody/", OrderCourierCustodyView.as_view(), name="api-backstage-order-courier-custody"),
    path(
        "orders/<str:ref>/requeue-fiscal/", OrderRequeueFiscalView.as_view(), name="api-backstage-order-requeue-fiscal"
    ),
    path(
        "orders/<str:ref>/resend-payment-link/",
        OrderResendPaymentLinkView.as_view(),
        name="api-backstage-order-resend-payment-link",
    ),
    path("orders/<str:ref>/reschedule/", OrderRescheduleView.as_view(), name="api-backstage-order-reschedule"),
    path(
        "orders/<str:ref>/customer-notice/",
        OrderCustomerNoticeView.as_view(),
        name="api-backstage-order-customer-notice",
    ),
    path(
        "orders/<str:ref>/customer-notice/preview/",
        OrderCustomerNoticePreviewView.as_view(),
        name="api-backstage-order-customer-notice-preview",
    ),
    path("orders/<str:ref>/edit/", OrderEditView.as_view(), name="api-backstage-order-edit"),
    path("orders/<str:ref>/edit/preview/", OrderEditPreviewView.as_view(), name="api-backstage-order-edit-preview"),
    path("orders/<str:ref>/notes/", OrderNotesView.as_view(), name="api-backstage-order-notes"),
    path("orders/<str:ref>/volumes/", OrderVolumesView.as_view(), name="api-backstage-order-volumes"),
    path(
        "orders/<str:ref>/courier-dispatch/",
        OrderCourierDispatchView.as_view(),
        name="api-backstage-order-courier-dispatch",
    ),
    path(
        "orders/<str:ref>/courier-dispatch-again/",
        OrderCourierDispatchAgainView.as_view(),
        name="api-backstage-order-courier-dispatch-again",
    ),
    path(
        "orders/<str:ref>/courier-reminder-dismiss/",
        OrderCourierReminderDismissView.as_view(),
        name="api-backstage-order-courier-reminder-dismiss",
    ),
    path("orders/<str:ref>/station-ready/", OrderStationReadyView.as_view(), name="api-backstage-order-station-ready"),
    path("orders/<str:ref>/station-recall/", OrderStationRecallView.as_view(), name="api-backstage-order-station-recall"),
    path(
        "orders/<str:ref>/station-reprint/",
        OrderStationReprintView.as_view(),
        name="api-backstage-order-station-reprint",
    ),
    path(
        "orders/<str:ref>/courier-cancel/", OrderCourierCancelView.as_view(), name="api-backstage-order-courier-cancel"
    ),
    path("orders/<str:ref>/courier-quote/", OrderCourierQuoteView.as_view(), name="api-backstage-order-courier-quote"),
    path("orders/<str:ref>/assign/", OrderAssignView.as_view(), name="api-backstage-order-assign"),
    path("orders/<str:ref>/unassign/", OrderUnassignView.as_view(), name="api-backstage-order-unassign"),
    path("orders/<str:ref>/comment/", OrderCommentView.as_view(), name="api-backstage-order-comment"),
    path(
        "orders/<str:ref>/customer-contact/resolve/",
        OrderCustomerContactResolveView.as_view(),
        name="api-backstage-order-customer-contact-resolve",
    ),
    # Operator alerts
    path("alerts/", AlertListView.as_view(), name="api-backstage-alerts"),
    path("alerts/<int:pk>/ack/", AlertAckView.as_view(), name="api-backstage-alert-ack"),
    # "Vou verificar" da Concierge: a equipe responde a pergunta do cliente, ou assume.
    path(
        "alerts/<int:pk>/concierge-verification/answer/",
        ConciergeVerificationAnswerView.as_view(),
        name="api-backstage-alert-concierge-verification-answer",
    ),
    path(
        "alerts/<int:pk>/concierge-verification/take-over/",
        ConciergeVerificationTakeOverView.as_view(),
        name="api-backstage-alert-concierge-verification-take-over",
    ),
    # #3578: a conversa com a equipe volta à Concierge pelo cartão do handoff.
    path(
        "alerts/<int:pk>/concierge-handoff/give-back/",
        ConciergeHandoffGiveBackView.as_view(),
        name="api-backstage-alert-concierge-handoff-give-back",
    ),
    # WP-15: a pergunta respondida vira rascunho de pergunta frequente (não publicado).
    path(
        "alerts/<int:pk>/concierge-verification/promote-faq/",
        ConciergeVerificationPromoteView.as_view(),
        name="api-backstage-alert-concierge-verification-promote-faq",
    ),
    # Suporte (helpdesk interno)
    path(
        "support/capabilities/",
        SupportCapabilitiesView.as_view(),
        name="api-backstage-support-capabilities",
    ),
    path(
        "support/tickets/",
        SupportTicketListCreateView.as_view(),
        name="api-backstage-support-tickets",
    ),
    path(
        "support/tickets/<str:ref>/",
        SupportTicketDetailView.as_view(),
        name="api-backstage-support-ticket",
    ),
    path(
        "support/tickets/<str:ref>/messages/",
        SupportTicketMessageView.as_view(),
        name="api-backstage-support-ticket-messages",
    ),
    path(
        "support/tickets/<str:ref>/triage/",
        SupportTicketTriageView.as_view(),
        name="api-backstage-support-ticket-triage",
    ),
    path(
        "support/tickets/<str:ref>/decision/",
        SupportTicketDecisionView.as_view(),
        name="api-backstage-support-ticket-decision",
    ),
    path(
        "support/tickets/<str:ref>/link-dev/",
        SupportTicketLinkDevView.as_view(),
        name="api-backstage-support-ticket-link-dev",
    ),
    # Notificações PESSOAIS (vs. alerts, que são da loja): o gestor recebe o
    # pedido de aprovação onde estiver. Push pelo canal SSE ``user-<id>``.
    # O histórico de acessos da PRÓPRIA conta (a trilha de todos é a tela de
    # Auditoria no Admin). É para onde o aviso de acesso aponta.
    path("sign-ins/", SignInListView.as_view(), name="api-backstage-sign-ins"),
    path("notifications/", NotificationListView.as_view(), name="api-backstage-notifications"),
    path(
        "notifications/push/",
        NotificationPushSubscriptionView.as_view(),
        name="api-backstage-notifications-push",
    ),
    path("notifications/v2/", NotificationListV2View.as_view(), name="api-backstage-notifications-v2"),
    path(
        "notifications/v2/seen/",
        NotificationSeenBatchView.as_view(),
        name="api-backstage-notifications-v2-seen",
    ),
    path(
        "notifications/<int:pk>/read/",
        NotificationReadView.as_view(),
        name="api-backstage-notification-read",
    ),
    path(
        "notifications/<int:pk>/acknowledge/",
        NotificationAcknowledgeView.as_view(),
        name="api-backstage-notification-acknowledge",
    ),
    path(
        "notifications/<int:pk>/action/",
        NotificationActionView.as_view(),
        name="api-backstage-notification-action",
    ),
    # Marketing operacional: capabilities por ação; abrir o app não publica.
    path("marketing/", CampaignBoardView.as_view(), name="api-backstage-marketing"),
    path("marketing/v2/", CampaignBoardV2View.as_view(), name="api-backstage-marketing-v2"),
    path(
        "marketing/decisions/",
        MarketingDecisionQueueView.as_view(),
        name="api-backstage-marketing-decisions",
    ),
    path(
        "marketing/v2/announcements/<int:pk>/",
        AnnouncementDetailV2View.as_view(),
        name="api-backstage-marketing-v2-announcement",
    ),
    path(
        "marketing/v2/history/",
        CampaignHistoryV2View.as_view(),
        name="api-backstage-marketing-v2-history",
    ),
    path("marketing/audience/count/", AudienceCountView.as_view(), name="api-backstage-marketing-audience-count"),
    path("marketing/history/", CampaignHistoryView.as_view(), name="api-backstage-marketing-history"),
    path("marketing/options/", CampaignOptionsView.as_view(), name="api-backstage-marketing-options"),
    path("marketing/offers/", MarketingOfferListView.as_view(), name="api-backstage-marketing-offers"),
    path(
        "marketing/offers/<slug:ref>/",
        MarketingOfferDetailView.as_view(),
        name="api-backstage-marketing-offer",
    ),
    path("marketing/security/step-up/", MarketingStepUpView.as_view(), name="api-backstage-marketing-step-up"),
    path(
        "marketing/security/dual-control/",
        MarketingDualControlView.as_view(),
        name="api-backstage-marketing-dual-control",
    ),
    path("marketing/security/freeze/", MarketingFreezeView.as_view(), name="api-backstage-marketing-freeze"),
    path("marketing/security/unfreeze/", MarketingUnfreezeView.as_view(), name="api-backstage-marketing-unfreeze"),
    path("marketing/platforms/", PlatformsView.as_view(), name="api-backstage-marketing-platforms"),
    path("marketing/preview/", PreviewView.as_view(), name="api-backstage-marketing-preview"),
    path("marketing/rules/", CampaignListView.as_view(), name="api-backstage-marketing-rules"),
    path("marketing/rules/<int:pk>/", CampaignDetailView.as_view(), name="api-backstage-marketing-rule"),
    path("marketing/rules/<int:pk>/fire/", CampaignFireView.as_view(), name="api-backstage-marketing-fire"),
    path("marketing/whatsapp-template/", WhatsAppTemplateView.as_view(), name="api-backstage-marketing-wa-template"),
    path(
        "marketing/whatsapp-template/test/",
        WhatsAppTestSendView.as_view(),
        name="api-backstage-marketing-whatsapp-test",
    ),
    path("marketing/templates/", AnnouncementTemplateListView.as_view(), name="api-backstage-marketing-templates"),
    path(
        "marketing/templates/<int:pk>/",
        AnnouncementTemplateDetailView.as_view(),
        name="api-backstage-marketing-template",
    ),
    path(
        "marketing/announcements/<int:pk>/",
        AnnouncementDetailView.as_view(),
        name="api-backstage-marketing-announcement",
    ),
    path(
        "marketing/announcements/<int:pk>/approve/",
        AnnouncementApproveView.as_view(),
        name="api-backstage-marketing-approve",
    ),
    path(
        "marketing/announcements/<int:pk>/reject/",
        AnnouncementRejectView.as_view(),
        name="api-backstage-marketing-reject",
    ),
    path(
        "marketing/announcements/<int:pk>/photo/",
        MarketingAnnouncementPhotoView.as_view(),
        name="api-backstage-marketing-announcement-photo",
    ),
    path(
        "marketing/security/device/register/options/",
        OperatorPasskeyRegistrationOptionsView.as_view(),
        name="api-backstage-marketing-device-register-options",
    ),
    path(
        "marketing/security/device/register/",
        OperatorPasskeyRegistrationView.as_view(),
        name="api-backstage-marketing-device-register",
    ),
    path(
        "marketing/security/device/options/",
        MarketingDeviceStepUpOptionsView.as_view(),
        name="api-backstage-marketing-device-options",
    ),
    path(
        "marketing/security/device/",
        MarketingDeviceStepUpView.as_view(),
        name="api-backstage-marketing-device",
    ),
    path(
        "marketing/security/second-control/request/",
        MarketingSecondControlRequestView.as_view(),
        name="api-backstage-marketing-second-control-request",
    ),
    path(
        "marketing/security/second-control/<str:ref>/",
        MarketingSecondControlView.as_view(),
        name="api-backstage-marketing-second-control",
    ),
    path(
        "marketing/announcements/<int:pk>/cancel/",
        AnnouncementCancelView.as_view(),
        name="api-backstage-marketing-cancel",
    ),
    path(
        "marketing/announcements/<int:pk>/reschedule/",
        AnnouncementRescheduleView.as_view(),
        name="api-backstage-marketing-reschedule",
    ),
    path(
        "marketing/announcements/<int:pk>/delivery-actions/",
        AnnouncementDeliveryActionsView.as_view(),
        name="api-backstage-marketing-delivery-actions",
    ),
    path(
        "marketing/announcements/<int:pk>/retry-deliveries/",
        AnnouncementRetryDeliveriesView.as_view(),
        name="api-backstage-marketing-retry-deliveries",
    ),
    path(
        "marketing/announcements/<int:pk>/reconcile-deliveries/",
        AnnouncementReconcileDeliveriesView.as_view(),
        name="api-backstage-marketing-reconcile-deliveries",
    ),
    path(
        "marketing/announcements/<int:pk>/rewrite/",
        AnnouncementRewriteView.as_view(),
        name="api-backstage-marketing-rewrite",
    ),
    path(
        "marketing/announcements/<int:pk>/suggestions/<uuid:ref>/disposition/",
        AnnouncementSuggestionDispositionView.as_view(),
        name="api-backstage-marketing-suggestion-disposition",
    ),
    # Production — work order actions
    path("production/plan/", WorkOrderPlanView.as_view(), name="api-backstage-wo-plan"),
    path("production/<int:wo_id>/start/", WorkOrderStartView.as_view(), name="api-backstage-wo-start"),
    path(
        "production/<int:wo_id>/old-dough/",
        WorkOrderOldDoughView.as_view(),
        name="api-backstage-wo-old-dough",
    ),
    path(
        "production/<int:wo_id>/formula-deviation/",
        WorkOrderFormulaDeviationView.as_view(),
        name="api-backstage-wo-formula-deviation",
    ),
    path("production/<int:wo_id>/finish/", WorkOrderFinishView.as_view(), name="api-backstage-wo-finish"),
    path(
        "production/quality-review/batch/",
        WorkOrderQualityReviewBatchView.as_view(),
        name="api-backstage-wo-quality-review-batch",
    ),
    path(
        "production/<int:wo_id>/quality-review/",
        WorkOrderQualityReviewView.as_view(),
        name="api-backstage-wo-quality-review",
    ),
    path(
        "production/<int:wo_id>/quality-correction/",
        WorkOrderQualityCorrectionView.as_view(),
        name="api-backstage-wo-quality-correction",
    ),
    path("production/quick-finish/", WorkOrderQuickFinishView.as_view(), name="api-backstage-wo-quick-finish"),
    path(
        "production/purchase-request/",
        ProductionPurchaseRequestView.as_view(),
        name="api-backstage-production-purchase-request",
    ),
    path(
        "production/shortage-authorization/",
        ProductionShortageAuthorizationView.as_view(),
        name="api-backstage-production-shortage-authorization",
    ),
    path("production/<int:wo_id>/void/", WorkOrderVoidView.as_view(), name="api-backstage-wo-void"),
    # Forno — o timer do kiosk declara; o servidor carimba (ADR-021 §4)
    path("production/<int:wo_id>/oven/arm/", WorkOrderOvenArmView.as_view(), name="api-backstage-wo-oven-arm"),
    path(
        "production/<int:wo_id>/oven/conclude/",
        WorkOrderOvenConcludeView.as_view(),
        name="api-backstage-wo-oven-conclude",
    ),
    # POS — cash session actions
    path("pos/cash/open/", POSCashOpenView.as_view(), name="api-backstage-pos-cash-open"),
    path("pos/cash/close/", POSCashCloseView.as_view(), name="api-backstage-pos-cash-close"),
    path("pos/cash/movement/", POSMovementView.as_view(), name="api-backstage-pos-cash-movement"),
    path("pos/cash/report/", POSCashReportView.as_view(), name="api-backstage-pos-cash-report"),
    path("pos/cash/drawer-open/", POSCashDrawerOpenView.as_view(), name="api-backstage-pos-cash-drawer-open"),
    path(
        "pos/cash/drawer-pulse/<uuid:ref>/",
        POSCashDrawerPulseView.as_view(),
        name="api-backstage-pos-cash-drawer-pulse",
    ),
    # A trava vive no PDV (é ele que lê a gaveta); o destrave passa aqui para
    # ficar no livro com quem liberou.
    path(
        "pos/cash/drawer-unlock-attempt/",
        POSCashDrawerUnlockAttemptView.as_view(),
        name="api-backstage-pos-cash-drawer-unlock-attempt",
    ),
    path(
        "pos/cash/drawer-left-open/",
        POSCashDrawerLeftOpenView.as_view(),
        name="api-backstage-pos-cash-drawer-left-open",
    ),
    path("pos/cash/drawer-block/", POSCashDrawerBlockView.as_view(), name="api-backstage-pos-cash-drawer-block"),
    path("pos/cash/drawer-blind/", POSCashDrawerBlindView.as_view(), name="api-backstage-pos-cash-drawer-blind"),
    path("pos/cash/drawer-lock-off/", POSCashDrawerLockOffView.as_view(), name="api-backstage-pos-cash-drawer-lock-off"),
    path("pos/cash/drawer-unlock/", POSCashDrawerUnlockView.as_view(), name="api-backstage-pos-cash-drawer-unlock"),
    # Cancelar não é devolver: o dinheiro de venda cancelada sai pela gaveta de
    # quem devolve, com PIN, e só então Payman e livro registram.
    path("pos/cash/refund/<str:order_ref>/", POSCashRefundView.as_view(), name="api-backstage-pos-cash-refund"),
    path(
        "pos/card-machine-refund/<str:order_ref>/",
        POSCardMachineRefundView.as_view(),
        name="api-backstage-pos-card-machine-refund",
    ),
    # Conta na casa: quem deve quanto, e o acerto (em dinheiro entra na gaveta aberta).
    path("pos/accounts/", POSAccountBalancesView.as_view(), name="api-backstage-pos-accounts"),
    path(
        "pos/accounts/<str:customer_ref>/settle/",
        POSAccountSettleView.as_view(),
        name="api-backstage-pos-account-settle",
    ),
    # Pedido de troco: o dinheiro não anda, o troco vem até o balcão. Net zero —
    # nenhuma destas rotas cria movimento nem mexe no esperado do fechamento.
    path(
        "pos/cash/change-request/",
        POSChangeRequestView.as_view(),
        name="api-backstage-pos-change-request",
    ),
    path(
        "pos/cash/change-request/<str:request_ref>/serve/",
        POSChangeRequestServeView.as_view(),
        name="api-backstage-pos-change-request-serve",
    ),
    path(
        "pos/cash/change-request/<str:request_ref>/cancel/",
        POSChangeRequestCancelView.as_view(),
        name="api-backstage-pos-change-request-cancel",
    ),
    path(
        "pos/cash/entry/<int:entry_id>/receipt/",
        POSCashReceiptView.as_view(),
        name="api-backstage-pos-cash-receipt",
    ),
    # POS — tab (comanda) lifecycle
    path("pos/tabs/", POSTabCreateView.as_view(), name="api-backstage-pos-tab-create"),
    path("pos/tabs/next-free/", POSTabReserveNextFreeView.as_view(), name="api-backstage-pos-tab-next-free"),
    path("pos/tabs/<str:tab_ref>/open/", POSTabOpenView.as_view(), name="api-backstage-pos-tab-open"),
    path("pos/tabs/save/", POSTabSaveView.as_view(), name="api-backstage-pos-tab-save"),
    path("pos/tabs/rename/", POSTabRenameView.as_view(), name="api-backstage-pos-tab-rename"),
    path("pos/tabs/move-lines/", POSTabMoveLinesView.as_view(), name="api-backstage-pos-tab-move-lines"),
    path("pos/tabs/fire/", POSTabFireView.as_view(), name="api-backstage-pos-tab-fire"),
    path("pos/tabs/unfire/", POSTabUnfireView.as_view(), name="api-backstage-pos-tab-unfire"),
    path("pos/tabs/<str:session_key>/clear/", POSTabClearView.as_view(), name="api-backstage-pos-tab-clear"),
    path("pos/sale/review/", POSReviewSaleView.as_view(), name="api-backstage-pos-review-sale"),
    path("pos/sale/close/", POSCloseSaleView.as_view(), name="api-backstage-pos-close-sale"),
    path("pos/schedule/", POSScheduleView.as_view(), name="api-backstage-pos-schedule"),
    path("pos/delivery-fee/", POSDeliveryFeeView.as_view(), name="api-backstage-pos-delivery-fee"),
    path("pos/recent-sales/", POSRecentSalesView.as_view(), name="api-backstage-pos-recent-sales"),
    path("pos/preorders/", POSPreorderListView.as_view(), name="api-backstage-pos-preorders"),
    # ⚠️ ANTES de `pos/preorders/<str:ref>/`: `search` casaria com o ref.
    path("pos/preorders/search/", POSPreorderSearchView.as_view(), name="api-backstage-pos-preorder-search"),
    path("pos/preorders/<str:ref>/", POSPreorderDetailView.as_view(), name="api-backstage-pos-preorder-detail"),
    path("pos/preorders/<str:ref>/swap/", POSPreorderSwapView.as_view(), name="api-backstage-pos-preorder-swap"),
    path(
        "pos/preorders/<str:ref>/payment/check/",
        POSPreorderPaymentCheckView.as_view(),
        name="api-backstage-pos-preorder-payment-check",
    ),
    path(
        "pos/preorders/<str:ref>/hand-over/",
        POSPreorderHandOverView.as_view(),
        name="api-backstage-pos-preorder-hand-over",
    ),
    path(
        "pos/preorders/<str:ref>/pix/",
        POSPreorderCounterPixView.as_view(),
        name="api-backstage-pos-preorder-counter-pix",
    ),
    path(
        "pos/preorders/<str:ref>/edit-session/",
        POSPreorderEditSessionView.as_view(),
        name="api-backstage-pos-preorder-edit-session",
    ),
    path(
        "pos/preorders/<str:ref>/redo-tab/",
        POSPreorderRedoTabView.as_view(),
        name="api-backstage-pos-preorder-redo-tab",
    ),
    path("pos/orders/<str:ref>/danfe-escpos/", POSDanfeEscposView.as_view(), name="api-backstage-pos-danfe-escpos"),
    path("pos/orders/<str:ref>/print-outcome/", POSPrintOutcomeView.as_view(), name="api-backstage-pos-print-outcome"),
    path(
        "pos/orders/<str:ref>/receipt-escpos/",
        POSSaleReceiptEscposView.as_view(),
        name="api-backstage-pos-receipt-escpos",
    ),
    path(
        "pos/orders/<str:ref>/resend-fiscal-email/",
        POSResendFiscalEmailView.as_view(),
        name="api-backstage-pos-resend-fiscal-email",
    ),
    path("pos/orders/<str:ref>/emit-fiscal/", POSEmitFiscalView.as_view(), name="api-backstage-pos-emit-fiscal"),
    path(
        "pos/orders/<str:ref>/resend-payment-link/",
        POSResendPaymentLinkView.as_view(),
        name="api-backstage-pos-resend-payment-link",
    ),
    path(
        "pos/orders/<str:ref>/pay-another-way/",
        POSPayAnotherWayView.as_view(),
        name="api-backstage-pos-pay-another-way",
    ),
    path(
        "pos/orders/<str:ref>/send-payment-notice/",
        POSSendPaymentNoticeView.as_view(),
        name="api-backstage-pos-send-payment-notice",
    ),
    path("pos/sale/recent/cancel/", POSCancelRecentSaleView.as_view(), name="api-backstage-pos-cancel-recent-sale"),
    path("pos/payment/<str:ref>/status/", POSPaymentStatusView.as_view(), name="api-backstage-pos-payment-status"),
    path("pos/customer/lookup/", POSCustomerLookupView.as_view(), name="api-backstage-pos-customer-lookup"),
    path("pos/customer/search/", POSCustomerSearchView.as_view(), name="api-backstage-pos-customer-search"),
    path("pos/customer/resolve/", POSCustomerResolveView.as_view(), name="api-backstage-pos-customer-resolve"),
    path(
        "pos/manager-approval/check/",
        POSManagerApprovalCheckView.as_view(),
        name="api-backstage-pos-manager-approval-check",
    ),
    path("pos/customer/merge/", POSCustomerMergeView.as_view(), name="api-backstage-pos-customer-merge"),
    path(
        "pos/customer/contact/release/",
        POSCustomerContactReleaseView.as_view(),
        name="api-backstage-pos-customer-contact-release",
    ),
    path(
        "pos/customer/<str:ref>/profile/", POSCustomerProfileView.as_view(), name="api-backstage-pos-customer-profile"
    ),
]
