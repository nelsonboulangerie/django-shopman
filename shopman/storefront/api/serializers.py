from __future__ import annotations

from drf_spectacular.utils import extend_schema_serializer
from rest_framework import serializers

from shopman.shop.services.cart import LINE_NOTES_MAX_LENGTH
from shopman.storefront.constants import MAX_CART_LINE_QTY


class SetSkuQtySerializer(serializers.Serializer):
    qty = serializers.IntegerField(min_value=0, max_value=MAX_CART_LINE_QTY)
    # O dia do "Para quando?" do cardápio (OC-33 B1), ``AAAA-MM-DD``. Opcional:
    # sem ele a sacola segue a régua de sempre. Quem o confere é o serviço da sacola.
    date = serializers.CharField(required=False, allow_blank=True, max_length=10)


class CartDaySerializer(serializers.Serializer):
    # O "Trocar" do dia (OC-33 B1): a sacola inteira passa para ``date``.
    # ``without``: os SKUs com que a cliente aceitou seguir sem ("seguir sem ele").
    date = serializers.CharField(max_length=10)
    without = serializers.ListField(
        child=serializers.CharField(max_length=64), required=False, default=list, max_length=99,
    )


class CartLineOptionSerializer(serializers.Serializer):
    # Escolha no produto: só o grupo e a opção, por ``ref``. Preço, nome e
    # insumo o servidor relê do catálogo (``shopman.shop.product_options``).
    group = serializers.CharField(max_length=40)
    ref = serializers.CharField(max_length=40)


class AddCartLineSerializer(serializers.Serializer):
    sku = serializers.CharField(max_length=64)
    qty = serializers.IntegerField(min_value=1, max_value=MAX_CART_LINE_QTY)
    options = CartLineOptionSerializer(many=True, required=False, default=list)
    # O dia do "Para quando?" do cardápio (OC-33 B1), como em ``SetSkuQtySerializer``.
    date = serializers.CharField(required=False, allow_blank=True, max_length=10)


class CartLineNotesSerializer(serializers.Serializer):
    # Observação de UM item, para a cozinha (``meta["notes"]`` da linha). Vazia
    # apaga. O teto é o do serviço, o mesmo do PDV.
    notes = serializers.CharField(allow_blank=True, max_length=LINE_NOTES_MAX_LENGTH)


class CheckoutAddressLabelSerializer(serializers.Serializer):
    key = serializers.ChoiceField(choices=["home", "work", "other"])
    custom = serializers.CharField(required=False, default="", allow_blank=True, max_length=120)


