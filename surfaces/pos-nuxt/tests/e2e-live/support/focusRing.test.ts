// A medida do anel de foco da J12 (#5548). Os valores são os que o Chromium devolve no
// `getComputedStyle(...).boxShadow` da busca de cliente (`ring-[3px]`, `shadow-xs`,
// `transition-[color,box-shadow]` do kit) ao longo da transição, quadro a quadro.
import { describe, expect, it } from "vitest";

import { ringDrawn, solidRingPx } from "./focusRing";

const NONE = "rgba(0, 0, 0, 0) 0px 0px 0px 0px";
const XS = "rgba(0, 0, 0, 0.05) 0px 1px 2px 0px";
const layer = (spread: string, alpha = "0.5") => `oklab(0.54416 0.0144128 0.0853969 / ${alpha}) 0px 0px 0px ${spread}`;
const shadow = (spread: string, alpha?: string) => [NONE, layer(spread, alpha), XS].join(", ");
const style = (boxShadow: string, outlineStyle = "none", outlineWidth = "0px") => ({ boxShadow, outlineStyle, outlineWidth });

// A transição medida no Chromium do Playwright (o da jornada), quadro a quadro, até os 3 px.
const TRANSITION = ["0px", "6.98976e-05px", "0.0983932px", "0.525532px", "1.37354px", "2.08463px", "2.90617px", "3px"];

describe("o anel de foco desenhado", () => {
  it("no primeiro quadro da transição o espalhamento é 0,00007 px: não há anel", () => {
    expect(solidRingPx(shadow("6.98976e-05px", "0"))).toBeLessThan(0.001);
    expect(ringDrawn(style(shadow("6.98976e-05px", "0")))).toBe(false);
  });

  it("ao longo da transição, uma vez desenhado, o anel não some", () => {
    const seen = TRANSITION.map((spread) => ringDrawn(style(shadow(spread))));
    expect(seen).toEqual([false, false, false, false, true, true, true, true]);
  });

  it("o anel inteiro tem 3 px; a sombra da caixa sozinha não é anel", () => {
    expect(solidRingPx(shadow("3px"))).toBe(3);
    expect(ringDrawn(style([NONE, NONE, XS].join(", ")))).toBe(false);
    expect(ringDrawn(style("none"))).toBe(false);
  });

  it("o contorno de 1 px ou mais também é anel", () => {
    expect(ringDrawn(style("none", "solid", "2px"))).toBe(true);
    expect(ringDrawn(style("none", "none", "3px"))).toBe(false);
  });
});
