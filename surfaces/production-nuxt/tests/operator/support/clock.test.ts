import { mkdtempSync, readFileSync, utimesSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

// A rodada da noite (DEV-2026-1455), agora na suíte da Produção (DEV-2026-1463): o harness
// começou às 23h58 de 19/12 e adiantou o relógio da pilha 8 h (`clock-base` diz 7h58 de
// 20/12, gravado às 23h58). O seed semeou o lote de hoje em 20/12. Um minuto depois, a hora
// real ainda é 19/12; a J-P1 conta a rodada.
const WRITTEN = new Date("2026-12-19T23:58:00-03:00");
const BASE = "2026-12-20T07:58:00-03:00";
const REAL_NOW = new Date("2026-12-19T23:59:00-03:00");

let dir = "";

type Clock = Record<string, unknown> & typeof import("./clock");

async function loadClock(): Promise<Clock> {
  vi.resetModules();
  process.env.OPERATOR_CONTROL_DIR = dir;
  return (await import("./clock")) as Clock;
}

function fn(clock: Clock, name: string): (...args: unknown[]) => unknown {
  expect(typeof clock[name], `a suíte da Produção tem ${name}`).toBe("function");
  return clock[name] as (...args: unknown[]) => unknown;
}

beforeEach(() => {
  dir = mkdtempSync(join(tmpdir(), "rodada-producao-"));
  const base = join(dir, "clock-base");
  writeFileSync(base, BASE, "utf8");
  utimesSync(base, WRITTEN, WRITTEN);
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(REAL_NOW);
});

afterEach(() => {
  vi.useRealTimers();
  delete process.env.OPERATOR_CONTROL_DIR;
});

it("na noite real, o hoje da J-P1 é o dia da rodada, o do lote que o seed planejou", async () => {
  const clock = await loadClock();
  expect(clock.shopDate(), "hoje é o dia que o seed semeou").toBe("2026-12-20");
  expect(clock.shopDate(1), "amanhã é o dia seguinte ao da rodada").toBe("2026-12-21");
});

it("a loja das 13h de hoje cai no dia da rodada", async () => {
  const clock = await loadClock();
  await clock.travelTo(clock.shopInstant(clock.shopDate(), 13));
  expect(readFileSync(join(dir, "clock"), "utf8")).toBe("2026-12-20T13:00:00-03:00");
});

it("o dispositivo novo nasce na hora que o Django está valendo, depois da viagem", async () => {
  const clock = await loadClock();
  const djangoNow = fn(clock, "djangoNow");
  expect((djangoNow() as Date).toISOString(), "sem viagem: 7h58 da rodada mais o minuto que passou").toBe(
    "2026-12-20T10:59:00.000Z",
  );
  await clock.travelTo("2026-12-20T13:00:00-03:00");
  // O instante do `clock` vale no momento da gravação: a gravação foi agora (a hora real fingida).
  utimesSync(join(dir, "clock"), REAL_NOW, REAL_NOW);
  expect((djangoNow() as Date).toISOString(), "depois da viagem: as 13h da loja").toBe("2026-12-20T16:00:00.000Z");
});

it("a jornada que viajou volta à hora da rodada, não à hora real", async () => {
  const clock = await loadClock();
  fn(clock, "backToStackTime")();
  const instant = Date.parse(readFileSync(join(dir, "clock"), "utf8"));
  expect(new Date(instant).toISOString(), "7h58 da rodada mais o minuto que passou").toBe("2026-12-20T10:59:00.000Z");
});
