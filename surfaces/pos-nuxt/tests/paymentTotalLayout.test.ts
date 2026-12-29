import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

// O TOTAL A COBRAR não cede altura (de 768 a 1023 px o Pagamento abria sem ele). A medida de verdade, em
// toda largura, é a varredura de `geometry/paymentTotal.spec.ts`; aqui fica a causa, que se lê sem navegador.
const here = dirname(fileURLToPath(import.meta.url));
const source = readFileSync(resolve(here, "..", "app", "components", "PosPaymentWorkspace.vue"), "utf8");
const classes = (value: string | undefined) => (value ?? "").split(/\s+/);

describe("o total a cobrar no Pagamento", () => {
  it("tem a altura do número como piso: avisos e formas de pagamento não o espremem", () => {
    const section = source.match(/<section\s+class="([^"]*)"\s+:aria-label="payState/)?.[1];
    expect(classes(section)).toContain("flex-1");
    expect(classes(section)).not.toContain("min-h-0");
  });

  it("no tablet em pé fica em cima, na largura toda, com o teclado e o pedido lado a lado embaixo", () => {
    const columns = classes(source.match(/<div class="(flex min-h-0 w-full flex-1 flex-col gap-6[^"]*)"/)?.[1]);
    expect(columns).toEqual(expect.arrayContaining(["md:max-lg:grid", "md:max-lg:grid-cols-2", "md:max-lg:grid-rows-[auto_minmax(18rem,1fr)]"]));
    const total = classes(source.match(/<div class="(order-1 [^"]*)"/)?.[1]);
    expect(total).toContain("md:max-lg:col-span-2");
  });
});
