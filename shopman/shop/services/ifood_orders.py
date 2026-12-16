"""iFood order fetch + mapping to the canonical ingest payload (WP-3).

The Order Module delivers only lightweight *events* (``id``, ``code``,
``orderId``) — never the order inline. To materialize an order we:

1. ``GET /order/v1.0/orders/{orderId}`` → the full iFood order (verified live:
   the route exists; a fake id returns ``404 OrderNotFound``).
2. Map that iFood-native shape to the **canonical payload** consumed by
   :func:`shopman.shop.services.ifood_ingest.ingest`.

⚠️ The full order schema could not be captured live (the test store is
``DISABLED`` and has no orders). :func:`map_order` follows the documented iFood
Order Module v1.0 schema and is defensive about optional fields; it must be
revalidated against one real order during homologação.

All money in the canonical payload is in centavos (``_q`` convention). iFood
order prices are decimal currency values (e.g. ``12.5`` = R$ 12,50).
"""

from __future__ import annotations

import logging
from copy import deepcopy
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.conf import settings

from shopman.shop.services import ifood_http

logger = logging.getLogger(__name__)


class IFoodOrderFetchError(Exception):
    """Raised when an iFood order cannot be fetched."""


def _cfg() -> dict:
    return getattr(settings, "SHOPMAN_IFOOD", {}) or {}


def _to_q(value) -> int:
    """Convert an iFood decimal currency value (reais) to centavos."""
    if value in (None, ""):
        return 0
    try:
        return int(round(float(value) * 100))
    except (TypeError, ValueError):
        # O valor do pedido iFood não se lê e vale zero: o pedido entra com total errado.
        logger.warning("ifood_orders.money_unreadable raw=%r", value)
        return 0


def fetch_order(order_id: str) -> dict:
    """Fetch the full iFood order by id. Raises :class:`IFoodOrderFetchError`.

    Leitura pura, então passa por ``ifood_http`` como idempotente: a recusa de
    edge e o ``5xx`` são retentados. Foi exatamente aqui que o ensaio de
    12/09/2026 perdeu os detalhes do pedido oficial — o ``PLC`` chegou e o
    ``GET`` levou 403 do edge, sem nenhuma retentativa.
    """
    resp = ifood_http.request(
        "GET", f"/order/v1.0/orders/{order_id}", label="fetch_order", idempotent=True
    )
    if resp is None:
        raise IFoodOrderFetchError(
            f"iFood order fetch falhou para {order_id} (sem credencial, transporte ou recusa de edge)"
        )
    if resp.status_code != 200:
        raise IFoodOrderFetchError(
            f"iFood order fetch HTTP {resp.status_code}: {resp.text[:200]}"
        )
    try:
        return resp.json()
    except ValueError as exc:
        raise IFoodOrderFetchError("iFood order response was not JSON") from exc


# ── Mapping: iFood order → canonical ingest payload ────────────────────────────


def map_order(order: dict) -> dict:
    """Map an iFood Order Module v1.0 order to the canonical ingest payload.

    Field coverage validated against a real Developer-Portal test order
    (2026-07-01): combos (``totalPrice`` ≠ ``unitPrice``), nested option
    customizations, the ``isTest`` flag, and the financial breakdown.
    """
    order_id = order.get("id") or order.get("orderId") or ""
    merchant = order.get("merchant") or {}
    from shopman.shop.services.ifood_schedule import map_schedule

    return {
        "order_code": str(order_id),
        "merchant_id": merchant.get("id") or _cfg().get("merchant_id", ""),
        "created_at": order.get("createdAt"),
        "display_id": order.get("displayId", ""),
        "is_test": bool(order.get("isTest", False)),
        "order_timing": order.get("orderTiming", ""),
        "schedule": map_schedule(order),
        "customer": _map_customer(order.get("customer") or {}),
        "delivery": _map_delivery(order),
        "items": _map_items(order.get("items") or []),
        "benefits": _map_benefits(order.get("benefits") or []),
        "totals": _map_totals(order.get("total") or {}),
        "additional_fees": _map_additional_fees(order.get("additionalFees")),
        "payments": _map_payments(order.get("payments") or {}),
        "notes": _order_notes(order),
    }


