// Na escolha de quem opera, digitar número NÃO escolhe ninguém (dono, 21/12/2026,
// DEV-2026-1473): "no PDV, ficou só a Fran, porque? Cade o acesso da Joyce?". A lista
// era numerada, e quem digitava o PIN direto, sem tocar no nome, caía no teclado da
// primeira da lista (a Fran) sem perceber. A escolha é por toque, clique, ou setas e Enter.
import { mountSuspended } from "@nuxt/test-utils/runtime";
import { afterEach, describe, expect, it } from "vitest";
import { nextTick } from "vue";

import OperatorIdentify from "../../app/components/OperatorIdentify.vue";
import { PICK_QUIET_MS } from "../../app/composables/useIdentityCapture";

const people = [
  { username: "fran", name: "Fran", pin_digits: 4 },
  { username: "joyce", name: "Joyce", pin_digits: 4 },
];

let mounted: Awaited<ReturnType<typeof mountSuspended>> | null = null;

afterEach(() => {
  mounted?.unmount();
  mounted = null;
  document.body.innerHTML = "";
});

function press(key: string) {
  const event = new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true });
  ((document.activeElement ?? document.body) as HTMLElement).dispatchEvent(event);
  return event;
}

async function mount() {
  mounted = await mountSuspended(OperatorIdentify, {
    props: { people },
    attachTo: document.body,
    global: { stubs: { Icon: true } },
  });
  return mounted;
}

const names = () => mounted!.findAll("[data-operator-identify-person]").map((b) => b.text());
const padOpen = () => document.querySelector("[data-operator-pin-field]") !== null;

describe("escolha de quem opera: número não escolhe ninguém", () => {
  it("digitar o PIN direto, sem tocar no nome, não abre o teclado da Fran", async () => {
    await mount();

    // No ritmo de gente: cada dígito depois de uma pausa maior que a de um leitor.
    for (const key of "1234") {
      press(key);
      await new Promise((resolve) => setTimeout(resolve, PICK_QUIET_MS + 40));
    }
    await nextTick();

    expect(padOpen()).toBe(false);
    expect(names()).toEqual(["Fran", "Joyce"]);
    expect(mounted!.emitted("pick")).toBeUndefined();
    expect(mounted!.emitted("pin")).toBeUndefined();
  });

  it("a tela diz o gesto em uma linha, sem prometer número", async () => {
    await mount();

    const hint = mounted!.find("[data-operator-identify-hint]").text().replace(/\s+/g, " ");
    expect(hint).toContain("no seu nome para digitar o PIN");
    expect(mounted!.html()).not.toContain("Digite o número");
    expect(mounted!.find("[aria-keyshortcuts]").exists()).toBe(false);
  });

  it("setas movem o foco entre os nomes, e o Enter fica com o botão focado", async () => {
    await mount();

    press("ArrowDown");
    expect(document.activeElement?.textContent?.trim()).toBe("Fran");
    press("ArrowRight");
    expect(document.activeElement?.textContent?.trim()).toBe("Joyce");
    press("ArrowDown");
    expect(document.activeElement?.textContent?.trim()).toBe("Fran");
    press("ArrowUp");
    expect(document.activeElement?.textContent?.trim()).toBe("Joyce");

    // Enter num botão focado é o clique do navegador: a captura não o consome.
    expect(press("Enter").defaultPrevented).toBe(false);
    (document.activeElement as HTMLElement).click();
    await nextTick();
    expect(mounted!.emitted("pick")?.at(-1)?.[0]).toMatchObject({ username: "joyce" });
    expect(padOpen()).toBe(true);
  });

  it("a seta num campo de texto da moldura é do campo, não da lista", async () => {
    const dialog = document.createElement("div");
    dialog.setAttribute("role", "dialog");
    const motivo = document.createElement("input");
    dialog.append(motivo);
    document.body.append(dialog);
    mounted = await mountSuspended(OperatorIdentify, {
      props: { people },
      attachTo: dialog,
      global: { stubs: { Icon: true } },
    });
    motivo.focus();

    expect(press("ArrowLeft").defaultPrevented).toBe(false);
    expect(document.activeElement).toBe(motivo);
  });
});
