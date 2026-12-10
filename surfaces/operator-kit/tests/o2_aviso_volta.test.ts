// O2 (Omotenashi-first, Constituição §0, ADR-053): o aviso fechado volta enquanto a
// causa durar. Aceite do trilho rápido (esquema §3.8): lê a fonte do cabeçalho, sem
// runtime Nuxt, porque a prova vermelho-verde roda o aceite também no main de antes.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const fonte = readFileSync(
  fileURLToPath(new URL("../app/components/OperatorPageHeader.vue", import.meta.url)),
  "utf8",
);

describe("OperatorPageHeader: a dispensa do aviso é temporária", () => {
  it("guarda o instante da chave, consulta a janela e poda a causa que saiu", () => {
    // A dispensa guarda chave -> instante, não uma lista que cresce para sempre.
    expect(fonte).toContain("dismissedAlerts");
    expect(fonte).not.toContain("dismissedAlertKeys");
    // A janela de 15 min é a mesma função do kit (`screenAlertDismissed`).
    expect(fonte).toContain(
      "screenAlertDismissed(dismissedAlerts.value[screenAlertKey(alert)], now)",
    );
    // A causa que sai da fonte poda a dispensa: se ela voltar, o aviso aparece na hora.
    expect(fonte).toContain("watch(screenAlerts");
    expect(fonte).toContain("screenAlertKey(alert)");
  });
});
