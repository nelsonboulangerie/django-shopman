import { computed, defineComponent, h, nextTick, onBeforeUnmount, ref } from "vue";
import { mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { nuxtUiStubs } from "../support/nuxtUiStubs";
import RecipeNewPage from "../../app/pages/recipes/new.vue";

// A tela "Nova receita" aberta por quem não lê as receitas (o caso do #4555: o
// operador Admin). Ela não pode prometer uma consulta que o acesso não abre nem
// deixar a pessoa num beco: diz o que falta e para onde voltar.

const RecipeHeaderStub = defineComponent({
  name: "RecipeHeader",
  props: { title: String, back: String },
  setup(props) {
    return () => h("header", props.title);
  },
});

const NuxtLinkStub = defineComponent({
  name: "NuxtLink",
  props: { to: [String, Object] },
  setup(props, { slots }) {
    return () => h("a", { href: typeof props.to === "string" ? props.to : "" }, slots.default?.());
  },
});

const capture = {
  state: ref("idle"),
  draft: ref(null),
  error: ref(""),
  reading: ref(false),
  unavailable: ref(false),
  captureText: vi.fn(),
  captureImage: vi.fn(),
  reset: vi.fn(),
};

let canView = true;
let canEdit = true;
let accessError = false;
let accessPending = false;

const stubs = {
  ...nuxtUiStubs,
  Icon: true,
  NuxtLink: NuxtLinkStub,
  NuxtInputNumber: true,
  NuxtSelect: true,
  NuxtSelectMenu: true,
  OperatorTable: true,
  RecipeHeader: RecipeHeaderStub,
};

function installGlobals() {
  vi.stubGlobal("ref", ref);
  vi.stubGlobal("computed", computed);
  vi.stubGlobal("onBeforeUnmount", onBeforeUnmount);
  vi.stubGlobal("useHead", () => {});
  vi.stubGlobal("useRoute", () => ({ query: {} }));
  vi.stubGlobal("useRecipeBookAccess", () => ({
    canView: computed(() => canView),
    canEdit: computed(() => canEdit),
    captureAvailable: computed(() => false),
    pending: ref(accessPending),
    error: computed(() => (accessError ? new Error("a sonda falhou") : null)),
    refresh: vi.fn(),
  }));
  vi.stubGlobal("useRecipeBook", () => ({ creating: ref(false), createEntry: vi.fn() }));
  vi.stubGlobal("useRecipeCapture", () => capture);
  vi.stubGlobal("useTouchPointer", () => ref(false));
}

beforeEach(() => {
  canView = true;
  canEdit = true;
  accessError = false;
  accessPending = false;
  installGlobals();
});

afterEach(() => vi.unstubAllGlobals());

describe("Nova receita: quem não lê as receitas", () => {
  it("diz que o acesso não inclui as receitas e oferece a volta para a produção", async () => {
    canView = false;
    canEdit = false;
    const wrapper = mount(RecipeNewPage, { global: { stubs } });
    await nextTick();

    expect(wrapper.text()).toContain("Seu acesso não inclui as receitas");
    expect(wrapper.text()).toContain("Peça a liberação a quem administra a loja");
    expect(wrapper.text()).not.toContain("Só leitura");
    expect(wrapper.find('a[href="/"]').exists()).toBe(true);
  });

  it("enquanto a sonda responde, só confere o acesso e não decide", async () => {
    accessPending = true;
    const wrapper = mount(RecipeNewPage, { global: { stubs } });
    await nextTick();

    expect(wrapper.text()).toContain("Conferindo seu acesso às receitas");
    expect(wrapper.text()).not.toContain("Seu acesso não inclui as receitas");
    expect(wrapper.text()).not.toContain("Só leitura");
    expect(wrapper.find('[aria-label="Como entrar a receita"]').exists()).toBe(false);
  });

  it("quando a sonda falha, não afirma falta de permissão e oferece tentar de novo", async () => {
    accessError = true;
    canView = false;
    const wrapper = mount(RecipeNewPage, { global: { stubs } });
    await nextTick();

    expect(wrapper.text()).toContain("Não foi possível conferir seu acesso");
    expect(wrapper.text()).toContain("Tentar de novo");
    expect(wrapper.text()).not.toContain("Seu acesso não inclui as receitas");
  });

  it("quem lê, mas não edita, continua vendo o estado de só leitura", async () => {
    canView = true;
    canEdit = false;
    const wrapper = mount(RecipeNewPage, { global: { stubs } });
    await nextTick();

    expect(wrapper.text()).toContain("Só leitura");
    expect(wrapper.text()).not.toContain("Seu acesso não inclui as receitas");
  });
});
