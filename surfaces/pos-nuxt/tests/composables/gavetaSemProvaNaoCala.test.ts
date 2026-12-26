// A abertura sem leitura do sensor nunca passa calada na venda seguinte, e um episódio rende um aviso só (#5707).
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { toast } from "vue-sonner";
import { computed, effectScope, ref } from "vue";

import { useAgentHealth } from "~/composables/useAgentHealth";
import { useCounterAgent } from "~/composables/useCounterAgent";
import { useDrawerLock } from "~/composables/useDrawerLock";
import { drawerLockState } from "~/presentation/terminalHealth";
import type { POSProjection } from "~/types/pos";
import { makeProjection } from "./_posSaleHarness";

vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), warning: vi.fn() } }));

const BLIND_URL = "/api/v1/backstage/pos/cash/drawer-blind/";
const OPEN = { known: true, calibrated: true, open: true, raw: "0x12" };
const CLOSED = { known: true, calibrated: true, open: false, raw: "0x16" };
const NO_ANSWER = { known: false, calibrated: true, reason: "o sensor da gaveta nao respondeu a tempo" };
/** O balcão como a página monta: a sonda lê o `/health` do agente, e a trava lê a sonda. */
function balcao(drawer: Record<string, unknown>) {
  const agente = { drawer, lock: { calibrated: true, unproven: false } as Record<string, unknown> };
  vi.stubGlobal("fetch", vi.fn((url: string) => Promise.resolve({
    ok: true, status: 200, json: () => Promise.resolve(url.endsWith("/drawer") ? agente.drawer : { ok: true, queue: "Q", build: "b1", drawer_lock: agente.lock }),
  })));
  const pos = ref<POSProjection | null>(makeProjection({
    cash_drawer: { adapter: "agent", can_kick: true, open_on_cash_sale: true, agent_url: "http://127.0.0.1:47811", token: "t" },
  }));
  const agent = useCounterAgent(computed(() => pos.value));
  const call = vi.fn().mockResolvedValue({ ok: true });
  const scope = effectScope();
  scopes.push(scope);
  const { lock, health } = scope.run(() => {
    const health = useAgentHealth(computed(() => pos.value));
    const lock = useDrawerLock({
      drawer: agent, actions: computed(() => []), action: { call: call as <T = unknown>(...args: unknown[]) => Promise<T> },
      lockState: () => drawerLockState(health.probe.value, true, "b1"),
    });
    return { lock, health };
  })!;
  return {
    agente, agent, lock,
    causes: () => call.mock.calls.filter(([url]) => url === BLIND_URL).map(([, opts]) => (opts as { body: { cause: string } }).body.cause),
    probe: () => health.check(),
    /** O agente julgou uma abertura e o sensor não leu nada. */
    fail: () => { agente.lock = { calibrated: true, unproven: true, unproven_at: new Date().toISOString() }; },
    sale: async () => { const proceed = vi.fn().mockResolvedValue(undefined); await lock.guard(proceed); expect(proceed).toHaveBeenCalledTimes(1); },
    kick: async () => { await agent.kick("cash_sale"); await vi.advanceTimersByTimeAsync(4000); },
  };
}

beforeEach(() => { vi.mocked(toast.warning).mockClear(); vi.useFakeTimers({ now: new Date("2026-12-26T12:00:00Z") }); });
const scopes: Array<{ stop: () => void }> = [];
afterEach(() => { scopes.splice(0).forEach((scope) => scope.stop()); vi.useRealTimers(); vi.unstubAllGlobals(); });
it("depois da prova boa, a abertura nova sem leitura avisa na próxima venda, uma vez só", async () => {
  const b = balcao(OPEN);
  await b.probe();
  await b.kick();
  expect(b.causes()).toEqual([]);
  b.agente.drawer = CLOSED;
  await vi.advanceTimersByTimeAsync(60_000);
  b.fail();
  await b.probe();
  await b.sale();
  await b.sale();
  await b.probe();
  await b.sale();
  expect(b.causes()).toEqual(["pulse_unseen"]);
  expect(b.lock.blind.value).toBe("pulse_unseen");
  expect(toast.warning).toHaveBeenCalledTimes(1);
});
it("a falha nova avisa mesmo quando a sonda nunca chegou a dizer que a anterior passou", async () => {
  const b = balcao(OPEN);
  b.fail();
  await b.probe();
  await vi.advanceTimersByTimeAsync(1000);
  await b.kick();
  await vi.advanceTimersByTimeAsync(60_000);
  b.agente.drawer = CLOSED;
  b.fail();
  await b.probe();
  await b.sale();
  expect(b.causes()).toEqual(["pulse_unseen"]);
});
it("a falha que a prova boa desta tela já respondeu segue calada: nem a sonda velha, nem o agente julgando o mesmo pulso", async () => {
  const b = balcao(OPEN);
  b.fail();
  await b.probe();
  await vi.advanceTimersByTimeAsync(1000);
  await b.agent.kick("cash_sale");
  await vi.advanceTimersByTimeAsync(3300);
  b.agente.drawer = CLOSED;
  await b.sale();
  b.fail();
  await b.probe();
  await b.sale();
  expect(b.causes()).toEqual([]);
  expect(b.lock.blind.value).toBeNull();
});
it("sem prova e sem resposta: a causa é o pulso não visto, e a leitura muda não rende um segundo aviso", async () => {
  const b = balcao(NO_ANSWER);
  b.fail();
  await b.probe();
  await b.sale();
  expect(b.lock.blind.value).toBe("pulse_unseen");
  b.agente.lock = { calibrated: true, unproven: false };
  await b.probe();
  await b.sale();
  expect(b.causes()).toEqual(["pulse_unseen"]);
  expect(b.lock.gateFact().cause).toBe("pulse_unseen");
  expect(toast.warning).toHaveBeenCalledTimes(1);
});
