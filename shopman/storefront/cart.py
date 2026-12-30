from __future__ import annotations

import logging
from decimal import Decimal

from django.db import transaction
from django.http import HttpRequest
from shopman.orderman.exceptions import SessionError
from shopman.orderman.models import Session
from shopman.utils.monetary import format_money

from shopman.shop.protocols import ReserveRefusal
from shopman.shop.services import cart as cart_mutations
from shopman.storefront.constants import STOREFRONT_CHANNEL_REF as CHANNEL_REF

logger = logging.getLogger(__name__)


class CartLineNotesRefused(Exception):
    """A sacola não aceita mais a observação (encerrada ou anonimizada)."""


class CartItemRefused(Exception):
    """A loja recusa o item a este visitante: o produto é de um grupo que ele não integra.

    ``error_code`` é do vocabulário fechado ``ReserveRefusal`` (``GROUP_EXCLUSIVE``);
    ``detail`` é a frase ao cliente. Nada da sacola muda.
    """

    def __init__(self, *, skus, error_code: ReserveRefusal, detail: str):
        super().__init__(detail)
        self.skus = sorted(skus)
        self.error_code = error_code
        self.detail = detail


def refuse_group_exclusive(request: HttpRequest, skus) -> None:
    """Levanta ``CartItemRefused`` se algum dos ``skus`` é de grupo que o visitante não integra.

    A decisão é a do cardápio (``storefront.services.catalog.group_exclusive_skus``):
    o que o cardápio e a página do produto escondem não entra na sacola nem fecha
    pedido. Custo fixo por chamada, qualquer que seja o número de itens.
    """
    from shopman.storefront.identity import get_authenticated_customer
    from shopman.storefront.services.catalog import group_exclusive_skus

    refused = group_exclusive_skus(skus, request=request)
    if not refused:
        return
    detail = "Este item é exclusivo de um grupo de clientes." if len(refused) == 1 else (
        "Alguns itens da sacola são exclusivos de um grupo de clientes. Tire-os para continuar."
    )
    if get_authenticated_customer(request) is None:
        detail += " Se você faz parte do grupo, entre na sua conta."
    raise CartItemRefused(skus=refused, error_code=ReserveRefusal.GROUP_EXCLUSIVE, detail=detail)


