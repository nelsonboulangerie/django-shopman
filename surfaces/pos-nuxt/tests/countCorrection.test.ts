import { describe, expect, it } from "vitest";

import { managerAuthReason, managerAuthTitle } from "../../operator-kit/app/presentation/managerAuth";
import { countCorrectionView, noncashCorrectionView, noncashCountFromReview } from "../app/presentation/closing";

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

// Corrigir o cartão e o Pix de um caixa fechado (#5278): o mesmo gesto, partindo do que
// quem fechou digitou; arma com totais legíveis, ao menos um diferente, e o motivo.
describe("noncashCorrectionView", () => {
  const rows = [
    { method: "card", label: "Cartão", counted_display: "R$ 1.230,00", counted_q: 123000, reports_q: [100000, 23000] },
    { method: "pix", label: "Pix conferido no balcão", counted_display: "R$ 30,00", counted_q: 3000, reports_q: [] },
  ];
  const reason = "Digitei 230 no lugar de 250";

  it("parte do total de cada maquininha e do Pix registrados", () => {
    expect(noncashCountFromReview(rows)).toEqual({ card: ["1000,00", "230,00"], pix: "30,00" });
    expect(noncashCountFromReview([])).toEqual({ card: [""], pix: "" });
  });

  it("total novo e motivo: arma, e o gerente lê só o meio que muda, sem esperado", () => {
    const view = noncashCorrectionView({ rows, count: { card: ["1000,00", "250,00"], pix: "30,00" }, reason });
    expect(view.ready).toBe(true);
    expect(view.detail).toMatch(/^Cartão: de R\$\s1\.230,00 a R\$\s1\.250,00\. Motivo: Digitei 230 no lugar de 250\.$/);
    expect(view.detail).not.toMatch(/esperado|diferença|toler/i);
  });

  it("os mesmos totais, sem motivo ou ilegível: não arma", () => {
    const same = noncashCorrectionView({ rows, count: { card: ["1230,00"], pix: "30,00" }, reason });
    expect(same.ready).toBe(false);
    expect(same.error).toBe("São os mesmos totais da conferência registrada.");
    expect(noncashCorrectionView({ rows, count: { card: ["1250,00"], pix: "30" }, reason: " " }).ready).toBe(false);
    const torto = noncashCorrectionView({ rows, count: { card: ["12,,50"], pix: "30" }, reason });
    expect(torto.ready).toBe(false);
    expect(torto.error).not.toBe("");
  });

  it("Pix em branco vale zero, e zerar é correção legítima", () => {
    const view = noncashCorrectionView({ rows, count: { card: ["1230,00"], pix: "" }, reason: "O Pix caiu no QR" });
    expect(view.ready).toBe(true);
    expect(view.detail).toMatch(/^Pix conferido no balcão: de R\$\s30,00 a R\$\s0,00\./);
    expect(`${view.detail} ${view.error}`).not.toMatch(/[—–]/);
  });
});
