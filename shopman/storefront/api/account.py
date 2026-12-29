"""Storefront Account API — profile, addresses, order history.

Consumes projections from the projection layer where applicable.
"""
from __future__ import annotations

import logging
from datetime import datetime

from django.http import FileResponse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django_ratelimit.decorators import ratelimit
from drf_spectacular.utils import OpenApiResponse, extend_schema, extend_schema_view
from rest_framework import status
from rest_framework.authentication import SessionAuthentication
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView
from shopman.utils.formatting import format_local

from shopman.shop.observability import ServerTimingMixin
from shopman.shop.omotenashi import resolve_copy
from shopman.shop.projections import customer_context
from shopman.shop.projections.types import Action
from shopman.shop.services import account as account_service
from shopman.shop.services import auth as auth_service
from shopman.shop.services import devices as device_service
from shopman.storefront.api import clean_name, clean_text
from shopman.storefront.identity import (
    IDENTITY_DEVICE,
    IDENTITY_SESSION_KEY,
    get_authenticated_customer,
    knows_only_the_number,
)
from shopman.storefront.intents.types import AddressIntent
from shopman.storefront.presentation.account import (
    FOOD_PREFERENCE_OPTIONS,
    NOTIFICATION_CHANNELS,
    build_account,
    present_food_prefs,
    present_notification_prefs,
)
from shopman.storefront.services import orders as order_service

from .actions import action_payload

# O portão do OTP de depuração mora no módulo de auth e é reusado — nunca
# reescrito. Ele falha fechado em três camadas (DEBUG, flag, segredo conferido
# por `compare_digest`), e uma segunda cópia da regra é uma segunda chance de
# alguma delas ficar para trás.
from .auth import _normalize_payload_phone
from .projections import projection_data
from .serializers import (
    AddressSerializer,
    CustomerProfileSerializer,
    DetailSerializer,
    OrderHistoryItemSerializer,
)

logger = logging.getLogger(__name__)

# Step-up de reautenticação: antes de ações destrutivas/sensíveis (excluir conta,
# exportar dados) exigimos uma reconfirmação de identidade por OTP, mesmo já logado.
# A confirmação marca a sessão por uma janela curta; delete/export checam essa marca.
STEP_UP_SESSION_KEY = "account_step_up"
STEP_UP_MAX_AGE_SECONDS = 600  # 10 minutos
# ``phone`` e ``email``: trocar um contato da conta é tomada de conta se feito por quem só
# conhece o número (link encaminhado). O código vai para o número ATUAL antes, e a marca
# vale para UMA troca: confirmada a mudança, ela é consumida.
# ``address``: a sessão que só conhecia o número confirma antes de mexer num endereço
# salvo (#3451). O código sobe a sessão a dispositivo e não abre a troca de contato.
STEP_UP_PURPOSES = frozenset({"export", "delete", "phone", "email", "address"})


def _mark_step_up(request, *, customer_uuid, purpose: str) -> None:
    if hasattr(request, "session"):
        request.session[STEP_UP_SESSION_KEY] = {
            "customer_uuid": str(customer_uuid),
            "purpose": purpose,
            "accepted_at": timezone.now().isoformat(),
        }


def _step_up_authorized_at(request, *, customer_uuid, purpose: str):
    session = getattr(request, "session", None)
    if session is None:
        return None
    raw = session.get(STEP_UP_SESSION_KEY)
    if not isinstance(raw, dict):
        return None
    if raw.get("customer_uuid") != str(customer_uuid) or raw.get("purpose") != purpose:
        return None
    try:
        accepted_at = datetime.fromisoformat(str(raw.get("accepted_at") or ""))
    except (TypeError, ValueError):  # silêncio-deliberado: carimbo ilegível vale como sem confirmação recente; o cliente confirma de novo
        return None
    if timezone.is_naive(accepted_at):
        return None
    age = (timezone.now() - accepted_at).total_seconds()
    return accepted_at if 0 <= age <= STEP_UP_MAX_AGE_SECONDS else None


def _consume_step_up(request, *, purpose: str) -> None:
    session = getattr(request, "session", None)
    if session is None:
        return
    raw = session.get(STEP_UP_SESSION_KEY)
    if isinstance(raw, dict) and raw.get("purpose") == purpose:
        session.pop(STEP_UP_SESSION_KEY, None)


def _step_up_required_response() -> Response:
    detail = "Confirme sua identidade para continuar."
    return Response(
        {"detail": detail, "field": None, "errors": {}, "code": "step_up_required"},
        status=status.HTTP_403_FORBIDDEN,
    )


def _contact_change_refused(request, customer, *, purpose: str) -> Response | None:
    """A cerca da troca de contato: sessão forte E código recente no número ATUAL.

    Sessão que só conhece o número (link encaminhado) nunca troca contato: a troca de
    telefone apontaria a conta para o número de quem recebeu o link, e o próximo código
    chegaria na mão dele. O step-up manda o código para o número de hoje, que é de quem
    a conta é; confirmado, a sessão fica forte e a marca vale 10 minutos.
    """
    if knows_only_the_number(request):
        return _step_up_required_response()
    if _step_up_authorized_at(request, customer_uuid=customer.uuid, purpose=purpose) is None:
        return _step_up_required_response()
    return None


#: Endereços que ESTA sessão criou. Quem só conhece o número digitou esses agora
#: (o checkout cria e logo dá o apelido); mexer neles não é mexer no cadastro de antes.
ADDRESSES_CREATED_HERE_KEY = "addresses_created_here"


def _remember_address_created_here(request, address_id) -> None:
    session = getattr(request, "session", None)
    if session is None or not knows_only_the_number(request):
        return
    created = [int(pk) for pk in session.get(ADDRESSES_CREATED_HERE_KEY, []) if str(pk).isdigit()]
    session[ADDRESSES_CREATED_HERE_KEY] = [*created, int(address_id)][-20:]


def _number_access_refused(request, *, address_id=None) -> Response | None:
    """Troca de dados pede acesso de DISPOSITIVO (D3a); o número sozinho não troca.

    Sessão que só conhece o número (link encaminhado, número sem prova recente) pede,
    vê os pedidos recentes e paga. Mexer no cadastro (nome, endereço salvo) passa
    pela mesma confirmação por código que a tela de perfil já oferece: ela devolve a
    sessão forte e o pedido segue. O endereço que a própria sessão acabou de criar
    fica livre: foi ela que o digitou.
    """
    if not knows_only_the_number(request):
        return None
    if address_id is not None:
        created = getattr(request, "session", {}).get(ADDRESSES_CREATED_HERE_KEY, [])
        if int(address_id) in {int(pk) for pk in created if str(pk).isdigit()}:
            return None
    return _step_up_required_response()


#: O que a sessão que só conhece o número enxerga do histórico (D3a): os pedidos
#: em andamento e os dos últimos dias. O histórico completo pede dispositivo.
NUMBER_ACCESS_HISTORY_DAYS = 30


def _recent_for_number_access(orders: list[dict]) -> list[dict]:
    from datetime import timedelta

    from django.utils import timezone

    cutoff = timezone.now() - timedelta(days=NUMBER_ACCESS_HISTORY_DAYS)
    return [
        order for order in orders
        if order.get("is_active") or (order.get("created_at") and order["created_at"] >= cutoff)
    ]


def _privacy_receipt_unavailable_response(*, operation: str) -> Response:
    action = "exportar seus dados" if operation == "export" else "excluir sua conta"
    return Response(
        {
            "detail": f"Não é possível {action} agora. Tente novamente mais tarde.",
            "error": {"code": "privacy_receipt_unavailable"},
        },
        status=status.HTTP_503_SERVICE_UNAVAILABLE,
    )


def _fmt_dt(value) -> str:
    if not value:
        return ""
    try:
        return format_local(value, "%d/%m/%Y às {clock}")
    except Exception:
        # A data do dispositivo sai crua na tela da conta.
        logger.warning("account.datetime_format_failed value=%r", value, exc_info=True)
        return str(value)


def _serialize_device(device: dict) -> dict:
    return {
        "id": device.get("id"),
        "label": device.get("label") or "Aparelho",
        "created_at": device.get("created_at").isoformat() if device.get("created_at") else None,
        "created_at_display": _fmt_dt(device.get("created_at")),
        "last_used_at": device.get("last_used_at").isoformat() if device.get("last_used_at") else None,
        "last_used_at_display": _fmt_dt(device.get("last_used_at")) or "Ainda não usado novamente",
        # "Londrina, PR · Brasil", ou vazio quando a leitura não foi confiável o bastante
        # para nomear a cidade. Vazio é resposta legítima e frequente — ver
        # `shopman/shop/services/ip_location.py`. Calculado na hora, nunca gravado.
        "approximate_city": device.get("approximate_city") or "",
        "is_current": bool(device.get("is_current")),
    }


