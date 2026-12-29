"""Production operator mutation facade.

Backstage views call this module for production mutations. Domain invariants
remain in ``shopman.shop.services.production`` and Craftsman; this layer is the
operator-surface boundary for form-oriented actions.
"""

from __future__ import annotations

import csv
import hashlib
import logging
import re
import tempfile
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal

from django.conf import settings
from django.utils import timezone
from shopman.utils.formatting import format_clock
from shopman.utils.spreadsheet import escape_cell

from shopman.backstage.services.exceptions import (
    ProductionConflict,
    ProductionError,
    ProductionNotFound,
)
from shopman.shop.services import production as production_core
from shopman.shop.services.old_dough import settle as settle_old_dough
from shopman.shop.services.receiving_position import IN_HOUSE_STORED_REASON, store_in_house_materials

logger = logging.getLogger(__name__)

QUICK_FINISH_RECEIPT_SCOPE = "production:quick-finish-attempt"
PROJECTED_ACTION_CLAIM_SCOPE = "production:projected-action-claim"
QUICK_FINISH_EXECUTION_LEASE_SECONDS = 120


def _operator_error(exc: Exception) -> Exception:
    """Traduz um ``CraftError`` do kernel para a borda do operador.

    Sem isto, dois quiosques fechando a MESMA fornada davam 500 cru com
    mensagem em inglês (o ``CraftError`` não é DRF nem ``ProductionError``,
    então nenhuma view o capturava). Conflito de estado (fechada/estornada/
    alterada em outra tela) vira ``ProductionConflict`` → 409; o resto vira
    ``ProductionError`` → 400. Exceção que não é ``CraftError`` volta como
    veio (o chamador decide).

    ``StockError`` entra na mesma tradução. Na borda Backstage, o ``atomic``
    externo inclui os receivers e impede afirmar que a fornada foi fechada
    quando qualquer perna transacional falhou.
    """
    from django.core.exceptions import ObjectDoesNotExist
    from shopman.craftsman.exceptions import CraftError
    from shopman.stockman.exceptions import StockError

    if isinstance(exc, StockError):
        # A frase do estoque, sem o código entre colchetes ("[INSUFFICIENT_QUANTITY] …"):
        # o operador lê o que aconteceu, e o código fica no log.
        logger.warning("production.stock_error code=%s data=%s", exc.code, getattr(exc, "data", {}))
        return ProductionError(
            f"O estoque não aceitou: {_lower_first(exc.message)}. Nada foi gravado. Atualize o painel e tente de novo."
        )
    if isinstance(exc, ObjectDoesNotExist):
        return ProductionNotFound(
            "Recurso de produção não encontrado.",
            resource="production_resource",
            identifier="",
        )
    if not isinstance(exc, CraftError):
        return exc
    code = getattr(exc, "code", "")
    data = getattr(exc, "data", {}) or {}
    if code in ("TERMINAL_STATUS", "VOID_FROM_DONE"):
        if str(data.get("status") or "") == "void":
            return ProductionConflict("Este lote foi cancelado. Atualize o painel.", data=data)
        if code == "VOID_FROM_DONE":
            return ProductionConflict("Lote finalizado não pode ser cancelado.", data=data)
        return ProductionConflict(
            "Este lote já foi finalizado em outra tela. Atualize o painel.",
            data=data,
        )
    if code in (
        "INVALID_STATUS",
        "STALE_REVISION",
        "IDEMPOTENCY_CONFLICT",
        "AMBIGUOUS_WORK_ORDER",
    ):
        return ProductionConflict(
            "O lote mudou em outra tela. Atualize o painel e tente de novo.",
            code="conflict",
            data={**data, "cause": code.lower()},
        )
    if code == "INVALID_QUANTITY":
        return ProductionError("Quantidade inválida.")
    if code == "COMMITTED_HOLDS":
        return ProductionError(_committed_holds_message(data.get("committed")))
    if code == "INSUFFICIENT_MATERIALS":
        names = _input_names(str(row.get("sku") or "") for row in data.get("shortages") or ())
        listed = f": {', '.join(names)}" if names else ""
        return ProductionError(
            f"Falta insumo para esta quantidade{listed}. Revise o número ou peça ao Compras antes de planejar."
        )
    if code == "DOWNSTREAM_DEFICIT":
        refs = [str(row.get("wo_ref") or "") for row in data.get("deficit") or ()]
        products = _work_order_product_names(refs)
        listed = f" ({', '.join(products)})" if products else ""
        return ProductionError(
            "Reduzir este lote deixa faltar para os lotes que já estão planejados com ele"
            f"{listed}. Reduza esses lotes primeiro."
        )
    if code in ("RECIPE_NOT_FOUND", "WORK_ORDER_NOT_FOUND"):
        recipe = code == "RECIPE_NOT_FOUND"
        return ProductionNotFound(
            "Receita não encontrada. Atualize o painel." if recipe else "Lote não encontrado. Atualize o painel.",
            resource="recipe" if recipe else "work_order",
            identifier=str(data.get("ref") or data.get("work_order") or ""),
        )
    if code == "AMBIGUOUS_RECIPE":
        return ProductionError("Há mais de uma receita ativa para este produto. Arquive a que sobra em Receitas.")
    if code == "BOM_CYCLE":
        return ProductionError("A receita usa a si mesma em alguma etapa. Confira a receita em Receitas.")
    if code in _CRAFT_CODES_IN_PORTUGUESE:
        return ProductionError(exc.message)
    # Código que a Produção ainda não traduz: o operador lê o que fazer, e o código
    # vai para o log, para virar tradução (nunca "[CODE] message in English").
    logger.warning("production.untranslated_craft_error code=%s data=%s", code, data)
    return ProductionError("Não deu para salvar esta mudança na produção. Atualize o painel e tente de novo.")


#: Códigos do Craftsman cuja mensagem padrão já é a frase da casa.
_CRAFT_CODES_IN_PORTUGUESE = frozenset(
    {
        "MADE_TO_ORDER_RECIPE",
        "FORMULA_INVALID",
        "ENTRY_WITHOUT_SKU",
        "ITEM_WITHOUT_SKU",
        "VERSION_NOT_DRAFT",
        "PART_WITHOUT_FORMULA",
        "PART_EXCEEDS_BASE",
        "ENTRY_ARCHIVED",
        "ANCHOR_EMPTY",
    }
)


def _committed_holds_message(committed) -> str:
    """A trava de redução, numa frase só (P1-13): a do vínculo e a do Core dizem isto."""
    try:
        amount = _qty(Decimal(str(committed)))
    except (ArithmeticError, TypeError, ValueError):
        # silêncio-deliberado: sem a quantidade, a trava fala sem o número
        return "Há encomendas para este dia. O plano não pode ficar abaixo delas."
    return f"Há {amount} un. encomendadas para este dia. O plano não pode ficar abaixo disso."


def _lower_first(text: str) -> str:
    text = str(text or "").strip().rstrip(".")
    return text[:1].lower() + text[1:] if text else "a operação falhou"


def _input_names(skus) -> list[str]:
    """O nome de cada insumo, como o cadastro chama (nunca o SKU cru)."""
    wanted = [sku for sku in dict.fromkeys(skus) if sku]
    if not wanted:
        return []
    names: dict[str, str] = {}
    try:
        from shopman.buyman.models import Material
        from shopman.craftsman.models import Recipe

        from shopman.backstage.projections.production import _product_names

        names.update(_product_names(set(wanted)))
        names.update(
            (sku, name)
            for sku, name in Material.objects.filter(sku__in=wanted).values_list("sku", "name")
            if sku not in names and str(name or "").strip()
        )
        names.update(
            (sku, name)
            for sku, name in Recipe.objects.filter(output_sku__in=wanted, is_active=True).values_list("output_sku", "name")
            if sku not in names and str(name or "").strip()
        )
    except Exception:  # silêncio-deliberado: sem nome, a frase sai sem a lista
        logger.warning("production.input_names_failed", exc_info=True)
    return [names.get(sku, sku) for sku in wanted]


def _work_order_product_names(refs) -> list[str]:
    wanted = [ref for ref in dict.fromkeys(refs) if ref]
    if not wanted:
        return []
    try:
        from shopman.craftsman.models import WorkOrder

        skus = dict(WorkOrder.objects.filter(ref__in=wanted).values_list("ref", "output_sku"))
    except Exception:  # silêncio-deliberado: sem nome, a frase sai sem a lista
        logger.warning("production.work_order_names_failed", exc_info=True)
        return []
    return list(dict.fromkeys(_input_names(skus.get(ref, "") for ref in wanted)))


def _speaks_to_operator(func):
    """A recusa do Core ou do estoque chega ao operador em português, nunca como 500.

    Para os serviços que não passavam pelo ``_operator_error``: um ``CraftError``
    ou ``StockError`` vindo de dentro deles escapava da view (que só conhece
    ``ProductionError``) e virava 500 com a mensagem do Core em inglês (P1-13).
    """
    import functools

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except ProductionError:
            raise
        except Exception as exc:
            translated = _operator_error(exc)
            raise translated from (None if translated is exc else exc)

    return wrapper


def _positive_quantity(value, *, allow_zero: bool = False) -> Decimal:
    """Normalize an operator quantity before fingerprints or domain arithmetic.

    Planning alone accepts zero because that is the explicit gesture that clears
    an existing matrix cell. Starting, finishing and every QC group remain
    strictly positive.
    """
    try:
        quantity = Decimal(str(value))
    except (ArithmeticError, TypeError, ValueError) as exc:
        raise ProductionError("Quantidade inválida.") from exc
    if not quantity.is_finite() or quantity < 0 or (quantity == 0 and not allow_zero):
        raise ProductionError("Quantidade inválida.")
    return quantity


@dataclass(frozen=True)
class MissingMaterial:
    sku: str
    needed: Decimal
    available: Decimal
    #: Unidade da ficha em que ``needed`` e ``available`` foram comparados.
    unit: str = ""

    @property
    def shortage(self) -> Decimal:
        return max(Decimal("0"), self.needed - self.available)


#: ``WorkOrder.meta``: quem disse que este lote é outra massa, quando, e o que já tinha saído.
ANOTHER_DOUGH_KEY = "another_dough_confirmed"


@dataclass(frozen=True)
class IngredientsAlreadyOut:
    """Os insumos deste preparo saíram pela ficha de um lote que fechou sem ele no último dia."""

    name: str
    #: ``(ref, nome, hora do fechamento)`` de cada lote que já tirou os insumos.
    lots: tuple[tuple[str, str, datetime], ...]
    #: ``(sku, quantidade, unidade)`` do que saiu.
    items: tuple[tuple[str, Decimal, str], ...]

    @property
    def question(self) -> str:
        today = timezone.localdate()
        lots = " e com ".join(
            f"{name}, {'' if timezone.localdate(at) == today else 'ontem '}às {format_clock(at)}" for _, name, at in self.lots
        )
        return (
            f"Os insumos de {self.name} já saíram com {lots}. "
            "É a mesma massa? Então não registre. É outra? Siga."
        )

    def fact(self) -> dict:
        return {
            "lots": [ref for ref, _, _ in self.lots],
            "items": [{"sku": sku, "quantity": _qty(quantity), "unit": unit} for sku, quantity, unit in self.items],
        }


class ProductionStockShortError(ProductionError):
    """Raised when material validation detects a shortage.

    ``already_out``: os insumos deste preparo já saíram. Sozinho é pergunta, sem PIN, na
    abertura e no fechamento; junto de uma falta, a falta manda.

    ``stage`` diz de onde veio a falta. Na abertura (``"start"``) ela é aviso: o
    padeiro lê o que falta e decide, e a confirmação do mesmo impacto abre o lote.
    No fechamento (``"finish"``) é trava: só fecha com a assinatura de quem pode
    autorizar (decisão 3 do dono, D-042).

    ``output_sku``: o que se ia produzir, quando a recusa é do lote avulso e não há lote.
    """

    def __init__(
        self,
        *,
        work_order_ref: str,
        missing: list[MissingMaterial],
        stage: str = "finish",
        already_out=None,
        output_sku: str = "",
    ):
        self.work_order_ref = work_order_ref
        self.missing = missing
        self.stage = stage
        self.already_out = already_out
        self.output_sku = output_sku
        summary = ", ".join(f"{item.sku}: faltam {_qty(item.shortage)}" for item in missing)
        target = f" para {work_order_ref}" if work_order_ref else ""
        parts = [f"Insumos insuficientes{target}: {summary}"] if missing else []
        super().__init__(". ".join([*parts, *([already_out.question] if already_out else [])]))


class ProductionBatchTraceabilityError(ProductionError):
    """A finish cannot commit if its saleable batch facts cannot be written."""

    def __init__(self, *, work_order_ref: str, output_sku: str, cause: Exception):
        self.work_order_ref = work_order_ref
        self.output_sku = output_sku
        self.cause = cause
        super().__init__(
            "O lote não foi finalizado porque a rastreabilidade falhou. Atualize o painel e tente novamente."
        )


class ProductionOrderShortError(ProductionError):
    """Raised when an operation no longer covers linked orders."""

    def __init__(
        self,
        *,
        work_order_ref: str,
        required: Decimal,
        requested: Decimal,
        order_refs: tuple[str, ...],
        allow_override: bool = True,
        confirmable: bool = False,
        orders: tuple[tuple[str, Decimal], ...] = (),
        order_lines: tuple[tuple[str, str, str], ...] = (),
        message: str = "",
    ):
        self.work_order_ref = work_order_ref
        self.required = required
        self.requested = requested
        self.order_refs = order_refs
        self.allow_override = allow_override
        # O lote que rendeu menos que o encomendado fecha com a verdade (decisão 1 do
        # dono, 23/11/2026): a recusa vira pergunta informada, e quem fecha o lote
        # confirma sem pedir autorização de gerente.
        self.confirmable = confirmable
        #: O que cada pedido espera desta produção, na ordem em que reservou.
        self.orders = orders
        #: ``(encomenda, linha, quantidade)``: só para a confirmação saber se a encomenda mudou.
        self.order_lines = order_lines
        short = max(Decimal("0"), required - requested)
        super().__init__(
            message
            or (
                f"{work_order_ref} tem {_qty(required)} un. comprometidas; "
                f"a nova quantidade deixa {_qty(short)} un. descobertas."
            )
        )


class ProductionPreparoCeilingError(ProductionError):
    """O plano passaria da massa já produzida para a data (regra do dono, #3681).

    Nada se grava; a recusa diz até quanto o lote vai, e a mesma ação serve à
    tentativa revisada (``_release_refused_planning_attempt``).
    """


def production_shortage_snapshot(exc: ProductionError) -> dict | None:
    """Canonical impact approved by the operator in a shortage continuation."""
    if isinstance(exc, ProductionStockShortError):
        return {
            "kind": "material_shortage",
            "work_order_ref": exc.work_order_ref,
            "missing": [
                {
                    "sku": item.sku,
                    "needed": _qty(item.needed),
                    "available": _qty(item.available),
                    "shortage": _qty(item.shortage),
                }
                for item in exc.missing
            ],
            **({"already_out": exc.already_out.fact()} if exc.already_out else {}),
        }
    if isinstance(exc, ProductionOrderShortError):
        return {
            "kind": "order_shortage",
            "work_order_ref": exc.work_order_ref,
            "required": _qty(exc.required),
            "requested": _qty(exc.requested),
            "order_refs": list(exc.order_refs),
            # Encomenda que mudou pergunta de novo, mesmo com o total igual. Vai o resumo, não a
            # lista: a prova tem tamanho máximo, e a tela já lê ``orders``.
            "demand": hashlib.sha256(
                repr([[(ref, _qty(quantity)) for ref, quantity in exc.orders], list(exc.order_lines)]).encode()
            ).hexdigest(),
        }
    return None


def _require_approved_shortage_snapshot(
    approved: dict | None,
    current_error: ProductionError | None,
) -> None:
    current = production_shortage_snapshot(current_error) if current_error else None
    if current_error is not None and approved is None:
        # A reason/force bit is never an approval. The exact impact must have
        # come back from the signed shortage continuation offered by the API.
        raise current_error
    if approved is None:
        return
    if current == approved:
        return
    if current_error is not None:
        # Return the newly observed impact as a fresh 409/proof; do not apply an
        # approval that was granted for a smaller or otherwise different loss.
        raise current_error
    raise ProductionConflict(
        "A falta mudou desde a autorização. Atualize o painel e tente novamente.",
        data={"cause": "shortage_snapshot_changed"},
    )


def has_committed_mutation_attempt(
    *,
    action_kind: str,
    work_order_id,
    idempotency_key: str | None,
    body: dict,
) -> bool:
    """Identify only a durable commit for an exact client attempt.

    This supports response-loss recovery after the projection expires.  It is
    deliberately narrower than "an object with this status exists": the
    canonical service still receives the request and validates its frozen
    actor/payload before returning the replayed result.
    """
    client_key = str(idempotency_key or "").strip()
    if not client_key:
        return False

    from shopman.craftsman.models import WorkOrder, WorkOrderEvent

    event_specs = {
        "start": ("start", WorkOrderEvent.Kind.STARTED),
        "review_qc": ("quality-review", WorkOrderEvent.Kind.QUALITY_REVIEWED),
        "correct_qc": ("quality-correction", WorkOrderEvent.Kind.QUALITY_CORRECTED),
        "void": ("void", WorkOrderEvent.Kind.VOIDED),
        "oven_arm": ("oven-arm", WorkOrderEvent.Kind.OVEN_ARMED),
        "oven_conclude": ("oven-conclude", WorkOrderEvent.Kind.OVEN_CONCLUDED),
    }
    if action_kind == "plan":
        return WorkOrderEvent.objects.filter(
            idempotency_key=f"production.plan:{client_key}",
            kind__in=(
                WorkOrderEvent.Kind.PLANNED,
                WorkOrderEvent.Kind.PLANNING_CONFIRMED,
                WorkOrderEvent.Kind.ADJUSTED,
                WorkOrderEvent.Kind.VOIDED,
            ),
        ).exists()
    if action_kind == "review_qc_batch":
        items = list(body.get("items") or [])
        if not items:
            return False
        keys = {
            _mutation_idempotency_key("quality-review", item["work_order_id"], client_key) for item in items
        }
        return (
            WorkOrderEvent.objects.filter(
                kind=WorkOrderEvent.Kind.QUALITY_REVIEWED,
                idempotency_key__in=keys,
            ).count()
            == len(keys)
        )
    if action_kind in event_specs and work_order_id is not None:
        action, event_kind = event_specs[action_kind]
        return WorkOrderEvent.objects.filter(
            work_order_id=work_order_id,
            kind=event_kind,
            idempotency_key=_mutation_idempotency_key(
                action,
                work_order_id,
                client_key,
            ),
        ).exists()
    if action_kind == "finish" and work_order_id is not None:
        work_order = WorkOrder.objects.filter(pk=work_order_id).first()
        if work_order is None:
            return False
        finish_key = _finish_idempotency_key(
            work_order,
            quantity=body.get("quantity"),
            quality=body.get("quality", ""),
            partition=body.get("partition"),
            force=bool(body.get("force")),
            override_reason=body.get("reason", ""),
            authorized_by=body.get("_authorized_by", ""),
            yield_deviation_confirmed=bool(body.get("yield_deviation_confirmed")),
            yield_deviation_reason=body.get("yield_deviation_reason", ""),
            client_key=client_key,
        )
        return WorkOrderEvent.objects.filter(
            work_order=work_order,
            kind=WorkOrderEvent.Kind.FINISHED,
            idempotency_key=finish_key,
        ).exists()
    if action_kind == "quick_finish":
        from shopman.orderman.models import IdempotencyKey

        receipt = IdempotencyKey.objects.filter(
            scope=QUICK_FINISH_RECEIPT_SCOPE,
            key=client_key,
        ).first()
        if receipt is None:
            return False
        if receipt.status == "done":
            return True
        receipt_body = dict(receipt.response_body or {})
        work_order = WorkOrder.objects.filter(ref=str(receipt_body.get("work_order_ref") or "")).first()
        if work_order is None:
            return False
        finish_key = _finish_idempotency_key(
            work_order,
            quantity=body.get("quantity"),
            quality="",
            partition=body.get("partition"),
            force=bool(body.get("force")),
            override_reason=body.get("reason", ""),
            authorized_by=body.get("_authorized_by", ""),
            yield_deviation_confirmed=False,
            yield_deviation_reason="",
            client_key=client_key,
        )
        return WorkOrderEvent.objects.filter(
            work_order=work_order,
            kind=WorkOrderEvent.Kind.FINISHED,
            idempotency_key=finish_key,
        ).exists()
    return False


def _require_irreversible_attempt(
    *,
    actor: str,
    expected_rev: int | None,
    idempotency_key: str | None,
) -> None:
    """Fail closed before an irreversible service writer can inspect its target."""
    missing = []
    if not str(actor or "").strip():
        missing.append("actor")
    if expected_rev is None:
        missing.append("expected_rev")
    if not str(idempotency_key or "").strip():
        missing.append("idempotency_key")
    if missing:
        raise ProductionConflict(
            "A mutação exige operador, revisão e chave idempotente.",
            data={
                "cause": "missing_mutation_attempt",
                "missing": missing,
            },
        )


def _require_creation_attempt(*, actor: str, idempotency_key: str | None) -> None:
    """Require a durable identity before a writer can create a work order."""
    missing = []
    if not str(actor or "").strip():
        missing.append("actor")
    if not str(idempotency_key or "").strip():
        missing.append("idempotency_key")
    if missing:
        raise ProductionConflict(
            "A criação exige operador e chave idempotente.",
            data={
                "cause": "missing_mutation_attempt",
                "missing": missing,
            },
        )


def _delivered_beyond_other_lots(work_order) -> Decimal:
    """Quanto já foi ENTREGUE contra o saldo de produção da data e os outros lotes não cobrem.

    A entrega feita antes do fechamento é baixa contra o saldo de produção (#2724),
    lida do ledger pela conta do Stockman (``_early_deliveries``, a mesma do
    ``carry_deliveries``): a baixa, menos o que já seguiu ou voltou. Os outros lotes
    abertos (planejados ou iniciados) do mesmo produto e dia ainda podem cobri-la.
    """
    from shopman.craftsman.models import WorkOrder
    from shopman.stockman.models import Quant
    from shopman.stockman.services.planning import _early_deliveries

    if not work_order.target_date:
        return Decimal("0")
    quants = Quant.objects.filter(sku=work_order.output_sku, target_date=work_order.target_date)
    delivered = sum(
        (part for quant in quants for _hold, part, _kind, _settles in _early_deliveries(quant, limit=Decimal("1e30"))),
        Decimal("0"),
    )
    if delivered <= 0:
        return Decimal("0")
    others = (
        WorkOrder.objects.filter(
            output_sku=work_order.output_sku,
            target_date=work_order.target_date,
            status__in=(WorkOrder.Status.PLANNED, WorkOrder.Status.STARTED),
        )
        .exclude(pk=work_order.pk)
        .values_list("quantity", flat=True)
    )
    return max(delivered - sum((Decimal(str(qty)) for qty in others), Decimal("0")), Decimal("0"))


def _refuse_void_with_deliveries(work_order) -> None:
    """Cancelar o lote que já entregou pão é recusado, como reduzir e fechar abaixo (#2729).

    A entrega feita antes do fechamento é baixa contra o saldo de produção da data
    (#2724). Cancelar o lote deixava essa entrega registrada num saldo zerado, de um
    lote que não produziu nada, sem aviso: saía pão sem produção. Reduzir o plano
    abaixo do comprometido e fechar abaixo do entregue já são recusados; o
    cancelamento é o único que passava.

    Só a ENTREGA trava. A reserva sem entrega continua podendo ser cancelada: vira
    fato do pedido (#2547). E a entrega que outro lote aberto do mesmo produto e dia
    ainda cobre não trava.
    """
    from shopman.craftsman.models import WorkOrder

    if work_order.status not in (WorkOrder.Status.PLANNED, WorkOrder.Status.STARTED):
        return
    delivered = _delivered_beyond_other_lots(work_order)
    if delivered > 0:
        raise ProductionError(
            f"Não dá para cancelar o lote {work_order.ref}: {_qty(delivered)} un. dele já foram entregues. "
            "Finalize o lote com o que ele rendeu."
        )


