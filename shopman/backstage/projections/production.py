"""ProductionBoardProjection — read models for the production board (Fase 4).

Translates Craftsman work orders, queue items, and summary into immutable
projections consumed by the headless production API
(``api/v1/backstage/production/*``) that feeds the Produção
(``surfaces/production-nuxt``).

Never imports from ``shopman.backstage.views.*``.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Literal

from django.conf import settings
from django.db.models import Count, Max, Q, Sum
from django.utils import timezone
from shopman.craftsman import craft
from shopman.craftsman.models import ProductionMode, Recipe, RecipeItem, WorkOrder, WorkOrderEvent
from shopman.stockman import Position
from shopman.utils import units
from shopman.utils.formatting import format_clock, format_local
from shopman.utils.units import UnitError

from shopman.backstage.presentation.quantity import join_qty, keep_number_with_unit
from shopman.backstage.presentation.status import order_status_label
from shopman.shop.services.receiving_position import uncounted_material_skus

logger = logging.getLogger(__name__)


# ── Status labels & semantic tones ─────────────────────────────────────
# Rótulo do status da WorkOrder: fonte única nos choices do modelo
# (``WorkOrder.Status``: Planejada · Aberta · Fechada · Cancelada). Esta camada
# só LÊ; redefinir aqui é o que fazia a mesma palavra significar ``started``
# no quadro e ``finished`` no Admin. O tom é apresentação local do quadro.
# (Order status labels come from the copy registry via ``order_status_label``.)

WO_STATUS_LABELS: dict[str, str] = {status.value: str(status.label) for status in WorkOrder.Status}

WO_STATUS_TONES: dict[str, str] = {
    "planned": "info",
    "started": "warning",
    "finished": "success",
    "void": "danger",
}

PRODUCTION_CONTRACT_VERSION = 1


# ── Projections ────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ProductionActionIdempotencyProjection:
    """How the client must identify retries of one projected mutation."""

    required: bool
    key_scope: str


@dataclass(frozen=True)
class ProductionActionConfirmationProjection:
    """Confirmation UX required before dispatching a projected mutation."""

    required: bool
    reason_required: bool
    title: str
    confirm_label: str


@dataclass(frozen=True)
class ProductionActionApprovalRequirementProjection:
    """An additional authority requirement; D1 may extend this contract."""

    capability: str
    approver_must_differ: bool
    reason_required: bool


@dataclass(frozen=True)
class ProductionActionProjection:
    """A server-owned action offered by an operational projection."""

    ref: str
    kind: Literal[
        "plan",
        "start",
        "finish",
        "review_qc",
        "review_qc_batch",
        "correct_qc",
        "quick_finish",
        "void",
        "oven_arm",
        "oven_conclude",
        "acknowledge_alert",
        "open_alert_context",
        "confirm_order",
        "allocate_blind_codes",
        "print_labels",
        "register_old_dough",
        "authorize_formula_deviation",
    ]
    label: str
    priority: int
    enabled: bool
    reason: str
    method: Literal["GET", "POST"]
    href: str
    payload_schema: str
    expected_rev: int | None
    idempotency: ProductionActionIdempotencyProjection
    confirmation: ProductionActionConfirmationProjection
    approval_requirement: ProductionActionApprovalRequirementProjection | None
    source_alert_ref: str | None
    source_alert_effect: Literal["keeps_open", "acknowledges", "resolves"] | None
    proof: str


@dataclass(frozen=True)
class PromisedOrderProjection:
    """Um pedido que conta no prometido de um produto numa data (WP-F08).

    Lido da régua das reservas (plano 4.1): o pedido aberto cujo dia combinado
    é a data, com o que ele reservou (ou tentou reservar) do produto. A Produção
    vê o primeiro nome, a hora e se é retirada ou entrega, nunca valor em
    dinheiro nem telefone. ``customer_first_name`` fica vazio sem nome; a tela
    cai no ``ref``. ``fulfillment_type``: ``pickup`` | ``delivery`` | "".
    """

    ref: str
    customer_first_name: str
    due_time: str  # "09:00"; vazio sem hora marcada
    fulfillment_type: str
    qty: str
    status: str
    status_label: str


@dataclass(frozen=True)
class ProductionPromisedProjection:
    """O prometido de um produto numa data, pela régua das reservas (WP-F08).

    A mesma leitura do PDV (``adapters/stock.planned_on_date``) e as reservas dos
    pedidos abertos da data (``Order.data["hold_ids"]`` e ``hold_gaps``):

    - ``planned_qty``: o lote planejado PARA a data (soma dos saldos da data);
    - ``ordered_qty``: o que os pedidos da data pediram do produto;
    - ``free_qty``: o que do planejado ainda não está preso a reserva nenhuma
      (o "sem encomenda" do PDV; nunca maior que o planejado);
    - ``over_plan_qty``: o encomendado que o plano da data não cobre. Em data
      sem lote é a demanda inteira, o pedido à Produção.

    A sobra de hoje e a vitrine não entram: pão de hoje não lastreia encomenda
    de amanhã (dono, 18/11/2026).
    """

    date: str  # ISO
    planned_qty: str
    ordered_qty: str
    free_qty: str
    over_plan_qty: str
    orders: tuple[PromisedOrderProjection, ...]


@dataclass(frozen=True)
class WorkOrderCardProjection:
    """A single work order card on the production board."""

    pk: int
    ref: str
    #: A revisão que ESTE card leu. O cliente a devolve na mutação, e o core compara
    #: antes de escrever (`_check_rev`). Sem ela, duas bancadas ajustando a mesma
    #: fornada sobre um quadro de sessenta segundos de idade fazem o último POST vencer
    #: — sem 409, sem aviso, e sem ninguém saber que o outro número existiu.
    rev: int
    recipe_pk: int
    recipe_ref: str
    recipe_name: str
    base_usages: tuple[BaseRecipeUsageProjection, ...]
    output_sku: str
    status: str
    status_label: str
    tone: str
    planned_qty: str  # pre-formatted, e.g. "100"
    started_qty: str  # "" if not started
    finished_qty: str  # "" if not finished
    yield_rate: str  # "92%" or ""
    loss: str  # "8" or ""
    operator_ref: str
    position_ref: str
    target_date_display: str
    started_at_display: str
    created_at_display: str
    progress_pct: int
    can_void: bool
    # Nome do posto (forno, bancada) onde o lote foi planejado; vazio sem posto.
    position_name: str = ""
    # Hora em que o lote foi planejado ("15:12"), para "Planejado 15:12".
    created_at_time: str = ""
    # O prometido do produto na data DO LOTE, pela régua das reservas (WP-F08).
    # Vale para o produto na data, não para este lote: dois lotes do mesmo
    # produto no mesmo dia leem o mesmo prometido. None quando nada foi
    # planejado nem encomendado, e no lote cancelado.
    promised: ProductionPromisedProjection | None = None
    # A sugestão vigente quando o lote foi planejado pela última vez (WP-F17), para
    # o "Por quê" dizer "Sugerido 42, planejado 36". Vazio sem sugestão gravada.
    suggested_qty: str = ""


@dataclass(frozen=True)
class ProductionCountsProjection:
    """Aggregate counts for the production board header."""

    total: int
    planned: int
    started: int
    finished: int
    void: int
    planned_qty: str  # total planned quantity
    started_qty: str
    finished_qty: str
    loss_qty: str


@dataclass(frozen=True)
class RecipeOptionProjection:
    """A recipe available for quick production form."""

    pk: int
    ref: str
    #: O nome legível da ficha (``Recipe.name``). Cai no SKU produzido, e só
    #: depois no ref, quando a ficha não tem nome — a linha continua na tela.
    name: str


@dataclass(frozen=True)
class BaseRecipeUsageProjection:
    """How much of a base recipe is used by an output SKU recipe."""

    ref: str
    output_sku: str
    name: str
    quantity_display: str
    per_unit_display: str


@dataclass(frozen=True)
class BaseRecipeOptionProjection:
    """A base recipe available as an operational filter."""

    ref: str
    output_sku: str
    name: str
    count: int


@dataclass(frozen=True)
class PositionOptionProjection:
    """A stock position available for production form."""

    pk: int
    ref: str
    name: str
    is_default: bool


@dataclass(frozen=True)
class SuggestionMaterialShortageProjection:
    """Um insumo que não cobre a sugestão, lido antes de planejar (L3).

    ``fits_quantity`` é quantas unidades do produto ESTE insumo cobre sozinho
    ("Manteiga: dá para 40"). O saldo é o mesmo que o guardrail do fechamento
    lê (``INVENTORY_BACKEND``), contra a sugestão desta linha isolada: dois
    produtos que dividem a manteiga não somam aqui.
    """

    sku: str
    name: str
    missing_display: str
    fits_quantity: str


@dataclass(frozen=True)
class SuggestionDayProjection:
    """Um dia da amostra que sustenta a sugestão, com o desfecho dele."""

    date: str  # ISO
    date_display: str  # "05/09"
    # ``soldout``: acabou antes de fechar; ``leftover``: sobrou; ``ok``: nem um nem outro.
    outcome: Literal["soldout", "leftover", "ok"]
    soldout_at: str  # "10:40" ou ""


@dataclass(frozen=True)
class PlanCarryNoteProjection:
    """O porquê que o B.I. levou a esta linha ("Levar ao plano", ``bi-sobra4`` pino 3).

    Fatos crus do dia lido; a frase ("No sábado 03/10 acabou às 10:40, ~14 vendas
    perdidas") é montada no Planejamento.
    """

    source_day: str
    verdict: str
    made: str
    sold: str
    leftover: str
    soldout_at: str
    lost_estimate: str


@dataclass(frozen=True)
class ProductionSuggestionProjection:
    """A suggested production row from Craftsman demand planning.

    O ``basis`` do ``craft.suggest()`` chega estruturado, para a superfície
    montar a conta sem reinterpretar frase: ``projected + committed + margin =
    quantity`` fecha em unidades inteiras (a margem absorve a segurança, o
    reforço de sexta/sábado e o arredondamento).
    """

    recipe_pk: int
    recipe_ref: str
    recipe_name: str
    base_usages: tuple[BaseRecipeUsageProjection, ...]
    output_sku: str
    quantity: str
    committed: str
    avg_demand: str
    confidence: str
    sample_size: int
    high_demand_applied: bool
    projected: str
    margin: str
    safety_percent: int
    same_weekday: bool
    season_label: str
    soldout_days: int
    waste_percent: int
    waste_discounted: bool
    material_shortages: tuple[SuggestionMaterialShortageProjection, ...] = ()
    fits_quantity: str = ""
    #: Começo de estação: a corrente ainda não tem amostra suficiente e a
    #: conta usou a estação anterior (``season_label``). ``current_season_label``
    #: é a estação da data planejada, a que ainda não tem histórico.
    season_fallback: bool = False
    current_season_label: str = ""
    # Os últimos dias da amostra, do mais antigo ao mais recente (até 4): um ponto
    # por dia no "Por quê" ("acabou às 10:40 em 3 dos últimos 4 sábados").
    recent_days: tuple[SuggestionDayProjection, ...] = ()
    #: O que o B.I. levou a esta linha ("Sobrou ou faltou?" → "Levar ao plano").
    bi_notes: tuple[PlanCarryNoteProjection, ...] = ()


@dataclass(frozen=True)
class ProductionMatrixRowProjection:
    """A high-volume production matrix row grouped by SKU."""

    recipe_pk: int | None
    output_sku: str
    recipe_name: str
    base_usages: tuple[BaseRecipeUsageProjection, ...]
    suggestion: ProductionSuggestionProjection | None
    planned_orders: tuple[WorkOrderCardProjection, ...]
    started_orders: tuple[WorkOrderCardProjection, ...]
    finished_orders: tuple[WorkOrderCardProjection, ...]
    planned_qty: str
    started_qty: str
    finished_qty: str
    loss_qty: str
    # Unidade do que a linha produz (``un``, ``g``, ``kg``...): base medida em
    # gramas não se lê como peça ("1.230,77 g", não "1230.77").
    output_unit: str = ""
    # O prometido do produto na data do quadro (WP-F08), inclusive sem lote:
    # a encomenda para data sem plano aparece aqui como ``over_plan_qty``.
    # None quando a data não tem plano nem pedido do produto.
    promised: ProductionPromisedProjection | None = None


@dataclass(frozen=True)
class ProductionMatrixGroupRowProjection:
    """A matrix row within a base recipe group."""

    row: ProductionMatrixRowProjection
    usage: BaseRecipeUsageProjection | None


@dataclass(frozen=True)
class ProductionMatrixGroupProjection:
    """A group of production matrix rows that share a base recipe."""

    ref: str
    output_sku: str
    name: str
    rows: tuple[ProductionMatrixGroupRowProjection, ...]


@dataclass(frozen=True)
class ProductionWeighingIngredientProjection:
    """One ingredient line for a thermal weighing ticket."""

    sku: str
    name: str
    quantity_display: str
    target_display: str
    # Ajuda de contagem derivada do cadastro canônico (ex.: ``≈ 7 ovos``).
    # O alvo operacional continua sendo o peso; vazio significa "não há uma
    # equivalência segura", nunca erro a ser resolvido pelo operador.
    annotation: str
    is_subrecipe: bool
    theoretical_g: str | None
    target_g: str | None
    rounding_delta_g: str | None
    accepted_min_g: str | None
    accepted_max_g: str | None


@dataclass(frozen=True)
class ProductionWeighingTableRowProjection:
    """Closed printable row contract for one weighing ingredient."""

    cols: tuple[str, ...]


@dataclass(frozen=True)
class ProductionWeighingTableProjection:
    """Versioned table contract shared with the thermal renderer."""

    contract_version: int
    headers: tuple[str, ...]
    rows: tuple[ProductionWeighingTableRowProjection, ...]


@dataclass(frozen=True)
class ProductionWeighingTicketProjection:
    """A printable weighing ticket for one recipe/base recipe."""

    ticket_ref: str
    recipe_ref: str
    output_sku: str
    name: str
    output_quantity_display: str
    dough_weight_display: str
    # Total mass of the scaled ingredients.  This is a display fact only: the
    # recipe/work-order accounting units remain untouched.
    total_weight_display: str
    theoretical_total_g: str | None
    target_total_g: str | None
    rounding_delta_total_g: str | None
    # Peso total da massa (soma dos insumos mássicos escalados). Para tickets
    # cujo rendimento sai em unidades, é o "quanto de massa" que a convenção
    # do subtítulo pede; "" quando o rendimento já é em massa (evita eco).
    sources_display: str
    ingredients: tuple[ProductionWeighingIngredientProjection, ...]
    table: ProductionWeighingTableProjection
    blind_code: str
    # Código cego do dia: etiquetas de pesagem circulam só com ele — o
    # colaborador pesa sem saber a receita. Mapa = visão de gestor.
    made_display: str  # Data prevista do preparo: dd/mm
    expiry_display: str  # Validade: dd/mm; vazio quando não há regra responsável.
    validity_configured: bool
    validity_source: str
    # Os lotes DESTA receita que o tíquete junta (WP-F21, P1-28), em ordem: o QR da
    # etiqueta os leva, e a Finalização abre o primeiro ainda em produção. Lote de
    # outro produto que a massa alimenta não entra (tem a etiqueta dele).
    lot_refs: tuple[str, ...] = ()


@dataclass(frozen=True)
class ProductionPrintDestinationProjection:
    """Print route, media geometry and this device's optional local agent."""

    label: str
    status_label: str
    available: bool
    label_width_mm: int
    label_height_mm: int
    printable_width_mm: int
    local_agent_available: bool
    local_agent_url: str
    local_agent_token: str


@dataclass(frozen=True)
class ProductionWeighingProjection:
    """Printable weighing tickets for saved production planning."""

    selected_date: str
    selected_date_display: str
    selected_position_ref: str
    selected_base_recipe: str
    scale_precision_g: str
    scale_precision_display: str
    scale_rounding_note: str
    tickets: tuple[ProductionWeighingTicketProjection, ...]
    codes_ready: bool
    print_destination: ProductionPrintDestinationProjection | None
    access: ProductionSurfaceAccess
    actions: tuple[ProductionActionProjection, ...] = ()
    generated_at: str = ""
    source_revision: str = ""
    fresh_until: str = ""
    contract_version: int = PRODUCTION_CONTRACT_VERSION


@dataclass(frozen=True)
class ProductionBlindMapRowProjection:
    """One blind code ↔ prep row of the manager's correlation map."""

    code: str
    name: str
    output_quantity_display: str


@dataclass(frozen=True)
class ProductionBlindMapProjection:
    """Manager-only map of the day's blind codes to their preps."""

    selected_date: str
    selected_date_display: str
    rows: tuple[ProductionBlindMapRowProjection, ...]
    access: ProductionSurfaceAccess
    actions: tuple[ProductionActionProjection, ...] = ()
    generated_at: str = ""
    source_revision: str = ""
    fresh_until: str = ""
    contract_version: int = PRODUCTION_CONTRACT_VERSION


@dataclass(frozen=True)
class MiseEnPlaceBreakdownProjection:
    """Quanto deste insumo cada receita do dia consome."""

    recipe_name: str
    output_sku: str
    quantity_display: str


@dataclass(frozen=True)
class MiseEnPlaceLineProjection:
    """One aggregated ingredient line for the day's mise en place."""

    sku: str
    name: str
    quantity_display: str
    unit: str
    is_subrecipe: bool  # pré-preparo (tem ficha técnica própria)
    available_display: str  # "" quando o ledger de insumos não tem leitura
    is_short: bool
    breakdown: tuple[MiseEnPlaceBreakdownProjection, ...]
    # "≈ 6 ovos" — o mesmo peso dito na contagem que a bancada usa. Derivada da
    # conversão declarada no insumo, NUNCA gravada: corrigir o fator (o ovo do
    # fornecedor novo é jumbo) atualiza toda lista de separação sozinho. "" quando
    # o insumo não tem conversão de contagem declarada.
    annotation: str
    # "+ 32 g de margem" — os gramas a mais que a linha já carrega para cobrir o
    # arredondamento da balança, a perda da masseira e a variação da fornada.
    # "" quando esta linha não recebeu margem.
    margin_display: str
    # O motivo, por extenso. Margem sem motivo é número que cresceu sozinho, e
    # quem lê a lista de separação tem de saber de onde vieram os gramas.
    margin_reason: str
    # "300 g": quanto falta para a necessidade do dia (necessidade − saldo). "" sem
    # falta, sem leitura de saldo, e sempre em pré-preparo (ele se faz na hora).
    missing_display: str = ""


@dataclass(frozen=True)
class ProductionMiseEnPlaceProjection:
    """Aggregated material needs for the day's open work orders."""

    selected_date: str
    selected_date_display: str
    expanded: bool
    lines: tuple[MiseEnPlaceLineProjection, ...]
    has_lines: bool
    work_order_count: int
    has_stock_readings: bool  # False = coluna de saldo se esconde (degrade)
    # A lista já vem com a margem de segurança do rendimento das massas somada.
    yield_margin_applied: bool
    # Explicação de cabeçalho — é o único lugar onde a margem aparece no modo
    # expandido, em que a linha do preparo foi explodida em matéria-prima e o
    # motivo por linha não tem mais onde morar.
    yield_margin_note: str
    access: ProductionSurfaceAccess
    # "Pedir no Compras" ao lado da falta: só para quem opera o Compras ("" aos demais).
    purchase_url: str = ""
    # Lotes de um dia anterior ainda em produção (P1-09); ver ``_previous_open``.
    previous_open_count: int = 0
    previous_open_date: str = ""
    actions: tuple[ProductionActionProjection, ...] = ()
    generated_at: str = ""
    source_revision: str = ""
    fresh_until: str = ""
    contract_version: int = PRODUCTION_CONTRACT_VERSION


@dataclass(frozen=True)
class _RecipeItemData:
    input_sku: str
    quantity: Decimal  # a limpa: o que entra no produto e vai à balança
    gross: Decimal  # a bruta: o que se separa e sai do estoque
    unit: str
    sort_order: int = 0


@dataclass
class _NeedData:
    item_ref: str
    quantity: Decimal
    gross: Decimal
    unit: str
    has_recipe: bool
    margin: object | None = None


@dataclass(frozen=True)
class ProductionSurfaceAccess:
    """Effective production capabilities for one operator and station context.

    The legacy column flags remain serialized while the Nuxt client migrates to
    the action-oriented contract.  New code must authorize mutations with the
    explicit ``can_*`` capabilities below, never by treating a visible column
    as permission to mutate it.
    """

    can_manage_all: bool
    can_view_suggested: bool
    can_edit_suggested: bool
    can_view_planned: bool
    can_edit_planned: bool
    can_view_started: bool
    can_edit_started: bool
    can_view_finished: bool
    can_edit_finished: bool
    can_view_unsold: bool
    can_edit_unsold: bool
    can_view_plan: bool
    can_edit_plan: bool
    can_start: bool
    can_close_qc: bool
    can_correct_qc: bool
    can_quick_finish: bool
    can_override_shortage: bool
    can_void: bool
    can_record_oven_fact: bool
    can_view_reports: bool
    can_reveal_blind_map: bool
    can_print_prep: bool

    @property
    def can_access_board(self) -> bool:
        return any(
            (
                self.can_manage_all,
                self.can_view_suggested,
                self.can_edit_suggested,
                self.can_view_planned,
                self.can_edit_planned,
                self.can_view_started,
                self.can_edit_started,
                self.can_view_finished,
                self.can_edit_finished,
                self.can_view_unsold,
                self.can_edit_unsold,
            )
        )

    @property
    def can_view_qc(self) -> bool:
        return self.can_view_planned or self.can_view_started or self.can_view_finished

    @property
    def can_view_prep(self) -> bool:
        return self.can_view_planned or self.can_view_started


def _production_action(
    *,
    ref: str,
    kind,
    label: str,
    priority: int,
    enabled: bool,
    reason: str,
    href: str,
    payload_schema: str,
    expected_rev: int | None,
    confirmation_title: str = "",
    confirmation_label: str = "Confirmar",
    confirmation_reason_required: bool = False,
) -> ProductionActionProjection:
    return ProductionActionProjection(
        ref=ref,
        kind=kind,
        label=label,
        priority=priority,
        enabled=enabled,
        reason="" if enabled else reason,
        method="POST",
        href=href,
        payload_schema=payload_schema,
        expected_rev=expected_rev,
        idempotency=ProductionActionIdempotencyProjection(
            required=True,
            key_scope=f"production.{ref}",
        ),
        confirmation=ProductionActionConfirmationProjection(
            required=bool(confirmation_title),
            reason_required=confirmation_reason_required,
            title=confirmation_title,
            confirm_label=confirmation_label,
        ),
        # The normal action is authorized by its matching capability. A
        # shortage override is offered later by the typed 409 envelope; D1
        # still owns any additional/different-approver policy.
        approval_requirement=None,
        source_alert_ref=None,
        source_alert_effect=None,
        # Filled only for enabled actions while the containing projection is
        # serialized, when source revision, operator and freshness are known.
        proof="",
    )


def _board_actions(
    rows: tuple[ProductionMatrixRowProjection, ...],
    *,
    selected_date: date,
    position_ref: str,
    access: ProductionSurfaceAccess,
) -> tuple[ProductionActionProjection, ...]:
    actions: list[ProductionActionProjection] = []
    for row in rows:
        if row.recipe_pk is not None and not row.planned_orders:
            target = f"{row.recipe_pk}:{selected_date.isoformat()}:{position_ref}"
            actions.append(
                _production_action(
                    ref=f"plan:{target}",
                    kind="plan",
                    label="Planejar lote",
                    priority=40,
                    enabled=access.can_edit_planned and bool(position_ref),
                    reason=(
                        "Nenhuma posição padrão está configurada."
                        if not position_ref
                        else "Sem capacidade para alterar o planejamento manual."
                    ),
                    href="/api/v1/backstage/production/plan/",
                    payload_schema="ProductionPlanMutationRequest",
                    expected_rev=None,
                    confirmation_title="Confirmar quantidade planejada",
                    confirmation_label="Planejar",
                )
            )
            if row.suggestion is not None:
                actions.append(
                    _production_action(
                        ref=f"plan_suggested:{target}:{row.suggestion.quantity}",
                        kind="plan",
                        label="Aplicar sugestão",
                        priority=30,
                        enabled=access.can_edit_suggested and bool(position_ref),
                        reason=(
                            "Nenhuma posição padrão está configurada."
                            if not position_ref
                            else "Sem capacidade para aplicar sugestões."
                        ),
                        href="/api/v1/backstage/production/plan/",
                        payload_schema="ProductionPlanMutationRequest",
                        expected_rev=None,
                        confirmation_title="Aplicar sugestão de planejamento",
                        confirmation_label="Aplicar",
                    )
                )
        for order in row.planned_orders:
            actions.append(
                _production_action(
                    ref=f"plan:{order.pk}",
                    kind="plan",
                    label="Ajustar planejado",
                    priority=40,
                    enabled=access.can_edit_planned,
                    reason="Sem capacidade para alterar o planejamento manual.",
                    href="/api/v1/backstage/production/plan/",
                    payload_schema="ProductionPlanMutationRequest",
                    expected_rev=order.rev,
                    confirmation_title="Confirmar ajuste do lote",
                    confirmation_label="Ajustar",
                )
            )
            if row.suggestion is not None:
                actions.append(
                    _production_action(
                        ref=f"plan_suggested:{order.pk}:{row.suggestion.quantity}",
                        kind="plan",
                        label="Aplicar sugestão",
                        priority=30,
                        enabled=access.can_edit_suggested,
                        reason="Sem capacidade para aplicar sugestões.",
                        href="/api/v1/backstage/production/plan/",
                        payload_schema="ProductionPlanMutationRequest",
                        expected_rev=order.rev,
                        confirmation_title="Aplicar sugestão de planejamento",
                        confirmation_label="Aplicar",
                    )
                )
            actions.append(
                _production_action(
                    ref=f"start:{order.pk}",
                    kind="start",
                    label="Confirmar previsto",
                    priority=20,
                    enabled=access.can_start,
                    reason="Sem capacidade para confirmar lotes.",
                    href=f"/api/v1/backstage/production/{order.pk}/start/",
                    payload_schema="ProductionStartMutationRequest",
                    expected_rev=order.rev,
                )
            )
        for order in (*row.planned_orders, *row.started_orders):
            actions.append(
                _production_action(
                    ref=f"void:{order.pk}",
                    kind="void",
                    label="Cancelar lote",
                    priority=90,
                    enabled=access.can_void,
                    reason="Cancelar lote é com o gerente.",
                    href=f"/api/v1/backstage/production/{order.pk}/void/",
                    payload_schema="ProductionVoidMutationRequest",
                    expected_rev=order.rev,
                    confirmation_title="Cancelar este lote?",
                    confirmation_label="Confirmar cancelamento",
                    confirmation_reason_required=True,
                )
            )
    return tuple(actions)


def _kds_actions(
    cards: tuple[ProductionKDSCardProjection, ...],
    *,
    access: ProductionSurfaceAccess,
) -> tuple[ProductionActionProjection, ...]:
    actions: list[ProductionActionProjection] = []
    for card in cards:
        actions.append(
            _production_action(
                ref=f"register_old_dough:{card.pk}",
                kind="register_old_dough",
                label="Registrar massa velha",
                priority=45,
                enabled=access.can_start,
                reason="Sem capacidade para registrar massa velha.",
                href=f"/api/v1/backstage/production/{card.pk}/old-dough/",
                payload_schema="ProductionOldDoughMutationRequest",
                expected_rev=card.rev,
            )
        )
        actions.append(
            _production_action(
                ref=f"authorize_formula_deviation:{card.pk}",
                kind="authorize_formula_deviation",
                label="Autorizar desvio",
                priority=55,
                enabled=access.can_override_shortage,
                reason="Somente a gestão pode autorizar desvios da receita.",
                href=f"/api/v1/backstage/production/{card.pk}/formula-deviation/",
                payload_schema="ProductionFormulaDeviationMutationRequest",
                expected_rev=card.rev,
                confirmation_title="Autorizar este desvio da receita?",
                confirmation_label="Autorizar e recalcular",
                confirmation_reason_required=True,
            )
        )
        actions.append(
            _production_action(
                ref=f"void:{card.pk}",
                kind="void",
                label="Cancelar lote",
                priority=90,
                enabled=access.can_void,
                reason="Cancelar lote é com o gerente.",
                href=f"/api/v1/backstage/production/{card.pk}/void/",
                payload_schema="ProductionVoidMutationRequest",
                expected_rev=card.rev,
                confirmation_title="Cancelar este lote?",
                confirmation_label="Confirmar cancelamento",
                confirmation_reason_required=True,
            )
        )
    return tuple(actions)


def _qc_actions(
    cards: tuple[QCOrderCardProjection, ...],
    recipes: tuple[RecipeOptionProjection, ...],
    *,
    selected_date: date,
    open_oven_refs: set[str],
    access: ProductionSurfaceAccess,
) -> tuple[ProductionActionProjection, ...]:
    actions: list[ProductionActionProjection] = []
    clean_pending = [card for card in cards if card.closed and not card.quality_reviewed and not card.quality_exception]
    if clean_pending:
        # Qualidade em lote (P19, decisão do dono 03/10): os lotes sem exceção
        # são um ato só. A ref prende o conjunto exato (pk@rev) à prova.
        count = len(clean_pending)
        actions.append(
            _production_action(
                ref=quality_review_batch_ref(
                    {"work_order_id": card.pk, "expected_rev": card.rev} for card in clean_pending
                ),
                kind="review_qc_batch",
                label=f"{count} {'lote' if count == 1 else 'lotes'}, nenhuma exceção · Confirmar",
                priority=15,
                enabled=all(card.can_correct for card in clean_pending),
                reason="Somente a gestão pode revisar um lote finalizado.",
                href="/api/v1/backstage/production/quality-review/batch/",
                payload_schema="ProductionQualityReviewBatchMutationRequest",
                expected_rev=None,
            )
        )
    for card in cards:
        if card.closed:
            if not card.quality_reviewed:
                actions.append(
                    _production_action(
                        ref=f"review_qc:{card.pk}",
                        kind="review_qc",
                        label="Confirmar qualidade",
                        priority=20,
                        enabled=card.can_correct,
                        reason="Somente a gestão pode revisar um lote finalizado.",
                        href=f"/api/v1/backstage/production/{card.pk}/quality-review/",
                        payload_schema="ProductionQualityReviewMutationRequest",
                        expected_rev=card.rev,
                        confirmation_title="Confirmar o QC deste lote?",
                        confirmation_label="Confirmar qualidade",
                    )
                )
            actions.append(
                _production_action(
                    ref=f"correct_qc:{card.pk}",
                    kind="correct_qc",
                    label="Corrigir qualidade",
                    priority=40,
                    enabled=card.can_correct,
                    reason="Somente a gestão pode corrigir um lote finalizado.",
                    href=f"/api/v1/backstage/production/{card.pk}/quality-correction/",
                    payload_schema="ProductionQualityCorrectionMutationRequest",
                    expected_rev=card.rev,
                    confirmation_title="Corrigir qualidade do lote",
                    confirmation_label="Salvar correção",
                    confirmation_reason_required=True,
                )
            )
            continue
        actions.append(
            _production_action(
                ref=f"finish:{card.pk}",
                kind="finish",
                label="Confirmar finalização",
                priority=10,
                enabled=card.can_close,
                reason="Sem capacidade para finalizar o lote.",
                href=f"/api/v1/backstage/production/{card.pk}/finish/",
                payload_schema="ProductionFinishMutationRequest",
                expected_rev=card.rev,
                confirmation_title="Confirmar resultado do lote",
                confirmation_label="Confirmar",
            )
        )
        if card.status == WorkOrder.Status.STARTED:
            has_open_oven = card.ref in open_oven_refs
            kind = "oven_conclude" if has_open_oven else "oven_arm"
            actions.append(
                _production_action(
                    ref=f"{kind}:{card.pk}",
                    kind=kind,
                    label="Retirou do forno" if has_open_oven else "Enfornar",
                    priority=20,
                    enabled=access.can_record_oven_fact,
                    reason="Sem capacidade para registrar fatos do forno.",
                    href=(
                        f"/api/v1/backstage/production/{card.pk}/oven/conclude/"
                        if has_open_oven
                        else f"/api/v1/backstage/production/{card.pk}/oven/arm/"
                    ),
                    payload_schema=(
                        "ProductionOvenConcludeMutationRequest" if has_open_oven else "ProductionOvenArmMutationRequest"
                    ),
                    expected_rev=card.rev,
                )
            )
    quick_enabled = access.can_quick_finish and selected_date == timezone.localdate()
    for recipe in recipes:
        actions.append(
            _production_action(
                ref=f"quick_finish:{recipe.pk}",
                kind="quick_finish",
                label="Confirmar lote avulso",
                priority=30,
                enabled=quick_enabled,
                reason=(
                    "Lote avulso só pode ser registrado no dia atual."
                    if selected_date != timezone.localdate()
                    else "Sem capacidade para conclusão rápida."
                ),
                href="/api/v1/backstage/production/quick-finish/",
                payload_schema="ProductionQuickFinishMutationRequest",
                expected_rev=None,
                confirmation_title="Confirmar lote avulso",
                confirmation_label="Confirmar",
            )
        )
    return tuple(actions)


@dataclass(frozen=True)
class ProductionBoardProjection:
    """Top-level read model for the production board."""

    selected_date: str  # ISO date
    selected_date_display: str  # "16/04/2026"
    selected_position_ref: str
    selected_operator_ref: str
    selected_base_recipe: str
    work_orders: tuple[WorkOrderCardProjection, ...]
    counts: ProductionCountsProjection
    planned_queue: tuple[WorkOrderCardProjection, ...]
    started_queue: tuple[WorkOrderCardProjection, ...]
    finished_queue: tuple[WorkOrderCardProjection, ...]
    recipes: tuple[RecipeOptionProjection, ...]
    base_recipes: tuple[BaseRecipeOptionProjection, ...]
    positions: tuple[PositionOptionProjection, ...]
    suggestions: tuple[ProductionSuggestionProjection, ...]
    matrix_rows: tuple[ProductionMatrixRowProjection, ...]
    matrix_groups: tuple[ProductionMatrixGroupProjection, ...]
    default_position_pk: int | None
    access: ProductionSurfaceAccess
    actions: tuple[ProductionActionProjection, ...] = ()
    # Onde pedir o insumo que falta ("Pedir no Compras"). Vazio quando quem lê
    # não opera Compras ou a superfície não tem URL: o atalho some.
    purchase_url: str = ""
    # Lotes de um dia anterior ainda em produção (P1-09): a tela de hoje avisa,
    # porque à meia-noite o lote de ontem sai do quadro do dia. Ver
    # ``_previous_open``.
    previous_open_count: int = 0
    previous_open_date: str = ""
    generated_at: str = ""
    source_revision: str = ""
    fresh_until: str = ""
    contract_version: int = PRODUCTION_CONTRACT_VERSION


@dataclass(frozen=True)
class ProductionLateWorkOrderProjection:
    """A started work order that exceeded its configured target window."""

    pk: int
    ref: str
    output_sku: str
    recipe_name: str
    operator_ref: str
    elapsed_minutes: int
    target_minutes: int
    #: O nome de quem abriu o lote, nunca o login cru ("chef:ana").
    operator_name: str = ""


@dataclass(frozen=True)
class ProductionDashboardProjection:
    """Top-level read model for the production dashboard."""

    selected_date: str
    selected_date_display: str
    planned_orders: int
    started_orders: int
    finished_orders: int
    void_orders: int
    planned_qty: str
    started_qty: str
    finished_qty: str
    loss_qty: str
    average_yield_rate: str
    capacity_percent: int | None
    late_orders: tuple[ProductionLateWorkOrderProjection, ...]
    access: ProductionSurfaceAccess
    # Grandezas separadas por unidade e escritas em pt-BR ("312 un. · 159,6 kg"):
    # peça, quilo e litro nunca somam num número só (suite-vocabulary).
    planned_display: str = "0"
    loss_display: str = "0"
    # A frase sob a Perda fala só dos lotes fechados, como a própria perda.
    loss_hint: str = ""
    #: A frase sob o Planejado conta os MESMOS lotes que o número soma (todos os do dia,
    #: menos os cancelados). ``planned_orders`` conta só os que ainda esperam abrir.
    planned_hint: str = ""
    #: A perda do dia por grandeza (peça, quilo, litro em colunas separadas), com as
    #: duas partes: a declarada e a diferença de rendimento. Mesma conta dos Relatórios.
    loss_by_unit: tuple[DayLossByUnitProjection, ...] = ()
    #: Os lotes fechados do dia com alguma perda ou diferença, com as partes.
    loss_lots: tuple[WorkOrderReportRow, ...] = ()
    actions: tuple[ProductionActionProjection, ...] = ()
    generated_at: str = ""
    source_revision: str = ""
    fresh_until: str = ""
    contract_version: int = PRODUCTION_CONTRACT_VERSION


@dataclass(frozen=True)
class ProductionAvailableBatchProjection:
    """A physical, unexpired lot that can satisfy one formula ingredient."""

    ref: str
    quantity: str
    unit: str
    expiry_date: str


@dataclass(frozen=True)
class ProductionFormulaLimitProjection:
    """One frozen recipe participation available for execution adjustment."""

    ingredient_ref: str
    sku: str
    name: str
    kind: str
    minimum: str
    target: str
    maximum: str
    unit: str
    basis_label: str
    actual: str
    available_batches: tuple[ProductionAvailableBatchProjection, ...]


@dataclass(frozen=True)
class ProductionKDSCardProjection:
    """A started work order card for the production KDS."""

    pk: int
    ref: str
    rev: int
    output_sku: str
    recipe_name: str
    started_qty: str
    operator_ref: str
    position_ref: str
    started_at_display: str
    elapsed_seconds: int
    elapsed_minutes: int
    target_seconds: int
    timer_status_code: str
    timer_tone: str
    can_finish: bool
    order_refs: tuple[str, ...]
    formula_limits: tuple[ProductionFormulaLimitProjection, ...]
    # Pedidos que aguardam este lote (production_order_sync) — o cancelamento avisa.


@dataclass(frozen=True)
class ProductionKDSProjection:
    """Top-level read model for the production KDS."""

    selected_date: str
    selected_date_display: str
    cards: tuple[ProductionKDSCardProjection, ...]
    total_count: int
    late_count: int
    access: ProductionSurfaceAccess
    actions: tuple[ProductionActionProjection, ...] = ()
    generated_at: str = ""
    source_revision: str = ""
    fresh_until: str = ""
    contract_version: int = PRODUCTION_CONTRACT_VERSION


@dataclass(frozen=True)
class QCGradeProjection:
    """Um grau da escala de QC (ADR-017 §6).

    ``ref``/``rank``/``markdown_percent`` são semântica; ``label`` vem junto
    porque é dado editável no Admin, não copy de tela (ADR-012/014).
    """

    ref: str
    label: str
    rank: int
    markdown_percent: int
    is_default: bool


@dataclass(frozen=True)
class QCDefectProjection:
    """Um defeito do catálogo de QC — o ``hint`` é a segunda linha do botão."""

    ref: str
    label: str
    hint: str
    forces_discard: bool


@dataclass(frozen=True)
class QCYieldReasonProjection:
    """Um motivo pronto de "rendeu menos" ou "rendeu mais" (#3395).

    ``measure`` diz a que unidade a frase serve: ``count`` (peça), ``measured`` (peso ou
    volume) ou ``any``. A tela filtra pela unidade do lote; a lista é do catálogo.
    """

    ref: str
    label: str
    kind: Literal["shortfall", "overshoot"]
    measure: Literal["any", "count", "measured"]


@dataclass(frozen=True)
class QCPartitionGroupProjection:
    """One mutually-exclusive bucket of the effective closed-batch QC."""

    quantity: str
    quality_grade_ref: str
    quality_defect_ref: str
    loss: bool


@dataclass(frozen=True)
class QCOrderCardProjection:
    """Uma fornada do dia no painel do quiosque de QC."""

    pk: int
    ref: str
    rev: int
    recipe_name: str
    output_sku: str
    position_ref: str
    # Nome do posto ("Forno 2"): o forneiro lê o forno, não a referência dele.
    position_name: str
    status: str
    planned_qty: str
    # A fornada REAL que entrou no forno (declarada no start) — "" enquanto
    # planejada. É a âncora do modelo subtrativo quando diverge do previsto
    # (QC-FORNADA §1: o previsto que importa é o que chega na boca do forno);
    # fechar ancorado no previsto gravaria rendimento silenciosamente errado.
    started_qty: str
    started_at_display: str
    elapsed_minutes: int
    can_close: bool
    closed: bool
    can_correct: bool
    quality_reviewed: bool
    partition: tuple[QCPartitionGroupProjection, ...]
    correction_count: int
    last_correction_at_display: str
    # Partição da fornada fechada (a preço cheio / com desconto / perda) —
    # vazio enquanto aberta. É o que o cartão esmaecido mostra.
    full_price_qty: str
    discounted_qty: str
    loss_qty: str
    # Portão de qualidade (P19). ``quality_exception`` é a regra do servidor
    # (``qc_partition_is_clean``): falso só para lote fechado sem perda, sem
    # desconto, tudo no grau padrão e contagem igual ao que entrou no forno.
    # Lote aberto não está no portão e fica falso.
    quality_exception: bool = False
    # Quem fechou e quando (o fato FINISHED), para a consequência antes do gesto.
    closed_by: str = ""
    closed_at_display: str = ""
    # Perda média por lote da mesma receita nos 28 dias anteriores; "" sem
    # histórico suficiente (menos de 3 lotes). É a referência para decidir.
    typical_loss_qty: str = ""
    # Pessoas na fila "Me avise" (o aviso de que ficou pronto) do SKU, que a
    # confirmação libera. Teto: o canal ainda pode barrar. None quando a fila
    # não pôde ser lida (a tela cala em vez de dizer zero).
    alert_waiting_count: int | None = None
    # Unidade canônica do que o lote produz (``un``, ``g``, ``kg``, ``l``...),
    # pela mesma precedência da ficha (Product, depois Material, depois
    # ``Recipe.meta.output_unit``). Lote de preparo medido em gramas não pode
    # ser somado com pão contado em peças: a tela agrupa por esta unidade.
    output_unit: str = ""
    # "No forno até 05:40" (WP-F12, P1-12): a hora em que o timer declarado
    # termina (enfornou + duração armada), para qualquer tablet ler. Vazio sem
    # forno aberto. O timer segue lembrete local; isto é só o fato declarado.
    oven_until_display: str = ""
    # O prometido do produto na data, pela régua das reservas (WP-F08/F10): o
    # "6 un. encomendadas" do cartão em produção. None no lote finalizado e quando a
    # data não tem encomenda nem plano do produto.
    promised: ProductionPromisedProjection | None = None


@dataclass(frozen=True)
class QCKioskProjection:
    """O quiosque do fournil (ADR-017 §9): ordens do dia + catálogos de QC."""

    selected_date: str
    selected_date_display: str
    orders: tuple[QCOrderCardProjection, ...]
    closed_count: int
    total_count: int
    grades: tuple[QCGradeProjection, ...]
    defects: tuple[QCDefectProjection, ...]
    recipes: tuple[RecipeOptionProjection, ...]
    # Os motivos prontos de rendeu menos e rendeu mais, do mesmo catálogo dos defeitos.
    yield_reasons: tuple[QCYieldReasonProjection, ...]
    # Lotes de um dia anterior ainda em produção (P1-09): o painel avisa (o
    # lote esquecido não pode depender de alguém lembrar de trocar a data).
    # Ver ``_previous_open``.
    previous_open_count: int
    previous_open_date: str
    access: ProductionSurfaceAccess
    actions: tuple[ProductionActionProjection, ...] = ()
    generated_at: str = ""
    source_revision: str = ""
    fresh_until: str = ""
    contract_version: int = PRODUCTION_CONTRACT_VERSION


@dataclass(frozen=True)
class ProductionReportFilters:
    """Normalized filters for production reports."""

    date_from: date
    date_to: date
    report_kind: str
    recipe_ref: str = ""
    position_ref: str = ""
    operator_ref: str = ""
    status: str = ""


#: O nome de cada parte da perda do lote (dono, 24/11: nenhuma tela esconde perda).
LOSS_PART_LABELS = {
    "declared": "Perda declarada",
    "yield_shortfall": "Rendeu menos",
    "yield_overshoot": "Rendeu mais",
}
#: A diferença que nenhum registro explica continua aparecendo, com este nome.
LOSS_WITHOUT_CAUSE = "Sem causa registrada"


@dataclass(frozen=True)
class LossPartProjection:
    """Uma parte da diferença do lote: o que foi, quanto, por quê, quem e quando.

    ``counts_as_loss`` é falso só para "rendeu mais", que aparece com a causa e
    nunca abate a perda (nem a de outro lote, nem a declarada do mesmo lote).
    """

    kind: str
    kind_label: str
    quantity: str
    quantity_display: str
    cause: str
    who: str
    at: str
    counts_as_loss: bool


@dataclass(frozen=True)
class DayLossByUnitProjection:
    """A perda do dia numa grandeza só (peça, massa ou volume), com as duas partes."""

    unit_label: str
    total_display: str
    declared_display: str
    shortfall_display: str
    #: O nome da coluna: "Peças", "Massa" ou "Volume".
    heading: str = ""


@dataclass(frozen=True)
class WorkOrderReportRow:
    """A work order history row for production audit reports."""

    ref: str
    date: str
    recipe_ref: str
    recipe_name: str
    position_ref: str
    qty_planned: str
    qty_started: str
    #: Fechamento sem abertura explícita (``implicit`` no evento ``started``): o
    #: previsto foi ASSUMIDO igual ao planejado, não declarado por ninguém.
    started_assumed: bool
    qty_finished: str
    qty_loss: str
    yield_rate: str
    operator_ref: str
    started_at: str
    finished_at: str
    duration_minutes: str
    #: "17/11", não "2026-11-17" (``date`` fica ISO para ordenar e exportar).
    date_display: str = ""
    position_name: str = ""
    #: Quem fechou o lote, pelo nome (o ator do fechamento; sem ele, quem o abriu).
    operator_name: str = ""
    #: Cada quantidade com a sua grandeza: peça e quilo nunca dividem um número.
    unit_label: str = ""
    qty_planned_display: str = ""
    qty_started_display: str = ""
    qty_finished_display: str = ""
    #: A perda do lote = perda declarada + rendeu menos; ``qty_loss`` é a mesma soma.
    qty_loss_display: str = ""
    loss_declared: str = "0"
    loss_shortfall: str = "0"
    loss_overshoot: str = "0"
    loss_parts: tuple[LossPartProjection, ...] = ()
    duration_display: str = ""


@dataclass(frozen=True)
class OperatorProductivityRow:
    """Aggregated productivity by production operator."""

    operator_ref: str
    operator_name: str
    wo_count: int
    qty_total: str
    yield_avg: str
    duration_avg_minutes: str
    #: O realizado escrito por grandeza (o CSV leva a frase; a tela, uma coluna cada).
    qty_total_display: str = ""
    duration_avg_display: str = ""
    #: Peça, massa e volume em colunas separadas: nunca "1.955 un. · 167 kg" numa célula.
    qty_count_display: str = ""
    qty_mass_display: str = ""
    qty_volume_display: str = ""


@dataclass(frozen=True)
class RecipeWasteRow:
    """Aggregated waste by recipe."""

    recipe_ref: str
    recipe_name: str
    wo_count: int
    loss_total: str
    yield_avg: str
    capacity_utilization: str
    unit_label: str = ""
    loss_total_display: str = ""
    loss_declared_display: str = ""
    loss_shortfall_display: str = ""


@dataclass(frozen=True)
class QualityReportRow:
    """Partição de qualidade agregada por receita × grau × defeito (ADR-017).

    É este relatório que diz se o forno 2 está queimando: o defeito nomeia a
    causa, o grau diz o quanto desviou, a receita diz onde.
    """

    recipe_ref: str
    recipe_name: str
    grade_ref: str
    grade_label: str
    defect_ref: str
    defect_label: str
    quantity: str
    share: str  # % sobre o total de OUTPUT da receita no filtro


@dataclass(frozen=True)
class ProductionReportsProjection:
    """Top-level read model for production reports."""

    filters: ProductionReportFilters
    history_rows: tuple[WorkOrderReportRow, ...]
    operator_rows: tuple[OperatorProductivityRow, ...]
    waste_rows: tuple[RecipeWasteRow, ...]
    quality_rows: tuple[QualityReportRow, ...]
    available_recipes: tuple[RecipeOptionProjection, ...]
    available_positions: tuple[PositionOptionProjection, ...]
    access: ProductionSurfaceAccess
    actions: tuple[ProductionActionProjection, ...] = ()
    generated_at: str = ""
    source_revision: str = ""
    fresh_until: str = ""
    contract_version: int = PRODUCTION_CONTRACT_VERSION


# ── Builders ───────────────────────────────────────────────────────────


def build_production_board(
    *,
    selected_date: date | None = None,
    position_ref: str = "",
    operator_ref: str = "",
    base_recipe: str = "",
    access: ProductionSurfaceAccess | None = None,
    purchase_url: str = "",
) -> ProductionBoardProjection:
    """Build the production board projection."""
    selected_date = selected_date or timezone.localdate()
    access = access or _full_access()

    # Fetch the entire visible slice once; every card is then assembled from
    # prefetched facts and batch-loaded related objects.
    wos_qs = (
        WorkOrder.objects.filter(target_date=selected_date)
        .select_related("recipe")
        .prefetch_related("recipe__items", "events")
        .order_by("-created_at")
    )

    if position_ref:
        wos_qs = wos_qs.filter(position_ref=position_ref)
    if operator_ref:
        wos_qs = wos_qs.filter(operator_ref=operator_ref)

    wos = list(wos_qs)

    all_recipes = tuple(
        Recipe.objects.filter(is_active=True, production_mode=ProductionMode.BATCH).prefetch_related("items").order_by("name", "ref")
    )
    recipes = tuple(
        RecipeOptionProjection(
            pk=recipe.pk,
            ref=recipe.ref,
            name=recipe.name or recipe.output_sku or recipe.ref,
        )
        for recipe in all_recipes
    )
    consumed_recipe_skus = set(
        RecipeItem.objects.filter(recipe__is_active=True, recipe__production_mode=ProductionMode.BATCH)
        .exclude(input_sku="")
        .values_list("input_sku", flat=True)
    )
    matrix_recipes = tuple(recipe for recipe in all_recipes if recipe.output_sku not in consumed_recipe_skus)

    raw_suggestions = _production_suggestions(selected_date)
    _prime_base_recipe_usages([*(wo.recipe for wo in wos), *matrix_recipes, *(row.recipe for row in raw_suggestions)])
    promised = _promised_on(
        {*(recipe.output_sku for recipe in matrix_recipes), *(wo.output_sku for wo in wos), *(row.recipe.output_sku for row in raw_suggestions)},
        selected_date,
    )

    wo_cards = tuple(
        _with_promised(card, promised)
        for card in (_build_wo_card(wo, access=access) for wo in wos)
        if _can_view_card(card, access)
    )
    planned_queue = tuple(card for card in wo_cards if card.status == WorkOrder.Status.PLANNED)
    started_queue = tuple(card for card in wo_cards if card.status == WorkOrder.Status.STARTED)
    finished_queue = tuple(card for card in wo_cards if card.status == WorkOrder.Status.FINISHED)
    counts = _production_counts(wo_cards)

    positions_qs = list(Position.objects.all().order_by("name"))
    default_pos = next((position for position in positions_qs if position.is_default), None)
    positions = tuple(
        PositionOptionProjection(
            pk=p.pk,
            ref=p.ref,
            name=p.name,
            is_default=p.is_default,
        )
        for p in positions_qs
    )
    material_checks = (
        _suggestion_material_checks(
            raw_suggestions,
            all_recipes,
            skip_skus={wo.output_sku for wo in wos if wo.status != WorkOrder.Status.VOID},
        )
        if access.can_view_suggested
        else {}
    )
    carried = _plan_carry_notes(selected_date) if access.can_view_suggested else {}
    suggestions = tuple(
        replace(
            _build_suggestion(suggestion, material_check=material_checks.get(suggestion.recipe.output_sku)),
            bi_notes=carried.get(suggestion.recipe.output_sku, ()),
        )
        for suggestion in raw_suggestions
    )
    visible_suggestions = suggestions if access.can_view_suggested else ()
    all_matrix_rows = _build_matrix_rows(
        matrix_recipes,
        wo_cards,
        visible_suggestions,
        output_units=_recipe_output_units(
            {recipe.pk: recipe for recipe in (*matrix_recipes, *(wo.recipe for wo in wos))}.values()
        ),
        promised=promised,
    )
    base_recipes = _build_group_options(all_matrix_rows)
    matrix_rows = tuple(
        row
        for row in all_matrix_rows
        if not base_recipe or any(usage.output_sku == base_recipe for usage in row.base_usages)
    )
    matrix_groups = _build_matrix_groups(matrix_rows, base_recipe=base_recipe)

    previous_open_count, previous_open_date = _previous_open(selected_date, access)
    return ProductionBoardProjection(
        previous_open_count=previous_open_count,
        previous_open_date=previous_open_date,
        selected_date=selected_date.isoformat(),
        selected_date_display=selected_date.strftime("%d/%m/%Y"),
        selected_position_ref=position_ref,
        selected_operator_ref=operator_ref,
        selected_base_recipe=base_recipe,
        work_orders=wo_cards,
        counts=counts,
        planned_queue=planned_queue,
        started_queue=started_queue,
        finished_queue=finished_queue,
        recipes=recipes,
        base_recipes=base_recipes,
        positions=positions,
        suggestions=visible_suggestions,
        matrix_rows=matrix_rows,
        matrix_groups=matrix_groups,
        default_position_pk=default_pos.pk if default_pos else None,
        access=access,
        actions=_board_actions(
            matrix_rows,
            selected_date=selected_date,
            position_ref=position_ref or (default_pos.ref if default_pos else ""),
            access=access,
        ),
        purchase_url=purchase_url if access.can_view_suggested else "",
    )


def build_production_weighing(
    *,
    selected_date: date | None = None,
    position_ref: str = "",
    base_recipe: str = "",
    access: ProductionSurfaceAccess | None = None,
) -> ProductionWeighingProjection:
    """Build thermal weighing tickets from saved planned/started work orders."""
    selected_date = selected_date or timezone.localdate()
    access = access or _full_access()
    open_statuses = (WorkOrder.Status.PLANNED, WorkOrder.Status.STARTED)
    work_orders_qs = (
        WorkOrder.objects.filter(target_date=selected_date, status__in=open_statuses)
        .select_related("recipe")
        .prefetch_related("recipe__items", "events")
        .order_by("recipe__ref", "output_sku")
    )
    if position_ref:
        work_orders_qs = work_orders_qs.filter(position_ref=position_ref)
    work_orders = [work_order for work_order in work_orders_qs if _can_view_work_order(work_order, access)]

    active_recipes = {
        recipe.output_sku: recipe
        for recipe in Recipe.objects.filter(is_active=True, production_mode=ProductionMode.BATCH).prefetch_related("items").order_by("ref")
    }
    tickets: dict[tuple, dict] = {}

    def add_ticket(
        recipe: Recipe,
        quantity: Decimal,
        unit: str,
        sources: list[str],
        *,
        items: tuple[_RecipeItemData, ...] | None = None,
        batch_size: Decimal | None = None,
        lot_ref: str = "",
    ) -> dict:
        ticket_items = items if items is not None else _recipe_items(recipe)
        ticket_batch_size = batch_size if batch_size is not None else recipe.batch_size
        snapshot_key = tuple((item.input_sku, str(item.quantity), item.unit, item.sort_order) for item in ticket_items)
        key = (recipe.pk, unit, str(ticket_batch_size), snapshot_key)
        entry = tickets.setdefault(
            key,
            {
                "recipe": recipe,
                "quantity": Decimal("0"),
                "unit": unit,
                "sources": [],
                "items": ticket_items,
                "batch_size": ticket_batch_size,
                "lot_refs": [],
                # Quanto deste preparo ainda não abriu as partes dele (o do lote abre no laço).
                "parts_due": Decimal("0"),
            },
        )
        entry["quantity"] += quantity
        if lot_ref and lot_ref not in entry["lot_refs"]:
            entry["lot_refs"].append(lot_ref)
        entry["sources"].extend(source for source in sources if source not in entry["sources"])
        return entry

    for work_order in work_orders:
        recipe = work_order.recipe
        batch_size = _work_order_recipe_batch_size(work_order)
        if not batch_size:
            continue
        items = _work_order_recipe_items(work_order)
        effective_quantity = _work_order_effective_quantity(work_order)
        coefficient = effective_quantity / batch_size
        base_items = [
            item
            for item in items
            if item.input_sku in active_recipes and active_recipes[item.input_sku].pk != recipe.pk
        ]
        # Copy de objetivo: quantidade primeiro ("25 un. CIABATTA") — é a meta
        # de produção que este preparo alimenta, não um "destino" físico.
        source = f"{_measure(effective_quantity, 'un.')} {work_order.output_sku}"

        output_unit = _mass_output_unit(recipe)
        if base_items:
            for item in base_items:
                quantity = item.quantity * coefficient
                add_ticket(active_recipes[item.input_sku], quantity, item.unit, [source])["parts_due"] += quantity
            # A peça é feita DE massa: o preparo dela é o ticket da massa. Mas
            # a ordem que rende massa é ela mesma um preparo, e a ficha dela é
            # a mistura final + as partes prontas (RECIPE-MODELING-BRIEF §0.2):
            # sem o ticket próprio, a balança via só o levain e a farinha, a
            # água e o sal da mistura final nunca chegavam a ser pesados.
            if not output_unit:
                continue

        add_ticket(
            recipe,
            effective_quantity,
            output_unit or "un.",
            [source],
            items=items,
            batch_size=batch_size,
            lot_ref=work_order.ref,
        )

    # Beta 05/11: "Por preparo" pesava a necessidade sem margem e "Por insumo"
    # mostrava a necessidade com margem, dois números para o mesmo preparo. A
    # margem é calculada UMA vez (a mesma de ``build_mise_en_place``) e entra no
    # ticket do pré-preparo; os dois lados arredondam para cima à balança.
    margins = {
        (need.item_ref, need.unit): need.margin.total
        for need in _work_order_needs(work_orders, expand=False, yield_margin=True)[0]
        if need.margin is not None
    }
    for entry in tickets.values():
        margin_key = (entry["recipe"].output_sku, entry["unit"])
        margin_total = margins.pop(margin_key, None)
        if margin_total:
            entry["quantity"] += margin_total
            entry["parts_due"] += margin_total

    # A casa planeja o pão, não a massa: sem isto a Pasta Autolizada e o Levain entravam na
    # linha da massa como se estivessem prontos, e a farinha deles não estava em ticket nenhum.
    def add_parts(recipe_items, coefficient: Decimal, sources: list[str], path: tuple[int, ...]) -> None:
        for item in recipe_items:
            part = active_recipes.get(item.input_sku)
            if part is None or part.pk in path or not part.batch_size:
                continue
            quantity = item.quantity * coefficient
            add_ticket(part, quantity, item.unit, sources)
            add_parts(_recipe_items(part), quantity / part.batch_size, sources, (*path, part.pk))

    for entry, due in [(entry, entry["parts_due"]) for entry in tickets.values()]:
        add_parts(entry["items"], due / entry["batch_size"], list(entry["sources"]), (entry["recipe"].pk,))

    if base_recipe:
        tickets = {key: entry for key, entry in tickets.items() if entry["recipe"].output_sku == base_recipe}

    ingredient_skus = {item.input_sku for entry in tickets.values() for item in entry["items"]}
    product_names = _product_names(ingredient_skus)
    counting_conversions = _counting_conversions(ingredient_skus)
    from shopman.backstage.models import BlindPrepCode

    blind_codes = dict(
        BlindPrepCode.objects.filter(
            date=selected_date,
            recipe_ref__in=[entry["recipe"].ref for entry in tickets.values()],
        ).values_list("recipe_ref", "code")
    )

    projected_tickets = tuple(
        _build_weighing_ticket(
            entry,
            active_recipes=active_recipes,
            product_names=product_names,
            counting_conversions=counting_conversions,
            selected_date=selected_date,
            blind_codes=blind_codes,
        )
        for entry in sorted(tickets.values(), key=lambda item: item["recipe"].name)
    )
    action_ref = f"print_weighing:{selected_date.isoformat()}:{position_ref}:{base_recipe}"
    from shopman.craftsman.services.yield_margin import scale_precision_g

    precision_g = scale_precision_g()
    return ProductionWeighingProjection(
        selected_date=selected_date.isoformat(),
        selected_date_display=selected_date.strftime("%d/%m/%Y"),
        selected_position_ref=position_ref,
        selected_base_recipe=base_recipe,
        scale_precision_g=_decimal_fact_string(precision_g),
        scale_precision_display=join_qty(_plain_decimal(precision_g), "g"),
        scale_rounding_note=(f"Alvos arredondados para cima · balança {join_qty(_plain_decimal(precision_g), 'g')}"),
        tickets=projected_tickets,
        codes_ready=all(ticket.blind_code for ticket in projected_tickets),
        print_destination=None,
        access=access,
        actions=(
            _production_action(
                ref=f"allocate_blind_codes:{selected_date.isoformat()}:{position_ref}:{base_recipe}",
                kind="allocate_blind_codes",
                label="Preparar códigos de pesagem",
                priority=70,
                enabled=bool(projected_tickets and not all(ticket.blind_code for ticket in projected_tickets)),
                reason="Os códigos já estão preparados." if projected_tickets else "Não há preparos.",
                href="/api/v1/backstage/production/weighing/blind-codes/",
                payload_schema="ProductionBlindCodeAllocationRequest",
                expected_rev=None,
            ),
            _production_action(
                ref=action_ref,
                kind="print_labels",
                label="Imprimir etiquetas",
                priority=80,
                enabled=bool(access.can_print_prep and projected_tickets),
                reason="" if projected_tickets else "Não há preparos para imprimir.",
                href="/api/v1/backstage/production/weighing/print-jobs/",
                payload_schema="ProductionWeighingPrintJobRequest",
                expected_rev=None,
            ),
        ),
    )


def build_production_blind_map(
    *,
    selected_date: date | None = None,
    position_ref: str = "",
    base_recipe: str = "",
    access: ProductionSurfaceAccess | None = None,
) -> ProductionBlindMapProjection:
    """Mapa código-cego ↔ preparo do dia — visão de GESTOR.

    Deriva dos mesmos tickets da pesagem (``build_production_weighing``): as
    etiquetas circulam pela Produção só com o código; quem correlaciona é esta
    projection, servida exclusivamente à página de relatórios (nunca às telas
    de chão, que são cegas por design).
    """
    access = access or _full_access()
    weighing = build_production_weighing(
        selected_date=selected_date,
        position_ref=position_ref,
        base_recipe=base_recipe,
        # Revealing the map is itself the row-level grant.  A reports-only
        # persona need not also inherit the kitchen's planned/started columns.
        access=_full_access() if access.can_reveal_blind_map else access,
    )
    return ProductionBlindMapProjection(
        selected_date=weighing.selected_date,
        selected_date_display=weighing.selected_date_display,
        rows=tuple(
            ProductionBlindMapRowProjection(
                code=ticket.blind_code,
                name=ticket.name,
                output_quantity_display=ticket.output_quantity_display,
            )
            for ticket in weighing.tickets
        ),
        access=access,
    )


def build_production_mise_en_place(
    *,
    selected_date: date | None = None,
    expand: bool = False,
    access: ProductionSurfaceAccess | None = None,
    purchase_url: str = "",
) -> ProductionMiseEnPlaceProjection:
    """Lista de separação do dia — ``craft.needs()`` com quebra e saldo.

    Agrega os insumos das WOs abertas (planned+started) da data, escalados
    pelo coeficiente da ficha. ``expand=True`` explode sub-receitas até
    matéria-prima (sem quebra por receita — os caminhos se cruzam). O saldo
    de estoque anota quando o ledger de insumos tem leitura; sem leitura, a
    coluna se esconde (degrade gracioso, nunca bloqueia).

    **A margem de rendimento entra aqui, e só aqui.** Esta é a lista do que se
    vai FAZER hoje, e é dela que a decisão "quanto de massa" faz parte: a
    balança de bancada tem divisão finita, e com a régua "nunca abaixo do
    alvo" cada peça leva meia divisão a mais, em média. A ficha não muda (a
    proporção é a mesma) e o **consumo do ledger não muda** — quem baixa
    insumo é ``CraftExecution.finish`` a partir do snapshot congelado, que não
    passa por ``craft.needs()``. Contaminar o ledger com a margem inflaria a
    sugestão de compra todo dia, em silêncio.

    A sobra que a margem produz não vira estoque por suposição. O operador pesa
    a quantidade aproveitável e usa **Registrar massa velha**, que cria um lote
    com origem, validade e composição congelada. Uma receita futura pode
    consumi-lo até o máximo que declarou.
    """
    selected_date = selected_date or timezone.localdate()
    access = access or _full_access()
    previous_open_count, previous_open_date = _previous_open(selected_date, access)
    open_statuses = (WorkOrder.Status.PLANNED, WorkOrder.Status.STARTED)
    work_orders = [
        work_order
        for work_order in (
            WorkOrder.objects.filter(target_date=selected_date, status__in=open_statuses)
            .select_related("recipe")
            .prefetch_related("recipe__items", "events")
            .order_by("recipe__ref", "ref")
        )
        if _can_view_work_order(work_order, access)
    ]
    needs, margin_applied = _work_order_needs(
        work_orders,
        expand=expand,
        yield_margin=True,
    )

    skus = {need.item_ref for need in needs}
    active_recipes = {
        recipe.output_sku: recipe
        for recipe in Recipe.objects.filter(is_active=True, production_mode=ProductionMode.BATCH, output_sku__in=skus)
    }

    breakdown_by_sku: dict[str, list[MiseEnPlaceBreakdownProjection]] = {}
    if not expand:
        for work_order in work_orders:
            recipe = work_order.recipe
            batch_size = _work_order_recipe_batch_size(work_order)
            if not batch_size:
                continue
            coefficient = _work_order_effective_quantity(work_order) / batch_size
            for item in _work_order_recipe_items(work_order):
                quantity = item.quantity if item.input_sku in active_recipes else item.gross
                breakdown_by_sku.setdefault(item.input_sku, []).append(
                    MiseEnPlaceBreakdownProjection(
                        recipe_name=recipe.name or recipe.ref,
                        output_sku=recipe.output_sku,
                        quantity_display=_preparation_measure(quantity * coefficient, item.unit),
                    )
                )

    product_names = _product_names(skus)
    availability = _ingredient_availability(skus)
    conversions = _counting_conversions(skus)

    lines = []
    for need in needs:
        # Saldo só para matéria-prima: pré-preparo é produzido na hora — "falta"
        # de estoque de massa seria ruído, não informação.
        available = None if need.has_recipe else availability.get(need.item_ref)
        # O insumo se separa pela bruta, a mesma da abertura do lote e da baixa: a
        # casca da cebola também sai do estoque. A limpa vai ao lado.
        needed = need.quantity if need.has_recipe else need.gross
        clean = f"(≈ {_preparation_measure(need.quantity, need.unit)} limpos)" if need.quantity < needed else ""
        # O pré-preparo se pesa na balança: o alvo é o mesmo do ticket "Por
        # preparo" (necessidade + margem, arredondada para cima à divisão).
        target = _scale_rounded(needed, need.unit) if need.has_recipe else needed
        margin_total = (
            target - (need.quantity - need.margin.total) if need.margin is not None else None
        )
        is_short = bool(available is not None and available < needed)
        lines.append(
            MiseEnPlaceLineProjection(
                sku=need.item_ref,
                name=_ingredient_name(need.item_ref, active_recipes=active_recipes, product_names=product_names),
                quantity_display=_preparation_measure(target, need.unit),
                unit="g" if units.dimension(need.unit) == units.MASS else need.unit,
                is_subrecipe=need.has_recipe,
                available_display=_preparation_measure(available, need.unit) if available is not None else "",
                is_short=is_short,
                breakdown=tuple(breakdown_by_sku.get(need.item_ref, ())),
                annotation=f"{_preparation_annotation(needed, need.unit, conversions.get(need.item_ref))} {clean}".strip(),
                margin_display=(
                    f"+ {_preparation_measure(margin_total, need.unit)} de margem"
                    if margin_total is not None
                    else ""
                ),
                margin_reason=need.margin.reason() if need.margin is not None else "",
                missing_display=_preparation_measure(needed - available, need.unit) if is_short else "",
            )
        )
    lines.sort(key=lambda line: (not line.is_subrecipe, line.name.lower()))

    return ProductionMiseEnPlaceProjection(
        selected_date=selected_date.isoformat(),
        selected_date_display=selected_date.strftime("%d/%m/%Y"),
        expanded=expand,
        lines=tuple(lines),
        has_lines=bool(lines),
        work_order_count=len(work_orders),
        has_stock_readings=bool(availability),
        yield_margin_applied=margin_applied,
        yield_margin_note=_YIELD_MARGIN_NOTE,
        access=access,
        purchase_url=purchase_url,
        previous_open_count=previous_open_count,
        previous_open_date=previous_open_date,
    )


#: Explicação de cabeçalho da margem. Curta de propósito: o detalhe por preparo
#: vive no ``margin_reason`` de cada linha.
_YIELD_MARGIN_NOTE = (
    "As massas já vêm com margem de segurança: meia divisão da balança por peça "
    "(o excesso esperado quando a régua é nunca sair abaixo do alvo), a perda da "
    "masseira por lote e uma folga para a variação. O que sobrar vira massa "
    "velha de amanhã, dentro do teto."
)


@dataclass(frozen=True)
class _CountingConversion:
    """A conversão que ajuda quem separa: rótulo, fator e a base do insumo."""

    label: str
    factor: Decimal
    base_unit: str
    is_approximate: bool


def _counting_conversions(skus: set[str]) -> dict[str, _CountingConversion]:
    """Conversão de contagem por insumo — dict vazio quando o Buyman não responde.

    Só conversões **ativas e sem fornecedor**: na bancada não há fornecedor em
    contexto, e a equivalência física ("1 ovo ≈ 50 g") é do insumo, não de quem
    vende. Quando o insumo tem mais de uma, vence a de **menor fator** — a
    unidade mais fina é a que se conta na mão ("ovo", não "caixa com 360").
    """
    if not skus:
        return {}
    try:
        from shopman.buyman.models import MaterialConversion

        rows = (
            MaterialConversion.objects.filter(
                material__sku__in=skus,
                is_active=True,
                supplier__isnull=True,
            )
            .select_related("material")
            .order_by("material__sku", "to_base_factor", "label")
        )
        conversions: dict[str, _CountingConversion] = {}
        for row in rows:
            conversions.setdefault(
                row.material.sku,
                _CountingConversion(
                    label=row.label,
                    factor=Decimal(row.to_base_factor),
                    base_unit=row.material.unit,
                    is_approximate=row.is_approximate,
                ),
            )
        return conversions
    except Exception:
        # Sem as conversões, a mise en place sai sem a contagem em unidade da casa.
        logger.warning("production.mise_en_place_conversions_failed", exc_info=True)
        return {}


def _preparation_annotation(quantity: Decimal, unit: str, conversion: _CountingConversion | None) -> str:
    """Ajuda curta para separar recipientes ou unidades antes da pesagem.

    Uma equivalência aproximada nunca ensina ao operador uma unidade física
    fracionária (``3,36 ovos``): arredonda para cima e mostra ``(≈ 4 un.)``.
    O peso continua sendo o alvo autoritativo. Grandezas contínuas reconhecidas
    (como litros) mantêm a fração e o rótulo; conversões convencionais exatas
    também preservam o rótulo declarado (``(3 potes de 100 g)``). Sem conversão
    segura, devolve ``""``: a lista nunca trava por causa da ajuda secundária.
    """
    if conversion is None or conversion.factor <= 0:
        return ""
    try:
        quantity_in_base = units.convert(quantity, unit, conversion.base_unit)
    except UnitError:
        # silêncio-deliberado: unidade sem conversão para a base não tem a ajuda secundária; a lista nunca trava por ela
        return ""
    converted = quantity_in_base / conversion.factor
    if conversion.is_approximate and units.dimension(conversion.label) not in {
        units.MASS,
        units.VOLUME,
    }:
        whole_units = converted.to_integral_value(rounding=ROUND_CEILING)
        return f"(≈ {_measure(whole_units, 'un.')})"
    prefix = "≈ " if conversion.is_approximate else ""
    return f"({prefix}{_measure(converted, keep_number_with_unit(conversion.label))})"


def _ingredient_availability(skus: set[str]) -> dict[str, Decimal]:
    """Saldo por insumo via Stockman, preserving a legitimate zero reading."""
    if not skus:
        return {}
    try:
        from shopman.stockman import stock
        from shopman.stockman.models import Quant

        observed_skus = set(Quant.objects.filter(sku__in=skus).values_list("sku", flat=True))
        return {sku: stock.available(sku) for sku in sorted(observed_skus - uncounted_material_skus(observed_skus))}
    except Exception:
        # Sem o estoque, a mise en place não avisa o insumo que falta.
        logger.warning("production.mise_en_place_availability_failed", exc_info=True)
        return {}


def build_production_dashboard(
    *,
    selected_date: date | None = None,
    position_ref: str = "",
    access: ProductionSurfaceAccess | None = None,
) -> ProductionDashboardProjection:
    """Build the dashboard projection for the selected production day."""
    selected_date = selected_date or timezone.localdate()
    access = access or _full_access()
    summary = craft.summary(date=selected_date, position_ref=position_ref or None)

    wos = list(
        WorkOrder.objects.filter(target_date=selected_date)
        .select_related("recipe")
        .prefetch_related("events", _waste_items_prefetch())
        .order_by("created_at")
    )
    if position_ref:
        wos = [wo for wo in wos if wo.position_ref == position_ref]

    finished = [wo for wo in wos if wo.status == WorkOrder.Status.FINISHED and wo.yield_rate is not None]
    if finished:
        average = sum((wo.yield_rate or Decimal("0")) for wo in finished) / Decimal(len(finished))
        average_yield_rate = f"{int(average * 100)}%"
    else:
        average_yield_rate = ""

    # Beta 05/11: "Planejado 159966.487" somava gramas de massa com peças de
    # pão. Cada total sai por unidade da ficha, e a capacidade é a média da
    # carga de cada ficha (planejado ÷ capacidade da MESMA ficha), nunca a soma.
    live = [wo for wo in wos if wo.status != WorkOrder.Status.VOID]
    output_units = _recipe_output_units({wo.recipe for wo in live})
    planned_by_recipe: dict[int, Decimal] = {}
    planned_amounts: list[tuple[str, Decimal]] = []
    for wo in live:
        planned_by_recipe[wo.recipe_id] = planned_by_recipe.get(wo.recipe_id, Decimal("0")) + wo.quantity
        planned_amounts.append((output_units.get(wo.recipe_id, ""), wo.quantity))
    loads: list[Decimal] = []
    recipes_by_pk = {wo.recipe_id: wo.recipe for wo in live}
    for recipe_pk, planned in planned_by_recipe.items():
        capacity = _decimal_meta(recipes_by_pk[recipe_pk].meta, "capacity_per_day")
        if capacity:
            loads.append(planned / capacity)
    capacity_percent = int(sum(loads, Decimal("0")) / len(loads) * 100) if loads else None

    # A perda do dia é a MESMA conta dos Relatórios (P2-16): declarada + rendeu
    # menos, lote a lote. Antes esta tela somava só as linhas de perda e
    # escondia a de processo.
    closed = [wo for wo in live if wo.status == WorkOrder.Status.FINISHED and wo.finished is not None]
    lookup = _ReportLookup()
    closed_rows = [(wo, _work_order_report_row(wo, lookup)) for wo in closed]
    by_unit: dict[str, dict[str, list]] = {}
    closed_loss: list[tuple[str, Decimal]] = []
    for wo, row in closed_rows:
        unit = output_units.get(wo.recipe_id, "")
        closed_loss.append((unit, Decimal(row.qty_loss)))
        bucket = by_unit.setdefault(row.unit_label, {"unit": unit, "total": [], "declared": [], "shortfall": []})
        bucket["total"].append((unit, Decimal(row.qty_loss)))
        bucket["declared"].append((unit, Decimal(row.loss_declared)))
        bucket["shortfall"].append((unit, Decimal(row.loss_shortfall)))
    # A frase não junta peça e quilo (P2-05; cada grandeza tem a sua coluna na tabela
    # logo abaixo) e diz quantos lotes tiveram perda, para bater com a lista ao lado.
    with_loss = sum(1 for _wo, row in closed_rows if Decimal(row.qty_loss) > 0)
    loss_hint = _loss_hint(with_loss, len(closed))
    rank = {"un.": 0, "kg": 1, "l": 2}

    def written(amounts, unit: str) -> str:
        text = _amounts_display(amounts)
        return text if text != "0" else _amount_display(unit, Decimal("0"))

    loss_by_unit = tuple(
        DayLossByUnitProjection(
            unit_label=label,
            total_display=written(data["total"], data["unit"]),
            declared_display=written(data["declared"], data["unit"]),
            shortfall_display=written(data["shortfall"], data["unit"]),
            heading=_GRANDEZA_HEADINGS.get(label, label),
        )
        for label, data in sorted(by_unit.items(), key=lambda item: rank.get(item[0], 3))
    )
    loss_lots = tuple(row for _wo, row in closed_rows if row.loss_parts)

    late = tuple(_late_projection(wo) for wo in wos if _is_late_started(wo))

    return ProductionDashboardProjection(
        selected_date=selected_date.isoformat(),
        selected_date_display=selected_date.strftime("%d/%m/%Y"),
        planned_orders=summary.planned_orders,
        planned_hint=_planned_hint(len(live)),
        started_orders=summary.started_orders,
        finished_orders=summary.finished_orders,
        void_orders=summary.void_orders,
        planned_qty=_qty(summary.planned_qty),
        started_qty=_qty(summary.started_qty),
        finished_qty=_qty(summary.finished_qty),
        loss_qty=_qty(summary.loss_qty),
        average_yield_rate=average_yield_rate,
        capacity_percent=capacity_percent,
        late_orders=late,
        access=access,
        planned_display=_amounts_display(planned_amounts),
        loss_display=_amounts_display(closed_loss),
        loss_hint=loss_hint,
        loss_by_unit=loss_by_unit,
        loss_lots=loss_lots,
    )


def _planned_hint(lots: int) -> str:
    """Quantos lotes o número do Planejado soma, no plural certo."""
    if lots == 0:
        return "Nenhum lote no plano do dia"
    if lots == 1:
        return "1 lote no plano do dia"
    return f"{lots} lotes no plano do dia"


def _loss_hint(with_loss: int, closed: int) -> str:
    """Quantos dos lotes finalizados tiveram perda (declarada ou rendeu menos)."""
    if closed == 0:
        return "Nenhum lote finalizado no dia"
    if with_loss == 0:
        return "Nenhum lote finalizado teve perda" if closed > 1 else "O lote finalizado não teve perda"
    if closed == 1:
        return "O lote finalizado teve perda"
    verb = "teve" if with_loss == 1 else "tiveram"
    return f"{with_loss} dos {closed} lotes finalizados {verb} perda"


def _ptbr_number(value: Decimal, max_decimals: int = 2) -> str:
    """1234.5 → "1.234,5"; inteiro sem casas."""
    quantized = value.quantize(Decimal(1).scaleb(-max_decimals)).normalize()
    if quantized == quantized.to_integral_value():
        quantized = quantized.quantize(Decimal(1))
    text = format(quantized, ",f")
    return text.replace(",", "\x00").replace(".", ",").replace("\x00", ".")


def _amounts_display(amounts) -> str:
    """Soma por grandeza e escreve cada uma com a sua unidade, em pt-BR.

    ``amounts`` é um iterável de ``(unidade, quantidade)``. Peça vira "un.",
    massa vira g (ou kg a partir de 1.000 g), volume vira ml (ou l a partir de
    1.000 ml). Grandezas diferentes ficam lado a lado, nunca somadas.
    """
    totals: dict[str, Decimal] = {}
    order: list[str] = []
    for unit, quantity in amounts:
        if quantity is None:
            continue
        dim = units.dimension(unit) if unit else units.COUNT
        if dim == units.MASS:
            key, value = units.MASS, units.convert(quantity, unit, "g")
        elif dim == units.VOLUME:
            key, value = units.VOLUME, units.convert(quantity, unit, "ml")
        elif dim == units.COUNT:
            key, value = units.COUNT, units.convert(quantity, unit or "un", "un")
        else:
            key, value = f"raw:{unit}", Decimal(quantity)
        if key not in totals:
            order.append(key)
            totals[key] = Decimal("0")
        totals[key] += value
    # Ordem fixa: peça, massa, volume (a mesma frase todo dia, em qualquer tela).
    rank = {units.COUNT: 0, units.MASS: 1, units.VOLUME: 2}
    parts: list[str] = []
    for key in sorted(order, key=lambda item: rank.get(item, 3)):
        value = totals[key]
        if not value:
            continue
        if key == units.COUNT:
            parts.append(join_qty(_ptbr_number(value), "un."))
        elif key == units.MASS:
            parts.append(join_qty(_ptbr_number(value / 1000), "kg") if value >= 1000 else join_qty(_ptbr_number(value), "g"))
        elif key == units.VOLUME:
            parts.append(join_qty(_ptbr_number(value / 1000), "l") if value >= 1000 else join_qty(_ptbr_number(value), "ml"))
        else:
            parts.append(join_qty(_ptbr_number(value), key.removeprefix("raw:")))
    return " · ".join(parts) if parts else "0"


def build_production_kds(
    *,
    selected_date: date | None = None,
    position_ref: str = "",
    access: ProductionSurfaceAccess | None = None,
) -> ProductionKDSProjection:
    """Build a KDS-style board for started production work orders."""
    selected_date = selected_date or timezone.localdate()
    access = access or _full_access()

    qs = (
        WorkOrder.objects.filter(
            target_date=selected_date,
            status=WorkOrder.Status.STARTED,
        )
        .select_related("recipe")
        .prefetch_related("events")
        .order_by("started_at", "created_at")
    )
    if position_ref:
        qs = qs.filter(position_ref=position_ref)

    work_orders = list(qs)
    version_refs = {
        str(((wo.meta or {}).get("_recipe_snapshot") or {}).get("version_ref") or "")
        for wo in work_orders
    }
    formulas_by_ref = _formula_versions({ref for ref in version_refs if ref})
    old_dough_skus = {
        str(ingredient.get("sku") or "")
        for formula in formulas_by_ref.values()
        for ingredient in formula.get("ingredients") or []
        if str(ingredient.get("sku") or "").startswith("MASSA-VELHA-")
    }
    batches_by_sku = _available_old_dough_batches(old_dough_skus)
    cards = tuple(
        _build_production_kds_card(
            wo,
            access=access,
            formula=formulas_by_ref.get(
                str(((wo.meta or {}).get("_recipe_snapshot") or {}).get("version_ref") or ""),
                {},
            ),
            batches_by_sku=batches_by_sku,
        )
        for wo in work_orders
    )

    return ProductionKDSProjection(
        selected_date=selected_date.isoformat(),
        selected_date_display=selected_date.strftime("%d/%m/%Y"),
        cards=cards,
        total_count=len(cards),
        late_count=sum(1 for card in cards if card.timer_status_code == "late"),
        access=access,
        actions=_kds_actions(cards, access=access),
    )


def build_qc_kiosk(
    *,
    selected_date: date | None = None,
    access: ProductionSurfaceAccess | None = None,
) -> QCKioskProjection:
    """O quiosque do fournil (ADR-017 §9): fornadas do dia + catálogos de QC.

    Painel de ORDENS, não de SKU: a ordem já traz forno, previsto e horário, e
    é o previsto que faz a fornada normal fechar em poucos toques (QC-FORNADA
    §5). Abertas primeiro (started pela ordem de início, depois planned);
    fechadas ao fim, esmaecidas, carregando a partição que declararam.
    """
    from shopman.shop.models import QualityDefect, QualityGrade

    selected_date = selected_date or timezone.localdate()
    access = access or _full_access()

    grades = tuple(
        QCGradeProjection(
            ref=g.ref,
            label=g.label,
            rank=g.rank,
            markdown_percent=g.markdown_percent,
            is_default=g.is_default,
        )
        for g in QualityGrade.objects.filter(is_active=True).order_by("-rank")
    )
    defects = tuple(
        QCDefectProjection(ref=d.ref, label=d.label, hint=d.hint, forces_discard=d.forces_discard)
        for d in QualityDefect.objects.filter(is_active=True, kind=QualityDefect.Kind.LOSS).order_by("position", "ref")
    )
    yield_reasons = tuple(
        QCYieldReasonProjection(
            ref=d.ref,
            label=d.label,
            kind="shortfall" if d.kind == QualityDefect.Kind.YIELD_SHORTFALL else "overshoot",
            measure=d.measure,
        )
        for d in QualityDefect.objects.filter(is_active=True)
        .exclude(kind=QualityDefect.Kind.LOSS)
        .order_by("position", "ref")
    )
    markdown_by_ref = {g.ref: g.markdown_percent for g in grades}
    default_markdown = next((g.markdown_percent for g in grades if g.is_default), 0)

    work_orders = [
        work_order
        for work_order in (
            # A Finalização lista o lote que entrou no forno (#3654): o planejado ainda
            # não passou pelo Confirmar, que é o gesto da Produção, e não tem o que finalizar.
            WorkOrder.objects.filter(
                target_date=selected_date,
                status__in=(WorkOrder.Status.STARTED, WorkOrder.Status.FINISHED),
            )
            .select_related("recipe")
            .prefetch_related("events")
            .order_by("started_at", "created_at")
        )
        if _can_view_work_order(work_order, access)
    ]
    promised = _promised_on(
        {wo.output_sku for wo in work_orders if wo.status != WorkOrder.Status.FINISHED},
        selected_date,
    )

    partitions = _qc_closed_partitions(
        [wo.pk for wo in work_orders if wo.status == WorkOrder.Status.FINISHED],
        markdown_by_ref=markdown_by_ref,
        default_markdown=default_markdown,
    )

    finished_orders = [wo for wo in work_orders if wo.status == WorkOrder.Status.FINISHED]
    gate = _qc_gate_facts(finished_orders, selected_date=selected_date)
    output_units = _recipe_output_units({wo.recipe for wo in work_orders})

    now = timezone.now()
    open_cards: list[QCOrderCardProjection] = []
    closed_cards: list[QCOrderCardProjection] = []
    for wo in work_orders:
        closed = wo.status == WorkOrder.Status.FINISHED
        (
            full_qty,
            discounted_qty,
            loss_qty,
            effective_partition,
            correction_count,
            last_correction_at_display,
        ) = partitions.get(wo.pk, (None, None, None, (), 0, ""))
        elapsed = 0
        if wo.started_at and not closed:
            elapsed = max(0, int((now - wo.started_at).total_seconds() // 60))
        started_qty = _wo_started_qty(wo)
        quality_reviewed = any(
            event.kind
            in {
                WorkOrderEvent.Kind.QUALITY_REVIEWED,
                WorkOrderEvent.Kind.QUALITY_CORRECTED,
            }
            for event in wo.events.all()
        )
        card = QCOrderCardProjection(
            pk=wo.pk,
            ref=wo.ref,
            rev=wo.rev,
            recipe_name=wo.recipe.name or wo.recipe.ref,
            output_sku=wo.output_sku,
            position_ref=wo.position_ref,
            position_name=_position_names().get(wo.position_ref or "", ""),
            status=str(wo.status),
            planned_qty=_qty(wo.quantity),
            started_qty=_qty(started_qty) if started_qty is not None else "",
            started_at_display=(format_clock(wo.started_at) if wo.started_at else ""),
            elapsed_minutes=elapsed,
            can_close=access.can_close_qc and wo.status == WorkOrder.Status.STARTED,
            closed=closed,
            can_correct=closed and access.can_correct_qc,
            quality_reviewed=quality_reviewed,
            partition=effective_partition,
            correction_count=correction_count,
            last_correction_at_display=last_correction_at_display,
            promised=None if closed else promised.get(wo.output_sku),
            full_price_qty=_qty(full_qty) if full_qty is not None else "",
            discounted_qty=_qty(discounted_qty) if discounted_qty is not None else "",
            loss_qty=_qty(loss_qty) if loss_qty is not None else "",
            **(gate.get(wo.pk, {}) if closed else {}),
            output_unit=output_units.get(wo.recipe_id, ""),
        )
        (closed_cards if closed else open_cards).append(card)

    # Abertas na ordem do forno (started_at); fechadas ao fim, mais recente primeiro.
    closed_cards.reverse()
    cards = tuple(open_cards + closed_cards)

    previous_open_count, previous_open_date = _previous_open(selected_date, access)

    recipes = tuple(
        RecipeOptionProjection(pk=r.pk, ref=r.ref, name=r.name or r.output_sku or r.ref)
        for r in (
            Recipe.objects.filter(is_active=True, production_mode=ProductionMode.BATCH).order_by("name", "ref")
            if access.can_quick_finish
            else ()
        )
    )
    from shopman.backstage.models import OvenRun

    started_refs = [card.ref for card in cards if card.status == WorkOrder.Status.STARTED]
    open_oven_runs = OvenRun.objects.filter(
        work_order_ref__in=started_refs,
        status="open",
    ).values_list("work_order_ref", "armed_at", "planned_seconds")
    oven_until: dict[str, str] = {}
    for work_order_ref, armed_at, planned_seconds in open_oven_runs:
        oven_until[work_order_ref] = format_clock(armed_at + timedelta(seconds=planned_seconds or 0))
    open_oven_refs = set(oven_until)
    if oven_until:
        cards = tuple(
            replace(card, oven_until_display=oven_until[card.ref]) if card.ref in oven_until else card
            for card in cards
        )

    return QCKioskProjection(
        selected_date=selected_date.isoformat(),
        selected_date_display=selected_date.strftime("%d/%m/%Y"),
        orders=cards,
        closed_count=len(closed_cards),
        total_count=len(cards),
        grades=grades,
        defects=defects,
        recipes=recipes,
        yield_reasons=yield_reasons,
        previous_open_count=previous_open_count,
        previous_open_date=previous_open_date,
        access=access,
        actions=_qc_actions(
            cards,
            recipes,
            selected_date=selected_date,
            open_oven_refs=open_oven_refs,
            access=access,
        ),
    )


QC_TYPICAL_LOSS_DAYS = 28
QC_TYPICAL_LOSS_MIN_LOTS = 3


def qc_partition_is_clean(partition, *, anchor, default_grade_ref: str) -> bool:
    """Lote finalizado SEM exceção, a regra única do portão de qualidade em lote.

    Estrita de propósito (decisão do dono, 03/10: na dúvida, olha um humano):
    sem perda, sem desconto (markdown congelado do lote = 0), todo grupo no
    grau padrão e sem defeito, e a contagem igual ao que entrou no forno.
    Partição ilegível ou âncora ausente é exceção, nunca "limpo".
    """
    if not partition or anchor is None:
        return False
    total = Decimal("0")
    for group in partition:
        quantity = Decimal(str(group.get("quantity") or "0"))
        if quantity <= 0:
            continue
        if group.get("loss"):
            return False
        if int(group.get("markdown_percent") or 0) > 0:
            return False
        if str(group.get("quality_defect_ref") or ""):
            return False
        if str(group.get("quality_grade_ref") or default_grade_ref) != default_grade_ref:
            return False
        total += quantity
    return total > 0 and total == Decimal(str(anchor))


def quality_review_batch_ref(items) -> str:
    """Ref da ação "confirmar em lote", presa ao CONJUNTO exato (pk e revisão).

    A prova assinada da projeção cobre esta ref; o servidor recalcula a partir
    dos itens recebidos. Um lote a mais, a menos ou com outra revisão muda a
    ref e a ação deixa de valer.
    """
    pairs = sorted((int(item["work_order_id"]), int(item["expected_rev"])) for item in items)
    digest = hashlib.sha256(",".join(f"{pk}@{rev}" for pk, rev in pairs).encode()).hexdigest()[:32]
    return f"review_qc_batch:{digest}"


def _actor_display_names(actors: set[str]) -> dict[str, str]:
    """``production:<username>`` → primeiro nome do usuário (ou o username)."""
    usernames = {actor: actor.split(":", 1)[1] if ":" in actor else actor for actor in actors if actor}
    if not usernames:
        return {}
    from django.contrib.auth import get_user_model

    names = {
        username: (first_name or username)
        for username, first_name in get_user_model()
        .objects.filter(username__in=set(usernames.values()))
        .values_list("username", "first_name")
    }
    return {actor: names.get(username, username) for actor, username in usernames.items()}


def _qc_gate_facts(finished_orders: list[WorkOrder], *, selected_date: date) -> dict[int, dict]:
    """Fatos do portão de qualidade por lote finalizado (P19): exceção, quem
    fechou, perda típica da receita e a fila "Me avise" que a confirmação libera."""
    if not finished_orders:
        return {}
    from shopman.craftsman.models import WorkOrderItem

    from shopman.shop.services import quality as quality_service

    default_grade = quality_service.default_grade_ref()
    partitions = quality_service.effective_partitions(finished_orders)

    finished_events = {}
    for wo in finished_orders:
        events = sorted(
            (event for event in wo.events.all() if event.kind == WorkOrderEvent.Kind.FINISHED),
            key=lambda event: event.seq,
        )
        if events:
            finished_events[wo.pk] = events[-1]
    names = _actor_display_names({str(event.actor or "") for event in finished_events.values()})

    recipe_ids = {wo.recipe_id for wo in finished_orders}
    window_start = selected_date - timedelta(days=QC_TYPICAL_LOSS_DAYS)
    history = WorkOrder.objects.filter(
        recipe_id__in=recipe_ids,
        status=WorkOrder.Status.FINISHED,
        target_date__gte=window_start,
        target_date__lt=selected_date,
    )
    lots = dict(history.values("recipe_id").annotate(n=Count("pk")).values_list("recipe_id", "n"))
    losses = dict(
        WorkOrderItem.objects.filter(work_order__in=history, kind=WorkOrderItem.Kind.WASTE)
        .values("work_order__recipe_id")
        .annotate(total=Sum("quantity"))
        .values_list("work_order__recipe_id", "total")
    )
    typical: dict[int, str] = {}
    for recipe_id, count in lots.items():
        if count >= QC_TYPICAL_LOSS_MIN_LOTS:
            average = (Decimal(str(losses.get(recipe_id) or 0)) / count).quantize(Decimal("0.1"))
            typical[recipe_id] = _qty(average)

    try:
        from shopman.shop.adapters import audience_sources

        waiting = audience_sources.pending_bake_alert_counts(wo.output_sku for wo in finished_orders)
    except Exception:
        logger.debug("qc_gate.alert_waiting_unavailable", exc_info=True)
        waiting = None

    facts: dict[int, dict] = {}
    for wo in finished_orders:
        clean = qc_partition_is_clean(
            partitions.get(wo.pk, []),
            anchor=_wo_started_qty(wo),
            default_grade_ref=default_grade,
        )
        event = finished_events.get(wo.pk)
        facts[wo.pk] = {
            "quality_exception": not clean,
            "closed_by": names.get(str(event.actor or ""), "") if event else "",
            "closed_at_display": (
                timezone.localtime(wo.finished_at).strftime("%H:%M") if wo.finished_at else ""  # hora-ok: contrato HH:MM, a tela ordena por ele e formata ao exibir
            ),
            "typical_loss_qty": typical.get(wo.recipe_id, ""),
            "alert_waiting_count": None if waiting is None else int(waiting.get(wo.output_sku, 0)),
        }
    return facts


def _qc_closed_partitions(
    finished_pks: list[int],
    *,
    markdown_by_ref: dict[str, int],
    default_markdown: int,
) -> dict[
    int,
    tuple[
        Decimal,
        Decimal,
        Decimal,
        tuple[QCPartitionGroupProjection, ...],
        int,
        str,
    ],
]:
    """Partição (a preço cheio, com desconto, perda) por lote finalizado.

    "Com desconto" é o FATO CONGELADO do lote (``Batch.nonconformity_percent``
    gravado no finish) — nunca a tabela de markdown atual: editar o percentual
    de um grau no Admin não pode reescrever a leitura de fornada já fechada. A
    tabela só entra como fallback para linha sem lote (finish escalar antigo).
    Linha OUTPUT sem grau conta no grupo do grau padrão — mesma regra da
    derivação em ``shop.services.quality``.
    """
    if not finished_pks:
        return {}
    from shopman.craftsman.models import WorkOrderEvent, WorkOrderItem
    from shopman.stockman.models import Batch

    corrections: dict[int, list[tuple[dict, object]]] = {}
    for wo_id, payload, created_at in (
        WorkOrderEvent.objects.filter(
            work_order_id__in=finished_pks,
            kind=WorkOrderEvent.Kind.QUALITY_CORRECTED,
        )
        .order_by("work_order_id", "seq")
        .values_list("work_order_id", "payload", "created_at")
    ):
        corrections.setdefault(wo_id, []).append((payload or {}, created_at))

    grouped_lines: dict[int, list[dict]] = {}
    lines = list(
        WorkOrderItem.objects.filter(
            work_order_id__in=finished_pks,
            kind__in=(WorkOrderItem.Kind.OUTPUT, WorkOrderItem.Kind.WASTE),
        ).values_list(
            "work_order_id",
            "kind",
            "quality_grade_ref",
            "quality_defect_ref",
            "quantity",
            "batch_ref",
        )
    )
    batch_refs = [row[5] for row in lines if row[5]]
    for rows in corrections.values():
        batch_refs.extend(
            str(group.get("batch_ref") or "")
            for group in rows[-1][0].get("after_partition", [])
            if group.get("batch_ref")
        )
    lot_percent = dict(Batch.objects.filter(ref__in=batch_refs).values_list("ref", "nonconformity_percent"))

    for wo_id, kind, grade_ref, defect_ref, quantity, batch_ref in lines:
        grouped_lines.setdefault(wo_id, []).append(
            {
                "quantity": str(quantity),
                "quality_grade_ref": grade_ref or "",
                "quality_defect_ref": defect_ref or "",
                "loss": kind == WorkOrderItem.Kind.WASTE,
                "batch_ref": batch_ref or "",
            }
        )

    result = {}
    for wo_id in finished_pks:
        correction_rows = corrections.get(wo_id, [])
        groups = (
            list(correction_rows[-1][0].get("after_partition", [])) if correction_rows else grouped_lines.get(wo_id, [])
        )
        full = discounted = loss = Decimal("0")
        projected: list[QCPartitionGroupProjection] = []
        for group in groups:
            qty = Decimal(str(group.get("quantity") or "0"))
            is_loss = bool(group.get("loss"))
            grade_ref = str(group.get("quality_grade_ref") or "")
            defect_ref = str(group.get("quality_defect_ref") or "")
            batch_ref = str(group.get("batch_ref") or "")
            if is_loss:
                loss += qty
            elif (
                lot_percent[batch_ref]
                if batch_ref in lot_percent
                else (markdown_by_ref.get(grade_ref, default_markdown) if grade_ref else default_markdown)
            ) > 0:
                discounted += qty
            else:
                full += qty
            projected.append(
                QCPartitionGroupProjection(
                    quantity=_qty(qty),
                    quality_grade_ref=grade_ref,
                    quality_defect_ref=defect_ref,
                    loss=is_loss,
                )
            )
        last_at = correction_rows[-1][1] if correction_rows else None
        result[wo_id] = (
            full,
            discounted,
            loss,
            tuple(projected),
            len(correction_rows),
            format_local(last_at, "%d/%m {clock}") if last_at else "",
        )
    return result


def build_production_reports(
    filters: dict | ProductionReportFilters | None = None,
    *,
    access: ProductionSurfaceAccess | None = None,
) -> ProductionReportsProjection:
    """Build production report rows for the requested filter set."""
    access = access or _full_access()
    normalized = _normalize_report_filters(filters)
    qs = _report_queryset(normalized)
    work_orders = list(qs)
    lookup = _ReportLookup()
    history_rows = tuple(_work_order_report_row(wo, lookup) for wo in work_orders)

    recipes, positions = _report_options()

    return ProductionReportsProjection(
        filters=normalized,
        history_rows=history_rows,
        operator_rows=_operator_productivity_rows(work_orders, lookup),
        waste_rows=_recipe_waste_rows(work_orders, lookup),
        quality_rows=_quality_report_rows(work_orders),
        available_recipes=recipes,
        available_positions=positions,
        access=access,
    )


def _report_options():
    recipes = tuple(
        RecipeOptionProjection(pk=r.pk, ref=r.ref, name=r.name or r.output_sku or r.ref)
        for r in Recipe.objects.filter(is_active=True, production_mode=ProductionMode.BATCH).order_by("name", "ref")
    )
    positions = tuple(
        PositionOptionProjection(pk=p.pk, ref=p.ref, name=p.name, is_default=p.is_default)
        for p in Position.objects.all().order_by("name")
    )
    return recipes, positions


def _report_dataset_revision(qs, report_kind: str) -> str:
    """Cheap revision stamp used to reject cursors after any source mutation."""

    summary = qs.aggregate(count=Count("pk"), max_pk=Max("pk"), max_updated=Max("updated_at"), rev_sum=Sum("rev"))
    event_summary = WorkOrderEvent.objects.filter(work_order__in=qs).aggregate(
        count=Count("pk"), max_pk=Max("pk")
    )
    recipe_summary = Recipe.objects.filter(work_orders__in=qs).aggregate(
        count=Count("pk", distinct=True), max_updated=Max("updated_at")
    )
    item_summary = {}
    quality_catalog = ()
    if report_kind == "quality":
        from shopman.craftsman.models import WorkOrderItem

        from shopman.shop.models import QualityDefect, QualityGrade

        item_summary = WorkOrderItem.objects.filter(work_order__in=qs).aggregate(
            count=Count("pk"), max_pk=Max("pk")
        )
        quality_catalog = (
            tuple(QualityGrade.objects.order_by("pk").values_list("pk", "ref", "label", "is_default")),
            tuple(QualityDefect.objects.order_by("pk").values_list("pk", "ref", "label")),
        )
    payload = {
        "work_orders": {key: str(value or "") for key, value in summary.items()},
        "events": event_summary,
        "recipes": {key: str(value or "") for key, value in recipe_summary.items()},
        "items": item_summary,
        "quality_catalog": quality_catalog,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()[:24]


def _history_ordering(sort: str) -> tuple[str, ...]:
    return {
        "date_asc": ("target_date", "pk"),
        "date_desc": ("-target_date", "-pk"),
        "name_asc": ("recipe__name", "pk"),
        "name_desc": ("-recipe__name", "-pk"),
        "quantity_asc": ("quantity", "pk"),
        "quantity_desc": ("-quantity", "-pk"),
    }.get(sort, ("target_date", "recipe__ref", "ref"))


def _quality_report_rows_queryset(qs) -> tuple[QualityReportRow, ...]:
    from shopman.shop.models import QualityDefect, QualityGrade
    from shopman.shop.services import quality as quality_service

    grade_labels = dict(QualityGrade.objects.values_list("ref", "label"))
    defect_labels = dict(QualityDefect.objects.values_list("ref", "label"))
    grouped: dict[tuple[str, str, str], dict[str, object]] = {}
    recipe_totals: dict[str, Decimal] = {}
    batch = []
    work_orders = qs.filter(status=WorkOrder.Status.FINISHED).prefetch_related(None).iterator(chunk_size=200)
    for work_order in work_orders:
        batch.append(work_order)
        if len(batch) == 200:
            _accumulate_effective_quality(
                batch,
                quality_service.effective_partitions(batch, strict=True),
                grouped,
                recipe_totals,
            )
            batch = []
    if batch:
        _accumulate_effective_quality(
            batch,
            quality_service.effective_partitions(batch, strict=True),
            grouped,
            recipe_totals,
        )
    return _finalize_quality_rows(grouped, recipe_totals, grade_labels, defect_labels)


def _accumulate_effective_quality(work_orders, partitions, grouped, recipe_totals) -> None:
    """Fold canonical effective QC partitions into report groups."""

    for work_order in work_orders:
        recipe_ref = work_order.recipe.ref
        recipe_name = work_order.recipe.name or recipe_ref
        for group in partitions.get(work_order.pk, ()):
            loss = bool(group.get("loss"))
            defect_ref = str(group.get("quality_defect_ref") or "")
            if loss and not defect_ref:
                continue
            grade_ref = "" if loss else str(group.get("quality_grade_ref") or "")
            quantity = Decimal(str(group.get("quantity") or "0"))
            key = (recipe_ref, grade_ref, defect_ref)
            bucket = grouped.setdefault(key, {"name": recipe_name, "qty": Decimal("0")})
            bucket["qty"] = bucket["qty"] + quantity
            recipe_totals[recipe_ref] = recipe_totals.get(recipe_ref, Decimal("0")) + quantity


def _finalize_quality_rows(grouped, recipe_totals, grade_labels, defect_labels) -> tuple[QualityReportRow, ...]:
    return tuple(
        QualityReportRow(
            recipe_ref=recipe_ref,
            recipe_name=str(data["name"]),
            grade_ref=grade_ref,
            grade_label=grade_labels.get(grade_ref, grade_ref) if grade_ref else "Descarte",
            defect_ref=defect_ref,
            defect_label=defect_labels.get(defect_ref, defect_ref),
            quantity=_qty(Decimal(data["qty"])),
            share=f"{int(Decimal(data['qty']) * 100 / recipe_totals[recipe_ref])}%",
        )
        for (recipe_ref, grade_ref, defect_ref), data in sorted(grouped.items())
    )


def build_production_report_page(
    filters: dict,
    *,
    sort: str,
    offset: int,
    page_size: int,
    access: ProductionSurfaceAccess | None = None,
) -> tuple[ProductionReportsProjection, int, str, bool]:
    """Build only the selected report and enforce the database/page memory bound."""

    access = access or _full_access()
    normalized = _normalize_report_filters(filters)
    qs = _report_queryset(normalized)
    revision = _report_dataset_revision(qs, normalized.report_kind)
    rows = dict.fromkeys(_REPORT_ROWS_FIELD.values(), ())
    field = _REPORT_ROWS_FIELD[normalized.report_kind]

    if normalized.report_kind == "history":
        total = qs.count()
        page_qs = qs.order_by(*_history_ordering(sort))[offset : offset + page_size]
        lookup = _ReportLookup()
        rows[field] = tuple(_work_order_report_row(work_order, lookup) for work_order in page_qs)
    else:
        work_orders = qs.iterator(chunk_size=200)
        if normalized.report_kind == "operator_productivity":
            selected = _operator_productivity_rows(work_orders)
        elif normalized.report_kind == "recipe_waste":
            selected = _recipe_waste_rows(work_orders)
        else:
            selected = _quality_report_rows_queryset(qs)
        shell = ProductionReportsProjection(
            filters=normalized,
            history_rows=(),
            operator_rows=(),
            waste_rows=(),
            quality_rows=(),
            available_recipes=(),
            available_positions=(),
            access=access,
        )
        sorted_reports = sort_production_reports(replace(shell, **{field: selected}), sort)
        selected = getattr(sorted_reports, field)
        total = len(selected)
        rows[field] = selected[offset : offset + page_size]

    recipes, positions = _report_options()
    final_revision = _report_dataset_revision(qs, normalized.report_kind)
    reports = ProductionReportsProjection(
        filters=normalized,
        available_recipes=recipes,
        available_positions=positions,
        access=access,
        source_revision=final_revision,
        **rows,
    )
    return reports, total, final_revision, revision == final_revision


def iter_production_report_rows(filters: dict, *, sort: str):
    """Iterate one selected report without materializing source work orders."""

    normalized = _normalize_report_filters(filters)
    qs = _report_queryset(normalized)
    if normalized.report_kind == "history":
        lookup = _ReportLookup()
        for work_order in qs.order_by(*_history_ordering(sort)).iterator(chunk_size=200):
            yield _work_order_report_row(work_order, lookup)
    else:
        if normalized.report_kind == "quality":
            rows = _quality_report_rows_queryset(qs)
        elif normalized.report_kind == "operator_productivity":
            rows = _operator_productivity_rows(qs.iterator(chunk_size=200))
        else:
            rows = _recipe_waste_rows(qs.iterator(chunk_size=200))
        shell = ProductionReportsProjection(
            filters=normalized,
            history_rows=(),
            operator_rows=(),
            waste_rows=(),
            quality_rows=(),
            available_recipes=(),
            available_positions=(),
            access=_full_access(),
        )
        field = _REPORT_ROWS_FIELD[normalized.report_kind]
        shell = replace(shell, **{field: rows})
        yield from getattr(sort_production_reports(shell, sort), field)


def production_report_revision(filters: dict) -> str:
    """Return the revision stamp used by paging and prepared exports."""

    normalized = _normalize_report_filters(filters)
    return _report_dataset_revision(_report_queryset(normalized), normalized.report_kind)


_REPORT_ROWS_FIELD = {
    "history": "history_rows",
    "operator_productivity": "operator_rows",
    "recipe_waste": "waste_rows",
    "quality": "quality_rows",
}


def sort_production_reports(
    reports: ProductionReportsProjection,
    sort: str,
) -> ProductionReportsProjection:
    """Sort only the selected operational report with stable row tie-breakers."""

    field = _REPORT_ROWS_FIELD[reports.filters.report_kind]
    rows = getattr(reports, field)
    if sort == "default":
        return reports

    descending = sort.endswith("_desc")

    def row_key(row):
        if sort.startswith("date_"):
            primary = row.date
        elif sort.startswith("name_"):
            primary = getattr(row, "operator_name", getattr(row, "recipe_name", ""))
            primary = primary.casefold()
        elif reports.filters.report_kind == "history":
            primary = Decimal(row.qty_planned or "0")
        elif reports.filters.report_kind == "operator_productivity":
            primary = Decimal(row.qty_total or "0")
        elif reports.filters.report_kind == "recipe_waste":
            primary = Decimal(row.loss_total or "0")
        else:
            primary = Decimal(row.quantity or "0")
        return primary, repr(row)

    return replace(reports, **{field: tuple(sorted(rows, key=row_key, reverse=descending))})


# ── Internals ──────────────────────────────────────────────────────────


def _production_counts(
    work_orders: tuple[WorkOrderCardProjection, ...],
) -> ProductionCountsProjection:
    """Compute aggregates from the already-authorized cards only."""

    by_status = {
        status: tuple(card for card in work_orders if card.status == status) for status in WorkOrder.Status.values
    }
    return ProductionCountsProjection(
        total=len(work_orders),
        planned=len(by_status[WorkOrder.Status.PLANNED]),
        started=len(by_status[WorkOrder.Status.STARTED]),
        finished=len(by_status[WorkOrder.Status.FINISHED]),
        void=len(by_status[WorkOrder.Status.VOID]),
        planned_qty=_sum_qty(list(work_orders), "planned_qty"),
        started_qty=_sum_qty(list(work_orders), "started_qty"),
        finished_qty=_sum_qty(list(work_orders), "finished_qty"),
        loss_qty=_sum_qty(list(work_orders), "loss"),
    )


def _order_due_time(order) -> str:
    """O começo da janela combinada com o cliente ("08:30"); vazio sem hora marcada."""
    slot = str((order.data or {}).get("delivery_time_slot") or "").strip()
    if not slot:
        return ""
    try:
        from shopman.shop.services.fulfillment_window import window_start_time

        start = window_start_time(slot)
    except Exception:
        # Sem a hora, a encomenda perde a ordem pelo horário de retirada.
        logger.warning("production.order_due_time_failed ref=%s", order.ref, exc_info=True)
        return ""
    return start.strftime("%H:%M") if start else ""  # hora-ok: contrato HH:MM, a tela ordena por ele e formata ao exibir


def _prime_base_recipe_usages(recipes: list[Recipe]) -> None:
    """Attach base-recipe usage projections without a query per card/row."""

    if not recipes:
        return
    recipe_ids = {recipe.pk for recipe in recipes}
    items_by_recipe: dict[int, list[_RecipeItemData]] = {}
    for item in RecipeItem.objects.filter(
        recipe_id__in=recipe_ids,
        is_optional=False,
    ).order_by("sort_order"):
        items_by_recipe.setdefault(item.recipe_id, []).append(
            _RecipeItemData(
                input_sku=item.input_sku,
                quantity=Decimal(str(item.quantity)),
                gross=item.gross_quantity,
                unit=item.unit,
                sort_order=item.sort_order,
            )
        )
    input_skus = {item.input_sku for items in items_by_recipe.values() for item in items}
    base_by_output = {
        recipe.output_sku: recipe
        for recipe in Recipe.objects.filter(
            is_active=True,
            output_sku__in=input_skus,
        )
    }

    for recipe in recipes:
        usages = tuple(
            BaseRecipeUsageProjection(
                ref=base_by_output[item.input_sku].ref,
                output_sku=base_by_output[item.input_sku].output_sku,
                name=(base_by_output[item.input_sku].name or base_by_output[item.input_sku].output_sku),
                quantity_display=_measure(item.quantity, item.unit),
                per_unit_display=_measure(
                    item.quantity / Decimal(str(recipe.batch_size)),
                    item.unit,
                ),
            )
            for item in items_by_recipe.get(recipe.pk, ())
            if item.input_sku in base_by_output and recipe.batch_size
        )
        recipe._production_base_recipe_usages = usages


def _build_wo_card(
    wo: WorkOrder,
    *,
    access: ProductionSurfaceAccess | None = None,
) -> WorkOrderCardProjection:
    access = access or _full_access()
    started_qty = _wo_started_qty(wo)
    finished_qty = wo.finished
    loss = ""
    yield_rate = ""
    base_usages = _base_recipe_usages(wo.recipe)

    if finished_qty is not None:
        base = started_qty or wo.quantity
        if base:
            loss_val = max(base - finished_qty, Decimal("0"))
            loss = _qty(loss_val)
            rate = (finished_qty / base * 100) if base else Decimal("0")
            yield_rate = f"{int(rate)}%"

    return WorkOrderCardProjection(
        pk=wo.pk,
        ref=wo.ref,
        rev=int(wo.rev or 0),
        recipe_pk=wo.recipe_id,
        recipe_ref=wo.recipe.ref,
        recipe_name=wo.recipe.name or wo.recipe.output_sku or wo.recipe.ref,
        base_usages=base_usages,
        output_sku=wo.output_sku,
        status=wo.status,
        status_label=WO_STATUS_LABELS.get(wo.status, wo.status),
        tone=WO_STATUS_TONES.get(wo.status, "neutral"),
        planned_qty=_qty(wo.quantity),
        started_qty=_qty(started_qty) if started_qty is not None else "",
        finished_qty=_qty(finished_qty) if finished_qty is not None else "",
        yield_rate=yield_rate,
        loss=loss,
        operator_ref=wo.operator_ref or "",
        position_ref=wo.position_ref or "",
        target_date_display=wo.target_date.strftime("%d/%m/%Y") if wo.target_date else "",
        started_at_display=_format_datetime(wo.started_at) if hasattr(wo, "started_at") and wo.started_at else "",
        created_at_display=_format_datetime(wo.created_at),
        progress_pct=_work_order_progress_pct(wo),
        can_void=(access.can_void and wo.status in (WorkOrder.Status.PLANNED, WorkOrder.Status.STARTED)),
        position_name=_position_names().get(wo.position_ref or "", ""),
        created_at_time=(
            timezone.localtime(wo.created_at).strftime("%H:%M") if wo.created_at else ""  # hora-ok: contrato HH:MM, a tela ordena por ele e formata ao exibir
        ),
        suggested_qty=_recorded_suggested_qty(wo),
    )


def _recorded_suggested_qty(wo: WorkOrder) -> str:
    """A sugestão que o último plano do lote gravou (``meta.formula_basis``), ou ""."""
    basis = (wo.meta or {}).get("formula_basis")
    if not isinstance(basis, dict):
        return ""
    value = basis.get("suggested_quantity")
    if value in (None, ""):
        return ""
    try:
        return _qty(Decimal(str(value)))
    except (ArithmeticError, ValueError):
        # A sugestão gravada por nós ficou torta: a tela não mostra o que foi sugerido.
        logger.warning("production.suggested_qty_unreadable value=%r", value)
        return ""


def _position_names() -> dict[str, str]:
    """Nomes dos postos (forno, bancada): poucos, lidos uma vez a cada 30 s."""
    from django.core.cache import cache

    names = cache.get("production:position_names")
    if names is None:
        names = dict(Position.objects.values_list("ref", "name"))
        cache.set("production:position_names", names, 30)
    return names


def _build_production_kds_card(
    wo: WorkOrder,
    *,
    access: ProductionSurfaceAccess,
    formula: dict | None = None,
    batches_by_sku: dict[str, tuple[ProductionAvailableBatchProjection, ...]] | None = None,
) -> ProductionKDSCardProjection:
    now = timezone.now()
    started_at = wo.started_at or wo.created_at
    elapsed = max(0, int((now - started_at).total_seconds()))
    target_minutes = _target_minutes(wo)
    target_seconds = target_minutes * 60
    if elapsed < target_seconds:
        timer_status_code = "on_time"
        timer_tone = "success"
    elif elapsed < target_seconds * 2:
        timer_status_code = "warning"
        timer_tone = "warning"
    else:
        timer_status_code = "late"
        timer_tone = "danger"

    return ProductionKDSCardProjection(
        pk=wo.pk,
        ref=wo.ref,
        rev=wo.rev,
        output_sku=wo.output_sku,
        recipe_name=wo.recipe.name or wo.recipe.ref,
        started_qty=_qty(_wo_started_qty(wo) or wo.quantity),
        operator_ref=wo.operator_ref or "",
        position_ref=wo.position_ref or "",
        started_at_display=_format_datetime(started_at),
        elapsed_seconds=elapsed,
        elapsed_minutes=elapsed // 60,
        target_seconds=target_seconds,
        timer_status_code=timer_status_code,
        timer_tone=timer_tone,
        can_finish=access.can_close_qc,
        order_refs=_linked_order_refs(wo),
        formula_limits=_formula_limits(wo, formula or {}, batches_by_sku or {}),
    )


def _formula_versions(version_refs: set[str]) -> dict[str, dict]:
    """Load every frozen RecipeVersion needed by the KDS in one query."""
    if not version_refs:
        return {}
    from shopman.craftsman.models import RecipeVersion

    pairs: set[tuple[str, int]] = set()
    for version_ref in version_refs:
        if "@" not in version_ref:
            continue
        entry_ref, number = version_ref.rsplit("@", 1)
        try:
            pairs.add((entry_ref, int(number)))
        except ValueError:
            # Referência de versão gravada por nós e torta: a versão da ficha some da tela.
            logger.warning("production.formula_version_ref_unreadable ref=%s", version_ref)
            continue
    if not pairs:
        return {}
    entry_refs = {entry_ref for entry_ref, _ in pairs}
    versions = RecipeVersion.objects.filter(entry__ref__in=entry_refs).select_related("entry")
    return {
        version.version_ref: dict(version.formula or {})
        for version in versions
        if (version.entry.ref, version.number) in pairs
    }


def _available_old_dough_batches(
    skus: set[str],
) -> dict[str, tuple[ProductionAvailableBatchProjection, ...]]:
    """Resolve every usable old-dough lot for the board in two bounded queries."""
    if not skus:
        return {}
    from shopman.stockman.models import Batch, Quant

    today = timezone.localdate()
    quantities = {
        (row["sku"], row["batch"]): Decimal(str(row["quantity"] or "0"))
        for row in (
            Quant.objects.filter(
                sku__in=skus,
                batch__gt="",
                _quantity__gt=0,
            )
            .filter(Q(target_date__isnull=True) | Q(target_date__lte=today))
            .values("sku", "batch")
            .annotate(quantity=Sum("_quantity"))
        )
        if Decimal(str(row["quantity"] or "0")) > 0
    }
    if not quantities:
        return {}
    batches = Batch.objects.filter(
        ref__in={batch_ref for _, batch_ref in quantities},
        sku__in=skus,
        metadata__resource_kind="old_dough",
    ).filter(Q(expiry_date__isnull=True) | Q(expiry_date__gte=today)).order_by("expiry_date", "ref")
    grouped: dict[str, list[ProductionAvailableBatchProjection]] = {}
    for batch in batches:
        grouped.setdefault(batch.sku, []).append(
            ProductionAvailableBatchProjection(
                ref=batch.ref,
                quantity=_qty(quantities[(batch.sku, batch.ref)]),
                unit="g",
                expiry_date=batch.expiry_date.isoformat() if batch.expiry_date else "",
            )
        )
    return {sku: tuple(rows) for sku, rows in grouped.items()}


def _formula_limits(
    wo: WorkOrder,
    formula: dict,
    batches_by_sku: dict[str, tuple[ProductionAvailableBatchProjection, ...]],
) -> tuple[ProductionFormulaLimitProjection, ...]:
    actuals = (wo.meta or {}).get("_ingredient_actuals") or {}
    rows: list[ProductionFormulaLimitProjection] = []
    for ingredient in formula.get("ingredients") or []:
        quantity = ingredient.get("quantity") or {}
        kind = str(quantity.get("kind") or "fixed")
        basis = quantity.get("basis") or {}
        basis_kind = str(basis.get("kind") or "")
        basis_label = {
            "flour": "Farinhas totais",
            "total": "Fórmula",
            "ingredient": str(basis.get("sku") or "Ingrediente-base"),
        }.get(basis_kind, "")
        ingredient_ref = str(ingredient.get("ref") or "")
        sku = str(ingredient.get("sku") or "")
        rows.append(
            ProductionFormulaLimitProjection(
                ingredient_ref=ingredient_ref,
                sku=sku,
                name=str(ingredient.get("name") or ingredient.get("sku") or ""),
                kind=kind,
                minimum="" if quantity.get("minimum") is None else _qty(Decimal(str(quantity["minimum"]))),
                target=_qty(Decimal(str(quantity.get("target") or "0"))),
                maximum="" if quantity.get("maximum") is None else _qty(Decimal(str(quantity["maximum"]))),
                unit="%" if kind == "ratio" else str(quantity.get("unit") or "g"),
                basis_label=basis_label,
                actual="" if ingredient_ref not in actuals else _qty(Decimal(str(actuals[ingredient_ref]))),
                available_batches=batches_by_sku.get(sku, ()),
            )
        )
    return tuple(rows)


def _linked_order_refs(wo: WorkOrder) -> tuple[str, ...]:
    try:
        from shopman.shop.handlers.production_order_sync import linked_order_refs

        return linked_order_refs(wo)
    except Exception:
        # Sem os pedidos ligados, a ordem de produção parece não atender ninguém.
        logger.warning("production.linked_order_refs_failed wo=%s", wo.pk, exc_info=True)
        return ()


# ── O prometido: a régua das reservas (WP-F08, plano 4.1) ─────────────


def _with_promised(
    card: WorkOrderCardProjection,
    promised: dict[str, ProductionPromisedProjection],
) -> WorkOrderCardProjection:
    if card.status == WorkOrder.Status.VOID:
        return card
    entry = promised.get(card.output_sku)
    return replace(card, promised=entry) if entry is not None else card


def _promised_on(skus, day: date) -> dict[str, ProductionPromisedProjection]:
    """Por SKU, o prometido em ``day``: planejado, encomendado, livre e os pedidos.

    Uma régua só (plano 4.1): a das reservas, a mesma que a loja, o PDV e o
    Gestor leem. O planejado e o que dele está preso a reserva vêm de
    ``adapters/stock.planned_on_date`` (o que o PDV mostra na linha da
    encomenda); os pedidos são os abertos cujo dia combinado é ``day``
    (``order_helpers.in_agreed_days``), com o que cada um reservou do produto
    (``Order.data["hold_ids"]``) e o que tentou e não coube (``hold_gaps``).
    Nenhuma consulta nova ao Stockman: a leitura é a do adapter.

    Leitura pura, degrada para vazio: sem a régua a tela fica como estava, em
    vez de afirmar "sem encomenda".
    """
    wanted = sorted({sku for sku in skus or () if sku})
    if not wanted or day is None:
        return {}
    try:
        from shopman.shop.adapters import get_adapter

        plan = get_adapter("stock").planned_on_date(wanted, day) or {}
    except Exception:
        logger.warning("production.promised_plan_failed day=%s", day, exc_info=True)
        plan = {}
    try:
        orders = _promised_orders_by_sku(set(wanted), day)
    except Exception:
        logger.warning("production.promised_orders_failed day=%s", day, exc_info=True)
        orders = {}

    result: dict[str, ProductionPromisedProjection] = {}
    for sku in wanted:
        info = plan.get(sku) or {}
        planned = _decimal_value(info.get("planned_qty"))
        held = _decimal_value(info.get("held_qty"))
        sku_orders = orders.get(sku, ())
        ordered = sum((qty for _order, qty in sku_orders), Decimal("0"))
        if planned <= 0 and ordered <= 0:
            continue
        result[sku] = ProductionPromisedProjection(
            date=day.isoformat(),
            planned_qty=_qty(planned),
            ordered_qty=_qty(ordered),
            free_qty=_qty(min(planned, max(Decimal("0"), planned - held))),
            over_plan_qty=_qty(max(Decimal("0"), ordered - planned)),
            orders=tuple(
                _promised_order(order, qty)
                for order, qty in sorted(sku_orders, key=lambda pair: (_order_due_time(pair[0]) or "99:99", pair[0].ref))
            ),
        )
    return result


def _promised_orders_by_sku(skus: set[str], day: date) -> dict[str, list[tuple[object, Decimal]]]:
    """Os pedidos abertos do dia combinado ``day``, por SKU, com a quantidade de cada um.

    A quantidade é a da reserva do pedido (o componente, com o combo já
    expandido) mais o que o pedido pediu e não conseguiu reservar para a data:
    os dois são promessa ao cliente. Pedido de teste fica de fora, como no
    Gestor (``order_promise``).
    """
    from datetime import datetime, time

    from shopman.orderman.models import Order

    from shopman.shop.services.order_helpers import in_agreed_days, is_test_order
    from shopman.shop.services.production_promise import OPEN_STATUSES
    from shopman.shop.services.stock import is_untracked_hold_entry

    tz = timezone.get_current_timezone()
    start = timezone.make_aware(datetime.combine(day, time.min), tz)
    window = (start, timezone.make_aware(datetime.combine(day + timedelta(days=1), time.min), tz))
    by_sku: dict[str, list[tuple[object, Decimal]]] = {}
    for order in in_agreed_days(Order.objects.filter(status__in=OPEN_STATUSES), window).order_by("created_at"):
        if is_test_order(order):
            continue
        data = order.data or {}
        wanted: dict[str, Decimal] = {}
        for entry in data.get("hold_ids") or ():
            if not isinstance(entry, dict) or is_untracked_hold_entry(entry) or not entry.get("hold_id"):
                continue
            sku = str(entry.get("sku") or "")
            if sku in skus:
                wanted[sku] = wanted.get(sku, Decimal("0")) + _decimal_value(entry.get("qty"))
        for entry in data.get("hold_gaps") or ():
            if not isinstance(entry, dict):
                continue
            sku = str(entry.get("sku") or "")
            gap_day = str(entry.get("target_date") or "")
            if sku in skus and (not gap_day or gap_day == day.isoformat()):
                wanted[sku] = wanted.get(sku, Decimal("0")) + _decimal_value(entry.get("qty"))
        for sku, qty in wanted.items():
            if qty > 0:
                by_sku.setdefault(sku, []).append((order, qty))
    return by_sku


def _promised_order(order, qty: Decimal) -> PromisedOrderProjection:
    from shopman.shop.services.order_helpers import get_fulfillment_type

    name = str(((order.data or {}).get("customer") or {}).get("name") or "").split()
    first = name[0] if name else ""
    # O telefone não é nome (KDS-07): sem nome, a tela cai no ref do pedido.
    if first.lstrip("+").replace("-", "").isdigit():
        first = ""
    fulfillment = get_fulfillment_type(order)
    return PromisedOrderProjection(
        ref=order.ref,
        customer_first_name=first,
        due_time=_order_due_time(order),
        fulfillment_type=fulfillment if fulfillment in ("pickup", "delivery") else "",
        qty=_qty(qty),
        status=order.status,
        status_label=order_status_label(order.status),
    )


def _work_order_progress_pct(wo: WorkOrder) -> int:
    base = wo.quantity or Decimal("0")
    if base <= 0:
        return 0
    if wo.status == WorkOrder.Status.FINISHED and wo.finished is not None:
        value = (wo.finished / base) * 100
    elif wo.status == WorkOrder.Status.STARTED:
        value = ((_wo_started_qty(wo) or Decimal("0")) / base) * 100
    else:
        value = Decimal("0")
    return max(0, min(100, int(value)))


def _normalize_report_filters(filters: dict | ProductionReportFilters | None) -> ProductionReportFilters:
    if isinstance(filters, ProductionReportFilters):
        return filters
    raw = filters or {}
    today = timezone.localdate()
    date_to = _parse_date(raw.get("date_to"), today)
    date_from = _parse_date(raw.get("date_from"), date_to - timedelta(days=6))
    if date_from > date_to:
        date_from, date_to = date_to, date_from
    report_kind = str(raw.get("report_kind") or raw.get("kind") or "history").strip()
    if report_kind not in {"history", "operator_productivity", "recipe_waste", "quality"}:
        report_kind = "history"
    status = str(raw.get("status") or "").strip()
    if status not in {"", *WorkOrder.Status.values}:
        status = ""
    return ProductionReportFilters(
        date_from=date_from,
        date_to=date_to,
        report_kind=report_kind,
        recipe_ref=str(raw.get("recipe_ref") or "").strip(),
        position_ref=str(raw.get("position_ref") or "").strip(),
        operator_ref=str(raw.get("operator_ref") or "").strip(),
        status=status,
    )


def _parse_date(value, default: date) -> date:
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError):
        # silêncio-deliberado: data ausente ou torta no filtro vale o padrão do período
        return default


def _waste_items_prefetch():
    """As linhas de Perda do lote, para a perda declarada sair sem uma consulta por linha."""
    from django.db.models import Prefetch
    from shopman.craftsman.models import WorkOrderItem

    return Prefetch(
        "items",
        queryset=WorkOrderItem.objects.filter(kind=WorkOrderItem.Kind.WASTE).order_by("pk"),
        to_attr="report_waste_items",
    )


def _report_queryset(filters: ProductionReportFilters):
    qs = (
        WorkOrder.objects.filter(target_date__gte=filters.date_from, target_date__lte=filters.date_to)
        .select_related("recipe")
        .prefetch_related("events", _waste_items_prefetch())
        .order_by("target_date", "recipe__ref", "ref")
    )
    if filters.recipe_ref:
        qs = qs.filter(recipe__ref=filters.recipe_ref)
    if filters.position_ref:
        qs = qs.filter(position_ref=filters.position_ref)
    if filters.operator_ref:
        qs = qs.filter(operator_ref=filters.operator_ref)
    if filters.status:
        qs = qs.filter(status=filters.status)
    return qs


class _ReportLookup:
    """Os nomes que as linhas de relatório pedem, carregados uma vez por leitura.

    Defeito, posto, grandeza da ficha e o nome de quem agiu: um dicionário cada,
    preenchido sob demanda, para que a exportação em pedaços não pague uma
    consulta por linha.
    """

    def __init__(self) -> None:
        self._defects: dict[str, str] | None = None
        self._positions: dict[str, str] | None = None
        self._units: dict[int, str] = {}
        self._names: dict[str, str] = {}

    def defect_label(self, ref: str) -> str:
        if self._defects is None:
            from shopman.shop.models import QualityDefect

            self._defects = dict(QualityDefect.objects.values_list("ref", "label"))
        return self._defects.get(ref, "") if ref else ""

    def position_name(self, ref: str) -> str:
        if self._positions is None:
            self._positions = dict(Position.objects.values_list("ref", "name"))
        return self._positions.get(ref, ref) if ref else ""

    def unit(self, recipe) -> str:
        if recipe.pk not in self._units:
            self._units.update(_recipe_output_units({recipe}))
        return self._units.get(recipe.pk, "")

    def who(self, actor: str) -> str:
        actor = str(actor or "").strip()
        if not actor:
            return ""
        if actor not in self._names:
            self._names.update(_actor_display_names({actor}))
        return self._names.get(actor, "") or _operator_display(actor)


def _operator_display(actor: str) -> str:
    """O login sem o prefixo do canal ("chef:ana" → "ana"); vazio para o sistema."""
    actor = str(actor or "").strip()
    if not actor or actor.startswith("system"):
        return ""
    return actor.split(":", 1)[1] if ":" in actor else actor


def _amount_display(unit: str, quantity: Decimal | None) -> str:
    """Uma quantidade com a sua grandeza ("12 un.", "3,5 kg"); zero diz "0 un."."""
    if quantity is None:
        return ""
    text = _amounts_display([(unit, quantity)])
    if text != "0":
        return text
    zero = {"kg": "g", "l": "ml"}.get(_unit_label(unit), _unit_label(unit))
    return join_qty("0", zero)


#: O nome de cada grandeza como coluna de tela.
_GRANDEZA_HEADINGS = {"un.": "Peças", "kg": "Massa", "l": "Volume"}


def _amounts_by_dimension(amounts) -> tuple[str, str, str]:
    """``(peça, massa, volume)`` escritos cada um na sua coluna.

    Peça e massa dizem o zero ("0 un.", "0 g") em vez de deixar a célula em branco;
    volume fica vazio quando não há, e a tela só abre a coluna se alguém tiver.
    """
    buckets: dict[str, list] = {"un.": [], "kg": [], "l": []}
    for unit, quantity in amounts:
        buckets.setdefault(_unit_label(unit), []).append((unit, quantity))

    def written(key: str, zero_unit: str) -> str:
        text = _amounts_display(buckets[key]) if buckets[key] else "0"
        return text if text != "0" else _amount_display(zero_unit, Decimal("0"))

    volume = _amounts_display(buckets["l"]) if buckets["l"] else ""
    return written("un.", "un"), written("kg", "g"), volume


def _unit_label(unit: str) -> str:
    """O rótulo curto da grandeza da ficha, o mesmo que ``_amounts_display`` escreve."""
    dim = units.dimension(unit) if unit else units.COUNT
    if dim == units.MASS:
        return "kg"
    if dim == units.VOLUME:
        return "l"
    if dim == units.COUNT:
        return "un."
    return unit


def _duration_display(minutes: int | None) -> str:
    if minutes is None:
        return ""
    if minutes < 60:
        return f"{minutes} min"
    hours, rest = divmod(minutes, 60)
    return f"{hours} h {rest} min" if rest else f"{hours} h"


def _latest_event(wo: WorkOrder, kind: str):
    prefetched = getattr(wo, "_prefetched_objects_cache", {}).get("events")
    if prefetched is None:
        return wo.events.filter(kind=kind).order_by("-seq").first()
    candidates = [event for event in prefetched if event.kind == kind]
    return max(candidates, key=lambda event: event.seq) if candidates else None


def _waste_items(wo: WorkOrder) -> list:
    prefetched = getattr(wo, "report_waste_items", None)
    if prefetched is not None:
        return list(prefetched)
    from shopman.craftsman.models import WorkOrderItem

    return list(wo.items.filter(kind=WorkOrderItem.Kind.WASTE).order_by("pk"))


def _lot_loss(wo: WorkOrder, lookup: _ReportLookup) -> tuple[Decimal, Decimal, Decimal, tuple[LossPartProjection, ...]]:
    """A perda do lote, aberta nas partes, cada uma com causa, quem e hora.

    Regra do dono (24/11): a perda é previsto menos realizado, sempre, e se abre em
    duas partes visíveis e somadas: a **perda declarada** (as linhas de Perda da
    Finalização, com o defeito) e a **diferença de rendimento** ("rendeu menos", com
    a causa do evento de fechamento, ``context.yield_deviation``). "Rendeu mais"
    aparece com a causa e não abate nada. Diferença que nenhum registro explica
    vira uma parte "Sem causa registrada": nunca some.

    Devolve ``(declarada, rendeu_menos, rendeu_mais, partes)``.
    """
    zero = Decimal("0")
    if wo.status != WorkOrder.Status.FINISHED or wo.finished is None:
        return zero, zero, zero, ()
    unit = lookup.unit(wo.recipe)
    anchor = _wo_started_qty(wo) or wo.quantity
    event = _latest_event(wo, WorkOrderEvent.Kind.FINISHED)
    context = ((event.payload or {}).get("context") or {}) if event is not None else {}
    deviation = context.get("yield_deviation") if isinstance(context, dict) else None
    deviation = deviation if isinstance(deviation, dict) else {}
    closed_by = lookup.who(event.actor if event is not None else wo.operator_ref)
    closed_at = event.created_at if event is not None else wo.finished_at
    at = format_clock(timezone.localtime(closed_at)) if closed_at else ""

    def part(kind: str, quantity: Decimal, cause: str, *, counts: bool = True) -> LossPartProjection:
        return LossPartProjection(
            kind=kind,
            kind_label=LOSS_PART_LABELS[kind],
            quantity=_qty(quantity),
            quantity_display=_amount_display(unit, quantity),
            cause=cause or LOSS_WITHOUT_CAUSE,
            who=closed_by,
            at=at,
            counts_as_loss=counts,
        )

    parts: list[LossPartProjection] = []
    declared_by_cause: dict[str, Decimal] = {}
    for item in _waste_items(wo):
        cause = lookup.defect_label(item.quality_defect_ref) or str((item.meta or {}).get("reason") or "")
        declared_by_cause[cause] = declared_by_cause.get(cause, zero) + (item.quantity or zero)
    for cause, quantity in declared_by_cause.items():
        if quantity:
            parts.append(part("declared", quantity, cause))
    declared = sum(declared_by_cause.values(), zero)

    def recorded(kind: str) -> Decimal:
        if deviation.get("kind") != kind:
            return zero
        try:
            return Decimal(str(deviation.get("deviation_qty") or "0"))
        except (InvalidOperation, ValueError):
            # O desvio gravado ficou torto: a perda do lote conta zero.
            logger.warning("production.lot_deviation_unreadable kind=%s", kind)
            return zero

    recorded_short = recorded("yield_shortfall")
    recorded_over = recorded("yield_overshoot")
    reason = str(deviation.get("reason") or "")
    residual = (anchor - wo.finished) - declared - recorded_short + recorded_over
    if recorded_short:
        parts.append(part("yield_shortfall", recorded_short, reason))
    if residual > 0:
        parts.append(part("yield_shortfall", residual, ""))
    if recorded_over:
        parts.append(part("yield_overshoot", recorded_over, reason, counts=False))
    if residual < 0:
        parts.append(part("yield_overshoot", -residual, "", counts=False))
    shortfall = recorded_short + max(residual, zero)
    overshoot = recorded_over + max(-residual, zero)
    return declared, shortfall, overshoot, tuple(parts)


def _work_order_report_row(wo: WorkOrder, lookup: _ReportLookup | None = None) -> WorkOrderReportRow:
    lookup = lookup or _ReportLookup()
    unit = lookup.unit(wo.recipe)
    started_qty = _wo_started_qty(wo) or Decimal("0")
    finished_qty = wo.finished or Decimal("0")
    declared, shortfall, overshoot, parts = _lot_loss(wo, lookup)
    loss_qty = declared + shortfall
    yield_rate = ""
    if wo.finished is not None and (started_qty or wo.quantity):
        yield_rate = f"{int((finished_qty / (started_qty or wo.quantity)) * 100)}%"
    assumed = _wo_started_assumed(wo)
    duration = _duration_minutes(wo.started_at, wo.finished_at)
    finished_event = _latest_event(wo, WorkOrderEvent.Kind.FINISHED) if wo.finished is not None else None
    operator_name = lookup.who(finished_event.actor if finished_event is not None else "") or lookup.who(
        wo.operator_ref or ""
    )
    closed = wo.finished is not None
    return WorkOrderReportRow(
        ref=wo.ref,
        date=wo.target_date.isoformat() if wo.target_date else "",
        recipe_ref=wo.recipe.ref,
        recipe_name=wo.recipe.name or wo.recipe.ref,
        position_ref=wo.position_ref or "",
        qty_planned=_qty(wo.quantity),
        qty_started=_qty(started_qty) if started_qty else "",
        started_assumed=assumed,
        qty_finished=_qty(finished_qty) if closed else "",
        qty_loss=_qty(loss_qty) if loss_qty else "0",
        yield_rate=yield_rate,
        operator_ref=wo.operator_ref or "",
        started_at=_format_datetime(wo.started_at) if wo.started_at else "",
        finished_at=_format_datetime(wo.finished_at) if wo.finished_at else "",
        duration_minutes=str(duration) if duration is not None else "",
        date_display=wo.target_date.strftime("%d/%m") if wo.target_date else "",
        position_name=lookup.position_name(wo.position_ref or ""),
        operator_name=operator_name,
        unit_label=_unit_label(unit),
        qty_planned_display=_amount_display(unit, wo.quantity),
        qty_started_display=_amount_display(unit, started_qty) if started_qty else "",
        qty_finished_display=_amount_display(unit, finished_qty) if closed else "",
        qty_loss_display=_amount_display(unit, loss_qty) if closed else "",
        loss_declared=_qty(declared),
        loss_shortfall=_qty(shortfall),
        loss_overshoot=_qty(overshoot),
        loss_parts=parts,
        # Abertura implícita grava início igual ao fim: a duração não foi medida.
        duration_display="" if assumed else _duration_display(duration),
    )


def _operator_productivity_rows(work_orders, lookup: _ReportLookup | None = None) -> tuple[OperatorProductivityRow, ...]:
    """Por quem FECHOU o lote (o ator do fechamento), não pelo nome declarado.

    Lote fechado sem abertura (previsto assumido) não entra na média de duração:
    o início foi gravado igual ao fim, e a média com zero mente.
    """
    lookup = lookup or _ReportLookup()
    grouped: dict[str, dict[str, object]] = {}
    for wo in work_orders:
        if wo.status != WorkOrder.Status.FINISHED:
            continue
        event = _latest_event(wo, WorkOrderEvent.Kind.FINISHED)
        operator = (event.actor if event is not None and event.actor else "") or wo.operator_ref or "sem-operador"
        bucket = grouped.setdefault(
            operator,
            {
                "count": 0,
                "qty": Decimal("0"),
                "amounts": [],
                "yield": _OnlineAverage(),
                "duration": _OnlineAverage(),
            },
        )
        bucket["count"] = int(bucket["count"]) + 1
        bucket["qty"] = bucket["qty"] + (wo.finished or Decimal("0"))
        bucket["amounts"].append((lookup.unit(wo.recipe), wo.finished or Decimal("0")))
        base = _wo_started_qty(wo) or wo.quantity
        if base:
            bucket["yield"].add((wo.finished or Decimal("0")) / base)
        duration = _duration_minutes(wo.started_at, wo.finished_at)
        if duration is not None and not _wo_started_assumed(wo):
            bucket["duration"].add(duration)
    rows = []
    for operator, data in sorted(grouped.items(), key=lambda item: item[0]):
        average = data["duration"].integer_display()
        count_display, mass_display, volume_display = _amounts_by_dimension(data["amounts"])
        rows.append(
            OperatorProductivityRow(
                operator_ref=operator,
                operator_name=lookup.who(operator) or "Sem registro de quem fechou",
                wo_count=int(data["count"]),
                qty_total=_qty(data["qty"]),
                yield_avg=data["yield"].percent_display(),
                duration_avg_minutes=average,
                qty_total_display=_amounts_display(data["amounts"]),
                duration_avg_display=_duration_display(int(average)) if average else "",
                qty_count_display=count_display,
                qty_mass_display=mass_display,
                qty_volume_display=volume_display,
            )
        )
    return tuple(rows)


def _quality_report_rows(work_orders: list[WorkOrder]) -> tuple[QualityReportRow, ...]:
    """GROUP BY receita × grau × defeito sobre a partição efetiva do QC.

    A autoridade canônica aplica a última QUALITY_CORRECTED sobre as linhas
    físicas originais. Perda com defeito entra com grau vazio — perda vetada é
    qualidade também, e é o que diz se o forno está queimando.
    """
    from shopman.shop.models import QualityDefect, QualityGrade
    from shopman.shop.services import quality as quality_service

    finished = [wo for wo in work_orders if wo.status == WorkOrder.Status.FINISHED]
    if not finished:
        return ()

    grade_labels = dict(QualityGrade.objects.values_list("ref", "label"))
    defect_labels = dict(QualityDefect.objects.values_list("ref", "label"))
    grouped: dict[tuple[str, str, str], dict[str, object]] = {}
    recipe_totals: dict[str, Decimal] = {}
    _accumulate_effective_quality(
        finished,
        quality_service.effective_partitions(finished, strict=True),
        grouped,
        recipe_totals,
    )
    return _finalize_quality_rows(grouped, recipe_totals, grade_labels, defect_labels)


def _recipe_waste_rows(work_orders, lookup: _ReportLookup | None = None) -> tuple[RecipeWasteRow, ...]:
    """A perda por ficha, com a MESMA conta do lote: declarada + rendeu menos."""
    lookup = lookup or _ReportLookup()
    grouped: dict[str, dict[str, object]] = {}
    for wo in work_orders:
        if wo.status != WorkOrder.Status.FINISHED:
            continue
        bucket = grouped.setdefault(
            wo.recipe.ref,
            {
                "name": wo.recipe.name or wo.recipe.ref,
                "unit": lookup.unit(wo.recipe),
                "count": 0,
                "loss": Decimal("0"),
                "declared": Decimal("0"),
                "shortfall": Decimal("0"),
                "yield": _OnlineAverage(),
                "planned": Decimal("0"),
                "capacity": Decimal("0"),
                "dates": set(),
            },
        )
        bucket["count"] = int(bucket["count"]) + 1
        started = _wo_started_qty(wo) or wo.quantity
        finished = wo.finished or Decimal("0")
        declared, shortfall, _overshoot, _parts = _lot_loss(wo, lookup)
        bucket["planned"] = bucket["planned"] + wo.quantity
        bucket["declared"] = bucket["declared"] + declared
        bucket["shortfall"] = bucket["shortfall"] + shortfall
        bucket["loss"] = bucket["loss"] + declared + shortfall
        bucket["capacity"] = _decimal_meta(wo.recipe.meta, "capacity_per_day")
        if wo.target_date:
            bucket["dates"].add(wo.target_date)
        if started:
            bucket["yield"].add(finished / started)
    rows = [
        RecipeWasteRow(
            recipe_ref=recipe_ref,
            recipe_name=str(data["name"]),
            wo_count=int(data["count"]),
            loss_total=_qty(data["loss"]),
            yield_avg=data["yield"].percent_display(),
            capacity_utilization=_capacity_utilization(data),
            unit_label=_unit_label(str(data["unit"])),
            loss_total_display=_amount_display(str(data["unit"]), data["loss"]),
            loss_declared_display=_amount_display(str(data["unit"]), data["declared"]),
            loss_shortfall_display=_amount_display(str(data["unit"]), data["shortfall"]),
        )
        for recipe_ref, data in grouped.items()
    ]
    return tuple(sorted(rows, key=lambda row: Decimal(row.loss_total or "0"), reverse=True))


def _capacity_utilization(data: dict) -> str:
    """Planejado ÷ (capacidade/dia × dias produzidos no período), como "NN%".

    O denominador conta só os dias em que a receita rodou: a pergunta do
    relatório é "quando roda, quão cheio fica o dia" — dia sem fornada não é
    subutilização da receita, é decisão de plano. Sem ``capacity_per_day`` no
    Admin da receita, a coluna fica vazia (não inventa denominador).
    """
    capacity = data["capacity"]
    days = len(data["dates"])
    if not capacity or not days:
        return ""
    return f"{int(Decimal(data['planned']) * 100 / (capacity * days))}%"


def _duration_minutes(started_at, finished_at) -> int | None:
    if not started_at or not finished_at:
        return None
    return max(0, int((finished_at - started_at).total_seconds() // 60))


@dataclass(slots=True)
class _OnlineAverage:
    """Exact running mean with constant memory, regardless of source row count."""

    total: Decimal = Decimal("0")
    count: int = 0

    def add(self, value: Decimal | int) -> None:
        self.total += Decimal(value)
        self.count += 1

    def percent_display(self) -> str:
        return f"{int((self.total / Decimal(self.count)) * 100)}%" if self.count else ""

    def integer_display(self) -> str:
        return str(int(self.total / Decimal(self.count))) if self.count else ""


def _is_late_started(wo: WorkOrder) -> bool:
    if wo.status != WorkOrder.Status.STARTED:
        return False
    started_at = wo.started_at or wo.created_at
    elapsed_minutes = int((timezone.now() - started_at).total_seconds() // 60)
    return elapsed_minutes > _target_minutes(wo)


def _late_projection(wo: WorkOrder) -> ProductionLateWorkOrderProjection:
    started_at = wo.started_at or wo.created_at
    elapsed_minutes = int((timezone.now() - started_at).total_seconds() // 60)
    return ProductionLateWorkOrderProjection(
        pk=wo.pk,
        ref=wo.ref,
        output_sku=wo.output_sku,
        recipe_name=wo.recipe.name or wo.recipe.output_sku or wo.recipe.ref,
        operator_ref=wo.operator_ref or "",
        elapsed_minutes=elapsed_minutes,
        target_minutes=_target_minutes(wo),
        operator_name=_operator_display(wo.operator_ref or ""),
    )


def _target_minutes(wo: WorkOrder) -> int:
    return int(_decimal_meta(wo.recipe.meta, "max_started_minutes") or _default_max_started_minutes())


def _default_max_started_minutes() -> int:
    from shopman.shop.production_config import ProductionConfig

    try:
        return ProductionConfig.load().alerts.default_max_started_minutes
    except Exception:
        # O tempo máximo de preparo que a loja configurou deixa de valer no alerta.
        logger.warning("production.default_max_started_minutes_failed", exc_info=True)
        return ProductionConfig.Alerts().default_max_started_minutes


def _decimal_meta(meta: dict, key: str) -> Decimal:
    try:
        value = (meta or {}).get(key)
        if value in (None, ""):
            return Decimal("0")
        decimal = Decimal(str(value))
        return decimal if decimal > 0 else Decimal("0")
    except Exception:
        # O número do cadastro conta zero no cálculo da produção.
        logger.warning("decimal_meta_parse_failed key=%s", key, exc_info=True)
        return Decimal("0")


def _production_suggestions(selected_date: date) -> list:
    try:
        from shopman.shop.services.production import suggest_for

        return suggest_for(selected_date)
    except Exception:
        logger.exception("production_suggestions_failed date=%s", selected_date)
        return []


#: A fórmula do Core só desconta a perda acima deste teto
#: (``CraftQueries.suggest``, passo 6). O sinal "sobra" usa a mesma régua:
#: abaixo dela a sobra não mudou o número, e avisar seria ruído.
SUGGESTION_WASTE_DISCOUNT_THRESHOLD = Decimal("0.15")

#: "Conta só os dias dos meses quentes": os meses da estação, não a palavra "estação".
_SEASON_LABELS = {"hot": "meses quentes", "cold": "meses frios", "mild": "meses amenos"}


def _plan_carry_notes(selected_date: date) -> dict[str, tuple[PlanCarryNoteProjection, ...]]:
    """As notas que o B.I. levou ao dia, por SKU. Falha de leitura = nenhuma nota."""
    try:
        from shopman.backstage.services.bi_plan_carry import notes_for

        def text(facts: dict, key: str) -> str:
            value = facts.get(key) if isinstance(facts, dict) else ""
            return str(value or "")

        return {
            sku: tuple(
                PlanCarryNoteProjection(
                    source_day=note.source_day.isoformat(),
                    verdict=note.verdict,
                    made=text(note.facts, "made"),
                    sold=text(note.facts, "sold"),
                    leftover=text(note.facts, "leftover"),
                    soldout_at=text(note.facts, "soldout_at"),
                    lost_estimate=text(note.facts, "lost_estimate"),
                )
                for note in notes
            )
            for sku, notes in notes_for(selected_date).items()
        }
    except Exception:
        logger.exception("plan_carry_notes_failed date=%s", selected_date)
        return {}


def _build_suggestion(
    suggestion,
    *,
    material_check: tuple[tuple[SuggestionMaterialShortageProjection, ...], str] | None = None,
) -> ProductionSuggestionProjection:
    basis = suggestion.basis or {}
    avg = _decimal_value(basis.get("avg_demand", Decimal("0")))
    committed = _decimal_value(basis.get("committed", Decimal("0")))
    confidence = str(basis.get("confidence", "") or "")
    quantity = _decimal_value(suggestion.quantity)
    projected = avg.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    waste = _decimal_value(basis.get("waste_rate"))
    shortages, fits = material_check or ((), "")
    base_usages = _base_recipe_usages(suggestion.recipe)
    return ProductionSuggestionProjection(
        recipe_pk=suggestion.recipe.pk,
        recipe_ref=suggestion.recipe.ref,
        recipe_name=suggestion.recipe.name or suggestion.recipe.ref,
        base_usages=base_usages,
        output_sku=suggestion.recipe.output_sku,
        quantity=_qty(suggestion.quantity),
        committed=_qty(committed),
        avg_demand=f"{avg:.1f}" if avg else "0",
        confidence={
            "high": "Alta",
            "medium": "Média",
            "low": "Baixa",
        }.get(confidence, "Sem histórico"),
        sample_size=int(basis.get("sample_size") or 0),
        high_demand_applied=bool(basis.get("high_demand_applied")),
        projected=_qty(projected),
        margin=_signed_qty(quantity - projected - committed),
        safety_percent=int(_decimal_value(basis.get("safety_pct")) * 100),
        same_weekday=bool(basis.get("same_weekday")),
        season_label=_SEASON_LABELS.get(str(basis.get("season") or ""), ""),
        soldout_days=int(basis.get("soldout_days") or 0),
        waste_percent=int(waste * 100),
        waste_discounted=waste > SUGGESTION_WASTE_DISCOUNT_THRESHOLD,
        material_shortages=shortages,
        fits_quantity=fits,
        season_fallback=bool(basis.get("season_fallback")),
        current_season_label=_SEASON_LABELS.get(str(basis.get("current_season") or ""), ""),
        recent_days=_suggestion_recent_days(basis.get("days") or ()),
    )


def _suggestion_recent_days(days) -> tuple[SuggestionDayProjection, ...]:
    """Os últimos 4 dias da amostra, do mais antigo ao mais recente, com o desfecho."""
    parsed = []
    for item in days:
        try:
            day = item["date"]
            sold = _decimal_value(item.get("sold"))
            wasted = _decimal_value(item.get("wasted"))
            soldout_at = item.get("soldout_at")
        except (KeyError, TypeError, AttributeError):
            # O dia gravado na base da sugestão ficou torto e sai da conta.
            logger.warning("production.suggestion_day_unreadable item=%r", item)
            continue
        if isinstance(day, str):
            try:
                day = date.fromisoformat(day)
            except ValueError:
                # A data gravada na base da sugestão ficou torta e o dia sai da conta.
                logger.warning("production.suggestion_date_unreadable day=%r", day)
                continue
        if soldout_at:
            outcome = "soldout"
            soldout_display = (
                soldout_at.strftime("%H:%M")  # hora-ok: contrato HH:MM, a tela ordena por ele e formata ao exibir
                if hasattr(soldout_at, "strftime")
                else str(soldout_at)[:5]
            )
        else:
            soldout_display = ""
            # Sobra que pesa: acima da mesma régua que desconta a perda na fórmula.
            outcome = "leftover" if sold > 0 and wasted / sold > SUGGESTION_WASTE_DISCOUNT_THRESHOLD else "ok"
        parsed.append((day, outcome, soldout_display))
    parsed.sort(key=lambda entry: entry[0])
    return tuple(
        SuggestionDayProjection(
            date=day.isoformat(),
            date_display=day.strftime("%d/%m"),
            outcome=outcome,
            soldout_at=soldout_display,
        )
        for day, outcome, soldout_display in parsed[-4:]
    )


def _signed_qty(value: Decimal) -> str:
    """``_qty`` que não engole o sinal: margem negativa é fato, não zero."""
    if value < 0:
        return f"-{_qty(-value)}"
    return _qty(value)


def _suggestion_material_checks(
    raw_suggestions,
    recipes: tuple[Recipe, ...],
    *,
    skip_skus: set[str],
) -> dict[str, tuple[tuple[SuggestionMaterialShortageProjection, ...], str]]:
    """Falta de insumo para a sugestão, por SKU, ANTES de planejar (P05/L3).

    Mesma régua do guardrail que recusa o fechamento (``INVENTORY_BACKEND``,
    ``check_finish_materials``): quem planeja vê a falta onde decide, e não na
    recusa da Finalização. Só matéria-prima (pré-preparo é feito na hora, como
    na lista de separação) e só linhas ainda sem lote na data (``skip_skus``):
    a linha já planejada mostra o estado dela. Sem backend, ou com falha de
    leitura, devolve vazio: o aviso some, a sugestão não muda.

    Um saldo por insumo, lido uma vez para a grade inteira.
    """
    from shopman.craftsman.conf import get_setting

    backend_path = get_setting("INVENTORY_BACKEND")
    if not backend_path:
        return {}
    by_pk = {recipe.pk: recipe for recipe in recipes}
    produced_here = {recipe.output_sku for recipe in recipes}

    per_unit: dict[str, list[tuple[str, Decimal, str]]] = {}
    for suggestion in raw_suggestions:
        recipe = by_pk.get(suggestion.recipe.pk)
        sku = suggestion.recipe.output_sku
        if recipe is None or sku in skip_skus or _decimal_value(suggestion.quantity) <= 0:
            continue
        batch_size = _decimal_value(recipe.batch_size)
        if batch_size <= 0:
            continue
        # A bruta, como a guarda da abertura e a baixa do Core (P1-23): a sugestão
        # que "cabe" pela líquida e falta pela bruta prometia o que a baixa recusa.
        per_unit[sku] = [
            (item.input_sku, _decimal_value(item.gross_quantity) / batch_size, item.unit)
            for item in recipe.items.all()
            if not item.is_optional and item.input_sku and item.input_sku not in produced_here
        ]

    material_skus = {input_sku for items in per_unit.values() for input_sku, _, _ in items}
    uncounted = uncounted_material_skus(material_skus)
    material_skus = sorted(material_skus - uncounted)
    if not material_skus:
        return {}
    try:
        from django.utils.module_loading import import_string
        from shopman.craftsman.protocols.inventory import MaterialNeed

        result = import_string(backend_path)().available(
            [MaterialNeed(sku=material, quantity=Decimal("0")) for material in material_skus]
        )
        on_hand = {status.sku: _decimal_value(status.available) for status in result.materials}
    except Exception:
        logger.warning("production.suggestion_material_check_failed", exc_info=True)
        return {}

    names = _product_names(set(material_skus))
    quantities = {s.recipe.output_sku: _decimal_value(s.quantity) for s in raw_suggestions}
    checks: dict[str, tuple[tuple[SuggestionMaterialShortageProjection, ...], str]] = {}
    for sku, items in per_unit.items():
        wanted = quantities[sku]
        shortages = []
        fits_all: Decimal | None = None
        for input_sku, need_per_unit, unit in items:
            if need_per_unit <= 0 or input_sku in uncounted:
                continue
            available = max(on_hand.get(input_sku, Decimal("0")), Decimal("0"))
            fits = (available / need_per_unit).to_integral_value(rounding=ROUND_FLOOR)
            fits_all = fits if fits_all is None else min(fits_all, fits)
            needed = need_per_unit * wanted
            if available < needed:
                shortages.append(
                    SuggestionMaterialShortageProjection(
                        sku=input_sku,
                        name=names.get(input_sku) or input_sku,
                        missing_display=_preparation_measure(needed - available, unit),
                        fits_quantity=_qty(fits),
                    )
                )
        if shortages:
            checks[sku] = (tuple(shortages), _qty(fits_all or Decimal("0")))
    return checks


def _build_matrix_rows(
    recipes: tuple[Recipe, ...],
    work_orders: tuple[WorkOrderCardProjection, ...],
    suggestions: tuple[ProductionSuggestionProjection, ...],
    *,
    output_units: dict[int, str] | None = None,
    promised: dict[str, ProductionPromisedProjection] | None = None,
) -> tuple[ProductionMatrixRowProjection, ...]:
    output_units = output_units or {}
    promised = promised or {}
    rows: dict[str, dict] = {}

    def row_for(output_sku: str) -> dict:
        return rows.setdefault(
            output_sku,
            {
                "recipe_pk": None,
                "recipe_name": output_sku,
                "base_usages": (),
                "suggestion": None,
                "planned": [],
                "started": [],
                "finished": [],
            },
        )

    for recipe in recipes:
        row = row_for(recipe.output_sku)
        row["recipe_pk"] = recipe.pk
        row["recipe_name"] = recipe.name or recipe.output_sku or recipe.ref
        row["base_usages"] = _base_recipe_usages(recipe)

    for suggestion in suggestions:
        row = row_for(suggestion.output_sku)
        row["recipe_pk"] = suggestion.recipe_pk
        row["recipe_name"] = suggestion.recipe_name or suggestion.output_sku
        row["base_usages"] = suggestion.base_usages
        row["suggestion"] = suggestion

    for work_order in work_orders:
        row = row_for(work_order.output_sku)
        row["recipe_pk"] = work_order.recipe_pk
        row["recipe_name"] = work_order.recipe_name or row["recipe_name"]
        row["base_usages"] = work_order.base_usages
        if work_order.status == WorkOrder.Status.PLANNED:
            row["planned"].append(work_order)
        elif work_order.status == WorkOrder.Status.STARTED:
            row["started"].append(work_order)
        elif work_order.status == WorkOrder.Status.FINISHED:
            row["finished"].append(work_order)

    return tuple(
        ProductionMatrixRowProjection(
            recipe_pk=row["recipe_pk"],
            output_sku=output_sku,
            recipe_name=row["recipe_name"],
            base_usages=row["base_usages"],
            suggestion=row["suggestion"],
            planned_orders=tuple(row["planned"]),
            started_orders=tuple(row["started"]),
            finished_orders=tuple(row["finished"]),
            planned_qty=_sum_qty(row["planned"], "planned_qty"),
            started_qty=_sum_qty(row["started"], "started_qty"),
            finished_qty=_sum_qty(row["finished"], "finished_qty"),
            loss_qty=_sum_qty(row["finished"], "loss"),
            output_unit=output_units.get(row["recipe_pk"], "") if row["recipe_pk"] is not None else "",
            promised=promised.get(output_sku),
        )
        # Ordena pelo texto que a bancada lê (o nome), com o SKU como desempate:
        # lista ordenada por chave invisível parece embaralhada.
        for output_sku, row in sorted(rows.items(), key=lambda item: (str(item[1]["recipe_name"]).lower(), item[0]))
    )


def _build_group_options(
    matrix_rows: tuple[ProductionMatrixRowProjection, ...],
) -> tuple[BaseRecipeOptionProjection, ...]:
    groups: dict[str, dict[str, int | str]] = {}
    for row in matrix_rows:
        for usage in row.base_usages:
            group = groups.setdefault(
                usage.output_sku,
                {"ref": usage.ref, "name": usage.name, "count": 0},
            )
            group["count"] = int(group["count"]) + 1

    return tuple(
        BaseRecipeOptionProjection(
            ref=str(data["ref"]),
            output_sku=output_sku,
            name=str(data["name"]),
            count=int(data["count"]),
        )
        for ref, data in sorted(groups.items(), key=lambda item: str(item[1]["name"]))
        for output_sku in (ref,)
    )


def _build_matrix_groups(
    matrix_rows: tuple[ProductionMatrixRowProjection, ...],
    *,
    base_recipe: str = "",
) -> tuple[ProductionMatrixGroupProjection, ...]:
    grouped: dict[str, dict] = {}
    for row in matrix_rows:
        usages = row.base_usages
        if base_recipe:
            usages = tuple(usage for usage in usages if usage.output_sku == base_recipe)
        if not usages:
            group = grouped.setdefault("__direct__", {"name": "Receitas diretas", "output_sku": "", "rows": []})
            group["rows"].append(ProductionMatrixGroupRowProjection(row=row, usage=None))
            continue
        for usage in usages:
            group = grouped.setdefault(
                usage.output_sku,
                {"name": usage.name, "output_sku": usage.output_sku, "rows": []},
            )
            group["rows"].append(ProductionMatrixGroupRowProjection(row=row, usage=usage))

    return tuple(
        ProductionMatrixGroupProjection(
            ref=ref,
            output_sku=str(data["output_sku"]),
            name=data["name"],
            rows=tuple(data["rows"]),
        )
        for ref, data in sorted(grouped.items(), key=lambda item: item[1]["name"])
    )


def _sum_qty(work_orders: list[WorkOrderCardProjection], field_name: str) -> str:
    total = Decimal("0")
    for work_order in work_orders:
        raw = getattr(work_order, field_name, "") or "0"
        total += Decimal(str(raw))
    return _qty(total)


def _base_recipe_usages(recipe: Recipe) -> tuple[BaseRecipeUsageProjection, ...]:
    if hasattr(recipe, "_production_base_recipe_usages"):
        return recipe._production_base_recipe_usages
    prefetched = getattr(recipe, "_prefetched_objects_cache", {}).get("items")
    if prefetched is not None:
        items = tuple(item for item in prefetched if not item.is_optional)
    else:
        items = tuple(recipe.items.filter(is_optional=False).order_by("sort_order"))
    if not items:
        return ()
    base_recipes = {
        base.output_sku: base
        for base in Recipe.objects.filter(
            is_active=True,
            output_sku__in=[item.input_sku for item in items],
        )
    }
    return tuple(
        BaseRecipeUsageProjection(
            ref=base_recipes[item.input_sku].ref,
            output_sku=base_recipes[item.input_sku].output_sku,
            name=base_recipes[item.input_sku].name or base_recipes[item.input_sku].output_sku,
            quantity_display=_measure(item.quantity, item.unit),
            per_unit_display=_measure(item.quantity / recipe.batch_size, item.unit),
        )
        for item in items
        if item.input_sku in base_recipes
    )


def _build_weighing_ticket(
    entry: dict,
    *,
    active_recipes: dict[str, Recipe],
    product_names: dict[str, str],
    counting_conversions: dict[str, _CountingConversion],
    selected_date: date,
    blind_codes: dict[str, str],
) -> ProductionWeighingTicketProjection:
    recipe = entry["recipe"]
    output_quantity = Decimal(str(entry["quantity"]))
    output_unit = str(entry["unit"])
    items = entry["items"]
    coefficient = output_quantity / entry["batch_size"]
    ingredients = []
    for item in items:
        quantity = Decimal(str(item.quantity)) * coefficient
        display, facts = _weighing_measure(quantity, item.unit)
        # A referência de contagem parte do MESMO alvo já arredondado para a
        # balança. Assim papel, tela e tolerância nunca ensinam números
        # diferentes. O frontend só apresenta a frase pronta.
        annotation_quantity = facts[1] if facts[1] is not None else quantity
        annotation_unit = "g" if facts[1] is not None else item.unit
        ingredients.append(
            ProductionWeighingIngredientProjection(
                sku=item.input_sku,
                name=_ingredient_name(item.input_sku, active_recipes=active_recipes, product_names=product_names),
                quantity_display=display,
                target_display=display,
                annotation=_preparation_annotation(
                    annotation_quantity,
                    annotation_unit,
                    counting_conversions.get(item.input_sku),
                ),
                is_subrecipe=item.input_sku in active_recipes,
                theoretical_g=_decimal_fact_string(facts[0]) if facts[0] is not None else None,
                target_g=_decimal_fact_string(facts[1]) if facts[1] is not None else None,
                rounding_delta_g=_decimal_fact_string(facts[2]) if facts[2] is not None else None,
                accepted_min_g=_decimal_fact_string(facts[3]) if facts[3] is not None else None,
                accepted_max_g=_decimal_fact_string(facts[4]) if facts[4] is not None else None,
            )
        )
    ingredients = tuple(ingredients)

    # Peso da massa = soma dos insumos mássicos escalados (kg/g/mg → kg).
    mass_factors = {"kg": Decimal("1"), "g": Decimal("0.001"), "mg": Decimal("0.000001")}
    dough_weight = sum(
        (
            Decimal(str(item.quantity)) * coefficient * mass_factors[item.unit]
            for item in items
            if item.unit in mass_factors
        ),
        Decimal("0"),
    )
    mass_ingredients = tuple(ingredient for ingredient in ingredients if ingredient.target_g is not None)
    theoretical_total_g = (
        sum((Decimal(ingredient.theoretical_g) for ingredient in mass_ingredients), Decimal("0"))
        if mass_ingredients
        else None
    )
    target_total_g = (
        sum((Decimal(ingredient.target_g) for ingredient in mass_ingredients), Decimal("0"))
        if mass_ingredients
        else None
    )
    rounding_delta_total_g = (
        target_total_g - theoretical_total_g if target_total_g is not None and theoretical_total_g is not None else None
    )
    total_weight_display = _preparation_measure(target_total_g, "g") if target_total_g is not None else ""
    dough_weight_display = (
        f"≈ {total_weight_display} de massa" if output_unit not in mass_factors and dough_weight > 0 else ""
    )

    raw_shelf_life = (recipe.meta or {}).get("shelf_life_days")
    has_recipe_shelf_life = raw_shelf_life not in (None, "")
    shelf_life = None
    if has_recipe_shelf_life:
        try:
            shelf_life = Decimal(str(raw_shelf_life))
        except Exception:
            logger.warning(
                "production.weighing_invalid_shelf_life recipe=%s value=%r",
                recipe.ref,
                raw_shelf_life,
            )
        else:
            # Decimal aceita sentinelas como "NaN" e "Infinity", mas elas
            # não representam dias e nem sequer podem ser ordenadas com zero.
            # Trate-as como configuração inválida antes da comparação abaixo.
            if not shelf_life.is_finite():
                logger.warning(
                    "production.weighing_invalid_shelf_life recipe=%s value=%r",
                    recipe.ref,
                    raw_shelf_life,
                )
                shelf_life = None
    validity_source = "recipe"
    if not has_recipe_shelf_life:
        # Mesma precedência já usada ao concluir a produção: ficha técnica e,
        # só na ausência, validade canônica do SKU de saída. Jamais inventar
        # D+1 em uma etiqueta que será tratada como dado sanitário.
        try:
            from shopman.stockman.shelflife import shelf_life_days_for

            catalog_shelf_life = shelf_life_days_for(recipe.output_sku)
        except Exception:
            logger.debug("production.weighing_shelf_life_failed", exc_info=True)
            catalog_shelf_life = None
        if catalog_shelf_life is not None:
            shelf_life = Decimal(str(catalog_shelf_life))
            validity_source = "catalog"

    expiry = None
    if shelf_life is not None and shelf_life >= 0 and shelf_life == shelf_life.to_integral_value():
        try:
            expiry = selected_date + timedelta(days=int(shelf_life))
        except (OverflowError, ValueError):
            logger.warning(
                "production.weighing_invalid_shelf_life recipe=%s value=%s",
                recipe.ref,
                shelf_life,
            )
    table = ProductionWeighingTableProjection(
        contract_version=PRODUCTION_CONTRACT_VERSION,
        headers=("Insumo", "Quantidade"),
        rows=tuple(
            ProductionWeighingTableRowProjection(
                cols=(
                    ingredient.name if ingredient.name == ingredient.sku else f"{ingredient.name} · {ingredient.sku}",
                    ingredient.quantity_display,
                )
            )
            for ingredient in ingredients
        ),
    )
    snapshot_identity = {
        "date": selected_date.isoformat(),
        "recipe_ref": recipe.ref,
        "output_sku": recipe.output_sku,
        "output_quantity": str(output_quantity),
        "output_unit": output_unit,
        "batch_size": str(entry["batch_size"]),
        "sources": sorted(str(source) for source in entry["sources"]),
        "items": [(item.input_sku, str(item.quantity), item.unit, item.sort_order) for item in items],
    }
    ticket_digest = hashlib.sha256(
        json.dumps(snapshot_identity, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:20]
    return ProductionWeighingTicketProjection(
        ticket_ref=f"prep-{ticket_digest}",
        recipe_ref=recipe.ref,
        output_sku=recipe.output_sku,
        name=recipe.name,
        output_quantity_display=_preparation_measure(_scale_rounded(output_quantity, output_unit), output_unit),
        dough_weight_display=dough_weight_display,
        total_weight_display=total_weight_display,
        theoretical_total_g=(_decimal_fact_string(theoretical_total_g) if theoretical_total_g is not None else None),
        target_total_g=_decimal_fact_string(target_total_g) if target_total_g is not None else None,
        rounding_delta_total_g=(
            _decimal_fact_string(rounding_delta_total_g) if rounding_delta_total_g is not None else None
        ),
        sources_display=", ".join(entry["sources"]),
        ingredients=ingredients,
        table=table,
        blind_code=blind_codes.get(recipe.ref, ""),
        made_display=selected_date.strftime("%d/%m"),
        expiry_display=expiry.strftime("%d/%m") if expiry is not None else "",
        validity_configured=expiry is not None,
        validity_source=validity_source if expiry is not None else "",
        lot_refs=tuple(sorted(entry.get("lot_refs", ()))),
    )


def _mass_output_unit(recipe: Recipe) -> str:
    """A unidade de massa em que a ficha rende (massa, levain, creme); "" se não.

    Declarada (catálogo ou ``meta.output_unit``), nunca deduzida.
    """
    unit = recipe._declared_output_unit()
    if not unit:
        return ""
    try:
        return unit if units.dimension(unit) == units.MASS else ""
    except UnitError:
        # silêncio-deliberado: unidade que o conversor não conhece não é de massa
        return ""


def _recipe_items(recipe: Recipe) -> tuple[_RecipeItemData, ...]:
    prefetched = getattr(recipe, "_prefetched_objects_cache", {}).get("items")
    if prefetched is not None:
        return tuple(
            _RecipeItemData(
                input_sku=item.input_sku,
                quantity=Decimal(str(item.quantity)),
                gross=item.gross_quantity,
                unit=item.unit,
                sort_order=item.sort_order,
            )
            for item in sorted((item for item in prefetched if not item.is_optional), key=lambda item: item.sort_order)
        )
    return tuple(
        _RecipeItemData(
            input_sku=item.input_sku,
            quantity=Decimal(str(item.quantity)),
            gross=item.gross_quantity,
            unit=item.unit,
            sort_order=item.sort_order,
        )
        for item in recipe.items.filter(is_optional=False).order_by("sort_order")
    )


def _work_order_recipe_items(work_order: WorkOrder) -> tuple[_RecipeItemData, ...]:
    """Read the BOM frozen when the work order was planned."""
    snapshot = (work_order.meta or {}).get("_recipe_snapshot")
    if not snapshot:
        return _recipe_items(work_order.recipe)
    return tuple(
        _RecipeItemData(
            input_sku=str(item["input_sku"]),
            quantity=Decimal(str(item["quantity"])),
            gross=Decimal(str(item.get("gross_quantity") or item["quantity"])),
            unit=str(item.get("unit") or "un"),
            sort_order=index,
        )
        for index, item in enumerate(snapshot.get("items") or [])
    )


def _work_order_recipe_batch_size(work_order: WorkOrder) -> Decimal:
    snapshot = (work_order.meta or {}).get("_recipe_snapshot") or {}
    value = snapshot.get("batch_size", work_order.recipe.batch_size)
    return Decimal(str(value or "0"))


def _work_order_effective_quantity(work_order: WorkOrder) -> Decimal:
    if work_order.status == WorkOrder.Status.STARTED:
        started = _wo_started_qty(work_order)
        if started is not None:
            return Decimal(str(started))
    return Decimal(str(work_order.quantity))


def _work_order_needs(
    work_orders: list[WorkOrder],
    *,
    expand: bool,
    yield_margin: bool = False,
) -> tuple[list[_NeedData], bool]:
    """Aggregate frozen/effective WO needs and the optional preparation margin.

    The core ``craft.needs`` query reads the live recipe and planned quantity.
    Production execution must instead keep using the BOM snapshot and, after a
    start, the quantity that actually entered the process.  The yield margin is
    still budgeted once per shared preparation before recursive expansion.
    """

    active_recipes = {
        recipe.output_sku: recipe
        for recipe in Recipe.objects.filter(is_active=True, production_mode=ProductionMode.BATCH).prefetch_related("items")
    }
    output_units = _recipe_output_units(
        {work_order.recipe_id: work_order.recipe for work_order in work_orders}.values()
    )
    immediate: dict[tuple[str, str], Decimal] = {}
    immediate_gross: dict[tuple[str, str], Decimal] = {}
    pieces: dict[tuple[str, str], Decimal] = {}

    for work_order in work_orders:
        batch_size = _work_order_recipe_batch_size(work_order)
        if batch_size <= 0:
            continue
        effective_quantity = _work_order_effective_quantity(work_order)
        coefficient = effective_quantity / batch_size
        counted_output = units.dimension(output_units.get(work_order.recipe_id, "")) == units.COUNT
        for item in _work_order_recipe_items(work_order):
            key = (item.input_sku, item.unit)
            immediate[key] = immediate.get(key, Decimal("0")) + item.quantity * coefficient
            immediate_gross[key] = immediate_gross.get(key, Decimal("0")) + item.gross * coefficient
            if (
                yield_margin
                and counted_output
                and units.dimension(item.unit) == units.MASS
                and item.input_sku in active_recipes
            ):
                pieces[key] = pieces.get(key, Decimal("0")) + effective_quantity

    margins: dict[tuple[str, str], object] = {}
    if yield_margin:
        from shopman.craftsman.services.yield_margin import (
            compute_yield_margin,
            mixer_loss_g_for,
        )

        for key, total_pieces in pieces.items():
            item_ref, unit = key
            margin = compute_yield_margin(
                pieces=total_pieces,
                unit=unit,
                mixer_loss_g=mixer_loss_g_for(active_recipes[item_ref]),
            )
            if margin is not None:
                margins[key] = margin
                immediate[key] += margin.total
                immediate_gross[key] += margin.total

    aggregated: dict[tuple[str, str], _NeedData] = {}

    def add(
        item_ref: str,
        quantity: Decimal,
        gross: Decimal,
        unit: str,
        *,
        depth: int = 0,
        margin: object | None = None,
    ) -> None:
        nested_recipe = active_recipes.get(item_ref)
        if expand and nested_recipe is not None and depth < 5 and nested_recipe.batch_size:
            coefficient = gross / Decimal(str(nested_recipe.batch_size))
            for nested_item in _recipe_items(nested_recipe):
                add(
                    nested_item.input_sku,
                    nested_item.quantity * coefficient,
                    nested_item.gross * coefficient,
                    nested_item.unit,
                    depth=depth + 1,
                )
            return

        key = (item_ref, unit)
        existing = aggregated.get(key)
        if existing is None:
            aggregated[key] = _NeedData(
                item_ref=item_ref,
                quantity=quantity,
                gross=gross,
                unit=unit,
                has_recipe=nested_recipe is not None,
                margin=margin,
            )
        else:
            existing.quantity += quantity
            existing.gross += gross
            if margin is not None:
                existing.margin = margin

    for (item_ref, unit), quantity in immediate.items():
        margin = None if expand else margins.get((item_ref, unit))
        add(item_ref, quantity, immediate_gross[(item_ref, unit)], unit, margin=margin)

    return list(aggregated.values()), bool(margins)


def _recipe_output_units(recipes) -> dict[int, str]:
    """Resolve output units with bounded catalog queries.

    Model validation resolves one SKU at a time.  A read projection instead
    keeps the same Product → Material → recipe metadata precedence while
    loading each catalog only once.
    """
    from shopman.buyman.models import Material
    from shopman.craftsman.models import normalize_recipe_item_unit
    from shopman.offerman.models import Product

    recipes = tuple(recipes)
    output_skus = {recipe.output_sku for recipe in recipes if recipe.output_sku}
    catalog_units = dict(Product.objects.filter(sku__in=output_skus).values_list("sku", "unit"))
    missing = output_skus.difference(catalog_units)
    catalog_units.update(Material.objects.filter(sku__in=missing).values_list("sku", "unit"))
    return {
        recipe.pk: normalize_recipe_item_unit(
            catalog_units.get(recipe.output_sku) or (recipe.meta or {}).get("output_unit")
        )
        for recipe in recipes
    }


def _ingredient_name(
    sku: str,
    *,
    active_recipes: dict[str, Recipe],
    product_names: dict[str, str],
) -> str:
    """Só o nome legível. O SKU NÃO entra aqui.

    Quem tem campo próprio para o SKU deve usá-lo — o nome com ``(SKU)`` embutido
    fazia a lista de insumos repetir o código duas vezes na mesma linha, uma no
    nome e outra logo abaixo. Sem nome cadastrado, o próprio SKU é a única
    identidade segura: inventar uma legenda humana faria parecer que houve
    cadastro e ainda repetiria o código na etiqueta composta.
    """
    if sku in active_recipes:
        recipe = active_recipes[sku]
        return recipe.name or sku
    return product_names.get(sku) or sku


def _product_names(skus: set[str]) -> dict[str, str]:
    if not skus:
        return {}
    names: dict[str, str] = {}
    try:
        from shopman.offerman.models import Product
    except Exception:
        logger.exception("production.product_names_import_failed")
    else:
        names.update(
            (sku, name)
            for sku, name in Product.objects.filter(sku__in=skus).values_list("sku", "name")
            if str(name or "").strip()
        )
    missing = skus - names.keys()
    if not missing:
        return names
    try:
        from shopman.buyman.models import Material
    except Exception:
        logger.exception("production.material_names_import_failed")
    else:
        names.update(
            (sku, name)
            for sku, name in Material.objects.filter(sku__in=missing).values_list("sku", "name")
            if str(name or "").strip()
        )
    return names


def _measure(value: Decimal, unit: str) -> str:
    normalized = value.quantize(Decimal("0.001")).normalize()
    text = format(normalized, "f").replace(".", ",")
    return join_qty(text, unit)


def resolve_production_access(
    user,
    *,
    trusted_station_ref: str = "",
    selected_date: date | None = None,
) -> ProductionSurfaceAccess:
    """Resolve capabilities from the current user, station and date context.

    ``selected_date`` is deliberately part of the boundary now, even though no
    calendar-specific grant exists yet.  That prevents a future historical or
    locked-day rule from being bolted onto individual endpoints.  Station
    requirements are deployment policy until D2 is decided: capability names
    listed in ``PRODUCTION_TRUSTED_STATION_CAPABILITIES`` fail closed when the
    request does not carry a validated station reference.
    """
    del selected_date
    from shopman.backstage.station_trust import is_station_account

    access = _resolve_operator_access(user, trusted_station_ref=trusted_station_ref)
    if is_station_account(user):
        return _station_read_only(access)
    return access


#: O que a conta de uma ESTAÇÃO (o totem do Letreiro) pode escrever na Produção.
#:
#: Fechado por padrão: a estação só lê (WP-F16, P1-27). A conta do totem age sem
#: PIN, num dispositivo que qualquer pessoa alcança, e a loja pode pô-la em qualquer
#: grupo (no de quem opera a Produção, por exemplo, ela planejaria, abriria e fecharia lote). Por
#: isso o teto vale por cima das permissões da conta. Abrir uma exceção é decisão
#: escrita, com o nome da capacidade aqui e o motivo ao lado.
STATION_WRITE_CEILING: frozenset[str] = frozenset()

#: Toda capacidade que muda algo (ou revela o que é cego). A leitura fica de fora.
PRODUCTION_WRITE_CAPABILITIES: tuple[str, ...] = (
    "can_manage_all",
    "can_edit_suggested",
    "can_edit_planned",
    "can_edit_started",
    "can_edit_finished",
    "can_edit_unsold",
    "can_edit_plan",
    "can_start",
    "can_close_qc",
    "can_correct_qc",
    "can_quick_finish",
    "can_override_shortage",
    "can_void",
    "can_record_oven_fact",
    "can_reveal_blind_map",
    "can_print_prep",
)


def _station_read_only(access: ProductionSurfaceAccess) -> ProductionSurfaceAccess:
    """A mesma leitura, sem nenhuma escrita fora do ``STATION_WRITE_CEILING``."""
    return replace(
        access,
        **{name: False for name in PRODUCTION_WRITE_CAPABILITIES if name not in STATION_WRITE_CEILING},
    )


def _resolve_operator_access(user, *, trusted_station_ref: str) -> ProductionSurfaceAccess:
    """As capacidades que as permissões da conta concedem, antes do teto da estação."""
    is_superuser = bool(getattr(user, "is_superuser", False))
    if is_superuser:
        return _full_access()

    can_manage_all = user.has_perm("shop.manage_production")
    has_surface_entry = user.has_perm("backstage.operate_production")

    def view(column: str) -> bool:
        return can_manage_all or has_surface_entry or user.has_perm(f"shop.view_production_{column}") or edit(column)

    def edit(column: str) -> bool:
        return can_manage_all or user.has_perm(f"shop.edit_production_{column}")

    station_capabilities = frozenset(getattr(settings, "PRODUCTION_TRUSTED_STATION_CAPABILITIES", ()))

    def capability(name: str, granted: bool) -> bool:
        if name in station_capabilities and not trusted_station_ref:
            return False
        return granted

    can_edit_plan = edit("suggested") or edit("planned")
    can_start = edit("started")
    can_close_qc = edit("finished")

    return ProductionSurfaceAccess(
        can_manage_all=can_manage_all,
        can_view_suggested=view("suggested"),
        can_edit_suggested=edit("suggested"),
        can_view_planned=view("planned"),
        can_edit_planned=edit("planned"),
        can_view_started=view("started"),
        can_edit_started=edit("started"),
        can_view_finished=view("finished"),
        can_edit_finished=edit("finished"),
        can_view_unsold=view("unsold"),
        can_edit_unsold=edit("unsold"),
        can_view_plan=view("suggested") or view("planned"),
        can_edit_plan=capability("can_edit_plan", can_edit_plan),
        can_start=capability("can_start", can_start),
        can_close_qc=capability("can_close_qc", can_close_qc),
        can_correct_qc=capability(
            "can_correct_qc",
            user.has_perm("backstage.correct_production_qc"),
        ),
        can_quick_finish=capability(
            "can_quick_finish",
            user.has_perm("backstage.quick_finish_production"),
        ),
        can_override_shortage=capability(
            "can_override_shortage",
            user.has_perm("backstage.override_production_shortage"),
        ),
        can_void=capability(
            "can_void",
            user.has_perm("backstage.void_production"),
        ),
        can_record_oven_fact=capability("can_record_oven_fact", can_start),
        can_view_reports=capability(
            "can_view_reports",
            user.has_perm("backstage.view_production_reports"),
        ),
        can_reveal_blind_map=capability(
            "can_reveal_blind_map",
            user.has_perm("backstage.reveal_production_blind_map"),
        ),
        can_print_prep=capability("can_print_prep", can_start or can_edit_plan),
    )


def _full_access() -> ProductionSurfaceAccess:
    return ProductionSurfaceAccess(
        can_manage_all=True,
        can_view_suggested=True,
        can_edit_suggested=True,
        can_view_planned=True,
        can_edit_planned=True,
        can_view_started=True,
        can_edit_started=True,
        can_view_finished=True,
        can_edit_finished=True,
        can_view_unsold=True,
        can_edit_unsold=True,
        can_view_plan=True,
        can_edit_plan=True,
        can_start=True,
        can_close_qc=True,
        can_correct_qc=True,
        can_quick_finish=True,
        can_override_shortage=True,
        can_void=True,
        can_record_oven_fact=True,
        can_view_reports=True,
        can_reveal_blind_map=True,
        can_print_prep=True,
    )


def _preparation_measure(value: Decimal, unit: str, *, mass_unit: str = "g") -> str:
    """Format a preparation measurement without changing its accounting unit.

    Mass is converted definitionally to grams for the floor.  Volume and count
    stay in their canonical dimensions: no density or per-item weight is ever
    guessed.  ``mass_unit='kg'`` is reserved for a future explicit display and
    intentionally keeps exactly three decimal places.
    """
    if units.dimension(unit) == units.MASS:
        converted = units.convert(value, unit, mass_unit)
        if mass_unit == "kg":
            text = format(converted.quantize(Decimal("0.001")), "f")
        else:
            text = format(converted.quantize(Decimal("0.001")).normalize(), "f")
        return join_qty(text.replace(".", ","), mass_unit)
    return _measure(value, unit)


def _scale_rounded(value: Decimal, unit: str) -> Decimal:
    """Massa arredondada para cima à divisão da balança, na unidade de origem.

    Volume e contagem voltam como vieram: não há balança para eles.
    """
    if units.dimension(unit) != units.MASS:
        return value
    from shopman.craftsman.services.yield_margin import compute_scale_target

    grams = Decimal(format(units.convert(value, unit, "g"), "f"))
    return units.convert(compute_scale_target(grams).target_g, "g", unit)


def _plain_decimal(value: Decimal) -> str:
    return format(value.normalize(), "f").replace(".", ",")


def _decimal_fact_string(value: Decimal) -> str:
    """Canonical dot-decimal string for typed machine facts."""
    return format(value.normalize(), "f")


def _weighing_measure(
    value: Decimal,
    unit: str,
) -> tuple[str, tuple[Decimal | None, Decimal | None, Decimal | None, Decimal | None, Decimal | None]]:
    """Round a mass upward to the canonical scale division, preserving facts."""
    if units.dimension(unit) != units.MASS:
        return _preparation_measure(value, unit), (None, None, None, None, None)
    from shopman.craftsman.services.yield_margin import compute_scale_target

    # Avoid exponent notation in the public Decimal contract (``4200``, never
    # ``4.2E+3``) while preserving the exact numeric value.
    theoretical_g = Decimal(format(units.convert(value, unit, "g"), "f"))
    target = compute_scale_target(theoretical_g)
    return (
        _preparation_measure(target.target_g, "g"),
        (
            target.theoretical_g,
            target.target_g,
            target.rounding_delta_g,
            target.accepted_min_g,
            target.accepted_max_g,
        ),
    )


def _can_view_card(card: WorkOrderCardProjection, access: ProductionSurfaceAccess) -> bool:
    return _can_view_status(card.status, access)


def _can_view_work_order(
    work_order: WorkOrder,
    access: ProductionSurfaceAccess,
) -> bool:
    return _can_view_status(work_order.status, access)


def _previous_open(selected_date: date, access: ProductionSurfaceAccess) -> tuple[int, str]:
    """Os lotes ainda em produção do dia anterior mais recente (P1-09, WP-F19).

    À meia-noite o quadro, a Preparação e a Finalização passam a ler o dia novo, e
    o lote confirmado ontem e não finalizado sai de todas elas. A tela de hoje
    avisa: quantos lotes, e de que dia, para o "Ver" levar direto a eles.

    - Só ``started``: é o lote que está no chão. O planejado que nunca foi
      confirmado já tem o alerta dele (``production_alerts``).
    - Só o dia mais recente: o número do aviso é o que o operador encontra ao
      tocar em "Ver". Finalizados esses, o dia anterior a ele aparece.
    - Nada quando a data vista é futura (Planejamento de amanhã): o corte é o
      menor entre a data vista e hoje, e o que está em produção hoje não é "de
      um dia anterior".
    """
    if not _can_view_status(WorkOrder.Status.STARTED, access):
        return 0, ""
    cutoff = min(selected_date, timezone.localdate())
    latest = (
        WorkOrder.objects.filter(target_date__lt=cutoff, status=WorkOrder.Status.STARTED)
        .order_by("-target_date")
        .values_list("target_date", flat=True)
        .first()
    )
    if latest is None:
        return 0, ""
    count = WorkOrder.objects.filter(target_date=latest, status=WorkOrder.Status.STARTED).count()
    return count, latest.isoformat()


def _can_view_status(status: str, access: ProductionSurfaceAccess) -> bool:
    if status == WorkOrder.Status.PLANNED:
        return access.can_view_planned
    if status == WorkOrder.Status.STARTED:
        return access.can_view_started
    if status == WorkOrder.Status.FINISHED:
        return access.can_view_finished
    return access.can_manage_all


def _wo_started_qty(wo: WorkOrder) -> Decimal | None:
    """Extract started quantity from work order events."""
    if wo.status in (WorkOrder.Status.PLANNED,):
        return None
    prefetched = getattr(wo, "_prefetched_objects_cache", {}).get("events")
    if prefetched is None:
        events = wo.events.filter(kind="started").order_by("-seq")[:1]
    else:
        events = sorted(
            (event for event in prefetched if event.kind == "started"),
            key=lambda event: event.seq,
            reverse=True,
        )[:1]
    for event in events:
        qty = (event.payload or {}).get("quantity")
        if qty is not None:
            return Decimal(str(qty))
    return wo.quantity


def _wo_started_assumed(wo: WorkOrder) -> bool:
    """O previsto foi assumido igual ao planejado, sem abertura declarada?

    Verdade quando o fechamento abriu o lote sozinho (``payload.implicit``) ou
    quando o lote saiu de ``planned`` sem evento de abertura com quantidade.
    """
    if wo.status in (WorkOrder.Status.PLANNED, WorkOrder.Status.VOID):
        return False
    prefetched = getattr(wo, "_prefetched_objects_cache", {}).get("events")
    if prefetched is None:
        latest = wo.events.filter(kind="started").order_by("-seq").first()
    else:
        latest = max(
            (event for event in prefetched if event.kind == "started"),
            key=lambda event: event.seq,
            default=None,
        )
    if latest is None:
        return True
    payload = latest.payload or {}
    return bool(payload.get("implicit")) or payload.get("quantity") is None


def _qty(value: Decimal) -> str:
    value = _decimal_value(value)
    if not value:
        return "0"
    return format(value.quantize(Decimal("0.001")).normalize(), "f")


def _decimal_value(value) -> Decimal:
    try:
        if value in (None, ""):
            return Decimal("0")
        return Decimal(str(value))
    except Exception:
        # O número gravado conta zero no cálculo da produção.
        logger.warning("production_decimal_value_parse_failed value=%r", value, exc_info=True)
        return Decimal("0")


def _format_datetime(dt) -> str:
    if dt is None:
        return ""
    local = timezone.localtime(dt)
    return format_local(local, "%d/%m às {clock}")


# ── Painel de previsão da produção (estilo "painel de aeroporto") ──────
# Uma linha por fornada (WO = voo), 4 colunas: PRODUTO | QUANTIDADE |
# HORÁRIO | STATUS. O status É a escada de confiança (refino Pablo):
#   PLANEJADO  — só planejado; quantidade e horário são estimativa histórica;
#   PREVISTO   — entrou em produção (start trava a quantidade; horário =
#                started_at + duração mediana);
#   FECHADO    — lote finalizado (estoque físico): quantidade e horário REAIS.
#                "Confirmado" era a palavra da Qualidade ("Para confirmar"), e o
#                Letreiro dizia o contrário da tela de Qualidade (beta 05/11);
#                Permanece no painel por um TTL (config) e sai — pão
#                materializado é assunto da gôndola, não do quadro;
#   ATRASADO   — horário previsto estourou a margem (config) na data corrente.
# Horários pela mediana dos últimos 28 dias do ledger (robusta a dias
# atípicos); margem e TTL em ProductionConfig.panel.

_FORECAST_HISTORY_DAYS = 28

_FORECAST_STATUS_LABELS = {
    "scheduled": "Planejado",
    "in_progress": "Previsto",
    "delayed": "Atrasado",
    "arrived": "Finalizado",
}


@dataclass(frozen=True)
class ForecastRowProjection:
    ref: str  # identidade estável da fornada (anima entrada/saída na UI)
    output_sku: str
    recipe_name: str
    qty: str  # a quantidade RELEVANTE do momento (planejada→prevista→realizada)
    # Unidade do que o lote produz (``un``, ``g``, ``kg``...): massa no Letreiro
    # se lê em quilo, nunca como peça.
    unit: str
    eta_display: str  # "HH:MM" ou "—" (sem história e sem SLA)
    eta_is_actual: bool  # True = horário real da confirmação
    status: str  # scheduled | in_progress | delayed | arrived
    status_label: str  # Planejado | Previsto | Atrasado | Confirmado
    history_days: int  # amostra por trás da estimativa (transparência)


@dataclass(frozen=True)
class ProductionForecastProjection:
    selected_date: str
    selected_date_display: str
    generated_at_display: str
    rows: tuple[ForecastRowProjection, ...]
    access: ProductionSurfaceAccess
    actions: tuple[ProductionActionProjection, ...] = ()
    generated_at: str = ""
    source_revision: str = ""
    fresh_until: str = ""
    contract_version: int = PRODUCTION_CONTRACT_VERSION


def _median_int(values: list[int]) -> int | None:
    if not values:
        return None
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) // 2


def _forecast_history(recipe_ids: list[int], before: date) -> dict[int, tuple[int | None, int | None, int]]:
    """Por receita: (mediana da hora-do-dia de conclusão em minutos,
    mediana da duração start→finish em minutos, dias de amostra)."""
    since = before - timedelta(days=_FORECAST_HISTORY_DAYS)
    rows = WorkOrder.objects.filter(
        recipe_id__in=recipe_ids,
        status=WorkOrder.Status.FINISHED,
        target_date__gte=since,
        target_date__lt=before,
        finished_at__isnull=False,
    ).values_list("recipe_id", "started_at", "finished_at")
    finish_tods: dict[int, list[int]] = {}
    durations: dict[int, list[int]] = {}
    for recipe_id, started_at, finished_at in rows:
        local_finish = timezone.localtime(finished_at)
        finish_tods.setdefault(recipe_id, []).append(local_finish.hour * 60 + local_finish.minute)
        if started_at is not None:
            minutes = int((finished_at - started_at).total_seconds() // 60)
            if 0 < minutes < 24 * 60:
                durations.setdefault(recipe_id, []).append(minutes)
    return {
        recipe_id: (
            _median_int(finish_tods.get(recipe_id, [])),
            _median_int(durations.get(recipe_id, [])),
            len(finish_tods.get(recipe_id, [])),
        )
        for recipe_id in recipe_ids
    }


def _forecast_eta_display(eta) -> str:
    return format_clock(eta) if eta else "—"


def build_production_forecast(
    selected_date: date | None = None,
    *,
    access: ProductionSurfaceAccess | None = None,
) -> ProductionForecastProjection:
    """O painel: fornadas da data, com previsão histórica e status vivo."""
    from datetime import datetime
    from datetime import time as dt_time

    from shopman.shop.production_config import ProductionConfig

    panel = ProductionConfig.load().panel
    target = selected_date or timezone.localdate()
    access = access or _full_access()
    now = timezone.localtime()
    tz_info = timezone.get_current_timezone()

    orders = list(
        WorkOrder.objects.filter(target_date=target)
        .exclude(status=WorkOrder.Status.VOID)
        .select_related("recipe")
        .prefetch_related("events")
        .order_by("output_sku", "created_at")
    )
    orders = [order for order in orders if _can_view_work_order(order, access)]
    history = _forecast_history(sorted({wo.recipe_id for wo in orders}), target)
    output_units = _recipe_output_units({wo.recipe for wo in orders})

    rows: list[tuple[tuple, ForecastRowProjection]] = []
    for wo in orders:
        finish_tod, duration_min, sample = history.get(wo.recipe_id, (None, None, 0))

        if wo.status == WorkOrder.Status.FINISHED and wo.finished is not None:
            # Confirmado sai do painel após o TTL — só na data corrente
            # (olhando um dia passado, o quadro é o registro do dia inteiro).
            if (
                target == now.date()
                and wo.finished_at is not None
                and now > wo.finished_at + timedelta(minutes=panel.confirmed_ttl_minutes)
            ):
                continue
            qty = wo.finished
            eta = wo.finished_at
            status = "arrived"
            eta_actual = True
        elif wo.status == WorkOrder.Status.STARTED:
            qty = _wo_started_qty(wo) or wo.quantity
            if duration_min is None:
                # `max_started_minutes` é meta editável no Admin: não-numérico
                # cairia em ValueError e grande demais estouraria o timedelta.
                # `_decimal_meta` neutraliza o lixo; o try segura o overflow.
                duration_min = int(_decimal_meta(wo.recipe.meta, "max_started_minutes")) or None
            try:
                eta = wo.started_at + timedelta(minutes=duration_min) if (wo.started_at and duration_min) else None
            except OverflowError:
                eta = None
            status = "in_progress"
            eta_actual = False
        else:  # planned
            qty = wo.quantity
            eta = (
                datetime.combine(target, dt_time(finish_tod // 60, finish_tod % 60), tzinfo=tz_info)
                if finish_tod is not None
                else None
            )
            status = "scheduled"
            eta_actual = False

        if status in ("scheduled", "in_progress") and eta is not None and target == now.date():
            if now > eta + timedelta(minutes=panel.delay_tolerance_minutes):
                status = "delayed"

        row = ForecastRowProjection(
            ref=wo.ref,
            output_sku=wo.output_sku,
            recipe_name=wo.recipe.name,
            qty=_qty(qty),
            unit=output_units.get(wo.recipe_id, ""),
            eta_display=_forecast_eta_display(eta),
            eta_is_actual=eta_actual,
            status=status,
            status_label=_FORECAST_STATUS_LABELS[status],
            history_days=sample,
        )
        sort_eta = timezone.localtime(eta) if eta else None
        rows.append(((sort_eta is None, sort_eta or now, wo.output_sku), row))

    rows.sort(key=lambda pair: pair[0])
    return ProductionForecastProjection(
        selected_date=target.isoformat(),
        selected_date_display=target.strftime("%d/%m/%Y"),
        generated_at_display=format_clock(now),
        rows=tuple(row for _, row in rows),
        access=access,
    )
