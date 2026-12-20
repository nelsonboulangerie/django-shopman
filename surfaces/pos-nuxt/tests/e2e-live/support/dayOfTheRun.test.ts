import { mkdtempSync, readdirSync, readFileSync, utimesSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

// A rodada da noite do PDV (DEV-2026-1457): o harness começou às 23h58 de sáb 19/12 e
// adiantou o relógio da pilha 8 h (`clock-base` diz 7h58 de dom 20/12, gravado às 23h58). O
// seed semeou 20/12. Um minuto depois, a hora real ainda é 19/12; a jornada conta a rodada.
// A run 50570308408 caiu aqui: o Django contava 20/12 e o navegador, 19/12 ("Hoje, Sáb 19/12 ·
// fechado").
const WRITTEN = new Date("2026-12-19T23:58:00-03:00");
const BASE = "2026-12-20T07:58:00-03:00";
const REAL_NOW = new Date("2026-12-19T23:59:00-03:00");

let dir = "";

type Operator = Record<string, unknown> & typeof import("./operator");

async function load(): Promise<{ operator: Operator; order: typeof import("./order") }> {
  vi.resetModules();
  process.env.PDV_LIVE_CONTROL_DIR = dir;
  process.env.PDV_LIVE_URL = "http://pdve12.localhost:3102";
  process.env.PDV_LIVE_KITCHEN_URL = "http://pdve12.localhost:3103";
  const operator = (await import("./operator")) as Operator;
  return { operator, order: await import("./order") };
}

function fakeBrowser() {
  const installed: Date[] = [];
  const context = { clock: { install: async ({ time }: { time: Date }) => void installed.push(time) } };
  const browser = { newContext: async () => context } as unknown as Parameters<Operator["newDevice"]>[0];
  return { browser, installed };
}

function writesBase() {
  const base = join(dir, "clock-base");
  writeFileSync(base, BASE, "utf8");
  utimesSync(base, WRITTEN, WRITTEN);
}

beforeEach(() => {
  dir = mkdtempSync(join(tmpdir(), "rodada-pdv-"));
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(REAL_NOW);
});

afterEach(() => {
  vi.useRealTimers();
  delete process.env.PDV_LIVE_CONTROL_DIR;
  delete process.env.PDV_LIVE_URL;
  delete process.env.PDV_LIVE_KITCHEN_URL;
});

it("na noite real, o dispositivo conta a hora da rodada, como o Django", async () => {
  writesBase();
  const { operator } = await load();
  const { browser, installed } = fakeBrowser();
  await operator.newDevice(browser, "counter");
  expect(installed.map((time) => time.toISOString()), "a hora que o PDV conta").toEqual(["2026-12-20T10:59:00.000Z"]);
});

it("a data marcada pela jornada conta a partir do dia da rodada", async () => {
  writesBase();
  const { order } = await load();
  expect(order.tenDaysAhead().iso, "dez dias depois de dom 20/12").toBe("2026-12-30");
});

it("de dia, sem relógio da rodada, o dispositivo segue a hora real", async () => {
  const { operator } = await load();
  const { browser, installed } = fakeBrowser();
  await operator.newDevice(browser, "counter");
  expect(installed, "nenhum relógio instalado").toEqual([]);
  const { order } = await load();
  expect(order.tenDaysAhead().iso, "dez dias depois de sáb 19/12").toBe("2026-12-29");
});

it("todo contexto que a jornada monta à mão também conta a hora da rodada", () => {
  const specs = join(dirname(fileURLToPath(import.meta.url)), "..");
  // Cada contexto tem nome e o seu próprio `followsStackClock(nome)`; contexto sem nome não se confere.
  const loose = readdirSync(specs)
    .filter((name) => name.endsWith(".live.spec.ts"))
    .flatMap((name) => {
      const source = readFileSync(join(specs, name), "utf8");
      const opened = source.split("browser.newContext(").length - 1;
      const named = [...source.matchAll(/const (\w+) = await browser\.newContext\(/g)].map((match) => match[1]!);
      const unnamed = Array.from({ length: opened - named.length }, () => `${name}: contexto sem nome`);
      return [...unnamed, ...named.filter((context) => !source.includes(`followsStackClock(${context})`)).map((context) => `${name}: ${context}`)];
    });
  expect(loose, "contexto sem followsStackClock (use newDevice ou chame followsStackClock)").toEqual([]);
});
