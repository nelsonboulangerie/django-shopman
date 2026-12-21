// O PIN completo se envia sozinho depois de `PICK_QUIET_MS` (#5594). Quem toca Confirmar
// antes disso já enviou: o envio sozinho tem de ficar desarmado, senão o mesmo PIN sai
// duas vezes (DEV-2026-1485). Medido na J7 do PDV (21/12/2026): a saída de caixa saiu
// assinada pelo toque e de novo pelo relógio, e o aviso da rede que caiu sumiu da tela.
import { mountSuspended } from "@nuxt/test-utils/runtime";
import { afterEach, describe, expect, it } from "vitest";

import OperatorIdentify from "../../app/components/OperatorIdentify.vue";
import { PICK_QUIET_MS } from "../../app/composables/useIdentityCapture";

let mounted: Awaited<ReturnType<typeof mountSuspended>> | null = null;

afterEach(() => {
  mounted?.unmount();
  mounted = null;
  document.body.innerHTML = "";
});

describe("Confirmar logo depois do quarto dígito", () => {
  it("envia o PIN uma vez só", async () => {
    mounted = await mountSuspended(OperatorIdentify, {
      props: { people: [{ username: "joyce", name: "Joyce Lima", pin_digits: 4 }], badgeEnabled: false },
      attachTo: document.body,
      global: { stubs: { Icon: true } },
    });
    await mounted.find("button").trigger("click");

    for (const digit of "1234") {
      await mounted.findAll("button").find((b) => b.text() === digit)!.trigger("click");
    }
    await mounted.find("button[aria-label='Confirmar']").trigger("click");
    expect(mounted.emitted("pin")).toHaveLength(1);

    await new Promise((resolve) => setTimeout(resolve, PICK_QUIET_MS + 60));
    expect(mounted.emitted("pin"), "o envio sozinho não repete o PIN que o Confirmar já enviou").toHaveLength(1);
  });
});
