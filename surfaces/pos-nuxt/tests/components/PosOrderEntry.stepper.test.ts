import { afterEach, describe, expect, it } from "vitest";
import { mountSuspended } from "@nuxt/test-utils/runtime";
import PosOrderEntry from "~/components/PosOrderEntry.vue";

// Aceite (DEV-2026-1446): as etapas da encomenda são o stepper do kit; voltar ao Cliente
// não apaga o "pronta" das etapas já respondidas adiante.
// Aceite (DEV-2026-1452): a etapa se anuncia uma vez só ao leitor de tela, pelo stepper,
// com o nome que o rodapé mostra; e as travas da etapa fechada, do teclado e do foco do
// toque. Os eventos vão pelo `dispatchEvent` do DOM: o `trigger` do test-utils pula
// botão desabilitado e nunca chegaria à guarda da etapa fechada.

const props = {
  issue: "fulfillment" as const,
  scheduleLabel: "Sábado, 10h às 10h30",
  scheduleWindow: "10h às 10h30",
  loading: false,
  fulfillmentOptions: [
    { ref: "pickup" as const, label: "Retirada", description: "No balcão da loja", requires_address: false },
    { ref: "delivery" as const, label: "Entrega", description: "No endereço do cliente", requires_address: true },
  ],
  chosenFulfillment: "" as const,
};

let mounted: Awaited<ReturnType<typeof mountSuspended>> | null = null;
afterEach(() => {
  mounted?.unmount();
  mounted = null;
});

describe("encomenda: as etapas no stepper do kit", () => {
  it("é o stepper do kit, com a pronta marcada mesmo depois da etapa da vez", async () => {
    mounted = await mountSuspended(PosOrderEntry, { props });
    const w = mounted;
    expect(w.find("[data-slot='stepper-shell'][data-order-steps]").exists(), "a trilha é o UiStepper do kit").toBe(true);
    const items = () => w.findAll("[data-order-steps] [data-slot='item']");
    const titles = () => items().map((item) => item.find("[data-slot='title']").text());
    expect(titles()).toEqual(["1. Cliente, pronta", "2. Data e horário, pronta", "3. Recebimento"]);
    expect(items()[2]!.attributes("aria-current")).toBe("true");

    // Volta ao Cliente pelo toque na etapa: a Data, já respondida, segue pronta adiante.
    await items()[0]!.find("[data-slot='trigger']").trigger("mousedown", { button: 0 });
    expect(w.find("[data-order-step='customer']").isVisible()).toBe(true);
    expect(items()[0]!.attributes("aria-current")).toBe("true");
    expect(items()[1]!.find("[data-slot='icon']").exists(), "a Data segue com o check").toBe(true);
    expect(items()[1]!.find("[data-slot='trigger']").classes()).toContain("bg-success");
  });
});

const nav = (w: Wrapper) => w.findAll("[data-order-steps] [data-slot='trigger']").map((t) => t.element as HTMLButtonElement);
const currentTitle = (w: Wrapper) => w.find("[data-order-steps] [data-slot='item'][aria-current='true'] [data-slot='title']").text();
const visibleStep = (w: Wrapper) =>
  w.findAll("[data-order-step]").filter((s) => !(s.attributes("style") || "").includes("display: none")).map((s) => s.attributes("data-order-step"));
const settled = () => new Promise((resolve) => setTimeout(resolve, 50));
// O que o leitor de tela ouve quando a etapa muda: as regiões vivas que falam da etapa.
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
type Wrapper = Awaited<ReturnType<typeof mountSuspended>>;
async function mountOnBody(extra: Record<string, unknown>) {
  mounted = await mountSuspended(PosOrderEntry, { props: { ...props, ...extra }, attachTo: document.body });
  return mounted;
}

describe("encomenda: o anúncio e o comportamento do stepper", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });

  it("a etapa se anuncia uma vez só, pelo stepper, com o nome que o rodapé mostra", async () => {
    const w = await mountOnBody({});
    expect(w.find("[data-order-footer-step]").text()).toBe("Etapa 3 de 3: Recebimento");
    expect(announcements()).toEqual(["Etapa 3 de 3: Recebimento"]);
    mousedown(nav(w)[0]!);
    await settled();
    expect(w.find("[data-order-footer-step]").text()).toBe("Etapa 1 de 3: Cliente");
    expect(announcements()).toEqual(["Etapa 1 de 3: Cliente"]);
  });

  it("a etapa fechada não abre, nem no toque nem no Enter", async () => {
    const w = await mountOnBody({ issue: "customer" });
    const recebimento = nav(w)[2]!;
    expect(recebimento.disabled).toBe(true);
    mousedown(recebimento);
    key(recebimento, "Enter");
    await settled();
    expect(visibleStep(w)).toEqual(["customer"]);
    expect(currentTitle(w)).toBe("1. Cliente");
  });

  it("a pronta tocada vira a da vez sem perder o check; as setas andam e o Enter leva ao gesto da etapa", async () => {
    const w = await mountOnBody({ issue: "", chosenFulfillment: "pickup" });
    mousedown(nav(w)[0]!);
    await settled();
    expect(currentTitle(w)).toBe("1. Cliente, pronta");
    expect(w.find("[data-order-steps] [data-slot='item'][aria-current='true'] [data-slot='icon']").exists()).toBe(true);

    nav(w)[0]!.focus();
    key(nav(w)[0]!, "ArrowRight");
    expect(document.activeElement).toBe(nav(w)[1]);
    key(nav(w)[1]!, "ArrowRight");
    expect(document.activeElement).toBe(nav(w)[2]);
    key(nav(w)[2]!, "Enter");
    await settled();
    expect(visibleStep(w)).toEqual(["fulfillment"]);
    // O foco sai do stepper e cai na opção marcada da etapa (a Retirada).
    expect(document.activeElement).toBe(w.findAll("[data-order-fulfillment-options] [role='radio']")[0]!.element);
  });

  it("o toque numa etapa põe o foco no gesto dela, não no botão da etapa", async () => {
    const w = await mountOnBody({ issue: "", chosenFulfillment: "pickup" });
    mousedown(nav(w)[0]!);
    await settled();
    const event = mousedown(nav(w)[2]!);
    await settled();
    expect(event.defaultPrevented, "o mousedown não leva o foco ao botão da etapa").toBe(true);
    expect(visibleStep(w)).toEqual(["fulfillment"]);
    expect(document.activeElement).toBe(w.findAll("[data-order-fulfillment-options] [role='radio']")[0]!.element);
  });
});
