import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { computed, defineComponent, h, reactive, ref, shallowRef, watch, type PropType } from "vue";
import { flushPromises, mount } from "@vue/test-utils";

import LotCancelDialog from "../../app/components/LotCancelDialog.vue";
import LotStartPanel from "../../app/components/LotStartPanel.vue";
import PlanAdjustDialog from "../../app/components/PlanAdjustDialog.vue";
import PlanReasonCard from "../../app/components/PlanReasonCard.vue";
import ProductionStageGrid from "../../app/components/ProductionStageGrid.vue";
import ShortageDialog from "../../app/components/ShortageDialog.vue";
import type {
  ProductionMatrixRowProjection,
  ProductionSuggestionProjection,
  WorkOrderCardProjection,
} from "../../app/types/production";
import { nuxtUiStubs } from "../support/nuxtUiStubs";

// ProductionStageGrid é dirigido por composables (useProductionBoard/useProductionKds).
// Sem runtime Nuxt: reatividade Vue real como globais + os composables stubados com refs
// que controlamos. Os helpers de presentation (~/presentation) rodam de VERDADE
// (resolvidos pelo alias). O finish saiu do grid: fechar o lote é a Finalização
// (quiosque de QC), que mira UMA WorkOrder por cartão: o bug do aproveitamento de
// 200% (pré-preencher o agregado contra a WO[0]) morreu por construção. Na Produção a
// ação é uma só — Confirmar, o mesmo verbo do Planejamento (16/09/2026); a
// diferença para o planejado é
// rendimento e não pede motivo; o modal de etapas ("Avançar para Fermentação")
// não existe mais.

// ── Fixtures ────────────────────────────────────────────────────────────────
function wo(
  over: Partial<WorkOrderCardProjection> = {},
): WorkOrderCardProjection {
  return {
    pk: 1,
    ref: "WO-001",
    recipe_pk: 5,
    recipe_ref: "REC-5",
    recipe_name: "Pão",
    base_usages: [],
    output_sku: "PAO-001",
    rev: 2,
    status: "started",
    status_label: "Em processo",
    tone: "info",
    planned_qty: "30",
    started_qty: "30",
    finished_qty: "0",
    yield_rate: "",
    loss: "",
    operator_ref: "",
    position_ref: "",
    target_date_display: "",
    started_at_display: "",
    created_at_display: "",
    progress_pct: 0,
    ...over,
  } as WorkOrderCardProjection;
}

function row(
  over: Partial<ProductionMatrixRowProjection> = {},
): ProductionMatrixRowProjection {
  return {
    recipe_pk: 5,
    output_sku: "PAO-001",
    recipe_name: "Pão",
    base_usages: [],
    suggestion: null,
    planned_orders: [],
    started_orders: [],
    finished_orders: [],
    planned_qty: "0",
    started_qty: "0",
    finished_qty: "0",
    loss_qty: "0",
    ...over,
  };
}

const FULL_ACCESS = {
  can_manage_all: true,
  can_view_suggested: true,
  can_edit_suggested: true,
  can_view_planned: true,
  can_edit_planned: true,
  can_view_started: true,
  can_edit_started: true,
  can_view_finished: true,
  can_edit_finished: true,
};

// ── Composable stubs (refs controláveis por teste) ──────────────────────────
const boardRows = ref<ProductionMatrixRowProjection[]>([]);
const voidSpy = vi.fn().mockResolvedValue({ ok: true });
const kdsVoidSpy = vi.fn().mockResolvedValue({ ok: true });
const startSpy = vi.fn().mockResolvedValue({ ok: true });
const planSpy = vi.fn().mockResolvedValue({ ok: true });
const boardRefresh = vi.fn();
const boardInitialDateSpy = vi.fn();
const routerReplace = vi.fn();
const productionRail = ref<{ qualityPending: number; viewedDate?: string }>({ qualityPending: 0 });
const recipeBookCanView = ref(true);
const kdsCards = ref<Record<string, unknown>[]>([]);
const kdsActions = new Map<string, Record<string, unknown>>();

function installGlobals() {
  productionRail.value = { qualityPending: 0 };
  vi.stubGlobal("useProductionRail", () => productionRail);
  vi.stubGlobal("computed", computed);
  vi.stubGlobal("ref", ref);
  vi.stubGlobal("reactive", reactive);
  vi.stubGlobal("watch", watch);
  vi.stubGlobal("useSonner", { success: vi.fn(), error: vi.fn() });
  // Mesa, mouse: sem o painel encaixado do tablet de toque.
  vi.stubGlobal("useTouchPointer", () => ref(false));
  vi.stubGlobal("useScreen", () => ({
    belowLg: ref(false),
    belowXl: ref(false),
    belowSm: ref(false),
    ready: ref(true),
  }));
  vi.stubGlobal("useOperatorAppLink", () => ({
    attrsFor: () => ({ target: "_self" }),
  }));
  vi.stubGlobal("useRoute", () => ({ query: {} }));
  vi.stubGlobal("useRouter", () => ({ replace: routerReplace }));
  // O ShortageDialog nomeia quem continua operando na assinatura da falta (WP-F11).
  vi.stubGlobal("useNuxtData", () => ({ data: ref(null) }));
  vi.stubGlobal("httpErrorMessage", (_err: unknown, fallback: string) => fallback);
  vi.stubGlobal("useRecipeBookAccess", () => ({ canView: recipeBookCanView }));
  vi.stubGlobal("useProductionBoard", (initialDate: string) => {
    boardInitialDateSpy(initialDate);
    return {
      board: ref({
        access: FULL_ACCESS,
        base_recipes: [],
        selected_date: "2026-07-06",
        selected_position_ref: "",
        default_position_pk: 7,
        positions: [{ pk: 7, ref: "forno", name: "Forno", is_default: true }],
      }),
      rows: boardRows,
      counts: ref(null),
      selectedDate: ref("2026-07-06"),
      pending: ref(false),
      error: ref(null),
      refresh: boardRefresh,
      isBusy: () => false,
      plan: planSpy,
      start: startSpy,
      // O cancelar do lote é da matriz do dia (#2957): planejado e aberto.
      voidOrder: voidSpy,
    };
  });
  vi.stubGlobal("useProductionKds", () => ({
    cards: kdsCards,
    totalCount: ref(0),
    lateCount: ref(0),
    pending: ref(false),
    error: ref(null),
    refresh: vi.fn(),
    actionFor: (actionRef: string) => kdsActions.get(actionRef),
    isBusy: () => false,
    voidOrder: kdsVoidSpy,
    registerOldDough: vi.fn(),
    authorizeFormulaDeviation: vi.fn(),
  }));
  vi.stubGlobal("useOvenTimers", () => ({
    arm: vi.fn(),
    clear: vi.fn(),
    get: () => null,
    isRinging: () => false,
    remainingLabel: () => "",
  }));
}

type MenuItem = { label?: string; type?: string; disabled?: boolean; onSelect?: () => void };

/** O ⋯ do kit: o botão (com os atributos da tela) e os itens como botões de menu. */
const OperatorMoreMenuStub = defineComponent({
  name: "OperatorMoreMenu",
  inheritAttrs: false,
  props: {
    items: { type: Array as PropType<MenuItem[] | MenuItem[][]>, default: () => [] },
    label: { type: String, default: "Mais ações" },
  },
  setup(props, { attrs }) {
    return () => {
      const flat = (props.items as unknown[]).flat() as MenuItem[];
      return h("div", { "data-more-menu": "" }, [
        h("button", { ...attrs, type: "button", "aria-label": props.label }),
        h(
          "div",
          { role: "menu" },
          flat
            .filter((item) => item.type !== "label" && item.type !== "separator")
            .map((item) =>
              h(
                "button",
                {
                  type: "button",
                  role: "menuitem",
                  disabled: Boolean(item.disabled),
                  onClick: () => item.onSelect?.(),
                },
                String(item.label ?? ""),
              ),
            ),
        ),
      ]);
    };
  },
});

const stubs = {
  ...nuxtUiStubs,
  // O cabeçalho é dele mesmo (testado à parte); aqui ele só repassa os recortes
  // e os controles que a grade põe nele.
  ProductionHeader: {
    template: '<div><slot name="actions" /><slot name="filter-panel" :compact="false" /><slot name="filters" /></div>',
  },
  // O filtro único do kit (o da mesa, aqui): as dimensões que ele leva.
  OperatorFilterPanel: {
    props: ["modelValue", "dimensions", "trigger", "chips"],
    template: '<div data-filter-panel-stub :data-dimensions="dimensions.map((d) => d.id).join(\',\')" />',
  },
  OperatorPeriodPicker: true,
  OperatorMoreMenu: OperatorMoreMenuStub,
  OperatorScreenState: {
    props: ["state", "title", "what", "description"],
    template:
      '<div :data-screen-state="state">{{ title }}<p v-if="description" data-screen-description>{{ description }}</p><slot name="actions" /></div>',
  },
  NuxtSelect: {
    props: ["modelValue", "items"],
    emits: ["update:modelValue"],
    template:
      '<div data-select :data-value="modelValue"><span v-for="item in items" :key="item.value">{{ item.label }}</span></div>',
  },
  // Os filtros rápidos do kit (um recorte de cada vez): abas com a contagem.
  OperatorQuickFilters: {
    props: ["modelValue", "items", "label"],
    emits: ["update:modelValue"],
    template:
      '<div role="tablist" :aria-label="label"><button v-for="item in items" :key="item.key" role="tab" :aria-selected="String(item.key === modelValue)" @click="$emit(\'update:modelValue\', item.key)">{{ item.label }} {{ item.count }}</button></div>',
  },
  ShortageDialog: true,
  Icon: true,
  OperatorKbd: { template: "<kbd><slot /></kbd>" },
};

function mountGrid(stage: "plan" | "open" = "open") {
  return mount(ProductionStageGrid, {
    props: { stage, title: "Produção" },
    global: { stubs, components: { PlanReasonCard } },
  });
}

function stubBoardAccess(access: Record<string, boolean>) {
  vi.stubGlobal("useProductionBoard", () => ({
    board: ref({
      access,
      base_recipes: [],
      selected_date: "2026-07-06",
      selected_position_ref: "",
      default_position_pk: 7,
      positions: [{ pk: 7, ref: "forno", name: "Forno", is_default: true }],
    }),
    rows: boardRows,
    counts: ref(null),
    selectedDate: ref("2026-07-06"),
    pending: ref(false),
    error: ref(null),
    refresh: boardRefresh,
    isBusy: () => false,
    plan: planSpy,
    start: startSpy,
  }));
}

const suggestion: ProductionSuggestionProjection = {
  recipe_pk: 5,
  recipe_ref: "REC-5",
  recipe_name: "Pão",
  base_usages: [],
  output_sku: "PAO-001",
  quantity: "8",
  committed: "0",
  avg_demand: "8",
  confidence: "Alta",
  sample_size: 7,
  high_demand_applied: false,
  projected: "7",
  margin: "1",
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
};

const byText = (w: ReturnType<typeof mountGrid>, sel: string, txt: string) =>
  w.findAll(sel).find((el) => el.text().includes(txt));

/** Uma ação do menu de um produto planejado (o `NuxtDropdownMenu` do item). */
// KISS (dono, 28/11): o que já foi feito é uma linha só. Os planejados abrem no Ver
// e o lote em produção sai da lista do que falta (o recorte "Em produção" o traz).
async function showPlanned(w: ReturnType<typeof mountGrid>) {
  await w.get("[data-planned-toggle]").trigger("click");
}
async function showStarted(w: ReturnType<typeof mountGrid>) {
  await w
    .findAll('[data-open-filters] [role="tab"]')
    .find((tab) => tab.text().startsWith("Em produção"))!
    .trigger("click");
}

