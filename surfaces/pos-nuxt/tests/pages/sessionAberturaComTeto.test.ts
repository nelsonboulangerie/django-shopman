import { mockNuxtImport, mountSuspended, registerEndpoint } from "@nuxt/test-utils/runtime";
import { flushPromises, type VueWrapper } from "@vue/test-utils";
import { afterEach, expect, it, vi } from "vitest";
import { computed, ref } from "vue";
import { toast } from "vue-sonner";

import SessionPage from "~/pages/session/index.vue";
import { makeProjection } from "../composables/_posSaleHarness";

// A abertura recusada pelo servidor (DEV-2026-2036): o motivo aparece no diálogo, com o
// valor digitado ali para corrigir. No toast ele ficava atrás do véu.
vi.mock("vue-sonner", async (original) => ({ ...(await original<object>()), toast: { error: vi.fn(), success: vi.fn(), warning: vi.fn(), dismiss: vi.fn() } }));
const call = vi.fn();
const navigate = vi.fn();
mockNuxtImport("usePosTerminal", () => async () => ({
  pos: computed(() => makeProjection({ has_open_cash_session: false })),
  shift: ref({ count: 0 }), actions: computed(() => []), pending: ref(false), refresh: vi.fn(),
}));
mockNuxtImport("useOperatorLock", () => () => ({ operator: ref({ name: "Ana" }), lock: vi.fn() }));
mockNuxtImport("usePosAction", () => () => ({ call }));
mockNuxtImport("navigateTo", () => (...args: unknown[]) => navigate(...args));
mockNuxtImport("useRoute", () => () => ({ path: "/session", query: { open: "1" }, params: {} }));
registerEndpoint("/api/v1/backstage/closing/", () => ({ closing: null }));

let page: VueWrapper | null = null;
afterEach(() => { page?.unmount(); document.body.innerHTML = ""; });
const dialog = () => document.body.querySelector<HTMLElement>('[data-session-dialog="open_shift"]')!;
const field = () => dialog().querySelector<HTMLInputElement>('input[inputmode="decimal"]')!;
const type = async (value: string) => { field().value = value; field().dispatchEvent(new Event("input", { bubbles: true })); await flushPromises(); };
const press = async (label: string) => { [...dialog().querySelectorAll("button")].find((b) => b.textContent?.trim() === label)?.click(); await flushPromises(); };

it("o valor recusado diz o motivo no diálogo, e corrigido o caixa abre", async () => {
  const detail = "O fundo passa de R$ 100.000,00. Confira o valor.";
  call.mockRejectedValueOnce({ data: { detail, error: { code: "cash_shift_open_failed" } } }).mockResolvedValue({ float_q: 100000 });
  page = await mountSuspended(SessionPage) as unknown as VueWrapper;
  await flushPromises();
  await type("1000000,00");
  await press("Abrir caixa e vender");
  expect(dialog().textContent).toContain(detail);
  expect(toast.error).not.toHaveBeenCalled();
  expect(field().value).toBe("1000000,00");

  await type("1000,00");
  await press("Tentar de novo");
  expect(call.mock.calls.at(-1)?.[1].body).toMatchObject({ opening_amount: "1000,00" });
  expect(toast.success).toHaveBeenCalledWith("Caixa aberto · fundo R$ 1000,00");
  expect(navigate).toHaveBeenCalled();
});
