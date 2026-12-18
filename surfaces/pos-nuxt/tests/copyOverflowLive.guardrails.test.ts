import { existsSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

// A sonda viva de texto cortado (#5489, DEV-2026-1417) só roda na pilha do harness, no Linux.
// Apodreceu entrando com senha de fora e pelos diálogos F7/F8 de antes do assistente: este guarda
// prende o caminho dela ao do app (gestos do kit, etapas do `PosOrderEntry` que o app desenha).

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
    // O caminho prometido não se engole no `step()`: falhou, a sonda reprova.
    expect(spec).not.toMatch(/step\(page, "(dialogo-quando|dialogo-recebimento|pagamento-encomenda-entrega|resultado-da-venda)"/);
  });

  it("o pagamento do balcão mede as formas que a tela desenha, e o link não existe ali", () => {
    // O link de pagamento é só da encomenda (#1306). A sonda pedia o clique nele no balcão por
    // uma lista própria: 15 s de espera e o passo sumia como pulado nas 6 rodadas (DEV-2026-1421).
    const spec = read(SPEC);
    const counter = spec.slice(spec.indexOf("// ── BALCÃO ──"), spec.indexOf("// ── ENCOMENDA"));
    const order = spec.slice(spec.indexOf("// ── ENCOMENDA"), spec.indexOf("// ── VENDA FECHADA"));
    expect(counter, "seção do balcão ausente").not.toBe("");
    expect(order, "seção da encomenda ausente").not.toBe("");
    // Nenhuma forma por nome cravado no balcão: a lista vem dos botões que o app desenha.
    expect(counter).not.toContain("Link de pagamento");
    expect(counter).not.toMatch(/for \(const method of \[/);
    expect(counter).toContain('page.locator("[data-payment-method]")');
    // A ausência do link no balcão e a presença na encomenda são promessa, fora do `step()`.
    const absent = `await expect(page.locator('[data-payment-method="link"]')).toHaveCount(0);`;
    const present = `await expect(page.locator('[data-payment-method="link"]').locator("visible=true")).toHaveCount(1);`;
    expect(counter, "o balcão não prova que o link não aparece").toContain(absent);
    expect(order, "a encomenda não prova que o link aparece").toContain(present);
    // E o app desenha a âncora em cada forma oferecida, filtrada pelo modo da venda.
    const workspace = read(join(appDir, "app", "components", "PosPaymentWorkspace.vue"));
    expect(workspace).toContain('v-for="method in injectableMethods"');
    expect(workspace).toContain(':data-payment-method="method.ref"');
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