const plannedAction = (w: ReturnType<typeof mountGrid>, label: string) =>
  w
    .findAll('[data-planned-item] [role="menuitem"]')
    .find((el) => el.text().trim() === label);

function pendingResult<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

beforeEach(() => {
  installGlobals();
  boardRows.value = [];
  voidSpy.mockClear().mockResolvedValue({ ok: true });
  kdsVoidSpy.mockClear().mockResolvedValue({ ok: true });
  startSpy.mockClear().mockResolvedValue({ ok: true });
  planSpy.mockClear().mockResolvedValue({ ok: true });
  boardRefresh.mockClear();
  boardInitialDateSpy.mockClear();
  recipeBookCanView.value = true;
  kdsCards.value = [];
  kdsActions.clear();
});
afterEach(() => vi.unstubAllGlobals());

// #3670 (resto do WP-F15): a grade declara ao selo o tempo real que tem, e o dado velho
// vira o aviso do cabeçalho com "Tentar de novo", nunca uma pílula solta.
describe("ProductionStageGrid — tempo real honesto e dado velho (#3670)", () => {
  const HeaderProbe = {
    name: "ProductionHeader",
    props: ["realtime", "pollMs", "stale", "offline", "alerts", "pending", "title", "query", "activeFilters", "searchLabel"],
    template: "<div data-header-probe><slot name='filters' /></div>",
  };
  const realtime = ref<"connecting" | "live" | "polling">("live");
  const readError = ref<unknown>(null);

  function mountLive() {
    vi.stubGlobal("useProductionBoard", () => ({
      board: ref({
        access: FULL_ACCESS,
        base_recipes: [],
        selected_date: "2026-07-06",
        selected_position_ref: "",
        default_position_pk: 7,
        positions: [{ pk: 7, ref: "forno", name: "Forno", is_default: true }],
        previous_open_count: 0,
      }),
      rows: boardRows,
      counts: ref(null),
      selectedDate: ref("2026-07-06"),
      pending: ref(false),
      error: readError,
      refresh: boardRefresh,
      realtime,
      isBusy: () => false,
      plan: planSpy,
      start: startSpy,
      voidOrder: voidSpy,
    }));
    return mount(ProductionStageGrid, {
      props: { stage: "open", title: "Produção" },
      global: { stubs: { ...stubs, ProductionHeader: HeaderProbe } },
    });
  }

  beforeEach(() => {
    realtime.value = "live";
    readError.value = null;
  });

  it("declara o tempo real ao selo: canal caído, a reserva de 60 s", async () => {
    boardRows.value = [row({ planned_qty: "10", planned_orders: [wo({ status: "planned" })] })];
    const w = mountLive();
    const header = w.findComponent({ name: "ProductionHeader" });
    expect(header.props("realtime")).toBe("live");
    expect(header.props("pollMs")).toBe(60_000);

    realtime.value = "polling";
    await flushPromises();
    expect(header.props("realtime")).toBe("polling");
  });

  it("dado velho: o aviso do cabeçalho com Tentar de novo, sem a pílula solta", async () => {
    boardRows.value = [row({ planned_qty: "10", planned_orders: [wo({ status: "planned" })] })];
    readError.value = new Error("Django parado");
    const w = mountLive();
    const header = w.findComponent({ name: "ProductionHeader" });

    expect(header.props("stale")).toBe(true);
    expect(header.props("offline")).toBe(false);
    const alerts = header.props("alerts") as Array<{ id: string; title: string; action?: { label: string; onSelect: () => void } }>;
    const stale = alerts.find((alert) => alert.id === "stale-read")!;
    expect(stale.title).toBe("Sem atualizar: a tela mostra o quadro da última leitura");
    expect(stale.action?.label).toBe("Tentar de novo");
    boardRefresh.mockClear();
    stale.action!.onSelect();
    expect(boardRefresh).toHaveBeenCalledTimes(1);
    expect(w.text()).not.toContain("mostrando o último quadro carregado");
    // O quadro segue na tela.
    expect(w.find('button[aria-label="Confirmar Pão"]').exists()).toBe(true);
  });

  it("sem dado nenhum e a leitura falhando: o selo diz Sem conexão", () => {
    boardRows.value = [];
    readError.value = new Error("Django parado");
    const w = mountLive();
    const header = w.findComponent({ name: "ProductionHeader" });
    expect(header.props("offline")).toBe(true);
    expect((header.props("alerts") as Array<{ id: string }>).some((alert) => alert.id === "stale-read")).toBe(false);
  });
});

