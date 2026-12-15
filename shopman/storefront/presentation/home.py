"""HomeProjection — typed projection for the storefront home page.

Bundles everything the institutional home needs: omotenashi context (greeting,
moment, birthday flag), last-order quick-reorder hook, shop branding, shop
status, opening hours, and a small set of featured items for "Direto do Forno".
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace

from django.http import HttpRequest

from shopman.shop.address_location_config import (
    AddressLocationDivergenceProjection,
    build_address_location_divergence,
)
from shopman.shop.projections.types import Action
from shopman.storefront.constants import STOREFRONT_CHANNEL_REF, get_default_ddd
from shopman.storefront.presentation.catalog import (
    CatalogItemProjection,
    build_featured_items,
    build_ordering,
    fresh_from_oven_skus,
)
from shopman.storefront.presentation.promise import ORDERING_NONE, OrderingProjection
from shopman.storefront.presentation.public_information import HOME_FAQ_LIMIT, FAQItemProjection, build_public_faq
from shopman.storefront.presentation.shop import ShopProjection, build_shop_projection
from shopman.storefront.presentation.shop_status import _format_opening_hours, _shop_status

logger = logging.getLogger(__name__)

#: A superfície nos experimentos de experiência (``ExperienceRule.params["surface"]``).
STOREFRONT_SURFACE = "storefront"


@dataclass(frozen=True)
class OmotenashiProjection:
    moment: str
    greeting: str
    greeting_with_name: str
    shop_hint: str
    customer_name: str | None
    is_birthday: bool
    audience: str
    # A pergunta de novidades por WhatsApp ainda não foi respondida por este
    # cliente. A home chega em TODA sessão — inclusive a de quem entra pelo
    # aparelho reconhecido e nunca passa pelo login —, então é daqui que o sheet
    # de novidades da loja sabe se deve subir. Anônimo: sempre False.
    marketing_prompt_pending: bool


@dataclass(frozen=True)
class OpeningHoursEntry:
    label: str
    hours: str


@dataclass(frozen=True)
class ShopStatusProjection:
    is_open: bool
    label: str
    message: str | None
    # Loja fechada: a próxima abertura já em frase ("amanhã às 9h", "quinta às
    # 9h", "às 9h"); None aberta ou sem abertura conhecida.
    next_opening: str | None
    opens_at: str | None
    closes_at: str | None


@dataclass(frozen=True)
class HomeNoticeProjection:
    ref: str
    tone: str
    title: str
    message: str
    priority: str
    actions: tuple[Action, ...] = ()


@dataclass(frozen=True)
class CopyEntryProjection:
    title: str
    message: str


@dataclass(frozen=True)
class HomeHeroCopyProjection:
    birthday_heading: CopyEntryProjection
    birthday_sub: CopyEntryProjection
    order_title_prefix: CopyEntryProjection
    order_title_suffix: CopyEntryProjection
    order_subtitle: CopyEntryProjection
    reorder_title_prefix: CopyEntryProjection
    reorder_title_suffix: CopyEntryProjection
    reorder_subtitle: CopyEntryProjection
    handmade_title_prefix: CopyEntryProjection
    handmade_title_suffix: CopyEntryProjection
    handmade_subtitle: CopyEntryProjection
    menu_cta: CopyEntryProjection
    birthday_cta: CopyEntryProjection


@dataclass(frozen=True)
class HomeFacetProjection:
    """One topical "how it works" facet — icon chosen frontend-side from ``ref``."""

    ref: str
    message: str


@dataclass(frozen=True)
class HomeSectionsCopyProjection:
    availability_heading: CopyEntryProjection
    full_menu_cta: CopyEntryProjection
    how_it_works_heading: CopyEntryProjection
    how_it_works_intro: CopyEntryProjection
    how_it_works_meta_description: CopyEntryProjection
    how_online_heading: CopyEntryProjection
    how_store_heading: CopyEntryProjection
    how_step_choose: CopyEntryProjection
    how_step_pay: CopyEntryProjection
    how_step_fulfill: CopyEntryProjection
    how_self_service_label: CopyEntryProjection
    how_counter_label: CopyEntryProjection
    how_hours_label: CopyEntryProjection
    how_hours_empty: CopyEntryProjection
    how_online_choose_message: CopyEntryProjection
    how_online_pay_message: CopyEntryProjection
    how_online_track_message: CopyEntryProjection
    how_store_self_service_message: CopyEntryProjection
    how_store_counter_message: CopyEntryProjection
    how_facets: tuple[HomeFacetProjection, ...]
    tomorrow_label: CopyEntryProjection
    tomorrow_hook: CopyEntryProjection
    whatsapp_cta: CopyEntryProjection
    whatsapp_cta_label: CopyEntryProjection
    faq_heading: CopyEntryProjection


@dataclass(frozen=True)
class AuthCopyProjection:
    phone_heading: CopyEntryProjection
    phone_subtitle: CopyEntryProjection
    wa_cart_kept: CopyEntryProjection
    wa_why: CopyEntryProjection
    wa_steps: CopyEntryProjection
    wa_waiting: CopyEntryProjection
    wa_steps_phone: CopyEntryProjection
    wa_waiting_phone: CopyEntryProjection
    wa_manual_title: CopyEntryProjection
    wa_manual_intro: CopyEntryProjection
    phone_cta_wa: CopyEntryProjection
    phone_cta_sms: CopyEntryProjection
    change_phone_cta: CopyEntryProjection
    trusted_device_message: CopyEntryProjection
    trusted_device_cta: CopyEntryProjection
    trusted_other_phone: CopyEntryProjection
    terms_note: CopyEntryProjection
    code_heading: CopyEntryProjection
    code_help: CopyEntryProjection
    name_heading: CopyEntryProjection
    name_subtitle: CopyEntryProjection
    name_cta: CopyEntryProjection
    auth_confirmed: CopyEntryProjection
    device_trust_prompt: CopyEntryProjection
    device_trust_cta: CopyEntryProjection
    device_trust_skip_cta: CopyEntryProjection
    device_trust_redirecting: CopyEntryProjection
    device_trust_saved: CopyEntryProjection


@dataclass(frozen=True)
class PwaCopyProjection:
    offline_title: CopyEntryProjection
    offline_message: CopyEntryProjection
    offline_retry_cta: CopyEntryProjection
    install_title: CopyEntryProjection
    install_message: CopyEntryProjection
    install_cta: CopyEntryProjection
    install_dismiss_cta: CopyEntryProjection
    # O caminho manual (iOS, Firefox do Android, Safari do macOS) tem título e botão
    # próprios; os PASSOS não vêm daqui — são fato de plataforma, escritos no cliente
    # por `installPlan()`, que conhece o navegador de quem está lendo.
    manual_title: CopyEntryProjection
    manual_done_cta: CopyEntryProjection
    update_title: CopyEntryProjection
    update_cta: CopyEntryProjection


@dataclass(frozen=True)
class LastOrderItemProjection:
    sku: str
    name: str
    qty: int


@dataclass(frozen=True)
class PublicConfigProjection:
    google_maps_api_key: str
    # Kill switch da confirmação visual de ponto. A ausência é ``False`` e
    # deploy nenhum liga a experiência comercial por acidente.
    address_map_confirmation_enabled: bool
    # Padrão da casa para a chave "Mostrar só disponíveis" do cardápio. Só
    # EXIBIÇÃO: o item indisponível segue no catálogo e na PDP. Ausência é
    # ``False`` (os indisponíveis aparecem, com o "Me avise").
    hide_unavailable_by_default: bool
    # Rede de segurança independente do mapa. Ausente ou inválida projeta
    # ``off``; ``visible`` também cai para off enquanto o mapa estiver desligado.
    address_location_divergence: AddressLocationDivergenceProjection
    whatsapp_url: str
    # Proximity bias do Places Autocomplete client-side (a key acima é a
    # pública domain-restricted; o geocoding reverso continua server-side).
    shop_latitude: float | None
    shop_longitude: float | None
    # DDD padrão da loja (Shop.default_ddd, config admin): o client assume quando o
    # cliente digita um telefone sem DDD, espelhando o Doorman (intents/_phone.py).
    default_ddd: str
    # AMBIENTE — o aviso de que esta loja não é a de verdade. Vazio em produção,
    # e a tela não renderiza nada. Ver `_environment_notice`.
    environment_notice: str = ""


#: O que a tarja diz, por ambiente. Só isto: uma frase curta, sem instrução —
#: quem está na loja não precisa saber o que é "staging".
_ENVIRONMENT_NOTICES = {
    "staging": "Ambiente de testes",
    "development": "Ambiente de desenvolvimento",
    "dev": "Ambiente de desenvolvimento",
    "local": "Ambiente local",
}


def _environment_notice() -> str:
    """A frase da tarja, ou "" quando esta é a loja de verdade.

    Sai de ``SHOPMAN_ENVIRONMENT``, que é a MESMA variável que já decide o gate
    de deploy, o mock de pagamento e o debug do OTP. Um segundo interruptor só
    para a tarja seria uma segunda verdade sobre o mesmo fato — e no dia em que
    alguém virasse um e esquecesse o outro, a loja de verdade estaria dizendo
    "ambiente de testes" ou, pior, a de teste estaria calada.

    Ambiente desconhecido devolve "" de propósito: uma tarja que aparece sozinha
    numa loja em produção por causa de um valor digitado errado assusta cliente.
    Falhar aqui é falhar para o lado silencioso — o oposto do que vale para
    dinheiro e promessa, porque aqui o dano é o alarme falso.
    """
    from django.conf import settings

    ambiente = str(getattr(settings, "SHOPMAN_ENVIRONMENT", "production")).strip().lower()
    return _ENVIRONMENT_NOTICES.get(ambiente, "")


@dataclass(frozen=True)
class ExperienceProjection:
    """Uma versão que esta sessão vê de um experimento (R4 do release, OC-20).

    Quem decide é o servidor (``shopman.shop.services.experience.resolve``). Só
    ``ref`` e ``variant`` saem: coorte, motivo e dono nunca chegam à loja.
    """

    ref: str
    variant: str


#: O nome de gente de cada novidade em teste, por ``ref`` do experimento (o selo da
#: equipe, DEV-2026-096). Mora aqui, junto da loja que desenha as versões: experimento
#: novo já chega com código, e o nome entra no mesmo PR. Sem nome, a frase genérica.
TEAM_PREVIEW_FEATURES = {
    "cardapio-dia-primeiro": "escolher o dia antes de montar a sacola",
    "home-recompra-no-topo": "repetir o último pedido no topo do início",
    "duvida-no-ponto": "dúvidas respondidas na sacola",
}
TEAM_PREVIEW_UNNAMED_FEATURE = "uma novidade em teste"


@dataclass(frozen=True)
class TeamPreviewProjection:
    """O selo da versão de teste da equipe (DEV-2026-096).

    Só existe para quem vê (ou veria, sem ter pedido a versão de sempre) alguma
    versão fora do padrão POR SER DA EQUIPE. Sem códigos de experimento nem de
    variante: a frase e a lista em linguagem de gente, e o rótulo do gesto que troca.
    """

    opted_out: bool
    message: str
    features: tuple[str, ...]
    action_label: str


def _join_pt(items: tuple[str, ...]) -> str:
    if len(items) <= 1:
        return "".join(items)
    return f"{', '.join(items[:-1])} e {items[-1]}"


def build_team_preview(refs, *, opted_out: bool) -> TeamPreviewProjection | None:
    """O selo, a partir dos experimentos em que a pessoa é da equipe. Sem nenhum, ``None``."""
    features: list[str] = []
    for ref in refs or ():
        label = TEAM_PREVIEW_FEATURES.get(ref, TEAM_PREVIEW_UNNAMED_FEATURE)
        if label not in features:
            features.append(label)
    if not features:
        return None
    if opted_out:
        return TeamPreviewProjection(
            opted_out=True,
            message="Você está vendo a versão de sempre, sem as novidades em teste da equipe.",
            features=tuple(features),
            action_label="Voltar à versão de teste",
        )
    return TeamPreviewProjection(
        opted_out=False,
        message=f"Você está vendo a versão de teste da equipe: {_join_pt(tuple(features))}.",
        features=tuple(features),
        action_label="Ver a versão de sempre",
    )


@dataclass(frozen=True)
class StorefrontShellProjection:
    """Projeção global leve, sem catálogo nem histórico de pedidos.

    O shell é carregado em toda rota. Qualquer leitura exclusiva da home aqui
    transforma uma página interna em uma reconstrução disfarçada da home.
    """

    omotenashi: OmotenashiProjection
    auth_copy: AuthCopyProjection
    pwa_copy: PwaCopyProjection
    shop: ShopProjection
    shop_status: ShopStatusProjection
    notices: tuple[HomeNoticeProjection, ...]
    opening_hours: tuple[OpeningHoursEntry, ...]
    faq: tuple[FAQItemProjection, ...]
    origin_channel: str | None
    public_config: PublicConfigProjection
    # Lista, não mapa: cada item tem a forma {ref, variant} que o contrato do
    # release fixou, a ordem é estável (por ref) e o item pode ganhar campo sem
    # mudar o tipo do valor. Experimento desligado não aparece: ausente = padrão.
    experience: tuple[ExperienceProjection, ...] = ()
    # O selo da equipe. ``None`` sai do JSON (a view tira a chave): cliente comum e
    # anônimo nunca recebem o campo.
    team_preview: TeamPreviewProjection | None = None


@dataclass(frozen=True)
class HomeProjection:
    omotenashi: OmotenashiProjection
    hero_copy: HomeHeroCopyProjection
    sections_copy: HomeSectionsCopyProjection
    auth_copy: AuthCopyProjection
    pwa_copy: PwaCopyProjection
    shop: ShopProjection
    shop_status: ShopStatusProjection
    notices: tuple[HomeNoticeProjection, ...]
    opening_hours: tuple[OpeningHoursEntry, ...]
    faq: tuple[FAQItemProjection, ...]
    last_order_ref: str | None
    last_order_items: tuple[LastOrderItemProjection, ...]
    actions: tuple[Action, ...]
    featured_items: tuple[CatalogItemProjection, ...]
    origin_channel: str | None
    public_config: PublicConfigProjection
    # Dá para pedir agora, e para quando (OC-04): a frase do topo com a loja
    # fechada sai daqui, nunca de uma constante. Ver ``OrderingProjection``.
    ordering: OrderingProjection


def build_shell(
    request: HttpRequest,
    *,
    cart_has_items: bool | None = None,
    experience=None,
    team_preview: TeamPreviewProjection | None = None,
) -> StorefrontShellProjection:
    """Build only the state shared by every storefront route.

    Deliberately excludes ``build_featured_items`` and ``_reorder_context``. Those are
    home-page concerns and are orders of magnitude more expensive than the
    identity, brand, operational status and copy needed by the global shell.

    ``experience`` são as versões já resolvidas pela view
    (``shopman.shop.services.experience.resolve``): a apresentação só lê e não
    conversa com serviço. Sem elas, o shell sai sem experimento (todos no padrão).
    """
    from shopman.shop.google_maps_credentials import browser_api_key
    from shopman.shop.models import Shop
    from shopman.shop.omotenashi import OmotenashiContext

    omo = OmotenashiContext.from_request(request)
    omotenashi = OmotenashiProjection(
        moment=omo.moment,
        greeting=omo.greeting,
        greeting_with_name=omo.greeting_with_name,
        shop_hint=omo.shop_hint,
        customer_name=omo.customer_name,
        is_birthday=omo.is_birthday,
        audience=omo.audience,
        marketing_prompt_pending=_marketing_prompt_pending(request),
    )

    shop = Shop.load()
    shop_proj = build_shop_projection(shop) if shop else _empty_shop()

    status_dict = _shop_status()
    shop_status = ShopStatusProjection(
        is_open=bool(status_dict.get("is_open", False)),
        label=status_dict.get("label") or ("Aberto agora" if status_dict.get("is_open") else "Fechado agora"),
        message=status_dict.get("message"),
        next_opening=status_dict.get("next_opening"),
        opens_at=status_dict.get("opens_at"),
        closes_at=status_dict.get("closes_at"),
    )

    hours = tuple(
        OpeningHoursEntry(label=entry["label"], hours=entry["hours"])
        for entry in _format_opening_hours()
    )

    origin_channel = None
    try:
        session = getattr(request, "session", None)
        if session is not None:
            origin_channel = session.get("origin_channel")
    except Exception:
        logger.debug("home.origin_channel_unavailable", exc_info=True)
        origin_channel = None

    shop_latitude = float(shop.latitude) if shop and shop.latitude else None
    shop_longitude = float(shop.longitude) if shop and shop.longitude else None
    storefront_defaults = (
        (shop.defaults or {}).get("storefront")
        if shop and isinstance((shop.defaults or {}).get("storefront"), dict)
        else {}
    )
    address_map_confirmation_enabled = bool(
        storefront_defaults.get("address_map_confirmation_enabled", False)
    )
    public_config = PublicConfigProjection(
        google_maps_api_key=browser_api_key(),
        address_map_confirmation_enabled=address_map_confirmation_enabled,
        hide_unavailable_by_default=bool(storefront_defaults.get("hide_unavailable_by_default", False)),
        address_location_divergence=build_address_location_divergence(
            storefront_defaults.get("address_location_divergence"),
            map_enabled=address_map_confirmation_enabled,
        ),
        whatsapp_url=shop_proj.whatsapp_url or "",
        shop_latitude=shop_latitude,
        shop_longitude=shop_longitude,
        default_ddd=get_default_ddd(),
        environment_notice=_environment_notice(),
    )

    notice_cart_has_items = (
        bool(cart_has_items)
        if cart_has_items is not None
        else origin_channel == "whatsapp" and _request_cart_has_items(request)
    )
    from shopman.shop.projections.channel_state import accepting_orders

    notices = _home_notices(
        shop_status=shop_status,
        omotenashi=omotenashi,
        origin_channel=origin_channel,
        cart_has_items=notice_cart_has_items,
        whatsapp_url=public_config.whatsapp_url,
        ordering_off=not accepting_orders(STOREFRONT_CHANNEL_REF),
    )

    return StorefrontShellProjection(
        omotenashi=omotenashi,
        auth_copy=_auth_copy(omotenashi),
        pwa_copy=_pwa_copy(omotenashi),
        shop=shop_proj,
        shop_status=shop_status,
        notices=notices,
        opening_hours=hours,
        faq=build_public_faq(
            channel_ref=STOREFRONT_CHANNEL_REF,
            shop=shop,
            status=status_dict,
            opening_hours=hours,
        ),
        origin_channel=origin_channel,
        public_config=public_config,
        experience=tuple(
            ExperienceProjection(ref=a.ref, variant=a.variant) for a in (experience or ())
        ),
        team_preview=team_preview,
    )


def build_home(request: HttpRequest, *, cart_has_items: bool | None = None) -> HomeProjection:
    shell = build_shell(request, cart_has_items=cart_has_items)
    last_ref, last_items = _reorder_context(request)
    fresh = fresh_from_oven_skus(STOREFRONT_CHANNEL_REF)
    catalog_ordering = build_ordering(channel_ref=STOREFRONT_CHANNEL_REF, request=request)
    featured = build_featured_items(
        channel_ref=STOREFRONT_CHANNEL_REF,
        request=request,
        limit=3,
        prefer_skus=fresh,
        orderable_skus=catalog_ordering.orderable_skus,
    )
    # O título diz o que o rail mostra: "Direto do forno" só com fornada recente nele;
    # "Os mais pedidos" só com um mais pedido nele; sem nenhum dos dois, o rail é a
    # ordem do cardápio e o título diz isso (nem forno nem "mais pedidos" mentindo).
    if any(item.sku in fresh for item in featured):
        rail_heading_key = "HOME_AVAILABILITY_HEADING"
    elif any(item.is_featured for item in featured):
        rail_heading_key = "HOME_FEATURED_HEADING"
    else:
        rail_heading_key = "HOME_MENU_RAIL_HEADING"

    return HomeProjection(
        omotenashi=shell.omotenashi,
        hero_copy=_home_hero_copy(shell.omotenashi),
        sections_copy=_without_preorder_offer(
            _home_sections_copy(
                shell.omotenashi,
                default_city=shell.shop.default_city,
                rail_heading_key=rail_heading_key,
            ),
            ordering=catalog_ordering.ordering,
        ),
        auth_copy=shell.auth_copy,
        pwa_copy=shell.pwa_copy,
        shop=shell.shop,
        shop_status=shell.shop_status,
        notices=shell.notices,
        opening_hours=shell.opening_hours,
        faq=shell.faq[:HOME_FAQ_LIMIT],
        last_order_ref=last_ref,
        last_order_items=last_items,
        actions=_home_actions(last_ref),
        featured_items=featured,
        origin_channel=shell.origin_channel,
        public_config=shell.public_config,
        ordering=catalog_ordering.ordering,
    )


def _without_preorder_offer(
    sections: HomeSectionsCopyProjection, *, ordering: OrderingProjection
) -> HomeSectionsCopyProjection:
    """Sem nada encomendável, a faceta de encomenda sai de "Como funciona" (OC-04, X1).

    "Encomendas com até 30 dias de antecedência" convida a encomendar; o laudo da Etapa II (U1) a mediu na home
    às 22h, com 0 de 31 itens podendo ir à sacola. Com ``ordering.state ==
    "none"`` ela some; com algo encomendável, fica como está.
    """
    if ordering.state != ORDERING_NONE:
        return sections
    return replace(
        sections, how_facets=tuple(f for f in sections.how_facets if f.ref != "preorder")
    )


def _home_notices(
    *,
    shop_status: ShopStatusProjection,
    omotenashi: OmotenashiProjection,
    origin_channel: str | None,
    cart_has_items: bool,
    whatsapp_url: str,
    ordering_off: bool = False,
) -> tuple[HomeNoticeProjection, ...]:
    notices: list[HomeNoticeProjection] = []

    if ordering_off:
        # Loja online desligada no Gestor. O cardápio segue aberto para consulta;
        # quem ia pedir precisa saber ANTES de montar a sacola, não no último botão.
        notices.append(HomeNoticeProjection(
            ref="ordering_off",
            tone="warning",
            title="A loja online não está recebendo pedidos agora",
            message="O cardápio continua aqui para você consultar.",
            priority="contextual",
            actions=(
                (Action(
                    ref="contact_whatsapp",
                    kind="external",
                    label="Falar no WhatsApp",
                    href=whatsapp_url,
                    priority="quiet",
                    idempotency="none",
                ),) if whatsapp_url else ()
            ),
        ))

    status_message = (shop_status.message or "").strip()
    if status_message:
        if not shop_status.is_open:
            tone = "warning"
            title = "Loja fechada agora"
        elif omotenashi.moment == "fechando":
            from shopman.shop.omotenashi import resolve_copy

            tone = "warning"
            title = (
                resolve_copy("URGENCY_BANNER_MESSAGE", moment=omotenashi.moment, audience=omotenashi.audience).message
                or "Estamos perto do fechamento"
            )
        else:
            tone = "info"
            title = "Status da loja"

        actions = [
            Action(
                ref="view_menu",
                kind="link",
                label="Ver cardápio",
                href="/menu",
                priority="secondary",
                idempotency="none",
            )
        ]
        if whatsapp_url:
            actions.append(Action(
                ref="contact_whatsapp",
                kind="external",
                label="Falar no WhatsApp",
                href=whatsapp_url,
                priority="quiet",
                idempotency="none",
            ))

        notices.append(HomeNoticeProjection(
            ref="shop_status",
            tone=tone,
            title=title,
            message=status_message,
            priority="global",
            actions=tuple(actions),
        ))

    if origin_channel == "whatsapp" and cart_has_items:
        notices.append(HomeNoticeProjection(
            ref="origin_whatsapp",
            tone="info",
            title="Sua sacola está aqui",
            message="Você entrou pelo WhatsApp e pode finalizar por aqui.",
            priority="contextual",
            actions=(
                Action(
                    ref="continue_checkout",
                    kind="link",
                    label="Finalizar pedido",
                    href="/finalizar",
                    priority="primary",
                    idempotency="none",
                ),
            ),
        ))

    return tuple(notices)


def _request_cart_has_items(request: HttpRequest) -> bool:
    try:
        session = getattr(request, "session", None)
        session_key = str(session.get("cart_session_key") or "") if session is not None else ""
        if not session_key:
            return False
        from shopman.shop.projections import cart as cart_data

        cart = cart_data.build_cart(session_key, STOREFRONT_CHANNEL_REF)
        return bool(cart.count > 0 and not cart.is_empty)
    except Exception:
        # A home trata o cliente como sem sacola.
        logger.warning("home.cart_context_unavailable", exc_info=True)
        return False


def _home_actions(last_order_ref: str | None) -> tuple[Action, ...]:
    if not last_order_ref:
        return ()
    return (
        Action(
            ref="reorder",
            kind="mutation",
            label="Repetir pedido",
            priority="primary",
            href=f"/api/v1/orders/{last_order_ref}/reorder/",
            method="POST",
            payload_schema={
                "type": "object",
                "properties": {
                    "mode": {"type": "string", "enum": ["replace", "append"]},
                    "idempotency_key": {"type": "string"},
                },
            },
            idempotency="required",
        ),
    )


def _home_hero_copy(omotenashi: OmotenashiProjection) -> HomeHeroCopyProjection:
    return HomeHeroCopyProjection(
        birthday_heading=_copy_entry("BIRTHDAY_HERO_HEADING", omotenashi=omotenashi),
        birthday_sub=_copy_entry("BIRTHDAY_HERO_SUB", omotenashi=omotenashi),
        order_title_prefix=_copy_entry("HOME_HERO_ORDER_TITLE_PREFIX", omotenashi=omotenashi),
        order_title_suffix=_copy_entry("HOME_HERO_ORDER_TITLE_SUFFIX", omotenashi=omotenashi),
        order_subtitle=_copy_entry("HOME_HERO_ORDER_SUBTITLE", omotenashi=omotenashi),
        reorder_title_prefix=_copy_entry("HOME_HERO_REORDER_TITLE_PREFIX", omotenashi=omotenashi),
        reorder_title_suffix=_copy_entry("HOME_HERO_REORDER_TITLE_SUFFIX", omotenashi=omotenashi),
        reorder_subtitle=_copy_entry("HOME_HERO_REORDER_SUBTITLE", omotenashi=omotenashi),
        handmade_title_prefix=_copy_entry("HOME_HERO_HANDMADE_TITLE_PREFIX", omotenashi=omotenashi),
        handmade_title_suffix=_copy_entry("HOME_HERO_HANDMADE_TITLE_SUFFIX", omotenashi=omotenashi),
        handmade_subtitle=_copy_entry("HOME_HERO_HANDMADE_SUBTITLE", omotenashi=omotenashi),
        menu_cta=_copy_entry("HOME_MENU_CTA", omotenashi=omotenashi),
        birthday_cta=_copy_entry("HOME_BIRTHDAY_CTA", omotenashi=omotenashi),
    )


def _pwa_copy(omotenashi: OmotenashiProjection) -> PwaCopyProjection:
    return PwaCopyProjection(
        offline_title=_copy_entry("PWA_OFFLINE_TITLE", omotenashi=omotenashi),
        offline_message=_copy_entry("PWA_OFFLINE_MESSAGE", omotenashi=omotenashi),
        offline_retry_cta=_copy_entry("PWA_OFFLINE_RETRY_CTA", omotenashi=omotenashi),
        install_title=_copy_entry("PWA_INSTALL_TITLE", omotenashi=omotenashi),
        install_message=_copy_entry("PWA_INSTALL_MESSAGE", omotenashi=omotenashi),
        install_cta=_copy_entry("PWA_INSTALL_CTA", omotenashi=omotenashi),
        install_dismiss_cta=_copy_entry("PWA_INSTALL_DISMISS_CTA", omotenashi=omotenashi),
        manual_title=_copy_entry("PWA_MANUAL_TITLE", omotenashi=omotenashi),
        manual_done_cta=_copy_entry("PWA_MANUAL_DONE_CTA", omotenashi=omotenashi),
        update_title=_copy_entry("PWA_UPDATE_TITLE", omotenashi=omotenashi),
        update_cta=_copy_entry("PWA_UPDATE_CTA", omotenashi=omotenashi),
    )


def _home_sections_copy(
    omotenashi: OmotenashiProjection,
    *,
    default_city: str = "",
    rail_heading_key: str = "HOME_AVAILABILITY_HEADING",
) -> HomeSectionsCopyProjection:
    return HomeSectionsCopyProjection(
        availability_heading=_copy_entry(rail_heading_key, omotenashi=omotenashi),
        full_menu_cta=_copy_entry("HOME_FULL_MENU_CTA", omotenashi=omotenashi),
        how_it_works_heading=_copy_entry("HOME_HOW_IT_WORKS_HEADING", omotenashi=omotenashi),
        how_it_works_intro=_copy_entry("HOW_IT_WORKS_INTRO", omotenashi=omotenashi),
        how_it_works_meta_description=_copy_entry("HOW_IT_WORKS_META_DESCRIPTION", omotenashi=omotenashi),
        how_online_heading=_copy_entry("HOME_HOW_ONLINE_HEADING", omotenashi=omotenashi),
        how_store_heading=_copy_entry("HOME_HOW_STORE_HEADING", omotenashi=omotenashi),
        how_step_choose=_copy_entry("HOME_HOW_STEP_CHOOSE", omotenashi=omotenashi),
        how_step_pay=_copy_entry("HOME_HOW_STEP_PAY", omotenashi=omotenashi),
        how_step_fulfill=_copy_entry("HOME_HOW_STEP_FULFILL", omotenashi=omotenashi),
        how_self_service_label=_copy_entry("HOME_HOW_SELF_SERVICE_LABEL", omotenashi=omotenashi),
        how_counter_label=_copy_entry("HOME_HOW_COUNTER_LABEL", omotenashi=omotenashi),
        how_hours_label=_copy_entry("HOME_HOW_HOURS_LABEL", omotenashi=omotenashi),
        how_hours_empty=_copy_entry("HOME_HOW_HOURS_EMPTY", omotenashi=omotenashi),
        how_online_choose_message=_copy_entry("HOW_ONLINE_CHOOSE_MESSAGE", omotenashi=omotenashi),
        how_online_pay_message=_copy_entry("HOW_ONLINE_PAY_MESSAGE", omotenashi=omotenashi),
        how_online_track_message=_copy_entry("HOW_ONLINE_TRACK_MESSAGE", omotenashi=omotenashi),
        how_store_self_service_message=_copy_entry("HOW_STORE_SELF_SERVICE_MESSAGE", omotenashi=omotenashi),
        how_store_counter_message=_copy_entry("HOW_STORE_COUNTER_MESSAGE", omotenashi=omotenashi),
        how_facets=_home_facets(omotenashi, default_city=default_city),
        tomorrow_label=_copy_entry("HOME_TOMORROW_LABEL", omotenashi=omotenashi),
        tomorrow_hook=_copy_entry("TRACKING_TOMORROW_HOOK", omotenashi=omotenashi),
        whatsapp_cta=_copy_entry(
            "HOME_WHATSAPP_CTA_CONCIERGE" if _concierge_answers_whatsapp() else "HOME_WHATSAPP_CTA",
            omotenashi=omotenashi,
        ),
        whatsapp_cta_label=_copy_entry("HOME_WHATSAPP_CTA_LABEL", omotenashi=omotenashi),
        faq_heading=_copy_entry("HOME_FAQ_HEADING", omotenashi=omotenashi),
    )


def _concierge_answers_whatsapp() -> bool:
    """A Concierge responde TODO visitante no WhatsApp da casa?

    A frase da home só promete o que é verdade para quem lê (X1 do plano da Etapa
    II). Por isso não basta a Concierge estar ligada: com coorte fechada
    (``allowed_subjects`` da conexão), quem está fora dela continua atendido como
    antes, e para esse visitante "de pessoa para pessoa" é a verdade.

    A pergunta vai à mesma admissão do runtime: ``service.is_enabled`` (contrato,
    modo ``assist``, chave ligada) e ``service.is_allowed`` para um visitante que
    não está em lista nenhuma, numa conexão ativa do canal WhatsApp. Hoje nenhuma
    configuração admite esse visitante (lista vazia fecha a conexão), então a home
    mantém o texto de sempre; quando abrir a coorte ganhar mecanismo na admissão
    (#3430), esta função passa a valer sem mudar. É estado do deployment, igual
    para todo visitante: a home pública pode ficar em cache sem vazar nada.
    """
    from types import SimpleNamespace

    from shopman.shop.models import ConversationBinding
    from shopman.storefront.concierge import service, transport

    if not service.is_enabled():
        return False
    for connection in transport.configured_connections():
        if connection.channel != "whatsapp":
            continue
        unknown_visitor = SimpleNamespace(
            provider=connection.provider,
            account=connection.account,
            transport_channel=connection.channel,
            subject=_UNLISTED_VISITOR,
            connection_key=connection.key,
            status=ConversationBinding.Status.ACTIVE,
        )
        if service.is_allowed(unknown_visitor):
            return True
    return False


#: Assinante que nenhuma lista contém: quem a home tem diante de si.
_UNLISTED_VISITOR = "home:visitante-fora-de-qualquer-lista"


def _home_facets(
    omotenashi: OmotenashiProjection, *, default_city: str = ""
) -> tuple[HomeFacetProjection, ...]:
    """Topical "how it works" facets, surfaced below the two path cards.

    Entrega/retirada compõe o prefixo do registro com a cidade da loja para não
    prometer no vácuo; encomenda, qualidade e acompanhamento vêm diretos do
    registro. Facetas sem mensagem caem fora (nunca renderiza card vazio).
    """
    from shopman.shop.omotenashi import resolve_copy

    def _msg(key: str) -> str:
        return (resolve_copy(key, moment=omotenashi.moment, audience=omotenashi.audience).message or "").strip()

    delivery_prefix = _msg("HOW_DELIVERY_PREFIX")
    delivery_suffix = _msg("HOW_DELIVERY_SUFFIX")
    if default_city and delivery_prefix:
        delivery = f"{delivery_prefix} {default_city}. {delivery_suffix}".strip()
    else:
        delivery = delivery_suffix or delivery_prefix

    facets = (
        HomeFacetProjection(ref="delivery", message=delivery),
        HomeFacetProjection(ref="preorder", message=_preorder_facet_message(_msg("HOW_PREORDER_MESSAGE"))),
        HomeFacetProjection(ref="quality", message=_msg("HOW_QUALITY_MESSAGE")),
        HomeFacetProjection(ref="tracking", message=_msg("HOW_TRACKING_MESSAGE")),
    )
    return tuple(facet for facet in facets if facet.message)


def _preorder_facet_message(template: str) -> str:
    """Faceta de encomenda com a janela configurada no lugar de ``{window}``.

    O número não mora na copy: vem de ``max_preorder_days``, o mesmo teto do
    calendário do checkout e da recusa no servidor. Canal sem encomenda (ou
    janela zero) não promete encomenda: a faceta cai fora.
    """
    from shopman.storefront.presentation.public_information import preorder_window

    if "{window}" not in template:
        return template
    window = preorder_window(STOREFRONT_CHANNEL_REF)
    if window is None:
        return ""
    return template.replace("{window}", window)


def _auth_copy(omotenashi: OmotenashiProjection) -> AuthCopyProjection:
    return AuthCopyProjection(
        phone_heading=_copy_entry("LOGIN_PHONE_HEADING", omotenashi=omotenashi),
        phone_subtitle=_copy_entry("LOGIN_PHONE_SUBTITLE", omotenashi=omotenashi),
        wa_cart_kept=_copy_entry("LOGIN_WA_CART_KEPT", omotenashi=omotenashi),
        wa_why=_copy_entry("LOGIN_WA_WHY", omotenashi=omotenashi),
        wa_steps=_copy_entry("LOGIN_WA_STEPS", omotenashi=omotenashi),
        wa_waiting=_copy_entry("LOGIN_WA_WAITING", omotenashi=omotenashi),
        wa_steps_phone=_copy_entry("LOGIN_WA_STEPS_PHONE", omotenashi=omotenashi),
        wa_waiting_phone=_copy_entry("LOGIN_WA_WAITING_PHONE", omotenashi=omotenashi),
        wa_manual_title=_copy_entry("LOGIN_WA_MANUAL_TITLE", omotenashi=omotenashi),
        wa_manual_intro=_copy_entry("LOGIN_WA_MANUAL_INTRO", omotenashi=omotenashi),
        phone_cta_wa=_copy_entry("LOGIN_PHONE_CTA_WA", omotenashi=omotenashi),
        phone_cta_sms=_copy_entry("LOGIN_PHONE_CTA_SMS", omotenashi=omotenashi),
        change_phone_cta=_copy_entry("LOGIN_CHANGE_PHONE_CTA", omotenashi=omotenashi),
        trusted_device_message=_copy_entry("LOGIN_TRUSTED_DEVICE_MESSAGE", omotenashi=omotenashi),
        trusted_device_cta=_copy_entry("LOGIN_TRUSTED_DEVICE_CTA", omotenashi=omotenashi),
        trusted_other_phone=_copy_entry("LOGIN_TRUSTED_OTHER_PHONE", omotenashi=omotenashi),
        terms_note=_copy_entry("LOGIN_TERMS_NOTE", omotenashi=omotenashi),
        code_heading=_copy_entry("LOGIN_CODE_HEADING", omotenashi=omotenashi),
        code_help=_copy_entry("LOGIN_CODE_HELP", omotenashi=omotenashi),
        name_heading=_copy_entry("LOGIN_NAME_HEADING", omotenashi=omotenashi),
        name_subtitle=_copy_entry("LOGIN_NAME_SUBTITLE", omotenashi=omotenashi),
        name_cta=_copy_entry("LOGIN_NAME_CTA", omotenashi=omotenashi),
        auth_confirmed=_copy_entry("LOGIN_AUTH_CONFIRMED", omotenashi=omotenashi),
        device_trust_prompt=_device_trust_entry("DEVICE_TRUST_PROMPT", omotenashi=omotenashi),
        device_trust_cta=_device_trust_entry("DEVICE_TRUST_CTA", omotenashi=omotenashi),
        device_trust_skip_cta=_copy_entry("DEVICE_TRUST_SKIP_CTA", omotenashi=omotenashi),
        device_trust_redirecting=_copy_entry("DEVICE_TRUST_REDIRECTING", omotenashi=omotenashi),
        device_trust_saved=_device_trust_entry("DEVICE_TRUST_SAVED", omotenashi=omotenashi),
    )


def _copy_entry(key: str, *, omotenashi: OmotenashiProjection) -> CopyEntryProjection:
    from shopman.shop.omotenashi import resolve_copy

    entry = resolve_copy(key, moment=omotenashi.moment, audience=omotenashi.audience)
    return CopyEntryProjection(title=entry.title, message=entry.message)


def _device_trust_entry(key: str, *, omotenashi: OmotenashiProjection) -> CopyEntryProjection:
    """Copy da confiança do aparelho com ``{period}`` trocado pelo prazo real do doorman."""
    from shopman.shop.projections.storefront_context import device_trust_period

    entry = _copy_entry(key, omotenashi=omotenashi)
    period = device_trust_period()
    return CopyEntryProjection(
        title=entry.title.replace("{period}", period),
        message=entry.message.replace("{period}", period),
    )


def _marketing_prompt_pending(request: HttpRequest) -> bool:
    """Se a loja deve oferecer o sheet de novidades a quem está vendo a home.

    Falha fechado: sem cliente resolvido, ou se a leitura quebra, não pergunta.
    Perguntar a quem já respondeu é pior do que deixar de perguntar numa visita;
    e a home não pode cair por causa de um convite. O `warning` diz a razão.
    """
    if getattr(request, "customer", None) is None:
        return False
    try:
        from shopman.shop.projections.customer_context import marketing_prompt_pending
        from shopman.storefront.identity import get_authenticated_customer

        customer = get_authenticated_customer(request)
        if customer is None:
            return False
        return marketing_prompt_pending(customer)
    except Exception:
        logger.warning(
            "home.marketing_prompt_pending_unavailable: cliente ou consentimento ilegível; "
            "o sheet de novidades não sobe nesta visita",
            exc_info=True,
        )
        return False


def _reorder_context(request: HttpRequest) -> tuple[str | None, tuple[LastOrderItemProjection, ...]]:
    customer_info = getattr(request, "customer", None)
    if customer_info is None:
        return None, ()
    try:
        from shopman.storefront.services import orders as order_service

        # Com pedido em andamento, a recompra some (dono, 01/12): a barra dourada já
        # mostra o pedido, e "repetir" ao lado dele confunde.
        if _has_active_order(request, order_service):
            return None, ()
        ref, items = order_service.last_reorder_context(
            customer_uuid=customer_info.subject_id,
            min_days=0,
        )
        projections = tuple(
            LastOrderItemProjection(
                sku=str(item.get("sku", "")),
                name=str(item.get("name", "")),
                qty=int(item.get("qty", 1) or 1),
            )
            for item in items
            if item.get("sku")
        )
        return ref, projections
    except Exception:
        # A home some com o "pedir de novo" do último pedido.
        logger.warning("home.reorder_context_failed", exc_info=True)
        return None, ()


def _has_active_order(request: HttpRequest, order_service) -> bool:
    from shopman.storefront.identity import get_authenticated_customer

    customer = get_authenticated_customer(request)
    if customer is None:
        return False
    return order_service.active_order_count_for_customer(customer_ref=customer.ref, phone=customer.phone) > 0


def _empty_shop() -> ShopProjection:
    return ShopProjection(
        brand_name="",
        short_name="",
        tagline="",
        description="",
        description_html="",
        logo_name="",
        logo_url="",
        color_mode="auto",
        theme_color="",
        background_color="",
        design_tokens={},
        whatsapp_url="",
        phone="",
        phone_display="",
        phone_url="",
        email="",
        document_display="",
        full_address="",
        maps_url="",
        default_city="",
        copyright="",
        social_links=(),
    )
