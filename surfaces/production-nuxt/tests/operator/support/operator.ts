import type { Page } from "@playwright/test";

import { managerSignsIn } from "../../../../operator-kit/tests/support/operatorGestures";
import { settled } from "./stack";

// Os gestos comuns aos apps de operador (a Gerente entra com senha, alguém trava, quem vai
// operar toca no próprio nome e digita o PIN) moram no operator-kit
// (operator-kit/tests/support/operatorGestures.ts, #2580), os mesmos do PDV ao vivo e do
// Gestor. Travar e desbloquear com o PIN são os do kit, reexportados daqui (#3407): só o
// kit desbloqueia. Aqui fica só o que é da Produção.
export { lockDevice, operatorUnlocksWithPin } from "../../../../operator-kit/tests/support/operatorGestures";

/** A Gerente libera um dispositivo novo: entra com usuário e senha e, quando o app oferece
 *  vincular o dispositivo a um posto, segue sem vincular (a Produção não pede posto):
 *  "Usar sem vincular" no diálogo do tablet, "Agora não" na faixa do celular. */
export async function managerReleasesDevice(page: Page): Promise<void> {
  await managerSignsIn(page);
  for (const name of ["Usar sem vincular", "Agora não"]) {
    const skip = page.getByRole("button", { name, exact: true }).first();
    if (await skip.isVisible().catch(() => false)) {
      await skip.click();
      await skip.waitFor({ state: "hidden", timeout: 30_000 });
    }
  }
  await settled(page);
}
