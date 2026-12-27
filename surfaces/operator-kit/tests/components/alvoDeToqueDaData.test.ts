// O campo de data se toca com o dedo: dia, mês, ano e o botão do calendário medem 32 px
// (DEV-2026-1718). A varredura de geometria só deixa de medir o que ninguém alcança.
import { mountSuspended } from "@nuxt/test-utils/runtime";
import { afterEach, describe, expect, it } from "vitest";

import UiDateField from "../../app/components/UiDateField.vue";
import { scanOperatorGeometry } from "../../visual/scanner";

const page = {
  evaluate: async <T, A>(callback: (argument: A) => T, argument: A) => callback(argument),
};

let mounted: Awaited<ReturnType<typeof mountSuspended>> | null = null;

afterEach(() => {
  mounted?.unmount();
  mounted = null;
  document.body.innerHTML = "";
});

/** Põe um controle na página e diz se a varredura de toque o reprova. */
async function reprova(tag: "input" | "button", size: [number, number], attributes: Record<string, string>) {
  const element = document.createElement(tag);
  element.id = "alvo";
  for (const [name, value] of Object.entries(attributes)) element.setAttribute(name, value);
  element.style.opacity = "1";
  const [width, height] = size;
  element.getBoundingClientRect = () =>
    ({ x: 10, y: 10, left: 10, top: 10, width, height, right: 10 + width, bottom: 10 + height, toJSON: () => ({}) }) as DOMRect;
  document.body.append(element);
  const findings = await scanOperatorGeometry(page as never, { touch: true, only: ["touch-target"] });
  element.remove();
  return findings.some(({ selector }) => selector === "#alvo");
}

const ESCONDIDO = { "aria-hidden": "true", tabindex: "-1" };

describe("a varredura de toque e o controle escondido", () => {
  it("não mede o que ninguém alcança: 1×1, recortado ou sem toque", async () => {
    expect(await reprova("input", [1, 1], ESCONDIDO)).toBe(false);
    expect(await reprova("input", [16, 28], { ...ESCONDIDO, style: "clip-path: inset(50%)" })).toBe(false);
    expect(await reprova("input", [16, 28], { ...ESCONDIDO, style: "pointer-events: none" })).toBe(false);
  });

  it("continua reprovando o botão à vista de 16×28 com aria-hidden e fora do Tab", async () => {
    expect(await reprova("button", [16, 28], ESCONDIDO)).toBe(true);
    expect(await reprova("input", [16, 28], ESCONDIDO)).toBe(true);
  });

  it("continua medindo o pequeno que falta um dos dois atributos", async () => {
    expect(await reprova("input", [1, 1], { "aria-hidden": "true" })).toBe(true);
    expect(await reprova("input", [1, 1], { tabindex: "-1" })).toBe(true);
  });
});

describe("os alvos do campo de data", () => {
  it("dia, mês, ano e o calendário nascem com 32 px; a barra entre eles não alarga", async () => {
    mounted = await mountSuspended(UiDateField, { attachTo: document.body, props: { label: "Data do preço" } });

    const segments = [...document.body.querySelectorAll("[data-slot='segment'][role='spinbutton']")];
    expect(segments).toHaveLength(3);
    for (const segment of segments) {
      expect([...segment.classList]).toEqual(expect.arrayContaining(["min-h-8", "not-data-[segment=literal]:min-w-8"]));
    }
    expect([...mounted.get("[data-slot='date-calendar-trigger']").element.classList]).toContain("size-8");
  });
});