class CheckoutSerializer(serializers.Serializer):
    address_label = CheckoutAddressLabelSerializer(required=False)
    idempotency_key = serializers.CharField(required=False, default="", allow_blank=True, max_length=120)
    name = serializers.CharField(max_length=120)
    # Compatibility input only: checkout uses the authenticated customer phone.
    phone = serializers.CharField(required=False, allow_blank=True, max_length=32)
    notes = serializers.CharField(required=False, default="", allow_blank=True, max_length=500)
    fulfillment_type = serializers.ChoiceField(
        choices=["pickup", "delivery"],
        default="pickup",
        required=False,
    )
    delivery_address = serializers.CharField(required=False, default="", allow_blank=True, max_length=500)
    delivery_address_structured = serializers.DictField(required=False, default=dict)
    saved_address_id = serializers.IntegerField(required=False, allow_null=True)
    delivery_complement = serializers.CharField(required=False, default="", allow_blank=True, max_length=200)
    delivery_instructions = serializers.CharField(required=False, default="", allow_blank=True, max_length=500)
    delivery_date = serializers.CharField(required=False, default="", allow_blank=True, max_length=32)
    delivery_time_slot = serializers.CharField(required=False, default="", allow_blank=True, max_length=32)
    payment_method = serializers.CharField(max_length=32)
    # Troco para entrega em dinheiro ("50", "50,00") — o entregador precisa saber.
    change_for = serializers.CharField(required=False, default="", allow_blank=True, max_length=32)
    use_loyalty = serializers.BooleanField(required=False, default=False)
    # CPF/CNPJ PEDIDO na nota (vira ``fiscal.tax_id``), opcional na entrega e
    # na retirada. Sem ele, a nota da entrega sai presencial, consumidor não
    # identificado (decisão do dono, 13/10/2026). Informado e inválido, o
    # servidor recusa (``DeliveryFiscalIdentityRule``); aqui só chega o dado.
    fiscal_tax_id = serializers.CharField(required=False, default="", allow_blank=True, max_length=32)
    # A pessoa RESPONDEU "sim" a "guardar no seu cadastro?". Nunca se grava o
    # documento no cadastro sem essa resposta, e mesmo com ela só se preenche
    # cadastro SEM documento (``shop/services/customer_tax_id``).
    save_fiscal_tax_id = serializers.BooleanField(required=False, default=False)
    # Total (centavos) que o cliente VIU ao confirmar — o servidor rejeita o
    # commit se a repricing final divergir (cupom expirou, preço mudou).
    #
    # OBRIGATÓRIO nesta superfície. "Nunca cobrar mais do que foi exibido" é
    # invariante do produto, e invariante não pode depender do chamador lembrar
    # de um campo: enquanto era opcional, quem enviasse o pedido sem ele levava
    # o preço recalculado calado. Medido no staging: a tela mostrava R$ 12,80, o
    # commit sem baseline fechou em R$ 13,60, com 201 e nenhum aviso.
    #
    # Exigir é seguro porque o valor é só COMPARADO pela decisão canônica do
    # Orderman (`CommitService.validate_expected_total`), nunca usado como preço
    # — cliente não consegue ditar quanto paga; divergiu, o servidor recusa com
    # `total_changed` e a pessoa reconfirma sobre o número certo. Superfícies com
    # operador presente (PDV) commitam por outro caminho (`shop/services/pos.py`).
    expected_total_q = serializers.IntegerField(required=True, min_value=0)
    expected_revision = serializers.IntegerField(required=True, min_value=0)
    # Omotenashi: lembrar as escolhas é o default; o cliente desmarca o toggle
    # "Lembrar destas escolhas" → save_as_default=false. Ele governa os PADRÕES
    # (endereço escolhido, forma de pagamento, horário); o endereço novo entra na
    # agenda do cliente de qualquer jeito, porque ninguém redigita CEP a cada pedido.
    save_as_default = serializers.BooleanField(required=False, default=True)
    # Presente (entrega para terceiro) — GIFT-UX-PLAN. Validação de integridade
    # em shop.policies.gift.build_gift_data (is_gift=True exige recipient name+phone).
    is_gift = serializers.BooleanField(required=False, default=False)
    recipient_name = serializers.CharField(required=False, default="", allow_blank=True, max_length=120)
    recipient_phone = serializers.CharField(required=False, default="", allow_blank=True, max_length=32)
    gift_message = serializers.CharField(required=False, default="", allow_blank=True, max_length=500)
    gift_hide_values = serializers.BooleanField(required=False, default=False)


class CheckoutResponseSerializer(serializers.Serializer):
    order_ref = serializers.CharField()
    status = serializers.CharField()
    next_url = serializers.CharField(required=False)
    convenience_pending = serializers.ListField(child=serializers.CharField(), required=False)


class DetailSerializer(serializers.Serializer):
    detail = serializers.CharField()


# ── Catalog ──────────────────────────────────────────────────────────


class PriceAdjustmentSerializer(serializers.Serializer):
    code = serializers.CharField()
    label = serializers.CharField()
    amount_q = serializers.IntegerField()
    badge_label = serializers.CharField(allow_null=True)


