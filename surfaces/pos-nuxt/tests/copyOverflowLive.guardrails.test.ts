import { existsSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

// A sonda viva de texto cortado (#5489, DEV-2026-1417) mora em
// `tests/e2e-live/copy-overflow.live.spec.ts` e só roda na pilha do harness
// (`scripts/run_pos_e2e_live.sh copy-overflow`, no Linux pelo workflow Jornadas do PDV).
// Ela apodreceu em silêncio duas vezes: entrava com usuário e senha vindos de fora, que a
// pilha não dá, e montava a encomenda pelos diálogos F7/F8 de antes do assistente. Este
// guarda, lendo arquivo, prende o caminho dela ao do app: entra pelos gestos do kit, e a
// encomenda segue as etapas do assistente (`PosOrderEntry`) pelas âncoras que ele desenha.

const appDir = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const SPEC = join(appDir, "tests", "e2e-live", "copy-overflow.live.spec.ts");
const ORDER_ENTRY = join(appDir, "app", "components", "PosOrderEntry.vue");
const FULFILLMENT = join(appDir, "app", "components", "PosFulfillmentChoice.vue");
const ADDRESSES = join(appDir, "app", "components", "PosSavedAddressList.vue");

const read = (path: string) => (existsSync(path) ? readFileSync(path, "utf8") : "");

describe("sonda viva de texto cortado: o caminho de hoje do PDV", () => {
  it("entra como as jornadas: a Gerente inicia o dispositivo e a Caixa desbloqueia com PIN", () => {
    const spec = read(SPEC);
    expect(spec, "falta tests/e2e-live/copy-overflow.live.spec.ts").not.toBe("");
    for (const gesture of ["await managerSignsIn(page);", "await managerBindsStation(page);", "await operatorUnlocksWithPin(page, cast.cashier);"]) {
      expect(spec, `gesto ausente: ${gesture}`).toContain(gesture);
    }
    // A pilha não dá usuário nem senha de fora: quem lê isso não entra.
    expect(spec).not.toMatch(/PDV_LIVE_(USER|PASSWORD)/);
    expect(spec).not.toMatch(/(test|describe)\.(skip|fixme|only|fail)\(/);
  });

  it("a encomenda passa pelas etapas do assistente, na ordem, até Montar encomenda", () => {
    const spec = read(SPEC);
    const body = spec.slice(spec.indexOf("async function assemblesDeliveryOrder"));
    const steps = [
      '"Iniciar nova encomenda?"',
      '"Identificar cliente"',
      '"Para quando?"',
      "await picksNextOpenDay(page);",
      '[data-order-step="schedule"]',
      '"Continuar"',
      '"Entrega ou retirada?"',
      "[data-order-fulfillment-options]",
      "[data-pos-saved-addresses]",
      "/Montar encomenda/",
    ];
    const positions = steps.map((step) => body.indexOf(step));
    positions.forEach((position, i) => expect(position, `passo ausente: ${steps[i]}`).toBeGreaterThan(-1));
    expect([...positions].sort((a, b) => a - b)).toEqual(positions);
    // Os diálogos de antes do assistente não existem mais como caminho da encomenda.
    expect(spec).not.toContain("Confirmar dia e horário");
    expect(spec).not.toContain("Modo de atendimento");
  });

  it("cada âncora do assistente que a sonda usa é desenhada pelo app", () => {
    const app = [read(ORDER_ENTRY), read(FULFILLMENT), read(ADDRESSES)].join("\n");
    for (const anchor of [
      'data-order-step="schedule"',
      'data-order-step="address"',
      "data-order-fulfillment-options",
      "data-pos-saved-addresses",
      "Para quando?",
      "Entrega ou retirada?",
      "Montar encomenda",
    ]) {
      expect(app, `o app não desenha mais: ${anchor}`).toContain(anchor);
    }
  });
});
