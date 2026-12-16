"""
Stripe payment adapter — card payments via Stripe Checkout (hosted redirect).

Delegação total: criamos uma `CheckoutSession` via API e devolvemos a `session.url`
pública do Stripe. O cliente é redirecionado para `checkout.stripe.com` e a UI
inteira é do Stripe (PCI scope = SAQ A — nenhum dado de cartão toca o servidor).
Após pagamento, o webhook `checkout.session.completed` confirma o intent.

Persists via PaymentService (DB) + communicates with Stripe API.
Requires: pip install stripe

Além do ciclo da cobrança, este adapter escuta as **disputas** (`charge.dispute.*`)
e as traduz para o snapshot cumulativo de chargeback do Payman — ver
:func:`handle_dispute_event`.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from functools import cache

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from shopman.shop.adapters._payment_link import LINK_TTL_MIN, link_expires_at, link_expires_at_epoch
from shopman.shop.adapters.payment_types import PaymentIntent, PaymentResult
from shopman.shop.services import storefront_links

logger = logging.getLogger(__name__)


def _metadata_value(metadata, key: str) -> str:
    """Read metadata from dicts and StripeObject instances."""
    if not metadata:
        return ""
    if isinstance(metadata, dict):
        value = metadata.get(key)
    else:
        try:
            value = metadata[key]
        except (AttributeError, KeyError, TypeError):
            value = getattr(metadata, key, "")
    return str(value or "")


def _storefront_absolute(path: str, stripe_config: dict) -> str:
    """URL absoluta DA LOJA para onde o Stripe devolve o cliente.

    O Stripe exige URL absoluta, e ela tem que apontar para a loja (Nuxt), não
    para a API. Montar na mão a partir de um `domain` local rendeu três defeitos
    ao mesmo tempo: o default era a origem do Django (o cliente voltava para um
    host que não serve essa rota), a barra final não existe na rota Nuxt, e o
    destino de sucesso era `/pedido/<ref>/confirmacao/` — tela que deixou de
    existir quando o yoin migrou para o acompanhamento.

    Fonte da verdade é `storefront_links`; o `domain` do config fica só como
    reserva para quando a base da loja não estiver configurada.
    """
    url = storefront_links.storefront_url(path)
    if url.startswith("http://") or url.startswith("https://"):
        return url
    base = str(stripe_config.get("domain") or "").rstrip("/")
    return f"{base}{url}" if base else url


def _get_config() -> dict:
    """Read Stripe configuration from settings."""
    return getattr(settings, "SHOPMAN_STRIPE", {})


class StripeNotConfigured(RuntimeError):
    """Gateway de cartão sem credencial — não há como cobrar, e não se finge."""


class StripeResumeExpired(RuntimeError):
    """A retomada pela mesma chave chegou tarde: o prazo gravado não cabe mais no piso do Stripe."""


#: Versão da API do Stripe que este adapter fala, fixa de propósito. Cada major do SDK
#: troca a versão que vai em toda chamada (stripe-python 15 → 2026-08-26.dahlia,
#: 16 → 2026-09-30.endive), e a versão muda a forma das respostas de PaymentIntent,
#: Checkout Session e Refund. Fixar aqui desacopla subir o SDK de subir a API: a
#: troca de API é decisão do dono, com compra real de teste (DEV-2026-098, #1828).
STRIPE_API_VERSION = "2026-08-26.dahlia"

#: O voo de uma chamada ao Stripe tem teto escrito. No default do SDK (80 s por leitura,
#: duas retentativas) o pior caso passava de 4 min, mais que a janela de voo da
#: recuperação da venda do balcão. A retentativa repete a mesma ``Idempotency-Key``.
STRIPE_TIMEOUT_SECONDS = (5, 25)  # (conexão, leitura)
STRIPE_MAX_NETWORK_RETRIES = 1
#: Pior caso, retentativa incluída: cada tentativa até conectar e ler, mais a espera máxima
#: do SDK entre elas (5 s, ``HTTPClient.MAX_DELAY``). A leitura conta o silêncio entre
#: pacotes; a resposta do Stripe é um JSON pequeno, que chega de uma vez.
STRIPE_FLIGHT_SECONDS = (STRIPE_MAX_NETWORK_RETRIES + 1) * sum(STRIPE_TIMEOUT_SECONDS) + STRIPE_MAX_NETWORK_RETRIES * 5


@cache
def _stripe_http_client(stripe):
    """O cliente HTTP do SDK com os tempos acima, um por processo; cada tentativa entra na recusa em série (#3960)."""
    from shopman.shop.services.observability import observe_provider_response

    class ObservedClient(stripe.RequestsClient):
        def request(self, method, url, headers, post_data=None):
            content, status_code, response_headers = super().request(method, url, headers, post_data)
            observe_provider_response("stripe", status_code)
            return content, status_code, response_headers

    return ObservedClient(timeout=STRIPE_TIMEOUT_SECONDS, verify_ssl_certs=stripe.verify_ssl_certs, proxy=stripe.proxy)


def _get_stripe():
    """Lazy import of stripe SDK.

    ⚠️ Sem ``secret_key`` isto levanta ANTES de qualquer chamada de rede. É o
    contrário do que o simulador fazia: faltando gateway, o certo é o pedido
    parar com erro visível (``payment.initiate`` grava o erro e o
    acompanhamento mostra o degrau de falha), nunca seguir em frente. Falhar
    aqui também evita que a suíte tente falar com api.stripe.com por acidente.
    """
    try:
        import stripe
    except ImportError as err:
        raise ImportError(
            "stripe package is required. Install with: pip install stripe"
        ) from err
    config = _get_config()
    secret_key = str(config.get("secret_key") or "").strip()
    if not secret_key:
        raise StripeNotConfigured(
            "Cartão está apontado para o Stripe, mas STRIPE_SECRET_KEY está vazia. "
            "Configure a credencial (sk_test_ no alpha, sk_live_ em produção)."
        )
    stripe.api_key = secret_key
    stripe.api_version = STRIPE_API_VERSION
    stripe.default_http_client = _stripe_http_client(stripe)
    stripe.max_network_retries = STRIPE_MAX_NETWORK_RETRIES
    return stripe


def test_mode() -> bool:
    """O Stripe configurado está em modo de TESTE?

    A verdade vem da própria chave (``pk_test_``/``sk_test_``), nunca de
    ``DEBUG`` nem de uma flag manual: flag manual é exatamente o tipo de coisa
    que vaza para produção. Chave ``live`` — ou ausente — responde ``False``.
    """
    config = _get_config()
    publishable = str(config.get("publishable_key") or "").strip()
    secret = str(config.get("secret_key") or "").strip()
    if not publishable and not secret:
        return False
    # Qualquer lado em `live` derruba o modo de teste: uma configuração
    # meio-a-meio é erro, e na dúvida a resposta segura é "isto é produção".
    if publishable.startswith("pk_live_") or secret.startswith("sk_live_"):
        return False
    return publishable.startswith("pk_test_") or secret.startswith("sk_test_")


def provenance_metadata(*, test: bool) -> dict[str, str]:
    """A marca de proveniência da cobrança: chave de teste não é dinheiro.

    Irmão exato da Efí homologação. Com ``sk_test_``/``pk_test_`` o Stripe
    autoriza e captura cartões de teste (``4242…``) pelo caminho real inteiro, e
    é para isso que o alpha usa a chave de teste — mas nenhum real entra. Sem a
    marca, essas capturas entravam no fechamento, no B.I. e na conciliação como
    receita. A classificação vem da CHAVE (``test_mode``), nunca do webhook.
    """
    from shopman.shop.services.payment_provenance import provenance_stamp

    return provenance_stamp(environment="test" if test else "live", simulated=test)


def create_intent(
    *,
    order_ref: str,
    amount_q: int,
    currency: str = "BRL",
    method: str = "card",
    metadata: dict | None = None,
    **config,
) -> PaymentIntent:
    """Create a Stripe Checkout Session + persist via PaymentService.

    Returns a `PaymentIntent` whose `metadata["checkout_url"]` is the Stripe-hosted
    URL the client must be redirected to. `gateway_id` is the Checkout Session id
    (`cs_...`); the actual `payment_intent` id is filled in later by the webhook.
    """
    from shopman.payman import PaymentService

    metadata = metadata or {}
    idempotency_key = config.get("idempotency_key") or metadata.get("idempotency_key", "")
    stripe_config = _get_config()
    stripe_currency = currency.lower()

    # ⚠️ Credencial ANTES de escrever no Payman. Enquanto a ordem era a inversa,
    # um deploy sem `STRIPE_SECRET_KEY` criava a linha de cobrança, falhava ao
    # falar com o Stripe e deixava um intent órfão — que a recuperação de
    # `payment.initiate` (`_existing_active_intent`) então adotava como se fosse
    # boa, limpando o erro do pedido. Cobrança que o gateway nunca viu não pode
    # virar a cobrança do pedido.
    stripe = _get_stripe()

    # Toda sessão hospedada tem prazo, e o prazo é UM: o mesmo instante vai
    # para o Payman (agenda o `payment.timeout` e aparece na tela como "vale
    # até …") e para o Stripe, logo abaixo. Sem mandar, o Stripe expirava a
    # sessão em 24 h por conta própria e a casa não sabia — o pedido ficava
    # aberto, o estoque preso, e o cliente ligava dizendo que "o link parou de
    # funcionar".
    #
    # - LINK: a janela do link e o corte do atendimento chegam prontos pelo
    #   `_adapter_config`; aqui só se fecha o `min(agora + janela, corte)`.
    # - CARTÃO da loja online: a janela de pagamento do canal
    #   (`card_timeout_minutes`, a mesma do Pix), presa ao piso de 30 min do
    #   Stripe. Sem prazo, o cartão recusado ou abandonado deixava o pedido
    #   "Novo" para sempre e o estoque preso pelo hold: a "rede" da
    #   reconciliação só age quando o gateway diz pago ou autorizado, e um
    #   gateway dizendo "pendente" não cancelava nada (beta 06/11, F2).
    if method == "link":
        expires_at = link_expires_at(
            timeout_minutes=config.get("link_timeout_minutes"),
            expires_by=config.get("link_expires_by"),
        )
    else:
        from shopman.shop.config import ChannelConfig

        expires_at = link_expires_at(
            timeout_minutes=config.get("card_timeout_minutes") or ChannelConfig.Payment.timeout_minutes,
        )

    provenance = provenance_metadata(test=test_mode())
    started_at = timezone.now()
    db_intent = PaymentService.create_intent(
        order_ref=order_ref,
        amount_q=amount_q,
        # ⚠️ O MÉTODO É O QUE O CHAMADOR PEDIU, não "card" cravado. O literal
        # aqui era invisível enquanto só o cartão da loja usava este adapter; com
        # o LINK do balcão apontando para cá, ele gravava a cobrança do link como
        # `card` e a distinção morria no Payman, no fechamento do dia e no B.I.
        #
        # `payment_method_types=["card"]` logo abaixo continua "card" de
        # propósito: aquilo é vocabulário do STRIPE (o instrumento que a sessão
        # aceita), e vocabulário de terceiro morre na porta de entrada. O nosso
        # `method` diz de que forma a CASA está cobrando.
        method=method,
        gateway="stripe",
        gateway_data={**metadata, **provenance},
        expires_at=expires_at,
        idempotency_key=idempotency_key,
    )
    if db_intent.gateway_id and db_intent.gateway_data.get("checkout_url"):
        return _intent_from_db(db_intent, currency=currency)

    # RETOMADA: a linha é anterior a esta chamada (mesma chave, o Payman devolveu
    # a da 1ª tentativa, que não chegou a gravar a sessão). O Stripe recusa a
    # mesma chave com parâmetros diferentes, e o prazo é o que o Payman guardou:
    # recalcular aqui fazia a retomada cair e abria dois relógios. Com o prazo
    # gravado, a chamada repete a 1ª e o Stripe devolve a MESMA sessão. Se o que
    # resta não cabe mais no piso do Stripe com a folga, não há o que retomar: a
    # linha se cancela, a geração morre e a próxima tentativa sai com a chave g+1
    # (`payment._burned_intent_generations`).
    if db_intent.created_at < started_at and db_intent.expires_at:
        expires_at = db_intent.expires_at
        if expires_at - timezone.now() < LINK_TTL_MIN:
            PaymentService.cancel(db_intent.ref, reason="stripe_resume_expired")
            logger.warning(
                "stripe.resume_burned intent=%s order=%s expires_at=%s",
                db_intent.ref, order_ref, expires_at.isoformat(),
            )
            raise StripeResumeExpired(
                "A cobrança anterior venceu antes de ficar pronta. Tente de novo para gerar outra."
            )

    create_options = {"idempotency_key": idempotency_key} if idempotency_key else {}
    # `expires_at` é o nome do Stripe para o mesmo instante (epoch, em
    # segundos). Vocabulário de terceiro, na porta de saída.
    create_options["expires_at"] = link_expires_at_epoch(expires_at)
    session = stripe.checkout.Session.create(
        mode="payment",
        payment_method_types=["card"],
        line_items=[{
            "price_data": {
                "currency": stripe_currency,
                "product_data": {"name": f"Pedido {order_ref}"},
                "unit_amount": amount_q,
            },
            "quantity": 1,
        }],
        success_url=_storefront_absolute(
            storefront_links.path_order_tracking(order_ref), stripe_config,
        ),
        cancel_url=_storefront_absolute(
            # PAYMENT-TRACKING-MERGE: cancelar no Stripe volta para o próprio
            # acompanhamento (onde o cartão é oferecido inline), não para uma tela.
            storefront_links.path_order_tracking(order_ref), stripe_config,
        ),
        metadata={
            "shopman_ref": db_intent.ref,
            "order_ref": order_ref,
            **metadata,
        },
        payment_intent_data={
            "capture_method": config.get("capture_method", "manual"),
            "metadata": {
                "shopman_ref": db_intent.ref,
                "order_ref": order_ref,
            },
        },
        **create_options,
    )

    db_intent.gateway_id = session.id
    db_intent.gateway_data = {
        **metadata,
        **provenance,
        "checkout_session_id": session.id,
        "checkout_url": session.url,
    }
    db_intent.save(update_fields=["gateway_id", "gateway_data"])

    return PaymentIntent(
        intent_ref=db_intent.ref,
        status="pending",
        amount_q=amount_q,
        currency=currency,
        expires_at=expires_at,
        gateway_id=session.id,
        metadata={"checkout_url": session.url},
    )


def _intent_from_db(intent, *, currency: str = "BRL") -> PaymentIntent:
    gateway_data = dict(intent.gateway_data or {})
    return PaymentIntent(
        intent_ref=intent.ref,
        status=intent.status,
        amount_q=intent.amount_q,
        currency=currency or intent.currency,
        expires_at=intent.expires_at,
        gateway_id=intent.gateway_id,
        metadata={"checkout_url": gateway_data.get("checkout_url", "")},
    )


def capture(
    intent_ref: str,
    *,
    amount_q: int | None = None,
    **config,
) -> PaymentResult:
    """Capture a Stripe PaymentIntent.

    For capture_method="automatic", payment is already captured.
    For capture_method="manual", calls stripe.PaymentIntent.capture().
    """
    from shopman.payman import PaymentError, PaymentService

    try:
        intent = PaymentService.get(intent_ref)
    except PaymentError as e:
        return PaymentResult(success=False, error_code=e.code, message=e.message)

    stripe = _get_stripe()

    # ⚠️ Capturar exige o ``pi_...``, e o ``gateway_id`` só vira ``pi_`` quando o
    # webhook ``checkout.session.completed`` chega para promovê-lo. Enquanto ele
    # não chega (ou não chega nunca — endpoint errado no painel), o id guardado é
    # a Checkout Session, e capturar com ele falha. A reconciliação existe
    # justamente para o caso do webhook perdido, então ela não pode depender dele.
    payment_intent_id = gateway_payment_intent_id(intent_ref) or intent.gateway_id
    if payment_intent_id and payment_intent_id != intent.gateway_id:
        # Não é silêncio deliberado: sem a promoção, a captura logo abaixo sai
        # com o id da Checkout Session e o Stripe recusa — o dinheiro fica
        # autorizado e não capturado. Em `logger.debug` isso nunca saiu do
        # processo (o nível padrão do deploy é INFO), então a causa da captura
        # recusada morria aqui. O fallback continua; ele só passou a gritar.
        try:
            intent.gateway_id = payment_intent_id
            intent.save(update_fields=["gateway_id"])
        except Exception:
            logger.warning(
                "stripe.capture_gateway_id_promotion_failed intent=%s", intent_ref, exc_info=True
            )

    try:
        capture_params = {}
        if amount_q is not None:
            capture_params["amount_to_capture"] = amount_q

        # Já capturado no Stripe e não no Payman é divergência a RECONCILIAR, não
        # a recobrar: mandar ``capture`` de novo devolve erro do provedor, e o
        # erro fazia a reconciliação desistir de um pedido efetivamente pago.
        # `expand=latest_charge`: é na cobrança que a Stripe diz se o cartão foi
        # crédito ou débito (`payment_method_details.card.funding`) — o cliente
        # escolhe lá, no Checkout, e a NFC-e precisa do código certo (03/04).
        stripe_intent = stripe.PaymentIntent.retrieve(
            payment_intent_id, expand=["latest_charge"],
        )
        if str(getattr(stripe_intent, "status", "") or "") != "succeeded":
            stripe_intent = stripe.PaymentIntent.capture(
                payment_intent_id,
                expand=["latest_charge"],
                **capture_params,
            )
        card_funding = _card_funding(stripe_intent)

        # ⚠️ O Payman só captura o que está `authorized`, e o degrau de
        # autorização é do webhook. Com `capture_method="automatic"` (o link) o
        # Stripe vai direto a `succeeded`; se o webhook não chega — endpoint
        # errado no painel, ou nunca cadastrado — o intent fica `pending` e a
        # reconciliação, que existe para ESSE caso, morria aqui com
        # `invalid_transition`: gateway pago, casa "aguardando", para sempre.
        #
        # E não é `authorize` + `capture`: `authorize` recusa intent VENCIDO
        # (`intent_expired`), e quem chega aqui atrasado chega justamente depois
        # do prazo — o cliente pagou dentro dele (o Stripe fecha a sessão no
        # mesmo instante que o nosso), só a casa ficou sabendo tarde. O verbo
        # certo é o snapshot do gateway: `reconcile_gateway_status` leva o
        # intent de `pending` a `captured` com a transação, sem inventar um
        # "agora" para a autorização.
        if str(intent.status) == "pending":
            captured_q = int(getattr(stripe_intent, "amount_received", 0) or 0) or intent.amount_q
            PaymentService.reconcile_gateway_status(
                intent_ref,
                gateway_status="captured",
                captured_q=captured_q,
                gateway_id=stripe_intent.id,
                capture_gateway_id=_charge_id(stripe_intent),
            )
            return PaymentResult(
                success=True,
                transaction_id=_charge_id(stripe_intent),
                amount_q=PaymentService.captured_total(intent_ref),
                card_funding=card_funding,
            )

        txn = PaymentService.capture(
            intent_ref,
            amount_q=amount_q,
            gateway_id=stripe_intent.id,
        )

        return PaymentResult(
            success=True,
            transaction_id=_charge_id(stripe_intent),
            amount_q=txn.amount_q,
            card_funding=card_funding,
        )
    except Exception as e:
        logger.exception("Stripe capture error for %s", intent_ref)
        return PaymentResult(
            success=False,
            error_code="stripe_error",
            message=str(e),
        )



_CARD_FUNDINGS = frozenset({"credit", "debit", "prepaid", "unknown"})


def _charge_id(stripe_intent) -> str:
    """O id da cobrança, com `latest_charge` expandido (objeto) ou não (string)."""
    charge = getattr(stripe_intent, "latest_charge", None)
    if charge is None:
        return ""
    if isinstance(charge, str):
        return charge
    return str(getattr(charge, "id", "") or "")


def _card_funding(stripe_intent) -> str | None:
    """"credit" | "debit" | "prepaid" | "unknown" da cobrança expandida; `None` se
    a Stripe não disse (charge não expandida, meio que não é cartão, mock)."""
    charge = getattr(stripe_intent, "latest_charge", None)
    if charge is None or isinstance(charge, str):
        return None
    details = getattr(charge, "payment_method_details", None)
    card = getattr(details, "card", None) if details is not None else None
    if card is None and isinstance(details, dict):
        card = details.get("card")
    funding = getattr(card, "funding", None) if card is not None and not isinstance(card, dict) else (card or {}).get("funding") if isinstance(card, dict) else None
    value = str(funding).strip().lower() if isinstance(funding, str) else ""
    return value if value in _CARD_FUNDINGS else None

def refund(
    intent_ref: str,
    *,
    amount_q: int | None = None,
    reason: str = "",
    idempotency_key: str = "",
    **config,
) -> PaymentResult:
    """Process refund via Stripe + PaymentService.

    ``idempotency_key`` é repassado ao Stripe (``Refund.create`` é idempotente
    por essa chave), então um retry devolve o MESMO refund em vez de criar um
    segundo — e o id estável volta como gateway_id p/ o Payman.
    """
    from shopman.payman import PaymentError, PaymentService
    from shopman.payman.models import PaymentIntent as PaymanIntent

    try:
        intent = PaymentService.get(intent_ref)
    except PaymentError as e:
        return PaymentResult(success=False, error_code=e.code, message=e.message)

    stripe = _get_stripe()

    try:
        refund_params = {"payment_intent": intent.gateway_id}
        if amount_q is not None:
            refund_params["amount"] = amount_q
        if reason:
            refund_params["reason"] = "requested_by_customer"
        if idempotency_key:
            refund_params["idempotency_key"] = idempotency_key

        stripe_refund = stripe.Refund.create(**refund_params)

        refund_amount = stripe_refund.amount
        try:
            with transaction.atomic():
                # Trava o intent: o `charge.refunded` concorrente espera, e a
                # pergunta "o webhook já lançou este estorno?" vale até o fim.
                list(PaymanIntent.objects.select_for_update().filter(ref=intent_ref).values_list("pk", flat=True))
                if _refund_recorded_by_webhook(intent_ref, stripe_refund, refund_amount):
                    # Corrida normal: o `charge.refunded` chegou antes da resposta
                    # do `Refund.create` e a reconciliação já lançou ESTE estorno.
                    # Lançar de novo contaria o mesmo dinheiro duas vezes (estorno
                    # parcial) ou abriria alerta falso de divergência (total).
                    logger.info(
                        "payment_stripe.refund: refund %s already recorded by charge.refunded intent=%s",
                        stripe_refund.id, intent_ref,
                    )
                else:
                    PaymentService.refund(
                        intent_ref,
                        amount_q=refund_amount,
                        reason=reason,
                        gateway_id=stripe_refund.id,
                    )
        except PaymentError as exc:
            # O dinheiro JÁ saiu no gateway. Sem o registro local, o Payman
            # continua mostrando saldo reembolsável e um trigger futuro faria
            # um SEGUNDO refund real — falha tem que ser visível, nunca muda.
            logger.error(
                "payment_stripe.refund: gateway devolveu %sq mas o registro local falhou (%s) intent=%s",
                refund_amount, exc, intent_ref,
            )
            from shopman.shop.services.observability import create_operator_alert

            create_operator_alert(
                type="payment_ledger_drift",
                severity="critical",
                message=(
                    f"Refund Stripe de {refund_amount} centavos executado no gateway "
                    f"mas NÃO registrado no Payman (intent {intent_ref}). "
                    "Conciliar manualmente antes de qualquer novo estorno."
                ),
                dedupe_key=f"refund_drift:{intent_ref}",
                intent_ref=intent_ref,
                gateway_refund_id=stripe_refund.id,
            )

        return PaymentResult(
            success=True,
            transaction_id=stripe_refund.id,
            amount_q=refund_amount,
        )
    except Exception as e:
        logger.exception("Stripe refund error for %s", intent_ref)
        return PaymentResult(
            success=False,
            error_code="stripe_error",
            message=str(e),
        )


def _refund_recorded_by_webhook(intent_ref: str, stripe_refund, refund_amount) -> bool:
    """O estorno que o gateway acabou de devolver já está no Payman pelo webhook?

    O ``charge.refunded`` pode chegar antes da resposta do ``Refund.create``. A
    reconciliação lança o delta com o id da cobrança (``ch_``), e o ``refund`` local
    com o id do estorno (``re_``) encontra o saldo zerado. É o MESMO dinheiro: o
    estorno é reconhecido pelo ``re_`` ou por uma linha de reconciliação da mesma
    cobrança com o mesmo valor. Qualquer outra forma segue como divergência.
    """
    from shopman.payman.models import PaymentTransaction

    refunds = PaymentTransaction.objects.filter(intent__ref=intent_ref, type=PaymentTransaction.Type.REFUND)
    refund_id = str(getattr(stripe_refund, "id", "") or "")
    if refund_id and refunds.filter(gateway_id=refund_id).exists():
        return True
    charge_id = getattr(stripe_refund, "charge", None)
    charge_id = str(getattr(charge_id, "id", charge_id) or "") if charge_id is not None else ""
    if not charge_id.startswith("ch_") or not isinstance(refund_amount, int):
        return False
    candidates = refunds.filter(gateway_id=charge_id, amount_q=refund_amount, reason="gateway_reconciliation")
    # Um estorno anterior da mesma cobrança, de mesmo valor (feito no painel, por
    # exemplo), não é este: a linha do webhook deste nasce depois do `created` dele.
    created = getattr(stripe_refund, "created", None)
    if isinstance(created, int) and not isinstance(created, bool):
        since = datetime.fromtimestamp(created, tz=UTC) - _REFUND_CLOCK_SKEW
        candidates = candidates.filter(created_at__gte=since)
    return candidates.exists()


#: Folga de relógio entre o `created` do estorno no Stripe e o nosso `created_at`.
_REFUND_CLOCK_SKEW = timedelta(seconds=30)


#: Estado local em que a transição pedida **já aconteceu**: a segunda tentativa
#: não tem o que fazer, e isso não é divergência. O Stripe entrega webhook
#: repetido e fora de ordem por contrato, e ``checkout.session.completed`` e
#: ``payment_intent.succeeded`` descrevem o MESMO dinheiro — alertar aqui seria
#: alarme falso em toda venda de cartão, e alarme falso é como um alerta
#: verdadeiro morre.
_ALREADY_SETTLED_STATUSES = {
    "authorize": {"authorized", "captured", "refunded"},
    "capture": {"captured", "refunded"},
    "fail": {"failed", "cancelled"},
    "cancel": {"cancelled"},
}


def _local_intent(intent_ref: str):
    """O intent do Payman, ou ``None`` quando ele não existe."""
    from shopman.payman import PaymentError, PaymentService

    try:
        return PaymentService.get(intent_ref)
    except PaymentError:  # silêncio-deliberado: ``None`` é "o intent não existe", contrato da função
        return None


def _record_ledger_drift(operation: str, intent_ref: str, exc, **context) -> bool:
    """O Stripe moveu o dinheiro e o Payman não acompanhou.

    Devolve ``True`` quando isto era divergência de verdade (alerta aberto) e
    ``False`` quando a transição pedida já estava feita.

    Este é o irmão calado de ``handle_webhook_event`` no ``charge.refunded``,
    que desde sempre chamou ``record_payment_reconciliation_failure``: dinheiro
    SAINDO alertava, dinheiro ENTRANDO era ``except PaymentError: pass``. O
    cartão era cobrado, o pedido continuava pendente e ninguém ficava sabendo —
    a forma exata do incidente E54.

    Não levanta: quem chama é o handler do webhook, e derrubá-lo faria o Stripe
    reentregar o mesmo evento contra o mesmo defeito. O contrato é o da casa —
    falhar GRITANDO, com alerta aberto no Gestor até alguém conciliar.
    """
    from shopman.shop.services import observability

    intent = _local_intent(intent_ref)
    local_status = str(getattr(intent, "status", "") or "")
    if local_status in _ALREADY_SETTLED_STATUSES.get(operation, set()):
        observability.operational_event(
            "stripe.ledger_already_settled",
            operation=operation,
            intent_ref=intent_ref,
            local_status=local_status,
            **context,
        )
        return False

    logger.error(
        "stripe.ledger_drift operation=%s intent=%s local_status=%s code=%s",
        operation,
        intent_ref,
        local_status or "-",
        getattr(exc, "code", ""),
        exc_info=True,
    )
    observability.record_payment_reconciliation_failure(
        gateway="stripe",
        intent_ref=intent_ref,
        order_ref=str(getattr(intent, "order_ref", "") or ""),
        code=getattr(exc, "code", "") or exc.__class__.__name__,
        context={**(getattr(exc, "context", None) or {}), "operation": operation, **context},
        exc=exc,
    )
    return True


def cancel(intent_ref: str, **config) -> PaymentResult:
    """Cancel a Stripe PaymentIntent + PaymentService."""
    from shopman.payman import PaymentError, PaymentService

    try:
        intent = PaymentService.get(intent_ref)
    except PaymentError:
        return PaymentResult(
            success=False,
            error_code="intent_not_found",
            message="Intent não encontrado",
        )

    # Sem `gateway_id` e sem sessão gravada, o Stripe nunca devolveu nada desta
    # cobrança (o `Session.create` caiu antes de a linha ganhar o id): não há o
    # que anular lá. Chamar o Stripe com id vazio era recusado, e a linha ficava
    # `pending` para sempre, uma cobrança zumbi que nenhum gateway conhece.
    has_reference = bool(
        str(intent.gateway_id or "") or (intent.gateway_data or {}).get("checkout_session_id")
    )
    stripe = _get_stripe() if has_reference else None

    try:
        if stripe is not None:
            _void_on_stripe(stripe, intent)
        else:
            logger.warning("stripe.cancel_without_gateway_reference intent=%s: só a baixa local", intent_ref)

        # A cobrança JÁ morreu no Stripe. Sem a baixa local, o Payman segue com
        # um intent de pé para um pedido que ninguém mais pode pagar, e o
        # `success=True` abaixo jurava que os dois lados estavam alinhados.
        if config.get("persist_local", True):
            try:
                PaymentService.cancel(intent_ref, reason=str(config.get("reason") or ""))
            except PaymentError as exc:
                _record_ledger_drift("cancel", intent_ref, exc)

        return PaymentResult(success=True)
    except Exception as e:
        logger.warning("Stripe cancel failed for %s: %s", intent_ref, e, exc_info=True)
        return PaymentResult(
            success=False,
            error_code="stripe_error",
            message=str(e),
        )


def _void_on_stripe(stripe, intent) -> None:
    """Mata a cobrança no Stripe, qualquer que seja o degrau em que ela está.

    ⚠️ Antes do webhook ``checkout.session.completed``, o ``gateway_id`` do
    Payman é a Checkout Session (``cs_...``), não um PaymentIntent. Chamar
    ``PaymentIntent.cancel("cs_...")`` era recusado pelo Stripe, o pedido era
    dado como cancelado e a página de pagamento continuava aberta por 24 h: o
    cliente ainda concluía o cartão e a autorização ficava retida até vencer.

    - ``pi_...``: cancela o PaymentIntent (anula a autorização).
    - sessão ``open``: EXPIRA a sessão — ninguém mais conclui aquele checkout.
    - sessão ``expired``: nada a fazer, já está morta.
    - sessão ``complete``: o cliente concluiu; cancela o PaymentIntent dela.

    Qualquer recusa sobe como exceção: quem chama não pode jurar cancelamento.
    """
    gateway_id = str(intent.gateway_id or "")
    if gateway_id.startswith("pi_"):
        stripe.PaymentIntent.cancel(gateway_id)
        return

    session_id = str((intent.gateway_data or {}).get("checkout_session_id") or "")
    session_id = session_id or (gateway_id if gateway_id.startswith("cs_") else "")
    if not session_id:
        stripe.PaymentIntent.cancel(gateway_id)
        return

    session = stripe.checkout.Session.retrieve(session_id)
    if str(getattr(session, "status", "") or "") == "open":
        try:
            stripe.checkout.Session.expire(session_id)
            return
        except Exception:
            # O cliente pode ter concluído entre a leitura e o expire: a sessão
            # deixou de estar aberta. Relê e segue para anular o que nasceu.
            logger.warning("stripe.checkout_session_expire_failed session=%s", session_id, exc_info=True)
            session = stripe.checkout.Session.retrieve(session_id)
    if str(getattr(session, "status", "") or "") == "expired":
        return

    payment_intent_id = _stripe_object_id(getattr(session, "payment_intent", None))
    if not payment_intent_id:
        raise RuntimeError(
            f"Checkout Session {session_id} sem PaymentIntent e fora do estado aberto "
            f"(status={getattr(session, 'status', '')!s}); nada a anular."
        )
    stripe.PaymentIntent.cancel(payment_intent_id)


def get_status(intent_ref: str, **config) -> dict:
    """
    Get payment status from PaymentService (source of truth).

    Returns:
        {"intent_ref": str, "status": str, "amount_q": int,
         "captured_q": int, "refunded_q": int, "currency": str}
    """
    from shopman.payman import PaymentError, PaymentService

    try:
        intent = PaymentService.get(intent_ref)
        captured_q = PaymentService.captured_total(intent_ref)
        refunded_q = PaymentService.refunded_total(intent_ref)

        return {
            "intent_ref": intent_ref,
            "status": intent.status,
            "amount_q": intent.amount_q,
            "captured_q": captured_q,
            "refunded_q": refunded_q,
            "currency": intent.currency,
        }
    except PaymentError:  # silêncio-deliberado: intent inexistente; o status "not_found" é o sinal ao chamador
        return {
            "intent_ref": intent_ref,
            "status": "not_found",
            "amount_q": 0,
            "captured_q": 0,
            "refunded_q": 0,
            "currency": "",
        }


def check_gateway_status(intent_ref: str) -> str:
    """O que o STRIPE diz sobre este intent? LEITURA pura, sem efeito colateral.

    Mesmo contrato de ``payment_efi.check_gateway_status``, com um degrau a mais
    que só o cartão tem: ``authorized``. Devolve ``captured``, ``authorized``,
    ``declined``, ``pending``, ``cancelled``, ``not_found`` ou ``error``.

    ``declined`` é a sessão aberta cujo último cartão foi RECUSADO
    (``requires_payment_method`` com ``last_payment_error``): para o timeout
    vale o mesmo que ``pending`` (não há pagamento), e para o acompanhamento é
    o que permite dizer ao cliente que o cartão não passou.

    ⚠️ **Este verbo existia na Efí e no mock, e não existia aqui.** Sem ele,
    NADA no sistema jamais perguntava ao Stripe: ``get_status`` lê o Payman, o
    webhook é a única escrita, e ``reconcile_payments`` também só lê o Payman.
    Webhook perdido (endpoint errado no painel, segredo de outro ambiente, 400
    na assinatura) virava dano permanente — o cliente pagava, voltava para o
    acompanhamento e continuava lendo "Pagar com cartão", para sempre. E o
    guard de timeout, sem ninguém a quem perguntar, respondia ``unpaid`` para
    cartão por construção, autorizando o cancelamento de um pedido pago.

    ``authorized`` é degrau próprio porque ``capture_method="manual"`` é o
    padrão da casa: o Stripe segura o dinheiro em ``requires_capture`` até
    alguém capturar. Achatar isso em ``pending`` diria "não pagou" sobre quem
    pagou; achatar em ``captured`` diria que o dinheiro entrou antes de entrar.

    ``not_found`` e ``error`` seguem sendo respostas DIFERENTES: intent que
    nunca existiu é ausência de pagamento (cancelar é certo), gateway mudo é
    incerteza (esperar é certo).
    """
    from shopman.payman import PaymentError, PaymentService

    try:
        intent = PaymentService.get(intent_ref)
    except PaymentError:  # silêncio-deliberado: intent que nunca existiu é "not_found", resposta própria (docstring)
        return "not_found"

    gateway_id = str(intent.gateway_id or "")
    session_id = str((intent.gateway_data or {}).get("checkout_session_id") or "")

    try:
        stripe = _get_stripe()
    except (StripeNotConfigured, ImportError):
        # Sem credencial não se responde "não pagou": responde-se "não sei".
        logger.warning("stripe.check_gateway_status_unconfigured intent=%s", intent_ref)
        return "error"

    try:
        payment_intent_id = gateway_id if gateway_id.startswith("pi_") else ""
        if not payment_intent_id:
            # Antes do webhook o ``gateway_id`` ainda é a Checkout Session; é ela
            # quem sabe qual PaymentIntent nasceu do checkout.
            lookup_session = session_id or (gateway_id if gateway_id.startswith("cs_") else "")
            if not lookup_session:
                return "not_found"
            session = stripe.checkout.Session.retrieve(lookup_session)
            if str(getattr(session, "status", "") or "") == "expired":
                return "cancelled"
            payment_intent_id = _stripe_object_id(getattr(session, "payment_intent", None))
            if not payment_intent_id:
                # Sessão aberta, cliente ainda não concluiu: não há cobrança.
                return "pending"

        stripe_intent = stripe.PaymentIntent.retrieve(payment_intent_id)
    except Exception as e:
        logger.warning("stripe.check_gateway_status_failed intent=%s: %s", intent_ref, e)
        return "error"

    status = str(getattr(stripe_intent, "status", "") or "")
    if status == "succeeded" or int(getattr(stripe_intent, "amount_received", 0) or 0) > 0:
        return "captured"
    if status == "requires_capture":
        return "authorized"
    if status == "canceled":
        return "cancelled"
    if status == "requires_payment_method" and getattr(stripe_intent, "last_payment_error", None):
        return "declined"
    if status in {
        "requires_payment_method",
        "requires_confirmation",
        "requires_action",
        "processing",
    }:
        return "pending"
    # Status novo do provedor: incerteza, e incerteza espera.
    logger.warning("stripe.check_gateway_status_unknown intent=%s status=%s", intent_ref, status)
    return "error"


def _record_decline_on_order(intent_ref: str, *, code: str) -> None:
    """Leva a recusa do cartão ao pedido, para o acompanhamento dizer que não passou."""
    try:
        from shopman.orderman.models import Order
        from shopman.payman import PaymentService

        from shopman.shop.services.payment import record_card_decline

        intent = PaymentService.get(intent_ref)
        order = Order.objects.filter(ref=intent.order_ref).first()
        if order is not None:
            record_card_decline(order, code=code, intent_ref=intent_ref)
    # silêncio-deliberado: a recusa é aviso de tela; o webhook segue respondendo.
    except Exception:
        logger.warning("stripe.decline_record_failed intent=%s", intent_ref, exc_info=True)


def gateway_payment_intent_id(intent_ref: str) -> str:
    """O id do PaymentIntent no Stripe, resolvendo a Checkout Session se preciso.

    Existe para a reconciliação poder CAPTURAR uma autorização cujo webhook se
    perdeu: o ``gateway_id`` do Payman ainda pode ser o ``cs_...``, e capturar
    exige o ``pi_...``. Devolve string vazia quando não dá para resolver.
    """
    from shopman.payman import PaymentError, PaymentService

    try:
        intent = PaymentService.get(intent_ref)
    except PaymentError:  # silêncio-deliberado: vazio é "não dá para resolver", contrato da função (docstring)
        return ""

    gateway_id = str(intent.gateway_id or "")
    if gateway_id.startswith("pi_"):
        return gateway_id

    session_id = str((intent.gateway_data or {}).get("checkout_session_id") or "")
    lookup_session = session_id or (gateway_id if gateway_id.startswith("cs_") else "")
    if not lookup_session:
        return ""
    try:
        stripe = _get_stripe()
        session = stripe.checkout.Session.retrieve(lookup_session)
    except Exception as e:
        logger.warning("stripe.gateway_payment_intent_lookup_failed intent=%s: %s", intent_ref, e)
        return ""
    return _stripe_object_id(getattr(session, "payment_intent", None))


def construct_webhook_event(payload: bytes, sig_header: str):
    stripe = _get_stripe()
    stripe_config = _get_config()
    return stripe.Webhook.construct_event(
        payload, sig_header, stripe_config.get("webhook_secret"),
    )


def webhook_event_key(event, payload: bytes) -> str:
    from shopman.shop.services.webhook_idempotency import stable_webhook_key

    event_id = getattr(event, "id", "")
    if isinstance(event_id, str) and event_id.strip():
        return f"event:{stable_webhook_key(event_id.strip())}"
    return f"payload:{stable_webhook_key(payload)}"


# ══════════════════════════════════════════════════════════════════════
# Disputas (chargeback)
# ══════════════════════════════════════════════════════════════════════

# Os cinco eventos de disputa do Stripe. Todos chegam pelo MESMO endpoint e
# passam pelo mesmo dedupe durável por `event.id`
# (`shopman/shop/services/webhook_idempotency.py`), então cada um pode chegar
# repetido e fora de ordem.
DISPUTE_EVENT_TYPES = frozenset({
    "charge.dispute.created",
    "charge.dispute.updated",
    "charge.dispute.closed",
    "charge.dispute.funds_withdrawn",
    "charge.dispute.funds_reinstated",
})

# `Dispute.status` (https://docs.stripe.com/api/disputes/object). Terminal =
# a disputa acabou; o valor não muda mais.
_DISPUTE_LOST_STATUSES = frozenset({"lost"})
_DISPUTE_TERMINAL_STATUSES = frozenset({"lost", "won", "warning_closed", "prevented"})


def _stripe_object_id(value) -> str:
    """Id de um campo expandível do Stripe (string crua ou objeto com `.id`)."""
    if not value:
        return ""
    if isinstance(value, str):
        return value.strip()
    nested = getattr(value, "id", None)
    if nested is None and isinstance(value, dict):
        nested = value.get("id")
    return str(nested or "").strip()


def _resolve_disputed_intent(dispute):
    """Acha o intent local da disputa pelo id que o Payman guarda.

    O `gateway_id` do intent é o `payment_intent` do Stripe — promovido a
    partir do id da Checkout Session quando `checkout.session.completed`
    chega. A `charge` entra como segunda tentativa para a janela em que a
    promoção não aconteceu.
    """
    from shopman.payman import PaymentService

    for candidate in (
        getattr(dispute, "payment_intent", None),
        getattr(dispute, "charge", None),
    ):
        gateway_id = _stripe_object_id(candidate)
        if not gateway_id:
            continue
        db_intent = PaymentService.get_by_gateway_id(gateway_id, gateway="stripe")
        if db_intent is not None:
            return db_intent
    return None


def _evidence_due_by(dispute) -> str:
    details = getattr(dispute, "evidence_details", None)
    due_by = getattr(details, "due_by", None)
    if due_by is None and isinstance(details, dict):
        due_by = details.get("due_by")
    if due_by in (None, ""):
        return ""
    try:
        return datetime.fromtimestamp(int(due_by), tz=UTC).isoformat()
    except (TypeError, ValueError, OSError, OverflowError):
        # O prazo para responder à disputa existe e não se lê: o alerta sai sem
        # a data, e quem responde pode perder o prazo do chargeback.
        logger.warning("stripe.dispute_due_by_unreadable due_by=%r", due_by)
        return ""


def handle_dispute_event(event) -> str:
    """Traduz um evento `charge.dispute.*` para o snapshot do Payman.

    **Só entra como chargeback o dinheiro que saiu e não volta mais.** O ciclo
    do Stripe tem três regimes distintos de dinheiro, e confundi-los é
    contabilizar prejuízo que não houve:

    * ``warning_needs_response`` / ``warning_under_review`` — *inquiry*: o
      emissor pergunta antes de abrir disputa formal e **nenhum dinheiro se
      move**. ``warning_closed`` encerra sem chargeback.
    * ``needs_response`` / ``under_review`` — disputa aberta. O Stripe retira o
      valor da conta (``charge.dispute.funds_withdrawn``), mas a retirada é
      **reversível**: ganhando, ``charge.dispute.funds_reinstated`` devolve.
    * ``won`` / ``prevented`` — acabou a favor da loja. **Não é chargeback.**
    * ``lost`` — acabou contra a loja. O dinheiro foi e não volta.

    Por isso a ``PaymentTransaction(CHARGEBACK)`` nasce **só em ``lost``**, e a
    razão é o formato do livro, não preferência: a transação é imutável e o
    snapshot de chargeback do ``reconcile_gateway_status`` é monotônico (total
    menor que o local levanta ``reconciliation_chargeback_mismatch``, ver
    ``packages/payman/shopman/payman/service.py``). Chargeback lançado não tem
    como ser desfeito — lançar na abertura deixaria a loja permanentemente mais
    pobre no livro toda vez que ela **ganhasse** a disputa.

    Enquanto a disputa está viva o valor em risco fica em
    ``intent.gateway_data["disputes"][<dispute_id>]``, que é contexto
    (reversível) e não livro, e o operador é avisado pelo alerta
    ``payment_disputed`` — a defesa tem prazo. ⚠️ A disputa **aberta** não
    aparece no relatório financeiro diário: o intent só entra no escopo do dia
    em que teve transação (ver ``build_financial_reconciliation``), e uma
    disputa aberta não cria transação nenhuma. O canal dela é o alerta; o do
    dinheiro é o chargeback, que cria transação e dispara
    ``intent_has_chargeback``.

    Entrega at-least-once e fora de ordem: o estado por disputa é guardado por
    id, o status terminal é **grudento** (um ``created`` atrasado não reabre
    disputa encerrada) e o valor mandado ao Payman é a soma cumulativa das
    disputas perdidas — reapresentar o mesmo ``closed`` dá delta zero.

    Returns:
        A ref do intent afetado, ou string vazia quando a disputa não mapeia
        para nenhum intent local.
    """
    from shopman.payman import PaymentError, PaymentService
    from shopman.payman import PaymentIntent as PaymanIntentModel

    dispute = event.data.object
    dispute_id = _stripe_object_id(dispute)
    event_type = str(getattr(event, "type", "") or "")
    db_intent = _resolve_disputed_intent(dispute)

    if db_intent is None or not dispute_id:
        logger.warning(
            "payment_stripe: disputa %s (%s) não mapeia para nenhum intent local — "
            "sem intent não há livro onde lançar",
            dispute_id or "?",
            event_type,
        )
        return ""

    incoming_status = str(getattr(dispute, "status", "") or "").strip()
    incoming_amount_q = int(getattr(dispute, "amount", 0) or 0)

    with transaction.atomic():
        # Lock da linha: dois eventos da mesma disputa (ou de duas disputas da
        # mesma cobrança) chegam por requests diferentes, e o merge do
        # `gateway_data` é read-modify-write.
        locked = PaymanIntentModel.objects.select_for_update().get(pk=db_intent.pk)
        gateway_data = dict(locked.gateway_data or {})
        disputes = dict(gateway_data.get("disputes") or {})
        stored = dict(disputes.get(dispute_id) or {})
        stored_status = str(stored.get("status") or "")

        status = incoming_status
        amount_q = incoming_amount_q or int(stored.get("amount_q") or 0)
        if stored_status in _DISPUTE_TERMINAL_STATUSES and status not in _DISPUTE_TERMINAL_STATUSES:
            # Fora de ordem: `created` chegando depois do `closed` não reabre
            # o que já terminou.
            status = stored_status
            amount_q = int(stored.get("amount_q") or amount_q)

        record = {
            "status": status,
            "amount_q": amount_q,
            "currency": str(getattr(dispute, "currency", "") or "").upper(),
            "reason": str(getattr(dispute, "reason", "") or ""),
            "charge_id": _stripe_object_id(getattr(dispute, "charge", None)),
            "evidence_due_by": _evidence_due_by(dispute) or str(stored.get("evidence_due_by") or ""),
            "funds_withdrawn": bool(stored.get("funds_withdrawn"))
            or event_type == "charge.dispute.funds_withdrawn",
            "funds_reinstated": bool(stored.get("funds_reinstated"))
            or event_type == "charge.dispute.funds_reinstated",
            "last_event": event_type,
            "updated_at": timezone.now().isoformat(),
        }
        disputes[dispute_id] = record
        gateway_data["disputes"] = disputes
        locked.gateway_data = gateway_data
        locked.save(update_fields=["gateway_data"])

        was_lost = stored_status in _DISPUTE_LOST_STATUSES
        is_lost = status in _DISPUTE_LOST_STATUSES

        if was_lost and not is_lost:
            # Reversão depois do lançamento (arbitragem ganha depois de
            # perdida). O livro é imutável: o chargeback lançado FICA, e a
            # correção é humana — dinheiro que volta por outra via.
            from shopman.shop.services import observability

            observability.create_operator_alert(
                type="payment_reconciliation_failed",
                severity="critical",
                message=(
                    f"Disputa {dispute_id} do intent {locked.ref} saiu de 'lost' para "
                    f"'{status}': o chargeback já lançado no Payman não é reversível. "
                    "Conciliar à mão com o extrato do Stripe."
                ),
                dedupe_key=f"dispute-reversal:{dispute_id}",
                intent_ref=locked.ref,
                order_ref=locked.order_ref,
            )

        lost_total_q = sum(
            int(item.get("amount_q") or 0)
            for item in disputes.values()
            if str(item.get("status") or "") in _DISPUTE_LOST_STATUSES
        )
        local_chargeback_q = PaymentService.chargeback_total(locked.ref)

        if lost_total_q > local_chargeback_q:
            captured_q = PaymentService.captured_total(locked.ref)
            refunded_q = PaymentService.refunded_total(locked.ref)
            try:
                PaymentService.reconcile_gateway_status(
                    locked.ref,
                    gateway_status="refunded" if refunded_q else "captured",
                    amount_q=locked.amount_q,
                    # Captura e reembolso vão com o total LOCAL de propósito: o
                    # evento de disputa não fala da cobrança, só do valor
                    # contestado. Passar o local deixa esses dois braços do
                    # snapshot em delta zero e mexe apenas no chargeback — e
                    # ainda satisfaz as guardas de soma do
                    # `_validate_gateway_snapshot`.
                    captured_q=captured_q,
                    refunded_q=refunded_q,
                    chargeback_q=lost_total_q,
                    gateway_id=locked.gateway_id,
                    chargeback_gateway_id=dispute_id,
                )
            except PaymentError as exc:
                logger.warning(
                    "Stripe dispute reconciliation drift intent=%s dispute=%s code=%s context=%s",
                    locked.ref,
                    dispute_id,
                    exc.code,
                    exc.context,
                )
                from shopman.shop.services import observability

                observability.record_payment_reconciliation_failure(
                    gateway="stripe",
                    intent_ref=locked.ref,
                    order_ref=locked.order_ref,
                    code=exc.code,
                    context={**(exc.context or {}), "dispute_id": dispute_id},
                    exc=exc,
                )
            else:
                _alert_dispute_lost(
                    intent_ref=locked.ref,
                    order_ref=locked.order_ref,
                    dispute_id=dispute_id,
                    amount_q=amount_q,
                )
        elif status and status not in _DISPUTE_TERMINAL_STATUSES:
            _alert_dispute_open(
                intent_ref=locked.ref,
                order_ref=locked.order_ref,
                dispute_id=dispute_id,
                amount_q=amount_q,
                evidence_due_by=record["evidence_due_by"],
            )

    from shopman.shop.services import observability

    observability.operational_event(
        "payment_dispute.received",
        gateway="stripe",
        event_type=event_type,
        dispute_id=dispute_id,
        intent_ref=db_intent.ref,
        order_ref=db_intent.order_ref,
        dispute_status=status,
        amount_q=amount_q,
    )
    return db_intent.ref


def _alert_dispute_open(
    *,
    intent_ref: str,
    order_ref: str,
    dispute_id: str,
    amount_q: int,
    evidence_due_by: str,
) -> None:
    from shopman.shop.services import observability

    prazo = f" Prazo de defesa: {evidence_due_by}." if evidence_due_by else ""
    observability.create_operator_alert(
        type="payment_disputed",
        severity="error",
        order_ref=order_ref,
        message=(
            f"Cartão contestado: {amount_q} centavos do pedido {order_ref or '-'} "
            f"estão em disputa no Stripe (intent {intent_ref}).{prazo} "
            "Sem defesa no prazo, o valor vira chargeback."
        ),
        dedupe_key=f"dispute-open:{dispute_id}",
        debounce_minutes=60,
        intent_ref=intent_ref,
        dispute_id=dispute_id,
    )


def _alert_dispute_lost(
    *,
    intent_ref: str,
    order_ref: str,
    dispute_id: str,
    amount_q: int,
) -> None:
    from shopman.shop.services import observability

    observability.create_operator_alert(
        type="payment_disputed",
        severity="critical",
        order_ref=order_ref,
        message=(
            f"Disputa perdida: {amount_q} centavos do pedido {order_ref or '-'} "
            f"foram retirados pelo banco (intent {intent_ref}). "
            "Lançado como chargeback no Payman."
        ),
        dedupe_key=f"dispute-lost:{dispute_id}",
        debounce_minutes=60,
        intent_ref=intent_ref,
        dispute_id=dispute_id,
    )


#: O evento foi o pagamento tardio de uma cobrança que o balcão assumiu: já foi
#: tratado (anulado ou estornado) e não dispara os ganchos de pedido pago.
COUNTER_TAKEOVER_LATE_EVENT = "counter_takeover.late_payment"


def _late_after_counter_takeover(intent_ref: str, payment_intent_id) -> bool:
    """A cobrança foi cancelada porque o balcão recebeu? Então o dinheiro volta.

    Sem este desvio, o ``authorize`` num intent cancelado viraria só um alerta de
    divergência, e o cliente ficaria pago duas vezes até alguém conciliar.
    """
    from shopman.shop.services import counter_takeover

    return counter_takeover.handle_late_stripe_payment(intent_ref, _stripe_object_id(payment_intent_id))


def _is_expired_pending(exc) -> bool:
    """O ``authorize`` recusou só porque o prazo do intent passou."""
    return getattr(exc, "code", "") == "intent_expired"


def _received_q(stripe_intent) -> int | None:
    """Quanto o Stripe recebeu (``amount_received``), ou ``None`` se não disse."""
    for attr in ("amount_received", "amount"):
        value = getattr(stripe_intent, attr, None)
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            return value
    return None


def _reconcile_late_webhook(intent_ref: str, *, gateway_status: str, event_type: str, **snapshot) -> bool:
    """Liquida pelo snapshot do gateway o webhook que chegou depois do prazo do intent.

    O ``authorize`` recusa intent vencido (``intent_expired``), mas o Stripe fecha a
    sessão no mesmo instante que o nosso prazo: quem pagou, pagou dentro dele, e a
    casa só ficou sabendo tarde. Tratar isso como divergência abria alerta crítico
    falso e deixava o pedido pago como "aguardando". É o mesmo verbo do ``capture``
    da reconciliação: ``reconcile_gateway_status``, sem inventar um "agora" para a
    autorização. Divergência de verdade (intent cancelado, valor diferente) segue
    gritando por :func:`_record_ledger_drift`.
    """
    from shopman.payman import PaymentError, PaymentService

    # O `payment_intent.succeeded` pode chegar sem o `checkout.session.completed`
    # que promove o id da Checkout Session (`cs_`) ao do PaymentIntent (`pi_`).
    # O snapshot confere o id, e o `cs_` guardado não é divergência.
    payment_intent_id = str(snapshot.get("gateway_id") or "")
    local = _local_intent(intent_ref)
    if local is not None and payment_intent_id.startswith("pi_") and str(local.gateway_id or "").startswith("cs_"):
        local.gateway_id = payment_intent_id
        local.save(update_fields=["gateway_id"])

    try:
        PaymentService.reconcile_gateway_status(
            intent_ref,
            gateway_status=gateway_status,
            **{key: value for key, value in snapshot.items() if value not in (None, "")},
        )
    except PaymentError as exc:
        return _record_ledger_drift("reconcile", intent_ref, exc, event_type=event_type)
    logger.info(
        "stripe.late_webhook_reconciled intent=%s gateway_status=%s event=%s",
        intent_ref,
        gateway_status,
        event_type,
    )
    return False


def handle_webhook_event(event) -> dict:
    """Process a verified Stripe webhook event."""
    from shopman.payman import PaymentError, PaymentService

    intent_ref = None

    if event.type == "checkout.session.completed":
        session = event.data.object
        session_metadata = getattr(session, "metadata", None) or {}
        shopman_ref = _metadata_value(session_metadata, "shopman_ref")
        payment_intent_id = getattr(session, "payment_intent", None)
        if shopman_ref and _late_after_counter_takeover(shopman_ref, payment_intent_id):
            return {"event_type": COUNTER_TAKEOVER_LATE_EVENT, "intent_ref": shopman_ref}
        if shopman_ref:
            intent_ref = shopman_ref
            # Promote gateway_id from session id to payment_intent id so
            # downstream refund/cancel calls hit the canonical Stripe object.
            if payment_intent_id:
                try:
                    db_intent = PaymentService.get(shopman_ref)
                    if db_intent.gateway_id != payment_intent_id:
                        db_intent.gateway_id = payment_intent_id
                        db_intent.save(update_fields=["gateway_id"])
                # `PaymentService.get` só levanta `PaymentError` por intent
                # inexistente, e o `authorize` logo abaixo pergunta pelo MESMO ref.
                # silêncio-deliberado: a ausência sai gritando lá, uma vez em vez de duas.
                except PaymentError:
                    pass
            try:
                PaymentService.authorize(
                    shopman_ref, gateway_id=payment_intent_id or shopman_ref,
                )
            except PaymentError as exc:
                if _is_expired_pending(exc):
                    _reconcile_late_webhook(
                        shopman_ref,
                        gateway_status="authorized",
                        gateway_id=payment_intent_id or "",
                        event_type=event.type,
                    )
                else:
                    _record_ledger_drift(
                        "authorize", shopman_ref, exc, event_type=event.type,
                    )

    elif event.type == "payment_intent.succeeded":
        stripe_intent = event.data.object
        shopman_ref = _metadata_value(
            getattr(stripe_intent, "metadata", None),
            "shopman_ref",
        )
        if shopman_ref and _late_after_counter_takeover(shopman_ref, stripe_intent.id):
            return {"event_type": COUNTER_TAKEOVER_LATE_EVENT, "intent_ref": shopman_ref}
        if shopman_ref:
            intent_ref = shopman_ref
            drifted = False
            try:
                PaymentService.authorize(shopman_ref, gateway_id=stripe_intent.id)
            except PaymentError as exc:
                if _is_expired_pending(exc):
                    # Pago dentro do prazo, avisado depois dele: o snapshot do
                    # gateway leva o intent a `captured` (o mesmo caminho do
                    # `capture` da reconciliação). Não há captura a seguir.
                    _reconcile_late_webhook(
                        shopman_ref,
                        gateway_status="captured",
                        captured_q=_received_q(stripe_intent),
                        gateway_id=str(stripe_intent.id or ""),
                        capture_gateway_id=_charge_id(stripe_intent) or str(stripe_intent.id or ""),
                        event_type=event.type,
                    )
                    return {"event_type": event.type, "intent_ref": intent_ref}
                drifted = _record_ledger_drift(
                    "authorize", shopman_ref, exc, event_type=event.type,
                )
            # Autorização que já estava feita (o `checkout.session.completed`
            # chegou antes) NÃO impede a captura — é o caminho normal. Só a
            # divergência de verdade interrompe: capturar depois de um authorize
            # quebrado renderia um segundo alerta para a mesma causa, e dois
            # alarmes para um defeito ensinam a ignorar os dois.
            if not drifted:
                try:
                    PaymentService.capture(shopman_ref, gateway_id=stripe_intent.id)
                except PaymentError as exc:
                    _record_ledger_drift(
                        "capture", shopman_ref, exc, event_type=event.type,
                    )

    elif event.type == "payment_intent.payment_failed":
        stripe_intent = event.data.object
        shopman_ref = _metadata_value(
            getattr(stripe_intent, "metadata", None),
            "shopman_ref",
        )
        if shopman_ref:
            intent_ref = shopman_ref
            last_error = getattr(stripe_intent, "last_payment_error", None)
            # Recusa com a sessão aberta não acaba a cobrança: o Stripe volta a
            # `requires_payment_method` e aceita outro cartão. FAILED é terminal no
            # Payman, e o 2º cartão aprovado caía em `invalid_transition` (#2333).
            # Só se grava a recusa; o fim é o prazo (`payment.timeout`). Recusa que
            # chega depois do cartão aprovado (fora de ordem) é velha: não diz nada.
            local = _local_intent(shopman_ref)
            if getattr(stripe_intent, "status", "") == "requires_payment_method" and local is not None:
                if local.status == "pending":
                    _record_decline_on_order(shopman_ref, code=getattr(last_error, "code", "") or "")
                return {"event_type": event.type, "intent_ref": intent_ref}
            try:
                PaymentService.fail(
                    shopman_ref,
                    error_code=last_error.code if last_error else "unknown",
                    message=last_error.message if last_error else "",
                )
            except PaymentError as exc:
                # O caso grave aqui é o inverso do E54: o Stripe diz que a
                # cobrança FALHOU e o Payman a tem como capturada. O pedido sai
                # como pago sem dinheiro nenhum, e é preciso alguém conferir.
                _record_ledger_drift("fail", shopman_ref, exc, event_type=event.type)
            _record_decline_on_order(shopman_ref, code=getattr(last_error, "code", "") or "")

    elif event.type in DISPUTE_EVENT_TYPES:
        intent_ref = handle_dispute_event(event) or None

    elif event.type == "charge.refunded":
        charge = event.data.object
        stripe_intent_id = charge.payment_intent
        if stripe_intent_id:
            db_intent = PaymentService.get_by_gateway_id(stripe_intent_id, gateway="stripe")
            if db_intent:
                intent_ref = db_intent.ref
                try:
                    PaymentService.reconcile_gateway_status(
                        db_intent.ref,
                        gateway_status="refunded",
                        amount_q=db_intent.amount_q,
                        captured_q=getattr(charge, "amount_captured", getattr(charge, "amount", db_intent.amount_q)),
                        refunded_q=charge.amount_refunded,
                        gateway_id=stripe_intent_id,
                        refund_gateway_id=charge.id,
                    )
                except PaymentError as exc:
                    logger.warning(
                        "Stripe refund reconciliation drift intent=%s code=%s context=%s",
                        db_intent.ref,
                        exc.code,
                        exc.context,
                    )
                    from shopman.shop.services import observability

                    observability.record_payment_reconciliation_failure(
                        gateway="stripe",
                        intent_ref=db_intent.ref,
                        order_ref=db_intent.order_ref,
                        code=exc.code,
                        context=exc.context,
                        exc=exc,
                    )

    return {"event_type": event.type, "intent_ref": intent_ref}


def handle_webhook(payload: bytes, sig_header: str) -> dict:
    """
    Process a Stripe webhook event.

    Called by older code paths. Verifies signature and processes event.

    Returns:
        {"event_type": str, "intent_ref": str | None}
    """
    event = construct_webhook_event(payload, sig_header)
    return handle_webhook_event(event)