def _serialize_address(addr, *, reduced: bool = False) -> dict:
    """O endereço para a tela. ``reduced`` esconde rua, número e coordenada.

    ⚠️ O padrão é o INTEIRO porque as rotas de escrita (criar/editar) devolvem o que
    acabaram de gravar — e quem gravou o endereço acabou de digitá-lo, então esconder ali
    não protegeria nada e só quebraria o formulário. A LEITURA da lista é que respeita a
    força da identidade.
    """
    if reduced:
        place = " · ".join(
            part for part in (
                getattr(addr, "neighborhood", "") or "", getattr(addr, "city", "") or "",
            ) if part
        )
        return {
            "id": addr.pk,
            "label": getattr(addr, "display_label", addr.label),
            "label_key": getattr(addr, "label", "home") or "home",
            "label_custom": getattr(addr, "label_custom", "") or "",
            "formatted_address": place or "Endereço salvo",
            "complement": "",
            "delivery_instructions": "",
            "is_default": addr.is_default,
            "route": "",
            "street_number": "",
            "neighborhood": getattr(addr, "neighborhood", "") or "",
            "city": getattr(addr, "city", "") or "",
            "state_code": "",
            "postal_code": "",
            "latitude": None,
            "longitude": None,
            "place_id": "",
        }
    return {
        "id": addr.pk,
        "label": getattr(addr, "display_label", addr.label),
        "label_key": getattr(addr, "label", "home") or "home",
        "label_custom": getattr(addr, "label_custom", "") or "",
        "formatted_address": addr.formatted_address,
        "complement": addr.complement or "",
        "delivery_instructions": addr.delivery_instructions or "",
        "is_default": addr.is_default,
        "route": getattr(addr, "route", "") or "",
        "street_number": getattr(addr, "street_number", "") or "",
        "neighborhood": getattr(addr, "neighborhood", "") or "",
        "city": getattr(addr, "city", "") or "",
        "state_code": getattr(addr, "state_code", "") or "",
        "postal_code": getattr(addr, "postal_code", "") or "",
        "latitude": getattr(addr, "latitude", None),
        "longitude": getattr(addr, "longitude", None),
        "place_id": getattr(addr, "place_id", None) or "",
    }


def _reorder_action(order_ref: str) -> dict:
    return projection_data(Action(
        ref="reorder",
        kind="mutation",
        label="Repetir pedido",
        priority="secondary",
        href=f"/api/v1/orders/{order_ref}/reorder/",
        method="POST",
        payload_schema={
            "type": "object",
            "properties": {
                "mode": {"type": "string", "enum": ["replace", "append"]},
                "idempotency_key": {"type": "string"},
            },
        },
        idempotency="required",
    ))


def _with_order_actions(order: dict) -> dict:
    order_ref = str(order.get("ref") or "")
    if not order_ref:
        return order
    return {**order, "actions": [_reorder_action(order_ref)]}


def _intent_from_payload(payload: dict, base=None) -> AddressIntent:
    def _field(name: str, default: str = "") -> str:
        if name in payload:
            value = payload.get(name)
            return (str(value) if value is not None else default).strip()
        if base is not None:
            return (getattr(base, name, None) or default) or default
        return default

    coords_payload = payload.get("coordinates")
    coordinates = None
    if isinstance(coords_payload, list | tuple) and len(coords_payload) == 2:
        try:
            coordinates = (float(coords_payload[0]), float(coords_payload[1]))
        except (TypeError, ValueError):
            coordinates = None

    return AddressIntent(
        label=_field("label", "home") or "home",
        label_custom=_field("label_custom"),
        formatted_address=_field("formatted_address"),
        route=_field("route"),
        street_number=_field("street_number"),
        neighborhood=_field("neighborhood"),
        city=_field("city"),
        state_code=_field("state_code"),
        postal_code=_field("postal_code"),
        complement=_field("complement"),
        delivery_instructions=_field("delivery_instructions"),
        place_id=_field("place_id") or None,
        is_default=bool(payload.get("is_default", getattr(base, "is_default", False) if base else False)),
        coordinates=coordinates,
        is_verified=coordinates is not None,
    )


def _profile_copy() -> dict:
    """Labels dos campos do Perfil, resolvidos do registro omotenashi (configurável
    no Admin). Fonte única — o Vue consome, sem hardcode. Nome dividido é a UX no ar."""
    def title(key: str, fb: str) -> str:
        return resolve_copy(key, moment="*", audience="*").title or fb

    def message(key: str, fb: str) -> str:
        return resolve_copy(key, moment="*", audience="*").message or fb

    return {
        "section_title": title("PROFILE_SECTION_TITLE", "Dados pessoais"),
        "name_label": title("PROFILE_NAME_LABEL", "Como quer ser chamado?"),
        "name_field": title("PROFILE_NAME_FIELD", "Nome"),
        "first_name_field": title("PROFILE_FIRST_NAME_FIELD", "Primeiro nome"),
        "last_name_field": title("PROFILE_LAST_NAME_FIELD", "Sobrenome"),
        "email_field": title("PROFILE_EMAIL_FIELD", "E-mail"),
        "birthday_field": title("PROFILE_BIRTHDAY_FIELD", "Aniversário"),
        "phone_field": title("PROFILE_PHONE_FIELD", "Telefone"),
        "edit_cta": title("PROFILE_EDIT_CTA", "Editar"),
        "missing_value": message("PROFILE_MISSING_VALUE", "Não informado"),
    }


def _account_copy() -> dict:
    """Copy do hub da conta (conta/index), do registro omotenashi. Saudação e título
    são labels; a despedida é mensagem. O Vue consome, sem hardcode."""
    def title(key: str, fb: str) -> str:
        return resolve_copy(key, moment="*", audience="*").title or fb

    def message(key: str, fb: str) -> str:
        return resolve_copy(key, moment="*", audience="*").message or fb

    return {
        "greeting_prefix": title("ACCOUNT_GREETING_PREFIX", "Olá"),
        "page_title": title("ACCOUNT_PAGE_TITLE", "Minha Conta"),
        "logout_farewell": message("LOGOUT_FAREWELL", "Até logo."),
    }


# Filtro da lista de pedidos → moment do registro (o "todos" cai no default "*").
_HISTORY_FILTER_MOMENT = {"ativos": "active", "anteriores": "past"}


def _history_empty_copy(filter_param: str) -> dict:
    """Vazio da lista de pedidos, resolvido do registro omotenashi por filtro
    (moment). Fonte única — o Vue consome com fallback só no carregamento."""
    moment = _HISTORY_FILTER_MOMENT.get(filter_param, "*")
    entry = resolve_copy("HISTORY_EMPTY", moment=moment, audience="*")
    return {
        "title": entry.title or "Você ainda não fez pedidos",
        "message": entry.message or "Que tal começar? Escolha algo fresquinho no cardápio.",
    }


def _addresses_copy() -> dict:
    """Copy da tela de Endereços (vazio), do registro omotenashi. O Vue consome
    com fallback só durante o carregamento."""
    entry = resolve_copy("ADDRESSES_EMPTY", moment="*", audience="*")
    return {
        "empty_title": entry.title or "Nenhum endereço salvo",
        "empty_message": entry.message or "Adicione um endereço para finalizar a próxima entrega com menos passos.",
    }


def _favorites_copy() -> dict:
    """Vazio de Favoritos, do registro omotenashi — mesma família de
    HISTORY_EMPTY/ADDRESSES_EMPTY. O Vue consome com fallback de carregamento e
    a copy passa a ser configurável no Admin, consistente com as demais telas."""
    entry = resolve_copy("FAVORITES_EMPTY", moment="*", audience="*")
    cta = resolve_copy("FAVORITES_EMPTY_CTA", moment="*", audience="*")
    return {
        "empty": {
            "title": entry.title or "Você ainda não salvou favoritos",
            "message": entry.message or "Toque no coração de um produto para encontrá-lo aqui na próxima visita.",
            "cta_label": cta.title or "Descobrir o cardápio",
            "cta_href": "/menu",
        },
    }


def _support_whatsapp_url() -> str:
    """O WhatsApp da padaria — a única saída que não depende de o cliente lembrar de nada."""
    try:
        from shopman.shop.models import Shop

        shop = Shop.load()
        return shop.whatsapp_url if shop else ""
    except Exception:
        # O cliente fica sem a saída do WhatsApp da padaria.
        logger.warning("storefront_account_support_whatsapp_failed", exc_info=True)
        return ""


def _contact_taken_response(exc) -> Response:
    """A recusa com SAÍDA — o dialeto canônico mais o superset do storefront.

    ``{detail, field, errors}`` é o que toda superfície entende; ``error_code``,
    ``title`` e ``actions`` são o superset que a loja já consome em recusas com
    recuperação (carrinho, rate-limit). Um front que só lê ``detail`` continua
    funcionando.

    ⚠️ PRIVACIDADE — a diferença que este payload guarda em relação ao gêmeo do
    PDV. O PDV manda ``candidates`` com nome, telefone e e-mail dos dois
    cadastros, porque é superfície de OPERADOR: quem está no balcão precisa saber
    com quem está falando para decidir. Aqui é superfície de CLIENTE e o
    solicitante é um desconhecido em relação ao dono do e-mail — nomear o dono
    seria vazar dado pessoal de terceiro para quem digitou um endereço qualquer.
    Então a loja diz que o e-mail não está disponível, aponta o campo, e oferece
    os dois caminhos que servem sem revelar nada: entrar na conta que já usa esse
    e-mail (se for dele, ele passa pelo OTP e prova), ou falar com a padaria (se
    não for, quem resolve é gente).

    Vale igual para o TELEFONE, e ali a privacidade aperta ainda mais: o número
    é a identidade de quem entra, então dizer de quem ele é entregaria a chave
    junto com o nome. Muda a copy, não a regra.
    """
    field = getattr(exc, "field", "email") or "email"
    is_phone = field == "phone"
    padrao = account_service.PHONE_TAKEN_DETAIL if is_phone else account_service.EMAIL_TAKEN_DETAIL
    detail = str(exc) or padrao

    actions = [
        action_payload(
            ref="sign_in_with_phone" if is_phone else "sign_in_with_email",
            kind="link",
            label="Entrar com esse número" if is_phone else "Entrar com esse e-mail",
            href="/entrar?next=/conta/seguranca" if is_phone else "/entrar?next=/conta/perfil",
            priority="primary",
            reason=(
                "Se a conta é sua, entre nela por esse número."
                if is_phone
                else "Se a conta é sua, entre nela pelo telefone cadastrado."
            ),
            idempotency="none",
        )
    ]
    whatsapp_url = _support_whatsapp_url()
    if whatsapp_url:
        actions.append(action_payload(
            ref="contact_whatsapp",
            kind="external",
            label="Falar com a padaria",
            href=whatsapp_url,
            priority="secondary",
            reason="A gente resolve com você pelo WhatsApp.",
            idempotency="none",
        ))

    return Response(
        {
            "detail": detail,
            "field": field,
            "errors": {field: [detail]},
            "error_code": "contact_already_taken",
            "title": "Confira o número" if is_phone else "Confira o e-mail",
            "actions": actions,
        },
        status=status.HTTP_409_CONFLICT,
    )


