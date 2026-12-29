// Mock backend mínimo p/ os e2e do Produção, backend-independente. Ramifica pelo COOKIE que
// o BFF encaminha (djangoProxy repassa o header cookie ao Django):
//   · com `e2e_session=authed` → sessão de operador AUTENTICADA + boards vazios (o shell
//     passa dos gates e as telas de operador renderizam o estado vazio acolhedor);
//   · sem o cookie → 403 nos endpoints de operador (device não autenticado → o gate de
//     login aparece), espelhando o Django real ("quando não autenticado, o endpoint 403a").
// Não há fixture de storefront: o menuboard paralelo foi aposentado e qualquer
// consulta a /storefront/ deve ficar evidente como 404 do mock.
// Login efetivo, lock (Opção C) e ações reais rodam contra o Django real (reviewer local).
import { createServer } from "node:http";

const port = Number(process.env.MOCK_PORT || 8797);

// Uma identidade: `locked` é literalmente "não há operador". O mock dizia
// `operator: null, locked: false` — combinação que o servidor não produz, e que
// só fazia sentido quando existia um interruptor para desligar o gate.
const SESSION_AUTHED = {
  station: "balcao",
  operator: { id: 1, username: "admin", name: "Admin" },
  locked: false,
  pin_must_change: false,
  // A antessala responde sobre a capability da superfície (OperatorSessionView): o
  // shell só monta as telas com `authorized`.
  authorized: true,
};

const SESSION_LOCKED = {
  station: "balcao",
  operator: null,
  locked: true,
  pin_must_change: false,
  authorized: false,
};

const ACCESS = {
  can_view_suggested: true,
  can_view_planned: true,
  can_edit_planned: true,
  can_view_started: true,
  can_edit_started: true,
  can_view_finished: true,
  can_edit_finished: true,
};

const BOARD = {
  board: {
    selected_date: "2026-07-06",
    selected_date_display: "domingo, 6 de julho",
    selected_position_ref: "",
    access: ACCESS,
    base_recipes: [],
    matrix_rows: [],
    counts: { planned: 0, started: 0, finished: 0, planned_qty: "0", started_qty: "0", finished_qty: "0" },
  },
};

const LONG_COPY_BOARD = {
  board: {
    ...BOARD.board,
    matrix_rows: [
      {
        recipe_pk: 91,
        output_sku: "PAO-FERMENTACAO-NATURAL-12345",
        recipe_name: "Pão de fermentação natural com castanhas brasileiras",
        base_usages: [],
        suggestion: {
          recipe_pk: 91,
          recipe_ref: "pao-fermentacao-natural-castanhas",
          recipe_name: "Pão de fermentação natural com castanhas brasileiras",
          base_usages: [],
          output_sku: "PAO-FERMENTACAO-NATURAL-12345",
          quantity: "12345,75",
          committed: "9876,5",
          avg_demand: "12000,25",
          confidence: "Alta",
          sample_size: 30,
          high_demand_applied: true,
          projected: "12000",
          margin: "-9530,75",
          safety_percent: 10,
          same_weekday: true,
          season_label: "",
          season_fallback: false,
          current_season_label: "",
          soldout_days: 0,
          waste_percent: 0,
          waste_discounted: false,
          material_shortages: [],
          fits_quantity: "",
        },
        // O lote planejado esperando o Confirmar: a linha que a Produção mostra (KISS,
        // 28/11: o que já está em produção ou finalizado vira uma linha só, recolhida).
        planned_orders: [
          {
            pk: 9101,
            ref: "WO-9101",
            rev: 1,
            recipe_pk: 91,
            recipe_ref: "pao-fermentacao-natural-castanhas",
            recipe_name: "Pão de fermentação natural com castanhas brasileiras",
            base_usages: [],
            output_sku: "PAO-FERMENTACAO-NATURAL-12345",
            status: "planned",
            status_label: "Planejado",
            tone: "info",
            planned_qty: "12345,75",
            started_qty: "",
            finished_qty: "",
            yield_rate: "",
            loss: "0",
            operator_ref: "admin",
            position_ref: "forno",
            target_date_display: "domingo, 6 de julho",
            started_at_display: "",
            created_at_display: "05/07 18:00",
            progress_pct: 0,
            can_void: true,
            position_name: "Forno",
            created_at_time: "18:00",
          },
        ],
        started_orders: [],
        finished_orders: [],
        planned_qty: "12345,75",
        started_qty: "0",
        finished_qty: "0",
        loss_qty: "0",
      },
    ],
  },
};

const FORECAST = {
  forecast: {
    selected_date: "2026-07-06",
    selected_date_display: "domingo, 6 de julho",
    generated_at_display: "12:00",
    rows: [
      {
        ref: "WO-ATRASADA",
        output_sku: "PAO-FRANCES",
        recipe_name: "Pão francês",
        qty: "40",
        unit: "un",
        eta_display: "06:30",
        eta_is_actual: false,
        status: "delayed",
        status_label: "ATRASADO",
        history_days: 30,
      },
    ],
    access: ACCESS,
    actions: [],
  },
};
const KDS = { kds: { cards: [], actions: [], total_count: 0, late_count: 0 } };
const MISE = { mise_en_place: { selected_date: "2026-07-06", lines: [] } };
const ALERTS = { alerts: [], counts: { active: 0, critical: 0 } };
const QC = {
  qc: {
    selected_date: "2026-07-06",
    selected_date_display: "domingo, 6 de julho",
    orders: [
      {
        pk: 42,
        ref: "WO-0042",
        rev: 3,
        recipe_name: "Pão francês",
        output_sku: "PAO-FRANCES",
        position_ref: "forno-1",
        status: "started",
        planned_qty: "40",
        started_qty: "40",
        started_at_display: "06:30",
        elapsed_minutes: 20,
        can_close: true,
        closed: false,
        can_correct: false,
        quality_reviewed: false,
        partition: [],
        correction_count: 0,
        last_correction_at_display: "",
        promised: {
          date: "2026-11-24",
          planned_qty: "40",
          ordered_qty: "12",
          free_qty: "28",
          over_plan_qty: "0",
          orders: [],
        },
        full_price_qty: "0",
        discounted_qty: "0",
        loss_qty: "0",
        quality_exception: false,
        closed_by: "",
        closed_at_display: "",
        typical_loss_qty: "",
        alert_waiting_count: null,
      },
    ],
    closed_count: 0,
    total_count: 1,
    grades: [
      { ref: "standard", label: "Normal", rank: 30, markdown_percent: 0, is_default: true },
    ],
    defects: [],
    recipes: [],
    previous_open_count: 0,
    previous_open_date: "",
    access: ACCESS,
    actions: [{ ref: "finish:42", enabled: true, expected_rev: 3, proof: "finish-proof" }],
    generated_at: "2099-01-01T11:59:00Z",
    source_revision: "qc:1",
    fresh_until: "2099-01-01T12:01:00Z",
    contract_version: 1,
  },
};

