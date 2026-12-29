from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import timedelta
from decimal import Decimal

from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.authentication import SessionAuthentication
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView
from shopman.utils.phone import normalize_phone

from shopman.shop.services import checkout as checkout_service
from shopman.shop.services import sessions as session_service
from shopman.storefront.api import clean_name
from shopman.storefront.cart import CHANNEL_REF
from shopman.storefront.identity import knows_only_the_number
from shopman.storefront.presentation.legal import order_legal_snapshot
from shopman.storefront.services import orders as order_service

from .serializers import (
    CheckoutResponseSerializer,
    CheckoutSerializer,
    DetailSerializer,
)

logger = logging.getLogger(__name__)


CHECKOUT_RATE_LIMIT_RETRY_SECONDS = 60


def _cart_data(request):
    """Resolve the cart DATA projection for the current visitor (checkout commit).

    Reads the orchestrator read-side (``shop.projections.cart.CartProjection``).
    """
    from shopman.shop.projections.cart import build_cart

    return build_cart(request.session.get("cart_session_key"), CHANNEL_REF)


# Chaves de IDENTIDADE do cliente que o commit precisa preservar:
# - ``ref``: elegibilidade de promoção por pessoa (aniversário, segmento RFM);
# - ``price_tier``: a faixa que decide o preço (staff, atacado).
#
# As duas já estavam na sessão (a loja as grava a cada mexida na sacola, em
# ``storefront/cart.py:_customer_link``) e o ``set_data`` de ``customer`` no
# commit substituía o bloco inteiro, derrubando ambas. Era isso que fazia a
# projeção e o commit discordarem: a tela mostrava o desconto e o envio cobrava
# cheio, com a guarda de preço recusando o pedido.
#
# O guarda do benefício de retirada NÃO mora aqui — mora na promoção do grupo
# (``Promotion.fulfillment_types = ["pickup"]``), que é onde a política pertence
# e onde o dono pode mexer sem código.
#
# Nome e telefone não entram: o cliente os reescreve no formulário a cada envio,
# então vêm do payload.
_CUSTOMER_IDENTITY_KEYS = ("ref", "price_tier")


def _session_customer_identity(session_key: str) -> dict:
    """Devolve a identidade do cliente já gravada na sessão, para o commit não apagá-la.

    Ver o comentário no ``checkout_data`` do ``CheckoutView``: o ``set_data`` de
    ``customer`` substitui o bloco inteiro, então quem envia precisa recarregar o
    que já estava lá.
    """
    from shopman.shop.services.cart import get_open_session

    session = get_open_session(session_key=session_key, channel_ref=CHANNEL_REF)
    if session is None:
        return {}
    existing = (session.data or {}).get("customer") or {}
    return {k: existing[k] for k in _CUSTOMER_IDENTITY_KEYS if existing.get(k)}


#: O que o formulário só manda quando tem: chave → valor vazio.
_OPTIONAL_CHECKOUT_FIELDS: dict = {
    "order_notes": "",
    "saved_address_id": None,
    "delivery_address": "",
    "delivery_address_structured": {},
    "delivery_time_slot": "",
    "is_gift": False,
    "recipient": None,
    "gift_message": "",
    "gift_hide_values": False,
}


def _leftovers_of_refused_attempt(session_key: str, checkout_data: dict) -> dict:
    """O que um envio recusado deixou na sacola e este não traz, com o valor vazio.

    A recusa (total mudou, estoque acabou) acontece depois de a sacola gravar o que o
    formulário mandou. Sem isto, o presente ou a observação que a pessoa tirou antes
    de tentar de novo entrava no pedido sem aparecer na revisão, e a entrega nova sem
    CEP herdava a rua, as coordenadas e a taxa da anterior.

    ``delivery_date`` fica de fora: o dia é da sacola, que reserva o estoque nele.
    """
    from shopman.shop.services.cart import get_open_session

    session = get_open_session(session_key=session_key, channel_ref=CHANNEL_REF)
    stored = (session.data or {}) if session is not None else {}
    return {
        key: empty
        for key, empty in _OPTIONAL_CHECKOUT_FIELDS.items()
        if stored.get(key) and key not in checkout_data
    }


#: O código da recusa de estoque no envio do pedido (``shop.services.stock``).
STOCK_REFUSAL_CODE = "insufficient_supply"

# Recusas do envio que falam da SACOLA, não do formulário (#3267). O Core recusa
# com a frase dele ("Sessão foi abandonada", "Sessão não encontrada: web:…") ou
# pede para conferir itens de uma sacola que já virou pedido em outra aba
# (``revision_changed``). Quem decide a frase ao cliente é o estado atual da
# sacola (``checkout_service.refused_cart``), não o código: o mesmo
# ``revision_changed`` é "sua sacola mudou" numa sacola viva e "este pedido já foi
# enviado" numa sacola selada. Pelo código, sem importar o Orderman.
_BAG_REFUSAL_CODES = frozenset(
    {"revision_changed", "already_committed", "already_abandoned", "abandoned", "not_found", "empty_session"}
)
#: O selo do Core ainda corre com esta mesma chave (o recibo da loja expirou antes).
_CORE_SEAL_IN_PROGRESS = "in_progress"

#: Recusas em que a sacola do navegador não volta a servir (#3286). A exclusão da
#: conta anonimiza a sessão; manter a chave apontando para ela faria a próxima
#: linha da sacola bater na mesma sessão anonimizada. Sem a chave, o cardápio
#: abre uma sacola nova, que é a saída que o aviso promete.
_FORGOTTEN_CART_CODES = frozenset({"session_anonymized"})

