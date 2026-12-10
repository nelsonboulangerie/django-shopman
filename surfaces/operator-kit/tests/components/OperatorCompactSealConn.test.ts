// Aceite da issue #2664: o chip da conexão no selo compacto é um alvo de toque. Um toque
// diz o estado em português, sem jargão, e o que ele muda para quem opera; quando está
// ruim, diz o que fazer (O2). No main, o chip é um enfeite `aria-hidden` e o toque cai no
// trocador, então o painel não existe: estes `expect` falham por assertion.
import { mountSuspended } from "@nuxt/test-utils/runtime";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { nextTick } from "vue";

import OperatorCompactSeal from "../../app/components/OperatorCompactSeal.vue";

let mounted: Awaited<ReturnType<typeof mountSuspended>> | null = null;
const mount = async (props: Record<string, unknown>) => {
  mounted = await mountSuspended(OperatorCompactSeal, { props, attachTo: document.body });
  return mounted;
};
const panel = () => document.querySelector<HTMLElement>("[data-conn-state]");
async function openChip() {
  await mounted!.get("[data-conn-chip]").trigger("click");
  await nextTick();
}

describe("OperatorCompactSeal: o chip da conexão", () => {
  beforeEach(() => {
    useState<boolean>("suite-switcher-enabled").value = false;
    useState<boolean>("suite-switcher-open").value = false;
    useState<boolean>("suite-drawer-open").value = false;
  });
  afterEach(() => {
    mounted?.unmount();
    mounted = null;
  });

  it("é um alvo de toque com nome próprio, não um enfeite", async () => {
    await mount({ place: "Pedidos", tone: "calm" });
    const chip = mounted!.get("[data-conn-chip]");
    expect(chip.element.tagName).toBe("BUTTON");
    expect(chip.attributes("aria-label")).toContain("Atualiza de tempos em tempos");
  });

  it("calmo: um toque diz o estado em português e o que isso muda", async () => {
    await mount({ place: "Pedidos", tone: "calm" });
    await openChip();
    expect(panel(), "o toque no chip abre o estado da conexão").not.toBeNull();
    const text = panel()?.textContent ?? "";
    expect(text).toContain("Atualiza de tempos em tempos");
    expect(text).not.toMatch(/periódic/i);
    expect(text).toContain("última leitura");
  });

  it("ao vivo: um toque diz que a tela acompanha as mudanças na hora", async () => {
    await mount({ place: "Pedidos", tone: "live" });
    await openChip();
    expect(panel(), "o toque no chip abre o estado da conexão").not.toBeNull();
    expect(panel()?.textContent).toContain("As mudanças aparecem na tela na hora");
  });

  it("sem conexão (O2): um toque diz o que fazer", async () => {
    await mount({ place: "Pedidos", tone: "off" });
    await openChip();
    expect(panel(), "o toque no chip abre o estado da conexão").not.toBeNull();
    const text = panel()?.textContent ?? "";
    expect(text).toContain("Sem conexão");
    expect(text).toContain("Confira a rede do dispositivo");
  });

  it("leitura atrasada (O2): um toque também diz o que fazer", async () => {
    await mount({ place: "Pedidos", tone: "late" });
    await openChip();
    expect(panel(), "o toque no chip abre o estado da conexão").not.toBeNull();
    const text = panel()?.textContent ?? "";
    expect(text).toContain("Leitura atrasada");
    expect(text).toContain("confira a rede do dispositivo");
  });

  it("com a cadência escrita pelo app, o calmo não inventa atualização periódica", async () => {
    await mount({ place: "Painel", tone: "calm", connLabel: "Lê ao abrir e em Atualizar" });
    await openChip();
    expect(panel(), "o toque no chip abre o estado da conexão").not.toBeNull();
    expect(panel()?.textContent).toContain("Lê ao abrir e em Atualizar");
    expect(panel()?.textContent).not.toMatch(/tempos em tempos/);
  });
});