def _refuse_finish_below_delivered(work_order, finished: Decimal) -> None:
    """Finalizar o lote com menos do que já foi entregue dele é recusado com o motivo (#2731).

    Com o pedido ainda ativo, a guarda dos pedidos recusa antes, com a frase das
    unidades comprometidas. Com o pedido já concluído, quem recusava era o ledger,
    com a frase genérica do estoque ("[INSUFFICIENT_AVAILABLE] Quantidade
    solicitada indisponível"), e o forneiro não lia o motivo.
    """
    delivered = _delivered_beyond_other_lots(work_order)
    if delivered > finished:
        raise ProductionError(
            f"Não dá para finalizar o lote {work_order.ref} com {_qty(finished)} un.: "
            f"{_qty(delivered)} un. dele já foram entregues. Confira a contagem: o lote rendeu pelo menos isso."
        )


def _void_locked_work_order(
    work_order,
    *,
    actor: str,
    reason: str,
    expected_rev: int | None,
    idempotency_key: str | None,
) -> str:
    """O cancelamento com as guardas dele, sobre um lote já travado.

    Um caminho só para "Cancelar lote…" e para zerar o lote no Planejamento: as
    duas portas tiram o lote do plano, então as duas passam pela mesma guarda do
    pão entregue (#3232) e gravam o motivo que a pessoa deu.
    """
    _refuse_void_with_deliveries(work_order)
    result = production_core.void_work_order(
        work_order.pk,
        actor=actor,
        reason=reason,
        expected_rev=expected_rev,
        idempotency_key=idempotency_key,
    )
    _abandon_open_oven_run(
        work_order,
        actor=actor,
        transition="void",
        reason="work_order_voided",
    )
    return result


def apply_void(
    work_order_id,
    *,
    actor: str,
    expected_rev: int | None = None,
    idempotency_key: str | None = None,
    reason: str = "Cancelado via produção rápida",
) -> str:
    """Void a work order from the operator surface."""
    from django.db import transaction
    from shopman.craftsman.models import WorkOrder

    _require_irreversible_attempt(
        actor=actor,
        expected_rev=expected_rev,
        idempotency_key=idempotency_key,
    )
    try:
        with transaction.atomic():
            work_order = WorkOrder.objects.select_for_update().get(pk=work_order_id)
            return _void_locked_work_order(
                work_order,
                actor=actor,
                reason=reason,
                expected_rev=expected_rev,
                idempotency_key=_mutation_idempotency_key("void", work_order_id, idempotency_key),
            )
    except WorkOrder.DoesNotExist:
        raise ProductionNotFound(
            "Ordem de produção não encontrada.",
            resource="work_order",
            identifier=str(work_order_id),
        ) from None
    except Exception as exc:
        logger.debug("production_quick_finish_failed", exc_info=True)
        translated = _operator_error(exc)
        raise translated from (None if translated is exc else exc)


def _quick_finish_attempt(*, recipe_id, quantity, position_id, partition) -> dict:
    import json

    try:
        normalized_partition = json.loads(
            json.dumps(
                partition,
                default=str,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            )
        )
    except (TypeError, ValueError) as exc:
        raise ProductionError("Partição de conclusão rápida inválida.") from exc
    return {
        "recipe_id": str(recipe_id),
        "quantity": _qty(Decimal(str(quantity))),
        "position_id": str(position_id or ""),
        "partition": normalized_partition,
    }


def _quick_finish_receipt_exists(idempotency_key: str | None) -> bool:
    if not idempotency_key:
        return False
    from shopman.orderman.models import IdempotencyKey

    return IdempotencyKey.objects.filter(
        scope=QUICK_FINISH_RECEIPT_SCOPE,
        key=str(idempotency_key).strip(),
    ).exists()


def _preflight_quick_finish(
    *,
    recipe_id,
    quantity,
    partition,
    force: bool,
    override_reason: str,
):
    """Validate the command before creating any persistent receipt or WO."""
    from types import SimpleNamespace

    from shopman.craftsman.models import ProductionMode, Recipe

    if force and not str(override_reason or "").strip():
        raise ProductionError("Justificativa obrigatória para confirmar a falta.")
    try:
        recipe = Recipe.objects.get(pk=recipe_id, is_active=True, production_mode=ProductionMode.BATCH)
    except Recipe.DoesNotExist:
        raise ProductionNotFound(
            "Receita de produção não encontrada.",
            resource="recipe",
            identifier=str(recipe_id),
        ) from None
    resolve_partition(
        SimpleNamespace(
            pk=0,
            output_sku=recipe.output_sku,
            target_date=timezone.localdate(),
        ),
        quantity=quantity,
        partition=partition,
    )
    return recipe