@extend_schema_view(
    get=extend_schema(
        tags=["account"],
        summary="Get customer profile",
        responses={200: CustomerProfileSerializer, 401: DetailSerializer},
    ),
    patch=extend_schema(
        tags=["account"],
        summary="Update customer profile",
        responses={
            200: CustomerProfileSerializer,
            400: DetailSerializer,
            401: DetailSerializer,
            # Contato já é de outro cadastro: recusa nomeada, com campo e saídas.
            409: DetailSerializer,
        },
    ),
)
class ProfileView(ServerTimingMixin, APIView):
    """
    GET /api/v1/account/profile/  → customer profile.
    PATCH /api/v1/account/profile/ → update first_name / last_name / email / birthday.
    Auth: Django auth via AuthCustomerMiddleware.
    """

    permission_classes = [AllowAny]
    # SessionAuthentication garante enforcement de CSRF no PATCH (cliente é Django
    # auth via login() no doorman). O front já envia o token; aqui passa a validar.
    authentication_classes = [SessionAuthentication]
    serializer_class = CustomerProfileSerializer

    def get(self, request):
        customer = get_authenticated_customer(request)
        if not customer:
            return Response({"detail": "Entre na sua conta para continuar."}, status=401)

        data = {
            "ref": customer.ref,
            "name": customer.name,
            "first_name": customer.first_name or "",
            "last_name": customer.last_name or "",
            "phone": customer.phone,
            "email": getattr(customer, "email", None) or "",
            "birthday": customer.birthday.isoformat() if getattr(customer, "birthday", None) else "",
        }
        serializer = CustomerProfileSerializer(data)
        return Response({**serializer.data, "copy": _profile_copy()})

    def patch(self, request):
        from datetime import date as date_type

        from shopman.storefront.intents.types import UNSET, ProfileUpdateIntent

        customer = get_authenticated_customer(request)
        if not customer:
            return Response({"detail": "Entre na sua conta para continuar."}, status=401)

        payload = request.data if hasattr(request, "data") else {}
        # Nomes vao para o ticket do KDS/pedido: sanitiza controle/bidi e limita
        # o comprimento antes de persistir (clean_name), nao so ``.strip()``.
        # PATCH de verdade: chave AUSENTE não é chave vazia. O portão de
        # boas-vindas manda só `first_name`; ler os quatro incondicionalmente
        # fazia dele um PUT, e `""` no e-mail significa APAGAR o ContactPoint
        # primário — o cliente perdia e-mail, sobrenome e aniversário só por
        # confirmar o próprio nome. Quem quer limpar um campo manda ele vazio.
        first_name = clean_name(payload.get("first_name"))
        if not first_name:
            return Response(
                {"detail": "Nome é obrigatório.", "field": "first_name"},
                status=400,
            )

        last_name = clean_name(payload["last_name"]) if "last_name" in payload else UNSET
        # `<` e `>` não existem em nome de gente, e um nome com `<img …>` vai para o
        # ticket da cozinha, para a notificação e para o Admin (beta 06/11). Recusar
        # com o campo apontado é melhor que limpar calado: a pessoa vê o que mudou.
        for field_name, value in (("first_name", first_name), ("last_name", last_name)):
            if isinstance(value, str) and NAME_MARKUP_CHARS.intersection(value):
                return Response(
                    {
                        "detail": NAME_MARKUP_DETAIL,
                        "field": field_name,
                        "errors": {field_name: [NAME_MARKUP_DETAIL]},
                    },
                    status=400,
                )
        email = clean_text(payload["email"]) if "email" in payload else UNSET
        # Trocar (ou apagar) o e-mail é trocar um contato da conta: a mesma cerca do
        # telefone. Mandar o MESMO e-mail de volta (o formulário manda todos os campos)
        # não é troca e não pede código.
        email_changes = email is not UNSET and (
            str(email or "").strip().lower() != str(getattr(customer, "email", "") or "").strip().lower()
        )
        if email_changes:
            refused = _contact_change_refused(request, customer, purpose="email")
            if refused is not None:
                return refused

        birthday = UNSET
        if "birthday" in payload:
            birthday_raw = clean_text(payload["birthday"])
            birthday = None
            if birthday_raw:
                try:
                    birthday = date_type.fromisoformat(birthday_raw)
                except ValueError:
                    birthday = None

        # Trocar nome ou aniversário é troca de dado (D3a): a sessão que só conhece o
        # número confirma antes. Salvar o formulário sem mudar nada não é troca.
        profile_changes = (
            first_name != (customer.first_name or "")
            or (last_name is not UNSET and last_name != (customer.last_name or ""))
            or (birthday is not UNSET and birthday != getattr(customer, "birthday", None))
        )
        if profile_changes:
            refused = _number_access_refused(request)
            if refused is not None:
                return refused

        intent = ProfileUpdateIntent(
            first_name=first_name,
            last_name=last_name,
            email=email,
            birthday=birthday,
        )
        try:
            updated = account_service.update_profile(customer.ref, intent)
        except account_service.ContactAlreadyTaken as exc:
            # A recusa que TEM motivo não pode cair no `except Exception` abaixo:
            # ali a frase real é descartada e o cliente lê "tente novamente"
            # sobre um problema que tentar de novo não resolve. Por isso este
            # handler vem SEMPRE antes do genérico.
            return _contact_taken_response(exc)
        except Exception:
            # Nunca devolver ``str(exc)`` ao cliente: vazaria nomes de modelo/campo
            # internos. Mensagem fixa pt-BR; o detalhe técnico fica só no log.
            logger.exception("storefront_account_profile_update_failed", extra={"customer_ref": customer.ref})
            return Response(
                {"detail": "Não foi possível atualizar seu perfil agora. Tente novamente."},
                status=400,
            )

        if email_changes:
            _consume_step_up(request, purpose="email")
        return Response(
            CustomerProfileSerializer({
                "ref": updated.ref,
                "name": updated.name,
                "first_name": updated.first_name or "",
                "last_name": updated.last_name or "",
                "phone": updated.phone,
                "email": getattr(updated, "email", None) or "",
                "birthday": updated.birthday.isoformat() if getattr(updated, "birthday", None) else "",
            }).data
        )


class AccountSummaryView(ServerTimingMixin, APIView):
    """GET /api/v1/account/summary/ — customer memory projection for Nuxt."""

    permission_classes = [AllowAny]
    authentication_classes = []

    @extend_schema(tags=["account"], summary="Customer account memory summary")
    def get(self, request):
        customer = get_authenticated_customer(request)
        if not customer:
            return Response({"detail": "Entre na sua conta para continuar."}, status=401)

        account = build_account(customer, reduced_addresses=knows_only_the_number(request))
        last_order = account.recent_orders[0] if account.recent_orders else None
        # Pedidos em andamento vêm prontos no summary: são o primeiro conteúdo da
        # tela da conta (e o único acesso razoável quando há mais de um ativo).
        # Leitura degrada para vazio — a conta responde mesmo com o histórico fora.
        try:
            active_orders = order_service.order_history_for_customer(
                customer_ref=customer.ref,
                phone=customer.phone,
                filter_param="ativos",
                limit=5,
            )
        except Exception:
            logger.warning(
                "storefront_account_active_orders_failed customer=%s",
                customer.ref,
                exc_info=True,
            )
            active_orders = []
        loyalty = None
        if account.loyalty:
            loyalty = {
                "tier": account.loyalty.tier,
                "tier_display": account.loyalty.tier_display,
                "points_balance": account.loyalty.points_balance,
                "stamps_current": account.loyalty.stamps_current,
                "stamps_target": account.loyalty.stamps_target,
                "stamps_completed": account.loyalty.stamps_completed,
                "stamps_range": list(account.loyalty.stamps_range),
                "transactions": [
                    {
                        "points": txn.points,
                        "description": txn.description,
                        "date_display": txn.date_display,
                        "is_credit": txn.is_credit,
                    }
                    for txn in account.loyalty.transactions
                ],
            }

        return Response({
            "copy": _account_copy(),
            "customer_first_name": account.customer_first_name,
            "recent_order_count": len(account.recent_orders),
            "active_order_count": order_service.active_order_count_for_customer(
                customer_ref=customer.ref,
                phone=customer.phone,
            ),
            # Total real (sem o teto de 10 dos recentes) — alimenta a frase
            # "X em andamento (Y no total)".
            "total_order_count": order_service.order_count_for_customer(
                customer_ref=customer.ref,
                phone=customer.phone,
            ),
            "active_orders": OrderHistoryItemSerializer(
                [_with_order_actions(order) for order in active_orders], many=True
            ).data,
            "last_order": {
                "ref": last_order.ref,
                "created_at_display": last_order.created_at_display,
                "total_display": last_order.total_display,
                "status_label": last_order.status_label,
                "item_count": last_order.item_count,
                "actions": [_reorder_action(last_order.ref)],
            } if last_order else None,
            "loyalty": loyalty,
            "food_preferences": [
                {"key": pref.key, "label": pref.label, "is_active": pref.is_active, "changes_menu": pref.changes_menu}
                for pref in account.food_pref_options
            ],
            "notification_preferences": [
                {
                    "key": pref.key,
                    "label": pref.label,
                    "description": pref.description,
                    "enabled": pref.enabled,
                    "order_notifications_enabled": pref.order_notifications_enabled,
                }
                for pref in account.notification_prefs
            ],
            "stock_alert_subscriptions": _stock_alert_preferences(customer),
        })


