// O selo da nota nas Últimas vendas se lê (ensaio de 28/12/2026): "NFC-e em emissão" saía
// em letra branca, a tinta do âmbar cheio, sobre o âmbar claro.
import { mockNuxtImport, mountSuspended } from "@nuxt/test-utils/runtime";
import { expect, it, vi } from "vitest";

import PosRecentSales from "~/components/PosRecentSales.vue";

const { fetchMock } = vi.hoisted(() => ({ fetchMock: vi.fn() }));
mockNuxtImport("$fetch", () => fetchMock);

it("o fundo claro leva a tinta que se lê sobre ele, em todo estado da nota", async () => {
  const states = ["authorized", "queued", "awaiting_payment", "failed", "not_expected", "cancelled"];
  fetchMock.mockResolvedValue({
    sales: states.map((state) => ({ order_ref: state, total_display: "8,00", payment_label: "Débito", fiscal_state: state, fiscal_links: [] })),
  });
  const wrapper = await mountSuspended(PosRecentSales, { props: { open: false, pos: null } });
  await wrapper.setProps({ open: true });
  await vi.waitFor(() => expect(document.body.querySelectorAll("[data-fiscal-chip]")).toHaveLength(states.length));
  const classes = [...document.body.querySelectorAll("[data-fiscal-chip]")].map((chip) => chip.className);
  expect(classes.filter((name) => /\bbg-(success|warning|destructive)\/10\b/.test(name) && /-foreground\b/.test(name))).toEqual([]);
  expect(classes[1]).toMatch(/\bbg-warning\/10\b.*\btext-warning\b/);
  wrapper.unmount();
});
