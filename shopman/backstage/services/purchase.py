"""Write-side adapters for the Compras Backstage surface.

The Core packages own their invariants. This module only translates operator
gestures into those public/domain writes: Buyman costs and Stockman BUY moves.
"""

from __future__ import annotations

import hashlib
import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any
from urllib.parse import parse_qs, urlparse

from django.apps import apps
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.utils.module_loading import import_string
from django.utils.text import slugify
from shopman.utils.formatting import format_local

from shopman.backstage.projections.purchase import build_purchase, cost_origins
from shopman.shop.adapters.purchase_invoice_nfe import INVOICE_PRODUCT_MAP_KEYS, canonical_invoice_unit
from shopman.shop.services import sku_records
from shopman.shop.services.receiving_position import receiving_position
from shopman.shop.services.remote_mutations import (
    RemoteMutationInProgress,
    run_idempotent_mutation,
)

logger = logging.getLogger(__name__)


class PurchaseError(Exception):
    """Operator-facing purchase error with a stable code."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "purchase_error",
        field: str = "",
        status_code: int = 400,
        lines: list[dict[str, Any]] | None = None,
    ):
        super().__init__(message)
        self.code = code
        self.field = field
        self.status_code = status_code
        #: Erros por LINHA, quando o gesto foi em lote. Um lote recusado sem
        #: dizer qual linha errou obriga o operador a procurar no escuro.
        self.lines = lines or []


def refuse_buying_what_the_house_makes(sku: str, *, field: str = "sku") -> None:
    """A recusa do orquestrador, na forma que as telas do Compras mostram."""
    try:
        sku_records.refuse_buying_what_the_house_makes(sku)
    except ValidationError as exc:
        raise PurchaseError(exc.messages[0], code="material_is_produced_here", field=field) from exc


@dataclass(frozen=True)
class ResolvedReceiptLine:
    """Uma linha conferida do recebimento — sempre de um cadastro de compra.

    Tudo que a casa compra tem ``buyman.Material``: o insumo da massa e também
    a mercadoria que ela revende (chá, geleia, queijo). Quando a coisa comprada
    também se vende, o produto do catálogo tem **o mesmo SKU** e o mesmo
    estoque, então creditar o SKU do Material é creditar a prateleira da venda
    (ver shopman/shop/services/sku_namespace.py).
    """

    line_id: str
    material: Any
    conversion: Any | None
    purchase_qty: Decimal
    base_qty: Decimal
    #: Quantas unidades-base o ``total_cost_q`` paga (ver ``_paid_base_qty``).
    paid_base_qty: Decimal
    total_cost_q: int
    unit_cost_q: int
    expiry_date: Any | None
    note: str
    invoice_product_code: str
    invoice_lot: str
    checked: bool
    #: O que a NF-e declarou sobre o item (GTIN da unidade, o outro GTIN, NCM,
    #: CEST, unidade). Só a revenda (SKU que também se vende) usa: vira a
    #: primeira fonte da sugestão de catálogo do produto
    #: (``shop.services.product_enrichment``).
    invoice_ean: str = ""
    invoice_package_ean: str = ""
    #: O código de barras que o recebedor leu na embalagem ("Ler EAN"). Vira EAN
    #: do cadastro de compra do insumo ao confirmar (``_learn_material_eans``).
    scanned_ean: str = ""
    invoice_ncm: str = ""
    invoice_cest: str = ""
    invoice_unit: str = ""
    #: Grupo ICMS do item na nota (CST do regime normal ou CSOSN do Simples) e
    #: o valor de ST em centavos — o que diz se o item chegou com ST. O
    #: recebimento confere isso contra o perfil fiscal do produto.
    invoice_icms_cst: str = ""
    invoice_icms_csosn: str = ""
    invoice_st_value_q: int = 0
    #: A pessoa respondeu "está certo" à pergunta de custo (``_cost_doubts``).
    cost_confirmed: bool = False
    #: O que a NOTA diz desta linha, para o recebimento por exceção comparar
    #: com o que chegou: quantidade na unidade da linha (``None`` sem nota),
    #: valor em centavos, unidade comercial e o fator de embalagem que a nota
    #: sugere (``None`` quando não sugere).
    invoice_purchase_qty: Decimal | None = None
    invoice_total_q: int = 0
    invoice_issued_at: str = ""
    #: As parcelas do valor da nota (produto, desconto, frete, impostos), quando há
    #: mais de uma, e se a soma dos itens deixou de fechar com o total dela.
    invoice_cost_parts: tuple[tuple[str, int], ...] = ()
    invoice_cost_unreconciled: bool = False
    invoice_commercial_unit: str = ""
    invoice_conversion_factor: Decimal | None = None
    #: O que o operador decidiu quando o preço desta entrada difere do custo
    #: preferencial do insumo neste fornecedor: ``"update"`` troca o custo,
    #: ``"keep"`` mantém. Vazio quando não houve diferença a decidir.
    preferred_cost: str = ""
    #: A conversão enviada foi aplicada à quantidade? Falso quando a linha veio
    #: da nota em peso/volume que já alcança a base: a quantidade é reconvertida
    #: pela própria nota, e a embalagem por cima multiplicaria de novo (#2348).
    conversion_applied: bool = True

    @property
    def applied_conversion(self):
        return self.conversion if self.conversion_applied else None

    @property
    def sku(self) -> str:
        return str(self.material.sku)

    @property
    def name(self) -> str:
        return str(self.material.name or self.sku)

    @property
    def shelf_life_days(self) -> int | None:
        return self.material.shelf_life_days


#: Escopo da trava de recibo na `IdempotencyKey` do orderman.
#:
#: ⚠️ Nenhum modelo novo e nenhuma migração: a casa já tem esta tabela, com
#: `UniqueConstraint(scope, key)`, e já tem o envelope genérico
#: (`shop/services/remote_mutations.run_idempotent_mutation`). É o mesmo
#: mecanismo do commit de sessão, do replay de webhook e do submit do PDV.
#: Ela é efêmera (o `cleanup_idempotency_keys` a apaga): "já entrou?" é o ledger
#: que responde (`_receipt_in_ledger`, DEV-2026-1282).
RECEIPT_IDEMPOTENCY_SCOPE = "purchase.receipt"


def parse_invoice_access_key(raw: str) -> str | None:
    """Extract and validate a Brazilian NF-e/NFC-e 44-digit access key."""
    candidates = _invoice_key_candidates(raw)
    for key in candidates:
        if _valid_invoice_key(key):
            return key
    return None


def scan_invoice(qr_payload: str) -> tuple[dict[str, Any], str]:
    """Build a receipt draft from a scanned QR/chave.

    The built-in behavior validates the key and resolves the supplier by CNPJ.
    Full item extraction is intentionally adapter-based because reading SEFAZ/
    provider XML is deployment-specific.
    """
    access_key = parse_invoice_access_key(qr_payload)
    if not access_key:
        raise PurchaseError(
            "Não consegui validar a chave da NF. Reescaneie o QR/código de barras ou confira os 44 dígitos.",
            code="invoice_key_invalid",
            field="qrPayload",
        )

    draft = _invoice_reader_draft(access_key=access_key, qr_payload=qr_payload)
    if "supplierRef" in draft or "supplier_ref" in draft:
        supplier_ref = str(draft.get("supplierRef", draft.get("supplier_ref", "")) or "")
    else:
        supplier_ref = _supplier_ref_from_invoice_key(access_key)
    supplier_created = False
    note = str(draft.get("note") or "") or f"NF {access_key}"
    if not supplier_ref:
        supplier_ref, supplier_created = _register_supplier_from_issuer(draft.get("issuer") or {})
        if supplier_ref:
            note = note.replace(" - fornecedor nao cadastrado", "")
    active_receipt = {
        "mode": "invoice",
        "supplierRef": supplier_ref,
        "invoiceInput": qr_payload,
        "note": note,
        "lines": draft.get("lines") or (),
        "invoiceVolumes": draft.get("invoiceVolumes") or 0,
        "volumesCounted": counted_receipt_volumes(access_key),
    }
    if draft.get("lines"):
        message = (
            "NF lida e fornecedor cadastrado da nota. Revise os itens antes de confirmar."
            if supplier_created
            else "NF lida. Revise os itens antes de confirmar."
        )
    else:
        message = "Chave da NF lida. Itens não vieram do provedor fiscal; lance ou importe as linhas para conferir."
    return build_purchase(active_receipt=active_receipt), message


def confirm_receipt(payload: dict[str, Any], *, user) -> dict[str, Any]:
    """Confirm a material receipt, writing Stockman BUY moves atomically."""
    Supplier = apps.get_model("buyman", "Supplier")

    mode = str(payload.get("mode") or "").strip()
    if mode not in {"invoice", "manual"}:
        raise PurchaseError("Informe se a entrada é com NF ou sem NF.", code="receipt_mode_invalid", field="mode")

    # A identidade da nota é a chave canônica, não o texto digitado; sem nota, a
    # chave que sobrou na tela não identifica nada (DEV-2026-1282).
    raw_invoice_key = str(payload.get("invoiceAccessKey") or payload.get("invoice_access_key") or "").strip()
    invoice_key = (parse_invoice_access_key(raw_invoice_key) or "") if mode == "invoice" else ""
    if mode == "invoice" and not invoice_key:
        raise PurchaseError(
            "Entrada com NF precisa de uma chave de acesso válida.",
            code="invoice_key_required",
            field="invoiceAccessKey",
        )

    supplier_ref = str(payload.get("supplierRef") or payload.get("supplier_ref") or "").strip()
    supplier = Supplier.objects.filter(ref=supplier_ref).first()
    if not supplier:
        raise PurchaseError("Fornecedor não encontrado.", code="supplier_not_found", field="supplierRef")
    if not supplier.is_active:
        raise PurchaseError("Fornecedor inativo não pode receber entrada.", code="supplier_inactive", field="supplierRef")

    raw_lines = payload.get("lines") or []
    if not isinstance(raw_lines, list) or not raw_lines:
        raise PurchaseError("Inclua ao menos um item recebido.", code="receipt_empty", field="lines")

    if mode == "invoice":
        _require_supplier_is_issuer(supplier=supplier, invoice_key=invoice_key)

    lines = [_resolve_receipt_line(raw, index=index, supplier=supplier) for index, raw in enumerate(raw_lines)]
    _require_preferred_cost_decisions(lines, supplier=supplier)
    attestation = _receipt_attestation(lines, payload, mode=mode)
    note = str(payload.get("note") or "").strip()
    source_ref = invoice_key or _manual_source_ref(supplier_ref=supplier.ref, note=note, lines=lines)

    def _receber() -> tuple[dict[str, Any], int]:
        _write_receipt(
            mode=mode,
            invoice_key=invoice_key,
            supplier=supplier,
            lines=lines,
            note=note,
            source_ref=source_ref,
            user=user,
            attestation=attestation,
            doubts=doubts,
        )
        return (
            {
                "source_ref": source_ref,
                "mode": mode,
                "supplier_ref": supplier.ref,
                "supplier_name": supplier.name or supplier.ref,
                "lines": len(lines),
                "total_cost_q": sum(line.total_cost_q for line in lines),
                "operator": (getattr(user, "get_username", lambda: "")() if user else "") or "",
                "received_at": timezone.now().isoformat(),
                "volumes_counted": attestation["counted"] if attestation else None,
            },
            200,
        )

    # ⚠️ A trava é do BANCO, não da tela. A guarda que existia era só o botão
    # desabilitado enquanto o primeiro clique estava em voo — nenhuma delas
    # sobrevive a um 504 no proxy, a uma aba fechada, ou a um segundo tablet.
    #
    # E o caminho mais provável no chão nem é o retry: três horas depois ninguém
    # conseguia responder "essa nota já entrou?", e reescanear é o gesto natural de
    # quem está em dúvida — duplicando o estoque em silêncio.
    #
    # Ironia que serviu de prova: `reject_receipt` JÁ era idempotente (dedupe de
    # directive). RECUSAR duas vezes não duplicava nada; RECEBER duas vezes sim.
    #
    # A primeira pergunta é ao ledger: a `IdempotencyKey` some na limpeza diária,
    # e o processo que caiu depois de gravar deixa a trava sem recibo.
    anterior = _receipt_in_ledger(source_ref=source_ref, invoice_key=invoice_key)
    if anterior is not None:
        raise PurchaseError(
            _receipt_already_received_message(anterior),
            code="receipt_already_received",
            field="invoiceAccessKey" if mode == "invoice" else "note",
        )

    # Depois do ledger: a nota que já entrou responde "já entrou", não "este custo está certo?".
    doubts = _cost_doubts(lines, mode=mode)
    _require_cost_confirmations(lines, doubts)

    try:
        resultado = run_idempotent_mutation(
            scope=RECEIPT_IDEMPOTENCY_SCOPE, key=source_ref, execute=_receber
        )
    except RemoteMutationInProgress as exc:
        raise PurchaseError(
            "Esta entrada já está sendo registrada. Aguarde alguns segundos e recarregue.",
            code="receipt_in_progress",
            field="invoiceAccessKey" if mode == "invoice" else "note",
        ) from exc

    if resultado.replayed:
        # Não é replay silencioso de propósito: responder "deu certo" a quem
        # REESCANEOU faria o operador acreditar numa entrada nova. Dizer quando e
        # por quem serve aos dois casos — o retry e a dúvida.
        raise PurchaseError(
            _receipt_already_received_message(resultado.response_body),
            code="receipt_already_received",
            field="invoiceAccessKey" if mode == "invoice" else "note",
        )

    return build_purchase()


def _receipt_in_ledger(*, source_ref: str, invoice_key: str) -> dict[str, Any] | None:
    """A primeira entrada desta identidade no ledger de estoque, no formato do recibo.

    `purchase_receipt_ref` é a identidade de todo recebimento; a chave da NF também
    responde pelas entradas gravadas antes dela existir.
    """
    Move = apps.get_model("stockman", "Move")
    mesma_entrada = Q(metadata__purchase_receipt_ref=source_ref)
    if invoice_key:
        # As entradas de antes guardavam a chave como chegou (com espaços ou o QR inteiro).
        mesma_entrada |= Q(metadata__purchase_invoice_access_key__regex=r"\D*".join(invoice_key))
    move = (
        Move.objects.filter(mesma_entrada, kind=Move.Kind.BUY)
        .select_related("user")
        .order_by("timestamp", "pk")
        .first()
    )
    if move is None:
        return None
    return {
        "received_at": move.timestamp.isoformat(),
        "operator": move.user.get_username() if move.user else "",
    }


def _receipt_already_received_message(recibo: dict[str, Any]) -> str:
    quando = _format_receipt_moment(str(recibo.get("received_at") or ""))
    quem = str(recibo.get("operator") or "").strip()
    partes = ["Esta nota já entrou"]
    if quando:
        partes.append(f"em {quando}")
    if quem:
        partes.append(f"por {quem}")
    return " ".join(partes) + ". Confira o histórico de recebimentos antes de lançar de novo."


def _format_receipt_moment(raw: str) -> str:
    if not raw:
        return ""
    try:
        momento = timezone.localtime(datetime.fromisoformat(raw))
    except ValueError:
        # O recibo gravado por nós ficou torto: a tela diz só "já entrou", sem quando.
        logger.warning("purchase.receipt_moment_unreadable raw=%r", raw)
        return ""
    return format_local(momento, "%d/%m às {clock}")


def _write_receipt(
    *, mode, invoice_key, supplier, lines, note, source_ref, user, doubts, attestation=None
) -> None:
    """O corpo do recebimento — o que era o `with transaction.atomic()` de sempre."""
    Batch = apps.get_model("stockman", "Batch")
    Move = apps.get_model("stockman", "Move")
    from shopman.stockman import stock

    with transaction.atomic():
        _learn_material_eans(lines)
        for line, doubt in zip(lines, doubts, strict=True):
            batch_ref = ""
            if line.expiry_date or line.shelf_life_days is not None:
                batch_ref = _batch_ref(source_ref=source_ref, line=line)
                Batch.objects.get_or_create(
                    ref=batch_ref,
                    defaults={
                        "sku": line.sku,
                        "production_date": timezone.localdate(),
                        "expiry_date": line.expiry_date,
                        "supplier": supplier.name or supplier.ref,
                        "notes": _receipt_batch_note(receipt_note=note, line_note=line.note),
                    },
                )

            stock.receive(
                quantity=line.base_qty,
                sku=line.sku,
                # Revenda entra onde se vende; insumo, no estoque de insumos
                # (``shop/services/receiving_position.py``).
                position=receiving_position(line.sku),
                batch=batch_ref,
                user=user,
                reason=_receipt_reason(mode=mode, source_ref=source_ref),
                kind=Move.Kind.BUY,
                purchase_supplier_ref=supplier.ref,
                purchase_supplier_name=supplier.name,
                purchase_receipt_mode=mode,
                purchase_invoice_access_key=invoice_key,
                purchase_receipt_ref=source_ref,
                purchase_receipt_note=note,
                purchase_line_note=line.note,
                purchase_line_id=line.line_id,
                purchase_material_sku=line.sku,
                purchase_qty=str(line.purchase_qty),
                purchase_base_qty=str(line.base_qty),
                purchase_total_cost_q=line.total_cost_q,
                purchase_unit_cost_q=line.unit_cost_q,
                **_cost_parts_stamp(line),
                **_converted_via(line),
                **_attested_by(line, attestation),
                **({"purchase_cost_confirmed": doubt["kind"]} if doubt else {}),
            )
            # O custo preferencial deste fornecedor só muda por escolha: "Manter"
            # deixa como estava (o preço pago fica no movimento de estoque) e
            # "Atualizar" grava o valor que a pergunta mostrou, na embalagem do
            # próprio custo preferencial. Receber em outra embalagem não troca a
            # unidade em que o pedido de compra é feito.
            preferred = _supplier_preferred_cost(line, supplier=supplier)
            origin = _receipt_cost_origin(line, mode=mode, invoice_key=invoice_key)
            if preferred is not None:
                cost, incoming_q = preferred
                if line.preferred_cost == "update" and incoming_q != cost.cost_q:
                    cost.cost_q = incoming_q
                if line.preferred_cost != "keep":
                    cost._change_reason = _cost_origin_reason(origin)
                    cost.save()
                    _remember_cost_origin(cost, origin)
            elif line.total_cost_q > 0:
                _upsert_supplier_cost(
                    material=line.material,
                    supplier=supplier,
                    conversion=line.applied_conversion,
                    cost_q=line.unit_cost_q,
                    make_preferred=False,
                    prefer_if_missing=True,
                    origin=origin,
                )
        # O que chegou encerra o pedido que esperava por ele: sem isto o card ficava
        # "aguardando entrega" para sempre e o insumo nunca mais podia ser pedido.
        for material in {line.material.pk: line.material for line in lines}.values():
            _close_purchase_request(material, internal="received")
        if mode == "invoice":
            _learn_invoice_product_map(supplier=supplier, lines=lines)
            _suggest_catalog_from_invoice(lines=lines, invoice_key=invoice_key)
        if invoice_key:
            forget_receipt_volumes(invoice_key)


def _valid_gtin(code: str) -> bool:
    """GTIN-8/12/13/14 com o dígito verificador certo (o que a câmera lê da caixa)."""
    digits = str(code or "").strip()
    if not digits.isdigit() or len(digits) not in {8, 12, 13, 14}:
        return False
    body, check = digits[:-1], int(digits[-1])
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
    return (10 - total % 10) % 10 == check


def _learn_material_eans(lines: list[ResolvedReceiptLine]) -> None:
    """Guarda no cadastro de compra o EAN que chegou com o insumo.

    O recebedor confirma o item; o código de barras daquela embalagem passa a
    identificar o insumo no próximo "Ler EAN" (``Material.metadata.purchase.eans``,
    ver docs/reference/data-schemas.md). Lido pela câmera ou declarado na nota,
    tanto faz: o que a pessoa conferiu é a verdade mais fresca.
    """
    by_sku: dict[str, tuple[Any, set[str]]] = {}
    for line in lines:
        codes = {code for code in (line.scanned_ean, line.invoice_ean, line.invoice_package_ean) if _valid_gtin(code)}
        if not codes:
            continue
        material, known = by_sku.setdefault(line.sku, (line.material, set()))
        known.update(codes)
    for material, codes in by_sku.values():
        metadata = dict(material.metadata or {})
        purchase = dict(metadata.get("purchase") or {})
        current = [str(code) for code in purchase.get("eans") or () if str(code)]
        merged = current + sorted(code for code in codes if code not in current)
        if merged == current:
            continue
        purchase["eans"] = merged
        metadata["purchase"] = purchase
        material.metadata = metadata
        material.save(update_fields=["metadata"])


#: Onde mora a contagem de volumes da NF em conferência: no fornecedor emitente,
#: por chave de acesso (``Supplier.metadata.purchase.receipt_volume_counts``, ver
#: docs/reference/data-schemas.md). JSON primeiro (CLAUDE.md): sem modelo novo.
RECEIPT_VOLUME_COUNTS_KEY = "receipt_volume_counts"


def _receipt_volume_supplier(invoice_key: str, *, for_update: bool = False):
    """O fornecedor emitente da NF (CNPJ da chave), ou ``None``."""
    Supplier = apps.get_model("buyman", "Supplier")
    ref = _supplier_ref_from_invoice_key(invoice_key)
    if not ref:
        return None
    qs = Supplier.objects.select_for_update() if for_update else Supplier.objects
    return qs.filter(ref=ref).first()


def save_receipt_volumes(payload: dict[str, Any], *, user) -> dict[str, Any]:
    """Grava a contagem de volumes da NF em conferência ("Contei N volumes").

    O rascunho da conferência é do cliente, mas a contagem é o único ato físico
    da doca: abrir a mesma NF em outro dispositivo não pode voltar a pedir que
    alguém conte as caixas de novo (L7). ``counted`` nulo desfaz a contagem.
    """
    invoice_key = parse_invoice_access_key(str(payload.get("invoiceAccessKey") or payload.get("invoiceInput") or ""))
    if not invoice_key:
        raise PurchaseError("Leia a NF antes de contar os volumes.", code="invoice_key_required", field="invoiceAccessKey")
    raw = payload.get("counted")
    if raw in (None, ""):
        forget_receipt_volumes(invoice_key)
        return build_purchase()
    try:
        counted = int(raw)
    except (TypeError, ValueError) as exc:
        raise PurchaseError("Contagem de volumes inválida.", code="volumes_invalid", field="counted") from exc
    if not 1 <= counted <= 999:
        raise PurchaseError("Conte entre 1 e 999 volumes.", code="volumes_invalid", field="counted")
    with transaction.atomic():
        supplier = _receipt_volume_supplier(invoice_key, for_update=True)
        if supplier is None:
            raise PurchaseError(
                "Cadastre o fornecedor da nota antes de contar os volumes.",
                code="supplier_not_found",
                field="supplierRef",
            )
        metadata = dict(supplier.metadata or {})
        purchase = dict(metadata.get("purchase") or {})
        counts = dict(purchase.get(RECEIPT_VOLUME_COUNTS_KEY) or {})
        counts[invoice_key] = {
            "counted": counted,
            "counted_by": (getattr(user, "get_username", lambda: "")() if user else "") or "",
            "counted_at": timezone.now().isoformat(),
        }
        purchase[RECEIPT_VOLUME_COUNTS_KEY] = counts
        metadata["purchase"] = purchase
        supplier.metadata = metadata
        supplier.save(update_fields=["metadata", "updated_at"])
    return build_purchase()


def counted_receipt_volumes(invoice_key: str) -> int | None:
    """A contagem já feita desta NF (em qualquer dispositivo), ou ``None``."""
    if not invoice_key:
        return None
    supplier = _receipt_volume_supplier(invoice_key)
    if supplier is None:
        return None
    entry = ((supplier.metadata or {}).get("purchase") or {}).get(RECEIPT_VOLUME_COUNTS_KEY, {}).get(invoice_key)
    try:
        return int(entry["counted"]) if entry else None
    except (KeyError, TypeError, ValueError):
        # A contagem gravada ficou torta: a tela pede contar de novo como se não houvesse.
        logger.warning("purchase.receipt_volume_count_unreadable invoice=%s", invoice_key)
        return None


def forget_receipt_volumes(invoice_key: str) -> None:
    with transaction.atomic():
        supplier = _receipt_volume_supplier(invoice_key, for_update=True)
        if supplier is None:
            return
        metadata = dict(supplier.metadata or {})
        purchase = dict(metadata.get("purchase") or {})
        counts = dict(purchase.get(RECEIPT_VOLUME_COUNTS_KEY) or {})
        if invoice_key not in counts:
            return
        counts.pop(invoice_key)
        purchase[RECEIPT_VOLUME_COUNTS_KEY] = counts
        metadata["purchase"] = purchase
        supplier.metadata = metadata
        supplier.save(update_fields=["metadata", "updated_at"])


def reject_receipt(payload: dict[str, Any], *, user) -> tuple[dict[str, Any], str]:
    """Record a supplier delivery refusal/return without touching stock."""
    Supplier = apps.get_model("buyman", "Supplier")

    mode = str(payload.get("mode") or "").strip()
    if mode not in {"invoice", "manual"}:
        raise PurchaseError("Informe se a devolução é com NF ou sem NF.", code="receipt_mode_invalid", field="mode")

    invoice_key = str(payload.get("invoiceAccessKey") or payload.get("invoice_access_key") or "").strip()
    if invoice_key and not parse_invoice_access_key(invoice_key):
        raise PurchaseError(
            "Chave da NF inválida para registrar devolução.",
            code="invoice_key_invalid",
            field="invoiceAccessKey",
        )

    supplier_ref = str(payload.get("supplierRef") or payload.get("supplier_ref") or "").strip()
    supplier = Supplier.objects.filter(ref=supplier_ref).first()
    if not supplier:
        raise PurchaseError("Fornecedor não encontrado.", code="supplier_not_found", field="supplierRef")

    raw_lines = payload.get("lines") or []
    if raw_lines and not isinstance(raw_lines, list):
        raise PurchaseError("Itens da devolução inválidos.", code="receipt_lines_invalid", field="lines")

    note = str(payload.get("note") or "").strip()
    line_notes = [str(line.get("lineNote") or line.get("line_note") or "").strip() for line in raw_lines if isinstance(line, dict)]
    reason = note or next((item for item in line_notes if item), "")
    if not reason:
        raise PurchaseError(
            "Descreva o motivo da recusa/devolução antes de registrar.",
            code="receipt_rejection_reason_required",
            field="note",
        )

    source_ref = invoice_key or _manual_source_ref(supplier_ref=supplier.ref, note=reason)
    receipt_ref = _receipt_rejection_ref(source_ref=source_ref, supplier_ref=supplier.ref)
    # "Devolver só este item" (recusa parcial): a devolução é de UMA linha e o
    # rascunho segue com as outras. A referência ganha o insumo, para duas
    # devoluções parciais da mesma NF não se confundirem.
    partial = _as_flag(payload, "partial", field="partial")
    if partial:
        if len(raw_lines) != 1 or not isinstance(raw_lines[0], dict):
            raise PurchaseError(
                "Devolução parcial é de um item só.", code="receipt_partial_invalid", field="lines"
            )
        item_sku = str(raw_lines[0].get("materialSku") or raw_lines[0].get("material_sku") or "item").strip()
        receipt_ref = f"{receipt_ref}-{slugify(item_sku)[:24]}"
    context = {
        "receipt_ref": receipt_ref,
        "supplier_ref": supplier.ref,
        "supplier_name": supplier.display_name,
        "supplier_contact": _supplier_contact_line(supplier),
        "document_ref": source_ref,
        "receipt_mode": mode,
        "reason": reason,
        "lines_text": _receipt_rejection_lines(raw_lines),
        "operator_username": getattr(user, "get_username", lambda: "")() if user else "",
        "shop_name": _shop_name(),
    }
    notification_payload = {
        "event": "purchase_receipt_rejected",
        "recipient": str(getattr(settings, "SHOPMAN_PURCHASE_INTERNAL_RECIPIENT", "compras")),
        "backends": list(getattr(settings, "SHOPMAN_PURCHASE_INTERNAL_NOTIFICATION_BACKENDS", ["console"])),
        "context": context,
    }
    dedupe_key = _receipt_rejection_dedupe_key(
        source_ref=source_ref,
        supplier_ref=supplier.ref,
        reason=reason,
        lines_text=context["lines_text"],
    )

    from shopman.shop.directives import NOTIFICATION_SEND, create_deduped

    create_deduped(topic=NOTIFICATION_SEND, payload=notification_payload, dedupe_key=dedupe_key)
    if partial:
        return build_purchase(), f"Devolução do item registrada ({receipt_ref}). A entrada segue com os outros."
    return build_purchase(), f"Devolução registrada ({receipt_ref})."


def upsert_cost(payload: dict[str, Any], *, user=None) -> dict[str, Any]:
    """Create/update a supplier cost from the Base > Custos form."""
    Material = apps.get_model("buyman", "Material")
    Supplier = apps.get_model("buyman", "Supplier")

    material_sku = str(payload.get("materialSku") or payload.get("material_sku") or "").strip()
    supplier_ref = str(payload.get("supplierRef") or payload.get("supplier_ref") or "").strip()
    material = Material.objects.filter(sku=material_sku).first()
    supplier = Supplier.objects.filter(ref=supplier_ref).first()
    if not material:
        raise PurchaseError("Insumo não encontrado.", code="material_not_found", field="materialSku")
    if not supplier:
        raise PurchaseError("Fornecedor não encontrado.", code="supplier_not_found", field="supplierRef")

    cost_q = parse_money_input(str(payload.get("costInput") or payload.get("cost_input") or ""))
    if cost_q <= 0:
        raise PurchaseError("Informe um valor de compra maior que zero.", code="cost_invalid", field="costInput")

    conversion = _resolve_conversion(
        payload.get("conversionId") or payload.get("conversion_id"),
        material=material,
        supplier=supplier,
        field="conversionId",
    )
    # "Usar como padrão" reenvia o mesmo preço: a origem dele continua valendo.
    same_price = apps.get_model("buyman", "SupplierMaterialCost").objects.filter(
        material=material, supplier=supplier, conversion=conversion, cost_q=cost_q
    )
    _upsert_supplier_cost(
        material=material,
        supplier=supplier,
        conversion=conversion,
        cost_q=cost_q,
        make_preferred=_as_flag(payload, "makePreferred", "make_preferred", field="makePreferred"),
        origin=None if "origin" not in payload and same_price.exists() else _declared_cost_origin(payload),
    )
    # Custo de fornecedor é dado de dinheiro: quem alterou fica no log
    # estruturado (o modelo não tem trilha própria — decisão adiada com o
    # ADR-023, custo vivo × congelado).
    logger.info(
        "purchase.cost_upserted",
        extra={
            "material": material.sku,
            "supplier": supplier.ref,
            "cost_q": cost_q,
            "user": getattr(user, "username", "") or "anon",
        },
    )
    return build_purchase()


def upsert_costs(payload: dict[str, Any], *, user=None) -> dict[str, Any]:
    """Vários custos de uma vez, quase sempre do mesmo fornecedor.

    Um insumo só vira pedido quando tem custo padrão e fornecedor preferencial
    — ``_queue_supplier_purchase_request`` recusa sem isso. Cadastrar dezenas
    de insumos um a um, com dois selects e um round-trip que devolve a projeção
    inteira a cada salvamento, é trabalho de horas para uma tarefa que é, na
    prática, uma tabela de preços do mesmo fornecedor. O ``supplierRef`` do
    lote é o padrão herdado por todas as linhas; a linha que discordar traz o
    seu.

    **Tudo-ou-nada.** Custo é dado de dinheiro: um lote meio-aplicado deixa o
    operador sem saber o que entrou e o que não entrou. Toda linha é validada
    antes de qualquer escrita, e o lote inválido volta com o índice, o SKU e o
    campo de cada linha errada — sem isso a recusa manda procurar no escuro.

    Linha em branco é omissão, não erro: a tela lista todos os insumos e o
    operador preenche os que sabe.
    """
    Material = apps.get_model("buyman", "Material")
    Supplier = apps.get_model("buyman", "Supplier")

    default_supplier_ref = str(payload.get("supplierRef") or payload.get("supplier_ref") or "").strip()
    make_preferred = _as_flag(payload, "makePreferred", "make_preferred", field="makePreferred")
    raw_lines = payload.get("costs") or payload.get("lines") or []
    if not isinstance(raw_lines, list):
        raise PurchaseError("Lote de custos inválido.", code="cost_batch_invalid", field="costs")

    materials_by_sku = Material.objects.in_bulk(
        [str(line.get("materialSku") or line.get("material_sku") or "").strip() for line in raw_lines],
        field_name="sku",
    )
    suppliers_by_ref = Supplier.objects.in_bulk(
        [str(line.get("supplierRef") or line.get("supplier_ref") or "").strip() or default_supplier_ref for line in raw_lines],
        field_name="ref",
    )
    conversion_ids = [str(line.get("conversionId") or line.get("conversion_id") or "") for line in raw_lines]
    conversions_by_id = apps.get_model("buyman", "MaterialConversion").objects.in_bulk(
        [int(value) for value in conversion_ids if value.isdigit()]
    )
    resolved: list[tuple[Any, Any, Any, int]] = []
    line_errors: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    for index, raw in enumerate(raw_lines):
        entry = dict(raw or {})
        material_sku = str(entry.get("materialSku") or entry.get("material_sku") or "").strip()
        cost_text = str(entry.get("costInput") or entry.get("cost_input") or "")
        if not cost_text.strip():
            continue

        def fail(detail: str, *, field: str, sku: str = material_sku, at: int = index) -> None:
            line_errors.append({"index": at, "materialSku": sku, "field": field, "detail": detail})

        material = materials_by_sku.get(material_sku)
        if not material:
            fail("Insumo não encontrado.", field="materialSku")
            continue
        # Insumo e fornecedor aposentados são recusados AQUI, na validação, e
        # não lá na frente pelo `full_clean` do modelo: um custo preferencial
        # não pode apontar para par retirado, e essa recusa chegava como
        # `ValidationError` crua no meio do loop de escrita — sem número de
        # linha, que é exatamente a busca no escuro que o lote veio eliminar.
        if not material.is_active:
            fail("Insumo inativo.", field="materialSku")
            continue

        supplier_ref = (
            str(entry.get("supplierRef") or entry.get("supplier_ref") or "").strip() or default_supplier_ref
        )
        supplier = suppliers_by_ref.get(supplier_ref)
        if not supplier:
            fail("Fornecedor não encontrado.", field="supplierRef")
            continue
        if not supplier.is_active:
            fail("Fornecedor inativo.", field="supplierRef")
            continue

        key = (material.sku, supplier.ref)
        if key in seen:
            fail("Insumo repetido no lote para o mesmo fornecedor.", field="materialSku")
            continue

        try:
            cost_q = parse_money_input(cost_text)
        except PurchaseError as exc:
            fail(str(exc), field="costInput")
            continue
        if cost_q <= 0:
            fail("Informe um valor de compra maior que zero.", field="costInput")
            continue

        try:
            conversion = _resolve_conversion(
                entry.get("conversionId") or entry.get("conversion_id"),
                material=material,
                supplier=supplier,
                field="conversionId",
                conversions=conversions_by_id,
            )
        except PurchaseError as exc:
            fail(str(exc), field=exc.field or "conversionId")
            continue

        seen.add(key)
        resolved.append((material, supplier, conversion, cost_q))

    if line_errors:
        raise PurchaseError(
            "Corrija as linhas indicadas para lançar o lote.",
            code="cost_batch_invalid",
            lines=line_errors,
        )
    if not resolved:
        raise PurchaseError("Informe ao menos um valor para lançar.", code="cost_batch_empty", field="costs")
    origin = _declared_cost_origin(payload)

    with transaction.atomic():
        for material, supplier, conversion, cost_q in resolved:
            _upsert_supplier_cost(
                material=material,
                supplier=supplier,
                conversion=conversion,
                cost_q=cost_q,
                make_preferred=make_preferred,
                # O primeiro custo de um insumo vira o preferencial sozinho —
                # mesma regra do recebimento. Sem preferencial o insumo
                # continua fora do pedido, que é justamente o que o lote veio
                # resolver.
                prefer_if_missing=True,
                origin=origin,
            )
        kept_default = [] if make_preferred else _kept_default(resolved)

    logger.info(
        "purchase.costs_batch_upserted",
        extra={
            "count": len(resolved),
            "suppliers": sorted({supplier.ref for _, supplier, _, _ in resolved}),
            "user": getattr(user, "username", "") or "anon",
        },
    )
    return {"saved": len(resolved), "keptDefault": kept_default, "purchase": build_purchase()}


def _kept_default(resolved) -> list[dict[str, str]]:
    """Insumos do lote cujo padrão continuou em outro fornecedor, para a tela dizer."""
    SupplierMaterialCost = apps.get_model("buyman", "SupplierMaterialCost")
    preferred = {
        cost.material_id: cost
        for cost in SupplierMaterialCost.objects.filter(
            material__in=[material for material, *_ in resolved], is_preferred=True
        ).select_related("supplier")
    }
    kept: dict[str, str] = {}
    for material, supplier, _, _ in resolved:
        current = preferred.get(material.pk)
        if current and current.supplier_id != supplier.pk:
            kept[material.sku] = current.supplier.ref
    return [{"materialSku": sku, "supplierRef": ref} for sku, ref in kept.items()]


def set_min_stock(payload: dict[str, Any], *, user=None) -> dict[str, Any]:
    """Declara o estoque mínimo dos insumos — a outra metade da solicitação.

    ``dailyUse`` sai das baixas que a produção lança ao finalizar uma ficha; sem
    fornada rodando no sistema ele é zero. E aí o cálculo fecha o círculo contra
    o operador: sem consumo, o mínimo também cai para zero
    (``daily_use * replenish_at if daily_use > 0 else 0``), o alvo de reposição
    vira zero e ``suggestedQty`` é zero para sempre. Cadastrar custo e
    fornecedor não muda isso — o insumo simplesmente não aparece no Compras.

    O mínimo declarado quebra esse círculo: com ele o alvo existe sem histórico
    nenhum, e o insumo volta a poder virar pedido. Mora em
    ``Material.metadata["purchase"]["min_stock"]``, que é onde a projeção já o
    procura — nenhum campo novo, nenhuma migração.

    Zero **apaga** a declaração em vez de gravar zero: os dois levam ao mesmo
    alvo hoje, mas só o campo ausente volta a seguir o consumo quando a produção
    começar a rodar.
    """
    Material = apps.get_model("buyman", "Material")

    raw_lines = payload.get("minimums") or payload.get("min_stocks") or []
    if not isinstance(raw_lines, list):
        raise PurchaseError("Lote de mínimos inválido.", code="min_stock_batch_invalid", field="minimums")

    materials_by_sku = Material.objects.in_bulk(
        [str(line.get("materialSku") or line.get("material_sku") or "").strip() for line in raw_lines],
        field_name="sku",
    )
    resolved: list[tuple[Any, Decimal | None]] = []
    line_errors: list[dict[str, Any]] = []
    seen: set[str] = set()

    for index, raw in enumerate(raw_lines):
        entry = dict(raw or {})
        material_sku = str(entry.get("materialSku") or entry.get("material_sku") or "").strip()
        raw_value = entry.get("minStock", entry.get("min_stock"))
        text = "" if raw_value is None else str(raw_value)
        if not text.strip():
            continue

        def fail(detail: str, *, field: str, sku: str = material_sku, at: int = index) -> None:
            line_errors.append({"index": at, "materialSku": sku, "field": field, "detail": detail})

        material = materials_by_sku.get(material_sku)
        if not material:
            fail("Insumo não encontrado.", field="materialSku")
            continue
        if material.sku in seen:
            fail("Insumo repetido no lote.", field="materialSku")
            continue

        value = parse_qty_input(text)
        if value is None:
            fail("Informe uma quantidade válida.", field="minStock")
            continue

        seen.add(material.sku)
        resolved.append((material, None if value == 0 else value))

    if line_errors:
        raise PurchaseError(
            "Corrija as linhas indicadas para lançar os mínimos.",
            code="min_stock_batch_invalid",
            lines=line_errors,
        )
    if not resolved:
        raise PurchaseError("Informe ao menos um mínimo.", code="min_stock_batch_empty", field="minimums")

    with transaction.atomic():
        for material, value in resolved:
            metadata = dict(material.metadata or {})
            purchase = dict(metadata.get("purchase") or {})
            if value is None:
                purchase.pop("min_stock", None)
                purchase.pop("minStock", None)
            else:
                purchase["min_stock"] = str(value)
                purchase.pop("minStock", None)
            metadata["purchase"] = purchase
            material.metadata = metadata
            material.updated_at = timezone.now()
        Material.objects.bulk_update([material for material, _ in resolved], ["metadata", "updated_at"])

    logger.info(
        "purchase.min_stock_set",
        extra={
            "count": len(resolved),
            "materials": sorted(material.sku for material, _ in resolved),
            "user": getattr(user, "username", "") or "anon",
        },
    )
    return {"saved": len(resolved), "purchase": build_purchase()}


#: Rótulo de conversão cabe em 60 caracteres (``MaterialConversion.label``).
CONVERSION_LABEL_MAX = 60


def declare_conversion(payload: dict[str, Any], *, user=None) -> tuple[dict[str, Any], str, str]:
    """Declara uma conversão de unidade sem sair do recebimento.

    O buraco que isto fecha: até aqui o operador só podia ESCOLHER entre as
    conversões já cadastradas, e cadastrar era coisa do Admin. Uma nota com uma
    embalagem nova — o caso normal, não o raro — parava a entrada e mandava o
    operador para outra tela, no meio da conferência, com o entregador esperando.

    O que **não** muda: a R4 continua valendo, porque continua sendo uma pessoa
    declarando o fator. A NF sugere (``conversionSuggestion``); quem assina é
    quem está com a nota na mão, e a linha guarda o autor.
    """
    Material = apps.get_model("buyman", "Material")
    Supplier = apps.get_model("buyman", "Supplier")
    MaterialConversion = apps.get_model("buyman", "MaterialConversion")

    material_sku = str(payload.get("materialSku") or payload.get("material_sku") or "").strip()
    material = Material.objects.filter(sku=material_sku).first()
    if not material:
        raise PurchaseError("Insumo não encontrado.", code="material_not_found", field="materialSku")
    if not material.is_active:
        raise PurchaseError(
            "Insumo inativo não recebe conversão nova.",
            code="material_inactive",
            field="materialSku",
        )

    supplier_ref = str(payload.get("supplierRef") or payload.get("supplier_ref") or "").strip()
    supplier = None
    if supplier_ref:
        supplier = Supplier.objects.filter(ref=supplier_ref).first()
        if not supplier:
            raise PurchaseError("Fornecedor não encontrado.", code="supplier_not_found", field="supplierRef")

    # A nota sabe o fator, mas só depois de existir insumo: "7 CX = 35 KG" só
    # vira "1 caixa = 5 kg" quando há uma unidade-base para converter PARA. Na
    # nota real o item chega como "MANTEIGA S/SAL CX 5 KG PRESIDENT TEU" e não
    # casa com nenhum insumo, então a sugestão do scan sai vazia — e o operador
    # que escolhe a manteiga na mão caía num cadastro manual que a nota já
    # respondia. Aqui o par volta e o servidor deriva, com a mesma física.
    derived = _conversion_from_invoice_axes(payload, material=material)
    if derived is not None:
        payload = {
            "label": payload.get("label") or derived.label,
            "factor": payload.get("factor") or derived.factor,
            "kind": payload.get("kind") or derived.kind,
        }

    label = str(payload.get("label") or "").strip()
    if not label:
        raise PurchaseError(
            "Dê um nome à embalagem: 'saco 25 kg', 'pacote 500 g', 'cartela'.",
            code="conversion_label_required",
            field="label",
        )
    if len(label) > CONVERSION_LABEL_MAX:
        raise PurchaseError(
            f"O rótulo da conversão cabe em {CONVERSION_LABEL_MAX} caracteres.",
            code="conversion_label_too_long",
            field="label",
        )

    factor = _decimal(payload.get("factor"))
    if factor <= 0:
        raise PurchaseError(
            f"O fator precisa ser maior que zero: quanto vale UM {label} em {material.unit}.",
            code="conversion_factor_invalid",
            field="factor",
        )

    kind = str(payload.get("kind") or MaterialConversion.Kind.CONVENTIONAL).strip()
    if kind not in set(MaterialConversion.Kind.values):
        raise PurchaseError(
            "Tipo de conversão inválido.",
            code="conversion_kind_invalid",
            field="kind",
        )

    # Declarar duas vezes a MESMA coisa não é conflito, é o segundo clique — ou
    # dois operadores lendo a mesma nota. Devolver a linha que já existe evita
    # um "Edite a existente" incompreensível diante de um formulário idêntico.
    # Rótulo igual com fator DIFERENTE continua recusado: aí é conflito de
    # verdade, e quem decide qual vale é o Admin.
    existing = MaterialConversion.objects.filter(
        material=material, supplier=supplier, label=label,
    ).first()
    if existing is not None and existing.to_base_factor == factor and existing.kind == kind:
        if not existing.is_active:
            existing.is_active = True
            existing.save(update_fields=["is_active", "updated_at"])
        return build_purchase(), f"Conversão já cadastrada: {label}.", str(existing.pk)

    conversion = MaterialConversion(
        material=material,
        supplier=supplier,
        label=label,
        to_base_factor=factor,
        kind=kind,
        created_by=user if getattr(user, "is_authenticated", False) else None,
    )
    try:
        # `full_clean` roda as UniqueConstraint parciais (rótulo repetido no
        # insumo/fornecedor) além do `clean` do modelo — a recusa vem com a
        # mensagem que o próprio Core escreveu, e não com uma cópia daqui.
        conversion.full_clean()
        conversion.save()
    except ValidationError as exc:
        errors = getattr(exc, "message_dict", None) or {}
        # Apontar para o campo que o Core reclamou, e não sempre para o rótulo:
        # fator com casas demais chegava rotulado como erro de nome, e a tela
        # destacava o campo errado.
        field = "factor" if "to_base_factor" in errors else "label"
        raise PurchaseError(
            "; ".join(message for messages in errors.values() for message in messages) or str(exc),
            code="conversion_validation_failed",
            field=field,
        ) from exc

    logger.info(
        "purchase.conversion_declared material=%s supplier=%s label=%s factor=%s kind=%s",
        material.sku,
        supplier.ref if supplier else "",
        label,
        factor,
        kind,
    )
    approximate = " (aproximada)" if conversion.is_approximate else ""
    message = f"Conversão salva: 1 {label} = {_format_decimal(factor)} {material.unit}{approximate}."
    return build_purchase(), message, str(conversion.pk)


def set_opening(material_sku: str, payload: dict[str, Any], *, user=None) -> tuple[Any, str]:
    """"Quando aberto, vira": declara (ou desfaz) em que insumo a embalagem se abre.

    A produção abre sozinha no fechamento da fornada
    (``shop/services/package_opening.py``); aqui só se diz o que vem dentro.
    """
    from shopman.shop.services.package_opening import clear_opening, declare_opening

    Material = apps.get_model("buyman", "Material")
    package = Material.objects.filter(sku=material_sku).first()
    if package is None:
        raise PurchaseError("Item não encontrado no Compras.", code="material_not_found", field="sku", status_code=404)
    if not _as_flag(payload, "enabled", field="enabled"):
        clear_opening(package)
        return build_purchase(), f"{package.name} não se abre mais na produção."
    try:
        with transaction.atomic():
            opened = declare_opening(
                package,
                opened_sku=str(payload.get("openedSku") or ""),
                create_opened=_as_flag(payload, "createOpened", field="createOpened"),
                opened_unit=str(payload.get("openedUnit") or "kg"),
                quantity=payload.get("quantity"),
                shelf_life_days=payload.get("shelfLifeDays"),
            )
    except ValidationError as exc:
        messages = getattr(exc, "message_dict", None) or {}
        key, texts = next(iter(messages.items())) if messages else ("sku", exc.messages)
        field = {"quantity": "quantity", "shelf_life_days": "shelfLifeDays", "opened_sku": "openedSku"}.get(key, key)
        raise PurchaseError(texts[0], code="opening_refused", field=field) from exc
    return build_purchase(), f"Quando aberto, {package.name} vira {opened.name}."


def set_sale(material_sku: str, payload: dict[str, Any], *, user=None) -> tuple[Any, str]:
    """"Permitir revenda": liga ou desliga a venda do item do Compras, num gesto só.

    Ligar pede só o preço e cria (ou religa) o cadastro de venda do MESMO SKU,
    que entra no PDV — ver ``shop/services/sku_records.start_selling``. Desligar
    pausa e deslista, sem apagar. Devolve ``(projeção, mensagem)``.
    """
    from shopman.shop.services.sku_records import start_selling, stop_selling
    from shopman.shop.services.weighed_sale import is_sold_by_weight

    Material = apps.get_model("buyman", "Material")
    material = Material.objects.filter(sku=material_sku).first()
    if material is None:
        raise PurchaseError("Item não encontrado no Compras.", code="material_not_found", field="sku", status_code=404)
    enabled = _as_flag(payload, "enabled", field="enabled")
    try:
        with transaction.atomic():
            if not enabled:
                stop_selling(material.sku)
                return build_purchase(), f"{material.name} saiu da venda. O cadastro e o histórico ficam."
            price_raw = payload.get("priceInput", payload.get("price_input"))
            price_q = parse_money_input(str(price_raw or ""), field="priceInput") if price_raw not in (None, "") else None
            product = start_selling(material, price_q=price_q)
    except ValidationError as exc:
        messages = getattr(exc, "message_dict", None) or {}
        field = "priceInput" if "price_q" in messages else "sku"
        text = next(iter(messages.values()), exc.messages)[0] if messages else exc.messages[0]
        raise PurchaseError(text, code="sale_refused", field=field) from exc
    if is_sold_by_weight(product.unit):
        return build_purchase(), f"{material.name} está à venda por peso, só no balcão."
    if not product.is_published:
        # Oculto no catálogo sai de TODOS os canais, PDV incluído (decisão do
        # dono, 05/11): religar a venda de um produto oculto não o põe no balcão.
        return build_purchase(), (
            f"{material.name} está oculto no Catálogo: publique lá para vender no PDV."
        )
    from shopman.offerman.models import ListingItem

    from shopman.shop.services.sku_records import remote_listing_refs

    paused_remote = ListingItem.objects.filter(
        product=product, listing__ref__in=remote_listing_refs(),
    ).exclude(is_published=True, is_sellable=True).exists()
    if paused_remote:
        # O item novo vende só no balcão: os canais remotos nascem pausados, e o
        # Catálogo mostra "Só no balcão" (beta 05/11, CMP-08).
        return build_purchase(), (
            f"{material.name} está à venda no PDV. Loja online, iFood e WhatsApp ficam pausados até você ligar no Catálogo."
        )
    return build_purchase(), f"{material.name} está à venda no PDV."


def send_purchase_request(material_sku: str, *, reviewed: bool, user=None) -> dict[str, Any]:
    """Despacha o pedido ao fornecedor e marca o insumo como aguardando entrega.

    O pedido fica em aberto (`purchase.request_status = "sent"`) até o
    recebimento do insumo ou o cancelamento (`cancel_purchase_request`).
    """
    Material = apps.get_model("buyman", "Material")
    material = Material.objects.filter(sku=material_sku).first()
    if not material:
        raise PurchaseError("Insumo não encontrado.", code="material_not_found", field="materialSku", status_code=404)
    if dict((material.metadata or {}).get("purchase") or {}).get("request_status") == "sent":
        raise PurchaseError(
            "Este insumo já tem pedido aguardando entrega. Cancele o pedido antes de pedir de novo.",
            code="purchase_request_open",
            field="materialSku",
            status_code=409,
        )

    with transaction.atomic():
        # Trava a linha: a Produção pode estar gravando uma solicitação no mesmo insumo
        # (`internal_requests`), e salvar o metadata lido antes apagaria a dela.
        material = Material.objects.select_for_update().get(pk=material.pk)
        dispatch = _queue_supplier_purchase_request(material, reviewed=reviewed, user=user)

        metadata = dict(material.metadata or {})
        purchase = dict(metadata.get("purchase") or {})
        # O pedido ao fornecedor atende o que a Produção solicitou: sai do "Comprar".
        purchase["internal_requests"] = _transition_internal_requests(
            purchase.get("internal_requests"), from_status=("open",), to_status="ordered"
        )
        purchase["request_status"] = "sent"
        purchase["request_status_at"] = timezone.now().isoformat()
        purchase["request_ref"] = dispatch["purchase_ref"]
        purchase["request_supplier_ref"] = dispatch["supplier_ref"]
        purchase["request_channel"] = dispatch["channel"]
        purchase["request_recipient"] = dispatch["recipient"]
        purchase["request_contact_name"] = dispatch["contact_name"]
        purchase["request_dedupe_key"] = dispatch["dedupe_key"]
        metadata["purchase"] = purchase
        material.metadata = metadata
        material.save(update_fields=["metadata", "updated_at"])
    return build_purchase()


def cancel_purchase_request(material_sku: str) -> dict[str, Any]:
    """Desfaz o pedido em aberto do insumo, para que ele possa ser pedido de novo.

    Não avisa o fornecedor: a mensagem já saiu, e quem cancela combina com ele.
    Sem pedido em aberto, não há o que desfazer e a tela só se atualiza.
    """
    Material = apps.get_model("buyman", "Material")
    material = Material.objects.filter(sku=material_sku).first()
    if not material:
        raise PurchaseError("Insumo não encontrado.", code="material_not_found", field="materialSku", status_code=404)
    with transaction.atomic():
        _close_purchase_request(material, internal="reopen")
    return build_purchase()


def _close_purchase_request(material, *, internal: str) -> None:
    """Apaga o estado do pedido (`purchase.request_*`): o insumo volta a "Revisar".

    O pedido despachado continua contado na directive de notificação; aqui só
    morava o "em aberto", e encerrado ele não deixa resto no metadata.

    ``internal`` diz o que acontece com as solicitações da Produção
    (`purchase.internal_requests`): ``"reopen"`` (pedido cancelado: a falta segue,
    e a solicitação volta ao "Comprar") ou ``"received"`` (o insumo chegou).
    Roda dentro de uma transação e relê a linha travada, para não apagar uma
    solicitação gravada entre a leitura e o save.
    """
    Material = apps.get_model("buyman", "Material")
    material = Material.objects.select_for_update().get(pk=material.pk)
    metadata = dict(material.metadata or {})
    purchase = dict(metadata.get("purchase") or {})
    kept = {key: value for key, value in purchase.items() if not key.startswith("request_")}
    if internal == "reopen":
        moves = (("ordered",), "open")
    else:
        moves = (("open", "ordered"), "received")
    requests = _transition_internal_requests(purchase.get("internal_requests"), from_status=moves[0], to_status=moves[1])
    if requests or "internal_requests" in kept:
        kept["internal_requests"] = requests
    if kept == purchase:
        return
    metadata["purchase"] = kept
    material.metadata = metadata
    material.save(update_fields=["metadata", "updated_at"])


#: Quantas solicitações encerradas ficam no cadastro, para quem audita. As abertas
#: ficam todas; as antigas saem pela cauda.
INTERNAL_REQUESTS_KEPT_CLOSED = 10


def _transition_internal_requests(raw: Any, *, from_status: tuple[str, ...], to_status: str) -> list[dict[str, Any]]:
    """Move as solicitações da Produção de um estado a outro e poda as encerradas."""
    now = timezone.now().isoformat()
    requests: list[dict[str, Any]] = []
    for entry in raw if isinstance(raw, list) else []:
        if not isinstance(entry, dict):
            continue
        entry = dict(entry)
        if entry.get("status") in from_status:
            entry["status"] = to_status
            entry["status_at"] = now
        requests.append(entry)
    closed = [entry for entry in requests if entry.get("status") == "received"]
    drop = {id(entry) for entry in closed[: max(0, len(closed) - INTERNAL_REQUESTS_KEPT_CLOSED)]}
    return [entry for entry in requests if id(entry) not in drop]


@dataclass(frozen=True)
class ProductionPurchaseRequestItem:
    """Um insumo que faltou no lote: quanto falta, na unidade do estoque."""

    sku: str
    quantity: Decimal
    unit: str


def request_purchase_from_production(
    *,
    work_order_ref: str,
    product_name: str,
    items: list[ProductionPurchaseRequestItem],
    user,
) -> list[str]:
    """A Produção solicita ao Compras o insumo que falta para o lote (decisão do dono, 26/11).

    Quem não opera o Compras não pede ao fornecedor: deixa a solicitação no cadastro
    de compra do insumo (`Material.metadata.purchase.internal_requests`), que o
    "Comprar" mostra a quem opera. Nada sai para fora da casa. Uma solicitação
    aberta por (insumo, lote): pedir de novo atualiza a quantidade e o autor, não
    duplica. A linha do insumo fica travada durante a escrita, para dois tablets
    pedindo ao mesmo tempo não se apagarem. Devolve os SKUs solicitados.
    """
    Material = apps.get_model("buyman", "Material")
    username = getattr(user, "get_username", lambda: "")() if user else ""
    requested_by_name = _first_name(user)
    now = timezone.now().isoformat()
    requested: list[str] = []
    with transaction.atomic():
        for item in items:
            if item.quantity <= 0:
                continue
            material = Material.objects.select_for_update().filter(sku=item.sku).first()
            if material is None:
                continue
            metadata = dict(material.metadata or {})
            purchase = dict(metadata.get("purchase") or {})
            requests = [dict(entry) for entry in purchase.get("internal_requests") or [] if isinstance(entry, dict)]
            entry = next(
                (
                    entry
                    for entry in requests
                    if entry.get("status") == "open"
                    and entry.get("work_order_ref") == work_order_ref
                    # O lote avulso recusado não existe: o que separa um pedido do outro é o produto.
                    and (work_order_ref or entry.get("product") == product_name)
                ),
                None,
            )
            if entry is None:
                entry = {"work_order_ref": work_order_ref, "status": "open", "status_at": now}
                requests.append(entry)
            entry.update(
                {
                    "quantity": format(item.quantity.normalize(), "f"),
                    "unit": item.unit,
                    "product": product_name,
                    "requested_by": username,
                    "requested_by_name": requested_by_name,
                    "requested_at": now,
                }
            )
            purchase["internal_requests"] = requests
            metadata["purchase"] = purchase
            material.metadata = metadata
            material.save(update_fields=["metadata", "updated_at"])
            requested.append(material.sku)
    if requested:
        logger.info(
            "production_purchase_requested work_order=%s skus=%s by=%s",
            work_order_ref,
            ",".join(requested),
            username,
        )
    return requested


def _first_name(user) -> str:
    """O primeiro nome de quem pediu: a linha do Compras fala como a casa fala."""
    if user is None:
        return ""
    name = (getattr(user, "first_name", "") or "").strip()
    if not name:
        name = (getattr(user, "get_full_name", lambda: "")() or "").strip()
    if not name:
        name = getattr(user, "get_username", lambda: "")() or ""
    return name.split()[0] if name else ""


def _queue_supplier_purchase_request(material, *, reviewed: bool, user=None) -> dict[str, str]:
    SupplierMaterialCost = apps.get_model("buyman", "SupplierMaterialCost")

    cost = (
        SupplierMaterialCost.objects.select_related("supplier", "material", "conversion")
        .filter(material=material, is_preferred=True)
        .first()
    )
    if not cost:
        raise PurchaseError(
            "Defina o custo padrão e o fornecedor antes de enviar o pedido.",
            code="purchase_preferred_cost_required",
            field="materialSku",
        )
    supplier = cost.supplier
    if not supplier.is_active:
        raise PurchaseError(
            "Fornecedor inativo não pode receber pedido de compra.",
            code="supplier_inactive",
            field="supplierRef",
        )
    supplier_purchase = dict((supplier.metadata or {}).get("purchase") or {})
    if supplier_purchase.get("send_directly") is not True and not reviewed:
        raise PurchaseError(
            "Revise o pedido antes de enviar ao fornecedor.",
            code="purchase_request_review_required",
            field="reviewed",
            status_code=409,
        )

    SupplierContact = apps.get_model("buyman", "SupplierContact")
    route = _supplier_dispatch_route(supplier, role=SupplierContact.Role.SALES)
    snapshot = _purchase_request_snapshot(material, cost)
    purchase_ref = _purchase_ref(material.sku, supplier.ref, snapshot["purchase_qty_display"])
    context = {
        **snapshot,
        "purchase_ref": purchase_ref,
        "supplier_ref": supplier.ref,
        "supplier_name": supplier.display_name,
        "supplier_legal_name": supplier.name or supplier.ref,
        "contact_name": route.contact_name,
        "shop_name": _shop_name(),
        "requested_delivery_label": _requested_delivery_label(supplier),
        "operator_username": getattr(user, "get_username", lambda: "")() if user else "",
        "operator_note": "",
    }
    payload = {
        "event": "purchase_request",
        "recipient": route.recipient,
        "backends": route.backends,
        "context": context,
    }
    dedupe_key = _purchase_request_dedupe_key(
        material_sku=material.sku,
        supplier_ref=supplier.ref,
        purchase_qty=snapshot["purchase_qty_display"],
        cost_q=cost.cost_q,
    )

    from shopman.shop.directives import NOTIFICATION_SEND, create_deduped

    create_deduped(topic=NOTIFICATION_SEND, payload=payload, dedupe_key=dedupe_key)
    return {
        "purchase_ref": purchase_ref,
        "supplier_ref": supplier.ref,
        "channel": route.channel,
        "recipient": route.recipient,
        "contact_name": route.contact_name,
        "dedupe_key": dedupe_key,
    }


@dataclass(frozen=True)
class SupplierRoute:
    """Por onde a mensagem sai, para quem, e com que nome ela cumprimenta."""

    channel: str
    recipient: str
    backends: list[str]
    contact_name: str = ""


def _supplier_contact_reach(supplier, role: str) -> tuple[str, str, str]:
    """O e-mail e o telefone da **pessoa** que responde por este assunto.

    Devolve ``(email, phone, nome)``. O nome é o de quem venceu a rota — e cada
    meio é procurado separadamente, porque quem responde o comercial pode ter
    deixado só o e-mail enquanto outra pessoa do mesmo papel deixou só o
    telefone. Resolver os dois de uma vez escolheria uma pessoa e perderia o
    meio da outra.
    """
    SupplierContact = apps.get_model("buyman", "SupplierContact")
    # `contacts.all()` aproveita o prefetch da projeção (que pergunta a rota de
    # cada fornecedor ativo); fora dela, é a mesma consulta de sempre.
    rows = list(supplier.contacts.all())
    by_email = SupplierContact.pick(rows, role, requires="email")
    by_phone = SupplierContact.pick(rows, role, requires="phone")
    winner = by_email or by_phone
    return (
        by_email.email if by_email else "",
        by_phone.phone if by_phone else "",
        winner.first_name if winner else "",
    )


def _supplier_dispatch_route(supplier, *, role: str = "sales") -> SupplierRoute:
    """Escolhe o canal e o destinatário do pedido de compra.

    Três degraus, do mais específico ao mais genérico: a **pessoa** que responde
    pelo papel, o contato de compras gravado no ``metadata``, e a **central** da
    empresa. A central existe para o pedido sair mesmo sem ninguém cadastrado —
    não para ser o destino normal.
    """
    meta = _purchase_meta(supplier)
    preferred = _meta_text(
        meta,
        "order_channel",
        "orderChannel",
        "preferred_order_channel",
        "preferredOrderChannel",
        "preferred_channel",
        "preferredChannel",
    ).lower()
    contact = _meta_text(meta, "order_contact", "orderContact", "contact")
    contact_email, contact_phone, contact_name = _supplier_contact_reach(supplier, role)
    email = (
        contact_email
        or _meta_text(meta, "order_email", "orderEmail", "email")
        or supplier.email
        or _email_from_contact(contact)
    )
    phone = (
        contact_phone
        or _meta_text(meta, "order_phone", "orderPhone", "whatsapp", "phone")
        or supplier.phone
        or _phone_from_contact(contact)
    )

    def route(channel: str, recipient: str, backends: list[str], *, personal: bool) -> SupplierRoute:
        # O nome só acompanha a rota que realmente foi para a pessoa: cumprimentar
        # "Olá, Marcelo" numa mensagem que caiu na central da empresa é pior do
        # que não cumprimentar ninguém.
        return SupplierRoute(channel, recipient, backends, contact_name if personal else "")

    if preferred == "email" and email:
        return route("email", email, ["email", "console"], personal=email == contact_email)
    if preferred in {"sms", "phone"} and phone:
        return route("sms", phone, ["sms", "console"], personal=phone == contact_phone)
    if preferred in {"whatsapp", "manychat"} and phone:
        return route("whatsapp", phone, ["manychat", "console"], personal=phone == contact_phone)
    if preferred == "console":
        return SupplierRoute("console", supplier.ref, ["console"], contact_name)
    if preferred:
        raise PurchaseError(
            f"Canal preferencial do fornecedor sem contato utilizável: {preferred}.",
            code="supplier_contact_missing",
            field="supplierRef",
        )
    if email:
        return route("email", email, ["email", "console"], personal=email == contact_email)
    if phone:
        return route("sms", phone, ["sms", "console"], personal=phone == contact_phone)
    raise PurchaseError(
        "Fornecedor sem contato, e-mail ou telefone para envio do pedido.",
        code="supplier_contact_missing",
        field="supplierRef",
    )


def _supplier_contact_line(supplier) -> str:
    """Quem o operador chama sobre um recebimento recusado.

    A devolução é um aviso **interno** — não sai para o fornecedor. Quem lê
    precisa saber a quem ligar, e devolução é assunto de qualidade antes de ser
    de vendas. Sem ninguém cadastrado a linha some, em vez de mentir uma central
    como se fosse pessoa.
    """
    SupplierContact = apps.get_model("buyman", "SupplierContact")
    contact = SupplierContact.resolve(supplier, SupplierContact.Role.QUALITY)
    if not contact:
        return ""
    reach = " / ".join(part for part in (contact.email, contact.phone) if part)
    return f"{contact.name} ({contact.get_role_display()}): {reach}"


def _purchase_request_snapshot(material, cost) -> dict[str, str]:
    projected = next((item for item in build_purchase().materials if item.sku == material.sku), None)
    suggested_base_qty = Decimal(str(projected.suggestedQty if projected else 0)).to_integral_value(
        rounding=ROUND_CEILING
    )
    if suggested_base_qty <= 0:
        raise PurchaseError(
            "Este insumo não tem reposição sugerida agora.",
            code="purchase_request_not_needed",
            field="materialSku",
        )

    factor = Decimal(cost.conversion.to_base_factor) if cost.conversion_id else Decimal("1")
    purchase_qty = (suggested_base_qty / factor).to_integral_value(rounding=ROUND_CEILING)
    if purchase_qty <= 0:
        purchase_qty = Decimal("1")
    base_qty = purchase_qty * factor
    estimated_total_q = cost.cost_for_base_qty_q(base_qty)
    unit_label = cost.purchase_unit_label or material.unit
    purchase_qty_display = f"{_format_decimal(purchase_qty)} {unit_label}".strip()
    base_qty_display = f"{_format_decimal(base_qty)} {material.unit}".strip()
    lines_text = f"- {material.name} ({material.sku}): {purchase_qty_display} ({base_qty_display})"
    return {
        "material_sku": material.sku,
        "material_name": material.name,
        "purchase_unit_label": unit_label,
        "purchase_qty_display": purchase_qty_display,
        "base_qty_display": base_qty_display,
        "estimated_total": _format_money_q(estimated_total_q),
        "lines_text": lines_text,
    }


def _purchase_ref(material_sku: str, supplier_ref: str, purchase_qty: str) -> str:
    digest = hashlib.sha1(f"{material_sku}:{supplier_ref}:{purchase_qty}".encode()).hexdigest()[:6].upper()
    return f"PC-{timezone.localdate():%y%m%d}-{digest}"


def _purchase_request_dedupe_key(*, material_sku: str, supplier_ref: str, purchase_qty: str, cost_q: int) -> str:
    digest = hashlib.sha1(f"{material_sku}:{supplier_ref}:{purchase_qty}:{cost_q}".encode()).hexdigest()[:16]
    return f"purchase.request:{material_sku[:32]}:{supplier_ref[:32]}:{digest}"[:128]


def _shop_name() -> str:
    try:
        Shop = apps.get_model("shop", "Shop")
        shop = Shop.load()
        return str(getattr(shop, "name", "") or "Loja")
    except Exception:
        # O pedido ao fornecedor sai assinado "Loja", sem o nome da casa.
        logger.warning("purchase.shop_name_failed", exc_info=True)
        return "Loja"


def _requested_delivery_label(supplier) -> str:
    meta = _purchase_meta(supplier)
    lead_time = _meta_text(meta, "lead_time_days", "leadTimeDays")
    if lead_time:
        try:
            days = int(lead_time)
        except ValueError:
            # O prazo do cadastro do fornecedor deixa de valer: o pedido sai "A combinar".
            logger.warning("purchase.supplier_lead_time_unreadable supplier=%s", getattr(supplier, "ref", ""))
            return "A combinar"
        if days <= 0:
            return "Assim que possível"
        target = timezone.localdate() + timedelta(days=days)
        return f"até {target:%d/%m/%Y}"
    return "A combinar"


def _format_decimal(value: Decimal) -> str:
    normalized = value.quantize(Decimal("0.001")).normalize()
    text = format(normalized, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text.replace(".", ",")


def _format_money_q(value: int) -> str:
    """O total como se escreve num pedido: com ponto de milhar.

    ``R$ 1185,00`` num e-mail que sai para fora da casa lê como número de
    sistema; o separador é o que faz o valor ser lido de relance.
    """
    from shopman.utils.monetary import format_money

    return f"R$ {format_money(value)}"


def _meta_text(meta: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = meta.get(key)
        if value not in (None, ""):
            return str(value).strip()
    return ""


def _email_from_contact(value: str) -> str:
    contact = str(value or "").strip()
    if "@" not in contact:
        return ""
    return contact


def _phone_from_contact(value: str) -> str:
    digits = "".join(ch for ch in str(value or "") if ch.isdigit())
    return digits if len(digits) >= 10 else ""


def _purchase_meta(obj) -> dict[str, Any]:
    metadata = dict(getattr(obj, "metadata", None) or {})
    nested = metadata.get("purchase")
    if isinstance(nested, dict):
        return {**metadata, **nested}
    return metadata


#: Casas decimais da quantidade em toda a superfície de Compras.
QTY_PLACES = Decimal("0.001")

#: O que conta como "sim" e como "não" numa flag vinda do JSON.
_FLAG_TRUE = {"true", "1", "yes", "on"}
_FLAG_FALSE = {"false", "0", "no", "off", ""}


def _as_flag(payload: dict[str, Any], *keys: str, field: str = "") -> bool:
    """Flag booleana do payload, no dialeto desta camada (levanta `PurchaseError`).

    O `bool()` cru aceita qualquer coisa e chama de verdade: `"false"` e `"não"`
    viram `True`, e `[]` vira `False`. Numa flag que decide se o custo vira o
    preferencial do insumo, isso é o tipo de "sim" que ninguém disse.

    Espelha `parsing.as_bool` da camada de API; o que muda é a exceção — a
    camada HTTP mapeia por TIPO (`services/exceptions.py`), e importar o parser
    do DRF aqui quebraria essa separação. Mesmo caminho que `services/catalog.py`
    seguiu com o seu `_as_flag`.
    """
    for key in keys:
        if key not in payload:
            continue
        value = payload[key]
        if value is None:
            continue
        if isinstance(value, bool):
            return value
        if isinstance(value, int):
            if value in (0, 1):
                return bool(value)
        elif isinstance(value, str):
            text = value.strip().lower()
            if text in _FLAG_TRUE:
                return True
            if text in _FLAG_FALSE:
                return False
        raise PurchaseError(
            "Valor inválido para uma opção de sim/não.",
            code="flag_invalid",
            field=field or key,
        )
    return False


def parse_qty_input(raw: Any) -> Decimal | None:
    """Quantidade digitada pelo operador, no teclado da casa ou no do sistema.

    ``None`` é "não informado" — vazio, ilegível ou negativo. Quem chama decide
    se isso é omissão (linha em branco) ou erro (valor inválido); aqui não dá
    para saber a diferença.
    """
    if raw is None or raw == "":
        return None
    if isinstance(raw, str):
        text = raw.strip().replace(" ", "")
        # Vírgula presente = notação pt-BR ("1.250,5"); sem vírgula, o ponto é decimal.
        if "," in text:
            text = text.replace(".", "").replace(",", ".")
    else:
        text = str(raw)
    try:
        value = Decimal(text)
    except (InvalidOperation, ValueError):
        # silêncio-deliberado: quantidade ilegível é None, e quem chama recusa com o erro
        return None
    if value < 0:
        return None
    return value.quantize(QTY_PLACES)


def parse_money_input(value: str, *, field: str = "costInput") -> int:
    """Dinheiro digitado → centavos. Vazio é zero; ILEGÍVEL é erro.

    ⚠️ A distinção é o achado. Um custo impossível de parsear virava `0` em
    silêncio, e o confirm simplesmente pulava o custo: digitar
    ``"12,50 (com frete)"`` gravava a entrada com custo ZERO e não dizia nada.
    Isso é falhar aberto em dinheiro — contra a régua explícita da casa.

    Vazio continua valendo zero de propósito: "não informei o custo" é uma resposta
    legítima do balcão, e é diferente de "escrevi algo que ninguém entende".
    """
    raw = value.strip().replace("R$", "").replace(" ", "")
    if not raw:
        return 0
    if "," in raw:
        normalized = raw.replace(".", "").replace(",", ".")
    elif raw.count(".") == 1 and len(raw.rsplit(".", 1)[1]) <= 2:
        normalized = raw
    else:
        normalized = raw.replace(".", "")
    try:
        amount = Decimal(normalized)
    except InvalidOperation as exc:
        raise PurchaseError(
            f"Não entendi o valor {value.strip()!r}. Escreva só o número, como 12,50.",
            code="money_input_invalid",
            field=field,
        ) from exc
    if amount < 0:
        raise PurchaseError(
            "O valor não pode ser negativo.",
            code="money_input_negative",
            field=field,
        )
    if amount != amount.quantize(Decimal("0.01")):
        # Dinheiro se guarda em centavos: 0,055 virava R$ 0,06 em silêncio, 9% acima
        # do digitado (beta 05/11, CMP-07). Recusar e dizer o que cabe.
        raise PurchaseError(
            f"O valor guarda centavos: escreva até duas casas, como "
            f"{_brl(amount.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))}.",
            code="money_input_subcent",
            field=field,
        )
    return int((amount * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _brl(amount: Decimal) -> str:
    return f"{amount:.2f}".replace(".", ",")


def _paid_base_qty(
    base_qty: Decimal, *, arrived: Decimal, invoiced: Decimal | None, at_invoice_total: bool
) -> Decimal:
    """Quantas unidades-base o valor da linha paga.

    Faltou uma caixa e o valor é o da nota inteira: ele paga as 4 da nota, não as 3 que
    chegaram. Dividir pelo que chegou punha a falta no preço das outras, e a caixa de
    R$ 220,00 virava R$ 293,33. Se a pessoa corrigiu o valor, ele é o do que chegou.
    """
    if at_invoice_total and invoiced is not None and arrived < invoiced:
        return base_qty * invoiced / arrived
    return base_qty


def _unit_may_be_a_package(invoice_unit: str, material) -> bool:
    """A nota conta em "UN" um item que a casa também conta em "un"?"""
    from shopman.utils import units

    unit = units.normalize(canonical_invoice_unit(invoice_unit))
    return units.dimension(unit) == units.COUNT and unit == units.normalize(material.unit)


def _resolve_receipt_line(raw: dict[str, Any], *, index: int, supplier) -> ResolvedReceiptLine:
    if not isinstance(raw, dict):
        raise PurchaseError("Item de recebimento inválido.", code="receipt_line_invalid", field=f"lines.{index}")
    # O "ok" da linha NÃO é exigido aqui: quem decide se a linha precisa dele é
    # `_receipt_attestation`, depois de todas as linhas resolvidas. A que bate
    # com a nota entra pelo ato físico da contagem de volumes.
    material = _resolve_receipt_material(raw, index=index)

    purchase_qty = _decimal(raw.get("purchaseQty", raw.get("purchase_qty")))
    if purchase_qty <= 0:
        raise PurchaseError(
            "Quantidade recebida precisa ser maior que zero.",
            code="quantity_invalid",
            field=f"lines.{index}.purchaseQty",
        )

    conversion = _resolve_conversion(
        raw.get("conversionId") or raw.get("conversion_id"),
        material=material,
        supplier=supplier,
        field=f"lines.{index}.conversionId",
    )
    from shopman.utils import units

    # Quem responde é o insumo que a linha aponta AGORA. A marca da tela nasce na leitura
    # da nota, quando o insumo ainda não foi escolhido, e "10 UN" viravam 10 g.
    invoice_unit = canonical_invoice_unit(_raw_text(raw, "invoiceUnit", "invoice_unit"))
    reaches_base = units.same_dimension(invoice_unit, material.unit)
    if conversion is None and invoice_unit and not reaches_base:
        note_unit = _raw_text(raw, "invoiceUnit", "invoice_unit")
        raise PurchaseError(
            f"A nota conta {material.name} em {note_unit}, e o estoque conta em {material.unit}. "
            f"Diga quanto vale 1 {note_unit} antes de confirmar.",
            code="conversion_required",
            field=f"lines.{index}.conversionId",
        )
    if conversion is None and not invoice_unit and bool(raw.get("requiresConversion") or raw.get("requires_conversion")):
        raise PurchaseError(
            "Defina a conversão da unidade de compra antes de confirmar a entrada.",
            code="conversion_required",
            field=f"lines.{index}.conversionId",
        )
    factor = Decimal(conversion.to_base_factor) if conversion else Decimal("1")
    base_qty = purchase_qty * factor
    conversion_applied = conversion is not None
    # A linha que veio da nota em peso/volume já está na dimensão da base: a
    # quantidade pode ter sido lida na base do insumo anterior (troca de insumo)
    # ou crua. Reconverter pela nota evita multiplicar de novo pela embalagem
    # padrão do insumo escolhido (5 KG de creme viravam 5.050.000 g, #2348).
    invoice_qty = _decimal(raw.get("invoiceQty") or raw.get("invoice_qty"))
    invoice_purchase_qty = _invoice_purchase_qty(raw)
    # Ausente = pode ter sido digitado: só a linha que o cliente declara
    # intocada é reconvertida; o número do operador vale como está.
    quantity_edited = bool(raw.get("purchaseQtyEdited", raw.get("purchase_qty_edited", True)))
    if invoice_unit and invoice_qty > 0 and invoice_purchase_qty and invoice_purchase_qty > 0:
        note_qty = units.convert(invoice_qty, invoice_unit, material.unit) if reaches_base else invoice_qty
        if not quantity_edited:
            purchase_qty = note_qty
        invoice_purchase_qty = note_qty
        # "UN" não é medida como o quilo: o fornecedor escreve "1 UN" para um pote
        # e para uma caixa de 12. A embalagem escolhida diz qual dos dois chegou.
        conversion_applied = conversion is not None and (
            not reaches_base or _unit_may_be_a_package(invoice_unit, material)
        )
        base_qty = purchase_qty * factor if conversion_applied else purchase_qty

    expiry_raw = str(raw.get("expiryDate") or raw.get("expiry_date") or "").strip()
    expiry_date = parse_date(expiry_raw) if expiry_raw else None
    if expiry_raw and expiry_date is None:
        raise PurchaseError("Validade inválida.", code="expiry_invalid", field=f"lines.{index}.expiryDate")
    if material.shelf_life_days is not None and expiry_date is None:
        raise PurchaseError(
            "Item perecível precisa de validade para rastrear lote.",
            code="expiry_required",
            field=f"lines.{index}.expiryDate",
        )

    total_cost_q = parse_money_input(str(raw.get("costInput") or raw.get("cost_input") or ""))
    paid_base_qty = _paid_base_qty(
        base_qty,
        arrived=purchase_qty,
        invoiced=invoice_purchase_qty,
        at_invoice_total=total_cost_q > 0 and total_cost_q == _invoice_total_q(raw),
    )
    unit_cost_q = 0
    if total_cost_q > 0:
        from shopman.buyman.models.cost import priced_unit_factor

        # O custo da unidade de PREÇO: a embalagem da conversão, ou o kg/L de
        # quem é contado em g/ml. R$ 110 por 1200 g = R$ 91,67 o kg; por grama,
        # o centavo inteiro arredondava para R$ 0,09 (beta 05/11, CMP-07).
        unit_cost_q = int(
            (
                Decimal(total_cost_q)
                * priced_unit_factor(material, conversion if conversion_applied else None)
                / paid_base_qty
            ).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
        )
    note = str(raw.get("lineNote") or raw.get("line_note") or raw.get("note") or "").strip()

    return ResolvedReceiptLine(
        line_id=str(raw.get("id") or f"line-{index + 1}"),
        material=material,
        conversion=conversion,
        purchase_qty=purchase_qty,
        base_qty=base_qty,
        paid_base_qty=paid_base_qty,
        total_cost_q=total_cost_q,
        unit_cost_q=unit_cost_q,
        expiry_date=expiry_date,
        note=note,
        invoice_product_code=str(raw.get("invoiceProductCode") or raw.get("invoice_product_code") or "").strip(),
        invoice_lot=str(raw.get("invoiceLot") or raw.get("invoice_lot") or "").strip(),
        checked=bool(raw.get("checked")),
        invoice_ean=_raw_text(raw, "invoiceEan", "invoice_ean"),
        scanned_ean=_raw_text(raw, "scannedEan", "scanned_ean"),
        invoice_package_ean=_raw_text(raw, "invoicePackageEan", "invoice_package_ean"),
        invoice_ncm=_raw_text(raw, "invoiceNcm", "invoice_ncm"),
        invoice_cest=_raw_text(raw, "invoiceCest", "invoice_cest"),
        # O eixo tributável só vem quando diz algo diferente do comercial.
        invoice_unit=_raw_text(raw, "invoiceTaxUnit", "invoice_tax_unit")
        or _raw_text(raw, "invoiceUnit", "invoice_unit"),
        invoice_icms_cst=_raw_text(raw, "invoiceIcmsCst", "invoice_icms_cst"),
        invoice_icms_csosn=_raw_text(raw, "invoiceIcmsCsosn", "invoice_icms_csosn"),
        invoice_st_value_q=_raw_int(raw, "invoiceStValueQ", "invoice_st_value_q"),
        invoice_purchase_qty=invoice_purchase_qty,
        invoice_total_q=_invoice_total_q(raw),
        invoice_issued_at=_raw_text(raw, "invoiceIssuedAt"),
        invoice_cost_parts=_invoice_cost_parts(raw),
        invoice_cost_unreconciled=bool(raw.get("invoiceCostUnreconciled")),
        invoice_commercial_unit=_raw_text(raw, "invoiceUnit", "invoice_unit"),
        invoice_conversion_factor=_invoice_conversion_factor(raw),
        preferred_cost=_preferred_cost_decision(raw, index=index),
        cost_confirmed=raw.get("costConfirmed") is True,
        conversion_applied=conversion_applied,
    )


#: As duas respostas possíveis quando o preço recebido difere do custo preferencial.
PREFERRED_COST_DECISIONS = frozenset({"update", "keep"})


def _preferred_cost_decision(raw: dict[str, Any], *, index: int) -> str:
    decision = _raw_text(raw, "preferredCost", "preferred_cost")
    if decision and decision not in PREFERRED_COST_DECISIONS:
        raise PurchaseError(
            "Escolha se o custo preferencial muda ou fica como está.",
            code="preferred_cost_decision_invalid",
            field=f"lines.{index}.preferredCost",
        )
    return decision


def _supplier_preferred_cost(line: ResolvedReceiptLine, *, supplier):
    """O custo preferencial do insumo neste fornecedor e o preço desta entrada
    dito na unidade de preço dele, ou ``None``.

    A comparação é na unidade de preço do custo preferencial (a embalagem, ou o
    kg/L sem embalagem): a mesma conta que a tela mostra.
    """
    if line.total_cost_q <= 0:
        return None
    SupplierMaterialCost = apps.get_model("buyman", "SupplierMaterialCost")
    cost = (
        SupplierMaterialCost.objects.select_related("conversion")
        .filter(material=line.material, supplier=supplier, is_preferred=True)
        .first()
    )
    if cost is None:
        return None
    # Na unidade de preço do custo preferencial: a embalagem dele, ou o kg/L
    # de quem é contado em g/ml (CMP-07).
    incoming_q = int(
        (Decimal(line.total_cost_q) / line.paid_base_qty * cost.priced_unit_factor).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP
        )
    )
    return cost, incoming_q


def _preferred_cost_at_stake(line: ResolvedReceiptLine, *, supplier):
    """O custo preferencial que esta entrada trocaria, ou ``None``.

    Receber grava o preço pago no custo do fornecedor. Quando esse custo é o
    preferencial do insumo e o preço mudou, gravar em silêncio troca o custo
    que alimenta o custeio, a sugestão de preço e o pedido de compra (beta
    05/11, CMP-06).
    """
    preferred = _supplier_preferred_cost(line, supplier=supplier)
    if preferred is None:
        return None
    cost, incoming_q = preferred
    return cost if incoming_q != cost.cost_q else None


def _require_preferred_cost_decisions(lines: list[ResolvedReceiptLine], *, supplier) -> None:
    for index, line in enumerate(lines):
        if line.preferred_cost or _preferred_cost_at_stake(line, supplier=supplier) is None:
            continue
        raise PurchaseError(
            f"O preço de {line.name} difere do custo preferencial. Escolha se o custo preferencial muda.",
            code="preferred_cost_decision_required",
            field=f"lines.{index}.preferredCost",
        )


def _cost_doubts(lines: list[ResolvedReceiptLine], *, mode: str) -> list[dict[str, str] | None]:
    """A pergunta de custo de cada linha, ou ``None`` (decisão do dono, 28/12/2026).

    Pergunta em dois casos: o item sai mais caro do que é vendido, e a primeira compra sem
    nota de cada insumo, em que não há nota nem histórico para desmentir 25 digitado como
    grama. O mais caro vence quando os dois valem: uma pergunta por linha.
    """
    from shopman.buyman.models.cost import reading_unit

    skus = {line.sku for line in lines}
    Product = apps.get_model("offerman", "Product")
    prices = dict(
        Product.objects.filter(sku__in=skus, is_sellable=True, base_price_q__gt=0).values_list("sku", "base_price_q")
    )
    known: set[str] = set()
    if mode == "manual":
        Move = apps.get_model("stockman", "Move")
        known = set(
            Move.objects.filter(
                quant__sku__in=skus, kind=Move.Kind.BUY, metadata__purchase_receipt_mode="manual"
            ).values_list("quant__sku", flat=True)
        )

    doubts: list[dict[str, str] | None] = []
    for line in lines:
        cost_q = Decimal(line.total_cost_q) / line.paid_base_qty
        price_q = prices.get(line.sku)
        by_piece = line.material.unit == "un"
        if price_q is not None and cost_q > price_q:
            source = "nota" if mode == "invoice" else "quantidade"
            hint = f"A {source} pode estar contando uma caixa como uma unidade." if by_piece else "Confira a quantidade."
            doubts.append(
                {
                    "kind": "above_price",
                    "message": (
                        f"Cada {'unidade' if by_piece else line.material.unit} sai a {_format_cost_q(cost_q)} e é "
                        f"{'vendida' if by_piece else 'vendido'} a {_format_money_q(price_q)}. {hint}"
                    ),
                }
            )
        elif mode == "manual" and line.sku not in known:
            scale, label = reading_unit(line.material.unit)
            label = {"kg": "o quilo", "l": "o litro", "un": "a unidade"}.get(label.lower(), f"por {label}")
            cost = f", a {_format_cost_q(cost_q * scale)} {label}" if line.total_cost_q else ""
            doubts.append(
                {
                    "kind": "first_manual",
                    "message": (
                        f"Entram {_format_decimal(line.base_qty)} {line.material.unit} de {line.name}{cost}. Está certo?"
                    ),
                }
            )
        else:
            doubts.append(None)
    return doubts


def _require_cost_confirmations(lines: list[ResolvedReceiptLine], doubts: list[dict[str, str] | None]) -> None:
    """Todas as perguntas de uma vez: a pessoa responde numa tela só e a entrada segue."""
    pending = [
        {"index": index, "lineId": line.line_id, "name": line.name, **doubt}
        for index, (line, doubt) in enumerate(zip(lines, doubts, strict=True))
        if doubt and not line.cost_confirmed
    ]
    if pending:
        raise PurchaseError(
            f"{pending[0]['name']}: {pending[0]['message']}",
            code="cost_confirmation_required",
            field=f"lines.{pending[0]['index']}.costConfirmed",
            lines=pending,
        )


def _format_cost_q(value: Decimal) -> str:
    return _format_money_q(int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP)))


def _invoice_purchase_qty(raw: dict[str, Any]) -> Decimal | None:
    text = str(raw.get("invoicePurchaseQty") or "").strip()
    if not text:
        return None
    value = _decimal(text)
    return value if value > 0 else None


def _invoice_total_q(raw: dict[str, Any]) -> int:
    try:
        return parse_money_input(str(raw.get("invoiceTotal") or ""), field="invoiceTotal")
    except PurchaseError:
        # Zero é "a nota não trouxe total", e a conferência do total da linha deixa de rodar.
        logger.warning("purchase.invoice_total_unreadable", exc_info=True)
        return 0


def _invoice_cost_parts(raw: dict[str, Any]) -> tuple[tuple[str, int], ...]:
    parts = raw.get("invoiceCostParts")
    return tuple(
        (str(part.get("kind") or ""), int(_decimal(part.get("amountQ"))))
        for part in (parts if isinstance(parts, list) else ())
        if isinstance(part, dict)
    )


def _invoice_conversion_factor(raw: dict[str, Any]) -> Decimal | None:
    suggestion = raw.get("conversionSuggestion")
    if not isinstance(suggestion, dict):
        return None
    factor = _decimal(suggestion.get("factor"))
    return factor if factor > 0 else None


# ── Recebimento por exceção ──────────────────────────────────────────────────
#
# Decisão do dono (03/10/2026): "recebimento por exceção, sim; validade é
# incontornável". O "ok" linha a linha (C13) era obrigatório em toda linha,
# mesmo quando nada foi mexido: numa nota de 20 itens que bate, 20 toques que
# não acrescentam informação. Agora a linha que BATE com a nota entra sem o ok,
# desde que o recebedor declare um ATO FÍSICO: contou os volumes e a contagem
# fecha. O que não se afrouxa: validade de perecível (`expiry_required`, acima),
# conversão (`conversion_required`) e motivo para toda diferença entre a nota e
# o que chegou. A linha que não bate continua pedindo o ok dela.
#
# A guarda contra "a nota diz 20 kg, chegam 18, entram 20 em silêncio" é a
# contagem: uma linha de embalagem que chegou a menos derruba a conta de volumes,
# e a tela puxa o item que não bate.


def _line_difference(line: ResolvedReceiptLine) -> Decimal:
    """Chegou menos a nota, na unidade da linha; zero sem nota para comparar."""
    if line.invoice_purchase_qty is None:
        return Decimal("0")
    return line.purchase_qty - line.invoice_purchase_qty


def _line_counts_in_packages(line: ResolvedReceiptLine) -> bool:
    """A linha se conta em embalagens (caixa, saco, fardo, unidade)?

    Com conversão declarada a quantidade é de embalagens ("4 × caixa 5 kg").
    Sem conversão, a unidade comercial decide: peso e volume (kg, g, l, ml) não
    se contam na doca; o resto (CX, SC, FD, UN) sim.
    """
    from shopman.utils import units

    if line.conversion is not None:
        return True
    return units.dimension(line.invoice_commercial_unit) not in (units.MASS, units.VOLUME)


def receipt_expected_volumes(lines: list[ResolvedReceiptLine], *, declared: int) -> int | None:
    """Quantos volumes o recebedor deve contar na doca, dado o que chegou.

    Base: os volumes que a nota declara (``qVol``); sem eles, a soma das
    embalagens das linhas, desde que TODAS as linhas se contem em embalagens.
    Ajuste: a diferença (chegou menos nota) das linhas de embalagem, que é o
    item que não bateu e já foi resolvido com motivo. ``None`` quando não há
    como saber: aí não existe atalho, e cada linha pede o seu ok.
    """
    if declared > 0:
        base = Decimal(declared)
    elif lines and all(
        _line_counts_in_packages(line) and line.invoice_purchase_qty is not None for line in lines
    ):
        base = sum((line.invoice_purchase_qty for line in lines), Decimal("0"))
    else:
        return None
    adjust = sum(
        (_line_difference(line) for line in lines if _line_counts_in_packages(line)),
        Decimal("0"),
    )
    expected = base + adjust
    if expected <= 0 or expected != expected.to_integral():
        return None
    return int(expected)


def _invoice_unit_reaches_base(line: ResolvedReceiptLine) -> bool:
    """A unidade comercial da nota é peso/volume da mesma dimensão da base do insumo?"""
    from shopman.utils import units

    return units.dimension(line.invoice_commercial_unit) in (units.MASS, units.VOLUME) and units.same_dimension(
        line.invoice_commercial_unit, str(line.material.unit or "")
    )


def _line_matches_invoice(line: ResolvedReceiptLine) -> bool:
    """A linha bate com a nota: quantidade, valor e embalagem são os da nota."""
    if line.invoice_purchase_qty is None or line.purchase_qty != line.invoice_purchase_qty:
        return False
    if line.invoice_total_q <= 0 or line.total_cost_q != line.invoice_total_q:
        return False
    if line.invoice_cost_unreconciled:
        return False
    if line.note:
        return False
    if line.conversion is not None and _invoice_unit_reaches_base(line):
        # A nota veio em peso ou volume que a física leva à base: o leitor de
        # NF-e já converteu a quantidade ("5 KG" chega como 5000 g). Uma
        # embalagem escolhida por cima multiplica de novo (5000 × litro), e isso
        # não é o que a nota diz: a linha pede o ok dela.
        return False
    suggested = line.invoice_conversion_factor
    if suggested is not None and line.conversion is not None:
        chosen = Decimal(line.conversion.to_base_factor)
        # A mesma tolerância relativa da tela (0,1%).
        if abs(chosen - suggested) > max(chosen, suggested) * Decimal("0.001"):
            return False
    return True


def _receipt_attestation(
    lines: list[ResolvedReceiptLine], payload: dict[str, Any], *, mode: str
) -> dict[str, int] | None:
    """Quem assina cada linha: o ok dela, ou a contagem de volumes.

    Devolve ``{"counted", "expected"}`` quando a contagem foi usada, ou ``None``
    quando toda linha veio com o próprio ok.
    """
    for index, line in enumerate(lines):
        if _line_difference(line) != 0 and not line.note:
            raise PurchaseError(
                f"{line.name}: a nota diz {_format_decimal(line.invoice_purchase_qty)} e chegou "
                f"{_format_decimal(line.purchase_qty)}. Escolha o motivo da diferença.",
                code="receipt_difference_reason_required",
                field=f"lines.{index}.lineNote",
            )

    unchecked = [(index, line) for index, line in enumerate(lines) if not line.checked]
    if not unchecked:
        return None

    for index, line in unchecked:
        if mode != "invoice" or not _line_matches_invoice(line):
            raise PurchaseError(
                f"{line.name} não bate com a nota: confira o item e marque como conferido.",
                code="receipt_line_unchecked",
                field=f"lines.{index}.checked",
            )

    declared = max(int(_decimal(payload.get("invoiceVolumes") or 0)), 0)
    expected = receipt_expected_volumes(lines, declared=declared)
    if expected is None:
        index = unchecked[0][0]
        raise PurchaseError(
            "Esta nota não diz quantos volumes são: confira cada item e marque como conferido.",
            code="receipt_line_unchecked",
            field=f"lines.{index}.checked",
        )

    raw_volumes = payload.get("volumes")
    counted_raw = raw_volumes.get("counted") if isinstance(raw_volumes, dict) else None
    counted = _decimal(counted_raw) if counted_raw not in (None, "") else None
    if counted is None or counted <= 0:
        raise PurchaseError(
            f"Conte os volumes da entrega antes de confirmar: a nota diz {expected}.",
            code="receipt_volumes_required",
            field="volumes.counted",
        )
    if counted != expected:
        raise PurchaseError(
            f"Você contou {_format_decimal(counted)} volumes e deviam ser {expected}. "
            "Ache o item que não bate e corrija a quantidade que chegou.",
            code="receipt_volumes_mismatch",
            field="volumes.counted",
        )
    return {"counted": int(counted), "expected": expected}


def _raw_int(raw: dict[str, Any], *keys: str) -> int:
    for key in keys:
        try:
            value = int(Decimal(str(raw.get(key) or 0)))
        except (InvalidOperation, ValueError):
            # silêncio-deliberado: valor torto numa chave, vale a próxima
            continue
        if value:
            return max(value, 0)
    return 0


def _raw_text(raw: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = str(raw.get(key) or "").strip()
        if value:
            return value
    return ""


def _resolve_receipt_material(raw: dict[str, Any], *, index: int):
    """O cadastro de compra da linha.

    O que o forno produz não entra por aqui: o estoque dele é creditado pela
    Produção, e aceitar a mesma peça pelas duas portas dobraria o estoque sem
    ninguém perceber. O sinal de "a casa faz" é a ficha ativa com aquele SKU
    de saída — vale para qualquer SKU, tenha ou não cadastro de venda.
    """
    Material = apps.get_model("buyman", "Material")

    material_sku = str(raw.get("materialSku") or raw.get("material_sku") or "").strip()
    if not material_sku:
        raise PurchaseError(
            "Escolha o item do Compras desta linha.",
            code="receipt_item_required",
            field=f"lines.{index}.materialSku",
        )
    material = Material.objects.filter(sku=material_sku).first()
    if not material:
        raise PurchaseError("Item não encontrado no Compras.", code="material_not_found", field=f"lines.{index}.materialSku")
    refuse_buying_what_the_house_makes(material.sku, field=f"lines.{index}.materialSku")
    if not material.is_active:
        raise PurchaseError(
            f"{material.name} está inativo no Compras e não pode receber entrada.",
            code="material_inactive",
            field=f"lines.{index}.materialSku",
        )
    return material


def _resolve_conversion(raw_id: Any, *, material, supplier, field: str, conversions: dict | None = None):
    if raw_id in (None, "", "null"):
        return None
    MaterialConversion = apps.get_model("buyman", "MaterialConversion")
    try:
        conversion_id = int(raw_id)
    except (TypeError, ValueError):
        raise PurchaseError("Conversão inválida.", code="conversion_invalid", field=field) from None
    conversion = (
        conversions.get(conversion_id) if conversions is not None
        else MaterialConversion.objects.filter(pk=conversion_id).select_related("material", "supplier").first()
    )
    if not conversion:
        raise PurchaseError("Conversão não encontrada.", code="conversion_not_found", field=field)
    if conversion.material_id != material.pk:
        raise PurchaseError(
            "Conversão pertence a outro insumo.",
            code="conversion_material_mismatch",
            field=field,
        )
    if conversion.supplier_id and conversion.supplier_id != supplier.pk:
        raise PurchaseError(
            "Conversão pertence a outro fornecedor.",
            code="conversion_supplier_mismatch",
            field=field,
        )
    if not conversion.is_active:
        raise PurchaseError("Conversão inativa.", code="conversion_inactive", field=field)
    return conversion


def _conversion_from_invoice_axes(payload: dict[str, Any], *, material):
    """Deriva rótulo e fator do par da NF, quando o gesto mandou o par."""
    if payload.get("factor") and payload.get("label"):
        return None
    quantity = _decimal(payload.get("invoiceQty") or payload.get("invoice_qty"))
    tax_quantity = _decimal(payload.get("invoiceTaxQty") or payload.get("invoice_tax_qty"))
    unit = str(payload.get("invoiceUnit") or payload.get("invoice_unit") or "").strip()
    tax_unit = str(payload.get("invoiceTaxUnit") or payload.get("invoice_tax_unit") or "").strip()
    if quantity <= 0 or not unit:
        return None
    from shopman.shop.adapters.purchase_invoice_nfe import conversion_from_invoice_axes

    return conversion_from_invoice_axes(
        material=material,
        quantity=quantity,
        unit=unit,
        tax_quantity=tax_quantity,
        tax_unit=tax_unit,
        name=str(payload.get("invoiceDescription") or payload.get("invoice_description") or ""),
    )


def _attested_by(line: ResolvedReceiptLine, attestation: dict[str, int] | None) -> dict[str, Any]:
    """Quem assinou a linha: o ok dela, ou a contagem de volumes (e quantos).

    Quem contou é o ``Move.user``; aqui fica COMO a linha foi assinada, para a
    pergunta "alguém olhou este item?" ter resposta depois.
    """
    if line.checked:
        return {"purchase_line_attested_by": "line_check"}
    return {
        "purchase_line_attested_by": "volume_count",
        "purchase_volumes_counted": attestation["counted"] if attestation else 0,
        "purchase_volumes_expected": attestation["expected"] if attestation else 0,
    }


def _cost_parts_stamp(line: ResolvedReceiptLine) -> dict[str, Any]:
    """Por que o custo difere do preço do produto. Valor corrigido à mão não carimba:
    as parcelas da nota não explicariam o número gravado."""
    if not line.invoice_cost_parts or sum(q for _kind, q in line.invoice_cost_parts) != line.total_cost_q:
        return {}
    return {"purchase_cost_parts": dict(line.invoice_cost_parts)}


def _converted_via(line: ResolvedReceiptLine) -> dict[str, Any]:
    """O carimbo da ponte que a quantidade atravessou — ou nada, se não houve ponte.

    ``Move.metadata["converted_via"]`` é o que a Fase 5 do UNIT-CONVERSION-PLAN
    pede, e existe para uma pergunta poder ser feita depois: *este saldo foi
    medido ou foi convertido?* Sem o carimbo, 5 kg que vieram de "10 pacotes ≈
    500 g" ficam indistinguíveis de 5 kg pesados na balança — que é exatamente o
    que a R3 da ADR-024 proíbe ("some o ``≈``, some a informação").

    As três chaves viajam JUNTAS, num objeto só, porque separadas elas podiam
    aparecer pela metade: rótulo sem fator não permite refazer a conta, e fator
    sem o ``approximate`` não diz se a conta era exata. Entrada na própria
    unidade-base não carimba nada — não houve conversão para registrar, e uma
    chave com ``null`` fingiria que houve.
    """
    if line.applied_conversion is None:
        return {}
    conversion = line.applied_conversion
    return {
        "converted_via": {
            "label": conversion.label,
            "factor": str(conversion.to_base_factor),
            "approximate": bool(conversion.is_approximate),
        }
    }


#: As três origens de um preço de custo, e como o histórico as diz.
COST_ORIGIN_KINDS = {"invoice": "Nota", "quote": "Cotação", "typed": "Digitado"}


def _declared_cost_origin(payload: dict[str, Any]) -> dict[str, str]:
    """A origem que a pessoa declarou ao lançar um custo à mão: tipo e data do preço."""
    raw = payload.get("origin")
    raw = raw if isinstance(raw, dict) else {}
    kind = str(raw.get("kind") or "")
    if kind not in COST_ORIGIN_KINDS:
        raise PurchaseError(
            "Diga de onde veio o preço: nota, cotação ou digitado.", code="cost_origin_required", field="origin.kind"
        )
    try:
        date = parse_date(str(raw.get("date") or ""))
    except ValueError:
        date = None
    if date is None:
        raise PurchaseError("Informe a data do preço.", code="cost_origin_required", field="origin.date")
    if date > timezone.localdate():
        raise PurchaseError("A data do preço não pode ser futura.", code="cost_origin_invalid", field="origin.date")
    return {"kind": kind, "date": date.isoformat()}


def _receipt_cost_origin(line: ResolvedReceiptLine, *, mode: str, invoice_key: str) -> dict[str, str]:
    """A origem que o recebimento já sabe. O mês da emissão está na chave da nota: a
    data que não bate com ele é de outra nota, e fica só o mês, que é certo."""
    if mode != "invoice":
        return {"kind": "typed", "date": timezone.localdate().isoformat()}
    month = f"20{invoice_key[2:4]}-{invoice_key[4:6]}"
    issued = line.invoice_issued_at
    return {"kind": "invoice", "date": issued if issued.startswith(month) else month, "invoice_key": invoice_key}


def _cost_origin_reason(origin: dict[str, str]) -> str:
    """O motivo no histórico do custo, para a origem antiga não se perder na troca."""
    when = "/".join(reversed(origin["date"].split("-")))
    key = f", chave {origin['invoice_key']}" if origin.get("invoice_key") else ""
    return f"{COST_ORIGIN_KINDS[origin['kind']]} de {when}{key}"


def _remember_cost_origin(cost, origin: dict[str, str]) -> None:
    """Grava a origem ao lado do cadastro do insumo, uma por fornecedor. Relê a linha
    travada para não apagar o que outro gesto gravou no mesmo ``metadata``."""
    Material = apps.get_model("buyman", "Material")
    material = Material.objects.select_for_update().get(pk=cost.material_id)
    origins = {**cost_origins(material), cost.supplier.ref: {**origin, "cost_q": cost.cost_q}}
    purchase = {**((material.metadata or {}).get("purchase") or {}), "cost_origin": origins}
    material.metadata = {**(material.metadata or {}), "purchase": purchase}
    material.save(update_fields=["metadata", "updated_at"])


@transaction.atomic
def _upsert_supplier_cost(
    *,
    material,
    supplier,
    conversion,
    cost_q: int,
    make_preferred: bool,
    prefer_if_missing: bool = False,
    origin: dict[str, str] | None,
) -> None:
    """Grava o custo e, na mesma transação, de onde ele veio (``None`` = o mesmo preço de antes)."""
    SupplierMaterialCost = apps.get_model("buyman", "SupplierMaterialCost")
    preferred_exists = SupplierMaterialCost.objects.filter(material=material, is_preferred=True).exists()
    should_prefer = make_preferred or (prefer_if_missing and not preferred_exists)
    cost = SupplierMaterialCost.objects.filter(material=material, supplier=supplier).first()
    if cost is None:
        cost = SupplierMaterialCost(material=material, supplier=supplier)
    cost.conversion = conversion
    cost.cost_q = cost_q
    if should_prefer or cost.is_preferred:
        cost.is_preferred = True
    if origin is not None:
        cost._change_reason = _cost_origin_reason(origin)
    try:
        # A troca do padrão é do `save()` do Core, que demove o anterior na mesma
        # transação. Conferir essa restrição antes do save recusava a própria troca.
        cost.full_clean(validate_constraints=False)
        cost.validate_constraints(exclude={"is_preferred"})
        cost.save()
    except ValidationError as exc:
        raise PurchaseError(_cost_refusal(exc), code="cost_validation_failed", field="costInput") from exc
    if origin is not None:
        _remember_cost_origin(cost, origin)


def _cost_refusal(exc: ValidationError) -> str:
    """A recusa em frase: nunca o dicionário do Django nem o nome de uma restrição."""
    sentences = [message for message in exc.messages if "buyman_" not in message]
    return " ".join(sentences) or "Não foi possível salvar este custo. Recarregue a página e tente de novo."


#: O aviso de que a NF-e de compra discorda do cadastro fiscal do produto.
FISCAL_DIVERGENCE_ALERT_TYPE = "purchase_invoice_fiscal_divergence"


def _suggest_catalog_from_invoice(*, lines: list[ResolvedReceiptLine], invoice_key: str) -> None:
    """A NF-e é a PRIMEIRA fonte da sugestão do item recebido.

    GTIN, NCM, CEST e unidade entram primeiro no RASCUNHO do Material, que é a
    identidade comprável independentemente do fornecedor. Se o mesmo SKU
    também é vendido, entram ainda no rascunho do Product. Nenhum dos dois
    cadastros muda sem aceite humano campo a campo no Admin.

    A mesma nota CONFERE o cadastro fiscal (``shop/services/invoice_fiscal_check``):
    NCM ou CEST diferentes vão para o rascunho com o porquê em ``detail``, e
    qualquer divergência — inclusive ST na nota × perfil sem ST, e o inverso —
    levanta um ``OperatorAlert``. O cadastro não muda sozinho: decisão do dono
    (24/09/2026), "pendências que sobrarem confirmamos nas próximas NFs".

    Sugestão é conveniência: se falhar, a entrada de estoque não cai — mas
    grita no log, porque rascunho que some calado é pergunta que ninguém faz.
    """
    from shopman.shop.services import material_enrichment
    from shopman.shop.services.invoice_fiscal_check import check_invoice_fiscal
    from shopman.shop.services.product_enrichment import suggest_from_invoice

    Product = apps.get_model("offerman", "Product")
    for line in lines:
        if not (
            line.invoice_ean
            or line.invoice_ncm
            or line.invoice_cest
            or line.invoice_icms_cst
            or line.invoice_icms_csosn
            or line.invoice_st_value_q
        ):
            continue
        product = Product.objects.filter(sku=line.sku).first()
        try:
            with transaction.atomic():
                material_enrichment.suggest_from_invoice(
                    line.material,
                    gtin=line.invoice_ean,
                    other_gtin=line.invoice_package_ean,
                    ncm=line.invoice_ncm,
                    cest=line.invoice_cest,
                    unit=line.invoice_unit,
                    access_key=invoice_key,
                )
                if product is None:
                    continue
                divergences = check_invoice_fiscal(
                    metadata=product.metadata,
                    ncm=line.invoice_ncm,
                    cest=line.invoice_cest,
                    icms_cst=line.invoice_icms_cst,
                    icms_csosn=line.invoice_icms_csosn,
                    st_value_q=line.invoice_st_value_q,
                )
                suggest_from_invoice(
                    product,
                    gtin=line.invoice_ean,
                    other_gtin=line.invoice_package_ean,
                    ncm=line.invoice_ncm,
                    cest=line.invoice_cest,
                    unit=line.invoice_unit,
                    access_key=invoice_key,
                    details={d.field: d.message for d in divergences},
                )
                if divergences:
                    _alert_fiscal_divergence(product=product, divergences=divergences, invoice_key=invoice_key)
        except Exception:
            logger.exception(
                "purchase.catalog_suggestion_failed",
                extra={"product": line.sku, "invoice_key_suffix": invoice_key[-8:]},
            )


def _alert_fiscal_divergence(*, product, divergences, invoice_key: str) -> None:
    """Um aviso por produto e por conjunto de divergências — a próxima NF igual não repete.

    A chave da nota vai no FIM da mensagem: o começo (produto + divergências) é
    o que identifica o aviso, e uma segunda nota que diz a mesma coisa enquanto
    o primeiro aviso segue aberto não levanta outro.
    """
    from shopman.backstage.models import OperatorAlert
    from shopman.backstage.services.alerts import create_alert

    core = (
        f"NF-e de compra diverge do cadastro fiscal de {product.name} ({product.sku}): "
        + " ".join(d.message for d in divergences)
    )
    if OperatorAlert.objects.filter(
        type=FISCAL_DIVERGENCE_ALERT_TYPE, resolved_at__isnull=True, message__startswith=core
    ).exists():
        return
    tail = " Nada mudou no cadastro."
    if any(d.field in ("ncm", "cest") for d in divergences):
        tail += " NCM/CEST da nota ficaram como sugestão na ficha do produto (Revisar sugestão do GTIN)."
    if any(d.field == "st" for d in divergences):
        tail += " O perfil fiscal se troca na aba Fiscal do produto."
    suffix = f" (NF-e …{invoice_key[-9:]})" if invoice_key else ""
    create_alert(type=FISCAL_DIVERGENCE_ALERT_TYPE, message=core + tail + suffix)


def _learn_invoice_product_map(*, supplier, lines: list[ResolvedReceiptLine]) -> None:
    """Persist operator-confirmed NF line → material pairs on the supplier.

    The scan adapter resolves future invoices from
    ``Supplier.metadata.purchase.invoice_product_map`` (see
    docs/reference/data-schemas.md); confirming a receipt is the only writer.
    A divergent existing entry is replaced — the operator's confirmation is the
    freshest truth — but never silently: the swap goes to the structured log.
    """
    learned = {
        line.invoice_product_code: {
            "materialSku": line.sku,
            "conversionLabel": line.applied_conversion.label if line.applied_conversion else "",
            # Só quando a nota diz "UN" e a pessoa disse que é uma embalagem: sem isto,
            # o próximo "12 UN" do mesmo código não se distingue de 12 caixas.
            **(
                {"unitIsPackage": True}
                if line.applied_conversion and _unit_may_be_a_package(line.invoice_commercial_unit, line.material)
                else {}
            ),
        }
        for line in lines
        if line.invoice_product_code
    }
    if not learned:
        return

    metadata = dict(supplier.metadata or {})
    purchase = dict(metadata.get("purchase") or {})
    mapping = dict(_current_invoice_product_map(metadata, purchase))
    changed = False
    for code, entry in learned.items():
        current = mapping.get(code)
        if current == entry:
            continue
        current_sku = _mapped_material_sku(current)
        new_sku = entry["materialSku"]
        if current_sku and current_sku != new_sku:
            logger.warning(
                "purchase.invoice_product_map_overwrite",
                extra={
                    "supplier": supplier.ref,
                    "invoice_product_code": code,
                    "old_material": current_sku,
                    "new_material": new_sku,
                },
            )
        mapping[code] = entry
        changed = True
    if not changed:
        return

    purchase["invoice_product_map"] = mapping
    metadata["purchase"] = purchase
    supplier.metadata = metadata
    supplier.save(update_fields=["metadata", "updated_at"])


def _current_invoice_product_map(metadata: dict[str, Any], purchase: dict[str, Any]) -> dict[str, Any]:
    # Mesma ordem de resolução do adapter (escopo purchase antes da raiz,
    # aliases em INVOICE_PRODUCT_MAP_KEYS): aprender por cima do mapa que o
    # scan realmente lê, senão um mapa manual sob alias ficaria sombreado.
    for scope in (purchase, metadata):
        for key in INVOICE_PRODUCT_MAP_KEYS:
            value = scope.get(key)
            if isinstance(value, dict):
                return value
    return {}


def _mapped_material_sku(entry: Any) -> str:
    if isinstance(entry, str | int):
        return str(entry).strip()
    if isinstance(entry, dict):
        for key in ("materialSku", "material_sku", "sku", "material"):
            if entry.get(key):
                return str(entry[key]).strip()
    return ""


def _invoice_reader_draft(*, access_key: str, qr_payload: str) -> dict[str, Any]:
    path = (getattr(settings, "SHOPMAN_PURCHASE_INVOICE_READER", "") or "").strip()
    if not path:
        return {}
    try:
        reader = import_string(path)
        draft = reader(access_key=access_key, qr_payload=qr_payload)
        return dict(draft or {})
    except Exception:
        logger.warning("purchase.invoice_reader_failed path=%s", path, exc_info=True)
        return {}


_SUPPLIER_REF_STOPWORDS = {
    "ATACADISTA", "ATACADO", "ALIMENTICIO", "ALIMENTICIOS", "ALIMENTOS", "CIA", "COMERCIAL",
    "COMERCIO", "DA", "DAS", "DE", "DISTRIBUICAO", "DISTRIBUIDORA", "DO", "DOS", "E", "EIRELI",
    "EM", "EPP", "EXPORTACAO", "IMPORTACAO", "INDUSTRIA", "INDUSTRIAL", "LTDA", "ME", "MEI",
    "PRODUTO", "PRODUTOS", "SA", "VAREJO",
}


def _supplier_name_key(name: str) -> str:
    """Reduz uma razão social ao núcleo que identifica a empresa.

    ``ESPACO GASTRONOMICO IMPORTADORA LTDA`` e ``Espaço Gastronômico`` são a
    mesma casa escrita de dois jeitos: a NF traz a razão social completa, o
    cadastro do dono traz o nome de boca. Tirar acento, caixa, pontuação e as
    palavras de forma jurídica (LTDA, ME, COMERCIO…) faz as duas colapsarem na
    mesma chave.
    """
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    tokens = [token for token in re.split(r"[^A-Za-z0-9]+", ascii_name.upper()) if token]
    core = [token for token in tokens if token not in _SUPPLIER_REF_STOPWORDS] or tokens
    return "-".join(core[:2])[:40].strip("-")


def _supplier_ref_from_name(name: str) -> str:
    """Ref limpo, minúsculo, sem prefixo de tipo — o padrão da casa.

    O tipo já mora no lugar certo (a tabela, o ref_type do registro); `SUP-` era
    ruído de ERP, e o dono normalizou os 4 que nasceram assim (01/09/2026).
    """
    slug = _supplier_name_key(name)
    return slug.lower() if slug else ""


def _adopt_supplier_by_name(issuer_names: list[str], document_text: str, phone: str) -> str:
    """Encontra um fornecedor JÁ cadastrado, ainda sem CNPJ, que seja este emitente.

    Sem isto, o primeiro escaneamento de NF de um fornecedor que o dono já
    cadastrou pelo nome cria um segundo cadastro para a mesma empresa, e o
    histórico de custo nasce partido em dois. O casamento por CNPJ (acima) não
    alcança esse caso justamente porque o cadastro do dono não tem CNPJ.

    Só adota quem tem ``document`` VAZIO — nunca sobrescreve um CNPJ já
    conhecido — e só quando a chave de nome aponta para UM único candidato:
    empate é ambiguidade, e ambiguidade cadastra novo em vez de adivinhar.
    """
    Supplier = apps.get_model("buyman", "Supplier")
    chaves = {_supplier_name_key(n) for n in issuer_names if n}
    chaves.discard("")
    if not chaves:
        return ""
    candidatos = [
        supplier
        for supplier in Supplier.objects.filter(is_active=True).only("ref", "name", "document", "phone", "metadata")
        if not re.sub(r"\D", "", supplier.document or "") and _supplier_name_key(supplier.name) in chaves
    ]
    if len(candidatos) != 1:
        return ""
    supplier = candidatos[0]
    supplier.document = document_text
    if phone and not (supplier.phone or "").strip():
        supplier.phone = phone
    metadata = dict(supplier.metadata or {})
    purchase = dict(metadata.get("purchase") or {})
    purchase["document_learned_from"] = "nfe_scan"
    metadata["purchase"] = purchase
    supplier.metadata = metadata
    supplier.save(update_fields=["document", "phone", "metadata", "updated_at"])
    logger.info(
        "purchase.supplier_adopted_by_name ref=%s document=%s", supplier.ref, document_text
    )
    return supplier.ref


def _register_supplier_from_issuer(issuer: dict[str, Any]) -> tuple[str, bool]:
    """Resolve (ou cadastre) o fornecedor pelo emitente da NF. Retorna (ref, criado)."""
    Supplier = apps.get_model("buyman", "Supplier")
    document = re.sub(r"\D", "", str(issuer.get("document") or ""))
    name = str(issuer.get("name") or "").strip()
    if not document or not name:
        return "", False
    for supplier in Supplier.objects.all().only("ref", "document"):
        if re.sub(r"\D", "", supplier.document or "") == document:
            return supplier.ref, False
    trade_name = str(issuer.get("tradeName") or "").strip()
    phone = str(issuer.get("phone") or "").strip()[:32]
    document_text = (
        f"{document[0:2]}.{document[2:5]}.{document[5:8]}/{document[8:12]}-{document[12:14]}"
        if len(document) == 14
        else document
    )
    adotado = _adopt_supplier_by_name([trade_name, name], document_text, phone)
    if adotado:
        return adotado, False
    base = _supplier_ref_from_name(trade_name or name)
    if not base:
        return "", False
    ref = base
    suffix = 2
    while Supplier.objects.filter(ref=ref).exists():
        ref = f"{base}-{suffix}"
        suffix += 1
    Supplier.objects.create(
        ref=ref,
        name=name,
        document=document_text,
        phone=phone,
        metadata={"purchase": {"created_from": "nfe_scan"}},
    )
    logger.info("purchase.supplier_autocreated ref=%s document=%s", ref, document)
    return ref, True


def _require_supplier_is_issuer(*, supplier, invoice_key: str) -> None:
    """O fornecedor escolhido tem de ser quem EMITIU a nota.

    O confirm validava a chave e validava que o fornecedor existe e está ativo —
    mas nunca cruzava os dois. Os 14 dígitos do CNPJ do emitente estão DENTRO da
    própria chave, e o código já sabia disso (`_supplier_ref_from_invoice_key`).

    No chão: o scan preenche o fornecedor certo, e o que volta no confirm é o do
    dropdown, que o operador pode ter trocado sem perceber ao navegar entre abas. O
    resultado é movimento com fornecedor errado, custo no fornecedor errado e — o
    pior — o de-para fiscal aprendido NO FORNECEDOR ERRADO, envenenando o scan de
    todas as notas futuras daquele fornecedor. O overwrite loga um aviso; o
    aprendizado inicial não loga nada.

    ⚠️ Fornecedor SEM documento cadastrado não é recusado: recusar quebraria
    entrada legítima por causa de cadastro incompleto, e a nota não fica melhor
    guardada por isso. É o único caso em que a checagem se cala — e ela se cala
    dizendo por quê no log, não em silêncio.
    """
    chave = parse_invoice_access_key(invoice_key) or ""
    if not chave:
        return
    emitente = chave[6:20]
    documento = re.sub(r"\D", "", getattr(supplier, "document", "") or "")
    if not documento:
        logger.info(
            "purchase.issuer_check_skipped supplier=%s reason=sem_documento", supplier.ref
        )
        return
    if documento != emitente:
        raise PurchaseError(
            "O fornecedor selecionado não é quem emitiu esta nota. "
            "Confira o fornecedor antes de dar entrada.",
            code="supplier_not_issuer",
            field="supplierRef",
        )


def _supplier_ref_from_invoice_key(access_key: str) -> str:
    Supplier = apps.get_model("buyman", "Supplier")
    issuer_cnpj = access_key[6:20]
    for supplier in Supplier.objects.filter(is_active=True).only("ref", "document"):
        if re.sub(r"\D", "", supplier.document or "") == issuer_cnpj:
            return supplier.ref
    return ""


def _invoice_key_candidates(raw: str) -> list[str]:
    text = str(raw or "")
    candidates: list[str] = []
    parsed = urlparse(text)
    if parsed.query:
        for value in parse_qs(parsed.query).get("p", []):
            candidates.extend(re.findall(r"\d{44}", re.sub(r"\D", "", value)))
    candidates.extend(re.findall(r"\d{44}", re.sub(r"\D", "", text)))
    return list(dict.fromkeys(candidates))


def _valid_invoice_key(key: str) -> bool:
    if not re.fullmatch(r"\d{44}", key):
        return False
    weights = []
    weight = 2
    for _ in range(43):
        weights.append(weight)
        weight = 2 if weight == 9 else weight + 1
    total = sum(int(digit) * weight for digit, weight in zip(reversed(key[:43]), weights, strict=True))
    remainder = total % 11
    check_digit = 0 if remainder in (0, 1) else 11 - remainder
    return check_digit == int(key[-1])


def _receipt_reason(*, mode: str, source_ref: str) -> str:
    prefix = "Compra NF" if mode == "invoice" else "Compra sem NF"
    return f"{prefix} {source_ref[-12:]}"


def _receipt_batch_note(*, receipt_note: str, line_note: str) -> str:
    return "\n".join(note for note in (receipt_note, line_note) if note)


def _receipt_rejection_ref(*, source_ref: str, supplier_ref: str) -> str:
    digest = hashlib.sha1(f"{source_ref}:{supplier_ref}".encode()).hexdigest()[:6].upper()
    return f"DEV-{timezone.localdate():%y%m%d}-{digest}"


def _receipt_rejection_dedupe_key(*, source_ref: str, supplier_ref: str, reason: str, lines_text: str) -> str:
    digest = hashlib.sha1(f"{source_ref}:{supplier_ref}:{reason}:{lines_text}".encode()).hexdigest()[:16]
    return f"purchase.receipt_rejected:{supplier_ref[:32]}:{digest}"[:128]


def _receipt_rejection_lines(raw_lines: list[Any]) -> str:
    Material = apps.get_model("buyman", "Material")
    rows: list[str] = []
    material_names = {
        item.sku: item.name
        for item in Material.objects.filter(
            sku__in=[str(line.get("materialSku") or line.get("material_sku") or "") for line in raw_lines if isinstance(line, dict)]
        ).only("sku", "name")
    }
    for raw in raw_lines:
        if not isinstance(raw, dict):
            continue
        sku = str(raw.get("materialSku") or raw.get("material_sku") or "").strip()
        qty = str(raw.get("purchaseQty") or raw.get("purchase_qty") or "").strip()
        note = str(raw.get("lineNote") or raw.get("line_note") or "").strip()
        label = material_names.get(sku, sku or "item")
        suffix = f" ({note})" if note else ""
        rows.append(f"- {label}: {qty or '?'}{suffix}")
    return "\n".join(rows)


def _manual_source_ref(*, supplier_ref: str, note: str, lines: list | None = None) -> str:
    """A identidade de uma entrada SEM nota — derivada do conteúdo, não do relógio.

    ⚠️ Isto carregava `timezone.now()` no seed, então a mesma entrada gerava um ref
    diferente a cada chamada. Servia para nomear um lote; NÃO serve para responder
    "essa entrada já foi feita?", que é o que a trava de recibo precisa perguntar.

    Com o conteúdo no seed, dois envios do mesmo recebimento colidem — que é o
    ponto. Duas entradas legitimamente iguais no mesmo dia (o fornecedor voltou com
    outra remessa idêntica) também colidem: é o preço, e é o lado seguro do erro.
    Quem precisa registrar a segunda declara a diferença na observação.

    O dia entra no seed porque a guarda lê o ledger, que não se apaga: sem ele, a
    mesma entrega da semana seguinte ficaria trancada para sempre.
    """
    corpo = ""
    if lines:
        corpo = "|".join(
            f"{line.sku}:{line.purchase_qty}:{line.total_cost_q}" for line in lines
        )
    seed = f"{supplier_ref}:{timezone.localdate():%Y-%m-%d}:{note}:{corpo}"
    digest = hashlib.sha1(seed.encode("utf-8")).hexdigest()[:10].upper()
    return f"MANUAL-{digest}"


def _batch_ref(*, source_ref: str, line: ResolvedReceiptLine) -> str:
    """A referência do lote — a do FORNECEDOR quando a nota informa.

    Num recall, quem chama o lote é quem fabricou: o aviso diz "lote L2408A",
    não o código que a nossa entrada inventou. Guardar o número da nota é o que
    torna a pergunta "esse lote entrou aqui?" respondível em segundos.

    O SKU entra na frente porque o número do fornecedor só é único dentro do
    produto dele: dois insumos diferentes podem chegar com "L2408A" no mesmo
    dia, e o lote é chave global no Stockman. Sem lote na nota — o caso comum,
    porque ``rastro`` é opcional — vale o código derivado de sempre.
    """
    sku = re.sub(r"[^A-Z0-9]+", "", line.sku.upper())[:18] or "SKU"
    if line.invoice_lot:
        lot = re.sub(r"[^A-Z0-9]+", "", line.invoice_lot.upper())[:20]
        if lot:
            return f"{sku}-L{lot}"[:50]
    source = re.sub(r"[^A-Z0-9]+", "", source_ref.upper())[-10:] or "REC"
    seed = f"{source_ref}:{line.line_id}:{line.sku}:{line.expiry_date}"
    digest = hashlib.sha1(seed.encode("utf-8")).hexdigest()[:8].upper()
    return f"BUY-{source}-{sku}-{digest}"[:50]


def _decimal(raw: Any) -> Decimal:
    try:
        return Decimal(str(raw).replace(",", "."))
    except InvalidOperation:
        return Decimal("0")
