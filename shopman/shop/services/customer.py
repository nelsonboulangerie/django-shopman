"""
Customer resolution service.

Core: customers.services.customer (get_by_phone, create, etc.) via customer adapter

Strategy registry
-----------------
The service dispatches to a registered strategy keyed by handle_type or
channel_ref. Generic strategies (manychat, ifood) are registered at module
load. Instance-specific strategies are registered by the instance's app
configuration via register_strategy().

    from shopman.shop.services.customer import register_strategy
    register_strategy("my-channel", my_handle_fn)
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable

from django.conf import settings
from shopman.utils.names import split_full_name

from shopman.shop.adapters import get_adapter
from shopman.shop.services import phone_confirmation

logger = logging.getLogger(__name__)

# ── Strategy registry ──

_STRATEGIES: dict[str, Callable] = {}


def register_strategy(key: str, fn: Callable) -> None:
    """Register a customer resolution strategy for the given key.

    The key is matched against order.handle_type first, then order.channel_ref.
    """
    _STRATEGIES[key] = fn


def ensure(order) -> None:
    """
    Resolve or create the customer for the order.

    Lookup order: handle_type first, then channel_ref. Falls back to
    _handle_phone when no strategy is registered for either.

    Saves customer_ref in order.data["customer_ref"].

    SYNC — needs customer_ref before proceeding.
    """
    if not _customers_available():
        return

    channel_ref = order.channel_ref or ""
    handle_type = getattr(order, "handle_type", "") or ""
    existing_customer_ref = (
        (order.data or {}).get("customer_ref")
        or _get_customer_data(order).get("ref")
    )

    try:
        if existing_customer_ref:
            customer = _customer_by_ref(existing_customer_ref)
        else:
            fn = _STRATEGIES.get(handle_type) or _STRATEGIES.get(channel_ref)
            if fn:
                customer = fn(order)
            else:
                customer = _handle_phone(order)
    except SkipAnonymous:  # silêncio-deliberado: pedido anônimo não ganha cliente (sinal da estratégia)
        return
    except Exception as exc:
        logger.warning("customer.ensure: failed for order %s: %s", order.ref, exc)
        return

    if customer and order.data.get("customer_ref") != customer["ref"]:
        order.data["customer_ref"] = customer["ref"]
        order.save(update_fields=["data", "updated_at"])

    if customer:
        if not _only_typed_the_phone(order):
            _save_delivery_address(customer, order)
        _create_timeline_event(customer, order)
        _update_insights(customer["ref"])


def _only_typed_the_phone(order) -> bool:
    """O telefone é tudo o que liga este pedido à conta, e ninguém provou ser o dono do número.

    O pedido fica ligado a ela, mas não muda o nome nem o endereço de quem ele não provou ser. Lê o que foi
    SELADO: ``order.data["customer_ref"]`` é preenchido aqui mesmo, e na segunda passada pareceria prova.
    """
    sealed = (order.snapshot or {}).get("data") or {}
    known = sealed.get("customer_ref") or (sealed.get("customer") or {}).get("ref")
    return not (known or _STRATEGIES.get(getattr(order, "handle_type", "") or "") or _STRATEGIES.get(order.channel_ref or ""))


def refresh_insights(order) -> None:
    """Recalcula o insight do cliente quando um pedido DEIXA de ser compra.

    O insight materializado no ``ensure`` contava o pedido como compra. Cancelado
    (inclusive o Pix ou cartão vencido) ou devolvido, ele sai do histórico, e o
    insight precisa sair junto: senão o Gestor segue dizendo "Cliente fiel · 5
    pedidos" de quem nunca pagou (beta 06/11, PIXEXP-07). Nunca levanta.
    """
    if not _customers_available():
        return
    customer_ref = str((order.data or {}).get("customer_ref") or "").strip()
    if customer_ref:
        _update_insights(customer_ref)


# ── Built-in strategies ──


def _handle_manychat(order):
    adapter = get_adapter("customer")
    subscriber_id = order.handle_ref
    customer_data = _get_customer_data(order)
    name = customer_data.get("name", "")

    if not subscriber_id:
        raise SkipAnonymous()

    customer = adapter.get_customer_by_identifier("manychat", subscriber_id)
    if customer:
        _maybe_update_name(adapter, customer, name)
        return customer

    phone = _normalize_phone_safe(customer_data.get("phone", ""))

    if phone:
        customer = adapter.get_customer_by_phone(phone)
        if customer:
            adapter.create_identifier(customer["ref"], "manychat", subscriber_id, is_primary=True)
            _maybe_update_name(adapter, customer, name)
            return customer

    first_name, last_name = split_full_name(name)
    ref = f"MC-{uuid.uuid4().hex[:8].upper()}"
    customer = adapter.create_customer(
        ref=ref, first_name=first_name, last_name=last_name,
        phone=phone, customer_type="individual", source_system="manychat",
    )
    adapter.create_identifier(customer["ref"], "manychat", subscriber_id, is_primary=True)
    return customer


def _handle_ifood(order):
    """Resolve o cliente de um pedido do iFood pelo ``customer.id`` do iFood.

    A chave de identidade é o ``customer.id`` do payload — o identificador do
    CLIENTE. Até 19/09/2026 esta função usava ``order.external_ref``, que é o
    id do PEDIDO: como ele é único por compra, a busca nunca casava e cada
    pedido criava um ``Customer`` ``IF-*`` novo. Recorrência ficava impossível
    de apurar e o B.I. contava um cliente por venda.

    ⚠️ O telefone continua fora do cadastro (``phone=""``) de propósito: o
    ``phone.number`` do iFood costuma ser o 0800 da central deles, não o número
    da pessoa. Gravá-lo criaria um cadastro com o telefone de um terceiro.

    Chave antiga: a busca pelo id do PEDIDO fica como SEGUNDA tentativa, só
    leitura. Ela não pode casar cliente errado — o id do pedido pertence a uma
    compra só —, e cobre a janela em que o pedido criou o ``Customer`` mas
    perdeu o ``customer_ref`` antes de gravá-lo. Nada é migrado e nenhum
    ``IF-*`` antigo é apagado: eles seguem ligados aos pedidos que os criaram,
    e a primeira compra nova de cada pessoa abre o registro estável.
    """
    adapter = get_adapter("customer")
    customer_data = _get_customer_data(order)
    ifood_customer_id = _ifood_customer_id(customer_data.get("ifood_customer_id"))
    ifood_order_id = order.external_ref or order.handle_ref
    name = customer_data.get("name", "")

    identity = ifood_customer_id or ifood_order_id
    if not identity:
        raise SkipAnonymous()

    customer = adapter.get_customer_by_identifier("ifood", identity)
    if customer is None and ifood_customer_id and ifood_order_id:
        customer = adapter.get_customer_by_identifier("ifood", ifood_order_id)
    if customer:
        _maybe_update_name(adapter, customer, name)
        return customer

    first_name, last_name = split_full_name(name)
    ref = f"IF-{uuid.uuid4().hex[:8].upper()}"
    customer = adapter.create_customer(
        ref=ref, first_name=first_name or "iFood",
        last_name=last_name or f"#{identity[:8]}",
        phone="", customer_type="individual", source_system="ifood",
    )
    adapter.create_identifier(customer["ref"], "ifood", identity, is_primary=True)
    return customer


def _ifood_customer_id(raw) -> str:
    """O ``customer.id`` do iFood, e só quando ele tem a cara de um UUID.

    A documentação do iFood declara o campo como ``uuid`` e o marca obrigatório
    — mas em lugar nenhum ela afirma que o valor é o MESMO em pedidos
    diferentes do mesmo cliente (varredura de 19/09/2026 pelo spec OpenAPI,
    pelas 12 páginas do módulo Order, pelo changelog e pelo FAQ: zero frases
    sobre durabilidade). A evidência é indireta e forte — ``ordersCountOnMerchant``
    é campo OBRIGATÓRIO do schema ``Customer`` e conta os pedidos anteriores
    desta pessoa nesta loja —, mas não é declaração.

    O risco que sobra não é o id ser por pedido (nesse caso o comportamento
    volta a ser o de hoje, um cadastro por compra): é o campo trazer um valor
    SENTINELA repetido — um ``"0"``, um ``"anonymous"`` — que fundiria pessoas
    diferentes num cadastro só. Exigir a forma de UUID fecha essa porta pelo
    preço de quatro linhas; valor fora da forma cai na chave antiga, que
    separa a mais, nunca a menos.
    """
    text = str(raw or "").strip()
    if not text:
        return ""
    try:
        uuid.UUID(text)
    except (ValueError, AttributeError, TypeError):
        logger.warning("customer._handle_ifood: customer.id fora da forma de UUID, ignorado")
        return ""
    return text


def _handle_counter(order):
    """Resolve the customer for an in-person counter (balcão) order.

    Resolution order, all via the customer adapter (the orchestrator's seam to
    Guestman):
      1. Phone present → look up / create by phone.
      2. Otherwise tax id (CPF) present → look up / create by document number.
      3. Neither → anonymous walk-in (skip).
    """
    adapter = get_adapter("customer")
    customer_data = _get_customer_data(order)
    phone_raw = customer_data.get("phone", "")
    tax_id = customer_data.get("tax_id") or customer_data.get("document") or customer_data.get("cpf", "")
    name = customer_data.get("name", "")

    if phone_raw:
        phone = _normalize_phone_safe(phone_raw)
        if not phone:
            raise SkipAnonymous()

        customer = adapter.get_customer_by_phone(phone)
        if customer:
            _maybe_update_name(adapter, customer, name)
            return customer

        first_name, last_name = split_full_name(name)
        ref = f"CLI-{uuid.uuid4().hex[:8].upper()}"
        customer = adapter.create_customer(
            ref=ref, first_name=first_name, last_name=last_name,
            phone=phone, customer_type="individual", source_system="pdv",
        )
        # Número digitado no balcão: o titular confirma no WhatsApp (D4).
        phone_confirmation.request_on_commit(customer["ref"], phone)
        return customer

    if tax_id:
        document = "".join(filter(str.isdigit, tax_id))
        if not document:
            raise SkipAnonymous()

        customer = adapter.get_customer_by_identifier("cpf", document)
        if customer:
            _maybe_update_name(adapter, customer, name)
            return customer

        first_name, last_name = split_full_name(name)
        ref = f"CLI-{uuid.uuid4().hex[:8].upper()}"
        customer = adapter.create_customer(
            ref=ref,
            first_name=first_name or "Cliente",
            last_name=last_name or f"Doc {document[-4:]}",
            phone="", customer_type="individual", source_system="pdv",
        )
        adapter.create_identifier(customer["ref"], "cpf", document, is_primary=True)
        return customer

    raise SkipAnonymous()


def _handle_phone(order):
    adapter = get_adapter("customer")
    customer_data = _get_customer_data(order)
    phone_raw = customer_data.get("phone") or order.handle_ref
    name = customer_data.get("name", "")

    if not phone_raw:
        raise SkipAnonymous()

    phone = _normalize_phone_safe(phone_raw)
    if not phone:
        raise SkipAnonymous()

    customer = adapter.get_customer_by_phone(phone)
    if customer:
        return customer        # só o telefone, sem prova: o nome da conta não muda

    first_name, last_name = split_full_name(name)
    ref = f"CLI-{uuid.uuid4().hex[:8].upper()}"
    customer = adapter.create_customer(
        ref=ref, first_name=first_name, last_name=last_name,
        phone=phone, customer_type="individual", source_system="shopman",
    )
    # Pedido anotado por telefone: o número foi digitado pela equipe, e o
    # titular confirma no WhatsApp (D4).
    phone_confirmation.request_on_commit(customer["ref"], phone)
    return customer


# Register generic strategies at module load. The counter strategy is keyed by
# the configured POS channel ref (default "pdv") since that ref is deployment-set.
register_strategy("manychat", _handle_manychat)
register_strategy("ifood", _handle_ifood)
register_strategy(settings.SHOPMAN_POS_CHANNEL_REF, _handle_counter)


# ── helpers ──


class SkipAnonymous(Exception):
    """Raised by customer strategies when an order should remain anonymous."""
    pass


_SkipAnonymous = SkipAnonymous


def _customers_available() -> bool:
    # O Guestman está em ``INSTALLED_APPS`` e o orquestrador o importa direto
    # (``services/account.py``): a guarda de ``ImportError`` não protegia nada.
    from shopman.guestman.services import customer as _svc  # noqa: F401

    return True


def _get_customer_data(order) -> dict:
    return order.snapshot.get("data", {}).get("customer", {}) or order.data.get("customer", {})


def _normalize_phone_safe(phone_raw: str) -> str:
    if not phone_raw:
        return ""
    try:
        from shopman.utils.phone import normalize_phone
        return normalize_phone(phone_raw)
    except Exception:
        # O telefone segue cru: o cliente pode não ser achado e ganhar cadastro duplicado.
        logger.warning("customer.phone_normalization_failed", exc_info=True)
        return phone_raw


def first_name_for(customer_ref: str) -> str:
    """Primeiro nome de um cliente pelo `ref`, ou vazio.

    Público de propósito: superfícies não falam com o guestman direto (a fronteira é
    testada em `test_import_boundaries`), e "como chamo esta pessoa?" é pergunta de
    domínio. Vazio é resultado legítimo — assinante anônimo tem só telefone.
    """
    data = _customer_by_ref(customer_ref) or {}
    return (data.get("first_name") or "").strip()


def _customer_by_ref(customer_ref: str) -> dict | None:
    if not customer_ref:
        return None
    from shopman.guestman.services import customer as customer_service

    customer = customer_service.get(customer_ref)
    if not customer:
        return None
    return {
        "ref": customer.ref,
        "first_name": customer.first_name,
        "last_name": customer.last_name,
        "phone": customer.phone,
    }


def _maybe_update_name(adapter, customer: dict, name: str) -> None:
    if name and not customer.get("first_name"):
        first_name, last_name = split_full_name(name)
        try:
            adapter.update_customer(customer["ref"], first_name=first_name, last_name=last_name)
        except Exception:  # silêncio-deliberado: preencher nome vazio é oportunista; o pedido e o cliente já estão salvos
            logger.debug("customer.update_name: failed for ref=%s", customer.get("ref"), exc_info=True)


def _save_delivery_address(customer: dict, order) -> None:
    order_data = order.data or {}
    snapshot_data = order.snapshot.get("data", {}) if order.snapshot else {}
    delivery_address = (
        order_data.get("delivery_address")
        or snapshot_data.get("delivery_address")
    )
    if not delivery_address:
        return

    structured = (
        order_data.get("delivery_address_structured")
        or snapshot_data.get("delivery_address_structured")
        or {}
    )

    adapter = get_adapter("customer")
    customer_ref = customer["ref"]

    try:
        if adapter.has_address(customer_ref, delivery_address):
            return
        has_any = adapter.has_any_address(customer_ref)
        lat = structured.get("latitude")
        lng = structured.get("longitude")
        coordinates = (float(lat), float(lng)) if lat and lng else None
        # Sem etiqueta: nem todo endereço de entrega é a "Casa" do cliente, e
        # uma etiqueta igual em todos ("Entrega", que só repete o canal) não
        # distingue um endereço do outro (#2775). Sem etiqueta, quem fala nas
        # telas é o próprio endereço; o cliente etiqueta depois, se quiser
        # (etiqueta-DEPOIS do ADDRESS-UX). Os dados estruturados (place_id e
        # lat/lng) nunca são descartados.
        adapter.create_address(
            customer_ref=customer_ref,
            label="other",
            label_custom="",
            formatted_address=delivery_address,
            place_id=structured.get("place_id") or None,
            components={
                "street_number": structured.get("street_number", ""),
                "route": structured.get("route", ""),
                "neighborhood": structured.get("neighborhood", ""),
                "city": structured.get("city", ""),
                "state_code": structured.get("state_code", ""),
                "postal_code": structured.get("postal_code", ""),
            },
            coordinates=coordinates,
            complement=structured.get("complement", ""),
            delivery_instructions=structured.get("delivery_instructions", ""),
            is_default=not has_any,
        )
    except Exception as exc:
        logger.warning("customer.ensure: address save failed: %s", exc)


def _create_timeline_event(customer: dict, order) -> None:
    from shopman.utils.monetary import format_money

    adapter = get_adapter("customer")
    customer_ref = customer["ref"]

    try:
        if adapter.has_timeline_event(customer_ref, "order", f"order:{order.ref}"):
            return

        adapter.log_timeline_event(
            customer_ref=customer_ref,
            event_type="order",
            title=f"Pedido {order.ref}",
            description=f"Pedido realizado via {order.channel_ref}: R$ {format_money(order.total_q)}",
            channel=order.channel_ref,
            reference=f"order:{order.ref}",
            metadata={"order_ref": order.ref, "total_q": order.total_q},
            created_by="shopman.shop.services.customer.ensure",
        )
    except Exception as exc:
        logger.warning("customer.ensure: timeline event failed: %s", exc)


def _update_insights(customer_ref: str) -> None:
    adapter = get_adapter("customer")
    try:
        adapter.recalculate_insights(customer_ref)
    except Exception as exc:
        logger.warning("customer.ensure: insight recalculation failed: %s", exc)
