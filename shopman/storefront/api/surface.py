"""API-first storefront surface endpoints.

These endpoints expose the same projection layer used by the Django templates,
so an alternate client can swap the outer surface without duplicating business
rules.
"""

from __future__ import annotations

import logging

from django.http import Http404
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import ensure_csrf_cookie
from django_ratelimit.core import is_ratelimited
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema, extend_schema_view
from rest_framework import status
from rest_framework.authentication import SessionAuthentication
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from shopman.shop.observability import (
    ServerTimingMixin,
    capture_catalog_timing,
    catalog_stage,
    log_catalog_observation,
)
from shopman.shop.omotenashi import resolve_copy
from shopman.shop.policies import preorder_date
from shopman.shop.protocols import ReserveRefusal
from shopman.shop.request_memo import stock_reads_scope
from shopman.shop.services import remote_mutations, storefront_links
from shopman.shop.services.cart import LINE_NOTES_MAX_LENGTH, CartDateMismatchError
from shopman.storefront.api import clean_name, clean_text
from shopman.storefront.cart import CartItemRefused
from shopman.storefront.constants import STOREFRONT_CHANNEL_REF
from shopman.storefront.continuum import compare_shadow, head_age_ms, shadow_enabled
from shopman.storefront.presentation import (
    build_cart,
    build_catalog,
    build_catalog_items_for_skus,
    build_checkout,
    build_home,
    build_legal,
    build_product_detail,
    build_reorder_conflict,
    build_shell,
    build_site,
    notify_subscribed_skus,
    present_cart_date_mismatch,
)
from shopman.storefront.presentation.product_detail import build_product_recommendations
from shopman.storefront.services import catalog as catalog_service
from shopman.storefront.services.cart_mutations import (
    CartMutationDateRefused,
    CartMutationDayChangeRefused,
    CartMutationNotFound,
    CartMutationOptionRefused,
    CartMutationUnavailable,
    add_line_with_options,
    change_cart_day,
    set_line_qty,
    set_qty_by_sku,
)

from .actions import action_payload, retry_after_action
from .projections import projection_data
from .public_cache import (
    PRIVATE_NO_STORE,
    PRODUCT_EDGE_CACHE_CONTROL,
    PublicEdgeCacheMixin,
    PublicReadMixin,
    anonymous_cards,
)
from .serializers import (
    AddCartLineSerializer,
    CartDaySerializer,
    CartLineNotesSerializer,
    DetailSerializer,
    SetSkuQtySerializer,
)

logger = logging.getLogger(__name__)


CART_RATE_LIMIT_RETRY_SECONDS = 30
REORDER_RATE_LIMIT_RETRY_SECONDS = 60
COUPON_RATE_LIMIT_RETRY_SECONDS = 60


# Cabeçalho da semente do BFF (`server/utils/djangoProxy.ts`): pede à leitura da
# sacola que garanta a sessão do Django antes da primeira escrita.
SESSION_SEED_HEADER = "X-Shopman-Session-Seed"


def _unit_count_label(qty: int) -> str:
    unit_word = "unidade disponível" if qty == 1 else "unidades disponíveis"
    return f"{qty} {unit_word}"


def _cart_payload(request) -> dict:
    cart = build_cart(request=request, channel_ref=STOREFRONT_CHANNEL_REF)
    return projection_data(cart)


def _cart_payload_after_mutation(request) -> dict:
    """A sacola da resposta de uma mutação que JÁ terminou, lendo o estoque uma vez.

    A sacola e o trilho de sugestão leem a disponibilidade dos mesmos SKUs; num
    GET o memo de estoque (``stock_reads_scope``) junta essas leituras, mas um
    request que muta não tem memo, de propósito: a decisão de reservar nunca
    se apoia em leitura guardada. Aqui a mutação já voltou (com a escrita feita
    e, sem transação por fora, o commit e o ``on_commit`` também), então o memo
    abre só para montar a resposta: toda leitura dele é posterior à escrita, e
    qualquer escrita durante a montagem o desliga, como em qualquer GET.
    """
    with stock_reads_scope():
        return _cart_payload(request)


def _stock_reason(exc) -> str:
    # O cliente lê o estado, nunca o motivo: esgotado, pausado pela casa e fora do
    # canal saem como o mesmo "não está disponível agora" (AVAILABILITY-PLAN §2; dono, 02/12/2026). Encomenda é
    # exceção porque não é indisponibilidade — é oferta com data.
    if getattr(exc, "is_planned", False):
        return "Disponível por encomenda, com limite para esta data."
    available_qty = getattr(exc, "available_qty", None)
    if available_qty is not None and available_qty > 0:
        return f"Estoque disponível agora: {_unit_count_label(available_qty)}."
    return "Não está disponível agora."


def _date_mismatch_payload(exc, *, product=None) -> dict:
    """409 ``cart_date_mismatch``: o item é de outra data, e isso é OUTRO pedido.

    Fala o superset da sacola (a mesma folha do 409 de estoque a lê), mas sem
    quantidade a oferecer (``available_qty`` nulo), sem substituto e sem "me
    avise": nada disso resolve uma data diferente.
    """
    item_name = getattr(product, "name", None) or exc.sku
    copy = present_cart_date_mismatch(
        name=item_name, cart_date=exc.cart_date, item_date=exc.item_date,
    )
    return {
        "detail": copy["detail"],
        "title": copy["title"],
        "error_code": exc.error_code,
        "sku": exc.sku,
        "name": item_name,
        "requested_qty": exc.requested_qty,
        "available_qty": None,
        "line_qty": None,
        "is_paused": False,
        "is_planned": False,
        "is_notifiable": False,
        "is_notify_subscribed": False,
        "cart_date": exc.cart_date.isoformat(),
        "item_date": exc.item_date.isoformat(),
        "cart_date_display": copy["cart_day_display"],
        "item_date_display": copy["item_day_display"],
        "substitutes": [],
        "actions": [
            action_payload(
                ref="review_cart",
                kind="link",
                label="Ver minha sacola",
                href=storefront_links.path_cart(),
                priority="secondary",
            ),
        ],
        "items": [
            {
                "sku": exc.sku,
                "name": item_name,
                "requested_qty": exc.requested_qty,
                "available_qty": None,
                "reason": copy["detail"],
            }
        ],
    }


def _planned_offer_title(exc) -> str:
    """"Disponível a partir das 15h": quando o próximo lote deixa o item disponível.

    O pedaço de quando sai da MESMA promessa do card e do produto
    (``presentation/promise``), para o dia que a reserva vai segurar. Sem promessa
    (prontidão não apurada), a frase não inventa hora: "no próximo lote".
    """
    template = resolve_copy("KINTSUGI_PLANNED_OFFER", moment="*", audience="*").title or "Disponível {when}"
    return template.replace("{when}", _planned_offer_when(exc))


def _planned_offer_when(exc) -> str:
    from datetime import date, time

    from shopman.utils.formatting import format_clock

    from shopman.shop.projections.ready_promise import read_promise_facts
    from shopman.storefront.presentation.promise import KIND_READY, promise_for

    planned = exc.planned_target_date
    if isinstance(planned, str):
        try:
            planned = date.fromisoformat(planned)
        except ValueError:
            planned = None
    try:
        facts = read_promise_facts([exc.sku], channel_ref=STOREFRONT_CHANNEL_REF)
        promise = promise_for(exc.sku, facts, orderable=True, planned_for=planned)
    except Exception:
        logger.warning("planned offer: promessa do próximo lote indisponível sku=%s", exc.sku, exc_info=True)
        promise = None
    # Pronto agora não é próximo lote: a folha só sobe porque o de agora acabou.
    if promise is None or promise.kind == KIND_READY:
        return "no próximo lote"
    hours, minutes = promise.ready_at.split(":")
    hour = format_clock(time(int(hours), int(minutes)))
    if promise.day_label == "hoje":
        return f"a partir das {hour}"
    return f"{promise.day_label}, a partir das {hour}"


