import { existsSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { afterEach, describe, expect, it, vi } from "vitest";

// @ts-expect-error: módulo JS puro, o mesmo que a sonda injeta na página.
import { findClippedText } from "../../operator-kit/tests/support/clippedText.js";

// A sonda viva de texto cortado (#5489, DEV-2026-1417) só roda na pilha do harness, no Linux.
// Apodreceu entrando com senha de fora e pelos diálogos F7/F8 de antes do assistente: este guarda
// prende o caminho dela ao do app (gestos do kit, etapas do `PosOrderEntry` que o app desenha).

const appDir = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const SPEC = join(appDir, "tests", "e2e-live", "copy-overflow.live.spec.ts");
const ORDER_ENTRY = join(appDir, "app", "components", "PosOrderEntry.vue");
const FULFILLMENT = join(appDir, "app", "components", "PosFulfillmentChoice.vue");
const ADDRESSES = join(appDir, "app", "components", "PosSavedAddressList.vue");
const SCHEDULE_PICKER = join(appDir, "app", "components", "PosSchedulePicker.vue");
const SCHEDULE_MODAL = join(appDir, "app", "components", "PosScheduleModal.vue");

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

  it("a encomenda fica com o horário que a tela oferece para o item, a qualquer hora (#5509)", () => {
    // O assistente escolhe o primeiro horário do dia antes de qualquer item. De madrugada a
    // baguete só cabia a partir das 15h, o "Mudar para" ficava atrás do aviso do caixa de ontem
    // e a sonda pagava com o horário que o servidor recusa (400 no tabs/save, 15 s por Validar).
    const spec = read(SPEC);
    const order = spec.slice(spec.indexOf("// ── ENCOMENDA"), spec.indexOf("// ── VENDA FECHADA"));
    const steps = [
      'r.url().includes("skus=")',
      "await addProducts(page, [ORDER_PRODUCT], true);",
      "await graded;",
      'page.keyboard.press("F7")',
      'page.getByRole("dialog", { name: "Quando" })',
      '"[data-schedule-conflict]"',
      '"[data-schedule-slot]:enabled"',
      "await openPayment(page);",
    ];
    const positions = steps.map((step) => order.indexOf(step));
    positions.forEach((position, i) => expect(position, `passo ausente na encomenda: ${steps[i]}`).toBeGreaterThan(-1));
    expect([...positions].sort((a, b) => a - b)).toEqual(positions);
    // Nenhum horário cravado: o que vale é o que a tela habilita.
    expect(order).not.toMatch(/slot-\d|\d{1,2}h"|"\d{2}:\d{2}"/);
    // E o app desenha o que a sonda lê: o diálogo Quando, o horário impossível desabilitado, o conflito.
    expect(read(SCHEDULE_MODAL)).toContain('title="Quando"');
    const picker = read(SCHEDULE_PICKER);
    expect(picker).toContain(':data-schedule-slot="option.ref"');
    expect(picker).toContain(':disabled="option.enabled === false"');
    expect(picker).toContain("data-schedule-conflict");
  });

  it("na linha da encomenda o dinheiro guarda a própria largura e quem cede é o nome (#5509)", () => {
    // Run 50217763218, encomendas-busca a 1280x800: "A receber" e "R$ 126,00" passavam 2 px da
    // coluna. A coluna era item de grade com `min-w-0` numa trilha `auto`: espremível abaixo do
    // próprio texto, que não quebra. O nome não cede abaixo de 5rem (o run 50252909880, com 4rem,
    // esmagou o nome em 64 px): o respiro vem do vão entre as colunas.
    const row = read(join(appDir, "app", "components", "PosPreorderRow.vue"));
    const money = row.slice(row.indexOf("<!-- O dinheiro, e embaixo"), row.indexOf(":class=\"moneyClass\""));
    expect(money, "coluna do dinheiro ausente").toContain("justify-items-end");
    expect(money).not.toContain("min-w-0");
    expect(row).toContain("md:grid-cols-[auto_minmax(5rem,1fr)_auto] md:gap-x-2");
    expect(row).toContain('<span class="grid min-w-20 flex-1 basis-0');
  });
});

// A régua (`findClippedText`) rodando num DOM de mentira com a geometria medida no Linux: o
// selo "Cliente fiel" da encomenda tem 64 px porque é a largura do texto, numa linha só.
type Box = { text: string; width: number; lines: number; overflow: string; textOverflow: string };

function page(boxes: Box[]) {
  const LINE = 16;
  const style = new Map<object, Record<string, string>>();
  const base = { display: "block", visibility: "visible", opacity: "1", clip: "auto", clipPath: "none", position: "static", overflowX: "visible", overflowY: "visible", textOverflow: "clip" };
  const rect = (left: number, top: number, width: number, height: number) => ({ left, top, width, height, right: left + width, bottom: top + height });
  const body: Record<string, unknown> = { tagName: "BODY", parentElement: null, childNodes: [], closest: () => null, getAttribute: () => null, getBoundingClientRect: () => rect(0, 0, 1366, 768) };
  const container: Record<string, unknown> = { tagName: "DIV", parentElement: body, childNodes: [], closest: () => null, getAttribute: () => null, getBoundingClientRect: () => rect(0, 0, 400, 400) };
  style.set(body, base).set(container, base);
  const elements = boxes.map((box, i) => {
    const top = 10 + i * 100;
    const node = { nodeType: 3, textContent: box.text, rects: Array.from({ length: box.lines }, (_, line) => rect(10, top + line * LINE, box.width, LINE)) };
    const el = {
      tagName: "SPAN", parentElement: container, childNodes: [node], innerText: box.text, textContent: box.text,
      clientWidth: box.width, scrollWidth: box.width, clientHeight: box.lines * LINE, scrollHeight: box.lines * LINE,
      closest: () => null, getAttribute: () => null, setAttribute: () => undefined,
      getBoundingClientRect: () => rect(10, top, box.width, box.lines * LINE),
    };
    style.set(el, { ...base, overflowX: box.overflow, overflowY: box.overflow, textOverflow: box.textOverflow });
    return el;
  });
  vi.stubGlobal("getComputedStyle", (el: object) => style.get(el) ?? base);
  vi.stubGlobal("document", {
    documentElement: { clientWidth: 1366 },
    body: Object.assign(body, { querySelectorAll: () => [container, ...elements] }),
    createRange: () => {
      let current: { rects: unknown[] } | null = null;
      return { selectNodeContents: (node: { rects: unknown[] }) => { current = node; }, getClientRects: () => current?.rects ?? [] };
    },
  });
  return findClippedText({}) as Array<{ kind: string; text: string }>;
}

describe("régua de texto cortado: esmagada é a frase que quebrou de linha (#5509)", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("o selo de uma linha só, da largura do próprio texto, não é coluna esmagada", () => {
    // Medida do run 50207981706 (1366x768): `width` 64, `needed` 64, `height` 16, `neededHeight` 16.
    const found = page([{ text: "Cliente fiel", width: 64, lines: 1, overflow: "hidden", textOverflow: "ellipsis" }]);
    expect(found).toEqual([]);
  });

  it("a frase que vira uma palavra por linha numa coluna estreita segue reprovando", () => {
    const found = page([{ text: "Vai para a cozinha agora", width: 30, lines: 4, overflow: "visible", textOverflow: "clip" }]);
    expect(found.map((f) => [f.kind, f.text])).toEqual([["crushed", "Vai para a cozinha agora"]]);
  });
});