describe("ProductionStageGrid — planning authority", () => {
  it("opens the exact production date carried by an alert deep link", () => {
    vi.stubGlobal("useRoute", () => ({
      query: { date: "2026-07-05", q: "WO-001" },
    }));

    mountGrid("open");

    expect(boardInitialDateSpy).toHaveBeenCalledWith("2026-07-05");
  });

  // V4 (prévia `plano-porque4.html`): a linha decide. O stepper e "Planejar N" moram
  // na linha; a mesma autoridade de antes vale lá (a persona que só segue a sugestão
  // planeja o número exato, com origem "suggested"; quem planeja à mão, "manual").
  it("a data escolhida vai para a URL, e a troca de dia trava a grade até a resposta", async () => {
    // Beta 05/11: recarregar o sábado voltava para hoje; e por 1 a 3 s a tela
    // mostrava o cabeçalho de amanhã sobre a lista de hoje, com os botões ativos.
    const selectedDate = ref("2026-07-06");
    const board = ref({
      access: FULL_ACCESS,
      base_recipes: [],
      selected_date: "2026-07-06",
      selected_position_ref: "",
      default_position_pk: 7,
      positions: [{ pk: 7, ref: "forno", name: "Forno", is_default: true }],
    });
    const pending = ref(false);
    vi.stubGlobal("useProductionBoard", () => ({
      board,
      rows: boardRows,
      counts: ref(null),
      selectedDate,
      pending,
      error: ref(null),
      refresh: boardRefresh,
      isBusy: () => false,
      plan: planSpy,
      start: startSpy,
    }));
    routerReplace.mockClear();
    const w = mountGrid("plan");
    expect(w.find("[data-switching-day]").exists()).toBe(false);

    selectedDate.value = "2026-07-07";
    pending.value = true;
    await flushPromises();
    expect(routerReplace).toHaveBeenCalledWith({ query: { date: "2026-07-07" } });
    expect(w.find("[data-switching-day]").attributes("aria-busy")).toBe("true");

    board.value = { ...board.value, selected_date: "2026-07-07" };
    pending.value = false;
    await flushPromises();
    expect(w.find("[data-switching-day]").exists()).toBe(false);
  });

  it("no chão a data espiada não vai para a URL: recarregar volta para hoje", async () => {
    // O tablet do chão fica dias aberto; uma atualização do app recarrega a
    // URL, e o dia que alguém espiou não pode virar o dia de trabalho.
    const selectedDate = ref("2026-07-06");
    vi.stubGlobal("useProductionBoard", () => ({
      board: ref({
        access: FULL_ACCESS,
        base_recipes: [],
        selected_date: "2026-07-06",
        selected_position_ref: "",
        default_position_pk: 7,
        positions: [{ pk: 7, ref: "forno", name: "Forno", is_default: true }],
      }),
      rows: boardRows,
      counts: ref(null),
      selectedDate,
      pending: ref(false),
      error: ref(null),
      refresh: boardRefresh,
      isBusy: () => false,
      plan: planSpy,
      start: startSpy,
    }));
    routerReplace.mockClear();
    mountGrid("open");

    selectedDate.value = "2026-07-05";
    await flushPromises();
    expect(routerReplace).not.toHaveBeenCalled();
    expect(productionRail.value.viewedDate).toBe("2026-07-05");
  });

  it("lets a suggestion-only persona submit only the exact suggestion", async () => {
    stubBoardAccess({
      ...FULL_ACCESS,
      can_manage_all: false,
      can_edit_planned: false,
      can_edit_suggested: true,
    });
    boardRows.value = [row({ suggestion })];
    const w = mountGrid("plan");

    const input = w.find('input[aria-label="Quantidade de Pão"]');
    expect(input.attributes("readonly")).toBeDefined();
    expect((input.element as HTMLInputElement).value).toBe("8");
    expect(
      w.find('button[aria-label="Aumentar Pão"]').attributes("disabled"),
    ).toBeDefined();
    await w.find("[data-plan-inline]").trigger("click");

    expect(planSpy).toHaveBeenCalledWith(
      "PAO-001",
      expect.objectContaining({
        quantity: "8",
        position_ref: "forno",
        source: "suggested",
      }),
    );
  });

  it("o número da sugestão vai como sugerido, para quem pode aplicá-la (WP-F17)", async () => {
    boardRows.value = [row({ suggestion })];
    const w = mountGrid("plan");

    await w.find("[data-plan-inline]").trigger("click");

    expect(planSpy).toHaveBeenCalledWith(
      "PAO-001",
      expect.objectContaining({ quantity: "8", source: "suggested" }),
    );
  });

  it("keeps an equal numeric value manual for a planned-only persona", async () => {
    stubBoardAccess({
      ...FULL_ACCESS,
      can_manage_all: false,
      can_edit_planned: true,
      can_edit_suggested: false,
    });
    boardRows.value = [row({ suggestion })];
    const w = mountGrid("plan");

    expect(w.find("[data-plan-inline]").text()).toBe("Planejar 8");
    await w.find("[data-plan-inline]").trigger("click");

    expect(planSpy).toHaveBeenCalledWith(
      "PAO-001",
      expect.objectContaining({
        quantity: "8",
        position_ref: "forno",
        source: "manual",
      }),
    );
    expect(w.text()).not.toContain("Planejar esta sugestão");
  });

  it("confirms planning on the first click and blocks repeats while pending", async () => {
    const request = pendingResult<{ ok: true }>();
    planSpy.mockImplementationOnce(() => request.promise);
    boardRows.value = [row({ suggestion })];
    const w = mountGrid("plan");

    const submit = w.find("[data-plan-inline]");
    await submit.trigger("click");

    expect(submit.text()).toBe("Planejando…");
    expect(submit.attributes("disabled")).toBeDefined();
    await submit.trigger("click");
    expect(planSpy).toHaveBeenCalledTimes(1);

    request.resolve({ ok: true });
    await request.promise;
  });

  it("confirms the planned quantity with Enter from its numeric field", async () => {
    boardRows.value = [row({ suggestion })];
    const w = mountGrid("plan");

    const input = w.find('input[aria-label="Quantidade de Pão"]');
    await input.setValue("12");
    expect(w.find("[data-plan-inline]").text()).toBe("Planejar 12");
    await input.trigger("keydown", { key: "Enter" });

    expect(planSpy).toHaveBeenCalledTimes(1);
    expect(planSpy).toHaveBeenCalledWith(
      "PAO-001",
      expect.objectContaining({ quantity: "12", source: "manual" }),
    );
  });

  it("lote por peso: a vírgula digitada vai ao servidor como ponto", async () => {
    boardRows.value = [row({ output_unit: "kg", suggestion })];
    const w = mountGrid("plan");

    const input = w.find('input[aria-label="Quantidade de Pão"]');
    await input.setValue("1,5");
    await input.trigger("keydown", { key: "Enter" });

    expect(planSpy).toHaveBeenCalledTimes(1);
    expect(planSpy).toHaveBeenCalledWith("PAO-001", expect.objectContaining({ quantity: "1.5" }));
  });

  it("mudou o número: a sugestão diz de onde veio, e voltar desfaz", async () => {
    boardRows.value = [row({ suggestion })];
    const w = mountGrid("plan");

    await w.find('button[aria-label="Aumentar Pão"]').trigger("click");
    await w.find('button[aria-label="Aumentar Pão"]').trigger("click");
    expect(w.find("[data-plan-changed]").text()).toContain("você mudou de 8");
    expect(w.find("[data-plan-inline]").text()).toBe("Planejar 10");

    await byText(w, "[data-plan-changed] button", "voltar")!.trigger("click");
    expect(w.find("[data-plan-changed]").exists()).toBe(false);
    expect(w.find("[data-plan-inline]").text()).toBe("Planejar 8");
  });

  it("zero não planeja: o botão fica tracejado com cadeado e o motivo (SPEC4 §3)", () => {
    boardRows.value = [row({ suggestion: { ...suggestion, quantity: "0" } })];
    const w = mountGrid("plan");

    expect(w.find("[data-plan-inline]").exists()).toBe(false);
    const blocked = w.find("[data-plan-inline-blocked]");
    expect(blocked.text()).toContain("Sem quantidade");
    expect(blocked.classes()).toContain("border-dashed");
  });

  it("linha sem sugestão diz isso em texto, nunca um traço solto (R08)", () => {
    boardRows.value = [row({ suggestion: null })];
    const w = mountGrid("plan");
    // Uma linha só não vira conjunto: fica em foco e diz por que não há número.
    expect(w.find("[data-plan-no-suggestion]").text()).toBe("sem sugestão para o dia");
    expect(w.find("[data-plan-inline-blocked]").text()).toContain("Sem quantidade");
  });

  it("o planejado vira estado, e corrigir abre o ajuste do lote pelo menu", async () => {
    boardRows.value = [
      row({
        suggestion,
        planned_qty: "20",
        planned_orders: [
          wo({
            pk: 9,
            ref: "WO-009",
            rev: 4,
            status: "planned",
            planned_qty: "20",
          }),
        ],
      }),
    ];
    const w = mountGrid("plan");

    expect(w.find("[data-plan-row]").exists()).toBe(false);
    expect(w.get("[data-planned-toggle]").text()).toContain("1 planejado");
    expect(w.find("[data-planned-line]").exists()).toBe(false);
    await showPlanned(w);
    expect(w.find("[data-planned-row]").text()).toContain("Pão 20");

    await plannedAction(w, "Corrigir quantidade")!.trigger("click");
    const input = w.find('input[aria-label="Quantidade planejada"]');
    expect((input.element as HTMLInputElement).value).toBe("20");
    // O lote se diz pelo planejado, nunca pelo código (WP-F13): "#WO-…" não diz nada a quem produz.
    expect(w.text()).toContain("Planejado: 20. Com 0, o lote sai do plano.");
    expect(w.text()).not.toContain("#WO-");
    await input.setValue("24");
    await input.trigger("keydown", { key: "Enter" });

    expect(planSpy).toHaveBeenCalledWith(
      "PAO-001",
      expect.objectContaining({
        quantity: "24",
        work_order_id: 9,
        expected_rev: 4,
        source: "manual",
      }),
    );
  });

  it("um zero a mais na linha não planeja direto: abre o diálogo e pede conferência", async () => {
    // Beta 05/11: "Planejar 99.999" passou sem ressalva nenhuma.
    boardRows.value = [row({ suggestion })];
    const w = mountGrid("plan");

    const input = w.find('input[aria-label="Quantidade de Pão"]');
    await input.setValue("99999");
    await input.trigger("keydown", { key: "Enter" });
    expect(planSpy).not.toHaveBeenCalled();
    expect(w.get("[data-plan-outsized]").text()).toContain(
      "99.999 é 12.500 vezes a sugestão (8)",
    );
    const dialogInput = w.find('input[aria-label="Quantidade planejada"]');
    await dialogInput.trigger("keydown", { key: "Enter" });
    expect(planSpy).not.toHaveBeenCalled();

    await byText(w, "[data-plan-outsized] button", "O número está certo")!.trigger("click");
    await dialogInput.trigger("keydown", { key: "Enter" });
    expect(planSpy).toHaveBeenCalledWith(
      "PAO-001",
      expect.objectContaining({ quantity: "99999", source: "manual" }),
    );
  });

  it("zero no ajuste diz Remover do plano, pede o motivo e o aviso diz que saiu", async () => {
    // Beta 05/11: "Zero remove." com um Confirmar genérico, e o toast dizia
    // "Planejado: Bâtard × 0". Desde o #3400 zerar é cancelar: sem motivo, o
    // servidor recusa, então a tela pede o motivo antes do botão (WP-F07).
    boardRows.value = [
      row({
        suggestion,
        planned_qty: "20",
        planned_orders: [
          wo({ pk: 9, ref: "WO-009", rev: 4, status: "planned", planned_qty: "20", can_void: true }),
        ],
      }),
    ];
    const w = mountGrid("plan");
    await showPlanned(w);
    await plannedAction(w, "Corrigir quantidade")!.trigger("click");
    expect(w.text()).not.toContain("Zero remove");
    const input = w.find('input[aria-label="Quantidade planejada"]');
    await input.setValue("0");
    const remove = byText(w, "button", "Remover do plano");
    expect(remove).toBeDefined();
    expect(remove!.attributes("disabled")).toBeDefined();
    expect(w.get("[data-lot-stakes-free]").text()).toContain("Nenhuma encomenda depende dele.");
    await byText(w, "[data-lot-void-preset]", "Planejado a mais")!.trigger("click");
    expect(byText(w, "button", "Remover do plano")!.attributes("disabled")).toBeUndefined();
    await byText(w, "button", "Remover do plano")!.trigger("click");
    await flushPromises();
    expect(planSpy).toHaveBeenCalledWith(
      "PAO-001",
      expect.objectContaining({ quantity: "0", work_order_id: 9, reason: "Planejado a mais" }),
    );
    expect((globalThis as unknown as { useSonner: { success: ReturnType<typeof vi.fn> } }).useSonner.success).toHaveBeenCalledWith(
      "Pão saiu do plano.",
    );
  });

  it("zero sem can_void: no lugar do botão, quem cancela; nada vai ao servidor", async () => {
    // P0-1 (23/11): a Produção zerava o lote de uma encomenda paga. O servidor agora
    // recusa (#3400); a tela não oferece o toque que seria recusado.
    boardRows.value = [
      row({
        suggestion,
        planned_qty: "20",
        planned_orders: [
          wo({ pk: 9, ref: "WO-009", rev: 4, status: "planned", planned_qty: "20", can_void: false }),
        ],
      }),
    ];
    const w = mountGrid("plan");
    await showPlanned(w);
    await plannedAction(w, "Corrigir quantidade")!.trigger("click");
    await w.find('input[aria-label="Quantidade planejada"]').setValue("0");

    expect(byText(w, "button", "Remover do plano")).toBeUndefined();
    expect(w.get("[data-remove-hint]").text()).toBe("Cancelar lote é com o gerente.");
    expect(w.find("[data-lot-void-reason]").exists()).toBe(false);
    expect(planSpy).not.toHaveBeenCalled();

    // Acima de zero, o ajuste continua dela.
    await w.find('input[aria-label="Quantidade planejada"]').setValue("12");
    expect(w.find("[data-remove-hint]").exists()).toBe(false);
    expect(byText(w, "button", "Confirmar")).toBeDefined();
  });

  it("com a produção já assumida, o menu soma um lote novo, nunca em silêncio", async () => {
    boardRows.value = [
      row({
        suggestion,
        started_qty: "30",
        started_orders: [wo({ pk: 7, started_qty: "30" })],
      }),
    ];
    const w = mountGrid("plan");
    await showPlanned(w);

    // O estado (em produção/finalizado) mora no menu do item, não na linha (v4 pino 8).
    expect(w.find("[data-planned-row]").text()).not.toContain("produção");
    expect(plannedAction(w, "Corrigir quantidade")).toBeUndefined();
    await plannedAction(w, "Planejar novo lote")!.trigger("click");
    expect(w.text()).toContain("Soma ao dia");
    const input = w.find('input[aria-label="Quantidade planejada"]');
    expect((input.element as HTMLInputElement).value).toBe("0");
  });
});

describe("ProductionStageGrid — Planejamento: conjunto sem ressalva e recortes", () => {
  function cleanRow(sku: string, name: string, quantity: string) {
    return row({
      recipe_pk: sku.length,
      output_sku: sku,
      recipe_name: name,
      suggestion: { ...suggestion, output_sku: sku, quantity },
    });
  }
  const flagged = row({
    output_sku: "CRO",
    recipe_name: "Croissant",
    suggestion: { ...suggestion, output_sku: "CRO", soldout_days: 7 },
  });
  const cleanRows = [
    cleanRow("PC", "Pain de Campagne", "34"),
    cleanRow("KP", "Kuro Pan", "12"),
    cleanRow("BG", "Baguete", "30"),
    cleanRow("FO", "Focaccia", "10"),
    cleanRow("SH", "Shokupan", "18"),
  ];
  const skus = (w: ReturnType<typeof mountGrid>, sel: string) =>
    w.findAll(sel).map((el) => el.attributes("data-sku"));

  it("o que não tem ressalva vira conjunto; o resto fica na linha", () => {
    boardRows.value = [flagged, ...cleanRows];
    const w = mountGrid("plan");

    expect(skus(w, "[data-plan-row]")).toEqual(["CRO"]);
    const set = w.find("[data-plan-clean]");
    // KISS (dono, 28/11): o número e o gesto, sem a frase do critério nem os nomes.
    expect(set.text()).toContain("5 no padrão");
    expect(set.text()).not.toContain("Pain de Campagne");
    expect(w.find("[data-plan-clean-all]").text()).toBe("Planejar os 5");
  });

  it("Ver um a um abre o conjunto em linhas", async () => {
    boardRows.value = [flagged, ...cleanRows];
    const w = mountGrid("plan");

    await w.find("[data-plan-clean-expand]").trigger("click");
    expect(w.find("[data-plan-clean]").exists()).toBe(false);
    expect(w.findAll("[data-plan-row]")).toHaveLength(6);
  });

  it("um sim para o conjunto planeja cada um como sugerido, um a um", async () => {
    boardRows.value = [flagged, ...cleanRows];
    const w = mountGrid("plan");

    await w.find("[data-plan-clean-all]").trigger("click");
    await flushPromises();

    expect(planSpy).toHaveBeenCalledTimes(5);
    // WP-F17 (P2-02): cada envio sem releitura, e a tela relê uma vez só, no fim;
    // a origem é a verdadeira, "como sugerido" (P1-05).
    expect(planSpy.mock.calls.map(([, payload, opts]) => [payload.source, opts])).toEqual(
      Array.from({ length: 5 }, () => ["suggested", { reread: false }]),
    );
    expect(boardRefresh).toHaveBeenCalledTimes(1);
    expect(
      planSpy.mock.calls.map(([sku, payload]) => [sku, payload.quantity]),
    ).toEqual([
      ["PC", "34"],
      ["KP", "12"],
      ["BG", "30"],
      ["FO", "10"],
      ["SH", "18"],
    ]);
  });

  it("o conjunto para na primeira recusa, e a recusa aparece", async () => {
    const refusal = { code: "material_shortage" };
    planSpy
      .mockResolvedValueOnce({ ok: true })
      .mockResolvedValueOnce({ ok: false, shortage: refusal });
    boardRows.value = [flagged, ...cleanRows];
    const w = mount(ProductionStageGrid, {
      props: { stage: "plan", title: "Planejamento" },
      global: {
        stubs: {
          ...stubs,
          ShortageDialog: {
            props: ["shortage"],
            template: '<div v-if="shortage" data-shortage>{{ shortage.code }}</div>',
          },
        },
        components: { PlanReasonCard },
      },
    });

    await w.find("[data-plan-clean-all]").trigger("click");
    await flushPromises();

    expect(planSpy).toHaveBeenCalledTimes(2);
    expect(w.find("[data-shortage]").text()).toBe(refusal.code);
  });

  it("sem sugestão para o dia vira conjunto que se abre para planejar à mão", async () => {
    const manual = ["MOLHO", "RECHEIO", "CREME", "BASE"].map((sku) =>
      row({ recipe_pk: 9, output_sku: sku, recipe_name: sku }),
    );
    boardRows.value = [flagged, ...manual];
    const w = mountGrid("plan");

    expect(skus(w, "[data-plan-row]")).toEqual(["CRO"]);
    expect(w.find("[data-plan-manual]").text()).toContain("4 sem sugestão");
    await w.find("[data-plan-manual-expand]").trigger("click");
    expect(w.find("[data-plan-manual]").exists()).toBe(false);
    expect(skus(w, "[data-plan-row]")).toEqual(["CRO", "MOLHO", "RECHEIO", "CREME", "BASE"]);
  });

  it("os recortes contam e filtram: A planejar, Com ressalva, Planejados", async () => {
    const planned = row({
      output_sku: "BRI",
      recipe_name: "Brioche",
      planned_qty: "20",
      planned_orders: [wo({ status: "planned", planned_qty: "20" })],
    });
    boardRows.value = [flagged, ...cleanRows, planned];
    const w = mountGrid("plan");

    // Os recortes são os filtros rápidos do kit, com a contagem (como no Gestor).
    const chip = (label: string) =>
      w
        .findAll('[data-plan-filters] [role="tab"]')
        .find((tab) => tab.text().startsWith(label))!;
    expect(chip("Todos").text()).toBe("Todos 7");
    expect(chip("A planejar").text()).toBe("A planejar 6");
    expect(chip("Com ressalva").text()).toBe("Com ressalva 1");
    expect(chip("Planejados").text()).toBe("Planejados 1");
    expect(chip("Todos").attributes("aria-selected")).toBe("true");
    // Na mesa a Situação é a faixa: o painel não a repete (um lugar por recorte).
    expect(w.find("[data-filter-panel-stub]").attributes("data-dimensions")).not.toContain("state");

    await chip("Com ressalva").trigger("click");
    expect(chip("Com ressalva").attributes("aria-selected")).toBe("true");
    expect(skus(w, "[data-plan-row]")).toEqual(["CRO"]);
    expect(w.find("[data-planned-row]").exists()).toBe(false);

    await chip("Planejados").trigger("click");
    expect(w.find("[data-plan-row]").exists()).toBe(false);
    await showPlanned(w);
    expect(skus(w, "[data-planned-row]")).toEqual(["BRI"]);
  });
});