const REPORTS = {
  reports: {
    filters: {
      report_kind: "history",
      date_from: "2026-07-01",
      date_to: "2026-07-06",
    },
    history_rows: [
      {
        ref: "WO-0042",
        date: "06/07/2026",
        recipe_name: "Pão francês",
        position_ref: "forno-1",
        qty_planned: "40",
        qty_started: "40",
        qty_finished: "38",
        qty_loss: "2",
        yield_rate: "95%",
        operator_ref: "admin",
        duration_minutes: "60",
      },
    ],
    operator_rows: [],
    waste_rows: [],
    quality_rows: [],
    available_recipes: [{ ref: "pao-frances", name: "Pão francês" }],
    available_positions: [{ ref: "forno-1", name: "Forno 1" }],
  },
  pagination: {
    total: 2,
    page_size: 1,
    from: 1,
    to: 1,
    sort: "default",
    next_cursor: "cursor-e2e-seguinte",
    previous_cursor: "",
  },
};

// ── Cenário POVOADO (prévia e capturas): receitas, planejados e lotes ─────────────────
// Liga por cookie `e2e_scenario=populated` ou, para a prévia em túnel (quem abre o link
// não tem cookie), por `MOCK_SCENARIO=populated`, que também trata toda chamada como
// sessão autenticada. Os e2e seguem no board vazio: o cenário só existe quando pedido.
const ACCESS_FULL = {
  ...ACCESS,
  can_manage_all: true,
  can_edit_suggested: true,
  can_view_unsold: true,
  can_edit_unsold: true,
  can_view_plan: true,
};

const STATUS_LABEL = { planned: "Planejado", started: "Em produção", finished: "Finalizado" };

function workOrder(pk, recipe, status, qty) {
  return {
    pk,
    ref: `WO-${String(pk).padStart(4, "0")}`,
    rev: 1,
    recipe_pk: recipe.pk,
    recipe_ref: recipe.ref,
    recipe_name: recipe.name,
    base_usages: [],
    output_sku: recipe.sku,
    status,
    status_label: STATUS_LABEL[status],
    tone: status === "finished" ? "success" : "info",
    planned_qty: qty,
    started_qty: status === "planned" ? "" : qty,
    finished_qty: status === "finished" ? qty : "",
    yield_rate: status === "finished" ? "100%" : "",
    loss: "0",
    operator_ref: "admin",
    position_ref: "forno",
    target_date_display: "domingo, 6 de julho",
    started_at_display: status === "planned" ? "" : "06:30",
    created_at_display: "05/07 18:00",
    progress_pct: status === "finished" ? 100 : status === "started" ? 50 : 0,
    can_void: status === "planned",
    position_name: "Forno",
    created_at_time: "18:00",
  };
}

function suggestionFor(recipe, quantity) {
  return {
    recipe_pk: recipe.pk,
    recipe_ref: recipe.ref,
    recipe_name: recipe.name,
    base_usages: [],
    output_sku: recipe.sku,
    quantity,
    committed: "0",
    avg_demand: quantity,
    confidence: "Alta",
    sample_size: 8,
    high_demand_applied: false,
    projected: quantity,
    margin: "0",
    safety_percent: 10,
    same_weekday: true,
    season_label: "",
    soldout_days: 0,
    waste_percent: 0,
    waste_discounted: false,
    material_shortages: [],
    fits_quantity: "",
    season_fallback: false,
    current_season_label: "",
    recent_days: [],
    bi_notes: [],
  };
}

const RECIPES = [
  { pk: 1, ref: "pao-frances", sku: "PAO-FRANCES", name: "Pão francês", kind: "bread", kind_label: "Pão" },
  { pk: 2, ref: "baguete-tradicional", sku: "BAGUETE", name: "Baguete tradicional", kind: "bread", kind_label: "Pão" },
  { pk: 3, ref: "croissant-manteiga", sku: "CROISSANT", name: "Croissant de manteiga", kind: "viennoiserie", kind_label: "Viennoiserie" },
  { pk: 4, ref: "pain-au-chocolat", sku: "PAIN-CHOCO", name: "Pain au chocolat", kind: "viennoiserie", kind_label: "Viennoiserie" },
  { pk: 5, ref: "levain-campagne", sku: "CAMPAGNE", name: "Pão de campanha (levain)", kind: "bread", kind_label: "Pão" },
  { pk: 6, ref: "brioche", sku: "BRIOCHE", name: "Brioche", kind: "enriched", kind_label: "Massa enriquecida" },
];
const [FRANCES, BAGUETE, CROISSANT, CHOCO, CAMPAGNE, BRIOCHE] = RECIPES;

function matrixRow(recipe, { suggest, planned = [], started = [], finished = [] }) {
  const sum = (orders) => String(orders.reduce((total, order) => total + Number(order.planned_qty), 0));
  return {
    recipe_pk: recipe.pk,
    output_sku: recipe.sku,
    recipe_name: recipe.name,
    base_usages: [],
    suggestion: suggest ? suggestionFor(recipe, suggest) : null,
    planned_orders: planned,
    started_orders: started,
    finished_orders: finished,
    planned_qty: sum([...planned, ...started, ...finished]),
    started_qty: sum([...started, ...finished]),
    finished_qty: sum(finished),
    loss_qty: "0",
    output_unit: "un",
  };
}

const POPULATED_ROWS = [
  matrixRow(FRANCES, { suggest: "120", planned: [workOrder(101, FRANCES, "planned", "120")] }),
  matrixRow(BAGUETE, {
    suggest: "40",
    planned: [workOrder(102, BAGUETE, "planned", "24"), workOrder(103, BAGUETE, "planned", "16")],
  }),
  matrixRow(CROISSANT, { suggest: "60", started: [workOrder(104, CROISSANT, "started", "60")] }),
  matrixRow(CHOCO, { suggest: "36", finished: [workOrder(105, CHOCO, "finished", "36")] }),
  matrixRow(CAMPAGNE, { suggest: "12" }),
  matrixRow(BRIOCHE, { suggest: "18", planned: [workOrder(106, BRIOCHE, "planned", "18")] }),
];
const POPULATED_ORDERS = POPULATED_ROWS.flatMap((row) => [
  ...row.planned_orders,
  ...row.started_orders,
  ...row.finished_orders,
]);

