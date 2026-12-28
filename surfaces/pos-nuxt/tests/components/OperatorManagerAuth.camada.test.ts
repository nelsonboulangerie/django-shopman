// A assinatura do gerente fica POR CIMA do diálogo que a pediu (ensaio de 27/12/2026).
//
// Com a gaveta aberta, os três pontos do aviso pedem o gerente. O aviso é um `UiDialog`,
// que declara camada própria; a assinatura é um `NuxtModal`, que não declarava nenhuma.
// O pedido de PIN nascia por baixo, borrado e sem toque, e o balcão parava.
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { mountSuspended } from "@nuxt/test-utils/runtime";
import { afterEach, describe, expect, it } from "vitest";

import OperatorManagerAuth from "../../../operator-kit/app/components/OperatorManagerAuth.vue";
import PosDrawerLockDialog from "~/components/PosDrawerLockDialog.vue";

const THEME = readFileSync(resolve(process.cwd(), "../operator-kit/app/assets/css/operator-theme.css"), "utf8");
const mounted: Array<{ unmount: () => void }> = [];

afterEach(() => {
  for (const wrapper of mounted.splice(0)) wrapper.unmount();
  document.body.innerHTML = "";
});

/** A camada que a classe declara: `z-50` ou o papel do tema `z-[var(--op-layer-…)]`. */
function layerOf(element: Element | null | undefined): number {
  const [, fixed, role] = (element?.getAttribute("class") || "").match(/(?:^|\s)z-(?:(\d+)|\[var\((--[\w-]+)\)\])/) || [];
  if (fixed) return Number(fixed);
  return role ? Number(THEME.match(new RegExp(`${role}:\\s*(\\d+)`))?.[1]) : 0;
}

describe("OperatorManagerAuth: por cima da trava da gaveta", { timeout: 60_000 }, () => {
  it("o véu e o diálogo da assinatura não ficam abaixo do aviso da gaveta", async () => {
    mounted.push(await mountSuspended(PosDrawerLockDialog, { props: { open: true } }));
    mounted.push(await mountSuspended(OperatorManagerAuth, {
      props: { open: true, action: "drawer_unlock", managers: [{ username: "marina", name: "Marina" }] },
    }));
    await new Promise((done) => setTimeout(done, 50));

    const lock = document.querySelector('[role="alertdialog"]');
    const auth = document.querySelector("[data-drawer-manager-auth]");
    expect(lock).not.toBeNull();
    expect(auth).not.toBeNull();
    expect(layerOf(lock)).toBeGreaterThan(0);
    expect(layerOf(auth), "o diálogo da assinatura").toBeGreaterThanOrEqual(layerOf(lock));
    expect(layerOf(auth?.previousElementSibling), "o véu da assinatura").toBeGreaterThanOrEqual(layerOf(lock));
    // No empate de camada, quem vem depois no body fica por cima.
    expect(lock!.compareDocumentPosition(auth!) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });
});
