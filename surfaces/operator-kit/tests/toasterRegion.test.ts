import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";

import { pt_br as ptBr } from "@nuxt/ui/locale";
import { ToastViewport } from "reka-ui";
import { describe, expect, it } from "vitest";

// O e2e do Gestor procura a região do toast pelo nome que o locale pt-BR do Nuxt UI 4.13
// monta com o viewport do reka-ui 2.11. Esta trava executa os dois pacotes instalados, sem
// navegador; o e2e deliveriesHouseRide continua sendo a observação no DOM.
describe("região do toast", () => {
  it("monta Notificações (F8) com o locale pt-BR e o hotkey do viewport", () => {
    // A ficha do reparo registra a decisão que esta trava executa; sem ela, o aceite falha no main.
    const caminhoDaFicha = resolve(process.cwd(), "../../docs/frentes/DEV-2026-1064.md");
    const ficha = existsSync(caminhoDaFicha) ? readFileSync(caminhoDaFicha, "utf8") : "";
    expect(ficha).toContain("## Decisões da auditoria #4839");
    expect(ficha).toContain("Notificações (F8)");

    // A ligação que a tela usa: o OperatorAppRoot passa o locale pt-BR ao NuxtApp.
    const appRoot = readFileSync(resolve(process.cwd(), "app/components/OperatorAppRoot.vue"), "utf8");
    expect(appRoot).toContain('import { pt_br as ptBr } from "@nuxt/ui/locale"');
    expect(appRoot).toContain(':locale="ptBr"');

    const props = (
      ToastViewport as unknown as {
        props: {
          label: { default: string };
          hotkey: { default: () => string[] };
        };
      }
    ).props;

    expect(props.hotkey.default()).toEqual(["F8"]);
    const template = ptBr.messages.toaster.viewport;
    expect(template).toBe("Notificações ({hotkey})");
    expect(template.replace("{hotkey}", props.hotkey.default().join("+"))).toBe("Notificações (F8)");
    expect(props.label.default.replace("{hotkey}", "F8")).toBe("Notifications (F8)");
  });
});
