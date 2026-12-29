import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { expect, it } from "vitest";

// O VALOR A COBRAR E O VALIDAR não cedem altura (de 768 a 1023 px o Pagamento abria sem o total). A medida de
// verdade é a varredura de `geometry/paymentTotal.spec.ts`; aqui fica a causa, que se lê sem navegador.
const here = dirname(fileURLToPath(import.meta.url));
const source = readFileSync(resolve(here, "..", "app", "components", "PosPaymentWorkspace.vue"), "utf8");
const classes = (tag: RegExp) => (source.match(tag)?.[1] ?? "").split(/\s+/);

it("o valor tem a altura dele, e quem cede são os avisos e as formas lançadas, que rolam", () => {
  const total = classes(/<section\s+class="([^"]*)"\s+:aria-label="payState/);
  expect(total).toContain("md:flex-[1_0_auto]");
  expect(total).not.toContain("min-h-0");
  for (const tag of [/class="([^"]*)"\s+role="group"\s+aria-label="Avisos"/, /v-if="tenderLines.length" class="([^"]*)"/])
    expect(classes(tag)).toEqual(expect.arrayContaining(["md:min-h-0", "md:shrink", "md:overflow-y-auto"]));
});

it("o Validar fica no pé da coluna do pedido, fora da área que rola", () => {
  const column = source.slice(source.indexOf('<div class="order-3 '), source.indexOf("data-payment-cta"));
  const scroller = column.search(/<div class="[^"]*md:overflow-y-auto[^"]*">/);
  expect(scroller).toBeGreaterThan(0);
  const inside = column.slice(scroller);
  expect(inside.match(/<\/div>/g)!.length).toBe(inside.match(/<div[\s>]/g)!.length); // fechado antes do botão
});
