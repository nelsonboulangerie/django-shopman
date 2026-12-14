import { existsSync, readFileSync, readdirSync, statSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { twMerge } from "tailwind-merge";
import { compile } from "tailwindcss";
import { describe, expect, it } from "vitest";

// Texto da casa não se corta (#5119). O `truncate` dos slots do Nuxt UI são três
// propriedades, e quem o desfaz é a cascata, não o merge: até o tailwind-merge 3.7.1 o
// `text-clip` tirava o `truncate` da lista; da 3.7.3 em diante ele fica. Por isso a
// prova compila as classes com o Tailwind de verdade e lê a ordem em que as regras saem.

const kitDir = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const surfacesDir = resolve(kitDir, "..");
// A constante é lida do arquivo, sem `import`: este teste é aceite do trilho rápido e, na
// árvore de antes (sem o arquivo), tem de reprovar pelo `expect`, nunca por erro de import.
const own = join(kitDir, "app/presentation/wrapText.ts");
const WRAP_TEXT = (existsSync(own) ? readFileSync(own, "utf8") : "").match(/^export const WRAP_TEXT = "([^"]+)";$/m)?.[1] ?? "";
const classes = WRAP_TEXT.split(" ");

/** O valor que vence na cascata para a propriedade: a última regra, das classes dadas, que a declara. */
function winner(css: string, property: string): string {
  const declared = [...css.matchAll(new RegExp(`(?<![\\w-])${property}:\\s*([^;]+);`, "g"))];
  return declared.at(-1)?.[1]?.trim() ?? "";
}

function sources(dir: string, out: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    if (name === "node_modules" || name.startsWith(".")) continue;
    const path = join(dir, name);
    if (statSync(path).isDirectory()) sources(path, out);
    else if (/\.(vue|ts)$/.test(name)) out.push(path);
  }
  return out;
}

describe("WRAP_TEXT, o texto que quebra em vez de se cortar", () => {
  it("mora em presentation/wrapText.ts, com as três classes", () => {
    expect(classes).toEqual(["overflow-visible", "text-clip", "whitespace-normal"]);
  });

  it("desfaz as três propriedades do truncate na cascata do Tailwind", async () => {
    const compiler = await compile("@tailwind utilities;");
    const css = compiler.build(["truncate", ...classes]);
    expect(css).toContain(".truncate");
    expect(winner(css, "overflow")).toBe("visible");
    expect(winner(css, "text-overflow")).toBe("clip");
    expect(winner(css, "white-space")).toBe("normal");
  });

  it("sobrevive inteiro ao merge com o truncate do slot oficial", () => {
    const merged = twMerge("truncate", WRAP_TEXT).split(" ");
    expect(merged).toEqual(expect.arrayContaining(classes));
  });

  it("é o único lugar da suíte que escreve text-clip: ninguém desfaz o truncate pela metade", () => {
    const offenders: string[] = [];
    for (const app of readdirSync(surfacesDir)) {
      const appDir = join(surfacesDir, app, "app");
      try {
        statSync(appDir);
      } catch {
        continue;
      }
      for (const file of sources(appDir)) {
        if (file === own) continue;
        readFileSync(file, "utf8")
          .split("\n")
          .forEach((line, index) => {
            if (!/(?<![\w-])text-clip(?![\w-])/.test(line)) return;
            // A forma com seletor (`[&_x]:text-clip`) não cabe na constante: declara as três na mesma linha.
            const whole = /\]:text-clip/.test(line) && /\]:overflow-visible/.test(line) && /\]:whitespace-normal/.test(line);
            if (!whole) offenders.push(`${relative(surfacesDir, file)}:${index + 1}`);
          });
      }
    }
    expect(offenders).toEqual([]);
  });
});
