// O selo da venda cancelada diz que ela foi cancelada (tela aprovada em 29/12/2026):
// seguia "NFC-e autorizada", em verde, igual à venda boa.
import { mockNuxtImport, mountSuspended } from "@nuxt/test-utils/runtime";
import { expect, it, vi } from "vitest";

import PosRecentSales from "~/components/PosRecentSales.vue";

const { fetchMock } = vi.hoisted(() => ({ fetchMock: vi.fn() }));
mockNuxtImport("$fetch", () => fetchMock);

/** O selo de uma venda em cada estado da nota: o texto e se a cor é a neutra. */
async function chips(status: string) {
  const states = ["authorized", "queued", "awaiting_payment", "awaiting_pickup", "awaiting_delivery", "failed", "not_expected", "not_issued", undefined];
  fetchMock.mockResolvedValue({
    sales: states.map((state, at) => ({ order_ref: `A${at}`, status, total_display: "12,00", payment_label: "Débito", fiscal_state: state, fiscal_status: "authorized", fiscal_label: "Do servidor", fiscal_links: [] })),
  });
  const wrapper = await mountSuspended(PosRecentSales, { props: { open: false, pos: null } });
  await wrapper.setProps({ open: true });
  await vi.waitFor(() => expect(document.body.querySelectorAll("[data-fiscal-chip]")).toHaveLength(states.length));
  const seen = [...document.body.querySelectorAll("[data-fiscal-chip]")].map((chip) => [chip.textContent?.trim(), chip.className.includes("text-muted-foreground")]);
  wrapper.unmount();
  return seen;
}

it("cancelada, o selo diz Venda cancelada; a que não chegou a pedir nota mantém a frase que já dizia isso", async () => {
  const said = ["Venda cancelada", true];
  expect(await chips("cancelled")).toEqual([said, said, said, said, said, said, said, ["Do servidor", true], said]);
});

it.each(["confirmed", "completed", "returned"])("venda %s segue com o selo da nota", async (status) => {
  expect(await chips(status)).toEqual([
    ["NFC-e autorizada", false], ["NFC-e em emissão", false], ["NFC-e sai quando o pagamento confirmar", false], ["NFC-e sai na retirada", true],
    ["NFC-e sai na entrega", true], ["NFC-e não autorizada", false], ["NFC-e não solicitada", true], ["Do servidor", true], ["Do servidor", false],
  ]);
});
