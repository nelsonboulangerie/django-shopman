import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { nextTick } from "vue";
import { flushPromises } from "@vue/test-utils";
import { mockNuxtImport, mountSuspended, registerEndpoint } from "@nuxt/test-utils/runtime";

import ClosingPage from "~/pages/session/closing.vue";
import type { DayClosingProjection } from "~/types/closing";

// PDV, Fim do dia, 375 px (#3352): a etapa atual está sempre à vista. A régua era mais
// larga que a faixa e rolava até a etapa atual; desde DEV-2026-1446 ela é o stepper do
// kit, o mesmo da Nova encomenda: no celular as três etapas cabem (só o número) e a
// atual se diz por extenso logo abaixo, sem rolar nada. A medida com CSS de verdade
// mora na geometria (`tests/geometry/closingSteps.spec.ts`). Aqui o `scrollIntoView` é
// a fronteira com o browser: espionado, não simulado.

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
  return page.findAll("[data-closing-steps] [data-slot='item']")[2]!;
}

/** A frase da etapa atual no celular, a que fica à vista abaixo da régua. */
function currentSentence(page: Awaited<ReturnType<typeof openScreen>>) {
  return page.find("[data-closing-steps] [data-slot='stepper-shell'] > p").text();
}

describe("Fim do dia em 375 px: a régua mostra a etapa atual", () => {
  it("ao entrar no passo 3, a etapa atual é a 3 e se diz por extenso, sem rolar a régua", async () => {
    const page = await openScreen();
    expect(currentSentence(page)).toContain("2. Contar a vitrine.");
    scrolled.mockClear();

    const current = await goToDay(page);
    expect(current.attributes("aria-current")).toBe("true");
    expect(current.find("[data-slot='title']").text()).toBe("3. Fechar o dia");
    expect(currentSentence(page)).toContain("3. Fechar o dia.");
    expect(scrolled.mock.contexts.some((el) => (el as Element).closest?.("[data-closing-steps]"))).toBe(false);

    page.unmount();
  });

  it("ao reabrir com o passo 3 restaurado, ele é a etapa atual e se diz por extenso", async () => {
    const page = await openScreen();
    await goToDay(page);
    page.unmount();

    const back = await openScreen();
    const items = back.findAll("[data-closing-steps] [data-slot='item']");
    expect(items[2]!.attributes("aria-current")).toBe("true");
    expect(currentSentence(back)).toContain("3. Fechar o dia.");

    back.unmount();
  });
});
