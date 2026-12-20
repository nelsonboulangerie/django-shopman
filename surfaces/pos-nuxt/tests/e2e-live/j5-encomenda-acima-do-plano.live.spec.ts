// JORNADA J5 — encomenda de outro dia acima do plano (EXCELENCIA-PDV WP-E2, D-041).
//
// A Caixa (Fran) monta uma encomenda de 200 Baguette de Tradition para o próximo dia
// em que a loja abre (amanhã, ou a próxima data quando amanhã é dia fechado, #2976),
// contra o lote que o seed planeja para essa data. A linha mostra a fornada da data; o Validar fica travado com
// os dois números e pede o gerente; sem a assinatura nada fecha; a Gerente (Joyce),
// escolhida da lista, vê os dois números no diálogo e assina com o próprio PIN; "Na
// retirada" não aparece para outro dia. Tudo pela tela, no celular (375 px) e no
// balcão (1366 px). Como rodar: README.md desta pasta.
//
// O seed planeja a Baguette de Tradition para cada dia aberto da semana: 22, ou 28 na
// sexta e no sábado (`seedPlannedQty`). A régua é o lote planejado PARA a data; a sobra de hoje (que o seed deixa na vitrine) não entra em nenhum número.
//
// Cada passada DEVOLVE o lote no fim (#2981): a Fran cancela pela tela, com a Gerente,
// a encomenda de 200 que acabou de fechar. Sem isso a passada seguinte no mesmo banco
// (o outro tamanho, ou a rodada de amanhã) achava "Sem saldo para DD/MM" e parava.
//
// WP-E3 estende a jornada com a data SEM plano (D2 do dono): a Fran abre uma encomenda
// para daqui a dez dias, quando o seed ainda não planejou lote nenhum, e lança 30
// croissants. O tile não diz "Sem saldo"; a linha diz "Ainda sem lote planejado para
// DD/MM: vira pedido à Produção", e a encomenda fecha sem gerente. Ela também devolve o
// que prometeu (#5561): a Fran cancela os 30 croissants pela tela, com a Gerente. Sem
// isso cada passada somava 30 ao já prometido da data, e na terceira no mesmo banco o
// fechamento passava do teto proposto pela Produção (422 `preorder_over_proposed`).
import { audits } from "./support/audit";
import { seedPlannedQty } from "./support/nextOpenDay";
import { capture, cast, expect, test, type Page } from "./support/operator";
import {
  identifiesCustomer as identifiesCustomerOf,
  opensOrder,
  ordersQuantity as ordersQuantityOf,
  schedulesNextOpenDayPickup,
  schedulesPickupOn,
  tenDaysAhead,
  tileOf,
} from "./support/order";
import { cancelsPaidPreorder } from "./support/preorder";
import type { ChosenDay } from "./support/schedule";

const PRODUCT = process.env.PDV_LIVE_OVER_PLAN_PRODUCT || "Baguette de Tradition";
/** O lote do seed para a data escolhida (`PDV_LIVE_OVER_PLAN_PLANNED` fixa outro número). */
const plannedFor = (day: ChosenDay) => process.env.PDV_LIVE_OVER_PLAN_PLANNED || String(seedPlannedQty(22, day.iso));
const CUSTOMER = process.env.PDV_LIVE_OVER_PLAN_CUSTOMER || "Ana Ferreira";
const CUSTOMER_PHONE = process.env.PDV_LIVE_OVER_PLAN_PHONE || "43995555555";
const QTY = "200";

const identifiesCustomer = (page: Page) => identifiesCustomerOf(page, { name: CUSTOMER, phone: CUSTOMER_PHONE });
const ordersQuantity = (page: Page, product = PRODUCT, qty = QTY) => ordersQuantityOf(page, product, qty);

/**
 * O resto da auditoria do WP-E3: BORDA (a pílula cabe no tile, sem encostar), FOCO (o
 * tile recebe o foco do teclado com anel visível) e ALINHAMENTO (o fato da linha começa
 * onde começa o nome do item).
 */