def _claim_projected_action_attempt(
    *,
    projected_action_proof: str,
    idempotency_key: str,
    attempt: dict,
) -> None:
    """Bind one projected action proof to exactly one client attempt.

    Every signed action is a single-use capability. Without this claim,
    changing only the idempotency key could reuse one still-fresh projection
    to create another WorkOrder, or emit unlimited no-op confirmation events
    for a target whose revision did not change.
    """
    if not projected_action_proof or not idempotency_key:
        return

    from django.db import IntegrityError, transaction
    from shopman.orderman.models import IdempotencyKey

    proof_digest = hashlib.sha256(projected_action_proof.encode("utf-8")).hexdigest()
    import json

    attempt_digest = hashlib.sha256(
        json.dumps(
            attempt,
            default=str,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    ).hexdigest()
    client_key = str(idempotency_key).strip()
    for _attempt in range(2):
        with transaction.atomic():
            claim = (
                IdempotencyKey.objects.select_for_update()
                .filter(scope=PROJECTED_ACTION_CLAIM_SCOPE, key=proof_digest)
                .first()
            )
            if claim is None:
                try:
                    with transaction.atomic():
                        IdempotencyKey.objects.create(
                            scope=PROJECTED_ACTION_CLAIM_SCOPE,
                            key=proof_digest,
                            status="done",
                            response_code=204,
                            response_body={
                                "idempotency_key": client_key,
                                "attempt_digest": attempt_digest,
                            },
                        )
                    return
                except IntegrityError:
                    # silêncio-deliberado: corrida pelo recibo da tentativa; a volta seguinte relê
                    continue
            claimed_key = str((claim.response_body or {}).get("idempotency_key") or "")
            if claimed_key == client_key:
                if (claim.response_body or {}).get("attempt_digest") != attempt_digest:
                    raise ProductionConflict(
                        "Esta chave já pertence a outra tentativa projetada.",
                        data={"cause": "idempotency_conflict"},
                    )
                if (claim.response_body or {}).get("released"):
                    # A dona volta ("Salvar com justificativa"): a posse é dela de novo.
                    claim.response_body = {"idempotency_key": client_key, "attempt_digest": attempt_digest}
                    claim.save(update_fields=["response_body"])
                return
            if (claim.response_body or {}).get("released"):
                # A tentativa dona foi recusada sem gravar nada: a ação serve à
                # tentativa revisada, com outra chave (ver _release_projected_action_attempt).
                claim.response_body = {"idempotency_key": client_key, "attempt_digest": attempt_digest}
                claim.save(update_fields=["response_body"])
                return
            raise ProductionConflict(
                "Esta ação projetada já foi consumida por outra tentativa.",
                data={"cause": "projected_action_consumed"},
            )
    raise ProductionConflict(
        "Não foi possível confirmar a posse da ação projetada.",
        data={"cause": "projected_action_claim_conflict"},
    )


def _release_projected_action_attempt(*, projected_action_proof: str, idempotency_key: str) -> None:
    """Solta a posse da ação projetada que ESTA tentativa tomou, quando ela foi recusada.

    Só a tentativa dona solta: a posse de outra chave fica como está. Soltar não
    apaga: a mesma chave continua presa ao que tentou (outro número com ela é
    conflito), e só OUTRA chave pode tomar a ação.
    """
    if not projected_action_proof or not idempotency_key:
        return
    from shopman.orderman.models import IdempotencyKey

    proof_digest = hashlib.sha256(projected_action_proof.encode("utf-8")).hexdigest()
    claim = IdempotencyKey.objects.filter(scope=PROJECTED_ACTION_CLAIM_SCOPE, key=proof_digest).first()
    if claim is not None and str((claim.response_body or {}).get("idempotency_key") or "") == str(idempotency_key).strip():
        claim.response_body = {**(claim.response_body or {}), "released": True}
        claim.save(update_fields=["response_body"])


def _claim_quick_finish_receipt(
    *,
    idempotency_key: str | None,
    attempt: dict,
    actor: str,
    force: bool,
    override_reason: str,
    authorized_by: str = "",
):
    """Freeze the command and acquire a recoverable execution lease."""
    if not idempotency_key:
        return None, None, None

    from uuid import uuid4

    from django.db import IntegrityError, transaction
    from django.utils.dateparse import parse_datetime
    from shopman.orderman.models import IdempotencyKey

    key = str(idempotency_key).strip()
    requested_reason = _override_identity(override_reason, authorized_by)
    for _attempt in range(2):
        with transaction.atomic():
            receipt = (
                IdempotencyKey.objects.select_for_update().filter(scope=QUICK_FINISH_RECEIPT_SCOPE, key=key).first()
            )
            if receipt is None:
                try:
                    receipt = IdempotencyKey.objects.create(
                        scope=QUICK_FINISH_RECEIPT_SCOPE,
                        key=key,
                        status="in_progress",
                        response_body={
                            "attempt": attempt,
                            "actor": str(actor or ""),
                            "force": bool(force),
                            "override_reason": requested_reason if force else "",
                            "phase": "accepted",
                        },
                    )
                except IntegrityError:
                    # silêncio-deliberado: corrida pelo recibo do término rápido; a volta seguinte relê
                    continue
            body = dict(receipt.response_body or {})
            if body.get("attempt") != attempt or body.get("actor") != str(actor or ""):
                raise ProductionConflict(
                    "Esta chave já pertence a outra tentativa de conclusão rápida.",
                    data={
                        "work_order": body.get("work_order_ref", ""),
                        "cause": "idempotency_conflict",
                    },
                )

            stored_force = bool(body.get("force"))
            if receipt.status == "done":
                if stored_force != bool(force) or (force and body.get("override_reason", "") != requested_reason):
                    raise ProductionConflict(
                        "A confirmação não corresponde à tentativa concluída.",
                        data={
                            "work_order": body.get("work_order_ref", ""),
                            "cause": "idempotency_conflict",
                        },
                    )
                return (
                    receipt.pk,
                    (
                        str(body["output_sku"]),
                        str(body["work_order_ref"]),
                        Decimal(str(body["quantity"])),
                    ),
                    None,
                )

            if body.get("phase") == "executing":
                replay = _reconcile_quick_finish_receipt(receipt, body)
                if replay is not None:
                    return receipt.pk, replay, None
                started_at = parse_datetime(str(body.get("execution_started_at") or ""))
                lease_expired = started_at is None or (timezone.now() - started_at) >= timedelta(
                    seconds=QUICK_FINISH_EXECUTION_LEASE_SECONDS
                )
                if not lease_expired:
                    raise ProductionConflict(
                        "A conclusão rápida já está em execução em outra tela.",
                        code="quick_finish_incomplete",
                        data={
                            "work_order": body.get("work_order_ref", ""),
                            "cause": "attempt_in_progress",
                            "recovery_action": "retry",
                            "recovery_label": "Aguardar e reconciliar",
                        },
                    )
            if force and not stored_force:
                if body.get("recovery") != "material_shortage":
                    raise ProductionConflict(
                        "A confirmação forçada não corresponde a uma falta de insumo pendente.",
                        data={
                            "work_order": body.get("work_order_ref", ""),
                            "cause": "idempotency_conflict",
                        },
                    )
                body.update(force=True, override_reason=requested_reason)
                receipt.response_body = body
                receipt.save(update_fields=["response_body"])
            elif stored_force != bool(force) or (force and body.get("override_reason", "") != requested_reason):
                raise ProductionConflict(
                    "A confirmação não corresponde à tentativa original.",
                    data={
                        "work_order": body.get("work_order_ref", ""),
                        "cause": "idempotency_conflict",
                    },
                )
            execution_token = uuid4().hex
            body.update(
                phase="executing",
                execution_force=bool(force),
                execution_started_at=timezone.now().isoformat(),
                execution_token=execution_token,
            )
            receipt.response_body = body
            receipt.save(update_fields=["response_body"])
            return receipt.pk, None, execution_token
    raise ProductionConflict(
        "Não foi possível recuperar a tentativa de conclusão rápida.",
        data={"cause": "idempotency_conflict"},
    )


def _reconcile_quick_finish_receipt(receipt, body: dict):
    """Complete a stranded receipt when its finish event already committed."""
    from shopman.craftsman.models import WorkOrder, WorkOrderEvent

    attempt = dict(body.get("attempt") or {})
    work_order = None
    work_order_ref = str(body.get("work_order_ref") or "")
    if work_order_ref:
        work_order = WorkOrder.objects.select_related("recipe").filter(ref=work_order_ref).first()
    if work_order is None and attempt:
        work_order = production_core.replay_quick_plan(
            recipe_id=attempt.get("recipe_id"),
            quantity=attempt.get("quantity"),
            position_id=attempt.get("position_id"),
            actor=str(body.get("actor") or ""),
            idempotency_key=f"production.quick-plan:{receipt.key}",
        )
    if work_order is None:
        return None

    body["work_order_ref"] = work_order.ref
    finish_key = _finish_idempotency_key(
        work_order,
        quantity=attempt.get("quantity"),
        quality="",
        partition=attempt.get("partition"),
        force=bool(body.get("execution_force")),
        override_reason=str(body.get("override_reason") or ""),
        yield_deviation_confirmed=False,
        yield_deviation_reason="",
        client_key=receipt.key,
    )
    event = WorkOrderEvent.objects.filter(
        work_order=work_order,
        kind=WorkOrderEvent.Kind.FINISHED,
        idempotency_key=finish_key,
    ).first()
    if event is None:
        receipt.response_body = body
        receipt.save(update_fields=["response_body"])
        return None
    if event.actor != str(body.get("actor") or ""):
        raise ProductionConflict(
            "A tentativa concluída pertence a outro operador.",
            data={"work_order": work_order.ref, "cause": "idempotency_conflict"},
        )

    total = Decimal(str(event.payload["finished_qty"]))
    receipt.status = "done"
    receipt.response_code = 200
    receipt.response_body = {
        **body,
        "phase": "finished",
        "effective_force": bool(body.get("execution_force")),
        "output_sku": work_order.output_sku,
        "work_order_ref": work_order.ref,
        "quantity": _qty(total),
    }
    receipt.save(update_fields=["status", "response_code", "response_body"])
    return work_order.output_sku, work_order.ref, total


def _update_quick_finish_receipt(receipt_pk, *, execution_token=None, **facts) -> bool:
    if receipt_pk is None:
        return True
    from django.db import transaction
    from shopman.orderman.models import IdempotencyKey

    with transaction.atomic():
        receipt = IdempotencyKey.objects.select_for_update().get(pk=receipt_pk)
        body = dict(receipt.response_body or {})
        if receipt.status == "done" or body.get("phase") == "finished":
            return False
        if execution_token is not None and body.get("execution_token") != execution_token:
            return False
        receipt.response_body = {**body, **facts}
        receipt.save(update_fields=["response_body"])
        return True


def _complete_quick_finish_receipt(
    receipt_pk,
    *,
    output_sku: str,
    work_order_ref: str,
    quantity: Decimal,
    force: bool,
    execution_token=None,
) -> None:
    if receipt_pk is None:
        return
    from django.db import transaction
    from shopman.orderman.models import IdempotencyKey

    with transaction.atomic():
        receipt = IdempotencyKey.objects.select_for_update().get(pk=receipt_pk)
        body = dict(receipt.response_body or {})
        if receipt.status == "done" and body.get("phase") == "finished":
            if (
                body.get("output_sku") == output_sku
                and body.get("work_order_ref") == work_order_ref
                and Decimal(str(body.get("quantity"))) == Decimal(str(quantity))
                and bool(body.get("effective_force")) == bool(force)
            ):
                return
            raise ProductionConflict(
                "O recibo concluído não corresponde ao resultado desta execução.",
                data={"work_order": work_order_ref, "cause": "idempotency_conflict"},
            )
        if (
            body.get("phase") != "executing"
            or bool(body.get("execution_force")) != bool(force)
            or (execution_token is not None and body.get("execution_token") != execution_token)
        ):
            raise ProductionConflict(
                "A execução da conclusão rápida perdeu sua posse idempotente.",
                code="quick_finish_incomplete",
                data={
                    "work_order": body.get("work_order_ref", work_order_ref),
                    "cause": "execution_lease_lost",
                    "recovery_action": "retry",
                    "recovery_label": "Atualizar e reconciliar",
                },
            )
        receipt.status = "done"
        receipt.response_code = 200
        receipt.response_body = {
            **body,
            "phase": "finished",
            "effective_force": bool(force),
            "output_sku": output_sku,
            "work_order_ref": work_order_ref,
            "quantity": _qty(quantity),
        }
        receipt.save(update_fields=["status", "response_code", "response_body"])


def apply_quick_finish(
    *,
    recipe_id,
    quantity,
    position_id,
    actor: str,
    partition=None,
    force: bool = False,
    override_reason: str = "",
    idempotency_key: str | None = None,
    projected_action_proof: str = "",
    approved_shortage: dict | None = None,
    approved_material_shortage: dict | None = None,
    approved_short_lot: dict | None = None,
    authorized_by: str = "",
):
    """Plan and immediately finish a work order from the operator surface.

    O fechamento passa pelo MESMO caminho do finish normal, COM ou SEM
    ``partition``: guardrail de insumo (``check_finish_materials``), veto
    resolvido na borda, N lotes com percentual congelado, alerta quando a
    rastreabilidade falha.

    Sem partição isto ia direto ao ``quick_finish`` do core, pulando o
    ``apply_finish`` — e a fornada avulsa era o único fechamento da casa que
    fechava sem farinha no estoque, calado. A mesma ação era barrada no
    quiosque de QC (que manda partição) e livre no grid do gestor.

    ## Por que o replay mora AQUI, e não no core

    Esta é a única operação COMPOSTA da produção: ela **cria** a WO e a fecha na
    mesma requisição. Isso derrota a trava do core sem que o core tenha culpa:

    * ``CraftExecution.finish`` tem a trava certa — ``idempotency_key`` com
      ``unique`` no banco, ``select_for_update``, devolve a WO existente no
      replay, e ainda levanta ``IDEMPOTENCY_CONFLICT`` se a mesma chave aparecer
      em OUTRA work order. O core se defende de quem reusa chave entre fornadas.
    * Só que ``_finish_idempotency_key`` inclui o ``work_order.pk``, e aqui o pk
      é **novo a cada tentativa** — chave nova, trava do core nunca alcançada.
      Para o ``apply_finish`` normal aquele pk está certo (escopa a chave àquela
      fornada); é este caminho que não podia depender dele.
    * E ``CraftPlanning.plan`` **não deve** consolidar: duas fornadas avulsas da
      mesma receita no mesmo dia são duas assadeiras de verdade. Onde consolidar
      É o certo — a célula da matriz — quem procura antes de criar é o
      orquestrador (``shop/services/production.set_planned_quantity``), não o
      core. Mesma primitiva, uso diferente, e os dois corretos.

    Então a trava é de REQUISIÇÃO: sem ela, a resposta que se perde depois de
    gravar faria o retry fechar um segundo lote. E as duas pernas gravam juntas
    ou não gravam (#5947): quem recebe a recusa e desiste não deixa lote
    planejado, que barrava o fechamento do dia.

    Sem ``idempotency_key`` o comportamento é o de antes — a superfície que
    não manda chave não ganha trava, e isso é explícito em vez de silencioso.
    """
    from django.db import transaction
    from shopman.craftsman.models import Recipe, WorkOrder

    _require_creation_attempt(actor=actor, idempotency_key=idempotency_key)
    quantity = _positive_quantity(quantity)
    if force and not str(override_reason or "").strip():
        raise ProductionError("Justificativa obrigatória para confirmar a falta.")
    quick_key = f"production.quick-plan:{str(idempotency_key).strip()}" if idempotency_key else None
    attempt = _quick_finish_attempt(
        recipe_id=recipe_id,
        quantity=quantity,
        position_id=position_id,
        partition=partition,
    )
    recipe = None
    if not _quick_finish_receipt_exists(idempotency_key):
        recipe = _preflight_quick_finish(
            recipe_id=recipe_id,
            quantity=quantity,
            partition=partition,
            force=force,
            override_reason=override_reason,
        )
        if approved_material_shortage is None:
            _ask_before_planning(recipe, quantity)
    _claim_projected_action_attempt(
        projected_action_proof=projected_action_proof,
        idempotency_key=str(idempotency_key or ""),
        attempt=attempt,
    )
    receipt_pk, receipt_replay, execution_token = _claim_quick_finish_receipt(
        idempotency_key=idempotency_key,
        attempt=attempt,
        actor=actor,
        force=force,
        override_reason=override_reason,
        authorized_by=authorized_by,
    )
    if receipt_replay is not None:
        return receipt_replay
    work_order = None
    try:
        # As duas pernas numa transação só: a recusa do fechamento desfaz o lote junto,
        # e nada fica planejado para trás. O recibo da tentativa mora fora dela.
        with transaction.atomic():
            work_order = production_core.replay_quick_plan(
                recipe_id=recipe_id,
                quantity=quantity,
                position_id=position_id,
                actor=actor,
                idempotency_key=quick_key,
            )
            if work_order is None:
                # An existing accepted receipt may be recovering from a crash before
                # the plan phase. Validate it before producing the first WorkOrder.
                recipe = recipe or _preflight_quick_finish(
                    recipe_id=recipe_id,
                    quantity=quantity,
                    partition=partition,
                    force=force,
                    override_reason=override_reason,
                )
                work_order = production_core.quick_plan(
                    recipe_id=recipe_id,
                    quantity=quantity,
                    position_id=position_id,
                    actor=actor,
                    idempotency_key=quick_key,
                )
            _update_quick_finish_receipt(
                receipt_pk,
                execution_token=execution_token,
                phase="executing",
                work_order_ref=work_order.ref,
            )
            wo_ref, total = apply_finish(
                work_order_id=work_order.pk,
                quantity=quantity,
                actor=actor,
                force=force,
                partition=partition,
                expected_rev=work_order.rev,
                idempotency_key=idempotency_key,
                override_reason=override_reason,
                override_action="quick_finish",
                allow_implicit_start=True,
                approved_shortage=_approval_for(approved_shortage, work_order),
                approved_short_lot=_approval_for(approved_short_lot, work_order),
                approved_material_shortage=_approval_for(approved_material_shortage, work_order),
                authorized_by=authorized_by,
            )
        _complete_quick_finish_receipt(
            receipt_pk,
            output_sku=work_order.output_sku,
            work_order_ref=wo_ref,
            quantity=total,
            force=force,
            execution_token=execution_token,
        )
        return work_order.output_sku, wo_ref, total
    except Recipe.DoesNotExist:
        raise ProductionNotFound(
            "Receita de produção não encontrada.",
            resource="recipe",
            identifier=str(recipe_id),
        ) from None
    except Exception as exc:
        logger.debug("production_quick_finish_failed", exc_info=True)
        translated = _operator_error(exc)
        cause = None if translated is exc else exc
        if work_order is not None and WorkOrder.objects.filter(
            pk=work_order.pk, status=WorkOrder.Status.FINISHED
        ).exists():
            # O lote fechou e só o recibo se perdeu: a repetição o recupera.
            raise translated from cause
        shortage = {ProductionStockShortError: "material_shortage", ProductionOrderShortError: "order_shortage"}
        _update_quick_finish_receipt(
            receipt_pk,
            execution_token=execution_token,
            phase="accepted",
            execution_force=None,
            recovery=shortage.get(type(translated), "retry"),
        )
        if work_order is None or isinstance(translated, (ProductionConflict, ProductionNotFound)):
            raise translated from cause
        if type(translated) in shortage:
            raise _refusal_without_lot(translated, output_sku=work_order.output_sku) from None
        logger.error("production.quick_finish_undone recipe=%s", recipe_id, exc_info=True)
        raise ProductionConflict(
            # O motivo fica; o número do lote sai, porque ele foi desfeito.
            str(translated).replace(f" {work_order.ref}", "")
            if isinstance(translated, ProductionError)
            else "Não deu para finalizar o lote avulso, e nada foi gravado. Tente de novo.",
            code="quick_finish_incomplete",
            data={
                "cause": type(translated).__name__,
                "recovery_action": "retry",
                "recovery_label": "Tentar de novo",
            },
        ) from exc


def _approval_for(approved: dict | None, work_order) -> dict | None:
    """A pergunta veio sem lote, e a resposta vale para o que nasceu agora."""
    return {**approved, "work_order_ref": work_order.ref} if approved else None


def _refusal_without_lot(exc: ProductionError, *, output_sku: str) -> ProductionError:
    """A recusa do lote avulso não cita lote: ele foi desfeito, e o número volta para outro."""
    if isinstance(exc, ProductionStockShortError):
        return ProductionStockShortError(
            work_order_ref="",
            missing=exc.missing,
            stage=exc.stage,
            already_out=exc.already_out,
            output_sku=output_sku,
        )
    return ProductionOrderShortError(
        work_order_ref="",
        required=exc.required,
        requested=exc.requested,
        order_refs=exc.order_refs,
        allow_override=exc.allow_override,
        confirmable=exc.confirmable,
        orders=exc.orders,
        order_lines=exc.order_lines,
        message=f"Há {_qty(exc.required)} un. encomendadas, e este lote traz {_qty(exc.requested)}.",
    )


def apply_planned(
    *,
    recipe_id,
    quantity,
    target_date_value,
    position_ref: str = "",
    operator_ref: str = "",
    reason: str = "",
    actor: str,
    force: bool = False,
    source_ref: str = "production_matrix",
    expected_rev: int | None = None,
    idempotency_key: str | None = None,
    work_order_id=None,
    planning_meta: dict | None = None,
    create_new: bool = False,
    approved_shortage: dict | None = None,
    projected_action_proof: str = "",
):
    """Create or adjust one serialized production-matrix cell.

    ``expected_rev`` reaches adjustments; a creation has no previous revision.
    The recipe lock keeps the coverage read and the cell write in one transaction.
    """
    from django.db import transaction
    from shopman.craftsman.models import ProductionMode, Recipe, WorkOrder

    _require_creation_attempt(actor=actor, idempotency_key=idempotency_key)
    quantity = _positive_quantity(quantity, allow_zero=True)
    attempt_key = f"production.plan:{str(idempotency_key).strip()}" if idempotency_key else None
    # Zerar um lote que existe vira cancelamento, gravado com chave própria: o
    # evento de cancelamento não carrega a tentativa do plano, e a releitura do
    # plano (``replay_planned_quantity``) o tomaria por outra tentativa.
    void_key = f"production.plan_void:{str(idempotency_key).strip()}" if idempotency_key else None
    attempt_payload = {"force": bool(force)}
    try:
        _claim_projected_action_attempt(
            projected_action_proof=projected_action_proof,
            idempotency_key=str(idempotency_key or ""),
            attempt={
                "recipe_id": str(recipe_id),
                "quantity": _qty(Decimal(str(quantity))),
                "target_date": str(target_date_value),
                "position_ref": str(position_ref or ""),
                "operator_ref": str(operator_ref or ""),
                "source_ref": str(source_ref or ""),
                "work_order_id": str(work_order_id or ""),
                "expected_rev": expected_rev,
                "planning_meta": planning_meta or {},
                "create_new": bool(create_new),
            },
        )
        # O porquê do plano (WP-F17, P1-05): todo plano grava a sugestão vigente e a
        # conta dela, normalizados aqui, e o core os leva ao evento do lote.
        planning_meta = _planning_meta_with_basis(
            planning_meta,
            attempt_key=attempt_key,
            recipe_id=recipe_id,
            quantity=quantity,
            target_date_value=target_date_value,
            source_ref=source_ref,
        )
        replay = production_core.replay_planned_quantity(
            recipe_id=recipe_id,
            quantity=quantity,
            target_date_value=target_date_value,
            position_ref=position_ref,
            operator_ref=operator_ref,
            reason=reason,
            actor=actor,
            source_ref=source_ref,
            idempotency_key=attempt_key,
            attempt_payload=attempt_payload,
            planning_meta=planning_meta,
            work_order_id=work_order_id,
            create_new=create_new,
        )
        if replay:
            return replay
        with transaction.atomic():
            # This lock contains the order-coverage read and the cell write in
            # one transaction.  The core acquires the same lock defensively for
            # non-backstage callers.
            Recipe.objects.select_for_update().get(pk=recipe_id, is_active=True, production_mode=ProductionMode.BATCH)
            resolved_position_ref = _locked_planning_position_ref(position_ref)
            replay = production_core.replay_planned_quantity(
                recipe_id=recipe_id,
                quantity=quantity,
                target_date_value=target_date_value,
                position_ref=position_ref,
                operator_ref=operator_ref,
                reason=reason,
                actor=actor,
                source_ref=source_ref,
                idempotency_key=attempt_key,
                attempt_payload=attempt_payload,
                planning_meta=planning_meta,
                work_order_id=work_order_id,
                create_new=create_new,
            )
            if replay:
                return replay
            cleared_lot = _zeroed_planned_work_order(
                recipe_id=recipe_id,
                quantity=quantity,
                target_date_value=target_date_value,
                position_ref=resolved_position_ref,
                work_order_id=work_order_id,
                create_new=create_new,
                void_key=void_key,
            )
            if cleared_lot is not None and cleared_lot.status == WorkOrder.Status.VOID:
                # Releitura do mesmo zero: o cancelamento idempotente do core
                # confere quem e por quê, e a resposta é a da primeira vez.
                _void_locked_work_order(
                    cleared_lot,
                    actor=actor,
                    reason=_zeroing_reason(reason),
                    expected_rev=expected_rev,
                    idempotency_key=void_key,
                )
                return cleared_lot.output_sku, "", Decimal("0"), "cleared"
            if cleared_lot is None:
                _refuse_growth_past_produced_preparo(
                    recipe_id=recipe_id,
                    quantity=quantity,
                    target_date_value=target_date_value,
                    position_ref=resolved_position_ref,
                    work_order_id=work_order_id,
                    create_new=create_new,
                )
            shortage = _check_linked_order_coverage(
                recipe_id=recipe_id,
                quantity=quantity,
                target_date_value=target_date_value,
                position_ref=resolved_position_ref,
                operator_ref=operator_ref,
                work_order_id=work_order_id,
                create_new=create_new,
            )
            # As duas travas de redução numa só (P1-13): a dos pedidos ligados ao lote
            # oferecia "Salvar com justificativa", e logo depois a do Core recusava de
            # qualquer jeito com "[COMMITTED_HOLDS] …". Onde o Core recusa, a recusa
            # vem antes, com a frase da casa e sem oferta que não leva a lugar nenhum.
            core_refusal = _committed_holds_refusal(
                recipe_id=recipe_id,
                quantity=quantity,
                target_date_value=target_date_value,
                position_ref=resolved_position_ref,
                work_order_id=work_order_id,
                create_new=create_new,
                linked=shortage,
            )
            if core_refusal is not None:
                raise core_refusal
            if force:
                _require_approved_shortage_snapshot(
                    approved_shortage,
                    shortage,
                )
            if shortage and not force:
                raise shortage
            if cleared_lot is not None:
                # Zerar um lote que existe é cancelar o lote: mesmas guardas,
                # mesma autoridade (a view pede ``can_void``) e o motivo de quem
                # zerou, nunca o texto que o core escreveria.
                cleaned_reason = _zeroing_reason(reason)
                _require_irreversible_attempt(
                    actor=actor,
                    expected_rev=expected_rev,
                    idempotency_key=idempotency_key,
                )
                _void_locked_work_order(
                    cleared_lot,
                    actor=actor,
                    reason=cleaned_reason,
                    expected_rev=expected_rev,
                    idempotency_key=void_key,
                )
                result = (cleared_lot.output_sku, "", Decimal("0"), "cleared")
            else:
                result = production_core.set_planned_quantity(
                    recipe_id=recipe_id,
                    quantity=quantity,
                    target_date_value=target_date_value,
                    position_ref=position_ref,
                    operator_ref=operator_ref,
                    reason=reason,
                    actor=actor,
                    source_ref=source_ref,
                    expected_rev=expected_rev,
                    idempotency_key=attempt_key,
                    attempt_payload=attempt_payload,
                    planning_meta=planning_meta,
                    work_order_id=work_order_id,
                    resolved_position_ref=resolved_position_ref,
                    create_new=create_new,
                )
            if shortage:
                _record_shortage_override(
                    work_order_ref=result[1] or shortage.work_order_ref,
                    action="plan",
                    reason=reason,
                    actor=actor,
                    client_key=idempotency_key,
                    impact={
                        "kind": "order_shortage",
                        "required": _qty(shortage.required),
                        "requested": _qty(shortage.requested),
                        "order_refs": list(shortage.order_refs),
                    },
                )
            return result
    except Exception as exc:
        translated = _operator_error(exc)
        _release_refused_planning_attempt(translated, projected_action_proof, idempotency_key)
        raise translated from (None if translated is exc else exc)


def _planning_meta_with_basis(
    planning_meta: dict | None,
    *,
    attempt_key: str | None,
    recipe_id,
    quantity,
    target_date_value,
    source_ref: str,
) -> dict | None:
    """O ``planning_meta`` desta tentativa com o porquê do plano em ``formula_basis``.

    Repetição da mesma tentativa (mesma chave) relê o porquê que ela gravou: a
    sugestão pode ter mudado entre as duas, e o core compara a tentativa inteira.
    Zerar não planeja nada, e o porquê de quem chama (se houver) prevalece.
    """
    if planning_meta and "formula_basis" in planning_meta:
        return planning_meta
    if Decimal(str(quantity)) == 0:
        return planning_meta
    basis = _frozen_formula_basis(attempt_key)
    if basis is None:
        basis = plan_basis(
            recipe_id=recipe_id,
            quantity=quantity,
            target_date_value=target_date_value,
            source_ref=source_ref,
        )
    if not basis:
        return planning_meta
    return {**(planning_meta or {}), "formula_basis": basis}


def _frozen_formula_basis(attempt_key: str | None) -> dict | None:
    """O porquê que a tentativa com esta chave já gravou; ``None`` se ela é nova."""
    if not attempt_key:
        return None
    from shopman.craftsman.models import WorkOrderEvent
    from shopman.orderman.models import IdempotencyKey

    receipt = (
        IdempotencyKey.objects.filter(scope=production_core.PLANNING_RECEIPT_SCOPE, key=attempt_key)
        .values_list("response_body", flat=True)
        .first()
    )
    if receipt is None:
        event = WorkOrderEvent.objects.filter(idempotency_key=attempt_key).values_list("payload", flat=True).first()
        receipt = event
    if not isinstance(receipt, dict):
        return None
    attempt = receipt.get("attempt")
    if not isinstance(attempt, dict):
        return None
    meta = attempt.get("planning_meta")
    if not isinstance(meta, dict):
        return None
    return meta.get("formula_basis") or {}


def plan_basis(*, recipe_id, quantity, target_date_value, source_ref: str) -> dict:
    """O porquê de um plano, em texto JSON: a sugestão vigente, a conta dela e o planejado.

    ``suggested_quantity`` vazio quando a data não tem sugestão para o produto. A
    conta é a mesma do "Por quê" da tela: média projetada (arredondada) +
    encomendas + margem = sugestão. Nada de ``Decimal`` ou ``date`` cru: o
    ``JSONField`` do lote não tem encoder (P1-05).
    """
    from shopman.craftsman.models import Recipe

    recipe = Recipe.objects.filter(pk=recipe_id).only("pk", "ref", "output_sku").first()
    if recipe is None:
        return {}
    planned = Decimal(str(quantity))
    target_date = production_core._target_date_or_today(target_date_value)
    basis = {
        "date": target_date.isoformat(),
        "output_sku": recipe.output_sku,
        "recipe_ref": recipe.ref,
        "planned_quantity": _qty(planned),
        "source": "suggested" if source_ref == "formula:suggestion" else "manual",
        "suggested_quantity": "",
    }
    try:
        line = next(
            (
                item
                for item in production_core.suggest_for(target_date, output_skus=[recipe.output_sku])
                if item.recipe.pk == recipe.pk
            ),
            None,
        )
    except Exception:
        logger.warning("production.plan_basis_unavailable recipe=%s", recipe.ref, exc_info=True)
        line = None
    if line is None:
        return basis
    raw = line.basis or {}
    suggested = Decimal(str(line.quantity))
    projected = Decimal(str(raw.get("avg_demand") or 0)).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    committed = Decimal(str(raw.get("committed") or 0))
    basis.update(
        {
            "suggested_quantity": _qty(suggested),
            "projected": _qty(projected),
            "committed": _qty(committed),
            "margin": _qty(suggested - projected - committed),
            "confidence": str(raw.get("confidence") or ""),
            "sample_size": int(raw.get("sample_size") or 0),
            "as_suggested": planned == suggested,
        }
    )
    return basis


def _release_refused_planning_attempt(translated: Exception, projected_action_proof: str, idempotency_key) -> None:
    """A recusa por encomenda, insumo ou massa não grava nada (a transação da célula volta
    inteira), mas a posse da ação projetada é gravada à parte. Presa, ela recusava o
    "Revisar quantidade" com "Esta ação projetada já foi consumida por outra
    tentativa" (WP-F14, P1-13). Solta, a mesma ação serve à tentativa revisada; o
    "forçar" da mesma chave a toma de novo.
    """
    if isinstance(translated, (ProductionOrderShortError, ProductionStockShortError, ProductionPreparoCeilingError)):
        _release_projected_action_attempt(
            projected_action_proof=projected_action_proof,
            idempotency_key=str(idempotency_key or ""),
        )


def _zeroing_reason(reason) -> str:
    """O motivo de quem tirou o lote do plano; sem ele, não sai."""
    cleaned = str(reason or "").strip()
    if not cleaned:
        raise ProductionError("Diga o motivo de tirar o lote do plano.")
    return cleaned


def _zeroed_planned_work_order(
    *,
    recipe_id,
    quantity,
    target_date_value,
    position_ref: str,
    work_order_id=None,
    create_new: bool = False,
    void_key: str | None = None,
):
    """O lote planejado que esta célula zerada tira do plano, travado; ``None`` se não há.

    Resolve o alvo como o core resolve (o ``work_order_id`` pedido, ou o único lote
    planejado da célula). Quando não resolve (célula vazia, alvo velho, dois lotes
    sem dizer qual), devolve ``None`` e o core responde como sempre respondeu.
    A releitura de um cancelamento já aceito devolve o mesmo lote, para que o
    cancelamento idempotente do core responda a tentativa repetida.
    """
    from shopman.craftsman.exceptions import CraftError
    from shopman.craftsman.models import WorkOrder, WorkOrderEvent

    try:
        target_date = date.fromisoformat(str(target_date_value))
    except ValueError:
        target_date = None
    accepted = None
    if void_key:
        accepted = (
            WorkOrderEvent.objects.filter(idempotency_key=void_key)
            .select_related("work_order")
            .first()
        )
    if accepted is not None:
        # A chave já tirou um lote do plano. Só a MESMA tentativa (zero, mesma
        # célula, mesmo alvo) relê esse cancelamento; qualquer outra é conflito,
        # como a releitura do plano responde.
        voided = accepted.work_order
        same_attempt = (
            not create_new
            and Decimal(str(quantity)) == 0
            and accepted.kind == WorkOrderEvent.Kind.VOIDED
            and str(voided.recipe_id) == str(recipe_id)
            and voided.target_date == target_date
            and voided.position_ref == position_ref
            and str(work_order_id or voided.pk) == str(voided.pk)
        )
        if not same_attempt:
            raise CraftError(
                "IDEMPOTENCY_CONFLICT",
                idempotency_key=void_key,
                work_order=voided.ref,
                existing_work_order=voided.ref,
            )
        return WorkOrder.objects.select_for_update().get(pk=voided.pk)
    if create_new or Decimal(str(quantity)) != 0 or target_date is None:
        return None
    planned = list(
        WorkOrder.objects.select_for_update()
        .filter(
            recipe_id=recipe_id,
            target_date=target_date,
            position_ref=position_ref,
            status=WorkOrder.Status.PLANNED,
        )
        .order_by("pk")
    )
    if work_order_id not in (None, ""):
        return next((wo for wo in planned if str(wo.pk) == str(work_order_id)), None)
    return planned[0] if len(planned) == 1 else None


def _locked_planning_position_ref(position_ref: str) -> str:
    """Resolve the default once while preventing a concurrent default swap."""
    requested = str(position_ref or "").strip()
    if requested:
        return requested

    from shopman.stockman.models import Position

    positions = list(Position.objects.select_for_update().order_by("pk"))
    default = next((position for position in positions if position.is_default), None)
    return default.ref if default is not None else ""


def _per_unit_needs(*, recipe, work_order=None) -> dict[str, Decimal]:
    """O que uma unidade do lote tira de cada insumo, na bruta, um nível só (o teto é da massa)."""
    snapshot = ((work_order.meta or {}) if work_order is not None else {}).get("_recipe_snapshot")
    if snapshot:
        batch_size = Decimal(str(snapshot["batch_size"]))
        items = [(item["input_sku"], item.get("gross_quantity") or item["quantity"]) for item in snapshot.get("items") or []]
    else:
        batch_size = recipe.batch_size
        items = [(item.input_sku, item.gross_quantity or item.quantity) for item in recipe.items.all() if not item.is_optional]
    needs: dict[str, Decimal] = {}
    if not batch_size:
        return needs
    for sku, amount in items:
        needs[sku] = needs.get(sku, Decimal("0")) + Decimal(str(amount)) / Decimal(str(batch_size))
    return needs


def _lot_size_now(work_order, events) -> Decimal:
    """O tamanho do lote hoje: o que entrou em produção, ou o planejado. Cancelado é zero."""
    from shopman.craftsman.models import WorkOrder

    if work_order.status == WorkOrder.Status.VOID:
        return Decimal("0")
    started = [event for event in events if event.kind == "started"]
    if started:
        return Decimal(str(started[-1].payload.get("quantity") or work_order.quantity))
    return Decimal(str(work_order.quantity))


def _lot_size_at(work_order, events, upto_pk: int) -> Decimal:
    """O tamanho do lote logo depois do evento ``upto_pk``, pelos eventos do Core.

    Criado depois, ou cancelado antes, vale zero; sem o evento de criação, o lote
    existia desde o começo, com o tamanho de antes do primeiro ajuste.
    """
    exists = not any(event.kind == "planned" for event in events)
    first_adjust = next((event for event in events if event.kind == "adjusted"), None)
    size = Decimal(str(first_adjust.payload.get("from") if first_adjust else work_order.quantity))
    for event in events:
        if event.pk > upto_pk:
            break
        if event.kind == "planned":
            exists, size = True, Decimal(str(event.payload.get("quantity") or "0"))
        elif event.kind == "adjusted":
            size = Decimal(str(event.payload.get("to") or "0"))
        elif event.kind == "started":
            size = Decimal(str(event.payload.get("quantity") or size))
        elif event.kind == "voided":
            exists = False
    return size if exists else Decimal("0")


def _refuse_growth_past_produced_preparo(
    *,
    recipe_id,
    quantity,
    target_date_value,
    position_ref: str,
    work_order_id=None,
    create_new: bool = False,
) -> None:
    """Depois que a produção da data começou, o plano só cresce até a massa produzida.

    Regra do dono (28/11/2026, #3681): "depois que planejado já foi confirmado
    para produção: 1) se o total estiver dentro da capacidade total de massa
    produzida, podemos remanejar; 2) se não estiver, não dá mais pra aumentar,
    então precisamos declinar."

    Massa é o insumo com ficha própria em lote (massa, creme, recheio). O plano é
    livre até o primeiro lote da data que a usa ser aberto (o ``start``); a massa
    produzida é a que o plano pedia naquele instante (a Preparação pesa por ele, e
    a margem cobre a perda). Diminuir ou cancelar devolve massa aos outros itens;
    só o crescimento se mede. Fora da massa, a encomenda fica com o Gestor (D-042).
    """
    from shopman.craftsman.models import ProductionMode, Recipe, WorkOrder, WorkOrderEvent

    requested = Decimal(str(quantity))
    if requested <= 0:
        return
    target_date = production_core._target_date_or_today(target_date_value)
    recipe = Recipe.objects.prefetch_related("items").get(pk=recipe_id)
    own_per_unit = _per_unit_needs(recipe=recipe)
    batch_recipes = Recipe.objects.filter(is_active=True, production_mode=ProductionMode.BATCH)
    preparos = sorted(
        sku
        for sku in batch_recipes.filter(output_sku__in=list(own_per_unit)).exclude(pk=recipe.pk).values_list("output_sku", flat=True)
        if own_per_unit.get(sku, Decimal("0")) > 0
    )
    if not preparos:
        return
    # Quem cresce sobre a mesma massa espera a vez: o lock da ficha da massa
    # serializa as células de produtos diferentes (o da receita só serializa a
    # própria). A ordem é sempre quem usa, depois o preparo, pela ficha.
    list(batch_recipes.select_for_update().filter(output_sku__in=preparos).order_by("pk").values_list("pk", flat=True))

    lots = list(
        WorkOrder.objects.filter(target_date=target_date)
        .select_related("recipe")
        .prefetch_related("recipe__items")
        .order_by("pk")
    )
    per_unit = {lot.pk: _per_unit_needs(recipe=lot.recipe, work_order=lot) for lot in lots}
    events: dict[int, list] = {lot.pk: [] for lot in lots}
    for event in WorkOrderEvent.objects.filter(
        work_order_id__in=list(events), kind__in=("planned", "adjusted", "started", "voided")
    ).order_by("pk"):
        events[event.work_order_id].append(event)

    target = None
    if not create_new:
        planned = [
            lot
            for lot in lots
            if lot.recipe_id == recipe.pk
            and lot.position_ref == position_ref
            and lot.status == WorkOrder.Status.PLANNED
        ]
        if work_order_id not in (None, ""):
            target = next((lot for lot in planned if str(lot.pk) == str(work_order_id)), None)
            if target is None:
                return  # revisão velha: o Core recusa com a frase dele
        elif len(planned) == 1:
            target = planned[0]
        elif planned:
            return  # mais de um lote planejado: o Core pede qual

    for sku in preparos:
        using = [lot for lot in lots if per_unit[lot.pk].get(sku, Decimal("0")) > 0]
        confirmations = [event.pk for lot in using for event in events[lot.pk] if event.kind == "started"]
        if not confirmations:
            continue
        confirmed_at = min(confirmations)
        produced = sum(
            (per_unit[lot.pk][sku] * _lot_size_at(lot, events[lot.pk], confirmed_at) for lot in using),
            Decimal("0"),
        )
        live = sum(
            (per_unit[lot.pk][sku] * _lot_size_now(lot, events[lot.pk]) for lot in using),
            Decimal("0"),
        )
        unit_need = per_unit[target.pk].get(sku, Decimal("0")) if target is not None else own_per_unit[sku]
        target_need = unit_need * _lot_size_now(target, events[target.pk]) if target is not None else Decimal("0")
        proposed = live - target_need + unit_need * requested
        if proposed <= live or proposed <= produced or unit_need <= 0:
            continue
        most = max(Decimal("0"), ((produced - (live - target_need)) / unit_need).to_integral_value(rounding=ROUND_FLOOR))
        current = Decimal(str(target.quantity)) if target is not None else Decimal("0")
        preparo, product = _input_names([sku, recipe.output_sku])
        day = target_date.strftime("%d/%m")
        fact = (
            f"A produção de {day} já começou e {preparo} só dá para planejar até {_qty(most)} neste lote."
            if most > current
            else f"A produção de {day} já começou e {preparo} não dá para mais {product}."
        )
        # Remanejar só é saída quando há outro item planejado da mesma massa para
        # diminuir; sem ele, a encomenda acima do plano é do Gestor (D-042).
        movable = any(
            lot.status == WorkOrder.Status.PLANNED and lot.quantity > 0 and (target is None or lot.pk != target.pk)
            for lot in using
        )
        way_out = (
            f"Para mais, diminua outro item planejado com {preparo}."
            if movable
            else "Nenhum item planejado com ela pode diminuir: a encomenda acima disso fica com o Gestor."
        )
        raise ProductionPreparoCeilingError(f"{fact} {way_out}")


def apply_start(
    *,
    work_order_id,
    quantity,
    position_id="",
    operator_ref: str = "",
    note: str = "",
    actor: str,
    expected_rev: int | None = None,
    idempotency_key: str | None = None,
    approved_short_lot: dict | None = None,
    approved_material_shortage: dict | None = None,
):
    """Start a planned work order from the operator surface.

    Previsto abaixo do encomendado não recusa (decisão 1 do dono, 23/11/2026): a
    primeira tentativa devolve os pedidos descobertos, e a confirmação do mesmo
    impacto abre o lote, deixando o fato (``SHORTAGE_OVERRIDDEN`` com
    ``action="start_short_lot"``, quem confirmou e o impacto). Quem responde pelo
    pão que faltar é o fechamento.

    Falta de insumo na abertura é aviso, não trava (WP-F11, P1-14): a primeira
    tentativa devolve o que falta, pela mesma régua da baixa (a quantidade bruta),
    e ``approved_material_shortage`` com o mesmo impacto abre o lote. A decisão
    fica no histórico do lote (``SHORTAGE_OVERRIDDEN`` com ``action="start"``),
    que nunca autoriza a baixa: o fechamento com falta continua pedindo a
    assinatura de quem pode autorizar.
    """
    from django.db import transaction
    from shopman.craftsman.models import WorkOrder, WorkOrderEvent

    _require_irreversible_attempt(
        actor=actor,
        expected_rev=expected_rev,
        idempotency_key=idempotency_key,
    )
    quantity = _positive_quantity(quantity)
    try:
        with transaction.atomic():
            attempt_key = _mutation_idempotency_key("start", work_order_id, idempotency_key)
            work_order, locked_output_work_orders = _lock_output_work_orders(work_order_id)
            # A committed retry must be validated from its frozen attempt
            # before current demand or catalogs can affect the answer.
            if attempt_key and WorkOrderEvent.objects.filter(idempotency_key=attempt_key).exists():
                return production_core.start_work_order(
                    work_order_id=work_order_id,
                    quantity=quantity,
                    position_id=position_id,
                    operator_ref=operator_ref,
                    note=note,
                    actor=actor,
                    expected_rev=expected_rev,
                    idempotency_key=attempt_key,
                )
            short_lot = _confirmed_order_shortfall(
                _locked_work_order_order_shortage(
                    work_order,
                    candidate_work_orders=locked_output_work_orders,
                    requested_quantity=Decimal(str(quantity)),
                ),
                approved_short_lot,
                actor=actor,
            )
            # Abrir abaixo do encomendado é decisão (#4449): o lote guarda quem
            # confirmou e o impacto, como o fechamento curto guarda o dele. O
            # STARTED do Core não leva contexto; o fato vai num evento irmão,
            # idempotente pela chave do gesto, como a falta de insumo abaixo.
            if short_lot is not None:
                _record_shortage_override(
                    work_order_ref=work_order.ref,
                    action="start_short_lot",
                    reason="Abriu o lote abaixo do encomendado.",
                    actor=actor,
                    client_key=idempotency_key,
                    impact=short_lot,
                    resulting_rev=work_order.rev + 1,
                )
            # Só o lote planejado: o que já abriu ou fechou recebe a recusa de
            # estado do Core, não um aviso de insumo. Se o Compras deu entrada no
            # meio e a falta sumiu, abrir é o gesto de sempre, sem registro.
            missing = (
                check_start_materials(work_order, quantity)
                if work_order.status == WorkOrder.Status.PLANNED
                else []
            )
            already_out = _ingredients_already_out(work_order) if work_order.status == WorkOrder.Status.PLANNED else None
            if missing or already_out:
                material_shortage = ProductionStockShortError(
                    work_order_ref=work_order.ref,
                    missing=missing,
                    stage="start",
                    already_out=already_out,
                )
                if approved_material_shortage is None:
                    raise material_shortage
                _require_approved_shortage_snapshot(approved_material_shortage, material_shortage)
                _record_another_dough(work_order, already_out, actor=actor, action="start")
            if missing:
                _record_shortage_override(
                    work_order_ref=work_order.ref,
                    action="start",
                    reason="Abriu o lote sabendo da falta de insumo.",
                    actor=actor,
                    client_key=idempotency_key,
                    impact=production_shortage_snapshot(material_shortage),
                    resulting_rev=work_order.rev + 1,
                )
            return production_core.start_work_order(
                work_order_id=work_order_id,
                quantity=quantity,
                position_id=position_id,
                operator_ref=operator_ref,
                note=note,
                actor=actor,
                expected_rev=expected_rev,
                idempotency_key=attempt_key,
            )
    except WorkOrder.DoesNotExist:
        raise ProductionNotFound(
            "Ordem de produção não encontrada.",
            resource="work_order",
            identifier=str(work_order_id),
        ) from None
    except Exception as exc:
        translated = _operator_error(exc)
        raise translated from (None if translated is exc else exc)


def _old_dough_sku(output_sku: str) -> str:
    """Stable stock identity for dough recovered from one produced SKU."""
    suffix = re.sub(r"[^A-Z0-9]+", "-", str(output_sku or "").upper()).strip("-")
    if not suffix:
        raise ProductionError("A ficha não informa o produto de origem da massa velha.")
    return f"MASSA-VELHA-{suffix}"[:100]


def _old_dough_name(work_order) -> str:
    recipe_name = str(getattr(work_order.recipe, "name", "") or work_order.output_sku).strip()
    return f"Massa velha de {recipe_name}"


def _old_dough_composition_snapshot(work_order) -> tuple[str, dict]:
    """Freeze the authored formula that produced the recovered physical lot.

    The WorkOrder snapshot owns the version reference.  Looking up by that
    frozen reference is deliberate: today's current recipe must never rewrite
    yesterday's recovered dough.
    """
    snapshot = (work_order.meta or {}).get("_recipe_snapshot") or {}
    version_ref = str(snapshot.get("version_ref") or "").strip()
    formula: dict = {}
    if version_ref and "@" in version_ref:
        from shopman.craftsman.models import RecipeVersion

        entry_ref, number = version_ref.rsplit("@", 1)
        if number.isdigit():
            version = (
                RecipeVersion.objects.filter(entry__ref=entry_ref, number=int(number))
                .only("formula")
                .first()
            )
            if version is not None:
                formula = dict(version.formula or {})
    return version_ref, formula


@_speaks_to_operator
def register_old_dough(
    *,
    work_order_id,
    quantity,
    unit: str,
    expiry_date: date,
    actor: str,
    user=None,
    position_ref: str = "",
    note: str = "",
    expected_rev: int | None = None,
    idempotency_key: str,
) -> dict:
    """Register reusable old dough as a physical, traceable stock lot.

    This is an inventory fact, not a formula kind.  The lot carries the exact
    source WorkOrder, frozen recipe version and formula snapshot; later recipe
    execution may consume it through its ordinary ingredient SKU. The same quantity
    leaves where it came from, once (``shop/services/old_dough.settle``).
    """
    from django.db import transaction
    from shopman.craftsman.models import WorkOrder
    from shopman.stockman.models import Batch, Move, Position, Quant
    from shopman.stockman.services.movements import StockMovements

    amount = _positive_quantity(quantity)
    normalized_unit = str(unit or "g").strip()
    if normalized_unit not in {"g", "kg"}:
        raise ProductionError("A massa velha precisa ser registrada em g ou kg.")
    quantity_g = amount * (Decimal("1000") if normalized_unit == "kg" else Decimal("1"))
    if expiry_date < timezone.localdate():
        raise ProductionError("A validade da massa velha não pode estar no passado.")
    attempt = str(idempotency_key or "").strip()
    if not attempt:
        raise ProductionError("Esta ação chegou incompleta. Atualize o painel e tente de novo.")

    with transaction.atomic():
        work_order = (
            WorkOrder.objects.select_for_update()
            .select_related("recipe")
            .filter(pk=work_order_id)
            .first()
        )
        if work_order is None:
            raise ProductionNotFound(
                "Ordem de produção não encontrada.",
                resource="work_order",
                identifier=str(work_order_id),
            )
        if work_order.status not in {WorkOrder.Status.STARTED, WorkOrder.Status.FINISHED}:
            raise ProductionConflict(
                "Registre a massa velha durante ou depois da produção.",
                data={"work_order": work_order.ref, "status": work_order.status},
            )
        if expected_rev is not None and work_order.rev != expected_rev:
            raise ProductionConflict(
                "O lote mudou em outra tela. Atualize o painel e tente de novo.",
                data={
                    "work_order": work_order.ref,
                    "cause": "stale_revision",
                    "expected_rev": expected_rev,
                    "current_rev": work_order.rev,
                },
            )

        digest = hashlib.sha256(f"{work_order.pk}:{attempt}".encode()).hexdigest()[:12].upper()
        batch_ref = f"MV-{work_order.pk}-{digest}"[:50]
        existing = Batch.objects.select_for_update().filter(ref=batch_ref).first()
        if existing is not None:
            frozen = existing.metadata or {}
            if frozen.get("idempotency_key") != attempt:
                raise ProductionConflict(
                    "A referência do lote já pertence a outra tentativa.",
                    data={"work_order": work_order.ref},
                )
            quant = Quant.objects.filter(sku=existing.sku, batch=existing.ref, target_date__isnull=True).first()
            if quant is None:
                raise ProductionError("O lote de massa velha existe sem saldo correspondente.")
            return {
                "sku": existing.sku,
                "name": str(frozen.get("ingredient_name") or _old_dough_name(work_order)),
                "batch_ref": existing.ref,
                "quantity_g": _qty(quant.quantity),
                "expiry_date": existing.expiry_date.isoformat() if existing.expiry_date else "",
                "recipe_version_ref": str(frozen.get("recipe_version_ref") or ""),
                "replayed": True,
            }

        requested_position = str(position_ref or work_order.position_ref or "").strip()
        position = Position.objects.filter(ref=requested_position).first() if requested_position else None
        if requested_position and position is None:
            raise ProductionError("A posição informada não existe no estoque.")
        if position is None:
            position = Position.objects.filter(is_default=True).order_by("pk").first()

        sku = _old_dough_sku(work_order.output_sku)
        ingredient_name = _old_dough_name(work_order)
        version_ref, formula = _old_dough_composition_snapshot(work_order)
        metadata = {
            "resource_kind": "old_dough",
            "ingredient_name": ingredient_name,
            "source_work_order_ref": work_order.ref,
            "source_output_sku": work_order.output_sku,
            "recipe_version_ref": version_ref,
            "composition_snapshot": formula,
            "quantity_g": _qty(quantity_g),
            "registered_by": actor,
            "registered_at": timezone.now().isoformat(),
            "idempotency_key": attempt,
            "note": str(note or "").strip(),
        }
        batch = Batch.objects.create(
            ref=batch_ref,
            sku=sku,
            production_date=work_order.target_date or timezone.localdate(),
            expiry_date=expiry_date,
            notes=f"{ingredient_name}. Origem: {work_order.ref}.",
            metadata=metadata,
        )
        quant = StockMovements.receive(
            quantity=quantity_g,
            sku=sku,
            position=position,
            batch=batch.ref,
            user=user,
            reason=f"Registrar massa velha de {work_order.ref}",
            kind=Move.Kind.MAKE,
            source="old_dough",
            source_work_order_ref=work_order.ref,
            recipe_version_ref=version_ref,
            composition_snapshot=formula,
            ingredient_name=ingredient_name,
            idempotency_key=attempt,
        )
        settle_old_dough(work_order, user=user)
        return {
            "sku": sku,
            "name": ingredient_name,
            "batch_ref": batch.ref,
            "quantity_g": _qty(quant.quantity),
            "expiry_date": expiry_date.isoformat(),
            "recipe_version_ref": version_ref,
            "replayed": False,
        }


def _execution_snapshot_items(bom: tuple[dict, ...], authored_items: list[dict], *, batch_ref: str = "") -> list[dict]:
    """Translate the resolved immediate BOM back to Craftsman's frozen execution dialect."""
    authored_by_sku = {str(item.get("input_sku") or ""): item for item in authored_items}
    resolved: list[dict] = []
    for line in bom:
        sku = str(line.get("sku") or "")
        original = authored_by_sku.get(sku, {})
        net = Decimal(str(line.get("quantity") or "0"))
        usable_factor = Decimal(str(original.get("usable_factor") or "1"))
        if usable_factor <= 0 or usable_factor > 1:
            usable_factor = Decimal("1")
        meta = {**(original.get("meta") or {}), **(line.get("meta") or {})}
        if batch_ref and sku.startswith("MASSA-VELHA-"):
            meta["batch_ref"] = batch_ref
        resolved.append(
            {
                "input_sku": sku,
                "quantity": _qty(net),
                "gross_quantity": _qty(net / usable_factor),
                "usable_factor": _qty(usable_factor),
                "unit": str(line.get("unit") or "g"),
                "is_optional": bool(line.get("is_optional", False)),
                "meta": meta,
            }
        )
    return resolved


@_speaks_to_operator
def authorize_formula_deviation(
    *,
    work_order_id,
    ingredient_ref: str,
    actual_quantity,
    reason: str,
    actor: str,
    expected_rev: int,
    idempotency_key: str,
    batch_ref: str = "",
) -> dict:
    """Authorize one execution-only quantity outside the recipe bounds.

    The authored recipe stays untouched.  The WorkOrder keeps both its original
    recipe snapshot and the effective BOM recalculated by Craftsman's canonical
    formula engine.  The semantic event is the immutable authorization trail.
    """
    from django.db import transaction
    from shopman.craftsman.models import WorkOrder, WorkOrderEvent
    from shopman.craftsman.services.execution import CraftExecution
    from shopman.craftsman.services.recipe_book import ingredient_formulas_for, resolve_execution
    from shopman.stockman.models import Batch, Quant

    stable_ref = str(ingredient_ref or "").strip()
    normalized_reason = str(reason or "").strip()
    attempt = str(idempotency_key or "").strip()
    actual = _positive_quantity(actual_quantity, allow_zero=True)
    if not stable_ref:
        raise ProductionError("Selecione o ingrediente cujo desvio será autorizado.")
    if not normalized_reason:
        raise ProductionError("Justificativa é obrigatória para autorizar um desvio da receita.")
    if not attempt:
        raise ProductionError("Esta ação chegou incompleta. Atualize o painel e tente de novo.")

    with transaction.atomic():
        work_order = WorkOrder.objects.select_for_update().filter(pk=work_order_id).first()
        if work_order is None:
            raise ProductionNotFound(
                "Ordem de produção não encontrada.", resource="work_order", identifier=str(work_order_id)
            )
        event_key = f"production.formula-deviation:{work_order.pk}:{attempt}"
        replay = WorkOrderEvent.objects.filter(idempotency_key=event_key).first()
        if replay is not None:
            payload = replay.payload or {}
            if (
                replay.actor != actor
                or payload.get("ingredient_ref") != stable_ref
                or Decimal(str(payload.get("actual") or "0")) != actual
                or payload.get("reason") != normalized_reason
            ):
                raise ProductionConflict(
                    "Esta tentativa já foi usada para outro desvio.",
                    data={"work_order": work_order.ref, "cause": "idempotency_conflict"},
                )
            return {**payload, "replayed": True}
        if work_order.status not in {WorkOrder.Status.PLANNED, WorkOrder.Status.STARTED}:
            raise ProductionConflict(
                "Somente um lote planejado ou em produção pode receber um desvio.",
                data={"work_order": work_order.ref, "status": work_order.status},
            )
        if work_order.rev != expected_rev:
            raise ProductionConflict(
                "O lote mudou em outra tela. Atualize o painel e tente de novo.",
                data={
                    "work_order": work_order.ref,
                    "cause": "stale_revision",
                    "expected_rev": expected_rev,
                    "current_rev": work_order.rev,
                },
            )

        version_ref, formula = _old_dough_composition_snapshot(work_order)
        if not version_ref or not formula:
            raise ProductionError("A ordem não possui uma versão de receita congelada para recalcular o desvio.")
        authored_ingredient = next(
            (item for item in formula.get("ingredients") or [] if str(item.get("ref") or "") == stable_ref),
            None,
        )
        if authored_ingredient is None:
            raise ProductionError("O ingrediente não pertence à versão congelada desta receita.")
        sku = str(authored_ingredient.get("sku") or "")
        ingredient_name = str(authored_ingredient.get("name") or sku)
        actuals = {
            str(key): value
            for key, value in ((work_order.meta or {}).get("_ingredient_actuals") or {}).items()
        }
        actuals[stable_ref] = actual
        ingredient_formulas = ingredient_formulas_for(formula)

        selected_batch = None
        if batch_ref:
            selected_batch = Batch.objects.select_for_update().filter(ref=batch_ref, sku=sku).first()
            if selected_batch is None:
                raise ProductionError("O lote selecionado não pertence a este ingrediente.")
            if selected_batch.is_expired:
                raise ProductionError("Lote vencido não pode ser autorizado para produção.")
            metadata = selected_batch.metadata or {}
            if sku.startswith("MASSA-VELHA-") and metadata.get("resource_kind") != "old_dough":
                raise ProductionError("O lote selecionado não é massa velha registrada.")
            source_formula = metadata.get("composition_snapshot")
            source_version = str(metadata.get("recipe_version_ref") or "")
            if isinstance(source_formula, dict) and source_formula and source_version:
                ingredient_formulas[source_version] = source_formula
                ingredient_formulas[str(authored_ingredient.get("recipe_version_ref") or "")] = source_formula
        elif sku.startswith("MASSA-VELHA-"):
            raise ProductionError("Selecione o lote de massa velha realmente utilizado.")

        analysis = resolve_execution(formula, actuals, ingredient_formulas)
        deviation = next((item for item in analysis.deviations if item.ingredient_ref == stable_ref), None)
        if deviation is None:
            raise ProductionError("O ingrediente não pertence à versão congelada desta receita.")
        if deviation.within_bounds:
            raise ProductionError("A quantidade está dentro dos limites da receita e não exige autorização.")

        resolved_ingredient = next((item for item in analysis.ingredients if item.sku == sku), None)
        snapshot = dict((work_order.meta or {}).get("_recipe_snapshot") or {})
        authored_items = list(snapshot.get("authored_items") or snapshot.get("items") or [])
        if selected_batch is not None and resolved_ingredient is not None and resolved_ingredient.grams is not None:
            coefficient = (work_order.started_qty or work_order.quantity) / Decimal(str(snapshot.get("batch_size") or 1))
            needed = resolved_ingredient.grams * coefficient
            available = sum(
                (quant.available for quant in Quant.objects.filter(sku=sku, batch=selected_batch.ref)), Decimal("0")
            )
            if available < needed:
                raise ProductionError(
                    f"O lote selecionado tem {_qty(available)} g disponíveis; o desvio exige {_qty(needed)} g."
                )

        snapshot["authored_items"] = authored_items
        snapshot["items"] = _execution_snapshot_items(
            analysis.bom,
            authored_items,
            batch_ref=selected_batch.ref if selected_batch is not None else "",
        )
        work_order.meta = {
            **(work_order.meta or {}),
            "_recipe_snapshot": snapshot,
            "_ingredient_actuals": {**actuals, stable_ref: _qty(actual)},
        }
        work_order.rev += 1
        work_order.save(update_fields=["meta", "rev", "updated_at"])
        impact = {
            "bom": [
                {
                    "sku": str(line.get("sku") or ""),
                    "quantity": _qty(Decimal(str(line.get("quantity") or "0"))),
                    "unit": str(line.get("unit") or "g"),
                }
                for line in analysis.bom
            ],
            "batch_ref": selected_batch.ref if selected_batch is not None else "",
        }
        payload = {
            "ingredient_ref": stable_ref,
            "ingredient_sku": sku,
            "ingredient_name": ingredient_name,
            "expected": {
                "minimum": None if deviation.minimum is None else _qty(deviation.minimum),
                "target": _qty(deviation.target),
                "maximum": None if deviation.maximum is None else _qty(deviation.maximum),
            },
            "actual": _qty(deviation.actual),
            "reason": normalized_reason,
            "impact": impact,
            "work_order_rev": work_order.rev,
        }
        CraftExecution.record_event(
            work_order,
            kind=WorkOrderEvent.Kind.FORMULA_DEVIATION,
            payload=payload,
            actor=actor,
            idempotency_key=event_key,
        )
        return {**payload, "replayed": False}


# Teto de sanidade da duração armada: um timer de forno não passa de 24h.
OVEN_MAX_PLANNED_SECONDS = 86_400


def _abandon_open_oven_run(
    work_order,
    *,
    actor: str,
    transition: str,
    reason: str,
    run_id=None,
):
    """Close an impossible open oven measurement with an append-only fact."""
    from shopman.craftsman.models import WorkOrderEvent
    from shopman.craftsman.services.execution import CraftExecution

    from shopman.backstage.models import OvenRun

    runs = OvenRun.objects.select_for_update().filter(
        work_order_ref=work_order.ref,
        status="open",
    )
    if run_id is not None:
        runs = runs.filter(pk=run_id)
    run = runs.order_by("pk").first()
    if run is None:
        return None

    run.status = "abandoned"
    run.metadata = {
        **(run.metadata or {}),
        "abandoned_at": timezone.now().isoformat(),
        "abandoned_by": str(actor or ""),
        "abandoned_reason": reason,
        "terminal_transition": transition,
    }
    run.save(update_fields=["status", "metadata"])
    CraftExecution.record_event(
        work_order,
        kind=WorkOrderEvent.Kind.OVEN_ABANDONED,
        payload={
            "run_id": run.pk,
            "oven_ref": run.oven_ref,
            "transition": transition,
            "reason": reason,
        },
        actor=actor or "",
        idempotency_key=(f"production.oven-abandon:{transition}:{work_order.pk}:{run.pk}"),
    )
    return run


def apply_oven_arm(
    *,
    work_order_id,
    planned_seconds,
    operator_ref: str = "",
    actor: str = "",
    expected_rev: int | None = None,
    idempotency_key: str | None = None,
):
    """Registra a declaração "enfornou" (ADR-021 §4, BI-PLAN §4).

    O servidor carimba ``armed_at`` no recebimento — mesmo tratamento de
    ``started_at``/``finished_at`` da WorkOrder; sem relógio de cliente.
    Um novo arm enquanto existe run aberto é conflito: a projeção oferece
    apenas ``oven_conclude`` nesse estado, portanto não existe ação autêntica
    de re-arm. Runs abertos só são abandonados por transições de lifecycle.
    """
    from django.db import transaction
    from shopman.craftsman.models import WorkOrder, WorkOrderEvent
    from shopman.craftsman.services.execution import CraftExecution
    from shopman.craftsman.services.scheduling import _check_rev

    from shopman.backstage.models import OvenRun

    _require_irreversible_attempt(
        actor=actor,
        expected_rev=expected_rev,
        idempotency_key=idempotency_key,
    )
    try:
        seconds = int(planned_seconds)
    except (TypeError, ValueError):
        raise ProductionError("Duração do timer inválida.") from None
    if not 0 < seconds <= OVEN_MAX_PLANNED_SECONDS:
        raise ProductionError("Duração do timer inválida.")

    arm_key = _mutation_idempotency_key("oven-arm", work_order_id, idempotency_key)
    try:
        with transaction.atomic():
            work_order = WorkOrder.objects.select_for_update().select_related("recipe").get(pk=work_order_id)
            if arm_key:
                replay = OvenRun.objects.select_for_update().filter(arm_idempotency_key=arm_key).first()
                if replay:
                    replay_event = WorkOrderEvent.objects.filter(
                        idempotency_key=arm_key,
                        kind=WorkOrderEvent.Kind.OVEN_ARMED,
                    ).first()
                    if (
                        replay.work_order_ref != work_order.ref
                        or replay.planned_seconds != seconds
                        or replay.operator_ref != (operator_ref or actor)
                        or replay_event is None
                        or replay_event.actor != actor
                    ):
                        raise ProductionConflict(
                            "Esta tentativa de forno já foi usada com outros dados.",
                            code="conflict",
                            data={
                                "work_order": work_order.ref,
                                "expected_rev": expected_rev,
                                "current_rev": work_order.rev,
                                "cause": "idempotency_conflict",
                            },
                        )
                    return replay
            if work_order.status != WorkOrder.Status.STARTED:
                raise ProductionConflict(
                    "Só é possível enfornar um lote em produção.",
                    code="conflict",
                    data={
                        "work_order": work_order.ref,
                        "expected_rev": expected_rev,
                        "current_rev": work_order.rev,
                        "current_status": work_order.status,
                        "cause": "invalid_status",
                    },
                )
            _check_rev(work_order, expected_rev)
            open_run = (
                OvenRun.objects.select_for_update()
                .filter(work_order_ref=work_order.ref, status="open")
                .order_by("-armed_at", "-pk")
                .first()
            )
            if open_run is not None:
                raise ProductionConflict(
                    "Este lote já está no forno. Retire-o antes de enfornar de novo.",
                    code="conflict",
                    data={
                        "work_order": work_order.ref,
                        "expected_rev": expected_rev,
                        "current_rev": work_order.rev,
                        "cause": "oven_run_open",
                        "run_id": open_run.pk,
                    },
                )
            run = OvenRun.objects.create(
                work_order_ref=work_order.ref,
                oven_ref=work_order.position_ref or "",
                operator_ref=operator_ref or actor,
                planned_seconds=seconds,
                arm_idempotency_key=arm_key,
                metadata={},
            )
            CraftExecution.record_event(
                work_order,
                kind=WorkOrderEvent.Kind.OVEN_ARMED,
                payload={
                    "run_id": run.pk,
                    "oven_ref": run.oven_ref,
                    "planned_seconds": seconds,
                },
                actor=actor,
                idempotency_key=arm_key,
            )
        return run
    except WorkOrder.DoesNotExist:
        raise ProductionNotFound(
            "Ordem de produção não encontrada.",
            resource="work_order",
            identifier=str(work_order_id),
        ) from None
    except Exception as exc:
        translated = _operator_error(exc)
        raise translated from (None if translated is exc else exc)


def apply_oven_conclude(
    *,
    work_order_id,
    actor: str = "",
    expected_rev: int | None = None,
    idempotency_key: str | None = None,
):
    """Registra a declaração "retirou" (o Concluir do timer).

    Sem run aberto não existe fato conciliável: retorna conflito tipado. A UI
    mantém o timer e oferece retry/refresh em vez de declarar sucesso fictício.
    """
    from django.db import transaction
    from shopman.craftsman.exceptions import StaleRevision
    from shopman.craftsman.models import WorkOrder, WorkOrderEvent
    from shopman.craftsman.services.execution import CraftExecution
    from shopman.craftsman.services.scheduling import _check_rev

    from shopman.backstage.models import OvenRun

    _require_irreversible_attempt(
        actor=actor,
        expected_rev=expected_rev,
        idempotency_key=idempotency_key,
    )
    conclude_key = _mutation_idempotency_key("oven-conclude", work_order_id, idempotency_key)
    try:
        with transaction.atomic():
            work_order = WorkOrder.objects.select_for_update().get(pk=work_order_id)
            if conclude_key:
                replay = OvenRun.objects.select_for_update().filter(conclude_idempotency_key=conclude_key).first()
                if replay:
                    replay_event = WorkOrderEvent.objects.filter(
                        idempotency_key=conclude_key,
                        kind=WorkOrderEvent.Kind.OVEN_CONCLUDED,
                    ).first()
                    if replay.work_order_ref != work_order.ref or replay_event is None or replay_event.actor != actor:
                        raise ProductionConflict(
                            "Esta tentativa de forno já pertence a outro lote.",
                            code="conflict",
                            data={
                                "work_order": work_order.ref,
                                "expected_rev": expected_rev,
                                "current_rev": work_order.rev,
                                "cause": "idempotency_conflict",
                            },
                        )
                    return replay

            if work_order.status != WorkOrder.Status.STARTED:
                raise ProductionConflict(
                    "Só é possível retirar do forno um lote em produção.",
                    code="conflict",
                    data={
                        "work_order": work_order.ref,
                        "expected_rev": expected_rev,
                        "current_rev": work_order.rev,
                        "current_status": work_order.status,
                        "cause": "invalid_status",
                    },
                )

            run = (
                OvenRun.objects.select_for_update()
                .filter(work_order_ref=work_order.ref, status="open")
                .order_by("-armed_at")
                .first()
            )
            if run is None:
                if expected_rev is not None and work_order.rev != expected_rev:
                    raise StaleRevision(work_order, expected_rev)
                raise ProductionConflict(
                    "Este lote não está no forno. Atualize o painel.",
                    code="oven_run_missing",
                    data={
                        "work_order": work_order.ref,
                        "expected_rev": expected_rev,
                        "current_rev": work_order.rev,
                    },
                )

            _check_rev(work_order, expected_rev)
            run.status = "concluded"
            run.concluded_at = timezone.now()
            run.conclude_idempotency_key = conclude_key
            run.save(
                update_fields=[
                    "status",
                    "concluded_at",
                    "conclude_idempotency_key",
                ]
            )
            CraftExecution.record_event(
                work_order,
                kind=WorkOrderEvent.Kind.OVEN_CONCLUDED,
                payload={"run_id": run.pk, "oven_ref": run.oven_ref},
                actor=actor,
                idempotency_key=conclude_key,
            )
        return run
    except WorkOrder.DoesNotExist:
        raise ProductionNotFound(
            "Ordem de produção não encontrada.",
            resource="work_order",
            identifier=str(work_order_id),
        ) from None
    except Exception as exc:
        translated = _operator_error(exc)
        raise translated from (None if translated is exc else exc)


def resolve_partition(work_order, *, quantity, quality: str = "", partition=None):
    """Normaliza a entrada do operador na partição da fornada (ADR-017 §4).

    Três formas de entrada, uma saída — ``(finished_items, wasted_items)``:

    - ``partition`` explícita (``[{quantity, quality_grade_ref,
      quality_defect_ref, loss}]``): cada grupo vira linha de OUTPUT; grupo com
      ``loss=True`` é perda declarada pelo operador (o que não ficou pronto) e
      vira WASTE com o motivo, sem grau e sem lote; grupo cujo defeito tem
      ``forces_discard`` também vira WASTE (o veto é resolvido AQUI, antes do
      craft.finish — o core nunca interpreta o defeito).
    - ``quality`` sozinho (a superfície de hoje): partição de um grupo só.
    - nada: um grupo no grau padrão do catálogo.

    Referências desconhecidas ou inativas são rejeitadas. Uma resposta de QC
    nunca pode ser reinterpretada silenciosamente como outra classificação.
    """
    from shopman.shop.models import QualityDefect, QualityGrade

    quantity = _positive_quantity(quantity)

    grade_states = dict(QualityGrade.objects.values_list("ref", "is_active"))
    grades = {
        ref: {"label": label, "markdown_percent": markdown}
        for ref, label, markdown in QualityGrade.objects.filter(is_active=True).values_list(
            "ref", "label", "markdown_percent"
        )
    }
    defaults = list(QualityGrade.objects.filter(is_active=True, is_default=True).values_list("ref", flat=True))
    if len(defaults) != 1:
        raise ProductionError("O catálogo de qualidade precisa ter exatamente um grau padrão ativo.")
    default_ref = defaults[0]
    # Só o motivo de perda classifica a partição; os de rendeu menos e mais ficam de fora.
    losses = QualityDefect.objects.filter(kind=QualityDefect.Kind.LOSS)
    vetoes = set(losses.filter(forces_discard=True).values_list("ref", flat=True))
    defect_catalog = {
        ref: {"label": label, "is_active": is_active}
        for ref, label, is_active in losses.values_list("ref", "label", "is_active")
    }

    if partition is not None and str(quality or "").strip():
        raise ProductionError("Informe a qualidade do lote de um jeito só: o grau ou a divisão em grupos.")
    if partition is not None:
        if not partition:
            raise ProductionError("A partição do lote não pode ser vazia.")
        try:
            partition = [
                {
                    **group,
                    "quantity": _positive_quantity(group.get("quantity")),
                }
                for group in partition
            ]
            partition_total = sum((group["quantity"] for group in partition), Decimal("0"))
        except (AttributeError, TypeError, ValueError, ArithmeticError, ProductionError) as exc:
            raise ProductionError("Partição do lote inválida.") from exc
        if partition_total != quantity:
            raise ProductionError("A soma dos grupos deve ser exatamente igual à quantidade total informada.")
    else:
        grade = (quality or "").strip().lower() or default_ref
        if grade not in grades:
            state = "inativo" if grade in grade_states else "desconhecido"
            raise ProductionError(f"Grau de qualidade {state}: {grade}.")
        partition = [{"quantity": quantity, "quality_grade_ref": grade}]

    production_date = work_order.target_date or timezone.localdate()

    finished_items: list[dict] = []
    wasted_items: list[dict] = []
    seen_grade_refs: set[str] = set()
    loss_seen = False
    for group in partition:
        grade = str(group.get("quality_grade_ref") or "").strip().lower() or default_ref
        if grade not in grades:
            state = "inativo" if grade in grade_states else "desconhecido"
            raise ProductionError(f"Grau de qualidade {state}: {grade}.")
        defect = str(group.get("quality_defect_ref") or "").strip().lower()
        if defect and not defect_catalog.get(defect, {}).get("is_active", False):
            state = "inativo" if defect in defect_catalog else "desconhecido"
            raise ProductionError(f"Defeito de qualidade {state}: {defect}.")

        if group.get("loss"):
            # Perda declarada: abaixo do piso não existe grau, existe descarte
            # (QC-FORNADA §2). Carrega o motivo, nunca grau nem lote.
            if loss_seen:
                raise ProductionError("A perda deve ser informada em um único grupo.")
            if not defect:
                raise ProductionError("Perda declarada exige um motivo de qualidade ativo.")
            loss_seen = True
            wasted_items.append(
                {
                    "item_ref": work_order.output_sku,
                    "quantity": group.get("quantity"),
                    "quality_defect_ref": defect,
                }
            )
            continue

        if defect in vetoes:
            # Veto é segurança alimentar: as unidades nunca viram lote com
            # desconto — viram perda, carregando o motivo.
            if loss_seen:
                raise ProductionError("A perda deve ser informada em um único grupo.")
            loss_seen = True
            wasted_items.append(
                {
                    "item_ref": work_order.output_sku,
                    "quantity": group.get("quantity"),
                    "quality_defect_ref": defect,
                }
            )
            continue

        # KISS operacional: o estoque é particionado pelo grau, que governa
        # preço/eligibilidade. Motivos diferentes no mesmo grau não criam
        # sublotes comercialmente distintos; o operador informa o principal.
        if grade in seen_grade_refs:
            raise ProductionError(f"O grau de qualidade {grade} só pode aparecer uma vez no lote.")
        seen_grade_refs.add(grade)

        grade_fact = grades[grade]
        # Grau e motivo são eixos ortogonais. Razoável/Mínimo descrevem uma
        # divergência mesmo se o gestor configurar temporariamente markdown 0;
        # portanto a causa obrigatória nunca pode depender do preço atual.
        if grade in {"fair", "minimal"} and not defect:
            raise ProductionError("Grau Razoável/Mínimo exige um motivo de qualidade ativo.")

        finished_items.append(
            {
                "item_ref": work_order.output_sku,
                "quantity": group.get("quantity"),
                "quality_grade_ref": grade,
                "quality_defect_ref": defect,
                # A semântica comercial é congelada junto da linha. Retry e
                # reparo nunca consultam o catálogo de qualidade atual.
                "meta": {
                    "quality_contract_version": 1,
                    "quality_markdown_percent": grade_fact["markdown_percent"],
                    # Motivo e grau são ortogonais: nunca preencher causa com
                    # o rótulo do grau. A ausência de motivo permanece vazia.
                    "quality_reason": defect_catalog.get(defect, {}).get("label") or "",
                },
                # N grupos = N lotes: o ref base preserva a fórmula histórica; os
                # grupos seguintes ganham sufixo ordinal.
                "batch_ref": _production_batch_ref(
                    work_order,
                    production_date=production_date,
                    ordinal=len(finished_items) + 1,
                ),
            }
        )

    if not finished_items and not wasted_items:
        raise ProductionError("A conclusão precisa informar produção ou perda.")
    return finished_items, wasted_items


def _production_batch_ref(work_order, *, production_date, ordinal: int) -> str:
    """Build a deterministic batch reference that fits Stockman's 50 chars."""
    base = f"{work_order.output_sku}-{production_date:%Y%m%d}-{work_order.pk}"
    natural = base if ordinal == 1 else f"{base}-{ordinal}"
    if len(natural) <= 50:
        return natural
    digest = hashlib.sha256(natural.encode("utf-8")).hexdigest()[:12]
    prefix = str(work_order.output_sku)[:28].rstrip("-") or "batch"
    return f"{prefix}-{production_date:%Y%m%d}-{digest}"


def _quality_correction_batch_ref(work_order, *, event_seq: int, ordinal: int) -> str:
    """Versioned lot ref for an immutable post-close QC correction."""
    production_date = work_order.target_date or timezone.localdate()
    base = f"{work_order.output_sku}-{production_date:%Y%m%d}-{work_order.pk}-qc{event_seq}-{ordinal}"
    if len(base) <= 50:
        return base
    digest = hashlib.sha256(base.encode("utf-8")).hexdigest()[:12]
    prefix = str(work_order.output_sku)[:24].rstrip("-") or "batch"
    return f"{prefix}-{production_date:%Y%m%d}-qc{event_seq}-{digest}"


def _quality_correction_attempt(partition, reason: str) -> dict:
    """Canonical client intent stored in the event for exact replay checks."""
    groups = []
    for raw in partition or ():
        groups.append(
            {
                "quantity": _qty(_positive_quantity(raw.get("quantity"))),
                "quality_grade_ref": str(raw.get("quality_grade_ref") or "").strip().lower(),
                "quality_defect_ref": str(raw.get("quality_defect_ref") or "").strip().lower(),
                "loss": bool(raw.get("loss")),
            }
        )
    return {"partition": groups, "reason": str(reason or "").strip()}


def _quality_partition_quantity(groups, *, loss: bool) -> Decimal:
    return sum(
        (Decimal(str(group.get("quantity") or "0")) for group in groups if bool(group.get("loss")) is loss),
        Decimal("0"),
    )


def _saleable_quality_signature(groups) -> tuple:
    """Commercial + explanatory QC fact, excluding versioned batch identity."""
    return tuple(
        sorted(
            (
                str(group.get("quality_grade_ref") or ""),
                str(group.get("quality_defect_ref") or ""),
                _qty(Decimal(str(group.get("quantity") or "0"))),
            )
            for group in groups
            if not bool(group.get("loss"))
        )
    )


def _loss_quality_signature(groups) -> tuple:
    return tuple(
        sorted(
            (
                str(group.get("quality_defect_ref") or ""),
                _qty(Decimal(str(group.get("quantity") or "0"))),
            )
            for group in groups
            if bool(group.get("loss"))
        )
    )


def _quality_group_from_item(item: dict, *, loss: bool, batch_ref: str = "") -> dict:
    meta = dict(item.get("meta") or {})
    return {
        "quantity": _qty(Decimal(str(item.get("quantity") or "0"))),
        "quality_grade_ref": "" if loss else str(item.get("quality_grade_ref") or ""),
        "quality_defect_ref": str(item.get("quality_defect_ref") or ""),
        "loss": loss,
        "batch_ref": "" if loss else batch_ref,
        "markdown_percent": 0 if loss else int(meta.get("quality_markdown_percent") or 0),
        "quality_reason": str(meta.get("quality_reason") or ""),
    }


def _locked_quality_source_stock(work_order, before_partition):
    """Lock and prove that the whole effective saleable output is still present."""
    from shopman.stockman.models import Move, Position, Quant

    expected = _quality_partition_quantity(before_partition, loss=False)
    if expected == 0:
        position = Position.objects.select_for_update().filter(is_saleable=True).order_by("pk").first()
        if position is None:
            raise ProductionConflict(
                "Nenhuma posição de venda está configurada para recuperar estas unidades.",
                code="quality_correction_blocked",
                data={"work_order": work_order.ref, "cause": "missing_saleable_position"},
            )
        return [], position.pk

    batch_refs = [str(group.get("batch_ref") or "") for group in before_partition if not bool(group.get("loss"))]
    if not batch_refs or any(not ref for ref in batch_refs):
        raise ProductionConflict(
            "Este lote não tem rastreabilidade identificável para uma correção segura.",
            code="quality_correction_blocked",
            data={"work_order": work_order.ref, "cause": "missing_batch_traceability"},
        )
    quants = list(
        Quant.objects.select_for_update()
        .filter(sku=work_order.output_sku, target_date__isnull=True, batch__in=batch_refs)
        .order_by("pk")
    )
    present = sum((Decimal(str(quant.quantity)) for quant in quants), Decimal("0"))
    if present != expected:
        raise ProductionConflict(
            "A qualidade não pode ser corrigida porque parte deste lote já saiu do estoque.",
            code="quality_correction_blocked",
            data={
                "work_order": work_order.ref,
                "cause": "stock_already_changed",
                "expected_quantity": _qty(expected),
                "present_quantity": _qty(present),
            },
        )
    # Qualquer saída anterior torna a localização física ambígua. Os lotes
    # versionados da própria correção só possuem a perna positiva, portanto
    # correções encadeadas continuam possíveis sem aceitar lote já movido. A única
    # saída aceita é a guarda do insumo feito aqui, que leva o lote inteiro ao estoque.
    disallowed_negative = Move.objects.filter(quant__in=quants, delta__lt=0).exclude(
        kind=Move.Kind.TRANSFER, reason=IN_HOUSE_STORED_REASON,
    )
    if disallowed_negative.exists():
        raise ProductionConflict(
            "Parte deste lote já foi movimentada. Nenhuma alteração foi feita.",
            code="quality_correction_blocked",
            data={"work_order": work_order.ref, "cause": "stock_already_moved"},
        )
    position_ids = {quant.position_id for quant in quants if quant.quantity > 0}
    if len(position_ids) != 1:
        raise ProductionConflict(
            "Este lote está distribuído em mais de uma posição. Resolva o estoque antes de corrigir o QC.",
            code="quality_correction_blocked",
            data={"work_order": work_order.ref, "cause": "multiple_stock_positions"},
        )
    return quants, next(iter(position_ids))


def _plan_quality_hold_reassignment(
    holds,
    after_partition,
    *,
    capacities: dict[str, Decimal] | None = None,
    require_all: bool = True,
    work_order_ref: str = "",
):
    """Assign each 1:1 active hold to one compatible corrected grade bucket."""
    from shopman.stockman.services.holds import (
        QUALITY_GRADE_ALLOWLIST_METADATA_KEY,
        QUALITY_GRADE_POLICY_VERSION,
        QUALITY_GRADE_POLICY_VERSION_METADATA_KEY,
    )

    from shopman.shop.models import QualityGrade

    capacities = (
        dict(capacities)
        if capacities is not None
        else {
            str(group.get("quality_grade_ref") or ""): Decimal(str(group.get("quantity") or "0"))
            for group in after_partition
            if not bool(group.get("loss"))
        }
    )
    ranks = dict(QualityGrade.objects.filter(ref__in=capacities).values_list("ref", "rank"))
    planned = []

    def _priority(hold):
        value = (hold.metadata or {}).get("priority")
        try:
            return int(value)
        except (TypeError, ValueError):
            # silêncio-deliberado: sem prioridade, o lote vai para o fim da fila
            return 2_147_483_647

    ordered = sorted(
        holds,
        key=lambda hold: (
            _priority(hold),
            len((hold.metadata or {}).get(QUALITY_GRADE_ALLOWLIST_METADATA_KEY) or capacities),
            hold.created_at,
            hold.pk,
        ),
    )
    blocked = []
    for hold in ordered:
        metadata = hold.metadata or {}
        if metadata.get(QUALITY_GRADE_POLICY_VERSION_METADATA_KEY) != QUALITY_GRADE_POLICY_VERSION:
            blocked.append(hold)
            continue
        allowlist = metadata.get(QUALITY_GRADE_ALLOWLIST_METADATA_KEY)
        accepted = set(capacities) if allowlist is None else set(allowlist)
        fits = [
            (remaining, grade_ref)
            for grade_ref, remaining in capacities.items()
            if grade_ref in accepted and remaining >= hold.quantity
        ]
        if not fits:
            blocked.append(hold)
            continue
        # Preserve the strongest customer promise first.  A permissive local
        # hold may accept every grade, but that must not make it absorb the
        # discounted bucket while full-price stock is still available.
        _remaining, grade_ref = max(
            fits,
            key=lambda candidate: (
                ranks.get(candidate[1], 0),
                -candidate[0],
                candidate[1],
            ),
        )
        capacities[grade_ref] -= hold.quantity
        planned.append((hold, grade_ref))
    if blocked and require_all:
        order_refs = set()
        reservation_refs = set()
        for hold in blocked:
            metadata = hold.metadata or {}
            order_ref = str(metadata.get("order_ref") or "").strip()
            reference = str(metadata.get("reference") or "").strip()
            if not order_ref and reference.startswith("order:"):
                order_ref = reference.removeprefix("order:")
            if order_ref:
                order_refs.add(order_ref)
            else:
                reservation_refs.add(reference or hold.hold_id)
        affected_refs = sorted({*order_refs, *reservation_refs})
        noun = "promessa" if len(affected_refs) == 1 else "promessas"
        raise ProductionConflict(
            f"Esta correção deixaria {len(affected_refs)} {noun} ao cliente sem produto. "
            "Nenhuma alteração foi feita. Resolva no Gestor: " + ", ".join(affected_refs),
            code="quality_correction_blocked",
            data={
                "work_order": work_order_ref,
                "cause": "ineligible_holds",
                "order_refs": sorted(order_refs),
                "reservation_refs": sorted(reservation_refs),
                "recovery_label": "Abrir o Gestor",
            },
        )
    return planned, capacities


def _quality_correction_batch_dates(work_order, source_batch):
    """Keep shelf life frozen to the production fact, including total-loss recovery."""
    production_date = getattr(source_batch, "production_date", None) or work_order.target_date or timezone.localdate()
    expiry_date = getattr(source_batch, "expiry_date", None)
    if source_batch is None:
        snapshot = (work_order.meta or {}).get("_recipe_snapshot") or {}
        recipe_meta = snapshot.get("production") or work_order.recipe.meta or {}
        shelf_life_days = recipe_meta.get("shelf_life_days")
        if shelf_life_days in (None, ""):
            from shopman.stockman.shelflife import shelf_life_days_for

            shelf_life_days = shelf_life_days_for(work_order.output_sku)
        if shelf_life_days not in (None, ""):
            expiry_date = production_date + timedelta(days=int(shelf_life_days))
    return production_date, expiry_date


def _apply_quality_stock_reclassification(work_order, before_partition, after_items, *, event_seq: int):
    """Version QC lots while balancing transfers and recording loss reversals."""
    from django.db.models import Q
    from shopman.stockman.models import Batch, Hold, HoldStatus, Move, Quant
    from shopman.stockman.services.movements import StockMovements

    source_quants, position_id = _locked_quality_source_stock(work_order, before_partition)
    active_holds = list(
        Hold.objects.select_for_update()
        .filter(quant__in=source_quants, status__in=(HoldStatus.PENDING, HoldStatus.CONFIRMED))
        .filter(Q(expires_at__isnull=True) | Q(expires_at__gte=timezone.now()))
        .order_by("pk")
    )
    provisional = [_quality_group_from_item(item, loss=False, batch_ref="") for item in after_items]
    hold_plan, remaining_capacities = _plan_quality_hold_reassignment(
        active_holds,
        provisional,
        work_order_ref=work_order.ref,
    )

    before_saleable = _quality_partition_quantity(before_partition, loss=False)
    after_saleable = sum(
        (Decimal(str(item.get("quantity") or "0")) for item in after_items),
        Decimal("0"),
    )
    recovered = max(after_saleable - before_saleable, Decimal("0"))
    floating_plan = []
    if recovered > 0:
        floating_holds = list(
            Hold.objects.select_for_update()
            .filter(
                quant__isnull=True,
                sku=work_order.output_sku,
                target_date=work_order.target_date,
                status__in=(HoldStatus.PENDING, HoldStatus.CONFIRMED),
            )
            .filter(Q(expires_at__isnull=True) | Q(expires_at__gte=timezone.now()))
            .order_by("created_at", "pk")
        )
        floating_plan, remaining_capacities = _plan_quality_hold_reassignment(
            floating_holds,
            provisional,
            capacities=remaining_capacities,
            require_all=False,
            work_order_ref=work_order.ref,
        )

    source_batch = (
        Batch.objects.filter(ref__in=[group.get("batch_ref") for group in before_partition if group.get("batch_ref")])
        .order_by("pk")
        .first()
    )
    production_date, expiry_date = _quality_correction_batch_dates(work_order, source_batch)
    destination_quants = {}
    after_groups = []
    reason = f"Correção de qualidade: {work_order.ref}"
    move_ids = []
    transfer_in_remaining = min(before_saleable, after_saleable)
    for ordinal, item in enumerate(after_items, start=1):
        batch_ref = _quality_correction_batch_ref(work_order, event_seq=event_seq, ordinal=ordinal)
        meta = dict(item.get("meta") or {})
        batch, created = Batch.objects.get_or_create(
            ref=batch_ref,
            defaults={
                "sku": work_order.output_sku,
                "production_date": production_date,
                "expiry_date": expiry_date,
                "quality_grade_ref": item.get("quality_grade_ref", ""),
                "nonconformity_reason": str(meta.get("quality_reason") or ""),
                "nonconformity_percent": int(meta.get("quality_markdown_percent") or 0),
                "notes": f"Reclassificação QC do lote {work_order.ref}",
            },
        )
        if not created:
            expected = (
                work_order.output_sku,
                str(item.get("quality_grade_ref") or ""),
                int(meta.get("quality_markdown_percent") or 0),
                str(meta.get("quality_reason") or ""),
            )
            actual = (
                batch.sku,
                batch.quality_grade_ref,
                batch.nonconformity_percent,
                batch.nonconformity_reason,
            )
            if actual != expected:
                raise ProductionConflict(
                    "O lote versionado da correção já existe com outro conteúdo.",
                    data={"work_order": work_order.ref, "cause": "correction_batch_conflict"},
                )
        quant, _ = Quant.objects.get_or_create(
            sku=work_order.output_sku,
            position_id=position_id,
            target_date=None,
            batch=batch_ref,
            defaults={"metadata": {"production_qc_correction": work_order.ref}},
        )
        quant = Quant.objects.select_for_update().get(pk=quant.pk)
        if quant.quantity != 0:
            raise ProductionConflict(
                "O saldo do lote versionado da correção não está vazio.",
                data={"work_order": work_order.ref, "cause": "correction_quant_conflict"},
            )
        quantity = Decimal(str(item.get("quantity") or "0"))
        transfer_quantity = min(quantity, transfer_in_remaining)
        if transfer_quantity > 0:
            move = StockMovements.receive_into(
                quantity=transfer_quantity,
                quant=quant,
                reason=reason,
                kind=Move.Kind.TRANSFER,
                metadata={
                    "operation": "production_qc_correction",
                    "work_order_ref": work_order.ref,
                    "event_seq": event_seq,
                    "direction": "in",
                },
            )
            move_ids.append(move.pk)
            transfer_in_remaining -= transfer_quantity
        recovery_quantity = quantity - transfer_quantity
        if recovery_quantity > 0:
            move = StockMovements.receive_into(
                quantity=recovery_quantity,
                quant=quant,
                reason=f"Perda revertida após conferência: {work_order.ref}",
                kind=Move.Kind.WASTE,
                metadata={
                    "operation": "production_qc_correction",
                    "work_order_ref": work_order.ref,
                    "event_seq": event_seq,
                    "direction": "loss_recovery",
                },
            )
            move_ids.append(move.pk)
        destination_quants[str(item.get("quality_grade_ref") or "")] = quant
        after_groups.append(_quality_group_from_item(item, loss=False, batch_ref=batch_ref))

    for hold, grade_ref in [*hold_plan, *floating_plan]:
        hold.quant = destination_quants[grade_ref]
        hold.save(update_fields=["quant"])

    transfer_out_remaining = min(before_saleable, after_saleable)
    for quant in source_quants:
        quantity = Decimal(str(quant.quantity))
        if quantity <= 0:
            continue
        transfer_quantity = min(quantity, transfer_out_remaining)
        if transfer_quantity > 0:
            move = StockMovements.issue(
                quantity=transfer_quantity,
                quant=quant,
                reason=reason,
                kind=Move.Kind.TRANSFER,
                metadata={
                    "operation": "production_qc_correction",
                    "work_order_ref": work_order.ref,
                    "event_seq": event_seq,
                    "direction": "out",
                },
            )
            move_ids.append(move.pk)
            transfer_out_remaining -= transfer_quantity
        waste_quantity = quantity - transfer_quantity
        if waste_quantity > 0:
            move = StockMovements.issue(
                quantity=waste_quantity,
                quant=quant,
                reason=f"Perda confirmada na revisão do QC: {work_order.ref}",
                kind=Move.Kind.WASTE,
                metadata={
                    "operation": "production_qc_correction",
                    "work_order_ref": work_order.ref,
                    "event_seq": event_seq,
                    "direction": "loss",
                },
            )
            move_ids.append(move.pk)

    if floating_plan:
        from django.db import transaction
        from shopman.stockman.signals import holds_materialized

        materialized_ids = [hold.hold_id for hold, _grade_ref in floating_plan]

        def _emit_materialized():
            holds_materialized.send(
                sender=_apply_quality_stock_reclassification,
                hold_ids=materialized_ids,
                sku=work_order.output_sku,
                target_date=work_order.target_date,
                to_position=destination_quants[next(iter(destination_quants))].position,
            )

        transaction.on_commit(_emit_materialized)
    return after_groups, {
        "stock_reclassified": True,
        "from_batch_refs": sorted({quant.batch for quant in source_quants}),
        "to_batch_refs": [group["batch_ref"] for group in after_groups],
        "holds_reassigned": len(hold_plan),
        "holds_materialized": len(floating_plan),
        "move_ids": move_ids,
        "saleable_before": _qty(before_saleable),
        "saleable_after": _qty(after_saleable),
        "loss_delta": _qty(before_saleable - after_saleable),
    }


def _quality_correction_replay(*, event_key: str, work_order_id, actor: str, attempt: dict):
    """Resolve an exact retry, including one that waited on the WO lock."""
    from shopman.craftsman.models import WorkOrderEvent

    replay = WorkOrderEvent.objects.select_related("work_order").filter(idempotency_key=event_key).first()
    if replay is None:
        return None
    if (
        replay.kind != WorkOrderEvent.Kind.QUALITY_CORRECTED
        or replay.work_order_id != work_order_id
        or replay.actor != str(actor or "")
        or (replay.payload or {}).get("attempt") != attempt
    ):
        raise ProductionConflict(
            "Esta chave de tentativa já foi usada em outra correção.",
            data={"work_order": replay.work_order.ref, "cause": "idempotency_conflict"},
        )
    return replay.work_order


def _quality_review_replay(*, event_key: str, work_order_id, actor: str, expected_rev: int):
    """Return an exact manager QC confirmation retry."""
    from shopman.craftsman.models import WorkOrderEvent

    replay = WorkOrderEvent.objects.select_related("work_order").filter(idempotency_key=event_key).first()
    if replay is None:
        return None
    if (
        replay.kind != WorkOrderEvent.Kind.QUALITY_REVIEWED
        or replay.work_order_id != work_order_id
        or replay.actor != str(actor or "")
        or (replay.payload or {}).get("attempt")
        != {"work_order_id": work_order_id, "expected_rev": expected_rev}
    ):
        raise ProductionConflict(
            "Esta chave de tentativa já foi usada em outra revisão.",
            data={"work_order": replay.work_order.ref, "cause": "idempotency_conflict"},
        )
    return replay.work_order


def _emit_quality_reviewed(work_order_id: int) -> None:
    """Publish the canonical review fact only after its transaction commits."""
    from django.db import transaction

    def emit() -> None:
        from shopman.craftsman.models import WorkOrder
        from shopman.craftsman.signals import production_changed

        work_order = WorkOrder.objects.get(pk=work_order_id)
        production_changed.send(
            sender=_emit_quality_reviewed,
            product_ref=work_order.output_sku,
            date=work_order.target_date,
            action="quality_reviewed",
            work_order=work_order,
        )

    transaction.on_commit(emit)


def apply_quality_review(
    *,
    work_order_id,
    actor: str,
    expected_rev: int | None,
    idempotency_key: str | None,
):
    """Confirm the effective QC partition without rewriting production facts."""
    from django.db import transaction
    from shopman.craftsman.models import WorkOrder, WorkOrderEvent
    from shopman.craftsman.services.execution import CraftExecution
    from shopman.craftsman.services.scheduling import _check_rev

    from shopman.shop.services import quality as quality_service

    _require_irreversible_attempt(
        actor=actor,
        expected_rev=expected_rev,
        idempotency_key=idempotency_key,
    )
    event_key = _mutation_idempotency_key("quality-review", work_order_id, idempotency_key)
    try:
        with transaction.atomic():
            replay = _quality_review_replay(
                event_key=event_key,
                work_order_id=work_order_id,
                actor=actor,
                expected_rev=expected_rev,
            )
            if replay is not None:
                return replay

            work_order = WorkOrder.objects.select_for_update().filter(pk=work_order_id).first()
            if work_order is None:
                raise ProductionNotFound(
                    "Ordem de produção não encontrada.",
                    resource="work_order",
                    identifier=str(work_order_id),
                )
            replay = _quality_review_replay(
                event_key=event_key,
                work_order_id=work_order_id,
                actor=actor,
                expected_rev=expected_rev,
            )
            if replay is not None:
                return replay
            if work_order.status != WorkOrder.Status.FINISHED:
                raise ProductionConflict(
                    "Conclua o lote antes de revisar a qualidade.",
                    data={"work_order": work_order.ref, "cause": "quality_review_requires_finished"},
                )
            if WorkOrderEvent.objects.filter(
                work_order=work_order,
                kind__in=(
                    WorkOrderEvent.Kind.QUALITY_REVIEWED,
                    WorkOrderEvent.Kind.QUALITY_CORRECTED,
                ),
            ).exists():
                raise ProductionConflict(
                    "A qualidade deste lote já foi revisada.",
                    data={"work_order": work_order.ref, "cause": "quality_already_reviewed"},
                )

            _check_rev(work_order, expected_rev)
            partition = quality_service.effective_partition(work_order)
            if not partition:
                raise ProductionError("O lote não possui fatos de qualidade para revisar.")
            event = CraftExecution.record_event(
                work_order,
                kind=WorkOrderEvent.Kind.QUALITY_REVIEWED,
                payload={
                    "schema_version": 1,
                    "partition": partition,
                    "attempt": {
                        "work_order_id": work_order.pk,
                        "expected_rev": expected_rev,
                    },
                },
                actor=actor,
                idempotency_key=event_key,
            )
            _emit_quality_reviewed(work_order.pk)
            work_order.refresh_from_db(fields=["rev"])
            logger.info(
                "production.quality_reviewed wo=%s event=%s actor=%s",
                work_order.ref,
                event.pk,
                actor,
            )
            return work_order
    except (ProductionError, ProductionNotFound, ProductionConflict):
        raise
    except Exception as exc:
        translated = _operator_error(exc)
        raise translated from (None if translated is exc else exc)


def apply_quality_review_batch(
    *,
    items,
    target_date,
    actor: str,
    idempotency_key: str | None,
):
    """Confirm several clean lots of one day as ONE act, all or nothing (P19).

    Per lot this is exactly :func:`apply_quality_review`: same event, same
    payload, same actor and moment, same per-lot idempotency receipt (the
    client key scoped by the lot). The batch only adds two guards: every lot
    belongs to ``target_date`` and is still a lot WITHOUT exception (the rule
    of :func:`qc_partition_is_clean`); a lot with loss or discount is
    confirmed one by one, after a human looked at it. Any failure rolls the
    whole batch back.
    """
    from django.db import transaction
    from shopman.craftsman.models import WorkOrder, WorkOrderEvent

    from shopman.backstage.projections.production import qc_partition_is_clean
    from shopman.shop.services import quality as quality_service

    _require_irreversible_attempt(
        actor=actor,
        expected_rev=0,
        idempotency_key=idempotency_key,
    )
    ordered = sorted(
        ((int(item["work_order_id"]), int(item["expected_rev"])) for item in items),
        key=lambda pair: pair[0],
    )
    if not ordered:
        raise ProductionError("Nenhum lote informado para confirmar.")
    default_grade = quality_service.default_grade_ref()
    reviewed = []
    try:
        with transaction.atomic():
            # Lock in pk order: two batches over overlapping lots never deadlock.
            locked = {
                work_order.pk: work_order
                for work_order in WorkOrder.objects.select_for_update().filter(pk__in=[pk for pk, _rev in ordered]).order_by("pk")
            }
            for work_order_id, expected_rev in ordered:
                work_order = locked.get(work_order_id)
                if work_order is None:
                    raise ProductionNotFound(
                        "Ordem de produção não encontrada.",
                        resource="work_order",
                        identifier=str(work_order_id),
                    )
                if work_order.target_date != target_date:
                    raise ProductionConflict(
                        "Um dos lotes não pertence a este dia. Atualize a tela.",
                        data={"work_order": work_order.ref, "cause": "quality_batch_wrong_date"},
                    )
                event_key = _mutation_idempotency_key("quality-review", work_order_id, idempotency_key)
                already_this_attempt = WorkOrderEvent.objects.filter(
                    idempotency_key=event_key,
                    kind=WorkOrderEvent.Kind.QUALITY_REVIEWED,
                    work_order_id=work_order_id,
                ).exists()
                if not already_this_attempt and work_order.status == WorkOrder.Status.FINISHED:
                    partition = quality_service.effective_partitions([work_order], strict=True).get(work_order.pk, [])
                    started = (
                        WorkOrderEvent.objects.filter(work_order=work_order, kind=WorkOrderEvent.Kind.STARTED)
                        .order_by("-seq")
                        .values_list("payload", flat=True)
                        .first()
                    )
                    started_qty = (started or {}).get("quantity")
                    anchor = Decimal(str(started_qty)) if started_qty is not None else work_order.quantity
                    if not qc_partition_is_clean(partition, anchor=anchor, default_grade_ref=default_grade):
                        raise ProductionConflict(
                            "Um dos lotes tem exceção e precisa ser olhado à parte.",
                            data={"work_order": work_order.ref, "cause": "quality_batch_has_exception"},
                        )
                reviewed.append(
                    apply_quality_review(
                        work_order_id=work_order_id,
                        actor=actor,
                        expected_rev=expected_rev,
                        idempotency_key=idempotency_key,
                    )
                )
    except (ProductionError, ProductionNotFound, ProductionConflict):
        raise
    except Exception as exc:
        translated = _operator_error(exc)
        raise translated from (None if translated is exc else exc)
    logger.info(
        "production.quality_reviewed_batch date=%s count=%s actor=%s",
        target_date,
        len(reviewed),
        actor,
    )
    return reviewed


def _record_quality_hold_risk(exc: ProductionConflict) -> None:
    """Keep a blocked physical correction visible after its transaction rolls back."""
    data = dict(getattr(exc, "data", {}) or {})
    if data.get("cause") != "ineligible_holds":
        return
    work_order_ref = str(data.get("work_order") or "")
    if not work_order_ref:
        return

    from shopman.shop.adapters import alert as alert_adapter

    affected = [*data.get("order_refs", []), *data.get("reservation_refs", [])]
    if not alert_adapter.recent_exists(
        "production_quality_hold_risk",
        timezone.now(),
        order_ref=work_order_ref,
    ):
        alert_adapter.create(
            "production_quality_hold_risk",
            "critical",
            (
                f"{work_order_ref}: a correção física foi interrompida para proteger "
                f"{len(affected)} promessa(s) ao cliente. Resolva no Gestor antes de repetir."
            ),
            order_ref=work_order_ref,
        )
    for order_ref in data.get("order_refs", []):
        if alert_adapter.recent_exists(
            "order_production_quality_risk",
            timezone.now(),
            order_ref=order_ref,
        ):
            continue
        alert_adapter.create(
            "order_production_quality_risk",
            "critical",
            (
                f"O pedido {order_ref} foi protegido: uma correção física de {work_order_ref} "
                "reduziria sua cobertura. Combine substituição, próximo lote ou reembolso "
                "com o cliente antes de liberar a reserva."
            ),
            order_ref=order_ref,
        )


def apply_quality_correction(
    *,
    work_order_id,
    partition,
    reason: str,
    actor: str,
    expected_rev: int | None,
    idempotency_key: str | None,
):
    """Correct post-close QC without rewriting the immutable closing lines."""
    from django.db import transaction
    from shopman.craftsman.models import WorkOrder, WorkOrderEvent
    from shopman.craftsman.services.execution import CraftExecution
    from shopman.craftsman.services.scheduling import _check_rev, _next_seq

    from shopman.shop.services import campaign as campaign_service
    from shopman.shop.services import quality as quality_service

    _require_irreversible_attempt(
        actor=actor,
        expected_rev=expected_rev,
        idempotency_key=idempotency_key,
    )
    audit_reason = str(reason or "").strip()
    if not audit_reason:
        raise ProductionError("Informe por que a qualidade está sendo corrigida.")
    attempt = _quality_correction_attempt(partition, audit_reason)
    event_key = _mutation_idempotency_key("quality-correction", work_order_id, idempotency_key)
    try:
        with transaction.atomic():
            replay = _quality_correction_replay(
                event_key=event_key,
                work_order_id=work_order_id,
                actor=actor,
                attempt=attempt,
            )
            if replay is not None:
                return replay

            work_order = WorkOrder.objects.select_for_update().filter(pk=work_order_id).first()
            if work_order is None:
                raise ProductionNotFound(
                    "Ordem de produção não encontrada.",
                    resource="work_order",
                    identifier=str(work_order_id),
                )
            # Two identical requests can both miss the optimistic lookup; the
            # loser then waits here while the winner commits.  Re-read after
            # acquiring the aggregate lock so a lost response is replayed
            # instead of being misreported as a stale revision.
            replay = _quality_correction_replay(
                event_key=event_key,
                work_order_id=work_order_id,
                actor=actor,
                attempt=attempt,
            )
            if replay is not None:
                return replay
            if work_order.status != WorkOrder.Status.FINISHED:
                raise ProductionConflict(
                    "Somente um lote finalizado pode ter a qualidade corrigida.",
                    data={"work_order": work_order.ref, "cause": "quality_correction_requires_finished"},
                )
            if work_order.rev != expected_rev:
                from shopman.craftsman.exceptions import StaleRevision

                raise StaleRevision(work_order, expected_rev)

            before = quality_service.effective_partition(work_order)
            if not before:
                raise ProductionConflict(
                    "A partição original deste lote não pôde ser identificada.",
                    code="quality_correction_blocked",
                    data={"work_order": work_order.ref, "cause": "missing_quality_partition"},
                )
            total = _quality_partition_quantity(before, loss=False) + _quality_partition_quantity(before, loss=True)
            finished_items, wasted_items = resolve_partition(
                work_order,
                quantity=total,
                partition=partition,
            )
            provisional = [
                *(_quality_group_from_item(item, loss=False) for item in finished_items),
                *(_quality_group_from_item(item, loss=True) for item in wasted_items),
            ]
            before_saleable = _quality_partition_quantity(before, loss=False)
            before_loss = _quality_partition_quantity(before, loss=True)
            after_saleable = _quality_partition_quantity(provisional, loss=False)
            after_loss = _quality_partition_quantity(provisional, loss=True)
            if after_saleable + after_loss != total:
                raise ProductionError("A soma da correção deve manter o total contabilizado do lote.")
            saleable_changed = _saleable_quality_signature(before) != _saleable_quality_signature(provisional)
            loss_changed = _loss_quality_signature(before) != _loss_quality_signature(provisional)
            if not saleable_changed and not loss_changed:
                raise ProductionError("Nenhuma alteração de qualidade foi informada.")

            _check_rev(work_order, expected_rev)
            event_seq = _next_seq(work_order)
            if saleable_changed:
                saleable_groups, stock_impact = _apply_quality_stock_reclassification(
                    work_order,
                    before,
                    finished_items,
                    event_seq=event_seq,
                )
                # Lote que era todo perda volta pela posição de venda: o insumo segue ao estoque.
                store_in_house_materials([work_order.output_sku])
            else:
                saleable_groups = [dict(group) for group in before if not bool(group.get("loss"))]
                stock_impact = {
                    "stock_reclassified": False,
                    "holds_reassigned": 0,
                    "holds_materialized": 0,
                    "move_ids": [],
                    "saleable_before": _qty(before_saleable),
                    "saleable_after": _qty(after_saleable),
                    "loss_delta": _qty(after_loss - before_loss),
                }
            after = [
                *saleable_groups,
                *(_quality_group_from_item(item, loss=True) for item in wasted_items),
            ]
            communication_impact = campaign_service.reconcile_quality_correction(
                work_order,
                after,
            )
            impact = {
                **stock_impact,
                "communications": communication_impact,
            }
            from shopman.backstage.services.alerts import resolve_alerts

            impact["resolved_production_risks"] = resolve_alerts(
                "production_quality_hold_risk",
                order_ref=work_order.ref,
                actor="production:quality-correction",
            )
            # ``finished`` is the current saleable aggregate consumed by legacy
            # projections. The original FINISHED event and WorkOrderItems stay
            # untouched; this correction event is the immutable authority for
            # the new aggregate.
            work_order.finished = after_saleable
            work_order.save(update_fields=["finished", "updated_at"])
            irreversible = communication_impact["irreversible_announcements"]
            if irreversible:
                from shopman.shop.adapters import alert as alert_adapter

                alert_adapter.create(
                    "production_quality_communication",
                    "warning",
                    (
                        f"A qualidade de {work_order.ref} foi corrigida depois que "
                        f"{len(irreversible)} comunicação(ões) já havia(m) saído ou iniciado. "
                        "Confira o lote e o histórico de Marketing."
                    ),
                    order_ref=work_order.ref,
                )
            event = CraftExecution.record_event(
                work_order,
                kind=WorkOrderEvent.Kind.QUALITY_CORRECTED,
                payload={
                    "schema_version": 2,
                    "reason": audit_reason,
                    "total_accounted": _qty(total),
                    "saleable_before": _qty(before_saleable),
                    "saleable_after": _qty(after_saleable),
                    "loss_before": _qty(before_loss),
                    "loss_after": _qty(after_loss),
                    "before_partition": before,
                    "after_partition": after,
                    "impact": impact,
                    "attempt": attempt,
                },
                actor=actor,
                idempotency_key=event_key,
            )
            # O lote versionado e os Moves da reclassificação carregam ``event_seq``;
            # o evento tem de ser exatamente esse lançamento, ou o rastro não fecha.
            if event.seq != event_seq:
                raise ProductionConflict(
                    "A ordem de produção recebeu outro evento durante a correção.",
                    data={"work_order": work_order.ref, "cause": "event_seq_drift"},
                )
            _emit_quality_reviewed(work_order.pk)
            work_order.refresh_from_db(fields=["rev"])
            logger.info(
                "production.quality_corrected wo=%s event=%s actor=%s stock=%s",
                work_order.ref,
                event.pk,
                actor,
                saleable_changed,
            )
            return work_order
    except ProductionConflict as exc:
        try:
            _record_quality_hold_risk(exc)
        except Exception:
            logger.exception("production.quality_hold_risk_alert_failed")
        raise
    except (ProductionError, ProductionNotFound):
        raise
    except Exception as exc:
        translated = _operator_error(exc)
        raise translated from (None if translated is exc else exc)


def apply_finish(
    *,
    work_order_id,
    quantity,
    actor: str,
    force: bool = False,
    quality: str = "",
    partition=None,
    expected_rev: int | None = None,
    idempotency_key: str | None = None,
    override_reason: str = "",
    override_action: str = "finish",
    yield_deviation_confirmed: bool = False,
    yield_deviation_reason: str = "",
    allow_implicit_start: bool = False,
    approved_shortage: dict | None = None,
    approved_short_lot: dict | None = None,
    approved_material_shortage: dict | None = None,
    authorized_by: str = "",
):
    """Finish a work order from the operator surface — escalar ou particionado.

    ``authorized_by``: o usuário de quem assinou a falta de insumo com o próprio PIN
    (decisão 3 do dono, D-042). Vai para o histórico do lote junto do impacto.

    ``approved_short_lot``: o lote que rendeu menos que o encomendado fecha com o
    número verdadeiro (decisão 1 do dono, 23/11/2026). A primeira tentativa devolve
    a recusa com os pedidos descobertos; a confirmação volta com o mesmo impacto
    assinado e fecha. O pão entra no estoque uma vez só, e os pedidos que ficaram
    sem ele viram "Promessa em risco" no Gestor pelo caminho de sempre
    (``announce_short_lot``, #3149).

    ``approved_material_shortage``: a resposta "é outra massa" (:class:`IngredientsAlreadyOut`),
    com o mesmo impacto. Só vale sem falta: a falta segue pedindo a assinatura.

    ``expected_rev``: ver ``apply_void``. Convive com a chave de idempotência sem
    conflito — uma responde "é o MESMO gesto de novo?", a outra "o quadro que você leu
    ainda vale?". A primeira devolve o resultado anterior; a segunda recusa.

    ``set_quality``/``meta["quality"]`` morreram (ADR-017 §3): a qualidade
    agora viaja nas LINHAS de OUTPUT e é derivada de lá por quem precisa
    (broadcast, fomo, relatório). O grau único da superfície de hoje é só uma
    partição de um grupo.
    """
    from django.db import transaction
    from shopman.craftsman.exceptions import CraftError, StaleRevision
    from shopman.craftsman.models import WorkOrder, WorkOrderEvent

    _require_irreversible_attempt(
        actor=actor,
        expected_rev=expected_rev,
        idempotency_key=idempotency_key,
    )
    quantity = _positive_quantity(quantity)
    try:
        with transaction.atomic():
            work_order, locked_output_work_orders = _lock_output_work_orders(work_order_id)
            finish_key = _finish_idempotency_key(
                work_order,
                quantity=quantity,
                quality=quality,
                partition=partition,
                force=force,
                override_reason=override_reason,
                authorized_by=authorized_by,
                yield_deviation_confirmed=yield_deviation_confirmed,
                yield_deviation_reason=yield_deviation_reason,
                client_key=idempotency_key,
            )
            replay = WorkOrderEvent.objects.filter(
                work_order=work_order,
                kind=WorkOrderEvent.Kind.FINISHED,
                idempotency_key=finish_key,
            ).first()
            if replay:
                if replay.actor != str(actor or ""):
                    raise ProductionConflict(
                        "Esta tentativa pertence a outro operador.",
                        code="conflict",
                        data={
                            "work_order": work_order.ref,
                            "current_rev": work_order.rev,
                            "expected_rev": expected_rev,
                            "cause": "idempotency_conflict",
                        },
                    )
                _record_batch_traceability(
                    work_order_id=work_order_id,
                    replay=True,
                )
                return production_core.finish_work_order(
                    work_order_id=work_order_id,
                    quantity=replay.payload["finished_qty"],
                    actor=actor,
                    idempotency_key=finish_key,
                    expected_rev=expected_rev,
                    idempotent_summary_replay=True,
                )

            if work_order.status in (
                WorkOrder.Status.FINISHED,
                WorkOrder.Status.VOID,
            ):
                raise CraftError(
                    "TERMINAL_STATUS",
                    status=work_order.status,
                    work_order=work_order.ref,
                    expected_rev=expected_rev,
                    current_rev=work_order.rev,
                )
            if work_order.status != WorkOrder.Status.STARTED and not (
                allow_implicit_start and work_order.status == WorkOrder.Status.PLANNED
            ):
                raise ProductionConflict(
                    "Inicie o lote antes de concluir o QC.",
                    data={
                        "work_order": work_order.ref,
                        "expected_rev": expected_rev,
                        "current_rev": work_order.rev,
                        "cause": "finish_requires_started",
                    },
                )
            if expected_rev is not None and work_order.rev != expected_rev:
                raise StaleRevision(work_order, expected_rev)

            finished_items, wasted_items = resolve_partition(
                work_order,
                quantity=quantity,
                quality=quality,
                partition=partition,
            )
            saleable_quantity = sum(
                (Decimal(str(item["quantity"])) for item in finished_items),
                Decimal("0"),
            )
            reported_quantity = Decimal(str(quantity))
            yield_anchor = work_order.started_qty
            if yield_anchor is None:
                yield_anchor = Decimal(str(work_order.quantity))
            yield_deviation = reported_quantity - yield_anchor
            deviation_context = None
            if yield_deviation < 0:
                # Rendeu menos que o previsto: a diferença é perda e nunca some.
                # O evento guarda a quantidade, a causa e quem fechou (a hora é a
                # do evento); o ledger de estoque a baixa como WASTE e os
                # relatórios a contam (previsto menos realizado). Sem a causa
                # confirmada, recusa.
                deviation_reason = str(yield_deviation_reason or "").strip()
                if yield_deviation_confirmed is not True or not deviation_reason:
                    raise ProductionError(
                        "O total ficou abaixo do previsto. Lance a perda com o motivo, "
                        "ou confirme que rendeu menos e diga por quê."
                    )
                deviation_context = {
                    "kind": "yield_shortfall",
                    "anchor_qty": _qty(yield_anchor),
                    "reported_qty": _qty(reported_quantity),
                    "saleable_qty": _qty(saleable_quantity),
                    "deviation_qty": _qty(-yield_deviation),
                    "confirmed": True,
                    "reason": deviation_reason,
                    "actor": str(actor or ""),
                }
            if yield_deviation > 0:
                deviation_reason = str(yield_deviation_reason or "").strip()
                if yield_deviation_confirmed is not True:
                    raise ProductionError("Confirme explicitamente o realizado acima do previsto.")
                if not deviation_reason:
                    raise ProductionError("Informe o motivo do realizado acima do previsto.")
                deviation_context = {
                    "kind": "yield_overshoot",
                    "anchor_qty": _qty(yield_anchor),
                    "reported_qty": _qty(reported_quantity),
                    "saleable_qty": _qty(saleable_quantity),
                    "deviation_qty": _qty(yield_deviation),
                    "confirmed": True,
                    "reason": deviation_reason,
                    "actor": str(actor or ""),
                }

            # Rendeu menos que o encomendado: a verdade entra, mas nunca calada.
            # Sem a confirmação do impacto exato (os mesmos pedidos e números), a
            # tentativa volta com a pergunta. ``force`` continua sendo só sobre
            # insumo; a confirmação do lote curto é um gesto à parte.
            order_shortfall_context = _confirmed_order_shortfall(
                _locked_work_order_order_shortage(
                    work_order,
                    candidate_work_orders=locked_output_work_orders,
                    requested_quantity=saleable_quantity,
                ),
                approved_short_lot,
                actor=actor,
            )
            _refuse_finish_below_delivered(work_order, saleable_quantity)

            missing = check_finish_materials(work_order)
            already_out = _ingredients_already_out(work_order)
            current_shortage = (
                ProductionStockShortError(work_order_ref=work_order.ref, missing=missing, already_out=already_out)
                if missing or already_out
                else None
            )
            if already_out and not missing:
                if approved_material_shortage != production_shortage_snapshot(current_shortage):
                    raise current_shortage
            elif force:
                _require_approved_shortage_snapshot(
                    approved_shortage,
                    current_shortage,
                )
            if missing and not force:
                raise current_shortage
            if missing and not str(override_reason or "").strip():
                raise ProductionError("Justificativa é obrigatória para forçar uma falta.")

            if missing:
                # The stock receiver runs synchronously inside finish and must
                # see the exact approved deficit. The outer atomic rolls this
                # event back if finish fails; the locked rev lets us record the
                # authoritative post-mutation revision before the signal fires.
                _record_shortage_override(
                    work_order_ref=work_order.ref,
                    action=override_action,
                    reason=override_reason,
                    actor=actor,
                    authorized_by=authorized_by,
                    client_key=idempotency_key,
                    impact={
                        "kind": "material_shortage",
                        "missing": [
                            {
                                "sku": item.sku,
                                "needed": str(item.needed),
                                "available": str(item.available),
                                "shortage": str(item.shortage),
                            }
                            for item in missing
                        ],
                    },
                    resulting_rev=work_order.rev + 1,
                )
            _record_another_dough(work_order, already_out, actor=actor, action=override_action)
            _abandon_open_oven_run(
                work_order,
                actor=actor,
                transition="finish",
                reason="work_order_finished",
            )
            outcome_context = {
                "committed_order_refs": list((work_order.meta or {}).get("committed_order_refs") or ()),
                **(
                    {
                        "production_outcome": {
                            "kind": "total_loss",
                            "saleable_qty": "0",
                            "loss_qty": _qty(reported_quantity),
                        }
                    }
                    if saleable_quantity == 0
                    else {}
                ),
                **({"yield_deviation": deviation_context} if deviation_context is not None else {}),
                **({"order_shortfall": order_shortfall_context} if order_shortfall_context is not None else {}),
            }
            result = production_core.finish_work_order(
                work_order_id=work_order_id,
                quantity=quantity,
                actor=actor,
                finished_items=finished_items,
                wasted_items=wasted_items,
                idempotency_key=finish_key,
                expected_rev=expected_rev,
                event_context=outcome_context,
            )
            # A falta confirmada não vira aviso de que a produção falhou: o lote
            # fechou. Fica o ``SHORTAGE_OVERRIDDEN`` acima e, se a baixa saiu menor
            # que a ficha, o ``production_stock_shortfall`` que pede a contagem.
            _record_batch_traceability(work_order_id=work_order_id)
    except WorkOrder.DoesNotExist:
        raise ProductionNotFound(
            "Ordem de produção não encontrada.",
            resource="work_order",
            identifier=str(work_order_id),
        ) from None
    except Exception as exc:
        logger.debug("production_finish_failed", exc_info=True)
        if isinstance(exc, ProductionBatchTraceabilityError):
            try:
                from shopman.shop.handlers.production_alerts import (
                    create_batch_traceability_alert,
                )

                create_batch_traceability_alert(
                    work_order_ref=exc.work_order_ref,
                    output_sku=exc.output_sku,
                    error=str(exc.cause) or type(exc.cause).__name__,
                )
            except Exception:
                logger.warning(
                    "production_batch_traceability_alert_failed work_order_id=%s",
                    work_order_id,
                    exc_info=True,
                )
        if _looks_like_stock_error(exc):
            _create_stock_short_alert(work_order_id=work_order_id, error=str(exc))
        translated = _operator_error(exc)
        raise translated from (None if translated is exc else exc)
    return result


def _lock_output_work_orders(work_order_id):
    """Lock an output-SKU aggregate in the shared PK order."""
    from shopman.craftsman.models import WorkOrder

    target_snapshot = WorkOrder.objects.only("output_sku").get(pk=work_order_id)
    locked = list(
        WorkOrder.objects.select_for_update()
        .select_related("recipe")
        .prefetch_related("recipe__items", "events")
        .filter(output_sku=target_snapshot.output_sku)
        .order_by("pk")
    )
    target = next(
        (candidate for candidate in locked if candidate.pk == target_snapshot.pk),
        None,
    )
    if target is None:
        raise WorkOrder.DoesNotExist
    return target, locked


def _production_demand(orders, sku: str) -> tuple[Decimal, tuple[tuple[str, Decimal], ...]]:
    """O que a produção deve a estes pedidos neste SKU (P1-03).

    Conta o pedido vigente (o editado pede o que vale agora, não as linhas seladas)
    menos o que já está na prateleira, a mesma conta do alocador. O pedido servido
    da vitrine não trava o lote.
    """
    from shopman.shop.handlers.production_order_sync import (
        _production_quantity,
        _shelf_quantities,
    )

    shelf = _shelf_quantities(orders)
    lines = tuple(
        (order.ref, quantity) for order in orders if (quantity := _production_quantity(order, sku, shelf)) > 0
    )
    return sum((quantity for _, quantity in lines), Decimal("0")), lines


def _locked_work_order_order_shortage(
    work_order,
    *,
    candidate_work_orders,
    requested_quantity: Decimal,
) -> ProductionOrderShortError | None:
    """Lock and validate active order demand before a terminal finish.

    WorkOrder is already locked by the caller, so this preserves the global
    WorkOrder → Order lock order used by the reconciliation bridge.
    """
    from shopman.orderman.models import Order

    from shopman.shop.handlers.production_order_sync import (
        ACTIVE_ORDER_STATUSES,
        _adjusted_active_order_ids,
        _allocate_pending_links,
        _match_strategy,
    )
    from shopman.shop.services import order_composition

    order_ids = set(
        Order.objects.filter(
            status__in=ACTIVE_ORDER_STATUSES,
            items__sku=work_order.output_sku,
        )
        .values_list("pk", flat=True)
        .distinct()
    ) | _adjusted_active_order_ids([work_order.output_sku])
    orders = list(
        Order.objects.select_for_update()
        .filter(pk__in=order_ids, status__in=ACTIVE_ORDER_STATUSES)
        .prefetch_related("items")
        .order_by("pk")
    )
    open_work_orders = [
        candidate
        for candidate in candidate_work_orders
        if candidate.status in (candidate.Status.PLANNED, candidate.Status.STARTED)
    ]
    desired_orders_by_work_order, desired_work_orders_by_order = _allocate_pending_links(
        orders=orders,
        pending_work_orders=open_work_orders,
        all_work_orders=candidate_work_orders,
        strategy=_match_strategy(),
        # Discover the demand owned by this exact target independently of its
        # submitted output. Otherwise a too-small WO is skipped by the
        # allocator and the shortage guard fails open precisely when needed.
        operational_quantities={work_order.ref: Decimal("1e30")},
        preserve_existing=True,
        preferred_work_order_ref=work_order.ref,
        # Com capacidade sem fim, o lote mede só as encomendas da própria data (#3682).
        date_bound_work_order_refs=frozenset({work_order.ref}),
    )
    covered_orders = [order for order in orders if work_order.ref in desired_work_orders_by_order.get(order.ref, ())]

    required, lines = _production_demand(covered_orders, work_order.output_sku)
    if requested_quantity >= required:
        _persist_locked_order_bindings(
            work_orders=open_work_orders,
            candidate_work_orders=candidate_work_orders,
            orders=orders,
            desired_orders_by_work_order=desired_orders_by_work_order,
            desired_work_orders_by_order=desired_work_orders_by_order,
        )
        return None
    return ProductionOrderShortError(
        work_order_ref=work_order.ref,
        required=required,
        requested=requested_quantity,
        order_refs=tuple(ref for ref, _ in lines),
        allow_override=False,
        confirmable=True,
        orders=lines,
        order_lines=tuple(
            sorted(
                (order.ref, str(item.line_id), _qty(item.qty))
                for order in covered_orders
                for item in order_composition.effective_items(order)
                if item.sku == work_order.output_sku
            )
        ),
    )


def _confirmed_order_shortfall(
    shortage: ProductionOrderShortError | None,
    approved: dict | None,
    *,
    actor: str,
) -> dict | None:
    """O fato do lote curto, quando a pessoa confirmou exatamente este impacto.

    Sem falta, nada. Com falta e sem confirmação (ou confirmada para outro impacto:
    outro pedido entrou, a conta mudou), a recusa volta com a pergunta nova.
    """
    if shortage is None:
        return None
    if approved is None or approved != production_shortage_snapshot(shortage):
        raise shortage
    return {
        "required_qty": _qty(shortage.required),
        "saleable_qty": _qty(shortage.requested),
        "short_qty": _qty(max(Decimal("0"), shortage.required - shortage.requested)),
        "orders": [{"ref": ref, "qty": _qty(quantity)} for ref, quantity in shortage.orders],
        "confirmed_by": str(actor or ""),
    }


def _persist_locked_order_bindings(
    *,
    work_orders,
    candidate_work_orders,
    orders,
    desired_orders_by_work_order,
    desired_work_orders_by_order,
) -> None:
    """Persist the complete SKU allocation before a lossy callback can run.

    The caller owns WorkOrder → Order locks.  Writing both denormalized sides
    here makes the allocation recoverable when either post-commit receiver is
    unavailable; a FINISHED work order then remains an authoritative lineage
    witness for the global reconciler.
    """
    from shopman.shop.handlers.production_order_sync import (
        ORDER_AWAITING_WO_REFS_KEY,
        WORK_ORDER_COMMITTED_ORDER_REFS_KEY,
    )

    for work_order in work_orders:
        meta = {**(work_order.meta or {})}
        current_order_refs = list(meta.get(WORK_ORDER_COMMITTED_ORDER_REFS_KEY) or ())
        # Open-WO refs are an allocation snapshot, not immutable history.
        updated_order_refs = list(dict.fromkeys(desired_orders_by_work_order.get(work_order.ref, ())))
        if updated_order_refs == current_order_refs:
            continue
        if updated_order_refs:
            meta[WORK_ORDER_COMMITTED_ORDER_REFS_KEY] = updated_order_refs
        else:
            meta.pop(WORK_ORDER_COMMITTED_ORDER_REFS_KEY, None)
        work_order.meta = meta
        work_order.save(update_fields=["meta", "updated_at"])

    candidate_refs = {candidate.ref for candidate in candidate_work_orders}
    for order in orders:
        data = {**(order.data or {})}
        current_work_order_refs = list(data.get(ORDER_AWAITING_WO_REFS_KEY) or ())
        # Preserve allocations for other SKUs, but replace this entire SKU's
        # candidate set so one order cannot remain owned by two output WOs.
        updated_work_order_refs = list(
            dict.fromkeys(
                [
                    *(ref for ref in current_work_order_refs if ref not in candidate_refs),
                    *desired_work_orders_by_order.get(order.ref, ()),
                ]
            )
        )
        if updated_work_order_refs == current_work_order_refs:
            continue
        if updated_work_order_refs:
            data[ORDER_AWAITING_WO_REFS_KEY] = updated_work_order_refs
        else:
            data.pop(ORDER_AWAITING_WO_REFS_KEY, None)
        order.data = data
        order.save(update_fields=["data", "updated_at"])


def _override_identity(override_reason: str, authorized_by: str = "") -> str:
    """Quem respondeu pela falta, na forma única que se grava e se procura.

    Assinada com PIN, a resposta é a pessoa: o texto que a tela manda é ignorado, e o nome
    de exibição pode mudar. Sem PIN, é o motivo que o próprio operador escreveu.
    """
    return f"pin:{authorized_by}" if authorized_by else str(override_reason or "").strip()


def _finish_idempotency_key(
    work_order,
    *,
    quantity,
    quality: str,
    partition,
    force: bool,
    override_reason: str,
    yield_deviation_confirmed: bool,
    yield_deviation_reason: str,
    client_key: str | None = None,
    authorized_by: str = "",
) -> str:
    """Chave estável do fechamento: mesma fornada, mesmo resultado, mesma chave.

    O core devolve a WO existente quando a chave se repete, então o retry do
    operador depois de um erro que veio DEPOIS do commit para de morrer em
    ``TERMINAL_STATUS`` — o hazard em que um receiver posterior estoura e a
    fornada fica correta no banco e impossível de fechar na tela.

    A chave sai do request canônico antes de consultar catálogos mutáveis. Isso
    permite replay mesmo se o grau padrão mudar ou uma opção for desativada
    depois do commit. Reusar a tentativa com outro request gera outra chave e
    cai no conflito terminal, nunca num replay silencioso.

    Derivada no servidor, sem contrato novo com a superfície: o quiosque
    reenvia o mesmo POST e a chave cai igual sozinha.
    """
    import hashlib
    import json

    payload = json.dumps(
        {
            "work_order": work_order.pk,
            # Na forma do recibo do avulso: "1000" e "1000.000" são a mesma contagem.
            "quantity": _qty(Decimal(str(quantity))),
            "quality": str(quality or "").strip().lower(),
            "partition": partition,
            "force": force,
            "override_reason": _override_identity(override_reason, authorized_by),
            "yield_deviation_confirmed": yield_deviation_confirmed is True,
            "yield_deviation_reason": str(yield_deviation_reason or "").strip(),
        },
        sort_keys=True,
        default=str,
    )
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]
    attempt = str(client_key or "").strip()
    if attempt:
        return f"production.finish:{work_order.pk}:{attempt}:{digest}"
    return f"production.finish:{work_order.pk}:{digest}"