def _stock_alert_preferences(customer) -> list[dict]:
    """Active/paused purpose-specific opt-ins; never expose contact details."""
    from django.db.models import Q

    from shopman.storefront.models import StockAlertSubscription
    from shopman.storefront.services.stock_alerts import product_name

    rows = StockAlertSubscription.objects.filter(
        Q(customer_ref=customer.ref),
        revoked_at__isnull=True,
        proof_status="verified",
    )
    labels = dict(StockAlertSubscription.AlertType.choices)
    return [
        {
            "ref": str(row.ref),
            "sku": row.sku,
            "product_name": product_name(row.sku),
            "event_type": row.alert_type,
            "event_label": labels.get(row.alert_type, row.alert_type),
            "active": row.is_active,
            "requires_adult_confirmation": not row.adult_declared,
            "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        }
        for row in rows.order_by("sku", "alert_type", "pk")
    ]


@extend_schema_view(
    get=extend_schema(
        tags=["account"],
        summary="List customer addresses",
        responses={200: AddressSerializer(many=True), 401: DetailSerializer},
    ),
    post=extend_schema(
        tags=["account"],
        summary="Create address",
        responses={201: AddressSerializer, 400: DetailSerializer, 401: DetailSerializer},
    ),
)
class AddressListView(ServerTimingMixin, APIView):
    """
    GET/POST /api/v1/account/addresses/

    GET: Returns authenticated customer's addresses.
    POST: Creates a new address from JSON payload.
    Auth: Django auth via AuthCustomerMiddleware.
    """

    permission_classes = [AllowAny]
    # SessionAuthentication garante enforcement de CSRF nas mutations (POST/PATCH/
    # DELETE). O front já envia o token; aqui passa a validar.
    authentication_classes = [SessionAuthentication]
    serializer_class = AddressSerializer

    def get(self, request):
        customer = get_authenticated_customer(request)
        if not customer:
            return Response({"detail": "Entre na sua conta para continuar."}, status=401)

        addresses = customer.addresses.order_by("-is_default", "label")
        data = [
            _serialize_address(addr, reduced=knows_only_the_number(request))
            for addr in addresses
        ]
        serializer = AddressSerializer(data, many=True)
        # Envelope opt-in: a tela de Endereços pede ?include=copy para receber a
        # copy do vazio (registro omotenashi). O default segue array puro — o
        # checkout e o AddressPicker consomem a lista crua sem quebrar.
        if request.query_params.get("include") == "copy":
            return Response({"addresses": serializer.data, "copy": _addresses_copy()})
        return Response(serializer.data)

    def post(self, request):
        customer = get_authenticated_customer(request)
        if not customer:
            return Response({"detail": "Entre na sua conta para continuar."}, status=401)

        payload = request.data if hasattr(request, "data") else {}
        if not clean_text(payload.get("formatted_address")):
            return Response(
                {"detail": "Endereço é obrigatório.", "field": "formatted_address"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        intent = _intent_from_payload(payload)
        try:
            created = account_service.add_address(customer.ref, intent)
        except Exception:  # pragma: no cover - defensive
            logger.exception("storefront_account_address_create_failed", extra={"customer_ref": customer.ref})
            return Response(
                {"detail": "Não foi possível salvar o endereço. Revise os dados e tente novamente."},
                status=400,
            )

        _remember_address_created_here(request, created.pk)
        return Response(_serialize_address(created), status=status.HTTP_201_CREATED)


@extend_schema_view(
    patch=extend_schema(
        tags=["account"],
        summary="Update address",
        responses={200: AddressSerializer, 401: DetailSerializer, 404: DetailSerializer},
    ),
    delete=extend_schema(
        tags=["account"],
        summary="Delete address",
        responses={204: OpenApiResponse(description="Address deleted."), 401: DetailSerializer, 404: DetailSerializer},
    ),
    post=extend_schema(
        tags=["account"],
        summary="Set address as default",
        responses={200: AddressSerializer, 401: DetailSerializer, 404: DetailSerializer},
    ),
)
class AddressDetailView(APIView):
    """
    PATCH/DELETE/POST /api/v1/account/addresses/<pk>/

    PATCH: update address fields.
    DELETE: remove address.
    POST: set as default (when ?action=default).
    """

    permission_classes = [AllowAny]
    # SessionAuthentication garante enforcement de CSRF nas mutations (POST/PATCH/
    # DELETE). O front já envia o token; aqui passa a validar.
    authentication_classes = [SessionAuthentication]
    serializer_class = AddressSerializer

    def patch(self, request, pk: int):
        customer = get_authenticated_customer(request)
        if not customer:
            return Response({"detail": "Entre na sua conta para continuar."}, status=401)
        refused = _number_access_refused(request, address_id=pk)
        if refused is not None:
            return refused
        # get_address é escopado ao cliente (None para PK inexistente OU de outro
        # cliente) → 404 uniforme, sem oráculo de enumeração 403 vs 404.
        addr = account_service.get_address(customer.ref, pk)
        if not addr:
            return Response({"detail": "Endereço não encontrado."}, status=404)

        payload = request.data if hasattr(request, "data") else {}
        intent = _intent_from_payload(payload, base=addr)
        try:
            account_service.update_address(customer.ref, pk, intent)
        except Exception:  # pragma: no cover - defensive
            logger.exception(
                "storefront_account_address_update_failed",
                extra={"customer_ref": customer.ref, "address_id": pk},
            )
            return Response(
                {"detail": "Não foi possível atualizar o endereço. Revise os dados e tente novamente."},
                status=400,
            )

        addr = account_service.get_address(customer.ref, pk)
        return Response(_serialize_address(addr))

    def delete(self, request, pk: int):
        customer = get_authenticated_customer(request)
        if not customer:
            return Response({"detail": "Entre na sua conta para continuar."}, status=401)
        refused = _number_access_refused(request, address_id=pk)
        if refused is not None:
            return refused
        # 404 uniforme (get_address escopado ao cliente) fecha o oráculo de enumeração.
        if not account_service.get_address(customer.ref, pk):
            return Response({"detail": "Endereço não encontrado."}, status=404)

        account_service.delete_address(customer.ref, pk)
        return Response(status=status.HTTP_204_NO_CONTENT)

    def post(self, request, pk: int):
        action = request.query_params.get("action") or request.data.get("action")
        if action != "default":
            return Response({"detail": "Use ?action=default."}, status=400)
        customer = get_authenticated_customer(request)
        if not customer:
            return Response({"detail": "Entre na sua conta para continuar."}, status=401)
        refused = _number_access_refused(request, address_id=pk)
        if refused is not None:
            return refused
        # 404 uniforme (get_address escopado ao cliente) fecha o oráculo de enumeração.
        if not account_service.get_address(customer.ref, pk):
            return Response({"detail": "Endereço não encontrado."}, status=404)

        account_service.set_default_address(customer.ref, pk)
        addr = account_service.get_address(customer.ref, pk)
        return Response(_serialize_address(addr))


@extend_schema_view(
    get=extend_schema(
        tags=["account"],
        summary="Order history",
        responses={200: OrderHistoryItemSerializer(many=True), 401: DetailSerializer},
    ),
)
class OrderHistoryView(ServerTimingMixin, APIView):
    """
    GET /api/v1/account/orders/

    Returns last 20 orders for the authenticated customer.
    Auth: Django auth via AuthCustomerMiddleware.
    """

    permission_classes = [AllowAny]
    authentication_classes = []
    serializer_class = OrderHistoryItemSerializer

    def get(self, request):
        customer = get_authenticated_customer(request)
        if not customer:
            return Response({"detail": "Entre na sua conta para continuar."}, status=401)

        filter_param = request.query_params.get("filter") or "todos"
        if filter_param not in {"todos", "ativos", "anteriores"}:
            filter_param = "todos"
        data = order_service.order_history_for_customer(
            customer_ref=customer.ref,
            phone=customer.phone,
            filter_param=filter_param,
            limit=50,
        )
        number_only = knows_only_the_number(request)
        if number_only:
            # O número sozinho vê os pedidos recentes, não o histórico (D3a).
            data = _recent_for_number_access(data)
        serializer = OrderHistoryItemSerializer([_with_order_actions(order) for order in data], many=True)
        if number_only:
            recent = _recent_for_number_access(
                order_service.order_history_for_customer(
                    customer_ref=customer.ref, phone=customer.phone, filter_param="todos", limit=50,
                )
            )
            counts = {"total": len(recent), "active": sum(1 for order in recent if order.get("is_active"))}
        else:
            counts = {
                "total": order_service.order_count_for_customer(
                    customer_ref=customer.ref,
                    phone=customer.phone,
                ),
                "active": order_service.active_order_count_for_customer(
                    customer_ref=customer.ref,
                    phone=customer.phone,
                ),
            }
        return Response({
            "orders": serializer.data,
            # Contagens independem do filtro aplicado: a tela mostra
            # "X em andamento (Y no total)" seja qual for o recorte.
            "counts": counts,
            "copy": {"empty": _history_empty_copy(filter_param)},
        })


class ActiveOrderCountView(ServerTimingMixin, APIView):
    """GET /api/v1/account/orders/active/ — compact badge count."""

    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request):
        customer = get_authenticated_customer(request)
        if not customer:
            return Response({"count": 0})
        return Response({
            "count": order_service.active_order_count_for_customer(
                customer_ref=customer.ref,
                phone=customer.phone,
            )
        })


class FoodPreferenceToggleView(APIView):
    """POST /api/v1/account/preferences/food/ — mark (``enabled: true``) or unmark one food preference."""

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]

    def post(self, request):
        customer = get_authenticated_customer(request)
        if not customer:
            return Response({"detail": "Entre na sua conta para continuar."}, status=401)
        key = str((request.data if hasattr(request, "data") else {}).get("key") or "").strip()
        valid_keys = {option_key for option_key, _label in FOOD_PREFERENCE_OPTIONS}
        if key not in valid_keys:
            return Response({"detail": "Preferência inválida."}, status=400)
        enabled = request.data.get("enabled")
        if type(enabled) is not bool:
            return Response({"detail": "Informe ligado ou desligado.", "field": "enabled"}, status=400)

        prefs = present_food_prefs(account_service.set_food_preference(customer.ref, key, enabled=enabled))
        return Response({
            "food_preferences": [
                {"key": pref.key, "label": pref.label, "is_active": pref.is_active, "changes_menu": pref.changes_menu}
                for pref in prefs
            ]
        })


class NotificationPreferenceToggleView(APIView):
    """POST /api/v1/account/preferences/notifications/ — toggle one channel consent."""

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]

    def post(self, request):
        customer = get_authenticated_customer(request)
        if not customer:
            return Response({"detail": "Entre na sua conta para continuar."}, status=401)
        from shopman.shop.services import remote_mutations, sessions
        key = remote_mutations.idempotency_key_from_request(request, fallback=sessions.new_idempotency_key())
        def execute():
            response = self._post(request)
            return dict(response.data), response.status_code
        try:
            result = remote_mutations.run_idempotent_mutation(
                scope=remote_mutations.mutation_scope("web", "notification-preference", customer.ref), key=key,
                payload=request.data, execute=execute, local_atomic=True,
                cache_response=lambda body, code: code == 200,
            )
        except remote_mutations.RemoteMutationInProgress:
            return Response({"detail": "A preferência ainda está sendo salva.", "error_code": "mutation_in_progress"}, status=409)
        if result.response_code != 200:
            return Response(result.response_body, status=result.response_code)
        # A receipt is historical; show the current preference after a later opt-out.
        prefs = present_notification_prefs(
            account_service.enabled_notification_channels(customer.ref),
            blocked_order_channels=customer_context.blocked_order_notice_channels(customer.ref, account_service.NOTIFICATION_CONSENT_CHANNELS),
        )
        return Response({"notification_preferences": [{"key": p.key, "label": p.label, "description": p.description, "enabled": p.enabled, "order_notifications_enabled": p.order_notifications_enabled} for p in prefs]})

    def _post(self, request):
        customer = get_authenticated_customer(request)
        if not customer:
            return Response({"detail": "Entre na sua conta para continuar."}, status=401)
        channel = str((request.data if hasattr(request, "data") else {}).get("channel") or "").strip()
        valid_channels = {key for key, _label, _description in NOTIFICATION_CHANNELS}
        if channel not in valid_channels:
            return Response({"detail": "Canal inválido."}, status=400)

        enabled = request.data.get("enabled")
        if "enabled" in request.data and type(enabled) is not bool:
            return Response({"detail": "Informe ligado ou desligado.", "field": "enabled"}, status=400)
        if request.data.get("topic") == "order":
            if type(enabled) is not bool:
                return Response({"detail": "Informe ligado ou desligado.", "field": "enabled"}, status=400)
            account_service.set_order_notices(customer.ref, channel, enabled=enabled)
            return Response({})  # o ``post`` responde com as chaves de agora
        service = account_service.set_notification_consent if "enabled" in request.data else account_service.toggle_notification_consent
        prefs = present_notification_prefs(
            service(
                customer.ref,
                channel,
                # IP para o registro de consentimento (LGPD) resolvido pelo
                # helper canônico: rightmost do X-Forwarded-For respeitando
                # TRUSTED_PROXY_DEPTH — o leftmost é forjável pelo cliente.
                ip_address=auth_service.client_ip(request),
                **({"enabled": enabled} if "enabled" in request.data else {}),
            ),
            blocked_order_channels=customer_context.blocked_order_notice_channels(customer.ref, account_service.NOTIFICATION_CONSENT_CHANNELS),
        )
        return Response({
            "notification_preferences": [
                {
                    "key": pref.key,
                    "label": pref.label,
                    "description": pref.description,
                    "enabled": pref.enabled,
                    "order_notifications_enabled": pref.order_notifications_enabled,
                }
                for pref in prefs
            ]
        })