ORDER_ALREADY_SENT = "Este pedido já foi enviado."
BAG_GONE = "Sua sacola ficou vazia antes do envio."
SEAL_IN_PROGRESS = "Seu pedido ainda está sendo enviado. Aguarde a confirmação nesta tela."


def _bag_gone_response() -> Response:
    return Response(
        {
            "detail": BAG_GONE,
            "error_code": "cart_empty",
            "actions": [{"ref": "menu", "kind": "link", "label": "Ver o cardápio", "href": "/menu"}],
        },
        status=status.HTTP_409_CONFLICT,
    )


def _order_already_sent_response(request, order_ref: str) -> Response:
    # A mesma passagem do envio que deu certo: o acompanhamento abre neste
    # navegador e a sacola enviada não volta a aparecer.
    order_service.grant_order_access(request, order_ref)
    request.session.pop("cart_session_key", None)
    order_url = f"/pedido/{order_ref}"
    return Response(
        {
            "detail": ORDER_ALREADY_SENT,
            "error_code": "order_already_sent",
            "next_url": order_url,
            "actions": [{"ref": "view_order", "kind": "link", "label": "Ver o pedido", "href": order_url}],
        },
        status=status.HTTP_409_CONFLICT,
    )


def _refused_bag_response(request, *, session_key: str) -> Response | None:
    """A frase da loja para a sacola que saiu ou sumiu; ``None`` se ela segue viva."""
    bag = checkout_service.refused_cart(session_key, CHANNEL_REF)
    if bag.sent_order_ref:
        return _order_already_sent_response(request, bag.sent_order_ref)
    if bag.gone:
        return _bag_gone_response()
    return None


def _stock_refusal_payload(exc: Exception, *, session_key: str = "", request=None) -> dict | None:
    """A recusa de estoque no envio, com o item (plano EXCELENCIA-STOREFRONT, P1-11).

    A recusa nasce sabendo qual item faltou, mas o mapeamento de erro de
    formulário guardava só a frase: a tela recebia um aviso sem item, com texto
    que mandava "ajustar o carrinho", e não tinha para onde levar a cliente.
    Aqui o código e o item seguem até a tela, no dialeto de erro da API
    (``detail``, ``field``, ``errors``) mais ``error_code`` e ``context``, como
    as outras recusas com destino (``total_changed``). A frase é da loja:
    sacola, nunca carrinho.

    ``stock_issue`` é a folha de alternativas pronta (#2687): o mesmo corpo do
    409 da sacola, lido da linha recusada (o que ainda dá para levar, os
    substitutos, o aviso de volta), para a tela abrir a folha sem sair do
    checkout. Vem ``None`` quando a linha não pôde ser lida; a tela fica com o
    caminho da sacola.
    """
    # Pelo código da recusa, sem importar o Orderman: a API da loja não fala com o
    # Core direto (``test_import_boundaries``), e o código é o contrato da recusa.
    if getattr(exc, "code", None) != STOCK_REFUSAL_CODE:
        return None
    context = dict(getattr(exc, "context", None) or {})
    sku = str(context.get("sku") or "")
    name = _product_name(sku) or sku
    detail = (
        f"{name} não está disponível agora, e o pedido não foi concluído."
        if name
        else "Um item não está disponível agora, e o pedido não foi concluído."
    )
    return {
        "detail": detail,
        "field": "checkout",
        "errors": {"checkout": detail},
        "error_code": STOCK_REFUSAL_CODE,
        "context": {
            "sku": sku,
            "name": name,
            "requested_qty": str(context.get("requested_qty") or ""),
            "is_paused": str(context.get("error_code") or "") == "SKU_PAUSED",
        },
        "stock_issue": _stock_issue(sku, name=name, session_key=session_key, request=request),
    }


def _stock_issue(sku: str, *, name: str, session_key: str, request) -> dict | None:
    """A folha de alternativas da linha que o envio recusou (``cart.line_shortage``)."""
    if not sku or not session_key:
        return None
    try:
        from shopman.shop.services.cart import line_shortage

        from .surface import _stock_error_payload

        shortage = line_shortage(session_key=session_key, channel_ref=CHANNEL_REF, sku=sku)
        if shortage is None:
            return None
        return _stock_error_payload(shortage, request=request, name=name)
    except Exception:
        # A recusa já diz o item e leva à sacola; sem a folha, ela continua útil.
        logger.warning("checkout_stock_issue_failed sku=%s", sku, exc_info=True)
        return None


def _product_name(sku: str) -> str:
    if not sku:
        return ""
    try:
        from shopman.shop.services import product_readiness

        return str(product_readiness.product_names([sku]).get(sku) or "")
    except Exception:
        # A recusa de estoque chega ao cliente sem o nome do produto.
        logger.warning("checkout_stock_refusal_product_name_failed sku=%s", sku, exc_info=True)
        return ""


