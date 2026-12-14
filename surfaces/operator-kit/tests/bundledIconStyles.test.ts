import { existsSync, readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { describe, expect, it } from "vitest";

// Aceite da DEV-2026-1193 (#5161): o CSS dos ícones do pacote do cliente entra no
// `<head>` na carga, numa folha só. O `@nuxt/icon` cria uma folha com `@layer` para cada
// ícone visto pela primeira vez (recalcula o documento inteiro no meio do toque), e só
// deixa de criar quando acha o seletor no documento: a folha do kit tem de sair com o
// MESMO seletor e a MESMA camada que ele escreveria.

const kit = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const utilPath = resolve(kit, "app/utils/bundledIconStyles.ts");
const pluginPath = resolve(kit, "app/plugins/iconStyles.client.ts");

const icon = { body: '<path fill="none" stroke="currentColor" d="M1 1h22v22H1z"/>', width: 24, height: 24 };
const moduleOptions = { cssSelectorPrefix: "i-", cssWherePseudo: true, cssLayer: "base" };

type Util = {
  bundledIconStyleSheet: (icons: unknown[], options?: Record<string, unknown>) => string;
  iconCssSelector: (name: string, prefix?: string) => string;
};

async function loadUtil(): Promise<Util> {
  expect(existsSync(utilPath), "o kit escreve a folha única dos ícones").toBe(true);
  return (await import(/* @vite-ignore */ pathToFileURL(utilPath).href)) as Util;
}

describe("ícones do pacote do cliente: uma folha só, na carga", () => {
  it("o seletor sai igual ao do @nuxt/icon (é por ele que o módulo deixa de criar folha)", async () => {
    const { iconCssSelector } = await loadUtil();
    expect(iconCssSelector("lucide:eye-off")).toBe(".i-lucide\\:eye-off");
    expect(iconCssSelector("lucide:arrow-up-right", "i-")).toBe(".i-lucide\\:arrow-up-right");
  });

  it("todos os ícones entram numa camada só, com a regra que o módulo escreveria", async () => {
    const { bundledIconStyleSheet } = await loadUtil();
    const css = bundledIconStyleSheet(
      [
        ["lucide:eye-off", icon],
        ["lucide:arrow-up-right", icon],
      ],
      moduleOptions,
    );
    expect(css.match(/@layer/g)).toHaveLength(1);
    expect(css.startsWith("@layer base {")).toBe(true);
    expect(css).toContain(":where(.i-lucide\\:eye-off){");
    expect(css).toContain(":where(.i-lucide\\:arrow-up-right){");
    // A regra é a máscara do modo CSS: a aparência não muda.
    expect(css).toContain("mask-image:var(--svg)");
    expect(css).toContain("background-color:currentColor");
  });

  it("sem ícone não há folha; sem camada configurada, a regra sai sem camada", async () => {
    const { bundledIconStyleSheet } = await loadUtil();
    expect(bundledIconStyleSheet([], moduleOptions)).toBe("");
    const css = bundledIconStyleSheet([["lucide:eye-off", icon]], { cssWherePseudo: false });
    expect(css.startsWith(".i-lucide\\:eye-off{")).toBe(true);
  });

  it("o plugin abre o pacote do próprio módulo e cria UMA folha, só no modo CSS", () => {
    expect(existsSync(pluginPath), "o plugin de carga existe").toBe(true);
    const source = readFileSync(pluginPath, "utf8");
    expect(source).toContain('from "#build/nuxt-icon-client-bundle"');
    expect(source).toContain('options?.mode !== "css"');
    expect(source.match(/document\.createElement\("style"\)/g)).toHaveLength(1);
    // Com camada, a folha vai para o fim do `<head>`, como as do módulo: posta antes da
    // folha do Tailwind, ela declararia `base` antes das outras camadas e mudaria a cascata.
    expect(source).toContain("options.cssLayer ? null : document.head.querySelector(");
  });

  it("o registro de ícones é um só: o plugin e o módulo leem a mesma cópia do @iconify/vue", () => {
    const config = readFileSync(resolve(kit, "nuxt.config.ts"), "utf8");
    const dedupe = config.match(/dedupe:\s*\[([^\]]*)\]/)?.[1] ?? "";
    expect(dedupe).toContain('"@iconify/vue"');
  });
});
