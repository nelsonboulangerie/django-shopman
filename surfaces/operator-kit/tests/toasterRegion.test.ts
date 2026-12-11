import { pt } from "@nuxt/ui/locale";
import { ToastViewport } from "reka-ui";
import { describe, expect, it } from "vitest";

// O e2e do Gestor procura a região do toast pelo nome que o locale pt-BR do Nuxt UI 4.13
// monta com o viewport do reka-ui 2.11. Esta trava executa os dois pacotes instalados, sem
// navegador; o e2e deliveriesHouseRide continua sendo a observação no DOM.
describe("região do toast", () => {
  it("monta Notificações (F8) com o locale pt-BR e o hotkey do viewport", () => {
    const props = (
      ToastViewport as unknown as {
        props: {
          label: { default: string };
          hotkey: { default: () => string[] };
        };
      }
    ).props;

    expect(props.hotkey.default()).toEqual(["F8"]);
    const template = pt.messages.toaster.viewport;
    expect(template).toBe("Notificações ({hotkey})");
    expect(template.replace("{hotkey}", props.hotkey.default().join("+"))).toBe("Notificações (F8)");
    expect(props.label.default.replace("{hotkey}", "F8")).toBe("Notifications (F8)");
  });
});
