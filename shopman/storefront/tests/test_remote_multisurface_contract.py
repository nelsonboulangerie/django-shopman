from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
REMOTE_MATRIX = REPO_ROOT / "docs" / "reference" / "remote-order-e2e-matrix.md"
REMOTE_PLAN = REPO_ROOT / "docs" / "plans" / "completed" / "REMOTE-MULTISURFACE-PLAN.md"
PARITY_CONTRACT = REPO_ROOT / "docs" / "reference" / "storefront-surface-parity-contract.md"
MANYCHAT_ADR = REPO_ROOT / "docs" / "decisions" / "adr-009-whatsapp-via-manychat.md"
HEADLESS_ADR = REPO_ROOT / "docs" / "decisions" / "adr-012-headless-surface-contract.md"
HEADLESS_CONTRACT = REPO_ROOT / "docs" / "reference" / "headless-surface-contract.md"
REMOTE_MUTATION_CONTRACT = REPO_ROOT / "docs" / "reference" / "remote-mutation-contract.md"
REMOTE_RUNBOOK = REPO_ROOT / "docs" / "runbooks" / "pedido-remoto-preso.md"
NUXT_TYPES = REPO_ROOT / "surfaces" / "storefront-nuxt" / "app" / "types" / "shopman.ts"
NUXT_TRACKING_PAGE = REPO_ROOT / "surfaces" / "storefront-nuxt" / "app" / "pages" / "pedido" / "[ref]" / "index.vue"
NUXT_CHECKOUT_FLOW = REPO_ROOT / "surfaces" / "storefront-nuxt" / "app" / "utils" / "checkoutFlow.ts"
NUXT_TERMS_PAGE = REPO_ROOT / "surfaces" / "storefront-nuxt" / "app" / "pages" / "termos.vue"
NUXT_PAYMENT_BLOCK = REPO_ROOT / "surfaces" / "storefront-nuxt" / "app" / "components" / "PaymentBlock.vue"

ORDER_STATUSES = {
    "new",
    "accepted",
    "preparing",
    "ready",
    "dispatched",
    "delivered",
    "completed",
    "cancelled",
    "returned",
}

PAYMENT_STATUSES = {
    "pending",
    "authorized",
    "captured",
    "failed",
    "cancelled",
    "refunded",
}

REMOTE_SCENARIOS = {
    "REMOTE-PICKUP-CASH-IMMEDIATE",
    "REMOTE-PICKUP-PIX-AT-COMMIT",
    "REMOTE-PICKUP-PIX-POST-COMMIT",
    "REMOTE-DELIVERY-CARD-AUTH",
    "REMOTE-DELIVERY-EXTERNAL-MARKETPLACE",
    "REMOTE-WA-PREORDER-PLANNED",
    "REMOTE-WA-ACCESS-LINK-CHECKOUT",
    "REMOTE-OOS-RECOVERY",
    "REMOTE-LOW-STOCK-HOLD",
    "REMOTE-HOLD-EXPIRED",
    "REMOTE-PAYMENT-TIMEOUT",
    "REMOTE-CANCEL-ALLOWED",
    "REMOTE-CANCEL-BLOCKED",
    "REMOTE-RATING",
    "REMOTE-REORDER",
    "REMOTE-POS-COUNTER",
}


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_remote_e2e_matrix_declares_channels_surfaces_and_scenarios():
    matrix = _read(REMOTE_MATRIX)

    for token in [
        "Orderman",
        "Payman",
        "Stockman",
        "Guestman",
        "Doorman",
        "ChannelConfig",
        "Directives",
        "Nuxt",
        "Ionic",
        "ManyChat",
        "Django/Penguin",
        "`web`",
        "`whatsapp`",
        "`mobile`",
        "`pdv`",
        "`ifood`/marketplace",
    ]:
        assert token in matrix

    for scenario in REMOTE_SCENARIOS:
        assert scenario in matrix

    for required_dimension in [
        "pickup",
        "delivery",
        "cash",
        "pix",
        "card",
        "external",
        "at_commit",
        "post_commit",
        "immediate",
        "manual",
        "auto_confirm",
        "auto_cancel",
        "available",
        "low_stock",
        "unavailable",
        "planned",
        "payment.timeout",
        "AccessLink",
        "reorder",
        "rating",
    ]:
        assert required_dimension in matrix


