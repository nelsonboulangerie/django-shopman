import { existsSync, readdirSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import type { Plugin } from "vitest/config";

/** A pasta `surfaces/`, com a barra final. */
export const SURFACES = fileURLToPath(new URL("../../../", import.meta.url));

/** Teste de tela ou de composable: monta o app dele, e só roda no job do app. */
const mountsItsApp = (file: string, source: string) =>
  /\/tests\/(?:components|composables|operator)\//.test(file) || /from "[^"]*support\/composableEnv"/.test(source);

/**
 * As travas dos apps irmãos que leem os arquivos do kit (caminhos relativos a `surfaces/`).
 *
 * O PR que muda só o kit não roda a suíte dos apps, e a trava do Gestor que varre os componentes
 * do kit só reprovava na fila (#6068). A lista sai do próprio teste: trava nova entra sozinha.
 */
export function siblingLocks(): string[] {
  return readdirSync(SURFACES, { withFileTypes: true })
    .filter((dir) => dir.isDirectory() && dir.name !== "operator-kit" && existsSync(`${SURFACES}${dir.name}/tests`))
    .flatMap((dir) =>
      readdirSync(`${SURFACES}${dir.name}/tests`, { recursive: true }).map((file) => `${dir.name}/tests/${file}`),
    )
    .filter((file) => file.endsWith(".test.ts"))
    .filter((file) => {
      const source = readFileSync(`${SURFACES}${file}`, "utf8");
      return (
        source.includes("operator-kit") &&
        /\b(?:readFileSync|readdirSync)\b/.test(source) &&
        !mountsItsApp(file, source)
      );
    })
    .sort();
}

/**
 * Resolve os imports da trava sem instalar o app dela: `~/` é o app do próprio arquivo, e pacote
 * (`@vue/compiler-sfc`) sai do `node_modules` do kit, o único que este job tem.
 */
export function resolveFromKit(): Plugin {
  return {
    name: "sibling-locks",
    enforce: "pre",
    async resolveId(id, importer) {
      if (!importer?.startsWith(SURFACES)) return;
      const app = importer.slice(SURFACES.length).split("/")[0];
      if (app === "operator-kit") return;
      if (/^[~@]\//.test(id)) return this.resolve(`${SURFACES}${app}/app/${id.slice(2)}`, importer, { skipSelf: true });
      if (/^@?[a-z]/.test(id) && !/^(?:node:|vitest$)/.test(id)) {
        return this.resolve(id, `${SURFACES}operator-kit/package.json`, { skipSelf: true });
      }
    },
  };
}