# A frase que a pessoa lê ao lado da chave no sheet de novidades
# (`surfaces/storefront-nuxt/app/components/MarketingPromptSheet.vue`): o rótulo
# da chave + a linha miúda. É gravada como evidência do consentimento, então tem
# de ser a MESMA da tela — o teste de contrato lê o .vue e confere. Mudou a
# copy? Sobe a versão. (v2 era o bloco "Novidades da Nelson" do passo de login,
# que virou sheet na página de destino em 17/09.)
#
# A chave é SÓ consentimento. A maioridade não entra na frase: foi declarada ao
# entrar (`account_service.record_adult_declaration`), em toda porta de entrada.
MARKETING_PROMPT_DISCLOSURE = (
    "Avisos pelo WhatsApp. "
    "Mude quando quiser em Preferências."
)
MARKETING_PROMPT_DISCLOSURE_VERSION = "storefront-welcome-whatsapp-pt-BR-v3"


class MarketingPromptView(APIView):
    """POST /api/v1/account/marketing-prompt/ — a resposta da pergunta de novidades.

    Corpo: ``{"whatsapp": bool}`` (ausente = ``false``). Idempotente: a primeira
    resposta carimba ``Customer.metadata["marketing_prompt_answered_at"]`` e o
    sheet de novidades da loja para de perguntar; repetir não regrava o carimbo.

    ⚠️ ``whatsapp=false`` (fechou o sheet sem ligar a chave) grava SÓ o
    carimbo. Nunca ``opted_out``: isso é proibição, e cala até o recado do
    próprio pedido naquele canal (`services/notification.py`). Ver
    `account_service.answer_marketing_prompt`.
    """

    permission_classes = [AllowAny]
    # SessionAuthentication = CSRF obrigatório no POST, como nas outras mutações da conta.
    authentication_classes = [SessionAuthentication]

    def post(self, request):
        customer = get_authenticated_customer(request)
        if not customer:
            return Response({"detail": "Entre na sua conta para continuar."}, status=401)
        payload = request.data if hasattr(request, "data") else {}
        whatsapp = payload.get("whatsapp", False)
        if type(whatsapp) is not bool:
            return Response({"detail": "Informe se quer receber novidades.", "field": "whatsapp"}, status=400)
        try:
            result = account_service.answer_marketing_prompt(
                customer.ref,
                whatsapp=whatsapp,
                # IP para o registro de consentimento (LGPD), pelo helper canônico.
                ip_address=auth_service.client_ip(request),
                disclosure_text=MARKETING_PROMPT_DISCLOSURE,
                disclosure_version=MARKETING_PROMPT_DISCLOSURE_VERSION,
            )
        except account_service.AccountUnavailable:
            return Response({"detail": "Entre na sua conta para continuar."}, status=401)
        return Response({"ok": True, **result})


def _devices_copy() -> dict:
    """Copy da tela de Segurança/aparelhos, resolvida do registro omotenashi
    (configurável no Admin). Fonte única — o Vue consome, sem hardcode."""
    def title(key: str, fb: str) -> str:
        return resolve_copy(key, moment="*", audience="*").title or fb

    def message(key: str, fb: str) -> str:
        return resolve_copy(key, moment="*", audience="*").message or fb

    return {
        "page_message": message("ACCOUNT_TRUSTED_DEVICES_MESSAGE", "Verifique os aparelhos confiáveis e controle seus dados pessoais."),
        "empty_title": title("DEVICE_LIST_EMPTY", "Nenhum aparelho confiável"),
        "empty_message": message("DEVICE_LIST_EMPTY", "Quando você optar por confiar neste aparelho no login, ele aparecerá aqui."),
        "current_badge": title("DEVICE_LIST_CURRENT", "Este aparelho"),
        # ⚠️ Este prefixo nasceu junto com a saída do rótulo de cidade (23/09/2026). Sem ele
        # a linha do aparelho vira "22/09/2026 às 14:30 · Registrado em 20/09/2026": duas
        # datas, e a primeira sem dizer do que é. Quem pergunta "fui eu que entrei?" está
        # justamente lendo essa primeira data.
        "last_used_prefix": message("DEVICE_LIST_LAST_USED_PREFIX", "Último uso em"),
        # ⚠️ "Próximo a" é escolha do dono (23/09/2026), não economia de palavra: ele
        # comunica que a localização é aproximada sem precisar de nota de rodapé ao lado.
        # A leitura vem de base local e já foi filtrada por confiança antes de chegar
        # aqui — quem escrever outra coisa neste campo tem de manter essa promessa.
        "near_prefix": message("DEVICE_LIST_NEAR_PREFIX", "Próximo a"),
        "registered_prefix": message("DEVICE_LIST_REGISTERED_PREFIX", "Registrado em"),
        "revoke_cta": title("DEVICE_REVOKE_CTA", "Remover"),
        "revoke_all_cta": title("DEVICE_REVOKE_ALL_CTA", "Remover todos os aparelhos"),
        "revoke_confirm": message("DEVICE_REVOKE_CONFIRM", "Remover este aparelho?"),
        "revoke_all_confirm": message("DEVICE_REVOKE_ALL_CONFIRM", "Remover todos os aparelhos?"),
        "unknown_label": title("DEVICE_LIST_UNKNOWN", "Aparelho desconhecido"),
        # A frase promete o que o sistema faz desde a correção do LOTE 6: a
        # anonimização alcança o PEDIDO (handle_ref, data e snapshot), não só o
        # cadastro. Antes disso ela era declaração falsa ao titular no gesto do
        # art. 18 da LGPD, e o telefone continuava nos 29 pedidos do titular.
        "delete_warning": message("ACCOUNT_DELETE_WARNING", "Apagamos seu nome, telefone, e-mail e endereços, inclusive dos pedidos antigos, e você sai da loja neste aparelho."),
    }


