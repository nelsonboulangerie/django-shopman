// A ficha e a lista de clientes releem o servidor, e tudo volta como objeto NOVO. Com a
// mesma revisão, o que a pessoa digitou ou marcou continua (DEV-2026-2053).
import { computed, defineComponent, h, nextTick, reactive, ref, watch } from "vue";
import { mount } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vitest";

import CustomerDuplicatePanel from "../../app/components/CustomerDuplicatePanel.vue";
import CustomerFormPanel from "../../app/components/CustomerFormPanel.vue";
import CustomerGroupFormPanel from "../../app/components/CustomerGroupFormPanel.vue";
import CustomersPage from "../../app/pages/customers/index.vue";

const tiers = [{ value: "varejo", label: "Varejo" }, { value: "equipe", label: "Equipe" }];
const options = (defaults = ["varejo"]) => ({ customer_types: [], price_tiers: tiers, default_price_tier_refs: defaults, channels: [], listings: [], collections: [], discount_types: [] });
const ana = (over = {}) => ({ ref: "ANA", revision: "r1", name: "Ana Silva", first_name: "Ana", last_name: "Silva", phone: "", price_tiers: [], tags: [], ...over });
const group = (over = {}) => ({ ref: "equipe", revision: "r1", name: "Equipe", advantages: [], ...over });

const cases = [
  { label: "editar cliente", panel: CustomerFormPanel, field: "customer-first-name", props: () => ({ customer: ana(), options: options() }), other: { customer: ana({ ref: "RUI", first_name: "Rui" }) }, startsAs: "Rui" },
  { label: "duplicar cliente", panel: CustomerDuplicatePanel, field: "customer-duplicate-first-name", props: () => ({ source: ana() }), other: { source: ana({ ref: "RUI", first_name: "Rui" }) }, startsAs: "Rui" },
  { label: "editar grupo", panel: CustomerGroupFormPanel, field: "customer-group-name", props: () => ({ group: group(), options: options() }), other: { group: group({ ref: "vip", name: "Vip" }) }, startsAs: "Vip" },
];

describe("formulários de cliente", () => {
  it.each(cases)("$label: reler o mesmo cadastro mantém o digitado; outro recomeça", async ({ panel, field, props, other, startsAs }) => {
    const wrapper = mount(panel as typeof CustomerFormPanel, { props: { open: true, ...props() } as never });
    const input = () => wrapper.get(`[data-testid="${field}"]`);
    await input().setValue("Digitado");
    await wrapper.setProps(props() as never);
    expect((input().element as HTMLInputElement).value).toBe("Digitado");
    await wrapper.setProps(other as never);
    expect((input().element as HTMLInputElement).value).toBe(startsAs);
  });

  it.each([["varejo", []], ["equipe", ["varejo", "equipe"]]])("caso 2: o grupo padrão que chega depois entra sem apagar o nome, e mexer em %s vale mais que o próximo padrão", async (tier, chosen) => {
    const wrapper = mount(CustomerFormPanel, { props: { open: true, options: options([]) } as never });
    await nextTick();
    const saved = async () => {
      await wrapper.get('[data-testid="customer-submit"]').trigger("click");
      return wrapper.emitted("save")?.at(-1)?.[0];
    };
    await wrapper.get('[data-testid="customer-first-name"]').setValue("Rui");
    await wrapper.setProps({ options: options() } as never);
    expect(await saved()).toMatchObject({ firstName: "Rui", priceTierRefs: ["varejo"] });

    await wrapper.get(`[data-testid="customer-group-${tier}"] button`).trigger("click");
    await wrapper.setProps({ options: options(["equipe"]) } as never);
    expect(await saved()).toMatchObject({ firstName: "Rui", priceTierRefs: chosen });
  });
});

describe("seleção na lista de clientes", () => {
  afterEach(() => vi.unstubAllGlobals());
  const TableStub = defineComponent({ name: "OperatorTable", props: { rowSelection: Object }, emits: ["update:rowSelection"], setup: () => () => h("div") });

  it("caso 1: trocar de página zera a seleção, e exportar não leva quem saiu da vista", async () => {
    const route = reactive<{ query: Record<string, string> }>({ query: {} });
    const noop = () => vi.fn();
    const globals = {
      computed, nextTick, reactive, ref, watch, useHead: vi.fn(), useRoute: () => route, useRouter: noop, watchDebounced: vi.fn(), useConfirm: noop,
      useCustomerList: () => ({ list: ref({ items: [], filters: [], form: options(), page: 1, total_label: "" }), pending: ref(false), error: ref(null), refresh: vi.fn(), readMetadata: ref(null) }),
    };
    for (const [name, value] of Object.entries(globals)) vi.stubGlobal(name, value);
    const wrapper = mount(CustomersPage, { shallow: true, global: { stubs: { OperatorTable: TableStub } } });
    const table = wrapper.findComponent(TableStub);
    table.vm.$emit("update:rowSelection", { ANA: true });

    await nextTick();
    expect(table.props("rowSelection")).toEqual({ ANA: true });

    route.query = { page: "2" };
    await nextTick();
    expect(table.props("rowSelection")).toEqual({});
  });
});