async function auditsGeometry(page: Page, tileSelector: string | null) {
  const report = await page.evaluate((sel) => {
    const tile = sel ? (document.querySelector(sel) as HTMLElement | null) : null;
    const pill = tile?.querySelector("[data-pos-product-unplanned]") as HTMLElement | null;
    const fact = Array.from(document.querySelectorAll('[data-pos-line-plan="unplanned"]')).find((el) => (el as HTMLElement).offsetParent !== null) as HTMLElement | undefined;
    const name = fact?.closest("[data-item-select]")?.querySelector("[data-pos-line-name]") as HTMLElement | null;
    const box = (el: Element | null | undefined) => (el ? el.getBoundingClientRect() : null);
    const t = box(tile);
    const p = box(pill);
    if (tile) tile.focus({ focusVisible: true } as FocusOptions);
    const focused = document.activeElement === tile;
    const style = tile ? getComputedStyle(tile) : null;
    const ring = Boolean(style && ((style.outlineStyle !== "none" && Number.parseFloat(style.outlineWidth) > 0) || style.boxShadow !== "none"));
    return {
      pillInsideTile: Boolean(t && p && p.left >= t.left + 4 && p.right <= t.right - 4 && p.top >= t.top + 4),
      pill: p && [Math.round(p.left), Math.round(p.right)],
      tile: t && [Math.round(t.left), Math.round(t.right)],
      focused,
      ring,
      factLeft: box(fact) && Math.round(box(fact)!.left),
      nameLeft: box(name) && Math.round(box(name)!.left),
    };
  }, tileSelector);
  console.log(`AUDITORIA geometria e foco: ${JSON.stringify(report)}`);
  return report;
}

test.describe.configure({ mode: "serial" });