def _mutation_idempotency_key(
    action: str,
    work_order_id,
    client_key: str | None,
) -> str | None:
    attempt = str(client_key or "").strip()
    if not attempt:
        return None
    return f"production.{action}:{work_order_id}:{attempt}"


def _csv_safe(value) -> str:
    """Neutraliza injeção de fórmula no CSV do relatório.

    Só o campo textual passa por aqui — número entra formatado e não é tocado.
    A regra (gatilhos, exceção de número puro) vive em
    ``shopman.utils.spreadsheet``, compartilhada com o cofre de backup.
    """
    return escape_cell("" if value is None else str(value))


class _StreamingCSVBuffer:
    def write(self, value: str) -> str:
        return value


class ProductionReportExportLimitExceeded(RuntimeError):
    """The requested synchronous export exceeds its configured safe bound."""

    def __init__(self, *, limit: str, maximum: int):
        self.limit = limit
        self.maximum = maximum
        super().__init__(f"production report export exceeds {limit} limit ({maximum})")


class ProductionReportChangedDuringExport(RuntimeError):
    """The report changed while its temporary export file was prepared."""


def _report_export_limit(setting_name: str, default: int) -> int:
    value = int(getattr(settings, setting_name, default))
    return value if value > 0 else default


def iter_reports_csv(report_kind: str, filters: dict | None = None):
    """Yield CSV chunks for the bounded, pre-response preparation step."""
    from shopman.backstage.projections.production import iter_production_report_rows

    requested = dict(filters or {})
    kind = report_kind if report_kind in {"history", "operator_productivity", "recipe_waste", "quality"} else "history"
    requested["report_kind"] = kind
    rows = iter_production_report_rows(requested, sort=str(requested.get("sort") or "default"))
    writer = csv.writer(_StreamingCSVBuffer())
    yield "\ufeff"

    if kind == "operator_productivity":
        yield writer.writerow(
            [
                "Operador",
                "Nome",
                "Lotes finalizados",
                "Qtd realizada",
                "Aproveitamento médio",
                "Tempo médio (min)",
            ]
        )
        for row in rows:
            yield writer.writerow(
                [
                    _csv_safe(row.operator_ref),
                    _csv_safe(row.operator_name),
                    row.wo_count,
                    row.qty_total,
                    row.yield_avg,
                    row.duration_avg_minutes,
                ]
            )
    elif kind == "quality":
        # Sem este ramo o "quality" caía no else e exportava o HISTÓRICO —
        # o gestor baixava a tabela errada com o nome certo.
        yield writer.writerow(
            [
                "Receita",
                "Nome",
                "Grau",
                "Defeito",
                "Qtd",
                "% da receita",
            ]
        )
        for row in rows:
            yield writer.writerow(
                [
                    _csv_safe(row.recipe_ref),
                    _csv_safe(row.recipe_name),
                    _csv_safe(row.grade_label),
                    _csv_safe(row.defect_label),
                    row.quantity,
                    row.share,
                ]
            )
    elif kind == "recipe_waste":
        yield writer.writerow(
            [
                "Receita",
                "Nome",
                "Lotes",
                "Unidade",
                "Perda total",
                "Perda declarada",
                "Rendeu menos",
                "Aproveitamento médio",
                "Utilização capacidade",
            ]
        )
        for row in rows:
            yield writer.writerow(
                [
                    _csv_safe(row.recipe_ref),
                    _csv_safe(row.recipe_name),
                    row.wo_count,
                    _csv_safe(row.unit_label),
                    row.loss_total,
                    _csv_safe(row.loss_declared_display),
                    _csv_safe(row.loss_shortfall_display),
                    row.yield_avg,
                    row.capacity_utilization,
                ]
            )
    else:
        yield writer.writerow(
            [
                "Lote",
                "Data",
                "Receita",
                "Nome da receita",
                "Posição",
                "Unidade",
                "Qtd planejada",
                "Qtd prevista",
                "Previsto assumido",
                "Qtd realizada",
                "Perda",
                "Perda declarada",
                "Rendeu menos",
                "Rendeu mais",
                "Causas",
                "Aproveitamento",
                "Finalizado por",
                "Em produção desde",
                "Finalizada em",
                "Duração (min)",
            ]
        )
        for row in rows:
            yield writer.writerow(
                [
                    _csv_safe(row.ref),
                    _csv_safe(row.date),
                    _csv_safe(row.recipe_ref),
                    _csv_safe(row.recipe_name),
                    _csv_safe(row.position_ref),
                    _csv_safe(row.unit_label),
                    row.qty_planned,
                    row.qty_started,
                    "sim" if row.started_assumed else "",
                    row.qty_finished,
                    row.qty_loss,
                    row.loss_declared,
                    row.loss_shortfall,
                    row.loss_overshoot,
                    _csv_safe(
                        "; ".join(
                            f"{part.kind_label} {part.quantity_display}: {part.cause}, {part.who} {part.at}".strip()
                            for part in row.loss_parts
                        )
                    ),
                    row.yield_rate,
                    _csv_safe(row.operator_name or row.operator_ref),
                    _csv_safe(row.started_at),
                    _csv_safe(row.finished_at),
                    row.duration_minutes,
                ]
            )


