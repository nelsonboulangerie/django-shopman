import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

// O primary cheio do kit: branco sobre `--primary` no claro (4,95:1) e o texto escuro sobre
// o dourado no escuro (7,77:1). O hover do Nuxt UI 4.13 clareia o fundo com
// `hover:bg-primary/75`; no claro isso dá 3,07:1, abaixo do AA de 4,5:1 (issue #3351,
// medido no Fechar o dia do PDV a 1024 px). O conserto é no tema do kit, não em `:ui`
// por instância: um token `--primary-hover` por polaridade e o app.config do botão.

const theme = readFileSync(new URL("../app/assets/css/operator-theme.css", import.meta.url), "utf8");
const appConfig = readFileSync(new URL("../app/app.config.ts", import.meta.url), "utf8");

function block(selector: string): string {
  const start = theme.indexOf(`${selector} {`);
  expect(start, `bloco ${selector} no tema`).toBeGreaterThanOrEqual(0);
  return theme.slice(start, theme.indexOf("\n}", start));
}

function token(css: string, name: string): string | null {
  const match = css.match(new RegExp(`--${name}:\\s*(#[0-9a-fA-F]{6})`));
  return match?.[1] ?? null;
}

function luminance(hex: string): number {
  const channels = [1, 3, 5].map((index) => Number.parseInt(hex.slice(index, index + 2), 16) / 255);
  const [r, g, b] = channels.map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r! + 0.7152 * g! + 0.0722 * b!;
}

function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi! + 0.05) / (lo! + 0.05);
}

function blend(fg: string, bg: string, alpha: number): string {
  const channels = [1, 3, 5].map((index) => {
    const foreground = Number.parseInt(fg.slice(index, index + 2), 16);
    const background = Number.parseInt(bg.slice(index, index + 2), 16);
    return Math.round(foreground * alpha + background * (1 - alpha));
  });
  return `#${channels.map((value) => value.toString(16).padStart(2, "0")).join("")}`;
}

const THEMES = { claro: block(":root"), escuro: block(".dark") };

describe("o primary cheio passa o AA no hover, nos dois temas", () => {
  for (const [name, css] of Object.entries(THEMES)) {
    it(`tema ${name}: o token --primary-hover existe para o botão cheio`, () => {
      expect(token(css, "primary-hover"), `tema ${name}: --primary-hover`).not.toBeNull();
    });

    it(`tema ${name}: o rótulo sobre o hover passa 4,5:1`, () => {
      const foreground = token(css, "primary-foreground");
      const hover = token(css, "primary-hover");
      expect(foreground, `tema ${name}: --primary-foreground`).not.toBeNull();
      expect(hover, `tema ${name}: --primary-hover`).not.toBeNull();
      expect(contrast(foreground!, hover!)).toBeGreaterThanOrEqual(4.5);
    });
  }

  it("o botão primary solid usa o token no hover e no active, sem :ui por instância", () => {
    const solid = appConfig.match(/\{[^{}]*color:\s*"primary"[^{}]*variant:\s*"solid"[^{}]*\}/)?.[0] ?? "";
    expect(solid, "app.config.ts: botão primary solid").not.toBe("");
    expect(solid).toContain("hover:bg-(--primary-hover)");
    expect(solid).toContain("active:bg-(--primary-hover)");
  });

  it("o hover oficial de 75% era 3,07:1 no claro (a testemunha do defeito)", () => {
    const light = THEMES.claro;
    const primary = token(light, "primary");
    const foreground = token(light, "primary-foreground");
    expect(primary, "tema claro: --primary").not.toBeNull();
    expect(foreground, "tema claro: --primary-foreground").not.toBeNull();
    expect(contrast(foreground!, blend(primary!, "#ffffff", 0.75))).toBeCloseTo(3.07, 1);
  });
});