def _stock_error_payload(exc, *, product=None, request=None, name: str = "") -> dict:
    if isinstance(exc, CartDateMismatchError):
        return _date_mismatch_payload(exc, product=product)
    item_name = name or getattr(product, "name", None) or getattr(exc, "sku", "")
    reason = _stock_reason(exc)
    actions = [
        action_payload(
            ref="review_cart",
            kind="link",
            label="Revisar sacola",
            href=storefront_links.path_cart(),
            priority="secondary",
        ),
        action_payload(
            ref="continue_shopping",
            kind="link",
            label="Ver cardápio",
            href="/menu",
            priority="quiet",
        ),
    ]
    # ``available_qty`` é o TETO da linha (absoluto). A ação de 1 toque só
    # existe quando ele AVANÇA a linha: teto igual ao que a linha já tem seria
    # um botão que não faz nada, e teto abaixo dela encolheria a sacola.
    line_qty = getattr(exc, "line_qty", None)
    if exc.available_qty and exc.available_qty > 0 and (line_qty is None or exc.available_qty > line_qty):
        actions.insert(0, action_payload(
            ref="set_available_qty",
            kind="mutation",
            label=f"Usar {_unit_count_label(exc.available_qty)}",
            priority="primary",
            href=f"/api/v1/cart/skus/{exc.sku}/",
            method="PUT",
            payload_schema={
                "type": "object",
                "required": ["qty"],
                "properties": {
                    "qty": {"type": "integer", "const": exc.available_qty},
                },
            },
            idempotency="none",
        ))
    # Encomenda acima do plano da data (#3686): a folha diz a data da sacola e
    # oferece a próxima em que ela cabe inteira, pelo "Trocar" que já existe.
    days = _next_day_offer(exc)
    if days["next_date"]:
        moves_at = 1 if actions[0]["ref"] == "set_available_qty" else 0
        actions.insert(moves_at, action_payload(
            ref="move_cart_day",
            kind="mutation",
            label=(
                f"Pedir {exc.requested_qty} {'unidade' if exc.requested_qty == 1 else 'unidades'}"
                f" para {days['next_date_display']}"
            ),
            priority="secondary",
            href="/api/v1/cart/day/",
            method="PUT",
            payload_schema={
                "type": "object",
                "required": ["date"],
                "properties": {"date": {"type": "string", "const": days["next_date"]}},
            },
            idempotency="none",
        ))
    # "Me avise quando disponível": escassez genuína (não pausa/encomenda, que têm
    # enquadramento próprio) ganha o caminho de reposição — mesmo fluxo do sino da
    # PDP. Sem estoque agora (available_qty 0) não há clamp, então esta é a única
    # ação de avanço além de continuar comprando. Só a FALTA avisa: pausado, fora
    # da vitrine do canal ou de outra data não voltam com reposição.
    is_notifiable = exc.error_code == ReserveRefusal.INSUFFICIENT_SUPPLY and not exc.is_planned
    if is_notifiable:
        actions.append(action_payload(
            ref="notify_when_available",
            kind="mutation",
            label=(resolve_copy("SOLDOUT_NOTIFY_CTA", moment="*", audience="*").title or "Me avise quando disponível"),
            priority="secondary",
            href=f"/api/v1/availability/{exc.sku}/notify/",
            method="POST",
            payload_schema={
                "type": "object",
                "properties": {"phone": {"type": "string"}},
            },
            idempotency="none",
        ))
    return {
        "detail": reason,
        "title": "Revise este item",
        "error_code": exc.error_code,
        "sku": exc.sku,
        "name": item_name,
        "requested_qty": exc.requested_qty,
        "available_qty": exc.available_qty,
        "line_qty": line_qty,
        # A linha que já passou do teto (recusa do envio do pedido): o teto a
        # encolhe. Sem ela, a folha mira a mutação que acabou de ser recusada.
        "line_id": getattr(exc, "line_id", None),
        "is_paused": exc.is_paused,
        "is_planned": exc.is_planned,
        "is_notifiable": is_notifiable,
        # Sem isto o sino do 409 nascia sempre em "Me avise", mesmo para quem já
        # tinha pedido o aviso — e reassinava — enquanto o card e a PDP mostravam
        # "Anotado" para o mesmo SKU no mesmo instante.
        "is_notify_subscribed": is_notifiable and exc.sku in notify_subscribed_skus(request),
        "planned_target_date": exc.planned_target_date,
        # Pré-reserva: item planejado tem próximo lote conhecido. Enquadra a escassez
        # como oferta ("garantir o seu") em vez de só "esgotou". A reserva de fato é o
        # planned-hold que já existe no carrinho.
        "planned_offer_title": _planned_offer_title(exc) if exc.is_planned else "",
        "planned_offer_message": (
            resolve_copy("KINTSUGI_PLANNED_OFFER", moment="*", audience="*").message
        ) if exc.is_planned else "",
        # Kintsugi: enquadra a escassez com voz acolhedora (registro, admin-configurável).
        # Um enquadramento só — a pausa não ganha manchete própria, senão o cliente
        # deduz o motivo que a casa não conta.
        "shortage_title": (
            resolve_copy("KINTSUGI_SHORTAGE_GENERIC", moment="*", audience="*").title
            or "Não está disponível agora."
        ),
        "substitutes_intro": (
            resolve_copy("KINTSUGI_SHORTAGE_SUBSTITUTES_INTRO", moment="*", audience="*").message
            or "Que tal um destes no lugar de {name}?"
        ).replace("{name}", item_name),
        "substitutes": exc.substitutes,
        **days,
        "actions": actions,
        "items": [
            {
                "sku": exc.sku,
                "name": item_name,
                "requested_qty": exc.requested_qty,
                "available_qty": exc.available_qty,
                "reason": reason,
            }
        ],
    }


def _next_day_offer(exc) -> dict:
    """A data da sacola e a próxima que a serve, como a folha as lê; tudo ``None`` sem próxima."""
    from shopman.shop.projections.ready_promise import day_label_for

    cart_date, next_date = getattr(exc, "cart_date", None), getattr(exc, "next_date", None)
    if cart_date is None or next_date is None:
        return dict.fromkeys(("cart_date", "cart_date_display", "next_date", "next_date_display"))
    today = timezone.localdate()
    return {
        "cart_date": cart_date.isoformat(),
        "cart_date_display": day_label_for(cart_date, today=today),
        "next_date": next_date.isoformat(),
        "next_date_display": day_label_for(next_date, today=today),
    }


def _rate_limited_response(*, detail: str, retry_after_seconds: int) -> Response:
    return Response(
        {
            "detail": detail,
            "error_code": "rate_limited",
            "retry_after_seconds": retry_after_seconds,
            "actions": [retry_after_action(retry_after_seconds)],
        },
        status=status.HTTP_429_TOO_MANY_REQUESTS,
        headers={"Retry-After": str(retry_after_seconds)},
    )


def _session_scope(request) -> str:
    """Identidade da sessão para escopar idempotência de oferta.

    A sessão é criada se ainda não existir: sem chave, todos os visitantes anônimos
    dividiriam o mesmo escopo — que é exatamente o vazamento que este escopo evita.
    """
    session = getattr(request, "session", None)
    if session is None:
        return "anon"
    if not session.session_key:
        session.save()
    return session.session_key or "anon"


def _request_is_rate_limited(request, *, group: str, rate: str, method: str) -> bool:
    return bool(is_ratelimited(
        request=request,
        group=group,
        key="user_or_ip",
        rate=rate,
        method=method,
        increment=True,
    ))


def _skipped_offer_items(skipped, *, request) -> list[dict]:
    """O que a oferta não montou, nomeado e com saída.

    A tela só conseguia CONTAR ("alguns itens ficaram de fora"); quem clicou num
    anúncio ficava sem saber o quê, e sem nada a fazer. O card canônico responde
    as duas coisas com a régua de sempre — pausado não ganha sino, esgotado
    honesto ganha, e quem já pediu o aviso vê "Anotado".
    """
    if not skipped:
        return []

    cards = {
        card.sku: card
        for card in build_catalog_items_for_skus(
            [item.sku for item in skipped],
            channel_ref=STOREFRONT_CHANNEL_REF,
            request=request,
        )
    }
    return [
        {
            "sku": item.sku,
            "name": (card.name if card else item.name),
            "is_notifiable": bool(card and card.is_notifiable),
            "is_notify_subscribed": bool(card and card.is_notify_subscribed),
        }
        for item in skipped
        for card in [cards.get(item.sku)]
    ]


def _skipped_reorder_items(skipped: list[str]) -> list[dict]:
    return [
        {
            "name": name,
            "reason": "Não está disponível agora.",
        }
        for name in skipped
    ]


