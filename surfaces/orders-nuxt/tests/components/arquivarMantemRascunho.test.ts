// Arquivar e desarquivar valem na hora, com o painel do produto aberto. O que a pessoa
// digitou e ainda não salvou continua na tela (DEV-2026-2063).
import { flushPromises, mount } from "@vue/test-utils";
import * as vueuse from "@vueuse/core";
import * as vue from "vue";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import CatalogProductPanel from "../../app/components/CatalogProductPanel.vue";
import CatalogPage from "../../app/pages/catalog.vue";

const product = (sku: string, name: string) => ({
  sku, name, base_price_q: 500, unit: "un", is_active: true, is_published: true, is_sellable: true,
  keywords: [], allergens: [], dietary_info: [], social: { hashtags: [] }, fiscal: {}, roles: null,
});
let answer: (receipt: unknown) => void;
const setProductsActive = vi.fn(() => new Promise((resolve) => (answer = resolve)));

beforeEach(() => {
  const noop = () => vi.fn();
  const known: Record<string, unknown> = {
    matrix: vue.ref(null), errorMsg: vue.ref(""), pending: vue.ref(false), error: vue.ref(null), realtime: vue.ref("live"), readMetadata: vue.ref(null), bulkBusy: vue.ref(false),
    isBusy: () => false, detailKey: String, cellKey: String, productKey: String, productConflict: () => null, setProductsActive,
    fetchProductDetail: async (sku: string) => product(sku, sku === "A" ? "Pão A" : "Pão B"),
  };
  const globals: Record<string, unknown> = {
    ...vueuse, ...vue, useRoute: () => ({ query: {} }), useRouter: noop, useHead: vi.fn(), onBeforeRouteLeave: vi.fn(), useConfirm: () => async () => true, useScreen: () => ({}), useState: (_: string, init: () => unknown) => vue.ref(init()),
    useRuntimeConfig: () => ({ public: {} }), useDragReorder: () => ({}), useOperatorTableView: () => ({}), useIntersectionObserver: vi.fn(),
    useCatalogMatrix: () => new Proxy(known, { get: (all, key: string) => all[key] ?? vi.fn() }),
  };
  for (const [name, value] of Object.entries(globals)) vi.stubGlobal(name, value);
});
afterEach(() => void vi.unstubAllGlobals());

async function openPage() {
  const page = mount(CatalogPage, { global: { components: { CatalogProductPanel }, stubs: { NuxtSlideover: { template: "<div><slot name='actions' /><slot name='body' /><slot name='footer' /></div>" }, Icon: true, CatalogAiSuggest: true } } });
  const open = async (sku: string) => {
    await (page.vm as unknown as { openDetail: (row: { sku: string }) => Promise<void> }).openDetail({ sku });
    await flushPromises();
  };
  await open("A");
  const panel = page.getComponent(CatalogProductPanel);
  const answered = async (active: boolean) => {
    answer({ applied: [{ sku: "A", before_is_active: !active, changed: true }], conflicts: [], errors: [], undo_until: new Date(Date.now() + 60_000).toISOString(), server_now: new Date().toISOString() });
    await flushPromises();
  };
  return { panel, open, answered, name: () => panel.get<HTMLInputElement>('input[type="text"]') };
}

it("arquivar e desfazer mantêm o que se digitou", async () => {
  const { panel, answered, name } = await openPage();
  await name().setValue("Pão A integral");
  for (const [button, active] of [["[data-product-archive]", false], ["[data-product-archive-undo]", true]] as const) {
    await panel.get(button).trigger("click");
    await flushPromises();
    await answered(active);
    expect(name().element.value, `depois de ${button}`).toBe("Pão A integral");
    expect(panel.props("detail")?.is_active, "o estado muda na tela").toBe(active);
  }
});

it("a resposta que chega com outro produto aberto não troca o painel", async () => {
  const { panel, open, answered } = await openPage();
  await panel.get("[data-product-archive]").trigger("click");
  await flushPromises();
  await open("B");
  await answered(false);
  expect(panel.props("detail")).toMatchObject({ sku: "B", is_active: true });
  expect(panel.props("archiveUndo"), "o Desfazer é do outro produto").toBeNull();
});