describe("ProductionStageGrid — Produção", () => {
  it("prende o número à unidade na célula Previsto de um lote em produção", async () => {
    boardRows.value = [
      row({
        output_unit: "kg",
        started_qty: "30",
        started_orders: [wo({ pk: 7, started_qty: "30" })],
      }),
    ];
    const w = mountGrid();
    expect(w.text()).toContain("Previsto");
    await showStarted(w);
    const forecastCell = w
      .get("[data-open-row]")
      .findAll("span")
      .find((cell) => cell.text().includes("kg"));
    expect(forecastCell).toBeDefined();
    expect(forecastCell!.text()).toContain("\u00a0kg");
    expect(forecastCell!.text()).not.toMatch(/\d kg/);
  });

  it("mostra Planejado → Previsto com uma ação só: Confirmar", () => {
    boardRows.value = [
      row({ planned_qty: "30", planned_orders: [wo({ status: "planned" })] }),
    ];
    const w = mountGrid();
    // KISS (dono, 28/11): sem o SKU na linha; o código fica na busca e no menu.
    expect(w.find("[data-open-row]").text()).not.toContain("PAO-001");
    expect(w.text()).toContain("Planejado");
    expect(w.text()).toContain("Previsto");
    // "Produzido" não rotula started nem finished (parecer do dono, 03/10/2026).
    expect(w.text()).not.toContain("Produzido");
    // O número mora na coluna Planejado, como no Planejamento — o botão é só o verbo.
    const cell = w.find('button[aria-label="Confirmar Pão"]');
    expect(cell.text().trim()).toBe("Confirmar");
    expect(w.text()).not.toContain("em processo");
  });

  it("nomeia a linha pelo produto, e a segunda linha é o planejado, sem o SKU", () => {
    boardRows.value = [
      row({
        recipe_name: "Pão de fermentação natural",
        planned_qty: "30",
        planned_orders: [wo({ status: "planned" })],
      }),
    ];
    const w = mountGrid();
    const lines = w.find("[data-row-product]").findAll("p");
    expect(lines[0]!.text()).toBe("Pão de fermentação natural");
    expect(lines[1]!.text()).toContain("30 planejadas");
    expect(lines[1]!.text()).not.toContain("PAO-001");
  });

  it("o nome quebra em duas linhas em vez de cortar no tablet (beta 05/11)", () => {
    boardRows.value = [
      row({
        recipe_name: "Kuro Pan Burger",
        planned_qty: "20",
        planned_orders: [wo({ status: "planned", planned_qty: "20" })],
      }),
    ];
    const name = mountGrid().get("[data-open-row] [data-row-name]");
    expect(name.classes()).toContain("line-clamp-2");
    expect(name.classes()).not.toContain("truncate");
    expect(name.attributes("title")).toBe("Kuro Pan Burger");
  });

  it("cai no SKU quando a ficha não tem nome — a linha não some", () => {
    boardRows.value = [
      row({
        recipe_name: "",
        planned_qty: "30",
        planned_orders: [wo({ status: "planned" })],
      }),
    ];
    const w = mountGrid();
    const lines = w.find("[data-row-product]").findAll("p");
    expect(lines[0]!.text()).toBe("PAO-001");
  });

  it("shows the welcoming empty state when nothing is planned", () => {
    boardRows.value = [];
    const w = mountGrid();
    expect(w.text()).toContain("Nada planejado para produzir");
  });

  it("requires an explicit planned work order when starting one of many", async () => {
    boardRows.value = [
      row({
        planned_qty: "50",
        planned_orders: [
          wo({
            pk: 7,
            ref: "WO-007",
            rev: 3,
            status: "planned",
            planned_qty: "20",
          }),
          wo({
            pk: 8,
            ref: "WO-008",
            rev: 4,
            status: "planned",
            planned_qty: "30",
          }),
        ],
      }),
    ];
    const w = mountGrid();

    await w.find('button[aria-label="Confirmar Pão"]').trigger("click");
    expect(w.text()).toContain("Selecione o lote");
    expect(startSpy).not.toHaveBeenCalled();

    await byText(w, "button", "WO-008")!.trigger("click");
    await w
      .findAll("button")
      .filter((button) => button.attributes("data-open-confirm-submit") !== undefined)
      .at(-1)!
      .trigger("click");

    expect(startSpy).toHaveBeenCalledWith("PAO-001", 8, 4, "30");
  });

  it("confirms the expected quantity on the first click and blocks repeats while pending", async () => {
    const request = pendingResult<{ ok: true }>();
    startSpy.mockImplementationOnce(() => request.promise);
    boardRows.value = [
      row({
        planned_qty: "30",
        planned_orders: [wo({ status: "planned" })],
      }),
    ];
    const w = mountGrid();

    await w.find('button[aria-label="Confirmar Pão"]').trigger("click");
    const submit = w
      .findAll("button")
      .filter((button) => button.attributes("data-open-confirm-submit") !== undefined)
      .at(-1)!;

    await submit.trigger("click");

    expect(submit.text()).toBe("Confirmando…");
    expect(submit.attributes("disabled")).toBeDefined();
    await submit.trigger("click");
    expect(startSpy).toHaveBeenCalledTimes(1);

    request.resolve({ ok: true });
    await request.promise;
  });

  it("confirms the planned quantity with Enter", async () => {
    boardRows.value = [
      row({
        planned_qty: "30",
        planned_orders: [wo({ status: "planned" })],
      }),
    ];
    const w = mountGrid();

    await w.find('button[aria-label="Confirmar Pão"]').trigger("click");
    const input = w.find('input[aria-label="Quantidade prevista"]');
    expect((input.element as HTMLInputElement).value).toBe("30");
    await input.trigger("keydown", { key: "Enter" });

    expect(startSpy).toHaveBeenCalledTimes(1);
    expect(startSpy).toHaveBeenCalledWith("PAO-001", 1, 2, "30");
  });

  it("a diferença para o planejado é rendimento: avisa, não pergunta, e segue", async () => {
    boardRows.value = [
      row({
        planned_qty: "30",
        planned_orders: [wo({ status: "planned" })],
      }),
    ];
    const w = mountGrid();

    await w.find('button[aria-label="Confirmar Pão"]').trigger("click");
    const input = w.find('input[aria-label="Quantidade prevista"]');
    await input.setValue("27");
    expect(w.text()).toContain("Diferente do planejado (30\u00a0un.)");
    expect(w.find("textarea").exists()).toBe(false);
    const submit = w
      .findAll("button")
      .filter((button) => button.attributes("data-open-confirm-submit") !== undefined)
      .at(-1)!;
    expect(submit.attributes("disabled")).toBeUndefined();
    await input.trigger("keydown", { key: "Enter" });

    expect(startSpy).toHaveBeenCalledWith("PAO-001", 1, 2, "27");
  });

  it("um zero a mais se confere: 3x o planejado só abre depois de 'O número está certo'", async () => {
    // Beta 05/11: 42 virou 4.200 e o lote abriu sem pergunta nenhuma.
    boardRows.value = [
      row({
        planned_qty: "42",
        planned_orders: [wo({ status: "planned", planned_qty: "42" })],
      }),
    ];
    const w = mountGrid();

    await w.find('button[aria-label="Confirmar Pão"]').trigger("click");
    const input = w.find('input[aria-label="Quantidade prevista"]');
    await input.setValue("4200");
    const alert = w.get("[data-start-outsized]");
    expect(alert.text()).toContain("4.200 é 100 vezes o planejado (42)");
    const submit = () =>
      w
        .findAll("button")
        .filter((button) => button.attributes("data-open-confirm-submit") !== undefined)
        .at(-1)!;
    expect(submit().attributes("disabled")).toBeDefined();
    await input.trigger("keydown", { key: "Enter" });
    expect(startSpy).not.toHaveBeenCalled();

    await byText(w, "[data-start-outsized] button", "O número está certo")!.trigger("click");
    expect(submit().attributes("disabled")).toBeUndefined();
    await input.trigger("keydown", { key: "Enter" });
    expect(startSpy).toHaveBeenCalledWith("PAO-001", 1, 2, "4200");
  });

  it("zero não segue: não há o que confirmar", async () => {
    boardRows.value = [
      row({
        planned_qty: "30",
        planned_orders: [wo({ status: "planned" })],
      }),
    ];
    const w = mountGrid();

    await w.find('button[aria-label="Confirmar Pão"]').trigger("click");
    const input = w.find('input[aria-label="Quantidade prevista"]');
    await input.setValue("0");
    await input.trigger("keydown", { key: "Enter" });

    expect(startSpy).not.toHaveBeenCalled();
  });

  it("nunca oferece avanço de etapa nem gestão de lote", () => {
    boardRows.value = [
      row({
        started_qty: "30",
        started_orders: [wo({ pk: 7, ref: "WO-007", started_qty: "30" })],
      }),
    ];
    const w = mountGrid();
    expect(w.text()).not.toContain("Avançar");
    expect(w.text()).not.toContain("em processo");
  });

  it("com um lote em produção e outro planejado, mostra o número e Confirmar", () => {
    boardRows.value = [
      row({
        planned_qty: "20",
        started_qty: "30",
        planned_orders: [wo({ pk: 9, status: "planned", planned_qty: "20" })],
        started_orders: [wo({ pk: 7, ref: "WO-007", started_qty: "30" })],
      }),
    ];
    const w = mountGrid();
    expect(w.find("[data-open-started-compact]").text()).toContain("30");
    expect(w.find('button[aria-label="Confirmar Pão"]').text().trim()).toBe(
      "Confirmar",
    );
  });

  it("o lote em produção vira uma linha só, e o recorte o traz com o menu", async () => {
    boardRows.value = [
      row({
        started_qty: "30",
        started_orders: [
          wo({ pk: 7, ref: "WO-007", started_qty: "30", can_void: true }),
        ],
      }),
    ];
    const w = mountGrid();
    expect(w.find("[data-open-row]").exists()).toBe(false);
    expect(w.get("[data-open-started-toggle]").text()).toContain("1 em produção");
    await w.get("[data-open-started-toggle]").trigger("click");
    expect(w.get("[data-open-started-list]").text()).toContain("Pão");
    await showStarted(w);
    expect(w.find("[data-open-view-launch]").exists()).toBe(false);
    expect(w.find("[data-open-row-menu]").exists()).toBe(true);
  });
});