@extend_schema_view(
    get=extend_schema(
        tags=["storefront"],
        summary="Storefront home projection",
        responses={200: OpenApiResponse(description="Home projection plus cart projection.")},
    ),
)
class StorefrontHomeView(ServerTimingMixin, APIView):
    """GET /api/v1/storefront/home/"""

    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request):
        cart = build_cart(request=request, channel_ref=STOREFRONT_CHANNEL_REF)
        home = build_home(request=request, cart_has_items=cart.items_count > 0 and not cart.is_empty)
        return Response({
            "home": projection_data(home),
            "cart": projection_data(cart),
        })


@extend_schema_view(
    get=extend_schema(
        tags=["storefront"],
        summary="Storefront global shell projection",
        responses={200: OpenApiResponse(description="Global shell state plus cart projection.")},
    ),
)
class StorefrontShellView(ServerTimingMixin, APIView):
    """GET /api/v1/storefront/shell/ — estado global sem reconstruir catálogo."""

    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request):
        from shopman.shop.services import experience as experience_service
        from shopman.storefront.presentation.home import STOREFRONT_SURFACE, build_team_preview

        cart = build_cart(request=request, channel_ref=STOREFRONT_CHANNEL_REF)
        assignments = experience_service.resolve(request, STOREFRONT_SURFACE)
        team_preview = build_team_preview(
            experience_service.team_preview_refs(assignments),
            opted_out=experience_service.is_opted_out(request),
        )
        shell = build_shell(
            request=request,
            cart_has_items=cart.items_count > 0 and not cart.is_empty,
            experience=assignments,
            team_preview=team_preview,
        )
        shell_data = projection_data(shell)
        if shell_data.get("team_preview") is None:
            # Ausente, não ``null``: cliente comum e anônimo nem sabem que o selo existe.
            shell_data.pop("team_preview", None)
        response = Response({
            "shell": shell_data,
            "cart": projection_data(cart),
        })
        if experience_service.has_non_default(assignments) or team_preview is not None:
            # X14: versão fora do padrão é de alguém. A borda ignora ``Vary``, então
            # o corpo nunca pode ser cacheável. Quem tem sessão nem chega à gêmea
            # pública (``carries_credentials`` recusa cookie), e a gêmea, sem
            # cliente, só resolve o padrão. O selo da equipe também é de alguém,
            # mesmo quando a pessoa pediu a versão de sempre.
            response["Cache-Control"] = PRIVATE_NO_STORE
        return response


class StorefrontExperienceOptOutView(APIView):
    """POST/DELETE /api/v1/storefront/experience/opt-out/ — "Ver a versão de sempre" (DEV-2026-096).

    POST: a sessão passa a ver o padrão em todos os experimentos, até a pessoa sair
    (o logout descarta a sessão) ou desfazer. DELETE: desfaz ("Voltar à versão de
    teste"). Só para cliente identificado; quem decide a versão segue sendo o
    servidor (``shop.services.experience``), e a sacola aberta é remarcada na hora
    com a versão que a pessoa passa a ver. A loja relê o shell depois.
    """

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]
    throttle_classes = []

    def post(self, request):
        return self._apply(request, opted_out=True)

    def delete(self, request):
        return self._apply(request, opted_out=False)

    def _apply(self, request, *, opted_out: bool):
        from shopman.shop.services import experience as experience_service
        from shopman.storefront.cart import remark_experience
        from shopman.storefront.identity import get_authenticated_customer

        if not get_authenticated_customer(request):
            response = Response({"detail": "Entre na sua conta para continuar."}, status=401)
        else:
            if opted_out:
                experience_service.opt_out(request)
            else:
                experience_service.opt_in(request)
            remark_experience(request)
            response = Response({"opted_out": opted_out})
        response["Cache-Control"] = PRIVATE_NO_STORE
        return response


@extend_schema_view(
    get=extend_schema(
        tags=["storefront"],
        summary="Storefront public site projection",
        responses={200: OpenApiResponse(description="Search/share metadata, business data and public FAQ.")},
    ),
)
class StorefrontLegalView(PublicReadMixin, ServerTimingMixin, APIView):
    """GET /api/v1/storefront/legal/ — o que as páginas de Termos e Privacidade AFIRMAM.

    A lista de operadores e a data saem daqui, e não do `.vue`, porque texto que copia a
    verdade envelhece em silêncio: em 23/09/2026 cinco terceiros já recebiam dado de
    cliente sem constar da lista que a página chamava de "a lista inteira".
    """

    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request):
        return Response({"legal": projection_data(build_legal())})


class StorefrontSiteView(PublicReadMixin, ServerTimingMixin, APIView):
    """GET /api/v1/storefront/site/ — o que busca e cartão de link precisam saber."""

    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request):
        from django.http import Http404

        from shopman.shop.models import Shop

        shop = Shop.load()
        if shop is None:
            raise Http404
        site = build_site(shop=shop, channel_ref=STOREFRONT_CHANNEL_REF)
        return Response({"site": projection_data(site)})