class AccountDeviceListView(ServerTimingMixin, APIView):
    """GET/DELETE /api/v1/account/devices/ — trusted devices for current customer."""

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]

    def get(self, request):
        from shopman.storefront.services import account_privacy

        customer_info = getattr(request, "customer", None)
        if customer_info is None:
            return Response({"detail": "Entre na sua conta para continuar."}, status=401)
        devices = device_service.list_devices(
            customer_id=customer_info.subject_id,
            raw_token=request.COOKIES.get(device_service.cookie_name()),
        )
        return Response({
            "devices": [_serialize_device(device) for device in devices],
            "copy": _devices_copy(),
            "privacy_requests_available": account_privacy.privacy_requests_available(),
        })

    def delete(self, request):
        customer_info = getattr(request, "customer", None)
        if customer_info is None:
            return Response({"detail": "Entre na sua conta para continuar."}, status=401)
        revoked = device_service.revoke_all(customer_id=customer_info.subject_id)
        response = Response({"revoked": revoked})
        response.delete_cookie(device_service.cookie_name())
        return response


class AccountDeviceDetailView(APIView):
    """DELETE /api/v1/account/devices/<uuid>/ — revoke one trusted device."""

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]

    def delete(self, request, device_id: str):
        customer_info = getattr(request, "customer", None)
        if customer_info is None:
            return Response({"detail": "Entre na sua conta para continuar."}, status=401)
        devices = device_service.list_devices(
            customer_id=customer_info.subject_id,
            raw_token=request.COOKIES.get(device_service.cookie_name()),
        )
        current_ids = {str(device.get("id")) for device in devices if device.get("is_current")}
        error = device_service.revoke_device(customer_id=customer_info.subject_id, device_id=device_id)
        if error:
            return Response({"detail": error}, status=400)
        response = Response({"revoked": True, "id": str(device_id)})
        if str(device_id) in current_ids:
            response.delete_cookie(device_service.cookie_name())
        return response


class AccountAccessListView(ServerTimingMixin, APIView):
    """GET/DELETE /api/v1/account/accesses/ — acessos ativos e recentes."""

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]

    def get(self, request):
        customer_info = getattr(request, "customer", None)
        if customer_info is None or not getattr(request.user, "is_authenticated", False):
            return Response({"detail": "Entre na sua conta para continuar."}, status=401)

        from shopman.shop.services import customer_sign_in

        return Response({
            "accesses": customer_sign_in.list_accesses(
                user=request.user,
                current_session_key=request.session.session_key or "",
            ),
        })

    def delete(self, request):
        customer_info = getattr(request, "customer", None)
        if customer_info is None or not getattr(request.user, "is_authenticated", False):
            return Response({"detail": "Entre na sua conta para continuar."}, status=401)

        from shopman.shop.services import customer_sign_in

        revoked = customer_sign_in.revoke_other_sessions(
            user=request.user,
            current_session_key=request.session.session_key or "",
        )
        return Response({"revoked": revoked})


class AccountAccessDetailView(APIView):
    """DELETE /api/v1/account/accesses/<ref>/ — encerra um acesso escolhido."""

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]

    def delete(self, request, access_ref: str):
        customer_info = getattr(request, "customer", None)
        if customer_info is None or not getattr(request.user, "is_authenticated", False):
            return Response({"detail": "Entre na sua conta para continuar."}, status=401)

        from shopman.shop.services import customer_sign_in

        revoked = customer_sign_in.revoke_session(user=request.user, access_ref=access_ref)
        return Response({"revoked": revoked, "id": access_ref})


class AccountExportView(APIView):
    """POST /api/v1/account/export/ — gera o arquivo com os dados do cliente.

    É POST porque cada pedido abre e fecha um recibo de privacidade (LGPD): o
    efeito é do comando, e GET não produz efeito. A sessão autentica e o CSRF
    vale, como no ``AccountDeleteView``.
    """

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]

    def post(self, request):
        customer = get_authenticated_customer(request)
        if not customer:
            return Response({"detail": "Entre na sua conta para continuar."}, status=401)
        authorized_at = _step_up_authorized_at(
            request,
            customer_uuid=customer.uuid,
            purpose="export",
        )
        if authorized_at is None:
            return _step_up_required_response()
        from shopman.storefront.services import account_export, account_privacy

        try:
            receipt = account_privacy.begin_export(
                customer_uuid=customer.uuid,
                authorized_at=authorized_at,
            )
        except account_privacy.PrivacyReceiptKeyUnavailable:
            logger.error("storefront_privacy_receipt_key_unavailable", extra={"operation": "export"})
            return _privacy_receipt_unavailable_response(operation="export")
        artifact = None
        try:
            artifact, receipt = account_export.prepare_account_export(
                customer_uuid=customer.uuid,
                receipt_pk=receipt.pk,
            )
        except Exception:
            logger.exception(
                "storefront_account_export_failed",
                extra={"privacy_receipt_ref": str(receipt.ref)},
            )
            if artifact is not None:
                artifact.close()
            # ``prepare_account_export`` already records ordinary failures;
            # this idempotent fallback also covers faults at the call boundary.
            account_privacy.fail_export(receipt.pk)
            return Response(
                {
                    "detail": "Não conseguimos preparar seus dados agora. Tente novamente em alguns minutos.",
                    "error": {"code": "account_export_incomplete"},
                    "receipt_ref": str(receipt.ref),
                },
                status=503,
            )

        response = FileResponse(
            artifact,
            as_attachment=True,
            filename="shopman-dados-cliente.json",
            content_type="application/json; charset=utf-8",
        )
        response["Cache-Control"] = "private, no-store"
        response["Pragma"] = "no-cache"
        response["X-Content-Type-Options"] = "nosniff"
        response["X-Privacy-Request-Ref"] = str(receipt.ref)
        return response


class AccountStepUpView(APIView):
    """POST /api/v1/account/step-up/ — reconfirma identidade por OTP antes de ações sensíveis.

    Verifica um código enviado ao próprio telefone do cliente logado SEM refazer o
    login (``request=None`` no verify), e marca a sessão por uma janela curta. As
    rotas de excluir/exportar exigem essa marca recente.
    """

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]

    def post(self, request):
        customer = get_authenticated_customer(request)
        if not customer:
            return Response({"detail": "Entre na sua conta para continuar."}, status=401)
        code = str((request.data or {}).get("code") or "").strip()
        purpose = str((request.data or {}).get("purpose") or "").strip()
        if purpose not in STEP_UP_PURPOSES:
            return Response({"detail": "Informe qual ação deseja confirmar."}, status=400)
        if not code:
            return Response({"detail": "Informe o código de confirmação."}, status=400)
        phone = getattr(customer, "phone", "") or ""
        if not phone:
            return Response({"detail": "Conta sem telefone para confirmar."}, status=400)
        # request=None: apenas verifica o código (não refaz login / não cicla sessão).
        result = auth_service.verify_for_login(phone=phone, code_input=code, request=None)
        if not getattr(result, "success", False):
            return Response({"detail": "Código inválido ou expirado."}, status=400)

        # ⚠️ E o aparelho passa a ser CONHECIDO. É o que dissolve a cerca em vez de
        # empilhá-la: quem chegou por um link de campanha (`identity_strength = number`)
        # confirma UMA vez neste navegador e nunca mais — endereço completo volta a
        # aparecer, pontos valem em qualquer entrega, a conta abre.
        #
        # Sem isto, a confirmação valeria 10 minutos e a pessoa seria interrogada de novo na
        # semana seguinte, no mesmo celular. Provar identidade tem de COMPRAR algo durável:
        # é a diferença entre uma porta e um pedágio.
        response = Response({"ok": True, "device_trusted": True})
        try:
            auth_service.trust_device(
                response=response, customer_id=customer.uuid, request=request,
            )
        except account_service.AccountUnavailable:
            return Response(
                {"detail": "Esta conta não está mais disponível."},
                status=409,
            )
        except Exception:
            # Uma falha operacional do atalho durável não invalida o OTP;
            # conta excluída, acima, falha fechada e não marca a sessão.
            logger.warning("account.step_up_trust_failed", exc_info=True)
            response.data["device_trusted"] = False
        _mark_step_up(request, customer_uuid=customer.uuid, purpose=purpose)
        request.session[IDENTITY_SESSION_KEY] = IDENTITY_DEVICE
        return response


