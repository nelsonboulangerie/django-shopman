// O PIN tem 4 casas, sempre (dono, 21/12/2026, DEV-2026-1473): "se a pessoa digitar,
// digamos, 12 digitos, a tela vai mostrando mais campos de PIN, sabe? Não é pra
// acontecer isso!!! Se são 4 digitos, só quatro quadradinhos e ponto final!"
//
// O campo crescia até 8 casas para quem ainda tinha troca de PIN pendente
// (`pin_digits` nulo) e no "PIN atual" da troca. O teste digita 12 dígitos pelas
// três portas (teclado físico, pad na tela, troca de PIN) e conta as casas.
import { mountSuspended } from "@nuxt/test-utils/runtime";
import { afterEach, describe, expect, it } from "vitest";
import { nextTick } from "vue";

import OperatorIdentify from "../../app/components/OperatorIdentify.vue";
import OperatorPinChange from "../../app/components/OperatorPinChange.vue";
import { PICK_QUIET_MS } from "../../app/composables/useIdentityCapture";

const DOZE = "123456789012";

let mounted: Awaited<ReturnType<typeof mountSuspended>> | null = null;

afterEach(() => {
  mounted?.unmount();
  mounted = null;
  document.body.innerHTML = "";
});

const boxes = () =>
  Array.from(document.querySelectorAll<HTMLInputElement>("[data-operator-pin-field] input")).filter(
    (box) => box.getAttribute("aria-hidden") !== "true" && box.type !== "hidden",
  );
const filled = () => boxes().filter((box) => box.value === "●").length;

async function keys(text: string) {
  for (const key of text) {
    ((document.activeElement ?? document.body) as HTMLElement).dispatchEvent(
      new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true }),
    );
  }
  await nextTick();
  await nextTick();
}

describe("PIN de 4 casas, sempre", () => {
  // Quem ainda tem a troca pendente chega sem `pin_digits`: era quem via o campo crescer.
  const davi = { username: "davi", name: "Davi Sousa", pin_digits: null };

  it("12 dígitos no teclado físico: 4 casas, 4 bolinhas, e entra com os 4 primeiros", async () => {
    mounted = await mountSuspended(OperatorIdentify, {
      props: { people: [davi] },
      attachTo: document.body,
      global: { stubs: { Icon: true } },
    });
    await mounted.find("button").trigger("click");

    await keys(DOZE);

    expect(boxes()).toHaveLength(4);
    expect(filled()).toBe(4);
    await new Promise((resolve) => setTimeout(resolve, PICK_QUIET_MS + 40));
    expect(mounted.emitted("pin")?.[0]?.[0]).toMatchObject({ username: "davi", pin: "1234" });
  });

  it("12 toques no pad da tela: 4 casas, 4 bolinhas", async () => {
    mounted = await mountSuspended(OperatorIdentify, {
      props: { people: [davi], badgeEnabled: false },
      attachTo: document.body,
      global: { stubs: { Icon: true } },
    });
    await mounted.find("button").trigger("click");

    for (const digit of DOZE) {
      const button = mounted.findAll("button").find((b) => b.text() === digit);
      await button!.trigger("click");
    }

    expect(boxes()).toHaveLength(4);
    expect(filled()).toBe(4);
  });

  it("o leitor de crachá segue lendo: 12 hexadecimais e Enter destravam, e o PIN de antes volta", async () => {
    mounted = await mountSuspended(OperatorIdentify, {
      props: { people: [davi] },
      attachTo: document.body,
      global: { stubs: { Icon: true } },
    });
    await mounted.find("button").trigger("click");
    await keys("12");

    // Rajada do leitor: as teclas sem espera e o Enter, no elemento focado.
    await keys("a1b2c3d4e5f6");
    expect(boxes()).toHaveLength(4);
    ((document.activeElement ?? document.body) as HTMLElement).dispatchEvent(
      new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }),
    );
    await nextTick();
    await nextTick();

    expect(mounted.emitted("badge")).toEqual([["a1b2c3d4e5f6"]]);
    expect(boxes()).toHaveLength(4);
    expect(filled()).toBe(2);
  });

  it("troca de PIN: o PIN atual também para no quarto dígito", async () => {
    mounted = await mountSuspended(OperatorPinChange, {
      props: { operatorName: "Fran", forced: true },
      attachTo: document.body,
      global: { stubs: { Icon: true } },
    });

    await keys(DOZE);

    expect(boxes()).toHaveLength(4);
    expect(filled()).toBe(4);
  });
});