@extend_schema_view(
    get=extend_schema(
        tags=["storefront"],
        summary="Storefront menu projection",
        responses={200: OpenApiResponse(description="Catalog projection plus cart projection.")},
    ),
)
class StorefrontMenuView(APIView):
    """GET /api/v1/storefront/menu/"""

    permission_classes = [AllowAny]
    authentication_classes = []
    include_cart = True

    def get(self, request, collection: str | None = None):
        # ``?date=AAAA-MM-DD``: o dia do "Para quando?" (OC-33 B1). Leitura aditiva:
        # sem ela (ou com hoje) o cardápio é o de sempre. A gêmea pública recusa
        # qualquer parâmetro, então o dia nunca vai para o cache de borda.
        target_date, refusal = preorder_date.chosen_day(request.GET.get("date"))
        if refusal:
            return Response(
                {"detail": refusal, "field": "date", "errors": {"date": [refusal]}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        with capture_catalog_timing() as timing:
            with catalog_stage("projection"):
                if collection is not None:
                    catalog_service.get_active_collection_or_404(collection, request=request)
                catalog = build_catalog(
                    channel_ref=STOREFRONT_CHANNEL_REF,
                    collection_ref=collection,
                    request=request,
                    target_date=target_date,
                )
                with catalog_stage("personalization"):
                    catalog_projection = projection_data(catalog)
                    payload = {"catalog": catalog_projection}
                    if self.include_cart:
                        payload["cart"] = _cart_payload(request)

            shadow = None
            shadow_error = False
            shadow_query_count = 0
            # A sombra compara o cardápio de HOJE; o de outro dia não tem cabeça.
            if collection is None and target_date is None and shadow_enabled():
                try:
                    queries_before_shadow = timing.query_count
                    with catalog_stage("shadow"):
                        shadow = compare_shadow(
                            catalog_projection,
                            channel_ref=STOREFRONT_CHANNEL_REF,
                        )
                    shadow_query_count = timing.query_count - queries_before_shadow
                except Exception:
                    # Shadow nunca muda disponibilidade do caminho canônico.
                    shadow_error = True
                    logger.exception("continuum_catalog_shadow_failed")

            response = Response(payload)
            response["Server-Timing"] = timing.server_timing()
            response._watchman_query_count = timing.query_count

        observation = {
            "path": "storefront_menu" if self.include_cart else "storefront_catalog",
            "mode": "shadow" if shadow_enabled() else "baseline",
            "status": 200,
            "query_count": timing.query_count,
            "snapshot_bytes": shadow.snapshot_bytes if shadow else 0,
            "cache_status": shadow.cache_status if shadow else "off",
            "snapshot_sequence": shadow.head.sequence if shadow and shadow.head else 0,
            "snapshot_age_ms": head_age_ms(shadow.head) if shadow and shadow.head else 0,
            "shadow_equal": shadow.equal if shadow else None,
            "shadow_error": shadow_error,
            "shadow_ms": timing.durations_ms.get("shadow", 0.0),
            "shadow_query_count": shadow_query_count,
            "projection_ms": timing.durations_ms.get("projection", 0.0),
            "availability_ms": timing.durations_ms.get("availability", 0.0),
            "personalization_ms": timing.durations_ms.get("personalization", 0.0),
            "db_ms": timing.durations_ms.get("db", 0.0),
            **timing.fixed_cost_fields(),
        }

        # O tamanho é o do corpo que sai, medido depois que o DRF o renderiza:
        # serializar o payload inteiro uma segunda vez só para contar bytes
        # custava tanto quanto a própria renderização.
        def log_observation(rendered):
            log_catalog_observation(**observation, response_bytes=len(rendered.content))

        response.add_post_render_callback(log_observation)
        return response


@extend_schema_view(
    get=extend_schema(
        tags=["storefront"],
        summary="Storefront canonical catalog projection",
        parameters=[
            OpenApiParameter(
                "date",
                str,
                required=False,
                description=(
                    "O dia do 'Para quando?' (AAAA-MM-DD, OC-33 B1). Disponibilidade e promessa "
                    "respondem para esse dia; hoje ou ausente = o cardápio de sempre."
                ),
            ),
        ],
        responses={
            200: OpenApiResponse(description="Catalog projection without cart projection."),
            400: OpenApiResponse(description="Dia que a casa não combina (field=date)."),
        },
    ),
)
class StorefrontCatalogView(StorefrontMenuView):
    """Catálogo canônico sem reconstruir a sacola já entregue pelo shell."""

    include_cart = False


class StorefrontPublicHomeView(PublicEdgeCacheMixin, StorefrontHomeView):
    """GET /api/v1/storefront/public/home/ — a home do visitante sem sessão, cacheável.

    Recusa cookie: o corpo é o do anônimo por construção, igual para todos. O BFF
    manda para cá só quem chega sem sessão (ver ``public_cache``).
    """


class StorefrontPublicShellView(PublicEdgeCacheMixin, StorefrontShellView):
    """GET /api/v1/storefront/public/shell/ — o shell do visitante sem sessão, cacheável."""


class StorefrontPublicCatalogView(PublicEdgeCacheMixin, StorefrontCatalogView):
    """GET /api/v1/storefront/public/catalog/[<coleção>/] — o catálogo sem sessão, cacheável."""


@extend_schema_view(
    get=extend_schema(
        tags=["storefront"],
        summary="Storefront product detail projection",
        responses={
            200: OpenApiResponse(description="Product detail projection plus cart projection."),
            404: DetailSerializer,
        },
    ),
)
class StorefrontProductView(ServerTimingMixin, APIView):
    """GET /api/v1/storefront/products/{sku}/"""

    permission_classes = [AllowAny]
    authentication_classes = []
    include_cart = True

    def card(self, sku: str):
        """O card já lido deste SKU; ``None`` = preço e estoque lidos agora."""
        return None

    def get(self, request, sku: str):
        product = build_product_detail(
            sku=sku,
            channel_ref=STOREFRONT_CHANNEL_REF,
            request=request,
            card=self.card(sku),
        )
        if product is None:
            return Response({"detail": "Produto não encontrado."}, status=status.HTTP_404_NOT_FOUND)
        payload = {"product": projection_data(product)}
        if self.include_cart:
            payload["cart"] = _cart_payload(request)
        response = Response(payload)
        response["Cache-Control"] = PRIVATE_NO_STORE
        return response


@extend_schema_view(
    get=extend_schema(
        tags=["storefront"],
        summary="Public storefront product detail projection",
        responses={
            200: OpenApiResponse(description="Product detail projection without cart projection."),
            404: DetailSerializer,
        },
    ),
)
class StorefrontPublicProductView(PublicEdgeCacheMixin, StorefrontProductView):
    """PDP do visitante sem sessão, com o mesmo prazo total do catálogo público.

    A sacola vem do shell: não pertence ao corpo compartilhado do produto.
    Cookie, credencial e parâmetros são recusados pelo mixin canônico.
    """

    include_cart = False
    edge_cache_control = PRODUCT_EDGE_CACHE_CONTROL

    def card(self, sku: str):
        return anonymous_cards(STOREFRONT_CHANNEL_REF).get(sku)


class StorefrontProductRecommendationsView(ServerTimingMixin, APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def cards(self):
        """Os cards já lidos do cardápio; vazio = lidos agora."""
        return {}

    def get(self, request, sku: str):
        recommendations = build_product_recommendations(
            sku=sku, channel_ref=STOREFRONT_CHANNEL_REF, request=request, cards=self.cards(),
        )
        if recommendations is None:
            return Response({"detail": "Produto não encontrado."}, status=status.HTTP_404_NOT_FOUND)
        return Response({"recommendations": projection_data(recommendations)})


class StorefrontPublicProductRecommendationsView(
    PublicEdgeCacheMixin, StorefrontProductRecommendationsView
):
    """GET /api/v1/storefront/public/products/{sku}/recommendations/ — cacheável.

    A gêmea existe porque este é o ÚNICO request que a PDP faz depois do SSR, e
    ele pagava TTFB inteiro (~0,72 s medidos) para o mesmo corpo que todo visitante
    anônimo recebe: o rail mostra o que se parece com o produto, e para quem não
    tem sessão o corpo é idêntico por construção. Sem cookie, a borda serve a
    seção por 20 s, mais 30 s de revalidação em segundo plano
    (``PRODUCT_EDGE_CACHE_CONTROL``, sob o teto de 60 s do X8).

    O que é pessoal (favorito, quantidade na sacola) não se perde: o request
    anônimo já vem com ``is_favorite=false`` e ``qty_in_cart=0``, e o cliente
    sobrescreve os dois a partir do estado que recebeu no shell. Quem tem sessão
    continua na rota privada de sempre: o BFF só manda para a gêmea o GET sem
    cookie de sessão (``djangoProxy.ts``).
    """

    edge_cache_control = PRODUCT_EDGE_CACHE_CONTROL

    def cards(self):
        return anonymous_cards(STOREFRONT_CHANNEL_REF)


@extend_schema_view(
    get=extend_schema(
        tags=["storefront"],
        summary="Storefront cart projection",
        responses={200: OpenApiResponse(description="Cart projection.")},
    ),
)
@method_decorator(ensure_csrf_cookie, name="dispatch")
class StorefrontCartView(ServerTimingMixin, APIView):
    """GET /api/v1/storefront/cart/

    É a ÚNICA leitura que ainda entrega o ``csrftoken``, e de propósito: quem vai
    mutar e ainda não tem o token (o ``seedDjangoSession`` do BFF) busca-o aqui.
    As demais leituras deixaram de carimbar o cookie, que só serve para mutação.

    Com ``X-Shopman-Session-Seed: 1`` (só a semente do BFF manda) a leitura
    também garante a sessão do Django. Sem isso, a sessão nascia na primeira
    escrita, e se o BFF desistisse dela pelo prazo o ``sessionid`` se perdia
    com a resposta: a nova tentativa abria outra sessão e outra reserva, e a
    primeira ficava segurando o item (laudo da loja, P2-06). Com a sessão
    garantida antes, a nova tentativa cai na mesma sacola. A leitura comum da
    sacola não cria sessão: quem só olha segue anônimo e servido pela borda.
    """

    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request):
        if request.headers.get(SESSION_SEED_HEADER) == "1" and not request.session.session_key:
            # ``create()`` grava a linha e marca a sessão como modificada, então o
            # SessionMiddleware devolve o ``sessionid`` nesta mesma resposta.
            request.session.create()
        # ``server_now_iso``: o relógio do servidor, no envelope e não na projeção
        # (WP-L11). A sacola conta o prazo da reserva por ele: a tela mede a
        # diferença para o relógio do aparelho na chegada desta resposta.
        return Response({"cart": _cart_payload(request), "server_now_iso": timezone.now().isoformat()})


@extend_schema_view(
    get=extend_schema(
        tags=["storefront"],
        summary="Storefront checkout projection",
        responses={200: OpenApiResponse(description="Checkout projection for API-first storefront clients.")},
    ),
)
class StorefrontCheckoutView(ServerTimingMixin, APIView):
    """GET /api/v1/storefront/checkout/"""

    permission_classes = [AllowAny]
    authentication_classes = []

    def get(self, request):
        checkout = build_checkout(
            request=request,
            channel_ref=STOREFRONT_CHANNEL_REF,
        )
        return Response({"checkout": projection_data(checkout)})


@extend_schema_view(
    post=extend_schema(
        tags=["orders"],
        summary="Reorder past order",
        responses={
            200: OpenApiResponse(description="Items added to cart."),
            404: DetailSerializer,
            409: OpenApiResponse(description="Cart has items; client must choose mode."),
        },
    ),
)
class OrderReorderView(APIView):
    """POST /api/v1/orders/<ref>/reorder/

    Body: { "mode": "replace" | "append" } (optional on first call).

    Returns 409 if cart has items and no mode is specified; the client should
    show a conflict modal and resubmit with the chosen mode.
    """

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]
    throttle_classes = []

    def post(self, request, ref: str):
        from shopman.storefront.cart import CartService
        from shopman.storefront.services import orders as order_service

        if _request_is_rate_limited(
            request,
            group="storefront-api-reorder",
            rate="20/m",
            method="POST",
        ):
            return _rate_limited_response(
                detail="Muitas tentativas de recompra. Aguarde um instante.",
                retry_after_seconds=REORDER_RATE_LIMIT_RETRY_SECONDS,
            )

        try:
            order, access_mode = order_service.get_accessible_order_with_mode(request, ref)
        except Http404:
            return Response({"detail": "Pedido não encontrado."}, status=status.HTTP_404_NOT_FOUND)

        if order is None:
            return Response({"detail": "Pedido não encontrado."}, status=status.HTTP_404_NOT_FOUND)

        # O link do aviso vê o pedido, mas não mexe na sacola (DEV-2026-093).
        if access_mode != order_service.ACCESS_FULL:
            from .tracking import login_required_response

            return login_required_response(order.ref, "reorder")

        mode = (request.data.get("mode") if hasattr(request, "data") else None) or ""
        mode = str(mode).strip().lower()
        CartService._get_or_create_session(request)
        cart_has_items = CartService.has_items(request)

        if cart_has_items and mode not in {"replace", "append"}:
            conflict = build_reorder_conflict(request, order, order_ref=ref)
            return Response(projection_data(conflict), status=status.HTTP_409_CONFLICT)

        key = remote_mutations.idempotency_key_from_request(
            request,
            fallback=f"reorder:{ref}:{mode or 'default'}",
        )

        def execute_reorder() -> tuple[dict, int]:
            if mode == "replace":
                CartService.clear_items(request)

            before = {line.get("sku"): line.get("qty", 0) for line in _cart_payload(request).get("items", [])}
            skipped = order_service.add_reorder_items(request, order, cart_service=CartService)
            current = _cart_payload(request)
            added = [{"sku": str(line["sku"]), "name": line.get("name") or str(line["sku"])} for line in current.get("items", []) if line.get("qty", 0) > before.get(line["sku"], 0)]
            return (
                {
                    "ok": bool(added),
                    "added": added,
                    "skipped": skipped,
                    "skipped_items": _skipped_reorder_items(skipped),
                    "cart": _cart_payload(request),
                },
                status.HTTP_200_OK,
            )

        try:
            result = remote_mutations.run_idempotent_mutation(
                scope=remote_mutations.mutation_scope("web", "order-reorder", _session_scope(request), ref, request.session.get("cart_session_key", "")),
                payload={"mode": mode}, local_atomic=True,
                key=key,
                execute=execute_reorder,
            )
        except remote_mutations.RemoteMutationInProgress:
            return Response(
                {"detail": "Recompra já está em andamento.", "error_code": "mutation_in_progress"},
                status=status.HTTP_409_CONFLICT,
            )
        return Response({**result.response_body, "cart": _cart_payload(request), "replayed": result.replayed}, status=result.response_code)


def _offer_still_in_bag(request, offer_skus: list[str]) -> bool:
    """Algum item que a oferta trouxe ainda está na sacola, com quantidade?"""
    from shopman.storefront.cart import CartService

    items = CartService.get_cart_summary(request, include_items=True)["items"]
    return any(item.get("sku") in offer_skus and float(item.get("qty") or 0) > 0 for item in items)


@extend_schema_view(
    post=extend_schema(
        tags=["cart"],
        summary="Claim an announced offer — assembles the bag, resolving price now",
        responses={
            200: OpenApiResponse(description="Cart projection after the offer was claimed."),
            400: DetailSerializer,
            404: DetailSerializer,
            409: DetailSerializer,
        },
    ),
)
class OfferClaimView(APIView):
    """POST /api/v1/offers/<ref>/claim/

    O fim do anúncio: um toque e a sacola está montada, com o preço resolvido AGORA.

    **Não exige login de propósito.** O link que chega no WhatsApp dorme horas, então não
    pode ser `AccessLink` (5 min, single-use), e esticar esse TTL espalharia links de
    concessão de sessão em conversas que são encaminhadas e printadas. O link carrega a
    oferta; a autenticação acontece no checkout, onde já acontecia. Ninguém precisa estar
    logado para encher uma sacola.

    **A oferta sempre soma** (decisão do dono, 24/09/2026): o que já estava na sacola
    fica, e a resposta diz `kept_existing_items` para a tela perguntar DEPOIS se o
    cliente quer manter tudo. Quem responde "só a oferta" volta com `mode=replace`, que
    esvazia a sacola e remonta a oferta. Nunca se troca sem esse pedido explícito.

    **A mesma oferta entra uma vez por sacola** (decisão do dono, 06/11/2026): abrir o
    mesmo link de novo, nesta aba, em outra ou em outro dispositivo com a mesma sacola,
    não soma outra unidade; a resposta volta com `already_claimed`, `added` vazio, e a
    tela leva à sacola como na primeira visita. Ofertas diferentes continuam somando.
    """

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]
    throttle_classes = []

    def post(self, request, ref: str):
        from shopman.shop.services import offers as offer_service
        from shopman.storefront.cart import CartService

        if _request_is_rate_limited(
            request,
            group="storefront-api-offer-claim",
            rate="20/m",
            method="POST",
        ):
            return _rate_limited_response(
                detail="Muitas tentativas. Aguarde um instante.",
                retry_after_seconds=REORDER_RATE_LIMIT_RETRY_SECONDS,
            )

        mode = str((request.data.get("mode") if hasattr(request, "data") else "") or "").strip().lower()
        if mode not in {"", "replace"}:
            return Response(
                {"detail": "Modo de oferta desconhecido.", "error_code": "invalid_mode"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        key = remote_mutations.idempotency_key_from_request(
            request,
            fallback=f"offer-claim:{ref}:{mode or 'default'}",
        )

        if not request.session.get("cart_session_key"):
            # No prior cart-scoped receipt can exist; reject an unknown offer
            # before creating any cart (including an unconfigured storefront).
            try:
                offer_service.get_offer(ref, channel_ref=STOREFRONT_CHANNEL_REF)
            except offer_service.OfferUnavailable as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_404_NOT_FOUND)

        _cart, cart_key = CartService._get_or_create_session(request)

        def execute_claim() -> tuple[dict, int]:
            try:
                promotion = offer_service.get_offer(ref, channel_ref=STOREFRONT_CHANNEL_REF)
            except offer_service.OfferUnavailable as exc:
                # 404 e não 400: para quem clicou, "não existe mais" é a informação, e o
                # texto vem do serviço porque é ele que sabe se venceu, encerrou ou nunca foi.
                return {"detail": str(exc)}, status.HTTP_404_NOT_FOUND

            # Oferta sem SKU nomeado vale para tudo, e não existe sacola de "tudo". Dizer
            # isso é melhor que montar uma sacola errada ou devolver sucesso vazio.
            if not offer_service.offer_skus(promotion):
                return (
                    {
                        "detail": "Esta oferta vale para o cardápio todo — escolha o que quiser.",
                        "error_code": "offer_has_no_items",
                    },
                    status.HTTP_409_CONFLICT,
                )

            # ⚠️ "A sacola já tinha itens" é lido AQUI, dentro da execução e antes de
            # somar: depois não há como saber (um item que já estava lá E está na oferta
            # volta em `added`). E dentro da execução, o toque repetido no mesmo link
            # repete a resposta guardada — com o mesmo `kept_existing_items`.
            def assemble() -> tuple[dict, int]:
                result = offer_service.add_offer_items(
                    request, promotion,
                    cart_service=CartService,
                    channel_ref=STOREFRONT_CHANNEL_REF,
                )
                return (
                    {
                        "assembled": result.assembled,
                        "added": list(result.added),
                        "skipped": _skipped_offer_items(result.skipped, request=request),
                    },
                    status.HTTP_200_OK,
                )

            already_claimed = False
            if mode == "replace":
                CartService.clear_items(request)
                kept_existing_items = False
                assembly, _code = assemble()
            else:
                kept_existing_items = CartService.has_items(request)
                # ⚠️ A mesma oferta entra UMA vez na mesma sacola (decisão do dono,
                # 06/11/2026). O recibo é da SACOLA, não do navegador: a chave que a
                # página guarda só cobre o toque duplo naquela aba, e a sacola viaja
                # para outra aba e para outro dispositivo no login. Oferta diferente
                # tem recibo próprio e continua somando ("a oferta sempre soma",
                # 24/09/2026). Só fica recibo quando algo entrou: a oferta que não
                # montou nada pode ser tentada de novo quando o estoque voltar.
                # O escopo é a ref que `_get_or_create_session` acabou de devolver, nunca
                # a lida de novo da sessão HTTP: `has_items` pode esvaziá-la, e um escopo
                # com ref vazia seria o mesmo para todo visitante da oferta.
                in_cart_scope = remote_mutations.mutation_scope("web", "offer-in-cart", cart_key, promotion.ref)

                def claim_in_cart() -> remote_mutations.RemoteMutationResult:
                    return remote_mutations.run_idempotent_mutation(
                        scope=in_cart_scope,
                        key=promotion.ref,
                        cache_response=lambda body, code: code < 400 and bool(body.get("added")),
                        execute=assemble,
                    )

                claimed = claim_in_cart()
                if claimed.replayed and not _offer_still_in_bag(request, claimed.response_body.get("added") or []):
                    # O recibo diz "a oferta está nesta sacola" e a sacola desmente: o
                    # cliente tirou tudo o que ela trouxe. Abrir o link de novo devolve a
                    # oferta UMA vez, que é o destino da primeira visita.
                    remote_mutations.release_receipt(scope=in_cart_scope, key=promotion.ref)
                    claimed = claim_in_cart()
                already_claimed = claimed.replayed
                if already_claimed:
                    # A oferta já está nesta sacola: nada a somar, nada a perguntar, e o
                    # destino é o mesmo da primeira visita (a sacola).
                    kept_existing_items = False
                    assembly = {"assembled": True, "added": [], "skipped": []}
                else:
                    assembly = claimed.response_body
            return (
                {
                    "ok": assembly["assembled"],
                    "offer": {"ref": promotion.ref, "name": promotion.name},
                    "added": assembly["added"],
                    "skipped": assembly["skipped"],
                    "kept_existing_items": kept_existing_items,
                    "already_claimed": already_claimed,
                    "cart": _cart_payload(request),
                },
                status.HTTP_200_OK,
            )

        try:
            outcome = remote_mutations.run_idempotent_mutation(
                # ⚠️ O escopo carrega a SESSÃO, não só a oferta. No `reorder` o `ref` é de
                # um pedido, privado por natureza; aqui o `ref` é o mesmo para todo mundo
                # que recebeu a mensagem — um escopo só com ele faria o segundo visitante
                # receber a resposta guardada do primeiro, sacola dele inclusa.
                scope=remote_mutations.mutation_scope("web", "offer", _session_scope(request), ref, request.session.get("cart_session_key", "")),
                payload={"mode": mode}, local_atomic=True,
                cache_response=lambda body, code: code < 400,
                key=key,
                execute=execute_claim,
            )
        except remote_mutations.RemoteMutationInProgress:
            return Response(
                {"detail": "A oferta já está sendo aplicada.", "error_code": "mutation_in_progress"},
                status=status.HTTP_409_CONFLICT,
            )
        return Response({**outcome.response_body, "cart": _cart_payload(request), "replayed": outcome.replayed}, status=outcome.response_code)


def _brl(value_q: int) -> str:
    from shopman.utils.monetary import format_money

    return f"R$ {format_money(int(value_q or 0))}"


def coupon_not_better_message(result: dict) -> str:
    """O cupom não vence o desconto que os itens dele já têm (o maior ganha)."""
    code = str(result.get("coupon_code") or "").strip().upper() or "cupom"
    label = str(result.get("standing_label") or "").strip()
    standing_q = int(result.get("standing_q") or 0)
    if label and standing_q > 0:
        return (
            f"Os itens deste cupom já têm desconto de {_brl(standing_q)} ({label}), "
            f"igual ou maior que o do {code}. Os descontos não se somam: guarde o cupom para outra compra."
        )
    return (
        "Os itens deste cupom já têm um desconto igual ou maior. "
        f"Os descontos não se somam: guarde o {code} para outra compra."
    )


def coupon_replaced_notice(replaced: dict | None) -> str:
    """O cupom venceu e entrou no lugar de um desconto que já valia."""
    if not replaced:
        return ""
    label = str(replaced.get("label") or "").strip()
    total_q = int(replaced.get("total_q") or 0)
    if not label or total_q <= 0:
        return ""
    return f"Cupom aplicado no lugar do desconto que já valia ({label}, {_brl(total_q)}), porque dá mais."


@extend_schema_view(
    post=extend_schema(
        tags=["cart"],
        summary="Apply coupon code",
        responses={
            200: OpenApiResponse(description="Cart projection after coupon applied."),
            400: DetailSerializer,
        },
    ),
    delete=extend_schema(
        tags=["cart"],
        summary="Remove coupon",
        responses={200: OpenApiResponse(description="Cart projection after coupon removed.")},
    ),
)
class CartCouponView(APIView):
    """POST/DELETE /api/v1/cart/coupon/"""

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]
    # O balde próprio abaixo vale para anônimo E logado; o throttle anônimo
    # padrão não somaria nada além disso.
    throttle_classes = []

    ERROR_MESSAGES = {
        "empty_code": "Informe o código do cupom.",
        "no_cart": "Sacola vazia.",
    }
    #: Uma resposta só para todo cupom recusado (laudo S8, 23/10). Dizer "não
    #: encontrado", "já utilizado", "expirado" ou "não vale para a sua conta" era
    #: um oráculo: separava código que existe de código inventado, e permitia
    #: varrer a base de cupons. O motivo real fica no log, não na resposta.
    REJECTED_CODE = "coupon_rejected"
    REJECTED_MESSAGE = "Não foi possível usar este cupom nesta compra."
    #: Balde próprio, por conta logada ou por IP: conta só o cupom RECUSADO. Quem
    #: aplica o cupom que recebeu nunca esbarra nele; quem chuta códigos para na
    #: décima recusa do minuto.
    RATE_LIMIT = "10/m"
    RATE_LIMIT_GROUP = "storefront-api-coupon-rejected"

    @classmethod
    def _rejections(cls, request, *, increment: bool):
        from django.conf import settings
        from django_ratelimit.core import get_usage

        if not getattr(settings, "RATELIMIT_ENABLE", True):
            return None
        return get_usage(
            request,
            group=cls.RATE_LIMIT_GROUP,
            key="user_or_ip",
            rate=cls.RATE_LIMIT,
            method="POST",
            increment=increment,
        )

    def post(self, request):
        from shopman.storefront.cart import CartService

        usage = self._rejections(request, increment=False)
        if usage and usage["count"] >= usage["limit"]:
            return _rate_limited_response(
                detail="Muitas tentativas de cupom. Aguarde um minuto e tente de novo.",
                retry_after_seconds=COUPON_RATE_LIMIT_RETRY_SECONDS,
            )

        code = clean_text(request.data.get("code")) if hasattr(request, "data") else ""
        if not code:
            return Response(
                {"detail": self.ERROR_MESSAGES["empty_code"], "error_code": "empty_code"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        result = CartService.apply_coupon(request, code)
        if result.get("ok"):
            body = {"cart": _cart_payload(request)}
            notice = coupon_replaced_notice(result.get("replaced"))
            if notice:
                body["notice"] = notice
            return Response(body)

        error_key = result.get("error", "invalid_coupon")
        if error_key == "coupon_not_better":
            # O cupom é válido (não é oráculo nem tentativa recusada): só não vence o
            # desconto que já vale, e não foi gasto.
            return Response(
                {"detail": coupon_not_better_message(result), "error_code": error_key},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if error_key in self.ERROR_MESSAGES:
            return Response(
                {"detail": self.ERROR_MESSAGES[error_key], "error_code": error_key},
                status=status.HTTP_400_BAD_REQUEST,
            )
        self._rejections(request, increment=True)
        logger.info("cupom recusado: %s", error_key)
        return Response(
            {"detail": self.REJECTED_MESSAGE, "error_code": self.REJECTED_CODE},
            status=status.HTTP_400_BAD_REQUEST,
        )

    def delete(self, request):
        from shopman.storefront.cart import CartService

        CartService.remove_coupon(request)
        return Response({"cart": _cart_payload(request)})


_DRAFT_ADDRESS_FIELDS = (
    "formatted_address",
    "route",
    "street_number",
    "neighborhood",
    "city",
    "state_code",
    "postal_code",
    "country",
    "country_code",
    "latitude",
    "longitude",
    "place_id",
    "coordinates_source",
    "complement",
    "delivery_instructions",
)


@extend_schema_view(
    patch=extend_schema(
        tags=["checkout"],
        summary="Persist fulfillment + delivery address draft and re-resolve cart",
        responses={200: OpenApiResponse(description="Cart projection reflecting delivery fee/coverage.")},
    ),
)
class CheckoutDraftView(APIView):
    """PATCH /api/v1/checkout/draft/

    Grava o recebimento e o endereço de entrega escolhidos na sessão e re-roda
    os modifiers, para que a taxa de entrega (e a cobertura de zona) já apareçam
    no total *antes* do commit. Preview de leitura — nenhum pedido é criado; a
    ``DeliveryZoneRule`` segue como gate autoritativo no commit.
    """

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]

    def patch(self, request):
        from shopman.shop.services import cart as cart_service

        data = request.data or {}
        if not isinstance(data, dict):
            return Response({"detail": "Dados inválidos."}, status=400)
        fulfillment_type = data.get("fulfillment_type", "pickup")
        if not isinstance(fulfillment_type, str) or fulfillment_type not in {"pickup", "delivery"}:
            return Response({"detail": "Escolha retirada ou entrega.", "field": "fulfillment_type"}, status=400)

        structured_raw = data.get("delivery_address_structured") or {}
        structured: dict = {}
        if not isinstance(structured_raw, dict):
            return Response({"detail": "Endereço inválido.", "field": "delivery_address_structured"}, status=400)
        if isinstance(structured_raw, dict):
            for field in _DRAFT_ADDRESS_FIELDS:
                value = structured_raw.get(field)
                if value not in (None, ""):
                    import math
                    valid = (type(value) in (int, float) and math.isfinite(value)) if field in {"latitude", "longitude"} else isinstance(value, str)
                    if field == "coordinates_source":
                        valid = value in {"pin", "geocoded", "saved"}
                    if not valid:
                        return Response({"detail": "Endereço inválido.", "field": "delivery_address_structured"}, status=400)
                    structured[field] = value

        session_key = request.session.get("cart_session_key")
        if session_key:
            cart_service.set_delivery_draft(
                session_key=session_key,
                channel_ref=STOREFRONT_CHANNEL_REF,
                fulfillment_type=fulfillment_type,
                delivery_address_structured=structured,
            )
        return Response({"cart": _cart_payload(request)})


@extend_schema_view(
    patch=extend_schema(
        tags=["checkout"],
        summary="Toggle loyalty points redemption on the session",
        responses={200: OpenApiResponse(description="Cart projection reflecting the loyalty discount.")},
    ),
)
class CheckoutLoyaltyView(APIView):
    """PATCH /api/v1/checkout/loyalty/

    Liga/desliga o resgate de pontos NA SESSÃO (fonte única) e re-resolve o
    cart. Carrinho e checkout passam a refletir o mesmo estado — em vez de um
    flag de UI que diverge do desconto realmente aplicado. Ao ligar, o saldo é
    resolvido no servidor (não confia em valor do cliente).
    """

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]

    def patch(self, request):
        from shopman.shop.projections import checkout_context
        from shopman.shop.services import cart as cart_service

        data = request.data or {}
        if not isinstance(data, dict) or type(data.get("enabled")) is not bool:
            return Response({"detail": "Informe ligado ou desligado.", "field": "enabled"}, status=400)
        enabled = data["enabled"]

        redeem_q = 0
        if enabled:
            customer_info = getattr(request, "customer", None)
            if customer_info is not None:
                try:
                    redeem_q = checkout_context.loyalty_balance(customer_info.subject_id)
                except Exception:
                    logger.debug("loyalty balance lookup degraded", exc_info=True)
                    redeem_q = 0

        session_key = request.session.get("cart_session_key")
        if session_key:
            cart_service.set_loyalty_redeem(
                session_key=session_key,
                channel_ref=STOREFRONT_CHANNEL_REF,
                redeem_q=redeem_q,
            )
        return Response({"cart": _cart_payload(request)})


@extend_schema_view(
    put=extend_schema(
        tags=["cart"],
        summary="Set absolute cart quantity by SKU",
        request=SetSkuQtySerializer,
        responses={
            200: OpenApiResponse(description="Cart mutation response plus authoritative cart projection."),
            400: DetailSerializer,
            403: OpenApiResponse(description="Item de coleção exclusiva de grupo (error_code=group_exclusive)."),
            404: DetailSerializer,
            409: OpenApiResponse(
                description=(
                    "Estoque insuficiente para a quantidade solicitada (available_qty é o teto "
                    "da linha), ou item de outra data (error_code=cart_date_mismatch): "
                    "na loja online cada pedido tem uma data só."
                ),
            ),
        },
    ),
)
class CartSkuQtyView(APIView):
    """PUT /api/v1/cart/skus/{sku}/"""

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]
    serializer_class = SetSkuQtySerializer
    throttle_classes = []

    def put(self, request, sku: str):
        if _request_is_rate_limited(
            request,
            group="storefront-api-cart-sku-qty",
            rate="120/m",
            method="PUT",
        ):
            return _rate_limited_response(
                detail="Muitas alterações na sacola. Aguarde um instante.",
                retry_after_seconds=CART_RATE_LIMIT_RETRY_SECONDS,
            )

        serializer = SetSkuQtySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        chosen_date, refused = _chosen_cart_date(serializer.validated_data.get("date"))
        if refused is not None:
            return refused

        try:
            outcome = set_qty_by_sku(
                request,
                sku=sku.strip(),
                qty=serializer.validated_data["qty"],
                chosen_date=chosen_date,
            )
        except CartMutationDateRefused as refused_date:
            return _date_refused_response(refused_date.message)
        except CartMutationNotFound:
            return Response({"detail": "Produto não encontrado."}, status=status.HTTP_404_NOT_FOUND)
        except CartItemRefused as refused:
            return cart_item_refused_response(refused)
        except CartMutationOptionRefused as refused:
            return _option_refused_response(refused)
        except CartMutationUnavailable as unavailable:
            return Response(
                _stock_error_payload(
                    unavailable.stock_error,
                    product=unavailable.product,
                    request=request,
                ),
                status=status.HTTP_409_CONFLICT,
            )

        return _cart_mutation_response(request, outcome)


