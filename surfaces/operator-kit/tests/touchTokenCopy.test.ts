import { readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

// O token `--spacing-control` mede 32 px desde 09/10/2026 (decisão do dono, opção 1:
// campos e botões na altura `md` em todos os apps). O kit ainda chamava de "44 px" o
// token em comentários e nomes de teste; quem lê o código aprendia a altura errada.
//
// A régua: nos arquivos de `app/` e `tests/`, só os lugares onde 44 px EXISTE de
// verdade podem citá-lo, e a lista abaixo diz de onde ele vem em cada um. Citar o
// token como 44 px (ou um nome de teste que promete 44 e confere `min-h-control`)
// volta a reprovar.

const here = dirname(fileURLToPath(import.meta.url));
const kit = resolve(here, "..");
const THIS_FILE = "tests/touchTokenCopy.test.ts";

/** Onde 44 px existe no código, com a fonte de cada um. */
const WHERE_44_EXISTS: Record<string, string> = {
  "app/app.config.ts": "o fechar do aviso (20 px + 2 × 12 px de after:-inset-3; #2746)",
  "app/components/OperatorCompactBar.vue": "ícone da linha compacta com size-11",
  "app/components/OperatorFilterPanel.vue": "gatilho fantasma com size-11",
  "app/components/OperatorNumpad.vue": "tecla compacta com h-11",
  "app/components/OperatorPinPad.vue": "tecla baixa com --op-pin-key: 2.75rem",
  "app/components/OperatorSuiteRail.vue": "iniciais do rail com size-11",
  "app/components/RailSection.vue": "item do rail com altura ≥ 44 px",
  "app/components/UiCheckbox.vue": "alvo do checkbox (20 px + 2 × 12 px de after:-inset-3)",
  "app/components/UiSwitch.vue": "alvo do switch (44 × 44 pelo after sobre o trilho)",
  "app/composables/useAlertDismissals.ts": "o fechar de 32 px com after:-inset-1.5",
  "tests/alertCloseTarget.test.ts": "a conta do alvo do fechar (#2746)",
  "tests/components/OperatorFilterPanel.test.ts": "o gatilho fantasma com size-11",
  "tests/components/SuiteChrome.test.ts": "as iniciais do rail com size-11",
};

function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return sources(path);
    return /\.(vue|ts)$/.test(name) ? [path] : [];
  });
}

describe("operator-kit: o token de altura é 32 px, não 44 px", () => {
  const files = [...sources(join(kit, "app")), ...sources(join(kit, "tests"))];

  it("só cita 44 px onde ele existe, com a fonte na lista", () => {
    const offenders: string[] = [];
    for (const path of files) {
      const relativePath = relative(kit, path);
      if (relativePath === THIS_FILE) continue;
      const text = readFileSync(path, "utf8");
      if (/\b44\s*px\b/i.test(text) && !(relativePath in WHERE_44_EXISTS)) {
        offenders.push(relativePath);
      }
    }
    expect(offenders, "arquivo novo chamando o token de 44 px").toEqual([]);
  });

  it("a lista de 44 px reais não envelhece: cada arquivo ainda cita o número", () => {
    const stale = Object.keys(WHERE_44_EXISTS).filter((relativePath) => {
      const path = join(kit, relativePath);
      return !/\b44\s*px\b/i.test(readFileSync(path, "utf8"));
    });
    expect(stale, "arquivo saiu da lista? 44 px não aparece mais nele").toEqual([]);
  });
});
