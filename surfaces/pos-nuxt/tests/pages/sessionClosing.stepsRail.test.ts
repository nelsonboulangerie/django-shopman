import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { nextTick } from "vue";
import { flushPromises } from "@vue/test-utils";
import { mockNuxtImport, mountSuspended, registerEndpoint } from "@nuxt/test-utils/runtime";

import ClosingPage from "~/pages/session/closing.vue";
import type { DayClosingProjection } from "~/types/closing";

// PDV, Fim do dia, 375 px (#3352): a régua de três etapas é mais larga que a
// faixa e a terceira etapa nasce fora da tela. A régua leva a etapa ATUAL para
// dentro da faixa pelo contrato do operator-kit (`useNextFocus`), nunca por um
// `scrollIntoView` avulso. Aqui o `scrollIntoView` é a fronteira com o browser:
// espionado, não simulado.

function projection(): DayClosingProjection {
  return {
    today: "2026-12-07",
    today_display: "07/12",
    items: [
      { sku: "BAG", name: "Baguete", classification: "keep" },
      { sku: "CRO", name: "Croissant", classification: "expired" },
    ],
    has_items: true,
    already_closed: false,
    existing_closing_display: "",
    reconciliation_errors: [],
    pending_production: [],
    has_pending_production: false,
    upcoming_preorders: [],
    has_upcoming_preorders: false,
    pending_episodes: [],
    episode_options: [],
    has_pending_episodes: false,
  };
}

registerEndpoint("/api/v1/backstage/closing/", () => ({ closing: projection() }));
const { call } = vi.hoisted(() => ({ call: vi.fn(async () => ({ ok: true })) }));
mockNuxtImport("usePosAction", () => () => ({ call }));

let scrolled: ReturnType<typeof vi.fn>;

beforeEach(() => {
  scrolled = vi.fn();
  Element.prototype.scrollIntoView = scrolled as unknown as Element["scrollIntoView"];
  // O kit pergunta pelo movimento reduzido antes de rolar.
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: false,
    media: query,
    addEventListener: () => {},
    removeEventListener: () => {},
  }));
  // Cada cenário começa do passo inicial da tela, sem contagens guardadas.
  clearNuxtState((key) => key.startsWith("pos-closing:"));
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  document.body.innerHTML = "";
});

// O reveal é agendado no tick seguinte ao flush: dois ticks garantem que a
// régua já reagiu (ou não) à troca de etapa.
async function settle() {
  await nextTick();
  await nextTick();
}

async function openScreen() {
  const page = await mountSuspended(ClosingPage, { attachTo: document.body });
  await flushPromises();
  await settle();
  return page;
}

async function goToDay(page: Awaited<ReturnType<typeof openScreen>>) {
  for (const input of page.findAll("input[data-count-input]")) await input.setValue("1");
  await page.find("[data-closing-review]").trigger("click");
  await settle();
  return page.find('[data-closing-step="day"]');
}

/** As opções da rolagem que o kit pediu para aquele elemento (undefined se não rolou). */
function scrollOf(element: Element) {
  const index = scrolled.mock.contexts.indexOf(element as never);
  return index < 0 ? undefined : scrolled.mock.calls[index]?.[0];
}

describe("Fim do dia em 375 px: a régua mostra a etapa atual", () => {
  it("ao entrar no passo 3, a régua rola até a etapa atual", async () => {
    const page = await openScreen();
    // A montagem revela a etapa inicial; o que este teste mede é a troca.
    scrolled.mockClear();

    const current = await goToDay(page);
    expect(current.attributes("aria-current")).toBe("step");
    // A etapa atual é o alvo do mecanismo do kit, e foi ela que a régua trouxe
    // para dentro da faixa: nada de rolar a página por conta própria.
    expect(current.attributes("data-focus-target")).toBe("day");
    expect(scrolled.mock.contexts).toContain(current.element);
    expect(scrollOf(current.element)).toEqual({ block: "start", behavior: "smooth" });

    page.unmount();
  });

  it("ao reabrir com o passo 3 restaurado, a régua rola até ele na montagem", async () => {
    const page = await openScreen();
    await goToDay(page);
    page.unmount();

    // O estado do app guarda o passo: reabrir cai direto no resumo, com a
    // terceira etapa fora da faixa. A montagem precisa trazê-la para dentro.
    scrolled.mockClear();
    const back = await openScreen();
    const day = back.find('[data-closing-step="day"]');
    expect(day.attributes("aria-current")).toBe("step");
    expect(scrolled.mock.contexts).toContain(day.element);

    back.unmount();
  });
});
