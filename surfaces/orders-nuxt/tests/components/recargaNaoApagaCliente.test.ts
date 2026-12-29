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
const options = (padrao = ["varejo"]) => ({ customer_types: [], price_tiers: tiers, default_price_tier_refs: padrao, channels: [], listings: [], collections: [], discount_types: [] });
const ana = (over = {}) => ({ ref: "ANA", revision: "r1", name: "Ana Silva", first_name: "Ana", last_name: "Silva", phone: "", price_tiers: [], tags: [], ...over });
const grupo = (over = {}) => ({ ref: "equipe", revision: "r1", name: "Equipe", advantages: [], ...over });

const casos = [
  { nome: "editar cliente", painel: CustomerFormPanel, campo: "customer-first-name", props: () => ({ customer: ana(), options: options() }), outro: { customer: ana({ ref: "RUI", first_name: "Rui" }) }, nasce: "Rui" },
  { nome: "duplicar cliente", painel: CustomerDuplicatePanel, campo: "customer-duplicate-first-name", props: () => ({ source: ana() }), outro: { source: ana({ ref: "RUI", first_name: "Rui" }) }, nasce: "Rui" },
  { nome: "editar grupo", painel: CustomerGroupFormPanel, campo: "customer-group-name", props: () => ({ group: grupo(), options: options() }), outro: { group: grupo({ ref: "vip", name: "Vip" }) }, nasce: "Vip" },
];

describe("formulários de cliente", () => {
  it.each(casos)("$nome: reler o mesmo cadastro mantém o digitado; outro recomeça", async ({ painel, campo, props, outro, nasce }) => {
    const tela = mount(painel as typeof CustomerFormPanel, { props: { open: true, ...props() } as never });
    const input = () => tela.get(`[data-testid="${campo}"]`);
    await input().setValue("Digitado");
    await tela.setProps(props() as never);
    expect((input().element as HTMLInputElement).value).toBe("Digitado");
    await tela.setProps(outro as never);
    expect((input().element as HTMLInputElement).value).toBe(nasce);
  });

  it("cadastro novo: o grupo padrão que chega depois entra sem apagar o nome, e não desfaz a escolha", async () => {
    const tela = mount(CustomerFormPanel, { props: { open: true, options: options([]) } as never });
    await nextTick();
    const salvo = async () => {
      await tela.get('[data-testid="customer-submit"]').trigger("click");
      return tela.emitted("save")?.at(-1)?.[0];
    };
    await tela.get('[data-testid="customer-first-name"]').setValue("Rui");
    await tela.setProps({ options: options() } as never);
    expect(await salvo()).toMatchObject({ firstName: "Rui", priceTierRefs: ["varejo"] });

    await tela.get('[data-testid="customer-group-equipe"] button').trigger("click");
    await tela.setProps({ options: options(["equipe"]) } as never);
    expect(await salvo()).toMatchObject({ firstName: "Rui", priceTierRefs: ["varejo", "equipe"] });
  });
});

describe("seleção na lista de clientes", () => {
  afterEach(() => vi.unstubAllGlobals());
  const Tabela = defineComponent({ name: "OperatorTable", props: { rowSelection: Object }, emits: ["update:rowSelection"], setup: () => () => h("div") });

  it("atravessa páginas, e outro recorte a limpa", async () => {
    const route = reactive<{ query: Record<string, string> }>({ query: {} });
    const nada = () => vi.fn();
    const globals = {
      computed, nextTick, reactive, ref, watch, useHead: vi.fn(), useRoute: () => route, useRouter: nada, watchDebounced: vi.fn(), useConfirm: nada,
      useCustomerList: () => ({ list: ref({ items: [], filters: [], form: options(), page: 1, total_label: "" }), pending: ref(false), error: ref(null), refresh: vi.fn(), readMetadata: ref(null) }),
    };
    for (const [name, value] of Object.entries(globals)) vi.stubGlobal(name, value);
    const tela = mount(CustomersPage, { shallow: true, global: { stubs: { OperatorTable: Tabela } } });
    const tabela = tela.findComponent(Tabela);
    tabela.vm.$emit("update:rowSelection", { ANA: true });

    route.query = { page: "2" };
    await nextTick();
    expect(tabela.props("rowSelection")).toEqual({ ANA: true });

    route.query = { filter: "ifood" };
    await nextTick();
    expect(tabela.props("rowSelection")).toEqual({});
  });
});