def _map_customer(customer: dict) -> dict:
    """Mapeia o objeto ``customer`` do iFood para o snapshot do pedido.

    Três campos que a ingestão descartava e agora preserva, porque cada um
    responde a uma pergunta que o resto do sistema estava errando:

    - ``ifood_customer_id`` (``customer.id``) — identificador do CLIENTE, não
      do pedido. É a chave de identidade de ``services/customer._handle_ifood``.
      Antes a estratégia usava o id do PEDIDO, que é único por compra, então a
      busca nunca casava e cada pedido criava um ``Customer`` novo.
    - ``orders_count_on_merchant`` (``ordersCountOnMerchant``) — quantos pedidos
      esta pessoa já fez NESTA loja, pela contagem do iFood (5 anos). Fato do
      pedido, preservado no snapshot: vale a contagem no momento da compra.
    - ``segmentation`` — a Super-Segmentação do iFood. ⚠️ A documentação do
      iFood diz que é dado confidencial: não vai para o cliente nem para
      terceiros. Fica no snapshot para leitura interna (B.I.).
    """
    phone = customer.get("phone") or {}
    if isinstance(phone, dict):
        # iFood masks the number and gives a call localizer to reach the customer.
        number = phone.get("number", "")
        localizer = phone.get("localizer", "")
        # O localizador VENCE: depois disso a central não repassa a ligação, e
        # oferecer o código na tela seria mandar o operador discar para o nada.
        localizer_expiration = phone.get("localizerExpiration", "")
    else:
        number = str(phone)
        localizer = ""
        localizer_expiration = ""
    return {
        "name": customer.get("name", ""),
        "ifood_customer_id": str(customer.get("id") or ""),
        "phone": number,
        "phone_localizer": localizer,
        "phone_localizer_expiration": localizer_expiration,
        "document": customer.get("documentNumber", ""),
        "document_type": customer.get("documentType", ""),
        "orders_count_on_merchant": _orders_count(customer.get("ordersCountOnMerchant")),
        "segmentation": str(customer.get("segmentation") or ""),
    }


def _orders_count(value) -> int | None:
    """``ordersCountOnMerchant`` como inteiro, ou ``None`` quando o iFood omite.

    ``None`` e ``0`` são respostas diferentes: ``0`` é "primeira compra nesta
    loja", ``None`` é "o iFood não informou" — o campo é opcional. Achatar as
    duas em ``0`` faria o B.I. contar cliente novo onde não há informação.
    """
    if value is None:
        return None
    try:
        return max(0, int(value))
    except (TypeError, ValueError):  # silêncio-deliberado: contagem ilegível é "sem informação" (None), não zero (docstring)
        return None


def _map_delivery(order: dict) -> dict:
    # iFood order types: DELIVERY, TAKEOUT, INDOOR. ingest treats anything other
    # than DELIVERY as pickup, so INDOOR (dine-in) is passed through unchanged.
    kind = str(order.get("orderType", "DELIVERY")).upper()
    if kind not in ("DELIVERY", "TAKEOUT", "INDOOR"):
        kind = "DELIVERY"
    delivery = order.get("delivery") or {}
    address = delivery.get("deliveryAddress") or {}
    formatted = (
        address.get("formattedAddress")
        or _compose_address(address)
    )
    return {
        "type": kind,
        "address": formatted,
        "complement": address.get("complement", ""),
        "reference": address.get("reference", ""),
        "postal_code": address.get("postalCode", ""),
        # Os COMPONENTES do endereço, além do texto formatado. Eles chegavam do
        # iFood, eram usados só para compor ``formatted`` e morriam aqui — e o
        # destinatário da NFC-e de entrega a domicílio é montado de componente,
        # não de texto corrido: sem eles o adapter fiscal recusa a nota por
        # "confira logradouro, número, bairro, município, UF".
        "street": address.get("streetName", ""),
        "number": address.get("streetNumber", ""),
        "neighborhood": address.get("neighborhood", ""),
        "city": address.get("city", ""),
        "state": address.get("state", ""),
        "scheduled_at": delivery.get("deliveryDateTime", ""),
        "takeout_at": _takeout_at(order),
        "pickup_code": delivery.get("pickupCode", ""),
        "delivered_by": delivery.get("deliveredBy", ""),
    }