for (const device of ["phone", "counter"] as const) {
  test.describe(`J5 Encomenda acima do plano · ${device === "phone" ? "375 px" : "1366 px"}`, () => {
    test.use({ device });

    test("200 baguetes para o próximo dia aberto, acima do lote planejado: só o gerente libera", async ({ cashierAtCounter: page }, testInfo) => {
      test.setTimeout(8 * 60_000);
      await opensOrder(page);
      await identifiesCustomer(page);
      const chosen = await schedulesNextOpenDayPickup(page);
      const day = chosen.dayMonth;
      const PLANNED = plannedFor(chosen);
      await capture(page, testInfo, "encomenda-para-o-proximo-dia-aberto");

      await ordersQuantity(page);
      // 1 · A linha mostra a fornada da data e que o pedido passa dela.
      const fact = page.locator('[data-pos-line-plan="over"]').locator("visible=true").first();
      await expect(fact).toContainText(`Passa do plano: ${PLANNED} planejadas para ${day}`, { timeout: 30_000 });
      // A sobra de hoje não lastreia encomenda (dono, 18/11/2026): nenhum número além do plano.
      await expect(fact).not.toContainText("livres");
      await audits(page, "linha", '[data-pos-line-plan="over"] > span', { covered: false });
      await capture(page, testInfo, "linha-passa-do-plano");

      // 2 · No Pagamento: o aviso que trava diz os dois números; "Na retirada" não existe.
      // O Pagamento de sempre (no celular, "Outras formas" da folha da comanda).
      await page.getByRole("button", { name: /^Pagamento|^Outras formas/ }).locator("visible=true").first().click();
      await expect(page.getByRole("button", { name: /^Dinheiro/ }).locator("visible=true").first()).toBeVisible({ timeout: 30_000 });
      await expect(page.getByRole("button", { name: "Na retirada" })).toHaveCount(0);
      await page.getByRole("button", { name: /^Dinheiro/ }).and(page.locator(":enabled")).locator("visible=true").first().click();
      // Escolhida a forma, o que segura o botão é o plano, com os dois números.
      const block = page.getByText("A encomenda passa do plano. Só o gerente libera.").locator("visible=true").first();
      await expect(block).toBeVisible({ timeout: 30_000 });
      await expect(page.getByText(`${PRODUCT}: ${QTY} pedidas, ${PLANNED} planejadas para ${day}`).locator("visible=true").first()).toBeVisible();
      const ask = page.getByRole("button", { name: /^Pedir autorização/ }).locator("visible=true").first();
      await expect(ask).toBeEnabled({ timeout: 30_000 });
      await audits(page, "aviso", "li.border-warning > span > span", { covered: false });
      await capture(page, testInfo, "validar-travado");

      // 3 · Sem a assinatura não fecha: o diálogo abre, a Fran fecha, nada muda.
      await ask.click();
      const dialog = page.getByRole("dialog", { name: "Autorizar a venda" });
      await expect(dialog).toBeVisible({ timeout: 30_000 });
      await expect(dialog.locator("[data-over-plan-context]")).toContainText(`${QTY} pedidas, ${PLANNED} planejadas para ${day}`);
      // A captura espera a animação de entrada do diálogo terminar.
      await page.waitForFunction(() => document.getAnimations().every((animation) => animation.playState !== "running"));
      const context = await audits(page, "dialogo", "[data-over-plan-context] p", { covered: false });
      // Alinhamento: o quadro dos números bate borda com o aviso "Você continua como".
      const edges = await page.evaluate(() => {
        const ctx = document.querySelector("[data-over-plan-context]")!.getBoundingClientRect();
        const sibling = (document.querySelector("[data-over-plan-context]")!.parentElement!.firstElementChild as HTMLElement).getBoundingClientRect();
        return { ctx: [Math.round(ctx.left), Math.round(ctx.right)], alert: [Math.round(sibling.left), Math.round(sibling.right)] };
      });
      console.log(`AUDITORIA alinhamento do diálogo: ${JSON.stringify(edges)}`);
      expect(edges.ctx).toEqual(edges.alert);
      void context;
      await capture(page, testInfo, "gerente-ve-os-numeros");
      await page.keyboard.press("Escape");
      await expect(dialog).toBeHidden();
      await expect(block).toBeVisible();
      await expect(ask).toBeVisible();

      // 4 · A Gerente, escolhida da lista, assina com o próprio PIN, e a encomenda fecha.
      await ask.click();
      await expect(dialog).toBeVisible({ timeout: 30_000 });
      // O número da encomenda vem do fechamento: é ele que a passada cancela no fim. A
      // escuta nasce antes do PIN, porque o último dígito já pode fechar a venda.
      const closed = page.waitForResponse((r) => r.url().includes("/pos/sale/close/") && r.request().method() === "POST", { timeout: 90_000 });
      await dialog.getByRole("button", { name: new RegExp(cast.manager.name) }).first().click();
      for (const digit of cast.manager.pin) {
        await dialog.getByRole("button", { name: digit, exact: true }).click();
      }
      const confirm = dialog.getByRole("button", { name: /^Confirmar|^Autorizar/ }).first();
      if (await confirm.isVisible({ timeout: 2000 }).catch(() => false)) await confirm.click();
      await expect(dialog).toBeHidden({ timeout: 60_000 });
      const ref = String(((await (await closed).json()) as { order_ref?: string }).order_ref || "");
      expect(ref, "o fechamento devolve o número da encomenda").not.toBe("");
      await expect(page.getByText(/Encomenda registrada|CONFIRME COM O CLIENTE|Confirme com o cliente/).locator("visible=true").first())
        .toBeVisible({ timeout: 60_000 });
      await capture(page, testInfo, "encomenda-registrada");

      // 5 · O lote volta: a Fran cancela a encomenda que fechou, com a Gerente (#2981).
      await cancelsPaidPreorder(page, ref);
      await capture(page, testInfo, "encomenda-cancelada-lote-devolvido");
    });

    test("30 croissants para daqui a dez dias, sem lote planejado: vira pedido à Produção", async ({ cashierAtCounter: page }, testInfo) => {
      test.setTimeout(8 * 60_000);
      const target = tenDaysAhead();
      const note = `Ainda sem lote planejado para ${target.day}: vira pedido à Produção`;

      await opensOrder(page);
      await identifiesCustomer(page);
      await schedulesPickupOn(page, target);

      // 1 · A grade: o croissant não diz "Sem saldo"; diz que vira pedido à Produção.
      const search = page.getByPlaceholder(/Buscar produto/).locator("visible=true").first();
      await search.click();
      await search.pressSequentially("Croissant");
      const tile = tileOf(page, "Croissant");
      await expect(tile).toBeVisible({ timeout: 30_000 });
      await capture(page, testInfo, "grade-sem-plano");
      await expect(tile.locator("[data-pos-product-blocked]")).toHaveCount(0);
      await expect(tile.locator("[data-pos-product-unplanned]")).toContainText("Vira pedido à Produção", { timeout: 30_000 });
      await expect(tile.locator("[data-pos-product-unplanned]")).toHaveAttribute("title", note);
      await audits(page, "pilula", "[data-pos-product-unplanned] > span[aria-hidden]", { covered: false });
      const tileGeometry = await auditsGeometry(page, "button[data-pos-product]:has([data-pos-product-unplanned])");
      expect(tileGeometry.pillInsideTile, "a pílula cabe no tile, longe da borda").toBe(true);
      expect(tileGeometry.focused, "o tile recebe o foco do teclado").toBe(true);
      expect(tileGeometry.ring, "o foco do tile tem anel visível").toBe(true);
      await search.fill("");

      // 2 · A linha: 30 croissants, e o fato da data sem plano.
      await ordersQuantity(page, "Croissant", "30");
      const fact = page.locator('[data-pos-line-plan="unplanned"]').locator("visible=true").first();
      await expect(fact).toHaveText(note, { timeout: 30_000 });
      await audits(page, "linha", '[data-pos-line-plan="unplanned"] > span', { covered: false });
      const lineGeometry = await auditsGeometry(page, null);
      expect(lineGeometry.factLeft, "o fato da linha começa onde começa o nome").toBe(lineGeometry.nameLeft);
      await capture(page, testInfo, "linha-sem-plano");

      // 3 · Nada pede o gerente: o Validar fecha a encomenda em dinheiro.
      await page.getByRole("button", { name: /^Pagamento|^Outras formas/ }).locator("visible=true").first().click();
      await page.getByRole("button", { name: /^Dinheiro/ }).and(page.locator(":enabled")).locator("visible=true").first().click();
      await expect(page.getByText("A encomenda passa do plano. Só o gerente libera.")).toHaveCount(0);
      await capture(page, testInfo, "pagamento-sem-gerente");
      // O número da encomenda vem do fechamento: é ele que a passada cancela no fim.
      const closed = page.waitForResponse((r) => r.url().includes("/pos/sale/close/") && r.request().method() === "POST", { timeout: 90_000 });
      await page.getByRole("button", { name: /^Validar/ }).and(page.locator(":enabled")).locator("visible=true").first().click({ timeout: 30_000 });
      const ref = String(((await (await closed).json()) as { order_ref?: string }).order_ref || "");
      expect(ref, "o fechamento devolve o número da encomenda").not.toBe("");
      await expect(page.getByText(/Encomenda registrada|CONFIRME COM O CLIENTE|Confirme com o cliente/).locator("visible=true").first())
        .toBeVisible({ timeout: 60_000 });
      await capture(page, testInfo, "encomenda-registrada");

      // 4 · O prometido volta: a Fran cancela os 30 croissants, com a Gerente (#5561).
      await cancelsPaidPreorder(page, ref);
      await capture(page, testInfo, "encomenda-cancelada-promessa-devolvida");
    });
  });
}