@method_decorator(
    ratelimit(key="user_or_ip", rate="5/m", method="POST", block=False),
    name="dispatch",
)
class AccountNotMeView(APIView):
    """POST /api/v1/account/not-me/ — "não sou eu / troquei de número" (D3d).

    Quem recebeu da operadora um número que já era de alguém entra (código no número,
    mensagem no WhatsApp) e cai na conta da pessoa anterior. Este é o gesto que
    desliga: o número sai daquela conta (chaves de login, assinante do WhatsApp,
    conversa da Concierge), a sessão termina, e a próxima entrada por esse número
    nasce como conta própria, sem herdar endereço, pedido nem conversa.

    ⚠️ O gesto não tem desfazer pela loja: pede ``confirm: true``. Sem ele, a resposta
    explica a consequência e nada muda. Só o número principal desta conta sai.
    """

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]

    def post(self, request):
        if getattr(request, "limited", False):
            return Response({"detail": "Muitas tentativas. Aguarde alguns minutos."}, status=429)
        customer = get_authenticated_customer(request)
        if not customer:
            return Response({"detail": "Entre na sua conta para continuar."}, status=401)
        phone = getattr(customer, "phone", "") or ""
        if not phone:
            return Response({"detail": "Esta conta não tem número para desligar."}, status=400)
        confirm = (request.data or {}).get("confirm")
        if confirm is not True and str(confirm).strip().lower() not in {"1", "true"}:
            return Response(
                {
                    "detail": "Este número deixa de abrir esta conta e você sai dela. Confirme para continuar.",
                    "field": "confirm",
                    "errors": {},
                    "code": "confirmation_required",
                },
                status=400,
            )

        released = auth_service.release_number_not_me(customer_uuid=customer.uuid, phone=phone)
        logger.warning("account.not_me customer=%s released=%s", customer.ref, bool(released))

        from django.contrib.auth import logout as django_logout

        preserved = auth_service.preserved_session_values(request.session) if hasattr(request, "session") else {}
        django_logout(request)
        for key, value in preserved.items():
            request.session[key] = value
        response = Response({"ok": True, "released": bool(released)})
        auth_service.revoke_current_device(request=request, response=response)
        return response