class CartService:
    """Adapter between the Django visitor session and the Orderman cart session.

    Holds the session-key↔Orderman wiring (create, add, update, remove, coupon,
    clear) plus cheap summaries. Cart *data resolution* — availability,
    planned holds, discount transparency, totals — lives in the orchestrator
    read-side ``shop.projections.cart``; ``get_cart`` is the legacy-dict view
    over that projection, kept for the REST serializer / checkout / catalog
    until they consume the projection directly (WP6/D).
    """

    @staticmethod
    def _empty_cart(*, include_items: bool = True) -> dict:
        return {
            "items": [] if include_items else [],
            "subtotal_q": 0,
            "subtotal_display": "R$ 0,00",
            "count": 0,
            "discount_lines": [],
        }

    @staticmethod
    def summary_from_session(session: Session, *, include_items: bool = False) -> dict:
        """Return the lightweight cart summary from an already-loaded session."""
        items = [dict(item) for item in (session.items or [])]
        subtotal_q = sum(item.get("line_total_q", 0) for item in items)
        count = sum(int(Decimal(str(item.get("qty", 0)))) for item in items)
        return {
            "items": items if include_items else [],
            "subtotal_q": subtotal_q,
            "subtotal_display": f"R$ {format_money(subtotal_q)}",
            "count": count,
            "discount_lines": [],
        }

    @staticmethod
    def _get_session_key(request: HttpRequest) -> str | None:
        return request.session.get("cart_session_key")

    @staticmethod
    def _customer_link(request: HttpRequest):
        """Return the authenticated customer used for a canonical session link.

        Used to persist the customer's identity onto the cart session so a
        promotion/coupon gated by customer tier/segment discounts on every
        reprice — the discount modifier resolves the tier/segment from the
        session, not from the request.
        """
        from shopman.storefront.identity import get_authenticated_customer

        try:
            customer = get_authenticated_customer(request)
        except Exception:
            # Best-effort pricing context — a resolution failure must never break
            # the cart mutation itself. Degrade to "not linked": o cliente vê o
            # preço de quem não entrou.
            logger.warning("cart.customer_link_failed", exc_info=True)
            return None
        if customer is None:
            return None
        return customer

    @staticmethod
    def _link_customer(request: HttpRequest, session_key: str, customer=None) -> bool:
        """Idempotently persist the authenticated customer (ref + group) onto the
        cart session. Returns ``True`` when the session was actually updated.

        No-op for an anonymous viewer or when the session already carries the same
        identity, so it's cheap to call on every cart write. ``customer`` vem pronto
        no login, quando o ``request.customer`` do middleware ainda é o anônimo.
        """
        if customer is None:
            customer = CartService._customer_link(request)
        if customer is None:
            return False
        from shopman.shop.services import account as account_service
        from shopman.shop.services import sessions as session_service

        try:
            return session_service.assign_customer(
                session_key=session_key,
                channel_ref=CHANNEL_REF,
                customer_uuid=customer.uuid,
            )
        except (account_service.AccountUnavailable, SessionError):  # silêncio-deliberado: a exclusão da conta venceu a corrida
            # Best effort: deletion won the canonical Customer fence while the
            # request was waiting.  Pricing continues anonymously and no stale
            # identity is restored to the cart.
            return False

    @staticmethod
    def ensure_customer_pricing(request: HttpRequest, customer) -> bool:
        """A cliente que entra com a sacola cheia lê o preço DELA (#3235).

        A identidade de preço (ref e grupo) só ia para a sessão nas escritas da
        sacola (``_link_customer``). Quem montava a sacola anônima e entrava pelo
        código chegava ao Finalizar com o total do anônimo: o desconto de
        aniversário ou de grupo valia no servidor e não aparecia, até a próxima
        mudança na sacola. Roda no login (``reprice_cart_on_login``), que é
        comando: a sessão que ainda não tem esta cliente ganha a identidade e é
        reprecificada. Nunca numa leitura: GET não grava.

        Barato quando não há o que fazer: sem sacola, ou sessão que já tem a mesma
        cliente, sai antes de qualquer trava. Devolve ``True`` quando reprecificou.
        """
        session_key = CartService._get_session_key(request)
        if not session_key or customer is None:
            return False
        try:
            session = (
                Session.objects.filter(session_key=session_key, channel_ref=CHANNEL_REF, state="open")
                .only("data")
                .first()
            )
            if session is None:
                return False
            if ((session.data or {}).get("customer") or {}).get("ref") == customer.ref:
                return False
            if not CartService._link_customer(request, session_key, customer=customer):
                return False
            cart_mutations.reprice(session_key=session_key, channel_ref=CHANNEL_REF)
            return True
        except Exception:
            # Leitura nunca quebra por isto: o preço segue o anterior até a próxima
            # escrita, que liga a identidade de qualquer jeito.
            logger.warning("cart.ensure_customer_pricing_failed", exc_info=True)
            return False

    @staticmethod
    def release_customer_pricing(request: HttpRequest) -> bool:
        """Quem sai deixa a sacola, não o preço dela (OC-09).

        O avesso de ``ensure_customer_pricing``: roda no logout, que é comando. A
        sacola preservada perde a identidade de preço de quem saiu e é reprecificada
        pelo mesmo ``reprice`` do login, então o próximo a usar o navegador lê o
        preço público. Sem sacola, ou sacola já anônima, sai sem escrever nada.
        Devolve ``True`` quando reprecificou.
        """
        session_key = CartService._get_session_key(request)
        if not session_key:
            return False
        from shopman.shop.services import sessions as session_service

        try:
            if not session_service.release_customer(session_key=session_key, channel_ref=CHANNEL_REF):
                return False
            cart_mutations.reprice(session_key=session_key, channel_ref=CHANNEL_REF)
            return True
        except Exception:
            # O sair nunca falha por isto, e o log grita: a sessão de quem saiu já
            # acabou; o que sobra é o preço dela na sacola até o próximo login.
            logger.error("cart.release_customer_pricing_failed", exc_info=True)
            return False

    @staticmethod
    def _mark_experience(
        request: HttpRequest,
        session_key: str | None,
        *,
        session: Session | None = None,
        customer_ref: str | None = None,
    ) -> None:
        """A sacola guarda de qual versão da loja veio (OC-22); o pedido herda no commit.

        Roda em toda escrita da sacola e no login com a sacola aberta, que são
        comandos; nunca numa leitura (``test_read_side_never_writes``). Quem decide
        a versão é ``shop.services.experience``; aqui só se grava o que ele resolveu.
        ``session`` é a sacola que a escrita acabou de devolver: com a marca igual,
        nenhuma consulta a mais (sem experimento ligado, o caso de todo dia).
        """
        if not session_key:
            return
        from shopman.shop.services import experience as experience_service
        from shopman.shop.services import sessions as session_service
        from shopman.storefront.presentation.home import STOREFRONT_SURFACE

        try:
            mark = experience_service.order_mark(request, STOREFRONT_SURFACE, customer_ref=customer_ref)
            if session is not None and (session.data or {}).get("experience") == (mark or None):
                return
            session_service.assign_experience(session_key=session_key, channel_ref=CHANNEL_REF, mark=mark)
        except Exception:  # silêncio-deliberado: a marcação do experimento nunca impede a sacola; sem ela, o pedido conta como sem experimento
            logger.warning("cart.mark_experience_failed", exc_info=True)

    @staticmethod
    def _get_or_create_session(request: HttpRequest) -> tuple[Session, str]:
        """Return (cart_session, session_key). Creates if needed."""
        cart_session, session_key = cart_mutations.get_or_create_session(
            session_key=request.session.get("cart_session_key"),
            channel_ref=CHANNEL_REF,
            origin_channel=request.session.get("origin_channel", "web"),
        )
        request.session["cart_session_key"] = session_key
        return cart_session, session_key

    @staticmethod
    def add_item(
        request: HttpRequest,
        sku: str,
        qty: int,
        unit_price_q: int,
        *,
        name: str = "",
        options: list[dict] | None = None,
        product=None,
        chosen_date=None,
    ) -> Session:
        """Add item to cart. Merges with existing line if same SKU and same options.

        ``chosen_date`` é o dia do "Para quando?" do cardápio (OC-33 B1); o
        serviço da sacola o grava e reserva nele (``shop.services.cart``).

        ``options`` é a escolha do cliente no produto (``[{group, ref}]``);
        escolha que não fecha com o cadastro levanta ``OptionSelectionError``.

        Delegates reservation and session mutation to the shop cart mutation
        facade. On shortage, raises CartUnavailableError with substitutes
        populated so the caller can render a "no stock" UI.

        For merges (existing line), checks availability for the *additional* qty only
        and adopts an additional hold tagged with the same session_key.
        """
        # Produto de coleção exclusiva de grupo: quem não é do grupo não põe na
        # sacola, nem pelo link direto. Recusa antes de tocar sessão ou estoque.
        refuse_group_exclusive(request, [sku])
        # Link the customer to an EXISTING cart before the add reprices, so a
        # segment/tier-gated promo already discounts this line. For a brand-new
        # cart (no key yet) the session doesn't exist to write to; we link right
        # after and reprice once below.
        existing_key = CartService._get_session_key(request)
        if existing_key:
            CartService._link_customer(request, existing_key)

        session, session_key = cart_mutations.add_item(
            session_key=existing_key,
            channel_ref=CHANNEL_REF,
            origin_channel=request.session.get("origin_channel", "web"),
            sku=sku,
            qty=qty,
            unit_price_q=unit_price_q,
            name=name,
            options=options,
            product=product,
            chosen_date=chosen_date,
        )
        request.session["cart_session_key"] = session_key
        if not existing_key and CartService._link_customer(request, session_key):
            session = (
                cart_mutations.reprice(session_key=session_key, channel_ref=CHANNEL_REF)
                or session
            )
        CartService._mark_experience(request, session_key, session=session)
        return session

    @staticmethod
    def set_item_qty(request: HttpRequest, *, sku: str, qty: int, chosen_date=None) -> Session | None:
        """Ficam ``qty`` do produto sem escolhas, que a sacola já tem (0 tira). Pôr item novo é ``add_item``."""
        session_key = CartService._get_session_key(request)
        if not session_key:
            raise ValueError("No active cart")

        CartService._link_customer(request, session_key)
        session, _key = cart_mutations.set_item_qty(
            session_key=session_key,
            channel_ref=CHANNEL_REF,
            origin_channel=request.session.get("origin_channel", "web"),
            sku=sku,
            qty=qty,
            chosen_date=chosen_date,
        )
        CartService._mark_experience(request, session_key, session=session)
        return session

    @staticmethod
    def update_qty(
        request: HttpRequest,
        line_id: str,
        qty: int,
        *,
        sku: str | None = None,
        whole_product: bool = False,
        chosen_date=None,
    ) -> Session:
        """Update quantity of a cart item.

        Reconciles holds to the new absolute quantity through the shop cart
        mutation facade. On shortage, raises `CartUnavailableError` and does
        not mutate the cart.
        """
        session_key = CartService._get_session_key(request)
        if not session_key:
            raise ValueError("No active cart")

        CartService._link_customer(request, session_key)
        session = cart_mutations.update_qty(
            session_key=session_key,
            channel_ref=CHANNEL_REF,
            line_id=line_id,
            qty=qty,
            sku=sku,
            whole_product=whole_product,
            chosen_date=chosen_date,
        )
        CartService._mark_experience(request, session_key, session=session)
        return session

    @staticmethod
    def remove_item(
        request: HttpRequest,
        line_id: str,
        *,
        sku: str | None = None,
        whole_product: bool = False,
    ) -> Session:
        """Remove item from cart.

        Reconciles holds to qty=0 through the shop cart mutation facade, so the
        removed line doesn't bleed reservations until the next commit.
        """
        session_key = CartService._get_session_key(request)
        if not session_key:
            raise ValueError("No active cart")

        CartService._link_customer(request, session_key)
        session = cart_mutations.remove_item(
            session_key=session_key,
            channel_ref=CHANNEL_REF,
            line_id=line_id,
            sku=sku,
            whole_product=whole_product,
        )
        CartService._mark_experience(request, session_key, session=session)
        return session

    @staticmethod
    def set_line_notes(request: HttpRequest, *, line_id: str, notes: str) -> Session | None:
        """Grava a observação da linha ``line_id``; ``None`` se a sacola não a tem.

        Sacola encerrada ou anonimizada recusa com ``CartLineNotesRefused``.
        """
        session_key = CartService._get_session_key(request)
        if not session_key:
            return None
        try:
            return cart_mutations.set_line_notes(
                session_key=session_key,
                channel_ref=CHANNEL_REF,
                line_id=line_id,
                notes=notes,
            )
        except SessionError as exc:
            raise CartLineNotesRefused(str(getattr(exc, "message", "") or "")) from exc

    @staticmethod
    def _get_line(session_key: str, line_id: str) -> dict | None:
        """Return the session line dict matching `line_id`, or None."""
        session = cart_mutations.get_open_session(session_key=session_key, channel_ref=CHANNEL_REF)
        if session is None:
            return None
        for item in session.items:
            if item.get("line_id") == line_id:
                return item
        return None

    @staticmethod
    @transaction.atomic
    def clear_items(request: HttpRequest) -> None:
        """Explicit replacement retains the authorized Session and its context."""
        key = request.session.get("cart_session_key")
        if not key:
            return
        session = cart_mutations.lock_cart_session(session_key=key, channel_ref=CHANNEL_REF)
        if session is None or session.state != "open":
            return
        for line in list(session.items):
            cart_mutations.remove_item(session_key=key, channel_ref=CHANNEL_REF, line_id=line["line_id"], sku=line["sku"])

    @staticmethod
    def has_items(request: HttpRequest) -> bool:
        """Return whether the visitor has an open cart with positive-qty lines."""
        session_key = CartService._get_session_key(request)
        if not session_key:
            return False

        if not CartService.session_has_items(session_key):
            if cart_mutations.get_open_session(
                session_key=session_key, channel_ref=CHANNEL_REF
            ) is None:
                request.session.pop("cart_session_key", None)
            return False
        return True

    @staticmethod
    def session_has_items(session_key: str) -> bool:
        """Uma REF de sacola tem linhas com quantidade? Sem tocar na sessão HTTP.

        Existe para quem só tem a ref na mão e nenhuma sessão do dono: a adoção da
        sacola que viaja no access link precisa saber se vale a troca, e a ref que
        ela avalia não é a da sessão que está pedindo.
        """
        if not session_key:
            return False
        session = cart_mutations.get_open_session(session_key=session_key, channel_ref=CHANNEL_REF)
        if session is None:
            return False
        for item in session.items:
            try:
                if Decimal(str(item.get("qty", 0))) > 0:
                    return True
            except (AttributeError, TypeError, ArithmeticError):  # silêncio-deliberado: linha ilegível na sacola não conta como item
                continue
        return False

    @staticmethod
    def get_cart_summary(request: HttpRequest, *, include_items: bool = False) -> dict:
        """Return a cheap cart summary without stock/catalog enrichment.

        Used by global context and badge endpoints. Availability, planned holds,
        images, discounts transparency and upsells belong to the cart projection
        and should not be paid by every page render.
        """
        session_key = CartService._get_session_key(request)
        if not session_key:
            return CartService._empty_cart(include_items=include_items)

        session = cart_mutations.get_open_session(
            session_key=session_key,
            channel_ref=CHANNEL_REF,
        )
        if session is None:
            request.session.pop("cart_session_key", None)
            return CartService._empty_cart(include_items=include_items)

        return CartService.summary_from_session(session, include_items=include_items)

    @staticmethod
    def apply_coupon(request: HttpRequest, code: str) -> dict:
        """Aplicar cupom: resolver quem está pedindo e traduzir a recusa.

        As cinco portas moram em ``shop.services.cart.validate_and_apply_coupon``
        (ADR-019) — aqui fica só o que é da superfície: achar a sessão, resolver o
        cliente autenticado do request, e devolver o código de erro que a view
        transforma em mensagem.
        """
        from shopman.shop.services import cart as cart_service
        from shopman.storefront.identity import get_authenticated_customer

        session_key = CartService._get_session_key(request)
        if not session_key:
            return {"ok": False, "error": "no_cart"}

        try:
            _session, promotion_name = cart_service.validate_and_apply_coupon(
                session_key=session_key,
                channel_ref=CHANNEL_REF,
                code=code,
                customer=get_authenticated_customer(request),
            )
        except cart_service.CouponNotBetter as exc:  # silêncio-deliberado: a recusa volta ao cliente com o código e o desconto vigente
            return {
                "ok": False,
                "error": exc.code,
                "coupon_code": exc.coupon_code,
                "standing_label": exc.standing_label,
                "standing_q": exc.standing_q,
            }
        except cart_service.CouponRejected as exc:  # silêncio-deliberado: a recusa volta ao cliente com o código
            return {"ok": False, "error": exc.code}

        return {
            "ok": True,
            "code": (code or "").strip().upper(),
            "promotion": promotion_name,
            "replaced": getattr(_session, "coupon_replaced", None),
        }

    @staticmethod
    def remove_coupon(request: HttpRequest) -> dict:
        """Remove coupon from cart session."""
        session_key = CartService._get_session_key(request)
        if not session_key:
            return {"ok": False, "error": "no_cart"}

        session = cart_mutations.remove_coupon_code(
            session_key=session_key,
            channel_ref=CHANNEL_REF,
        )
        if session is None:
            return {"ok": False, "error": "no_cart"}

        return {"ok": True}

    @staticmethod
    def clear(request: HttpRequest) -> None:
        """Abandon the current session."""
        session_key = CartService._get_session_key(request)
        if not session_key:
            return

        cart_mutations.clear_session(session_key=session_key, channel_ref=CHANNEL_REF)
        request.session.pop("cart_session_key", None)