def prepare_reports_csv(report_kind: str, filters: dict | None = None):
    """Build a bounded, revision-consistent file before response headers exist."""

    from shopman.backstage.projections.production import production_report_revision

    requested = dict(filters or {})
    requested["report_kind"] = report_kind
    max_rows = _report_export_limit("SHOPMAN_PRODUCTION_REPORT_EXPORT_MAX_ROWS", 50_000)
    max_bytes = _report_export_limit("SHOPMAN_PRODUCTION_REPORT_EXPORT_MAX_BYTES", 20 * 1024 * 1024)
    spool_bytes = min(
        max_bytes,
        _report_export_limit("SHOPMAN_PRODUCTION_REPORT_EXPORT_SPOOL_BYTES", 1024 * 1024),
    )
    revision = production_report_revision(requested)
    prepared = tempfile.SpooledTemporaryFile(max_size=spool_bytes, mode="w+b")
    byte_count = 0
    row_count = 0
    try:
        for index, chunk in enumerate(iter_reports_csv(report_kind, requested)):
            encoded = chunk.encode("utf-8")
            byte_count += len(encoded)
            if byte_count > max_bytes:
                raise ProductionReportExportLimitExceeded(limit="bytes", maximum=max_bytes)
            if index >= 2:
                row_count += 1
                if row_count > max_rows:
                    raise ProductionReportExportLimitExceeded(limit="rows", maximum=max_rows)
            prepared.write(encoded)
        if revision != production_report_revision(requested):
            raise ProductionReportChangedDuringExport
        prepared.seek(0)
        return prepared
    except Exception:
        prepared.close()
        raise


