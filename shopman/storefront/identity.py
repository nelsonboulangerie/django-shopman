"""Customer identity resolution for the storefront API surface.

Headless: the customer-facing pages live in the Nuxt store; the Django
storefront is the API the BFF consumes. This helper resolves the authenticated
customer from the request (``request.customer`` is set by the doorman auth
middleware) for the API views.
"""

from __future__ import annotations

from shopman.shop.services import auth as auth_service


def get_authenticated_customer(request):
    """Return the Customer model for an authenticated request, or None.

    Reads ``request.customer`` (set by AuthCustomerMiddleware) and resolves the
    full Customer model via the auth service.
    """
    cache_attr = "_shopman_authenticated_customer"
    # Read the per-request cache from the instance dictionary. Besides making
    # ownership explicit, this avoids treating dynamic proxy attributes (for
    # example MagicMock in callers/tests) as a populated cache entry.
    request_state = vars(request)
    if cache_attr in request_state:
        return request_state[cache_attr]

    customer_info = getattr(request, "customer", None)
    if customer_info is None:
        setattr(request, cache_attr, None)
        return None
    customer = auth_service.customer_by_uuid(customer_info.subject_id)
    setattr(request, cache_attr, customer)
    return customer


def customer_pricing_hints(request, customer=None) -> tuple[str, str]:
    """Return ``(price_tier, customer_segment)`` for the authenticated viewer.

    Feeds the pricing context so a promotion gated by ``customer_segments``
    (price tier or RFM segment) shows on the menu/PDP for an eligible member —
    the same two axes ``DiscountModifier._matches`` checks in the cart. Returns
    ``("", "")`` for an anonymous viewer or on any lookup failure (open to all).

    ``customer``: quem já provou quem é fora do site (a conversa), quando não há ``request``.
    """
    import logging

    from django.core.exceptions import ObjectDoesNotExist

    logger = logging.getLogger(__name__)
    if request is None and customer is None:
        return "", ""
    try:
        customer = customer or get_authenticated_customer(request)
        if customer is None:
            return "", ""
        tier = customer.primary_price_tier.ref if getattr(customer, "primary_price_tier_id", None) else ""
        try:
            segment = customer.insight.rfm_segment or ""
        except ObjectDoesNotExist:
            segment = ""  # insight (OneToOne) not computed yet — match by tier only
        return tier, segment
    except Exception:
        logger.warning("customer_pricing_hints failed", exc_info=True)
        return "", ""


# ── Quanto sabemos de quem está do outro lado ────────────────────────
#
# Uma pergunta só, e ela decide tudo o que as telas mostram: **este aparelho é conhecido?**
#
# ⚠️ Não é a `audience` do `AccessLink`. A troca aplica a audiência só para decidir se o
# link abre sessão NESTA porta (`access.STORE_ENTRY_AUDIENCES`, OC-09); todas as
# audiências da loja abrem a mesma sessão, então ela não diz quanto sabemos da pessoa.

#: O cookie de confiança deste navegador já provou identidade por OTP algum dia
#: (`DeviceTrustService`). Sabemos que é a pessoa: nada é reduzido.
IDENTITY_DEVICE = "device"
#: Veio de um link que mandamos a um número conhecido. Sabemos o NÚMERO, não as MÃOS —
#: mensagem se encaminha. Compra à vontade; dado pessoal aparece reduzido.
IDENTITY_NUMBER = "number"
IDENTITY_SESSION_KEY = "identity_strength"


def identity_strength(request) -> str:
    """A força da identidade desta sessão. Ausente ⇒ ``device``.

    O padrão é o FORTE de propósito: quem entrou pelo login normal (OTP) ou já era confiado
    não passa por aqui, e tratar "sem marca" como fraco esconderia dado de quem provou
    identidade — quebrando a loja para consertar nada.
    """
    session = getattr(request, "session", None)
    if session is None:
        return IDENTITY_DEVICE
    return session.get(IDENTITY_SESSION_KEY) or IDENTITY_DEVICE


def knows_only_the_number(request) -> bool:
    """Atalho de leitura: esta sessão conhece o número, mas não provou as mãos."""
    return identity_strength(request) == IDENTITY_NUMBER


def checkout_draft_context(request, session_key: str | None) -> str:
    """Opaque draft binding; never an authorization credential.

    Same-person renewal retains context, while identity or strength changes do
    not restore personal data from another browser context.
    """
    from django.utils.crypto import salted_hmac
    if not session_key:
        return ""
    principal = str(getattr(getattr(request, "customer", None), "subject_id", "") or "")
    owner = f"customer:{principal}" if principal else f"browser:{request.session.session_key}"
    strength = request.session.get(IDENTITY_SESSION_KEY, "")
    return salted_hmac("storefront.checkout-draft.v2", f"{owner}:{strength}:{session_key}").hexdigest()