def _cart_mutation_response(request, outcome) -> Response:
    mutation = dict(outcome.payload)
    summary = mutation.pop("cart")
    return Response({
        **mutation,
        "summary": summary,
        "cart": _cart_payload_after_mutation(request),
    })


def cart_item_refused_response(refused: CartItemRefused, *, field: str = "sku") -> Response:
    """403 no dialeto ``{detail, field, errors}``: o item é de um grupo que o visitante não integra."""
    return Response(
        {
            "detail": refused.detail,
            "field": field,
            "errors": {field: [refused.detail]},
            "error_code": refused.error_code,
            "skus": refused.skus,
        },
        status=status.HTTP_403_FORBIDDEN,
    )


def _option_refused_response(refused: CartMutationOptionRefused) -> Response:
    """A escolha no produto não fecha: 400 no dialeto ``{detail, field, errors}``."""
    error = refused.error
    return Response(
        {
            "detail": error.message,
            "field": "options",
            "errors": {"options": [error.message]},
            "error_code": error.code,
            "group": error.group,
            "sku": str(getattr(refused.product, "sku", "") or ""),
        },
        status=status.HTTP_400_BAD_REQUEST,
    )


def _date_refused_response(message: str) -> Response:
    """400 no dialeto ``{detail, field, errors}``: o dia escolhido não pode ser combinado."""
    return Response(
        {
            "detail": message,
            "field": "date",
            "errors": {"date": [message]},
            "error_code": "date_refused",
        },
        status=status.HTTP_400_BAD_REQUEST,
    )


