import { afterEach, expect, it } from "vitest";
import { mountSuspended } from "@nuxt/test-utils/runtime";

import PosPaymentWorkspace from "~/components/PosPaymentWorkspace.vue";
import { formatBRL } from "~/utils/posIntent";

import { unmountMounted } from "../support/mountedWrappers";
import { item, review, workspaceProps } from "../support/paymentWorkspaceProps";

// DEV-2026-1429: a sonda viva de texto cortado (Linux, a régua da CI) achou o nome do item
// do Resumo do pedido cortado com reticências no Pagamento da encomenda: "Baguette de
// Tradition" em 58 px a 1024 px ("Bague…"), 85 px a 1280 px com a barra estendida. O nome é
// o que o operador confere com o cliente ao cobrar, e no toque o `title` não aparece. Regra:
// o nome quebra linha e nunca corta; o preço riscado não divide a linha com ele, mora na
// coluna do preço, embaixo do cobrado (a largura de um preço volta para o nome).
afterEach(unmountMounted);

const discounted = item({
  sku: "BAGTRAD",
  name: "Baguette de Tradition",
  price_q: 1530,
  charged_price_q: 1530,
  list_price_q: 1800,
  pricing_discount: { type: "promotion", label: "Encomenda antecipada", amount_q: 270, percent: 15 },
} as Parameters<typeof item>[0]);

const props = workspaceProps({
  items: [discounted],
  review: review({ total_q: 1530, total_display: "R$ 15,30", subtotal_q: 1530, subtotal_display: "R$ 15,30" }),
  paymentTotalQ: 1530,
  paymentRemainingQ: 1530,
});

const CUTS = ["truncate", "text-ellipsis", "overflow-hidden", "whitespace-nowrap", "text-nowrap"];

it("o nome do item no Resumo do pedido quebra linha e nunca corta", async () => {
  const wrapper = await mountSuspended(PosPaymentWorkspace, { props });
  const summary = wrapper.find('section[aria-label="Resumo do pedido"]');
  const name = summary.findAll("li span").find((span) => span.text() === "Baguette de Tradition");
  expect(name, "o nome do item está no resumo").toBeTruthy();
  const classes = name!.classes();
  const cut = classes.filter((c) => CUTS.includes(c) || c.startsWith("line-clamp"));
  expect(cut, `o nome corta: ${classes.join(" ")}`).toEqual([]);
  expect(classes.some((c) => c === "wrap-anywhere" || c === "break-words"), `o nome não quebra: ${classes.join(" ")}`).toBe(true);
});

it("o preço riscado mora embaixo do cobrado, na coluna do preço, e não tira largura do nome", async () => {
  const wrapper = await mountSuspended(PosPaymentWorkspace, { props });
  const summary = wrapper.find('section[aria-label="Resumo do pedido"]');
  const row = summary.find("li > div");
  // Na linha do nome, depois do nome, só há UMA coluna de preço: o cobrado e o riscado juntos.
  const price = row.find("[data-summary-price]");
  expect(price.exists(), "a linha tem a coluna do preço").toBe(true);
  expect(price.classes()).toContain("flex-col");
  expect(price.find("strong").text()).toBe(formatBRL(1530));
  expect(price.find("span.line-through").text()).toBe(formatBRL(1800));
  const siblings = row.element.children;
  const strikes = Array.from(siblings).filter((el) => el.classList.contains("line-through"));
  expect(strikes, "o riscado não é irmão do nome na linha").toEqual([]);
});