class PriceQuoteSerializer(serializers.Serializer):
    qty = serializers.DecimalField(max_digits=12, decimal_places=3, coerce_to_string=True)
    listing_ref = serializers.CharField(allow_null=True)
    list_unit_price_q = serializers.IntegerField()
    list_line_total_q = serializers.IntegerField()
    final_unit_price_q = serializers.IntegerField()
    final_line_total_q = serializers.IntegerField()
    adjustments = PriceAdjustmentSerializer(many=True)


class ReadyPromiseSerializer(serializers.Serializer):
    """Quando o item fica pronto, escrito pelo servidor (``presentation/promise``)."""

    kind = serializers.ChoiceField(choices=("ready", "batch", "preorder"))
    date = serializers.CharField()
    ready_at = serializers.CharField()
    day_label = serializers.CharField()
    text = serializers.CharField()


class ProductListItemSerializer(serializers.Serializer):
    """Public product card — serializes a ``CatalogItemProjection`` directly.

    The headless catalog contract serves the same canonical card shape as the
    web menu (one card everywhere). Staff pricing is deliberately absent
    from this public endpoint.
    """

    sku = serializers.CharField()
    name = serializers.CharField()
    short_description = serializers.CharField(allow_blank=True)
    image_url = serializers.CharField(allow_null=True, required=False)
    quote = PriceQuoteSerializer()
    unit_weight_label = serializers.CharField(allow_null=True, required=False)
    availability = serializers.CharField(source="availability.value")
    availability_label = serializers.CharField()
    can_add_to_cart = serializers.BooleanField()
    available_qty = serializers.IntegerField(allow_null=True, required=False)
    is_featured = serializers.BooleanField()
    # O card que sabe dizer "Indisponível" tem de saber oferecer a saída: sem estes
    # dois, um cliente deste endpoint renderiza o selo e nunca o sino "Me avise"
    # (`is_notifiable` chega `undefined` → falso). `is_paused` fica de fora de
    # propósito — o motivo da indisponibilidade é do operador, nunca do cliente.
    is_notifiable = serializers.BooleanField()
    is_notify_subscribed = serializers.BooleanField()
    # Quando fica pronto: a mesma promessa do cardápio, do produto e da sacola.
    # ``null`` = nada a prometer (indisponível, ou sem dado para afirmar um dia).
    promise = ReadyPromiseSerializer(allow_null=True)


@extend_schema_serializer(component_name="StorefrontCollection")
class CollectionSerializer(serializers.Serializer):
    ref = serializers.CharField()
    name = serializers.CharField()
    description = serializers.CharField(allow_null=True, required=False)
    product_count = serializers.IntegerField()


class AvailabilityResponseSerializer(serializers.Serializer):
    ok = serializers.BooleanField()
    available_qty = serializers.CharField(allow_null=True)
    orderable_ceiling = serializers.CharField(allow_null=True)
    is_tracked = serializers.BooleanField(allow_null=True)
    badge_text = serializers.CharField()
    badge_class = serializers.CharField()
    is_bundle = serializers.BooleanField()


class StockAlertSubscribeRequestSerializer(serializers.Serializer):
    # Required for a direct authenticated opt-in. A same-session ``intent_ref``
    # may instead carry the explicit declaration captured before login.
    adult_declared = serializers.BooleanField(required=False)
    intent_ref = serializers.CharField(required=False, allow_blank=True, max_length=64)
    alert_type = serializers.ChoiceField(
        choices=["stock_back", "production_ready"],
        required=False,
        allow_blank=True,
    )


class StockAlertIntentRequestSerializer(serializers.Serializer):
    adult_declared = serializers.BooleanField(required=True)


class StockAlertIntentResponseSerializer(serializers.Serializer):
    ok = serializers.BooleanField()
    intent_ref = serializers.CharField(max_length=64)
    expires_at = serializers.DateTimeField()


class StockAlertSubscribeResponseSerializer(serializers.Serializer):
    ok = serializers.BooleanField()
    subscription_ref = serializers.UUIDField(required=False)
    active = serializers.BooleanField(required=False)
    expires_at = serializers.DateTimeField(allow_null=True, required=False)
    management_url = serializers.URLField(required=False)


