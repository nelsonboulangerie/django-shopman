"""Storefront Tracking API — order status by authorized ref.

Consumes ``OrderTrackingProjection`` from the projection layer.
"""
from __future__ import annotations

import logging

from django.http import Http404
from django_ratelimit.core import is_ratelimited
from drf_spectacular.utils import OpenApiResponse, extend_schema, extend_schema_view
from rest_framework import status
from rest_framework.authentication import SessionAuthentication
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from shopman.shop.eventstream import events as eventstream_view
from shopman.shop.observability import ServerTimingMixin
from shopman.shop.omotenashi import resolve_copy
from shopman.shop.services import remote_mutations
from shopman.storefront.presentation.order_tracking import build_order_tracking
from shopman.storefront.services import orders as order_service

from .actions import retry_after_action
from .projections import projection_data
from .serializers import (
    DetailSerializer,
    OrderTrackingSerializer,
)

logger = logging.getLogger(__name__)


TRACKING_RATE_LIMIT_RETRY_SECONDS = 30


def _copy_title(key: str, fallback: str) -> str:
    try:
        entry = resolve_copy(key, moment="*", audience="*")
        return entry.title or fallback
    except Exception:
        # O cliente vê o título padrão, não o da loja.
        logger.warning("tracking.copy_title_failed key=%s", key, exc_info=True)
        return fallback


def _copy_message(key: str, fallback: str) -> str:
    try:
        entry = resolve_copy(key, moment="*", audience="*")
        return entry.message or fallback
    except Exception:
        # O cliente vê a mensagem padrão, não a da loja.
        logger.warning("tracking.copy_message_failed key=%s", key, exc_info=True)
        return fallback


def _alert_low_rating(order, rating: int, comment: str) -> None:
    """Raise a debounced OperatorAlert for a low customer rating (≤2).

    Best-effort: uma avaliação nunca deve falhar por causa do alerta. O helper
    de observabilidade já loga e engole exceções, mas o try aqui blinda o import.
    """
    try:
        from shopman.shop.adapters.alert import LOW_RATING_COMMENT_MARK
        from shopman.shop.services.observability import create_operator_alert

        trimmed = (comment or "").strip()
        message = f"Pedido {order.ref} recebeu nota {rating}/5."
        if trimmed:
            # A marca é a mesma que a exclusão do titular corta (#2359).
            message += f"{LOW_RATING_COMMENT_MARK}{trimmed[:200]}"
        create_operator_alert(
            type="low_rating",
            severity="warning",
            message=message,
            order_ref=order.ref,
            dedupe_key=f"low_rating:{order.ref}",
        )
    except Exception:
        logger.warning("tracking.low_rating_alert_failed order=%s", order.ref, exc_info=True)


def _rate_limited_response(detail: str = "Muitas tentativas. Aguarde um instante.") -> Response:
    return Response(
        {
            "title": _copy_title("TRACKING_RATE_LIMIT_TITLE", "Atualização pausada por um instante"),
            "detail": detail,
            "error_code": "rate_limited",
            "retry_after_seconds": TRACKING_RATE_LIMIT_RETRY_SECONDS,
            "actions": [retry_after_action(TRACKING_RATE_LIMIT_RETRY_SECONDS)],
        },
        status=status.HTTP_429_TOO_MANY_REQUESTS,
        headers={"Retry-After": str(TRACKING_RATE_LIMIT_RETRY_SECONDS)},
    )


#: O que cada ação recusada ao link do aviso pede, na frase da recusa.
_LOGIN_REQUIRED_DETAIL = {
    "cancel": "Para cancelar o pedido, entre com seu telefone.",
    "rate": "Para avaliar o pedido, entre com seu telefone.",
    "reorder": "Para pedir de novo, entre com seu telefone.",
    "waitlist_confirm": "Para confirmar a vaga, entre com seu telefone.",
}


