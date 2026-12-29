// A lista relida do servidor traz as mesmas linhas em objetos novos: o que a pessoa marcou
// para arquivar continua marcado (DEV-2026-2053).
import { computed, defineComponent, h, reactive, ref, watch } from "vue";
import { mount } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vitest";

import SuppliersPage from "../../app/pages/base/suppliers.vue";

afterEach(() => vi.unstubAllGlobals());

describe("seleção de fornecedores", () => {
  const TableStub = defineComponent({
    name: "OperatorTable",
    props: { rowSelection: Object },
    emits: ["update:rowSelection"],
    setup: () => () => h("div"),
  });
  const toRows = (refs: string[]) => refs.map((id) => ({ supplier: { ref: id, displayName: id }, materialsCovered: 0, preferredCount: 0 }));

  it("recarregar as mesmas linhas mantém o que foi marcado; outra página desmarca", async () => {
    for (const [name, value] of Object.entries({ computed, ref, reactive, watch })) vi.stubGlobal(name, value);
    const supplierSummaries = ref(toRows(["granja", "ceasa"]));
    const route = reactive({ params: {}, query: {} });
    vi.stubGlobal("useRoute", () => route);
    vi.stubGlobal("useConfirm", () => vi.fn());
    vi.stubGlobal("useRecordTrail", () => ({ remember: vi.fn() }));
    vi.stubGlobal("usePurchaseReadSeal", () => ({ tone: ref(""), time: ref(""), connLabel: ref("") }));
    vi.stubGlobal("usePurchaseDesk", () => ({
      query: ref(""), suppliers: ref([]), supplierSummaries, supplierFilters: ref({}), actionPending: ref(false), actionError: ref(""),
      supplierList: ref({ items: [], total: 2, page: 1, page_size: 30 }), materialList: ref({ total: 0 }),
      supplierForm: ref({ open: false, mode: "create" }), supplierFormSource: ref(null), refresh: vi.fn(),
    }));
    const wrapper = mount(SuppliersPage, { shallow: true, global: { stubs: { OperatorTable: TableStub, PurchaseLoadState: { template: "<div><slot /></div>" } } } });
    const table = wrapper.findComponent(TableStub);
    table.vm.$emit("update:rowSelection", { ceasa: true });

    supplierSummaries.value = toRows(["granja", "ceasa"]);
    await wrapper.vm.$nextTick();
    expect(table.props("rowSelection")).toEqual({ ceasa: true });

    supplierSummaries.value = toRows(["moinho"]);
    await wrapper.vm.$nextTick();
    expect(table.props("rowSelection")).toEqual({});
  });
});
