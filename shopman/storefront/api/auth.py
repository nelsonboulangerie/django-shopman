"""Storefront auth session API for API-first storefront clients."""
from __future__ import annotations

import logging

from django.conf import settings
from django.contrib.auth import logout as django_logout
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_protect
from django_ratelimit.decorators import ratelimit
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import serializers, status
from rest_framework.authentication import SessionAuthentication
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from shopman.shop.projections import customer_context
from shopman.shop.services import access as access_service
from shopman.shop.services import account as account_service
from shopman.shop.services import auth as auth_service
from shopman.shop.services import storefront_links
from shopman.shop.services.session_transfer import CART_ONLY_METADATA_KEY
from shopman.storefront.constants import HAS_AUTH, STOREFRONT_CHANNEL_REF
from shopman.storefront.identity import (
    IDENTITY_DEVICE,
    IDENTITY_NUMBER,
    IDENTITY_SESSION_KEY,
    get_authenticated_customer,
    identity_strength,
    knows_only_the_number,
)
from shopman.storefront.intents._phone import normalize_phone_input
from shopman.storefront.intents.auth import clean_display_name, needs_confirmation

logger = logging.getLogger(__name__)


SessionSerializer = inline_serializer(
    name="StorefrontAuthSession",
    fields={
        "is_authenticated": serializers.BooleanField(),
        "customer_ref": serializers.CharField(allow_blank=True),
        "customer_name": serializers.CharField(allow_blank=True),
        "customer_phone": serializers.CharField(allow_blank=True),
        "customer_email": serializers.CharField(allow_blank=True),
        "requires_welcome": serializers.BooleanField(),
        "welcome_asks_name": serializers.BooleanField(),
        "welcome_asks_marketing": serializers.BooleanField(),
        "welcome_suggested_name": serializers.CharField(allow_blank=True),
    },
)


def _session_payload(customer) -> dict:
    if not customer:
        return {
            "is_authenticated": False,
            "customer_ref": "",
            "customer_name": "",
            "customer_phone": "",
            "customer_email": "",
            "requires_welcome": False,
            "welcome_asks_name": False,
            "welcome_asks_marketing": False,
            "welcome_suggested_name": "",
        }

    customer_name = getattr(customer, "name", "") or ""
    # O gate de boas-vindas do login é SÓ o nome (vazio ou importado sujo):
    # `requires_welcome` == `welcome_asks_name`. A pergunta de novidades (nunca
    # respondida — ver `customer_context.marketing_prompt_pending`) sai em
    # `welcome_asks_marketing` e a loja a faz por conta própria, num sheet na
    # página de destino — nunca como passo de entrada.
    asks_name = needs_confirmation(customer_name)
    return {
        "is_authenticated": True,
        "customer_ref": getattr(customer, "ref", "") or "",
        "customer_name": customer_name,
        "customer_phone": getattr(customer, "phone", "") or "",
        "customer_email": getattr(customer, "email", "") or "",
        "requires_welcome": asks_name,
        "welcome_asks_name": asks_name,
        "welcome_asks_marketing": customer_context.marketing_prompt_pending(customer),
        "welcome_suggested_name": clean_display_name(customer_name),
    }


class SessionView(APIView):
    """GET /api/v1/auth/session/ — current customer identity as JSON."""

    permission_classes = [AllowAny]
    authentication_classes = []

    @extend_schema(tags=["auth"], summary="Current storefront session", responses={200: SessionSerializer})
    def get(self, request):
        customer = get_authenticated_customer(request)
        return Response(_session_payload(customer))


class LogoutView(APIView):
    """POST /api/v1/auth/logout/ — end Django auth session as JSON."""

    permission_classes = [AllowAny]
    authentication_classes = []

    @extend_schema(tags=["auth"], summary="Logout storefront session", responses={200: SessionSerializer})
    def post(self, request):
        preserved = {}
        if hasattr(request, "session"):
            preserved = auth_service.preserved_session_values(request.session)

        django_logout(request)

        if hasattr(request, "session"):
            for key, value in preserved.items():
                request.session[key] = value
            # A sacola fica; o preço de quem saiu, não (OC-09): o próximo a usar este
            # navegador lê o preço público.
            from shopman.storefront.cart import CartService

            CartService.release_customer_pricing(request)

        response = Response(_session_payload(None))
        auth_service.revoke_current_device(request=request, response=response)
        return response


def _carried_strength(metadata) -> str:
    """A força que o token CARREGA, quando ele é uma travessia de navegador.

    ⚠️ Carrega, nunca promove. A travessia existe para levar a sessão de dentro do
    navegador embutido do WhatsApp para o navegador de verdade da pessoa (potes de cookie
    são separados — o do WKWebView não é o do Safari). Se ela chegou sabendo só o número, do
    outro lado continua sabendo só o número.

    Promover aqui seria transformar "trocar de navegador" em prova de identidade, o que é
    absurdo: é a mesma pessoa no mesmo aparelho, com a mesma dúvida.
    """
    if not isinstance(metadata, dict) or metadata.get("login_source") != "handoff":
        return ""
    carried = str(metadata.get("identity_strength") or "")
    return carried if carried in (IDENTITY_DEVICE, IDENTITY_NUMBER) else IDENTITY_NUMBER