class StockAlertAuthRequiredResponseSerializer(serializers.Serializer):
    detail = serializers.CharField()
    field = serializers.ChoiceField(choices=["auth"])
    auth_required = serializers.BooleanField()


class StockAlertSessionStateSerializer(serializers.Serializer):
    active = serializers.BooleanField()
    management_url = serializers.URLField()


class StockAlertSubscriptionRefSerializer(serializers.Serializer):
    subscription_ref = serializers.UUIDField()


class StockAlertSubscriptionControlRequestSerializer(StockAlertSubscriptionRefSerializer):
    action = serializers.ChoiceField(choices=["pause", "resume"])


class StockAlertSubscriptionControlResponseSerializer(serializers.Serializer):
    ok = serializers.BooleanField()
    active = serializers.BooleanField(required=False)
    cancelled = serializers.BooleanField(required=False)


class StockAlertManagementActionSerializer(serializers.Serializer):
    action = serializers.ChoiceField(choices=["pause", "resume"])


class StockAlertManagementStateSerializer(serializers.Serializer):
    ok = serializers.BooleanField()
    sku = serializers.CharField()
    product_name = serializers.CharField()
    event_label = serializers.CharField()
    state = serializers.ChoiceField(choices=["active", "paused", "cancelled"])
    can_pause = serializers.BooleanField()
    can_resume = serializers.BooleanField()
    can_cancel = serializers.BooleanField()
    suppressed_deliveries = serializers.IntegerField(min_value=0)
    accepted_deliveries = serializers.IntegerField(min_value=0)
    unresolved_deliveries = serializers.IntegerField(min_value=0)
    delivery_note = serializers.CharField()


class ReverseGeocodeRequestSerializer(serializers.Serializer):
    lat = serializers.FloatField()
    lng = serializers.FloatField()


class ReverseGeocodeResponseSerializer(serializers.Serializer):
    formatted_address = serializers.CharField()
    route = serializers.CharField()
    street_number = serializers.CharField()
    neighborhood = serializers.CharField()
    city = serializers.CharField()
    state = serializers.CharField()
    state_code = serializers.CharField()
    postal_code = serializers.CharField()
    country = serializers.CharField()
    country_code = serializers.CharField()
    latitude = serializers.FloatField()
    longitude = serializers.FloatField()
    place_id = serializers.CharField()


class CepLookupRequestSerializer(serializers.Serializer):
    cep = serializers.CharField()


class CepLookupResponseSerializer(serializers.Serializer):
    route = serializers.CharField(allow_blank=True)
    neighborhood = serializers.CharField(allow_blank=True)
    city = serializers.CharField()
    state_code = serializers.CharField()
    postal_code = serializers.CharField()
    formatted_address = serializers.CharField()


# ── Tracking ─────────────────────────────────────────────────────────


class TimelineEventSerializer(serializers.Serializer):
    label = serializers.CharField()
    event_type = serializers.CharField()
    timestamp_display = serializers.CharField()


class OrderItemSerializer(serializers.Serializer):
    sku = serializers.CharField()
    name = serializers.CharField()
    qty = serializers.IntegerField()
    unit_price_display = serializers.CharField()
    total_display = serializers.CharField()
    # Valor cheio riscado ao lado (linha com promoção); vazio sem promoção.
    full_total_display = serializers.CharField(allow_blank=True, required=False)


class FulfillmentSerializer(serializers.Serializer):
    status = serializers.CharField()
    status_label = serializers.CharField()
    tracking_label = serializers.CharField()
    tracking_code = serializers.CharField(allow_null=True, allow_blank=True)
    tracking_url = serializers.CharField(allow_null=True)
    carrier = serializers.CharField(allow_null=True, allow_blank=True)
    dispatched_at = serializers.CharField(allow_null=True, allow_blank=True)
    delivered_at = serializers.CharField(allow_null=True, allow_blank=True)