def login_required_response(ref: str, gesture: str) -> Response:
    """403 para quem abriu o pedido só pelo link do aviso (DEV-2026-093).

    Dialeto canônico ``{detail, field, errors}``, mais o convite: ``login_url`` leva a
    ``/entrar`` e volta ao mesmo pedido. A tela já esconde estas ações; a recusa aqui
    é a trava do servidor, para o link encaminhado nunca cancelar o pedido de outro.
    """
    from urllib.parse import urlencode

    from shopman.storefront.api.actions import action_payload

    login_url = f"/entrar?{urlencode({'next': f'/pedido/{ref}'})}"
    return Response(
        {
            "detail": _LOGIN_REQUIRED_DETAIL.get(gesture, "Para continuar, entre com seu telefone."),
            "error_code": "login_required",
            "login_url": login_url,
            "actions": [
                action_payload(
                    ref="sign_in",
                    kind="navigation",
                    label="Entrar com meu telefone",
                    priority="primary",
                    href=login_url,
                    idempotency="none",
                ),
            ],
        },
        status=status.HTTP_403_FORBIDDEN,
    )


def _request_is_rate_limited(request, *, group: str, rate: str, method: str) -> bool:
    return bool(is_ratelimited(
        request=request,
        group=group,
        key="user_or_ip",
        rate=rate,
        method=method,
        increment=True,
    ))


def _tracking_payload(order, access_mode: str = "full") -> dict:
    proj = build_order_tracking(order, access_mode=access_mode)
    data = projection_data(proj)
    fulfillments = (*proj.delivery_fulfillments, *proj.pickup_fulfillments)
    data["ref"] = proj.order_ref
    # ``payment_status_label`` (rótulo humano) já carrega o estado do pagamento
    # no payload. Um segundo campo ``payment_status`` com o MESMO valor era
    # duplicata e colidia semanticamente com o ``payment_status`` (enum cru) que
    # o 409 de cancelamento devolve — o mesmo nome com dois significados. Removido.
    # Fusão PAYMENT-TRACKING-MERGE: ``requires_payment_gate``/``payment_gate_url``
    # sumiram (não há mais para onde rotear); o bloco de Pix/cartão é inline, e a
    # captura simulada (DEBUG/staging) é sinalizada por ``mock_payment_enabled``.
    data["fulfillments"] = [
        {
            "status": f.status,
            "status_label": f.status_label,
            "tracking_label": f.tracking_label,
            "tracking_code": f.tracking_code,
            "tracking_url": f.tracking_url,
            "carrier": f.carrier,
            "dispatched_at": f.dispatched_at_display,
            "delivered_at": f.delivered_at_display,
        }
        for f in fulfillments
    ]
    # Momento yoin: o pedido GARANTIDO, não a primeira visita. Quem acabou de
    # fechar o pedido é a tela que sabe (o checkout marca no navegador); aqui
    # sai só se já dá para comemorar. Enquanto falta pagar, não: seria festejar
    # um pedido que ainda pode expirar, e a comemoração tem de sobrar para a
    # volta do cliente depois de pagar. Pedido morto também não: confete sobre
    # tela de cancelamento.
    payment_due = order_service.payment_is_due(order)
    # A tela pede a conferência do pagamento (POST ``payment/check/``) só
    # enquanto este for verdadeiro.
    data["payment_due"] = payment_due
    data["placement_secured"] = not (order.status in {"cancelled", "returned"} or payment_due)
    # Enviar o resumo não depende do momento: é mais útil com o pedido pronto
    # do que trinta segundos depois do checkout. É texto, não link: o link do
    # pedido só abre para quem o fez.
    data["share_cta"] = _copy_title("CONFIRMATION_SHARE_CTA", "Enviar resumo")
    return data


@extend_schema_view(
    get=extend_schema(
        tags=["tracking"],
        summary="Get order tracking by ref",
        responses={200: OrderTrackingSerializer, 404: DetailSerializer},
    ),
)
class OrderTrackingView(ServerTimingMixin, APIView):
    """
    GET /api/v1/tracking/{ref}/

    Returns order status, timeline, items, fulfillments, and payment status.
    Auth: same browser session/customer/staff gate as the HTML tracking page.
    """

    permission_classes = [AllowAny]
    authentication_classes = []
    serializer_class = OrderTrackingSerializer
    throttle_classes = []

    def get(self, request, ref: str):
        if _request_is_rate_limited(
            request,
            group="storefront-api-tracking",
            rate="120/m",
            method="GET",
        ):
            return _rate_limited_response("Muitas consultas de tracking. Aguarde um instante.")

        try:
            order, access_mode = order_service.get_accessible_order_with_mode(request, ref)
        except Http404:
            return Response(
                {
                    # Dialeto canônico do storefront: só {detail, field, errors}.
                    # O título humano do 404 é responsabilidade da tela (presentation),
                    # não do payload de erro da API.
                    "detail": _copy_message(
                        "TRACKING_NOT_FOUND_MESSAGE",
                        "Confira o link do pedido ou fale com a equipe.",
                    ),
                },
                status=404,
            )

        # Leitura não produz efeito (A8-1). O que esta tela já fez no GET mora
        # agora no dono de cada efeito: o prazo vencido é a directive do worker
        # (segundos); a cobrança nasce no aceite (lifecycle); a volta do cartão e
        # o Pix que não ganhou código são o POST ``payment/check/`` que a tela
        # chama quando o pedido deve pagamento, e o ``reconcile_payments`` do
        # worker é a rede por baixo dos dois.
        data = _tracking_payload(order, access_mode)
        serializer = OrderTrackingSerializer(data)
        return Response(serializer.data)