def _takeout_at(order: dict) -> str:
    """Quando o cliente vem buscar (``takeout.takeoutDateTime``), em UTC ISO.

    Só pedido de retirada traz o bloco. Valor sem fuso ou malformado fica como
    veio (diagnóstico), e quem mostra não o lê: mesma régua de ``map_schedule``.
    """
    from shopman.shop.services.ifood_schedule import _parse

    takeout = order.get("takeout") if isinstance(order.get("takeout"), dict) else {}
    raw = takeout.get("takeoutDateTime")
    if not raw:
        return ""
    parsed = _parse(raw)
    return parsed.isoformat() if parsed else str(raw)


def _compose_address(address: dict) -> str:
    parts = [
        address.get("streetName", ""),
        address.get("streetNumber", ""),
        address.get("neighborhood", ""),
        address.get("city", ""),
        address.get("state", ""),
    ]
    return ", ".join(p for p in parts if p)


def _map_items(items: list[dict]) -> list[dict]:
    """As linhas do pedido do iFood no formato da ingestão.

    Cada linha traz dois identificadores, e eles não se confundem:

    - ``line_id`` é a LINHA do pedido: o ``uniqueId`` do iFood. O mesmo item do
      cardápio pode vir em duas linhas (outra observação, outro complemento), e
      cada uma é uma linha daqui. Sem ``uniqueId``, vale o id do item; a
      ingestão garante que nenhum ``line_id`` se repete no pedido
      (``ifood_ingest.normalize_items``).
    - ``remote_item_id`` é o ITEM no cardápio do iFood (``id``): é por ele que o
      vínculo de catálogo acha o produto da casa (``ifood_item_sku``).
    """
    mapped: list[dict] = []
    for idx, raw in enumerate(items, start=1):
        unit_q = _to_q(raw.get("unitPrice", raw.get("price", 0)))
        # totalPrice already includes optionsPrice + customizationPrice — critical
        # for combos, where unitPrice (base) undercounts the real line charge.
        line_total_q = _to_q(raw.get("totalPrice")) if raw.get("totalPrice") is not None else None
        options = _map_options(raw.get("options") or [])
        mapped.append({
            "line_id": raw.get("uniqueId") or raw.get("id") or f"ifood-{idx}",
            "remote_item_id": raw.get("id") or "",
            "sku": raw.get("externalCode") or raw.get("id") or f"ifood-item-{idx}",
            "name": raw.get("name", ""),
            "qty": raw.get("quantity", 1),
            "unit_price_q": unit_q,
            # Pass the real line total so ingest doesn't recompute qty×unit and
            # drop option/customization charges. Omitted → ingest computes it.
            **({"line_total_q": line_total_q} if line_total_q is not None else {}),
            "meta": {
                "observations": raw.get("observations", ""),
                "item_type": raw.get("type", ""),
                "options": options,
                "notes": _item_preparation_notes(raw.get("observations"), options),
            },
        })
    return mapped


def _item_preparation_notes(observations, options: list[dict]) -> str:
    """Project supplier instructions into the canonical KDS notes field."""
    lines = [str(observations).strip()] if observations and str(observations).strip() else []

    def describe(option: dict) -> str:
        group = f"{option['group']}: " if option.get("group") else ""
        return f"{group}{option.get('qty', 1)}× {option.get('name') or 'Complemento sem nome'}"

    for option in options:
        lines.append(describe(option))
        for customization in option.get("customizations") or []:
            lines.append(f"  ↳ {describe(customization)}")
    return "\n".join(lines)


def _map_options(options: list[dict]) -> list[dict]:
    """Flatten iFood option groups (and their 3rd-level customizations) for KDS."""
    mapped: list[dict] = []
    for opt in options:
        mapped.append({
            "name": opt.get("name", ""),
            "group": opt.get("groupName", ""),
            "qty": opt.get("quantity", 1),
            "unit_price_q": _to_q(opt.get("unitPrice", opt.get("price", 0))),
            "customizations": [
                {
                    "name": cst.get("name", ""),
                    "group": cst.get("groupName", ""),
                    "qty": cst.get("quantity", 1),
                    "unit_price_q": _to_q(cst.get("unitPrice", cst.get("price", 0))),
                }
                for cst in (opt.get("customizations") or [])
            ],
        })
    return mapped