class ActionSerializer(serializers.Serializer):
    ref = serializers.CharField()
    kind = serializers.CharField()
    label = serializers.CharField()
    priority = serializers.CharField()
    enabled = serializers.BooleanField()
    reason = serializers.CharField(allow_blank=True, required=False)
    href = serializers.CharField(allow_blank=True, required=False)
    method = serializers.CharField(allow_blank=True, required=False)
    payload_schema = serializers.DictField(required=False)
    idempotency = serializers.CharField(required=False)
    confirmation = serializers.DictField(required=False)
    # O que a ação `copy` copia (o copia-e-cola do Pix); vazio nas demais.
    value = serializers.CharField(allow_blank=True, required=False)


class OrderTrackingPromiseSerializer(serializers.Serializer):
    state = serializers.CharField()
    title = serializers.CharField()
    message = serializers.CharField()
    tone = serializers.CharField()
    deadline_at = serializers.CharField(allow_null=True, required=False)
    deadline_kind = serializers.CharField(allow_null=True, required=False)
    timer_mode = serializers.CharField()
    deadline_action = serializers.CharField()
    requires_active_notification = serializers.BooleanField()
    notification_topic = serializers.CharField(allow_null=True, required=False)
    actions = ActionSerializer(many=True, required=False)
    footnote = serializers.CharField(allow_blank=True, required=False)
    # Bloco de pagamento inline (só nos degraus com o que pagar): a antiga tela
    # de pagamento virou dado dentro do próprio acompanhamento.
    payment_method = serializers.CharField(allow_blank=True, required=False)
    payment_method_label = serializers.CharField(allow_blank=True, required=False)
    pix_qr_code = serializers.CharField(allow_null=True, required=False)
    pix_copy_paste = serializers.CharField(allow_null=True, required=False)
    pix_expires_at = serializers.CharField(allow_null=True, required=False)
    checkout_url = serializers.CharField(allow_null=True, required=False)
    fulfillment_wait_kind = serializers.CharField(allow_blank=True, required=False)
    fulfillment_wait_until = serializers.CharField(allow_null=True, required=False)


class OrderProgressStepSerializer(serializers.Serializer):
    label = serializers.CharField()
    key = serializers.CharField()
    state = serializers.CharField()
    timestamp_display = serializers.CharField(allow_null=True, required=False)


class PickupInfoSerializer(serializers.Serializer):
    heading = serializers.CharField()
    address = serializers.CharField()
    opening_hours = serializers.CharField()
    directions_label = serializers.CharField()
    directions_url = serializers.CharField(allow_null=True, required=False)
    when_display = serializers.CharField(allow_null=True, required=False)


class CancellationContactProjectionSerializer(serializers.Serializer):
    requested = serializers.BooleanField()


class RatingFollowupProjectionSerializer(serializers.Serializer):
    comment = serializers.CharField(allow_blank=True)
    google_review_url = serializers.CharField(allow_blank=True)
    contact_offered = serializers.BooleanField()
    contact_requested = serializers.BooleanField()


