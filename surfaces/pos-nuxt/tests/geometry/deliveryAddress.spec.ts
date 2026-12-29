import { expect, test, type Page } from "@playwright/test";

// O ENDEREÇO DE ENTREGA DO RECEBIMENTO, na grade da loja online (decisão do dono,
// 13/10): busca; rua; número e complemento; bairro e CEP; cidade e UF; instruções.
// A mesma peça em dois lugares: no cartão da etapa Endereço do assistente da encomenda
// (#2578, sem moldura) e no diálogo Recebimento (F8), aberto por cima dele.
// Do mesa ao celular, sem rolagem lateral, cada linha de campos borda a borda com a
// rua (D4) e os campos irmãos da mesma altura (D5); o erro da validação cabe numa
// linha sob a linha de campos. A comanda 12 do mock abre como encomenda com entrega
// (`MOCK_ADDRESS=1`), e a consulta de CEP é respondida pelo teste.
const SIZES = [
  { width: 1366, height: 768 },
  { width: 390, height: 844 },
] as const;

const ROOT = { card: '[data-order-step="address"]', dialog: '[role="dialog"]' } as const;
type Where = keyof typeof ROOT;

async function openAddress(page: Page, size: { width: number; height: number }, scheme: "light" | "dark", where: Where) {
  await page.setViewportSize(size);
  await page.emulateMedia({ reducedMotion: "reduce", colorScheme: scheme });
  await page.addInitScript((mode) => window.localStorage.setItem("pos-nuxt-color-mode", mode), scheme);
  await page.route("**/api/v1/geocode/cep/", (route) => route.fulfill({
    json: { postal_code: "86010-000", route: "Rua Pará", neighborhood: "Centro", city: "Londrina", state_code: "PR", formatted_address: "Rua Pará, Centro, Londrina/PR" },
  }));
  await page.goto("/");
  await page.getByRole("button", { name: /#12/ }).first().click();
  const root = page.locator(ROOT[where]);
  const search = root.locator('[data-focus-target="delivery-search"] input');
  if (where === "card") {
    await search.click({ timeout: 60_000 });
  } else {
    // F8 até o Recebimento abrir: no primeiro teste o `nuxt dev` ainda recarrega a
    // página depois de otimizar as dependências, e a tecla cairia no vazio.
    await expect(async () => {
      if (!(await search.isVisible())) await page.keyboard.press("F8");
      await expect(search).toBeFocused({ timeout: 3_000 });
    }).toPass({ timeout: 60_000 });
  }
  await search.fill("86010-000");
  await page.keyboard.press("Enter");
  await expect(root.locator('[data-focus-target="delivery-number"] input')).toBeFocused();
}

/**
 * O fundo de cada campo e o do que está atrás dele, já compostos (canvas de 1 px), e os
 * tons do tema: a página (`--ui-bg`) e o cartão (`--card`).
 */
async function fieldTones(page: Page, where: Where) {
  return page.evaluate((root) => {
    const ctx = document.createElement("canvas").getContext("2d", { willReadFrequently: true })!;
    const paint = (layers: string[]) => {
      ctx.clearRect(0, 0, 1, 1);
      for (const color of layers) { ctx.fillStyle = color; ctx.fillRect(0, 0, 1, 1); }
      return [...ctx.getImageData(0, 0, 1, 1).data].join(",");
    };
    const behind = (el: Element | null) => {
      const layers: string[] = [];
      for (let n = el; n; n = n.parentElement) {
        const color = getComputedStyle(n).backgroundColor;
        layers.unshift(color);
        if (paint([color]).endsWith(",255")) break;
      }
      return layers;
    };
    const theme = getComputedStyle(document.documentElement);
    const fields = [...(document.querySelector(root)?.querySelectorAll('[data-focus-target^="delivery-"] :is(input, button[role=combobox])') ?? [])];
    return {
      page: paint([theme.getPropertyValue("--ui-bg")]),
      card: paint([theme.getPropertyValue("--card")]),
      fields: fields.map((f) => ({ field: paint([...behind(f.parentElement), getComputedStyle(f).backgroundColor]), surface: paint(behind(f.parentElement)) })),
    };
  }, ROOT[where]);
}

/** Bordas e alturas dos campos do endereço, para conferir a grade. */
async function fieldBoxes(page: Page, where: Where) {
  return page.evaluate((root) => {
    const keys = ["search", "route", "number", "complement", "neighborhood", "postal_code", "city", "state", "instructions"];
    const out: Record<string, { left: number; right: number; height: number; top: number }> = {};
    for (const key of keys) {
      const block = document.querySelector(root)?.querySelector(`[data-focus-target="delivery-${key}"]`);
      const control = block?.querySelector("input, button");
      if (!control) continue;
      const r = control.getBoundingClientRect();
      out[key] = { left: r.left, right: r.right, height: r.height, top: r.top };
    }
    return out;
  }, ROOT[where]);
}

for (const where of ["card", "dialog"] as const) for (const scheme of ["light", "dark"] as const) {
  for (const size of SIZES) {
    test(`endereço da entrega no ${where === "card" ? "cartão" : "diálogo"} ${size.width}x${size.height} (${scheme}): a grade da loja, borda a borda, sem rolagem lateral`, async ({ page }) => {
      await openAddress(page, size, scheme, where);
      const root = page.locator(ROOT[where]);
      const boxes = await fieldBoxes(page, where);
      const rua = boxes.route!;
      // Cada linha começa e termina nas bordas da rua (D4).
      for (const [first, last] of [["number", "complement"], ["neighborhood", "postal_code"], ["city", "state"]] as const) {
        expect(Math.abs(boxes[first]!.left - rua.left), `${first} começa na borda da rua`).toBeLessThanOrEqual(1);
        expect(Math.abs(boxes[last]!.right - rua.right), `${last} termina na borda da rua`).toBeLessThanOrEqual(1);
        // Irmãos da mesma linha: mesma altura e mesmo topo (D5).
        expect(Math.abs(boxes[first]!.height - boxes[last]!.height)).toBeLessThanOrEqual(1);
        expect(Math.abs(boxes[first]!.top - boxes[last]!.top)).toBeLessThanOrEqual(1);
      }
      for (const key of ["search", "instructions"] as const) {
        expect(Math.abs(boxes[key]!.left - rua.left)).toBeLessThanOrEqual(1);
        expect(Math.abs(boxes[key]!.right - rua.right)).toBeLessThanOrEqual(1);
      }
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);

      // O campo leva o próprio fundo, o tom da página, sobre o cartão, no diálogo e no
      // cartão da etapa (dono, 19/12/2026: no cartão, o campo tinha a cor do chão).
      const tones = await fieldTones(page, where);
      expect(tones.fields.length).toBe(9);
      for (const { field, surface } of tones.fields) {
        expect(field, "o campo pinta o tom da página").toBe(tones.page);
        expect(surface, "atrás do campo está o cartão").toBe(tones.card);
      }

      // Sem o número, a confirmação aponta o campo, e a frase cabe numa linha só. No
      // cartão, quem confirma é o "Montar encomenda" do assistente.
      await page.locator(where === "card" ? "[data-order-complete]" : "[data-pos-fulfillment-confirm]").click();
      const message = root.locator("[data-pos-address-row-error]");
      await expect(message).toHaveText('Informe o número (ou "s/n").');
      const lines = await message.evaluate((el) => {
        const lineHeight = parseFloat(getComputedStyle(el).lineHeight);
        return Math.round(el.getBoundingClientRect().height / lineHeight);
      });
      expect(lines).toBe(1);
      await expect(root.locator('[data-focus-target="delivery-number"] input')).toBeFocused();
    });
  }
}