describe("ProductionStageGrid — lote em produção (conferência e cancelamento)", () => {
  it("abre os detalhes pelo menu e cancela com motivo", async () => {
    boardRows.value = [
      row({
        started_qty: "30",
        started_orders: [wo({ pk: 7, ref: "WO-007", started_qty: "30", started_at_display: "29/10 às 09:17", can_void: true })],
      }),
    ];
    const w = mountGrid();
    await showStarted(w);

    // O menu abre a conferência sem repetir a ação na linha.
    await byText(w, '[role="menuitem"]', "Detalhes do lote")!.trigger("click");
    expect(w.get("[data-lot-quantity]").text()).toBe("30\u00a0un. previstas");
    expect(w.get("[data-lot-summary]").text()).toContain("Lote em produção");
    expect(w.get("[data-lot-summary]").text()).toContain("Em produção desde 29/10 às 09:17");
    expect(w.text()).toContain("Finalização");
    expect(w.text()).not.toContain("Avançar");

    await byText(w, "button", "Cancelar lote…")!.trigger("click");
    expect(byText(w, "button", "Confirmar cancelamento")!.attributes("disabled")).toBeDefined();
    await w.find("[data-lot-void-reason] textarea").setValue("queimou");
    await byText(w, "button", "Confirmar cancelamento")!.trigger("click");
    expect(voidSpy).toHaveBeenCalledWith("PAO-001", 7, 2, "queimou");
    // Nunca pelo quadro dos lotes em produção de hoje, que não traz o planejado.
    expect(kdsVoidSpy).not.toHaveBeenCalled();
  });

  it("o lote PLANEJADO se cancela pelo ⋯ da linha, pela matriz do dia (#2957)", async () => {
    // Antes o "Confirmar cancelamento" pedia a ação ao quadro dos abertos de hoje,
    // que nunca tem o planejado, e voltava sem cancelar nada nem avisar.
    boardRows.value = [
      row({
        planned_qty: "42",
        planned_orders: [wo({ pk: 34, ref: "WO-034", rev: 5, status: "planned", planned_qty: "42", can_void: true })],
      }),
    ];
    const w = mountGrid();

    await byText(w, '[role="menuitem"]', "Cancelar lote…")!.trigger("click");
    // O motivo nunca nasce do código (P1-01): sem escolher, nada sai.
    await byText(w, "button", "Confirmar cancelamento")!.trigger("click");
    expect(voidSpy).not.toHaveBeenCalled();
    await byText(w, "[data-lot-void-preset]", "Falta insumo")!.trigger("click");
    await byText(w, "button", "Confirmar cancelamento")!.trigger("click");
    expect(voidSpy).toHaveBeenCalledWith("PAO-001", 34, 5, "Falta insumo");
    expect(kdsVoidSpy).not.toHaveBeenCalled();
  });

  it("sem can_void, o detalhe não oferece Cancelar lote e diz quem cancela", async () => {
    // Beta 05/11: o diálogo mostrava "Cancelar lote…" a quem não podia, e a
    // recusa vinha num toast "Sem capacidade" com "Atualizar os números".
    boardRows.value = [
      row({
        started_qty: "30",
        started_orders: [wo({ pk: 7, ref: "WO-007", started_qty: "30", can_void: false })],
      }),
    ];
    const w = mountGrid();
    await showStarted(w);
    await byText(w, '[role="menuitem"]', "Detalhes do lote")!.trigger("click");
    expect(byText(w, "button", "Cancelar lote")).toBeUndefined();
    expect(w.get("[data-void-hint]").text()).toBe("Cancelar lote é com o gerente.");
  });

  it("oferece Autorizar desvio só à gestão e somente com limites projetados", async () => {
    boardRows.value = [
      row({
        started_qty: "30",
        started_orders: [wo({ pk: 7, ref: "WO-007", started_qty: "30" })],
      }),
    ];
    kdsCards.value = [
      {
        pk: 7,
        ref: "WO-007",
        rev: 2,
        recipe_name: "Pão",
        formula_limits: [
          {
            ingredient_ref: "levain",
            sku: "LEVAIN",
            name: "Levain",
            kind: "ratio",
            minimum: "18",
            target: "20",
            maximum: "22",
            unit: "%",
            basis_label: "Farinhas totais",
            actual: "20",
            available_batches: [],
          },
        ],
      },
    ];
    kdsActions.set("authorize_formula_deviation:7", { enabled: false });
    let wrapper = mountGrid();
    await showStarted(wrapper);
    await byText(wrapper, '[role="menuitem"]', "Detalhes do lote")!.trigger("click");
    expect(byText(wrapper, "button", "Autorizar desvio")).toBeUndefined();

    wrapper.unmount();
    kdsActions.set("authorize_formula_deviation:7", { enabled: true });
    wrapper = mountGrid();
    await showStarted(wrapper);
    await byText(wrapper, '[role="menuitem"]', "Detalhes do lote")!.trigger("click");
    expect(byText(wrapper, "button", "Autorizar desvio")).toBeDefined();
  });
});

describe("ProductionStageGrid — Planejamento: o número na linha, o porquê por cima", () => {
  const butter = {
    sku: "MANTEIGA",
    name: "Manteiga",
    missing_display: "1200 g",
    fits_quantity: "5",
  };

  it("linha sem nada a notar mostra só o número e o Por quê, sem sinal nem conta", () => {
    boardRows.value = [row({ suggestion })];
    const w = mountGrid("plan");

    expect(w.find('[data-testid="suggestion-signal"]').exists()).toBe(false);
    const trigger = w.find("[data-plan-reason-trigger]");
    // Só o ícone de "?": o nome do gesto mora no aria-label, sem texto ao lado.
    expect(trigger.text()).toBe("");
    expect(trigger.attributes("aria-label")).toContain("Por que");
    expect(trigger.attributes("aria-expanded")).toBe("false");
    expect(w.find('[data-testid="plan-reason"]').exists()).toBe(false);
    expect(w.text()).not.toContain("margem");
  });

  it("mostra um sinal só, o de maior prioridade", () => {
    boardRows.value = [
      row({
        suggestion: {
          ...suggestion,
          material_shortages: [butter],
          fits_quantity: "5",
          soldout_days: 7,
          waste_percent: 20,
          waste_discounted: true,
        },
      }),
    ];
    const w = mountGrid("plan");

    const signals = w.findAll('[data-testid="suggestion-signal"]');
    expect(signals).toHaveLength(1);
    expect(signals[0]!.text()).toBe("falta insumo");
  });

  it("acabou cedo e sobra aparecem quando são o único fato da linha", () => {
    boardRows.value = [
      row({ suggestion: { ...suggestion, soldout_days: 4 } }),
      row({
        output_sku: "BRIOCHE",
        recipe_name: "Brioche",
        suggestion: {
          ...suggestion,
          output_sku: "BRIOCHE",
          waste_percent: 20,
          waste_discounted: true,
        },
      }),
    ];
    const w = mountGrid("plan");

    expect(
      w.findAll('[data-testid="suggestion-signal"]').map((el) => el.text()),
    ).toEqual(["acabou cedo", "sobra"]);
  });

  it("o Por quê abre a conta ancorada na linha, marca a linha e fecha pelo mesmo gesto", async () => {
    boardRows.value = [row({ suggestion })];
    const w = mountGrid("plan");
    const trigger = w.find("[data-plan-reason-trigger]");

    await trigger.trigger("click");
    expect(trigger.attributes("aria-expanded")).toBe("true");
    expect(w.find("[data-plan-row]").classes()).toContain("bg-primary/5");
    expect(w.find('[data-testid="reason-math"]').text()).toContain("margem");

    await trigger.trigger("click");
    expect(w.find('[data-testid="plan-reason"]').exists()).toBe(false);
  });

  it("Fechar no detalhe fecha o detalhe", async () => {
    boardRows.value = [row({ suggestion })];
    const w = mountGrid("plan");

    await w.find("[data-plan-reason-trigger]").trigger("click");
    await w
      .findAll('[data-testid="plan-reason"] button')
      .find((button) => button.text().trim() === "Fechar")!
      .trigger("click");

    expect(w.find('[data-testid="plan-reason"]').exists()).toBe(false);
  });

  it("Planejar N no detalhe abre o planejamento com a sugestão", async () => {
    boardRows.value = [row({ suggestion })];
    const w = mountGrid("plan");

    await w.find("[data-plan-reason-trigger]").trigger("click");
    await byText(w, '[data-testid="plan-reason"] button', "Planejar 8")!.trigger(
      "click",
    );

    expect(w.find('[data-testid="plan-reason"]').exists()).toBe(false);
    const input = w.find('input[aria-label="Quantidade planejada"]');
    expect((input.element as HTMLInputElement).value).toBe("8");
    expect(input.attributes("readonly")).toBeDefined();
  });

  it("a alternativa que cabe no estoque abre o planejamento com o número dela", async () => {
    boardRows.value = [
      row({
        suggestion: {
          ...suggestion,
          material_shortages: [butter],
          fits_quantity: "5",
        },
      }),
    ];
    const w = mountGrid("plan");

    await w.find("[data-plan-reason-trigger]").trigger("click");
    await byText(
      w,
      '[data-testid="plan-reason"] button',
      "Planejar 5 (cabe no estoque)",
    )!.trigger("click");

    const input = w.find('input[aria-label="Quantidade planejada"]');
    expect((input.element as HTMLInputElement).value).toBe("5");
    expect(input.attributes("readonly")).toBeUndefined();
  });
});