def test_remote_docs_name_core_as_canon_and_django_penguin_as_reference_only():
    matrix = _read(REMOTE_MATRIX)
    plan = _read(REMOTE_PLAN)
    contract = _read(PARITY_CONTRACT)

    for doc in [matrix, plan, contract]:
        assert "Django/Penguin" in doc
        assert re.search(r"Django/Penguin.+n[aã]o (?:e )?(?:o )?canon", doc, flags=re.IGNORECASE | re.DOTALL)

    for token in [
        "Orderman",
        "Payman",
        "Stockman",
        "Guestman",
        "Doorman",
        "ChannelConfig",
        "Directives",
        "services",
        "projections",
    ]:
        assert token in matrix
        assert token in plan
        assert token in contract

    forbidden_claims = [
        "Django/Penguin e canonico",
        "Django/Penguin e a fonte canonica",
        "Django/Penguin e a superficie canonica",
        "fonte canonica anterior",
    ]
    for forbidden in forbidden_claims:
        assert forbidden not in matrix
        assert forbidden not in plan
        assert forbidden not in contract


def test_manychat_contract_allows_rendering_shopman_data_but_not_authoritative_rules():
    adr = _read(MANYCHAT_ADR)
    matrix = _read(REMOTE_MATRIX)
    plan = _read(REMOTE_PLAN)

    for doc in [adr, matrix, plan]:
        assert "ManyChat" in doc
        assert "Shopman" in doc

    assert "não significa que o bot não possa" in adr
    assert "não pode ser a fonte de verdade" in adr
    assert "ManyChat coleta intenção" in adr
    assert "Shopman resolve preço" in adr
    assert "projection/resposta retornada por Shopman" in adr
    assert "regra" in adr
    assert "autoritativa de preço, estoque, disponibilidade" in adr

    for doc in [matrix, plan]:
        lower_doc = doc.lower()
        assert any(phrase in lower_doc for phrase in ["nao pode", "nao colocar", "nao criar"])
        assert "pricing" in doc
        assert "stock" in doc
        assert "payment gate" in doc
        assert "lifecycle" in doc


def test_core_status_and_projection_contracts_cover_remote_intermediate_states():
    order_model = _read(REPO_ROOT / "packages" / "orderman" / "shopman" / "orderman" / "models" / "order.py")
    payment_model = _read(REPO_ROOT / "packages" / "payman" / "shopman" / "payman" / "models" / "intent.py")
    # Post data/presentation cut: derived states + deadline fields live in the
    # data Projection; next_event/recovery/active_notification in the storefront
    # Presentation. The contract spans both.
    tracking = (
        _read(REPO_ROOT / "shopman" / "shop" / "projections" / "order_tracking.py")
        + _read(REPO_ROOT / "shopman" / "storefront" / "presentation" / "order_tracking.py")
    )
    for status in ORDER_STATUSES:
        assert f'"{status}"' in order_model

    for status in PAYMENT_STATUSES:
        assert f'"{status}"' in payment_model

    # A cascata unificada (PAYMENT-TRACKING-MERGE): a antiga tela de pagamento
    # virou os degraus de pagamento do próprio acompanhamento.
    for derived_state in [
        "payment_pix_ready",
        "payment_card_ready",
        "payment_retry",
        "payment_authorized",
        "payment_preparing",
        "payment_expired",
        "store_closed",
        "store_checking",
        "payment_confirmed",
        "ready_delivery",
        "ready_pickup",
    ]:
        assert derived_state in tracking

    # Uma projeção só depois da fusão: os campos de deadline/ações do pagamento
    # passaram a viver no próprio acompanhamento.
    for projection_field in [
        "deadline_at",
        "deadline_kind",
        "deadline_action",
        "requires_active_notification",
        "actions",
    ]:
        assert projection_field in tracking