def _chosen_cart_date(raw):
    """``(dia, recusa)``: o dia do "Para quando?" que chega com o Adicionar (OC-33 B1).

    Sem ``date``, ``(None, None)``: a sacola segue a régua de sempre. Hoje volta
    como hoje (a escolha explícita de hoje também é escolha); dia que a casa não
    combina volta como a resposta de recusa.
    """
    if raw is None or not str(raw).strip():
        return None, None
    day, refusal = preorder_date.chosen_day(raw)
    if refusal:
        return None, _date_refused_response(refusal)
    return day or timezone.localdate(), None


def _cart_rate_limited(request, *, group: str, method: str):
    if _request_is_rate_limited(request, group=group, rate="120/m", method=method):
        return _rate_limited_response(
            detail="Muitas alterações na sacola. Aguarde um instante.",
            retry_after_seconds=CART_RATE_LIMIT_RETRY_SECONDS,
        )
    return None


@extend_schema_view(
    post=extend_schema(
        tags=["cart"],
        summary="Add a cart line with product options (flavor, add-ons)",
        request=AddCartLineSerializer,
        responses={
            200: OpenApiResponse(description="Cart mutation response plus authoritative cart projection."),
            400: OpenApiResponse(
                description="Escolha que não fecha com o cadastro (error_code option_required, "
                "option_unknown ou option_unavailable).",
            ),
            403: OpenApiResponse(description="Item de coleção exclusiva de grupo (error_code=group_exclusive)."),
            404: DetailSerializer,
            409: OpenApiResponse(description="Estoque insuficiente, ou item de outra data."),
        },
    ),
)
class CartLinesView(APIView):
    """POST /api/v1/cart/lines/

    Item com escolha no produto: ``{sku, qty, options: [{group, ref}]}``. A
    mesma escolha do mesmo SKU soma na linha que existe; escolha diferente é
    outra linha.
    """

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]
    serializer_class = AddCartLineSerializer
    throttle_classes = []

    def post(self, request):
        limited = _cart_rate_limited(request, group="storefront-api-cart-lines", method="POST")
        if limited is not None:
            return limited
        serializer = AddCartLineSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        chosen_date, refused = _chosen_cart_date(data.get("date"))
        if refused is not None:
            return refused
        try:
            outcome = add_line_with_options(
                request,
                sku=data["sku"].strip(),
                qty=data["qty"],
                options=[{"group": o["group"].strip(), "ref": o["ref"].strip()} for o in data["options"]],
                chosen_date=chosen_date,
            )
        except CartMutationDateRefused as refused_date:
            return _date_refused_response(refused_date.message)
        except CartMutationNotFound:
            return Response({"detail": "Produto não encontrado."}, status=status.HTTP_404_NOT_FOUND)
        except CartItemRefused as refused:
            return cart_item_refused_response(refused)
        except CartMutationOptionRefused as refused:
            return _option_refused_response(refused)
        except CartMutationUnavailable as unavailable:
            return Response(
                _stock_error_payload(unavailable.stock_error, product=unavailable.product, request=request),
                status=status.HTTP_409_CONFLICT,
            )
        return _cart_mutation_response(request, outcome)