describe("ProductionStageGrid — previsto abaixo das encomendas", () => {
  // A recusa `order_shortage` do start não pode deixar o diálogo parado em
  // silêncio: o operador vê quanto está encomendado, o que informou, e volta ao
  // número para corrigir. O servidor não oferece "force" aqui.
  const orderShortage = {
    code: "order_shortage" as const,
    work_order_ref: "WO-001",
    idempotency_key: "k",
    possibilities: [
      {
        kind: "retry",
        label: "Revisar quantidade",
        enabled: true,
        proof: "",
      },
    ],
    required: "12",
    requested: "8",
    order_refs: ["ORD-1", "ORD-2"],
  };

  function mountWithShortageDialog() {
    return mount(ProductionStageGrid, {
      props: { stage: "open", title: "Produção" },
      global: {
        stubs: { ...stubs, ShortageDialog: false },
        components: { ShortageDialog },
      },
    });
  }

  it("mostra a falta e o caminho, e devolve o número digitado para corrigir", async () => {
    startSpy.mockResolvedValueOnce({ ok: false, shortage: orderShortage });
    boardRows.value = [
      row({
        planned_qty: "30",
        planned_orders: [wo({ status: "planned" })],
      }),
    ];
    const w = mountWithShortageDialog();

    await w.find('button[aria-label="Confirmar Pão"]').trigger("click");
    const input = w.find('input[aria-label="Quantidade prevista"]');
    await input.setValue("8");
    await input.trigger("keydown", { key: "Enter" });
    await flushPromises();

    expect(startSpy).toHaveBeenCalledWith("PAO-001", 1, 2, "8");
    // O diálogo de quantidade fecha; a recusa toma o lugar dele, com números e pedidos.
    expect(w.find('input[aria-label="Quantidade prevista"]').exists()).toBe(
      false,
    );
    expect(w.text()).toContain("Quantidade não cobre pedidos");
    expect(w.text()).toContain("Encomendado: 12\u00a0un.");
    expect(w.text()).toContain("informado: 8\u00a0un.");
    expect(w.text()).toContain("ORD-1, ORD-2");
    expect(w.text()).toContain("informe pelo menos 12\u00a0un.");
    // Nada de forçar: sem campo de motivo, sem botão de autorização.
    expect(w.find("textarea").exists()).toBe(false);
    expect(w.text()).not.toContain("Salvar com justificativa");

    await byText(w, "button", "Revisar quantidade")!.trigger("click");

    expect(w.text()).not.toContain("Quantidade não cobre pedidos");
    const back = w.find('input[aria-label="Quantidade prevista"]');
    expect((back.element as HTMLInputElement).value).toBe("8");
    await back.setValue("12");
    await back.trigger("keydown", { key: "Enter" });
    expect(startSpy).toHaveBeenLastCalledWith("PAO-001", 1, 2, "12");
  });

  it("Cancelar fecha a recusa sem reabrir o diálogo", async () => {
    startSpy.mockResolvedValueOnce({ ok: false, shortage: orderShortage });
    boardRows.value = [
      row({
        planned_qty: "30",
        planned_orders: [wo({ status: "planned" })],
      }),
    ];
    const w = mountWithShortageDialog();

    await w.find('button[aria-label="Confirmar Pão"]').trigger("click");
    await w
      .find('input[aria-label="Quantidade prevista"]')
      .trigger("keydown", { key: "Enter" });
    await flushPromises();

    await byText(w, "button", "Cancelar")!.trigger("click");

    expect(w.text()).not.toContain("Quantidade não cobre pedidos");
    expect(w.find('input[aria-label="Quantidade prevista"]').exists()).toBe(
      false,
    );
  });
});

// #3438: o servidor oferece "Abrir com N" assinado quando o previsto não cobre as
// encomendas; a grade oferece o botão e reenvia o `start` na MESMA tentativa, com a prova.
describe("ProductionStageGrid — Abrir com N abaixo do encomendado (#3438)", () => {
  const openShort = {
    code: "order_shortage" as const,
    work_order_ref: "WO-001",
    idempotency_key: "k",
    possibilities: [
      { kind: "retry", label: "Revisar quantidade", enabled: true, proof: "", href: "" },
      { kind: "confirm", label: "Abrir com 4", enabled: true, proof: "curto-assinado", href: "" },
    ],
    required: "6",
    requested: "4",
    order_refs: ["ORD-1"],
    orders: [{ ref: "ORD-1", qty: "6" }],
  };
  const openingMaterial = {
    code: "material_shortage" as const,
    stage: "start" as const,
    work_order_ref: "WO-001",
    idempotency_key: "k",
    possibilities: [
      { kind: "retry", label: "Revisar quantidade", enabled: true, proof: "", href: "" },
      { kind: "confirm", label: "Abrir assim mesmo", enabled: true, proof: "aviso-assinado", href: "" },
    ],
    missing: [
      {
        sku: "INS-MANTEIGA",
        name: "Manteiga",
        unit: "kg",
        needed: "1",
        available: "0.7",
        shortage: "0.3",
        shortage_display: "300 g",
        needed_display: "1000 g",
        available_display: "700 g",
        produced_here: true,
      },
    ],
    authorizers: [],
  };

  async function confirmFour() {
    boardRows.value = [
      row({
        planned_qty: "6",
        planned_orders: [wo({ status: "planned", planned_qty: "6" })],
      }),
    ];
    const w = mount(ProductionStageGrid, {
      props: { stage: "open", title: "Produção" },
      global: {
        stubs: { ...stubs, ShortageDialog: false },
        components: { ShortageDialog },
      },
    });
    await w.find('button[aria-label="Confirmar Pão"]').trigger("click");
    const input = w.find('input[aria-label="Quantidade prevista"]');
    await input.setValue("4");
    await input.trigger("keydown", { key: "Enter" });
    await flushPromises();
    return w;
  }

  it("oferece Abrir com 4, diz quem fica descoberto e abre na mesma tentativa, com a prova", async () => {
    startSpy
      .mockResolvedValueOnce({ ok: false, shortage: openShort })
      .mockResolvedValueOnce({ ok: true });
    const w = await confirmFour();

    expect(w.text()).toContain("Previsto abaixo do encomendado");
    expect(w.get("[data-short-lot-order]").text()).toContain("ORD-1");
    expect(w.get("[data-short-lot-outcome]").text()).toBe(
      "O lote abre com 4, e estas encomendas ficam descobertas.",
    );
    await w.get("[data-short-lot-confirm]").trigger("click");
    await flushPromises();

    expect(startSpy).toHaveBeenCalledTimes(2);
    expect(startSpy).toHaveBeenLastCalledWith("PAO-001", 1, 2, "4", { shortLot: "curto-assinado" });
    // O6: o reenvio é a MESMA tentativa (mesmo lote, rev e quantidade, logo a mesma chave).
    expect(startSpy.mock.calls[1]!.slice(0, 4)).toEqual(startSpy.mock.calls[0]!.slice(0, 4));
    expect(w.find("[data-short-lot-confirm]").exists()).toBe(false);
    expect(w.text()).not.toContain("Previsto abaixo do encomendado");
  });

  it("o lote saiu do plano com a pergunta aberta: o toque diz o que mudou e relê o quadro", async () => {
    startSpy.mockResolvedValueOnce({ ok: false, shortage: openShort });
    const w = await confirmFour();
    boardRefresh.mockClear();
    boardRows.value = [row({ planned_qty: "0", planned_orders: [] })];
    await flushPromises();

    await w.get("[data-short-lot-confirm]").trigger("click");
    await flushPromises();

    expect(startSpy).toHaveBeenCalledTimes(1);
    const sonner = (globalThis as unknown as { useSonner: { error: ReturnType<typeof vi.fn> } }).useSonner;
    expect(sonner.error).toHaveBeenCalledWith("Este lote não está mais planejado. Confira o quadro e abra de novo.");
    expect(boardRefresh).toHaveBeenCalled();
    expect(w.find("[data-short-lot-confirm]").exists()).toBe(false);
  });

  it("lote por peso: o reenvio manda o número como na primeira vez (4,5 vira 4.5), a mesma chave", async () => {
    startSpy
      .mockResolvedValueOnce({ ok: false, shortage: { ...openShort, requested: "4.5" } })
      .mockResolvedValueOnce({ ok: true });
    boardRows.value = [
      row({ output_unit: "kg", planned_qty: "6", planned_orders: [wo({ status: "planned", planned_qty: "6" })] }),
    ];
    const w = mount(ProductionStageGrid, {
      props: { stage: "open", title: "Produção" },
      global: { stubs: { ...stubs, ShortageDialog: false }, components: { ShortageDialog } },
    });
    await w.find('button[aria-label="Confirmar Pão"]').trigger("click");
    const input = w.find('input[aria-label="Quantidade prevista"]');
    await input.setValue("4,5");
    await input.trigger("keydown", { key: "Enter" });
    await flushPromises();
    await w.get("[data-short-lot-confirm]").trigger("click");
    await flushPromises();

    expect(startSpy).toHaveBeenCalledTimes(2);
    expect(startSpy.mock.calls[0]![3]).toBe("4.5");
    expect(startSpy.mock.calls[1]![3]).toBe("4.5");
  });

  it("se ainda faltar insumo, Abrir assim mesmo leva as duas provas", async () => {
    startSpy
      .mockResolvedValueOnce({ ok: false, shortage: openShort })
      .mockResolvedValueOnce({ ok: false, shortage: openingMaterial })
      .mockResolvedValueOnce({ ok: true });
    const w = await confirmFour();

    await w.get("[data-short-lot-confirm]").trigger("click");
    await flushPromises();
    await w.get("[data-shortage-open-anyway]").trigger("click");
    await flushPromises();

    expect(startSpy).toHaveBeenCalledTimes(3);
    expect(startSpy).toHaveBeenLastCalledWith("PAO-001", 1, 2, "4", {
      materialShortage: "aviso-assinado",
      shortLot: "curto-assinado",
    });
  });

  it("só a recusa da abertura oferece abrir: fora dela o diálogo não sabe o lote curto", async () => {
    startSpy.mockResolvedValueOnce({ ok: false, shortage: openShort });
    const w = await confirmFour();
    expect(w.findComponent(ShortageDialog).props("allowShortLot")).toBe(true);
    expect(w.findComponent(ShortageDialog).props("shortLotAt")).toBe("start");

    await byText(w, "button", "Revisar quantidade")!.trigger("click");
    expect(w.findComponent(ShortageDialog).props("allowShortLot")).toBe(false);
  });
});

describe("ProductionStageGrid — falta de insumo na abertura é aviso (WP-F11)", () => {
  const materialShortage = {
    code: "material_shortage" as const,
    stage: "start" as const,
    work_order_ref: "WO-001",
    idempotency_key: "k",
    possibilities: [
      { kind: "retry", label: "Revisar quantidade", enabled: true, proof: "", href: "" },
      { kind: "purchase", label: "Pedir no Compras", enabled: true, proof: "", href: "https://compras.test" },
      { kind: "confirm", label: "Abrir assim mesmo", enabled: true, proof: "aviso-assinado", href: "" },
    ],
    missing: [
      {
        sku: "INS-MANTEIGA",
        name: "Manteiga",
        unit: "kg",
        needed: "1",
        available: "0.7",
        shortage: "0.3",
        shortage_display: "300 g",
        needed_display: "1000 g",
        available_display: "700 g",
        produced_here: false,
      },
    ],
    authorizers: [],
  };

  it("lê o que falta e abre assim mesmo, na mesma tentativa, com a prova do aviso", async () => {
    startSpy
      .mockResolvedValueOnce({ ok: false, shortage: materialShortage })
      .mockResolvedValueOnce({ ok: true });
    boardRows.value = [
      row({
        planned_qty: "10",
        planned_orders: [wo({ status: "planned" })],
      }),
    ];
    const w = mount(ProductionStageGrid, {
      props: { stage: "open", title: "Produção" },
      global: {
        stubs: { ...stubs, ShortageDialog: false },
        components: { ShortageDialog },
      },
    });

    await w.find('button[aria-label="Confirmar Pão"]').trigger("click");
    const input = w.find('input[aria-label="Quantidade prevista"]');
    await input.setValue("10");
    await input.trigger("keydown", { key: "Enter" });
    await flushPromises();

    expect(w.text()).toContain("Falta 300 g de manteiga");
    expect(w.find("[data-shortage-purchase]").attributes("href")).toBe("https://compras.test");
    await w.get("[data-shortage-open-anyway]").trigger("click");
    await flushPromises();

    expect(startSpy).toHaveBeenLastCalledWith("PAO-001", 1, 2, "10", { materialShortage: "aviso-assinado" });
    expect(w.text()).not.toContain("Falta 300 g de manteiga");
  });
});