const BOARD_POPULATED = {
  board: {
    ...BOARD.board,
    selected_operator_ref: "",
    selected_base_recipe: "",
    access: ACCESS_FULL,
    work_orders: POPULATED_ORDERS,
    planned_queue: POPULATED_ORDERS.filter((order) => order.status === "planned"),
    started_queue: POPULATED_ORDERS.filter((order) => order.status === "started"),
    finished_queue: POPULATED_ORDERS.filter((order) => order.status === "finished"),
    recipes: RECIPES.map(({ pk, ref, name }) => ({ pk, ref, name })),
    positions: [{ pk: 7, ref: "forno", name: "Forno", is_default: true }],
    default_position_pk: 7,
    suggestions: POPULATED_ROWS.map((row) => row.suggestion).filter(Boolean),
    matrix_rows: POPULATED_ROWS,
    matrix_groups: [],
    actions: [],
    purchase_url: "",
    counts: {
      total: POPULATED_ORDERS.length,
      planned: 4,
      started: 1,
      finished: 1,
      void: 0,
      planned_qty: "214",
      started_qty: "60",
      finished_qty: "36",
      loss_qty: "0",
    },
  },
};

// ── Cenário POVOADO com quantidade em kg (#4592) ──────────────────────────────────────
// `e2e_scenario=populated-kg`: o quadro povoado mais uma massa medida em kg, com um lote a
// confirmar e outro em produção. As colunas Planejado e Previsto mostram "43,2 kg" e
// "21,6 kg", e o `quantityOneLine.spec.ts` mede que número e unidade não se separam.
const MASSA_KG = { pk: 7, ref: "massa-folhada", sku: "MASSA-FOLHADA", name: "Massa folhada", kind: "base", kind_label: "Base" };
const KG_ROW = {
  ...matrixRow(MASSA_KG, {
    planned: [workOrder(110, MASSA_KG, "planned", "21.6")],
    started: [workOrder(111, MASSA_KG, "started", "21.6")],
  }),
  output_unit: "kg",
};
const KG_ORDERS = [...KG_ROW.planned_orders, ...KG_ROW.started_orders];
const BOARD_POPULATED_KG = {
  board: {
    ...BOARD_POPULATED.board,
    work_orders: [...KG_ORDERS, ...POPULATED_ORDERS],
    planned_queue: [KG_ORDERS[0], ...BOARD_POPULATED.board.planned_queue],
    started_queue: [KG_ORDERS[1], ...BOARD_POPULATED.board.started_queue],
    matrix_rows: [KG_ROW, ...POPULATED_ROWS],
  },
};

function qcOrder(pk, recipe, extra) {
  return {
    ...QC.qc.orders[0],
    pk,
    ref: `WO-${String(pk).padStart(4, "0")}`,
    recipe_name: recipe.name,
    output_sku: recipe.sku,
    position_ref: "forno",
    position_name: "Forno",
    ...extra,
  };
}

const QC_POPULATED = {
  qc: {
    ...QC.qc,
    orders: [
      qcOrder(104, CROISSANT, { planned_qty: "60", started_qty: "60", started_at_display: "06:10", elapsed_minutes: 42 }),
      qcOrder(107, FRANCES, { planned_qty: "80", started_qty: "80", started_at_display: "05:40", elapsed_minutes: 70 }),
      qcOrder(108, BAGUETE, { planned_qty: "24", started_qty: "24", started_at_display: "06:20", elapsed_minutes: 30 }),
      qcOrder(105, CHOCO, {
        status: "finished",
        planned_qty: "36",
        started_qty: "36",
        can_close: false,
        closed: true,
        full_price_qty: "34",
        loss_qty: "2",
        closed_by: "admin",
        closed_at_display: "07:15",
      }),
    ],
    closed_count: 1,
    total_count: 4,
    grades: [
      { ref: "excellent", label: "Ótimo", rank: 40, markdown_percent: 0, is_default: false },
      { ref: "standard", label: "Normal", rank: 30, markdown_percent: 0, is_default: true },
      { ref: "fair", label: "Razoável", rank: 20, markdown_percent: 20, is_default: false },
    ],
    defects: [
      { ref: "shape", label: "Formato", hint: "Fora do padrão visual", forces_discard: false },
      { ref: "burned", label: "Queimado", hint: "Sem condição de venda", forces_discard: true },
    ],
    recipes: RECIPES.map(({ pk, ref, name }) => ({ pk, ref, name })),
    previous_open_count: 2,
    previous_open_date: "2026-07-05",
    access: ACCESS_FULL,
    actions: [104, 107, 108].map((pk) => ({
      ref: `finish:${pk}`,
      enabled: true,
      expected_rev: 3,
      proof: `finish-proof-${pk}`,
    })),
  },
};

const RECIPE_ACCESS = { can_view: true, can_edit: true, capture_available: false, purchase_url: "http://compras.e2e.test" };
const PRODUCTION_MODE_OPTIONS = [
  { value: "batch", label: "Em lote" },
  { value: "made_to_order", label: "Na hora" },
];
const RECIPE_CARDS = RECIPES.map((recipe, index) => ({
  ref: recipe.ref,
  name: recipe.name,
  kind: recipe.kind,
  kind_label: recipe.kind_label,
  output_sku: recipe.sku,
  output_name: recipe.name,
  has_ficha: index !== 5,
  production_mode: index === 5 ? "" : "batch",
  production_mode_label: index === 5 ? "" : "Em lote",
  current_version_number: index === 5 ? null : 2,
  version_count: index === 5 ? 1 : 2,
  draft_count: index === 5 ? 1 : 0,
  anchor_kind: "flour",
  hydration_display: recipe.kind === "bread" ? "68%" : "",
  updated_at_display: "04/07/2026",
  is_active: true,
  is_favorite: index === 0,
  rating_display: index < 3 ? "4,5" : "",
  rating_count: index < 3 ? 6 : 0,
  provenance_kind: index === 0 ? "house" : "agent",
  provenance_label: index === 0 ? "Da casa" : "Do cadastro inicial",
  review_status: index === 5 ? "" : index === 0 ? "confirmed" : index === 2 ? "changed" : "pending",
  review_label:
    index === 5 ? "" : index === 0 ? "Conferida" : index === 2 ? "Mudou depois da conferência" : "Não conferida",
}));