class OrderTrackingCopySerializer(serializers.Serializer):
    page_kicker = serializers.CharField()
    order_ref_label = serializers.CharField()
    menu_label = serializers.CharField()
    support_label = serializers.CharField()
    progress_heading = serializers.CharField()
    live_badge = serializers.CharField()
    polling_badge = serializers.CharField()
    finished_badge = serializers.CharField()
    items_heading = serializers.CharField()
    total_label = serializers.CharField()
    delivery_fee_label = serializers.CharField()
    promise_fallback_message = serializers.CharField()
    retry_label = serializers.CharField()
    not_found_title = serializers.CharField()
    not_found_description = serializers.CharField()
    rate_limit_title = serializers.CharField()
    cancel_success_title = serializers.CharField()
    cancel_success_message = serializers.CharField()
    cancel_failed_message = serializers.CharField()
    cancel_cta = serializers.CharField()
    cancel_dialog_title = serializers.CharField()
    cancel_dialog_message = serializers.CharField()
    cancel_dialog_confirm = serializers.CharField()
    cancel_dialog_back = serializers.CharField()
    cancelled_reason_title = serializers.CharField()
    mock_payment_success_title = serializers.CharField()
    mock_payment_success_message = serializers.CharField()
    mock_payment_failed_title = serializers.CharField()
    mock_payment_failed_message = serializers.CharField()
    rating_success_title = serializers.CharField()
    rating_failed_message = serializers.CharField()
    rating_comment_placeholder = serializers.CharField()
    rating_comment_aria_label = serializers.CharField()
    rating_submit_label = serializers.CharField()
    rating_thanks = serializers.CharField()
    rating_thanks_title = serializers.CharField()
    rating_thanks_celebrate = serializers.CharField()
    rating_contact_title = serializers.CharField()
    rating_contact_message = serializers.CharField()
    rating_contact_done = serializers.CharField()
    cancellation_contact_title = serializers.CharField()
    cancellation_contact_done_title = serializers.CharField()
    cancellation_contact_message = serializers.CharField()
    rating_google_title = serializers.CharField()
    rating_google_share_title = serializers.CharField()
    rating_google_message = serializers.CharField()
    rating_google_cta = serializers.CharField()
    rating_google_copied = serializers.CharField()
    page_meta_description = serializers.CharField()
    delivery_heading = serializers.CharField()
    stale_cta = serializers.CharField()
    pix_instruction = serializers.CharField()
    pix_copy_label = serializers.CharField()
    pix_copy_btn = serializers.CharField()
    pix_copied = serializers.CharField()
    pix_expires_label = serializers.CharField()
    pix_pending_note = serializers.CharField()
    pix_auto_update_note = serializers.CharField()
    card_intro = serializers.CharField()
    card_security_note = serializers.CharField()
    waitlist_waiting_title = serializers.CharField()
    waitlist_waiting_message = serializers.CharField()
    waitlist_confirm_cta = serializers.CharField()
    waitlist_confirmed_title = serializers.CharField()
    waitlist_released_title = serializers.CharField()
    waitlist_released_message = serializers.CharField()


class FiscalNoteSerializer(serializers.Serializer):
    title = serializers.CharField()
    number_display = serializers.CharField()
    access_key_display = serializers.CharField()
    url = serializers.CharField(allow_blank=True)
    link_label = serializers.CharField(allow_blank=True)
    note = serializers.CharField(allow_blank=True)


class RetentionReceiptLineSerializer(serializers.Serializer):
    name = serializers.CharField()
    qty_display = serializers.CharField()
    value_display = serializers.CharField()
    calculation_display = serializers.CharField()
    retained_display = serializers.CharField()


class RetentionReceiptRowSerializer(serializers.Serializer):
    label = serializers.CharField()
    value_display = serializers.CharField()


class RetentionReceiptSerializer(serializers.Serializer):
    title = serializers.CharField()
    issuer_lines = serializers.ListField(child=serializers.CharField())
    order_line = serializers.CharField()
    commitment_display = serializers.CharField(allow_blank=True)
    closed_display = serializers.CharField(allow_blank=True)
    lines = RetentionReceiptLineSerializer(many=True)
    money_rows = RetentionReceiptRowSerializer(many=True)
    retained_label = serializers.CharField()
    retained_display = serializers.CharField()
    nature = serializers.CharField()
    not_fiscal = serializers.CharField()


class TrackingDiscountLineSerializer(serializers.Serializer):
    label = serializers.CharField()
    amount_display = serializers.CharField()


class TrackingGiftSerializer(serializers.Serializer):
    recipient_name = serializers.CharField(allow_blank=True)
    message = serializers.CharField(allow_blank=True)


class TrackingLoginInviteSerializer(serializers.Serializer):
    message = serializers.CharField()
    cta_label = serializers.CharField()
    href = serializers.CharField()