describe("ProductionStageGrid — Planejamento vazio leva ao livro de receitas", () => {
  it("sem receita ativa, o aviso diz o que falta e abre as receitas", () => {
    boardRows.value = [];
    const w = mountGrid("plan");

    const empty = w.find("[data-plan-empty]");
    expect(empty.attributes("data-color")).toBe("warning");
    expect(empty.text()).toContain("Nenhuma receita ativa.");
    expect(empty.text()).toContain("Ative ou crie uma no livro de receitas.");
    expect(empty.text()).not.toContain("—");
    // A ação leva aonde se resolve, na cor do aviso.
    const action = w.find("[data-plan-empty-action]");
    expect(action.attributes("href")).toBe("/recipes");
    expect(action.attributes("data-color")).toBe("warning");
    expect(action.text()).toBe("Abrir as receitas");
  });

  it("quem não vê as receitas sabe a quem pedir, sem um botão que não abre", () => {
    recipeBookCanView.value = false;
    boardRows.value = [];
    const w = mountGrid("plan");

    const empty = w.find("[data-plan-empty]");
    expect(empty.text()).toContain(
      "Peça a quem gerencia a produção para ativar ou criar uma receita.",
    );
    expect(w.find("[data-plan-empty-action]").exists()).toBe(false);
    expect(empty.find("a").exists()).toBe(false);
  });

  it("busca sem resultado não vira aviso de receita", () => {
    vi.stubGlobal("useRoute", () => ({ query: { q: "nada" } }));
    boardRows.value = [row({ suggestion })];
    const w = mountGrid("plan");

    expect(w.find("[data-plan-empty]").exists()).toBe(false);
    expect(w.text()).toContain("Nenhum resultado para");
  });
});

describe("ProductionStageGrid — menu da linha da Produção", () => {
  // O ⋯ (OperatorMoreMenu) e o menu de contexto da linha (NuxtContextMenu, que abre
  // ao segurar a linha no toque ou no clique direito) desenham a MESMA lista.
  function openRows() {
    return [
      row({
        planned_qty: "20",
        started_qty: "30",
        planned_orders: [wo({ pk: 9, status: "planned", planned_qty: "20" })],
        started_orders: [
          wo({
            pk: 7,
            ref: "WO-007",
            started_qty: "30",
            can_void: true,
          }),
        ],
      }),
    ];
  }

  it("o ⋯ e o menu de contexto têm os mesmos itens, na mesma ordem", () => {
    boardRows.value = openRows();
    const w = mountGrid();

    const more = w.find("[data-open-row-menu]").element.parentElement!;
    const moreItems = Array.from(more.querySelectorAll('[role="menuitem"]')).map(
      (el) => el.textContent?.trim(),
    );
    // O menu de contexto envolve a linha (o ⋯ dela também está ali dentro): os itens
    // dele são os do menu próprio, irmão da linha.
    const context = w.find('[data-open-row-context="PAO-001"]');
    const contextItems = Array.from(
      context.element.querySelectorAll(':scope > [role="menu"] [role="menuitem"]'),
    ).map((el) => el.textContent?.trim());

    expect(moreItems[0]).toBe("Detalhes do lote");
    expect(moreItems).toContain("Confirmar previsto");
    expect(moreItems.at(-1)).toBe("Cancelar lote…");
    expect(contextItems).toEqual(moreItems);
  });

  it("Cancelar lote… pelo menu de contexto abre o lote já na confirmação", async () => {
    boardRows.value = openRows();
    const w = mountGrid();

    const context = w.find('[data-open-row-context="PAO-001"]');
    const items = context.element.querySelectorAll(
      ':scope > [role="menu"] [role="menuitem"]',
    );
    (items[items.length - 1] as HTMLElement).click();
    await flushPromises();

    expect(w.find("[data-lot-void-reason] textarea").exists()).toBe(
      true,
    );
    expect(byText(w, "button", "Confirmar cancelamento")).toBeDefined();
  });

  it("Confirmar previsto pelo ⋯ abre a confirmação da linha", async () => {
    boardRows.value = openRows();
    const w = mountGrid();

    const more = w.find("[data-open-row-menu]").element.parentElement!;
    const confirm = Array.from(more.querySelectorAll('[role="menuitem"]')).find(
      (el) => el.textContent?.trim() === "Confirmar previsto",
    ) as HTMLElement;
    confirm.click();
    await flushPromises();

    expect(w.find('input[aria-label="Quantidade prevista"]').exists()).toBe(true);
  });
});

// WP-F20: o painel de abertura e os alvos do chão.
describe("ProductionStageGrid — o painel de abertura (WP-F20)", () => {
  const startModal = (w: ReturnType<typeof mountGrid>) =>
    w
      .findAllComponents(LotStartPanel)
      .find((panel) => panel.props("variant") === "modal")!;
  const press = async (w: ReturnType<typeof mountGrid>, keys: string[]) => {
    for (const key of keys) {
      startModal(w).vm.$emit("digit", key);
      await flushPromises();
    }
  };
  const qty = (w: ReturnType<typeof mountGrid>) =>
    (w.find('input[aria-label="Quantidade prevista"]').element as HTMLInputElement).value;

  it("o diálogo usa o teclado da tela, nunca o do sistema (P1-25)", async () => {
    boardRows.value = [row({ planned_qty: "30", planned_orders: [wo({ status: "planned" })] })];
    const w = mountGrid();
    await w.find('button[aria-label="Confirmar Pão"]').trigger("click");

    expect(w.find('input[aria-label="Quantidade prevista"]').attributes("inputmode")).toBe("none");
    expect(startModal(w).html().toLowerCase()).toContain("operatornumpad");
    // O primeiro dígito troca o número sugerido; os seguintes somam.
    await press(w, ["2", "8"]);
    expect(qty(w)).toBe("28");
    // Peça conta inteira: sem a tecla da vírgula, e a vírgula não entra.
    expect(w.find("[data-start-decimal-key]").exists()).toBe(false);
    await press(w, [","]);
    expect(qty(w)).toBe("28");
    // O botão diz o que vai abrir, com a unidade, e "Fechar" não cancela nada.
    expect(w.get("[data-open-confirm-submit]").text()).toBe("Confirmar 28\u00a0un.");
    expect(byText(w, "button", "Fechar")).toBeDefined();
    expect(byText(w, "button", "Cancelar")).toBeUndefined();
  });

  it("massa aceita vírgula na tela e vai ao servidor com ponto (P1-22)", async () => {
    boardRows.value = [
      row({
        output_unit: "kg",
        planned_qty: "2.5",
        planned_orders: [wo({ status: "planned", planned_qty: "2.5" })],
      }),
    ];
    const w = mountGrid();
    await w.find('button[aria-label="Confirmar Pão"]').trigger("click");

    // O planejado chega com vírgula, e o lote diz a unidade.
    expect(qty(w)).toBe("2,5");
    expect(w.text()).toContain("Planejado: 2,5\u00a0kg.");
    expect(w.find("[data-start-decimal-key]").exists()).toBe(true);
    await press(w, ["1", ",", "2", "5", ",", "0", "0"]);
    // Uma vírgula só, e no máximo três casas.
    expect(qty(w)).toBe("1,250");
    await w.get("[data-open-confirm-submit]").trigger("click");
    expect(startSpy).toHaveBeenCalledWith("PAO-001", 1, 2, "1.250");
  });

  it("o lote finalizado fica na lista com o previsto que teve (P2-13)", async () => {
    boardRows.value = [
      row({
        output_sku: "PAO-001",
        planned_qty: "30",
        planned_orders: [wo({ status: "planned" })],
      }),
      row({
        output_sku: "CHOCO",
        recipe_name: "Pain au chocolat",
        // Como o servidor manda: o lote finalizado não soma no started_qty da linha.
        started_qty: "0",
        finished_qty: "36",
        finished_orders: [wo({ pk: 9, status: "finished", started_qty: "36", finished_qty: "36" })],
      }),
    ];
    const w = mountGrid();
    // Fora da lista do que falta: a linha "✓ 1 em produção" o conta e o Ver o mostra.
    expect(w.find('[data-open-row][data-sku="CHOCO"]').exists()).toBe(false);
    await w.get("[data-open-started-toggle]").trigger("click");
    expect(w.get("[data-open-started-list]").text()).toContain("Pain au chocolat 36");
    await showStarted(w);
    const closed = w.get('[data-open-row][data-sku="CHOCO"]');
    expect(closed.text()).toContain("Pain au chocolat");
    expect(closed.text()).toContain("Finalizado");
    expect(closed.text()).toContain("36");
    // O recorte conta o finalizado: "Todos 2", não "Todos 1".
    expect(byText(w, '[role="tab"]', "Todos")!.text()).toContain("2");
  });

  it("com o painel encaixado a lista encolhe por colunas, nunca pelo nome (P1-06)", async () => {
    vi.stubGlobal("useTouchPointer", () => ref(true));
    vi.stubGlobal("useScreen", () => ({
      belowLg: ref(false),
      belowXl: ref(true),
      belowSm: ref(false),
      ready: ref(true),
    }));
    boardRows.value = [
      row({
        recipe_name: "Croissant de manteiga",
        planned_qty: "42",
        planned_orders: [wo({ status: "planned", planned_qty: "42" })],
      }),
    ];
    const w = mountGrid();
    await flushPromises();
    await w.find('button[aria-label="Confirmar Croissant de manteiga"]').trigger("click");

    expect(w.find("[data-open-confirm-panel]").exists()).toBe(true);
    // Encaixado, sem cabeçalho de colunas (KISS, 28/11): a Situação fica para o
    // leitor de tela e o Planejado desce para a segunda linha.
    expect(w.find("[data-open-table] > div[aria-hidden]").exists()).toBe(false);
    const line = w.get("[data-open-row]");
    expect(line.find("[data-open-situation]").text()).toBe("A confirmar");
    expect(line.get("[data-open-planned-compact]").text()).toContain("42 planejadas");
    // A 1024 px a ação da linha é só o ícone; o nome fica com a largura.
    expect(line.get("[data-open-confirming]").text().trim()).toBe("");
    expect(line.get("[data-row-name]").text()).toBe("Croissant de manteiga");
    // O painel fala com quem produz, não com o banco (KISS, 28/11, regra do F13): sem o
    // SKU no subtítulo e sem o código do lote, que "#WO-…" não diz nada a quem confirma.
    const panel = w.get("[data-open-confirm-panel]");
    expect(panel.text()).not.toContain("#WO-");
    expect(panel.text()).toContain("Esta quantidade segue para a Finalização.");
    expect(panel.get("[data-lot-planned]").text()).toBe("Planejado: 42.");
  });
});