// A fila do padeiro: do que mais sai para o que menos sai, a massa da peça em destaque.
const DAILY_LIMITS = {
  limits: {
    items: [
      {
        ref: "croissant", name: "Croissant", status: "pending", status_label: "A aprovar",
        current: "144", seen: "144", on_sale: true, suggested: "85", headline: "Sugestão: 85 por dia", current_label: "Vale hoje: 144 por dia",
        basis: [
          "Em 5 dias dos últimos 12 meses de movimento vendemos 85 ou mais.",
          "Média: 37,9 por dia. Melhor dia: 93, em 09/05/2026. Contado de 280 dias com venda.",
        ],
        decided_display: "",
      },
      {
        ref: "pita", name: "Pita", status: "learning", status_label: "Provisório",
        current: "72", seen: "72", on_sale: true, suggested: null, headline: "Ainda sem sugestão", current_label: "Vale hoje: 72 por dia",
        basis: ["A sugestão precisa de 30 dias de venda; ainda há 9."], decided_display: "",
      },
    ],
    pending_total: 1,
  },
};

const RECIPE_REVIEW = {
  queue: {
    items: [
      {
        ref: "massa-brioche",
        name: "Massa Brioche",
        kind_label: "Massa doce",
        output_sku: "MASSA-BRIOCHE",
        output_name: "",
        version_number: 2,
        provenance_kind: "agent",
        provenance_label: "Do cadastro inicial",
        provenance_detail: "Ficha do cadastro inicial, ainda não conferida por ninguém da casa.",
        review_status: "pending",
        review_label: "Não conferida",
        dough_sku: "",
        dough_name: "",
        sold_display: "41.230 vendidos em 12 meses por 6 produtos",
      },
      {
        ref: "pain-aux-raisins",
        name: "Pain aux Raisins",
        kind_label: "Viennoiserie",
        output_sku: "PAIN-RAISINS",
        output_name: "Pain aux Raisins",
        version_number: 1,
        provenance_kind: "agent",
        provenance_label: "Do cadastro inicial",
        provenance_detail: "Ficha do cadastro inicial, ainda não conferida por ninguém da casa.",
        review_status: "pending",
        review_label: "Não conferida",
        dough_sku: "MASSA-BRIOCHE",
        dough_name: "Massa Brioche",
        sold_display: "8.904 vendidos em 12 meses",
      },
      {
        ref: "baguete-tradicao",
        name: "Baguete Tradição",
        kind_label: "Pão",
        output_sku: "BAGUETE",
        output_name: "Baguete Tradição",
        version_number: 3,
        provenance_kind: "notebook",
        provenance_label: "Do caderno",
        provenance_detail: "Uma foto do caderno, lida pelo sistema.",
        review_status: "changed",
        review_label: "Mudou depois da conferência",
        dough_sku: "MASSA-TRADICAO",
        dough_name: "Massa Tradição",
        sold_display: "6.120 vendidos em 12 meses",
      },
    ],
    total: 3,
    confirmed_total: 64,
    recipe_total: 67,
  },
  access: RECIPE_ACCESS,
};
const RECIPE_BOOK = {
  book: {
    entries: RECIPE_CARDS,
    kinds: [
      { value: "bread", label: "Pão" },
      { value: "viennoiserie", label: "Viennoiserie" },
      { value: "enriched", label: "Massa enriquecida" },
    ],
    count: RECIPE_CARDS.length,
    page: 1,
    page_size: 48,
    total: RECIPE_CARDS.length,
    has_next: false,
    sort: "updated",
  },
  access: RECIPE_ACCESS,
};
const RECIPE_DRAFTS = new Set();

function lensItem(sku, name, role, roleLabel, grams, pct, anchor, note = "") {
  return {
    ref: `ingredient-${sku || name}`,
    sku,
    name,
    role,
    role_label: roleLabel,
    quantity_display: `${grams} g`,
    quantity_g: String(grams),
    unit: "g",
    pct_display: pct,
    is_anchor: anchor,
    matched: true,
    recipe_version_ref: "",
    composition: "additional",
    composition_label: "Adicional",
    quantity_rule_display: "Exata",
    note,
  };
}
const LENS = {
  is_bakery: true,
  anchor_kind: "flour",
  anchor_label: "Farinha",
  basis_display: "1.000 g de farinha",
  standardized: true,
  anchor_total_display: "1.000 g",
  total_mass_display: "1.700 g",
  ingredients: [
    lensItem("FARINHA-T65", "Farinha T65", "flour", "Farinha", 1000, "100%", true),
    lensItem("AGUA", "Água", "liquid", "Líquido", 660, "66%", false, "A conferir: no inverno a massa pede 680 g."),
    lensItem("SAL", "Sal", "salt", "Sal", 20, "2%", false),
    lensItem("FERMENTO", "Fermento biológico", "leavening", "Fermento", 20, "2%", false),
  ],
  final_mix: [],
  final_mix_differs: false,
  bom: [],
  bom_differs: false,
  metrics: [
    {
      code: "hydration",
      label: "Hidratação",
      value_display: "66%",
      low_display: "60%",
      high_display: "75%",
      max_display: "",
      tone: "ok",
      note: "",
    },
  ],
  warnings: [],
};

function formulaItem(ref, sku, name, role, grams, note = "") {
  return {
    ref,
    sku,
    name,
    role,
    quantity: { kind: "fixed", minimum: grams, target: grams, maximum: grams, unit: "g" },
    composition: "additional",
    ...(note ? { note } : {}),
  };
}
const FORMULA = {
  anchor: { kind: "flour" },
  basis_g: 1000,
  standardized: true,
  ingredients: [
    formulaItem("ingredient-flour", "FARINHA-T65", "Farinha T65", "flour", 1000),
    formulaItem("ingredient-water", "AGUA", "Água", "liquid", 660, "A conferir: no inverno a massa pede 680 g."),
    formulaItem("ingredient-salt", "SAL", "Sal", "salt", 20),
  ],
};

function recipeVersion(number, status, statusLabel) {
  return {
    id: number,
    number,
    status,
    status_label: statusLabel,
    label: number === 2 ? "Mais hidratada" : "Primeira",
    yield_quantity: "28",
    yield_unit: "un",
    yield_display: "28 un",
    source_kind: "manual",
    source_label: "Escrita à mão",
    created_by: "admin",
    created_at_display: number === 2 ? "04/07/2026" : "01/06/2026",
    published_at_display: status === "draft" ? "" : number === 2 ? "04/07/2026" : "01/06/2026",
    notes: "",
    steps: [
      { name: "Misturar", instructions: "Misturar até o ponto de véu.", target_seconds: 600, target_display: "10 min", temperature_celsius: null, note: "" },
      { name: "Assar", instructions: "Forno com vapor.", target_seconds: 1200, target_display: "20 min", temperature_celsius: 230, note: "" },
    ],
    lens: LENS,
    // A suíte cria a fórmula do zero no editor; a prévia (MOCK_RECIPE_FORMULA=1) abre com ela.
    formula: process.env.MOCK_RECIPE_FORMULA ? FORMULA : {},
    origin: {},
    provenance_kind: "agent",
    provenance_label: "Do cadastro inicial",
    provenance_detail: "Ficha do cadastro inicial, ainda não conferida por ninguém da casa.",
    review_status: status === "draft" ? "" : "pending",
    review_label: status === "draft" ? "" : "Não conferida",
    review_by_name: "",
    review_at_display: "",
  };
}