def _record_identity_strength(request, metadata, *, customer) -> None:
    """Marcar a sessão quando ela nasceu de um link de campanha.

    ⚠️ E consultar o APARELHO antes de marcar como fraca: se este navegador já carrega o
    cookie de confiança da pessoa (`DeviceTrustService.check`), nós sabemos que é ela —
    o link foi só conveniência, e não há nada a reduzir. É o celular dela, que é o caso da
    esmagadora maioria de quem volta.
    """
    carried = _carried_strength(metadata)
    if carried:
        request.session[IDENTITY_SESSION_KEY] = carried
        return

    if not isinstance(metadata, dict) or metadata.get("login_source") != "campaign":
        return

    trusted = False
    try:
        if customer is not None:
            trusted = auth_service.device_is_trusted(
                request,
                customer_uuid=customer.subject_id,
            )
    except Exception:  # silêncio-deliberado: falha fechado para a identidade FRACA, que só reduz o que aparece
        # Na dúvida, a identidade é a FRACA: reduzir o que aparece é degradação segura;
        # assumir confiança que não se verificou não é.
        logger.debug("access_link: device trust check degraded", exc_info=True)

    request.session[IDENTITY_SESSION_KEY] = (
        IDENTITY_DEVICE if trusted else IDENTITY_NUMBER
    )


def _declare_adult(request, customer) -> None:
    """Carimbar a declaração de maioridade feita ao entrar (toda porta de entrada).

    A nota ao lado do botão da loja diz "Ao continuar, você confirma que é maior de
    idade e aceita os Termos de uso". Quem passou por ela e autenticou — por código,
    aparelho reconhecido, access link ou passkey — declarou; o carimbo em
    ``Customer.metadata["adult_declaration"]`` é a evidência que o marketing direto
    lê (``marketing_age.is_proved_adult``). Idempotente: a primeira fica.

    A entrada NÃO pode falhar por causa do carimbo: sem ele a pessoa só fica fora
    do marketing direto (fail-closed do lado do envio) e volta a ser carimbada no
    próximo login. Por isso a falha vira aviso no log, com traceback, e a sessão
    segue.
    """
    if customer is None:
        return
    try:
        account_service.record_adult_declaration(
            customer, ip_address=auth_service.client_ip(request)
        )
    except Exception:  # silêncio-deliberado: a sessão abre mesmo sem o carimbo; sem ele o marketing direto exclui a pessoa (fail-closed) e o próximo login carimba
        logger.warning("auth.adult_declaration_failed customer=%s", getattr(customer, "ref", "?"), exc_info=True)


def _access_link_redirect(metadata: dict | None) -> str:
    """Derive the Nuxt store destination from AccessLink metadata.

    The destination is owned by the backend (no client-supplied ``next``), so a
    magic link can only ever land on a safe in-store path.
    """
    from shopman.shop.services import storefront_links

    meta = metadata if isinstance(metadata, dict) else {}
    order_ref = str(meta.get("order_ref") or "")
    action = str(meta.get("action") or "")
    if order_ref:
        # PAYMENT-TRACKING-MERGE: pagamento é um degrau do acompanhamento, não uma
        # tela. Um magic link de pagamento aterrissa no próprio acompanhamento.
        if action == "reorder":
            return storefront_links.path_order_history()
        return storefront_links.path_order_tracking(order_ref)
    # A destination folded into the token at creation (e.g. ManyChat → /checkout).
    # It was validated as a safe relative path when minted; re-check defensively.
    next_path = str(meta.get("next") or "")
    if next_path.startswith("/") and not next_path.startswith("//"):
        return next_path
    return storefront_links.path_home()


def _login_redirect(metadata: dict | None, browser_destination: str) -> str:
    """O destino depois da troca: o do link, ou o que este navegador guardou ao entrar.

    O pedido de um link (``order_ref``) e o destino que veio com a referência NB-… do
    site ganham sempre: são o contexto daquela entrada. Sem eles, o ``next`` do link é o
    genérico de quem o pediu (o ``"/menu"`` do ManyChat), e o destino guardado por este
    navegador ao começar a entrar (``access.remember_login_destination``) diz melhor
    para onde a pessoa ia: foi ela que tocou em Finalizar (DEV-2026-092).
    """
    meta = metadata if isinstance(metadata, dict) else {}
    if browser_destination and not meta.get("order_ref") and not access_service.link_carries_site_context(meta):
        return browser_destination
    return _access_link_redirect(metadata)


