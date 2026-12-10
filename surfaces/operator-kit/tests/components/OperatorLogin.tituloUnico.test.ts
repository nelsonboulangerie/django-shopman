import { readFileSync, readdirSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { mountSuspended } from "@nuxt/test-utils/runtime";
import { flushPromises } from "@vue/test-utils";
import { afterEach, describe, expect, it } from "vitest";

import OperatorLogin from "../../app/components/OperatorLogin.vue";

// Um título só no login (DEV-2026-303, #3708): o `DialogTitle` oculto do Modal é o
// nome do diálogo e o formulário desenhava um `h1` com a mesma frase. Com o reka-ui
// 2.11 o título oculto passou a contar como heading e o leitor de tela ouve duas
// vezes; os e2e da Cozinha e da Produção reprovam em strict mode. O conserto não muda
// a tela: no diálogo o texto visível deixa de ser heading; na página o `h1` fica.

const kitDir = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
const surfacesDir = resolve(kitDir, "..");
const root = resolve(surfacesDir, "..");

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
  return [...document.querySelectorAll("h1, h2, h3")].filter((el) => el.textContent?.trim() === text);
}

afterEach(() => {
  for (const wrapper of mounted.splice(0)) wrapper.unmount();
  document.body.innerHTML = "";
});

describe("login com um título só", () => {
  it("no diálogo, o DialogTitle oculto é o único heading", async () => {
    await mountLogin();
    await flushPromises();
    const headings = headingsWith("Entre para operar");
    expect(headings).toHaveLength(1);
    expect(headings[0]!.tagName).toBe("H2");
    expect(headings[0]!.id).toMatch(/^reka-dialog-title/);
  });

  it("no diálogo do Marketing (o marco main), também", async () => {
    await mountLogin({ role: "main" });
    await flushPromises();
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
    for (const dir of readdirSync(surfacesDir)) {
      let manifest: { dependencies?: Record<string, string>; devDependencies?: Record<string, string> };
      try {
        manifest = JSON.parse(readFileSync(join(surfacesDir, dir, "package.json"), "utf8"));
      } catch {
        continue;
      }
      const declared = manifest.dependencies?.["reka-ui"] ?? manifest.devDependencies?.["reka-ui"];
      if (declared) expect(declared, dir).toBe("2.11.0");
    }
    const dependabot = readFileSync(join(root, ".github/dependabot.yml"), "utf8");
    expect(dependabot).not.toMatch(/dependency-name:\s*"reka-ui"\s*\n\s*versions:/);
    expect(dependabot).not.toMatch(/dependency-name:\s*"@nuxt\/ui"\s*\n\s*versions:/);
  });
});