def _benefit_amount(value) -> int | None:
    if value in (None, ""):
        return None
    try:
        amount = Decimal(str(value))
        if not amount.is_finite() or amount < 0:
            return None
        return int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    except (InvalidOperation, ValueError, TypeError):
        # O subsídio do iFood não se lê: a evidência do benefício se perde.
        logger.warning("ifood_orders.benefit_unreadable raw=%r", value)
        return None


def _map_benefits(benefits: list) -> list[dict]:
    """Preserve FOOD subsidy evidence; this projection never changes order pricing."""
    if not isinstance(benefits, list):
        return []
    mapped = []
    for raw in benefits:
        if not isinstance(raw, dict):
            mapped.append({"raw": deepcopy(raw)})
            continue
        sponsors = raw.get("sponsorshipValues")
        mapped.append({
            "value_q": _benefit_amount(raw.get("value")),
            "target": raw.get("target", ""),
            "target_id": raw.get("targetId"),
            "sponsorships": [
                {"sponsor": sponsor.get("name", ""),
                 "value_q": _benefit_amount(sponsor.get("value")),
                 "description": sponsor.get("description", ""), "raw": deepcopy(sponsor)}
                for sponsor in (sponsors if isinstance(sponsors, list) else []) if isinstance(sponsor, dict)
            ],
            "raw": deepcopy(raw),
        })
    return mapped


def _map_totals(total: dict) -> dict:
    """iFood order financial breakdown → centavos (for reconciliation/display)."""
    return {
        "subtotal_q": _to_q(total.get("subTotal", 0)),
        "delivery_fee_q": _to_q(total.get("deliveryFee", 0)),
        "additional_fees_q": _to_q(total.get("additionalFees", 0)),
        "benefits_q": _to_q(total.get("benefits", 0)),
        "order_amount_q": _to_q(total.get("orderAmount", 0)),
    }


def _map_additional_fees(fees) -> list[dict]:
    """As taxas que o iFood cobra do cliente além dos itens e da entrega.

    ``total.additionalFees`` só traz a SOMA; o tipo (pedido mínimo, serviço) e
    quem fica com o valor vêm na lista ``additionalFees`` do pedido. Sem ela a
    tela não explicava por que o total (R$ 49,20) passava dos itens (R$ 48,00)
    no pedido 3417 (12/11/2026).
    """
    if not isinstance(fees, list):
        return []
    mapped = []
    for fee in fees:
        if not isinstance(fee, dict):
            continue
        mapped.append({
            "type": str(fee.get("type") or ""),
            "value_q": _benefit_amount(fee.get("value")),
            "description": str(fee.get("description") or ""),
            "liabilities": [
                {"name": str(item.get("name") or ""), "percentage": item.get("percentage")}
                for item in (fee.get("liabilities") or []) if isinstance(item, dict)
            ],
        })
    return mapped


def _map_payments(payments: dict) -> dict:
    """iFood payments → simplified summary (prepaid/pending + methods, centavos)."""
    methods = payments.get("methods") or []
    return {
        "prepaid_q": _to_q(payments.get("prepaid", 0)),
        "pending_q": _to_q(payments.get("pending", 0)),
        "methods": [
            {
                "method": m.get("method", ""),
                "type": m.get("type", ""),
                "prepaid": m.get("prepaid"),
                "value_q": _to_q(m.get("value", 0)),
                "brand": (m.get("card") or {}).get("brand", ""),
                "change_for_q": _to_q((m.get("cash") or {}).get("changeFor", 0)),
            }
            for m in methods
        ],
    }


def _order_notes(order: dict) -> str:
    # Order-level free text lives under different keys across iFood payloads;
    # delivery.observations carries per-order notes on real orders.
    for value in (
        order.get("observations"),
        order.get("extraInfo"),
        order.get("note"),
        (order.get("delivery") or {}).get("observations"),
    ):
        if value:
            return str(value)
    return ""


__all__ = ["fetch_order", "map_order", "IFoodOrderFetchError"]
