import { existsSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import sharp from "sharp";
import { describe, expect, it } from "vitest";
import { OPERATOR_HEAD_LINKS, operatorHeadLinks, operatorRuntimeCachePattern, resolveOperatorPwa, withOperatorBase } from "../pwa.config";
import { operatorAppRootUrl } from "../appIdentity";
import { buildOperatorManifest, buildOperatorSuiteManifest } from "../server/utils/pwa";

// A suíte numa instalação só (ADR-052, DEV-2026-110): montado num caminho (`/pdv/`),
// cada app publica os próprios recursos sob o caminho e serve o MESMO manifesto
// "<casa> · Shopman". Na raiz do subdomínio (o que está no ar), nada muda.

const kitDir = resolve(dirname(fileURLToPath(import.meta.url)), "..");

describe("recursos do app sob o caminho da suíte", () => {
  it("withOperatorBase não mexe na raiz e prefixa o caminho montado", () => {
    expect(withOperatorBase("/favicon.svg?v=2", "/")).toBe("/favicon.svg?v=2");
    expect(withOperatorBase("/favicon.svg?v=2", "/pdv/")).toBe("/pdv/favicon.svg?v=2");
    expect(withOperatorBase("offline.html", "/pdv")).toBe("/pdv/offline.html");
  });

  it("na raiz, os links do <head> são os de sempre", () => {
    expect(operatorHeadLinks("/")).toEqual(OPERATOR_HEAD_LINKS);
    expect(OPERATOR_HEAD_LINKS.map((link) => link.href)).toEqual([
      "/manifest.webmanifest",
      "/pwa/apple-touch-icon-180x180.png?v=3",
      "/favicon.svg?v=2",
      "/favicon.ico?v=2",
    ]);
  });

  it("montado em /pdv/, manifesto e favicon são do PDV, e o ícone do iPhone é o ✦ da suíte", () => {
    expect(operatorHeadLinks("/pdv/").map((link) => link.href)).toEqual([
      "/pdv/manifest.webmanifest",
      "/pdv/suite/apple-touch-icon-180x180.png?v=1",
      "/pdv/favicon.svg?v=2",
      "/pdv/favicon.ico?v=2",
    ]);
  });

  it("ícones do app resolvidos sob o caminho", () => {
    const resolved = resolveOperatorPwa({ app: "pos", display: "standalone" } as never, "/pdv/");
    expect(resolved.identity.iconSrc).toBe("/pdv/pwa/pwa-64x64.png?v=3");
    expect(resolved.manifest.icons.every((icon) => icon.src.startsWith("/pdv/pwa/"))).toBe(true);
    const root = resolveOperatorPwa({ app: "pos", display: "standalone" } as never);
    expect(root.identity.iconSrc).toBe("/pwa/pwa-64x64.png?v=3");
  });

  it("a raiz de um app: origem do subdomínio, ou o caminho da suíte com ou sem barra", () => {
    expect(operatorAppRootUrl("https://pdv.boulangerie.com.br/?x=1")).toBe("https://pdv.boulangerie.com.br/");
    expect(operatorAppRootUrl("https://sistema.boulangerie.com.br/pdv/")).toBe("https://sistema.boulangerie.com.br/pdv/");
    // A base que o servidor manda vem sem a barra final (02/12/2026: todo tile caía na raiz).
    expect(operatorAppRootUrl("https://sistema.boulangerie.com.br/pos")).toBe("https://sistema.boulangerie.com.br/pos/");
    expect(operatorAppRootUrl("https://sistema.boulangerie.com.br")).toBe("https://sistema.boulangerie.com.br/");
    expect(operatorAppRootUrl("https://sistema.boulangerie.com.br/pdv/orders")).toBe("https://sistema.boulangerie.com.br/");
  });
});

describe("manifesto Nelson · Shopman", () => {
  const suite = buildOperatorSuiteManifest("Nelson", "#FCF6F1");

  it("um app instalado só: id, escopo e início na raiz, nome da casa · Shopman", () => {
    expect(suite).toMatchObject({
      id: "/",
      scope: "/",
      start_url: "/?source=pwa",
      name: "Nelson · Shopman",
      // O curto é o nome inteiro: é ele que o telefone propõe ao instalar.
      short_name: "Nelson · Shopman",
      theme_color: "#34373B",
    });
  });

  it("o id é o mesmo do manifesto por app: instalar pelo PDV ou pela Central dá o mesmo app", () => {
    const pos = buildOperatorManifest(resolveOperatorPwa({ app: "pos", display: "standalone" } as never));
    expect(suite.id).toBe(pos.id);
  });

  it("ícones relativos ao manifesto, servidos pela layer em suite/", async () => {
    for (const icon of suite.icons) {
      expect(icon.src.startsWith("suite/")).toBe(true);
      const file = resolve(kitDir, "public", icon.src.split("?")[0]!);
      expect(existsSync(file)).toBe(true);
      const { width, height } = await sharp(file).metadata();
      expect(`${width}x${height}`).toBe(icon.sizes);
    }
    expect(suite.icons.some((icon) => icon.purpose === "maskable")).toBe(true);
  });

  it("sem casa ainda (Django mudo), o nome é só Shopman", () => {
    expect(buildOperatorSuiteManifest("", "#FCF6F1").name).toBe("Shopman");
  });
});

describe("cache de runtime preso ao prefixo do app (gate de PWA)", () => {
  const origin = "https://sistema.boulangerie.com.br";
  const hit = (prefix: string, path: string) => {
    (globalThis as { self?: unknown }).self = { location: { origin } };
    return operatorRuntimeCachePattern(prefix)({ url: new URL(path, origin) });
  };

  it("na raiz: o texto que vai ao sw.js é o que o gate procura", () => {
    expect(operatorRuntimeCachePattern("/img/products/").toString()).toContain('startsWith("/img/products/")');
    expect(operatorRuntimeCachePattern("/fonts/").toString()).toContain('startsWith("/fonts/")');
  });

  it("na raiz: só o começo do caminho conta, nunca um trecho no meio", () => {
    expect(hit("/img/products/", "/img/products/pao.webp")).toBe(true);
    expect(hit("/img/products/", "/api/img/products/pao.webp")).toBe(false);
    expect(hit("/fonts/", "/fonts/a.woff2")).toBe(true);
    expect(hit("/fonts/", "/x/fonts/a.woff2")).toBe(false);
  });

  it("montado em /pdv/: só o prefixo do próprio app", () => {
    expect(hit("/pdv/img/products/", "/pdv/img/products/pao.webp")).toBe(true);
    expect(hit("/pdv/img/products/", "/img/products/pao.webp")).toBe(false);
    expect(hit("/pdv/img/products/", "/central/img/products/pao.webp")).toBe(false);
    expect(hit("/pdv/fonts/", "/pdv/fonts/a.woff2")).toBe(true);
  });

  it("outra origem nunca entra no cache", () => {
    (globalThis as { self?: unknown }).self = { location: { origin } };
    expect(operatorRuntimeCachePattern("/fonts/")({ url: new URL("https://cdn.example/fonts/a.woff2") })).toBe(false);
  });

  it("prefixo relativo ou sem barra final é erro de build", () => {
    expect(() => operatorRuntimeCachePattern("fonts/")).toThrow(TypeError);
    expect(() => operatorRuntimeCachePattern("/fonts")).toThrow(TypeError);
  });
});

describe("o service worker da raiz (a tela inicial) e os dos outros apps", () => {
  // O workbox apaga, ao ativar, todo precache cujo nome CONTÉM o escopo do SW. O escopo da
  // raiz (`https://sistema.<zona>/`) está contido no de todo app (`…/pdv/`): com a limpeza
  // ligada, cada atualização da tela inicial apagaria a tela sem conexão do PDV (medido na
  // bancada em 01/12/2026; o e2e da suíte prova o comportamento no navegador).
  it("na raiz não limpa precache; sob um caminho, limpa", async () => {
    const { readFileSync } = await import("node:fs");
    const source = readFileSync(resolve(kitDir, "pwa.config.ts"), "utf8");
    expect(source).toMatch(/cleanupOutdatedCaches:\s*baseURL !== "\/"/);
  });
});