function recipeDetail(card) {
  const draft = RECIPE_DRAFTS.has(card.ref) ? recipeVersion(3, "draft", "Rascunho") : null;
  return {
    entry: {
      ref: card.ref,
      revision: "2026-07-04T12:00:00+00:00",
      name: card.name,
      kind: card.kind,
      kind_label: card.kind_label,
      output_sku: card.output_sku,
      output_name: card.output_name,
      notes: "",
      is_active: true,
      current_version_number: card.current_version_number,
      ficha_ref: card.has_ficha ? card.ref : "",
      execution_in_sync: true,
      execution: {
        exists: card.has_ficha,
        max_started_minutes: card.has_ficha ? 90 : null,
        capacity_per_day: card.has_ficha ? "120" : "",
        requires_batch_tracking: card.has_ficha,
        shelf_life_days: card.has_ficha ? 3 : null,
        shelf_life_reviewed: card.has_ficha,
        shelf_life_reviewed_by: card.has_ficha ? "Gerente de produção" : "",
        shelf_life_reviewed_at_display: card.has_ficha ? "04/07/2026 09:30" : "",
        production_lifecycle: "standard",
        lifecycle_options: [
          { value: "standard", label: "Padrão" },
          { value: "ready", label: "Pronto para venda" },
        ],
        production_mode: card.production_mode || "batch",
        production_mode_options: PRODUCTION_MODE_OPTIONS,
        revision: card.has_ficha ? "2026-07-04T12:00:00+00:00" : "",
      },
      is_favorite: card.is_favorite,
      versions: card.current_version_number
        ? [...(draft ? [draft] : []), recipeVersion(2, "published", "Publicada"), recipeVersion(1, "superseded", "Substituída")]
        : [recipeVersion(1, "draft", "Rascunho")],
      usage: {
        date_from: "2026-06-06",
        date_to: "2026-07-06",
        bake_loss_basis: "",
        caveats: [],
        versions: card.current_version_number ? [recipeVersionUsage(2, 12, "96%"), recipeVersionUsage(1, 30, "93%")] : [],
        unversioned: null,
      },
      external_references: [],
      rating_criteria: [{ id: 1, name: "Crosta", description: "Cor e crocância" }],
      ratings: [],
    },
    access: RECIPE_ACCESS,
  };
}

function weighingIngredient(sku, name, grams, annotation = "", isSubrecipe = false) {
  const display = `${grams} g`;
  return {
    sku,
    name,
    quantity_display: display,
    target_display: display,
    annotation,
    is_subrecipe: isSubrecipe,
    theoretical_g: String(grams),
    target_g: String(grams),
    rounding_delta_g: "0",
    accepted_min_g: String(grams),
    accepted_max_g: String(grams),
  };
}

function weighingTicket(ref, name, sku, blindCode, ingredients) {
  const total = ingredients.reduce((sum, ing) => sum + Number(ing.target_g), 0);
  return {
    ticket_ref: `prep-${ref}`,
    recipe_ref: ref,
    output_sku: sku,
    name,
    output_quantity_display: `${total} g`,
    dough_weight_display: "",
    total_weight_display: `${total} g`,
    theoretical_total_g: String(total),
    target_total_g: String(total),
    rounding_delta_total_g: "0",
    sources_display: "40 un. BAGUETE",
    ingredients,
    table: { contract_version: 1, headers: ["Insumo", "Quantidade"], rows: [] },
    blind_code: blindCode,
    made_display: "06/07",
    expiry_display: "07/07",
    validity_configured: true,
    validity_source: "recipe",
  };
}

// Duas massas do dia, cada uma com a sua ficha. A massa velha, quando a ficha usa,
// é um ingrediente com lote (ADR-027) e vem na lista como os outros.
const WEIGHING_POPULATED = {
  weighing: {
    selected_date: "2026-07-06",
    selected_date_display: "segunda, 06/07",
    selected_position_ref: "",
    selected_base_recipe: "",
    codes_ready: true,
    tickets: [
      weighingTicket(
        "massa-tradicao",
        "Massa Tradição",
        "MASSA-TRADICAO",
        "D8",
        [
          weighingIngredient("FARINHA-T55", "Farinha T55", 4000),
          weighingIngredient("AGUA-FILTRADA", "Água filtrada", 2800),
          weighingIngredient("SAL-REFINADO", "Sal refinado", 80),
          weighingIngredient("LEVAIN", "Levain", 800, "", true),
        ],
      ),
      weighingTicket("massa-brioche", "Massa Brioche", "MASSA-BRIOCHE", "S5", [
        weighingIngredient("FARINHA-T55", "Farinha T55", 2000),
        weighingIngredient("OVO", "Ovo", 700, "≈ 14 ovos"),
        weighingIngredient("MANTEIGA", "Manteiga", 1000),
      ]),
    ],
    actions: [],
    access: {},
    generated_at: "2026-07-06T09:00:00Z",
    source_revision: "weighing:populated",
    fresh_until: "2099-07-06T09:05:00Z",
    contract_version: 1,
    scale_precision_g: "2",
    scale_precision_display: "2 g",
    scale_rounding_note: "Alvos arredondados para cima · balança 2 g",
  },
};

// Fichas de execução (/recipes/sheets): o modo de produção (ADR-040), com o
// selo e o recorte "Na hora". O PATCH devolve a ficha gravada sem mudar a lista:
// cada projeto do e2e parte do mesmo estado.
function sheetItem(sku, name, quantity, unit) {
  return { input_sku: sku, name, quantity, unit, usable_factor: "1", gross_quantity: quantity, correction_factor: "1", sort_order: 0, is_optional: false, note: "" };
}