@extend_schema_view(
    put=extend_schema(
        tags=["cart"],
        summary="Move the whole cart to another day (OC-33 B1, the 'Trocar')",
        request=CartDaySerializer,
        responses={
            200: OpenApiResponse(description="A sacola inteira passou para o dia (ou não havia sacola)."),
            400: OpenApiResponse(description="Dia que a casa não combina (error_code=date_refused); nada mudou."),
            409: OpenApiResponse(
                description=(
                    "Item que não dá no dia novo (error_code=cart_day_change_refused), nomeado um a um; "
                    "nada mudou. Reenviar com `without` (os SKUs) segue sem eles."
                ),
            ),
        },
    ),
)
class CartDayView(APIView):
    """PUT /api/v1/cart/day/ — o "Trocar": a sacola inteira muda de dia, ou nada muda."""

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]
    serializer_class = CartDaySerializer
    throttle_classes = []

    def put(self, request):
        limited = _cart_rate_limited(request, group="storefront-api-cart-day", method="PUT")
        if limited is not None:
            return limited
        serializer = CartDaySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        chosen_date, refused = _chosen_cart_date(serializer.validated_data["date"])
        if refused is not None:
            return refused
        try:
            change_cart_day(
                request,
                chosen_date=chosen_date,
                without_skus=[sku.strip() for sku in serializer.validated_data["without"]],
            )
        except CartMutationDateRefused as refused_date:
            return _date_refused_response(refused_date.message)
        except CartMutationDayChangeRefused as day_refused:
            refusal = day_refused.refusal
            return Response(
                {
                    "detail": refusal.detail,
                    "title": refusal.title,
                    "field": "date",
                    "error_code": refusal.error_code,
                    "date": refusal.day.isoformat(),
                    "date_label": refusal.day_label,
                    "items": refusal.items,
                },
                status=status.HTTP_409_CONFLICT,
            )
        return Response({"cart": _cart_payload_after_mutation(request)})