// WP-F13 (P1-04, P1-30): o pedido à Produção. A encomenda da data sem lote (ou
// acima do plano) aparece no topo do Planejamento com o gesto de planejar; o vazio
// da Produção diz o que espera e leva ao Planejamento DESTA data.
describe("ProductionStageGrid — pedidos à Produção", () => {
  function promisedRow(over: Partial<ProductionMatrixRowProjection> = {}, planned = "0", ordered = "12") {
    const missing = String(Math.max(0, Number(ordered) - Number(planned)));
    return row({
      output_sku: "CRO",
      recipe_name: "Croissant",
      promised: {
        date: "2026-07-07",
        planned_qty: planned,
        ordered_qty: ordered,
        free_qty: "0",
        over_plan_qty: missing,
        orders: [
          {
            ref: "PDV-1",
            customer_first_name: "Clara",
            due_time: "09:00",
            fulfillment_type: "pickup",
            qty: ordered,
            status: "confirmed",
            status_label: "Confirmado",
          },
        ],
      },
      ...over,
    } as Partial<ProductionMatrixRowProjection>);
  }

  it('no topo: "Encomendado sem lote: Croissant 12", e "Planejar 12" planeja 12 à mão', async () => {
    boardRows.value = [promisedRow()];
    const w = mountGrid("plan");

    const band = w.get("[data-plan-promised-band]");
    expect(band.text().replace(/\s+/g, " ")).toContain("Encomendado sem lote: Croissant 12");
    expect(band.text()).not.toMatch(/recusar/i);
    await w.get("[data-plan-promised-plan]").trigger("click");
    await flushPromises();

    expect(planSpy).toHaveBeenCalledTimes(1);
    const [sku, payload] = planSpy.mock.calls[0]!;
    expect(sku).toBe("CRO");
    expect(payload).toMatchObject({ quantity: "12", source: "manual", target_date: "2026-07-06" });
  });

  // Decisão da coordenação (28/11): com a linha do dia cobrindo a encomenda ("Planejar
  // 196", com o chip), a faixa não aparece: repetiria a linha, e um "Planejar 12" ao lado
  // fechava o dia com 12. O vazio da Produção, que não tem linha, ainda a lista.
  it("encomenda coberta pela linha do dia: sem faixa, só o chip e o número da linha", () => {
    boardRows.value = [promisedRow({ suggestion: { ...suggestion, output_sku: "CRO", quantity: "196" } })];
    const w = mountGrid("plan");

    expect(w.find("[data-plan-promised-band]").exists()).toBe(false);
    const line = w.get('[data-plan-row][data-sku="CRO"]');
    expect(line.find("[data-commitment-chip]").exists()).toBe(true);
    expect(line.text()).toContain("Planejar 196");
    expect(w.text()).not.toContain("Planejar 12");
  });

  it("no vazio da Produção, a encomenda coberta ainda é dita (lá não há linha)", () => {
    boardRows.value = [promisedRow({ suggestion: { ...suggestion, output_sku: "CRO", quantity: "196" } })];
    const w = mountGrid("open");
    expect(w.get("[data-screen-description]").text()).toBe("Encomendado sem lote: Croissant 12.");
  });

  it("o recorte não esconde a faixa", async () => {
    boardRows.value = [promisedRow()];
    const w = mountGrid("plan");
    await w.findAll('[role="tab"]').find((tab) => tab.text().startsWith("Planejados"))!.trigger("click");
    expect(w.find("[data-plan-promised-band]").exists()).toBe(true);
  });

  it("acima do plano: abre o diálogo de sempre com o total já escrito", async () => {
    // As linhas chegam cruas, como o `useFetch` entrega (o `planRow` as guarda num
    // proxy): a conta que escreve o total não pode depender de identidade de objeto.
    const rawRows = shallowRef<ProductionMatrixRowProjection[]>([]);
    vi.stubGlobal("useProductionBoard", () => ({
      board: ref({
        access: FULL_ACCESS,
        base_recipes: [],
        selected_date: "2026-07-06",
        selected_position_ref: "",
        default_position_pk: 7,
        positions: [{ pk: 7, ref: "forno", name: "Forno", is_default: true }],
      }),
      rows: rawRows,
      counts: ref(null),
      selectedDate: ref("2026-07-06"),
      pending: ref(false),
      error: ref(null),
      refresh: boardRefresh,
      isBusy: () => false,
      plan: planSpy,
      start: startSpy,
    }));
    rawRows.value = [
      promisedRow(
        {
          planned_qty: "12",
          planned_orders: [wo({ pk: 9, ref: "WO-009", status: "planned", planned_qty: "12" })],
        },
        "12",
        "15",
      ),
    ];
    const w = mountGrid("plan");
    const action = w.get("[data-plan-promised-plan]");
    expect(action.text()).toBe("Planejar mais 3");
    await action.trigger("click");
    await flushPromises();

    expect(planSpy).not.toHaveBeenCalled();
    const qty = w.findAll("input").find((input) => (input.element as HTMLInputElement).value === "15");
    expect(qty).toBeDefined();
    // Vindo do "Planejar mais", o diálogo diz o planejado e o encomendado, sem o código do lote.
    expect(w.text()).toContain("Planejado: 12. Encomendado: 15.");
    expect(w.text()).not.toContain("#WO-");
  });

  // Coordenação, 28/11: com o lote do dia já aberto, não há o que crescer (o `adjust`
  // só aceita lote planejado, e um lote novo passaria da massa batida, #3681). A faixa
  // diz o fato e quem fala com o cliente, sem "Planejar mais".
  it("acima do plano com o lote já em produção: diz que está em produção e não oferece Planejar mais", async () => {
    boardRows.value = [
      promisedRow(
        {
          started_qty: "42",
          started_orders: [wo({ pk: 9, ref: "WO-009", status: "started", planned_qty: "42", started_qty: "42" })],
        },
        "42",
        "60",
      ),
    ];
    const w = mountGrid("plan");
    const item = w.get('[data-plan-promised-item][data-sku="CRO"]');
    expect(item.get("[data-plan-promised-text]").text().replace(/\s+/g, " ")).toBe(
      "Encomendado acima do plano: Croissant 18",
    );
    expect(item.get("[data-plan-promised-locked]").text()).toBe(
      "Lote já em produção. A encomenda aparece como Promessa em risco no Gestor.",
    );
    expect(item.find("[data-plan-promised-plan]").exists()).toBe(false);
    expect(item.text()).not.toMatch(/Planejar mais|recusar/i);
    // "Ver encomendas" segue: a Produção sabe quem espera.
    expect(item.find("[data-plan-promised-orders]").exists()).toBe(true);
    expect(planSpy).not.toHaveBeenCalled();
  });

  it("sem quem planeje à mão, a faixa avisa e não planeja", () => {
    stubBoardAccess({ ...FULL_ACCESS, can_edit_planned: false });
    boardRows.value = [promisedRow()];
    const w = mountGrid("plan");
    expect(w.find("[data-plan-promised-band]").exists()).toBe(true);
    expect(w.find("[data-plan-promised-plan]").exists()).toBe(false);
  });

  it("o vazio da Produção diz o que espera e vai ao Planejamento desta data (P1-30)", () => {
    boardRows.value = [promisedRow()];
    const w = mountGrid("open");

    expect(w.get("[data-screen-description]").text()).toBe("Encomendado sem lote: Croissant 12.");
    const shortcut = w
      .findAllComponents({ name: "NuxtButton" })
      .find((button) => button.attributes("data-open-empty-plan") !== undefined)!;
    expect(shortcut.props("to")).toEqual({ path: "/plan", query: { date: "2026-07-06" } });
  });
});

// #3676 (P2-03, P2-12): a quantidade diz a unidade do lote, sem "×" e sem "un." cravado.
describe("ProductionStageGrid — as palavras da quantidade (#3676)", () => {
  const success = () =>
    (globalThis as unknown as { useSonner: { success: ReturnType<typeof vi.fn> } }).useSonner.success;

  it("planejar diz Planejado: produto, quantidade com a unidade", async () => {
    boardRows.value = [row({ suggestion })];
    const w = mountGrid("plan");
    await w.find("[data-plan-inline]").trigger("click");
    await flushPromises();
    expect(success()).toHaveBeenCalledWith("Planejado: Pão, 8\u00a0un.");
  });

  it("confirmar o previsto diz Em produção: produto, quantidade com a unidade (kg)", async () => {
    boardRows.value = [
      row({
        recipe_name: "Massa mãe",
        output_unit: "kg",
        planned_qty: "1.5",
        planned_orders: [wo({ status: "planned", planned_qty: "1.5" })],
      }),
    ];
    const w = mountGrid();
    await w.find('button[aria-label="Confirmar Massa mãe"]').trigger("click");
    const input = w.find('input[aria-label="Quantidade prevista"]');
    await input.setValue("1,5");
    await input.trigger("keydown", { key: "Enter" });
    await flushPromises();
    expect(success()).toHaveBeenCalledWith("Em produção: Massa mãe, 1,5\u00a0kg");
  });

  it("abrir assim mesmo diz a quantidade com a unidade, sem ×", async () => {
    startSpy
      .mockResolvedValueOnce({
        ok: false,
        shortage: {
          code: "material_shortage",
          stage: "start",
          work_order_ref: "WO-001",
          idempotency_key: "k",
          possibilities: [{ kind: "confirm", label: "Abrir assim mesmo", enabled: true, proof: "aviso", href: "" }],
          missing: [],
          authorizers: [],
        },
      })
      .mockResolvedValueOnce({ ok: true });
    boardRows.value = [row({ planned_qty: "10", planned_orders: [wo({ status: "planned" })] })];
    const w = mount(ProductionStageGrid, {
      props: { stage: "open", title: "Produção" },
      global: { stubs: { ...stubs, ShortageDialog: false }, components: { ShortageDialog } },
    });
    await w.find('button[aria-label="Confirmar Pão"]').trigger("click");
    const input = w.find('input[aria-label="Quantidade prevista"]');
    await input.setValue("10");
    await input.trigger("keydown", { key: "Enter" });
    await flushPromises();
    await w.get("[data-shortage-open-anyway]").trigger("click");
    await flushPromises();
    expect(success()).toHaveBeenLastCalledWith("Em produção: Pão, 10\u00a0un.");
  });

  it("a recusa da abertura leva ao diálogo a unidade da linha", async () => {
    startSpy.mockResolvedValueOnce({
      ok: false,
      shortage: {
        code: "order_shortage",
        work_order_ref: "WO-001",
        idempotency_key: "k",
        possibilities: [{ kind: "retry", label: "Revisar quantidade", enabled: true, proof: "", href: "" }],
        required: "2",
        requested: "1.5",
        order_refs: ["ORD-1"],
        orders: [{ ref: "ORD-1", qty: "2" }],
      },
    });
    boardRows.value = [
      row({
        recipe_name: "Massa mãe",
        output_unit: "kg",
        planned_qty: "2",
        planned_orders: [wo({ status: "planned", planned_qty: "2" })],
      }),
    ];
    const w = mount(ProductionStageGrid, {
      props: { stage: "open", title: "Produção" },
      global: { stubs: { ...stubs, ShortageDialog: false }, components: { ShortageDialog } },
    });
    await w.find('button[aria-label="Confirmar Massa mãe"]').trigger("click");
    const input = w.find('input[aria-label="Quantidade prevista"]');
    await input.setValue("1,5");
    await input.trigger("keydown", { key: "Enter" });
    await flushPromises();
    expect(w.findComponent(ShortageDialog).props("unit")).toBe("kg");
  });

  it("os diálogos de ajuste e de cancelamento dizem a unidade do lote", () => {
    const kgRow = row({
      output_unit: "kg",
      planned_qty: "3",
      planned_orders: [
        wo({ pk: 1, ref: "WO-001", status: "planned", planned_qty: "1.5", started_qty: "" }),
        wo({ pk: 2, ref: "WO-002", status: "planned", planned_qty: "1.5", started_qty: "" }),
      ],
    });
    const adjust = mount(PlanAdjustDialog, {
      props: {
        row: kgRow,
        title: "Ajustar planejado",
        description: "",
        mode: "adjust",
        selectedOrder: null,
        source: "manual",
        outsized: null,
        needsDoubleCheck: false,
        submitting: false,
        qtyValid: true,
        actionAllowed: true,
        removes: false,
        qty: "",
        removeReason: "",
      },
      global: { stubs },
    });
    expect(adjust.text()).toContain("1,5\u00a0kg");
    expect(adjust.text()).not.toContain("un.");

    const cancel = mount(LotCancelDialog, {
      props: {
        row: kgRow,
        title: "Lote",
        description: "",
        orders: kgRow.planned_orders,
        selectedOrder: null,
        voidConfirming: false,
        voidSubmitting: false,
        oldDoughAction: undefined,
        deviationAction: undefined,
        kdsCard: undefined,
        voidReason: "",
      },
      global: { stubs },
    });
    expect(cancel.text()).toContain("1,5\u00a0kg");
    expect(cancel.text()).not.toContain("un.");
  });
});