function sheetDetail(ref, name, sku, { mode, unit = "un", items }) {
  return {
    ref,
    revision: `${ref}-1`,
    name,
    output_sku: sku,
    output_name: name,
    batch_size: "1",
    output_unit: unit,
    is_active: true,
    steps: [],
    items: items.map((item, index) => ({ ...item, sort_order: index })),
    mass_balance: { status: "incomparable", output_unit: unit, batch_display: "1 " + unit, total_display: "", message: "", tone: "muted" },
    execution: {
      exists: true,
      ref,
      revision: `${ref}-1`,
      max_started_minutes: null,
      capacity_per_day: "",
      requires_batch_tracking: false,
      shelf_life_days: null,
      shelf_life_reviewed: false,
      shelf_life_reviewed_by: "",
      production_lifecycle: "",
      lifecycle_options: [],
      production_mode: mode,
      production_mode_options: PRODUCTION_MODE_OPTIONS,
    },
    has_entry: false,
    entry_ref: "",
  };
}

const SHEETS = [
  sheetDetail("espresso", "Espresso", "SP", { mode: "made_to_order", items: [sheetItem("CAFE-GRAO", "Café em grão", "0.007", "kg")] }),
  sheetDetail("cappuccino", "Cappuccino", "CAP", {
    mode: "made_to_order",
    items: [sheetItem("CAFE-GRAO", "Café em grão", "0.007", "kg"), sheetItem("LEITE-INTEGRAL", "Leite integral", "0.15", "kg")],
  }),
  sheetDetail("croque-monsieur", "Croque Monsieur", "CQMO", {
    mode: "made_to_order",
    items: [sheetItem("MOLHO-BECHAMEL", "Molho bechamel", "0.07", "kg"), sheetItem("QUEIJO-GOUDA", "Queijo gouda", "0.05", "kg")],
  }),
  sheetDetail("pao-frances", "Pão francês", "PAO-FRANCES", { mode: "batch", unit: "kg", items: [sheetItem("FARINHA-T55", "Farinha T55", "1", "kg")] }),
  sheetDetail("molho-bechamel", "Molho bechamel", "MOLHO-BECHAMEL", { mode: "batch", unit: "kg", items: [sheetItem("LEITE-INTEGRAL", "Leite integral", "0.9", "kg")] }),
];

const RECIPE_INGREDIENTS = [
  { sku: "FARINHA-T65", name: "Farinha T65", unit: "kg", role: "flour", has_recipe: false, recipe_version_ref: "", default_quantity: null, default_composition: "additional" },
  { sku: "AGUA", name: "Água", unit: "kg", role: "liquid", has_recipe: false, recipe_version_ref: "", default_quantity: null, default_composition: "additional" },
  { sku: "SAL", name: "Sal", unit: "kg", role: "salt", has_recipe: false, recipe_version_ref: "", default_quantity: null, default_composition: "additional" },
  { sku: "LEVAIN", name: "Levain", unit: "g", role: "other", has_recipe: true, recipe_version_ref: "levain@4", default_quantity: { kind: "ratio", minimum: 20, target: 20, maximum: 20, basis: { kind: "flour" } }, default_composition: "included" },
  { sku: "CREME-CONFEITEIRO", name: "Creme confeiteiro", unit: "g", role: "dairy", has_recipe: true, recipe_version_ref: "creme-confeiteiro@7", default_quantity: { kind: "fixed", minimum: 300, target: 300, maximum: 300, unit: "g" }, default_composition: "additional" },
];

const RECIPE_REFERENCE = {
  reference: {
    kind: "bread",
    kind_label: "Pão",
    ranges: [
      { code: "prep_flour_pct:levain", label: "Farinha na prep: Levain", low_display: "15%", high_display: "30%", max_display: "40%", note: "Farinha pré-fermentada no levain." },
      { code: "prep_flour_pct:poolish", label: "Farinha na prep: Poolish", low_display: "20%", high_display: "40%", max_display: "50%", note: "" },
      { code: "prep_flour_pct:biga", label: "Farinha na prep: Biga", low_display: "30%", high_display: "50%", max_display: "60%", note: "" },
      { code: "prep_flour_pct:soaker", label: "Farinha na prep: Grãos hidratados", low_display: "10%", high_display: "20%", max_display: "30%", note: "" },
      { code: "prep_flour_pct:autolyse", label: "Farinha na prep: Autólise", low_display: "0%", high_display: "100%", max_display: "100%", note: "" },
      { code: "prep_flour_pct:old_dough", label: "Farinha na prep: Massa velha", low_display: "15%", high_display: "25%", max_display: "30%", note: "" },
    ],
  },
};

function recipeIngredients(url) {
  const term = new URL(url, "http://mock").searchParams.get("q")?.trim().toLocaleLowerCase("pt-BR") ?? "";
  const options = RECIPE_INGREDIENTS.filter((item) => !term || item.name.toLocaleLowerCase("pt-BR").includes(term) || item.sku.toLocaleLowerCase("pt-BR").includes(term));
  return { options };
}

function sheetCard(sheet) {
  return {
    ref: sheet.ref,
    name: sheet.name,
    output_sku: sheet.output_sku,
    output_name: sheet.output_name,
    batch_size: sheet.batch_size,
    item_count: sheet.items.length,
    is_active: sheet.is_active,
    production_mode: sheet.execution.production_mode,
    production_mode_label: sheet.execution.production_mode === "made_to_order" ? "Na hora" : "Em lote",
    has_entry: sheet.has_entry,
    updated_at_display: "20/10/2026",
  };
}

function sheetList(url) {
  const query = new URL(url, "http://mock").searchParams;
  let rows = SHEETS;
  const mode = query.get("mode");
  if (mode) rows = rows.filter((sheet) => sheet.execution.production_mode === mode);
  if (query.get("active") === "0") rows = rows.filter((sheet) => !sheet.is_active);
  const cards = rows.map(sheetCard);
  return {
    sheets: { cards, count: cards.length, page: 1, page_size: 48, total: cards.length, has_next: false, sort: "updated" },
    access: RECIPE_ACCESS,
  };
}

/** GET/PATCH de /recipes/sheets/; `null` quando a URL não é de ficha. */
function sheetResponse(req, url, body) {
  if (/\/recipes\/sheets\/?(\?|$)/.test(url) && req.method === "GET") return [200, sheetList(url)];
  const match = url.match(/\/recipes\/sheets\/([\w-]+)\/?(\?|$)/);
  if (!match) return null;
  const sheet = SHEETS.find((row) => row.ref === match[1]);
  if (!sheet) return [404, { detail: `Ficha '${match[1]}' não existe no cadastro.` }];
  if (req.method === "GET") return [200, { sheet, access: RECIPE_ACCESS }];
  if (req.method === "PATCH") {
    const data = body ? JSON.parse(body) : {};
    const mode = data.productionMode ?? sheet.execution.production_mode;
    return [200, { sheet: { ...sheet, revision: `${sheet.ref}-2`, execution: { ...sheet.execution, production_mode: mode } } }];
  }
  return null;
}

