import { computed, defineComponent, h, nextTick, onBeforeUnmount, reactive, ref, watch } from "vue";
import { enableAutoUnmount, flushPromises, mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { nuxtUiStubs } from "../support/nuxtUiStubs";
import RecipeHeader from "../../app/components/RecipeHeader.vue";
import RecipeListPage from "../../app/pages/recipes/index.vue";
import RecipeDetailPage from "../../app/pages/recipes/[ref]/index.vue";
import RecipeEditPage from "../../app/pages/recipes/[ref]/edit.vue";
import RecipeDuplicatePanel from "../../app/components/RecipeDuplicatePanel.vue";
import RecipeExecutionFormPanel from "../../app/components/RecipeExecutionFormPanel.vue";
import type { RecipeEntryCardProjection } from "../../app/types/recipeBook";

// As telas de receitas sem o runtime Nuxt: os composables viram dados de teste, as peças
// Nuxt UI viram os stubs da suíte e as do kit (cabeçalho, busca, trilha) viram stubs
// locais que mostram o que importa aqui: o `#status` do cabeçalho e as props da trilha.

const remember = vi.fn();
const replace = vi.fn();
const navigate = vi.fn();
let routeQuery: Record<string, string> = {};
let routeParams: Record<string, string> = {};

const OperatorPageHeaderStub = defineComponent({
  name: "OperatorPageHeader",
  props: { title: String, eyebrow: String },
  setup(props, { slots }) {
    return () =>
      h("header", [
        slots.lead?.(),
        h("h1", props.title),
        h("div", { "data-header-status": "" }, slots.status?.()),
        slots.search?.(),
        slots.actions?.(),
        slots["filters-primary"]?.(),
        slots["filter-panel"]?.(),
        slots.filters?.(),
        slots["filters-end"]?.(),
      ]);
  },
});

const OperatorRecordNavStub = defineComponent({
  name: "OperatorRecordNav",
  props: {
    trail: String,
    current: String,
    to: Function,
    previousLabel: String,
    nextLabel: String,
  },
  setup(props) {
    return () => h("nav", { "data-record-nav": props.trail }, `${props.previousLabel} | ${props.nextLabel}`);
  },
});

const OperatorQuickFiltersStub = defineComponent({
  name: "OperatorQuickFilters",
  props: { modelValue: Array, items: Array },
  emits: ["update:modelValue"],
  setup(props, { emit }) {
    return () => h("div", { role: "toolbar" }, (props.items as { key: string; label: string }[]).map((item) =>
      h("button", {
        "data-quick-filter-item": item.key,
        "aria-pressed": (props.modelValue as string[]).includes(item.key),
        onClick: () => emit("update:modelValue", [...(props.modelValue as string[]), item.key]),
      }, item.label),
    ));
  },
});

const OperatorScreenStateStub = defineComponent({
  name: "OperatorScreenState",
  props: { state: String, title: String },
  setup(props, { slots }) {
    return () => h("section", { "data-screen-state": props.state }, [props.title, slots.actions?.()]);
  },
});

const OperatorFilterPanelStub = defineComponent({
  name: "OperatorFilterPanel",
  props: { dimensions: Array, modelValue: Object },
  emits: ["update:modelValue"],
  setup(props, { emit }) {
    return () => h("div", { "data-filter-panel": (props.dimensions as { id: string }[]).map((item) => item.id).join(",") }, [
      h("button", {
        "data-filter-archived": "",
        onClick: () => emit("update:modelValue", { ...(props.modelValue as object), archived: ["true"] }),
      }, "Incluir arquivadas"),
    ]);
  },
});

const OperatorMoreMenuStub = defineComponent({
  name: "OperatorMoreMenu",
  props: { items: Array, label: String },
  setup(props) {
    return () => h("div", [
      h("button", props.label || "Mais ações"),
      ...(props.items as { label: string; onSelect?: () => void }[]).map((item) =>
        h("button", { onClick: item.onSelect }, item.label),
      ),
    ]);
  },
});

const passthrough = (name: string) =>
  defineComponent({ name, setup: (_, { slots }) => () => h("div", { "data-stub": name }, slots.default?.()) });

const OperatorFormShellStub = defineComponent({
  name: "OperatorFormShell",
  props: { open: Boolean, saveDisabled: Boolean, saveDisabledReason: String },
  emits: ["save", "update:open"],
  setup(props, { emit, slots }) {
    return () => props.open
      ? h("section", { "data-form-shell": "", "data-disabled-reason": props.saveDisabledReason }, [
          slots.default?.(),
          h("button", { disabled: props.saveDisabled, onClick: () => emit("save") }, "Salvar"),
        ])
      : null;
  },
});

const stubs = {
  ...nuxtUiStubs,
  Icon: true,
  NuxtLink: { props: ["to"], template: "<a :href='to'><slot /></a>" },
  NuxtSelect: true,
  NuxtSelectMenu: true,
  NuxtPagination: true,
  NuxtCard: passthrough("NuxtCard"),
  OperatorPageHeader: OperatorPageHeaderStub,
  OperatorSuiteSearch: true,
  OperatorQuickFilters: OperatorQuickFiltersStub,
  OperatorFilterPanel: OperatorFilterPanelStub,
  OperatorScreenState: OperatorScreenStateStub,
  OperatorRecordNav: OperatorRecordNavStub,
  OperatorFormShell: OperatorFormShellStub,
  OperatorFormSection: passthrough("OperatorFormSection"),
  OperatorTable: true,
  OperatorMoreMenu: OperatorMoreMenuStub,
  // O cabeçalho é o de verdade: é ele que repassa o `#status` ao `OperatorPageHeader`.
  RecipeHeader,
  FormulaLens: true,
  RecipeVersionRating: true,
  RecipeExternalReferences: true,
};

function card(ref_: string, over: Partial<RecipeEntryCardProjection> = {}): RecipeEntryCardProjection {
  return {
    ref: ref_,
    name: `Receita ${ref_}`,
    kind: "bread",
    kind_label: "Pão",
    output_sku: `SKU-${ref_}`,
    output_name: "",
    current_version_number: 1,
    version_count: 1,
    hydration_display: "",
    rating_display: "",
    rating_count: 0,
    draft_count: 0,
    is_active: true,
    has_ficha: true,
    is_favorite: false,
    updated_at_display: "",
    ...over,
  } as RecipeEntryCardProjection;
}

const entries = ref<RecipeEntryCardProjection[]>([]);
const canEditRecipes = ref(true);

function installGlobals() {
  vi.stubGlobal("computed", computed);
  vi.stubGlobal("ref", ref);
  vi.stubGlobal("reactive", reactive);
  vi.stubGlobal("nextTick", nextTick);
  vi.stubGlobal("watch", watch);
  vi.stubGlobal("onBeforeUnmount", onBeforeUnmount);
  vi.stubGlobal("useHead", () => {});
  vi.stubGlobal("navigateTo", navigate);
  vi.stubGlobal("useRoute", () => ({ query: routeQuery, params: routeParams }));
  vi.stubGlobal("useRouter", () => ({ replace }));
  vi.stubGlobal("useSonner", { success: vi.fn(), error: vi.fn() });
  vi.stubGlobal("useRecordTrail", () => ({ trail: computed(() => null), remember, load: vi.fn() }));
  vi.stubGlobal("useRecipeBook", () => ({
    entries,
    kinds: computed(() => [
      { value: "bread", label: "Pão" },
      { value: "cream", label: "Creme" },
    ]),
    canEdit: computed(() => canEditRecipes.value),
    forbidden: computed(() => false),
    pending: ref(false),
    error: ref(null),
    refresh: vi.fn(),
    toggleFavorite: vi.fn(),
    isFavoriteBusy: () => false,
  }));
}

beforeEach(() => {
  remember.mockReset();
  replace.mockReset();
  navigate.mockReset();
  routeQuery = {};
  routeParams = {};
  entries.value = [];
  canEditRecipes.value = true;
  installGlobals();
});
afterEach(() => vi.unstubAllGlobals());
enableAutoUnmount(afterEach);

describe("Receitas: a lista grava a trilha que a receita percorre", () => {
  it("records the visible order with the list address and 'Receitas'", async () => {
    entries.value = [card("pao-a"), card("pao-b"), card("creme-c", { kind: "cream", kind_label: "Creme" })];
    mount(RecipeListPage, { global: { stubs } });
    await flushPromises();

    expect(remember).toHaveBeenLastCalledWith(["pao-a", "pao-b", "creme-c"], { from: "/recipes", label: "Receitas" });
  });

  it("keeps the cut: a kind filter narrows the trail and names it", async () => {
    routeQuery = { kind: "cream", q: "creme" };
    entries.value = [card("pao-a"), card("creme-c", { kind: "cream", kind_label: "Creme", name: "Creme de baunilha" })];
    mount(RecipeListPage, { global: { stubs } });
    await flushPromises();

    expect(remember).toHaveBeenLastCalledWith(["creme-c"], { from: "/recipes?q=creme&kind=cream", label: "Creme" });
  });

  it("follows the filters the operator toggles (favorites only)", async () => {
    entries.value = [card("pao-a", { is_favorite: true }), card("pao-b")];
    const wrapper = mount(RecipeListPage, { global: { stubs } });
    await flushPromises();

    const favorites = wrapper.find('[data-quick-filter-item="favorites"]');
    expect(favorites.exists()).toBe(true);
    await favorites.trigger("click");
    await nextTick();

    expect(remember).toHaveBeenLastCalledWith(["pao-a"], { from: "/recipes?favorites=1", label: "Favoritas" });
  });

  it("combines multiple quick filters without losing the active cut", async () => {
    entries.value = [
      card("nao-conferida", { is_favorite: true, review_status: "unreviewed" }),
      card("conferida", { is_favorite: true, review_status: "confirmed" }),
    ];
    const wrapper = mount(RecipeListPage, { global: { stubs } });
    await flushPromises();

    // KISS (28/11): dois recortes à vista; Sem SKU e Com rascunho moram no painel.
    expect(wrapper.findAll("[data-quick-filter-item]").map((item) => item.attributes("data-quick-filter-item"))).toEqual([
      "favorites",
      "unreviewed",
    ]);
    expect(wrapper.find("[data-recipe-review-pass]").exists()).toBe(false);
    await wrapper.find('[data-quick-filter-item="favorites"]').trigger("click");
    await wrapper.find('[data-quick-filter-item="unreviewed"]').trigger("click");
    await nextTick();

    expect(remember).toHaveBeenLastCalledWith(["nao-conferida"], {
      from: "/recipes?favorites=1&unreviewed=1",
      label: "Favoritas",
    });
    // A passada uma a uma é o mesmo conjunto: aparece só com o recorte ligado.
    expect(wrapper.get("[data-recipe-review-pass]").attributes("href")).toBe("/recipes/review");
  });

  it("the star is a pressed-state toggle button, not a native control in the card link", async () => {
    entries.value = [card("pao-a", { is_favorite: true })];
    const wrapper = mount(RecipeListPage, { global: { stubs } });
    await flushPromises();

    const star = wrapper.find('button[aria-pressed="true"]');
    expect(star.exists()).toBe(true);
    expect(star.attributes("aria-label")).toContain("Receita pao-a");
    expect(star.element.closest("a")).toBeNull();
  });

  it("offers an explicit edit route outside the card link", async () => {
    entries.value = [card("pao-a")];
    const wrapper = mount(RecipeListPage, { global: { stubs } });
    await flushPromises();

    const edit = wrapper.findAll("a").find((link) => link.text() === "Editar");
    expect(edit?.attributes("href")).toBe("/recipes/pao-a/edit");
    expect(edit?.attributes("aria-label")).toBe("Editar Receita pao-a");
    expect(edit?.element.parentElement?.closest("a")).toBeNull();
  });

  it("does not offer editing without permission or for an archived recipe", async () => {
    entries.value = [card("arquivada", { is_active: false })];
    let wrapper = mount(RecipeListPage, { global: { stubs } });
    await flushPromises();
    expect(wrapper.findAll("a").some((link) => link.text() === "Editar")).toBe(false);

    wrapper.unmount();
    entries.value = [card("ativa")];
    canEditRecipes.value = false;
    wrapper = mount(RecipeListPage, { global: { stubs } });
    await flushPromises();
    expect(wrapper.findAll("a").some((link) => link.text() === "Editar")).toBe(false);
  });

  it("uses the suite filter panel and screen state instead of parallel list controls", async () => {
    const wrapper = mount(RecipeListPage, { global: { stubs } });
    await flushPromises();

    expect(wrapper.find("[data-filter-panel='kind,mode,without_sku,with_draft,archived']").exists()).toBe(true);
    expect(wrapper.find('[data-screen-state="empty"]').text()).toContain("Nenhuma receita cadastrada");
    expect(wrapper.findAll('[role="checkbox"]')).toHaveLength(0);
  });

  it("treats archived as an active filter when the list is empty", async () => {
    const wrapper = mount(RecipeListPage, { global: { stubs } });
    await flushPromises();

    await wrapper.find("[data-filter-archived]").trigger("click");
    await nextTick();

    expect(wrapper.find('[data-screen-state="empty"]').text()).toContain("corresponde aos filtros");
    expect(remember).toHaveBeenLastCalledWith([], { from: "/recipes?archived=1", label: "Receitas" });
  });
});

describe("Receita: anterior e próxima no cabeçalho", () => {
  function installEntry(over: Record<string, unknown> = {}, canEdit = true, versionOver: Record<string, unknown> = {}) {
    const version = {
      id: 1,
      number: 1,
      status: "draft",
      status_label: "Rascunho",
      label: "",
      yield_display: "",
      lens: { ingredients: [] },
      steps: [],
      notes: "",
      revision: "2026-10-14T02:03:04+00:00",
      execution: {
        exists: false,
        max_started_minutes: null,
        capacity_per_day: "",
        requires_batch_tracking: false,
        shelf_life_days: null,
        shelf_life_reviewed: false,
        shelf_life_reviewed_by: "",
        shelf_life_reviewed_at_display: "",
        production_lifecycle: "",
        lifecycle_options: [],
        revision: "",
      },
      source_label: "Manual",
      published_at_display: "",
      created_at_display: "",
      created_by: "",
      formula: {},
      yield_quantity: "1",
      yield_unit: "kg",
      ...versionOver,
    };
    const entry = ref({
      ref: "pao-b",
      name: "Pão B",
      kind: "bread",
      kind_label: "Pão",
      output_sku: "",
      output_name: "",
      ficha_ref: "",
      is_active: true,
      is_favorite: false,
      notes: "",
      current_version_number: null,
      rating_criteria: [],
      ratings: [],
      external_references: [],
      ...over,
    });
    const bringSheetInUse = vi.fn(async () => ({ ok: true }));
    vi.stubGlobal("useRecipeEntry", () => ({
      entry,
      canEdit: computed(() => canEdit),
      versions: computed(() => [version]),
      currentVersion: computed(() => entry.value.current_version_number === version.number ? version : null),
      versionByNumber: () => null,
      notFound: computed(() => false),
      forbidden: computed(() => false),
      pending: ref(false),
      error: ref(null),
      refresh: vi.fn(),
      busy: ref(false),
      patchEntry: vi.fn(async () => ({ ok: true })),
      saveExecution: vi.fn(async () => ({ ok: true })),
      duplicate: vi.fn(async () => ({ ok: true })),
      createVersion: vi.fn(),
      publish: vi.fn(),
      bringSheetInUse,
      saveReferences: vi.fn(),
      rateVersion: vi.fn(),
      toggleFavorite: vi.fn(),
      favoriteBusy: ref(false),
    }));
    vi.stubGlobal("useRecipeCompare", () => ({
      rows: computed(() => []),
      metrics: computed(() => []),
      ready: computed(() => false),
      pending: ref(false),
      error: ref(null),
    }));
    return { bringSheetInUse };
  }

  it("avisa quem só lê que a versão em uso ainda precisa de conferência", async () => {
    routeParams = { ref: "pao-b" };
    installEntry({ current_version_number: 1 }, false, {
      status: "published", review_status: "pending", review_label: "Não conferida",
    });
    const wrapper = mount(RecipeDetailPage, { global: { stubs } });
    await flushPromises();

    const warning = wrapper.findAll('[role="alert"]').find((item) => item.text().includes("Conferência pendente"));
    expect(warning?.text()).toContain("Peça ao responsável para conferir ingredientes, rendimento e modo de preparo antes de usar.");
    expect(warning?.findAll("button")).toHaveLength(0);
  });

  it.each([
    [true, "Traga a ficha em uso para uma versão nova. A ficha não muda.", 1],
    [false, "Peça ao responsável para trazer a ficha em uso para esta tela.", 0],
  ])("a ficha em uso diferente da versão avisa, e só quem edita resolve (can_edit %s)", async (canEdit, next, buttons) => {
    routeParams = { ref: "pao-b" };
    const notice = "A ficha que a produção usa foi alterada fora desta tela. A versão 1 não mostra a alteração.";
    const { bringSheetInUse } = installEntry({ sheet_notice: notice }, canEdit);
    const wrapper = mount(RecipeDetailPage, { global: { stubs } });
    await flushPromises();

    const warning = wrapper.findAll('[role="alert"]').find((item) => item.text().includes(notice));
    expect(warning?.text()).toContain(next);
    expect(warning?.findAll("button")).toHaveLength(buttons);
    if (buttons) await warning!.find("button").trigger("click");
    expect(bringSheetInUse).toHaveBeenCalledTimes(buttons);
  });

  it("reads the batches each version made: the timeline line and the card of the selected one (#2387)", async () => {
    routeParams = { ref: "pao-b" };
    const usageRow = {
      version_ref: "pao-b@1", version_number: 1, is_versioned: true, label: "Versão 1", batches: 12,
      batches_display: "12 lotes", planned_display: "", finished_display: "", loss_display: "", yield_pct: "96",
      yield_display: "96%", started_assumed_batches: 0, avg_loss: "", avg_loss_display: "", loss_pct_display: "",
      summary_display: "12 lotes; aproveitamento médio 96%",
      quality: [{ grade_ref: "a", label: "Primeira", quantity_display: "110", share_display: "92%" }],
    };
    installEntry(
      { current_version_number: 1, usage: { date_from: "", date_to: "", bake_loss_basis: "", caveats: [], versions: [usageRow], unversioned: null } },
      true,
      { status: "published", status_label: "Publicada" },
    );
    const wrapper = mount(RecipeDetailPage, { global: { stubs } });
    await flushPromises();

    expect(wrapper.find("[data-version-usage]").text()).toBe("12 lotes · aproveitamento 96%");
    const card = wrapper.find("[data-version-batches]");
    expect(card.text()).toContain("Lotes da versão 1");
    expect(card.text()).toContain("12 lotes; aproveitamento médio 96%.");
    expect(card.text()).toContain("Primeira: 110 (92%)");
  });

  it("a version that never baked says so, without a usage line", async () => {
    routeParams = { ref: "pao-b" };
    installEntry();
    const wrapper = mount(RecipeDetailPage, { global: { stubs } });
    await flushPromises();

    expect(wrapper.find("[data-version-usage]").exists()).toBe(false);
    expect(wrapper.find("[data-version-batches]").text()).toContain("Nenhum lote finalizado com esta versão.");
  });

  it("puts OperatorRecordNav in the header status with the recipe trail and recipe addresses", async () => {
    routeParams = { ref: "pao-b" };
    installEntry();
    const wrapper = mount(RecipeDetailPage, { global: { stubs } });
    await flushPromises();

    const nav = wrapper.findComponent(OperatorRecordNavStub);
    expect(nav.exists()).toBe(true);
    expect(nav.element.closest("[data-header-status]")).not.toBeNull();
    expect(nav.props("trail")).toBe("production-recipes");
    expect(nav.props("current")).toBe("pao-b");
    expect((nav.props("to") as (id: string) => string)("pao-c")).toBe("/recipes/pao-c");
    expect(nav.text()).toBe("Receita anterior | Próxima receita");
  });

  it("offers one direct Editar action in the detail header", async () => {
    routeParams = { ref: "pao-b" };
    installEntry();
    const wrapper = mount(RecipeDetailPage, { global: { stubs } });
    await flushPromises();

    const edit = wrapper.findAll("a").find((link) => link.text() === "Editar");
    expect(edit?.attributes("href")).toBe("/recipes/pao-b/edit");
    expect(wrapper.text()).not.toContain("Editar rascunho");
    expect(wrapper.text()).not.toContain("Nova versão");
  });

  it("does not offer editing without permission or for an archived recipe", async () => {
    routeParams = { ref: "pao-b" };
    installEntry({}, false);
    let wrapper = mount(RecipeDetailPage, { global: { stubs } });
    await flushPromises();
    expect(wrapper.findAll("a").some((link) => link.text() === "Editar")).toBe(false);

    wrapper.unmount();
    installEntry({ is_active: false });
    wrapper = mount(RecipeDetailPage, { global: { stubs } });
    await flushPromises();
    expect(wrapper.findAll("a").some((link) => link.text() === "Editar")).toBe(false);
  });

  it("publishing without SKU says why and leads to the fix", async () => {
    routeParams = { ref: "pao-b" };
    installEntry();
    const wrapper = mount(RecipeDetailPage, { global: { stubs } });
    await flushPromises();

    const publish = wrapper.findAll("button").find((button) => button.text() === "Publicar");
    await publish!.trigger("click");
    await nextTick();

    const dialog = wrapper.find('[data-overlay="NuxtModal"]');
    expect(dialog.text()).toContain("Associe um SKU antes de publicar.");
    const fix = dialog.findAll("button").find((button) => button.text() === "Associar SKU");
    await fix!.trigger("click");
    await nextTick();

    expect(wrapper.find('[data-overlay="NuxtModal"]').exists()).toBe(false);
    expect(navigate).toHaveBeenCalledWith("/recipes/pao-b/edit");
  });

  it("an empty formula does not publish, and the header seal says only the version (PROD-02, PROD-14)", async () => {
    routeParams = { ref: "pao-b" };
    installEntry({ output_sku: "PAO-B" });
    const wrapper = mount(RecipeDetailPage, { global: { stubs } });
    await flushPromises();

    expect(wrapper.findComponent(OperatorPageHeaderStub).props("eyebrow")).toBe("Receitas · Versão 1");
    await wrapper.findAll("button").find((button) => button.text() === "Publicar")!.trigger("click");
    await nextTick();

    const dialog = wrapper.find('[data-overlay="NuxtModal"]');
    expect(dialog.text()).toContain("Adicione ao menos um ingrediente antes de publicar.");
    const confirm = dialog.findAll("button").filter((button) => button.text() === "Publicar").at(-1);
    expect(confirm?.attributes("disabled")).toBeDefined();
  });

  it("shows the archived state and names the return gesture Desarquivar", async () => {
    routeParams = { ref: "pao-b" };
    installEntry({ is_active: false });
    const wrapper = mount(RecipeDetailPage, { global: { stubs } });
    await flushPromises();

    expect(wrapper.text()).toContain("Arquivada");
    const unarchive = wrapper.findAll("button").find((button) => button.text() === "Desarquivar receita");
    expect(unarchive).toBeTruthy();
    await unarchive!.trigger("click");
    await nextTick();

    const dialog = wrapper.find('[data-overlay="NuxtModal"]');
    expect(dialog.text()).toContain("Desarquivar a receita");
    expect(dialog.text()).toContain("Ela volta à lista de receitas e pode receber versões de novo.");
  });
});

describe("Receitas: cadastros turbinados", () => {
  it("duplicates from the served revision and normalizes the new SKU", async () => {
    const source = {
      ref: "pao-b",
      name: "Pão B",
      revision: "2026-10-14T02:03:04+00:00",
      current_version_number: 3,
    } as never;
    const wrapper = mount(RecipeDuplicatePanel, {
      props: { open: true, source },
      global: { stubs },
    });
    await nextTick();
    const inputs = wrapper.findAll("input");
    expect(inputs[0].element.value).toBe("Pão B (cópia)");
    await inputs[2].setValue("sku-novo");
    await wrapper.findAll("button").find((button) => button.text() === "Salvar")!.trigger("click");

    expect(wrapper.emitted("save")?.[0]?.[0]).toEqual({
      name: "Pão B (cópia)",
      outputSku: "SKU-NOVO",
      expectedRevision: "2026-10-14T02:03:04+00:00",
    });
  });

  it("requires a fresh shelf-life review after the number changes", async () => {
    const execution = {
      exists: true,
      max_started_minutes: 90,
      capacity_per_day: "24",
      requires_batch_tracking: true,
      shelf_life_days: 3,
      shelf_life_reviewed: true,
      shelf_life_reviewed_by: "Pablo",
      shelf_life_reviewed_at_display: "hoje",
      production_lifecycle: "standard",
      lifecycle_options: [],
      revision: "2026-10-14T02:03:04+00:00",
    };
    const wrapper = mount(RecipeExecutionFormPanel, {
      props: { execution },
      global: { stubs },
    });
    await nextTick();
    const inputs = wrapper.findAll("input");
    expect(wrapper.find('[role="checkbox"][aria-label="Prazo revisado pelo responsável"]').attributes("aria-checked")).toBe("true");
    await inputs[2].setValue("4");
    await nextTick();
    expect(wrapper.find('[role="checkbox"][aria-label="Prazo revisado pelo responsável"]').attributes("aria-checked")).toBe("false");
    await wrapper.find("form").trigger("submit");

    expect(wrapper.emitted("save")?.[0]?.[0]).toMatchObject({
      shelfLifeDays: 4,
      shelfLifeReviewed: false,
      expectedRevision: "2026-10-14T02:03:04+00:00",
    });
  });

  it("blocks fractional shelf life before it reaches the server", async () => {
    const execution = {
      exists: true,
      max_started_minutes: null,
      capacity_per_day: "",
      requires_batch_tracking: false,
      shelf_life_days: null,
      shelf_life_reviewed: false,
      shelf_life_reviewed_by: "",
      shelf_life_reviewed_at_display: "",
      production_lifecycle: "",
      lifecycle_options: [],
      revision: "rev-1",
    };
    const wrapper = mount(RecipeExecutionFormPanel, {
      props: { execution },
      global: { stubs },
    });
    await nextTick();
    await wrapper.findAll("input")[2].setValue("1.5");
    await nextTick();

    const saveButton = wrapper.findAll("button").find((button) => button.text() === "Salvar configuração")!;
    expect(saveButton.attributes("disabled")).toBeDefined();
    expect(wrapper.text()).toContain("número inteiro");
  });
});

describe("Receitas: achados do beta de 05/11/2026", () => {
  it("the list says a published recipe left production because another one uses the SKU (PROD-06)", async () => {
    entries.value = [
      card("pao-joyce-2", { has_ficha: false, ficha_status: "replaced", ficha_status_label: "Fora da produção", ficha_status_detail: "Pão Joyce usa este SKU" } as Partial<RecipeEntryCardProjection>),
      card("pao-joyce", { has_ficha: true, ficha_status: "in_use", ficha_status_label: "", ficha_status_detail: "" } as Partial<RecipeEntryCardProjection>),
    ];
    const wrapper = mount(RecipeListPage, { global: { stubs } });
    await flushPromises();

    expect(wrapper.text()).toContain("Fora da produção");
    // Frase não vai dentro do selo (o selo sai em iniciais maiúsculas): fica ao lado.
    expect(wrapper.find("[data-recipe-ficha-detail]").text()).toBe("Pão Joyce usa este SKU");
    expect(wrapper.text()).not.toContain("Ainda não publicada");
  });

  const servedFormula = { anchor: { kind: "flour" }, basis_g: null, ingredients: [] };
  const published = {
    id: 1,
    number: 1,
    status: "published",
    revision: "rev-1",
    formula: servedFormula,
    yield_quantity: "1500",
    yield_unit: "g",
    steps: [],
    notes: "",
    label: "",
    origin: null,
    lens: { ingredients: [] },
  };

  function installEditor(over: Record<string, unknown> = {}) {
    const entry = ref({
      ref: "pao-b",
      name: "Pão Beta MG Joyce",
      kind: "bread",
      output_sku: "PAO-B",
      notes: "",
      is_active: true,
      revision: "rev-entry",
      versions: [published] as Record<string, unknown>[],
      ...over,
    });
    const createVersion = vi.fn(async () => ({ ok: true, version: { number: 2, status: "draft" } }));
    const updateDraft = vi.fn(async () => ({ ok: true }));
    vi.stubGlobal("useRecipeEntry", () => ({
      entry,
      canEdit: computed(() => true),
      latestDraft: computed(() => entry.value.versions.find((version) => version.status === "draft") ?? null),
      versionByNumber: (number: number | null) => entry.value.versions.find((version) => version.number === number) ?? null,
      notFound: computed(() => false),
      forbidden: computed(() => false),
      pending: ref(false),
      error: ref(null),
      refresh: vi.fn(),
      busy: ref(false),
      patchEntry: vi.fn(async () => ({ ok: true })),
      saveExecution: vi.fn(async () => ({ ok: true })),
      createVersion,
      updateDraft,
      publish: vi.fn(async () => ({ ok: true })),
    }));
    vi.stubGlobal("useFormulaLens", () => ({
      lens: ref(null),
      pending: ref(false),
      error: ref(null),
      standardizing: ref(false),
      standardize: vi.fn(),
    }));
    vi.stubGlobal("useNextFocus", () => {});
    vi.stubGlobal("useTouchPointer", () => ref(false));
    vi.stubGlobal("useConfirm", () => vi.fn(async () => true));
    vi.stubGlobal("onBeforeRouteLeave", () => {});
    vi.stubGlobal("onMounted", () => {});
    return { createVersion, updateDraft };
  }

  const editorStubs = {
    ...stubs,
    NuxtInputNumber: true,
    NuxtSelectMenu: true,
    IngredientPicker: true,
    OperatorActionBar: true,
    OperatorFieldRow: true,
    RecipeExecutionFormPanel: true,
    NuxtCard: passthrough("NuxtCard"),
  };

  it("opening the editor writes nothing: the draft is born on the first save (PROD-10)", async () => {
    routeParams = { ref: "pao-b" };
    const { createVersion } = installEditor();
    const wrapper = mount(RecipeEditPage, { global: { stubs: editorStubs } });
    await flushPromises();

    expect(createVersion).not.toHaveBeenCalled();
    expect(navigate).not.toHaveBeenCalled();
    expect(wrapper.text()).not.toContain("Preparando edição");

    await wrapper.find('button[aria-label="Salvar rascunho"]').trigger("click");
    await flushPromises();

    expect(createVersion).toHaveBeenCalledTimes(1);
    expect(createVersion).toHaveBeenCalledWith(
      expect.objectContaining({ from_version: 1, yield_quantity: "1500", yield_unit: "g", expectedRevision: "rev-entry" }),
    );
    expect(navigate).toHaveBeenCalledWith("/recipes/pao-b/edit?v=2", { replace: true });
  });

  it("a new version opens in the unit the product is sold in, and asks how many pieces it yields", async () => {
    const ask = "Este produto é vendido por peça. Diga quantas peças a receita rende.";
    routeParams = { ref: "pao-b" };
    const ingredient = { ref: "i1", sku: "MASSA", name: "Massa", role: "other", quantity: { kind: "fixed", target: 280, minimum: 280, maximum: 280, unit: "g" } };
    const wrong = { ...published, formula: { ...servedFormula, ingredients: [ingredient] }, yield_quantity: "280" };
    const { createVersion } = installEditor({ versions: [wrong], output_unit: "un", output_unit_ask: ask });
    const wrapper = mount(RecipeEditPage, { global: { stubs: editorStubs } });
    await flushPromises();

    expect(wrapper.find("[data-yield-ask]").text()).toBe(ask);
    const publish = wrapper.find('button[aria-label="Salvar e publicar"]');
    expect(publish.attributes("disabled")).toBeDefined();
    expect(publish.attributes("title")).toBe(ask);
    // 280 g não vira 280 peças: a unidade é a da venda e a quantidade espera a pessoa.
    await wrapper.find('button[aria-label="Salvar rascunho"]').trigger("click");
    await flushPromises();
    expect(createVersion).toHaveBeenCalledWith(expect.objectContaining({ yield_unit: "un", yield_quantity: "" }));
  });

  it.each([["un", ""], ["", "Corrija a unidade dele no Catálogo."]])("with the sale unit %j, the screen says %j", async (unit, says) => {
    routeParams = { ref: "pao-b" };
    installEditor({ versions: [{ ...published, yield_quantity: "12", yield_unit: "un" }], output_unit: unit, output_unit_ask: says || "não devia aparecer" });
    const wrapper = mount(RecipeEditPage, { global: { stubs: editorStubs } });
    await flushPromises();

    expect(wrapper.find("[data-yield-ask]").exists()).toBe(Boolean(says));
  });

  it("an existing draft is reopened, not duplicated", async () => {
    routeParams = { ref: "pao-b" };
    const { createVersion } = installEditor({ versions: [{ ...published, number: 2, status: "draft", revision: "rev-2" }, published] });
    mount(RecipeEditPage, { global: { stubs: editorStubs } });
    await flushPromises();

    expect(createVersion).not.toHaveBeenCalled();
    expect(navigate).toHaveBeenCalledWith("/recipes/pao-b/edit?v=2", { replace: true });
  });

  it("the header carries the recipe name and a short seal, and publishing waits for an ingredient (PROD-11, PROD-02)", async () => {
    routeParams = { ref: "pao-b" };
    installEditor();
    const wrapper = mount(RecipeEditPage, { global: { stubs: editorStubs } });
    await flushPromises();

    const header = wrapper.findComponent(OperatorPageHeaderStub);
    expect(header.props("title")).toBe("Pão Beta MG Joyce");
    expect(header.props("eyebrow")).toBe("Receitas · Nova versão");
    const publish = wrapper.find('button[aria-label="Salvar e publicar"]');
    expect(publish.attributes("disabled")).toBeDefined();
    expect(publish.attributes("title")).toBe("Adicione ao menos um ingrediente antes de publicar.");
  });

  it("an archived recipe does not open an editor", async () => {
    routeParams = { ref: "pao-b" };
    const { createVersion } = installEditor({ is_active: false });
    const wrapper = mount(RecipeEditPage, { global: { stubs: editorStubs } });
    await flushPromises();

    expect(wrapper.find("[data-editor-archived]").exists()).toBe(true);
    expect(wrapper.find('button[aria-label="Salvar rascunho"]').exists()).toBe(false);
    expect(createVersion).not.toHaveBeenCalled();
  });
});