def _browser_cart_has_items(request) -> bool:
    try:
        from shopman.storefront.cart import CartService

        return bool(CartService.has_items(request))
    except Exception:  # silêncio-deliberado: sem a leitura da sacola o aviso de sacola que não veio continua saindo, como antes
        logger.debug("access_link_browser_cart_check_degraded", exc_info=True)
        return False


def _access_link_metadata_for_customer(metadata: dict | None, customer) -> dict | None:
    if not isinstance(metadata, dict):
        return metadata
    order_ref = str(metadata.get("order_ref") or "").strip()
    if not order_ref:
        return metadata

    from shopman.storefront.services import orders as order_service

    order = order_service.find_order(order_ref)
    if order is not None and order_service.customer_can_access_order(customer, order):
        return metadata

    logger.warning(
        "access_link_order_grant_denied order=%s customer_uuid=%s",
        order_ref,
        getattr(customer, "uuid", None),
    )
    return {**metadata, "order_ref": ""}


@method_decorator(csrf_protect, name="dispatch")
@method_decorator(ratelimit(key="user_or_ip", rate="10/m", method="POST", block=False), name="dispatch")
class AccessLinkExchangeView(APIView):
    """POST /api/v1/auth/access/ — exchange a magic-link token for a session.

    The customer clicks ``…/a?t=<token>`` on the store; the Nuxt page posts the
    token here (through the BFF), so the session cookie is established on the
    store host. Returns the session payload plus the backend-derived ``redirect``
    destination (from the token metadata).
    """

    permission_classes = [AllowAny]
    authentication_classes = []

    @extend_schema(tags=["auth"], summary="Exchange a magic-link token for a session")
    def post(self, request):
        if getattr(request, "limited", False):
            return Response(
                {"detail": "Muitas tentativas. Aguarde alguns minutos."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        payload = request.data if hasattr(request, "data") else {}
        token = str(payload.get("token") or payload.get("t") or "").strip()
        if not token:
            return Response({"detail": "Link inválido."}, status=status.HTTP_400_BAD_REQUEST)

        return exchange_access_token(request, token)


def exchange_access_token(request, token: str) -> Response:
    """Troca um access link por sessão. Um caminho só para o link da mensagem e para
    a aba de origem que entra sozinha (``WhatsAppVerifyClaimView``)."""
    if not HAS_AUTH:
        return Response({"ok": True, "redirect": storefront_links.path_home(), **_session_payload(None)})

    metadata = access_service.token_metadata(token)
    if isinstance(metadata, dict) and metadata.get(CART_ONLY_METADATA_KEY) is True:
        return _exchange_cart_only(request, token, metadata)
    # Antes do resgate: depois dele o token está gasto e a origem já não se lê.
    source = access_service.token_source(token)
    # E antes do login, que pode trocar a sessão: o destino que ESTE navegador guardou ao
    # começar a entrar pelo WhatsApp (DEV-2026-092). Só a resposta do WhatsApp o usa.
    browser_destination = (
        access_service.pop_login_destination(request) if source == "manychat" else ""
    )
    result = access_service.exchange_token(token, request)
    if not result.success:
        # ⚠️ Token gasto NÃO significa porta fechada. É o segundo toque na mesma
        # mensagem — e o uso único é justamente o que o torna comum: a pessoa clica,
        # compra, volta na conversa e clica outra vez. Se ela JÁ tem sessão, dizer
        # "este link expirou" é uma parede falsa, a informação mais desanimadora
        # possível para quem já está dentro.
        #
        # Quem sabe as duas coisas (token inválido E sessão existente) é o servidor. A
        # página não tem como responder isso numa carga nova: o estado do cliente
        # nasce vazio, e só o cookie sabe.
        already = get_authenticated_customer(request)
        if already is not None:
            logger.info("access_link_exchange_spent_but_session_alive")
            redirect_metadata = _access_link_metadata_for_customer(metadata, already)
            return Response({
                "ok": True,
                "already_authenticated": True,
                "redirect": _login_redirect(redirect_metadata, browser_destination),
                "identity_strength": identity_strength(request),
                **_session_payload(already),
            })
        logger.warning("access_link_exchange_failed error=%s", getattr(result, "error", "?"))
        return Response(
            {"detail": "Este link expirou ou já foi usado."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    if hasattr(request, "session"):
        request.session["origin_channel"] = access_service.resolve_origin(result)
        _record_identity_strength(request, metadata, customer=result.customer)

    customer = None
    try:
        if result.customer:
            customer = auth_service.customer_by_uuid(result.customer.subject_id)
    except Exception:  # silêncio-deliberado: sem cliente o payload sai anônimo; o link já foi trocado e o log guarda o traceback
        logger.debug("access_link_exchange: customer lookup degraded", exc_info=True)

    # A sacola que o link carrega: a da própria loja (código NB, travessia do
    # navegador) ou a oferta de outro canal (a conversa com a Nice).
    cart_transfer = _adopt_carried_cart(request, metadata, customer) if hasattr(request, "session") else None

    redirect_metadata = _access_link_metadata_for_customer(metadata, result.customer)
    _declare_adult(request, customer)

    payload = {
        "ok": True,
        "redirect": _login_redirect(redirect_metadata, browser_destination),
        "identity_strength": identity_strength(request),
        **_session_payload(customer),
    }
    if cart_transfer is not None:
        payload["cart_transfer"] = cart_transfer
    response = Response(payload)

    # ⚠️ Link nascido de uma MENSAGEM que a pessoa enviou (`source=manychat`) prova posse
    # do número — a mesma prova do OTP, que já confia no aparelho. Então este caminho
    # também confia: é o que faz a confirmação valer para sempre naquele celular, em vez
    # de virar pedágio semanal. Link que NÓS empurramos (`internal`, campanha) não
    # confia: mensagem se encaminha.
    #
    # ⚠️ Mas só enquanto o número tem prova recente NESTA conta (D3b): número sem uso
    # verificado há mais de 12 meses pode ter mudado de dono, e a mensagem prova o chip,
    # não a pessoa. Aí a sessão nasce sabendo só o número (dado pessoal reduzido) e o
    # aparelho não é confiado; a confirmação por código, que a tela já oferece, renova.
    number_lapsed = (
        source == "manychat"
        and result.customer is not None
        and auth_service.number_proof_expired(
            customer_uuid=result.customer.subject_id,
            phone=getattr(customer, "phone", "") or "",
        )
    )
    if number_lapsed:
        request.session[IDENTITY_SESSION_KEY] = IDENTITY_NUMBER
        payload["identity_strength"] = IDENTITY_NUMBER
    elif source == "manychat" and result.customer is not None:
        request.session[IDENTITY_SESSION_KEY] = IDENTITY_DEVICE
        try:
            auth_service.trust_device(
                response=response, customer_id=result.customer.subject_id, request=request,
            )
            payload["device_trusted"] = True
        except Exception:
            logger.warning("access_link_trust_failed", exc_info=True)
    # Só depois de saber a força da sessão: o pedido que o link carrega abre inteiro para
    # quem provou quem é. Para quem só conhece o número, a conta já o mostra reduzido.
    order_ref = str(metadata.get("order_ref") or "") if isinstance(metadata, dict) else ""
    order_allowed = isinstance(redirect_metadata, dict) and redirect_metadata.get("order_ref") == order_ref
    if order_ref and order_allowed and not knows_only_the_number(request):
        from shopman.storefront.services import orders as order_service

        order_service.grant_order_access(request, order_ref)
    # Handoff do site que expirou: entrou logado, mas a sacola não veio. Avisamos com
    # gentileza (copy configurável), sem bloquear a entrada. Ver ACCESS-LINK-UNIFICATION.
    # Mas a sacola que mora NESTE navegador não ficou para trás: quem começou a entrar aqui
    # continua com ela, e o aviso diria o contrário do que a tela mostra (DEV-2026-092).
    if (
        isinstance(metadata, dict)
        and metadata.get("handoff_expired")
        and not (browser_destination and _browser_cart_has_items(request))
    ):
        from shopman.shop.omotenashi import resolve_copy

        payload["handoff_expired"] = True
        payload["notice"] = resolve_copy("LOGIN_HANDOFF_EXPIRED", moment="*").message
    response.data = payload
    return response


def _exchange_cart_only(request, token: str, metadata: dict) -> Response:
    """O convite da Nice que leva SÓ a sacola (OC-18, #3529): o link se gasta e ninguém entra.

    Saiu pela autoridade de sacola (ADR-050), então não prova quem abre: a troca não abre
    sessão, não confia no dispositivo e não devolve dado de pessoa. A sacola chega sem dono
    e só com itens e quantidades (``session_transfer`` ``items_only``); quem já estava
    neste navegador continua como estava. A prova de quem é acontece no site, no fechamento.
    """
    if not access_service.redeem_without_session(token):
        return Response({"detail": "Este link expirou ou já foi usado."}, status=status.HTTP_400_BAD_REQUEST)
    customer = get_authenticated_customer(request)
    cart_transfer = _adopt_carried_cart(request, metadata, customer) if hasattr(request, "session") else None
    payload = {
        "ok": True,
        "redirect": _access_link_redirect(metadata),
        "identity_strength": identity_strength(request),
        **_session_payload(customer),
    }
    if cart_transfer is not None:
        payload["cart_transfer"] = cart_transfer
    return Response(payload)


def _adopt_carried_cart(request, metadata, customer) -> dict | None:
    """Aceita a sacola que o link carrega, pelo serviço de transferência (OC-15).

    Quem decide tudo (autorização, revisão, conflito, reserva, diferenças) é
    ``shop.services.session_transfer.accept``; aqui só se lê o pedido e se aponta o
    navegador para a sacola que o recibo devolve. A sacola da própria loja é adotada
    no mesmo canal e ganha da sacola velha do navegador (o porquê está em
    ``session_transfer._adopt_in_place``).

    Devolve o resumo para a resposta só quando a sacola veio de OUTRO canal:
    ``{"status": "accepted", "differences": [...]}`` ou ``{"status": "refused",
    "code": ...}``. Recusa nunca impede a entrada: a pessoa entra, e a sacola de
    origem segue onde estava.
    """
    from shopman.shop.services import session_transfer

    try:
        carried = session_transfer.carried_offer(metadata, channel_ref=STOREFRONT_CHANNEL_REF)
    except session_transfer.TransferRefused as refused:
        logger.warning("access_link_cart_transfer_invalid code=%s", refused.code)
        return {"status": "refused", "code": refused.code}
    if carried is None:
        return None
    if carried.dest_channel != STOREFRONT_CHANNEL_REF:
        # Uma oferta para a conversa (ou outro canal) nunca vira sacola deste navegador.
        logger.warning("access_link_cart_transfer_wrong_destination")
        return {"status": "refused", "code": "invalid_offer"}
    destination = session_transfer.TransferDestination(
        customer_ref=str(getattr(customer, "ref", "") or ""),
        identity_strength=identity_strength(request),
        session_key=str(request.session.get("cart_session_key") or ""),
        origin_channel=str(request.session.get("origin_channel") or ""),
    )
    try:
        receipt = session_transfer.accept(carried, dest_context=destination, actor="storefront")
    except session_transfer.TransferRefused as refused:
        logger.info("access_link_cart_transfer_refused code=%s same_channel=%s", refused.code, carried.same_channel)
        if carried.same_channel:
            return None
        return {"status": "refused", "code": refused.code}
    if destination.session_key and destination.session_key != receipt.dest_session_key:
        logger.info("access_link_cart_replaced_stale_local")
    request.session["cart_session_key"] = receipt.dest_session_key
    if carried.same_channel:
        return None
    return {"status": "accepted", "differences": receipt.differences}


def _normalize_payload_phone(payload: dict) -> str:
    raw = (
        payload.get("phone_normalized")
        or payload.get("phone")
        or payload.get("target")
        or ""
    )
    raw = str(raw).strip()
    phone_region = str(payload.get("phone_region") or "BR")
    international = phone_region == "INTL" or (raw.startswith("+") and not raw.startswith("+55"))
    return normalize_phone_input(raw, international=international) or ""


# Como cada canal se chama na frase que o cliente lê. Mapa explícito: o que não
# está aqui NÃO tem nome de canal, e a tela omite o canal em vez de inventar um.
_DELIVERY_LABELS = {
    "whatsapp": "WhatsApp",
    "sms": "SMS",
    "email": "e-mail",
}


def _delivery_response(delivery_method: str) -> dict:
    # Era `"SMS" if delivery_method == "sms" else "WhatsApp"`: QUALQUER método
    # que não fosse exatamente `sms` virava "WhatsApp" — console, e-mail,
    # fallback. Quem clicava em "Receber por SMS" e caía no fallback lia "Código
    # enviado por WhatsApp" e ia esperar numa caixa de entrada que nunca ia
    # tocar. Um `else` que chuta um canal é pior que não dizer canal nenhum:
    # label vazio manda a tela omitir a frase do canal, o que é verdade.
    label = _DELIVERY_LABELS.get(str(delivery_method or "").strip().lower(), "")
    doorman = getattr(settings, "DOORMAN", {}) or {}
    chain = doorman.get("DELIVERY_CHAIN", [])
    sender_class = str(doorman.get("MESSAGE_SENDER_CLASS") or "")
    return {
        "delivery_method": delivery_method,
        "delivery_label": label,
        "dev_console_hint": bool(
            getattr(settings, "DEBUG", False)
            and ("console" in chain or "ConsoleSender" in sender_class)
        ),
    }


@method_decorator(ratelimit(key="user_or_ip", rate="5/m", method="POST", block=False), name="dispatch")
class RequestCodeView(APIView):
    """POST /api/v1/auth/request-code/ — request OTP as JSON."""

    permission_classes = [AllowAny]
    authentication_classes = []

    @extend_schema(tags=["auth"], summary="Request storefront OTP")
    def post(self, request):
        if getattr(request, "limited", False):
            return Response(
                {"detail": "Muitas tentativas. Aguarde alguns minutos."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        payload = request.data if hasattr(request, "data") else {}
        phone = _normalize_payload_phone(payload)
        if not phone:
            return Response(
                {"detail": "Telefone inválido.", "field": "phone"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        delivery_method = str(payload.get("delivery_method") or "whatsapp").strip().lower()
        if delivery_method not in {"whatsapp", "sms"}:
            delivery_method = "whatsapp"

        if not HAS_AUTH:
            return Response({"ok": True, "phone": phone, **_delivery_response(delivery_method)})

        auth_result = auth_service.request_code(
            phone=phone,
            delivery_method=delivery_method,
            # IP real (XFF rightmost, TRUSTED_PROXY_DEPTH): atrás do LB,
            # REMOTE_ADDR é o proxy e o gate de IP bloquearia todo mundo junto.
            ip_address=auth_service.client_ip(request),
        )
        if not auth_result.success:
            if auth_service.auth_error_code(auth_result) == "cooldown":
                # Espera entre envios (G11): `error_code: cooldown`, os segundos
                # que faltam e o código que ainda vale (validade e canal), para a
                # tela voltar ao passo de digitar. Era "Aguarde" sem número, e
                # quem recarregava a página no passo do código ficava sem onde
                # digitar o código que já tinha chegado (beta 06/11, SMS-08).
                # Segue 400: o 429 desta rota é o limite por cliente (5/min).
                body = auth_service.code_cooldown_body(
                    auth_service.request_code_error_message(auth_result), auth_result, phone=phone,
                )
                if body["code_expires_at"]:
                    body.update(_delivery_response(getattr(auth_result, "delivery_method", None) or delivery_method))
                return Response(body, status=status.HTTP_400_BAD_REQUEST)
            return Response(
                auth_service.auth_error_body(
                    auth_service.request_code_error_message(auth_result), auth_result,
                ),
                status=status.HTTP_400_BAD_REQUEST,
            )

        actual_method = getattr(auth_result, "delivery_method", None) or delivery_method
        return Response({
            "ok": True,
            "phone": phone,
            # Timeout transparente: a validade do código é pública (o código não).
            "code_expires_at": getattr(auth_result, "expires_at", None) or "",
            # A espera do "Reenviar" vem do MESMO número que o servidor cobra
            # (G11). A tela tinha 30 s cravados e o doorman cobra 60: quem achava
            # o SMS demorado e tocava "Reenviar" entre 30 e 59 s levava
            # "Aguarde antes de solicitar um novo código" de um botão que a
            # própria tela tinha liberado.
            "resend_after_seconds": auth_service.code_resend_cooldown_seconds(),
            **_delivery_response(actual_method),
        })


@method_decorator(csrf_protect, name="dispatch")
@method_decorator(ratelimit(key="user_or_ip", rate="10/m", method="POST", block=False), name="dispatch")
class DeviceCheckView(APIView):
    """POST /api/v1/auth/device-check/ — skip OTP when trusted-device cookie is valid."""

    permission_classes = [AllowAny]
    authentication_classes = []

    @extend_schema(tags=["auth"], summary="Check trusted device for passwordless login")
    def post(self, request):
        if getattr(request, "limited", False):
            return Response(
                {"detail": "Muitas tentativas. Aguarde alguns minutos."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        payload = request.data if hasattr(request, "data") else {}
        phone = _normalize_payload_phone(payload)
        if not phone:
            return Response(
                {"detail": "Telefone inválido.", "field": "phone"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not HAS_AUTH:
            return Response({"ok": True, "trusted": False, "phone": phone, **_session_payload(None)})

        try:
            customer = auth_service.trusted_device_login(request, phone=phone)
        except auth_service.TrustedDeviceIdentityConflict as exc:
            # Falha fechado: o número tem mais de um dono e nenhum deles entra
            # por aqui. O mesmo recado sai do pedido de código logo depois.
            return Response(
                {"detail": exc.detail, "field": "phone"},
                status=status.HTTP_409_CONFLICT,
            )
        if not customer:
            return Response({"ok": True, "trusted": False, "phone": phone, **_session_payload(None)})

        _declare_adult(request, customer)
        return Response({"ok": True, "trusted": True, "phone": phone, **_session_payload(customer)})


@method_decorator(csrf_protect, name="dispatch")
@method_decorator(ratelimit(key="user_or_ip", rate="10/m", method="POST", block=False), name="dispatch")
class VerifyCodeView(APIView):
    """POST /api/v1/auth/verify-code/ — verify OTP and create session as JSON."""

    permission_classes = [AllowAny]
    authentication_classes = []

    @extend_schema(tags=["auth"], summary="Verify storefront OTP")
    def post(self, request):
        if getattr(request, "limited", False):
            return Response(
                {"detail": "Muitas tentativas. Aguarde alguns minutos."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        payload = request.data if hasattr(request, "data") else {}
        phone = _normalize_payload_phone(payload)
        code_input = str(payload.get("code") or "").strip()
        code_digits = "".join(ch for ch in code_input if ch.isdigit())
        if not phone:
            return Response(
                {"detail": "Telefone inválido.", "field": "phone"},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if len(code_digits) != 6:
            return Response(
                {"detail": "Informe os 6 números do código.", "field": "code"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not HAS_AUTH:
            return Response({"ok": True, "phone": phone, "customer_name": ""})

        auth_result = auth_service.verify_for_login(
            phone=phone,
            code_input=code_digits,
            request=request,
        )
        if not auth_result.success:
            return Response(
                auth_service.auth_error_body(
                    auth_service.verify_error_message(auth_result), auth_result, field="code",
                ),
                status=status.HTTP_400_BAD_REQUEST,
            )

        # O código provou quem é. O login da mesma pessoa mantém a sessão que já existia,
        # e a marca de "só o número" ficaria nela (sem marca, a identidade é a forte).
        request.session.pop(IDENTITY_SESSION_KEY, None)

        customer = None
        try:
            customer = auth_service.customer_by_uuid(auth_result.customer.subject_id)
        except Exception:
            logger.debug("auth.post degraded; using fallback", exc_info=True)
            customer = None
        _declare_adult(request, customer)

        session = _session_payload(customer)
        session["customer_name"] = auth_service.confirmed_customer_name(auth_result) or session["customer_name"]
        return Response({"ok": True, "phone": phone, **session})


class TrustDeviceView(APIView):
    """POST /api/v1/auth/trust-device/ — persist trusted-device cookie after OTP consent."""

    permission_classes = [AllowAny]
    authentication_classes = []

    @extend_schema(tags=["auth"], summary="Trust current device for future storefront logins")
    def post(self, request):
        customer_info = getattr(request, "customer", None)
        if customer_info is None:
            return Response({"detail": "Entre na sua conta para continuar."}, status=status.HTTP_401_UNAUTHORIZED)
        if knows_only_the_number(request):
            # Confiar o aparelho é PROMOVER: o cookie de confiança faz o próximo navegador
            # entrar forte (`device`), e forte libera passkey. Quem só provou o número (link
            # encaminhado) não promove a si mesmo; confirma o código antes, e é o step-up que
            # confia o aparelho.
            detail = "Confirme que é você com um código no seu número para lembrar este aparelho."
            return Response(
                {
                    "detail": detail,
                    "field": None,
                    "errors": {},
                    "error_code": "identity_confirmation_required",
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        payload = request.data if hasattr(request, "data") else {}
        trust_value = payload.get("trust", False)
        trust = trust_value is True or str(trust_value).strip().lower() in {"1", "true", "yes"}

        response = Response({"ok": True, "trusted": False})
        if trust:
            auth_service.trust_device(
                response=response,
                customer_id=customer_info.subject_id,
                request=request,
            )
            response.data["trusted"] = True
        return response

class BrowserHandoffView(APIView):
    """POST /api/v1/auth/handoff/ → um link de uso único para o navegador DE VERDADE dela.

    ⚠️ Existe por um fato de plataforma, não por capricho: o navegador embutido do WhatsApp é
    um WKWebView com **pote de cookie próprio**. Tudo o que ela conquistar ali — sessão,
    aparelho confiado — não existe no Safari que ela usa no resto do dia. "Confirmado para
    sempre neste aparelho" era, na prática, "neste webview".

    Em vez de sofrer isso, atravessamos de propósito: no momento em que já sabemos quem ela
    é, oferecemos o pulo, e a identidade nasce no pote que ela vai usar de verdade. O link é
    curto, de uso único, e **carrega a força que a sessão já tinha** — nunca mais que isso,
    porque trocar de navegador não é prova de identidade.

    É também a porta de entrada da passkey: cadastrar credencial dentro do webview do
    WhatsApp é irregular; no navegador de verdade, não é.
    """

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]

    #: Curto porque o pulo é imediato — ela toca e o navegador abre. Não é link para guardar,
    #: é um trilho entre dois navegadores do mesmo aparelho.
    HANDOFF_TTL_MINUTES = 3

    @extend_schema(tags=["auth"], summary="Mint a one-time link to the system browser")
    def post(self, request):
        customer = get_authenticated_customer(request)
        if not customer:
            return Response(
                {"detail": "Entre na sua conta para continuar."},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        payload = request.data if hasattr(request, "data") else {}
        raw_next = str((payload or {}).get("next") or "").strip()
        # Só caminho interno: o destino é a tela onde ela está, e aceitar URL de fora aqui
        # seria abrir redirect com sessão na mão.
        next_path = raw_next if raw_next.startswith("/") and not raw_next.startswith("//") else "/"

        try:
            url = access_service.mint_handoff_link(
                customer_uuid=customer.uuid,
                next_path=next_path,
                identity_strength=identity_strength(request),
                cart_session_key=str(request.session.get("cart_session_key") or ""),
                ttl_minutes=self.HANDOFF_TTL_MINUTES,
            )
        except Exception:
            logger.warning("browser_handoff_mint_failed", exc_info=True)
            url = ""

        if not url:
            return Response(
                {"detail": "Não foi possível abrir seu navegador agora."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return Response({"url": url, "expires_in_minutes": self.HANDOFF_TTL_MINUTES})

# ── Passkey: acesso rápido do aparelho, sem código nenhum ────────────
#
# ⚠️ A regra de segurança que decide o desenho: **cadastrar passkey exige identidade FORTE**.
# Uma sessão que só conhece o número (chegou por link de campanha, e mensagem se encaminha)
# não pode gravar uma credencial na conta de alguém — seria alguém cadastrando a própria chave
# no acesso de outra pessoa, e para sempre. Então cadastro pede confirmação antes; entrar, não.


def _passkey_credential(request) -> dict:
    payload = request.data if hasattr(request, "data") else {}
    credential = (payload or {}).get("credential")
    return credential if isinstance(credential, dict) else {}


class PasskeyRegisterOptionsView(APIView):
    """POST /api/v1/auth/passkey/register/options/ — o desafio para criar a credencial."""

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]

    @extend_schema(tags=["auth"], summary="Options to enroll a passkey")
    def post(self, request):
        customer = get_authenticated_customer(request)
        if not customer:
            return Response({"detail": "Entre na sua conta para continuar."}, status=401)
        if not auth_service.passkey_enabled():
            return Response({"detail": "Recurso indisponível."}, status=503)
        if knows_only_the_number(request):
            # Cadastrar credencial é o ato mais consequente da conta: vale para sempre. Quem
            # só provou o número confirma antes — e a tela já sabe oferecer esse toque.
            return Response(
                {
                    "detail": "Confirme que é você para ativar o acesso rápido.",
                    "error_code": "identity_confirmation_required",
                },
                status=403,
            )
        try:
            return Response(auth_service.passkey_registration_options(request, customer=customer))
        except Exception:
            logger.warning("passkey_register_options_failed", exc_info=True)
            return Response({"detail": "Não foi possível preparar agora."}, status=503)


class PasskeyRegisterView(APIView):
    """POST /api/v1/auth/passkey/register/ — guarda a chave pública que o aparelho criou."""

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]

    @extend_schema(tags=["auth"], summary="Finish enrolling a passkey")
    def post(self, request):
        customer = get_authenticated_customer(request)
        if not customer:
            return Response({"detail": "Entre na sua conta para continuar."}, status=401)
        if knows_only_the_number(request):
            return Response(
                {
                    "detail": "Confirme que é você para ativar o acesso rápido.",
                    "error_code": "identity_confirmation_required",
                },
                status=403,
            )

        credential = _passkey_credential(request)
        if not credential:
            return Response({"detail": "Pedido incompleto.", "field": "credential"}, status=400)

        label = str((request.data or {}).get("label") or "").strip()
        try:
            result = auth_service.passkey_register(
                request, customer=customer, credential=credential, label=label,
            )
        except auth_service.passkey_error() as err:
            return Response({"detail": str(err)}, status=400)
        return Response({"ok": True, "credential_id": result.credential_id, "label": result.label})


class PasskeyLoginOptionsView(APIView):
    """POST /api/v1/auth/passkey/login/options/ — desafio de login, sem pedir telefone.

    Sem `allowCredentials`: o navegador oferece as credenciais que ELE tem para o nosso
    domínio. É isso que faz o acesso rápido não precisar de identificação antes.
    """

    permission_classes = [AllowAny]
    authentication_classes = []

    @extend_schema(tags=["auth"], summary="Options to sign in with a passkey")
    def post(self, request):
        if not auth_service.passkey_enabled():
            return Response({"detail": "Recurso indisponível."}, status=503)
        try:
            return Response(auth_service.passkey_login_options(request))
        except Exception:
            logger.warning("passkey_login_options_failed", exc_info=True)
            return Response({"detail": "Não foi possível preparar agora."}, status=503)


@method_decorator(csrf_protect, name="dispatch")
@method_decorator(ratelimit(key="user_or_ip", rate="10/m", method="POST", block=False), name="dispatch")
class PasskeyLoginView(APIView):
    """POST /api/v1/auth/passkey/login/ — verifica a assinatura e abre a sessão.

    A sessão nasce com identidade FORTE: a credencial só assina para o nosso domínio (imune a
    phishing) e exigimos verificação local do aparelho. Não há nada a reduzir nem a confirmar depois.
    """

    permission_classes = [AllowAny]
    authentication_classes = []

    @extend_schema(tags=["auth"], summary="Sign in with a passkey")
    def post(self, request):
        if getattr(request, "limited", False):
            return Response(
                {"detail": "Muitas tentativas. Aguarde alguns minutos."}, status=429,
            )
        credential = _passkey_credential(request)
        if not credential:
            return Response({"detail": "Pedido incompleto.", "field": "credential"}, status=400)

        try:
            customer = auth_service.passkey_login(request, credential=credential)
        except auth_service.passkey_error() as err:
            return Response({"detail": str(err)}, status=400)

        request.session[IDENTITY_SESSION_KEY] = IDENTITY_DEVICE
        _declare_adult(request, customer)
        return Response({"ok": True, **_session_payload(customer)})