function recipeVersionUsage(number, batches, yieldDisplay) {
  return {
    version_ref: `v@${number}`,
    version_number: number,
    is_versioned: true,
    label: `Versão ${number}`,
    batches,
    batches_display: `${batches} lotes`,
    planned_display: "",
    finished_display: "",
    loss_display: "",
    yield_pct: "",
    yield_display: yieldDisplay,
    started_assumed_batches: 0,
    avg_loss: "",
    avg_loss_display: "",
    loss_pct_display: "",
    summary_display: `${batches} lotes; aproveitamento médio ${yieldDisplay}`,
    quality: [],
  };
}

/** Duas versões lado a lado: a 2 é a publicada e em uso, a 1 foi substituída. */
function recipeCompare(url) {
  const query = new URL(url, "http://mock").searchParams;
  const side = (value) => {
    const [ref, raw] = String(value || "").split("@");
    const number = Number(raw || 0);
    const published = number === 2;
    const name = RECIPE_CARDS.find((entry) => entry.ref === ref)?.name ?? ref;
    return {
      title: `${name} (versão ${number})`,
      status: published ? "published" : "superseded",
      status_label: published ? "Publicada" : "Substituída",
      is_current: published,
      when: published ? "publicada 04/07/2026" : "publicada 01/06/2026",
    };
  };
  const a = side(query.get("a"));
  const b = side(query.get("b"));
  return {
    compare: {
      a_title: a.title, a_status: a.status, a_status_label: a.status_label, a_is_current: a.is_current, a_when_display: a.when,
      b_title: b.title, b_status: b.status, b_status_label: b.status_label, b_is_current: b.is_current, b_when_display: b.when,
      rows: [
        { name: "Farinha T65", sku: "FARINHA-T65", role_label: "Farinha", a_display: "1.000 g", b_display: "1.000 g", delta_display: "0 g", delta_pct_display: "0%", tone: "muted" },
        { name: "Água", sku: "AGUA", role_label: "Líquido", a_display: "640 g", b_display: "660 g", delta_display: "+20 g", delta_pct_display: "+3%", tone: "ok" },
      ],
      metrics: [{ label: "Hidratação", a_display: "64%", b_display: "66%", delta_display: "+2%", tone: "ok" }],
    },
  };
}

/** A resposta do cenário povoado para esta URL, ou `null` para seguir o mock de base. */
// O Letreiro de uma manhã cheia (WP-F04): peça em UN, massa medida em grama (a TV
// lê em quilo), um atrasado, um fechado, nomes do curto ao mais longo do catálogo.
function forecastRow(ref, recipe_name, qty, unit, eta_display, status, status_label) {
  return {
    ref,
    output_sku: ref,
    recipe_name,
    qty,
    unit,
    eta_display,
    eta_is_actual: status === "arrived",
    status,
    status_label,
    history_days: 30,
  };
}
const FORECAST_POPULATED = {
  forecast: {
    ...FORECAST.forecast,
    generated_at_display: "6h42",
    rows: [
      forecastRow("WO-0101", "Pão francês", "240", "un", "5h30", "arrived", "Finalizado"),
      forecastRow("WO-0102", "Massa de croissant", "18500", "g", "6h", "delayed", "Atrasado"),
      forecastRow("WO-0103", "Croissant Manteiga", "120", "un", "7h", "in_progress", "Previsto"),
      forecastRow("WO-0104", "Baguete", "60", "un", "7h30", "in_progress", "Previsto"),
      forecastRow("WO-0105", "Pão de Forma Artesanal", "24", "un", "8h", "scheduled", "Planejado"),
      forecastRow("WO-0106", "Levain", "3250", "g", "8h30", "scheduled", "Planejado"),
      forecastRow("WO-0107", "Pão de fermentação natural com castanhas", "12", "un", "9h", "scheduled", "Planejado"),
      forecastRow("WO-0108", "Ciabatta", "40", "un", "10h30", "scheduled", "Planejado"),
      forecastRow("WO-0109", "Mini Focaccia Cebola, Bacon e Tomilho", "16", "un", "11h", "scheduled", "Planejado"),
    ],
  },
};

// As etiquetas de timer da bancada (#2391): o bastante para passar da dobra em 375.
const TIMER_TAGS_POPULATED = {
  tags: [
    ["croissant", "Croissant", 18],
    ["baguete", "Baguete", 25],
    ["brioche", "Brioche", 30],
    ["pain-choc", "Pain au chocolat", 16],
    ["focaccia", "Focaccia", 22],
    ["ciabatta", "Ciabatta", 28],
    ["madeleine", "Madeleine", 12],
    ["levain", "Levain", 45],
    ["cookie", "Cookie", 11],
    ["folhado", "Folhado do dia", 20],
  ].map(([ref, label, minutes]) => ({ ref, label, minutes, origin: "admin" })),
};

function populatedResponse(url, { kg = false } = {}) {
  if (/\/production\/timer-tags\/?(\?|$)/.test(url)) return TIMER_TAGS_POPULATED;
  if (/\/production\/qc\/?(\?|$)/.test(url)) return QC_POPULATED;
  if (/\/production\/weighing\/?(\?|$)/.test(url)) return WEIGHING_POPULATED;
  if (/\/recipes\/review\/?(\?|$)/.test(url)) return RECIPE_REVIEW;
  if (/\/recipes\/limits\/?(\?|$)/.test(url)) return DAILY_LIMITS;
  if (/\/recipes\/compare\/?(\?|$)/.test(url)) return recipeCompare(url);
  if (/\/recipes\/ingredients\/?(\?|$)/.test(url)) return recipeIngredients(url);
  if (/\/recipes\/reference\/?(\?|$)/.test(url)) return RECIPE_REFERENCE;
  const detail = url.match(/\/recipes\/([\w-]+)\/?(\?|$)/);
  const card = detail && RECIPE_CARDS.find((entry) => entry.ref === detail[1]);
  if (card) return recipeDetail(card);
  if (/\/recipes\/access\/?(\?|$)/.test(url)) return { access: RECIPE_ACCESS };
  if (/\/recipes\/?(\?|$)/.test(url)) return RECIPE_BOOK;
  if (/\/production\/?(\?|$)/.test(url)) return kg ? BOARD_POPULATED_KG : BOARD_POPULATED;
  if (/\/production\/forecast\/?(\?|$)/.test(url)) return FORECAST_POPULATED;
  return null;
}

const PREP_MARKS = new Map();

