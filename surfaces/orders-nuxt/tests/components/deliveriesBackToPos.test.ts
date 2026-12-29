// Quem abriu as Entregas pelo PDV volta para a comanda que deixou; quem não veio de lá
// não vê o botão (DEV-2026-2018). A página é a de verdade; o cabeçalho e o mapa, stubs.
import { mount } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";

import Delivery from "../../app/pages/delivery.vue";

const query = ref<Record<string, unknown>>({});
const header = { template: "<header><slot name='actions' /><slot name='subtitle' /><slot name='status' /></header>" };
const button = { props: ["to", "label"], template: "<a :href='to'>{{ label }}</a>" };

beforeEach(() => {
  for (const [name, value] of Object.entries({ computed, ref, watch, nextTick, onMounted, onBeforeUnmount })) vi.stubGlobal(name, value);
  vi.stubGlobal("useRoute", () => ({ get query() { return query.value; } }));
  vi.stubGlobal("useRouter", () => ({ replace: vi.fn() }));
  vi.stubGlobal("useRuntimeConfig", () => ({ public: { posUrl: "https://sistema.loja.test/pdv/", adminBaseUrl: "" }, app: { baseURL: "/gestor/" } }));
  vi.stubGlobal("useFetch", () => ({ data: ref(null), pending: ref(true), error: ref(null), refresh: vi.fn() }));
  vi.stubGlobal("useOrderIntention", () => ({}));
  vi.stubGlobal("useBackstageEvents", vi.fn());
  vi.stubGlobal("useCourierPositionPush", vi.fn());
  vi.stubGlobal("useHouseRideGestures", () => ({ busy: ref(""), run: vi.fn() }));
  // A montagem das corridas não entra aqui: a lista ainda não chegou.
  vi.stubGlobal("useCourierCall", () => new Proxy({}, { get: () => ref([]) }));
});
afterEach(() => vi.unstubAllGlobals());

/** Os endereços de "Voltar ao PDV" na tela (o da mesa e o do celular). */
function backLinks(from: Record<string, unknown>): string[] {
  query.value = from;
  const page = mount(Delivery, { global: { stubs: { OperatorPageHeader: header, NuxtButton: button, NuxtSkeleton: true } } });
  const links = page.findAll("a").filter((link) => link.text() === "Voltar ao PDV").map((link) => link.attributes("href")!);
  page.unmount();
  return links;
}

describe("Voltar ao PDV nas Entregas", () => {
  it("volta à comanda que ficou aberta, na mesa e no celular", () => {
    const comanda = "https://sistema.loja.test/pdv/?tab=Mesa%203";
    expect(backLinks({ from: "pos", tab: "Mesa 3" })).toEqual([comanda, comanda]);
  });

  it("sem comanda, volta ao PDV", () => {
    expect(new Set(backLinks({ from: "pos" }))).toEqual(new Set(["https://sistema.loja.test/pdv/"]));
  });

  it("um endereço posto na URL não vira destino", () => {
    for (const href of backLinks({ from: "pos", tab: "https://fora.test/" })) {
      expect(new URL(href).origin).toBe("https://sistema.loja.test");
    }
  });

  it("quem abriu as Entregas pelo Gestor não vê o botão", () => {
    expect(backLinks({})).toEqual([]);
    expect(backLinks({ from: "https://fora.test/", tab: "1009" })).toEqual([]);
  });
});
