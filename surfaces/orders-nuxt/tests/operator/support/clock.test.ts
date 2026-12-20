import { mkdtempSync, readFileSync, utimesSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

// A rodada da noite (DEV-2026-1455): o harness começou às 23h58 de 19/12 e recuou o
// relógio da pilha 12 h (`clock-base` diz 11h58 de 19/12, gravado às 23h58). O seed
// semeou 19/12. Doze minutos depois, a hora real já é 20/12; as jornadas contam a rodada.
const WRITTEN = new Date("2026-12-19T23:58:00-03:00");
const BASE = "2026-12-19T11:58:00-03:00";
const AFTER_MIDNIGHT = new Date("2026-12-20T00:10:00-03:00");

let dir = "";

async function loadClock(): Promise<Record<string, unknown> & typeof import("./clock")> {
  vi.resetModules();
  process.env.OPERATOR_CONTROL_DIR = dir;
  return (await import("./clock")) as Record<string, unknown> & typeof import("./clock");
}

beforeEach(() => {
  dir = mkdtempSync(join(tmpdir(), "rodada-"));
  const base = join(dir, "clock-base");
  writeFileSync(base, BASE, "utf8");
  utimesSync(base, WRITTEN, WRITTEN);
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(AFTER_MIDNIGHT);
});

afterEach(() => {
  vi.useRealTimers();
  delete process.env.OPERATOR_CONTROL_DIR;
});

it("depois da meia-noite real, o hoje das jornadas segue o dia da rodada", async () => {
  const clock = await loadClock();
  expect(clock.shopDate(), "hoje é o dia que o seed semeou").toBe("2026-12-19");
  expect(clock.shopDate(1), "amanhã é o dia seguinte ao da rodada").toBe("2026-12-20");
});

it("a hora do balcão cai no dia da rodada, onde a vitrine do seed está", async () => {
  const clock = await loadClock();
  await clock.atCounterHour();
  expect(readFileSync(join(dir, "clock"), "utf8")).toBe("2026-12-19T10:16:00-03:00");
});

it("a jornada que viajou volta à hora da rodada, não à hora real", async () => {
  const clock = await loadClock();
  expect(typeof clock.backToStackTime, "as jornadas têm como voltar à hora da rodada").toBe("function");
  (clock.backToStackTime as () => void)();
  const instant = Date.parse(readFileSync(join(dir, "clock"), "utf8"));
  expect(new Date(instant).toISOString(), "11h58 da rodada mais os 12 min que passaram").toBe("2026-12-19T15:10:00.000Z");
});

it("o navegador de cada papel conta a hora da rodada, como o Django", async () => {
  Object.assign(process.env, {
    OPERATOR_DJANGO_URL: "http://127.0.0.1:8062",
    OPERATOR_STORE_URL: "http://127.0.0.1:3180",
    OPERATOR_KITCHEN_URL: "http://127.0.0.1:3183",
    OPERATOR_OTP_FILE: join(dir, "codigo"),
  });
  await loadClock();
  const { roleContext } = await import("./stack");
  const installed: Date[] = [];
  const context = { clock: { install: async ({ time }: { time: Date }) => void installed.push(time) } };
  const browser = { newContext: async () => context } as unknown as Parameters<typeof roleContext>[0];
  await roleContext(browser, "http://127.0.0.1:3184");
  expect(installed.map(time => time.toISOString()), "a hora que a tela da Caixa conta").toEqual(["2026-12-19T15:10:00.000Z"]);
});