function prepMarks(req, res, url) {
  const date = new URL(url, "http://mock").searchParams.get("date") || "2026-07-06";
  const listFor = (day) => [...PREP_MARKS.values()].filter((mark) => mark.date === day).map(({ date: _d, ...mark }) => mark);
  if (req.method !== "POST") return json(res, 200, { date, marks: listFor(date) });
  let raw = "";
  req.on("data", (chunk) => (raw += chunk));
  req.on("end", () => {
    const body = JSON.parse(raw || "{}");
    const key = `${body.date}:${body.item_ref}`;
    if (body.checked) {
      PREP_MARKS.set(key, {
        date: body.date,
        item_ref: body.item_ref,
        quantity: body.quantity,
        marked_by: "Ana",
        marked_at: new Date().toISOString(),
      });
    } else {
      PREP_MARKS.delete(key);
    }
    const mark = PREP_MARKS.get(key);
    const { date: _d, ...visible } = mark || {};
    json(res, 200, { date: body.date, mark: mark ? visible : null, marks: listFor(body.date) });
  });
}

function json(res, status, body) {
  res.statusCode = status;
  res.end(JSON.stringify(body));
}

const server = createServer((req, res) => {
  res.setHeader("content-type", "application/json");
  res.setHeader("set-cookie", "csrftoken=e2e-mock; Path=/");
  // O BFF deve preservar Vary e substituir qualquer cache público por private/no-store.
  res.setHeader("vary", "Accept-Language");
  res.setHeader("cache-control", "public, max-age=3600");
  const url = req.url || "";
  const cookie = req.headers.cookie || "";
  const previewScenario = process.env.MOCK_SCENARIO === "populated";
  const authed = previewScenario || cookie.includes("e2e_session=authed");
  const locked = cookie.includes("e2e_session=locked");
  const longCopy = (req.headers.cookie || "").includes("e2e_scenario=long-copy");
  const populatedReports = cookie.includes("e2e_scenario=reports-populated");
  const populated = previewScenario || cookie.includes("e2e_scenario=populated");

  if (/\/storefront\//.test(url)) return json(res, 404, { detail: "Storefront fora do Produção." });

  // Sessão do dispositivo: 403 = device não autenticado → o gate de login aparece.
  //
  // ⚠️ São DUAS antessalas, e a diferença é trava de servidor, não arrumação de
  // rota. Desde a #827 a Produção pergunta em `/production/session/`: a conta de
  // uma estação AUTÔNOMA (painel de parede, sem ninguém para digitar PIN) só é
  // resolvida sob o prefixo da Produção, porque o cookie de estação vale no
  // domínio inteiro e esse corte é o que impede a conta do painel de virar
  // operador no PDV da aba ao lado. A compartilhada segue valendo para os apps
  // atendidos.
  //
  // O dublê precisa responder às DUAS. Conhecendo só a compartilhada, a pergunta
  // da Produção atravessava este bloco e caía no 403 genérico de estação travada
  // logo abaixo: a tela lia "erro", não "travado", e a tela de PIN nunca subia.
  if (/\/(operator|production)\/session\/?(\?|$)/.test(url)) {
    if (authed) return json(res, 200, SESSION_AUTHED);
    if (locked) return json(res, 200, SESSION_LOCKED);
    return json(res, 403, { detail: "Autenticação necessária." });
  }

  // Demais endpoints de operador exigem a sessão autenticada.
  if (!authed && !locked) return json(res, 403, { detail: "Autenticação necessária." });

  // A lista mínima para o diálogo de identificação continua disponível. Todo
  // dado operacional — leitura OU mutação — é negado enquanto a estação está
  // travada, como no permission boundary real.
  if (/\/operator\/eligible\/?(\?|$)/.test(url)) return json(res, 200, { operators: [] });
  if (locked) {
    return json(res, 403, {
      detail: "Estação travada.",
      error: { code: "station_locked" },
    });
  }
  if (populated && /\/recipes\/sheets\//.test(url)) {
    let body = "";
    req.on("data", (chunk) => (body += chunk));
    req.on("end", () => {
      const answer = sheetResponse(req, url, body);
      if (answer) return json(res, answer[0], answer[1]);
      return json(res, 405, { detail: "Método não suportado no mock." });
    });
    return;
  }
  const createRecipeVersion = populated && req.method === "POST" && url.match(/\/recipes\/([\w-]+)\/versions\/?(\?|$)/);
  if (createRecipeVersion) {
    const card = RECIPE_CARDS.find((entry) => entry.ref === createRecipeVersion[1]);
    if (!card) return json(res, 404, { detail: "Receita não encontrada." });
    RECIPE_DRAFTS.add(card.ref);
    return json(res, 200, { outcome: "applied", version: recipeVersion(3, "draft", "Rascunho") });
  }
  // A conexão do Letreiro cai (WP-F04): o quadro lido fica, o aviso diz de quando.
  if (cookie.includes("e2e_forecast=down") && /\/production\/forecast\/?(\?|$)/.test(url)) {
    return json(res, 503, { detail: "Sem conexão com o servidor." });
  }
  const populatedBody = populated
    ? populatedResponse(url, { kg: cookie.includes("e2e_scenario=populated-kg") })
    : null;
  if (populatedBody) return json(res, 200, populatedBody);
  if (/\/production\/forecast\/?(\?|$)/.test(url)) return json(res, 200, FORECAST);
  if (/\/production\/kds\/?(\?|$)/.test(url)) return json(res, 200, KDS);
  if (/\/production\/qc\/?(\?|$)/.test(url)) return json(res, 200, QC);
  // O "Separado" da bancada (WP-F09b): vive no dublê, como viveria no servidor.
  if (/\/production\/mise-en-place\/marks\/?(\?|$)/.test(url)) return prepMarks(req, res, url);
  if (/\/production\/mise-en-place\/?(\?|$)/.test(url)) return json(res, 200, MISE);
  if (
    /\/production\/reports\/?\?/.test(url) &&
    url.includes("format=csv") &&
    populatedReports
  ) {
    res.setHeader("content-type", "text/csv; charset=utf-8");
    return setTimeout(() => res.end("OP;Ficha técnica\nWO-0042;Pão francês\n"), 1_000);
  }
  if (/\/production\/reports\/?(\?|$)/.test(url) && (populatedReports || previewScenario)) {
    return json(res, 200, REPORTS);
  }
  if (/\/production\/?(\?|$)/.test(url)) return json(res, 200, longCopy ? LONG_COPY_BOARD : BOARD);
  if (/\/alerts\/?(\?|$)/.test(url)) return json(res, 200, ALERTS);
  return json(res, 200, {});
});

server.listen(port, "127.0.0.1", () => {
  // eslint-disable-next-line no-console
  console.log(`[producao-mock] listening on http://127.0.0.1:${port}`);
});
