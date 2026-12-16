import { describe, expect, it } from "vitest";

import { managerAuthReason, managerAuthTitle } from "../../operator-kit/app/presentation/managerAuth";
import { countCorrectionView } from "../app/presentation/closing";

// Corrigir a contagem de um caixa fechado (DEV-2026-1259): o valor recontado, nunca a
// diferença; o gesto arma com valor legível, diferente do registrado, e com o motivo.
describe("countCorrectionView", () => {
  const base = { countedQ: 48000, raw: "500,00", reason: "Nota de R$ 20 achada sob a gaveta" };

  it("valor novo e motivo: arma, e o gerente lê de quanto a quanto e por quê", () => {
    const view = countCorrectionView(base);
    expect(view.ready).toBe(true);
    expect(view.error).toBe("");
    expect(view.detail).toMatch(/^A contagem passa de R\$\s480,00 a R\$\s500,00\. Motivo: Nota de R\$ 20 achada sob a gaveta\.$/);
  });

  it("sem motivo, sem valor ou com o mesmo valor: não arma", () => {
    expect(countCorrectionView({ ...base, reason: "  " }).ready).toBe(false);
    expect(countCorrectionView({ ...base, raw: "" }).ready).toBe(false);
    const same = countCorrectionView({ ...base, raw: "480" });
    expect(same.ready).toBe(false);
    expect(same.error).toBe("É o mesmo valor da contagem registrada.");
  });

  it("valor ilegível diz o que fazer; zero é contagem legítima", () => {
    const view = countCorrectionView({ ...base, raw: "12,,30" });
    expect(view.ready).toBe(false);
    expect(view.error).toBe("Valor ilegível. Use números, como 480,00.");
    expect(countCorrectionView({ ...base, raw: "0" }).ready).toBe(true);
  });

  it("caixa sem contagem registrada: nada a corrigir", () => {
    expect(countCorrectionView({ ...base, countedQ: null }).ready).toBe(false);
  });

  it("o diálogo do gerente nomeia o ato e mostra o detalhe", () => {
    expect(managerAuthTitle("cash_count_correction")).toBe("Autorizar a correção da contagem");
    const detail = countCorrectionView(base).detail;
    expect(managerAuthReason({ action: "cash_count_correction", detail })).toBe(detail);
    expect(managerAuthReason({ action: "cash_count_correction" })).toBe("A contagem do caixa fechado muda.");
  });

  it("nenhum texto com travessão", () => {
    const view = countCorrectionView({ ...base, raw: "480" });
    expect(`${view.error} ${countCorrectionView(base).detail}`).not.toMatch(/[—–]/);
  });
});
