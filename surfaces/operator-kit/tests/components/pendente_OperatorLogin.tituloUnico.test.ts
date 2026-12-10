import { readFileSync, readdirSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { mountSuspended } from "@nuxt/test-utils/runtime";
import { flushPromises } from "@vue/test-utils";
import { afterEach, describe, expect, it, vi } from "vitest";

import OperatorLogin from "../../app/components/OperatorLogin.vue";

// Um título só no login (DEV-2026-303, issue #3708).
//
// O `NuxtModal` com `#content` mantém o `DialogTitle` oculto como nome do diálogo, e
// o formulário desenhava um `h1` com a MESMA frase. Com o reka-ui 2.11 o título
// oculto passou a contar como heading (o `VisuallyHidden` deixou de pôr
// `aria-hidden`): o leitor de tela ouvia "Entre para operar" duas vezes e os e2e da
// Cozinha e da Produção reprovavam em strict mode com dois elementos.
//
// O conserto não muda a tela: no diálogo, o texto visível do título deixa de ser
// heading (o `DialogTitle` oculto é o único); na página, o `h1` continua. O mesmo
// PR sobe o reka-ui e o @nuxt/ui, e tira a entrada que os segurava no Dependabot.

const kitDir = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
const surfacesDir = resolve(kitDir, "..");
const root = resolve(surfacesDir, "..");

function versionOf(spec: string): [number, number, number] {
  const match = spec.match(/(\d+)\.(\d+)\.(\d+)/);
  if (!match) throw new Error(`versão ilegível: ${spec}`);
  return [Number(match[1]), Number(match[2]), Number(match[3])];
}

function atLeast(actual: [number, number, number], floor: [number, number, number]): boolean {
  for (let i = 0; i < 3; i++) {
    if (actual[i]! !== floor[i]!) return actual[i]! > floor[i]!;
  }
  return true;
}

const mounted: { unmount: () => void }[] = [];

async function mountLogin(props: Record<string, unknown> = {}) {
  const wrapper = await mountSuspended(OperatorLogin, {
    props: { reloadOnSuccess: false, ...props },
    attachTo: document.body,
    global: { stubs: { Icon: true } },
  });
  mounted.push(wrapper);
  return wrapper;
}

function headingsWith(text: string) {
  return [...document.querySelectorAll("h1, h2, h3")].filter(
    (el) => el.textContent?.trim() === text,
  );
}

afterEach(() => {
  for (const wrapper of mounted.splice(0)) wrapper.unmount();
  document.body.innerHTML = "";
});

describe("login com um título só", () => {
  it("no diálogo, o DialogTitle oculto é o único heading com a frase", async () => {
    await mountLogin();
    await flushPromises();

    const headings = headingsWith("Entre para operar");
    expect(headings).toHaveLength(1);
    // O nome do diálogo é o `h2` do reka; o texto visível não é heading.
    expect(headings[0]!.tagName).toBe("H2");
    expect(headings[0]!.id).toMatch(/^reka-dialog-title/);
  });

  it("no diálogo do Marketing (o marco main), também é um título só", async () => {
    await mountLogin({ role: "main" });
    await flushPromises();

    // O Marketing é o único app que pede o marco: o diálogo nasce DENTRO dele, num
    // ramo diferente do OperatorLogin; os dois ramos precisam do mesmo conserto.
    const headings = headingsWith("Entre para operar");
    expect(headings).toHaveLength(1);
    expect(headings[0]!.tagName).toBe("H2");
  });

  it("na página, o h1 visível continua sendo o heading", async () => {
    await mountLogin({ mode: "page" });
    await flushPromises();

    const headings = headingsWith("Entre para operar");
    expect(headings).toHaveLength(1);
    expect(headings[0]!.tagName).toBe("H1");
  });

  it("o reka-ui e o @nuxt/ui sobem juntos, e o Dependabot não os segura", () => {
    const kit = JSON.parse(readFileSync(join(kitDir, "package.json"), "utf8"));
    expect(kit.devDependencies["reka-ui"]).toBe("2.11.0");
    expect(kit.dependencies["@nuxt/ui"]).toBe("^4.13.1");

    // A regra de uma versão por pacote: todos os apps que declaram reka-ui sobem.
    for (const dir of readdirSync(surfacesDir)) {
      let manifest: { dependencies?: Record<string, string>; devDependencies?: Record<string, string> };
      try {
        manifest = JSON.parse(readFileSync(join(surfacesDir, dir, "package.json"), "utf8"));
      } catch {
        continue;
      }
      const declared = manifest.dependencies?.["reka-ui"] ?? manifest.devDependencies?.["reka-ui"];
      // Pino exato: o @nuxt/ui 4.13 fixa 2.11.0, e o caret traria uma segunda cópia
      // do reka para o bundle (a faixa ^2.11.0 já resolveu 2.12.0 uma vez).
      if (declared) expect(declared, dir).toBe("2.11.0");
    }

    const dependabot = readFileSync(join(root, ".github/dependabot.yml"), "utf8");
    expect(dependabot).not.toMatch(/dependency-name:\s*"reka-ui"\s*\n\s*versions:/);
    expect(dependabot).not.toMatch(/dependency-name:\s*"@nuxt\/ui"\s*\n\s*versions:/);
  });
});
