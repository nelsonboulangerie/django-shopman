import { expect, test, type Locator, type Page } from "@playwright/test";

// NO SUPORTE, TODO BLOCO DO CHAMADO ABERTO É CARTÃO `soft`, SEM BORDA (D1, seguimento do #5538):
// a superfície do diálogo faz o papel do cartão de fora. Contexto do chamado, cada mensagem e
// Decisões tinham `rounded border` ao lado dos blocos de campo já `soft`. CSS de verdade
// (getComputedStyle composto num canvas de 1 px), claro e escuro, no painel aberto pela barra do PDV.
// O mock do PDV não serve o Suporte: a rede do navegador responde com um chamado fixo.
// Retrato opcional para auditar à mão: `POS_CAPTURE_DIR=<pasta> npx playwright test ...`.

const AT = "2026-09-29T10:00:00Z";
const TICKET = {
  ref: "SUP-7", audience: "internal", type: "bug", priority: "normal", status: "triage",
  subject: "Impressora não imprime", description: "A impressora do caixa não imprime.",
  requester: "Ana", requester_role: "Caixa", context: { app: "pos", screen: "Venda", terminal_ref: "CX-1" },
  assignee: null, sla_due: null, review_at: null, approved_by: null, approved_at: null, approval_basis: "",
  ledger_ref: "", resolution: "", created_at: AT, updated_at: AT, closed_at: null,
  messages: [
    { id: 1, author: "Ana", body: "A impressora do caixa não imprime.", internal_note: false, channel: "app", ai_meta: {}, created_at: AT },
    { id: 2, author: "Bia", body: "Já troquei o cabo.", internal_note: true, channel: "app", ai_meta: {}, created_at: AT },
  ],
  decisions: [{ id: 1, decided_by: "Dono", decision: "defer", reason: "depois do Natal", created_at: AT }],
};
const CAPABILITIES = { create: true, triage: true, view_all: true, approve: true, link_dev: true, audit: true };

async function openTicket(page: Page, scheme: "light" | "dark"): Promise<Locator> {
  await page.route("**/api/v1/backstage/support/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    const body = path.endsWith("/capabilities/") ? CAPABILITIES
      : path.endsWith("/tickets/") ? { tickets: [TICKET] }
      : TICKET;
    return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
  });
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.emulateMedia({ reducedMotion: "reduce", colorScheme: scheme });
  await page.addInitScript((mode) => window.localStorage.setItem("pos-nuxt-color-mode", mode), scheme);
  await page.goto("/");
  // No primeiro teste o `nuxt dev` ainda recarrega a página ao otimizar as dependências; a
  // tentativa só clica no Suporte se o painel ainda não abriu (#5542).
  const list = page.locator("[data-support-list]");
  await expect(async () => {
    if (!(await list.isVisible())) await page.locator("[data-rail-support]").first().click({ timeout: 3_000 });
    await list.waitFor({ timeout: 3_000 });
  }).toPass({ timeout: 110_000 });
  await list.getByRole("button", { name: /Impressora não imprime/ }).click();
  const ticket = page.locator("[data-support-ticket]");
  await expect(ticket.getByText("Já troquei o cabo.")).toBeVisible();
  return ticket;
}

/** Cada bloco filho direto da coluna: a borda somada e o fundo composto, contra a superfície do diálogo. */
async function blocks(column: Locator) {
  return column.evaluate((root) => {
    const ctx = document.createElement("canvas").getContext("2d", { willReadFrequently: true })!;
    const paint = (layers: string[]) => {
      ctx.clearRect(0, 0, 1, 1);
      for (const color of layers) { ctx.fillStyle = color; ctx.fillRect(0, 0, 1, 1); }
      return [...ctx.getImageData(0, 0, 1, 1).data].join(",");
    };
    const behind = (el: Element | null, layers: string[] = []): string[] => {
      if (!el) return layers;
      const color = getComputedStyle(el).backgroundColor;
      return paint([color]).endsWith(",255") ? [color, ...layers] : behind(el.parentElement, [color, ...layers]);
    };
    return [...root.children].filter((el) => el.getBoundingClientRect().height > 0).map((el) => {
      const style = getComputedStyle(el);
      return {
        text: (el.textContent ?? "").trim().slice(0, 40),
        tag: el.tagName.toLowerCase(),
        border: ["top", "right", "bottom", "left"].reduce((sum, side) => sum + Number.parseFloat(style.getPropertyValue(`border-${side}-width`)), 0),
        block: paint(behind(el)),
        surface: paint(behind(el.parentElement)),
      };
    });
  });
}

for (const scheme of ["light", "dark"] as const) {
  test(`Suporte (${scheme}): Contexto, mensagens e Decisões são soft sem borda, como os blocos de campo`, async ({ page }) => {
    const ticket = await openTicket(page, scheme);
    await page.waitForTimeout(400);
    if (process.env.POS_CAPTURE_DIR) {
      await page.screenshot({ path: `${process.env.POS_CAPTURE_DIR}/suporte-chamado-1280x800${scheme === "dark" ? "-escuro" : ""}.png` });
    }
    const column = await blocks(ticket);
    const thread = await blocks(ticket.locator("[data-support-thread]"));
    console.log(`SUPORTE ${scheme}`, JSON.stringify({ column, thread }));
    const named = (list: typeof column, start: string) => list.find((b) => b.text.startsWith(start));
    const wanted = {
      "Contexto do chamado": named(column, "Contexto do chamado"),
      "mensagem": named(thread, "Ana"),
      "nota interna": named(thread, "Bia"),
      "Decisões": named(column, "Decisões"),
      "Triagem": named(column, "Triagem"),
    };
    for (const [label, block] of Object.entries(wanted)) {
      expect(block, `${label}: o bloco existe`).toBeTruthy();
      expect(block!.border, `${label}: o bloco do Suporte tem borda`).toBe(0);
      expect(block!.block, `${label}: o bloco destaca da superfície do diálogo (fundo soft)`).not.toBe(block!.surface);
    }
    // Uma linguagem só: o bloco sem campo tem o mesmo fundo do bloco de campo (Triagem).
    for (const label of ["Contexto do chamado", "mensagem", "nota interna", "Decisões"] as const) {
      expect(wanted[label]!.block, `${label}: fundo diferente do soft da Triagem`).toBe(wanted.Triagem!.block);
    }
  });
}