def export_reports_csv(report_kind: str, filters: dict | None = None) -> bytes:
    """Compatibility helper for callers that explicitly require CSV bytes."""

    prepared = prepare_reports_csv(report_kind, filters)
    try:
        return prepared.read()
    finally:
        prepared.close()


def _committed_holds_refusal(
    *,
    recipe_id,
    quantity,
    target_date_value,
    position_ref: str,
    work_order_id=None,
    create_new: bool = False,
    linked: ProductionOrderShortError | None = None,
) -> ProductionOrderShortError | None:
    """A recusa que o Core daria ao ajustar este lote (``COMMITTED_HOLDS``), antes dele.

    Mesma conta do Core (``scheduling._validate_committed_holds``): o lote planejado
    que esta célula ajusta não pode ficar abaixo do que o ``DEMAND_BACKEND`` diz que
    está encomendado para o produto e o dia. Não muda a regra: só a diz antes, em
    português, e sem a oferta de forçar (o Core não aceita força aqui).
    """
    from django.utils.module_loading import import_string
    from shopman.craftsman.conf import get_setting
    from shopman.craftsman.models import WorkOrder

    requested = Decimal(str(quantity or "0"))
    if create_new or requested <= 0:
        return None
    backend_path = get_setting("DEMAND_BACKEND")
    if not backend_path:
        return None
    planned = list(
        WorkOrder.objects.filter(
            recipe_id=recipe_id,
            target_date=date.fromisoformat(str(target_date_value)),
            position_ref=position_ref,
            status=WorkOrder.Status.PLANNED,
        ).order_by("created_at", "pk")
    )
    if work_order_id not in (None, ""):
        target = next((wo for wo in planned if str(wo.pk) == str(work_order_id)), None)
    else:
        target = planned[0] if len(planned) == 1 else None
    if target is None:
        return None
    try:
        committed = Decimal(str(import_string(backend_path)().committed(target.output_sku, target.target_date)))
    except Exception:  # silêncio-deliberado: o Core decide sozinho se a leitura falhar
        logger.warning("production.committed_holds_probe_failed work_order=%s", target.ref, exc_info=True)
        return None
    if requested >= committed:
        return None
    return ProductionOrderShortError(
        work_order_ref=target.ref,
        required=committed,
        requested=requested,
        order_refs=linked.order_refs if linked else (),
        orders=linked.orders if linked else (),
        allow_override=False,
        message=_committed_holds_message(committed),
    )