@method_decorator(
    ratelimit(key="user_or_ip", rate="5/m", method="POST", block=False),
    name="dispatch",
)
class PhoneChangeRequestView(APIView):
    """POST /api/v1/account/phone/request/ — manda o código para o número NOVO.

    Nada muda no cadastro aqui. O código vai para o número que o cliente quer
    adotar, porque é a posse DELE que falta provar — a sessão já responde pela
    conta atual.
    """

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]

    @extend_schema(
        tags=["account"],
        summary="Request OTP to change the account phone number",
        responses={200: DetailSerializer, 400: DetailSerializer, 409: DetailSerializer},
    )
    def post(self, request):
        if getattr(request, "limited", False):
            return Response(
                {"detail": "Muitas tentativas. Aguarde alguns minutos."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        customer = get_authenticated_customer(request)
        if not customer:
            return Response({"detail": "Entre na sua conta para continuar."}, status=401)
        refused = _contact_change_refused(request, customer, purpose="phone")
        if refused is not None:
            return refused

        payload = request.data if hasattr(request, "data") else {}
        try:
            phone, resultado = account_service.request_phone_change(
                customer,
                # Mesma leitura de telefone do login: região, DDD padrão da loja
                # e máscara já resolvidos num lugar só.
                _normalize_payload_phone(payload) or str(payload.get("phone") or ""),
                ip_address=auth_service.client_ip(request),
            )
        except account_service.ContactAlreadyTaken as exc:
            return _contact_taken_response(exc)
        except account_service.PhoneChangeRefused as exc:
            return Response(
                {
                    "detail": str(exc),
                    "field": exc.field,
                    "errors": {exc.field: [str(exc)]},
                    "error_code": exc.error_code,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not resultado.success:
            if auth_service.auth_error_code(resultado) == "cooldown":
                # O código pedido há pouco ainda vale: a recusa leva a validade, e a
                # tela vai ao passo de digitar em vez de abrir com um erro vermelho
                # para quem ainda não tentou nada (beta 06/11).
                return Response(
                    auth_service.code_cooldown_body(
                        auth_service.request_code_error_message(resultado),
                        resultado,
                        phone=phone,
                    ),
                    status=status.HTTP_400_BAD_REQUEST,
                )
            return Response(
                {
                    "detail": auth_service.request_code_error_message(resultado),
                    "field": "phone",
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        return Response(
            {
                "ok": True,
                "phone": phone,
                "code_expires_at": getattr(resultado, "expires_at", None) or "",
            }
        )


@method_decorator(
    ratelimit(key="user_or_ip", rate="10/m", method="POST", block=False),
    name="dispatch",
)
class PhoneChangeConfirmView(APIView):
    """POST /api/v1/account/phone/confirm/ — confere o código e troca o número."""

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]

    @extend_schema(
        tags=["account"],
        summary="Confirm the OTP and change the account phone number",
        responses={200: DetailSerializer, 400: DetailSerializer, 409: DetailSerializer},
    )
    def post(self, request):
        if getattr(request, "limited", False):
            return Response(
                {"detail": "Muitas tentativas. Aguarde alguns minutos."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        customer = get_authenticated_customer(request)
        if not customer:
            return Response({"detail": "Entre na sua conta para continuar."}, status=401)
        # A mesma cerca do pedido: o código do número novo prova o número novo, não a
        # conta. Sem isto, quem só conhece o número pediria o código pelo login e
        # confirmaria aqui.
        refused = _contact_change_refused(request, customer, purpose="phone")
        if refused is not None:
            return refused

        payload = request.data if hasattr(request, "data") else {}
        try:
            phone = account_service.confirm_phone_change(
                customer,
                _normalize_payload_phone(payload) or str(payload.get("phone") or ""),
                str(payload.get("code") or ""),
            )
        except account_service.ContactAlreadyTaken as exc:
            return _contact_taken_response(exc)
        except account_service.PhoneChangeRefused as exc:
            return Response(
                {
                    "detail": str(exc),
                    "field": exc.field,
                    "errors": {exc.field: [str(exc)]},
                    "error_code": exc.error_code,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        except Exception:
            logger.exception(
                "storefront_account_phone_change_failed",
                extra={"customer_ref": customer.ref},
            )
            return Response(
                {"detail": "Não foi possível mudar seu número agora. Tente novamente."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        _consume_step_up(request, purpose="phone")
        return Response({"ok": True, "phone": phone})


# A etapa que ainda segura a exclusão, dita como o cliente a reconhece, e o que
# esperar dela. "Uma etapa obrigatória do pedido" sem dizer qual deixava a pessoa
# sem saber se tinha de fazer algo ou só aguardar (beta 06/11). A chave é o
# prefixo do tópico da diretiva (``shopman.shop.directives``).
_DELETION_PENDING_STEPS = {
    "fiscal": (
        "a nota fiscal",
        "Ela é emitida sozinha, em geral em poucos minutos.",
    ),
    "payment.refund": (
        "o estorno do pagamento",
        "Ele é feito sozinho; assim que for concluído, a exclusão fica liberada.",
    ),
    "payment": (
        "a confirmação do pagamento",
        "Ela é concluída sozinha, em geral em poucos minutos.",
    ),
    "loyalty": (
        "o registro dos seus pontos",
        "Ele é concluído sozinho, em geral em poucos minutos.",
    ),
    "return": (
        "a devolução",
        "A loja conclui a devolução; se tiver dúvida, fale com a padaria.",
    ),
    "fulfillment": ("a entrega", "Ela termina quando o pedido for entregue."),
    "courier": ("a entrega", "Ela termina quando o pedido for entregue."),
    "delivery": ("a entrega", "Ela termina quando o pedido for entregue."),
}
_DELETION_PENDING_STEP_DEFAULT = (
    "um registro interno da loja",
    "Ele é concluído sozinho, sem nada a fazer da sua parte.",
)

_DELETION_BLOCKED_MESSAGES = {
    "stock_alert_delivery_in_flight": (
        "Um aviso está sendo enviado neste instante. Aguarde um momento e tente novamente."
    ),
    "order_automation_in_flight": (
        "Uma atualização do pedido está sendo concluída. Aguarde um momento e tente novamente."
    ),
    "conversation_delivery_in_flight": (
        "Uma mensagem está sendo enviada neste instante. Aguarde um momento e tente novamente."
    ),
    "otp_delivery_in_flight": (
        "Um código de acesso está sendo enviado neste instante. "
        "Aguarde a conclusão e tente excluir a conta novamente."
    ),
    "marketing_delivery_in_flight": (
        "Uma mensagem de marketing está sendo enviada neste instante. Aguarde um momento e tente novamente."
    ),
}


def _deletion_pending_step(topic: str) -> tuple[str, str]:
    for prefix in (topic, topic.split(".", 1)[0]):
        if prefix in _DELETION_PENDING_STEPS:
            return _DELETION_PENDING_STEPS[prefix]
    return _DELETION_PENDING_STEP_DEFAULT


def _deletion_blocked_message(blocker) -> str:
    order = f"O pedido {blocker.order_ref}" if blocker.order_ref else "Um pedido seu"
    if blocker.reason == "active_order":
        return (
            f"{order} ainda está em andamento. Quando ele for concluído ou cancelado, "
            "você pode excluir a conta."
        )
    if blocker.reason == "order_obligation_pending":
        step, expect = _deletion_pending_step(blocker.topic)
        return (
            f"{order} ainda tem uma etapa em aberto: {step}. {expect} "
            "Depois disso, você pode excluir a conta."
        )
    return _DELETION_BLOCKED_MESSAGES.get(
        blocker.reason,
        "A exclusão está temporariamente bloqueada. Aguarde um momento e tente novamente.",
    )


def _deletion_blocked_body(blocker) -> dict:
    """A recusa da exclusão no dialeto da casa, com o pedido nomeado e o caminho até ele."""
    detail = _deletion_blocked_message(blocker)
    actions = []
    if blocker.order_ref:
        actions.append(action_payload(
            ref="open_order",
            kind="link",
            label=f"Ver o pedido {blocker.order_ref}",
            href=f"/pedido/{blocker.order_ref}",
            priority="primary",
            idempotency="none",
        ))
    return {
        "detail": detail,
        "error": {"code": "account_deletion_blocked", "reason": blocker.reason},
        "order_ref": blocker.order_ref,
        "actions": actions,
    }


# Os sinais que um nome nunca tem e que viram marcação em qualquer tela que o mostre.
NAME_MARKUP_CHARS = frozenset("<>")
NAME_MARKUP_DETAIL = "O nome não pode ter os sinais < ou >."


class AccountDeleteView(APIView):
    """POST /api/v1/account/delete/ — anonymize customer account after explicit ack."""

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]

    def get(self, request):
        """O que já recusaria a exclusão, conferido ANTES do código de confirmação.

        A tela pergunta aqui antes de pedir o SMS: um pedido em andamento é
        conhecido de antemão, e descobrir isso depois de digitar o código era
        gastar a mensagem e a paciência do cliente à toa (beta 06/11).
        """
        from shopman.storefront.services import account_privacy

        customer = get_authenticated_customer(request)
        if not customer:
            return Response({"detail": "Entre na sua conta para continuar."}, status=401)
        blocker = account_privacy.deletion_preflight(customer)
        if blocker is None:
            return Response({"ok": True, "blocked": False})
        return Response({"ok": False, "blocked": True, **_deletion_blocked_body(blocker)})

    def post(self, request):
        from shopman.storefront.services import account_privacy

        payload = request.data if hasattr(request, "data") else {}
        customer = get_authenticated_customer(request)
        if not customer:
            if payload.get("acknowledged") is True:
                try:
                    replay = account_privacy.replay_completed_deletion(
                        request.headers.get("Idempotency-Key", "")
                    )
                except account_privacy.InvalidIdempotencyKey:
                    replay = None
                except account_privacy.PrivacyReceiptKeyUnavailable:
                    logger.error(
                        "storefront_privacy_receipt_key_unavailable",
                        extra={"operation": "deletion_replay"},
                    )
                    return _privacy_receipt_unavailable_response(operation="deletion")
                if replay is not None:
                    return Response(
                        {
                            "ok": True,
                            "receipt_ref": replay.receipt_ref,
                            "replayed": True,
                        }
                    )
            return Response({"detail": "Entre na sua conta para continuar."}, status=401)
        if payload.get("acknowledged") is not True:
            return Response({"detail": "Confirme a exclusão antes de continuar."}, status=400)
        authorized_at = _step_up_authorized_at(
            request,
            customer_uuid=customer.uuid,
            purpose="delete",
        )
        if authorized_at is None:
            return _step_up_required_response()

        try:
            outcome = account_privacy.delete_account(
                customer=customer,
                idempotency_key=request.headers.get("Idempotency-Key", ""),
                authorized_at=authorized_at,
            )
        except account_privacy.InvalidIdempotencyKey:
            return Response(
                {
                    "detail": "Não foi possível identificar esta tentativa. Reabra a confirmação.",
                    "error": {"code": "invalid_idempotency_key"},
                },
                status=400,
            )
        except account_privacy.PrivacyReceiptKeyUnavailable:
            logger.error(
                "storefront_privacy_receipt_key_unavailable",
                extra={"operation": "deletion"},
            )
            return _privacy_receipt_unavailable_response(operation="deletion")
        except account_privacy.PrivacyRequestConflict:
            return Response(
                {
                    "detail": "Esta confirmação não corresponde à solicitação original. Reabra a exclusão.",
                    "error": {"code": "idempotency_conflict"},
                },
                status=409,
            )
        except account_privacy.PrivacyRequestInProgress:
            return Response(
                {
                    "detail": "Esta solicitação já está sendo processada. Aguarde um instante.",
                    "error": {"code": "privacy_request_in_progress"},
                },
                status=409,
            )
        except account_privacy.AccountDeletionBlocked as exc:
            blocker = account_privacy.deletion_blocker_details(customer, exc.reason)
            return Response(_deletion_blocked_body(blocker), status=409)
        except Exception:
            logger.exception("storefront_account_deletion_failed")
            return Response(
                {
                    "detail": (
                        "Não conseguimos concluir a exclusão agora. Nenhuma exclusão parcial foi "
                        "confirmada, e nossa equipe já foi avisada. Tente novamente em alguns minutos."
                    ),
                    "error": {"code": "account_deletion_incomplete"},
                },
                status=503,
            )
        if hasattr(request, "session"):
            request.session.flush()
        response = Response(
            {
                "ok": True,
                "receipt_ref": outcome.receipt_ref,
                "replayed": outcome.replayed,
            }
        )
        response.delete_cookie(device_service.cookie_name())
        return response


class FavoriteListView(ServerTimingMixin, APIView):
    """GET /api/v1/account/favorites/ — the customer's favorite products as cards."""

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]

    @extend_schema(tags=["account"], summary="List the customer's favorite products")
    def get(self, request):
        customer = get_authenticated_customer(request)
        if not customer:
            return Response({"detail": "Entre na sua conta para continuar."}, status=401)

        from shopman.storefront.constants import STOREFRONT_CHANNEL_REF
        from shopman.storefront.presentation import build_catalog_items_for_skus
        from shopman.storefront.services import favorites

        skus = favorites.skus_for(customer.ref)
        items = build_catalog_items_for_skus(
            skus, channel_ref=STOREFRONT_CHANNEL_REF, request=request
        )
        # Envelope com copy do vazio (registro omotenashi) — consistente com a
        # lista de pedidos/endereços; aditivo (o Vue já lê `items`).
        return Response({
            "items": [projection_data(item) for item in items],
            "copy": _favorites_copy(),
        })


class FavoriteDetailView(APIView):
    """POST/DELETE /api/v1/account/favorites/<sku>/ — favorite / unfavorite a SKU."""

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]

    @extend_schema(tags=["account"], summary="Favorite a product")
    def post(self, request, sku):
        return self._set(request, sku, value=True)

    @extend_schema(tags=["account"], summary="Unfavorite a product")
    def delete(self, request, sku):
        return self._set(request, sku, value=False)

    def _set(self, request, sku, *, value: bool):
        customer = get_authenticated_customer(request)
        if not customer:
            return Response({"detail": "Entre na sua conta para continuar."}, status=401)

        from shopman.storefront.constants import STOREFRONT_CHANNEL_REF
        from shopman.storefront.services import favorites

        if value:
            # Favoritar um esgotado de verdade, com opt-in de WhatsApp e maioridade
            # provada, anota o aviso do "Me avise" (Pablo, 17/09). O sino volta na
            # resposta para o card virar "Anotado" sem esperar a próxima projeção.
            outcome = favorites.add_noting_stock_alert(
                customer,
                sku,
                # A mesma vitrine da lista de favoritos: o sino que se anota é o
                # que o card de `conta/favoritos` mostra.
                channel_ref=STOREFRONT_CHANNEL_REF,
                session_key=str(request.session.get("cart_session_key") or ""),
            )
            return Response({
                "ok": True,
                "is_favorite": outcome.is_favorite,
                "is_notify_subscribed": outcome.is_notify_subscribed,
                "stock_alert_noted": outcome.stock_alert_noted,
            })
        # Desfavoritar não cancela o aviso: o sino continua como estava.
        favorites.remove(customer.ref, sku)
        return Response({
            "ok": True,
            "is_favorite": False,
            "is_notify_subscribed": favorites.notify_subscribed(customer, sku),
            "stock_alert_noted": False,
        })

# ── Passkey: a lista que a pessoa vê e revoga ────────────────────────


def _serialize_passkey(passkey, *, is_current: bool = False) -> dict:
    """A credencial para a tela. **Sem a chave pública** — ela não tem uso na interface.

    O `label` existe para isto: sem apelido, revogar seria escolher entre dois identificadores
    base64, o que não é escolha.
    """
    return {
        "credential_id": passkey.credential_id,
        "label": passkey.label or "Este aparelho",
        "created_at": _fmt_dt(passkey.created_at),
        "last_used_at": _fmt_dt(passkey.last_used_at),
        "is_current": is_current,
    }


class AccountPasskeyListView(ServerTimingMixin, APIView):
    """GET/DELETE /api/v1/account/passkeys/ — as passkeys da pessoa.

    ⚠️ Exige identidade FORTE, como o cadastro. Uma sessão que só conhece o número não pode
    revogar o acesso rápido de alguém: seria empurrar a dona de volta para o caminho lento sem
    ela ter pedido. Quem é dona chega a `device` com um toque no WhatsApp.
    """

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]

    def get(self, request):
        customer = get_authenticated_customer(request)
        if not customer:
            return Response({"detail": "Entre na sua conta para continuar."}, status=401)
        if knows_only_the_number(request):
            return Response(
                {
                    "detail": "Confirme que é você para ver o acesso rápido.",
                    "error_code": "identity_confirmation_required",
                },
                status=403,
            )
        keys = auth_service.passkey_list(customer)
        return Response({
            "passkeys": [_serialize_passkey(key) for key in keys],
            "supported_hint": (
                "Ativando aqui, na próxima vez você entra com o rosto ou a digital, sem código."
            ),
        })


class AccountPasskeyDetailView(APIView):
    """DELETE /api/v1/account/passkeys/<credential_id>/ — revogar uma credencial."""

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]

    def delete(self, request, credential_id: str):
        customer = get_authenticated_customer(request)
        if not customer:
            return Response({"detail": "Entre na sua conta para continuar."}, status=401)
        if knows_only_the_number(request):
            return Response(
                {
                    "detail": "Confirme que é você para mexer no acesso rápido.",
                    "error_code": "identity_confirmation_required",
                },
                status=403,
            )
        # Escopado ao cliente no service: ninguém revoga a credencial de outro, e um id
        # inexistente responde igual a um id de terceiro (sem oráculo de enumeração).
        if not auth_service.passkey_revoke(customer, credential_id):
            return Response({"detail": "Acesso rápido não encontrado."}, status=404)
        return Response({"ok": True})
