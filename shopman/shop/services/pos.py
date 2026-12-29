"""POS mutation facade.

Backstage POS views own permissions, HTTP parsing, and HTML responses. This
module owns the Orderman session writes and POS order mutations.
"""

from __future__ import annotations

import copy
import logging
import re
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from shopman.cashman import services as cash_ledger
from shopman.orderman.exceptions import CommitError as OrderCommitError
from shopman.orderman.exceptions import ValidationError as OrderValidationError
from shopman.orderman.models import Order, Session
from shopman.utils.monetary import format_money, monetary_mult
from shopman.utils.names import split_full_name

from shopman.shop import product_options
from shopman.shop.adapters import pos as pos_adapter
from shopman.shop.config import ChannelConfig
from shopman.shop.models import Channel
from shopman.shop.services import account as account_service
from shopman.shop.services import payment as payment_service
from shopman.shop.services import phone_confirmation, weighed_sale
from shopman.shop.services import sessions as session_service
from shopman.shop.services.cancellation import cancel, operator_cancel_policy
from shopman.shop.services.pos_intent import (
    POS_AUTHORSHIP_META_KEY,
    POS_SALE_INTENT_VERSION,
    PosIntentError,
    parse_pos_sale_intent,
)
from shopman.shop.services.refusals import OperatorRefusal

logger = logging.getLogger(__name__)


class PosRecentSaleNotFound(ValueError):
    """Ação de venda recente referenciou um pedido que não existe.

    Tipo distinto para a camada HTTP mapear para 404 sem inspecionar a
    mensagem; as demais violações de janela/estado seguem como ``ValueError``.
    """


class PosCustomerUnavailable(ValueError):
    """The selected customer was removed or became inactive before mutation."""


_TAB_REF_MAX_LENGTH = 64
_TAB_REF_DISALLOWED = set('/\\?#%\r\n\t')


@dataclass(frozen=True)
class PosSaleResult:
    order_ref: str
    total_q: int
    fiscal_hint: str = ""
    payment: dict | None = None


@dataclass(frozen=True)
class PosSaleReview:
    intent_version: str
    tab_ref: str
    subtotal_q: int
    #: O desconto manual TOTAL — é ele que leva o subtotal ao total.
    discount_q: int
    delivery_fee_q: int
    total_q: int
    payment_method: str
    payment_collection: str
    tender_total_q: int
    tender_count: int
    tendered_q: int
    change_q: int
    requires_manager_approval: bool
    manager_approval_threshold_q: int
    receipt_channels: tuple[str, ...]
    #: Vai sair nota com CPF? (o consumidor pediu o documento nesta venda)
    fiscal_tax_id_requested: bool
    # POR QUE o gerente foi chamado. O servidor conhece os gatilhos
    # (teto de desconto, preço alterado); sem publicá-los
    # a tela chutava "descontos acima de R$ X" mesmo quando o gatilho tinha sido
    # outro, e o gerente autorizava sem saber o que estava autorizando.
    approval_reasons: tuple[str, ...] = ()
    #: Conta na casa acima do limite: ``{balance_q, limit_q, charge_q, over_q}``
    #: (ver ``house_account.over_limit``), ou ``None``. Vem junto do motivo
    #: ``house_account_over_limit`` para o gerente ver o saldo de hoje, o limite
    #: e quanto esta venda passa ANTES de assinar.
    house_account_limit: dict | None = None
    #: Encomenda acima do plano da data (WP-E2, D-041): por linha, ``{sku, name,
    #: requested_qty, planned_qty, unclaimed_qty, date}``. Vem junto do motivo
    #: ``preorder_over_plan`` para o gerente ver os dois números antes de liberar.
    preorder_over_plan: tuple[dict, ...] = ()
    warnings: tuple[dict, ...] = ()
    # OS DOIS ESCOPOS DO DESCONTO, separados.
    #
    # A tela lista os itens pelo preço COBRADO e mostrava, embaixo, um "Subtotal"
    # que é a soma dos ``unit_price_q`` — PRÉ desconto manual de linha. Com uma
    # cortesia por item, somar as linhas com o olho não dava o Subtotal: dava o
    # Total. A aritmética fechava (subtotal − desconto + taxa = total), mas só
    # para quem soubesse que o desconto ali dentro tinha duas origens.
    #
    # Publicados separados, o bloco de totais nomeia cada um e a diferença deixa
    # de ser um vão sem explicação. `line_discount_q + order_discount_q ==
    # discount_q`, sempre.
    line_discount_q: int = 0
    order_discount_q: int = 0
    # ENTREGA — o que a tela precisa para PERGUNTAR, em vez de pedir que o
    # operador invente. A taxa vem resolvida (ver `_resolve_delivery_fee`); os
    # horários são as janelas de meia hora que o expediente do dia comporta.
    #: "" · "zone" · "distance" · "default" · "manual" · "blocked"
    delivery_fee_source: str = ""
    delivery_distance_km: float | None = None
    #: Frete grátis (ou abatido) pela loja: ``{reason, promotion_name,
    #: threshold_q, base_fee_q, group_name}``, ou ``None``. ``reason`` é
    #: ``"promotion"``, ``"threshold"`` ou ``"group"`` (o frete grátis do grupo
    #: ``group_name``); ``base_fee_q`` é a taxa sem a renúncia. O operador vê que o
    #: frete saiu grátis e por quê (P2-21).
    delivery_fee_waiver: dict | None = None
    #: A data que o servidor usou — em branco no pedido, é HOJE (o relógio da
    #: loja, não o do dispositivo do balcão).
    delivery_date: str = ""
    #: ``({"ref", "label", "enabled", "reason"}, …)``. Vazio = não há janela
    #: combinável nesse dia (fechado, feriado, ou o expediente já acabou) — bem
    #: diferente de "todas desabilitadas", que é "há expediente, mas ESTE
    #: carrinho não cabe neste dia".
    delivery_slots: tuple[dict, ...] = ()
    #: A primeira janela oferecível deste dia para este carrinho, ou "". A tela
    #: usa para pré-selecionar sem ter que refazer a conta do servidor.
    delivery_earliest_slot: str = ""
    #: VENDA SEM COMANDA: o que cada linha cobra pelo motor, no formato da linha
    #: da comanda (``line_id``, ``unit_price_q`` cobrado, ``meta._list_q`` e
    #: ``meta._disc`` do desconto automático que venceu). Com comanda fica vazio:
    #: o salvar já devolve o mesmo eco. Sem isto a tela listava o Pão por R$ 12,00
    #: e o Subtotal dizia R$ 10,80 (o desconto do grupo do cliente), sem dizer por quê.
    priced_lines: tuple[dict, ...] = ()
    #: O cupom como o motor o aplicou (``{code, discount_q}``), já no preço das linhas; ou ``None``.
    coupon: dict | None = None


@dataclass(frozen=True)
class PosTabResult:
    tab_ref: str
    tab_display: str
    session_key: str


@dataclass(frozen=True)
class PosMoveResult:
    """Outcome of a move-lines command (transfer/split/merge).

    Carries the mutated sessions; the surface reads each comanda's payload via
    the projection. ``source`` is ``None`` when the emptied source was closed.
    """

    target: Session
    source: Session | None
    source_closed: bool


@dataclass(frozen=True)
class PosFireResult:
    """Outcome of a fire-to-kitchen command: the mutated session + effects."""

    session: Session
    fired_count: int
    fired_lines: tuple[str, ...]


@dataclass(frozen=True)
class PosUnfireResult:
    """Outcome of a cancel-fire command: the mutated session + effects."""

    session: Session
    cancelled: int
    trimmed: int
    fired_lines: tuple[str, ...]


#: Quantos dígitos uma comanda NUMÉRICA tem, no máximo. Acima disso o valor não é
#: número de comanda — é outra coisa que por acaso só tem dígitos (telefone, CPF).
#: A distinção não é cosmética: o painel público de retirada decide o que pode ir
#: para a TV a partir dela (ver `_public_comanda_code`).
MAX_NUMERIC_TAB_REF_DIGITS = 8


def is_numeric_tab_ref(value: str) -> bool:
    """O valor tem a cara de uma comanda numérica desta casa?

    ``isdigit()`` sozinho NÃO responde isso, e a diferença vazou PII: um telefone
    de 11 dígitos é `isdigit()` e não é comanda. Quem precisa saber "isto é um
    número de comanda" pergunta aqui, e não ao `str`.
    """
    text = str(value or "").strip()
    return text.isdigit() and len(text) <= MAX_NUMERIC_TAB_REF_DIGITS


def normalize_tab_ref(value: str) -> str:
    """Normalize a POS tab reference.

    Numeric references keep the legacy 8-digit storage shape. Text references
    are accepted as operator-facing identifiers and normalized to uppercase for
    stable lookup across surfaces.
    """
    raw = _clean_tab_ref(value)
    if is_numeric_tab_ref(raw):
        return raw.zfill(MAX_NUMERIC_TAB_REF_DIGITS)
    return raw.upper()


def display_tab_ref(tab_ref: str) -> str:
    value = str(tab_ref or "").strip()
    if value.isdigit():
        return value.lstrip("0") or "0"
    return value


def _clean_tab_ref(value: str) -> str:
    raw = re.sub(r"\s+", " ", str(value or "").strip())
    if not raw:
        raise OperatorRefusal("Informe uma referência de comanda.")
    if len(raw) > _TAB_REF_MAX_LENGTH:
        raise OperatorRefusal(f"O nome da comanda vai até {_TAB_REF_MAX_LENGTH} letras.")
    if any(ch in _TAB_REF_DISALLOWED or ord(ch) < 32 for ch in raw):
        raise OperatorRefusal("O nome da comanda não leva / \\ ? # nem %.")
    return raw


def _tab_label_from_input(value: str, ref: str) -> str:
    try:
        raw = _clean_tab_ref(value)
    except ValueError:
        return display_tab_ref(ref)
    if raw.isdigit() and len(raw) <= 8:
        return display_tab_ref(ref)
    return raw


def register_pos_tab(*, tab_ref: str, label: str = "") -> dict:
    """Register or reactivate a POS tab without opening a sale session."""
    ref = normalize_tab_ref(tab_ref)
    display = _tab_label_from_input(tab_ref, ref)
    label = str(label or "").strip() or display
    return pos_adapter.upsert_tab(ref=ref, label=label, display=display)


def resolve_customer(phone: str):
    """Look up a customer by phone for POS display and pricing modifiers."""
    if not phone:
        return None
    try:
        from shopman.guestman.services import customer as customer_service

        return customer_service.get_by_phone(phone)
    except Exception:
        logger.exception("pos_resolve_customer_failed phone=%s", phone)
        return None


# ----------------------------------------------------------------- audit trail
# Anti-fraud trail of session-phase actions, emitted by this orchestration layer
# (the kernel SessionEvent stays vocabulary-free). Anchored on session_key, so it
# is durable (survives clear/delete) and continuous into the Order (same key);
# post-commit actions like cancellation are covered by OrderEvent.


def _audit_qty(item: dict):
    try:
        qty = Decimal(str(item.get("qty", 0)))
    except (InvalidOperation, TypeError):
        # O rastro antifraude grava zero no lugar da quantidade que chegou.
        logger.warning("pos.audit_qty_unreadable sku=%s raw=%r", item.get("sku"), item.get("qty"))
        return 0
    return int(qty) if qty == qty.to_integral_value() else float(qty)


def _audit_item_index(items: list[dict]) -> dict:
    """Índice por SKU, SOMANDO as quantidades das linhas daquele produto.

    A trilha fala a língua do auditor — produto e quantidade ("saiu 1 pão") —, e
    não a da tela; por isso a chave é o SKU e não a linha. Mas o mesmo SKU agora
    pode aparecer em DUAS linhas (o segundo chá, pedido depois de o primeiro ir
    para a cozinha): guardar só a última fazia duas linhas de 1 parecerem uma, e
    partir uma linha em duas virava uma mudança invisível na trilha.
    """
    index: dict = {}
    for item in items or []:
        if _is_delivery_fee_item(item):
            continue
        sku = str(item.get("sku") or "")
        entry = index.get(sku)
        if entry is None:
            index[sku] = {"sku": sku, "name": item.get("name"), "qty": _audit_qty(item)}
        else:
            entry["qty"] += _audit_qty(item)
    return index


def _audit_line_diff(session: Session, *, before: list[dict], after: list[dict], actor: str) -> None:
    """Emit add/remove/qty events for the net change between two item snapshots.

    Todos numa escrita só (``emit_events``), na mesma ordem de antes: salvar dez
    linhas novas custava setenta idas ao banco só de trilha.
    """
    old = _audit_item_index(before)
    new = _audit_item_index(after)
    events: list[tuple[str, dict]] = []
    for key, item in new.items():
        if key not in old:
            events.append(("line_added", {
                "sku": item.get("sku"), "name": item.get("name"), "qty": _audit_qty(item),
            }))
        elif _audit_qty(item) != _audit_qty(old[key]):
            events.append(("qty_changed", {
                "sku": item.get("sku"), "name": item.get("name"),
                "qty_before": _audit_qty(old[key]), "qty_after": _audit_qty(item),
            }))
    for key, item in old.items():
        if key not in new:
            events.append(("line_removed", {
                "sku": item.get("sku"), "name": item.get("name"), "qty": _audit_qty(item),
            }))
    session.emit_events(events, actor=actor)


def close_sale(
    *,
    channel_ref: str,
    payload: dict,
    actor: str,
    operator_username: str,
) -> PosSaleResult:
    """Create and commit a POS sale from a parsed cart payload.

    Toda entrada, HTTP ou Python, precisa declarar o total revisado.
    """
    from shopman.shop.services import pos_edit_session

    # O reenvio de uma venda que JÁ fechou (mesma ``client_request_id``) é
    # respondido pelo pedido, antes de qualquer régua da venda nova. Data da
    # encomenda que passou, preço tirado do catálogo, carimbo do gerente já
    # usado, total que mudou, turno fechado: tudo isso julga uma venda a fazer,
    # e esta já foi feita. Recusar aqui fazia a tela ler "nada foi fechado" de
    # uma venda que fechou, e o operador ficava preso na trava contra cobrança
    # dupla. A leitura é solta de propósito: venda que ainda não commitou não
    # aparece, segue a régua e espera a trava de ``_claim_sale_request``.
    already_closed = _committed_sale_for_request(channel_ref=channel_ref, payload=payload)
    if already_closed is not None:
        return _resume_committed_sale(already_closed.ref)
    # A comanda virtual da edição de encomenda não vira venda nova: o gesto
    # dela é "Salvar alterações" (``order_edit``).
    if isinstance(payload, dict) and pos_edit_session.is_edit_session(
        _payload_open_tab_session(channel_ref=channel_ref, payload=payload)
    ):
        raise PosIntentError(
            code="edit_session_no_sale", message=pos_edit_session.REFUSAL_MESSAGE, field="tab_session_key", focus="cart",
        )
    from shopman.shop.services import pos_offline_sale

    payload = _inherit_sales_mode(channel_ref, payload)
    payload = parse_pos_sale_intent(payload, for_commit=True).payload
    channel, config = _channel_and_config(channel_ref)
    # A chave da loja (``Shop.pos_offline_sale_enabled``, desligada por padrão):
    # desligada, a venda guardada sem conexão não entra, nem a do dispositivo
    # velho. O reenvio de uma venda que já fechou já foi respondido lá em cima.
    pos_offline_sale.refuse_when_disabled(payload)
    # A venda feita SEM CONEXÃO, dentro das travas e com hora plausível, é a venda
    # que o balcão COBROU (decisões C e D do dono, 10/10/2026): o payload passa a
    # ser o cobrado, linha pesada inclusive (pelo quilo que a tela usou), e o
    # kernel precifica na hora da cobrança. Fora disso, ``None``: régua de sempre.
    offline_at = pos_offline_sale.pricing_instant(payload)
    charged = pos_offline_sale.deepcopy_payload(payload) if offline_at else None
    weighed_sale.apply_to_payload(payload, channel=channel)
    if charged is not None:
        weighed_sale.apply_to_payload(charged, channel=channel, price_per_kg_from_line=True)
        if pos_offline_sale.charged_payload_matches(charged):
            payload = charged
        else:
            # As linhas não somam o total cobrado: o navegador não decide preço.
            offline_at = None
    _stamp_pricing_channel(payload, channel)
    _refuse_priceless_items(payload, channel=channel)
    # O reenvio de venda já fechada devolve o pedido, mesmo com o cupom gasto depois.
    if payload.get("coupon_code") and _existing_sale_by_client_request_id(channel_ref=channel.ref, payload=payload) is None:
        _refuse_invalid_coupon(payload, channel_ref=channel.ref)
    # A etiqueta que o KERNEL carimbou vale mais que a que o cliente mandou, e o
    # GATE precisa dela tanto quanto a review: sem carimbo, ``_payload_discount_q``
    # media o desconto de linha contra o preco JA descontado. Duas consequencias,
    # as duas ruins. A conta inflada podia exigir gerente logo depois de uma review
    # que dissera que nao precisava; e, num controle ANTI-FRAUDE, quem decidia o
    # limiar passava a ser a etiqueta declarada pelo navegador. O carimbo tem de
    # vir antes de ``validate_manager_approval`` e antes da taxa de entrega, que
    # tambem le a mesma soma para dispensar o frete.
    open_tab = _payload_open_tab_session(channel_ref=channel.ref, payload=payload)
    _stamp_list_prices_from_session(payload, open_tab)
    # Venda SEM comanda: o preço que conta é o do motor, agora (P0-1). A venda
    # sem conexão fica de fora: nela vale o cobrado (decisão D, 10/10/2026).
    if open_tab is None and offline_at is None and not _payload_has_tab_identity(payload):
        _stamp_engine_prices(payload, channel=channel, config=config, operator_username=operator_username)
    elif open_tab is not None and offline_at is None:
        _stamp_tab_engine_prices(
            payload, open_tab, channel=channel, config=config, operator_username=operator_username,
        )
    _ensure_resolved_prices(payload)
    # O desconto manual é o do MOTOR (A3-1): a conferência do total da tela, o
    # portão do gerente e a taxa de entrega leem o mesmo número que o selo do
    # fechamento confere.
    _stamp_engine_manual_discounts(
        payload, channel=channel, config=config, operator_username=operator_username, session=open_tab,
    )
    _ensure_expected_total(payload)
    # Guardado, não descartado: é este nome — o VERIFICADO — que assina a linha do
    # desconto lá embaixo. Ver `build_session_ops`.
    approver = validate_manager_approval(payload, operator_username=operator_username, channel_ref=channel.ref)
    approved_by = approver.get_username() if approver is not None else ""
    # O motivo da liberação acima do plano é o que o gerente escreveu NO DIÁLOGO e
    # assinou com o carimbo (#3688), lido dele depois do resgate: nunca do corpo.
    approval_note = sale_approval_note(payload) if approver is not None else ""
    _refuse_over_closed_lot(payload, channel_ref=channel.ref)
    _refuse_over_proposed_ceiling(payload)
    _validate_schedule(payload)
    _require_customer_if_scheduled(payload)
    _require_order_mode_if_payment_link(payload)
    _refuse_pay_at_pickup_other_day(payload)
    _require_contact_if_payment_link(payload)
    _validate_payment_completion(payload)
    _require_delivery_fiscal_identity(payload, channel_ref=channel.ref)
    _require_delivery_minimum(payload)
    _require_delivery_coverage(payload)
    _require_house_account_if_on_account(
        payload,
        payment_method=_normalize_payment_method(payload.get("payment_method") or "cash"),
        tenders=[t for t in (payload.get("payment_tenders") or []) if isinstance(t, dict)],
    )
    _enforce_pix_payment_policy(payload)
    _require_confirmed_pix_in_mixed(payload)
    _refuse_pending_charge_on_fired_preorder(payload, channel_ref=channel.ref)
    # A partir daqui é uma transação só, e ela existe por causa de um defeito:
    # ``client_request_id`` era conferido com um SELECT solto e os ops eram
    # montados de um estado lido antes. Duas requests com a MESMA chave passavam
    # as duas pelo `existing is None` e reconstruíam a sessão em cima do mesmo
    # snapshot — carrinho dobrado (R$ 76 numa compra de R$ 38) ou dois pedidos,
    # 15 vezes em 15 rodadas. A projection publica
    # ``idempotent_replay: safe_for_offline_queue``, e uma fila offline reenvia
    # exatamente assim.
    #
    # O remédio é o mesmo que o livro-caixa já usa para a venda por pedido:
    # unicidade no BANCO, não na leitura. ``_claim_sale_request`` trava a linha
    # única ``(scope, key)`` de ``IdempotencyKey``, e a segunda request só volta
    # a andar quando a primeira commitou. Ao voltar ela lê o ``order_ref`` NA
    # PRÓPRIA TRAVA (``_answer_sale_claim`` o escreveu dentro da transação) e
    # devolve a mesma venda, em vez de criar a segunda.
    tab_plan = None
    leftover_tab = None
    alert_order_ref = ""
    with transaction.atomic():
        claim = _claim_sale_request(channel_ref=channel.ref, payload=payload)
        session = _payload_open_tab_session(channel_ref=channel.ref, payload=payload)
        existing = _claimed_sale(claim) or _existing_sale_by_client_request_id(
            channel_ref=channel.ref, payload=payload
        )
        if existing is None and session is None and offline_at is not None:
            # A comanda que este dispositivo conhecia já não está aberta: foi paga
            # ou limpa em outro dispositivo durante a queda.
            closed_tab = _payload_closed_tab_session(channel_ref=channel.ref, payload=payload)
            if closed_tab is not None:
                tab_plan = pos_offline_sale.plan_closed_tab(closed_tab, payload)
                if tab_plan.outcome == "already_paid_all":
                    # Tudo o que foi cobrado já estava pago: não nasce pedido. A
                    # cobrança em dobro fica no pedido pago e o gerente é avisado.
                    paid_ref = pos_offline_sale.record_duplicate_on_paid_order(
                        plan=tab_plan, payload=payload, captured_at=offline_at, operator_username=operator_username,
                    )
                    existing = Order.objects.get(ref=paid_ref)
                    alert_order_ref = paid_ref
                else:
                    pos_offline_sale.trim_payload_to(payload, tab_plan)
        if existing is not None:
            _answer_sale_claim(claim, order_ref=existing.ref)
        else:
            # A venda do terminal acontece DENTRO de um turno de caixa: é no livro dele
            # que a linha `sale` vai nascer. Sem turno aberto não há onde registrar, e
            # a recusa tem de vir ANTES do commit do pedido, não depois.
            shift = _require_open_shift(payload)
            if session is None:
                if _payload_has_tab_identity(payload):
                    raise OperatorRefusal("Abra a comanda antes de validar.")
                session = _create_direct_checkout_session(
                    channel_ref=channel.ref,
                    payload=payload,
                    operator_username=operator_username,
                )
                direct_checkout = True
            else:
                # A comanda é relida SOB LOCK: os ops de troca (remove_line dos itens
                # atuais + add_line dos novos) só valem para o estado que travamos.
                session = _locked_session(session)
                from shopman.shop.services.pos_intent import pos_session_revision

                if session.state != "open" or ("expected_revision" in payload and payload["expected_revision"] != pos_session_revision(session)):
                    if offline_at is None or session.state != "open":
                        raise PosIntentError(code="tab_revision_conflict", status=409,
                            message="Esta comanda mudou. Confira a versão atual antes de validar.")
                    # Venda sem conexão: fecha o que foi cobrado; o resto da
                    # comanda segue aberto (``reopen_tab_with_leftovers``).
                    tab_plan = pos_offline_sale.plan_open_tab(session, payload)
                    if tab_plan.outcome == "revision_only":
                        tab_plan = None
                direct_checkout = False

            try:
                result, session, tab_ref = _commit_sale_session(
                    session=session,
                    channel=channel,
                    config=config,
                    payload=payload,
                    actor=actor,
                    operator_username=operator_username,
                    direct_checkout=direct_checkout,
                    approved_by=approved_by,
                    approval_note=approval_note,
                    priced_at=offline_at,
                    tab_plan=tab_plan,
                )
            except (OrderValidationError, OrderCommitError) as exc:
                # A regra do commit recusou: NADA nasceu (a transação desfaz o
                # claim e a sessão). Sem esta tradução a recusa subia crua, virava
                # 500, e o PDV acendia "Resultado da cobrança não confirmado" —
                # a trava contra cobrança dupla — por um pedido que nunca existiu.
                raise _commit_refusal(exc) from exc
            _answer_sale_claim(claim, order_ref=result.order_ref)
            if tab_plan is not None and tab_plan.outcome == "lines_left_open":
                leftover_tab = pos_offline_sale.reopen_tab_with_leftovers(
                    channel=channel, config=config, plan=tab_plan, previous_data=session.data or {},
                    actor=actor, operator_username=operator_username,
                )

            from shopman.shop.services.pos_sale_recovery import prepare

            prepare(result.order_ref, shift_id=shift.pk, operator_username=operator_username)

    if existing is not None:
        if alert_order_ref:
            pos_offline_sale.alert_manager(alert_order_ref, duplicate_of=_payload_client_request_id(payload))
        return _resume_committed_sale(existing.ref)

    # Fora da transação, e a ordem importa: os callbacks de ``on_commit`` do
    # lifecycle já rodaram e já reescreveram ``order.data``. Escrever o carimbo
    # da comanda ANTES deles fazia a reescrita apagar o ``client_request_id``, e
    # sem essa chave o replay do mesmo envio não encontra a venda — cria a
    # segunda. Medido: no ``main`` o pedido sai com a chave; com o carimbo dentro
    # da transação, sai sem.
    try:
        _mark_tab_committed(
            order_ref=result.order_ref,
            tab_ref=tab_ref,
            operator_username=operator_username,
            session_data=session.data,
        )
        # Marcador de transição na trilha da sessão; o mesmo ``session_key`` agora
        # resolve para o Order, cujo lifecycle é auditado pelo OrderEvent.
        session.emit_event("sale_committed", actor=operator_username, payload={
            "order_ref": result.order_ref, "total_q": int(result.total_q),
        })
        logger.info("pos_close_tab order=%s tab=%s session=%s total=%s", result.order_ref, tab_ref, session.session_key, result.total_q)
        if leftover_tab is not None:
            logger.info("pos_offline_tab_left_open order=%s tab=%s session=%s", result.order_ref, tab_ref, leftover_tab.session_key)
        if offline_at is not None:
            pos_offline_sale.alert_manager(result.order_ref)
    except Exception as exc:
        raise _committed_sale_error(result.order_ref, exc) from exc
    # Fora do ``try``: a retomada já traduz e loga a própria recusa.
    return _resume_committed_sale(result.order_ref)


def _committed_sale_error(order_ref: str, exc: Exception):
    """A recusa de uma venda que já existe, com pedido e código no log (#5500).

    Venda criada sem pagamento registrado é fato de dinheiro: o 409 que o balcão
    vê não pode sair do servidor sem deixar rastro de qual pedido e por quê.
    """
    from shopman.shop.services.pos_sale_recovery import _as_error

    error = _as_error(order_ref, exc)
    logger.warning("pos_sale_settlement_refused order=%s code=%s", order_ref, error.code)
    return error


def _ensure_expected_total(payload: dict) -> None:
    """O total que a tela mostrou é o total que se cobra (D42, 02/10/2026).

    A tela manda ``expected_total_q`` (o total da revisão que o operador viu) e o
    servidor recalcula pela MESMA conta da revisão (``_payload_total_q``: itens
    repesados, preço de tabela carimbado, desconto, taxa de entrega). Diferente,
    para cima OU para baixo, a venda é recusada antes de qualquer escrita: cobrar
    um número que o operador não conferiu com o cliente é cobrança surpresa, e
    cobrar a menos é dinheiro que a casa não vê sair. Molde: o ``total_changed``
    do checkout da loja (``CommitService.validate_expected_total``), mesmo
    código e mesmo contexto ``old_total_q``/``new_total_q``.

    Ausente em qualquer fronteira é recusa, não "confie": antes do go-live não
    há cliente antigo a preservar, e todo chamador confirma o mesmo total.

    A retentativa da MESMA venda (``client_request_id`` que já virou pedido) não
    chega aqui: ``close_sale`` a responde com o pedido antes de toda régua.
    """
    expected = payload.get("expected_total_q")
    if expected is None:
        raise PosIntentError(
            code="expected_total_required",
            message="A venda chegou sem o total que a tela mostrou. Atualize o PDV e valide de novo.",
            field="expected_total_q",
            focus="payment",
            recovery="Atualize o PDV antes de reenviar a venda.",
        )
    current = _payload_total_q(payload)
    if int(expected) == current:
        return
    raise _total_changed(old_total_q=int(expected), new_total_q=current)


def _total_changed(*, old_total_q: int, new_total_q: int) -> PosIntentError:
    """A recusa de quando o total da tela não é o total que se cobraria.

    Uma frase só para as duas portas que a levantam: a conta da revisão
    (``_ensure_expected_total``) e o próprio commit do Orderman, que confere o
    ``expected_total_q`` contra a soma das linhas JÁ precificadas pelo motor.
    """
    return PosIntentError(
        code="total_changed",
        message=(
            f"O total mudou de R$ {format_money(old_total_q)} para R$ {format_money(new_total_q)}. "
            "Confira com o cliente antes de cobrar."
        ),
        field="expected_total_q",
        focus="payment",
        recovery="Confira o total novo com o cliente e valide de novo.",
        context={"old_total_q": old_total_q, "new_total_q": new_total_q},
    )


def _committed_sale_for_request(*, channel_ref: str, payload) -> Order | None:
    """O pedido em que a chave deste envio já virou, se virou (leitura solta).

    A trava de verdade é ``_claim_sale_request``: aqui só se enxerga venda já
    commitada, e é só ela que pode responder sem passar pela régua.
    """
    if not isinstance(payload, dict):
        return None
    from shopman.orderman.models import IdempotencyKey

    from shopman.shop.services.pos_intent import _client_request_id

    # O corpo ainda é o cru: a chave passa pela MESMA normalização do
    # ``parse_pos_sale_intent`` (que a corta em 128), senão a chave longa que
    # fechou a venda não se acharia aqui. Chave inválida: o parse recusa, e
    # nenhuma venda nasceu com ela.
    try:
        key = _client_request_id(payload.get("client_request_id"))
    except PosIntentError:  # silêncio-deliberado: o parse logo abaixo recusa a chave inválida com o motivo
        return None
    if not key:
        return None
    claim = IdempotencyKey.objects.filter(scope=_sale_claim_scope(channel_ref), key=key).first()
    return _claimed_sale(claim) or _existing_sale_by_client_request_id(
        channel_ref=channel_ref, payload={"client_request_id": key}
    )


def _resume_committed_sale(order_ref: str) -> PosSaleResult:
    from shopman.shop.services.pos_sale_recovery import settle

    try:
        payment_result = settle(order_ref)
        order = Order.objects.get(ref=order_ref)
    except Exception as exc:
        raise _committed_sale_error(order_ref, exc) from exc
    try:
        from shopman.shop.services import fiscal as fiscal_service
        from shopman.shop.services.payment_gate import payment_is_captured, requires_captured_payment

        # Venda de balcão emite no fechamento; encomenda (retirada/entrega pela
        # frente) sai daqui só com a Via Recibo, e a nota nasce na saída da
        # mercadoria (``fiscal.emit_on_payment``, decisão de 26/09/2026).
        if not requires_captured_payment(order) or payment_is_captured(order):
            fiscal_service.emit_on_payment(order)
    except Exception as exc:
        logger.warning("pos_close_fiscal_emit_failed order=%s", order_ref, exc_info=True)
        _alert_fiscal_emit_failed(order_ref, exc)
    return PosSaleResult(
        order_ref=order_ref,
        total_q=int(order.total_q),
        fiscal_hint=_sale_fiscal_hint(order),
        payment=payment_result,
    )


def _alert_fiscal_emit_failed(order_ref: str, exc: BaseException) -> None:
    """Venda fechada e NFC-e que nem chegou a ser enfileirada.

    Reusa ``integration_failed`` de propósito: o modelo o define como
    "integração externa de SAÍDA falhando", e é exatamente isto — a nota não
    saiu. O canal também notifica quem tem ``shop.manage_orders``, porque nota
    faltando é assunto do gestor, não do balcão (que já não pode fazer nada
    sobre a venda encerrada).

    Nunca levanta: o dinheiro já entrou e a venda não pode ser derrubada por
    causa do aviso dela.
    """
    try:
        from shopman.shop.services import observability

        observability.record_integration_failure(
            provider="fiscal",
            operation="emit_nfce",
            detail=f"pedido {order_ref}: {exc}",
            severity="error",
            exc=exc,
            context={"order_ref": order_ref, "surface": "pos"},
        )
    except Exception:
        logger.exception("pos_close_fiscal_alert_failed order=%s", order_ref)


def _locked_session(session: Session) -> Session:
    """A sessão relida sob ``select_for_update``: quem chegou depois espera aqui."""
    return Session.objects.select_for_update().get(pk=session.pk)


def _sale_claim_scope(channel_ref: str) -> str:
    return f"pos_sale:{channel_ref}"[:64]


def _claim_sale_request(*, channel_ref: str, payload: dict):
    """Trava a chave do submit no banco, para dois envios simultâneos virarem um.

    Usa a ``IdempotencyKey`` do orderman, que já tem a ``UniqueConstraint``
    ``(scope, key)`` — o mesmo mecanismo do commit de sessão e do replay de
    webhook, e por isso nenhuma migração nova. O escopo é o CANAL (e não a
    sessão, como no commit): duas finalizações de balcão direto nascem em
    sessões diferentes, então um escopo por sessão não as encontraria.

    Duas coisas acontecem aqui, e as duas importam:

    1. **A espera.** Quem chega segundo não enxerga a linha da primeira (READ
       COMMITTED esconde INSERT não commitado), tenta inserir a sua e bloqueia
       no índice único até a transação vencedora terminar. Aí volta, relê SOB
       LOCK e continua. O ``select_for_update`` sozinho não bastaria: sobre uma
       linha invisível ele não trava nada.
    2. **A resposta.** A linha travada é onde o vencedor escreve o ``order_ref``
       (ver ``_answer_sale_claim``), e é por isso que ela é devolvida em vez de
       descartada. Perguntar ao pedido no lugar dela não funciona: o
       ``client_request_id`` só chega em ``order.data`` no ``_mark_tab_committed``,
       que roda DEPOIS da transação — no instante em que o perdedor desbloqueia,
       o pedido do vencedor já existe mas ainda está sem a chave. Foi exatamente
       assim que a primeira versão desta trava serializou direitinho e mesmo
       assim criou o segundo pedido.

    Sem ``client_request_id`` não há o que travar — a tela sempre manda um, e
    quem chama a API crua sem chave está dizendo que cada envio é uma venda.
    """
    key = _payload_client_request_id(payload)
    if not key:
        return None
    from shopman.orderman.models import IdempotencyKey

    scope = _sale_claim_scope(channel_ref)
    for _attempt in range(2):
        claim = IdempotencyKey.objects.select_for_update().filter(scope=scope, key=key).first()
        if claim is not None:
            return claim
        try:
            # Savepoint próprio: a violação de unicidade é o resultado ESPERADO
            # do perdedor, e sem ele o erro envenenaria a transação inteira.
            with transaction.atomic():
                # Nasce ``in_progress`` e vira ``done`` quando a venda commita —
                # mesmo ciclo do claim de webhook. O ``expires_at`` é marca de
                # faxina futura, não semântica: hoje nada recolhe a tabela, e a
                # trava fica. Se um dia recolher, o replay tardio ainda acha a
                # venda pelo ``client_request_id`` em ``order.data``.
                return IdempotencyKey.objects.create(
                    scope=scope,
                    key=key,
                    status="in_progress",
                    expires_at=timezone.now() + timedelta(days=1),
                )
        except IntegrityError:
            # silêncio-deliberado: perdemos a corrida do insert e, por termos
            # bloqueado nele, a vencedora já commitou. A próxima volta do laço
            # enxerga a linha.
            continue
    return IdempotencyKey.objects.select_for_update().filter(scope=scope, key=key).first()


def _claimed_sale(claim) -> Order | None:
    """O pedido que a trava aponta, se o envio anterior já virou venda."""
    if claim is None:
        return None
    order_ref = str(((claim.response_body or {}) if isinstance(claim.response_body, dict) else {}).get("order_ref") or "")
    if not order_ref:
        return None
    return Order.objects.filter(ref=order_ref).first()


def _answer_sale_claim(claim, *, order_ref: str) -> None:
    """Escreve o ``order_ref`` na trava, ainda DENTRO da transação da venda.

    É isto que faz o segundo envio devolver a mesma venda em vez de criar outra:
    quando ele desbloqueia, a linha já traz a resposta. Se a venda falhar, o
    rollback leva a linha junto e a chave volta a estar livre — que é o certo,
    porque não houve venda para replicar.
    """
    if claim is None:
        return
    claim.status = "done"
    claim.response_code = 200
    claim.response_body = {"order_ref": order_ref}
    claim.save(update_fields=["status", "response_code", "response_body"])


def _commit_sale_session(
    *,
    session: Session,
    channel: Channel,
    config: ChannelConfig,
    payload: dict,
    actor: str,
    operator_username: str,
    direct_checkout: bool,
    approved_by: str = "",
    approval_note: str = "",
    priced_at=None,
    tab_plan=None,
):
    """Troca o conteúdo da sessão pelo carrinho do PDV e a commita. Roda sob a trava.

    ``approved_by`` é o gerente que o ``close_sale`` VERIFICOU nesta request — a única
    assinatura que pode ir para a linha do desconto.

    ``priced_at`` (venda sem conexão, ``pos_offline_sale``): o kernel precifica na
    hora da cobrança. Se a conta dele não bater com o total cobrado, a sessão é
    regravada com os preços cobrados (política ``external``, sem os modifiers de
    desconto), e a diferença fica em ``pos.offline.pricing``: o dinheiro já entrou.
    """
    from shopman.shop.services import pos_offline_sale

    tab_ref = "" if direct_checkout else _session_tab_ref(session)
    tab_display = "" if direct_checkout else _session_tab_display(session)
    fulfillment_type = _payload_fulfillment_type(payload)
    ops = _replace_session_ops(
        session, payload, operator_username, approved_by=approved_by, approval_note=approval_note,
    )
    ops.extend([
        {"op": "set_data", "path": "origin_channel", "value": "pos"},
        {"op": "set_data", "path": "fulfillment_type", "value": fulfillment_type},
        {"op": "set_data", "path": "pos_operator", "value": operator_username},
        {"op": "set_data", "path": "last_touched_at", "value": timezone.now().isoformat()},
    ])
    if direct_checkout:
        ops.append({"op": "set_data", "path": "pos.direct_checkout", "value": True})
    else:
        ops.extend([
            {"op": "set_data", "path": "tab_ref", "value": tab_ref},
            {"op": "set_data", "path": "tab_display", "value": tab_display},
        ])
    client_request_id = _payload_client_request_id(payload)
    if client_request_id:
        ops.extend([
            {"op": "set_data", "path": "client_request_id", "value": client_request_id},
            {"op": "set_data", "path": "pos.client_request_id", "value": client_request_id},
        ])
    offline = _payload_offline(payload)
    if offline and priced_at is not None:
        offline["priced_at"] = priced_at.isoformat()
    if offline and tab_plan is not None:
        offline["tab"] = tab_plan.record()
    if payload.get("drawer_gate"):
        # Segue para ``order.data.pos.drawer_gate`` (o mesmo merge abaixo) e daí
        # para a linha ``sale`` do livro (``_record_sale``, DEV-2026-1528).
        ops.append({"op": "set_data", "path": "pos.drawer_gate", "value": payload["drawer_gate"]})
    if offline:
        # Segue para ``order.data.pos.offline`` pelo merge de ``pos`` em
        # ``_mark_tab_committed``: o pedido diz que nasceu de uma venda sem
        # conexão, quando o balcão cobrou e de quando eram os preços da tela.
        ops.append({"op": "set_data", "path": "pos.offline", "value": offline})
    if tab_plan is not None and tab_plan.inherited_fired and direct_checkout:
        # Linha cobrada aqui que já está na cozinha pela comanda fechada no outro
        # dispositivo: o pedido novo não a manda de novo ao KDS.
        from shopman.shop.adapters.kds import KDS_INHERITED_KEY

        ops.append({"op": "set_data", "path": KDS_INHERITED_KEY, "value": list(tab_plan.inherited_fired)})

    ctx = {"actor": actor}
    if priced_at is not None:
        from shopman.shop.modifiers import PRICED_AT_CTX_KEY

        ctx[PRICED_AT_CTX_KEY] = priced_at
    replay_ops = copy.deepcopy(ops) if priced_at is not None else []
    session = session_service.modify_session(
        session_key=session.session_key,
        channel_ref=channel.ref,
        ops=ops,
        ctx=ctx,
        channel_config=config.to_dict(),
    )
    if priced_at is not None:
        charged_q = pos_offline_sale.charged_total_q(payload)
        server_q = pos_offline_sale.session_total_q(session)
        if server_q != charged_q:
            # O cobrado se explica pelo catálogo da tabela da tela ou da hora da
            # cobrança (histórico de preços)? Sem explicação, vale o cobrado do
            # mesmo jeito (o dinheiro entrou), e a venda fica "a conferir".
            references = [copy.deepcopy(session.items or [])]
            for as_of in pos_offline_sale.catalog_instants(payload, priced_at=priced_at):
                session = _price_at_catalog(session, channel=channel, config=config, ops=replay_ops, ctx=ctx, as_of=as_of)
                references.append(copy.deepcopy(session.items or []))
            pricing = pos_offline_sale.pricing_record(charged_q=charged_q, server_q=server_q, priced_at=priced_at)
            pricing.update(pos_offline_sale.explain_charge(payload, references, operator_username=operator_username))
            session = _reprice_as_charged(
                session, channel=channel, config=config, ops=replay_ops, ctx=ctx,
                record={**offline, "pricing": pricing},
            )
            logger.info(
                "pos_offline_charged_wins session=%s charged=%s server=%s",
                session.session_key, charged_q, server_q,
            )

    from shopman.orderman.services.commit import CommitAuthority, CommitSeal

    commit_ctx: dict = {"actor": actor}
    offline_charge = priced_at is not None
    sealed_total_q = (
        pos_offline_sale.charged_total_q(payload)
        if offline_charge
        else int(payload["expected_total_q"])
    )
    result = session_service.commit_session(
        session_key=session.session_key,
        channel_ref=channel.ref,
        idempotency_key=_payload_client_request_id(payload) or session_service.new_idempotency_key(),
        seal=CommitSeal(
            expected_revision=session.rev,
            expected_total_q=sealed_total_q,
            authority=(CommitAuthority.OFFLINE_CHARGE if offline_charge else CommitAuthority.OPERATOR_REVIEWED),
        ),
        ctx=commit_ctx,
    )
    # ⚠️ O carimbo da comanda e o marcador de trilha saíram daqui de propósito —
    # ver `close_sale`, que os chama DEPOIS de fechar a transação. Escrevê-los
    # aqui dentro os põe antes dos callbacks de `on_commit` do lifecycle, que
    # reescrevem `order.data` inteiro a partir do estado que leram e apagam o
    # `client_request_id`. Sem essa chave o replay não acha a venda e cria a
    # segunda — exatamente o duplo pedido que o claim de idempotência existe
    # para impedir.
    return result, session, tab_ref


def review_sale(
    *,
    channel_ref: str,
    payload: dict,
    operator_username: str,
) -> PosSaleReview:
    """Validate a POS checkout intent without committing the Orderman session."""
    from shopman.shop.services.pos_receipt_identity import require_receipt_identity_choice

    payload = _inherit_sales_mode(channel_ref, payload)
    payload = parse_pos_sale_intent(payload, for_commit=True).payload
    require_receipt_identity_choice(payload)
    channel, config = _channel_and_config(channel_ref)
    _stamp_pricing_channel(payload, channel)
    weighed_sale.apply_to_payload(payload, channel=channel)
    _refuse_priceless_items(payload, channel=channel)
    _refuse_invalid_coupon(payload, channel_ref=channel.ref)
    session = _payload_open_tab_session(channel_ref=channel.ref, payload=payload)
    if session is None and _payload_has_tab_identity(payload):
        raise OperatorRefusal("Abra a comanda antes de validar.")
    # A etiqueta que o KERNEL carimbou vale mais que a que o cliente mandou.
    _stamp_list_prices_from_session(payload, session)
    priced: dict[int, dict] = {}
    if session is None:
        # Sem comanda, o kernel ainda não precificou nada: a revisão pergunta ao
        # motor, para a tela mostrar o total que o fechamento vai cobrar (P0-1).
        priced = _stamp_engine_prices(payload, channel=channel, config=config, operator_username=operator_username)
    else:
        priced = _stamp_tab_engine_prices(
            payload, session, channel=channel, config=config, operator_username=operator_username,
        )
    _ensure_resolved_prices(payload)
    # O desconto manual também é o do motor (A3-1): o total da revisão é o que o
    # selo do fechamento confere, sem conta paralela do PDV.
    with_manual = _stamp_engine_manual_discounts(
        payload, channel=channel, config=config, operator_username=operator_username, session=session,
    )
    priced_lines = _review_priced_lines(payload, priced, with_manual)

    fulfillment_type = _payload_fulfillment_type(payload)
    payment_collection = _payload_payment_collection(payload, fulfillment_type)
    subtotal_q = _payload_subtotal_q(payload)
    line_discount_q = _payload_line_discounts_q(payload)
    order_discount_q = _payload_applied_order_discount_q(payload)
    discount_q = order_discount_q + line_discount_q
    delivery = _resolve_delivery_fee(payload)
    delivery_fee_q = delivery.fee_q
    delivery_day, delivery_slots, delivery_earliest_slot = _schedule_review_context(payload)
    total_q = _payload_total_q(payload)
    tenders = _payload_tenders(
        payload,
        payment_collection=payment_collection,
        total_q=total_q,
        pos_terminal_ref=str(payload.get("pos_terminal_ref") or "").strip(),
        require_complete=False,
    )
    payment_method = _legacy_payment_method(payload, tenders)
    _require_house_account_if_on_account(payload, payment_method=payment_method, tenders=tenders)
    tender_total_q = sum(_int_q(tender.get("amount_q")) for tender in tenders)
    cash_tender_total_q = sum(
        _int_q(tender.get("amount_q")) for tender in tenders if _is_cash_tender(tender)
    )
    tendered_q = _int_q(payload.get("tendered_q"))
    threshold_q = discount_approval_threshold_q()
    warnings: list[dict] = []
    coupon, coupon_warning = _coupon_review(payload, session)
    if coupon_warning is not None:
        warnings.append(coupon_warning)
    # Fora da área: UMA regra, dita aqui e cobrada igual no fechamento
    # (`_require_delivery_coverage`). Sem taxa combinada, a entrega não fecha; com
    # ela, fecha, e o pedido guarda quem combinou e quando.
    if delivery.blocked:
        warnings.append({
            "code": "delivery_out_of_area",
            "field": "delivery_address",
            "message": delivery_out_of_area_message(delivery.distance_km),
        })
    elif delivery.out_of_area:
        warnings.append({
            "code": "delivery_out_of_area_agreed",
            "field": "delivery_address",
            "message": (
                "Endereço fora da área de entrega, com taxa combinada por "
                f"{_bare_username(operator_username) or 'você'}. Fica registrado no pedido."
            ),
        })
    # Endereço incompleto para a nota da entrega: aviso aqui (a review é tela);
    # a recusa mora em `_require_delivery_fiscal_identity`, no `close_sale`.
    address_warning = _delivery_address_warning(payload, channel_ref=channel.ref)
    if address_warning:
        warnings.append(address_warning)
    # Mínimo de entrega: aviso aqui, com a frase da recusa; a tela trava o
    # Validar com ele (a recusa mora em `_require_delivery_minimum`).
    delivery_minimum_q = _delivery_minimum_shortfall_q(payload)
    if delivery_minimum_q:
        from shopman.shop.rules.validation import delivery_minimum_message

        warnings.append({
            "code": "below_delivery_minimum",
            "field": "items",
            "message": delivery_minimum_message(delivery_minimum_q),
        })
    # Agendado sem cliente é promessa sem destinatário. Aqui é aviso (a review
    # é tela); a recusa de verdade mora em `_require_customer_if_scheduled`,
    # no `close_sale` — mesmo code/field, para a UI apontar o mesmo lugar.
    if _fulfillment_requires_customer(payload) and not _payload_identifies_customer(payload):
        warnings.append({
            "code": "customer_required_for_scheduled",
            "field": "customer_phone",
            "message": (
                "Pedido agendado precisa de um cliente identificado: "
                "é o contato se algo mudar até a data."
            ),
        })
    # Excesso que NÃO é dinheiro não vira troco (ver `change_q`); avisa para o
    # operador corrigir a linha antes de finalizar, em vez de descobrir depois.
    non_cash_excess_q = max(0, tender_total_q - total_q) - min(
        max(0, tender_total_q - total_q), cash_tender_total_q
    )
    if non_cash_excess_q > 0:
        warnings.append({
            "code": "tender_overpaid_non_cash",
            "field": "payment_tenders",
            "message": (
                f"Pagamento sem dinheiro acima do total em R$ {format_money(non_cash_excess_q)}. "
                "Não há troco para cartão ou Pix; ajuste o valor da linha."
            ),
        })
    if payment_method == "cash" and payment_collection == "terminal" and tendered_q <= 0:
        warnings.append({
            "code": "cash_tendered_amount_blank",
            "field": "tendered_q",
            "message": "Valor recebido em dinheiro não informado; o fechamento assumirá valor exato.",
        })
    if payment_method == "cash" and payment_collection == "terminal" and 0 < tendered_q < total_q:
        warnings.append({
            "code": "cash_tendered_amount_too_low",
            "field": "tendered_q",
            "message": "Valor recebido em dinheiro menor que o total da venda.",
        })
    # "Troco para" menor que o total não paga a entrega: avisa na revisão (não
    # bloqueia — o combinado da porta pode mudar; quem manda é o operador).
    cash_tendered_q = sum(
        int(t.get("amount_q") or 0) for t in (payload.get("payment_tenders") or []) if t.get("method") == "cash"
    )
    change_for_q = cash_tendered_q or _int_q(payload.get("tendered_q")) or _int_q(payload.get("change_for_q"))
    if payment_collection == "on_delivery" and 0 < change_for_q < total_q:
        warnings.append({
            "code": "change_for_below_total",
            "field": "change_for_q",
            "message": (
                f"Troco para R$ {format_money(change_for_q)} é menor que o total "
                f"de R$ {format_money(total_q)}. Confira o combinado com o cliente."
            ),
        })
    if payment_method == "mixed" and total_q > 0 and tender_total_q <= 0:
        warnings.append({
            "code": "payment_tenders_required",
            "field": "payment_tenders",
            "message": "Adicione as linhas do pagamento misto antes de validar.",
        })
    elif payment_method == "mixed" and total_q > 0 and tender_total_q < total_q:
        warnings.append({
            "code": "payment_tenders_total_mismatch",
            "field": "payment_tenders",
            "message": "Os pagamentos informados não cobrem o total da venda.",
        })

    pix_warning = pix_payment_policy_warning(
        payload,
        total_q=total_q,
        payment_method=payment_method,
        tenders=tenders,
    )
    if pix_warning is not None:
        warnings.append(pix_warning)

    account_excess = _house_account_excess(payload, total_q=total_q)
    over_plan = _payload_over_plan(payload, channel_ref=channel.ref)
    approval_reasons = _approval_reasons(
        discount_q=discount_q, threshold_q=threshold_q, account_excess=account_excess, over_plan=over_plan,
    )

    # Aviso não-bloqueante de disponibilidade: no balcão a venda vale mesmo sem
    # estoque (a mercadoria já saiu da vitrine e o canal não auto-rejeita), mas
    # o operador deve VER a falta em vez de descobrir depois.
    #
    # A pergunta é feita PARA A DATA DO PEDIDO. Sem `target_date`, o `decide`
    # cai em ``timezone.localdate()`` e a encomenda para sexta era conferida
    # contra o estoque de hoje — o aviso saía errado nos dois sentidos: gritava
    # falta que a fornada de sexta cobre, e calava falta real da data.
    from shopman.shop.services import availability

    #
    # As linhas são decididas em LOTE (``decide_many``): a mesma resposta de
    # ``decide`` linha a linha, com o canal, a vitrine e o estoque lidos uma vez
    # para a sacola inteira. Linha a linha, eram ~15 consultas por item, e a
    # review roda a cada mudança do carrinho (trava em
    # ``tests/test_pos_review_queries.py``).
    target_date = _payload_commitment_date(payload)
    checked = []
    for item in payload.get("items", []):
        if _is_delivery_fee_item(item):
            continue
        sku = str(item.get("sku") or "")
        qty = _line_qty(item)
        if not sku or qty <= 0:
            continue
        checked.append((item, sku, qty))
    decisions = availability.decide_many(
        [(sku, qty) for _item, sku, qty in checked],
        channel_ref=channel.ref,
        target_date=target_date,
    )
    not_ready: list[tuple[str, str, Decimal]] = []
    # Encomenda para data ainda sem lote planejado do item: não é falta, é pedido à
    # Produção (WP-E3, D2). Só se pergunta pelo que não foi aprovado.
    from shopman.shop.services import stock as stock_service

    unplanned = stock_service.unplanned_on(
        [sku for (_item, sku, _qty), decision in zip(checked, decisions, strict=True) if not decision.get("approved")],
        target_date,
    )
    # Sem lote, a encomenda vai até o teto proposto (#3687): o fechamento recusa
    # acima dele, e a review já diz o número.
    over_proposed = {line["sku"]: line for line in _payload_over_proposed(payload)}
    # Lote já produzido: o que ele tem é o fim da conta, e o fechamento recusa acima.
    closed_lots = {line["sku"]: line for line in _payload_closed_lots(payload, channel_ref=channel.ref)}
    for (item, sku, qty), decision in zip(checked, decisions, strict=True):
        name = str(item.get("name") or sku)
        if decision.get("approved"):
            # Prometido, mas parte sai de lote: o operador combina a espera.
            ready = decision.get("ready_qty")
            if decision.get("orderable_ceiling") is not None and ready is not None and qty > ready:
                not_ready.append((name, sku, qty - ready))
            continue
        # O `sku` deixa a tela marcar o item na conta (a ressalva é terciária: um
        # sinal no item, não uma caixa a mais no Pagamento; dono, 03/11/2026).
        if sku in closed_lots:
            if closed_lots[sku]["requested_qty"] <= closed_lots[sku]["free_qty"]:
                continue
            shortfall = _closed_lot_numbers(closed_lots[sku])
        elif sku in over_proposed:
            shortfall = (
                f"ainda sem lote planejado para {target_date.strftime('%d/%m')}, e a Produção propõe "
                f"até {_qty_display(over_proposed[sku]['ceiling_qty'])}. Acima disso, só planejando o lote."
            )
        elif sku in unplanned:
            shortfall = f"ainda sem lote planejado para {target_date.strftime('%d/%m')}. Vira pedido à Produção."
        else:
            shortfall = _availability_shortfall(decision, requested_qty=qty, target_date=target_date)
        warnings.append({
            "code": "item_low_stock",
            "field": "items",
            "sku": sku,
            "message": f"{name}: {shortfall}",
        })
    if not_ready:
        started = _started_lot_qty([sku for _name, sku, _missing in not_ready], target_date)
        for name, sku, missing in not_ready:
            warnings.append({
                "code": "item_not_ready",
                "field": "items",
                "sku": sku,
                "message": f"{name}: {_lot_stage(started.get(sku, Decimal('0')), missing)}, não pronto",
            })

    return PosSaleReview(
        intent_version=POS_SALE_INTENT_VERSION,
        tab_ref=_session_tab_ref(session) if session is not None else "",
        subtotal_q=subtotal_q,
        discount_q=discount_q,
        line_discount_q=line_discount_q,
        order_discount_q=order_discount_q,
        delivery_fee_q=delivery_fee_q,
        total_q=total_q,
        payment_method=payment_method,
        payment_collection=payment_collection,
        tender_total_q=tender_total_q,
        tender_count=len(tenders),
        tendered_q=tendered_q,
        # Troco só sai da gaveta, então só o DINHEIRO recebido a mais vira troco.
        # No misto, o excedente é limitado à parcela em espécie: um cartão digitado
        # a mais não é troco (a maquininha cobra o que foi passado), e tratá-lo como
        # troco mandava o operador devolver dinheiro de verdade por um erro de
        # digitação. No dinheiro simples, o troco vem do valor recebido.
        change_q=(
            min(max(0, tender_total_q - total_q), cash_tender_total_q)
            if payment_method == "mixed"
            else (max(0, tendered_q - total_q) if tendered_q else 0)
        ),
        requires_manager_approval=bool(approval_reasons),
        manager_approval_threshold_q=threshold_q,
        receipt_channels=tuple(payload.get("receipt_channels") or ()),
        fiscal_tax_id_requested=bool(str(payload.get("fiscal_tax_id") or "").strip()),
        approval_reasons=tuple(approval_reasons),
        house_account_limit=account_excess.as_dict() if account_excess is not None else None,
        preorder_over_plan=tuple(over_plan),
        warnings=tuple(warnings),
        delivery_fee_source=delivery.source,
        delivery_distance_km=delivery.distance_km,
        delivery_fee_waiver=_waiver_review(delivery),
        delivery_date=delivery_day.isoformat() if delivery_day else "",
        delivery_slots=delivery_slots,
        delivery_earliest_slot=delivery_earliest_slot,
        priced_lines=priced_lines,
        coupon=coupon,
    )


def _review_priced_lines(
    payload: dict, priced: dict[int, dict], with_manual: dict[int, dict],
) -> tuple[dict, ...]:
    """As linhas da venda como o motor as cobra, no formato da linha da comanda.

    ``priced`` é a linha do motor sem os descontos manuais; ``with_manual``,
    com eles (vazio quando a venda não tem desconto manual). Nenhuma das duas
    é conta do PDV: quando o desconto manual vence a linha, o motor carimba ``_disc`` do tipo ``manual`` com o valor por unidade,
    e é esse o preço que a linha cobra; quando perde, a linha cobra o automático
    e mostra o rótulo dele. O desconto de PEDIDO não entra no preço da linha: a
    tela o mostra à parte.

    A revisão responde por todas as linhas, inclusive quando o último desconto
    manual foi removido. O total e o preço da linha voltam juntos.

    ``meta.manual_discount`` volta quando o motor decidiu o desconto pedido: é por
    ele que o eco diz se o desconto do operador valeu ou foi descartado por um
    automático maior (``manual_discount_discarded``).
    """
    lines: list[dict] = []
    for index, item in enumerate(payload.get("items") or []):
        if not isinstance(item, dict) or _is_delivery_fee_item(item):
            continue
        line_id = str(item.get("line_id") or "")
        engine_line = priced.get(index) or with_manual.get(index)
        if not line_id or not engine_line:
            continue
        meta = engine_line.get("meta") or {}
        charged_q = _int_q(engine_line.get("unit_price_q"))
        list_q = _int_q(meta.get("_list_q")) or charged_q
        disc = dict(meta.get("_disc") or {})
        if disc.get("scope") == "order":
            disc = {}
        manual_meta = (with_manual.get(index) or {}).get("meta") or {}
        manual_disc = manual_meta.get("_disc") or {}
        manual_won = manual_disc.get("type") == "manual"
        if manual_won:
            list_q = _int_q(manual_meta.get("_list_q")) or list_q
            charged_q = list_q - _int_q(manual_disc.get("amount_q"))
            disc = dict(manual_disc)
        line_meta: dict = {"_list_q": list_q, **({"_disc": disc} if disc else {})}
        if manual_meta.get("manual_discount"):
            line_meta["manual_discount"] = dict(manual_meta["manual_discount"])
        qty = _line_qty(item)
        # O manual que venceu a linha cobra em todas as unidades: o total é
        # ``qty × cobrado``, não o grupo do fixo de pedido que ele deslocou. Só a
        # linha partida sem manual manda o total do grupo (#3327).
        group_total_q = 0 if manual_won else _int_q(engine_line.get("line_total_q"))
        lines.append({
            "line_id": line_id,
            "unit_price_q": charged_q,
            "qty": weighed_sale.qty_number(qty),
            "line_total_q": group_total_q or monetary_mult(Decimal(str(qty)), charged_q),
            "priced_qty": weighed_sale.qty_number(qty),
            "meta": line_meta,
        })
    return tuple(lines)


def _waiver_review(delivery: DeliveryFeeResolution) -> dict | None:
    waiver = delivery.waiver
    if waiver is None or delivery.source in ("manual", "blocked"):
        return None
    return {
        "reason": waiver.reason,
        "promotion_name": waiver.promotion_name,
        "threshold_q": waiver.threshold_q,
        "base_fee_q": waiver.base_fee_q,
        "group_name": waiver.group_name,
    }


def _schedule_review_context(payload: dict):
    """A data e as janelas que a tela vai oferecer para este pedido.

    Data em branco no pedido é HOJE — e hoje é o dia da LOJA, lido do relógio do
    servidor. Deixar o dispositivo do balcão decidir parecia inofensivo até se
    lembrar de que um tablet com fuso errado agenda a entrega para ontem.

    ⚠️ **Retirada responde também.** Isto já foi ``_delivery_review_context`` e
    devolvia ``(None, ())`` para retirada, porque a data nasceu dentro do
    formulário de entrega. Mas *quando* é fato do PEDIDO: a casa recebe encomenda
    por telefone para retirar na quinta, e o balcão não tinha onde escrever isso.
    A tela não oferecia porque o servidor não respondia.

    As janelas vêm anotadas com a prontidão do carrinho: a que não cabe volta
    desabilitada e com o motivo, nunca some da lista (ver ``fulfillment_window``).
    """
    from datetime import date as _date

    from shopman.shop.services import fulfillment_window

    raw = str(payload.get("delivery_date") or "").strip()
    if raw:
        try:
            day = _date.fromisoformat(raw)
        except ValueError:  # silêncio-deliberado: a revisão sai sem janela; o fechamento relê a data
            return None, (), ""
    else:
        day = timezone.localdate()

    # ⚠️ A venda comum de balcão NÃO paga por esta pergunta.
    #
    # `annotate` consulta a prontidão, e a metade observada varre 30 dias de
    # WorkOrder com `django_datetime_cast_date(finished_at)` — não-sargável e
    # sem cache. Medido: +2 queries em toda review, inclusive nas vendas de
    # retirada para agora, que são a esmagadora maioria e nunca vão agendar.
    #
    # Sem data e sem horário no payload não há agendamento em jogo: devolve o
    # dia e uma grade vazia. Quem abre o diálogo busca em `/pos/schedule/`.
    if not raw and not str(payload.get("delivery_time_slot") or "").strip():
        return day, (), ""

    context = fulfillment_window.annotate(day, _payload_skus(payload))
    return day, tuple(context["windows"]), context["earliest_ref"]


def _payload_commitment_date(payload: dict):
    """A data PARA A QUAL o pedido é — hoje quando o balcão não agendou nada.

    É o mesmo ``delivery_date`` que o agendamento grava (``_append_schedule_ops``)
    e que ``get_commitment_date`` lê no pedido já criado; aqui ele é lido do
    payload porque a review acontece ANTES de o pedido existir.
    """
    from datetime import date as _date

    raw = str(payload.get("delivery_date") or "").strip()
    if raw:
        try:
            return _date.fromisoformat(raw)
        except ValueError:  # silêncio-deliberado: data ilegível é recusada com
            pass            # motivo por `_validate_schedule`; aqui só decide para
    return timezone.localdate()  # QUE DIA perguntar o estoque, e hoje é o certo.


def _qty_display(value) -> str:
    """Quantidade na língua do balcão: ``3``, ``0,5``, ``1,25``.

    Vírgula porque é texto que o operador lê, e sem zero à toa porque
    "só 3,00 em estoque" soa a sistema, não a padaria.
    """
    from decimal import Decimal as _D
    from decimal import InvalidOperation

    try:
        number = _D(str(value)).normalize()
    except (InvalidOperation, ValueError, TypeError):  # silêncio-deliberado: só texto de tela; não decide quantidade
        return "0"
    text = format(number, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return (text or "0").replace(".", ",")


def _started_lot_qty(skus: list[str], target_date) -> dict[str, Decimal]:
    """Quanto dos lotes da data já foi aberto na Produção, por SKU (uma consulta)."""
    from django.db.models import Sum
    from shopman.craftsman.models import WorkOrder

    rows = (
        WorkOrder.objects.filter(
            output_sku__in=skus, status=WorkOrder.Status.STARTED, target_date__lte=target_date,
        )
        .values("output_sku")
        .annotate(total=Sum("quantity"))
    )
    return {row["output_sku"]: row["total"] or Decimal("0") for row in rows}


def _lot_stage(started_qty: Decimal, missing: Decimal) -> str:
    """Em que ponto da Produção está o que ainda falta ficar pronto.

    Os nomes são as quantidades da Produção: *previsto* é lote já aberto,
    *planejado* é lote que ainda não começou (dono, 28/10/2026). Se o aberto
    não cobre o que falta, parte depende do que nem começou: planejado.
    """
    return "Previsto" if started_qty >= missing else "Planejado"


def _availability_shortfall(decision: dict, *, requested_qty=None, target_date=None) -> str:
    """Por que este item não foi aprovado — na língua do balcão.

    Três causas distintas saíam com a MESMA frase ("só N em estoque"), o que
    mandava o operador conferir a gôndola quando o problema era o produto estar
    pausado ou fora do cardápio do PDV. E ``int(available_qty)`` truncava: meio
    quilo de queijo virava "só 0 em estoque" numa venda que estava correta.
    """
    if decision.get("is_paused"):
        return "pausado no cardápio do balcão. A venda vale; confira o cadastro."
    if decision.get("reason_code") == "not_in_listing":
        return "fora do cardápio do balcão. A venda vale; confira o cadastro."
    available = decision.get("available_qty") or 0
    if target_date is not None and target_date > timezone.localdate():
        # ENCOMENDA (#2559): o número é o PLANO da data, não o estoque, e a venda
        # não é de balcão. Na encomenda PDV-261116-K16 a frase dizia "só 44 em
        # estoque. A venda de balcão vale" para 200 baguetes pedidas contra 22
        # planejadas. O que passa do plano fica registrado como demanda e a
        # Produção recebe o aviso no fechamento (``stock.alert_demand_over_plan``).
        asked = f"{_qty_display(requested_qty)} pedidas, " if requested_qty is not None else ""
        return (
            f"{asked}{_qty_display(available)} planejadas para {target_date.strftime('%d/%m')}. "
            "O que passa do plano fica como encomenda sem fornada, e a Produção é avisada."
        )
    return f"só {_qty_display(available)} em estoque. A venda de balcão vale; confira o estoque depois."


def _validate_schedule(payload: dict) -> None:
    """A DATA e a JANELA combinadas têm que ser cumpríveis. Falha FECHADO.

    A review já anota o que não cabe, mas review é tela: quem chega aqui é o
    payload, e payload não passa por tela. Uma fila offline que reenvia um
    rascunho de ontem, um relógio de tablet fora de hora, um operador que trocou o
    item depois de escolher o horário — nos três a promessa impossível entraria
    calada, e quem descobria era o cliente na porta.

    ⚠️ **A data é conferida SEMPRE, mesmo sem horário escolhido**, e é a metade
    que mais custa. Antes ela não era conferida em lugar nenhum: `pos_intent` a
    trata como texto livre de 32 caracteres, e o commit a gravava como viesse.
    Um dígito errado em "Outra data" — `2027` no lugar de `2026` — e o pedido
    nascia `accepted` para daqui a um ano: sem ticket de cozinha, sem baixa de
    estoque, sem fidelidade, sem notificação, e sem nada que alertasse ninguém.
    O cliente tinha pago em dinheiro e ido embora com o comprovante.

    A loja sempre guardou contra isso (`storefront/intents/checkout.py`); o
    balcão era estritamente mais fraco. `max_preorder_days` até viajava na
    projection do agendamento — e ninguém o aplicava, dos dois lados.

    Janela em branco continua passando: "a combinar" é resposta legítima do
    balcão, e exigir hora aqui inventaria fricção que a casa não tem.
    """
    from datetime import date as _date
    from datetime import timedelta as _timedelta

    from shopman.shop.services import fulfillment_window

    raw = str(payload.get("delivery_date") or "").strip()
    hoje = timezone.localdate()
    if raw:
        try:
            day = _date.fromisoformat(raw)
        except ValueError:
            raise OperatorRefusal("Data combinada inválida. Escolha uma data da lista.") from None
        if day < hoje:
            raise OperatorRefusal("A data combinada já passou. Escolha hoje ou uma data futura.")
        teto = hoje + _timedelta(days=_max_preorder_days())
        if day > teto:
            raise OperatorRefusal(
                f"A casa aceita encomenda até {teto.strftime('%d/%m/%Y')}. Escolha uma data mais próxima."
            )
        # Dia fechado (feriado, férias ou dia da semana sem expediente): a loja
        # online sempre recusou, e o balcão aceitava — encomenda prometida para
        # um dia em que ninguém abre a porta. A regra é a mesma das outras portas.
        from shopman.shop.services import preorder_dates

        refusal = preorder_dates.date_refusal(day, today=hoje)
        if refusal:
            raise OperatorRefusal(refusal)
    else:
        day = hoje

    window_ref = str(payload.get("delivery_time_slot") or "").strip()
    if not window_ref:
        return

    error = fulfillment_window.validate(day, window_ref, _payload_skus(payload))
    if error:
        raise OperatorRefusal(error)


def _fulfillment_requires_customer(payload: dict) -> bool:
    """Data/janela explícita distingue retirada combinada de venda imediata."""
    return (
        _payload_fulfillment_type(payload) == "delivery"
        or bool(str(payload.get("delivery_date") or "").strip())
        or bool(str(payload.get("delivery_time_slot") or "").strip())
    )


def _payload_identifies_customer(payload: dict) -> bool:
    """Algum identificador de cliente veio no payload? Qualquer um dos três vale."""
    return any(
        str(payload.get(key) or "").strip()
        for key in ("customer_ref", "customer_phone", "customer_name")
    )


def _require_order_mode_if_payment_link(payload: dict) -> None:
    """Link de pagamento só no modo Encomendas. Recusa ANTES do commit.

    Irmã de ``_require_contact_if_payment_link``. O link é a forma do pedido
    REMOTO anotado no balcão, e o resto do sistema o lê assim: a venda de link
    nunca é entrega de balcão (``is_counter_takeaway``), fica aberta até o
    dinheiro chegar e a nota sai na retirada. No modo Balcão o cliente está na
    frente e leva o pão agora; fechar ali com link produz o recibo "A nota
    fiscal sai na retirada" de um pão já entregue.

    A tela não oferece o link no Balcão (``payment_method_sales_modes``, lido
    pela projeção); esta é a trava para quem chega sem passar por ela.
    """
    from shopman.shop.services.pos_sales_mode import payment_method_sales_modes, sales_mode

    mode = sales_mode(payload)
    if all(mode in payment_method_sales_modes(method) for method in _payload_payment_method_set(payload)):
        return
    raise PosIntentError(
        code="link_requires_order_mode",
        message="O link de pagamento é só para encomenda.",
        field="payment_tenders",
        focus="payment",
        recovery="No balcão, receba em Pix, cartão ou dinheiro. Para cobrar por link, lance a venda em Encomendas.",
    )


def _require_contact_if_payment_link(payload: dict) -> None:
    """Link de pagamento exige cliente com CONTATO. Recusa ANTES do commit.

    O link não é cobrança de balcão: é uma URL que alguém precisa RECEBER. Sem
    telefone nem e-mail, a venda fecha aguardando um pagamento que ninguém vai
    pedir — e a URL só volta pelo gestor. O pedido remoto sempre tem contato
    (foi por ele que o pedido chegou); exigi-lo é escrever o que já é verdade.

    O nome sozinho NÃO basta, e é essa a diferença para
    ``_require_customer_if_scheduled``: lá o que se quer é saber DE QUEM é a
    encomenda; aqui é ter PARA ONDE mandar.
    """
    if _payload_payment_method_set(payload) != {"link"}:
        return
    if any(str(payload.get(key) or "").strip() for key in ("customer_phone", "customer_email")):
        return
    raise PosIntentError(
        code="link_requires_customer_contact",
        message="O link precisa de um contato para ser enviado.",
        field="customer_phone",
        focus="customer",
        recovery="Identifique o cliente com telefone ou e-mail.",
    )


def _delivery_fiscal_order_view(payload: dict, *, channel_ref: str, require_complete: bool):
    """O pedido de entrega que ainda não existe, como a regra fiscal o lê.

    A pergunta "vai ter nota?" é a da emissão: ela lê o pagamento (as linhas),
    o pedido de comprovante e o CPF. Então o pedido é montado com os mesmos
    dados que o ``build_session_ops`` vai gravar.
    """
    from shopman.shop.services import delivery_fiscal_identity as identity

    payment_collection = _payload_payment_collection(payload, "delivery")
    total_q = _payload_total_q(payload)
    tenders = _payload_tenders(
        payload,
        payment_collection=payment_collection,
        total_q=total_q,
        pos_terminal_ref=str(payload.get("pos_terminal_ref") or "").strip(),
        require_complete=require_complete,
    )
    structured = payload.get("delivery_address_structured")
    data = {
        "fulfillment_type": "delivery",
        "payment": {
            "method": _legacy_payment_method(payload, tenders),
            "collection": payment_collection,
            "amount_q": total_q,
            **({"tenders": tenders} if tenders else {}),
        },
        "receipt": {"channels": list(payload.get("receipt_channels") or [])},
        "delivery_address_structured": structured if isinstance(structured, dict) else {},
    }
    tax_id = str(payload.get("fiscal_tax_id") or "").strip()
    if tax_id:
        data["fiscal"] = {"tax_id": tax_id}
    return identity.order_view(data=data, channel_ref=channel_ref, total_q=total_q)


def _delivery_address_warning(payload: dict, *, channel_ref: str) -> dict | None:
    """A ressalva de endereço incompleto para a nota, na review (não trava a conta)."""
    if _payload_fulfillment_type(payload) != "delivery":
        return None
    from shopman.shop.services import delivery_fiscal_identity as identity

    order = _delivery_fiscal_order_view(payload, channel_ref=channel_ref, require_complete=False)
    if not identity.requires_delivery_fiscal_identity(order):
        return None
    structured = (order.data or {}).get("delivery_address_structured") or {}
    gaps = [
        gap for gap in identity.recipient_gaps(tax_id="", address=structured)
        if gap.field == identity.ADDRESS_FIELD
    ]
    if not gaps:
        return None
    return {
        "code": "delivery_address_incomplete",
        "field": "delivery_address",
        "message": identity.address_gap_message(gaps),
    }


def _require_delivery_fiscal_identity(payload: dict, *, channel_ref: str) -> None:
    """Entrega com nota não fecha com o CPF/CNPJ errado nem sem o endereço completo.

    Sem CPF/CNPJ a entrega fecha: a nota sai presencial, consumidor não
    identificado (decisão do dono, 13/10/2026, a praxe do delivery).

    A mesma trava do commit (``rules.validation.DeliveryFiscalIdentityRule``),
    perguntada antes do commit para a recusa chegar no campo em que o operador
    conserta, e não como erro genérico.
    """
    if _payload_fulfillment_type(payload) != "delivery":
        return
    from shopman.shop.services import delivery_fiscal_identity as identity

    order = _delivery_fiscal_order_view(payload, channel_ref=channel_ref, require_complete=True)
    gaps = identity.delivery_fiscal_gaps(order)
    refused = identity.refusal(gaps)
    if refused is None:
        return
    code, field, _customer_message = refused
    if field == identity.TAX_ID_FIELD:
        raise PosIntentError(
            code=code,
            message=identity.TAX_ID_INVALID_MESSAGE,
            field="fiscal_tax_id",
            focus="receipt",
            recovery="Corrija o \"CPF na nota\" ou apague o documento: sem ele a nota sai sem identificar o cliente.",
        )
    raise PosIntentError(
        code=code,
        message=identity.address_gap_message(gaps),
        field="delivery_address",
        focus="delivery_address",
        recovery="Complete o endereço da entrega. A nota fiscal sai com ele.",
    )


def _delivery_minimum_shortfall_q(payload: dict) -> int:
    """O mínimo de entrega que esta venda NÃO alcança; ``0`` quando alcança ou não há.

    A mesma conta do commit (``rules.validation.DeliveryZoneRule``): as linhas de
    mercadoria já com os descontos manuais, sem a taxa de entrega. Retirada nunca
    tem mínimo.
    """
    if _payload_fulfillment_type(payload) != "delivery":
        return 0
    from shopman.shop.projections.cart import shop_rule_q

    minimum_q = shop_rule_q("delivery_minimum_q")
    if not minimum_q:
        return 0
    goods = {**payload, "items": [i for i in payload.get("items", []) if not _is_delivery_fee_item(i)]}
    goods_q = (
        _payload_subtotal_q(goods)
        - _payload_line_discounts_q(goods)
        - _payload_applied_order_discount_q(goods)
    )
    return minimum_q if goods_q < minimum_q else 0


DELIVERY_MINIMUM_RECOVERY = "Acrescente itens até o mínimo, ou troque a entrega por retirada."


def _require_delivery_minimum(payload: dict) -> None:
    """Entrega abaixo do mínimo não fecha — perguntado antes do commit, com a frase do commit."""
    minimum_q = _delivery_minimum_shortfall_q(payload)
    if not minimum_q:
        return
    from shopman.shop.rules.validation import delivery_minimum_message

    raise PosIntentError(
        code="below_delivery_minimum",
        message=delivery_minimum_message(minimum_q),
        field="items",
        focus="cart",
        recovery=DELIVERY_MINIMUM_RECOVERY,
    )


def delivery_out_of_area_message(distance_km: float | None) -> str:
    """A frase do fora da área: a mesma na revisão e na recusa do fechamento."""
    distancia = f" ({distance_km:g} km)".replace(".", ",") if distance_km is not None else ""
    return f"Endereço fora da área de entrega{distancia}."


DELIVERY_OUT_OF_AREA_RECOVERY = "Combine a taxa com o cliente e digite o valor, ou troque para retirada."


def _require_delivery_coverage(payload: dict) -> None:
    """Fora da área sem taxa combinada não fecha. Dito antes, na revisão, com a saída."""
    delivery = _resolve_delivery_fee(payload)
    if not delivery.blocked:
        return
    raise PosIntentError(
        code="delivery_out_of_area",
        message=delivery_out_of_area_message(delivery.distance_km),
        field="delivery_address",
        focus="delivery_address",
        recovery=DELIVERY_OUT_OF_AREA_RECOVERY,
    )


#: Recusas do commit que se consertam no endereço da entrega.
_COMMIT_ADDRESS_CODES = frozenset({
    "delivery_zone_not_covered", "delivery_zone_unverified", "delivery_address_mismatch",
})
#: Recusas do commit que dizem "o estado mudou": conferir e tentar de novo.
_COMMIT_CONFLICT_CODES = frozenset({
    "revision_changed", "in_progress", "blocking_issues", "stale_checks", "hold_expired",
})


def _commit_refusal(exc) -> PosIntentError:
    """Uma recusa das regras do commit, no dialeto do PDV (``PosIntentError``).

    Cobre TODA regra de ``rules/validation.py`` (e as do Orderman) de uma vez: a
    frase é a da regra; ``field``/``focus`` levam o operador ao lugar que conserta.
    As que o PDV sabe perguntar antes (CPF da nota, endereço, mínimo, preço)
    chegam antes por ``_require_*``; esta é a rede para o resto.
    """
    from shopman.shop.services.delivery_fiscal_identity import REFUSAL_CODES, TAX_ID_FIELD

    code = str(getattr(exc, "code", "") or "commit_refused")
    message = str(getattr(exc, "message", "") or "") or "A venda foi recusada pelas regras da loja."
    context = dict(getattr(exc, "context", None) or {})
    if code == "total_changed" and {"old_total_q", "new_total_q"} <= set(context):
        return _total_changed(old_total_q=int(context["old_total_q"]), new_total_q=int(context["new_total_q"]))
    field, focus, recovery = "", "cart", ""
    if code == "below_delivery_minimum":
        field, recovery = "items", DELIVERY_MINIMUM_RECOVERY
    elif code == "price_missing":
        field = "items"
    elif code in _COMMIT_ADDRESS_CODES:
        field = focus = "delivery_address"
    elif code in REFUSAL_CODES:
        if context.get("field") == TAX_ID_FIELD:
            field, focus = "fiscal_tax_id", "receipt"
        else:
            field = focus = "delivery_address"
    return PosIntentError(
        code=code,
        message=message,
        field=field,
        focus=focus,
        status=409 if code in _COMMIT_CONFLICT_CODES else 422,
        recovery=recovery,
    )


def _payload_payment_method_set(payload: dict) -> set[str]:
    """As formas que a venda usa — pelos tenders, ou pelo método do pedido."""
    tenders = [t for t in (payload.get("payment_tenders") or []) if isinstance(t, dict)]
    if tenders:
        return {_normalize_payment_method(t.get("method")) for t in tenders}
    return {_normalize_payment_method(payload.get("payment_method"))}


def _refuse_pending_charge_on_fired_preorder(payload: dict, *, channel_ref: str) -> None:
    """A gêmea, no fechamento, de ``_refuse_unpaid_preorder_fire``.

    A comanda de encomenda só vai à cozinha antes de paga quando a casa combinou
    receber na retirada ou na entrega. Se, depois do envio, o operador fecha com
    Pix ou link sozinhos (cobrança que só o provedor confirma), a cozinha
    trabalharia para um pagamento pendente, o buraco que a régua do envio fecha.
    Recusa antes do commit; dinheiro, maquininha ou o pagamento na retirada
    seguem valendo.
    """
    from shopman.shop.services.pos_sales_mode import sales_mode

    if sales_mode(payload) != "order":
        return
    methods = _payload_payment_method_set(payload)
    if len(methods) != 1 or not methods & {"pix", "link", "card"}:
        return
    if _payload_payment_collection(payload, _payload_fulfillment_type(payload)) != "terminal":
        return
    session = _payload_open_tab_session(channel_ref=channel_ref, payload=payload)
    if session is None:
        return
    from shopman.shop.services import kds as kds_service

    if not kds_service.fired_line_ids(session.session_key):
        return
    raise PosIntentError(
        code="preorder_fired_unpaid",
        message="Esta encomenda já está na cozinha. Pix e link ficam pendentes até o cliente pagar.",
        field="payment_method",
        focus="payment",
        recovery="Receba agora em dinheiro ou cartão na maquininha, ou marque o pagamento na retirada ou na entrega.",
    )


def _require_confirmed_pix_in_mixed(payload: dict) -> None:
    """Pix numa venda mista só liquida com o gesto "Recebi o Pix" (P1-7).

    Na venda mista o Pix não passa pelo provedor: o cliente paga no QR da casa ou
    na maquininha, e o intent nasce atestado no balcão (``settle_terminal_tenders``).
    Antes bastava a linha existir, e a palavra do operador virava dinheiro
    capturado. Agora a linha tem de trazer ``pix_confirmed``, que a tela só manda
    depois de o operador conferir e tocar em "Recebi o Pix"; quem e quando são
    carimbados no servidor (``build_session_ops``). Pix sozinho (ou dividido só em
    Pix) continua no provedor, que é quem confirma.
    """
    tenders = [t for t in (payload.get("payment_tenders") or []) if isinstance(t, dict)]
    methods = {_normalize_payment_method(t.get("method")) for t in tenders if _int_q(t.get("amount_q")) > 0}
    if "pix" not in methods or len(methods) < 2:
        return
    for idx, tender in enumerate(tenders):
        if _normalize_payment_method(tender.get("method")) != "pix" or _int_q(tender.get("amount_q")) <= 0:
            continue
        if str(tender.get("collection") or "terminal").strip().lower() != "terminal":
            continue
        if tender.get("pix_confirmed") is True:
            continue
        raise PosIntentError(
            code="pix_mixed_unconfirmed",
            message=f"Confira se o Pix de R$ {format_money(_int_q(tender.get('amount_q')))} entrou antes de concluir.",
            field=f"payment_tenders.{idx}.pix_confirmed",
            focus="payment",
            recovery="Veja no app do banco ou na maquininha e toque em Recebi o Pix.",
        )


def _require_customer_if_scheduled(payload: dict) -> None:
    """Pedido combinado, inclusive hoje, e entrega exigem identificação."""
    if not _fulfillment_requires_customer(payload):
        return
    if _payload_identifies_customer(payload):
        return
    raise PosIntentError(
        code="customer_required_for_scheduled",
        message="Pedido agendado precisa de um cliente identificado.",
        field="customer_phone",
        focus="customer",
        recovery="Identifique o cliente para agendar: é o contato se algo mudar até a data.",
    )


def _max_preorder_days() -> int:
    """Até quantos dias à frente a casa aceita encomenda (Admin, default 30)."""
    from shopman.shop.services.preorder_dates import max_preorder_days

    return max_preorder_days()


def _payload_skus(payload: dict) -> list[str]:
    """Os SKUs do carrinho — a pergunta que a prontidão responde."""
    return [
        sku
        for item in (payload.get("items") or [])
        if isinstance(item, dict) and (sku := str(item.get("sku") or "").strip())
    ]


def open_pos_tab(
    *,
    channel_ref: str,
    tab_ref: str,
    actor: str,
    operator_username: str,
) -> Session:
    """Open or load the current order for a POS tab (returns the open session)."""
    return open_pos_tab_reporting(
        channel_ref=channel_ref, tab_ref=tab_ref, actor=actor, operator_username=operator_username,
    ).session


@dataclass(frozen=True)
class PosTabOpening:
    """A comanda aberta e se FOI esta chamada que a abriu (``created``).

    ``created`` é o que deixa o PDV devolver ao quadro a comanda que ele mesmo
    abriu e deixou vazia (#2443). Comanda que já estava em uso (de outra estação,
    ou de antes) não é dele para liberar.
    """

    session: Session
    created: bool


def _new_pos_tab_session_data(*, ref: str, tab_display: str, operator_username: str) -> dict:
    """O dado de uma comanda que nasce agora.

    ``pos_opened_by`` é QUEM ABRIU e não muda mais: ``pos_operator`` é quem
    mexeu por último, e abrir a mesma comanda em outra estação o reescrevia (o
    quadro não sabia de quem era a comanda vazia, beta de 05/11, PDV-19).
    """
    return {
        "origin_channel": "pos",
        "fulfillment_type": "pickup",
        "tab_ref": ref,
        "tab_display": tab_display,
        "pos_operator": operator_username,
        "pos_opened_by": operator_username,
        "last_touched_at": timezone.now().isoformat(),
    }


def open_pos_tab_reporting(
    *,
    channel_ref: str,
    tab_ref: str,
    actor: str,
    operator_username: str,
) -> PosTabOpening:
    """``open_pos_tab`` dizendo se a comanda nasceu nesta chamada."""
    channel, config = _channel_and_config(channel_ref)
    ref = normalize_tab_ref(tab_ref)
    tab_display = _ensure_pos_tab(ref, display=_tab_label_from_input(tab_ref, ref))
    session = _get_open_pos_tab_session(channel_ref=channel.ref, tab_ref=ref)
    created = session is None
    if session is None:
        session = session_service.create_session(
            channel.ref,
            handle_type="pos_tab",
            handle_ref=ref,
            data=_new_pos_tab_session_data(ref=ref, tab_display=tab_display, operator_username=operator_username),
        )
    else:
        session_service.assign_handle(
            session_key=session.session_key,
            channel_ref=channel.ref,
            handle_type="pos_tab",
            handle_ref=ref,
        )
        session_service.modify_session(
            session_key=session.session_key,
            channel_ref=channel.ref,
            ops=[
                {"op": "set_data", "path": "tab_ref", "value": ref},
                {"op": "set_data", "path": "tab_display", "value": tab_display},
                {"op": "set_data", "path": "pos_operator", "value": operator_username},
                {"op": "set_data", "path": "last_touched_at", "value": timezone.now().isoformat()},
            ],
            ctx={"actor": actor},
            channel_config=config.to_dict(),
        )
        session.refresh_from_db()

    logger.info("pos_open_tab tab=%s session=%s operator=%s", ref, session.session_key, operator_username)
    return PosTabOpening(session=session, created=created)


# Quantas vezes a reserva tenta a seguinte quando outra estação levou a livre no
# mesmo instante. Cada volta perde para uma reserva que DEU certo: esgotar isto
# pede uma fila de estações maior que o balcão de uma padaria.
_NEXT_FREE_ATTEMPTS = 20


def _next_free_numeric_tab_ref(channel_ref: str) -> str:
    """A menor comanda numérica cadastrada sem conta aberta; sem nenhuma, a seguinte à maior.

    A mesma regra que o quadro do PDV mostra no botão (``nextFreeNumericTabRef``),
    agora respondida pelo servidor, que é quem vê todas as estações.
    """
    occupied = {
        str((data or {}).get("tab_ref") or handle_ref or "").strip()
        for handle_ref, data in Session.objects.filter(channel_ref=channel_ref, state="open")
        .filter(Q(handle_type="pos_tab") | Q(data__has_key="tab_ref"))
        .values_list("handle_ref", "data")
    }
    numbers = sorted(
        {int(ref) for ref in pos_adapter.active_tab_refs() if is_numeric_tab_ref(ref)}
        | {int(ref) for ref in occupied if is_numeric_tab_ref(ref)}
    )
    for number in numbers:
        ref = str(number).zfill(MAX_NUMERIC_TAB_REF_DIGITS)
        if ref not in occupied:
            return ref
    return str((numbers[-1] + 1) if numbers else 1).zfill(MAX_NUMERIC_TAB_REF_DIGITS)


def reserve_next_free_pos_tab(*, channel_ref: str, operator_username: str, client_request_id: str = "") -> Session:
    """A "Próxima livre" reservada no servidor, de forma atômica (#2443).

    O quadro escolhia a livre no navegador e abria pelo número: duas estações
    que tocavam juntas abriam a MESMA comanda, e a segunda só carregava a conta
    da primeira. Aqui a reserva é a criação da conta, e a trava é a do banco (uma
    conta aberta por comanda, ``ord_uniq_open_session_handle``): quem perde a
    corrida leva a seguinte, nunca a mesma.

    ``client_request_id``: a MESMA chamada repetida (a rede caiu antes da
    resposta e o PDV tentou de novo) devolve a comanda que ela já reservou, em vez
    de pôr mais uma em uso. A chave fica na conta (``pos.reservation_request_id``).
    """
    channel, _config = _channel_and_config(channel_ref)
    request_id = str(client_request_id or "").strip()
    if request_id:
        already = Session.objects.filter(
            channel_ref=channel.ref, state="open", data__pos__reservation_request_id=request_id,
        ).first()
        if already is not None:
            return already
    for _attempt in range(_NEXT_FREE_ATTEMPTS):
        ref = _next_free_numeric_tab_ref(channel.ref)
        tab_display = _ensure_pos_tab(ref)
        try:
            with transaction.atomic():
                data = _new_pos_tab_session_data(
                    ref=ref, tab_display=tab_display, operator_username=operator_username,
                )
                if request_id:
                    data["pos"] = {"reservation_request_id": request_id}
                session = session_service.create_session(
                    channel.ref,
                    handle_type="pos_tab",
                    handle_ref=ref,
                    data=data,
                )
        except IntegrityError:
            # silêncio-deliberado: outra estação reservou esta no mesmo instante;
            # a próxima volta lê o quadro de novo e leva a seguinte.
            continue
        logger.info("pos_reserve_next_free_tab tab=%s session=%s operator=%s", ref, session.session_key, operator_username)
        return session
    raise PosIntentError(
        code="next_free_tab_contended",
        message="Outras estações abriram comandas ao mesmo tempo. Toque de novo em Próxima livre.",
        status=409,
    )


def save_pos_tab(
    *,
    channel_ref: str,
    payload: dict,
    actor: str,
    operator_username: str,
) -> PosTabResult:
    """Save the current POS cart on its tab and return to the tab grid."""
    payload = _inherit_sales_mode(channel_ref, payload)
    payload = parse_pos_sale_intent(payload, for_commit=False).payload
    channel, config = _channel_and_config(channel_ref)
    _stamp_pricing_channel(payload, channel)
    session = _payload_open_tab_session(channel_ref=channel.ref, payload=payload)
    from shopman.shop.services import pos_edit_session

    # Na comanda da edição, a peça pesada que já estava no pedido fica com o peso
    # e o preço vendidos (não se reconverte pela etiqueta de hoje).
    pinned = pos_edit_session.pin_session_lines(session, payload) if pos_edit_session.is_edit_session(session) else set()
    weighed_sale.apply_to_payload(payload, channel=channel, skip_line_ids=pinned)
    if session is None:
        raise OperatorRefusal("Abra um POS tab antes de deixar em espera.")

    if payload.get("sales_mode") == "order" and payload.get("items"):
        _validate_schedule(payload)
    before_items = session.items
    if pos_edit_session.is_edit_session(session):
        return _save_edit_session(session, payload, channel=channel, config=config, actor=actor,
            operator_username=operator_username)
    tab_ref = _session_tab_ref(session)
    tab_display = _ensure_pos_tab(tab_ref, display=_session_tab_display(session))
    fulfillment_type = _payload_fulfillment_type(payload)
    if payload.get("sales_mode") == "order" and not payload.get("items") and not payload.get("fulfillment_type"):
        fulfillment_type = ""
    _stamp_discounts_left_to_the_save(payload)
    ops = _replace_session_ops(session, payload, operator_username)
    ops.extend([
        {"op": "set_data", "path": "origin_channel", "value": "pos"},
        {"op": "set_data", "path": "fulfillment_type", "value": fulfillment_type},
        {"op": "set_data", "path": "tab_ref", "value": tab_ref},
        {"op": "set_data", "path": "tab_display", "value": tab_display},
        {"op": "set_data", "path": "pos_operator", "value": operator_username},
        {"op": "set_data", "path": "last_touched_at", "value": timezone.now().isoformat()},
    ])
    client_request_id = _payload_client_request_id(payload)
    if client_request_id:
        ops.extend([
            {"op": "set_data", "path": "client_request_id", "value": client_request_id},
            {"op": "set_data", "path": "pos.client_request_id", "value": client_request_id},
        ])

    with transaction.atomic():
        session_service.modify_session(
            session_key=session.session_key,
            channel_ref=channel.ref,
            ops=ops,
            ctx={"actor": actor},
            channel_config=config.to_dict(),
        )
        # Audit the net change vs the previously-saved snapshot (catches
        # "saved with N items, later saved with fewer"). Emitted atomically.
        _audit_line_diff(session, before=before_items, after=payload.get("items", []), actor=operator_username)
    logger.info("pos_save_tab tab=%s session=%s operator=%s", tab_ref, session.session_key, operator_username)
    return PosTabResult(tab_ref=tab_ref, tab_display=tab_display, session_key=session.session_key)


def _save_edit_session(session, payload, *, channel, config, actor: str, operator_username: str) -> PosTabResult:
    """Autosave da comanda virtual da edição (``pos_edit_session``).

    Mesmas operações da comanda, sem o que faz dela uma comanda do quadro:
    nada de ``tab_ref`` nem ``POSTab``. A marca ``pos_edit`` é regravada porque
    a troca de operações da comanda não a conhece.
    """
    from shopman.shop.services import pos_edit_session

    _stamp_discounts_left_to_the_save(payload)
    ops = _replace_session_ops(session, payload, operator_username)
    ops.extend([
        {"op": "set_data", "path": "origin_channel", "value": "pos"},
        {"op": "set_data", "path": "fulfillment_type", "value": _payload_fulfillment_type(payload)},
        {"op": "set_data", "path": "pos_operator", "value": operator_username},
        {"op": "set_data", "path": "last_touched_at", "value": timezone.now().isoformat()},
        {"op": "set_data", "path": pos_edit_session.DATA_KEY, "value": pos_edit_session.edit_info(session)},
    ])
    session_service.modify_session(
        session_key=session.session_key,
        channel_ref=channel.ref,
        ops=ops,
        ctx={"actor": actor},
        channel_config=config.to_dict(),
    )
    ref = str(session.handle_ref or "")
    return PosTabResult(tab_ref=ref, tab_display=f"Encomenda {ref}", session_key=session.session_key)


def clear_pos_tab(*, channel_ref: str, session_key: str, operator_username: str) -> bool:
    """Abandon the open POS tab session, making the tab empty again."""
    session = _get_open_pos_tab_session_by_key(channel_ref=channel_ref, session_key=session_key)
    if session is None:
        return False
    discarded = [
        {"sku": i.get("sku"), "name": i.get("name"), "qty": _audit_qty(i)}
        for i in session.items if not _is_delivery_fee_item(i)
    ]
    fired = bool((session.data or {}).get("fired_lines"))
    with transaction.atomic():
        # Audit BEFORE abandoning: record what was on the tab when discarded.
        # A tab that was fired to the kitchen and then cleared without a sale is
        # the canonical anti-fraud red flag.
        session.emit_event("tab_cleared", actor=operator_username, payload={
            # `line_count` conta LINHAS, e por isso não se chama `item_count`:
            # no PDV "item" é unidade (três croissants numa linha são três
            # itens), e o `item_count` da POSTabProjection já conta assim.
            # Mesmo nome para duas grandezas era a armadilha que a varredura de
            # copy de 18/09 encontrou um andar acima, na tela.
            "items": discarded, "line_count": len(discarded), "was_fired": fired,
        })
        cleared = session_service.abandon_session(session_key=session.session_key, channel_ref=channel_ref)
        if cleared and fired:
            # A cozinha não pode continuar produzindo uma comanda descartada.
            from shopman.shop.services import kds as kds_service

            cancelled = kds_service.cancel_tickets_for_session(session.session_key)
            if cancelled:
                logger.info(
                    "pos_clear_tab: %d ticket(s) de cozinha cancelados session=%s",
                    cancelled, session.session_key,
                )
    if cleared:
        logger.info("pos_clear_tab tab=%s session=%s operator=%s", _session_tab_ref(session), session.session_key, operator_username)
    return cleared


def rename_pos_tab(
    *,
    channel_ref: str,
    session_key: str,
    new_tab_ref: str,
    actor: str,
    operator_username: str,
) -> Session:
    """Rename an open comanda's handle (e.g. ``Mesa 5`` → ``João``).

    Respects the open-session handle uniqueness constraint
    (``ord_uniq_open_session_handle``): a ref already held by another open
    comanda is rejected before the write. Updates both the session handle and
    the ``tab_ref``/``tab_display`` markers the surface reads — written directly
    (no re-pricing of the open comanda).
    """
    channel, _config = _channel_and_config(channel_ref)
    session = _get_open_pos_tab_session_by_key(channel_ref=channel.ref, session_key=session_key)
    if session is None:
        raise PosIntentError(
            code="tab_not_found",
            message="Comanda não encontrada.",
            field="session_key",
            focus="cart",
        )

    try:
        ref = normalize_tab_ref(new_tab_ref)
    except ValueError as exc:
        raise PosIntentError(
            code="invalid_tab_ref",
            message=str(exc) or "Referência de comanda inválida.",
            field="new_tab_ref",
            focus="cart",
        ) from exc

    if ref == _session_tab_ref(session):
        return session

    existing = _get_open_pos_tab_session(channel_ref=channel.ref, tab_ref=ref)
    if existing is not None and existing.session_key != session.session_key:
        raise PosIntentError(
            code="tab_in_use",
            message="Já existe uma comanda aberta com essa referência.",
            field="new_tab_ref",
            focus="cart",
        )

    old_ref = _session_tab_ref(session)
    tab_display = _ensure_pos_tab(ref, display=_tab_label_from_input(new_tab_ref, ref))
    session_service.assign_handle(
        session_key=session.session_key,
        channel_ref=channel.ref,
        handle_type="pos_tab",
        handle_ref=ref,
    )
    session.refresh_from_db()
    data = dict(session.data or {})
    # O NÚMERO da comanda sobrevive ao nome: "Mesa 6" é como a mesa chama, e
    # "#1007" segue sendo a referência que o balcão e o cupom conhecem. Guardado
    # só no primeiro renomear (o segundo renomear não troca o número).
    data.setdefault("tab_number", display_tab_ref(old_ref) if old_ref else "")
    data.update({"tab_ref": ref, "tab_display": tab_display})
    session.data = data
    session.save(update_fields=["data"])

    session.emit_event("tab_renamed", actor=operator_username, payload={"from_ref": old_ref, "to_ref": ref})

    logger.info(
        "pos_rename_tab session=%s new_ref=%s operator=%s",
        session.session_key, ref, operator_username,
    )
    return session


def set_pos_tab_seating(
    *,
    channel_ref: str,
    session_key: str,
    seating_spot_ref: str,
    operator_username: str,
    spot_label: str = "",
) -> Session:
    """Vincula (ou desvincula) a comanda a uma mesa do Salão. OPCIONAL.

    Decisão do dono (04/10/2026): ao dar nome à comanda, as mesas do Salão
    aparecem para escolher com um toque; o balcão segue sem mesa, e quem não
    escolhe vende como hoje (zero passo a mais por venda). Com o vínculo, o
    Salão mostra a mesa ocupada e o B.I. pode medir a lotação real por mesa
    (``Order.data["seating_spot_ref"]``, escrito no commit).

    Mora em ``Session.data["seating_spot_ref"]`` (sem campo novo). Uma mesa tem
    no máximo uma comanda aberta: a segunda é recusada com o nome da primeira.
    ``seating_spot_ref=""`` desfaz o vínculo. Que a mesa exista no salão de hoje
    é conferido por quem chama (``backstage/services/pos_seating.py``): o shop
    não lê o cadastro do backstage.
    """
    channel, _config = _channel_and_config(channel_ref)
    session = _get_open_pos_tab_session_by_key(channel_ref=channel.ref, session_key=session_key)
    if session is None:
        raise PosIntentError(code="tab_not_found", message="Comanda não encontrada.", field="session_key", focus="cart")

    spot_ref = str(seating_spot_ref or "").strip()
    data = dict(session.data or {})
    if spot_ref:
        holder = (
            Session.objects.filter(channel_ref=channel.ref, state="open", data__seating_spot_ref=spot_ref)
            .exclude(session_key=session.session_key)
            .first()
        )
        if holder is not None:
            holder_display = str((holder.data or {}).get("tab_display") or holder.handle_ref or "")
            raise PosIntentError(
                code="seating_spot_in_use",
                message=f"{spot_label or 'Esta mesa'} já está com a comanda {holder_display}.",
                field="seating_spot_ref",
                focus="cart",
            )
        data["seating_spot_ref"] = spot_ref
    else:
        data.pop("seating_spot_ref", None)
    session.data = data
    session.save(update_fields=["data"])
    session.emit_event("tab_seated", actor=operator_username, payload={"seating_spot_ref": spot_ref})
    logger.info("pos_tab_seating session=%s spot=%s operator=%s", session.session_key, spot_ref or "-", operator_username)
    return session


def _refuse_edit_session_move(session: Session, *, field: str) -> None:
    """A comanda virtual da edição de encomenda não é origem nem destino de
    transferência: o item dela é de uma encomenda já vendida, e só muda pelo
    "Salvar alterações" (``order_edit``)."""
    from shopman.shop.services import pos_edit_session

    if pos_edit_session.is_edit_session(session):
        raise PosIntentError(
            code="edit_session_no_move",
            message="Itens de uma encomenda em edição não se transferem. Termine a edição primeiro.",
            field=field,
            focus="cart",
            status=409,
        )


#: O combinado de uma encomenda, em ``Session.data``: quem compra, para quando, como recebe
#: e o que pediu por escrito. A exceção da taxa de entrega não está aqui: ela foi combinada
#: e assinada para aquele pedido.
_ORDER_AGREEMENT_KEYS = (
    "customer", "customer_ref", "delivery_date", "delivery_time_slot",
    "fulfillment_type", "delivery_address", "delivery_address_structured", "order_notes",
)


def _order_agreement(source: Session) -> dict:
    """O que a comanda nova herda ao dividir uma encomenda. Vazio no balcão, que não combina nada."""
    from shopman.shop.services.pos_sales_mode import sales_mode

    data = source.data or {}
    if sales_mode(data) != "order":
        return {}
    return {
        **{key: copy.deepcopy(data[key]) for key in _ORDER_AGREEMENT_KEYS if data.get(key)},
        "pos": {"sales_mode": "order"},
    }


def _sale_items(session: Session) -> list[dict]:
    return [item for item in session.items or [] if not _is_delivery_fee_item(item)]


@transaction.atomic
def move_pos_tab_lines(
    *,
    channel_ref: str,
    from_session_key: str,
    line_ids: list[str],
    to_session_key: str = "",
    to_tab_ref: str = "",
    close_source_when_empty: bool = False,
    seating_spot_ref: str = "",
    seating_spot_label: str = "",
    actor: str,
    operator_username: str,
) -> PosMoveResult:
    """Move lines between POS comandas (transfer / split / merge), freezing price.

    - transfer: ``to_session_key`` points at an existing open comanda.
    - split: ``to_tab_ref`` names a new comanda; it is created, then the lines
      move into it (suggested child handle is editable on the surface). An order
      ("encomenda") splits into another order with the same agreement.
    - merge: pass every ``line_id`` plus ``close_source_when_empty`` so the
      emptied source comanda is released.

    Prices carry over verbatim via the kernel ``move_lines`` op.

    Tudo ou nada: as recusas vêm antes de criar a comanda nova, e o gesto inteiro é uma
    transação. Recusado ou falhado, não sobra sessão, comanda no quadro nem número ocupado.
    """
    channel, _config = _channel_and_config(channel_ref)
    line_ids = list(dict.fromkeys(str(line_id) for line_id in (line_ids or []) if str(line_id).strip()))
    if not line_ids:
        raise PosIntentError(
            code="no_line_ids",
            message="Selecione ao menos um item para mover.",
            field="line_ids",
            focus="cart",
        )

    source = _get_open_pos_tab_session_by_key(channel_ref=channel.ref, session_key=from_session_key)
    if source is None:
        raise PosIntentError(
            code="tab_not_found",
            message="Comanda de origem não encontrada.",
            field="from_session_key",
            focus="cart",
        )
    _refuse_edit_session_move(source, field="from_session_key")

    # A tela mostra a linha partida pelo rateio como uma só (#3327): mover a
    # origem leva a parte junto, senão o centavo do desconto fica na comanda
    # antiga e a compra se divide em duas.
    from shopman.shop.discount_spread import SPLIT_OF

    siblings = [
        str(item.get("line_id") or "")
        for item in (source.items or [])
        if (item.get("meta") or {}).get(SPLIT_OF) in line_ids
    ]
    line_ids = list(dict.fromkeys([*line_ids, *(line_id for line_id in siblings if line_id)]))

    target_created = False
    if to_session_key:
        target = _get_open_pos_tab_session_by_key(channel_ref=channel.ref, session_key=to_session_key)
        if target is None:
            raise PosIntentError(
                code="tab_not_found",
                message="Comanda de destino não encontrada.",
                field="to_session_key",
                focus="cart",
            )
        _refuse_edit_session_move(target, field="to_session_key")
    elif to_tab_ref:
        try:
            ref = normalize_tab_ref(to_tab_ref)
        except ValueError as exc:
            # A recusa diz o formato que funciona, com o número desta comanda.
            source_display = display_tab_ref((source.data or {}).get("tab_ref") or source.handle_ref or "")
            example = f"{source_display}-2" if source_display else "1007-2"
            raise PosIntentError(
                code="invalid_tab_ref",
                message=f"{exc} Use um hífen, por exemplo {example}.",
                field="to_tab_ref",
                focus="cart",
            ) from exc
        if not ref:
            raise PosIntentError(
                code="invalid_tab_ref",
                message="Referência de comanda inválida.",
                field="to_tab_ref",
                focus="cart",
            )
        if _get_open_pos_tab_session(channel_ref=channel.ref, tab_ref=ref) is not None:
            raise PosIntentError(
                code="tab_in_use",
                message="Já existe uma comanda aberta com essa referência.",
                field="to_tab_ref",
                focus="cart",
            )
        spot_ref = str(seating_spot_ref or "").strip()
        if spot_ref:
            # A mesa livre escolhida no Transferir (dono, M=1): uma mesa tem no máximo uma
            # comanda aberta, a mesma régua do ``set_pos_tab_seating``.
            holder = Session.objects.filter(channel_ref=channel.ref, state="open", data__seating_spot_ref=spot_ref).first()
            if holder is not None:
                holder_display = str((holder.data or {}).get("tab_display") or holder.handle_ref or "")
                raise PosIntentError(
                    code="seating_spot_in_use",
                    message=f"{seating_spot_label or 'Esta mesa'} já está com a comanda {holder_display}.",
                    field="seating_spot_ref",
                    focus="cart",
                )
        source_data = source.data or {}
        target_created = True
        # Ainda só na memória: as recusas abaixo leem o que a comanda nova vai ser.
        target = Session(
            channel_ref=channel.ref,
            data={
                "origin_channel": "pos",
                "fulfillment_type": "pickup",
                **_order_agreement(source),
                "tab_ref": ref,
                "pos_operator": operator_username,
                "last_touched_at": timezone.now().isoformat(),
                # O RASTRO (dono, T1=1, 13/10/2026): a comanda nova guarda de onde veio.
                # Segue ao pedido pelo CommitService; o PDV mostra o selo
                # "Transf. da #13" e o Gestor uma linha no detalhe.
                "transferred_from": {
                    "tab_ref": str(source_data.get("tab_ref") or source.handle_ref or ""),
                    "tab_display": str(source_data.get("tab_display") or "") or display_tab_ref(
                        str(source_data.get("tab_ref") or source.handle_ref or "")
                    ),
                    "session_key": source.session_key,
                    "at": timezone.now().isoformat(),
                    "by": operator_username,
                },
                **({"seating_spot_ref": spot_ref} if spot_ref else {}),
            },
        )
    else:
        raise PosIntentError(
            code="missing_target",
            message="Informe a comanda de destino.",
            field="to_session_key",
            focus="cart",
        )

    if target.session_key == source.session_key:
        raise PosIntentError(
            code="same_tab",
            message="Origem e destino não podem ser a mesma comanda.",
            field="to_session_key",
            focus="cart",
        )

    if close_source_when_empty and {str(item.get("line_id") or "") for item in _sale_items(source)} <= set(line_ids):
        _refuse_notes_that_do_not_fit(source, target)

    from shopman.shop.services.pos_sales_mode import sales_mode, session_sales_payload, validate_sales_mode

    if sales_mode(source.data or {}) != sales_mode(target.data or {}):
        raise PosIntentError(
            "sales_mode_transfer_mismatch", "Mova itens apenas entre atendimentos do mesmo modo.",
            field="to_session_key", focus="cart",
        )
    validate_sales_mode(session_sales_payload(target), require_ready=True)

    if target_created:
        ref = target.data["tab_ref"]
        tab_display = _ensure_pos_tab(ref, display=_tab_label_from_input(to_tab_ref, ref))
        target = session_service.create_session(
            channel.ref, handle_type="pos_tab", handle_ref=ref, data={**target.data, "tab_display": tab_display},
        )
        if spot_ref:
            target.emit_event("tab_seated", actor=operator_username, payload={"seating_spot_ref": spot_ref})

    try:
        session_service.move_session_lines(
            from_session_key=source.session_key,
            to_session_key=target.session_key,
            channel_ref=channel.ref,
            line_ids=line_ids,
        )
        _carry_kitchen_state(
            source_session_key=source.session_key,
            target_session_key=target.session_key,
            line_ids=line_ids,
        )
    except Exception as exc:  # noqa: BLE001 - surface kernel errors as a recoverable POS error
        # A frase do Core ou do Python ("line_id não encontrado na origem: ...") é de
        # máquina: vai ao log com o detalhe, e a tela lê a frase da casa. A comanda que
        # mudou em outro dispositivo já foi recusada antes, pela revisão (``tab_command``).
        logger.warning(
            "pos_move_tab_lines_failed from=%s to=%s code=%s",
            source.session_key, target.session_key, getattr(exc, "code", "") or type(exc).__name__,
            exc_info=True,
        )
        raise PosIntentError(
            code="move_failed",
            message="Falha ao mover itens entre comandas.",
            field="line_ids",
            focus="cart",
            recovery="Os itens seguem na comanda de origem. Atualize as comandas e tente de novo.",
        ) from exc

    source.refresh_from_db()
    target.refresh_from_db()

    # O LOG DE EVENTOS DO PDV (dono, T1=1): quem, quando e quais itens, nas DUAS comandas.
    moved_items = [
        {"sku": item.get("sku"), "name": item.get("name"), "qty": _audit_qty(item)}
        for item in (target.items or [])[-len(line_ids):]
    ]
    source_ref = _session_tab_ref(source)
    target_ref = _session_tab_ref(target)
    event_payload = {
        "from_tab_ref": source_ref,
        "to_tab_ref": target_ref,
        "new_tab": target_created,
        "items": moved_items,
    }
    source.emit_event("lines_transferred_out", actor=operator_username, payload=event_payload)
    target.emit_event("lines_transferred_in", actor=operator_username, payload=event_payload)

    # A linha da taxa de entrega não é item: sozinha, ela não segura a comanda aberta.
    emptied = close_source_when_empty and not _sale_items(source)
    if emptied:
        # A comanda que fica vazia é liberada (Juntar, ou Transferir/Dividir de tudo; dono,
        # T2=1, 13/10/2026) e leva o cliente ao destino que não tem nenhum: a comanda que
        # some não pode levar embora quem estava nela. Nunca sobrescreve o cliente que o
        # destino já tem. A observação do pedido ("alergia a castanha") vai junto.
        _carry_customer_on_merge(source=source, target=target)
        _carry_order_notes_on_merge(source=source, target=target)

    source_closed = False
    if emptied:
        source_closed = session_service.abandon_session(
            session_key=source.session_key,
            channel_ref=channel.ref,
        )

    logger.info(
        "pos_move_tab_lines from=%s to=%s count=%s split=%s closed=%s operator=%s",
        source.session_key,
        target.session_key,
        len(line_ids),
        target_created,
        source_closed,
        operator_username,
    )
    return PosMoveResult(
        target=target,
        source=None if source_closed else source,
        source_closed=bool(source_closed),
    )


def _session_has_customer(data: dict) -> bool:
    customer = data.get("customer") or {}
    return bool(
        str(data.get("customer_ref") or "").strip()
        or any(str(customer.get(key) or "").strip() for key in ("ref", "name", "phone"))
    )


def _carry_customer_on_merge(*, source: Session, target: Session) -> None:
    """Juntar comandas: o cliente da origem passa ao destino SEM cliente (``customer`` e
    ``customer_ref`` de ``Session.data``, as chaves que o checkout já lê). Destino com
    cliente fica como está."""
    source_data = source.data or {}
    if not _session_has_customer(source_data):
        return
    with transaction.atomic():
        locked = Session.objects.select_for_update().get(pk=target.pk)
        data = dict(locked.data or {})
        if _session_has_customer(data):
            return
        if source_data.get("customer"):
            data["customer"] = dict(source_data["customer"])
        if source_data.get("customer_ref"):
            data["customer_ref"] = source_data["customer_ref"]
        locked.data = data
        locked.save(update_fields=["data"])
    target.refresh_from_db()


def _joined_order_notes(source: Session, target: Session) -> str:
    """As observações das duas comandas numa só, linha a linha, sem repetir."""
    lines = [
        line.strip()
        for session in (target, source)
        for line in str((session.data or {}).get("order_notes") or "").splitlines()
    ]
    return "\n".join(dict.fromkeys(line for line in lines if line))


def _refuse_notes_that_do_not_fit(source: Session, target: Session) -> None:
    """Juntar comandas cujas observações somadas não cabem: recusa antes de mover.

    Gravar o excesso prenderia a comanda que fica (nem salva nem fecha), e cortar
    jogaria fora a parte que pode ser a alergia.
    """
    from shopman.shop.services.pos_intent import ORDER_NOTES_LIMIT

    if len(_joined_order_notes(source, target)) > ORDER_NOTES_LIMIT:
        raise PosIntentError(
            code="order_notes_too_long",
            message=f"As observações das duas comandas somam mais de {ORDER_NOTES_LIMIT} caracteres.",
            field="order_notes",
            focus="cart",
            recovery="Encurte a observação de uma delas e junte de novo.",
        )


def _carry_order_notes_on_merge(*, source: Session, target: Session) -> None:
    """Juntar comandas: a observação do pedido da origem se soma à do destino."""
    if not str((source.data or {}).get("order_notes") or "").strip():
        return
    with transaction.atomic():
        locked = Session.objects.select_for_update().get(pk=target.pk)
        locked.data = {**(locked.data or {}), "order_notes": _joined_order_notes(source, locked)}
        locked.save(update_fields=["data"])
    target.refresh_from_db()


def _carry_kitchen_state(*, source_session_key: str, target_session_key: str, line_ids: list[str]) -> None:
    """A linha movida leva o estado da cozinha para a comanda de destino.

    O kernel move a linha com ``line_id`` novo (a identidade é por sessão), e o
    livro da cozinha é por comanda + ``line_id``. Sem isto, a linha já enviada
    chegava "a enviar" no destino (o próximo Enviar a mandava de novo, e a cozinha
    fazia duas vezes) e o ticket da origem ficava apontando para uma linha que
    não existe mais. Aqui o ticket segue o prato (``carry_lines_to_session``),
    a herança da venda sem conexão (``kds_inherited_lines``) passa junto, e o
    espelho ``fired_lines``/``fired_qty`` das duas comandas é refeito.

    Roda dentro da transação do ``move_session_lines``, depois dele: as duas
    sessões já estão travadas pelo kernel (ordem ``source -> ticket``). O kernel
    acrescenta as linhas movidas ao FIM do destino, na ordem de ``line_ids``
    (deduplicados pelo chamador); o par velho → novo sai dali.
    """
    from shopman.shop.adapters import kds as kds_adapter

    source = Session.objects.select_for_update().get(session_key=source_session_key)
    target = Session.objects.select_for_update().get(session_key=target_session_key)
    appended = list(target.items or [])[-len(line_ids):] if line_ids else []
    source_data = dict(source.data or {})
    if len(appended) != len(line_ids):
        raise ValueError("Linhas movidas não conferem com o destino.")
    line_map = {old: str(item["line_id"]) for old, item in zip(line_ids, appended, strict=True)}

    fired_before = kds_adapter.fired_line_ids_for_session(source_session_key)
    if not any(old in fired_before for old in line_map):
        return
    kds_adapter.carry_lines_to_session(
        from_session_key=source_session_key, to_session_key=target_session_key, line_map=line_map,
    )

    inherited_key = kds_adapter.KDS_INHERITED_KEY
    source_inherited = [str(x) for x in (source_data.get(inherited_key) or [])]
    carried_inherited = [line_map[old] for old in source_inherited if old in line_map]
    source_fired_qty = dict(source_data.get("fired_qty") or {})
    target_data = dict(target.data or {})
    target_fired_qty = dict(target_data.get("fired_qty") or {})
    for old, new in line_map.items():
        if old in source_fired_qty:
            target_fired_qty[new] = source_fired_qty.pop(old)

    if inherited_key in source_data or carried_inherited:
        source_data[inherited_key] = [x for x in source_inherited if x not in line_map]
    if carried_inherited:
        target_data[inherited_key] = [
            *[str(x) for x in (target_data.get(inherited_key) or [])], *carried_inherited,
        ]
    # A ordem importa: a herança do destino precisa estar gravada antes de o
    # livro do destino ser relido, porque ele soma tickets + herdadas.
    target_data["fired_qty"] = target_fired_qty
    target.data = target_data
    target.save(update_fields=["data"])
    source_data["fired_qty"] = source_fired_qty
    source.data = source_data
    source.save(update_fields=["data"])

    for session in (source, target):
        session.data = {
            **session.data,
            "fired_lines": sorted(kds_adapter.fired_line_ids_for_session(session.session_key)),
        }
        session.save(update_fields=["data"])
    logger.info(
        "pos_move_tab_lines_kitchen from=%s to=%s carried=%s",
        source_session_key, target_session_key,
        sorted(new for old, new in line_map.items() if old in fired_before),
    )


def _session_to_fire_lines(session: Session) -> list[dict]:
    """Normalize an open comanda's items to source-agnostic KDS fire lines.

    A linha partida pelo rateio (#3327) vai à cozinha UMA vez, com a quantidade
    da compra e a ``line_id`` da origem: o ledger do KDS é por linha, e disparar
    a parte como linha nova mandava um Croissant a mais.
    """
    from shopman.shop.discount_spread import merged_for_display

    lines = []
    for item in merged_for_display(session.items or []):
        meta = item.get("meta") or {}
        lines.append({
            "line_id": item.get("line_id", ""),
            "sku": item.get("sku", ""),
            "name": item.get("name") or item.get("sku", ""),
            "qty": weighed_sale.qty_number(item.get("qty", 1)),
            "notes": meta.get("notes", ""),
            "meta": meta,
        })
    return lines


def _session_is_preorder(session: Session) -> bool:
    from shopman.shop.services.pos_sales_mode import sales_mode, session_sales_payload

    return sales_mode(session_sales_payload(session)) == "order"


def _session_collects_at_handoff(session: Session) -> bool:
    payment = (session.data or {}).get("payment") or {}
    return str(payment.get("collection") or "").strip().lower() == "on_delivery"


def _refuse_unpaid_preorder_fire(session: Session) -> None:
    """Encomenda cobra antes (política da casa, 28/08/2026): sem pagamento, sem cozinha.

    A comanda de encomenda é anotada ANTES de cobrar, então ela nunca está paga
    quando o operador toca em Enviar. Cobrada no balcão (Pix, link, cartão ou
    dinheiro), o pedido vai à cozinha sozinho quando o dinheiro entra
    (``lifecycle._on_accepted``/``_on_paid``). Mandar antes deixava os tickets na
    cozinha com o Pix ou o link ainda por pagar, porque o lifecycle só segura o
    KDS do PEDIDO, e o atalho da comanda corre antes de o pedido existir.

    A exceção é a da casa: receber NA retirada ou NA entrega (dinheiro ou
    maquininha, ``payment.collection == "on_delivery"``). Ali o pagamento depois
    do trabalho é o combinado, como na régua de saída (``payment_gate``).
    """
    if not _session_is_preorder(session) or _session_collects_at_handoff(session):
        return
    raise PosIntentError(
        code="preorder_unpaid",
        message="Esta encomenda ainda não foi paga. Ela vai à cozinha sozinha quando o pagamento entrar.",
        field="payment",
        focus="payment",
        recovery="Para receber na retirada ou na entrega, marque isso no Pagamento e envie de novo.",
    )


def fire_pos_tab(
    *,
    channel_ref: str,
    session_key: str,
    line_ids: list[str] | None = None,
    client_request_id: str = "",
    actor: str,
    operator_username: str,
) -> PosFireResult:
    """Send an open comanda's not-yet-fired courses to the kitchen (KDS).

    Progressive (course-by-course): only the still-unfired lines are dispatched.
    ``line_ids`` (optional) limits the fire to specific lines; omitted means
    "fire the whole tab" (every still-unfired line). Idempotent — the kitchen
    ticket ledger keyed by ``session_key`` is authoritative, so re-sending a
    course is a no-op and a cancelled course may re-fire (reprint).

    Payment is never stored on the comanda: an open tab is unpaid by nature, so
    "fired + unpaid" is derived downstream (``session_key → Order → payman``) as
    a free anti-fraud signal.
    """
    from shopman.shop.services import kds as kds_service

    channel, _config = _channel_and_config(channel_ref)
    session = _get_open_pos_tab_session_by_key(channel_ref=channel.ref, session_key=session_key)
    if session is None:
        raise PosIntentError(
            code="tab_not_found",
            message="Comanda não encontrada.",
            field="session_key",
            focus="cart",
        )

    from shopman.shop.services import pos_edit_session
    from shopman.shop.services.pos_sales_mode import session_sales_payload, validate_sales_mode

    if pos_edit_session.is_edit_session(session):
        raise PosIntentError(
            code="edit_session_no_fire", message=pos_edit_session.REFUSAL_MESSAGE, field="session_key", focus="cart",
        )
    validate_sales_mode(session_sales_payload(session), require_ready=True)

    # Uma comanda de encomenda pode ser montada (e até paga) antes do dia
    # combinado, mas o gesto ``Enviar`` significa trabalho físico AGORA. O
    # lifecycle do Order já posterga o KDS de encomendas futuras; o disparo
    # progressivo da comanda é um atalho anterior ao commit e, sem esta mesma
    # fronteira temporal, furava o lifecycle: criava KDSTicket, emitia SSE e
    # fazia a cozinha apitar no dia em que o pedido foi anotado.
    #
    # A comparação é estrita. No próprio dia o botão volta a funcionar sem
    # migração nem limpeza de estado — basta repetir o comando, e o ledger do
    # KDS continua sendo a trava de idempotência.
    raw_delivery_date = str((session.data or {}).get("delivery_date") or "").strip()
    if raw_delivery_date:
        from datetime import date as _date

        try:
            delivery_day = _date.fromisoformat(raw_delivery_date)
        except ValueError:
            delivery_day = None
        today = timezone.localdate()
        if delivery_day is not None and delivery_day > today:
            raise PosIntentError(
                code="preorder_not_due",
                message=(
                    f"Esta encomenda está marcada para {delivery_day.strftime('%d/%m/%Y')}. "
                    "Envie à cozinha somente no dia combinado."
                ),
                field="delivery_date",
                focus="schedule",
                recovery="A comanda fica salva e poderá ser enviada nessa data.",
                context={
                    "delivery_date": delivery_day.isoformat(),
                    "today": today.isoformat(),
                },
            )
    _refuse_unpaid_preorder_fire(session)

    requested = {str(lid).strip() for lid in (line_ids or []) if str(lid).strip()}
    lines = _session_to_fire_lines(session)
    if requested:
        lines = [ln for ln in lines if ln["line_id"] in requested]
    if not lines:
        raise PosIntentError(
            code="no_lines",
            message="Não há itens para enviar à cozinha.",
            field="line_ids",
            focus="cart",
        )

    # Dispara a LINHA, inteira, e só a que ainda não foi. Quem responde "já foi?"
    # é o ledger do KDS, que é por `line_id` — a mesma identidade que a comanda
    # carrega desde o payload. Pedir "mais um chá" depois do primeiro sair não
    # engorda a linha que já está na cozinha: nasce uma linha nova, com id novo,
    # e é ela que o fire encontra aqui por fazer.
    ledger = kds_service.fired_line_ids(session.session_key)
    to_fire = [line for line in lines if line["line_id"] and line["line_id"] not in ledger]

    tickets = kds_service.fire_lines(
        session_key=session.session_key, lines=to_fire, sent_by=operator_username,
    )

    # Mirror the fired-line ledger onto the comanda for the cart UI. The kitchen
    # tickets stay authoritative; this marker is a cheap read for the projection
    # and is written directly (no re-pricing of the open comanda).
    fired = sorted(kds_service.fired_line_ids(session.session_key))
    # QUANTO da linha foi. Serve a UMA pergunta: a linha enviada ENCOLHEU depois?
    # (o operador reduziu a quantidade de algo que a cozinha já está fazendo).
    # Só conta o que o ledger confirmou — uma linha sem estação de destino não
    # chega à cozinha, e marcá-la aqui acenderia o selo de sobra sem sobra.
    fired_qty = {
        str(k): weighed_sale.qty_number(v) for k, v in ((session.data or {}).get("fired_qty") or {}).items()
    }
    fired_set = set(fired)
    for line in to_fire:
        if line["line_id"] in fired_set:
            fired_qty[line["line_id"]] = weighed_sale.qty_number(line["qty"])
    session.data = {**(session.data or {}), "fired_lines": fired, "fired_qty": fired_qty}
    session.save(update_fields=["data"])

    session.emit_event("fired", actor=operator_username, payload={
        "lines": [{"sku": ln["sku"], "name": ln["name"], "qty": ln["qty"]} for ln in to_fire],
        "count": len(tickets),
    })

    logger.info(
        "pos_fire_tab tab=%s session=%s fired_now=%d total_fired=%d operator=%s req=%s",
        _session_tab_ref(session), session.session_key, len(tickets), len(fired),
        operator_username, client_request_id or "-",
    )
    return PosFireResult(session=session, fired_count=len(tickets), fired_lines=tuple(fired))


def cancel_fired_pos_tab_lines(
    *,
    channel_ref: str,
    session_key: str,
    line_ids: list[str],
    actor: str,
    operator_username: str,
    quantities: dict | None = None,
) -> PosUnfireResult:
    """Cancel the kitchen fire for specific comanda lines (course returned/wrong).

    ``quantities`` (``{line_id: unidades}``): a conta DIMINUIU uma linha já enviada
    (decisão do dono, 10/10/2026). Cancela na cozinha só a diferença: a linha segue
    enviada, com o que sobra, e o comprovante cancelado leva as unidades tiradas.
    Unidades iguais ou acima do que foi à cozinha cancelam a linha inteira.

    The targeted lines leave their live KDS tickets (a ticket is cancelled when
    it empties), drop from ``Session.data["fired_lines"]`` and become re-fireable
    — so a reprint is simply cancel + fire again. The kitchen sees the change via
    the ticket's SSE event.
    """
    from shopman.shop.services import kds as kds_service

    channel, _config = _channel_and_config(channel_ref)
    session = _get_open_pos_tab_session_by_key(channel_ref=channel.ref, session_key=session_key)
    if session is None:
        raise PosIntentError(
            code="tab_not_found",
            message="Comanda não encontrada.",
            field="session_key",
            focus="cart",
        )

    targets = [str(lid).strip() for lid in (line_ids or []) if str(lid).strip()]
    if not targets:
        raise PosIntentError(
            code="no_lines",
            message="Selecione itens para cancelar o envio.",
            field="line_ids",
            focus="cart",
        )

    target_set = set(targets)
    unfired_lines = [
        {"sku": i.get("sku"), "name": i.get("name"), "qty": _audit_qty(i)}
        for i in session.items if i.get("line_id") in target_set
    ]
    previous_fired_qty = {
        str(k): weighed_sale.qty_number(v) for k, v in ((session.data or {}).get("fired_qty") or {}).items()
    }
    # Diminuir: a fração do que foi à cozinha que sai (só onde ela é menor que tudo).
    fractions: dict[str, Decimal] = {}
    remaining: dict[str, object] = {}
    for line_id, raw in (quantities or {}).items():
        line_id = str(line_id).strip()
        sent = previous_fired_qty.get(line_id)
        try:
            gone = Decimal(str(raw))
        except (InvalidOperation, ValueError):
            # A linha pedida para cancelar segue disparada na cozinha.
            logger.warning("pos.tab_line_cancel_qty_unreadable line=%s raw=%r", line_id, raw)
            continue
        if line_id not in target_set or not sent or gone <= 0:
            continue
        sent_dec = Decimal(str(sent))
        if gone < sent_dec:
            fractions[line_id] = gone / sent_dec
            remaining[line_id] = weighed_sale.qty_number(sent_dec - gone)
    result = kds_service.unfire_lines(session_key=session.session_key, line_ids=targets, fractions=fractions)
    fired = sorted(kds_service.fired_line_ids(session.session_key))
    fired_qty = {
        line_id: remaining.get(line_id, qty)
        for line_id, qty in previous_fired_qty.items()
        if line_id not in target_set or line_id in remaining
    }
    session.data = {**(session.data or {}), "fired_lines": fired, "fired_qty": fired_qty}
    session.save(update_fields=["data"])

    session.emit_event("unfired", actor=operator_username, payload={
        "lines": unfired_lines, "line_ids": targets, "cancelled": result["cancelled"],
        **({"partial": {k: str(v) for k, v in (quantities or {}).items() if k in fractions}} if fractions else {}),
    })

    logger.info(
        "pos_unfire_tab tab=%s session=%s cancelled=%d trimmed=%d total_fired=%d operator=%s",
        _session_tab_ref(session), session.session_key,
        result["cancelled"], result["trimmed"], len(fired), operator_username,
    )
    return PosUnfireResult(
        session=session,
        cancelled=result["cancelled"],
        trimmed=result["trimmed"],
        fired_lines=tuple(fired),
    )


# A janela do "desfazer venda" do balcão, em minutos. Uma constante só: a
# projection anuncia (capabilities + `can_cancel` das últimas vendas) e o
# cancel impõe — dois números divergindo aqui seriam um botão que promete o
# que o servidor recusa.
RECENT_SALE_MAX_AGE_MINUTES = 5


def _recent_sale_status_allows_cancel(order) -> bool:
    """Se o STATUS do pedido ainda admite o desfazer do balcão.

    `preparing` entra (venda com fire nasce em preparo) e `completed` só quando
    o canal declarou completed→cancelled no lifecycle — os mesmos porquês do
    `cancel_recent_order`, que usa este mesmo predicado.
    """
    allowed = (Order.Status.NEW, Order.Status.ACCEPTED, Order.Status.PREPARING)
    return order.status in allowed or (
        order.status == Order.Status.COMPLETED
        and order.can_transition_to(Order.Status.CANCELLED)
    )


def recent_sale_cancellable(order, *, now=None) -> bool:
    """A janela do desfazer como PERGUNTA (a projection lista; o cancel impõe)."""
    now = now or timezone.now()
    if (now - order.created_at) > timedelta(minutes=RECENT_SALE_MAX_AGE_MINUTES):
        return False
    return _recent_sale_status_allows_cancel(order)


def cancel_recent_order(
    *,
    order_ref: str,
    actor: str,
    max_age_minutes: int = RECENT_SALE_MAX_AGE_MINUTES,
    channel_ref: str | None = None,
    approved_by_username: str = "",
) -> None:
    """Cancel the last POS order if it is still inside the operator window.

    Escopo: SÓ vendas do canal POS. Pedido de outro canal (web/iFood) tem
    fluxo próprio no gestor, com permissão ``manage_orders`` e, no iFood,
    ``cancellation_code`` — a janela de 5 min do PDV não é um atalho.

    O dinheiro devolvido sai da gaveta de AGORA: a devolução é um lançamento
    ``refund`` no turno aberto de quem devolve, apontando para a linha ``sale``
    original. Por isso não importa se o turno da venda já fechou; o que importa
    é que quem devolve tenha um turno aberto para o dinheiro sair de algum lugar.

    ``channel_ref=None`` resolve o canal POS do deployment
    (``SHOPMAN_POS_CHANNEL_REF``) — nunca hardcodar "pdv", senão um deployment
    que renomeia o canal rejeita todo cancelamento legítimo.
    """
    if channel_ref is None:
        from django.conf import settings

        channel_ref = settings.SHOPMAN_POS_CHANNEL_REF
    try:
        order = Order.objects.get(ref=order_ref)
    except Order.DoesNotExist as exc:
        raise PosRecentSaleNotFound(f"Pedido {order_ref} não encontrado") from exc

    if channel_ref and order.channel_ref != channel_ref:
        raise OperatorRefusal(
            f"Pedido {order_ref} não é do PDV. Cancele pelo gestor de pedidos."
        )

    age = timezone.now() - order.created_at
    if age > timedelta(minutes=max_age_minutes):
        raise OperatorRefusal(
            f"Pedido {order_ref} criado há mais de {max_age_minutes} minutos: cancelamento não permitido"
        )
    # Os status admitidos vivem em `_recent_sale_status_allows_cancel` — o
    # mesmo predicado que a projection usa para anunciar `can_cancel`. O cancel
    # já cancela os tickets do KDS, reverte estoque e desfaz NFC-e autorizada
    # (_on_cancelled), então a cozinha vê sumir.
    if not _recent_sale_status_allows_cancel(order):
        # A recusa fala a língua do balcão, nunca o status interno: o que ninguém
        # cancela diz a frase da política do operador (a mesma do gestor); o que o
        # gestor ainda cancela (o pedido já pronto, por exemplo) leva o operador até lá.
        policy = operator_cancel_policy(order)
        if not policy.allowed:
            raise OperatorRefusal(policy.reason)
        # O fato no `message`, a saída no `recovery`: a tela mostra os dois.
        raise OperatorRefusal(
            f"Pedido {order_ref} já está {order.get_status_display()}.",
            recovery="Cancele pelo gestor de pedidos.",
        )
    refund_shift = _shift_for_refund(order, actor=actor)

    # No balcão, dentro da janela, o cliente está na frente: cancelar e devolver
    # são o mesmo gesto. Fora daqui (gestor, de noite) cancelar NÃO devolve: o
    # dinheiro fica pendente até alguém com turno aberto entregá-lo
    # (`payment.refund_cash`), e é isso que o livro e o Payman registram.
    with transaction.atomic():
        if refund_shift is not None:
            # A gaveta antes do pedido (que o ``cancel`` trava), como em todo gesto de
            # dinheiro: na ordem inversa, este e o "Devolvi em dinheiro" se esperavam.
            type(refund_shift).objects.select_for_update().get(pk=refund_shift.pk)
        cancel(order, reason="pos_operator", actor=actor)
        if refund_shift is not None:
            payment_service.refund_cash(
                order,
                shift=refund_shift,
                actor=_user_for_actor(actor) or refund_shift.opened_by,
                approved_by=_user_for_actor(approved_by_username) if approved_by_username else None,
                reason="cancelamento no PDV",
            )
    logger.info("pos_cancel_last order=%s actor=%s", order_ref, actor)


def _shift_for_refund(order, *, actor: str):
    """O turno aberto de quem devolve, quando a venda tinha dinheiro no terminal.

    Venda sem dinheiro (pix/cartão) não mexe na gaveta: cancela sem turno. Com
    dinheiro, exige turno aberto de quem está devolvendo: senão o dinheiro
    sairia da gaveta sem linha no livro, que é o buraco de antes.
    """
    if _terminal_cash_amount_q(order) <= 0:
        return None
    # A gaveta que devolve é a do TERMINAL onde a venda foi feita — não "o turno
    # de quem está devolvendo", que deixou de existir quando a custódia virou da
    # gaveta. O `shop` fala com o `cashman` direto: importar o `backstage` daqui
    # inverteria a regra de dependência (backstage ──> shop, nunca o contrário).
    from shopman.cashman.models import Terminal

    ref = str(((order.data or {}).get("pos") or {}).get("terminal_ref") or "").strip()
    terminal = Terminal.objects.filter(ref=ref, is_active=True).first() if ref else None
    if terminal is None:
        # A venda não diz de qual gaveta saiu (pedido antigo, ou gaveta desativada).
        # Com uma gaveta só, é ela. Com duas ou mais, escolher uma seria tirar o
        # dinheiro da errada em silêncio: recusa, como o `resolve_terminal` do
        # backstage, e aponta o caminho que pergunta a gaveta (a Sessão de caixa
        # devolve pela estação de quem entrega as notas).
        ativos = list(Terminal.objects.filter(is_active=True).order_by("ref")[:2])
        if len(ativos) > 1:
            causa = "o caixa dela foi desativado" if ref else "ela não diz de qual caixa saiu o dinheiro"
            raise OperatorRefusal(
                f"A venda {order.ref} não foi cancelada: {causa}.",
                code="pos_refund_terminal_ambiguous",
                # A tela do desfazer mostra o motivo e a saída: a saída não repete a causa.
                recovery=(
                    "Cancele pelo Gestor de pedidos e "
                    "devolva na Sessão de caixa deste balcão, em Devolvi em dinheiro."
                ),
            )
        terminal = ativos[0] if ativos else None
    shift = cash_ledger.open_shift_for_terminal(terminal) if terminal is not None else None
    if shift is None:
        raise OperatorRefusal(f"Abra o caixa para devolver o dinheiro da venda {order.ref}.")
    return shift


def reopen_recent_order_for_correction(
    *,
    order_ref: str,
    actor: str,
    reason: str,
    max_age_minutes: int = RECENT_SALE_MAX_AGE_MINUTES,
    approved_by_username: str = "",
) -> None:
    """Cancel a recent POS order with an explicit correction reason."""
    reason = str(reason or "").strip()
    if not reason:
        raise OperatorRefusal("Informe o motivo da correção.")
    cancel_recent_order(
        order_ref=order_ref,
        actor=actor,
        max_age_minutes=max_age_minutes,
        approved_by_username=approved_by_username,
    )
    order = Order.objects.filter(ref=order_ref).first()
    if order is None:
        return
    data = dict(order.data or {})
    data["pos_correction_reason"] = reason
    order.data = data
    order.save(update_fields=["data", "updated_at"])


def _price_at_catalog(
    session: Session, *, channel: Channel, config: ChannelConfig, ops: list[dict], ctx: dict, as_of
) -> Session:
    """Reprecifica a sessão pelo catálogo de ``as_of`` (histórico), na hora da cobrança.

    Só a conferência da venda sem conexão usa: é a referência que diz se o
    cobrado se explica pela tabela que a tela tinha. A sessão volta a ser
    regravada pelo cobrado logo depois (``_reprice_as_charged``).
    """
    from shopman.shop.handlers.pricing import CATALOG_AS_OF_CTX_KEY

    replay = [{"op": "remove_line", "line_id": item["line_id"]} for item in (session.items or []) if item.get("line_id")]
    replay.extend(op for op in ops if op.get("op") != "remove_line")
    return session_service.modify_session(
        session_key=session.session_key,
        channel_ref=channel.ref,
        ops=copy.deepcopy(replay),
        ctx={**ctx, CATALOG_AS_OF_CTX_KEY: as_of},
        channel_config=config.to_dict(),
    )


def _reprice_as_charged(
    session: Session, *, channel: Channel, config: ChannelConfig, ops: list[dict], ctx: dict, record: dict
) -> Session:
    """Regrava a sessão com os preços COBRADOS (venda sem conexão, decisão D).

    ``external``: o kernel não reprecifica pelo catálogo, guarda o preço que a
    linha traz. ``modifiers: []``: nenhum desconto automático por cima (o balcão
    não deu nenhum; desconto é uma das travas da venda sem conexão). O
    ``pricing`` da passada anterior sai junto, para o pedido não carregar a
    transparência de um desconto que não foi cobrado.
    """
    Session.objects.filter(pk=session.pk).update(pricing_policy="external", pricing={})
    session.refresh_from_db()
    replay = [{"op": "remove_line", "line_id": item["line_id"]} for item in (session.items or []) if item.get("line_id")]
    replay.extend(op for op in ops if op.get("op") != "remove_line" and op.get("path") != "pos.offline")
    replay.append({"op": "set_data", "path": "pos.offline", "value": record})
    channel_config = config.to_dict()
    channel_config["rules"] = {**(channel_config.get("rules") or {}), "modifiers": []}
    return session_service.modify_session(
        session_key=session.session_key,
        channel_ref=channel.ref,
        ops=replay,
        ctx=ctx,
        channel_config=channel_config,
    )


def build_session_ops(
    payload: dict, operator_username: str, *, approved_by: str = "", approval_note: str = "",
) -> list[dict]:
    """Build canonical Orderman session ops from a POS cart payload.

    ⚠️ ``approved_by`` é o aprovador VERIFICADO, e chega por parâmetro justamente por
    isso. Antes saía de ``payload["manager_approval"]["username"]``, lido
    incondicionalmente: como o validador retorna cedo quando nada exige desafio, um
    corpo com ``{"username": "joyce", "pin": ""}`` gravava no pedido que a Joyce
    aprovou um desconto que ela nunca viu. O padrão coincidia com o verificado só
    quando havia desafio — por isso o defeito era invisível nos testes.

    Vazio é a resposta certa quando ninguém assinou. É o mesmo remédio que o
    cancelamento de venda recente já aplicou: persistir o resolvido, nunca o declarado.

    ``approval_note`` segue a mesma regra: é o motivo que o gerente escreveu no
    diálogo e que viajou DENTRO do carimbo assinado (``sale_approval_note``).
    """
    ops = []
    resolved_options = _resolve_payload_options(payload)
    for index, item in enumerate(payload.get("items", [])):
        op = {
            "op": "add_line",
            "sku": item["sku"],
            # Inteiro na venda por unidade; kg com 3 casas na linha pesada — que
            # o ``weighed_sale.apply_to_payload`` já resolveu a partir da
            # etiqueta ou do peso. ``int()`` aqui zerava 0,312 kg em silêncio.
            "qty": _line_qty(item),
            "unit_price_q": int(item["unit_price_q"]),
        }
        # A identidade da linha VEM DO CLIENTE e é preservada no remove+readd do
        # save e do fechamento. O kernel já aceita ``line_id`` explícito no
        # ``add_line`` justamente para isso; sem repassá-lo aqui, cada save
        # regerava os ids e o pedido committado re-disparava para a cozinha
        # (o ledger do KDS é por ``line_id``) — comanda preparada em dobro.
        line_id = str(item.get("line_id") or "").strip()
        if line_id:
            op["line_id"] = line_id
        name = str(item.get("name", "") or "").strip()
        options = resolved_options.get(index) or []
        if options:
            # O nome da linha leva o resumo da escolha; o que veio da tela pode
            # já trazê-lo, e sai antes de pôr de novo.
            name = product_options.line_name(product_options.base_name(name, options) or item["sku"], options)
        if name:
            op["name"] = name
        meta: dict = {}
        if options:
            meta[product_options.LINE_OPTIONS_KEY] = options
        notes = str(item.get("notes", "") or "").strip()
        if notes:
            meta["notes"] = notes
        line_discount = _normalize_line_discount(item.get("discount"))
        if line_discount:
            if approved_by:
                line_discount["approved_by"] = approved_by
            meta["manual_discount"] = line_discount
        # O que o operador tinha em mãos (etiqueta ou peso) e o que isso virou.
        # Registro, não preço: o kernel reprecifica a linha pelo catálogo.
        if isinstance(item.get("weighed"), dict):
            meta["weighed"] = {**item["weighed"], "by": _bare_username(operator_username)}
        # O preco de ETIQUETA viaja com a linha da comanda, como o modifier
        # de pricing carimba na venda: sem _list_q na sessao, a review fica
        # sem regua para o "maior desconto ganha" e sem preco para carimbar.
        meta["_list_q"] = int(item["unit_price_q"])
        # Só copia: quem escreve é ``pos_intent.stamp_line_authorship``.
        authorship = item.get(POS_AUTHORSHIP_META_KEY)
        if authorship:
            meta[POS_AUTHORSHIP_META_KEY] = dict(authorship)
        if meta:
            op["meta"] = meta
        ops.append(op)

    from shopman.shop.services.pos_receipt_identity import receipt_payload_for_channels

    payload = receipt_payload_for_channels(payload)
    customer_name = str(payload.get("customer_name", "") or "").strip()
    customer_phone = str(payload.get("customer_phone", "") or "").strip()
    customer_tax_id = str(payload.get("customer_tax_id", "") or "").strip()
    # O CPF PEDIDO para esta nota. Campo próprio, e não o do cadastro: ter CPF no
    # CRM não é pedir CPF na nota, e o checkout pode pedir OUTRO documento (o do
    # marido, o da empresa) sem que isso vire identidade de ninguém.
    requested_tax_id = str(payload.get("fiscal_tax_id", "") or "").strip()
    # `customer.email` é o e-mail DO CLIENTE; o endereço para onde ESTA nota vai
    # mora em `receipt.email` e não sobe para cá sozinho (o cliente pode pedir
    # que vá para outro endereço, e isso não o redefine). Sobe quando o operador
    # MANDA — `save_receipt_contact` —, e aí já é o e-mail do cadastro.
    customer_email = str(payload.get("customer_email", "") or "").strip()
    persisted_customer = _persist_customer_from_payload(payload, operator_username=operator_username)
    if persisted_customer:
        customer_name = customer_name or persisted_customer.get("name", "")
        customer_phone = customer_phone or persisted_customer.get("phone", "")
        customer_tax_id = customer_tax_id or persisted_customer.get("tax_id", "")
        customer_email = customer_email or persisted_customer.get("email", "")

    if customer_name:
        ops.append({"op": "set_data", "path": "customer.name", "value": customer_name})
    if customer_phone:
        ops.append({"op": "set_data", "path": "customer.phone", "value": customer_phone})
    if customer_tax_id:
        ops.append({"op": "set_data", "path": "customer.tax_id", "value": customer_tax_id})
    if customer_email:
        ops.append({"op": "set_data", "path": "customer.email", "value": customer_email})

    if persisted_customer:
        ops.append({"op": "set_data", "path": "customer.ref", "value": persisted_customer["ref"]})
        ops.append({"op": "set_data", "path": "customer_ref", "value": persisted_customer["ref"]})
        persisted_refs = persisted_customer.get("price_tiers") or (
            [persisted_customer["price_tier"]] if persisted_customer.get("price_tier") else []
        )
        if persisted_refs:
            ops.append({"op": "set_data", "path": "customer.price_tiers", "value": persisted_refs})
            ops.append({"op": "set_data", "path": "customer.price_tier", "value": persisted_refs[0]})
    else:
        customer = resolve_customer(customer_phone)
        if customer:
            ops.append({"op": "set_data", "path": "customer.ref", "value": customer.ref})
            ops.append({"op": "set_data", "path": "customer_ref", "value": customer.ref})
            tier_refs = [tier.ref for tier in customer.price_tiers.all()]
            if tier_refs:
                ops.append({"op": "set_data", "path": "customer.price_tiers", "value": tier_refs})
                ops.append({"op": "set_data", "path": "customer.price_tier", "value": tier_refs[0]})

    from shopman.shop.services.pos_sales_mode import sales_mode

    ops.append({"op": "set_data", "path": "pos.sales_mode", "value": sales_mode(payload)})
    # Comer aqui ou levar (#3193): vai com o bloco ``pos`` para o pedido, e a
    # Cozinha lê daí o "Para levar" no ticket. Vazio na encomenda.
    ops.append({"op": "set_data", "path": "pos.counter_service", "value": str(payload.get("counter_service") or "")})
    fulfillment_type = _payload_fulfillment_type(payload)
    ops.append({"op": "set_data", "path": "fulfillment_type", "value": fulfillment_type})
    # Observações do pedido valem para QUALQUER recebimento (retirada incluída):
    # ficavam presas ao bloco de entrega e a venda de balcão as perdia.
    order_notes = str(payload.get("order_notes") or "").strip()
    if order_notes:
        ops.append({"op": "set_data", "path": "order_notes", "value": order_notes})
    # O cupom entra na sessão como na sacola da loja: quem desconta é o ``DiscountModifier``.
    coupon_code = str(payload.get("coupon_code") or "").strip()
    if coupon_code:
        ops.append({"op": "set_data", "path": "coupon_code", "value": coupon_code})
    # QUANDO é fato do pedido — retirada agenda como entrega agenda. Ficava
    # dentro do bloco de entrega, e por isso a encomenda de retirada combinada no
    # telefone nascia para hoje, calada.
    _append_schedule_ops(ops, payload)
    if fulfillment_type == "delivery":
        _append_delivery_ops(ops, payload, operator_username=operator_username)
        # A LINHA é a cobrança (``Order.total_q`` é a soma das linhas), então ela
        # nasce da taxa RESOLVIDA — a mesma que a review mostrou ao operador.
        delivery_fee_q = _payload_delivery_fee_q(payload)
        if delivery_fee_q > 0:
            ops.append({
                "op": "add_line",
                "sku": "__DELIVERY_FEE__",
                "name": "Taxa de entrega",
                "qty": 1,
                "unit_price_q": delivery_fee_q,
                "meta": {"type": "delivery_fee", "non_production": True},
            })

    payment_collection = _payload_payment_collection(payload, fulfillment_type)
    total_q = _payload_total_q(payload)

    # O turno da venda NÃO é etiqueta no pedido: é a linha `sale` no livro do
    # turno (cashman). O terminal fica, porque é dado do pedido (recibo, fiscal).
    pos_terminal_ref = str(payload.get("pos_terminal_ref") or "").strip()
    if pos_terminal_ref:
        ops.append({"op": "set_data", "path": "pos.terminal_ref", "value": pos_terminal_ref})
    intent_version = str(payload.get("intent_version") or "").strip()
    if intent_version:
        ops.append({"op": "set_data", "path": "pos.intent_version", "value": intent_version})
    memory_action = str(payload.get("customer_memory_action") or "").strip()
    if memory_action:
        ops.append({"op": "set_data", "path": "pos.customer_memory_action", "value": memory_action})

    tenders = _payload_tenders(
        payload,
        payment_collection=payment_collection,
        total_q=total_q,
        pos_terminal_ref=pos_terminal_ref,
    )
    payment_method = _legacy_payment_method(payload, tenders)
    ops.append({"op": "set_data", "path": "payment.method", "value": payment_method})
    ops.append({"op": "set_data", "path": "payment.collection", "value": payment_collection})
    ops.append({"op": "set_data", "path": "payment.amount_q", "value": total_q})

    tendered_q = payload.get("tendered_q")
    if tendered_q and payment_method == "cash":
        tendered_q = int(tendered_q)
        ops.append({"op": "set_data", "path": "payment.tendered_q", "value": tendered_q})
        ops.append({"op": "set_data", "path": "payment.change_q", "value": max(0, tendered_q - total_q)})
    # "Troco para quanto?" do dinheiro NA ENTREGA — a chave canônica que o
    # despacho já lê (operator_orders.change_out_suggested_q → courier_out no
    # livro do caixa) e o card do gestor exibe. O intent só a mantém no COD.
    cash_tendered_q = sum(
        int(t.get("amount_q") or 0) for t in (payload.get("payment_tenders") or []) if t.get("method") == "cash"
    )
    change_for_q = cash_tendered_q or _int_q(payload.get("tendered_q")) or _int_q(payload.get("change_for_q"))
    if payment_collection == "on_delivery" and change_for_q > 0:
        ops.append({"op": "set_data", "path": "payment.change_for_q", "value": change_for_q})
    if tenders:
        # O gesto "Recebi o Pix" ganha autor e hora AQUI, no servidor: é o
        # registro de quem atestou o dinheiro que o provedor não confirmou.
        confirmed_at = timezone.now().isoformat()
        for tender in tenders:
            if tender.get("pix_confirmed") is True:
                tender["pix_confirmed_by"] = operator_username
                tender["pix_confirmed_at"] = confirmed_at
        ops.append({"op": "set_data", "path": "payment.tenders", "value": tenders})
    cash_received_q = _cash_received_q(tenders)
    if cash_received_q > 0:
        ops.append({"op": "set_data", "path": "payment.cash_received_q", "value": cash_received_q})
    # Conta na casa acima do limite: o gerente VERIFICADO assinou (é a mesma
    # assinatura da venda, ``approved_by``), e o pedido guarda o que ele viu.
    if approved_by:
        account_excess = _house_account_excess(payload, total_q=total_q)
        if account_excess is not None:
            ops.append({
                "op": "set_data",
                "path": "payment.house_account_over_limit",
                "value": {**account_excess.as_dict(), "approved_by": approved_by},
            })
        # Encomenda acima do plano da data: o plano é o teto da venda, e só esta
        # liberação deixa o excedente virar demanda na reserva
        # (``stock.plan_locked_skus``). Grava o motivo (as linhas que passaram,
        # com os números que o gerente viu), quem liberou e, quando ele escreveu,
        # por quê (``note``, #3688): a "Promessa em risco" do Gestor lê os dois.
        over_plan = _payload_over_plan(payload, channel_ref=None)
        if over_plan:
            ops.append({
                "op": "set_data",
                "path": "preorder_over_plan",
                "value": {
                    "reason": "preorder_over_plan",
                    "lines": [
                        {
                            "date": line["date"],
                            "sku": line["sku"],
                            "requested_qty": str(line["requested_qty"]),
                            "planned_qty": str(line["planned_qty"]),
                            "unclaimed_qty": str(line["unclaimed_qty"]),
                        }
                        for line in over_plan
                    ],
                    "approved_by": approved_by,
                    "approved_at": timezone.now().isoformat(),
                    "note": over_plan_note(approval_note),
                },
            })

    # EMITIR OU NÃO NÃO É ESCOLHA DE QUEM ESTÁ NO CAIXA. Havia um toggle "Emitir
    # nota fiscal" na tela, e ele não era só ruído: como o CPF só virava
    # `fiscal.tax_id` quando o toggle estava ligado, um operador que digitava o
    # CPF com o toggle desligado via a nota sair mesmo assim (o resolver emite
    # por forma de pagamento) e sair como CONSUMIDOR NÃO IDENTIFICADO. Duas
    # chaves para uma intenção, discordando em silêncio, com o cliente achando
    # que tinha CPF na nota.
    #
    # Quem decide é a REGRA (`SHOPMAN_FISCAL_EMISSION_RESOLVER`): forma de
    # pagamento, liquidação diferida, e o pedido do consumidor. O único sinal que
    # vem do balcão é este: pedir CPF na nota. Digitar o documento É o pedido.
    if requested_tax_id:
        ops.append({"op": "set_data", "path": "fiscal.tax_id", "value": requested_tax_id})

    receipt_channels = list(payload.get("receipt_channels") or [])
    receipt_email = str(payload.get("receipt_email", "") or "").strip()
    ops.append({"op": "set_data", "path": "receipt.channels", "value": receipt_channels})
    if receipt_email:
        ops.append({"op": "set_data", "path": "receipt.email", "value": receipt_email})

    manual_discount = _payload_manual_discount(payload)
    if manual_discount:
        ops.extend([
            {"op": "set_data", "path": "manual_discount.type", "value": manual_discount.get("type", "percent")},
            {"op": "set_data", "path": "manual_discount.value", "value": manual_discount.get("value", 0)},
            {"op": "set_data", "path": "manual_discount.discount_q", "value": int(manual_discount.get("discount_q", 0))},
            {"op": "set_data", "path": "manual_discount.reason", "value": manual_discount.get("reason", "")},
        ])
        if approved_by:
            ops.append({"op": "set_data", "path": "manual_discount.approved_by", "value": approved_by})
    return ops


def _resolve_payload_options(payload: dict) -> dict[int, list[dict]]:
    """A escolha no produto de cada item da venda, conferida contra o cadastro.

    A tela manda só ``options: [{group, ref}]``; nome, preço e insumo saem do
    catálogo (``shopman.shop.product_options``). Produto com grupo obrigatório
    (o sabor do Frappé) não entra sem escolha. Devolve ``{índice: meta.options}``.
    """
    items = [item for item in payload.get("items") or [] if isinstance(item, dict)]
    skus = {str(item.get("sku") or "") for item in items if not _is_delivery_fee_item(item)}
    skus.discard("")
    if not skus:
        return {}
    from shopman.offerman.models import Product

    products = {
        product.sku: product
        for product in Product.objects.filter(sku__in=skus)
        if product_options.has_options(product)
    }
    resolved: dict[int, list[dict]] = {}
    for index, item in enumerate(payload.get("items") or []):
        if not isinstance(item, dict):
            continue
        product = products.get(str(item.get("sku") or ""))
        selection = item.get("options") or []
        if product is None:
            if selection:
                raise PosIntentError(
                    code="option_unknown",
                    message=f"{item.get('name') or item.get('sku')} não tem escolhas para fazer.",
                    field=f"items.{index}.options",
                    focus="cart",
                    recovery="Tire a linha e lance o item de novo.",
                )
            continue
        try:
            resolved[index] = product_options.resolve_selection(
                product,
                [
                    {"group": entry.get("group"), "ref": entry.get("ref")}
                    for entry in selection
                    if isinstance(entry, dict)
                ],
            )
        except product_options.OptionSelectionError as exc:
            raise PosIntentError(
                code=exc.code,
                message=exc.message,
                field=f"items.{index}.options",
                focus="cart",
                recovery="Toque no item e refaça a escolha.",
            ) from None
    return resolved


def _bare_username(value: str) -> str:
    """O username por trás de um actor: ``"pos:joyce"``, ``"gestor:joyce"`` ou ``"joyce"``."""
    raw = str(value or "").strip()
    return raw.split(":", 1)[1] if ":" in raw else raw


#: O veredito do PIN de gerente já conferido FORA da transação, por
#: (username, PIN). Ver ``manager_pin_checked_before_transaction``.
_MANAGER_PIN_VERDICTS: ContextVar[dict | None] = ContextVar("manager_pin_verdicts", default=None)


@contextmanager
def manager_pin_checked_before_transaction(approval):
    """Confere o PIN de gerente ANTES da transação, para a falha ficar gravada.

    O ``PinCredential`` grava cada erro (e arma a trava) na mesma conexão de quem
    pergunta. Quem pergunta de dentro de um ``atomic`` e recusa a operação
    levantando, ou marcando rollback, desfaz junto o registro do erro: a sangria,
    a devolução, o estorno na maquininha, o atendimento do troco e o cancelamento
    de venda pediam o PIN dentro da mutação idempotente, e o contador do gerente
    nunca passava de zero. Força bruta sem trava.

    Esta porta confere o PIN uma vez, fora da transação, e guarda o veredito
    para o ``validate_manager_override`` de dentro usar sem conferir de novo.
    Uma tentativa conta uma vez, aprovada ou não. O crachá não tem contador
    (ele não se adivinha), e passa direto.

    ⚠️ Só cumpre o papel se entrar FORA de qualquer ``atomic`` que a recusa
    desfaça. Escopos aninhados herdam o veredito do de fora e não conferem de
    novo: o de dentro, sim, estaria na transação.
    """
    approval = approval if isinstance(approval, dict) else {}
    username = str(approval.get("username") or "").strip()
    pin = str(approval.get("pin") or "")
    badge = str(approval.get("badge") or "").strip()
    verdicts = dict(_MANAGER_PIN_VERDICTS.get() or {})
    if username and pin and not badge and (username, pin) not in verdicts:
        verdicts[(username, pin)] = _check_manager_pin(username, pin)
    token = _MANAGER_PIN_VERDICTS.set(verdicts)
    try:
        yield
    finally:
        _MANAGER_PIN_VERDICTS.reset(token)


def _verify_manager_pin(username: str, pin: str):
    """O veredito já conferido fora da transação, ou a conferência agora."""
    verdicts = _MANAGER_PIN_VERDICTS.get() or {}
    if (username, pin) in verdicts:
        return verdicts[(username, pin)]
    return _check_manager_pin(username, pin)


def _check_manager_pin(username: str, pin: str):
    """Resolve a manager by username and verify their override PIN.

    A short, rate-limited PIN challenge replaces account passwords in the sale
    payload. Reuses doorman's generic ``PinCredential`` (HMAC hash + lockout)
    and the same ``cashman.adjust_shift`` permission the override gates
    require. Returns the authorizing user, or ``None`` if the challenge fails.

    ⚠️ O gerente que está operando ASSINA a própria exceção, com o PIN dele
    (decisão do dono, 28/10/2026). Até então a autoassinatura era recusada para
    a segunda assinatura ser uma segunda pessoa, e o resultado no balcão real
    foi o oposto do controle: com uma gerente só no turno (a Joyce), a lista
    "Quem autoriza?" chegava vazia e nenhuma exceção saía. O PIN pedido de novo
    é a prova que importa: quem estiver usando a sessão dela não o tem. O
    rastro continua inteiro: o livro grava ``operator`` e ``approved_by``, e a
    auditoria lê quando os dois são a mesma pessoa (o log marca ``self_signed``).
    """
    from django.contrib.auth import get_user_model
    from shopman.doorman.models import PinCredential

    user_model = get_user_model()
    try:
        user = user_model.objects.get(username=username, is_active=True, is_staff=True)
    except user_model.DoesNotExist:  # silêncio-deliberado: gerente inexistente é PIN recusado (``None``)
        return None
    if not user.has_perm("cashman.adjust_shift"):
        return None
    try:
        credential = user.pin_credential
    except PinCredential.DoesNotExist:  # silêncio-deliberado: gerente sem PIN é PIN recusado (``None``)
        return None
    return user if credential.verify(pin) else None


def _verify_manager_badge(badge: str):
    """Resolve o gerente pelo CRACHÁ, com a mesma permissão que o PIN exige.

    A sangria e o pedido de troco são a hora em que o gerente mais aparece no
    balcão, e era justamente onde o crachá não valia: o desafio só aceitava
    username + PIN, então quem tinha o crachá no pescoço digitava mesmo assim.

    ⚠️ Crachá e PIN são o mesmo nível de prova aqui, e isso é decisão, não
    descuido. Os dois identificam a MESMA pessoa contra a mesma credencial
    (`PinCredential`), os dois exigem `cashman.adjust_shift`, e a assinatura que
    vai para `Entry.approved_by` é a mesma. O crachá é posse, o PIN é
    conhecimento; num balcão onde o gerente é chamado com a fila andando, exigir
    os dois trocaria segurança real por atrito — e atrito é o que faz o balcão
    inventar jeito de não chamar ninguém.

    ⚠️ Resolve pelo `doorman` direto, e não pelo helper equivalente do
    `backstage`: o `shop` não importa superfície (regra de dependência do
    projeto, com teste que trava). É a mesma escolha que o `_verify_manager_pin`
    aqui do lado já fazia, pelo mesmo motivo.

    ⚠️ O gerente que está operando assina com o próprio crachá, como com o
    próprio PIN (decisão do dono, 28/10/2026; ver ``_verify_manager_pin``).
    """
    from shopman.doorman.models import PinCredential

    user = PinCredential.resolve_by_badge(badge)
    if user is None or not user.is_active or not user.is_staff:
        return None
    if not user.has_perm("cashman.adjust_shift"):
        return None
    return user


def _approval_reasons(*, discount_q: int, threshold_q: int, account_excess=None, over_plan=()) -> list[str]:
    """Os gatilhos que chamaram o gerente, na ordem em que a tela deve contá-los.

    Publicado na review para o diálogo de autorização dizer o que está sendo
    autorizado. Sem isto a tela só sabia QUE precisava de gerente, e a copy
    falava de desconto mesmo quando o gatilho era preço alterado.

    ⚠️ Havia um segundo gatilho, ``price_override`` — o operador digitava o preço
    unitário à mão. Ele saiu com o mecanismo: preço à mão não passava pela régua
    do desconto (limite da loja, motivo, "maior desconto ganha"), tinha portão
    próprio e não aparecia como desconto em lugar nenhum. Um desconto com dois
    modelos concorrentes é um modelo só mal escrito.
    """
    reasons: list[str] = []
    if threshold_q > 0 and discount_q > threshold_q:
        reasons.append("discount_over_threshold")
    # Conta na casa com limite (opcional, do cadastro do cliente): a venda em
    # conta que levaria o saldo acima dele não é recusada, é assinada.
    if account_excess is not None:
        reasons.append("house_account_over_limit")
    # Encomenda acima da fornada planejada da data: bloqueia e só o gerente
    # libera, vendo os dois números (D-041, WP-E2).
    if over_plan:
        reasons.append("preorder_over_plan")
    return reasons


def _payload_over_plan(payload: dict, *, channel_ref: str | None) -> list[dict]:
    """As linhas da encomenda que passam do plano da data (vazio no balcão de hoje).

    O PDV não decide estoque: a régua é a de ``stock.over_plan_lines``, a mesma
    leitura da reserva. Vale na review (para a tela travar o Validar e o gerente
    ver os números) e no fechamento (para a trava não ser só enfeite de tela).
    """
    from shopman.shop.services import stock as stock_service

    day = _payload_commitment_date(payload)
    if day <= timezone.localdate():
        return []
    lines = []
    for item in payload.get("items") or []:
        if not isinstance(item, dict) or _is_delivery_fee_item(item):
            continue
        sku = str(item.get("sku") or "")
        qty = _line_qty(item)
        if sku and qty and qty > 0:
            lines.append((sku, item.get("name") or sku, qty))
    return stock_service.over_plan_lines(lines, day, channel_ref=channel_ref)


def _payload_over_proposed(payload: dict) -> list[dict]:
    """As linhas da encomenda para data SEM lote que passam do teto proposto (#3687).

    Dono, 28/11/2026: "Vende até o teto proposto (nunca acima)". A régua é a de
    ``stock.proposed_ceiling_on``, a mesma do portão de commit da loja. O mesmo
    SKU em duas linhas soma. Não há liberação do gerente: aprovar acima é
    planejar o lote no Planejamento, e com lote vale o plano da data (D-041).
    """
    from shopman.shop.services import stock as stock_service

    day = _payload_commitment_date(payload)
    if day <= timezone.localdate():
        return []
    requested: dict[str, Decimal] = {}
    names: dict[str, str] = {}
    for item in payload.get("items") or []:
        if not isinstance(item, dict) or _is_delivery_fee_item(item):
            continue
        sku = str(item.get("sku") or "")
        qty = _line_qty(item)
        if sku and qty and qty > 0:
            requested[sku] = requested.get(sku, Decimal("0")) + qty
            names.setdefault(sku, str(item.get("name") or sku))
    if not requested:
        return []
    ceilings = stock_service.proposed_ceiling_on(list(requested), day)
    return [
        {"sku": sku, "name": names[sku], "requested_qty": qty, "ceiling_qty": ceilings[sku]["ceiling_qty"],
         "date": day}
        for sku, qty in requested.items()
        if sku in ceilings and qty > ceilings[sku]["ceiling_qty"]
    ]


def _payload_closed_lots(payload: dict, *, channel_ref: str | None) -> list[dict]:
    """As linhas do pedido combinado cujo lote da data já foi produzido (``stock.closed_lot_lines``).

    Só pergunta quando há data ou horário combinado: sem isso é venda de balcão, e o pão
    que está na mão do cliente se vende sempre.
    """
    from shopman.shop.services import stock as stock_service

    if not any(str(payload.get(key) or "").strip() for key in ("delivery_date", "delivery_time_slot")):
        return []
    lines = [
        (str(item.get("sku") or ""), item.get("name"), _line_qty(item))
        for item in payload.get("items") or []
        if isinstance(item, dict) and not _is_delivery_fee_item(item)
    ]
    return stock_service.closed_lot_lines(
        [line for line in lines if line[0] and line[2] and line[2] > 0],
        _payload_commitment_date(payload), channel_ref=channel_ref,
    )


def _closed_lot_numbers(line: dict) -> str:
    free = _qty_display(line["free_qty"])
    return (
        f"{_qty_display(line['requested_qty'])} pedidas, o lote de {line['date'].strftime('%d/%m')} já foi produzido e "
        f"{'não tem mais nenhuma livre' if line['free_qty'] <= 0 else f'ainda tem {free} para vender'}."
    )


def _refuse_over_closed_lot(payload: dict, *, channel_ref: str) -> None:
    """Produzido, fechado: acima do que o lote tem não há venda, nem com o PIN do gerente.

    Dono, 29/12/2026: "Depois do "produzido", já era, nem por remanejamento".
    """
    over = [
        line for line in _payload_closed_lots(payload, channel_ref=channel_ref)
        if line["requested_qty"] > line["free_qty"]
    ]
    # O reenvio de venda já fechada devolve o pedido: o lote que falta agora é o dele.
    if not over or _existing_sale_by_client_request_id(channel_ref=channel_ref, payload=payload) is not None:
        return
    raise PosIntentError(
        code="preorder_over_closed_lot",
        message=" ".join(f"{line['name']}: {_closed_lot_numbers(line)}" for line in over),
        field="items",
        recovery="Diminua a quantidade ou combine outra data.",
    )


def _refuse_over_proposed_ceiling(payload: dict) -> None:
    over = _payload_over_proposed(payload)
    if not over:
        return
    numbers = "; ".join(
        f"{line['name']}: {_qty_display(line['requested_qty'])} pedidas, a Produção propõe até "
        f"{_qty_display(line['ceiling_qty'])} para {line['date'].strftime('%d/%m')}"
        for line in over
    )
    raise PosIntentError(
        code="preorder_over_proposed",
        message=f"A data ainda não tem lote planejado ({numbers}).",
        field="items",
        recovery="Diminua a quantidade ou peça à Produção para planejar o lote da data.",
    )


def over_plan_scope(lines) -> tuple[tuple[str, str, str, str, str], ...]:
    """A forma canônica do que o gerente liberou: ``(data, sku, pedidas, planejadas, sem encomenda)``.

    Ordenada e com as quantidades normalizadas, para o carimbo e a venda de
    agora se compararem sem depender da ordem das linhas nem de ``200`` × ``200.0``.
    """
    canonical = []
    for line in lines or ():
        if not isinstance(line, dict):
            continue
        canonical.append((
            str(line.get("date") or ""),
            str(line.get("sku") or ""),
            _scope_qty(line.get("requested_qty")),
            _scope_qty(line.get("planned_qty")),
            _scope_qty(line.get("unclaimed_qty")),
        ))
    return tuple(sorted(canonical))


def _scope_qty(value) -> str:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):  # silêncio-deliberado: qty ilegível fica fora da chave do escopo
        return ""
    if not number.is_finite():
        return ""
    return format(number.normalize(), "f") if number != number.to_integral_value() else str(int(number))


def _payload_account_charge_q(payload: dict, *, total_q: int) -> int:
    """Quanto desta venda vai para a conta do cliente ("em conta").

    Mesma leitura do ``_payload_tenders``: com linhas de pagamento, a soma das
    linhas ``account``; sem elas, a venda inteira quando o método é ``account``.
    """
    raw = [t for t in (payload.get("payment_tenders") or []) if isinstance(t, dict)]
    if raw:
        return sum(
            max(0, _int_q(t.get("amount_q")))
            for t in raw
            if _normalize_payment_method(t.get("method")) == "account"
        )
    if _normalize_payment_method(payload.get("payment_method") or "cash") == "account":
        return max(0, int(total_q or 0))
    return 0


def _house_account_excess(payload: dict, *, total_q: int):
    """A venda em conta passa do limite do cliente? ``AccountLimitExcess`` ou ``None``.

    Só pergunta quando há algo indo para a conta de um cliente elegível; o
    porteiro da elegibilidade continua sendo ``_require_house_account_if_on_account``.
    """
    charge_q = _payload_account_charge_q(payload, total_q=total_q)
    if charge_q <= 0:
        return None
    from shopman.shop.services import house_account

    customer_ref = str(payload.get("customer_ref") or "").strip()
    if not house_account.is_eligible(customer_ref):
        return None
    return house_account.over_limit(customer_ref, charge_q)


def validate_manager_approval(payload: dict, *, operator_username: str, channel_ref: str | None = None):
    """O desafio gerencial do desconto. Devolve o ``User`` que assinou, ou ``None``.

    Devolve, e não apenas valida, porque **quem assina a linha é o aprovador
    verificado** — nunca o nome que veio no corpo. Ver ``build_session_ops``: era de lá
    que o carimbo saía, lendo ``manager_approval.username`` sem nenhuma verificação.

    Delega ao ``validate_manager_override``, que é a versão madura do MESMO desafio:
    aceita crachá **ou** usuário+PIN e devolve o usuário verificado. Eram dois validadores para uma regra só, e o de desconto era o
    atrasado — pedia PIN mesmo de quem estava com o crachá na mão.

    ``None`` quando não houve motivo para desafio: sem desafio não há assinatura, e é
    justamente esse o caso em que o carimbo era fabricado.
    """
    threshold_q = discount_approval_threshold_q()
    discount_q = _payload_discount_q(payload)
    account_excess = _house_account_excess(payload, total_q=_payload_total_q(payload))
    over_plan = _payload_over_plan(payload, channel_ref=channel_ref)
    reasons = _approval_reasons(
        discount_q=discount_q, threshold_q=threshold_q, account_excess=account_excess, over_plan=over_plan,
    )
    if not reasons:
        return None
    # A assinatura vale para o RETRATO que o gerente viu (EXCELENCIA-PDV F1, #2558).
    # Antes a tela guardava usuário e PIN no carrinho e os reenviava em todo
    # fechamento; o servidor conferia só a credencial, e na venda PDV-261116-U44 a
    # Joyce aprovou R$ 6,00 e o livro saiu "approved_by=joyce" com R$ 30,00. Agora
    # o PIN é conferido UMA vez, no diálogo, e o que sai de lá é um carimbo
    # assinado (``issue_sale_approval``) preso ao operador, à comanda e aos números
    # que o diálogo mostrou. Aqui ele é resgatado uma vez só, e qualquer diferença
    # entre o assinado e o que a venda tem agora é recusa.
    approval = payload.get("manager_approval") if isinstance(payload.get("manager_approval"), dict) else {}
    token = str(approval.get("token") or "").strip()
    if not token:
        raise PosIntentError(
            code="manager_approval_required",
            message=(
                f"A encomenda passa do plano ({_over_plan_numbers(over_plan)}). Só o gerente libera."
                if reasons == ["preorder_over_plan"]
                else "Esta venda exige aprovação gerencial."
            ),
            field="manager_approval",
            focus="approval",
            recovery="Peça a um gerente autorizado para aprovar com o crachá ou o PIN antes de validar.",
        )
    approver = _redeem_sale_approval(
        token,
        operator_username=operator_username,
        snapshot=SaleApprovalScope(
            tab_ref=_payload_tab_ref(payload),
            discount_q=discount_q if "discount_over_threshold" in reasons else 0,
            account_over_q=account_excess.over_q if account_excess is not None else 0,
            over_plan=over_plan_scope(over_plan),
        ),
        client_request_id=_payload_client_request_id(payload),
        max_age_s=_sale_approval_max_age_s(payload),
    )
    logger.info(
        "pos_manager_approval operator=%s approved_by=%s discount_q=%s reasons=%s account_over_q=%s over_plan=%s",
        operator_username,
        approver.get_username(),
        discount_q,
        ",".join(reasons),
        account_excess.over_q if account_excess is not None else 0,
        over_plan_scope(over_plan),
    )
    return approver


#: O carimbo da aprovação de venda: assinado com a SECRET_KEY, com prazo curto.
_SALE_APPROVAL_SALT = "shopman.pos.sale-approval"
#: O diálogo do gerente sobe ANTES da maquininha e do "Recebi o Pix"; quinze
#: minutos cobrem a cobrança mais lenta sem deixar o carimbo valendo pelo turno.
SALE_APPROVAL_MAX_AGE_S = 15 * 60


@dataclass(frozen=True)
class SaleApprovalScope:
    """O que o gerente viu no diálogo e assinou: a comanda e os números.

    ``discount_q`` é o desconto manual (linha + venda) quando o desconto chamou o
    gerente; ``account_over_q`` é quanto a conta na casa passa do limite quando
    foi ela; ``over_plan`` são as linhas da encomenda acima do plano da data
    (``over_plan_scope``), com os dois números que o gerente viu. Zero (ou vazio)
    no gatilho que não houve.
    """

    tab_ref: str = ""
    discount_q: int = 0
    account_over_q: int = 0
    over_plan: tuple[tuple[str, str, str, str, str], ...] = ()

    @classmethod
    def from_request(cls, raw) -> SaleApprovalScope:
        raw = raw if isinstance(raw, dict) else {}
        tab = str(raw.get("tab_ref") or "").strip()
        return cls(
            tab_ref=normalize_tab_ref(tab) if tab else "",
            discount_q=max(0, _int_q(raw.get("discount_q"))),
            account_over_q=max(0, _int_q(raw.get("account_over_q"))),
            over_plan=over_plan_scope(raw.get("over_plan") if isinstance(raw.get("over_plan"), list) else ()),
        )


def _sale_approval_refused(recovery: str) -> PosIntentError:
    return PosIntentError(
        code="manager_approval_invalid",
        message="A aprovação do gerente não vale para esta venda.",
        field="manager_approval",
        focus="approval",
        recovery=recovery,
    )


def issue_sale_approval(approver, *, operator_username: str, scope: SaleApprovalScope, note: str = "") -> str:
    """O carimbo que o diálogo do gerente devolve no lugar do PIN.

    Só é emitido DEPOIS de ``validate_manager_override`` aprovar a credencial. Vale
    para um operador, uma comanda (ou a venda de balcão sem comanda) e os números
    que o diálogo mostrou; o ``nonce`` faz dele uso único (``_redeem_sale_approval``).

    ``note`` é o motivo que o gerente escreveu no diálogo ao liberar a encomenda
    acima do plano (#3688). Viaja assinado, junto da credencial que o conferiu, e
    só existe quando o carimbo libera linhas acima do plano.
    """
    import secrets

    from django.core import signing

    return signing.dumps(
        {
            "u": approver.get_username(),
            "o": _bare_username(operator_username),
            "t": scope.tab_ref,
            "d": int(scope.discount_q),
            "a": int(scope.account_over_q),
            "p": [list(line) for line in scope.over_plan],
            "m": over_plan_note(note) if scope.over_plan else "",
            "n": secrets.token_urlsafe(16),
        },
        salt=_SALE_APPROVAL_SALT,
    )


#: O motivo da liberação acima do plano é uma linha de texto livre (#3688).
OVER_PLAN_NOTE_MAX = 200


def over_plan_note(raw) -> str:
    """O motivo que o gerente escreveu, numa linha só e com no máximo ``OVER_PLAN_NOTE_MAX`` caracteres.

    Só texto vale: outro tipo vira ``""`` (nunca a representação dele, que seria um
    porquê que ninguém escreveu). O que passa do tamanho é cortado, não recusado:
    o motivo é opcional e não pode barrar a liberação.
    """
    if not isinstance(raw, str):
        return ""
    return " ".join(raw.split())[:OVER_PLAN_NOTE_MAX].strip()


def sale_approval_note(payload: dict) -> str:
    """O motivo assinado no carimbo desta venda, ou ``""``.

    Só se lê DEPOIS de ``validate_manager_approval`` resgatar o carimbo, que já
    conferiu assinatura, prazo, operador e números. O corpo da venda não tem campo
    de motivo: o que vale é o que o gerente escreveu no diálogo e assinou.
    """
    from django.core import signing

    approval = payload.get("manager_approval") if isinstance(payload.get("manager_approval"), dict) else {}
    token = str(approval.get("token") or "").strip()
    if not token:
        return ""
    try:
        data = signing.loads(token, salt=_SALE_APPROVAL_SALT)
    except signing.BadSignature:
        # O carimbo já passou por `validate_manager_approval`; não abrir aqui é defeito,
        # e a venda sai sem o motivo que o gerente assinou.
        logger.warning("pos.sale_approval_note_unreadable", exc_info=True)
        return ""
    return over_plan_note(data.get("m")) if isinstance(data, dict) else ""


def _sale_approval_max_age_s(payload: dict) -> int:
    """Quanto o carimbo vale nesta venda.

    A venda que ficou na fila sem conexão foi assinada online, antes de a rede
    cair, e chega ao servidor quando a fila sincroniza: vale a janela da própria
    venda sem conexão (``pos_offline_sale.MAX_AGE``), que já é a régua de quanto
    tempo uma cobrança na fila continua valendo. As demais, quinze minutos.
    """
    from shopman.shop.services import pos_offline_sale

    if pos_offline_sale.pricing_instant(payload) is not None:
        return int(pos_offline_sale.MAX_AGE.total_seconds())
    return SALE_APPROVAL_MAX_AGE_S


def _redeem_sale_approval(
    token: str,
    *,
    operator_username: str,
    snapshot: SaleApprovalScope,
    client_request_id: str,
    max_age_s: int = SALE_APPROVAL_MAX_AGE_S,
):
    """Confere o carimbo contra a venda de agora e o gasta. Devolve o gerente.

    Uso único com uma exceção deliberada: a MESMA venda (mesmo
    ``client_request_id``) pode reapresentá-lo. A fila sem conexão reenvia o
    fechamento com a mesma chave, e uma recusa da maquininha devolve o operador ao
    mesmo "Concluir"; nos dois casos é a mesma venda, com os mesmos números (que
    continuam conferidos). Venda nova, com chave nova, pede o gerente de novo.
    """
    from django.contrib.auth import get_user_model
    from django.core import signing
    from django.core.cache import cache

    try:
        data = signing.loads(token, salt=_SALE_APPROVAL_SALT, max_age=max_age_s)
    except signing.SignatureExpired as exc:
        raise _sale_approval_refused("A aprovação do gerente expirou. Peça a aprovação de novo.") from exc
    except signing.BadSignature as exc:
        raise _sale_approval_refused("Peça a aprovação do gerente de novo.") from exc
    if not isinstance(data, dict):
        raise _sale_approval_refused("Peça a aprovação do gerente de novo.")

    if str(data.get("o") or "") != _bare_username(operator_username):
        raise _sale_approval_refused("A aprovação foi dada a outro operador. Peça a aprovação de novo.")
    if str(data.get("t") or "") != snapshot.tab_ref:
        raise _sale_approval_refused("A aprovação foi dada a outra comanda. Peça a aprovação de novo.")
    signed_discount_q = int(data.get("d") or 0)
    if signed_discount_q != snapshot.discount_q:
        raise _sale_approval_refused(
            f"O gerente aprovou desconto de R$ {format_money(signed_discount_q)} e a venda tem "
            f"R$ {format_money(snapshot.discount_q)}. Peça a aprovação do novo valor."
        )
    signed_over_q = int(data.get("a") or 0)
    if signed_over_q != snapshot.account_over_q:
        raise _sale_approval_refused(
            f"O gerente aprovou passar o limite da conta em R$ {format_money(signed_over_q)} e a venda passa "
            f"R$ {format_money(snapshot.account_over_q)}. Peça a aprovação do novo valor."
        )
    signed_plan = tuple(tuple(str(part) for part in line) for line in (data.get("p") or ()) if isinstance(line, list))
    if signed_plan != snapshot.over_plan:
        raise _sale_approval_refused(_over_plan_recovery(signed_plan, snapshot.over_plan))

    # O gerente continua podendo assinar AGORA: desligado ou sem a permissão
    # depois do diálogo, o carimbo dele não vale mais.
    user_model = get_user_model()
    approver = user_model.objects.filter(username=str(data.get("u") or ""), is_active=True, is_staff=True).first()
    if approver is None or not approver.has_perm("cashman.adjust_shift"):
        raise _sale_approval_refused("Este gerente não pode mais autorizar. Peça a outro gerente.")

    key = f"pos:sale-approval:{data.get('n')}"
    owner = client_request_id or "-"
    if not cache.add(key, owner, timeout=max_age_s + 60):
        if not client_request_id or cache.get(key) != client_request_id:
            raise _sale_approval_refused("Esta aprovação já foi usada em outra venda. Peça a aprovação de novo.")
    return approver


def _over_plan_numbers(lines) -> str:
    """``Baguette: 200 pedidas, 22 planejadas para 17/11`` por linha acima do plano."""
    from datetime import date as _date

    parts = []
    for line in lines or ():
        try:
            day = _date.fromisoformat(str(line.get("date") or "")).strftime("%d/%m")
        except ValueError:
            day = ""
        planned, unclaimed = line.get("planned_qty"), line.get("unclaimed_qty")
        # O segundo número só quando o próprio lote já tem parte prometida a outra
        # encomenda: é contra o que sobra dele que se mede (nunca a vitrine de hoje).
        extra = (
            f" ({_qty_display(unclaimed)} ainda sem encomenda)"
            if _scope_qty(unclaimed) != _scope_qty(planned)
            else ""
        )
        parts.append(
            f"{line.get('name') or line.get('sku')}: {_qty_display(line.get('requested_qty'))} pedidas, "
            f"{_qty_display(planned)} planejadas{f' para {day}' if day else ''}{extra}"
        )
    return "; ".join(parts)


def _over_plan_recovery(signed, current) -> str:
    """Por que a liberação da encomenda acima do plano não vale mais, com os números."""
    def numbers(lines) -> str:
        return "; ".join(
            f"{_qty_display(requested)} pedidas, {_qty_display(planned)} planejadas"
            for _day, _sku, requested, planned, _free in lines
        )

    if not current:
        return "A encomenda não passa mais do plano. Peça a aprovação de novo."
    if not signed:
        return f"A encomenda passa do plano ({numbers(current)}). Peça ao gerente para liberar."
    return (
        f"O gerente liberou {numbers(signed)} e a encomenda agora tem {numbers(current)}. "
        "Peça a liberação de novo."
    )


#: A assinatura do gerente que não conferiu: o fato e o próximo passo (#2667).
MANAGER_PIN_REFUSED = "O PIN não confere com o gerente escolhido. Digite de novo."
MANAGER_BADGE_REFUSED = "Este crachá não é de um gerente. Passe o crachá de um gerente ou digite o PIN."
#: O passo seguinte pela porta usada (as frases aprovadas na #2691).
MANAGER_PIN_RECOVERY = "Confira o gerente e digite o PIN de novo."
MANAGER_BADGE_RECOVERY = "Passe o crachá de novo, ou escolha o gerente e digite o PIN."


def validate_manager_override(
    approval: dict | None,
    *,
    operator_username: str,
    action: str,
    message: str = "Esta operação exige aprovação gerencial.",
    recovery_required: str = "Peça a um gerente autorizado para aprovar com o crachá ou o PIN.",
    recovery_invalid: str | None = None,
):
    """Gate an exceptional POS operation behind the manager PIN challenge.

    Cancelar uma venda fechada é exceção auditada (anti-fraude), não fluxo do
    operador: exige o mesmo desafio de PIN gerencial do desconto acima do teto
    (``cashman.adjust_shift``), sempre — não há limiar.

    Devolve o ``User`` AUTORIZADO, e é ele que vai para o ``approved_by`` da
    linha do livro. Antes o validador conferia username+PIN+permissão e jogava o
    User fora; quem persistia era uma segunda consulta pelo mesmo username,
    exigindo só ``is_active + is_staff`` — sem re-checar ``adjust_shift``.
    Validar A e persistir B dá o mesmo resultado enquanto os dois momentos ficam
    na mesma request, e vira buraco pronto no primeiro refactor que os separar.
    """
    approval = approval or {}
    username = str(approval.get("username") or "").strip()
    pin = str(approval.get("pin") or "")
    # O crachá é a segunda porta do MESMO desafio. Ver `_verify_manager_badge`.
    badge = str(approval.get("badge") or "").strip()

    if not badge and (not username or not pin):
        raise PosIntentError(
            code="manager_approval_required",
            message=message,
            field="manager_approval",
            focus="approval",
            recovery=recovery_required,
        )
    # O gerente que opera pode assinar, com o PIN ou o crachá dele (dono,
    # 28/10/2026; ver `_verify_manager_pin`).
    approver = _verify_manager_badge(badge) if badge else _verify_manager_pin(username, pin)
    if approver is None:
        # O fato e o próximo passo, pela porta que o gerente usou (#2667): "Aprovação
        # gerencial inválida." era jargão sem saída, e o Gestor mostra só esta frase.
        raise PosIntentError(
            code="manager_approval_invalid",
            message=MANAGER_BADGE_REFUSED if badge else MANAGER_PIN_REFUSED,
            field="manager_approval",
            focus="approval",
            recovery=recovery_invalid or (MANAGER_BADGE_RECOVERY if badge else MANAGER_PIN_RECOVERY),
        )
    # Quem assina é o APROVADOR resolvido, não o que veio no corpo: com crachá o
    # `username` chega vazio, e a linha de auditoria saía `approved_by=` em
    # branco — justamente a informação pela qual ela existe. Mesmo erro que o
    # cancelamento tinha ao persistir a assinatura; este ficou no log e passou.
    logger.info(
        "pos_manager_override action=%s operator=%s approved_by=%s via=%s self_signed=%s",
        action,
        operator_username,
        approver.get_username(),
        "badge" if badge else "pin",
        _bare_username(operator_username) == approver.get_username(),
    )
    return approver


def _replace_session_ops(
    session: Session, payload: dict, operator_username: str, *, approved_by: str = "", approval_note: str = "",
) -> list[dict]:
    """Build ops that replace mutable POS payload fields on an existing session.

    A identidade das linhas atravessa o remove+readd porque ela vem no PAYLOAD
    (ver ``build_session_ops``), e não de um palpite feito aqui. Enquanto a linha
    era identificada pelo SKU, este método adivinhava qual linha nova era qual
    linha velha casando os SKUs — o que só funcionava com uma linha por SKU e
    quebrava calado assim que houvesse duas.
    """
    from shopman.shop.services.pos_intent import pos_line_author, stamp_line_authorship

    # A autoria por linha nasce aqui, antes do remove+readd: é o único ponto por
    # onde salvar, fechar e editar encomenda passam com a sessão anterior em mãos.
    stamp_line_authorship(
        payload.get("items") or [],
        previous_items=session.items or [],
        author=pos_line_author(operator_username),
        at=timezone.now().isoformat(),
    )
    ops = [
        {"op": "remove_line", "line_id": item["line_id"]}
        for item in (session.items or [])
        if item.get("line_id")
    ]
    ops.extend([
        {"op": "set_data", "path": "customer", "value": {}},
        {"op": "set_data", "path": "payment", "value": {}},
        {"op": "set_data", "path": "fiscal", "value": {}},
        {"op": "set_data", "path": "receipt", "value": {}},
        {"op": "set_data", "path": "manual_discount", "value": {}},
        {"op": "set_data", "path": "client_request_id", "value": ""},
        {"op": "set_data", "path": "pos.client_request_id", "value": ""},
        {"op": "set_data", "path": "delivery_address", "value": ""},
        {"op": "set_data", "path": "delivery_address_structured", "value": {}},
        {"op": "set_data", "path": "delivery_date", "value": ""},
        {"op": "set_data", "path": "delivery_time_slot", "value": ""},
        {"op": "set_data", "path": "delivery_fee_q", "value": 0},
        {"op": "set_data", "path": "delivery_fee_override_q", "value": None},
        {"op": "set_data", "path": "order_notes", "value": ""},
        # O cupom tirado na tela sai da comanda: senão o motor o reaplicava no fechamento.
        {"op": "set_data", "path": "coupon_code", "value": ""},
    ])
    ops.extend(build_session_ops(payload, operator_username, approved_by=approved_by, approval_note=approval_note))
    return ops


def _inherit_sales_mode(channel_ref: str, payload: dict) -> dict:
    """Omitir o modo não apaga o contrato de uma comanda já marcada."""
    if not isinstance(payload, dict) or payload.get("sales_mode") is not None:
        return payload
    session = _payload_open_tab_session(channel_ref=channel_ref, payload=payload)
    mode = ((session.data or {}).get("pos") or {}).get("sales_mode") if session is not None else None
    return {**payload, "sales_mode": mode} if mode else payload


def _payload_fulfillment_type(payload: dict) -> str:
    value = str(payload.get("fulfillment_type") or "pickup").strip().lower()
    if value == "delivery":
        return "delivery"
    return "pickup"


def pay_at_pickup_other_day(payload: dict) -> bool:
    """A encomenda de OUTRO dia veio para pagar na retirada, sem cobrança agora?"""
    fulfillment_type = _payload_fulfillment_type(payload)
    return (
        fulfillment_type == "pickup"
        and _payload_payment_collection(payload, fulfillment_type) == "on_delivery"
        and _payload_commitment_date(payload) > timezone.localdate()
    )


def _refuse_pay_at_pickup_other_day(payload: dict) -> None:
    """Encomenda de outro dia não fica "Na retirada" (D-041, decisão 3: "KISS").

    Vale a regra de 28/08, "encomenda cobra antes". Na K16 os R$ 2.747,00 de 200
    baguetes entraram sem cobrança, pela Caixa sozinha. A tela não oferece mais a
    opção; aqui a recusa, para a regra não morar só na tela.
    """
    if not pay_at_pickup_other_day(payload):
        return
    raise PosIntentError(
        code="pay_at_pickup_other_day",
        message="Encomenda de outro dia cobra antes: não fica para pagar na retirada.",
        field="payment_collection",
        focus="payment",
        recovery="Escolha a forma de pagamento e receba agora.",
    )


def _payload_payment_collection(payload: dict, fulfillment_type: str) -> str:
    value = str(payload.get("payment_collection") or "terminal").strip().lower()
    if value == "on_delivery" and (
        fulfillment_type == "delivery"
        or (fulfillment_type == "pickup" and str(payload.get("sales_mode") or "").strip().lower() == "order")
    ):
        return "on_delivery"
    return "terminal"


def _payload_total_q(payload: dict) -> int:
    return max(0, _payload_subtotal_q(payload) - _payload_discount_q(payload) + _payload_delivery_fee_q(payload))


def _pix_payment_policy_error(payload: dict, *, total_q: int | None = None):
    """Return a structured provider-test refusal for this normalized POS intent."""
    from shopman.shop.services.pix_policy import (
        PixPaymentPolicyError,
        enforce_pix_test_amount_limit,
        pix_payment_constraint,
        reject_pix_in_mixed_payment,
    )

    if pix_payment_constraint() is None:
        return None

    current_total_q = _payload_total_q(payload) if total_q is None else int(total_q)
    requested = _normalize_payment_method(payload.get("payment_method") or "cash")
    raw_tenders = [
        tender
        for tender in (payload.get("payment_tenders") or [])
        if isinstance(tender, dict) and _int_q(tender.get("amount_q")) > 0
    ]
    contains_pix = requested == "pix" or any(
        _normalize_payment_method(tender.get("method")) == "pix" for tender in raw_tenders
    )
    mixed_pix = contains_pix and (
        requested == "mixed"
        or len(raw_tenders) > 1
        or (raw_tenders and any(_normalize_payment_method(t.get("method")) != "pix" for t in raw_tenders))
    )
    try:
        if mixed_pix:
            reject_pix_in_mixed_payment(current_amount_q=current_total_q)
        if contains_pix:
            enforce_pix_test_amount_limit(current_total_q)
    except PixPaymentPolicyError as exc:  # silêncio-deliberado: a recusa volta ao chamador como valor
        return exc
    return None


def _enforce_pix_payment_policy(payload: dict) -> None:
    exc = _pix_payment_policy_error(payload)
    if exc is None:
        return
    raise PosIntentError(
        code=exc.code,
        message=exc.message,
        field="payment_tenders" if exc.code == "pix_test_mixed_payment_unsupported" else "payment_method",
        focus="payment",
        status=422,
        recovery=(
            "Use Pix para o total inteiro ou remova Pix das formas combinadas."
            if exc.code == "pix_test_mixed_payment_unsupported"
            else "Troque a forma de pagamento ou ajuste os itens do pedido."
        ),
        context=exc.context,
    )


def pix_payment_policy_warning(
    payload: dict,
    *,
    total_q: int,
    payment_method: str,
    tenders: list[dict],
) -> dict | None:
    # ``payment_method``/``tenders`` document that this warning is based on the
    # same normalized review the operator sees.  The policy helper deliberately
    # rechecks the raw intent too, closing alternate API spellings.
    del payment_method, tenders
    exc = _pix_payment_policy_error(payload, total_q=total_q)
    if exc is None:
        return None
    return {
        "code": exc.code,
        "field": "payment_tenders" if exc.code == "pix_test_mixed_payment_unsupported" else "payment_method",
        "message": exc.message,
        "context": exc.context,
    }


def _payload_subtotal_q(payload: dict) -> int:
    subtotal_q = 0
    for item in payload.get("items", []):
        try:
            # A linha partida pelo rateio tem o total do grupo carimbado pelo
            # motor (#3327): qty × unitário não representa o centavo da parte.
            if item.get("line_total_q") is not None:
                subtotal_q += int(item["line_total_q"])
            else:
                subtotal_q += monetary_mult(Decimal(_line_qty(item)), int(item.get("unit_price_q", 0)))
        except (TypeError, ValueError):
            # A linha sai do subtotal: a venda soma menos do que o operador vê.
            logger.warning("pos.line_total_unreadable sku=%s", item.get("sku"), exc_info=True)
            continue
    return max(0, subtotal_q)


def _line_qty(item: dict) -> Decimal | int:
    """A quantidade da linha sem truncar: ``int`` na venda por unidade, ``Decimal`` na pesada.

    O PDV somava ``int(qty) × preço`` em seis lugares. Com a venda por peso isso
    virava zero (0,312 kg → 0) e a review prometia R$ 0,00 por um queijo de
    R$ 28,05. A conta com fração é a do kernel: ``monetary_mult``, meio para cima.
    """
    try:
        qty = Decimal(str(item.get("qty", 1)))
    except (InvalidOperation, TypeError, ValueError):
        # A linha com quantidade ilegível vale zero na conta do balcão: o PDV
        # mandou lixo, e a venda soma menos do que o operador vê.
        logger.warning("pos.line_qty_unreadable sku=%s raw=%r", item.get("sku"), item.get("qty"))
        return 0
    if not qty.is_finite():
        return 0
    return int(qty) if qty == qty.to_integral_value() else qty


def _refuse_invalid_coupon(payload: dict, *, channel_ref: str) -> None:
    """O cupom do balcão passa pelas MESMAS portas do cupom da loja (``cart.check_coupon``).

    Decisão conservadora (15/12, lote L5): o cupom da loja vale no balcão com as
    mesmas regras, e a promoção diz em que canais vale (``Promotion.channels``).
    Diferente da loja, a recusa diz o motivo: quem digita é o operador logado, e
    o motivo é o que ele repete ao cliente. Recusa antes de qualquer escrita.
    """
    code = str(payload.get("coupon_code") or "").strip()
    if not code:
        return
    from shopman.shop.services.cart import CouponRejected, check_coupon

    try:
        check_coupon(code=code, channel_ref=channel_ref, customer=_coupon_customer(payload))
    except CouponRejected as exc:
        message, recovery = _COUPON_REFUSALS.get(exc.code, _COUPON_REFUSALS["invalid_coupon"])
        raise PosIntentError(
            code=exc.code,
            message=message.format(code=code),
            field="coupon_code",
            focus="payment",
            recovery=recovery,
        ) from None


#: Por porta do cupom: o que aconteceu e o que fazer. ``{code}`` é o cupom digitado.
_COUPON_REFUSALS: dict[str, tuple[str, str]] = {
    "invalid_coupon": (
        "O cupom {code} não existe ou está desativado.",
        "Confira o código com o cliente ou tire o cupom para seguir.",
    ),
    "coupon_exhausted": (
        "O cupom {code} já foi usado o número de vezes que ele permite.",
        "Tire o cupom para seguir com a venda.",
    ),
    "coupon_expired": (
        "O cupom {code} está fora da validade.",
        "Tire o cupom para seguir com a venda.",
    ),
    "coupon_wrong_channel": (
        "O cupom {code} não vale no balcão: a promoção dele é de outro canal.",
        "Tire o cupom para seguir com a venda.",
    ),
    "coupon_not_eligible": (
        "O cupom {code} é só para alguns clientes, e esta venda não está no nome de um deles.",
        "Identifique o cliente da venda ou tire o cupom para seguir.",
    ),
}


def _coupon_customer(payload: dict):
    """O cliente da venda para o alvo do cupom: o cadastro escolhido, ou o do telefone."""
    ref = str(payload.get("customer_ref") or "").strip()
    if ref:
        try:
            from shopman.guestman.models import Customer
        except ImportError:  # silêncio-deliberado: sem guestman não há cadastro; o cupom vale como para visitante
            return None
        return Customer.objects.filter(ref=ref, is_active=True).first()
    return resolve_customer(str(payload.get("customer_phone") or "").strip())


def _coupon_review(payload: dict, session) -> tuple[dict | None, dict | None]:
    """O cupom na revisão: ``({code, discount_q}, aviso)``. O aviso é o do cupom que não descontou.

    O número é o do motor (a sonda, ou a comanda que já é este carrinho). Cupom que
    não desconta não é recusado: ele não é gasto (``lifecycle._record_coupon_use``
    só conta desconto maior que zero), e a tela diz por quê.
    """
    code = str(payload.get("coupon_code") or "").strip()
    if not code:
        return None, None
    pricing = payload.get(_ENGINE_COUPON_KEY)
    if not isinstance(pricing, dict) and session is not None and str((session.data or {}).get("coupon_code") or "") == code:
        pricing = (session.pricing or {}).get("coupon")
    pricing = pricing if isinstance(pricing, dict) else {}
    discount_q = _int_q(pricing.get("discount_q"))
    coupon = {"code": code, "discount_q": discount_q}
    if discount_q > 0:
        return coupon, None
    reason = str(pricing.get("reason") or "")
    if reason == "minimum":
        why = f"falta R$ {format_money(_int_q(pricing.get('missing_q')))} para a compra mínima dele"
    elif reason == "already_discounted":
        why = "os itens dele já têm desconto igual ou maior, e os descontos não se somam"
    elif reason == "fulfillment":
        why = "ele não vale para este tipo de pedido"
    elif reason == "customer":
        why = "ele é só para alguns clientes"
    else:
        why = "nenhum item desta venda entra nele"
    return coupon, {
        "code": "coupon_no_discount",
        "field": "coupon_code",
        "message": f"O cupom {code} não dá desconto nesta venda: {why}. Ele não será gasto; tire o cupom ou ajuste a venda.",
    }


def _refuse_priceless_items(payload: dict, *, channel) -> None:
    """O balcão não vende item sem preço no catálogo — e diz qual, antes do caixa.

    A mesma regra do validador de commit (``rules.validation.PricedItemsRule``),
    que vale para todo canal; aqui ela chega CEDO e com o nome do item, na review,
    em vez de virar um erro genérico do fechamento. O preço que conta é o do
    CATÁLOGO (o do navegador é só vitrine): um desconto de 100% não é preço zero,
    é desconto, e passa pela régua do desconto.
    """
    from shopman.shop.handlers.pricing import OffermanPricingBackend

    backend = OffermanPricingBackend()
    items = payload.get("items") or []
    # Uma leitura para a sacola inteira, não uma por linha (ver `review_sale`).
    prices = backend.get_prices(
        [
            str(item.get("sku") or "")
            for item in items
            if isinstance(item, dict) and not _is_delivery_fee_item(item)
        ],
        channel,
        qty=Decimal(1),
    )
    for idx, item in enumerate(items):
        if not isinstance(item, dict) or _is_delivery_fee_item(item):
            continue
        sku = str(item.get("sku") or "")
        if int(prices.get(sku) or 0) > 0:
            continue
        name = str(item.get("name") or sku)
        raise PosIntentError(
            code="price_missing",
            message=f"{name} está sem preço no cadastro e não pode ser vendido.",
            field=f"items.{idx}",
            focus="cart",
            recovery="Cadastre o preço no catálogo. Para dar o item, use desconto de 100%.",
        )


def _ensure_resolved_prices(payload: dict) -> None:
    """A review nao pode prometer troco de um total que ela nao conseguiu somar.

    Com itens no payload e subtotal zerado, o preco nao foi resolvido (item sem
    unit_price_q e sem sessao para carimbar). Recusa clara, em vez de revisao
    que devolve total 0 e troco do valor inteiro entregue — o fechamento real
    precifica no kernel, e a tela mentiria para o operador.
    """
    if payload.get("items") and _payload_subtotal_q(payload) <= 0:
        raise PosIntentError(
            code="price_not_resolved",
            message="Não foi possível calcular o preço dos itens da venda.",
            field="items",
            focus="search",
            recovery="Reabra a comanda para o sistema reaplicar os preços de tabela.",
        )


def _payload_discount_q(payload: dict) -> int:
    discounts = _engine_manual_discounts(payload)
    return discounts["order_q"] + discounts["line_q"]


def _payload_applied_order_discount_q(payload: dict) -> int:
    """O desconto de PEDIDO que o motor (``ManualDiscountModifier``) aplicou."""
    return _engine_manual_discounts(payload)["order_q"]


def _normalize_line_discount(raw) -> dict:
    """O desconto manual de LINHA vindo do intent: ``percent`` ou ``fixed``.

    O tipo era ignorado e sobrescrito por ``"percent"`` literal — um desconto de
    R$ 2,00 chegava aqui e virava 2%. Agora ele atravessa, com a mesma convenção
    do desconto de pedido: ``value`` é percentual em ``percent`` e REAIS em
    ``fixed``.
    """
    if not isinstance(raw, dict):
        return {}
    try:
        value = float(raw.get("value") or 0)
    except (TypeError, ValueError):
        # O desconto que o operador deu não se lê: a linha sai a preço cheio.
        logger.warning("pos.line_discount_unreadable raw=%r", raw.get("value"))
        return {}
    if value <= 0:
        return {}
    kind = str(raw.get("type") or "percent").strip().lower()
    if kind not in {"percent", "fixed"}:
        kind = "percent"
    reason = str(raw.get("reason") or "cortesia").strip()[:120] or "cortesia"
    return {"type": kind, "value": value, "reason": reason}


class _DiscardPricingProbe(Exception):
    """Desfaz a sessão descartável de ``_stamp_engine_prices``."""


_PRICING_PROBE_LINE = "pricing-probe-"
#: O cupom como o motor o aplicou na sonda (``session.pricing["coupon"]``).
_ENGINE_COUPON_KEY = "_engine_coupon"


def _stamp_engine_prices(
    payload: dict, *, channel: Channel, config: ChannelConfig, operator_username: str, pricing_policy: str = "",
) -> dict[int, dict]:
    """Venda SEM comanda: carimba no payload o preço que o MOTOR dá agora (P0-1).

    Com comanda, o kernel já precificou as linhas ao salvar, e
    ``_stamp_list_prices_from_session`` traz a etiqueta de lá. Sem comanda não
    havia sessão, e a revisão somava o preço da vitrine: no Happy Hour (ou na
    Xepa) a tela dizia R$ 12,00, o commit aplicava o desconto, selava R$ 7,20 e
    o pagamento era reescrito calado (troco que ninguém deu, maquininha acima
    da nota).

    O remédio é perguntar ao mesmo motor: as linhas passam por
    ``modify_session`` numa sessão descartável (savepoint desfeito), com os
    mesmos ops do fechamento, e cada linha volta com o preço pós-desconto
    automático (``unit_price_q``) e a etiqueta (``list_price_q``), exatamente o
    que a linha de uma comanda carrega. Os descontos MANUAIS ficam fora desta
    sonda de propósito: ela carimba o preço ANTES deles (o subtotal da revisão),
    e quem os aplica é ``_stamp_engine_manual_discounts``, com o mesmo motor.

    Recusa do Orderman na sonda não vira recusa aqui: o fechamento passa pelo
    mesmo caminho e recusa com a frase da regra; a revisão segue com o que tem.

    Devolve a linha do motor por ÍNDICE do payload (vazio quando a sonda não
    precificou), para a revisão dizer à tela o que cada linha cobra e por quê.
    """
    items = payload.get("items") or []
    stamped: dict[int, dict] = {}
    if not any(isinstance(item, dict) and not _is_delivery_fee_item(item) for item in items):
        return stamped
    probe = copy.deepcopy(payload)
    probe.pop("manual_discount", None)
    _stamp_discounts_left_to_the_save(probe)
    for index, item in enumerate(probe.get("items") or []):
        if isinstance(item, dict):
            item.pop("discount", None)
            item["line_id"] = f"{_PRICING_PROBE_LINE}{index}"
    probed = _run_pricing_probe(
        probe, channel=channel, config=config, operator_username=operator_username, pricing_policy=pricing_policy,
    )
    if probed is None:
        return stamped
    if payload.get("coupon_code"):
        # O que o motor fez com o cupom (e, zerado, o ``reason``): a revisão mostra.
        payload[_ENGINE_COUPON_KEY] = copy.deepcopy((probed[1] or {}).get("coupon") or {})
    # A sonda pode ter partido a linha no rateio do desconto fixo (#3327); a
    # revisão compra o grupo inteiro, e o total dele é o que fecha o centavo.
    from shopman.shop.discount_spread import merged_for_display, split_siblings

    priced = {str(line.get("line_id") or ""): line for line in merged_for_display(probed[0])}
    for index, item in enumerate(items):
        if not isinstance(item, dict) or _is_delivery_fee_item(item):
            continue
        probe_id = f"{_PRICING_PROBE_LINE}{index}"
        line = priced.get(probe_id)
        if not line:
            continue
        price_q = _int_q(line.get("unit_price_q"))
        if price_q <= 0:
            continue
        item["unit_price_q"] = price_q
        item["list_price_q"] = _int_q((line.get("meta") or {}).get("_list_q")) or price_q
        if split_siblings(probed[0], probe_id):
            item["line_total_q"] = _int_q(line.get("line_total_q")) or monetary_mult(
                Decimal(str(_line_qty(item))), price_q
            )
        else:
            item.pop("line_total_q", None)
        stamped[index] = line
    return stamped


def _stamp_tab_engine_prices(
    payload: dict, session, *, channel: Channel, config: ChannelConfig, operator_username: str,
) -> dict[int, dict]:
    """Comanda: o preço de cada linha é o do MOTOR, nunca o que o corpo declarou.

    Duas contas dependem disso, e as duas erravam quando o preço vinha do navegador.

    - O total da comanda (beta test de 05/11/2026, P0). O PDV manda a etiqueta
      em ``unit_price_q``, e ``_stamp_list_prices_from_session`` só preenche o
      que falta. Com promoção automática no ar (Semana do Pão −15%), a revisão
      somava a etiqueta (R$ 18,00), o selo do fechamento conferia contra o motor
      (R$ 15,30) e recusava com "O total mudou" em toda tentativa: a comanda não
      fechava nunca.
    - O portão do gerente. Ele mede o desconto de linha como ``subtotal - o que o
      motor cobra`` (``_stamp_engine_manual_discounts``). Um corpo com R$ 4,00
      num pão de R$ 12,00 em cortesia de 100% media R$ 4,00 de desconto, abaixo
      do limite, e a venda saía de graça sem gerente (auditoria de 03/11/2026).

    O remédio é o mesmo da venda sem comanda (``_stamp_engine_prices``), com a
    política de preço da comanda: cada linha vale o preço do motor ANTES do
    desconto manual (promoção, Xepa e grupo do cliente já aplicados). Quando a
    comanda gravada já é este carrinho e nenhum manual venceu linha, o preço sai
    da própria sessão, sem sonda (``_stamp_tab_prices_from_engine_lines``). A
    venda feita sem conexão não passa por aqui: nela vale o cobrado (decisão D,
    10/10/2026).
    """
    if session is None:
        return {}
    if _session_prices_payload(session, payload) and _stamp_tab_prices_from_engine_lines(payload, session):
        # A revisão também restaura a linha quando o último desconto foi removido.
        # A linha partida pelo rateio volta inteira (#3327): a tela e a revisão
        # compram 3 Croissants, não 2 + 1.
        from shopman.shop.discount_spread import merged_for_display

        lines = {
            str(line.get("line_id") or ""): line
            for line in merged_for_display(session.items or [])
        }
        return {
            index: {
                **copy.deepcopy(lines[str(item.get("line_id") or "")]),
                "unit_price_q": item["unit_price_q"],
            }
            for index, item in enumerate(payload.get("items") or [])
            if isinstance(item, dict) and not _is_delivery_fee_item(item)
        }
    return _stamp_engine_prices(
        payload, channel=channel, config=config, operator_username=operator_username,
        pricing_policy=getattr(session, "pricing_policy", "") or "",
    )


def _stamp_tab_prices_from_engine_lines(payload: dict, session) -> bool:
    """O preço antes do desconto manual, lido da comanda que JÁ é este carrinho.

    A última gravação passou pelo motor com estas linhas e estes descontos. Onde o
    desconto manual não venceu a linha, o preço antes dele é a etiqueta menos o
    desconto automático vencedor (``meta._disc``, de linha ou a fatia do fixo de
    pedido), ou a própria etiqueta.
    Onde o manual venceu, o automático que perdeu não fica gravado em lugar
    nenhum: devolve ``False`` e quem responde é a sonda do motor.
    """
    from shopman.shop.discount_spread import merged_for_display, split_siblings

    # Origem e parte são uma linha só (#3327): a parte não casa com o payload, e
    # ler só a origem prometia o total de 2 das 3 unidades.
    lines = {
        str(line.get("line_id") or ""): line
        for line in merged_for_display(session.items or [])
        if isinstance(line, dict)
    }
    prices: dict[int, int] = {}
    for index, item in enumerate(payload.get("items") or []):
        if not isinstance(item, dict) or _is_delivery_fee_item(item):
            continue
        line = lines.get(str(item.get("line_id") or ""))
        if line is None:
            return False
        meta = line.get("meta") or {}
        list_q = _int_q(meta.get("_list_q"))
        if list_q <= 0:
            return False
        disc = meta.get("_disc") if isinstance(meta.get("_disc"), dict) else {}
        if disc.get("type") == "manual":
            return False
        # A fatia do fixo de pedido (promoção ou cupom de valor fixo, ``scope``
        # "order") também é preço do motor: o rateio já a tirou do unitário da
        # linha, e a revisão só subtrai à parte o desconto MANUAL de pedido.
        # Devolver a etiqueta aqui prometia o preço cheio e o selo do fechamento
        # recusava com "O total mudou" (#3244). ``amount_q`` é por unidade nos dois.
        prices[index] = max(0, list_q - _int_q(disc.get("amount_q")))
    items = payload.get("items") or []
    for index, price_q in prices.items():
        line = lines[str(items[index].get("line_id"))]
        items[index]["unit_price_q"] = price_q
        items[index]["list_price_q"] = _int_q((line.get("meta") or {}).get("_list_q"))
        # Só a linha partida manda o total do grupo (#3327): 2 a R$ 11,33 + 1 a
        # R$ 11,34 = R$ 34,00, não 3 × R$ 11,33. Nas demais, o total da sessão
        # pode ser o PÓS-desconto de pedido e não o preço da linha do payload.
        if split_siblings(session.items or [], str(items[index].get("line_id") or "")):
            items[index]["line_total_q"] = _int_q(line.get("line_total_q")) or monetary_mult(
                Decimal(str(_line_qty(items[index]))), price_q
            )
        else:
            items[index].pop("line_total_q", None)
    return True


def _run_pricing_probe(
    probe: dict, *, channel: Channel, config: ChannelConfig, operator_username: str, pricing_policy: str = "",
) -> tuple[list[dict], dict] | None:
    """Passa ``probe`` pelo motor numa sessão descartável e devolve (linhas, pricing).

    As mesmas operações do fechamento (``build_session_ops``), num savepoint que é
    desfeito no fim. ``pricing_policy`` repete a da comanda quando ela não é a
    padrão (a comanda da edição de encomenda cobra o vendido).

    Recusa do Orderman na sonda não vira recusa aqui (``None``): o fechamento
    passa pelo mesmo caminho e recusa com a frase da regra.
    """
    from shopman.orderman.exceptions import SessionError

    probed: tuple[list[dict], dict] | None = None
    try:
        with transaction.atomic():
            session = _create_direct_checkout_session(
                channel_ref=channel.ref, payload=probe, operator_username=operator_username,
            )
            if pricing_policy and pricing_policy != session.pricing_policy:
                Session.objects.filter(pk=session.pk).update(pricing_policy=pricing_policy)
                session.pricing_policy = pricing_policy
            session = session_service.modify_session(
                session_key=session.session_key,
                channel_ref=channel.ref,
                ops=build_session_ops(probe, operator_username),
                ctx={"actor": f"pos:{operator_username}"},
                channel_config=config.to_dict(),
            )
            probed = (copy.deepcopy(session.items or []), copy.deepcopy(session.pricing or {}))
            raise _DiscardPricingProbe
    except _DiscardPricingProbe:  # silêncio-deliberado: é o desfazer da sonda, não um erro
        pass
    except (OrderValidationError, OrderCommitError, SessionError):
        logger.info("pos_pricing_probe_refused channel=%s", channel.ref, exc_info=True)
        return None
    return probed


def _stamp_list_prices_from_session(payload: dict, session) -> None:
    """Carimba no payload o preço de ETIQUETA que a sessão guarda, por SKU.

    O ``meta._list_q`` é escrito pelos modifiers de pricing e é a mesma fonte que
    o "maior desconto ganha" consulta. Vindo da sessão, não do navegador, a
    review mede o desconto de linha contra o mesmo número que o kernel — e o
    campo do intent fica sendo só o fallback da venda sem comanda.
    """
    if session is None:
        return
    # O preco de referencia da sessao: o _list_q que o kernel carimba, ou —
    # antes do carimbo (comanda salva direto no balcao) — o proprio
    # unit_price_q da linha, que e o preco que a tela mostrou.
    price_by_sku: dict[str, int] = {}
    for item in (session.items or []):
        sku = str(item.get("sku") or "")
        if not sku:
            continue
        list_q = _int_q((item.get("meta") or {}).get("_list_q"))
        price_q = _int_q(item.get("unit_price_q"))
        price_by_sku[sku] = list_q or price_q
    if not price_by_sku:
        return
    for item in payload.get("items", []):
        sku = str(item.get("sku") or "")
        price_q = price_by_sku.get(sku)
        if not price_q:
            continue
        # So preenche o cobrado quando o payload nao declarou preco (o override
        # do operador viaja declarado e nao pode ser sobrescrito). A etiqueta
        # sempre e devolvida: e a regua do "maior desconto ganha".
        if _int_q(item.get("unit_price_q")) <= 0:
            item["unit_price_q"] = price_q
        item["list_price_q"] = price_q


def _payload_line_discounts_q(payload: dict) -> int:
    """Quanto os descontos manuais de LINHA tiram do subtotal, segundo o MOTOR.

    Não há conta aqui, e é de propósito (A3-1, laudo CORE-SOVEREIGNTY de
    18/10/2026). Esta função já foi uma segunda implementação do "maior desconto
    ganha" (``DiscountModifier``), e cada vez que as duas divergiam a venda
    pagava: primeiro foi R$ 1,02 de troco a mais (PDV-260826-V03), depois o
    arredondamento. O ``round`` do Python arredonda meio centavo para o PAR e o
    motor arredonda para CIMA, então um item de R$ 12,05 com 10% de cortesia
    revisava R$ 10,85, o motor cobrava R$ 10,84, e o selo do fechamento recusava
    a venda em toda tentativa (2.375 de 25.000 combinações divergiam). Quem
    decide o desconto é o motor, e esta leitura só devolve o que ele decidiu
    (``_stamp_engine_manual_discounts``).
    """
    return _engine_manual_discounts(payload)["line_q"]


#: Os descontos MANUAIS da venda como o motor os aplicou: ``line_q`` (o que os
#: descontos de linha tiraram do subtotal) e ``order_q`` (o desconto de pedido).
#: Carimbado no payload por ``_stamp_engine_manual_discounts``, como a taxa de
#: entrega e o canal, porque o payload é lido muitas vezes por request.
_ENGINE_DISCOUNTS_KEY = "_engine_manual_discounts"

_NO_MANUAL_DISCOUNT = {"line_q": 0, "order_q": 0}


def _engine_manual_discounts(payload: dict) -> dict:
    stamped = payload.get(_ENGINE_DISCOUNTS_KEY)
    if isinstance(stamped, dict):
        return stamped
    if not _payload_has_manual_discount(payload):
        return _NO_MANUAL_DISCOUNT
    # Falha gritando: somar o desconto sem o motor é a conta paralela que o A3-1
    # apagou, e devolver zero cobraria a mais em silêncio.
    raise RuntimeError(
        "Desconto manual sem o preço do motor: chame _stamp_engine_manual_discounts antes de somar a venda."
    )


def _payload_has_manual_discount(payload: dict) -> bool:
    if _payload_manual_discount(payload):
        return True
    return any(
        isinstance(item, dict) and not _is_delivery_fee_item(item) and _normalize_line_discount(item.get("discount"))
        for item in payload.get("items") or []
    )


def _stamp_discounts_left_to_the_save(payload: dict) -> None:
    """Gravar a comanda não pergunta o desconto ao motor: a própria gravação é o motor.

    O ``modify_session`` da gravação (e o da sonda de preço) aplica os descontos
    manuais nas linhas. O que o ``build_session_ops`` deriva do total
    (pagamento, troco, taxa de entrega) é provisório ali e é refeito no
    fechamento, que carimba o desconto do motor antes
    (``_stamp_engine_manual_discounts``).
    """
    payload[_ENGINE_DISCOUNTS_KEY] = dict(_NO_MANUAL_DISCOUNT)


def _stamp_engine_manual_discounts(
    payload: dict, *, channel: Channel, config: ChannelConfig, operator_username: str, session=None,
) -> dict[int, dict]:
    """Carimba no payload os descontos manuais como o MOTOR os aplica (A3-1).

    A revisão e o fechamento mostram e conferem o total do motor, não uma conta
    do PDV. Sem desconto manual nada muda e nada é consultado. Com desconto:

    - **Comanda que já é este carrinho** (``_session_prices_payload``): a última
      gravação passou pelo motor com exatamente estas linhas e estes descontos, e
      a resposta está na própria sessão. Nenhuma consulta a mais, e é o caso do
      ``tabs/save/?review=1`` e do fechamento de comanda.
    - **Fora disso** (venda sem comanda, carrinho diferente do gravado): a
      mesma sonda descartável de ``_stamp_engine_prices``, agora com os
      descontos manuais dentro.

    A mercadoria que o motor cobra é a soma das linhas dele; o desconto de pedido
    é o que o ``ManualDiscountModifier`` registrou; o de linha é o que sobra
    entre o subtotal do payload e o que o motor cobra. Por construção,
    ``subtotal - desconto + taxa`` é o total que o selo do fechamento confere.

    Devolve a linha do motor por ÍNDICE do payload, para a revisão dizer à tela
    o que cada linha cobra.
    """
    payload[_ENGINE_DISCOUNTS_KEY] = dict(_NO_MANUAL_DISCOUNT)
    if not _payload_has_manual_discount(payload):
        return {}
    items = payload.get("items") or []
    engine_by_index: dict[int, dict] = {}
    from shopman.shop.discount_spread import merged_for_display

    if session is not None and _session_prices_payload(session, payload):
        by_line_id = {
            str(line.get("line_id") or ""): line for line in merged_for_display(session.items or [])
        }
        for index, item in enumerate(items):
            if isinstance(item, dict) and not _is_delivery_fee_item(item):
                line = by_line_id.get(str(item.get("line_id") or ""))
                if line is not None:
                    engine_by_index[index] = copy.deepcopy(line)
        engine_items = session.items or []
        engine_pricing = session.pricing or {}
    else:
        probe = copy.deepcopy(payload)
        for index, item in enumerate(probe.get("items") or []):
            if isinstance(item, dict):
                item["line_id"] = f"{_PRICING_PROBE_LINE}{index}"
        probed = _run_pricing_probe(
            probe, channel=channel, config=config, operator_username=operator_username,
            pricing_policy=getattr(session, "pricing_policy", "") or "",
        )
        if probed is None:
            return {}
        engine_items, engine_pricing = probed
        by_line_id = {
            str(line.get("line_id") or ""): line for line in merged_for_display(engine_items)
        }
        for index, item in enumerate(items):
            line = by_line_id.get(f"{_PRICING_PROBE_LINE}{index}")
            if isinstance(item, dict) and line is not None:
                engine_by_index[index] = line
    goods = [item for item in items if isinstance(item, dict) and not _is_delivery_fee_item(item)]
    merchandise_q = sum(
        _int_q(line.get("line_total_q"))
        for line in engine_items
        if isinstance(line, dict) and not _is_delivery_fee_item(line)
    )
    order_q = _int_q((engine_pricing.get("manual_discount") or {}).get("total_discount_q"))
    line_q = _payload_subtotal_q({"items": goods}) - merchandise_q - order_q
    payload[_ENGINE_DISCOUNTS_KEY] = {"line_q": line_q, "order_q": order_q}
    if payload.get("coupon_code"):
        # Com o desconto manual o cupom pode perder (o maior desconto ganha): vale esta sonda.
        payload[_ENGINE_COUPON_KEY] = copy.deepcopy(engine_pricing.get("coupon") or {})
    # A taxa de entrega resolvida antes do carimbo mediu a mercadoria sem o
    # desconto do motor (o frete grátis é por valor de compra): resolve de novo.
    payload.pop(_DELIVERY_FEE_RESOLUTION_KEY, None)
    return engine_by_index


def _session_prices_payload(session, payload: dict) -> bool:
    """A comanda gravada É este carrinho, nos campos que mudam o preço?

    Mesmas linhas (identidade, produto, quantidade e desconto manual), o mesmo
    desconto de pedido, o mesmo recebimento e o mesmo cliente. Qualquer
    diferença manda a pergunta para a sonda: comparar a menos custaria uma
    revisão errada; comparar a mais só custa uma sonda.
    """

    def _discount_key(raw) -> tuple | None:
        discount = _normalize_line_discount(raw)
        return (discount["type"], float(discount["value"])) if discount else None

    from shopman.shop.discount_spread import merged_for_display

    # O carrinho guarda a linha partida pelo rateio; a tela compra a linha
    # inteira (#3327). Comparar a parte com o payload mandaria toda revisão de
    # comanda partida para a sonda e o total voltaria sem o centavo da parte.
    session_lines = {}
    for line in merged_for_display(session.items or []):
        if not isinstance(line, dict) or _is_delivery_fee_item(line):
            continue
        meta = line.get("meta") or {}
        session_lines[str(line.get("line_id") or "")] = (
            str(line.get("sku") or ""),
            Decimal(str(line.get("qty") or 0)),
            _discount_key(meta.get("manual_discount")),
        )
    payload_lines = {}
    for item in payload.get("items") or []:
        if not isinstance(item, dict) or _is_delivery_fee_item(item):
            continue
        payload_lines[str(item.get("line_id") or "")] = (
            str(item.get("sku") or ""),
            Decimal(str(_line_qty(item))),
            _discount_key(item.get("discount")),
        )
    if "" in payload_lines or payload_lines != session_lines:
        return False
    data = session.data or {}
    session_order_q = _int_q((data.get("manual_discount") or {}).get("discount_q"))
    if session_order_q != _int_q(_payload_manual_discount(payload).get("discount_q")):
        return False
    if str(data.get("coupon_code") or "") != str(payload.get("coupon_code") or ""):
        return False
    if str(data.get("fulfillment_type") or "") != _payload_fulfillment_type(payload):
        return False
    customer = data.get("customer") if isinstance(data.get("customer"), dict) else {}
    phone = str(payload.get("customer_phone") or "").strip()
    ref = str(payload.get("customer_ref") or "").strip()
    if phone and phone != str(customer.get("phone") or ""):
        return False
    if ref and ref != str(data.get("customer_ref") or ""):
        return False
    if not phone and not ref and data.get("customer_ref"):
        return False
    return True


def _payload_manual_discount(payload: dict) -> dict:
    manual_discount = payload.get("manual_discount") or {}
    if not isinstance(manual_discount, dict):
        return {}

    # O teto do desconto é a MERCADORIA: a taxa de entrega não entra na base do
    # percentual nem no limite do valor fixo. O kernel (``ManualDiscountModifier``)
    # já rateia só sobre mercadoria; medir aqui com a taxa dentro inflava o
    # desconto pedido e chamava o gerente por um valor que a venda não dá.
    subtotal_q = _payload_subtotal_q(
        {"items": [i for i in payload.get("items", []) if not _is_delivery_fee_item(i)]}
    )
    if subtotal_q <= 0:
        return {}

    type_ref = str(manual_discount.get("type") or "percent").strip().lower()
    if type_ref not in {"percent", "fixed"}:
        type_ref = "percent"

    value = _decimal_discount_value(manual_discount.get("value"))
    fallback_q = _int_q(manual_discount.get("discount_q"))
    if value > 0:
        if type_ref == "fixed":
            discount_q = int((value * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        else:
            discount_q = int((Decimal(subtotal_q) * value / Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    else:
        discount_q = fallback_q
        value = _decimal_discount_value(manual_discount.get("value") or 0)

    discount_q = min(subtotal_q, max(0, discount_q))
    if discount_q <= 0:
        return {}

    reason = str(manual_discount.get("reason") or "cortesia").strip()[:120] or "cortesia"
    return {
        "type": type_ref,
        "value": float(value) if value > 0 else manual_discount.get("value", 0),
        "discount_q": discount_q,
        "reason": reason,
    }


def _decimal_discount_value(value) -> Decimal:
    if isinstance(value, str):
        raw = value.strip()
        raw = raw.replace(".", "").replace(",", ".") if "," in raw else raw
    else:
        raw = str(value or "0")
    try:
        parsed = Decimal(raw)
    except (InvalidOperation, ValueError):
        return Decimal("0")
    return max(Decimal("0"), parsed)


@dataclass(frozen=True)
class DeliveryFeeResolution:
    """A taxa de entrega desta venda, e de onde ela veio."""

    fee_q: int
    #: "" (endereço ainda em branco) · "zone" · "distance" · "default" ·
    #: "manual" (exceção digitada pelo operador) · "blocked" (fora da área).
    source: str = ""
    distance_km: float | None = None
    blocked: bool = False
    #: O ENDEREÇO está fora da área, mesmo quando a taxa é a combinada à mão.
    #: ``blocked`` diz "não há taxa da loja"; isto diz "a loja não entrega ali".
    out_of_area: bool = False
    #: A renúncia de frete que a loja aplicou (``modifiers.DeliveryFeeWaiver``),
    #: ou ``None``: frete grátis por valor de compra ou por promoção, e qual.
    waiver: object | None = None


#: Onde a resolução fica guardada DENTRO do payload. O payload atravessa a
#: review e o commit sendo lido várias vezes, e resolver de novo custaria
#: consulta ao banco e — no pior caso — uma chamada de geocodificação por
#: leitura. A técnica é escrever no próprio payload em vez de devolver um
#: segundo dado para todo chamador carregar adiante.
_DELIVERY_FEE_RESOLUTION_KEY = "_resolved_delivery_fee"

#: O canal da venda, carimbado no payload na entrada (revisão, fechamento,
#: comanda). A promoção de frete grátis tem escopo por canal, e o payload é tudo
#: o que a resolução da taxa recebe. Sem o carimbo, promoção nenhuma entra:
#: canal vazio não filtra, e a promoção só da loja online valeria no balcão.
_PRICING_CHANNEL_KEY = "_pricing_channel_ref"


def _stamp_pricing_channel(payload: dict, channel: Channel) -> None:
    payload[_PRICING_CHANNEL_KEY] = channel.ref
    payload.pop(_DELIVERY_FEE_RESOLUTION_KEY, None)


def _resolve_delivery_fee(payload: dict) -> DeliveryFeeResolution:
    """A taxa vem do MOTOR (zona/faixa), não da digitação do operador.

    O balcão digitava a taxa num campo livre, e um número digitado é um segundo
    dono do preço: a zona de CEP, a faixa de distância e o frete grátis acima de
    um valor — tudo configurado no Admin e tudo já aplicado na loja — passavam
    ao largo. Duas vendas do mesmo endereço saíam com taxas diferentes conforme
    quem estava no caixa.

    Agora é o mesmo caminho da loja: ``DeliveryFeeModifier._resolve`` (zona de
    exceção → faixa de distância → taxa-padrão) sobre o endereço estruturado que
    o PDV já captura, com a renúncia de frete grátis por valor de compra por
    cima. Um motor, duas superfícies.

    Resta UMA porta para a digitação, e ela é explícita: ``delivery_fee_override_q``
    é a exceção que o operador assume (combinado de porta, cortesia). Ela nunca
    acontece por omissão — o campo em branco não vira zero, vira "resolva".
    """
    cached = payload.get(_DELIVERY_FEE_RESOLUTION_KEY)
    if isinstance(cached, DeliveryFeeResolution):
        return cached

    resolution = _compute_delivery_fee(payload)
    payload[_DELIVERY_FEE_RESOLUTION_KEY] = resolution
    return resolution


def resolve_delivery_fee(
    *, address_structured: dict | None, address_text: str = "", merchandise_q: int, override_q=None,
    channel_ref: str = "", customer_ref: str = "",
) -> DeliveryFeeResolution:
    """A taxa de entrega pelo MESMO motor da venda, para quem não tem um carrinho do PDV.

    É a porta da edição da encomenda (``order_edit``): a retirada que vira
    entrega paga a taxa que a venda cobraria para aquele endereço — zona,
    faixa de distância e frete grátis acima de um valor —, ou a exceção que o
    operador assume (``override_q``). ``merchandise_q`` é o valor dos produtos,
    que decide o frete grátis. ``channel_ref`` e ``customer_ref`` são o canal e o
    cliente do pedido, para a promoção de frete grátis (escopo por canal e por
    grupo de clientes); sem canal, só o limiar da loja entra.
    """
    payload: dict = {
        "fulfillment_type": "delivery",
        "delivery_address_structured": dict(address_structured or {}),
        "delivery_address": str(address_text or ""),
        "items": [{"sku": "_merchandise", "qty": 1, "unit_price_q": max(0, int(merchandise_q or 0))}],
        _PRICING_CHANNEL_KEY: str(channel_ref or ""),
        "customer_ref": str(customer_ref or ""),
    }
    if override_q not in (None, ""):
        payload["delivery_fee_override_q"] = override_q
    return _compute_delivery_fee(payload)


def _compute_delivery_fee(payload: dict) -> DeliveryFeeResolution:
    if _payload_fulfillment_type(payload) != "delivery":
        return DeliveryFeeResolution(fee_q=0)

    override = payload.get("delivery_fee_override_q")
    engine = _compute_engine_delivery_fee(payload)
    if override not in (None, ""):
        return DeliveryFeeResolution(
            fee_q=max(0, _int_q(override)), source="manual",
            distance_km=engine.distance_km, out_of_area=engine.blocked,
        )
    return engine


def _compute_engine_delivery_fee(payload: dict) -> DeliveryFeeResolution:
    """A taxa da LOJA para o endereço (zona, faixa, frete grátis), sem a exceção."""
    address = payload.get("delivery_address_structured")
    address = address if isinstance(address, dict) else {}
    postal_code = str(address.get("postal_code") or "").strip()
    neighborhood = str(address.get("neighborhood") or "").strip()
    lat, lng = address.get("latitude"), address.get("longitude")
    if not postal_code and not neighborhood and lat in (None, "") and lng in (None, ""):
        # Endereço ainda em branco: não há o que resolver, e zero aqui é
        # "pendente", não "grátis" — quem lê distingue pelo `source` vazio.
        return DeliveryFeeResolution(fee_q=0)

    from shopman.shop.modifiers import DeliveryFeeModifier

    base_fee_q, distance_km, blocked = DeliveryFeeModifier._resolve(
        postal_code, neighborhood, lat, lng, address_text=_delivery_address_text(payload, address)
    )
    if blocked:
        return DeliveryFeeResolution(
            fee_q=0, source="blocked", distance_km=distance_km, blocked=True, out_of_area=True,
        )

    # A origem é a que DECIDIU a taxa, não a que o endereço tem (#3311). Antes, CEP
    # ou bairro preenchidos davam "zone" sempre, e a tela dizia "Tabela do
    # bairro/CEP" para a taxa que a faixa de distância calculou. Zona é a que
    # casou; sem ela, a faixa (com distância) ou a taxa padrão da loja (sem).
    from shopman.shop.services import promotions as promotion_service

    if promotion_service.match_delivery_zone(postal_code, neighborhood) is not None:
        source = "zone"
    elif distance_km is not None:
        source = "distance"
    else:
        source = "default"
    waiver = _delivery_fee_waiver(base_fee_q, payload)
    return DeliveryFeeResolution(
        fee_q=waiver.fee_q, source=source, distance_km=distance_km,
        waiver=waiver if waiver.reason else None,
    )


def _delivery_address_text(payload: dict, address: dict) -> str:
    return str(
        address.get("formatted_address")
        or payload.get("delivery_address")
        or ""
    ).strip()


def _delivery_fee_waiver(base_fee_q: int, payload: dict):
    """Frete grátis pelo MESMO motor da loja: o limiar e a promoção (P2-21).

    A promoção `free_delivery` ficava de fora ("mora na sessão, é reavaliada no
    kernel"), e a linha de taxa que o PDV põe no pedido é manual, então o kernel
    nunca a reavaliava: a loja dava o frete e o balcão cobrava. Agora a renúncia
    é ``modifiers.resolve_delivery_fee_waiver``, a função que o
    ``DeliveryFeeModifier`` chama, com o canal da venda (escopo da promoção) e o
    cliente identificado (grupo de clientes, aniversário, frete grátis do grupo).

    A base é a mercadoria líquida do desconto: a mesma soma que o limiar sempre
    mediu no balcão.
    """
    from shopman.guestman.models import PriceTier

    from shopman.shop.modifiers import resolve_delivery_fee_waiver

    customer_ref = _payload_pricing_customer_ref(payload)
    # Os grupos do cliente, para o frete grátis do grupo: uma consulta, só com cliente.
    tier_refs = PriceTier.objects.filter(customers__ref=customer_ref).values_list("ref", flat=True)
    return resolve_delivery_fee_waiver(
        base_fee_q,
        merchandise_q=_payload_subtotal_q(payload) - _payload_discount_q(payload),
        channel_ref=str(payload.get(_PRICING_CHANNEL_KEY) or ""),
        customer_ref=customer_ref,
        price_tier_refs=list(tier_refs) if customer_ref else (),
    )


def _payload_pricing_customer_ref(payload: dict) -> str:
    """O cliente da venda, para a elegibilidade da promoção: o ref, ou o telefone."""
    ref = str(payload.get("customer_ref") or "").strip()
    if ref:
        return ref
    customer = resolve_customer(str(payload.get("customer_phone") or "").strip())
    return str(getattr(customer, "ref", "") or "")


def _payload_delivery_fee_q(payload: dict) -> int:
    return _resolve_delivery_fee(payload).fee_q


def _validate_payment_completion(payload: dict) -> None:
    total_q = _payload_total_q(payload)
    fulfillment_type = _payload_fulfillment_type(payload)
    payment_collection = _payload_payment_collection(payload, fulfillment_type)
    tenders = _payload_tenders(
        payload,
        payment_collection=payment_collection,
        total_q=total_q,
        pos_terminal_ref=str(payload.get("pos_terminal_ref") or "").strip(),
        require_complete=True,
    )
    payment_method = _legacy_payment_method(payload, tenders)
    tendered_q = _int_q(payload.get("tendered_q"))
    if payment_method == "cash" and payment_collection == "terminal" and tendered_q and tendered_q < total_q:
        raise PosIntentError(
            code="cash_tendered_amount_too_low",
            message="Valor recebido em dinheiro menor que o total da venda.",
            field="tendered_q",
            focus="payment",
            recovery="Informe o valor recebido ou use dinheiro exato.",
        )


def discount_approval_threshold_q() -> int:
    """Teto (centavos) acima do qual um desconto do PDV exige PIN do gerente.

    DONO ÚNICO da política. Quem cobra o PIN mora aqui (``validate_manager_approval``),
    então a política mora aqui também: a projection do backstage lê desta função em
    vez de reimplementá-la. Antes eram duas leituras — a projection consultava
    ``Shop.defaults`` (editável no Admin) e o gate lia só o env, então mudar o teto
    no Admin não mudava quem precisava de gerente: a loja via um número e o balcão
    obedecia outro.

    Política da loja em ``Shop.defaults["pos"]["discount_approval_threshold_q"]``
    (editada em Reais no Admin). Ausente = herda o padrão do deploy
    (``SHOPMAN_POS_DISCOUNT_APPROVAL_THRESHOLD_Q``). ``0`` DESLIGA o teto — nenhum
    desconto passa a exigir aprovação por valor (a exceção auditada de
    preço alterado segue exigindo, independentemente deste número).
    """
    try:
        from shopman.shop.models import Shop

        shop = Shop.load()
        pos_cfg = (shop.defaults.get("pos") or {}) if shop and shop.defaults else {}
        raw = pos_cfg.get("discount_approval_threshold_q")
        if raw is not None:
            return max(0, int(raw))
    # ⚠️ NÃO é silêncio deliberado: este número é POLÍTICA — é ele que diz a
    # partir de que desconto a venda exige aprovação gerencial. Cair para o
    # valor do settings porque alguém digitou errado no Admin muda QUEM precisa
    # autorizar, e em `logger.debug` isso passava sem ninguém ver. O fallback
    # continua (a venda não pode parar), mas ele grita.
    #
    # A explicação fica ACIMA do `except` de propósito: o log tem de encostar
    # nele (ver `test_exception_hygiene`, que exige `logger.` em quatro linhas).
    except Exception:
        logger.warning("pos_discount_threshold_lookup_failed", exc_info=True)
    return max(0, int(getattr(settings, "SHOPMAN_POS_DISCOUNT_APPROVAL_THRESHOLD_Q", 0) or 0))


def _fiscal_toggle_in_defaults(defaults) -> bool:
    """A resposta de ``fiscal_toggle_enabled`` a partir do ``Shop.defaults`` já lido."""
    pos_cfg = defaults.get("pos") if isinstance(defaults, dict) else {}
    return bool((pos_cfg or {}).get("fiscal_toggle", False))


def fiscal_toggle_enabled() -> bool:
    """A loja OFERECE emissão de NFC-e no balcão?

    DONO ÚNICO da pergunta. Flag de negócio por estabelecimento, editável no
    Admin em ``Shop.defaults["pos"]["fiscal_toggle"]`` — ausente = desligado
    (mesma semântica que o Admin grava: desligar remove a chave).

    Duas coisas leem daqui, e é por isso que ela mora numa função só: a
    projection do PDV, para decidir se o toggle "Nota fiscal" aparece
    (``backstage/projections/pos._pos_fiscal_toggle_enabled``), e o deploy check
    ``SHOPMAN_W003``, para avisar quando a loja oferece NFC-e e não há adapter
    fiscal configurado — o caso em que o gestor liga o toggle no Admin e nada
    acontece no balcão, em silêncio.
    """
    try:
        from shopman.shop.models import Shop

        shop = Shop.load()
        return _fiscal_toggle_in_defaults(getattr(shop, "defaults", None) if shop else None)
    # Irmão do teto de desconto logo acima, e pela mesma razão: cair para
    # `False` porque a leitura falhou faz o toggle "Nota fiscal" SUMIR do balcão
    # numa loja que oferece NFC-e — o operador não tem como pedir a nota e não
    # há nada dizendo por quê. O fallback continua; ele passou a gritar.
    except Exception:
        logger.warning("pos_fiscal_toggle_lookup_failed", exc_info=True)
        return False


def _payload_tenders(
    payload: dict,
    *,
    payment_collection: str,
    total_q: int,
    pos_terminal_ref: str,
    require_complete: bool = False,
) -> list[dict]:
    raw = payload.get("payment_tenders")
    payment_method = _normalize_payment_method(payload.get("payment_method") or "cash")
    if isinstance(raw, list) and raw:
        tenders = []
        for tender in raw:
            method = _normalize_payment_method(tender.get("method"))
            try:
                amount_q = int(tender.get("amount_q") or 0)
            except (TypeError, ValueError):
                amount_q = 0
            if amount_q <= 0:
                continue
            collection = str(tender.get("collection") or payment_collection).strip().lower()
            if collection not in {"terminal", "on_delivery"}:
                collection = payment_collection
            if collection == "on_delivery" and method not in {"cash", "credit", "debit"}:
                handoff = "retirada" if _payload_fulfillment_type(payload) == "pickup" else "entrega"
                raise PosIntentError(
                    code="invalid_on_delivery_tender_payment",
                    message=f"Na {handoff}, use dinheiro ou cartão na maquininha.",
                    field=f"payment_tenders.{len(tenders)}.collection",
                    focus="payment",
                    recovery=f"PIX Efí e pagamentos online exigem confirmação automática antes da {handoff}.",
                )
            if collection != payment_collection:
                raise PosIntentError(
                    code="payment_collection_mismatch",
                    message="Todas as formas devem usar o mesmo momento de recebimento.",
                    field="payment_tenders", focus="payment",
                    recovery="Revise Receber no caixa ou Pagamento na retirada/entrega.",
                )
            entry = {
                "method": method,
                "amount_q": amount_q,
                "collection": collection,
                "status": "pending" if collection == "on_delivery" else "received",
            }
            reference = str(tender.get("reference") or "").strip()
            if reference:
                entry["reference"] = reference[:120]
            if method == "pix" and tender.get("pix_confirmed") is True:
                entry["pix_confirmed"] = True
            if pos_terminal_ref and entry["collection"] == "terminal":
                entry["terminal_ref"] = pos_terminal_ref
            if entry["collection"] == "terminal":
                entry["received_at"] = timezone.now().isoformat()
            tenders.append(entry)
        # ⚠️ O LINK COBRA A VENDA INTEIRA — e a recusa é aqui, não na tela.
        #
        # Buraco de receita, se passasse: numa venda MISTA o
        # `settle_terminal_tenders` liquida toda forma de gateway com
        # `asserted_at_terminal=True` — o link seria CAPTURADO como se o dinheiro
        # tivesse entrado, e nenhuma URL seria gerada. A venda fecharia paga, o
        # cliente nunca receberia link, e o dinheiro nunca chegaria.
        #
        # Só a venda sozinha passa por `initiate()`, que é quem cria a cobrança
        # remota. Então: link é a venda inteira, ou não é link.
        if len(tenders) > 1 and any(t["method"] == "link" for t in tenders):
            raise PosIntentError(
                code="link_requires_full_payment",
                message="O link de pagamento cobra a venda inteira.",
                field="payment_tenders",
                focus="payment",
                recovery="Remova as outras formas, ou troque o link por uma delas.",
            )
        paid_q = sum(int(tender["amount_q"]) for tender in tenders)
        if require_complete and total_q > 0 and paid_q < total_q:
            raise PosIntentError(
                code="payment_tenders_total_mismatch",
                message="Os pagamentos informados não cobrem o total da venda.",
                field="payment_tenders",
                focus="payment",
                recovery="Ajuste as linhas do pagamento até cobrirem o total revisado (o excedente vira troco).",
            )
        return tenders

    if total_q <= 0:
        return []
    if require_complete and payment_method == "mixed":
        raise PosIntentError(
            code="payment_tenders_required",
            message="Informe as linhas do pagamento misto.",
            field="payment_tenders",
            focus="payment",
            recovery="Adicione ao menos uma linha e confira se a soma fecha o total.",
        )
    if payment_method == "mixed":
        return []
    tender = {
        "method": payment_method,
        "amount_q": total_q,
        "collection": payment_collection,
        "status": "pending" if payment_collection == "on_delivery" else "received",
    }
    if pos_terminal_ref and payment_collection == "terminal":
        tender["terminal_ref"] = pos_terminal_ref
    if payment_collection == "terminal":
        tender["received_at"] = timezone.now().isoformat()
    return [tender]


def _legacy_payment_method(payload: dict, tenders: list[dict]) -> str:
    requested = _normalize_payment_method(payload.get("payment_method") or "cash")
    if requested == "mixed" and tenders:
        return "mixed"
    methods = {str(tender.get("method") or "").strip() for tender in tenders if tender.get("amount_q")}
    methods.discard("")
    if len(methods) > 1:
        return "mixed"
    if len(methods) == 1:
        return next(iter(methods))
    return requested


def _normalize_payment_method(value) -> str:
    method = str(value or "cash").strip().lower() or "cash"
    if method in {"cash", "pix", "card", "credit", "debit", "link", "external", "account", "mixed"}:
        return method
    return "external"


def _is_cash_tender(tender: dict) -> bool:
    """A linha é dinheiro em espécie (a única que pode gerar troco)."""
    return str(tender.get("method") or "").lower() == "cash"


def _cash_received_q(tenders: list[dict]) -> int:
    total = 0
    for tender in tenders:
        if tender.get("method") != "cash":
            continue
        if tender.get("collection", "terminal") != "terminal":
            continue
        if tender.get("status") not in {"received", "captured", "paid", ""}:
            continue
        total += int(tender.get("amount_q") or 0)
    return total


def _reconcile_order_payment_to_total(order: Order) -> Order:
    """Align POS payment metadata with the final committed Orderman total."""
    final_total_q = int(order.total_q or 0)
    data = dict(order.data or {})
    payment = dict(data.get("payment") or {})
    if not payment:
        return order

    original_amount_q = _int_q(payment.get("amount_q"))
    tenders = [dict(tender) for tender in payment.get("tenders") or [] if isinstance(tender, dict)]
    original_tender_total_q = sum(_int_q(tender.get("amount_q")) for tender in tenders)
    if original_amount_q == final_total_q and (not tenders or original_tender_total_q == final_total_q):
        return order

    payment["amount_q"] = final_total_q
    if original_amount_q != final_total_q:
        payment["pos_reconciled_from_amount_q"] = original_amount_q

    # O dinheiro em mão ANTES do acerto: é ele que vira `tendered_q`. Depois do
    # `_reconcile_tenders_to_total` a linha de dinheiro já está líquida (o que
    # sobra na gaveta), e a diferença entre os dois é o troco que o operador
    # devolveu — o único lugar onde esse fato ainda existe.
    cash_handed_q = _cash_received_q(tenders) if tenders else 0
    if tenders:
        _reconcile_tenders_to_total(tenders, final_total_q)
        if payment.get("collection") == "on_delivery":
            tenders = [t for t in tenders if _int_q(t.get("amount_q")) > 0]
        payment["tenders"] = tenders
        cash_received_q = _cash_received_q(tenders)
        if cash_received_q > 0:
            payment["cash_received_q"] = cash_received_q
        else:
            payment.pop("cash_received_q", None)

    # `tendered_q` = dinheiro que veio na mão; `change_q` = o que voltou pro
    # cliente. Numa venda MISTA o troco sai da nota em dinheiro (cartão captura
    # o valor inteiro), então o troco é o que a linha de dinheiro perdeu no
    # acerto — nunca `tendered − total`, que daria zero e apagaria o troco do
    # registro. Em dinheiro puro as duas contas coincidem, porque ali a parcela
    # em dinheiro É o total.
    if payment.get("collection") == "on_delivery":
        cash_due = sum(_int_q(t.get("amount_q")) for t in tenders if t.get("method") == "cash")
        payment["change_q"] = max(0, _int_q(payment.get("change_for_q")) - cash_due)
        data["payment"] = payment
        order.data = data
        order.save(update_fields=["data", "updated_at"])
        return order

    cash_settled_q = _cash_received_q(tenders) if tenders else final_total_q
    tendered_q = max(_int_q(payment.get("tendered_q")), cash_handed_q)
    if tendered_q > cash_settled_q:
        payment["tendered_q"] = tendered_q
        payment["change_q"] = max(0, tendered_q - cash_settled_q)
    elif _int_q(payment.get("tendered_q")) > 0:
        # Acerto para CIMA (o total selado subiu): não houve troco, e o valor
        # em mão não é mais o que a venda cobrou — o registro não inventa nada.
        payment["change_q"] = 0

    data["payment"] = payment
    order.data = data
    order.save(update_fields=["data", "updated_at"])
    return order


def _settle_pos_sale(order: Order, *, shift, operator_username: str) -> dict:
    """Liquida no Payman e escreve a venda no livro do turno. Devolve o que o PDV exibe.

    Roda DEPOIS de ``_reconcile_order_payment_to_total``: o valor dos tenders
    só é definitivo com o total selado, e tanto o intent quanto a linha do
    livro têm de nascer com o valor final (o que ficou na gaveta depois do
    troco), não com o que o operador digitou.

    Uma linha ``sale`` por venda, sempre: ``amount_q`` é o EFEITO EM DINHEIRO
    na gaveta (a soma dos tenders em dinheiro no terminal; zero para pix,
    cartão, external, e para a entrega paga na porta), ``payment_ref`` aponta
    o intent do dinheiro (ou o único intent), e o payload guarda método,
    recebido, troco e os intents por método. É assim que a leitura Z sabe
    "vendas deste turno" sem algoritmo, e o saldo da gaveta é ``Σ``.

    Ordem e atomicidade: métodos sem gateway (dinheiro, external, e pix/cartão
    atestados numa venda mista) liquidam no Payman e gravam a linha na MESMA
    transação: ou o dinheiro consta nos dois livros, ou em nenhum. Pix/cartão
    sozinhos vão ao gateway (rede) fora de transação, como sempre; a linha da
    venda nasce depois, com efeito zero, e leva o intent se o gateway aceitou.
    """
    from shopman.cashman import CashError

    payment = dict((order.data or {}).get("payment") or {})
    method = str(payment.get("method") or "").strip().lower()
    collection = str(payment.get("collection") or "terminal").strip().lower()
    operator = _user_for_actor(operator_username) or shift.opened_by

    if collection != "terminal":
        # Entrega paga na porta: a venda é deste turno, o dinheiro vem no acerto.
        try:
            _record_sale(order, shift=shift, operator=operator, cash_q=0, payment_ref="", intents={})
        except CashError as exc:
            if exc.code != "SHIFT_NOT_OPEN":
                raise
            _settle_after_shift_closed(order, shift=shift, operator=operator, resettle=False)
        return {}

    # QUEM PRECISA DE GATEWAY. Pix sozinho gera cobrança remota; `card` (a forma
    # indistinta, que o PDV não oferece mais mas o intent ainda aceita) abre uma
    # sessão do Stripe. Crédito e débito NÃO entram: a maquininha do balcão é
    # física, o cartão é passado fora do sistema e o operador atesta o que
    # aconteceu — exatamente o caminho que o `card` já percorria dentro de uma
    # venda mista. Quem os liquida é o ramo do terminal, logo abaixo, e eles
    # chegam lá porque estão em `PaymentIntent.METHODS_WITHOUT_GATEWAY`.
    gateway_only = method in {"pix", "card", "link"}
    payment_result: dict = {}
    if gateway_only:
        # Rede fora de transação: gateway primeiro, linha depois.
        try:
            payment_service.initiate(order)
        except Exception as exc:
            logger.warning("pos_payment_initiate_failed order=%s method=%s", order.ref, method, exc_info=True)
            payment_result = {
                "method": method,
                "amount_q": int(payment.get("amount_q") or order.total_q or 0),
                "amount_display": f"R$ {format_money(int(payment.get('amount_q') or order.total_q or 0))}",
                "status": "error",
                "error": str(exc),
                "message": "Pagamento não foi criado no gateway. Revise a configuração e use recuperação operacional.",
            }
        order = Order.objects.get(ref=order.ref)
        payment = dict((order.data or {}).get("payment") or {})
        if not payment.get("intent_ref"):
            # A linha é imutável: aguardar prova do intent evita gravar uma
            # venda sem associação e depois perder o vínculo na recuperação.
            return payment_result or _pos_payment_response(order)
        from shopman.shop.services.pos_sale_recovery import _settled_ok

        if order.status == Order.Status.CANCELLED:
            # O prazo venceu com a chamada em voo: a cobrança que nasceu agora é de
            # um pedido cancelado. Morre aqui, sem link ao cliente nem linha no livro.
            payment_service.cancel(order, reason="order_cancelled")
            return payment_result or _pos_payment_response(order)
        if not _settled_ok(order):
            # A venda sem o artefato (QR, link) e sem pagamento confirmado não entra
            # no livro do turno (nem na leitura Z): a linha nasce quando ele nascer.
            return payment_result or _pos_payment_response(order)
        if method == "link" and payment.get("checkout_url"):
            _send_payment_link(order)
        elif method == "pix" and payment.get("copy_paste"):
            _send_payment_pix(order)
        _record_gateway_sale(order, shift=shift, operator=operator)
        return payment_result or _pos_payment_response(order)

    try:
        with transaction.atomic():
            intents = payment_service.settle_terminal_tenders(order)
            order = Order.objects.get(ref=order.ref)
            cash_q = _terminal_cash_amount_q(order)
            _record_sale(
                order,
                shift=shift,
                operator=operator,
                cash_q=cash_q,
                payment_ref=intents.get("cash") or (next(iter(intents.values())) if len(intents) == 1 else ""),
                intents=intents,
            )
    except CashError as exc:
        if exc.code != "SHIFT_NOT_OPEN":
            raise
        # O turno fechou ENTRE o começo desta venda e a linha do livro. O
        # `atomic` acima é o certo (ou o dinheiro consta nos dois livros, ou em
        # nenhum), mas ele também desfez a liquidação no Payman — e a venda em
        # si já commitou. Liquidar de novo, sozinho, e deixar a marca de que
        # este dinheiro existe fora do turno.
        _settle_after_shift_closed(order, shift=shift, operator=operator)
    # A venda já commitou e o dinheiro já está na gaveta: não há o que desfazer
    # no pedido. O acusador do dia seguinte existe (o check `cash_ledger_mismatch`
    # da reconciliação diária, em
    # `backstage/services/financial_reconciliation.py::_check_cash_ledger`), mas
    # "amanhã" não serve para quem está com o cliente na frente: o erro sobe.
    except Exception:
        logger.exception("pos_sale_settlement_failed order=%s", order.ref)
        raise PosIntentError(
            code="sale_settlement_failed",
            message=f"Venda {order.ref} criada, mas a cobrança não foi registrada.",
            field="payment",
            focus="payment",
            status=409,
            recovery="NÃO refaça a venda. Chame o gerente e confira o pedido no gestor antes de continuar.",
        ) from None
    return {}


def _send_payment_link(order: Order) -> None:
    """Enfileira o aviso com o link de pagamento para o cliente do pedido remoto.

    Directive, nunca envio síncrono: a venda já fez a ida à rede obrigatória (o
    `initiate`, que precisa devolver a URL para a tela); o ENVIO não precisa
    travar o balcão com o cliente na frente, e retry, idempotência e escalada
    para `OperatorAlert` já vêm de graça no `NotificationSendHandler`. O dedupe
    por (pedido, template) garante que um retry do PDV não manda o link duas
    vezes. Só é chamado com `checkout_url` gravada: sem cobrança criada não há o
    que mandar.

    Falha ao enfileirar não derruba a venda: ela já commitou e a cobrança já
    existe — a tela continua mostrando a URL com "Copiar link", que é a rede
    para o operador mandar à mão.
    """
    from shopman.shop.services import notification

    try:
        notification.send(order, "payment_link_sent")
    except Exception:
        logger.exception("pos_payment_link_notification_failed order=%s", order.ref)


def _send_payment_pix(order: Order) -> None:
    """Enfileira o PIX somente depois que o gateway gravou o copia-e-cola."""
    from shopman.shop.services import notification

    try:
        notification.send(order, notification.PAYMENT_PIX_TEMPLATE)
    except Exception:
        logger.exception("pos_payment_pix_notification_failed order=%s", order.ref)


def _settle_after_shift_closed(order: Order, *, shift, operator, resettle: bool = True) -> None:
    """Venda que chegou depois do fechamento: liquidar, marcar e gritar.

    Este é o buraco que o ``except Exception`` engolia. A sequência real: o PDV
    valida o turno no começo de ``close_sale`` e a linha do livro só nasce
    centenas de milissegundos depois, com o pedido já commitado. Se o gerente
    fecha o turno nesse intervalo, ``cash_ledger.record`` recusa com
    ``SHIFT_NOT_OPEN`` (de propósito: o ``count`` congela "contado − esperado no
    instante do fechamento", e uma linha posterior faria o livro provar um saldo
    que a gaveta nunca teve) — e antes daqui o pedido saía confirmado na tela,
    ausente do livro E do Payman, com zero issues na reconciliação do dia.

    O comentário antigo prometia que "vira uma sobra na conferência" e que "dois
    acusadores existem". As duas afirmações são falsas NESTE caminho: a contagem
    já foi gravada quando o dinheiro entrou, então não sobra nada para acusar, e
    a reconciliação não vê divergência porque o Payman também ficou vazio.

    O que fica no lugar:

    - **a cobrança**, liquidada agora numa transação própria: o dinheiro está na
      gaveta e o pedido tem de dizer que foi pago;
    - **uma ``note`` no turno fechado** — o único tipo que o livro aceita depois
      do fechamento junto com a correção da contagem, e é honesto que seja ele:
      não move saldo (o ``count`` está congelado), só nomeia o pedido, o valor e
      a hora para quem for conferir a gaveta;
    - **um alerta crítico**, porque ninguém lê o livro de um turno fechado por
      acaso;
    - **o erro na tela do PDV**, levantado por quem chamou.
    """
    from shopman.cashman import CashError

    # Relê o pedido: a tentativa que falhou rodou dentro do ``atomic`` desfeito e
    # deixou ``order.data`` em memória apontando intents que o rollback apagou.
    # Reaproveitar essa instância faria ``settle_terminal_tenders`` achar que já
    # liquidou e devolver refs de intents que não existem mais.
    order = Order.objects.get(ref=order.ref)
    cash_q = 0
    intents: dict = {}
    if resettle:
        # Só o caminho do terminal precisa: lá a liquidação e a linha do livro
        # dividiam o mesmo `atomic`, então a recusa do livro desfez a cobrança.
        # No gateway e na entrega a cobrança acontece fora da transação e já
        # está de pé.
        try:
            with transaction.atomic():
                intents = payment_service.settle_terminal_tenders(order)
                fresh = Order.objects.get(ref=order.ref)
                cash_q = _terminal_cash_amount_q(fresh)
        except Exception:
            intents = {}
            logger.exception("pos_sale_settlement_failed order=%s shift=%s", order.ref, shift.pk)

    from shopman.cashman.models import Entry

    # Idempotente por pedido: o reenvio do link refaz só o que faltou (nota ou alerta).
    noted = Entry.objects.filter(shift=shift, kind=Entry.Kind.NOTE, payload__order_ref=order.ref).exists()
    try:
        if not noted:
            cash_ledger.record(
                "note",
                shift=shift,
                operator=operator,
                reason="Venda validada depois do fechamento do turno",
                payload={
                    "text": (
                        f"Venda {order.ref} validada depois do fechamento do turno, "
                        f"com R$ {format_money(int(cash_q))} em dinheiro sem linha no livro."
                    ),
                    "order_ref": order.ref,
                    "cash_q": int(cash_q),
                    "intents": dict(intents),
                },
            )
    except CashError:
        logger.exception("pos_sale_after_close_note_failed order=%s shift=%s", order.ref, shift.pk)

    faltante = (
        f"R$ {format_money(int(cash_q))} em dinheiro não entraram na conta do caixa"
        if cash_q > 0
        else "ela não entrou na conta do caixa"
    )
    # O número do turno é do log (abaixo), não da tela: quem lê a frase é o
    # operador no balcão e o gerente no alerta, e os dois conhecem o caixa pela hora.
    message = f"Venda {order.ref} entrou depois que o caixa fechou: {faltante}. Confira a gaveta."
    try:
        from shopman.shop.adapters import alert as alert_adapter

        if not alert_adapter.exists("cash_sale_after_shift_close", order_ref=order.ref):
            alert_adapter.create("cash_sale_after_shift_close", "critical", message, order_ref=order.ref)
    except Exception:
        logger.exception("pos_sale_after_close_alert_failed order=%s", order.ref)

    logger.error("pos_sale_after_shift_close order=%s shift=%s cash_q=%s", order.ref, shift.pk, cash_q)
    raise PosIntentError(
        code="cash_shift_closed_mid_sale",
        message=message,
        field="cash_shift_id",
        focus="cash",
        status=409,
        recovery="NÃO refaça a venda: o pedido já existe. Chame o gerente para conferir a gaveta.",
    )


def _record_gateway_sale(order: Order, *, shift, operator) -> None:
    """A linha da venda de gateway (efeito zero na gaveta), com o intent dela.

    O turno que fechou no meio da venda vira a ``note`` e o alerta de
    :func:`_settle_after_shift_closed`, que levanta ``cash_shift_closed_mid_sale``.
    Um caminho só, para a venda nova e para a liquidação retomada no ``settle``.
    """
    from shopman.cashman import CashError

    payment = dict((order.data or {}).get("payment") or {})
    method = str(payment.get("method") or "").strip().lower()
    intents = {method: payment["intent_ref"]} if payment.get("intent_ref") else {}
    try:
        with transaction.atomic():
            _record_sale(order, shift=shift, operator=operator, cash_q=0, payment_ref=intents.get(method, ""), intents=intents)
    except CashError as exc:
        if exc.code != "SHIFT_NOT_OPEN":
            raise
        _settle_after_shift_closed(order, shift=shift, operator=operator, resettle=False)


def _record_sale(order: Order, *, shift, operator, cash_q: int, payment_ref: str, intents: dict) -> None:
    """A linha ``sale`` da venda no livro do turno; idempotente por (turno, pedido).

    Quem GARANTE a unicidade é a ``UniqueConstraint`` parcial do pacote
    (``cashman_entry_one_sale_per_order_uq``): entre o ``exists()`` e o insert
    cabe o segundo submit de um retry de rede do PDV. O ``exists()`` fica como
    fast-path — evita a ida ao banco no caso comum e a exceção no log —, e um
    ``DUPLICATE_ENTRY`` que escape dele é o mesmo fato: a venda já está no livro,
    não há nada a fazer nem a avisar.
    """
    from shopman.cashman import Entry

    if Entry.objects.filter(shift=shift, kind=Entry.Kind.SALE, order_ref=order.ref).exists():
        return
    payment = dict((order.data or {}).get("payment") or {})
    payload = {
        "method": str(payment.get("method") or ""),
        "collection": str(payment.get("collection") or "terminal"),
        "intents": dict(intents),
    }
    tendered_q = _int_q(payment.get("tendered_q"))
    if tendered_q > 0:
        payload["received_q"] = tendered_q
        payload["change_q"] = _int_q(payment.get("change_q"))
    # A gaveta que liberou a venda, como a tela a leu: a auditoria lê o fato na
    # própria linha, em vez de deduzir do silêncio (DEV-2026-1528).
    drawer_gate = ((order.data or {}).get("pos") or {}).get("drawer_gate")
    if isinstance(drawer_gate, dict):
        payload["drawer"] = dict(drawer_gate)
    from shopman.cashman import CashError

    try:
        cash_ledger.record(
            "sale",
            shift=shift,
            operator=operator,
            amount_q=int(cash_q),
            order_ref=order.ref,
            payment_ref=str(payment_ref or ""),
            payload=payload,
        )
    except CashError as exc:
        if exc.code != "DUPLICATE_ENTRY":
            raise
        logger.info("pos_sale_already_in_ledger order=%s shift=%s", order.ref, shift.pk)


def _terminal_cash_amount_q(order: Order) -> int:
    """Quanto dinheiro em espécie desta venda entrou na gaveta (tenders cash no terminal)."""
    payment = dict((order.data or {}).get("payment") or {})
    tenders = [t for t in (payment.get("tenders") or []) if isinstance(t, dict)]
    if tenders:
        return _cash_received_q(tenders)
    if str(payment.get("method") or "").lower() == "cash" and str(payment.get("collection") or "terminal") == "terminal":
        return int(order.total_q or 0)
    return 0


def _require_house_account_if_on_account(payload: dict, *, payment_method: str, tenders: list[dict]) -> None:
    """Venda "em conta" só para cliente identificado e elegível; recusa ANTES do commit.

    A elegibilidade é do cliente (``Customer.metadata.house_account``, só o
    Admin liga); aqui é o porteiro. Sem isto, qualquer venda viraria dívida de
    alguém, e "em conta" é exatamente o método que não se divulga.
    """
    on_account = payment_method == "account" or any(
        str(t.get("method") or "").lower() == "account" for t in tenders
    )
    if not on_account:
        return
    from shopman.shop.services import house_account

    try:
        house_account.require_eligible(str(payload.get("customer_ref") or "").strip())
    except house_account.HouseAccountError as exc:
        raise PosIntentError(
            code="house_account_not_eligible",
            message=str(exc),
            field="payment_method",
            focus="payment",
            recovery="Identifique um cliente com conta na casa ou escolha outro meio de pagamento.",
        ) from exc


def _require_open_shift(payload: dict):
    """O turno aberto de quem vende, resolvido pelo servidor (``cash_shift_id`` vem do backstage, nunca do browser)."""
    from shopman.cashman import Shift

    shift_id = payload.get("cash_shift_id")
    shift = None
    if shift_id:
        shift = Shift.objects.filter(pk=shift_id).select_related("terminal", "opened_by").first()
    if shift is None or not shift.is_open:
        raise PosIntentError(
            code="cash_shift_required",
            message="Abra o caixa antes de validar uma venda.",
            field="cash_shift_id",
            focus="cash",
            status=409,
            recovery="Abra um turno de caixa neste terminal e tente novamente.",
        )
    return shift


def _user_for_actor(actor: str):
    """O User por trás de um ``operator_username``/``actor`` (``pos:<username>`` ou o próprio username)."""
    from django.contrib.auth import get_user_model

    username = str(actor or "").strip()
    if username.startswith("pos:"):
        username = username[4:]
    if not username:
        return None
    return get_user_model().objects.filter(username=username).first()


#: As formas que TÊM o que mostrar ao operador depois da venda: as que passaram
#: por gateway e voltaram com prova — QR e copia-e-cola do Pix, URL hospedada do
#: cartão da loja e do LINK do pedido remoto. Dinheiro, crédito e débito não
#: entram: a prova deles é o papel da maquininha.
_METHODS_WITH_DISPLAY_PROOF = frozenset({"pix", "card", "link"})


def _pos_payment_response(order: Order) -> dict:
    payment = dict((order.data or {}).get("payment") or {})
    method = str(payment.get("method") or "").strip().lower()
    # ⚠️ `link` faltava aqui, e era o último degrau que matava o fluxo: o intent
    # nascia, a URL era gravada no pedido — e esta função devolvia `{}`. O
    # operador clicava em "Link de pagamento", a venda fechava, e a tela não
    # tinha nada para ele copiar. O botão existia e o gesto não.
    if method not in _METHODS_WITH_DISPLAY_PROOF:
        return {}

    response = {
        "method": method,
        "amount_q": int(payment.get("amount_q") or order.total_q or 0),
        "amount_display": f"R$ {format_money(int(payment.get('amount_q') or order.total_q or 0))}",
    }
    for key in (
        "intent_ref",
        "qr_code",
        "copy_paste",
        "expires_at",
        "checkout_url",
        "error",
    ):
        value = payment.get(key)
        if value:
            response[key] = value
    if payment.get("intent_ref"):
        response["status"] = "pending"
        response["message"] = "Pagamento criado. Aguarde confirmação do gateway antes de tratar como recebido."
    elif payment.get("error"):
        response["status"] = "error"
        response["message"] = "Pagamento não foi criado no gateway. Revise a configuração e use recuperação operacional."
    else:
        response["status"] = "unavailable"
        response["message"] = "Pagamento digital não retornou dados exibíveis."
    return response


def _reconcile_tenders_to_total(tenders: list[dict], final_total_q: int) -> None:
    if not tenders:
        return
    if len(tenders) == 1:
        tenders[0]["amount_q"] = final_total_q
        return

    remaining_delta_q = final_total_q - sum(_int_q(tender.get("amount_q")) for tender in tenders)
    if remaining_delta_q == 0:
        return

    # Troco/ajuste sai do DINHEIRO: numa venda mista [cash 50, pix 20] p/ 60,
    # o excedente é o troco da nota de 50 — a maquininha capturou os 20
    # inteiros. Descontar da tender eletrônica erraria o caixa (falta falsa
    # no turno) e os totais do fechamento. Eletrônicas só em último caso.
    ordered = [t for t in reversed(tenders) if _is_cash_tender(t)] + [
        t for t in reversed(tenders) if not _is_cash_tender(t)
    ]
    for tender in ordered:
        if remaining_delta_q == 0:
            return
        current_q = _int_q(tender.get("amount_q"))
        next_q = max(0, current_q + remaining_delta_q)
        tender["amount_q"] = next_q
        remaining_delta_q -= next_q - current_q


def _int_q(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        # Centavos ilegíveis no payload do PDV valem zero na conta: o defeito
        # é da tela que mandou, e o valor some da soma.
        logger.warning("pos.amount_q_unreadable raw=%r", value)
        return 0


def _append_schedule_ops(ops: list[dict], payload: dict) -> None:
    """A data e a janela combinadas — de QUALQUER recebimento.

    Irmãs de ``order_notes``, e pela mesma razão: ficavam presas ao bloco de
    entrega, e o balcão perdia as duas na retirada. *Quando* é fato do PEDIDO;
    só *onde* e *quanto* são fatos da entrega.
    """
    delivery_date = str(payload.get("delivery_date") or "").strip()
    if delivery_date:
        ops.append({"op": "set_data", "path": "delivery_date", "value": delivery_date})
    delivery_time_slot = str(payload.get("delivery_time_slot") or "").strip()
    if delivery_time_slot:
        ops.append({"op": "set_data", "path": "delivery_time_slot", "value": delivery_time_slot})


def _append_delivery_ops(ops: list[dict], payload: dict, *, operator_username: str = "") -> None:
    structured_address = payload.get("delivery_address_structured") if isinstance(payload.get("delivery_address_structured"), dict) else {}
    address = str(payload.get("delivery_address") or structured_address.get("formatted_address") or "").strip()
    if address:
        ops.append({"op": "set_data", "path": "delivery_address", "value": address})
    structured = payload.get("delivery_address_structured") or {}
    if isinstance(structured, dict) and structured:
        ops.append({"op": "set_data", "path": "delivery_address_structured", "value": structured})
    # A taxa gravada é a RESOLVIDA (a mesma que a review mostrou e que entrou no
    # total), nunca um número solto do payload.
    delivery_fee_q = _payload_delivery_fee_q(payload)
    if delivery_fee_q > 0:
        ops.append({"op": "set_data", "path": "delivery_fee_q", "value": delivery_fee_q})
    # A exceção fica guardada por SI, ao lado da taxa que ela produziu: sem isso
    # o rascunho retomado perderia o combinado e voltaria à tabela da loja em
    # silêncio, cobrando do cliente um valor diferente do que foi prometido.
    override = payload.get("delivery_fee_override_q")
    if override not in (None, ""):
        ops.append({"op": "set_data", "path": "delivery_fee_override_q", "value": max(0, _int_q(override))})
        # QUEM combinou e QUANDO: a exceção tem dono. É esta assinatura que deixa o
        # commit aceitar o endereço fora da área (`operator_agreed_delivery_fee_q`).
        delivery = _resolve_delivery_fee(payload)
        ops.append({"op": "set_data", "path": "pos.delivery_fee_agreed", "value": {
            "fee_q": max(0, _int_q(override)),
            "by": _bare_username(operator_username) or operator_username or "pos",
            "at": timezone.now().isoformat(),
            "out_of_area": bool(delivery.out_of_area),
        }})


def _payload_tab_session_key(payload: dict) -> str:
    return str(payload.get("tab_session_key") or "").strip()


def _payload_tab_ref(payload: dict) -> str:
    raw = str(payload.get("tab_ref") or "").strip()
    return normalize_tab_ref(raw) if raw else ""


def _payload_open_tab_session(*, channel_ref: str, payload: dict) -> Session | None:
    session_key = _payload_tab_session_key(payload)
    if session_key:
        return _get_open_pos_tab_session_by_key(channel_ref=channel_ref, session_key=session_key)
    tab_ref = _payload_tab_ref(payload)
    if tab_ref:
        return _get_open_pos_tab_session(channel_ref=channel_ref, tab_ref=tab_ref)
    return None


def _payload_closed_tab_session(*, channel_ref: str, payload: dict) -> Session | None:
    """A comanda do payload que já NÃO está aberta (paga ou limpa em outro dispositivo)."""
    session_key = _payload_tab_session_key(payload)
    if not session_key:
        return None
    return (
        Session.objects.filter(session_key=session_key, channel_ref=channel_ref)
        .exclude(state="open")
        .first()
    )


def _payload_has_tab_identity(payload: dict) -> bool:
    return bool(_payload_tab_session_key(payload) or _payload_tab_ref(payload))


def _create_direct_checkout_session(*, channel_ref: str, payload: dict, operator_username: str) -> Session:
    now = timezone.now().isoformat()
    return session_service.create_session(
        channel_ref,
        data={
            "origin_channel": "pos",
            "fulfillment_type": _payload_fulfillment_type(payload),
            "pos_operator": operator_username,
            "last_touched_at": now,
            "pos": {
                "direct_checkout": True,
            },
        },
    )


def _get_open_pos_tab_session_by_key(*, channel_ref: str, session_key: str) -> Session | None:
    return Session.objects.filter(
        session_key=session_key,
        channel_ref=channel_ref,
        state="open",
    ).first()


def _get_open_pos_tab_session(*, channel_ref: str, tab_ref: str) -> Session | None:
    return Session.objects.filter(
        Q(handle_type="pos_tab", handle_ref=tab_ref) | Q(data__tab_ref=tab_ref),
        channel_ref=channel_ref,
        state="open",
    ).order_by("-opened_at").first()


def _session_tab_ref(session: Session) -> str:
    data = session.data or {}
    raw = str(data.get("tab_ref") or session.handle_ref or "").strip()
    return normalize_tab_ref(raw)


def _session_tab_display(session: Session) -> str:
    data = session.data or {}
    display = str(data.get("tab_display") or "").strip()
    if display:
        return display
    return display_tab_ref(_session_tab_ref(session))


def _ensure_pos_tab(tab_ref: str, display: str = "") -> str:
    return pos_adapter.ensure_tab(ref=tab_ref, display=display or display_tab_ref(tab_ref))


@transaction.atomic
def _mark_tab_committed(
    *,
    order_ref: str,
    tab_ref: str,
    operator_username: str,
    session_data: dict | None = None,
) -> None:
    now = timezone.now().isoformat()

    order = Order.objects.select_for_update().filter(ref=order_ref).first()
    if order is None:
        return
    order_data = dict(order.data or {})
    order_data["pos_operator"] = operator_username
    order_data["pos_committed_at"] = now
    session_data = session_data or {}
    if tab_ref:
        order_data["tab_ref"] = tab_ref
        order_data["tab_display"] = str(session_data.get("tab_display") or display_tab_ref(tab_ref))
    # A mesa da comanda (vínculo OPCIONAL, ``set_pos_tab_seating``): o pedido leva
    # a mesa para o B.I. medir a lotação por mesa. Sem vínculo, nada é gravado.
    if session_data.get("seating_spot_ref"):
        order_data["seating_spot_ref"] = str(session_data["seating_spot_ref"])
    session_pos_data = dict(session_data.get("pos") or {})
    if session_pos_data:
        order_data["pos"] = {**dict(order_data.get("pos") or {}), **session_pos_data}
    client_request_id = session_data.get("client_request_id") or (session_data.get("pos") or {}).get("client_request_id")
    if client_request_id:
        order_data["client_request_id"] = client_request_id
        pos_data = dict(order_data.get("pos") or {})
        pos_data["client_request_id"] = client_request_id
        order_data["pos"] = pos_data
    # Retirada não tem ENDEREÇO nem TAXA — isso continua sendo limpo.
    #
    # ⚠️ Mas a DATA e a JANELA ficam. Elas estavam nesta lista, e por isso um
    # pedido de retirada agendado era literalmente impossível no balcão: o
    # operador combinava quinta-feira às 10h com o cliente no telefone, e o
    # commit apagava as duas coisas em silêncio — o pedido nascia para hoje.
    # *Quando* é fato do PEDIDO; só *onde* e *quanto* são fatos da entrega.
    if order_data.get("fulfillment_type") != "delivery":
        for key in ("delivery_address", "delivery_address_structured", "delivery_fee_q", "delivery_fee_override_q"):
            order_data.pop(key, None)

    fiscal = session_data.get("fiscal") or {}
    if fiscal.get("issue_document") or fiscal.get("tax_id"):
        order_data["fiscal"] = fiscal
    receipt = session_data.get("receipt") or {}
    if receipt.get("email") or receipt.get("channels"):
        order_data["receipt"] = receipt
    manual_discount = session_data.get("manual_discount") or {}
    if manual_discount.get("discount_q"):
        order_data["manual_discount"] = manual_discount

    order.data = order_data
    order.save(update_fields=["data"])


def _payload_offline(payload: dict) -> dict:
    """``{captured_at, prices_at}`` da venda que esperou na fila do PDV, ou ``{}``."""
    captured_at = str(payload.get("offline_captured_at") or "").strip()
    if not captured_at:
        return {}
    offline = {"captured_at": captured_at}
    prices_at = str(payload.get("offline_prices_at") or "").strip()
    if prices_at:
        offline["prices_at"] = prices_at
    return offline


def _payload_client_request_id(payload: dict) -> str:
    raw = str(payload.get("client_request_id") or "").strip()
    if not raw:
        return ""
    safe = "".join(ch for ch in raw if ch.isalnum() or ch in "-_:")
    if safe != raw or len(safe) > 128:
        return ""
    return safe


def _is_delivery_fee_item(item: dict) -> bool:
    meta = item.get("meta") or {}
    return item.get("sku") == "__DELIVERY_FEE__" or meta.get("type") == "delivery_fee"


def _existing_sale_by_client_request_id(*, channel_ref: str, payload: dict) -> Order | None:
    key = _payload_client_request_id(payload)
    if not key:
        return None
    return (
        Order.objects.filter(channel_ref=channel_ref)
        .filter(Q(data__client_request_id=key) | Q(data__pos__client_request_id=key))
        .order_by("-created_at")
        .first()
    )


def _sale_fiscal_hint(order: Order | None) -> str:
    if order is None:
        return ""
    # A regra fiscal, não um toggle só: cartão/pix/fiado emitem sem o operador
    # marcar nada, e pedir a nota IMPRESSA emite pelo mesmo motivo (não há DANFE
    # sem NFC-e autorizada). A dica de "fiscal pendente" tem que acompanhar a
    # emissão real — senão a nota nasce e a tela jura que não há fiscal nenhum.
    try:
        from shopman.shop.services import fiscal as fiscal_service

        if fiscal_service.emission_expected(order):
            return " · Fiscal pendente"
    # O fallback abaixo lê o pedido e continua respondendo, mas responde por
    # OUTRA régua (o toggle, não a regra fiscal): a dica pode dizer que não há
    # nota quando há. Uma divergência dessas não pode morar em `logger.debug`.
    except Exception:
        logger.warning("pos_sale_fiscal_hint_failed order=%s", order.ref, exc_info=True)
        if ((order.data or {}).get("fiscal") or {}).get("issue_document"):
            return " · Fiscal pendente"
    return ""


class PosCustomerConflict(ValueError):
    """Os dados digitados apontam para MAIS DE UM cadastro.

    Carrega a estrutura que a tela precisa para oferecer a saída de um toque —
    quem está na comanda, quem é dono do valor digitado, e por qual campo eles
    discordam. Subclasse de ``ValueError`` porque o commit já trata a recusa por
    aí; quem quiser o detalhe estruturado captura o tipo específico.
    """

    def __init__(self, message: str, *, field: str = "", candidates: list[dict] | None = None):
        super().__init__(message)
        self.field = field
        self.candidates = candidates or []


class PosTaxIdOverwriteError(ValueError):
    """Trocar o CPF que o cadastro JÁ TEM pede a SEGUNDA PALAVRA — e a frase diz qual.

    A gêmea de servidor da fricção que a tela cobra em ``receiptContactArmed``.
    Trava que mora só na tela não é trava: qualquer outro cliente da API — um
    tablet com JS velho, um script, a próxima superfície — mandaria
    ``save_receipt_tax_id`` sozinho e a identidade fiscal do cadastro trocaria
    calada. Mesma forma da liberação de contato (``PosContactReleaseError``):
    subclasse de ``ValueError``, frase humana, 422 nas portas do PDV.
    """

    field = "customer_tax_id"


def update_pos_customer_profile(*, customer_ref: str, payload: dict) -> dict:
    """Atualiza o perfil do balcão sob a cerca canônica do titular.

    A exclusão e todas as mutações pessoais disputam primeiro a linha de
    ``Customer``. Assim uma requisição que esperou a exclusão não reaproveita a
    instância lida antes da espera para recriar metadata ou observações.
    """

    incoming_fiscal = (payload.get("fiscal_prefs") or {}) if "fiscal_prefs" in payload else None
    if incoming_fiscal is not None and not isinstance(incoming_fiscal, dict):
        raise OperatorRefusal(
            "As preferências de nota não foram lidas. Confira CPF na nota e envio por e-mail.",
            code="fiscal_prefs_invalid",
            recovery="Confira CPF na nota e envio por e-mail.",
        )
    if not any(key in payload for key in ("fiscal_prefs", "dietary_restrictions", "notes")):
        raise OperatorRefusal("Nada para atualizar.")

    with transaction.atomic():
        try:
            customer = account_service.lock_active_customer(customer_ref=customer_ref)
        except account_service.AccountUnavailable as exc:
            raise PosCustomerUnavailable("Cliente não encontrado.") from exc

        updates: list[str] = []
        if "fiscal_prefs" in payload:
            _merge_fiscal_prefs(customer, incoming_fiscal or {})
            updates.append("metadata")
        metadata = dict(customer.metadata or {})

        if "dietary_restrictions" in payload:
            metadata["preferences"] = str(payload.get("dietary_restrictions") or "").strip()
            if "metadata" not in updates:
                updates.append("metadata")

        if "notes" in payload:
            customer.notes = str(payload.get("notes") or "").strip()
            updates.append("notes")

        if "metadata" in updates:
            customer.metadata = metadata
        customer.save(update_fields=[*updates, "updated_at"])
        return {
            "ok": True,
            "fiscal_prefs": dict((customer.metadata or {}).get("fiscal_prefs") or {}),
            "notes": customer.notes,
            "dietary_restrictions": str((customer.metadata or {}).get("preferences") or ""),
        }


def resolve_or_create_customer(
    *,
    ref: str = "",
    name: str = "",
    phone: str = "",
    tax_id: str = "",
    email: str = "",
    contact_correction: bool = False,
    name_correction: bool = False,
    receipt_identity_action: dict | None = None,
    fiscal_prefs: dict | None = None,
    operator_username: str,
) -> dict:
    """Get-or-create a POS customer JUST-IN-TIME — when the operator defines them
    on the counter, not deferred to order commit. Resolves by phone/CPF/email or
    creates a fresh record, and returns the customer dict (ref/name/phone/tax_id/
    email/tier). Repeated updates use the selected ref. A registration
    matching an existing identifier requires explicit selection. Reuses the exact
    commit-time logic so the just-in-time customer is identical to the final one.

    ⚠️ ``ref`` é o cliente JÁ ASSOCIADO à comanda, e ele não é decoração: sem
    ele, digitar no campo WhatsApp o telefone de outra pessoa achava UM único
    candidato e TROCAVA o dono do pedido em silêncio. Com o ref viajando, os
    dois candidatos aparecem e a recusa (``PosCustomerConflict``) devolve a
    escolha para quem está no balcão. Trocar de cliente continua possível — pelo
    caminho EXPLÍCITO da busca, ou confirmando a recusa na tela.

    ``contact_correction`` é a permissão explícita do operador para CORRIGIR o
    contato do cliente associado (o telefone digitado errado ontem). Sem ela o
    merge só preenche lacuna. ``name_correction`` tem a mesma natureza, mas é
    separada: o botão "Salvar cadastro" pode corrigir o nome sem transformar o
    payload passivo de toda venda em editor de CRM.

    ``fiscal_prefs`` são os PADRÕES do cliente (``cpf_na_nota`` /
    ``email_receipt``) virados no modal ANTES de o cadastro existir: viajam no
    "Cadastrar cliente" e nascem junto com o registro. Mesma validação e mesma
    escrita do endpoint de perfil (``_merge_fiscal_prefs``) — o cliente
    existente continua gravando pelo perfil ao virar o interruptor.
    """
    if fiscal_prefs is not None and not isinstance(fiscal_prefs, dict):
        raise OperatorRefusal(
            "As preferências de nota não foram lidas. Confira CPF na nota e envio por e-mail.",
            code="fiscal_prefs_invalid",
            recovery="Confira CPF na nota e envio por e-mail.",
        )
    if receipt_identity_action is not None:
        from shopman.shop.services.pos_receipt_identity import resolve_receipt_identity

        return resolve_receipt_identity(receipt_identity_action, operator_username=operator_username)
    _refuse_invalid_customer_phone(phone)
    return _persist_customer_from_payload(
        {
            "customer_ref": ref,
            "customer_name": name,
            "customer_phone": phone,
            "customer_tax_id": tax_id,
            "customer_email": email,
            "customer_contact_correction": contact_correction,
            "customer_name_correction": name_correction,
            **({"fiscal_prefs": fiscal_prefs} if fiscal_prefs is not None else {}),
        },
        operator_username=operator_username,
    )


def _refuse_invalid_customer_tax_id(tax_id: str) -> None:
    """CPF/CNPJ com dígito errado não vira cadastro (beta test de 05/11/2026).

    A venda já recusava (``parse_pos_sale_intent``), mas o "Cadastrar cliente"
    gravava antes: o cadastro nascia com ``11111111111`` e a venda recusava
    depois, com o lixo já no CRM. A recusa vem antes de qualquer escrita e antes
    da conferência de duplicado.
    """
    if not tax_id:
        return
    from shopman.utils.documents import is_valid_tax_id

    if not is_valid_tax_id(tax_id):
        raise PosIntentError(
            code="invalid_customer_tax_id",
            message="CPF/CNPJ inválido: confira os dígitos.",
            field="customer_tax_id",
            focus="customer_tax_id",
            recovery="Corrija o documento ou deixe o campo vazio.",
        )


def _refuse_invalid_customer_phone(raw_phone: str) -> None:
    """WhatsApp que não é telefone não some calado do cadastro.

    ``_normalize_phone("123")`` devolve vazio, e o cadastro nascia sem contato
    nenhum, com o operador achando que tinha salvo o WhatsApp.
    """
    raw = str(raw_phone or "").strip()
    if not raw or "@" in raw or not _digits(raw):
        return
    if not _normalize_phone(raw):
        raise PosIntentError(
            code="invalid_customer_phone",
            message="WhatsApp inválido: digite o DDD e o número.",
            field="customer_phone",
            focus="customer_phone",
            recovery="Corrija o número ou deixe o campo vazio.",
        )


def _persist_customer_from_payload(payload: dict, *, operator_username: str) -> dict:
    """Resolve/create/update a Guestman customer from any POS customer data."""
    from shopman.shop.services.pos_receipt_identity import receipt_payload_for_channels, require_receipt_identity_choice

    payload = receipt_payload_for_channels(payload)
    require_receipt_identity_choice(payload)
    name = str(payload.get("customer_name") or "").strip()
    phone = _normalize_phone(str(payload.get("customer_phone") or "").strip())
    # IDENTIDADE — com o que se ACHA o cliente.
    tax_id = _digits(str(payload.get("customer_tax_id") or "").strip())
    email = str(payload.get("customer_email") or "").strip().lower()
    # LACUNA — campo vazio no cadastro aprende; campo preenchido só muda com a
    # ordem NOMEADA daquele campo (``_merge_pos_customer_fields``). É o que faz
    # o CPF do cliente entrar uma vez e voltar pré-preenchido na próxima venda,
    # sem que uma edição pontual no checkout reescreva o cadastro de ninguém.
    #
    # O CONTATO DO COMPROVANTE só vira cadastro quando o operador MANDA.
    #
    # O e-mail e o CPF pedidos na nota são fatos DA VENDA (``receipt.email``,
    # ``fiscal.tax_id``), não identidade do cliente: pode-se pedir a nota no
    # e-mail do contador, no CPF da empresa, no documento do marido. Deixá-los
    # virar cadastro SOZINHOS criava cliente no CRM a cada venda anônima, colava
    # contato de terceiro na identidade e fazia o destinatário das notificações
    # do canal ser quem nunca comprou — e ainda estourava a venda, porque o
    # UNIQUE global de ``ContactPoint`` recusava o endereço já cadastrado com
    # um IntegrityError que escapava da view como HTTP 500.
    #
    # Mas nunca gravar é o outro extremo: quem dita o endereço no balcão quase
    # sempre quer que ele fique. A saída não é adivinhar em nenhuma das duas
    # direções — é a tela PERGUNTAR, e a resposta chegar aqui como ordem
    # explícita. Sem a ordem, o cadastro fica INTACTO e a nota vai para o
    # informado.
    save_receipt_contact = bool(payload.get("save_receipt_contact"))
    save_receipt_tax_id = bool(payload.get("save_receipt_tax_id"))
    # A SEGUNDA PALAVRA sobre o CPF. Só o caso DIVERGENTE a exige (ver
    # ``_guard_receipt_tax_id_overwrite``): preencher lacuna segue bastando a
    # ordem simples, e cobrar atrito no caminho comum do balcão só ensinaria o
    # operador a confirmar no reflexo.
    save_receipt_tax_id_confirmed = bool(payload.get("save_receipt_tax_id_confirmed"))
    receipt_email = str(payload.get("receipt_email") or "").strip().lower()
    receipt_tax_id = _digits(str(payload.get("fiscal_tax_id") or "").strip())
    fill_tax_id = tax_id or (receipt_tax_id if save_receipt_tax_id else "")
    fill_email = email or (receipt_email if save_receipt_contact else "")
    structured_address = payload.get("delivery_address_structured") if isinstance(payload.get("delivery_address_structured"), dict) else {}
    address = str(payload.get("delivery_address") or structured_address.get("formatted_address") or "").strip()
    raw_ref = str(payload.get("customer_ref") or "").strip()
    # CORRIGIR contato (não é o mesmo que preencher lacuna) — só com a palavra
    # explícita do operador, dita na tela antes de acontecer, e só sobre o
    # cliente identificado por REF. Sem ref não há "de quem" para corrigir, e um
    # telefone digitado num formulário nunca vira mudança de identidade sozinho.
    wants_contact_correction = bool(payload.get("customer_contact_correction")) and bool(raw_ref)
    wants_name_correction = bool(payload.get("customer_name_correction")) and bool(raw_ref)
    # ATUALIZAR o cadastro é ação PRÓPRIA, com nome próprio na tela. Quando o
    # contato do comprovante DIVERGE do que o cadastro já tem, o padrão é não
    # tocar em nada: a nota vai para o informado e o cadastro segue como estava.
    # A ordem de gravar POR CIMA de um valor diferente só chega até aqui depois
    # que o operador leu, na tela, qual valor sai e qual entra.
    corrects_email = wants_contact_correction or (save_receipt_contact and bool(receipt_email) and not email)
    corrects_phone = wants_contact_correction
    # ⚠️ O documento não entra na correção de CONTATO — nem com a palavra do
    # operador: o CPF pedido nesta venda pode ser o do marido, o da empresa, o
    # de quem for. O único caminho que reescreve ``customer.document`` é a ordem
    # NOMEADA de salvar o CPF da nota no cadastro.
    corrects_tax_id = save_receipt_tax_id and bool(receipt_tax_id) and not tax_id

    if not any((raw_ref, name, phone, fill_tax_id, fill_email, address)):
        return {}
    _refuse_invalid_customer_tax_id(tax_id)

    try:
        from shopman.guestman.models import ContactPoint, Customer
        from shopman.guestman.services import address as address_service
    except ImportError:
        logger.warning("pos_customer_persist_skipped_guestman_unavailable")
        return {}

    # O CPF PEDIDO PARA A NOTA só identifica quando não há mais nada.
    #
    # Se o operador já disse de quem é a venda (ref, telefone, e-mail do
    # cadastro), o documento da nota é FISCAL e mais nada: o cliente pode pedir a
    # nota no CPF da esposa, e deixar isso decidir o dono da venda mandaria para
    # ela os PONTOS de fidelidade, o HISTÓRICO, e — pior — traria a FAIXA DE
    # PREÇO e as RESTRIÇÕES ALIMENTARES dela para um pedido que não é dela. Duas
    # identificações discordando, com a silenciosa vencendo.
    #
    # Mas quando ninguém foi identificado, esse CPF é a única identidade que
    # existe, e ignorá-lo criaria um cliente DUPLICADO a cada venda de quem só
    # pede nota — que é a maioria. Aí ele resolve normalmente, igual ao
    # auto-cadastro por CPF que a busca de cliente já faz.
    identified = bool(raw_ref or phone or tax_id or email)
    resolve_tax_id = tax_id if identified else fill_tax_id
    # Mesma regra para o e-mail: ele só identifica quando o operador mandou
    # salvá-lo E não há mais nada. É o que faz "Salvar como cliente?" numa venda
    # anônima ACHAR quem já existe em vez de criar um duplicado por venda.
    resolve_email = email if identified else fill_email

    with transaction.atomic():
        customer = _resolve_pos_customer(
            Customer,
            ref=raw_ref,
            phone=phone,
            tax_id=resolve_tax_id,
            email=resolve_email,
            require_selection=bool((name or phone or tax_id or email or payload.get("_receipt_registration")) and not raw_ref),
        )
        if customer is not None:
            try:
                # Customer vem PRIMEIRO. ContactPoint, identificador, endereco e
                # metadata abaixo so podem nascer enquanto esta linha ativa
                # estiver travada; a instancia usada passa a ser a releitura
                # posterior a qualquer espera pela exclusao.
                customer = account_service.lock_active_customer(customer_pk=customer.pk)
            except account_service.AccountUnavailable as exc:
                raise PosCustomerUnavailable(
                    "O cadastro selecionado não está disponível. Busque o cliente novamente.",
                ) from exc
        created = customer is None
        # O número é NOVO neste cadastro? Medido antes de qualquer escrita: só o
        # telefone que o balcão grava agora pede confirmação ao titular (D4), e
        # a venda seguinte com o mesmo número não pede de novo.
        phone_is_new = bool(phone) and (
            created
            or not ContactPoint.objects.filter(
                customer=customer,
                type__in=(ContactPoint.Type.PHONE, ContactPoint.Type.WHATSAPP),
                value_normalized=phone,
            ).exists()
        )
        # A correção vale para o cadastro que o REF apontou — e para mais
        # ninguém. Se o resolve caiu em outro cliente (ou criou um), corrigir
        # contato reescreveria o contato de quem não estava em jogo.
        on_associated = customer is not None and customer.ref == raw_ref
        correct_phone = corrects_phone and on_associated
        correct_email = corrects_email and on_associated
        correct_tax_id = corrects_tax_id and on_associated
        correct_name = wants_name_correction and on_associated
        # ⚠️ ANTES de qualquer escrita. ``Customer.save()`` espelha e-mail num
        # ContactPoint e o UNIQUE (type, value_normalized) é GLOBAL: gravar um
        # endereço que já é de outro cadastro estourava IntegrityError lá
        # dentro — que a view não sabia ler e virava HTTP 500 com a venda
        # travada e o cliente na frente. Aqui o dono é olhado ANTES, e a recusa
        # sai RICA (quem é o dono, por qual campo, e as saídas de um toque).
        _guard_receipt_contact_owner(customer, email=fill_email, tax_id=fill_tax_id)
        # DEPOIS do dono, e não antes: quando o CPF da nota já é de OUTRO
        # cadastro, a recusa rica (com os dois nomes e as saídas de um toque) é
        # a que serve ao balcão. Este guarda é para o outro caso — o documento
        # está livre, mas o cadastro em jogo já tem um DIFERENTE.
        _guard_receipt_tax_id_overwrite(
            customer,
            tax_id=fill_tax_id,
            overwriting=correct_tax_id,
            confirmed=save_receipt_tax_id_confirmed,
        )
        if customer is None:
            first_name, last_name = split_full_name(name)
            fallback = ("", "") if payload.get("_receipt_registration") else _fallback_customer_name(phone=phone, tax_id=fill_tax_id, email=fill_email)
            customer = Customer.objects.create(
                ref=Customer.generate_ref(),
                first_name=first_name or fallback[0],
                last_name=last_name or fallback[1],
                phone=phone,
                email=fill_email,
                document=fill_tax_id,
                source_system="pdv",
                created_by=operator_username,
                metadata={
                    "pos": {
                        "created_from_pos": True,
                        "first_operator": operator_username,
                        "captured_at": timezone.now().isoformat(),
                    }
                },
            )
        else:
            # Corrigir o contato no balcão é TROCAR (decisão da coordenação,
            # A4-1): o valor antigo deixa de abrir a conta. A troca vai ANTES
            # do merge dos campos, pelo Guestman, e o merge encontra o cache já
            # no valor novo. Os pedidos antigos guardam o contato de cada um;
            # o cadastro não precisa reter a chave para lembrar.
            if correct_phone and phone and phone != customer.phone:
                _replace_pos_contact(customer, "phone", phone)
            if correct_email and fill_email and fill_email != customer.email:
                _replace_pos_contact(customer, "email", fill_email)
            _merge_pos_customer_fields(
                customer,
                name=name,
                phone=phone,
                tax_id=fill_tax_id,
                email=fill_email,
                operator_username=operator_username,
                correct_phone=correct_phone,
                correct_email=correct_email,
                correct_tax_id=correct_tax_id,
                correct_name=correct_name,
            )

        if phone:
            _ensure_contact_point(
                ContactPoint, customer, ContactPoint.Type.PHONE, phone, promote=correct_phone,
            )
            if phone_is_new:
                # Digitado no balcão, o número ainda não é prova de nada: o
                # titular confirma no WhatsApp ou com o código certo do SMS, e
                # até lá ele não resolve para a conta.
                phone_confirmation.request_on_commit(customer.ref, phone)
        if fill_email:
            _ensure_contact_point(
                ContactPoint, customer, ContactPoint.Type.EMAIL, fill_email, promote=correct_email,
            )
        if fill_tax_id:
            _ensure_customer_identifier(customer.ref, "cpf", fill_tax_id)
        if address:
            _ensure_customer_address(address_service, customer.ref, address, structured_address)
        _remember_fiscal_prefs(customer, payload)
        # Os padrões EXPLÍCITOS (o operador virou o interruptor no cadastro
        # novo) vêm depois do gravador passivo, e mandam: ele só liga; estes
        # dizem o valor.
        explicit_prefs = payload.get("fiscal_prefs")
        if isinstance(explicit_prefs, dict) and _merge_fiscal_prefs(customer, explicit_prefs):
            customer.save(update_fields=["metadata", "updated_at"])

        customer.refresh_from_db()
        return {
            "ref": customer.ref,
            "name": customer.name,
            "phone": customer.phone,
            "tax_id": customer.document,
            "email": customer.email,
            "price_tier": customer.primary_price_tier.ref if customer.primary_price_tier_id else "",
            "price_tiers": [tier.ref for tier in customer.price_tiers.all()],
            # "criei agora" ≠ "achei": a tela distingue o cadastro recém-criado.
            "created": created,
        }


def _merge_fiscal_prefs(customer, incoming: dict) -> bool:
    """UM escritor para os padrões fiscais EXPLÍCITOS em ``metadata["fiscal_prefs"]``.

    Dois caminhos chegam aqui: o perfil do balcão (liga E desliga um cadastro
    que existe) e o cadastro novo pelo resolve (os interruptores viajam junto
    com o "Cadastrar cliente"). Parcial: só as chaves presentes mudam, e sempre
    como ``bool``. Não salva — quem chama grava junto com o resto. Devolve se
    algum valor mudou de fato.
    """
    if not isinstance(incoming, dict):
        raise OperatorRefusal(
            "As preferências de nota não foram lidas. Confira CPF na nota e envio por e-mail.",
            code="fiscal_prefs_invalid",
            recovery="Confira CPF na nota e envio por e-mail.",
        )
    metadata = dict(customer.metadata or {})
    prefs = dict(metadata.get("fiscal_prefs") or {})
    changed = False
    for key in ("cpf_na_nota", "email_receipt"):
        if key in incoming:
            value = bool(incoming[key])
            changed = changed or prefs.get(key) != value
            prefs[key] = value
    metadata["fiscal_prefs"] = prefs
    customer.metadata = metadata
    return changed


def _remember_fiscal_prefs(customer, payload: dict) -> None:
    """O cliente optou uma vez → a próxima venda já vem PRÉ-MARCADA (editável).

    Só grava opt-IN (marcou nesta venda → lembra). Desmarcar numa venda não
    apaga a preferência: pode ser só "hoje não" — esquecer de verdade é gesto
    de cadastro (Admin), não efeito colateral de uma venda. O PDV lê isto na
    lookup projection e pré-seta o toggle fiscal / o canal de e-mail.
    """
    # A preferência lembrada é sobre a NOTA, então lê o campo da nota.
    document_only = {
        choice["field"] for choice in (payload.get("receipt_identity_choices") or [])
        if choice.get("choice") == "receipt_only"
    }
    # Documento de terceiro não ensina preferências fiscais ao cliente atual.
    wants_fiscal = "tax_id" not in document_only and bool(str(payload.get("fiscal_tax_id") or "").strip())
    wants_email = "email" not in document_only and "email" in (payload.get("receipt_channels") or [])
    if not (wants_fiscal or wants_email):
        return
    metadata = dict(customer.metadata or {})
    prefs = dict(metadata.get("fiscal_prefs") or {})
    changed = False
    if wants_fiscal and not prefs.get("cpf_na_nota"):
        prefs["cpf_na_nota"] = True
        changed = True
    if wants_email and not prefs.get("email_receipt"):
        prefs["email_receipt"] = True
        changed = True
    if changed:
        metadata["fiscal_prefs"] = prefs
        customer.metadata = metadata
        customer.save(update_fields=["metadata", "updated_at"])


def _guard_receipt_contact_owner(customer, *, email: str, tax_id: str) -> None:
    """O dono do contato é olhado ANTES da escrita — nunca depois, no INSERT.

    Quando o operador MANDA gravar o e-mail (ou o CPF) do comprovante no
    cadastro, o valor pode já ser de outra pessoa. Sem esta checagem a recusa
    nascia lá embaixo: ``Customer.save()`` espelha o e-mail num ``ContactPoint``
    cujo UNIQUE ``(type, value_normalized)`` é GLOBAL, o ``IntegrityError``
    subia por dentro do merge — onde era lido como conflito de TELEFONE — ou
    escapava da view como HTTP 500, com a venda travada e o cliente na frente.

    Aqui vira a MESMA recusa rica das outras portas do PDV: 422 com o campo, os
    dois cadastros nomeados e as saídas de um toque (atender o outro, manter
    quem está na comanda, unificar, liberar o contato do cadastro desativado).
    """
    from shopman.guestman.models import ContactPoint

    if email:
        owner = _contact_owner(ContactPoint.Type.EMAIL, email)
        if owner is not None and (customer is None or owner.pk != customer.pk):
            raise _pos_owner_conflict(customer, owner, "email")
    if tax_id:
        owner = _identifier_owner("cpf", tax_id)
        if owner is not None and (customer is None or owner.pk != customer.pk):
            raise _pos_owner_conflict(customer, owner, "cpf")


def _guard_receipt_tax_id_overwrite(
    customer, *, tax_id: str, overwriting: bool, confirmed: bool,
) -> None:
    """SOBRESCREVER o documento do cadastro exige a reconfirmação. Preencher, não.

    A assimetria é o ponto. Cadastro sem CPF aprende o da nota com a ordem
    simples, como sempre — é o caso frequente do balcão, e atrito no caminho
    comum vira clique de reflexo. O que para aqui é o cadastro que diz 111
    recebendo 222: ali não se corrige um contato, troca-se o documento pelo qual
    a Receita conhece aquela pessoa. CPF não muda na vida real, e a hipótese
    provável não é "o CPF de Ana mudou" — é "esta nota é de outra pessoa".

    A tela já cobra a segunda palavra antes de deixar a ordem viajar. Esta é a
    gêmea de servidor, na mesma forma que ``release_pos_customer_contact`` já
    usa: sem ``confirmed``, a ordem não acontece — e o cadastro fica intacto.

    ⚠️ Recusar aqui NÃO tira a nota de ninguém: o ``fiscal_tax_id`` da venda é
    fato da venda e continua indo para o CPF informado. O que se recusa é
    gravar por cima do cadastro.
    """
    if not overwriting or confirmed:
        return
    current = _digits(str(getattr(customer, "document", "") or ""))
    if not current or current == tax_id:
        return
    raise PosTaxIdOverwriteError(
        f"Trocar o CPF do cadastro de {customer.name} ({current} sai, {tax_id} entra) "
        "precisa de confirmação. Sem ela o cadastro fica como está, e a nota vai "
        "para o CPF informado de qualquer jeito.",
    )


def _resolve_pos_customer(Customer, *, ref: str, phone: str, tax_id: str, email: str, require_selection: bool = False):
    candidates: dict[int, object] = {}
    evidence: dict[int, set[str]] = {}

    def add(candidate, source: str) -> None:
        if candidate is None:
            return
        candidates[candidate.pk] = candidate
        evidence.setdefault(candidate.pk, set()).add(source)

    if ref:
        selected = Customer.objects.filter(ref=ref, is_active=True).first()
        if selected is None:
            raise OperatorRefusal("O cadastro selecionado não está disponível. Busque o cliente novamente.")
        add(selected, "ref")
    if phone:
        from shopman.guestman.services import customer as customer_service

        add(customer_service.get_by_phone(phone), "phone")
    if tax_id:
        # TODOS os cadastros ativos do documento, não "o" cadastro: o Core não
        # trava CPF único (quem junta cadastro repetido é a unificação), e a
        # leitura de um só quebrava a busca do balcão com dois. Cada um vira
        # candidato, e o conflito abaixo dá a escolha ao operador.
        document = _digits(tax_id)
        for found in Customer.objects.filter(document=document, is_active=True) if document else ():
            add(found, "document")
        add(_find_customer_identifier("cpf", tax_id), "cpf")
    if email:
        from shopman.guestman.services import customer as customer_service

        add(customer_service.get_by_email(email), "email")

    if not candidates:
        return None
    if len(candidates) == 1:
        if require_selection:
            # Novo cadastro não autoriza reutilizar ou preencher o
            # cadastro encontrado. O operador deve selecioná-lo explicitamente.
            raise _pos_customer_conflict(candidates, evidence)
        return next(iter(candidates.values()))

    detail = ", ".join(
        f"{getattr(customer, 'ref', customer_id)} via {'/'.join(sorted(evidence.get(customer_id, ())))}"
        for customer_id, customer in candidates.items()
    )
    logger.info("pos_customer_conflict %s", detail)
    raise _pos_customer_conflict(candidates, evidence)


# Qual campo digitado brigou com o cadastro associado — e como isso se chama no
# balcão. A frase é curta de propósito: o operador tem cliente na frente e as
# saídas de um toque estão logo abaixo dela, na tela.
_CONFLICT_FIELDS: dict[str, tuple[str, str]] = {
    "phone": ("customer_phone", "Este WhatsApp já é de outro cadastro."),
    "document": ("customer_tax_id", "Este CPF/CNPJ já é de outro cadastro."),
    "cpf": ("customer_tax_id", "Este CPF/CNPJ já é de outro cadastro."),
    "email": ("customer_email", "Este e-mail já é de outro cadastro."),
}


def _pos_customer_conflict(candidates: dict, evidence: dict) -> PosCustomerConflict:
    """Monta a recusa com a estrutura que a TELA precisa para dar a saída.

    Um 422 com frase seca deixaria o operador sem caminho: ele digitou um
    telefone e o sistema disse não. A recusa carrega quem está na comanda
    (achado pelo ``ref``), quem é dono do valor digitado, e por qual campo os
    dois discordam — as três coisas que a gêmea na tela precisa nomear.
    """
    ref_pk = next((pk for pk, sources in evidence.items() if "ref" in sources), None)
    intruding = set()
    for pk, sources in evidence.items():
        if pk != ref_pk:
            # ``document`` (o campo do cadastro) e ``cpf`` (o identificador) são o
            # mesmo valor digitado: um campo só, e a frase do CPF.
            intruding |= {"document" if source == "cpf" else source for source in sources - {"ref"}}

    field = ""
    message = (
        "Os dados do cliente apontam para cadastros diferentes. "
        "Revise telefone, CPF/CNPJ ou e-mail antes de fechar."
    )
    if len(intruding) == 1 or (len(candidates) == 1 and intruding):
        source = next(source for source in ("phone", "email", "document", "cpf") if source in intruding)
        field, message = _CONFLICT_FIELDS.get(source, ("", message))

    rows = [
        _conflict_row(customer, sorted(evidence.get(pk, ())))
        for pk, customer in candidates.items()
    ]
    return PosCustomerConflict(message, field=field, candidates=rows)


def _conflict_row(customer, sources: list[str]) -> dict:
    """Um lado da recusa, do jeito que a tela lê."""
    return {
        "ref": customer.ref,
        "name": customer.name,
        "phone": customer.phone,
        "email": customer.email,
        "tax_id": customer.document,
        "matched_by": sources,
        # "É o que está na comanda" × "é o dono do que você digitou": a tela
        # nomeia os dois lados, e é isso que faz a escolha ser do operador.
        "is_current": "ref" in sources,
        # ⚠️ Dono DESATIVADO. O resolve só enxerga cliente ativo, os UNIQUEs do
        # banco enxergam todos: quando o dono do contato está desativado o
        # conflito nasce lá embaixo, no INSERT, e o operador nem conseguia
        # descobrir de quem era o número. A tela tem copy e saída próprias.
        "owner_inactive": not customer.is_active,
        # ⚠️ Dono SEM ROSTO — o cadastro que só tem o dado, sem nome de gente.
        # Ele nasce sozinho toda vez que alguém pede a nota no balcão (o
        # `_receipt_registration` cria sem nome nenhum) ou recebe o rótulo de
        # espera "Cliente 0011". Quem decide isso é `should_refresh_name`, a
        # MESMA régua que o resolve usa para saber se pode escrever um nome por
        # cima — duas definições de "sem nome" divergiriam no primeiro
        # "Cliente Doc 4477", que tem nome no campo e nenhum rosto atrás.
        #
        # A tela precisa saber porque a pergunta muda de natureza: "qual dos
        # dois você está atendendo?" não existe quando um dos dois não é
        # ninguém. Ali só há um cliente e um dado solto para entregar a ele.
        "owner_unnamed": should_refresh_name(customer),
    }


# O tipo do ContactPoint traduzido para a fonte do conflito. Hoje os dois
# vocabulários coincidem ("phone"/"email"), e o mapa existe para que passem a
# divergir sem que a recusa emudeça.
_CONTACT_CONFLICT_SOURCE: dict[str, str] = {
    "phone": "phone",
    "whatsapp": "phone",
    "email": "email",
}


# A mesma frase, quando o dono é um cadastro DESATIVADO: "já é de outro
# cadastro" manda o operador procurar alguém que ele não vai achar na busca.
_CONFLICT_FIELDS_INACTIVE: dict[str, str] = {
    "phone": "Este WhatsApp está preso num cadastro desativado.",
    "document": "Este CPF/CNPJ está preso num cadastro desativado.",
    "cpf": "Este CPF/CNPJ está preso num cadastro desativado.",
    "email": "Este e-mail está preso num cadastro desativado.",
}


def _customer_by_ref_any_state(customer_ref: str):
    """O cadastro do ``ref``, ativo ou não — quem está na comanda é ele mesmo."""
    if not customer_ref:
        return None
    from shopman.guestman.models import Customer

    return Customer.objects.filter(ref=customer_ref).first()


def _contact_owner(contact_type: str, value: str):
    """De QUEM é o contato — olhando o banco como o banco olha.

    ⚠️ ``_resolve_pos_customer`` só enxerga cliente ATIVO (os services do
    Guestman filtram ``is_active=True``); ``customers_unique_contact_value`` e
    ``unique_customer_phone`` são GLOBAIS. Com o dono desativado o resolve não
    gera candidato, não há conflito rico, e a recusa só aparece no INSERT — como
    frase seca, sobre um cadastro invisível na busca. Aqui não há filtro.
    """
    if not value:
        return None
    from shopman.guestman.models import ContactPoint, Customer

    contact = (
        ContactPoint.objects.select_related("customer")
        .filter(type=contact_type, value_normalized=value)
        .first()
    )
    if contact is not None:
        return contact.customer
    # Sem ContactPoint, o cache do próprio cadastro ainda segura o UNIQUE.
    if contact_type == ContactPoint.Type.PHONE:
        return Customer.objects.filter(phone=value).first()
    if contact_type == ContactPoint.Type.EMAIL:
        return Customer.objects.filter(email__iexact=value).first()
    return None


def _identifier_owner(identifier_type: str, identifier_value: str):
    """De quem é o identificador fiscal — sem filtro de ativo (ver ``_contact_owner``)."""
    value = (identifier_value or "").strip()
    if not value:
        return None
    from shopman.guestman.models import Customer

    try:
        from shopman.guestman.contrib.identifiers.models import CustomerIdentifier
    except ImportError:
        # silêncio-deliberado: o contrib de identificadores é OPCIONAL; sem ele
        # a posse do documento é respondida pelo `Customer.document` logo
        # abaixo. App não instalado não é falha — gritar seria alarme por
        # configuração legítima.
        pass
    else:
        ident = (
            CustomerIdentifier.objects.select_related("customer")
            .filter(identifier_type=identifier_type, identifier_value=value)
            .first()
        )
        if ident is not None:
            return ident.customer
    return Customer.objects.filter(document=value).first()


def _pos_owner_conflict(current, owner, source: str) -> PosCustomerConflict:
    """A recusa RICA para o conflito que só o BANCO viu.

    Os UNIQUEs globais recusam depois do resolve, e o que sobrava era uma frase
    seca — "Contato já pertence a outro cliente." — sem dizer de quem é nem o
    que fazer. Beco sem saída com o cliente esperando no balcão. Aqui se monta a
    mesma estrutura que o resolve devolve, com o dono REAL nomeado, para que a
    tela ofereça as mesmas saídas de um toque.
    """
    field, message = _CONFLICT_FIELDS.get(
        source,
        ("", "Os dados do cliente apontam para cadastros diferentes."),
    )
    if owner is not None and not owner.is_active:
        message = _CONFLICT_FIELDS_INACTIVE.get(source, message)

    rows = []
    if current is not None:
        rows.append(_conflict_row(current, ["ref"]))
    if owner is not None and (current is None or owner.pk != current.pk):
        rows.append(_conflict_row(owner, [source]))
    logger.info(
        "pos_customer_owner_conflict source=%s current=%s owner=%s owner_active=%s",
        source,
        getattr(current, "ref", ""),
        getattr(owner, "ref", ""),
        getattr(owner, "is_active", None),
    )
    return PosCustomerConflict(message, field=field, candidates=rows)


def _merge_pos_customer_fields(
    customer,
    *,
    name: str,
    phone: str,
    tax_id: str,
    email: str,
    operator_username: str,
    correct_phone: bool = False,
    correct_email: bool = False,
    correct_tax_id: bool = False,
    correct_name: bool = False,
) -> None:
    """Preenche LACUNA por padrão; CORRIGE só com a ordem do campo.

    A regra normal é só-preenche-lacuna: nada digitado nesta venda reescreve o
    cadastro de ninguém. Mas isso deixava o telefone errado sem conserto pelo
    balcão — o operador via o número trocado na tela e a única saída era o
    Admin. Os três ``correct_*`` são a palavra explícita do operador (confirmada
    na tela, com os dois valores nomeados) para o cliente identificado por ref.

    ⚠️ São TRÊS e não um: mandar salvar o e-mail do comprovante não é
    autorização para trocar o telefone, e a ordem sobre o CPF da nota não vem
    de carona na correção de contato.
    """
    first_name, last_name = split_full_name(name)
    updates: list[str] = []

    if first_name and (correct_name or should_refresh_name(customer)):
        customer.first_name = first_name
        updates.append("first_name")
        if correct_name or last_name:
            customer.last_name = last_name
            updates.append("last_name")
    elif last_name and not customer.last_name:
        customer.last_name = last_name
        updates.append("last_name")

    if phone and (not customer.phone or (correct_phone and phone != customer.phone)):
        customer.phone = phone
        updates.append("phone")
    if email and (not customer.email or (correct_email and email != customer.email)):
        customer.email = email
        updates.append("email")
    # ⚠️ O documento não entra na correção de CONTATO: o CPF pedido nesta venda
    # pode ser o do marido, o da empresa, o de quem for — é pedido de NOTA, não
    # identidade, e trocá-lo de carona numa correção de telefone seria o mesmo
    # gravar-calado que este caminho existe para acabar. Só a ordem NOMEADA de
    # salvar o CPF da nota no cadastro (``correct_tax_id``) reescreve.
    if tax_id and (not customer.document or (correct_tax_id and tax_id != customer.document)):
        customer.document = tax_id
        updates.append("document")

    metadata = dict(customer.metadata or {})
    pos_meta = dict(metadata.get("pos") or {})
    pos_meta.update({
        "last_operator": operator_username,
        "last_capture_at": timezone.now().isoformat(),
    })
    captured = sorted(k for k, v in {
        "name": name,
        "phone": phone,
        "tax_id": tax_id,
        "email": email,
    }.items() if v)
    if captured:
        pos_meta["last_captured_fields"] = captured
    metadata["pos"] = pos_meta
    if metadata != (customer.metadata or {}):
        customer.metadata = metadata
        updates.append("metadata")

    if updates:
        try:
            customer.save(update_fields=sorted(set(updates + ["updated_at"])))
        except IntegrityError as exc:
            # `unique_customer_phone` — o número corrigido já é o cache de outro
            # cadastro (inativo, ou sem ContactPoint, e por isso invisível para
            # o resolve). Vira a MESMA recusa RICA dos contatos: com o dono
            # nomeado, a tela oferece atender, unificar ou liberar o número.
            from shopman.guestman.models import ContactPoint

            raise _pos_owner_conflict(
                customer, _contact_owner(ContactPoint.Type.PHONE, phone), "phone",
            ) from exc


def _replace_pos_contact(customer, field: str, value: str) -> None:
    """Troca o telefone ou o e-mail principal na correção do balcão.

    O antigo SAI: o ``ContactPoint`` é apagado e a chave de login do mesmo valor
    vai junto (``replace_primary_contact`` do Guestman). Deixá-lo como
    secundário, "no histórico", mantinha o número que a operadora recicla
    abrindo a conta por OTP. Se o valor novo já for de outro cadastro, a
    recusa é a mesma recusa rica dos contatos, com o dono nomeado.
    """
    from shopman.guestman.models import ContactPoint
    from shopman.guestman.services import identity as identity_service

    contact_type = ContactPoint.Type.PHONE if field == "phone" else ContactPoint.Type.EMAIL
    try:
        with transaction.atomic():
            identity_service.replace_primary_contact(customer, field=field, new_value=value)
    except (identity_service.ContactPointOwnershipConflict, IntegrityError) as exc:
        raise _pos_owner_conflict(
            customer, _contact_owner(contact_type, value), _CONTACT_CONFLICT_SOURCE[contact_type],
        ) from exc
    setattr(customer, field, value)


def _ensure_contact_point(
    ContactPoint, customer, contact_type: str, value: str, *, promote: bool = False,
) -> None:
    """Garante o contato do cliente — e, na CORREÇÃO, promove-o a principal.

    ``promote`` só chega ligado quando o operador confirmou a troca na tela: o
    novo número passa a ser o principal e o cache do ``Customer`` acompanha. O
    antigo já saiu antes, por ``_replace_pos_contact``: corrigir é trocar, e o
    número velho não pode seguir abrindo a conta.
    """
    try:
        contact, created = ContactPoint.objects.get_or_create(
            type=contact_type,
            value_normalized=value,
            defaults={
                "customer": customer,
                "value_display": value,
                "is_primary": not ContactPoint.objects.filter(customer=customer, type=contact_type).exists(),
            },
        )
    except IntegrityError as exc:
        # `customers_unique_contact_value` é GLOBAL; o resolve só olha ativo.
        raise _pos_owner_conflict(
            customer, _contact_owner(contact_type, value), _CONTACT_CONFLICT_SOURCE.get(contact_type, ""),
        ) from exc
    if contact.customer_id != customer.pk:
        raise _pos_owner_conflict(
            customer, contact.customer, _CONTACT_CONFLICT_SOURCE.get(contact_type, ""),
        )
    if created and contact.is_primary:
        contact._sync_to_customer()
    elif promote and not contact.is_primary:
        contact.set_as_primary()


def _ensure_customer_identifier(customer_ref: str, identifier_type: str, identifier_value: str) -> None:
    try:
        from shopman.guestman.contrib.identifiers import IdentifierService

        IdentifierService.ensure_identifier(
            customer_ref=customer_ref,
            identifier_type=identifier_type,
            identifier_value=identifier_value,
            is_primary=True,
            source_system="pdv",
        )
    except ValueError as exc:
        # O identificador já é de outro cadastro. Nomeia o dono REAL: o
        # `find_by_identifier` do Core exige cliente ativo e devolveria vazio
        # justamente no caso em que o operador mais precisa saber de quem é.
        raise _pos_owner_conflict(
            _customer_by_ref_any_state(customer_ref),
            _identifier_owner(identifier_type, identifier_value),
            identifier_type,
        ) from exc


class PosCustomerMergeError(OperatorRefusal):
    """A unificação pedida pelo balcão não pode acontecer — e a frase diz por quê."""


def merge_pos_customers(*, source_ref: str, target_ref: str, operator_username: str) -> dict:
    """Unifica DOIS cadastros que são a MESMA pessoa, a pedido do balcão.

    É a terceira saída do conflito de contato: nem "atender o outro", nem
    "manter quem está na comanda" — os dois são a mesma pessoa e viram um. O
    ``MergeService`` do Guestman faz o trabalho inteiro (contatos, identidades,
    identificadores, endereços, preferências, consentimentos, timeline, pedidos
    e fidelidade), grava um ``MergeAudit`` com snapshot e abre janela de
    ``undo``. Aqui só se traduz o pedido do balcão e a recusa.

    ``source`` é quem DESAPARECE (fica desativado, com nota apontando o alvo) e
    ``target`` é quem SOBREVIVE — a comanda segue no alvo. O operador confirmou
    na tela que é a mesma pessoa: essa é a evidência que o gate G6 exige, e ela
    viaja assinada com quem disse.
    """
    from shopman.guestman.contrib.merge import MergeService
    from shopman.guestman.exceptions import CustomerError
    from shopman.guestman.gates import GateError
    from shopman.guestman.models import Customer

    source_ref = (source_ref or "").strip()
    target_ref = (target_ref or "").strip()
    if not source_ref or not target_ref:
        raise PosCustomerMergeError("Escolha os dois cadastros que serão unificados.")
    if source_ref == target_ref:
        raise PosCustomerMergeError("Os dois cadastros são o mesmo.")

    try:
        with transaction.atomic():
            # As duas linhas de Customer vêm antes de qualquer filho movido
            # pelo MergeService. A ordem por PK é estável inclusive quando dois
            # operadores tentam unificações invertidas.
            locked = list(
                Customer.objects.select_for_update()
                .filter(ref__in=(source_ref, target_ref))
                .order_by("pk")
            )
            by_ref = {customer.ref: customer for customer in locked}
            source = by_ref.get(source_ref)
            target = by_ref.get(target_ref)
            if source is None or target is None:
                raise PosCustomerMergeError("Cadastro não encontrado.")
            # Revalida DEPOIS da espera. Sem isto uma exclusão vencedora deixava
            # o merge mover contatos/endereços usando as instâncias antigas.
            if not source.is_active:
                raise PosCustomerMergeError(
                    "O cadastro que sairia já está desativado. Unifique na outra direção.",
                )
            if not target.is_active:
                raise PosCustomerMergeError(
                    "O cadastro que ficaria está desativado. Reative-o antes de unificar.",
                )

            result = MergeService.merge(
                source,
                target,
                evidence={
                    # A chave que o gate G6 conhece. As outras duas são o contexto
                    # da auditoria: quem disse, e de onde.
                    "staff_override": True,
                    "operator_confirmed": True,
                    "source_surface": "pdv",
                },
                actor=operator_username or "pdv",
            )
            target.refresh_from_db()
    except GateError as exc:
        # A frase do Core é de engenharia e em inglês; o balcão lê português.
        logger.warning("pos_customer_merge_denied gate=%s", exc, exc_info=True)
        raise PosCustomerMergeError("Não foi possível unificar os cadastros.") from exc
    except CustomerError as exc:
        logger.warning("pos_customer_merge_denied customer_error=%s", exc, exc_info=True)
        if not source.is_active:
            raise PosCustomerMergeError(
                "O cadastro que sairia já está desativado. Unifique na outra direção.",
            ) from exc
        if not target.is_active:
            raise PosCustomerMergeError(
                "O cadastro que ficaria está desativado. Reative-o antes de unificar.",
            ) from exc
        raise PosCustomerMergeError("Não foi possível unificar os cadastros.") from exc

    logger.info(
        "pos_customer_merged source=%s target=%s operator=%s audit=%s",
        result.source_ref,
        result.target_ref,
        operator_username,
        result.audit_id,
    )
    return {
        "source_ref": result.source_ref,
        "target_ref": result.target_ref,
        # O comprovante da unificação, para desfazer dentro da janela.
        "audit_id": result.audit_id,
        "undo_deadline": _merge_undo_deadline(result.audit_id),
        "customer": {
            "ref": target.ref,
            "name": target.name,
            "phone": target.phone,
            "email": target.email,
            "tax_id": target.document,
        },
        # O que MUDOU de dono — é o resumo que a tela mostra ao operador.
        "migrated": {
            "contact_points": result.migrated_contact_points,
            "identifiers": result.migrated_identifiers,
            "addresses": result.migrated_addresses,
            "orders": result.migrated_orders,
            "loyalty": result.loyalty_merged,
        },
    }


class PosContactReleaseError(OperatorRefusal):
    """O contato não pode ser liberado — e a frase diz por quê."""


# O campo da tela → (tipo de ContactPoint, campo cache no Customer).
_RELEASABLE_CONTACT: dict[str, tuple[str, str]] = {
    "customer_phone": ("phone", "phone"),
    "customer_email": ("email", "email"),
}


def _merge_audit_at_risk(released_pk: str, bucket: str) -> str:
    """A unificação cujo DESFAZER esta liberação degrada — ou vazio.

    O ``MergeService.undo`` devolve os registros migrados pelos PKs guardados no
    snapshot, e um PK apagado não volta: a unificação desfeita nasce incompleta,
    em silêncio. Aqui se olha, ANTES de apagar, se algum ``MergeAudit`` ainda
    dentro da janela carrega este PK — e o vínculo fica gravado no rastro para
    que a tela de desfazer avise quem for desfazer.

    ⚠️ A varredura é em Python e não no banco de propósito: o ``snapshot`` é
    JSON e a busca por elemento de lista dentro dele não é portável entre
    backends. O conjunto é minúsculo — só as unificações das últimas 24h, que
    são as únicas em que o desfazer ainda existe.
    """
    if not released_pk:
        return ""
    try:
        from datetime import timedelta

        from shopman.guestman.contrib.merge.models import MergeAudit, MergeStatus

        janela = timezone.now() - timedelta(hours=MergeAudit.UNDO_WINDOW_HOURS)
        recentes = MergeAudit.objects.filter(status=MergeStatus.COMPLETED, merged_at__gte=janela)
        for audit in recentes:
            if released_pk in [str(pk) for pk in (audit.snapshot.get(bucket) or [])]:
                return str(audit.pk)
    # Falhar aqui não impede a liberação, mas CUSTA a ligação com a unificação —
    # e sem ela o desfazer volta a emagrecer calado, que é justamente o buraco
    # que este rastro nasceu para tapar. Por isso WARNING e não debug: alguém
    # precisa saber que o elo se perdeu. (A razão mora ACIMA do `except`: o
    # test_exception_hygiene_layers exige o `logger.` a até ~4 linhas dele.)
    except Exception:
        logger.warning(
            "pos_contact_release_merge_scan_failed pk=%s — rastro fica sem o elo da unificação",
            released_pk,
            exc_info=True,
        )
    return ""


def release_pos_customer_contact(
    *, field: str, value: str, operator_username: str, confirmed: bool = False,
) -> dict:
    """LIBERA um contato preso num cadastro DESATIVADO — deixando RASTRO.

    A saída do beco que o merge não resolve: o ``MergeService`` recusa unificar
    quando qualquer um dos lados está inativo, e é justamente o cadastro
    desativado que segura o número no UNIQUE global. Sem isto, o operador vê
    "este WhatsApp já é de outro cadastro", não acha esse cadastro na busca (ela
    só enxerga ativo) e a venda para.

    ⚠️ Só sobre cadastro DESATIVADO. Se o dono está ativo, o caminho é atender
    esse cliente ou unificar — liberar ali seria roubar o contato de alguém em
    silêncio, exatamente o que este PR existe para impedir.

    ⚠️ ``confirmed`` é a RECONFIRMAÇÃO, e ela é obrigatória. O gesto apaga um
    ``ContactPoint`` (ou um ``CustomerIdentifier``) e não tem desfazer — a
    fricção mora aqui, no ato destrutivo, e não no passo seguinte. É a gêmea da
    recusa que a tela mostra: sem a segunda palavra do operador, nada acontece.

    E antes de apagar se grava o ``ContactRelease``: o valor, o tipo, a ficha de
    origem, o PK que some, quem liberou e quando. É por isso que a
    reconfirmação pode prometer que dá para reconstruir — e é por isso que a
    tela de desfazer unificação consegue avisar quando um contato dela foi solto.
    """
    from shopman.guestman.models import ContactPoint, Customer

    from shopman.shop.models import ContactRelease, ReleasedContactKind

    is_tax_id = field == "customer_tax_id"
    contact_type, cache_field = _RELEASABLE_CONTACT.get(field, ("", ""))
    if not contact_type and not is_tax_id:
        raise PosContactReleaseError("Este campo não pode ser liberado pelo balcão.")

    if is_tax_id:
        value = _digits(value.strip())
    elif contact_type == "phone":
        value = _normalize_phone(value.strip())
    else:
        value = value.strip().lower()
    if not value:
        raise PosContactReleaseError("Informe o contato a liberar.")

    owner = _identifier_owner("cpf", value) if is_tax_id else _contact_owner(contact_type, value)
    if owner is None:
        raise PosContactReleaseError("Este contato não está preso em nenhum cadastro.")
    if owner.is_active:
        raise PosContactReleaseError(
            f"Este contato é de {owner.name}, um cadastro ativo. "
            "Atenda esse cliente ou unifique os cadastros.",
        )
    if not confirmed:
        raise PosContactReleaseError(
            f"Liberar apaga este contato do cadastro de {owner.name}. Confirme para continuar.",
        )

    with transaction.atomic():
        if is_tax_id:
            from shopman.guestman.contrib.identifiers.models import CustomerIdentifier

            alvo = CustomerIdentifier.objects.filter(identifier_type="cpf", identifier_value=value)
            # O retrato sai ANTES do delete: depois dele não há de onde tirar.
            existente = alvo.first()
            released_pk = str(existente.pk) if existente is not None else ""
            was_primary = bool(getattr(existente, "is_primary", False))
            kind = ReleasedContactKind.CPF
            merge_audit_id = _merge_audit_at_risk(released_pk, "identifiers")
            alvo.delete()
            Customer.objects.filter(pk=owner.pk, document=value).update(document="")
        else:
            alvo = ContactPoint.objects.filter(type=contact_type, value_normalized=value)
            existente = alvo.first()
            released_pk = str(existente.pk) if existente is not None else ""
            was_primary = bool(getattr(existente, "is_primary", False))
            kind = (
                ReleasedContactKind.PHONE
                if contact_type == "phone"
                else ReleasedContactKind.EMAIL
            )
            merge_audit_id = _merge_audit_at_risk(released_pk, "contact_points")
            alvo.delete()
            # `.update()` e não `.save()`: o save do Customer re-materializa o
            # ContactPoint a partir do cache, e o contato voltaria na hora.
            Customer.objects.filter(pk=owner.pk, **{cache_field: value}).update(**{cache_field: ""})

        rastro = ContactRelease.objects.create(
            kind=kind,
            value=value,
            released_from_ref=owner.ref,
            released_from_name=owner.name,
            released_pk=released_pk,
            was_primary=was_primary,
            merge_audit_id=merge_audit_id or None,
            actor=operator_username or "pdv",
        )

    logger.info(
        "pos_contact_released field=%s owner=%s operator=%s rastro=%s merge=%s",
        field,
        owner.ref,
        operator_username,
        rastro.pk,
        merge_audit_id or "-",
    )
    return {
        "field": field,
        "released_from": {"ref": owner.ref, "name": owner.name},
        # O comprovante da liberação: é por ele que a trilha se acha depois.
        "release_id": str(rastro.pk),
        # A unificação cujo desfazer ficou incompleto, quando há uma. A tela do
        # balcão não faz nada com isto; quem lê é a auditoria e o gestor.
        "merge_audit_id": merge_audit_id,
    }


def _merge_undo_deadline(audit_id: str) -> str:
    """Até quando a unificação pode ser desfeita (ISO), ou vazio se não der."""
    try:
        from shopman.guestman.contrib.merge.models import MergeAudit

        audit = MergeAudit.objects.filter(pk=audit_id).first()
        return audit.undo_deadline.isoformat() if audit and audit.undo_deadline else ""
    except Exception:
        # O balcão não mostra até quando a unificação do cliente pode ser desfeita.
        logger.warning("pos.customer_merge_undo_deadline_failed audit=%s", audit_id, exc_info=True)
        return ""


def _find_customer_identifier(identifier_type: str, identifier_value: str):
    try:
        from shopman.guestman.contrib.identifiers import IdentifierService

        return IdentifierService.find_by_identifier(identifier_type, identifier_value)
    except Exception:
        # Cliente que existe não é achado: o balcão pode criar um cadastro duplicado.
        logger.warning("pos.customer_identifier_lookup_failed type=%s", identifier_type, exc_info=True)
        return None


def _ensure_customer_address(address_service, customer_ref: str, formatted_address: str, structured: dict | None = None) -> None:
    structured = structured if isinstance(structured, dict) else {}
    place_id = str(structured.get("place_id") or "").strip()
    existing = address_service.find_by_place_id(customer_ref, place_id) if place_id else None
    if existing is None and address_service.has_address(customer_ref, formatted_address):
        return

    components = {
        key: str(structured.get(key) or "").strip()
        for key in (
            "route",
            "street_number",
            "neighborhood",
            "city",
            "state",
            "state_code",
            "postal_code",
            "country",
            "country_code",
        )
        if str(structured.get(key) or "").strip()
    }
    coordinates = _structured_coordinates(structured)
    complement = str(structured.get("complement") or "").strip()
    delivery_instructions = str(structured.get("delivery_instructions") or structured.get("reference") or "").strip()

    if existing is not None:
        updates = {
            "formatted_address": formatted_address,
            "place_id": place_id,
            **components,
        }
        if complement:
            updates["complement"] = complement
        if delivery_instructions:
            updates["delivery_instructions"] = delivery_instructions
        if coordinates:
            updates["latitude"] = coordinates[0]
            updates["longitude"] = coordinates[1]
        address_service.update_address(customer_ref, existing.id, **updates)
        return

    address_service.add_address(
        customer_ref=customer_ref,
        label="home",
        formatted_address=formatted_address,
        place_id=place_id or None,
        components=components,
        coordinates=coordinates,
        complement=complement,
        delivery_instructions=delivery_instructions,
        is_default=not address_service.has_any_address(customer_ref),
    )


def _structured_coordinates(structured: dict) -> tuple[float, float] | None:
    try:
        lat = float(structured.get("latitude"))
        lng = float(structured.get("longitude"))
    except (TypeError, ValueError):  # silêncio-deliberado: endereço sem coordenada legível segue sem coordenada
        return None
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        return None
    return lat, lng


def _fallback_customer_name(*, phone: str, tax_id: str, email: str) -> tuple[str, str]:
    if phone:
        return "Cliente", phone[-4:]
    if tax_id:
        return "Cliente", f"Doc {tax_id[-4:]}"
    if email:
        return "Cliente", email.split("@", 1)[0][:40]
    return "Cliente", "POS"


def should_refresh_name(customer) -> bool:
    current = f"{customer.first_name} {customer.last_name}".strip().lower()
    return not current or current.startswith("cliente ") or current == "cliente"


def _normalize_phone(value: str) -> str:
    if not value:
        return ""
    try:
        from shopman.utils.phone import normalize_phone

        return normalize_phone(value)
    except Exception:
        # O telefone segue cru: a busca do cliente por telefone pode não achá-lo.
        logger.warning("pos.phone_normalization_failed", exc_info=True)
        return value


def _digits(value: str) -> str:
    return "".join(ch for ch in str(value or "") if ch.isdigit())


def _channel_and_config(channel_ref: str) -> tuple[Channel, ChannelConfig]:
    try:
        channel = Channel.objects.get(ref=channel_ref)
    except Channel.DoesNotExist as exc:
        raise OperatorRefusal(f"Canal {channel_ref} não configurado. Contacte o suporte.") from exc
    return channel, ChannelConfig.for_channel(channel)
