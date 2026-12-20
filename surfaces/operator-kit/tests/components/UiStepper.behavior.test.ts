import { mountSuspended } from "@nuxt/test-utils/runtime";
import { afterEach, describe, expect, it } from "vitest";
import { nextTick } from "vue";

import UiStepper from "../../app/components/UiStepper.vue";

// DEV-2026-1452: o anúncio da etapa é só da peça, com o nome dela; e as travas que o
// revisor do #5539 achou sem teste (pronta e atual, fechada, teclado, foco do toque).
// Os eventos vão pelo `dispatchEvent` do DOM: o `trigger` do test-utils pula botão
// desabilitado e nunca chegaria à guarda da etapa fechada. A cor que vence na etapa
// pronta e atual se mede no Chromium (`pos-nuxt/tests/geometry/orderSteps.spec.ts`).

const ITEMS = [
  { title: "Cliente", done: true },
  { title: "Data e horário", done: true },
  { title: "Recebimento", done: false },
  { title: "Endereço", done: false, disabled: true },
];

type Mounted = Awaited<ReturnType<typeof mountSuspended>>;
let mounted: Mounted | null = null;
afterEach(() => {
  mounted?.unmount();
  mounted = null;
  document.body.innerHTML = "";
});

async function mount(props: Record<string, unknown>) {
  mounted = await mountSuspended(UiStepper, { attachTo: document.body, props: { items: ITEMS, size: "compact", ...props } });
  await nextTick();
  return mounted;
}
const triggers = () => [...document.body.querySelectorAll<HTMLButtonElement>("[data-slot='trigger']")];
const items = () => [...document.body.querySelectorAll("[data-slot='item']")];
const chosen = () => (mounted!.emitted("update:modelValue") ?? []).map(([value]) => value);
// O que o leitor de tela ouve quando a etapa muda: as regiões vivas que falam da etapa
// (o "Step N of M" do reka fica escondido pelo kit e não diz "Etapa").
const announcements = () =>
  [...document.body.querySelectorAll("[role='status'], [aria-live]")]
    .map((node) => node.textContent?.replace(/\s+/g, " ").trim() ?? "")
    .filter((text) => text.startsWith("Etapa"));
function mousedown(el: Element) {
  const event = new MouseEvent("mousedown", { bubbles: true, cancelable: true, button: 0 });
  el.dispatchEvent(event);
  return event;
}
// Tecla de verdade: desce e sobe (o grupo de rádio do reka marca a opção que recebe o
// foco enquanto uma seta está apertada).
function key(el: Element, name: string) {
  el.dispatchEvent(new KeyboardEvent("keydown", { key: name, bubbles: true, cancelable: true }));
  el.dispatchEvent(new KeyboardEvent("keyup", { key: name, bubbles: true, cancelable: true }));
}

describe("UiStepper: o anúncio e o comportamento da peça", () => {
  it("a etapa se anuncia uma vez só, com o número e o nome dela", async () => {
    const w = await mount({ modelValue: 1 });
    expect(announcements()).toEqual(["Etapa 2 de 4: Data e horário"]);
    await w.setProps({ modelValue: 0 });
    expect(announcements()).toEqual(["Etapa 1 de 4: Cliente"]);
  });

  it("a etapa pronta e atual é a da vez (a cor da casa) e segue com o check e o 'pronta'", async () => {
    await mount({ modelValue: 0 });
    const [cliente] = items();
    expect(cliente!.getAttribute("aria-current")).toBe("true");
    expect(triggers()[0]!.getAttribute("data-state")).toBe("active");
    expect(cliente!.querySelector("[data-slot='icon']"), "o check da pronta fica").not.toBeNull();
    expect(cliente!.querySelector("[data-slot='title']")?.textContent?.trim()).toBe("1. Cliente, pronta");
    // O tema da etapa da vez segue na peça; o verde da pronta não o troca no estado ativo.
    expect(triggers()[0]!.className).toContain("group-data-[state=active]:bg-primary");
    expect(triggers()[0]!.className).not.toContain("group-data-[state=active]:bg-success");
  });

  it("a etapa fechada não abre: nem no toque, nem no Enter, nem pelas setas", async () => {
    await mount({ modelValue: 2 });
    const endereco = triggers()[3]!;
    expect(endereco.disabled).toBe(true);
    mousedown(endereco);
    key(endereco, "Enter");
    expect(chosen()).toEqual([]);
    // A seta pula a fechada: da Recebimento, a última aberta, o foco não sai.
    triggers()[2]!.focus();
    key(triggers()[2]!, "ArrowRight");
    expect(document.activeElement).toBe(triggers()[2]);
  });

  it("com a peça inteira fechada (o Fim do dia), nenhuma etapa abre", async () => {
    await mount({ modelValue: 2, disabled: true });
    mousedown(triggers()[0]!);
    key(triggers()[0]!, "Enter");
    expect(chosen()).toEqual([]);
  });

  it("as setas andam o foco pelas etapas abertas e o Enter escolhe a etapa em foco", async () => {
    await mount({ modelValue: 0 });
    triggers()[0]!.focus();
    key(triggers()[0]!, "ArrowRight");
    expect(document.activeElement).toBe(triggers()[1]);
    key(triggers()[1]!, "ArrowRight");
    expect(document.activeElement).toBe(triggers()[2]);
    key(triggers()[2]!, "ArrowLeft");
    expect(document.activeElement).toBe(triggers()[1]);
    key(triggers()[1]!, "Enter");
    expect(chosen()).toEqual([1]);
  });

  it("o toque numa etapa a escolhe sem pôr o foco no botão: quem decide o foco é o fluxo", async () => {
    await mount({ modelValue: 0 });
    const event = mousedown(triggers()[2]!);
    expect(chosen()).toEqual([2]);
    expect(event.defaultPrevented, "o mousedown não leva o foco ao botão da etapa").toBe(true);
    expect(document.activeElement).not.toBe(triggers()[2]);
  });
});
