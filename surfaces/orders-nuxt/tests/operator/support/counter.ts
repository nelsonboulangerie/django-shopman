import type { Locator, Page } from "@playwright/test";

// Os gestos das jornadas que atravessam as telas (tests/operator/ensaio).

/** O diálogo de assinatura do gerente (`OperatorManagerAuth` do operator-kit) aberto. */
export const signature = (page: Page): Locator =>
  page.locator("[data-drawer-manager-auth]").filter({ visible: true }).last();

/** Toda recusa do servidor a um gesto da tela, com a frase dele: vai para o log da jornada. */
export function logsRefusals(page: Page, who: string): void {
  page.on("response", async (response) => {
    if (response.request().method() !== "POST" || response.status() < 400) return;
    const body = (await response.text().catch(() => "")).slice(0, 400);
    console.log(`${who}: ${new URL(response.url()).pathname} ${response.status()} ${body}`);
  });
}