# Rate-limit MANUAL (is_ratelimited): só a tentativa que chega ao commit
# incrementa o contador — cliente corrigindo erro de formulário não pode
# tomar 429 no momento mais crítico do pedido.
class CheckoutView(APIView):
    """
    POST /api/v1/checkout/

    Commit the cart as an order.
    """

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]
    serializer_class = CheckoutSerializer

    @extend_schema(
        tags=["checkout"],
        summary="Commit cart as order",
        request=CheckoutSerializer,
        responses={
            201: CheckoutResponseSerializer,
            400: DetailSerializer,
            429: DetailSerializer,
        },
    )
    def post(self, request):
        from shopman.shop.services import remote_mutations
        from shopman.storefront.api.surface import _session_scope

        customer = getattr(request, "customer", None)
        phone_handle = None
        if customer is not None and customer.is_active:
            phone_handle = customer.handle("phone") or customer.handle("whatsapp")
        if phone_handle is None:
            return Response(
                {"detail": "Entre por telefone para continuar.", "error_code": "authentication_required"},
                status=status.HTTP_403_FORBIDDEN,
            )
        key = remote_mutations.idempotency_key_from_request(request, fallback=session_service.new_idempotency_key())
        # A phone identifies the authenticated owner, not a browser-supplied
        # recipient. Canonicalize before validation and idempotency hashing.
        checkout_input = request.data
        if isinstance(checkout_input, Mapping):
            checkout_input = checkout_input.copy()
            checkout_input["phone"] = phone_handle.value
        serializer = CheckoutSerializer(data=checkout_input)
        serializer.is_valid(raise_exception=True)
        payload = dict(serializer.validated_data)
        payload.pop("idempotency_key", None)
        payload.pop("address_label", None)
        principal = str(customer.subject_id)
        def execute():
            response = self._post(request, key=key, validated_data=serializer.validated_data)
            return dict(response.data), response.status_code
        try:
            receipt = remote_mutations.run_idempotent_mutation(
                scope=checkout_service.checkout_receipt_scope(browser_session=_session_scope(request), principal=principal, cart_session=request.session.get("cart_session_key") or "", key=key),
                key=key, payload=payload, execute=execute, local_atomic=False,
                in_progress_ttl=timedelta(seconds=30),
                cache_response=lambda body, code: code == 201,
                allow_changed_payload_after_rejection=True,
            )
        except remote_mutations.RemoteMutationInProgress:
            return Response({"detail": "A confirmação ainda está em consulta. Mantenha esta tentativa.", "error_code": "mutation_in_progress"}, status=409)
        if receipt.response_code == 201:
            order_service.grant_order_access(request, receipt.response_body["order_ref"])
            request.session.pop("cart_session_key", None)
        logger.info("storefront.checkout result=%s", "recovered" if receipt.replayed else receipt.response_code)
        return Response(receipt.response_body, status=receipt.response_code)

    def _post(self, request, *, key, validated_data):
        from shopman.shop.projections import checkout_context

        recovered = checkout_service.recover_committed_checkout(
            session_key=str(request.session.get("cart_session_key") or ""),
            channel_ref=CHANNEL_REF,
            idempotency_key=key,
        )
        if recovered is not None:
            return Response(self._success_data(recovered), status=status.HTTP_201_CREATED)

        if validated_data["payment_method"] not in checkout_context.payment_methods(CHANNEL_REF):
            return Response(
                {"detail": "Escolha uma forma de pagamento disponível neste canal.", "field": "payment_method"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if self._rate_limited(request, increment=False):
            return self._rate_limited_response()

        # Check cart has items
        cart = _cart_data(request)
        if cart.is_empty:
            # Vazia AGORA, com a tela mostrando itens: outra aba já a enviou, ou ela
            # foi encerrada/apagada. A recusa diz qual e leva à saída certa.
            cart_session_key = str(request.session.get("cart_session_key") or "")
            if not cart_session_key:
                # Sem chave: o envio que deu certo a tira da sessão. A outra aba deste
                # navegador, com a revisão ainda aberta, chega aqui; o pedido dela é o
                # que este navegador acabou de enviar. Dizer "ficou vazia" mentiria.
                sent_order_ref = checkout_service.recently_sent_order_ref(request, CHANNEL_REF)
                if sent_order_ref:
                    return _order_already_sent_response(request, sent_order_ref)
            refused = _refused_bag_response(request, session_key=cart_session_key)
            return refused or _bag_gone_response()

        # Item de coleção exclusiva de grupo que o visitante não integra (pôs na sacola
        # quando era do grupo, ou o grupo mudou): o pedido não fecha com ele. A decisão é
        # a da sacola e do cardápio; custo fixo, qualquer que seja o número de itens.
        from shopman.storefront.api.surface import cart_item_refused_response
        from shopman.storefront.cart import CartItemRefused, refuse_group_exclusive

        try:
            refuse_group_exclusive(request, [line.sku for line in cart.lines if line.sku])
        except CartItemRefused as refused:
            return cart_item_refused_response(refused, field="items")

        session_key = cart.session_key
        # O nome impresso no ticket do KDS: sanitiza controle/bidi (a serializer
        # ja limita o comprimento em 120) antes de gravar no pedido.
        name = clean_name(validated_data["name"], max_length=120)
        phone_raw = validated_data["phone"]
        notes = validated_data.get("notes", "")
        fulfillment_type = validated_data.get("fulfillment_type", "pickup")
        delivery_address = validated_data.get("delivery_address", "")
        saved_address_id = validated_data.get("saved_address_id")
        delivery_address_structured = validated_data.get("delivery_address_structured") or {}
        delivery_complement = validated_data.get("delivery_complement", "")
        delivery_instructions = validated_data.get("delivery_instructions", "")
        delivery_date = validated_data.get("delivery_date", "")
        delivery_time_slot = validated_data.get("delivery_time_slot", "")
        payment_method = validated_data.get("payment_method", "")
        use_loyalty = validated_data.get("use_loyalty", False)
        idempotency_key = key

        if fulfillment_type != "delivery":
            saved_address_id = None
            delivery_address = ""
            delivery_address_structured = {}
            delivery_complement = ""
            delivery_instructions = ""

        if not delivery_date and (fulfillment_type == "delivery" or delivery_time_slot):
            return Response(
                {"detail": "Escolha a data.", "field": "delivery_date"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Guard autoritativo: nunca confirmar pedido para um dia fechado
        # (fim de semana fora do expediente, feriado, férias coletivas). A UI
        # já evita oferecer, mas o commit não bloqueia data futura — então o
        # servidor é a última linha. Prometer dia fechado seria gravíssimo.
        if delivery_date:
            from datetime import date as _date

            from shopman.shop.services import business_calendar

            try:
                _parsed_date = _date.fromisoformat(delivery_date)
            except ValueError:
                _parsed_date = None
            if _parsed_date is not None:
                # Bordas de data: encomenda no passado nunca é pedido válido, e a
                # janela de encomenda tem teto (max_preorder_days). is_open_on é
                # cego a ambos, então esta é a guarda autoritativa (o caminho
                # HTMX que validava isso está morto).
                _today_local = timezone.localdate()
                if _parsed_date < _today_local:
                    message = "Não é possível encomendar para uma data passada."
                    return Response(
                        {"detail": message, "field": "delivery_date", "errors": {"delivery_date": message}},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                from datetime import timedelta as _timedelta

                from shopman.shop.projections import checkout_context

                _max_preorder_days, _ = checkout_context.preorder_config()
                _max_date = _today_local + _timedelta(days=_max_preorder_days)
                if _parsed_date > _max_date:
                    _window = "1 dia" if _max_preorder_days == 1 else f"{_max_preorder_days} dias"
                    message = (
                        f"Aceitamos encomendas com até {_window} de antecedência. "
                        f"Data máxima: {_max_date.strftime('%d/%m/%Y')}."
                    )
                    return Response(
                        {"detail": message, "field": "delivery_date", "errors": {"delivery_date": message}},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if not business_calendar.is_open_on(_parsed_date):
                    message = "Estamos fechados nesse dia. Escolha outra data."
                    return Response(
                        {
                            "detail": message,
                            "field": "delivery_date",
                            "errors": {"delivery_date": message},
                            **_closed_shop_hint(),
                        },
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                # Eixo de HORA: dia operante mas já encerrado hoje (entrega e
                # retirada). is_open_on é cego à hora — esta é a última linha.
                _state = business_calendar.current_business_state()
                _today = _state.resolved_at.date() if _state.resolved_at else None
                if _parsed_date == _today and _state.closure_source == "after_close":
                    message = "Já encerramos o atendimento de hoje. Escolha outra data."
                    return Response(
                        {
                            "detail": message,
                            "field": "delivery_date",
                            "errors": {"delivery_date": message},
                            **_closed_shop_hint(),
                        },
                        status=status.HTTP_400_BAD_REQUEST,
                    )

        if fulfillment_type == "delivery" and delivery_time_slot and delivery_date:
            # A janela de entrega que o cliente escolheu tem de estar na grade do
            # dia: a MESMA que a tela oferece e que a concierge confere (meia hora
            # hoje, turno na encomenda). Recusa a janela que já passou (aba antiga
            # do checkout) e a que a casa não oferece (o turno de retirada que o
            # site gravava sozinho, um par de horas inventado).
            from datetime import date as _date

            from shopman.shop.services.fulfillment_window import delivery_window_error

            try:
                _delivery_day = _date.fromisoformat(delivery_date)
            except ValueError:
                _delivery_day = None
            slot_error = None
            if _delivery_day is not None:
                from shopman.shop.policies.no_set_time import is_no_set_time
                from shopman.storefront.services.pickup_slots import set_time_error

                slot_error = set_time_error(
                    _delivery_day, delivery_time_slot, [(str(line.sku), line.qty) for line in cart.lines if line.sku],
                )
                if not slot_error and not is_no_set_time(delivery_time_slot):
                    slot_error = delivery_window_error(_delivery_day, delivery_time_slot)
            if not slot_error and _delivery_day is not None:
                # O prazo de aceite do canal, a mesma conta da grade que a tela riscou (#3266).
                from shopman.storefront.services.pickup_slots import acceptance_slot_error

                slot_error = acceptance_slot_error(_delivery_day, delivery_time_slot, CHANNEL_REF)
            if slot_error:
                return Response(
                    {
                        "detail": slot_error,
                        "field": "delivery_time_slot",
                        "errors": {"delivery_time_slot": slot_error},
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

        if fulfillment_type == "pickup":
            from shopman.storefront.services.pickup_slots import validate_pickup_slot_selection

            slot_error = validate_pickup_slot_selection(
                delivery_time_slot,
                delivery_date=delivery_date,
                cart_skus=[str(line.sku) for line in cart.lines if line.sku],
                cart_lines=[(str(line.sku), line.qty) for line in cart.lines if line.sku],
                channel_ref=CHANNEL_REF,
            )
            if slot_error:
                return Response(
                    {
                        "detail": slot_error,
                        "field": "delivery_time_slot",
                        "errors": {"delivery_time_slot": slot_error},
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

        # CPF/CNPJ na nota: validado AQUI, no campo, antes de qualquer outra
        # coisa do pedido. Opcional nos dois recebimentos: na entrega, sem ele a
        # nota sai presencial (ADR-035); na retirada é o "CPF na nota?" do
        # balcão (decisão do dono, 25/09/2026). Se veio, tem de estar certo.
        from shopman.utils.documents import is_valid_tax_id

        fiscal_tax_id = "".join(ch for ch in validated_data.get("fiscal_tax_id", "") if ch.isdigit())
        if fiscal_tax_id and not is_valid_tax_id(fiscal_tax_id):
            from shopman.shop.services import delivery_fiscal_identity

            message = delivery_fiscal_identity.TAX_ID_INVALID_MESSAGE
            return Response(
                {"detail": message, "field": "fiscal_tax_id", "errors": {"fiscal_tax_id": message}},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if fulfillment_type == "delivery" and saved_address_id:
            saved_payload, saved_error = _saved_address_payload(request, saved_address_id)
            if saved_error:
                return Response(saved_error, status=status.HTTP_400_BAD_REQUEST)
            if saved_payload:
                # ⚠️ O endereço SALVO manda, não o texto que veio do cliente. A precedência
                # era a inversa (`delivery_address or salvo`), e isso é errado por dois
                # motivos: (1) escolher um endereço por `id` e mandar outro texto junto
                # entregaria em lugar diferente do escolhido; (2) com o endereço reduzido em
                # sessão que só conhece o número, o texto que a tela tem é "Centro ·
                # Londrina" — e o entregador receberia isso como endereço.
                #
                # O `id` é a escolha; o texto é só desenho. Quem escolhe salvo, entrega no
                # salvo.
                delivery_address = saved_payload["formatted_address"]
                delivery_address_structured = {
                    **_clean_structured_address(delivery_address_structured),
                    **saved_payload["structured"],
                }

        if fulfillment_type == "delivery":
            structured = _clean_structured_address(delivery_address_structured)
            delivery_address = delivery_address or str(structured.get("formatted_address") or "")
            if not delivery_address.strip():
                return Response(
                    {
                        "detail": "Informe o endereço de entrega.",
                        "field": "delivery_address",
                        "errors": {"delivery_address": "Informe o endereço de entrega."},
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )
            delivery_address_structured = structured

        # ⚠️ A única rota de perda MATERIAL que uma sessão de link abria: gastar os pontos
        # da pessoa num pedido entregue num endereço digitado na hora. Pontos valem onde ela
        # já vai — endereço salvo ou balcão. Custo para quem é dona de verdade: nenhum, e o
        # aparelho dela é conhecido de qualquer forma. Ver `storefront/identity.py`.
        if use_loyalty and knows_only_the_number(request):
            if fulfillment_type == "delivery" and not saved_address_id:
                message = (
                    "Para usar seus pontos numa entrega em endereço novo, confirme que é "
                    "você. Em endereço já salvo ou retirando no balcão, pode usar agora."
                )
                return Response(
                    {
                        "detail": message,
                        "field": "use_loyalty",
                        # `error_code`, não `code`: é o nome que o dialeto de erro da casa
                        # usa para o código que ROTEIA a UI (docs/reference/errors.md), e o
                        # que a tela de checkout já lê. Dois nomes para a mesma pergunta e a
                        # tela reage a um só.
                        "error_code": "identity_confirmation_required",
                        "errors": {"use_loyalty": message},
                    },
                    status=status.HTTP_403_FORBIDDEN,
                )

        phone = normalize_phone(phone_raw) or phone_raw

        # A identidade (``ref``/``price_tier``) que já está na sessão PRECISA
        # sobreviver ao envio. ``_build_ops_from_data`` vira um ``set_data`` em
        # ``customer``, que SUBSTITUI o bloco inteiro — mandar só nome+telefone
        # apagava o ``ref``, e sem ``ref`` o ``_resolve_customer_ctx`` do
        # discount modifier retorna cedo e nunca avalia ``is_birthday``. Efeito
        # observado no staging: o desconto de aniversário aparecia no checkout e
        # sumia no "Enviar pedido", o total subia e a guarda de integridade
        # recusava o pedido. O ``price_tier`` caía junto (atacado virava varejo).
        # Mesmo idioma de merge de `shop/services/cart.py` e `storefront/cart.py`.
        checkout_data = {
            "customer": {**_session_customer_identity(session_key), "name": name, "phone": phone},
            "fulfillment_type": fulfillment_type,
            "address_label": validated_data.get("address_label") or {},
            # Omotenashi: lembrar escolhas é o default; toggle desmarcado → False.
            # (Endereço novo é salvo sempre, independente disto.)
            "save_as_default": validated_data.get("save_as_default", True),
            # Qual versão de Termos e Privacidade valia neste pedido, com a URL da
            # cópia permanente (e o SHA-256, se já arquivada). Vai para a parte
            # SELADA do pedido: a página viva muda, o pedido não.
            "legal": order_legal_snapshot(),
        }
        if notes:
            checkout_data["order_notes"] = notes
        if delivery_address:
            checkout_data["delivery_address"] = delivery_address
        if saved_address_id:
            checkout_data["saved_address_id"] = saved_address_id
        if fulfillment_type == "delivery":
            structured = _clean_structured_address(delivery_address_structured)
            if delivery_complement:
                structured["complement"] = delivery_complement
            if delivery_instructions:
                structured["delivery_instructions"] = delivery_instructions
            if structured:
                checkout_data["delivery_address_structured"] = structured
        if delivery_date:
            checkout_data["delivery_date"] = delivery_date
        if delivery_time_slot:
            checkout_data["delivery_time_slot"] = delivery_time_slot
        # Sempre gravada: uma tentativa anterior com CPF não pode deixar o
        # documento na sessão de um pedido que voltou sem ele.
        checkout_data["fiscal"] = {"tax_id": fiscal_tax_id} if fiscal_tax_id else {}
        if payment_method in {"pix", "card"}:
            checkout_data["payment"] = {"method": payment_method}
        elif payment_method == "cash":
            # Dinheiro também é método de pagamento: sem isso o operador não
            # sabe como cobrar — e o troco pedido pelo cliente se perdia.
            from shopman.storefront.intents.checkout import parse_change_for

            payment_data = {"method": "cash"}
            change_for_q = parse_change_for(validated_data.get("change_for", ""))
            if fulfillment_type == "delivery":
                # Marca canônica do pagamento na porta (a mesma do PDV). Sem
                # ela o Gestor não oferece o acerto (``settle_delivery_cash``
                # recusa), o troco do entregador não sai da gaveta e o gate de
                # pagamento não distingue "receber na porta" de "não pagou".
                payment_data["collection"] = "on_delivery"
                if change_for_q:
                    payment_data["change_for_q"] = change_for_q
            checkout_data["payment"] = payment_data

        # Presente (entrega para terceiro) — integridade antes do commit.
        from shopman.storefront.intents.gift import build_gift_data

        gift_data, gift_errors = build_gift_data(
            is_gift=validated_data.get("is_gift", False),
            fulfillment_type=fulfillment_type,
            recipient_name=clean_name(validated_data.get("recipient_name", ""), max_length=120),
            recipient_phone=validated_data.get("recipient_phone", ""),
            gift_message=validated_data.get("gift_message", ""),
            hide_values=validated_data.get("gift_hide_values", False),
        )
        if gift_errors:
            field, message = next(iter(gift_errors.items()))
            return Response(
                {"detail": message, "field": field, "errors": gift_errors},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if gift_data:
            checkout_data.update(gift_data)
        checkout_data.update(_leftovers_of_refused_attempt(session_key, checkout_data))

        # Sempre gravar a chave: desmarcar o toggle precisa LIMPAR um resgate
        # aplicado numa tentativa anterior da mesma sessão (senão o desconto
        # stale sobrevive ao commit).
        checkout_data["loyalty"] = {}
        if use_loyalty:
            try:
                from shopman.shop.projections import checkout_context

                customer_info = getattr(request, "customer", None)
                loyalty_balance_q = checkout_context.loyalty_balance(
                    customer_info.subject_id if customer_info else None
                )
                if loyalty_balance_q > 0:
                    checkout_data["loyalty"] = {"redeem_points_q": loyalty_balance_q}
            except Exception:
                # O cliente pediu para usar os pontos: seguir sem eles é
                # degradação que alguém precisa ver, não um detalhe de debug.
                logger.warning("storefront.checkout loyalty_balance failed; checkout without redemption", exc_info=True)

        # Passou por todas as validações: agora sim a tentativa CONTA.
        if self._rate_limited(request, increment=True):
            return self._rate_limited_response()

        try:
            result = checkout_service.process(
                session_key=session_key,
                channel_ref=CHANNEL_REF,
                data=checkout_data,
                idempotency_key=idempotency_key,
                expected_total_q=validated_data["expected_total_q"],
                expected_revision=validated_data["expected_revision"],
            )
        except Exception as exc:
            logger.debug("views.post degraded; using fallback", exc_info=True)
            stock_refusal = _stock_refusal_payload(exc, session_key=session_key, request=request)
            if stock_refusal is not None:
                return Response(stock_refusal, status=status.HTTP_400_BAD_REQUEST)
            order_error = checkout_service.map_order_error(exc)
            if order_error is not None and order_error.error_code in _BAG_REFUSAL_CODES:
                refused = _refused_bag_response(request, session_key=session_key)
                if refused is not None:
                    return refused
            if order_error is not None and order_error.error_code == _CORE_SEAL_IN_PROGRESS:
                # O código que a tela já sabe esperar: confere até o pedido aparecer.
                return Response(
                    {"detail": SEAL_IN_PROGRESS, "error_code": "mutation_in_progress"},
                    status=status.HTTP_409_CONFLICT,
                )
            mapped = checkout_service.map_checkout_error(exc)
            if mapped:
                field, message = next(iter(mapped.items()))
                return Response(
                    {"detail": message, "field": field, "errors": mapped},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if order_error is not None:
                if order_error.error_code in _FORGOTTEN_CART_CODES:
                    # A sacola anonimizada não serve mais: a próxima linha abre uma nova.
                    request.session.pop("cart_session_key", None)
                return Response(
                    {
                        "detail": order_error.detail,
                        "error_code": order_error.error_code,
                        "context": order_error.context,
                    },
                    status=order_error.http_status,
                )
            raise

        # "Guardar no seu cadastro?": o desfecho NÃO volta na resposta. Dizer
        # "não entrou" a quem pediu deixaria inferir que o documento é de outra
        # conta (a loja nunca revela isso, PR #553); a resposta é a mesma, byte
        # a byte, tenha gravado ou não. O porquê fica no log do servidor.
        if fiscal_tax_id and validated_data.get("save_fiscal_tax_id"):
            _save_fiscal_tax_id(request, fiscal_tax_id, order_ref=result.order_ref)

        # Clear cart
        order_service.grant_order_access(request, result.order_ref)
        request.session.pop("cart_session_key", None)
        # PAYMENT-TRACKING-MERGE: pix/card não vão mais para uma tela de pagamento
        # à parte — o Pix/cartão aparecem inline no próprio acompanhamento.
        #
        # ⚠️ Rota do CLIENTE (Nuxt: `pages/pedido/[ref]/index.vue`), não a da API.
        # `/tracking/{ref}` é o endpoint (`/api/v1/tracking/{ref}/`); como URL de
        # navegação ela dá 404 — e o `finalizar.vue` faz `navigateTo(next_url)`
        # com fallback que nunca dispara, porque este campo vem sempre preenchido.
        # Resultado observado no staging: pedido criado e cliente na tela de 404.
        return Response(self._success_data(result), status=status.HTTP_201_CREATED)

    @staticmethod
    def _success_data(result) -> dict:
        return CheckoutResponseSerializer(
            {
                "order_ref": result.order_ref,
                "status": result.status,
                "next_url": f"/pedido/{result.order_ref}",
                "convenience_pending": list(result.convenience_pending),
            }
        ).data

    @staticmethod
    def _rate_limited(request, *, increment: bool) -> bool:
        from django_ratelimit.core import is_ratelimited

        return is_ratelimited(
            request,
            group="storefront.checkout",
            key="user_or_ip",
            rate="3/m",
            method="POST",
            increment=increment,
        )

    @staticmethod
    def _rate_limited_response() -> Response:
        return Response(
            {
                "detail": "Muitas tentativas. Aguarde alguns minutos.",
                "error_code": "rate_limited",
                "retry_after_seconds": CHECKOUT_RATE_LIMIT_RETRY_SECONDS,
            },
            status=status.HTTP_429_TOO_MANY_REQUESTS,
            headers={"Retry-After": str(CHECKOUT_RATE_LIMIT_RETRY_SECONDS)},
        )


class CheckoutRecoverView(APIView):
    """
    POST /api/v1/checkout/recover/

    Devolve o pedido que esta tentativa já confirmou (resposta perdida, aba
    recarregada). É POST porque recuperar grava: dá ao navegador o acesso ao
    pedido e refaz os efeitos pós-commit que ficaram para trás. Sem pedido
    confirmado, 204 enquanto a tentativa ainda está em curso; 404
    (``checkout_attempt_not_received``) quando ela nunca chegou ou falhou.
    """

    permission_classes = [AllowAny]
    authentication_classes = [SessionAuthentication]

    @extend_schema(
        tags=["checkout"],
        summary="Recover an order this checkout attempt already committed",
        request=None,
        responses={200: CheckoutResponseSerializer, 204: None, 404: None},
    )
    def post(self, request):
        from shopman.shop.services import remote_mutations

        key = remote_mutations.idempotency_key_from_request(request, fallback="")
        if not key and not _cart_data(request).is_empty:
            return Response(status=status.HTTP_204_NO_CONTENT)
        principal = str(getattr(getattr(request, "customer", None), "subject_id", "") or "")
        response = checkout_service.recover_checkout_response(
            browser_session=request.session.session_key or "", principal=principal, key=key
        )
        if response is None and key:
            recovered = checkout_service.recover_committed_checkout(
                session_key=str(request.session.get("cart_session_key") or ""),
                channel_ref=CHANNEL_REF,
                idempotency_key=key,
            )
            if recovered is not None:
                response = CheckoutView._success_data(recovered)
            # Tentativa que o servidor nunca recebeu (ou que falhou) não vai
            # aparecer: dizer isso já na primeira conferência libera o reenvio,
            # em vez de a tela esperar ~90 s pelo teto (beta SMS-17). O reenvio
            # usa a mesma chave, e o mesmo pedido não entra duas vezes.
            if response is None and not checkout_service.checkout_attempt_in_flight(
                browser_session=request.session.session_key or "", principal=principal, key=key
            ):
                return Response(
                    {
                        "detail": "Este pedido não chegou até nós.",
                        "error_code": "checkout_attempt_not_received",
                    },
                    status=status.HTTP_404_NOT_FOUND,
                )
        if response is None:
            return Response(status=status.HTTP_204_NO_CONTENT)
        order_service.grant_order_access(request, response["order_ref"])
        return Response(response)


def _save_fiscal_tax_id(request, tax_id: str, *, order_ref: str) -> None:
    """Guarda o CPF da nota no cadastro porque a pessoa respondeu que sim.

    Não devolve nada, de propósito: quem chama não tem o que dizer ao cliente.
    O desfecho fica SÓ no servidor, e sem dado pessoal na linha (ref do pedido e
    desfecho; nunca o documento nem a outra conta). Documento de outra conta
    não se revela na loja (PR #553): ``customer_tax_id.save_to_customer`` o
    guarda como preferência da nota, sem tocar a identidade, para que a próxima
    visita também não denuncie a diferença. Nunca derruba o pedido já
    confirmado: a nota sai com o CPF informado de qualquer jeito. Sessão que só
    conhece o número (link de campanha) não grava identidade fiscal: a tela nem
    oferece.
    """
    from shopman.shop.services import customer_tax_id

    customer = getattr(request, "customer", None)
    if customer is None or knows_only_the_number(request):
        logger.info("storefront.checkout save_fiscal_tax_id order=%s outcome=no_identified_customer", order_ref)
        return
    try:
        outcome = customer_tax_id.save_to_customer(customer.subject_id, tax_id)
    except Exception:
        logger.warning("storefront.checkout save_fiscal_tax_id failed order=%s", order_ref, exc_info=True)
        return
    if outcome == customer_tax_id.OWNED_BY_OTHER:
        # Sinal operacional: alguém pediu para guardar um documento que já é de
        # outro cadastro (nota do cônjuge, da empresa, ou cadastro duplicado).
        logger.warning(
            "storefront.checkout save_fiscal_tax_id order=%s outcome=%s: documento de outro cadastro, "
            "guardado só como preferência da nota",
            order_ref,
            outcome,
        )
        return
    logger.info("storefront.checkout save_fiscal_tax_id order=%s outcome=%s", order_ref, outcome)


def _closed_shop_hint() -> dict:
    """Enriquece o erro de dia/horário fechado com o caminho adiante (omotenashi):
    quando reabrimos e a próxima data em que dá para encomendar. Aditivo — um
    front que só lê ``detail`` ignora sem quebrar; degrada silencioso se o cálculo
    de calendário falhar (nunca deixa o checkout 500 por causa de uma dica)."""
    from shopman.shop.omotenashi import resolve_copy
    from shopman.shop.services import business_calendar

    hint: dict = {}
    try:
        state = business_calendar.current_business_state()
        if state.next_open_at is not None:
            hint["next_open_at"] = state.next_open_at.isoformat()
        upcoming = business_calendar.available_dates(max_count=1)
        if upcoming:
            hint["earliest_available_date"] = upcoming[0].isoformat()
    except Exception:
        # Com a loja fechada, o cliente não fica sabendo quando ela abre nem a primeira data.
        logger.warning("closed_shop_hint_failed", exc_info=True)
        return hint
    if hint:
        hint["preorder_hint"] = (
            resolve_copy("CHECKOUT_CLOSED_PREORDER_HINT", moment="*", audience="*").message
            or "Você pode encomendar para o próximo dia disponível."
        )
    return hint


_STRUCTURED_ADDRESS_FIELDS = (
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


def _clean_structured_address(value: dict | None) -> dict:
    """Os campos conhecidos do endereço, sem vazios e em tipo que o JSON aceita.

    ⚠️ O `Decimal` era o furo. Este dicionário vai para `Session.data`, que é JSONField, e
    `json.dumps` não serializa `Decimal` — então um endereço SALVO com coordenada (as do
    seed têm) derrubava o checkout com 500:

        TypeError: Object of type Decimal is not JSON serializable
        (modifiers.py:844 → session.save)

    Ficava escondido porque o app sempre manda o `delivery_address_structured` junto, com
    lat/lng em float, e o merge deixava o float por cima. Bastava um cliente escolher endereço
    salvo sem mandar os componentes para cair — e foi o que apareceu quando a precedência
    passou a ser "o salvo manda".

    Normalizar aqui, e não em quem chama, é o que garante que as DUAS fontes (o que a tela
    manda e o que o endereço salvo tem) saiam do mesmo jeito.
    """
    if not isinstance(value, dict):
        return {}
    cleaned: dict = {}
    for field in _STRUCTURED_ADDRESS_FIELDS:
        raw = value.get(field)
        if raw is None or raw == "":
            continue
        if field == "coordinates_source" and raw not in {"pin", "geocoded", "saved"}:
            continue
        cleaned[field] = float(raw) if isinstance(raw, Decimal) else raw
    return cleaned


def _saved_address_payload(request, address_id: int | None) -> tuple[dict | None, dict | None]:
    if not address_id:
        return None, None
    from shopman.shop.services import account as account_service
    from shopman.storefront.identity import get_authenticated_customer

    customer = get_authenticated_customer(request)
    if not customer:
        return None, {"detail": "Entre novamente para usar este endereço.", "field": "saved_address_id"}
    # get_address já é escopado ao cliente: devolve None tanto para PK inexistente
    # quanto para PK de outro cliente. Um único 404 uniforme fecha o oráculo de
    # enumeração (403 vs 404 distinguível revelaria PKs válidos de terceiros).
    address = account_service.get_address(customer.ref, address_id)
    if not address:
        return None, {"detail": "Endereço não encontrado.", "field": "saved_address_id"}
    structured = _clean_structured_address({
        "formatted_address": address.formatted_address,
        "route": getattr(address, "route", "") or "",
        "street_number": getattr(address, "street_number", "") or "",
        "neighborhood": getattr(address, "neighborhood", "") or "",
        "city": getattr(address, "city", "") or "",
        "state_code": getattr(address, "state_code", "") or "",
        "postal_code": getattr(address, "postal_code", "") or "",
        "latitude": getattr(address, "latitude", None),
        "longitude": getattr(address, "longitude", None),
        "place_id": getattr(address, "place_id", "") or "",
        "coordinates_source": "saved",
        "complement": getattr(address, "complement", "") or "",
        "delivery_instructions": getattr(address, "delivery_instructions", "") or "",
    })
    return {
        "formatted_address": address.formatted_address,
        "structured": structured,
    }, None