@extend_schema_view(
    post=extend_schema(
        tags=["tracking"],
        summary="Open one order in this browser with the order link capability (no login)",
        responses={200: OpenApiResponse(description="This browser now sees the order."), 404: DetailSerializer},
    ),
)
class OrderCapabilityAccessView(APIView):
    """POST /api/v1/tracking/{ref}/access/ ``{cap}``: o link do aviso abre o pedido.

    O aviso leva ``/pedido/<ref>~<selo>`` (``shop.services.order_view_link``). A página
    troca o selo aqui ANTES de ler o pedido: este navegador passa a ver ESTE pedido,
    marcado na sessão como acesso só pela capacidade. Não loga, não cria usuário, não
    abre a conta, a sacola nem o canal de tempo real (DEV-2026-093).

    Selo inválido, adulterado, vencido, revogado ou de outro pedido, e pedido que não
    existe: o mesmo 404, sem dizer qual.
    """

    permission_classes = [AllowAny]
    authentication_classes = []
    throttle_classes = []

    def post(self, request, ref: str):
        if _request_is_rate_limited(
            request,
            group="storefront-api-order-capability-access",
            rate="30/m",
            method="POST",
        ):
            return _rate_limited_response()
        cap = str((request.data or {}).get("cap") or "").strip()
        if not order_service.grant_order_capability(request, ref, cap):
            return Response(
                {
                    "detail": _copy_message(
                        "TRACKING_NOT_FOUND_MESSAGE",
                        "Confira o link do pedido ou fale com a equipe.",
                    ),
                },
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response({"ok": True, "ref": ref}, status=status.HTTP_200_OK)


@extend_schema_view(
    post=extend_schema(
        tags=["tracking"],
        summary="Check the order payment with the gateway and prepare what is missing",
        responses={200: OrderTrackingSerializer, 404: DetailSerializer},
    ),
)
class OrderPaymentCheckView(APIView):
    """POST /api/v1/orders/{ref}/payment/check/ — conferir o pagamento agora.

    O comando que a tela do acompanhamento dá quando o pedido deve pagamento
    (ao abrir, ao voltar para a aba, e no "Tentar novamente"):

    * **cartão/link**: pergunta ao gateway se pagou (com o intervalo mínimo de
      ``GATEWAY_RECHECK_SECONDS``). A volta do Stripe cai aqui: o webhook pode
      chegar depois do cliente, ou não chegar;
    * **Pix/cartão sem cobrança pronta**: refaz a cobrança que o aceite não
      conseguiu fechar (a Efí aceitou o PUT e falhou ao buscar o QR, ou o
      provedor recusou na hora). ``payment.initiate`` é idempotente.

    Era o GET que fazia isto, e leitura com efeito cobrava até de quem só
    abria o link (prévia de mensagem, robô). O ``reconcile_payments`` do worker
    continua sendo a rede para quem não está com a tela aberta.
    """

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]
    serializer_class = OrderTrackingSerializer
    throttle_classes = []

    def post(self, request, ref: str):
        if _request_is_rate_limited(
            request,
            group="storefront-api-order-payment-check",
            rate="30/m",
            method="POST",
        ):
            return _rate_limited_response()
        try:
            order, access_mode = order_service.get_accessible_order_with_mode(request, ref)
        except Http404:
            return Response(
                {
                    "detail": _copy_message(
                        "TRACKING_NOT_FOUND_MESSAGE",
                        "Confira o link do pedido ou fale com a equipe.",
                    ),
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        order_service.check_payment(order)
        serializer = OrderTrackingSerializer(_tracking_payload(order, access_mode))
        return Response(serializer.data)


@extend_schema_view(
    post=extend_schema(
        tags=["tracking"],
        summary="Switch a declined card payment to Pix",
        responses={
            200: OrderTrackingSerializer,
            404: DetailSerializer,
            409: OpenApiResponse(description="The order cannot switch to Pix now."),
        },
    ),
)
class OrderPaymentSwitchToPixView(APIView):
    """POST /api/v1/orders/{ref}/payment/switch-to-pix/ — pagar com Pix depois da recusa.

    O cartão recusado oferece, além de outro cartão, o Pix (decisão do dono,
    beta 06/11, F3). A troca mata a cobrança do cartão no gateway e cria o Pix
    no mesmo pedido (``payment.switch_declined_card_to_pix``). O cabeçalho
    ``Idempotency-Key`` repetido devolve a mesma resposta; o pedido travado
    garante que dois toques com chaves diferentes também troquem uma vez só.
    """

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]
    serializer_class = OrderTrackingSerializer
    throttle_classes = []

    def post(self, request, ref: str):
        if _request_is_rate_limited(
            request,
            group="storefront-api-order-payment-switch",
            rate="10/m",
            method="POST",
        ):
            return _rate_limited_response()
        try:
            order, access_mode = order_service.get_accessible_order_with_mode(request, ref)
        except Http404:
            return Response(
                {
                    "detail": _copy_message(
                        "TRACKING_NOT_FOUND_MESSAGE",
                        "Confira o link do pedido ou fale com a equipe.",
                    ),
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        key = remote_mutations.idempotency_key_from_request(
            request,
            fallback=f"switch-to-pix:{ref}",
        )

        def execute_switch() -> tuple[dict, int]:
            if not order_service.switch_declined_card_to_pix(order):
                return (
                    {
                        "detail": _copy_message(
                            "TRACKING_PIX_SWITCH_REFUSED",
                            "Não deu para trocar para Pix agora. Atualize a página e confira o pagamento.",
                        ),
                        "error_code": "pix_switch_unavailable",
                    },
                    status.HTTP_409_CONFLICT,
                )
            order.refresh_from_db()
            return dict(OrderTrackingSerializer(_tracking_payload(order, access_mode)).data), status.HTTP_200_OK

        try:
            result = remote_mutations.run_idempotent_mutation(
                scope=f"order-payment-switch-to-pix:{ref}",
                key=key,
                execute=execute_switch,
                cache_response=lambda _body, code: code < 400,
            )
        except remote_mutations.RemoteMutationInProgress:
            return Response(
                {"detail": "A troca para Pix já está em andamento.", "error_code": "mutation_in_progress"},
                status=status.HTTP_409_CONFLICT,
            )
        return Response(result.response_body, status=result.response_code)


def order_events_view(request, ref: str):
    """SSE stream for the tracking page — channel ``order-<ref>``.

    Authorize up front and 404 for anyone who is not the order's owner (or staff)
    so the browser ``EventSource`` fails cleanly — a non-200 is fatal, so it does
    not reconnect — and the Nuxt client stays on its 30s poll fallback. The status
    is uniform whether the ref is missing or simply not the caller's, so it never
    leaks whether a ref exists (same contract as the tracking data endpoint).

    This gate mirrors ``ShopmanChannelManager.can_read_channel`` exactly
    (``user_can_access_order``), which remains the stream-level defense in depth.
    Relying on the channel manager alone is not enough: django_eventstream reports
    a denial as an in-band ``stream-error`` frame over HTTP 200, which EventSource
    treats as a live stream and retries forever. Guests without a login therefore
    fall back to polling — session-scoped guest access is intentionally out of
    scope here.
    """
    from shopman.shop.services import customer_orders

    order = customer_orders.find_order(ref)
    if order is None or not customer_orders.user_can_access_order(
        getattr(request, "user", None), order
    ):
        raise Http404
    return eventstream_view(request, **{"format-channels": ["order-{ref}"], "ref": ref})


@extend_schema_view(
    post=extend_schema(
        tags=["tracking"],
        summary="Cancel order by ref",
        responses={
            200: OrderTrackingSerializer,
            404: DetailSerializer,
            409: OpenApiResponse(description="Order cannot be cancelled."),
        },
    ),
)
class OrderCancelView(APIView):
    """
    POST /api/v1/orders/{ref}/cancel/

    O cliente cancela sozinho antes do preparo, pago ou não
    (``policies/customer_cancellation``); o que entrou volta pelo próprio
    cancelamento. Se a cozinha começou no mesmo instante, a régua decide sob o
    lock do pedido e responde 409: o cliente volta à tela, que oferece falar com
    o responsável.
    """

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]
    serializer_class = OrderTrackingSerializer
    throttle_classes = []

    def post(self, request, ref: str):
        if _request_is_rate_limited(
            request,
            group="storefront-api-order-cancel",
            rate="20/m",
            method="POST",
        ):
            return _rate_limited_response()
        try:
            order, access_mode = order_service.get_accessible_order_with_mode(request, ref)
        except Http404:
            return Response(
                {
                    # Dialeto canônico do storefront: só {detail, field, errors}.
                    # O título humano do 404 é responsabilidade da tela (presentation),
                    # não do payload de erro da API.
                    "detail": _copy_message(
                        "TRACKING_NOT_FOUND_MESSAGE",
                        "Confira o link do pedido ou fale com a equipe.",
                    ),
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        if access_mode == order_service.ACCESS_NUMBER:
            from .account import _step_up_required_response

            return _step_up_required_response()
        if access_mode != order_service.ACCESS_FULL:
            return login_required_response(order.ref, "cancel")

        key = remote_mutations.idempotency_key_from_request(
            request,
            fallback=f"cancel:{ref}",
        )

        def execute_cancel() -> tuple[dict, int]:
            if not order_service.can_cancel(order) or not order_service.cancel(order):
                return (
                    {
                        "detail": _copy_message(
                            "KINTSUGI_CANCEL_REFUSED",
                            "O preparo acabou de começar, e o pedido não pode mais ser cancelado. "
                            "Se algo não está certo, fale com o responsável.",
                        ),
                        "error_code": "order_not_cancellable",
                        "payment_status": order_service.payment_status(order),
                    },
                    status.HTTP_409_CONFLICT,
                )

            data = _tracking_payload(order, access_mode)
            serializer = OrderTrackingSerializer(data)
            return dict(serializer.data), status.HTTP_200_OK

        try:
            result = remote_mutations.run_idempotent_mutation(
                scope=f"order-cancel:{ref}",
                key=key,
                execute=execute_cancel,
                cache_response=lambda _body, code: code < 400,
            )
        except remote_mutations.RemoteMutationInProgress:
            return Response(
                {"detail": "Cancelamento já está em andamento.", "error_code": "mutation_in_progress"},
                status=status.HTTP_409_CONFLICT,
            )
        return Response(result.response_body, status=result.response_code)


@extend_schema_view(
    post=extend_schema(
        tags=["tracking"],
        summary="Customer confirms a waitlist slot after the batch came out",
        responses={
            200: OrderTrackingSerializer,
            404: DetailSerializer,
            409: OpenApiResponse(description="No open confirmation window for this order."),
        },
    ),
)
class OrderWaitlistConfirmView(APIView):
    """
    POST /api/v1/orders/{ref}/waitlist-confirm/

    A fornada saiu e o cliente confirma que quer o dele (WP-P2E §8). Fora da
    janela — nunca aberta, ou prazo vencido — a confirmação é recusada com
    409: a vaga já é de outro, e fingir o contrário prometeria o que não há.
    """

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]
    serializer_class = OrderTrackingSerializer
    throttle_classes = []

    def post(self, request, ref: str):
        if _request_is_rate_limited(
            request,
            group="storefront-api-order-waitlist-confirm",
            rate="20/m",
            method="POST",
        ):
            return _rate_limited_response()
        try:
            order, access_mode = order_service.get_accessible_order_with_mode(request, ref)
        except Http404:
            return Response(
                {
                    "detail": _copy_message(
                        "TRACKING_NOT_FOUND_MESSAGE",
                        "Confira o link do pedido ou fale com a equipe.",
                    ),
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        key = remote_mutations.idempotency_key_from_request(
            request,
            fallback=f"waitlist-confirm:{ref}",
        )

        def execute_confirm() -> tuple[dict, int]:
            from shopman.shop.services import waitlist

            if not waitlist.confirm(order):
                order.refresh_from_db()
                return (
                    {
                        "detail": _copy_message(
                            "TRACKING_WAITLIST_RELEASED_MESSAGE",
                            "O prazo de confirmação passou e liberamos a sua vaga. "
                            "Nada foi cobrado, e você pode entrar na fila da próxima fornada.",
                        ),
                        "error_code": "waitlist_window_closed",
                        "waitlist_state": waitlist.state_for(order),
                    },
                    status.HTTP_409_CONFLICT,
                )

            order.refresh_from_db()
            data = _tracking_payload(order, access_mode)
            serializer = OrderTrackingSerializer(data)
            return dict(serializer.data), status.HTTP_200_OK

        try:
            result = remote_mutations.run_idempotent_mutation(
                scope=f"order-waitlist-confirm:{ref}",
                key=key,
                execute=execute_confirm,
                cache_response=lambda _body, code: code < 400,
            )
        except remote_mutations.RemoteMutationInProgress:
            return Response(
                {"detail": "Confirmação já está em andamento.", "error_code": "mutation_in_progress"},
                status=status.HTTP_409_CONFLICT,
            )
        return Response(result.response_body, status=result.response_code)


@extend_schema_view(
    post=extend_schema(
        tags=["tracking"],
        summary="Customer confirms a dispatched delivery arrived",
        responses={
            200: OrderTrackingSerializer,
            404: DetailSerializer,
            409: OpenApiResponse(description="Order is not out for delivery."),
        },
    ),
)
class OrderConfirmReceiptView(APIView):
    """POST /api/v1/orders/{ref}/confirm-received/ — customer marks delivery received.

    Couriers são terceirizados/sem rastreio, então o cliente pode fechar o loop
    confirmando o recebimento. Idempotente; só vale enquanto o pedido está em
    entrega (status dispatched). Mesma transição do operador → notifica uma vez.
    """

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]
    serializer_class = OrderTrackingSerializer
    throttle_classes = []

    def post(self, request, ref: str):
        if _request_is_rate_limited(
            request,
            group="storefront-api-order-confirm-received",
            rate="20/m",
            method="POST",
        ):
            return _rate_limited_response()
        try:
            order, access_mode = order_service.get_accessible_order_with_mode(request, ref)
        except Http404:
            return Response(
                {
                    # Dialeto canônico do storefront: só {detail, field, errors}.
                    # O título humano do 404 é responsabilidade da tela (presentation),
                    # não do payload de erro da API.
                    "detail": _copy_message(
                        "TRACKING_NOT_FOUND_MESSAGE",
                        "Confira o link do pedido ou fale com a equipe.",
                    ),
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        key = remote_mutations.idempotency_key_from_request(
            request,
            fallback=f"confirm-received:{ref}",
        )

        def execute_confirm() -> tuple[dict, int]:
            if not order_service.confirm_received(order):
                return (
                    {
                        "detail": "Este pedido não está em entrega.",
                        "error_code": "order_not_in_delivery",
                    },
                    status.HTTP_409_CONFLICT,
                )
            data = _tracking_payload(order, access_mode)
            serializer = OrderTrackingSerializer(data)
            return dict(serializer.data), status.HTTP_200_OK

        try:
            result = remote_mutations.run_idempotent_mutation(
                scope=f"order-confirm-received:{ref}",
                key=key,
                execute=execute_confirm,
                cache_response=lambda _body, code: code < 400,
            )
        except remote_mutations.RemoteMutationInProgress:
            return Response(
                {"detail": "Confirmação já está em andamento.", "error_code": "mutation_in_progress"},
                status=status.HTTP_409_CONFLICT,
            )
        return Response(result.response_body, status=result.response_code)


@extend_schema_view(
    post=extend_schema(
        tags=["tracking"],
        summary="Pay the new payment with Pix instead of another card (card charge refused after acceptance)",
        responses={
            200: OrderTrackingSerializer,
            404: DetailSerializer,
            409: OpenApiResponse(description="The order is not waiting for a new payment, or Pix is unavailable."),
        },
    ),
)
class OrderRepaymentPixView(APIView):
    """POST /api/v1/orders/{ref}/payment/pix/: trocar o novo pagamento para Pix.

    Só vale na espera do novo pagamento depois da cobrança de cartão recusada
    (decisão do dono, 07/11). O serviço fecha a cobrança de cartão aberta antes
    de abrir o Pix, pelo mesmo prazo (``payment.switch_repayment_to_pix``).
    """

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]
    serializer_class = OrderTrackingSerializer
    throttle_classes = []

    def post(self, request, ref: str):
        from shopman.shop.services import payment as payment_service

        if _request_is_rate_limited(
            request,
            group="storefront-api-order-repayment-pix",
            rate="10/m",
            method="POST",
        ):
            return _rate_limited_response()
        try:
            order, access_mode = order_service.get_accessible_order_with_mode(request, ref)
        except Http404:
            return Response(
                {
                    "detail": _copy_message(
                        "TRACKING_NOT_FOUND_MESSAGE",
                        "Confira o link do pedido ou fale com a equipe.",
                    ),
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        key = remote_mutations.idempotency_key_from_request(request, fallback=f"repayment-pix:{ref}")

        def execute_switch() -> tuple[dict, int]:
            try:
                payment_service.switch_repayment_to_pix(order)
            except payment_service.RepaymentSwitchRefused as refusal:  # silêncio-deliberado: a recusa volta ao cliente como 409, com o motivo
                return {"detail": refusal.message, "error_code": refusal.code}, status.HTTP_409_CONFLICT
            order.refresh_from_db()
            serializer = OrderTrackingSerializer(_tracking_payload(order, access_mode))
            return dict(serializer.data), status.HTTP_200_OK

        try:
            result = remote_mutations.run_idempotent_mutation(
                scope=f"order-repayment-pix:{ref}",
                key=key,
                execute=execute_switch,
                cache_response=lambda _body, code: code < 400,
            )
        except remote_mutations.RemoteMutationInProgress:
            return Response(
                {"detail": "A troca para Pix já está em andamento.", "error_code": "mutation_in_progress"},
                status=status.HTTP_409_CONFLICT,
            )
        return Response(result.response_body, status=result.response_code)


@extend_schema_view(
    post=extend_schema(
        tags=["tracking"],
        summary="Ask the shop's manager to contact the customer (low rating, or cancel after preparation)",
        responses={
            200: OrderTrackingSerializer,
            404: DetailSerializer,
            409: OpenApiResponse(description="The rating does not offer a contact request."),
        },
    ),
)
class OrderContactRequestView(APIView):
    """POST /api/v1/orders/{ref}/contact-request/: a ouvidoria.

    ``origin``: ``rating`` (padrão, depois da nota baixa) ou ``cancellation`` (quis
    cancelar com o preparo já começado).
    """

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]
    throttle_classes = []

    def post(self, request, ref: str):
        if _request_is_rate_limited(
            request,
            group="storefront-api-order-contact-request",
            rate="10/m",
            method="POST",
        ):
            return _rate_limited_response()
        try:
            order, access_mode = order_service.get_accessible_order_with_mode(request, ref)
        except Http404:
            return Response(
                {
                    "detail": _copy_message(
                        "TRACKING_NOT_FOUND_MESSAGE",
                        "Confira o link do pedido ou fale com a equipe.",
                    ),
                },
                status=status.HTTP_404_NOT_FOUND,
            )
        from shopman.shop.services import customer_contact

        origin = str(request.data.get("origin") or customer_contact.ORIGIN_RATING).strip()
        if origin not in customer_contact.ORIGINS:
            return Response(
                {"detail": "Origem do pedido de contato inválida.", "field": "origin"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            key = remote_mutations.idempotency_key_from_request(request, fallback=f"contact-request:{origin}:{ref}")
        except remote_mutations.RemoteMutationConflict as exc:
            return Response(
                {"detail": str(exc), "error_code": "idempotency_conflict"},
                status=status.HTTP_409_CONFLICT,
            )

        def execute_request() -> tuple[dict, int]:
            try:
                customer_contact.request_contact(order, origin=origin)
            except customer_contact.ContactRequestUnavailable:
                return (
                    {
                        "detail": (
                            "Este pedido não tem uma avaliação que peça contato."
                            if origin == customer_contact.ORIGIN_RATING
                            else "Este pedido ainda pode ser cancelado por aqui, ou já foi encerrado."
                        ),
                        "error_code": "contact_request_not_applicable",
                    },
                    status.HTTP_409_CONFLICT,
                )
            order.refresh_from_db()
            response = OrderTrackingSerializer(_tracking_payload(order, access_mode))
            return dict(response.data), status.HTTP_200_OK

        try:
            result = remote_mutations.run_idempotent_mutation(
                scope=remote_mutations.mutation_scope("order-contact-request", ref),
                key=key,
                fingerprint=remote_mutations.mutation_fingerprint({"order_ref": ref, "origin": origin}),
                execute=execute_request,
            )
        except remote_mutations.RemoteMutationInProgress:
            return Response(
                {"detail": "O pedido de contato já está sendo registrado.", "error_code": "mutation_in_progress"},
                status=status.HTTP_409_CONFLICT,
            )
        except remote_mutations.RemoteMutationConflict:
            return Response(
                {
                    "detail": "Esta tentativa pertence a outra solicitação. Atualize e tente novamente.",
                    "error_code": "idempotency_conflict",
                },
                status=status.HTTP_409_CONFLICT,
            )
        return Response(result.response_body, status=result.response_code)


@extend_schema_view(
    post=extend_schema(
        tags=["tracking"],
        summary="Rate completed order by ref",
        responses={
            200: OrderTrackingSerializer,
            400: DetailSerializer,
            404: DetailSerializer,
            409: OpenApiResponse(description="Order cannot be rated."),
        },
    ),
)
class OrderRateView(APIView):
    """POST /api/v1/orders/{ref}/rate/ — register one customer rating."""

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]
    throttle_classes = []

    def post(self, request, ref: str):
        if _request_is_rate_limited(
            request,
            group="storefront-api-order-rate",
            rate="20/m",
            method="POST",
        ):
            return _rate_limited_response()
        try:
            order, access_mode = order_service.get_accessible_order_with_mode(request, ref)
        except Http404:
            return Response(
                {
                    # Dialeto canônico do storefront: só {detail, field, errors}.
                    # O título humano do 404 é responsabilidade da tela (presentation),
                    # não do payload de erro da API.
                    "detail": _copy_message(
                        "TRACKING_NOT_FOUND_MESSAGE",
                        "Confira o link do pedido ou fale com a equipe.",
                    ),
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        if access_mode == order_service.ACCESS_CAPABILITY:
            return login_required_response(order.ref, "rate")

        try:
            rating = int((request.data if hasattr(request, "data") else {}).get("rating"))
        except (TypeError, ValueError):
            rating = 0
        comment = str((request.data if hasattr(request, "data") else {}).get("comment") or "").strip()
        if rating < 1 or rating > 5:
            return Response({"detail": "Avaliação deve ficar entre 1 e 5."}, status=400)

        key = remote_mutations.idempotency_key_from_request(
            request,
            fallback=f"rate:{ref}",
        )

        def execute_rate() -> tuple[dict, int]:
            nonlocal order
            from shopman.shop.services.customer_orders import can_rate, lock_customer_order
            order = lock_customer_order(order.ref)
            if not can_rate(order):
                return (
                    {
                        "detail": "Este pedido ainda não pode ser avaliado.",
                        "error_code": "order_not_rateable",
                    },
                    status.HTTP_409_CONFLICT,
                )

            from shopman.shop.services.customer_orders import save_customer_rating
            save_customer_rating(order, rating=rating, comment=comment)
            # Nota baixa (≤2) vira alerta do operador: o gestor age enquanto o
            # cliente ainda lembra, e a nota deixa de morrer no JSONField. Não pode
            # derrubar a resposta da avaliação — best-effort, debounced no helper.
            if rating <= 2:
                _alert_low_rating(order, rating, comment)
            # Mesmo contrato de resposta das demais mutações (cancel/confirm):
            # o payload volta pelo serializer canônico, não como dict cru.
            serializer = OrderTrackingSerializer(_tracking_payload(order, access_mode))
            return dict(serializer.data), status.HTTP_200_OK

        try:
            result = remote_mutations.run_idempotent_mutation(
                scope=f"order-rate:{ref}",
                payload={"rating": rating, "comment": comment[:500]}, local_atomic=True,
                key=key,
                execute=execute_rate,
                cache_response=lambda _body, code: code < 400,
            )
        except remote_mutations.RemoteMutationInProgress:
            return Response(
                {"detail": "Avaliação já está em andamento.", "error_code": "mutation_in_progress"},
                status=status.HTTP_409_CONFLICT,
            )
        return Response(result.response_body, status=result.response_code)
