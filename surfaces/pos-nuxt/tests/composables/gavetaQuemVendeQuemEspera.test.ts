// O que a trava FAZ com a venda, por estado do sensor: segurar, soltar, pedir PIN e deixar vender. O dono testou no
// caixa; mudança de aviso não mexe nesta tabela. Os mesmos casos passam no código de antes do DEV-2026-1684.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { computed, effectScope } from "vue";

import type { DrawerState } from "~/composables/useCounterAgent";
import { useDrawerLock } from "~/composables/useDrawerLock";
import type { DrawerLockState } from "~/presentation/terminalHealth";

vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), warning: vi.fn() } }));

const OPEN: DrawerState = { known: true, open: true, raw: "0x12" };
const CLOSED: DrawerState = { known: true, open: false, raw: "0x16" };
const ABSENT: DrawerState = { known: false, reason: "esta estacao nunca mediu a gaveta.", calibrated: false };
const NO_ANSWER: DrawerState = { known: false, reason: "o sensor da gaveta nao respondeu a tempo", calibrated: true };
const GOOD: DrawerLockState = { status: "armed", cause: null };
const UNPROVEN: DrawerLockState = { status: "armed", cause: null, unproven: true };
const OFF: DrawerLockState = { status: "off", cause: "never_measured" };

function balcao(state: DrawerState, lockState: DrawerLockState) {
  const now = { state };
  const call = vi.fn().mockResolvedValue({ ok: true });
  const scope = effectScope();
  scopes.push(scope);
  const lock = scope.run(() => useDrawerLock({
    drawer: { readState: async () => now.state }, actions: computed(() => []),
    action: { call: call as <T = unknown>(...args: unknown[]) => Promise<T> }, lockState: () => lockState,
  }))!;
  const urls = () => call.mock.calls.map(([url]) => String(url).split("/").at(-2));
  return { now, lock, urls };
}

beforeEach(() => void vi.useFakeTimers());
const scopes: Array<{ stop: () => void }> = [];
afterEach(() => { scopes.splice(0).forEach((scope) => scope.stop()); vi.useRealTimers(); });

describe("deixa vender: a venda anda na hora, sem diálogo e sem PIN", () => {
  it.each([
    ["sensor bom, gaveta fechada", CLOSED, GOOD, "closed"],
    ["sensor sem prova, gaveta fechada", CLOSED, UNPROVEN, "closed"],
    ["sensor ausente", ABSENT, OFF, "unknown"],
    ["sensor sem resposta", NO_ANSWER, GOOD, "unknown"],
    ["sensor sem prova e sem resposta", NO_ANSWER, UNPROVEN, "unknown"],
  ] as const)("%s", async (_name, state, lockState, reading) => {
    const b = balcao(state, lockState);
    const proceed = vi.fn().mockResolvedValue(undefined);
    await b.lock.guard(proceed);
    await b.lock.guard(proceed);
    expect(proceed).toHaveBeenCalledTimes(2);
    expect([b.lock.open.value, b.lock.managerOpen.value, b.lock.busy.value]).toEqual([false, false, false]);
    expect(b.lock.gateFact().reading).toBe(reading);
    expect(b.urls()).not.toContain("drawer-unlock");
  });
});

describe.each([["sensor bom", GOOD], ["sensor sem prova", UNPROVEN]] as const)("segura com a gaveta aberta: %s", (_name, lockState) => {
  async function blocked() {
    const b = balcao(OPEN, lockState);
    const proceed = vi.fn().mockResolvedValue(undefined);
    await b.lock.guard(proceed);
    await vi.advanceTimersByTimeAsync(4000);
    expect([b.lock.open.value, proceed.mock.calls.length]).toEqual([true, 0]);
    return { ...b, proceed };
  }

  it("fechou a gaveta: solta sozinha, sem PIN", async () => {
    const b = await blocked();
    b.now.state = CLOSED;
    await vi.advanceTimersByTimeAsync(400);
    expect([b.lock.open.value, b.proceed.mock.calls.length, b.lock.gateFact().reading]).toEqual([false, 1, "closed"]);
    expect(b.urls()).toEqual(expect.arrayContaining(["drawer-block"]));
    expect(b.urls()).not.toContain("drawer-unlock");
  });
  it("o PIN só aparece quando o operador pede, e solta uma venda", async () => {
    const b = await blocked();
    expect(b.lock.managerOpen.value).toBe(false);
    b.lock.askManager();
    expect(b.lock.managerOpen.value).toBe(true);
    await b.lock.unlock("gerente", "0000");
    expect([b.lock.open.value, b.lock.managerOpen.value, b.proceed.mock.calls.length]).toEqual([false, false, 1]);
    expect(b.lock.gateFact()).toMatchObject({ reading: "open", cause: "manager_override" });
  });
  it.each([["sem resposta", NO_ANSWER], ["ausente", ABSENT]] as const)("o sensor fica %s durante a espera: solta", async (_state, state) => {
    const b = await blocked();
    b.now.state = state;
    await vi.advanceTimersByTimeAsync(400);
    expect([b.lock.open.value, b.proceed.mock.calls.length]).toEqual([false, 1]);
    expect(b.lock.gateFact()).toMatchObject({ reading: "unknown", cause: "sensor_lost" });
  });
  it("desistir solta o balcão sem vender", async () => {
    const b = await blocked();
    b.lock.dismiss();
    await vi.advanceTimersByTimeAsync(4000);
    expect([b.lock.open.value, b.proceed.mock.calls.length]).toEqual([false, 0]);
  });
});