def _check_linked_order_coverage(
    *,
    recipe_id,
    quantity,
    target_date_value,
    position_ref: str,
    operator_ref: str,
    work_order_id=None,
    create_new: bool = False,
) -> ProductionOrderShortError | None:
    try:
        from types import SimpleNamespace

        from shopman.craftsman.models import Recipe, WorkOrder
        from shopman.orderman.models import Order

        from shopman.shop.handlers.production_order_sync import (
            ACTIVE_ORDER_STATUSES,
            _adjusted_active_order_ids,
            _allocate_pending_links,
            _match_strategy,
        )

        recipe = Recipe.objects.get(pk=recipe_id)
        requested = Decimal(str(quantity or "0"))
        target_date = date.fromisoformat(str(target_date_value))
        resolved_position = str(position_ref or "").strip()
        if not resolved_position:
            from shopman.stockman.models import Position

            resolved_position = Position.objects.filter(is_default=True).values_list("ref", flat=True).first() or ""
        all_work_orders = list(
            WorkOrder.objects.select_for_update()
            .prefetch_related("events")
            .filter(output_sku=recipe.output_sku)
            .order_by("pk")
        )
        open_work_orders = [
            work_order
            for work_order in all_work_orders
            if work_order.status in (WorkOrder.Status.PLANNED, WorkOrder.Status.STARTED)
        ]
        work_orders = sorted(
            (
                work_order
                for work_order in open_work_orders
                if work_order.recipe_id == recipe.pk
                and work_order.target_date == target_date
                and work_order.position_ref == resolved_position
                and work_order.status == WorkOrder.Status.PLANNED
            ),
            key=lambda work_order: (work_order.created_at, work_order.pk),
        )
        if not create_new and len(work_orders) > 1 and work_order_id in (None, ""):
            raise ProductionConflict(
                "Há mais de um lote nesta célula; selecione a referência exata.",
                data={
                    "expected_rev": None,
                    "current_rev": None,
                    "cause": "ambiguous_work_order",
                    "candidates": [work_order.ref for work_order in work_orders],
                },
            )
        order_ids = set(
            Order.objects.filter(
                status__in=ACTIVE_ORDER_STATUSES,
                items__sku=recipe.output_sku,
            )
            .values_list("pk", flat=True)
            .distinct()
        ) | _adjusted_active_order_ids([recipe.output_sku])
        active_orders = list(
            Order.objects.select_for_update()
            .filter(
                pk__in=order_ids,
                status__in=ACTIVE_ORDER_STATUSES,
            )
            .prefetch_related("items")
            .order_by("pk")
        )
        hypothetical = None
        candidates = list(open_work_orders)
        target_work_order = next(
            (work_order for work_order in work_orders if str(work_order.pk) == str(work_order_id)),
            None,
        )
        if work_order_id not in (None, "") and target_work_order is None:
            raise ProductionConflict(
                "O lote selecionado não pertence mais a esta célula.",
                data={
                    "expected_rev": None,
                    "current_rev": None,
                    "cause": "stale_work_order_selection",
                    "candidates": [work_order.ref for work_order in work_orders],
                },
            )
        if not create_new and target_work_order is None and len(work_orders) == 1:
            target_work_order = work_orders[0]
        if (create_new or not work_orders) and requested > 0:
            hypothetical = SimpleNamespace(
                ref="",
                output_sku=recipe.output_sku,
                quantity=requested,
                status=WorkOrder.Status.PLANNED,
                meta={},
                target_date=target_date,
                created_at=timezone.now(),
                pk=max((work_order.pk for work_order in all_work_orders), default=0) + 1,
            )
            candidates.append(hypothetical)
            target_work_order = hypothetical

        if target_work_order is None:
            return None

        # Discover which demand this target owns with effectively unbounded
        # capacity, while every other WO keeps its real remaining capacity.
        # Comparing that demand with ``requested`` catches reductions such as
        # A10/B10 + O1=8/O2=8 where B→7 used to escape the guard.
        _, desired_work_orders_by_order = _allocate_pending_links(
            orders=active_orders,
            pending_work_orders=candidates,
            all_work_orders=all_work_orders,
            strategy=_match_strategy(),
            operational_quantities={target_work_order.ref: Decimal("1e30")},
            preserve_existing=True,
            preferred_work_order_ref=target_work_order.ref,
            date_bound_work_order_refs=frozenset({target_work_order.ref}),
        )
        covered_orders = [
            order for order in active_orders if target_work_order.ref in desired_work_orders_by_order.get(order.ref, ())
        ]
        required, lines = _production_demand(covered_orders, recipe.output_sku)
        active_refs = tuple(ref for ref, _ in lines)
        if not active_refs:
            return None
        if requested < required:
            return ProductionOrderShortError(
                work_order_ref=target_work_order.ref,
                required=required,
                requested=requested,
                order_refs=active_refs,
                orders=lines,
                # Só a trava dos pedidos ligados (o Core aceitaria): quem tem a
                # permissão ainda pode salvar abaixo, com justificativa.
                message=(
                    f"Há {_qty(required)} un. encomendadas neste lote. "
                    "Para planejar menos, é preciso justificar."
                ),
            )
        return None
    except ProductionError:
        raise
    # Cobertura de pedidos é um guardrail de integridade: falha técnica na
    # validação não é evidência de cobertura suficiente, portanto o planejamento
    # falha fechado em qualquer modo.
    except Exception as exc:
        raise ProductionError(
            "Não foi possível validar os pedidos vinculados; o planejamento não foi alterado."
        ) from exc