def reprice_cart_on_login(sender, request=None, user=None, **kwargs) -> None:
    """``user_logged_in``: quem entra com a sacola cheia passa a ver o preço dela (#3235).

    Toda porta de cliente (código, link, WhatsApp, chave de acesso, dispositivo
    reconhecido) termina no ``login()``, que é comando. O ``request.customer`` do
    middleware ainda é o do anônimo neste ponto: a cliente vem do ``user`` que acabou
    de entrar. Equipe, ou sessão sem sacola, sai sem consulta nenhuma.
    """
    if request is None or user is None or getattr(user, "is_staff", False):
        return
    session = getattr(request, "session", None)
    if session is None or not session.get("cart_session_key"):
        return
    from django.core.exceptions import ObjectDoesNotExist

    from shopman.shop.services import auth as auth_service

    try:
        customer_id = user.doorman_customer_user.customer_id
    except ObjectDoesNotExist:  # silêncio-deliberado: usuário sem cliente (equipe) não tem preço de cliente
        return
    customer = auth_service.customer_by_uuid(customer_id)
    CartService.ensure_customer_pricing(request, customer)
    # A sacola montada anônima passa a dizer a versão que a cliente vê dali em
    # diante (OC-22): sem isto, quem entra e finaliza sem mexer na sacola levaria
    # ao pedido a versão do anônimo.
    CartService._mark_experience(
        request,
        session.get("cart_session_key"),
        customer_ref=(getattr(customer, "ref", "") or "").strip() or None,
    )


def remark_experience(request: HttpRequest) -> None:
    """A sacola aberta passa a dizer a versão que a pessoa vê a partir de agora.

    Chamado por "Ver a versão de sempre" e pela volta (DEV-2026-096), que são
    comandos: sem isto, quem troca de versão e finaliza sem mexer na sacola levaria
    ao pedido a versão de antes. Sem sacola, nada.
    """
    session = getattr(request, "session", None)
    if session is None:
        return
    CartService._mark_experience(request, session.get("cart_session_key"))
