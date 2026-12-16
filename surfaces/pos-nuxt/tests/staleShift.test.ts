import { describe, expect, it, vi } from "vitest";

import { staleShiftAlert } from "../app/presentation/staleShift";

// A gaveta de outro dia ainda aberta (DEV-2026-1258): a venda não para, mas os dias
// não se misturam em silêncio. Quem fecha ganha o caminho; quem não fecha, a quem chamar.
describe("staleShiftAlert", () => {
  const ontem = { has_open_shift: true, opened_before_today: true, opened_day_display: "14/12" };

  it("gaveta aberta hoje, fechada ou sem resposta do servidor: nenhum aviso", () => {
    expect(staleShiftAlert({ ...ontem, opened_before_today: false }, { canCloseShift: true })).toBeNull();
    expect(staleShiftAlert({ ...ontem, has_open_shift: false }, { canCloseShift: true })).toBeNull();
    expect(staleShiftAlert({ has_open_shift: true }, { canCloseShift: true })).toBeNull();
    expect(staleShiftAlert(null, { canCloseShift: true })).toBeNull();
  });

  it("a gerência, fora do Caixa: o dia e o link que abre o fechamento", () => {
    const alert = staleShiftAlert(ontem, { canCloseShift: true })!;
    expect(alert.color).toBe("warning");
    expect(alert.title).toBe("O caixa de 14/12 ainda está aberto.");
    expect(alert.description).toContain("As vendas de hoje estão entrando nele.");
    expect(alert.action).toEqual({ label: "Fechar o caixa de 14/12", to: "/session?close=1" });
  });

  it("a gerência, no Caixa: o gesto abre o fechamento ali mesmo", () => {
    const onClose = vi.fn();
    const alert = staleShiftAlert(ontem, { canCloseShift: true, onClose })!;
    expect(alert.action?.label).toBe("Fechar o caixa de 14/12");
    alert.action?.onSelect?.(new Event("click"));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("o operador: segue vendendo e sabe a quem chamar, sem botão que recusaria", () => {
    const alert = staleShiftAlert(ontem, { canCloseShift: false })!;
    expect(alert.title).toBe("O caixa de 14/12 ainda está aberto.");
    expect(alert.description).toContain("Dá para seguir vendendo; chame a gerência");
    expect(alert.action).toBeUndefined();
    expect(alert.noAction).toContain("gerência");
  });

  it("nenhum texto com travessão", () => {
    for (const can of [true, false]) {
      const alert = staleShiftAlert(ontem, { canCloseShift: can })!;
      expect(`${alert.title} ${alert.description}`).not.toMatch(/[—–]/);
    }
  });
});