class OrderTrackingSerializer(serializers.Serializer):
    convenience_pending = serializers.ListField(child=serializers.CharField(), required=False)
    ref = serializers.CharField()
    status = serializers.CharField()
    status_label = serializers.CharField()
    status_color = serializers.CharField()
    is_preorder = serializers.BooleanField()
    when_display = serializers.CharField(allow_null=True, required=False)
    copy = OrderTrackingCopySerializer()
    promise = OrderTrackingPromiseSerializer()
    promise_deadline_label = serializers.CharField()
    progress_steps = OrderProgressStepSerializer(many=True)
    total_display = serializers.CharField()
    delivery_fee_display = serializers.CharField(allow_null=True, required=False)
    delivery_distance_display = serializers.CharField(allow_null=True, required=False)
    is_delivery = serializers.BooleanField()
    timeline = TimelineEventSerializer(many=True)
    items = OrderItemSerializer(many=True)
    delivery_fulfillments = FulfillmentSerializer(many=True, required=False)
    pickup_fulfillments = FulfillmentSerializer(many=True, required=False)
    fulfillments = FulfillmentSerializer(many=True)
    pickup_info = PickupInfoSerializer(allow_null=True, required=False)
    actions = ActionSerializer(many=True, required=False)
    is_active = serializers.BooleanField()
    server_now_iso = serializers.CharField()
    payment_pending = serializers.BooleanField()
    payment_expired = serializers.BooleanField()
    payment_confirmed = serializers.BooleanField()
    payment_status_label = serializers.CharField(allow_null=True, required=False)
    # Cancelamento: motivo + o destino do dinheiro numa frase com o valor.
    cancellation_note = serializers.CharField(allow_blank=True, required=False)
    cancellation_money_line = serializers.CharField(allow_blank=True, required=False)
    # Antes de cancelar: o que acontece com o dinheiro (reserva do cartão, nada cobrado).
    cancel_dialog_money_line = serializers.CharField(allow_blank=True, required=False)
    cancellation_contact = CancellationContactProjectionSerializer(allow_null=True, required=False)
    rating_followup = RatingFollowupProjectionSerializer(allow_null=True, required=False)
    # A NFC-e autorizada, para o cliente abrir (a loja online não imprime nem
    # pede e-mail). ``None`` enquanto não há nota.
    fiscal_note = FiscalNoteSerializer(allow_null=True, required=False)
    retention_receipt = RetentionReceiptSerializer(allow_null=True, required=False)
    payment_expires_at = serializers.CharField(allow_null=True, required=False)
    # Fusão PAYMENT-TRACKING-MERGE: sem tela de pagamento à parte. O bloco é
    # inline; a captura simulada (DEBUG/staging) é sinalizada aqui.
    mock_payment_enabled = serializers.BooleanField(required=False)
    confirmation_countdown = serializers.BooleanField()
    confirmation_expires_at = serializers.CharField(allow_null=True, required=False)
    # Fila de espera (WP-P2E): "none" | "fermata" | "confirming" | "confirmed"
    # | "released". Em confirming o deadline é o relógio do cliente.
    waitlist_state = serializers.CharField(required=False)
    waitlist_deadline = serializers.CharField(allow_null=True, required=False)
    waitlist_planned_for_display = serializers.CharField(allow_null=True, required=False)
    eta_display = serializers.CharField(allow_null=True, required=False)
    whatsapp_url = serializers.CharField(allow_blank=True, required=False)
    support_url = serializers.CharField(allow_blank=True, required=False)
    share_text = serializers.CharField(allow_blank=True, required=False)
    # Momento yoin: o pedido já pode ser comemorado (não deve pagamento, não
    # morreu). Quem sabe que ele ACABOU de ser fechado é o navegador do checkout.
    placement_secured = serializers.BooleanField(required=False, default=False)
    # O pedido deve pagamento agora: a tela pede ``orders/<ref>/payment/check/``.
    payment_due = serializers.BooleanField(required=False, default=False)
    share_cta = serializers.CharField(allow_blank=True, required=False)
    # O Resumo: a conta inteira e o que o cliente informou no checkout.
    subtotal_display = serializers.CharField(allow_blank=True, required=False)
    discount_lines = TrackingDiscountLineSerializer(many=True, required=False)
    schedule_display = serializers.CharField(allow_null=True, required=False)
    gift = TrackingGiftSerializer(allow_null=True, required=False)
    tax_id_display = serializers.CharField(allow_blank=True, required=False)
    customer_notes = serializers.CharField(allow_blank=True, required=False)
    delivery_address = serializers.CharField(allow_blank=True, required=False)
    access_mode = serializers.CharField(required=False, default="full")
    login_invite = TrackingLoginInviteSerializer(allow_null=True, required=False)
    is_debug = serializers.BooleanField()
    last_updated_iso = serializers.CharField()
    last_updated_display = serializers.CharField()
    stale_after_seconds = serializers.IntegerField()


