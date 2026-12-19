// O CAMPO DIRETO NA PÁGINA SE DISTINGUE DELA (dono, 19/12/2026: "não observou a cor correta
// de fundo dos campos do formulario"). O campo do Nuxt UI (`outline`) pinta `bg-default`,
// e o `UiInput` cru pinta `bg-background`: os dois são o tom da página (`--background`).
// Direto na página, campo e chão têm a mesma cor e o campo some. O kit resolve de dois
// jeitos, e nenhum é cor nova: o grupo de campos mora num `NuxtCard` outline (`bg-card`),
// como no diálogo; a busca da barra é o `PosSearchField`, que pinta o fundo de cartão.
// A regra medida aqui: o fundo do campo nunca é o mesmo fundo que está atrás dele.
import { mockNuxtImport, mountSuspended, registerEndpoint } from "@nuxt/test-utils/runtime";
import { flushPromises } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vitest";
import { computed, ref } from "vue";

import PosTabBoard from "~/components/PosTabBoard.vue";
import ClosingPage from "~/pages/session/closing.vue";
import type { DayClosingProjection } from "~/types/closing";
import type { POSProjection } from "~/types/pos";

import { makeProjection } from "../composables/_posSaleHarness";

// O tom da página: `bg-default` (Nuxt UI) e `bg-background` (`UiInput`, a raiz da tela).
const PAGE = new Set(["bg-default", "bg-background"]);
const tone = (cls: string | undefined) => (cls && !PAGE.has(cls) ? cls : "a página");
const FIELDS = "input:not([type=checkbox]):not([type=radio]):not([type=hidden]), textarea, button[role=combobox]";
// Fundo opaco é a classe `bg-<token>` sem transparência (`bg-primary/5` é camada).
const fill = (el: Element) => [...el.classList].find((c) => /^bg-[a-z]+$/.test(c) && c !== "bg-transparent");
function behind(field: Element) {
  for (let n = field.parentElement; n && n !== document.body; n = n.parentElement) {
    const opaque = fill(n);
    if (opaque) return opaque;
  }
  return undefined;
}
function expectEachFieldStandsOut(root: ParentNode, minimum: number) {
  const fields = [...root.querySelectorAll(FIELDS)];
  expect(fields.length, "os campos estão à vista").toBeGreaterThanOrEqual(minimum);
  for (const field of fields) {
    const name = field.getAttribute("aria-label") || field.getAttribute("placeholder") || field.tagName;
    expect(tone(fill(field)), `${name}: o fundo do campo não é o fundo que está atrás dele`).not.toBe(tone(behind(field)));
  }
}

let projection: POSProjection | null = null;
let servedClosing: DayClosingProjection;
mockNuxtImport("usePosTerminal", () => async () => ({
  pos: computed(() => projection),
  shift: ref({ count: 0 }),
  actions: computed(() => []),
  pending: ref(false),
  refresh: vi.fn().mockResolvedValue(undefined),
}));
mockNuxtImport("usePosAction", () => () => ({ call: vi.fn(async () => ({ ok: true })) }));
registerEndpoint("/api/v1/backstage/closing/", () => ({ closing: servedClosing }));

afterEach(() => {
  document.body.innerHTML = "";
});

describe("o campo direto na página se distingue dela", () => {
  it("Fechar caixa: a observação da gaveta e o Cartão e Pix não somem na página", async () => {
    projection = makeProjection({
      has_open_cash_session: true,
      can_close_day: true,
      cash_runtime: {
        has_open_shift: true, shift_id: 1, terminal_ref: "T1", terminal_label: "Caixa 1",
        operator_username: "ana", opened_at: "2026-09-16T08:00:00-03:00", can_audit_cash: false,
      } as POSProjection["cash_runtime"],
    });
    servedClosing = {
      today: "2026-09-16", today_display: "16/09", items: [{ sku: "BAG", name: "Baguete", classification: "keep" }],
      has_items: true, already_closed: false, existing_closing_display: "", reconciliation_errors: [],
      pending_production: [], has_pending_production: false, upcoming_preorders: [], has_upcoming_preorders: false,
    } as DayClosingProjection;
    clearNuxtData("day-closing");
    clearNuxtState((key) => key.startsWith("pos-closing:"));
    const page = await mountSuspended(ClosingPage, { attachTo: document.body });
    await flushPromises();
    const step = document.querySelector<HTMLElement>("[data-closing-cash-count]");
    expect(step, "o passo Fechar caixa está na tela").not.toBeNull();
    const note = [...step!.querySelectorAll<HTMLButtonElement>("button")].find((b) => b.textContent?.trim() === "Observação");
    note!.click();
    await flushPromises();
    expect(step!.querySelector('[aria-label="Observação da contagem da gaveta"]'), "a observação abriu").not.toBeNull();
    expect(step!.querySelector('[aria-label="Total dos Pix conferidos em venda mista"]'), "o Cartão e Pix está no passo").not.toBeNull();
    // As cédulas e moedas (o corredor da v4), a observação, a maquininha e o Pix.
    expectEachFieldStandsOut(step!, 14);
    page.unmount();
  });

  it("quadro de comandas: a busca não some na página", async () => {
    const board = await mountSuspended(PosTabBoard, {
      attachTo: document.body,
      props: {
        tabs: [], selectedTabRef: "", hasDraft: false, busy: false, modelValue: "",
        maxLength: 20, placeholder: "Mesa, nome ou referência", disallowedChars: [], zeroPadTo: 0,
      },
    });
    expectEachFieldStandsOut(document.body, 1);
    board.unmount();
  });
});
