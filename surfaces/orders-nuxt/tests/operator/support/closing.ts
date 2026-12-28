import { expect, type Browser, type Page } from "@playwright/test";
import { managerBindsStation, managerSignsIn } from "./operator";
import { STATION, visible } from "./counter";
import { cast, roleContext, settled, stack } from "./stack";

// O caixa do começo ao fim: abre um novo, conta às cegas, e o dono lê a conferência.

/** O dono só entra para ler a conferência: é o único do elenco que a vê (`setup_operators`). */
const OWNER = { ...cast.manager, username: "admin", name: "Admin", password: "admin" };
const PIECES: Array<[number, string]> = [[20000, "notas de 200"], [10000, "notas de 100"], [5000, "notas de 50"], [2000, "notas de 20"], [1000, "notas de 10"], [500, "notas de 5"], [200, "notas de 2"], [100, "moedas de 1"], [50, "moedas de 0,50"], [25, "moedas de 0,25"], [10, "moedas de 0,10"], [5, "moedas de 0,05"]];

export const money = (q: number): string => (q / 100).toFixed(2).replace(".", ",");

/** O total da tela de pagamento, em centavos. */
export async function saleTotalQ(pos: Page): Promise<number> {
  const text = (await visible(pos.locator("[data-pos-total]")).textContent()) || "";
  return Number(/(\d+),(\d{2})/.exec(text)!.slice(1).join(""));
}

export const closeDialog = (pos: Page) => pos.getByRole("dialog", { name: "Fechar caixa" });

export async function asksToCloseDrawer(pos: Page): Promise<void> {
  await pos.goto("/session");
  await settled(pos);
  await visible(pos.getByRole("button", { name: /^Fechar caixa/ })).click();
  await expect(closeDialog(pos)).toBeVisible();
}

/** Fecha o caixa que o seed abriu e abre outro, para a conta ser só a da jornada. */
export async function opensFreshDrawer(pos: Page, floatQ: number): Promise<void> {
  await asksToCloseDrawer(pos);
  const closing = closeDialog(pos);
  await closing.getByLabel("Valor contado").fill("200,00");
  await closing.getByRole("button", { name: "Conferir e fechar" }).click();
  await closing.getByRole("button", { name: "Fechar o caixa" }).click();
  await expect(closing).toBeHidden({ timeout: 60_000 });
  await pos.goto("/session?open=1");
  await settled(pos);
  const opening = pos.getByRole("dialog", { name: "Abrir caixa" });
  await opening.getByLabel("Fundo de troco").fill(money(floatQ));
  await opening.getByRole("button", { name: "Abrir caixa e vender" }).click();
  await expect(visible(pos.getByRole("button", { name: /Próxima livre/ }))).toBeVisible({ timeout: 60_000 });
}

/** No Fim do dia, a gaveta peça por peça e o relatório da maquininha, e o caixa fecha. */
export async function countsAndCloses(pos: Page, drawerQ: number, cardQ: number, look?: () => Promise<void>): Promise<void> {
  await pos.goto("/session/closing");
  await settled(pos);
  let left = drawerQ;
  for (const [value, label] of PIECES) {
    const pieces = Math.floor(left / value);
    if (pieces) await visible(pos.getByLabel(`Quantidade de ${label}`, { exact: true })).fill(String(pieces));
    left -= pieces * value;
  }
  await visible(pos.locator("[data-noncash-card] input, input[data-noncash-card]")).fill(money(cardQ));
  await look?.();
  await visible(pos.locator("[data-closing-cash-confirm]")).click();
  await pos.getByRole("alertdialog").or(pos.getByRole("dialog")).filter({ hasText: `Fechar o caixa com R$ ${money(drawerQ)} contados?` })
    .getByRole("button", { name: "Fechar o caixa", exact: true }).click();
  await expect(visible(pos.locator("[data-closing-review]"))).toBeVisible({ timeout: 90_000 });
}

/** Zera as sobras da vitrine e segue para fechar o dia. */
export async function countsLeftovers(page: Page): Promise<void> {
  const leftovers = page.getByRole("textbox", { name: /^(Sobras|Vencido) de / }).filter({ visible: true });
  for (let i = 0; i < (await leftovers.count()); i += 1) await leftovers.nth(i).fill("0");
  await visible(page.locator("[data-closing-review]")).click();
}

/** O dono, na própria tela, no Fim do dia. */
export async function ownerOpensClosing(browser: Browser, clockAt: string): Promise<Page> {
  const owner = await (await roleContext(browser, stack.pos, false, clockAt)).newPage();
  await managerSignsIn(owner, OWNER);
  await managerBindsStation(owner, STATION);
  await owner.goto("/session/closing");
  await settled(owner);
  return owner;
}

/** O que o dono lê do caixa: o cartão contado é o esperado, e a gaveta bate. */
export async function ownerReadsBalanced(owner: Page, cardQ: number): Promise<void> {
  const ours = owner.locator("[data-closing-cash-review-shift]").filter({ visible: true, hasText: `contado R$ ${money(cardQ)}` });
  await expect(ours, "a conferência do caixa").toBeVisible({ timeout: 30_000 });
  await expect(ours).toContainText(`Cartão: contado R$ ${money(cardQ)}, esperado R$ ${money(cardQ)}, diferença R$ 0,00`);
  await expect(ours).toContainText("Diferença: R$ 0,00");
  await expect(ours.locator("[data-closing-noncash-verdict='outside'], [data-closing-cash-verdict='outside']")).toHaveCount(0);
}
