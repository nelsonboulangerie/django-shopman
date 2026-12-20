import { expect, test, type Page } from "@playwright/test";

// AS ETAPAS DA NOVA ENCOMENDA NO CHROMIUM (DEV-2026-1452). O que o unitário não mede,
// porque lá não há CSS nem árvore de acessibilidade:
// - a etapa se anuncia uma vez só ao leitor de tela, pelo stepper do kit, com o nome
//   dela (o rodapé "Etapa X de N" a dizia de novo por outro status);
// - a etapa pronta e atual tem a cor da casa (a da vez vence o verde) e segue com o check;
// - o toque numa etapa põe o foco no campo dela, nunca no botão da etapa;
// - as setas andam pelas etapas e o Enter leva ao gesto da etapa escolhida.
// A comanda 12 do mock abre como encomenda com entrega: Cliente, Data e Recebimento
// prontos, a etapa da vez é o Endereço.

type AXNode = {
  nodeId: string;
  ignored: boolean;
  role?: { value: string };
  name?: { value: string };
  properties?: { name: string; value: { value: unknown } }[];
  childIds?: string[];
};

/** As regiões vivas que falam da etapa, como o Chromium as entrega ao leitor de tela. */
async function stepAnnouncements(page: Page) {
  const cdp = await page.context().newCDPSession(page);
  const { nodes } = (await cdp.send("Accessibility.getFullAXTree")) as { nodes: AXNode[] };
  await cdp.detach();
  const byId = new Map(nodes.map((node) => [node.nodeId, node]));
  const text = (node: AXNode): string =>
    node.role?.value === "StaticText"
      ? node.ignored ? "" : (node.name?.value ?? "")
      : (node.childIds ?? []).map((id) => byId.get(id)).map((child) => (child ? text(child) : "")).join("");
  return nodes
    .filter((node) => !node.ignored)
    .filter((node) => node.role?.value === "status" || node.properties?.some((p) => p.name === "live" && p.value.value !== "off"))
    .map((node) => text(node).replace(/\s+/g, " ").trim())
    .filter((said) => /^(Etapa|Step) /.test(said));
}

/** A cor que um utilitário do tema pinta, medida num elemento de prova. */
const themeColor = (page: Page, cls: string) =>
  page.evaluate((name) => {
    const probe = document.createElement("div");
    probe.className = name;
    document.body.append(probe);
    const color = getComputedStyle(probe).backgroundColor;
    probe.remove();
    return color;
  }, cls);

test("encomenda: um anúncio por etapa, a pronta e atual na cor da casa, foco no campo e teclado", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.route("**/api/v1/backstage/pos/delivery-fee/**", (route) =>
    route.fulfill({ json: { delivery_fee_q: 800, delivery_fee_source: "zone", delivery_distance_km: 2.4, delivery_fee_waiver: null } }),
  );
  await page.goto("/");
  // O primeiro teste paga o `nuxt dev` a frio: o gesto se repete, olhando a tela antes (#5542).
  const address = page.locator("[data-order-step='address']");
  await expect(async () => {
    if (!(await address.isVisible())) await page.getByRole("button", { name: /#12/ }).first().click({ timeout: 3000 });
    await address.waitFor({ timeout: 3000 });
  }).toPass({ timeout: 110_000 });

  const steps = page.locator("[data-order-steps]");
  const items = steps.locator("[data-slot='item']");
  const triggers = steps.locator("[data-slot='trigger']");
  const footer = page.locator("[data-order-footer-step]");
  await expect(items.locator("[data-slot='title']")).toHaveText(["1. Cliente, pronta", "2. Data e horário, pronta", "3. Recebimento, pronta", "4. Endereço"]);

  // Um anúncio só, o do stepper, com o nome que o rodapé mostra.
  await expect(footer).toHaveText("Etapa 4 de 4: Endereço");
  expect(await stepAnnouncements(page)).toEqual(["Etapa 4 de 4: Endereço"]);

  // O toque no Cliente: a etapa anda, o anúncio é um só, e o foco cai no campo da etapa.
  await triggers.nth(0).click();
  await expect(items.nth(0)).toHaveAttribute("aria-current", "true");
  await expect(footer).toHaveText("Etapa 1 de 4: Cliente");
  await expect.poll(() => stepAnnouncements(page)).toEqual(["Etapa 1 de 4: Cliente"]);
  await expect
    .poll(() => page.evaluate(() => {
      const el = document.activeElement;
      return el?.tagName === "INPUT" && Boolean(el.closest("[data-order-step='customer']"));
    }), { message: "o foco está num campo da etapa Cliente" })
    .toBe(true);

  // Pronta e atual: a da vez vence (a cor da casa), e o check da pronta fica.
  const primary = await themeColor(page, "bg-primary");
  const success = await themeColor(page, "bg-success");
  expect(primary).not.toBe(success);
  await expect(triggers.nth(0)).toHaveCSS("background-color", primary);
  await expect(items.nth(0).locator("[data-slot='icon']")).toBeVisible();
  await expect(triggers.nth(1), "a pronta que não é a da vez segue verde").toHaveCSS("background-color", success);

  // Teclado: a seta anda o foco para a etapa seguinte; o Enter a escolhe e leva ao gesto dela.
  await triggers.nth(1).focus();
  await page.keyboard.press("ArrowRight");
  await expect(triggers.nth(2)).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(items.nth(2)).toHaveAttribute("aria-current", "true");
  await expect(page.locator("[data-order-step='fulfillment'] [role='radio'][aria-checked='true']")).toBeFocused();
  await expect.poll(() => stepAnnouncements(page)).toEqual(["Etapa 3 de 4: Recebimento"]);
});