def test_storefront_copy_fact_contract_covers_waitlist_and_card_authorization():
    parity = _read(PARITY_CONTRACT)
    payment_contract = _read(REPO_ROOT / "docs" / "reference" / "payment-contracts.md")
    tracking_projection = _read(REPO_ROOT / "shopman" / "shop" / "projections" / "order_tracking.py")
    tracking_presentation = _read(REPO_ROOT / "shopman" / "storefront" / "presentation" / "order_tracking.py")
    copy_defaults = _read(REPO_ROOT / "shopman" / "shop" / "omotenashi" / "copy.py")

    for token in [
        "COPY-WAITLIST-001",
        "COPY-PAYMENT-AUTH-001",
        "fulfillment_wait_kind",
        "planned_batch",
        "preorder",
    ]:
        assert token in parity + tracking_projection + tracking_presentation

    for token in [
        # O filtro da fila deixou de ser literal em cada leitor e virou UMA
        # constante (``waitlist.WAITLIST_HOLD_FILTER``): "isto é fila?" pede o
        # carimbo E o lote, e a resposta não pode divergir entre as telas.
        "WAITLIST_HOLD_FILTER",
        "expires_at__isnull=True",
        "HoldStatus.PENDING",
        "HoldStatus.CONFIRMED",
    ]:
        assert token in tracking_projection

    waitlist_service = _read(REPO_ROOT / "shopman" / "shop" / "services" / "waitlist.py")
    for token in ["metadata__planned", "quant__isnull"]:
        assert token in waitlist_service, (
            "a fila se reconhece pelo carimbo E pelo lote — sem a segunda metade, "
            "reserva de demanda volta a ler como fila"
        )

    assert "pending → authorized → captured" in payment_contract
    assert "TRACKING_CARD_AUTHORIZED_WAITLIST_MESSAGE_UNTIL" in tracking_presentation
    assert "TRACKING_CARD_AUTHORIZED_WAITLIST_MESSAGE_NO_DATE" in tracking_presentation
    assert "Cartão autorizado. Acompanhe o pedido por aqui." in copy_defaults
    assert "Cartão autorizado. Pedido aceito; acompanhe o andamento por aqui." in copy_defaults
    assert "Sua reserva está na fila de espera." in copy_defaults
    assert "TRACKING_CARD_AUTHORIZED_WAITLIST_MESSAGE_ACCEPTED" in tracking_presentation
    checked_copy = tracking_presentation + copy_defaults
    assert "Estamos finalizando o pagamento." not in checked_copy
    assert "você não precisa fazer mais nada" not in checked_copy
    assert "Cartão autorizado; agora é só aguardar a confirmação do estabelecimento." not in checked_copy


def test_storefront_operational_copy_guardrails_cover_payment_prep_and_fulfillment_context():
    parity = _read(PARITY_CONTRACT)
    copy_defaults = _read(REPO_ROOT / "shopman" / "shop" / "omotenashi" / "copy.py")
    tracking_presentation = _read(REPO_ROOT / "shopman" / "storefront" / "presentation" / "order_tracking.py")
    checkout_flow = _read(NUXT_CHECKOUT_FLOW)
    terms_page = _read(NUXT_TERMS_PAGE)
    payment_block = _read(NUXT_PAYMENT_BLOCK)
    checked_source = "\n".join([copy_defaults, tracking_presentation, checkout_flow, terms_page, payment_block])

    for contract_id in [
        "COPY-PIX-001",
        "COPY-PAYMENT-ACTION-001",
        "COPY-FULFILLMENT-CONTEXT-001",
        "COPY-LIVE-STATUS-001",
    ]:
        assert contract_id in parity

    for required in [
        "Pague com o Pix abaixo. A confirmação do Pix é automática; acompanhe os próximos passos por aqui.",
        "Pedido aceito. Pague com o Pix abaixo. A confirmação do Pix é automática; acompanhe os próximos passos por aqui.",
        "Pague com o Pix abaixo para confirmar sua encomenda para {when}.",
        "Quando o Pix for confirmado, atualizamos esta tela automaticamente.",
        "O prazo para pagar começa quando o código aparecer.",
        "Finalize no ambiente seguro para autorizar o cartão e acompanhar o pedido por aqui.",
        "Finalize no ambiente seguro para seguir com o pedido aceito.",
        "Finalize no ambiente seguro para garantir sua encomenda para {when}.",
        "Pagamento recebido. A loja confirma {until} e avisa por aqui. Se não puder, devolvemos o valor.",
        "Sua encomenda é para {when}.",
        "Pague ao receber",
        "Acompanhe o status do pedido em tempo real.",
        "Assim que a confirmação chegar, atualizamos esta tela.",
        "copy.pix_pending_note",
        "copy.pix_auto_update_note",
    ]:
        assert required in checked_source

    for forbidden in [
        "Use o código abaixo e começamos a preparar.",
        "Finalize no ambiente seguro e começamos a preparar.",
        "Já vamos começar o preparo.",
        "Acompanhe o preparo em tempo real.",
        "confirmação automática assim que o pagamento chega",
        "Conclua o pagamento no nosso ambiente seguro. A confirmação é automática.",
        "Aprovação na hora",
        "Pague na entrega",
        "Finalize no ambiente seguro. Depois da autorização, aguarde a confirmação do estabelecimento.",
        "fila da fornada",
        "Use o código Pix abaixo. Depois do pagamento, aguarde a confirmação do estabelecimento.",
        "mostramos aqui a resposta do estabelecimento",
        "Pague com o Pix abaixo. A confirmação é automática",
        "Pague com o Pix abaixo, a confirmação é automática",
        "Use o código Pix abaixo para seguir com o pedido aceito.",
        "Assim que o pagamento cair",
        "Preparando seu Pix",
        "gateway responder",
    ]:
        assert forbidden not in checked_source