# ── Account ──────────────────────────────────────────────────────────


class CustomerProfileSerializer(serializers.Serializer):
    ref = serializers.CharField()
    name = serializers.CharField()
    first_name = serializers.CharField(allow_blank=True, required=False)
    last_name = serializers.CharField(allow_blank=True, required=False)
    phone = serializers.CharField()
    email = serializers.CharField(allow_null=True, allow_blank=True, required=False)
    birthday = serializers.CharField(allow_null=True, allow_blank=True, required=False)


class AddressSerializer(serializers.Serializer):
    id = serializers.IntegerField(read_only=True)
    label = serializers.CharField()
    label_key = serializers.CharField(required=False, read_only=True)
    label_custom = serializers.CharField(allow_blank=True, required=False)
    formatted_address = serializers.CharField()
    complement = serializers.CharField(allow_blank=True, required=False)
    delivery_instructions = serializers.CharField(allow_blank=True, required=False)
    is_default = serializers.BooleanField()
    route = serializers.CharField(allow_blank=True, required=False)
    street_number = serializers.CharField(allow_blank=True, required=False)
    neighborhood = serializers.CharField(allow_blank=True, required=False)
    city = serializers.CharField(allow_blank=True, required=False)
    state_code = serializers.CharField(allow_blank=True, required=False)
    postal_code = serializers.CharField(allow_blank=True, required=False)
    latitude = serializers.FloatField(allow_null=True, required=False)
    longitude = serializers.FloatField(allow_null=True, required=False)
    place_id = serializers.CharField(allow_null=True, allow_blank=True, required=False)


class OrderHistoryItemSerializer(serializers.Serializer):
    ref = serializers.CharField()
    created_at = serializers.DateTimeField()
    created_at_display = serializers.CharField(required=False)
    total_display = serializers.CharField()
    status = serializers.CharField()
    status_label = serializers.CharField()
    status_color = serializers.CharField(required=False)
    status_tone = serializers.CharField(required=False)
    is_active = serializers.BooleanField(required=False)
    item_count = serializers.IntegerField(required=False)
    actions = ActionSerializer(many=True, required=False)


class RemoteConversationSerializer(serializers.Serializer):
    order_ref = serializers.CharField()
    order_status = serializers.CharField()
    channel_ref = serializers.CharField()
    source_projection = serializers.CharField()
    state = serializers.CharField()
    title = serializers.CharField()
    message = serializers.CharField()
    tone = serializers.CharField()
    actions = ActionSerializer(many=True)
    deadline_at = serializers.CharField(allow_null=True, required=False)
    items_summary = serializers.ListField(child=serializers.CharField(), required=False)
    total_display = serializers.CharField()
    tracking_url = serializers.CharField()
    payment_url = serializers.CharField(allow_null=True, required=False)
    supports_access_link = serializers.BooleanField()
    requires_payment_gate = serializers.BooleanField()
