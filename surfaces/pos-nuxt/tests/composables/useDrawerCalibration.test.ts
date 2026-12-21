// Ligar a trava da gaveta num toque (DEV-2026-1483): o agente lê fechada, o PDV
// abre a gaveta pelo livro-caixa, o agente lê aberta e grava. Nunca lança, e toda
// falha diz o que aconteceu e o que fazer.
import { describe, expect, it, vi } from "vitest";

import { useDrawerCalibration } from "~/composables/useDrawerCalibration";

function make(opts: { closed?: string; opened?: string; open?: string } = {}) {
  const calibrate = vi.fn(async (step: "closed" | "open") => {
    const fail = step === "closed" ? opts.closed : opts.open;
    return fail ? { ok: false, reason: fail } : { ok: true, reason: "" };
  });
  const openDrawer = vi.fn(async () => (opts.opened ? { ok: false, reason: opts.opened } : { ok: true, reason: "" }));
  const onArmed = vi.fn();
  return { calibration: useDrawerCalibration({ calibrate, openDrawer, onArmed }), calibrate, openDrawer, onArmed };
}

describe("useDrawerCalibration", () => {
  it("fechada, abre pelo livro, aberta: a trava liga e o aviso é conferido de novo", async () => {
    const { calibration, calibrate, openDrawer, onArmed } = make();
    calibration.start();
    expect(calibration.open.value).toBe(true);

    await calibration.measure();

    expect(calibrate.mock.calls.map(([step]) => step)).toEqual(["closed", "open"]);
    expect(openDrawer).toHaveBeenCalledTimes(1);
    expect(calibrate.mock.invocationCallOrder[0]).toBeLessThan(openDrawer.mock.invocationCallOrder[0]!);
    expect(openDrawer.mock.invocationCallOrder[0]).toBeLessThan(calibrate.mock.invocationCallOrder[1]!);
    expect(calibration.state.value).toBe("armed");
    expect(calibration.message.value).toContain("Feche a gaveta");
    expect(onArmed).toHaveBeenCalledTimes(1);
  });

  it("sem leitura com a gaveta fechada, não abre a gaveta e diz o motivo e a saída", async () => {
    const { calibration, openDrawer, onArmed } = make({ closed: "a impressora nao devolveu nada" });
    await calibration.measure();

    expect(openDrawer).not.toHaveBeenCalled();
    expect(calibration.state.value).toBe("failed");
    expect(calibration.message.value).toContain("a impressora nao devolveu nada.");
    expect(calibration.message.value).toContain("Tente de novo");
    expect(onArmed).not.toHaveBeenCalled();
  });

  it("a gaveta que não abriu não vira medição", async () => {
    const { calibration, calibrate } = make({ opened: "Abra o caixa antes." });
    await calibration.measure();

    expect(calibrate).toHaveBeenCalledTimes(1);
    expect(calibration.state.value).toBe("failed");
    expect(calibration.message.value).toBe("A gaveta não abriu para a medição: Abra o caixa antes. Tente de novo.");
  });

  it("impressora que responde igual aberta e fechada: a verdade, e as vendas seguem", async () => {
    const { calibration, onArmed } = make({ open: "a impressora responde igual com a gaveta aberta e fechada" });
    await calibration.measure();

    expect(calibration.state.value).toBe("failed");
    expect(calibration.message.value).toContain("não informa se a gaveta está aberta");
    expect(calibration.message.value).toContain("As vendas seguem sem a trava");
    expect(calibration.message.value).not.toMatch(/[\u2013\u2014]/);
    expect(onArmed).not.toHaveBeenCalled();
  });
});