def test_nuxt_tracking_contract_consumes_status_as_backend_string_not_surface_union():
    """A superfície consome o status do backend como string e nunca inventa
    uma união própria de estados — labels/promise vêm da projection."""
    types = _read(NUXT_TYPES)
    tracking_page = _read(NUXT_TRACKING_PAGE)

    assert "export interface TrackingResponse" in types
    tracking_response = types[types.index("export interface TrackingResponse"):]
    tracking_response = tracking_response[:tracking_response.index("\n}", 1)]
    assert "status: string" in tracking_response

    forbidden_surface_statuses = {
        "awaiting_payment",
        "awaiting_confirmation",
        "out_for_delivery",
        "fulfilled",
        "payment_pending_status",
    }
    source = tracking_response + "\n" + tracking_page
    for forbidden in forbidden_surface_statuses:
        assert forbidden not in source


def test_manychat_conversation_api_is_thin_projection_adapter():
    urls = _read(REPO_ROOT / "shopman" / "storefront" / "api" / "urls.py")
    api = _read(REPO_ROOT / "shopman" / "storefront" / "api" / "conversation.py")
    serializer = _read(REPO_ROOT / "shopman" / "storefront" / "api" / "serializers.py")
    conversation = _read(REPO_ROOT / "shopman" / "shop" / "services" / "conversation.py")

    assert 'path("orders/<str:ref>/conversation/"' in urls
    assert "OrderConversationView" in urls
    assert "build_order_conversation(order, channel_ref=channel_ref, access_mode=access_mode)" in api
    # Título e frase são a apresentação da loja (a mesma da página /pedido); a
    # projeção de conversa carrega só o dado.
    assert "build_order_tracking(order, access_mode=access_mode).promise" in api
    assert "RemoteConversationSerializer(" in api
    assert "RemoteConversationSerializer" in serializer
    remote_conversation_serializer = serializer.split("class RemoteConversationSerializer", 1)[1].split(
        "\nclass ", 1
    )[0]
    assert "can_cancel = serializers.BooleanField" not in remote_conversation_serializer

    assert "OrderTrackingProjection" not in conversation
    # Fusão PAYMENT-TRACKING-MERGE: uma verdade só. A conversa lê o promise do
    # próprio acompanhamento (que já carrega o pagamento), sem projeção à parte.
    assert "order_tracking.build_tracking" in conversation
    assert "payment_status.build_payment" not in conversation
    assert "resolve_channel_policy" in conversation
    assert "cancel_order" in conversation
    assert "rate_order" in conversation


