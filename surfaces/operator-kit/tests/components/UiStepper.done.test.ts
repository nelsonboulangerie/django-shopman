import { mountSuspended } from "@nuxt/test-utils/runtime";
import { afterEach, describe, expect, it } from "vitest";
import { nextTick } from "vue";

import UiStepper from "../../app/components/UiStepper.vue";

// O stepper do kit é a peça de etapas de todo app de operador (DEV-2026-1446). O
// `NuxtStepper` só sabe "antes da atual"; o fluxo de verdade sabe o que está pronto:
// na encomenda do PDV o operador volta ao Cliente e a Data, já respondida, segue
// pronta adiante; no Fim do dia o caixa pulado fica por fazer antes da etapa atual.

let mounted: Awaited<ReturnType<typeof mountSuspended>> | null = null;
afterEach(() => {
  mounted?.unmount();
  mounted = null;
  document.body.innerHTML = "";
});

async function mount(props: Record<string, unknown>) {
  mounted = await mountSuspended(UiStepper, { attachTo: document.body, props });
  await nextTick();
  return document.body.querySelector("[data-slot='stepper-shell']")!;
}
const items = (root: Element) => [...root.querySelectorAll("[data-slot='item']")];
const title = (item: Element) => item.querySelector("[data-slot='title']")?.textContent?.trim();
const checked = (item: Element) => Boolean(item.querySelector("[data-slot='icon']"));
const trigger = (item: Element) => item.querySelector("[data-slot='trigger']")!.className;
const separator = (item: Element) => item.querySelector("[data-slot='separator']")?.className ?? "";

describe("UiStepper: a etapa pronta é a do fluxo, não a da posição", () => {
  it("a etapa pronta DEPOIS da atual tem o check e o verde; o leitor de tela ouve 'pronta'", async () => {
    const root = await mount({
      modelValue: 0,
      size: "control",
      items: [
        { title: "Cliente", done: true },
        { title: "Data e horário", done: true },
        { title: "Recebimento", done: false },
      ],
    });
    const [cliente, data, recebimento] = items(root);
    expect(cliente!.getAttribute("aria-current")).toBe("true");
    expect(checked(data!), "a Data, pronta, depois da etapa atual").toBe(true);
    expect(title(data!)).toBe("2. Data e horário, pronta");
    expect(trigger(data!)).toContain("bg-success");
    expect(separator(data!)).toContain("bg-success");
    expect(checked(recebimento!)).toBe(false);
    expect(title(recebimento!)).toBe("3. Recebimento");
    // `control`: o círculo na altura de controle da suíte (32 px) em toda largura.
    expect(trigger(cliente!)).toContain("size-8");
    expect(trigger(cliente!)).not.toMatch(/sm:size-/);
  });

  it("a etapa por fazer ANTES da atual fica neutra, sem check e sem a linha verde", async () => {
    const root = await mount({
      modelValue: 1,
      items: [
        { title: "Fechar caixa", done: false },
        { title: "Contar a vitrine", done: false },
        { title: "Fechar o dia", done: false },
      ],
    });
    const [caixa] = items(root);
    expect(caixa!.getAttribute("data-state")).toBe("completed");
    expect(checked(caixa!)).toBe(false);
    expect(trigger(caixa!)).toContain("group-data-[state=completed]:bg-elevated");
    expect(trigger(caixa!)).not.toContain("group-data-[state=completed]:bg-primary");
    expect(separator(caixa!)).toContain("group-data-[state=completed]:bg-accented");
  });
});