@extend_schema_view(
    put=extend_schema(
        tags=["cart"],
        summary="Set absolute quantity of one cart line (0 removes)",
        request=SetSkuQtySerializer,
        responses={
            200: OpenApiResponse(description="Cart mutation response plus authoritative cart projection."),
            404: DetailSerializer,
            409: OpenApiResponse(description="Estoque insuficiente, ou item de outra data."),
        },
    ),
)
class CartLineQtyView(APIView):
    """PUT /api/v1/cart/lines/{line_id}/

    A sacola muda a quantidade pela linha: o mesmo SKU pode ter duas linhas
    (Croque com ovo e sem ovo).
    """

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]
    serializer_class = SetSkuQtySerializer
    throttle_classes = []

    def put(self, request, line_id: str):
        limited = _cart_rate_limited(request, group="storefront-api-cart-line-qty", method="PUT")
        if limited is not None:
            return limited
        serializer = SetSkuQtySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            outcome = set_line_qty(request, line_id=line_id.strip(), qty=serializer.validated_data["qty"])
        except CartMutationNotFound:
            return Response({"detail": "Este item não está na sua sacola."}, status=status.HTTP_404_NOT_FOUND)
        except CartMutationUnavailable as unavailable:
            return Response(
                _stock_error_payload(unavailable.stock_error, product=unavailable.product, request=request),
                status=status.HTTP_409_CONFLICT,
            )
        return _cart_mutation_response(request, outcome)


@extend_schema_view(
    put=extend_schema(
        tags=["cart"],
        summary="Set the kitchen note of one cart line",
        request=CartLineNotesSerializer,
        responses={
            200: OpenApiResponse(description="Authoritative cart projection with the line note."),
            400: DetailSerializer,
            404: DetailSerializer,
            409: DetailSerializer,
        },
    ),
)
class CartLineNotesView(APIView):
    """PUT /api/v1/cart/lines/{line_id}/notes/

    A observação de um item ("sem açúcar", "bem passado") vai para a linha da
    sacola em ``meta["notes"]`` e daí, pelo pedido, até o ticket da cozinha.
    Texto vazio apaga.
    """

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]
    serializer_class = CartLineNotesSerializer
    throttle_classes = []

    def put(self, request, line_id: str):
        from shopman.storefront.cart import CartLineNotesRefused, CartService

        if _request_is_rate_limited(
            request,
            group="storefront-api-cart-line-notes",
            rate="60/m",
            method="PUT",
        ):
            return _rate_limited_response(
                detail="Muitas alterações na sacola. Aguarde um instante.",
                retry_after_seconds=CART_RATE_LIMIT_RETRY_SECONDS,
            )

        serializer = CartLineNotesSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        notes = clean_name(serializer.validated_data["notes"], max_length=LINE_NOTES_MAX_LENGTH)
        try:
            session = CartService.set_line_notes(request, line_id=line_id.strip(), notes=notes)
        except CartLineNotesRefused as exc:
            return Response(
                {"detail": str(exc) or "Esta sacola não aceita mais alterações."},
                status=status.HTTP_409_CONFLICT,
            )
        if session is None:
            return Response(
                {"detail": "Este item não está na sua sacola."},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response({"cart": _cart_payload_after_mutation(request)})
