"""Endpoints do login por WhatsApp (fluxo access-link): start, claim e revoke.

``start`` — guarda o contexto do site (sacola anônima + destino + a sessão que apertou
o botão) sob um código NB-XxXx e devolve o deep link ``wa.me`` pré-preenchido.
``claim`` — a aba que apertou o botão pergunta se a mensagem já chegou; se chegou, entra.
``revoke`` — o "Não foi você?" da mensagem desfaz essa entrada.
``events`` — o SSE da espera: avisa a aba que apertou o botão quando a liberação dela muda.

A mensagem continua trazendo o access link (``AccessLinkCreateView``), agora como
reserva. Ver o serviço em ``shopman.shop.services.whatsapp_verify`` e o guia do Flow
ManyChat em docs/guides/whatsapp-access-link.md.
"""

from __future__ import annotations

import logging

from django.http import Http404
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_protect
from django_ratelimit.decorators import ratelimit
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from shopman.shop.services import whatsapp_verify as wa

logger = logging.getLogger(__name__)


@method_decorator(
    ratelimit(key="ip", rate="10/m", method="POST", block=False), name="dispatch"
)
class WhatsAppVerifyStartView(APIView):
    """POST /api/v1/auth/whatsapp/start/ — start leve do login por WhatsApp.

    Guarda o contexto do site (sacola anônima + destino) sob um código NB-XxXx e
    devolve o deep link pré-preenchido. A mensagem libera a aba de origem, consultada
    pelo ``claim`` com backoff; o access link que o ManyChat devolve fica como reserva.
    """

    permission_classes = [AllowAny]
    authentication_classes = []

    @extend_schema(tags=["auth"], summary="Start WhatsApp login (access-link handoff)")
    def post(self, request):
        if getattr(request, "limited", False):
            return Response(
                {"detail": "Muitas tentativas. Aguarde alguns minutos."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )
        payload = request.data if hasattr(request, "data") else {}
        next_path = str((payload or {}).get("next") or "").strip()
        # A tela diz se é o app instalado: no iPhone o agente de usuário dele não diz.
        installed = (payload or {}).get("installed") is True
        cart_key = ""
        if hasattr(request, "session"):
            try:
                from shopman.storefront.cart import CartService

                if CartService.has_items(request):
                    cart_key = str(request.session.get("cart_session_key") or "")
            except Exception:
                logger.warning("wa_access.start_cart_context_check_failed", exc_info=True)

        from shopman.shop.services import access as access_service

        # O destino fica também com ESTE navegador (DEV-2026-092): o link da resposta pode
        # chegar sem a referência NB-… e abrir aqui mesmo, numa aba nova. Finalizar sem
        # sacola não é destino (a mesma régua da referência, ``start_access_link``).
        has_cart = bool(cart_key)
        access_service.remember_login_destination(
            request, next_path if (has_cart or not wa.is_checkout_next(next_path)) else "",
        )

        try:
            result = wa.start_access_link(
                cart_session_key=cart_key,
                next_path=next_path,
                origin=access_service.site_origin(request),
                origin_label=access_service.site_origin_label(request, installed=installed),
                from_phone=access_service.site_origin_is_phone(request),
            )
        except wa.WhatsAppVerifyUnavailable:
            return Response(
                {
                    "detail": (
                        "O WhatsApp da loja está indisponível agora. "
                        "Entre por SMS ou peça ajuda."
                    ),
                    "error_code": "whatsapp_unavailable",
                    "recovery": {"primary": "sms", "help_url": "/faq"},
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return Response(result)


@method_decorator(csrf_protect, name="dispatch")
@method_decorator(
    ratelimit(key="ip", rate="40/m", method="POST", block=False), name="dispatch"
)
class WhatsAppVerifyClaimView(APIView):
    """POST /api/v1/auth/whatsapp/claim/ — "a mensagem já chegou? posso entrar?".

    A aba que apertou o botão pergunta ao voltar a ficar visível (e devagar, enquanto
    está na tela). Não manda nada: a liberação é procurada pela impressão digital da
    sessão DESTE navegador, então só quem gerou o código a encontra.

    ``status``:

    - ``done``: entrou; vem o payload da sessão, igual ao do link;
    - ``awaiting_release``: a mensagem chegou (login começado no computador) e falta o
      toque no botão "Liberar o Chrome no Windows" da resposta. A tela diz isso, e não
      que a mensagem ainda não chegou (#3271). No celular a mensagem já libera;
    - ``pending``: nada chegou para este navegador ainda.
    """

    permission_classes = [AllowAny]
    authentication_classes = []

    @extend_schema(tags=["auth"], summary="Claim the WhatsApp login released for this browser")
    def post(self, request):
        if getattr(request, "limited", False):
            return Response(
                {"detail": "Muitas tentativas. Aguarde alguns minutos."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )
        from shopman.shop.services import access as access_service
        from shopman.storefront.api.auth import _session_payload, exchange_access_token
        from shopman.storefront.identity import get_authenticated_customer, knows_only_the_number

        release = access_service.pop_site_release(request)
        if not release or not release.get("confirmed"):
            # Quando o link de entrada abriu neste mesmo navegador, o cookie já é de quem
            # entrou, e a aba que esperava só percebe.
            # Sessão que só conhece o número (chegou por link de campanha e pediu para
            # confirmar) não conta: ela ainda espera a confirmação, não a tem.
            customer = get_authenticated_customer(request)
            if customer is not None and not knows_only_the_number(request):
                return Response({"status": "done", **_session_payload(customer)})
            # A mensagem chegou e a liberação espera o toque na resposta: dizer "pending"
            # aqui fazia a tela afirmar que a mensagem não tinha chegado.
            if release:
                return Response({"status": "awaiting_release"})
            return Response({"status": "pending"})

        response = exchange_access_token(request, str(release.get("token") or ""))
        if response.status_code != status.HTTP_200_OK:
            logger.warning("wa_access.claim_exchange_failed status=%s", response.status_code)
            return Response({"status": "pending"})

        access_service.record_site_release_login(
            str(release.get("revoke_ref") or ""), request=request, response=response,
        )
        response.data = {**response.data, "status": "done"}
        logger.info("wa_access.claim_done")
        return response


def whatsapp_login_events_view(request):
    """GET /api/v1/auth/whatsapp/events/ — SSE da espera da entrada pelo WhatsApp (#3810).

    O canal é ``login-<impressão digital da sessão>``, calculado aqui da sessão DESTE
    navegador: o cliente não escolhe canal, então só a aba que apertou o botão ouve o
    aviso da liberação dela. O aviso não leva nada: a aba pergunta o ``claim`` (o fetch
    canônico) e o poll dela segue como queda (ADR-016). Sem sessão, 404: o EventSource
    falha de vez e a aba fica no poll.
    """
    from shopman.doorman.services.link_state import origin_fingerprint

    from shopman.shop.eventstream import events as eventstream_view
    from shopman.shop.services import access as access_service

    session = getattr(request, "session", None)
    session_key = getattr(session, "session_key", None) or ""
    if not session_key:
        raise Http404
    origin = origin_fingerprint(session_key)
    # A régua do ``ShopmanChannelManager`` para ``login-``: só lê quem tem esta marca.
    request.user._shopman_login_origin = origin
    return eventstream_view(request, channels=[access_service.login_wait_channel(origin)])


@method_decorator(csrf_protect, name="dispatch")
@method_decorator(
    ratelimit(key="ip", rate="10/m", method="POST", block=False), name="dispatch"
)
class WhatsAppVerifyRevokeView(APIView):
    """POST /api/v1/auth/whatsapp/revoke/ — o "Não foi você?" da mensagem.

    Quem tem a referência é quem recebeu a mensagem no WhatsApp: o dono do número.
    Cancela a entrada que ainda não aconteceu ou derruba a que já aconteceu (sessão e
    dispositivo lembrado).
    """

    permission_classes = [AllowAny]
    authentication_classes = []

    @extend_schema(tags=["auth"], summary="Revoke a site login released by a WhatsApp message")
    def post(self, request):
        if getattr(request, "limited", False):
            return Response(
                {"detail": "Muitas tentativas. Aguarde alguns minutos."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )
        from shopman.shop.services import access as access_service

        payload = request.data if hasattr(request, "data") else {}
        ref = str((payload or {}).get("ref") or "").strip()
        if not ref or not access_service.revoke_site_release(ref):
            return Response(
                {"detail": "Este aviso já expirou ou o acesso já foi encerrado."},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response({"revoked": True})


@method_decorator(csrf_protect, name="dispatch")
@method_decorator(
    ratelimit(key="ip", rate="10/m", method="POST", block=False), name="dispatch"
)
class WhatsAppVerifyReleaseView(APIView):
    """POST /api/v1/auth/whatsapp/release/ — o botão da resposta do WhatsApp.

    "Liberar o Chrome no Windows" (login começado no computador): este toque, de quem
    recebeu a mensagem, é o que deixa a aba do computador entrar. No celular a resposta não
    tem este botão: a aba de origem entra quando a mensagem chega (DEV-2026-112/123). A
    página que chama (``/liberar-acesso``) lê a referência do fragmento, que
    nunca chega a log de HTTP; a prévia do link no WhatsApp não roda script e não libera.
    """

    permission_classes = [AllowAny]
    authentication_classes = []

    @extend_schema(tags=["auth"], summary="Release the computer tab that started a WhatsApp login")
    def post(self, request):
        if getattr(request, "limited", False):
            return Response(
                {"detail": "Muitas tentativas. Aguarde alguns minutos."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )
        from shopman.shop.services import access as access_service

        payload = request.data if hasattr(request, "data") else {}
        ref = str((payload or {}).get("ref") or "").strip()
        confirmed = access_service.confirm_site_release(ref) if ref else None
        if confirmed is None:
            return Response(
                {"detail": "Este pedido de entrada já venceu ou foi encerrado."},
                status=status.HTTP_404_NOT_FOUND,
            )
        logger.info("wa_access.release_confirmed")
        return Response({
            "released": True,
            "release_target": access_service.release_target(confirmed["origin_label"]),
        })