def test_headless_surface_contract_crystallizes_projection_actions_vocabulary():
    adr = _read(HEADLESS_ADR)
    contract = _read(HEADLESS_CONTRACT)
    parity = _read(PARITY_CONTRACT)
    mutation_contract = _read(REMOTE_MUTATION_CONTRACT)
    docs_index = _read(REPO_ROOT / "docs" / "README.md")

    for doc in [adr, contract]:
        assert "Projection com Actions" in doc
        assert "InteractionContext -> Projection -> canonical node(actions[]) -> Action -> Intent -> Mutation -> Projection" in doc
        assert "ChannelPolicyResolution" in doc
        assert "insumo interno" in doc
        assert "Nao existe compatibilidade aberta" in doc
        assert "Recovery" in doc
        assert "Omotenashi" in doc
        assert "Django/Penguin" in doc
        assert "nao e canon" in doc

    assert "Projection com Actions resolvidas pelo backend" in parity
    assert "policy crua" in parity
    assert "nenhuma policy crua como contrato publico" in parity
    assert "Mutation idempotente e o unico nome canonico" in parity
    assert "Nao existe compatibilidade aberta" in parity

    assert "Remote Mutation Contract" in mutation_contract
    assert "Mutations remotas" in mutation_contract
    assert "Nao existe compatibilidade aberta" in mutation_contract

    assert "adr-012-headless-surface-contract.md" in docs_index
    assert "headless-surface-contract.md" in docs_index


def test_remote_mutation_contract_requires_idempotent_sensitive_mutations():
    mutation_contract = _read(REMOTE_MUTATION_CONTRACT)
    remote_mutations = _read(REPO_ROOT / "shopman" / "shop" / "services" / "remote_mutations.py")
    tracking_api = _read(REPO_ROOT / "shopman" / "storefront" / "api" / "tracking.py")
    surface_api = _read(REPO_ROOT / "shopman" / "storefront" / "api" / "surface.py")

    for token in [
        "checkout.process",
        "OrderTrackingProjection",
        "PaymentProjection",
        "RemoteConversationProjection",
        "AccessLink",
        "Idempotency-Key",
        "orderman.IdempotencyKey",
    ]:
        assert token in mutation_contract

    assert "RemoteOrder" in mutation_contract
    assert "status remoto" in mutation_contract
    assert "run_idempotent_mutation" in remote_mutations
    assert "order-cancel" in tracking_api
    assert "order-reorder" in surface_api
    assert "command_in_progress" not in tracking_api
    assert "command_in_progress" not in surface_api
    assert "idempotency_key_from_request" in tracking_api
    assert "idempotency_key_from_request" in surface_api


def test_remote_order_observability_has_runbook_and_read_only_diagnostic():
    runbook = _read(REMOTE_RUNBOOK)
    commands = _read(REPO_ROOT / "docs" / "reference" / "commands.md")
    diagnostic = _read(REPO_ROOT / "shopman" / "shop" / "management" / "commands" / "diagnose_remote_order.py")

    lower_runbook = runbook.lower()
    for token in [
        "aguardando pagamento",
        "aguardando confirmacao",
        "directive failed",
        "accesslink expirado",
        "manychat indisponivel",
        "stock hold expirado",
        "diagnose_remote_order",
    ]:
        assert token in lower_runbook

    assert "nao altera estado" in commands
    assert "Order.objects.get" in diagnostic
    assert "build_order_conversation" in diagnostic
    assert "transition_status(" not in diagnostic
    assert ".save(" not in diagnostic


def test_remote_plan_keeps_all_wp_prompts_self_contained():
    plan = _read(REMOTE_PLAN)

    for wp in [
        "WP-REMOTE-01",
        "WP-REMOTE-02",
        "WP-REMOTE-03",
        "WP-REMOTE-04",
        "WP-REMOTE-05",
        "WP-REMOTE-06",
    ]:
        assert f"## {wp}" in plan
        section = plan[plan.index(f"## {wp}"):]
        if "## WP-REMOTE-" in section[len(f"## {wp}"):]:
            section = section[:section.index("## WP-REMOTE-", len(f"## {wp}"))]
        assert "Prompt:" in section
        assert "Contexto obrigatorio:" in section
        assert "Leia antes de alterar:" in section
        assert "Restricoes:" in section
        assert "Verificacao esperada:" in section