def _record_shortage_override(
    *,
    work_order_ref: str,
    action: str,
    reason: str,
    actor: str,
    client_key: str | None,
    impact: dict,
    resulting_rev: int | None = None,
    authorized_by: str = "",
) -> None:
    """Append the accepted override and its impact in the locked transaction."""
    from django.db import transaction
    from shopman.craftsman.models import WorkOrder, WorkOrderEvent
    from shopman.craftsman.services.execution import CraftExecution

    normalized_reason = str(reason or "").strip()
    if not normalized_reason:
        raise ProductionError("Justificativa é obrigatória para forçar uma falta.")

    work_order = WorkOrder.objects.select_for_update().get(ref=work_order_ref)
    attempt = str(client_key or "").strip()
    event_key = f"production.shortage-override:{action}:{work_order.pk}:{attempt}" if attempt else None
    if event_key and WorkOrderEvent.objects.filter(idempotency_key=event_key).exists():
        return

    CraftExecution.record_event(
        work_order,
        kind=WorkOrderEvent.Kind.SHORTAGE_OVERRIDDEN,
        payload={
            "action": action,
            "reason": normalized_reason,
            "impact": impact,
            "work_order_rev": (work_order.rev if resulting_rev is None else resulting_rev),
            **({"authorized_by": authorized_by} if authorized_by else {}),
        },
        actor=actor,
        idempotency_key=event_key,
    )
    transaction.on_commit(
        lambda: logger.warning(
            "production_shortage_override",
            extra={
                "production_action": action,
                "production_actor": actor,
                "production_reason": normalized_reason,
                "production_work_order": work_order_ref,
                "production_impact": impact,
                "production_authorized_by": authorized_by,
            },
        )
    )


def _ingredients_already_out(work_order) -> IngredientsAlreadyOut | None:
    """O que já saiu deste preparo pela ficha de um lote fechado nas últimas 24 horas.

    A marca é ``WorkOrderItem.meta["from_preparos"]``, da linha de consumo. Quem já respondeu
    que é outra massa não é perguntado de novo neste lote.
    """
    from shopman.craftsman.models import WorkOrder, WorkOrderItem

    preparo = work_order.output_sku
    if (work_order.meta or {}).get(ANOTHER_DOUGH_KEY):
        return None
    lines = (
        WorkOrderItem.objects.filter(
            kind=WorkOrderItem.Kind.CONSUMPTION,
            meta__from_preparos__has_key=preparo,
            work_order__status=WorkOrder.Status.FINISHED,
            work_order__finished_at__gte=timezone.now() - timedelta(hours=24),
        )
        .select_related("work_order__recipe")
        .order_by("work_order__finished_at", "pk")
    )
    lots, items = {}, {}
    for line in lines:
        lot, key = line.work_order, (line.item_ref, line.unit)
        due = work_order.target_date and work_order.target_date <= timezone.localdate(lot.finished_at)
        if due and work_order.created_at and work_order.created_at <= lot.finished_at:
            continue  # este lote já contava como massa quando o outro fechou: a ficha cobriu o que faltava além dele
        lots[lot.ref] = (lot.ref, lot.recipe.name, lot.finished_at)
        items[key] = items.get(key, Decimal("0")) + Decimal(line.meta["from_preparos"][preparo])
    if not lots:
        return None
    return IngredientsAlreadyOut(
        name=work_order.recipe.name,
        lots=tuple(lots.values()),
        items=tuple((sku, quantity, unit) for (sku, unit), quantity in sorted(items.items())),
    )


def _ask_before_planning(recipe, quantity) -> None:
    """O lote avulso pergunta antes de existir: "é a mesma massa" não deixa lote planejado para trás.

    Com falta junto, quem mostra as duas coisas é o fechamento, no caminho da falta.
    """
    from shopman.craftsman.models import WorkOrder

    draft = WorkOrder(recipe=recipe, output_sku=recipe.output_sku, quantity=quantity)
    already_out = _ingredients_already_out(draft)
    if already_out and not check_start_materials(draft, quantity):
        raise ProductionStockShortError(work_order_ref="", missing=[], already_out=already_out)


def _record_another_dough(work_order, already_out, *, actor: str, action: str) -> None:
    """O fato de quem seguiu: quem, quando, em que gesto e o que já tinha saído."""
    if already_out is None:
        return
    work_order.meta = {
        **(work_order.meta or {}),
        ANOTHER_DOUGH_KEY: {
            **already_out.fact(), "action": action, "by": str(actor or ""), "at": timezone.now().isoformat(),
        },
    }
    work_order.save(update_fields=["meta", "updated_at"])


def _looks_like_stock_error(exc: Exception) -> bool:
    lower = str(exc).lower()
    return any(token in lower for token in ("estoque", "stock", "insuficiente", "inventory"))


def _create_stock_short_alert(*, work_order_id, error: str) -> None:
    try:
        from shopman.shop.handlers.production_alerts import create_stock_short_alert

        work_order = _get_work_order(work_order_id)
        create_stock_short_alert(
            work_order_ref=work_order.ref,
            output_sku=work_order.output_sku,
            error=error,
        )
    except Exception:
        logger.warning("production_stock_short_alert_failed work_order_id=%s", work_order_id, exc_info=True)


def check_finish_materials(work_order) -> list[MissingMaterial]:
    """Validate materials needed to finish a specific WorkOrder.

    Active guardrail when INVENTORY_BACKEND is configured (Buyman WP-B5b): returns
    the missing ingredients so apply_finish() can block (or alert with force=True).
    Returns [] when no backend is configured (standalone). Ingredients carry real
    Stockman stock via the seed.
    """
    return _missing_materials(work_order, lock=True)


def check_start_materials(work_order, quantity) -> list[MissingMaterial]:
    """A mesma conferência, antes de abrir, pela quantidade que vai abrir (WP-F11).

    O lote planejado ainda não tem ``started_qty``; a abertura confere o que o
    padeiro confirmou, pela mesma régua (bruta) da baixa no fechamento.
    """
    return _missing_materials(work_order, quantity=Decimal(str(quantity)))


def _missing_materials(work_order, *, quantity: Decimal | None = None, lock: bool = False) -> list[MissingMaterial]:
    """O que falta para o lote, pela conta do consumo (``shop/services/production_needs``).

    A massa que não está em estoque conta pelos insumos da ficha dela: a recusa diz
    "farinha", não "massa". O preparo em estoque já foi medido por quem o consome.
    """
    from shopman.craftsman.protocols.inventory import MaterialNeed

    from shopman.shop.services.production_needs import work_order_needs

    backend_path = _craftsman_setting("INVENTORY_BACKEND")
    if not backend_path:
        return []

    material_needs = [
        MaterialNeed(need.sku, need.quantity, need.unit, position_ref=work_order.position_ref or None)
        for need in work_order_needs(work_order, quantity=quantity, lock=lock)
        if not need.in_stock
    ]
    if not material_needs:
        return []

    try:
        from django.utils.module_loading import import_string

        result = import_string(backend_path)().available(material_needs)
    except Exception as exc:
        # This is an operational writer, not Craftsman's standalone planning
        # API. Once an inventory backend is configured, unavailability is not
        # evidence of sufficient stock and must fail closed in every mode.
        raise ProductionError(f"Falha ao consultar estoque de insumos: {exc}") from exc

    units_by_sku = {need.sku: need.unit for need in material_needs}
    return [
        MissingMaterial(
            sku=status.sku,
            needed=status.needed,
            available=status.available,
            unit=units_by_sku.get(status.sku, ""),
        )
        for status in result.materials
        if not status.sufficient
    ]


def _record_batch_traceability(*, work_order_id, replay: bool = False) -> None:
    """Um ``Batch`` por linha de OUTPUT — N grupos viram N lotes (ADR-017 §5).

    O ``batch_ref`` sai da LINHA (gravado pelo ``resolve_partition``), não de
    fórmula derivada em ``WorkOrder.meta`` — fórmula só admitia um lote por
    ordem, e era por isso que a partição parecia impossível. Grupo com grau de
    desconto grava ``quality_grade_ref`` e ``nonconformity_percent`` (o percentual RESOLVIDO do
    catálogo, congelado no lote: mudar a tabela amanhã não reescreve os lotes
    de ontem) e ``nonconformity_reason`` (somente o label do defeito).

    Falha aqui vira OperatorAlert, não só log: lote não gravado é preço cheio
    indevido e rastreabilidade perdida.
    """
    work_order = _get_work_order(work_order_id)
    snapshot = (work_order.meta or {}).get("_recipe_snapshot") or {}
    recipe_meta = snapshot.get("production") or work_order.recipe.meta or {}

    try:
        from shopman.craftsman.models import WorkOrderItem
        from shopman.stockman.models import Batch

        production_date = work_order.target_date or timezone.localdate()
        shelf_life_days = recipe_meta.get("shelf_life_days")
        expiry_date = None
        if shelf_life_days not in (None, ""):
            expiry_date = production_date + timedelta(days=int(shelf_life_days))

        outputs = WorkOrderItem.objects.filter(work_order=work_order, kind=WorkOrderItem.Kind.OUTPUT).exclude(
            batch_ref=""
        )
        for line in outputs:
            quality_fact = line.meta or {}
            frozen = quality_fact.get("batch_traceability") or {}
            existing = Batch.objects.filter(ref=line.batch_ref).first() if replay and not frozen else None
            if existing is not None:
                # Compatibilidade com lotes finalizados antes do snapshot:
                # no replay, o Batch já persistido é a verdade histórica.
                defaults = {
                    "sku": existing.sku,
                    "production_date": existing.production_date,
                    "expiry_date": existing.expiry_date,
                    "notes": existing.notes,
                    "quality_grade_ref": existing.quality_grade_ref,
                    "nonconformity_percent": existing.nonconformity_percent,
                    "nonconformity_reason": existing.nonconformity_reason,
                }
            elif frozen:
                defaults = _thaw_batch_traceability(frozen)
            else:
                markdown = int(quality_fact.get("quality_markdown_percent") or 0)
                defaults = {
                    "sku": line.item_ref,
                    "production_date": production_date,
                    "expiry_date": expiry_date,
                    "notes": f"Produção {work_order.ref}",
                    "quality_grade_ref": line.quality_grade_ref,
                    "nonconformity_percent": markdown,
                    "nonconformity_reason": str(quality_fact.get("quality_reason") or ""),
                }
            if not frozen:
                line.meta = {
                    **quality_fact,
                    "batch_traceability": _freeze_batch_traceability(defaults),
                }
                line.save(update_fields=["meta"])
            # update_or_create, não get_or_create: a ponte de estoque roda
            # ANTES (signal síncrono dentro do craft.finish) e já cria o lote
            # com produção+validade — o fato de qualidade precisa pousar por
            # cima. O congelamento continua: só o fechamento escreve aqui, e
            # ninguém reescreve depois.
            if replay:
                # Replay só pode reparar ausência. Um Batch existente é fato
                # histórico e jamais é reescrito por uma segunda requisição.
                Batch.objects.get_or_create(ref=line.batch_ref, defaults=defaults)
            else:
                Batch.objects.update_or_create(
                    ref=line.batch_ref,
                    defaults=defaults,
                )
    except Exception as exc:
        logger.warning("production_batch_traceability_failed work_order_id=%s", work_order_id, exc_info=True)
        raise ProductionBatchTraceabilityError(
            work_order_ref=work_order.ref,
            output_sku=work_order.output_sku,
            cause=exc,
        ) from exc


def _freeze_batch_traceability(defaults: dict) -> dict:
    return {key: value.isoformat() if isinstance(value, date) else value for key, value in defaults.items()}


def _thaw_batch_traceability(frozen: dict) -> dict:
    defaults = {**frozen}
    for key in ("production_date", "expiry_date"):
        value = defaults.get(key)
        defaults[key] = date.fromisoformat(value) if value else None
    defaults["nonconformity_percent"] = int(defaults.get("nonconformity_percent") or 0)
    defaults["nonconformity_reason"] = str(defaults.get("nonconformity_reason") or "")
    defaults["quality_grade_ref"] = str(defaults.get("quality_grade_ref") or "")
    return defaults


def _get_work_order(work_order_id):
    from shopman.craftsman.models import WorkOrder

    try:
        return WorkOrder.objects.select_related("recipe").prefetch_related("recipe__items").get(pk=work_order_id)
    except (WorkOrder.DoesNotExist, ValueError, TypeError):
        raise ProductionNotFound(
            "Ordem de produção não encontrada.",
            resource="work_order",
            identifier=str(work_order_id),
        ) from None


def _craftsman_setting(name):
    from shopman.craftsman.conf import get_setting

    return get_setting(name)


def _qty(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.001")).normalize(), "f")
