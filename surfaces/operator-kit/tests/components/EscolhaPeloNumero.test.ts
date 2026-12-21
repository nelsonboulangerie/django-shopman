// Na escolha de quem opera, cada nome mostra o seu número e o número escolhe a pessoa
// (dono, 21/12/2026, DEV-2026-1491): "na tela de PIN, percebi que as opções de nomes de
// usuário perderam suas numerações de atalho". O #5597 tinha tirado o atalho sem a
// palavra dele; aqui ele volta como era antes.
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

function press(key: string, init: KeyboardEventInit = {}) {
  const event = new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true, ...init });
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

/** Os botões da lista de gente (cada um tem o nome como nome acessível). */
const personButtons = () =>
  mounted!.findAll("button").filter((b) => people.some((p) => b.attributes("aria-label") === p.name));
const padOpen = () => document.querySelector("[data-operator-pin-field]") !== null;
const quiet = () => new Promise((resolve) => setTimeout(resolve, PICK_QUIET_MS + 40));

describe("escolha de quem opera: o número ao lado do nome", () => {
  it("cada nome mostra o seu número e anuncia o atalho", async () => {
    await mount();

    const buttons = personButtons();
    expect(buttons.map((b) => b.text().replace(/\s+/g, ""))).toEqual(["1Fran", "2Joyce"]);
    expect(buttons.map((b) => b.attributes("aria-keyshortcuts"))).toEqual(["1", "2"]);
    expect(mounted!.text()).toContain("Digite o número para escolher");
  });

  it("digitar 1 escolhe a primeira da lista e abre o teclado do PIN dela", async () => {
    await mount();

    press("1");
    await quiet();
    await nextTick();

    expect(mounted!.emitted("pick")?.at(-1)?.[0]).toMatchObject({ username: "fran" });
    expect(padOpen()).toBe(true);
  });

  it("qualquer tecla logo depois do número desfaz a escolha (não houve silêncio)", async () => {
    await mount();

    press("1");
    press("Tab");
    await quiet();
    press("2");
    press("Control", { ctrlKey: true });
    await quiet();
    await nextTick();

    expect(mounted!.emitted("pick")).toBeUndefined();
    expect(padOpen()).toBe(false);
  });

  it("número fora da lista não escolhe ninguém", async () => {
    await mount();

    press("7");
    await quiet();
    await nextTick();

    expect(mounted!.emitted("pick")).toBeUndefined();
    expect(padOpen()).toBe(false);
  });
});
