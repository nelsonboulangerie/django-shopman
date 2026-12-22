// A trava ARMADA nunca cala (DEV-2026-1526): "não acusou nada, de novo!!!" (dono, 22/12).
// O agente é simulado na fronteira da tela (o `fetch` da loopback); o servidor, no `action.call`.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { toast } from "vue-sonner";
import { computed, effectScope, ref } from "vue";

import type { POSCashDrawerProjection, POSProjection } from "~/types/pos";
import { type DrawerState, useCounterAgent } from "~/composables/useCounterAgent";
import { useDrawerIdleWatch } from "~/composables/useDrawerIdleWatch";
import { useDrawerLock } from "~/composables/useDrawerLock";
import * as health from "~/presentation/terminalHealth";

import { makeProjection } from "./_posSaleHarness";

vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), warning: vi.fn() } }));

const BLIND_URL = "/api/v1/backstage/pos/cash/drawer-blind/";
const AGENT: POSCashDrawerProjection = { adapter: "agent", can_kick: true, open_on_cash_sale: true, agent_url: "http://127.0.0.1:47811", token: "t" };

type DrawerAnswer = "open" | "closed" | "timeout";

/** O agente do balcão, pela loopback: `/kick` aceita, `/drawer` responde o que o teste mandar. */
function stubAgent(answer: { drawer: DrawerAnswer }) {
  vi.stubGlobal("fetch", vi.fn((url: string) => {
    if (url.endsWith("/drawer")) {
      if (answer.drawer === "timeout") return Promise.reject(new DOMException("signal timed out", "TimeoutError"));
      const open = answer.drawer === "open";
      return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ known: true, open, raw: open ? "0x12" : "0x16" }) });
    }
    return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ ok: true, queue: "TM-T20" }) });
  }));
}

/** A tela do balcão com a trava ARMADA pela sonda, como `index.vue` monta. */
function balcao() {
  const pos = ref<POSProjection | null>(makeProjection({ cash_drawer: AGENT }));
  const agent = useCounterAgent(computed(() => pos.value));
  const call = vi.fn().mockResolvedValue({ ok: true });
  const scope = effectScope();
  const lock = scope.run(() => useDrawerLock({
    drawer: agent,
    actions: computed(() => []),
    action: { call: call as <T = unknown>(...args: unknown[]) => Promise<T> },
    lockState: () => ({ status: "armed", cause: null }),
  }))!;
  return { agent, call, lock, scope };
}

type Blind = health.DrawerBlindCause | null;
/** O aviso do cabeçalho, pela mesma função que a página chama. */
function headerAlert(lock: ReturnType<typeof balcao>["lock"]) {
  const exits = { onRecheck: vi.fn(), onTest: vi.fn() };
  const blind = (lock as { blind?: { value: Blind } }).blind?.value ?? null;
  const alert = (health as { drawerBlindAlert?: typeof health.drawerBlindAlert }).drawerBlindAlert?.(blind, exits);
  return { alert, exits };
}

function blindReports(call: ReturnType<typeof vi.fn>) {
  return call.mock.calls.filter(([url]) => url === BLIND_URL).map(([, opts]) => (opts as { body: Record<string, unknown> }).body);
}

describe("caso A: trava armada e a leitura da gaveta sem resposta", () => {
  beforeEach(() => vi.mocked(toast.warning).mockClear());
  afterEach(() => vi.unstubAllGlobals());

  it("a venda segue, com aviso ao operador, linha no livro e alerta, e o cabeçalho avisa até a leitura voltar", async () => {
    const answer = { drawer: "timeout" as DrawerAnswer };
    stubAgent(answer);
    const { call, lock, scope } = balcao();
    const proceed = vi.fn().mockResolvedValue(undefined);
    await lock.guard(proceed);
    await lock.guard(proceed);
    expect(proceed).toHaveBeenCalledTimes(2);
    expect(blindReports(call)).toEqual([expect.objectContaining({ cause: "no_answer" })]);
    expect(toast.warning).toHaveBeenCalledWith("O sensor da gaveta parou de responder. O gerente foi avisado.");
    const { alert, exits } = headerAlert(lock);
    expect(alert?.title).toBe("A trava da gaveta não está agindo: o sensor não respondeu.");
    expect(alert?.description).toContain("A venda começa mesmo com a gaveta aberta.");
    alert?.action?.onSelect?.(new Event("click"));
    expect(exits.onRecheck).toHaveBeenCalledTimes(1);
    answer.drawer = "closed";
    await lock.guard(proceed);
    expect(headerAlert(lock).alert).toBeNull();
    scope.stop();
  });

  it("hora morta: 'não sei' com a trava armada não zera em silêncio", async () => {
    stubAgent({ drawer: "timeout" });
    const { agent, call, lock, scope } = balcao();
    const watch = useDrawerIdleWatch({
      drawer: agent,
      actions: computed(() => []),
      action: { call: call as <T = unknown>(...args: unknown[]) => Promise<T> },
      minutes: computed(() => 3),
      blocked: computed(() => false),
      onUnknown: (lock as { noteUnknown?: (s: never) => unknown }).noteUnknown,
    } as Parameters<typeof useDrawerIdleWatch>[0]);
    await watch.tick();
    expect(blindReports(call)).toEqual([expect.objectContaining({ cause: "no_answer" })]);
    expect(headerAlert(lock).alert?.title).toBe("A trava da gaveta não está agindo: o sensor não respondeu.");
    scope.stop();
  });
});

describe("caso B: a prova pelo pulso", () => {
  beforeEach(() => {
    vi.mocked(toast.warning).mockClear();
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("o sistema abriu a gaveta e o sensor leu fechada: aviso, livro, alerta, e o cabeçalho avisa até a próxima prova boa", async () => {
    const answer = { drawer: "closed" as DrawerAnswer };
    stubAgent(answer);
    const { agent, call, lock, scope } = balcao();
    expect(await agent.kick("cash_sale")).toBe(true);
    await vi.advanceTimersByTimeAsync(4000);
    expect(blindReports(call)).toEqual([expect.objectContaining({ cause: "pulse_unseen" })]);
    expect(toast.warning).toHaveBeenCalledWith(
      "O sensor não viu a gaveta abrir: a trava não é confiável. Feche a gaveta antes de cada venda. O gerente foi avisado.",
      expect.objectContaining({ action: expect.objectContaining({ label: "Testar a gaveta" }) }),
    );
    const { alert, exits } = headerAlert(lock);
    expect(alert?.title).toBe("A trava da gaveta não é confiável: o sensor não viu a gaveta abrir.");
    alert?.action?.onSelect?.(new Event("click"));
    expect(exits.onTest).toHaveBeenCalledTimes(1);
    // A venda não vira refém, mas o aviso fica de pé.
    const proceed = vi.fn().mockResolvedValue(undefined);
    await lock.guard(proceed);
    expect(proceed).toHaveBeenCalledTimes(1);
    expect(headerAlert(lock).alert?.title).toBe("A trava da gaveta não é confiável: o sensor não viu a gaveta abrir.");
    // Outra abertura que o sensor também não vê não repete o aviso: é o mesmo episódio.
    await agent.kick("no_sale");
    await vi.advanceTimersByTimeAsync(4000);
    expect(blindReports(call)).toHaveLength(1);
    // A próxima abertura lida como aberta devolve a confiança.
    answer.drawer = "open";
    await agent.kick("no_sale");
    await vi.advanceTimersByTimeAsync(4000);
    expect(headerAlert(lock).alert).toBeNull();
    scope.stop();
  });

  it("o sensor leu aberta depois do pulso: nada a dizer", async () => {
    stubAgent({ drawer: "open" });
    const { agent, call, lock, scope } = balcao();
    await agent.kick("cash_sale");
    await vi.advanceTimersByTimeAsync(4000);
    expect(blindReports(call)).toEqual([]);
    expect(toast.warning).not.toHaveBeenCalled();
    expect(headerAlert(lock).alert ?? null).toBeNull();
    scope.stop();
  });

  it("a prova boa encerra o 'não respondeu': a próxima cegueira avisa de novo", async () => {
    const answer = { drawer: "timeout" as DrawerAnswer };
    stubAgent(answer);
    const { agent, call, lock, scope } = balcao();
    await lock.guard(vi.fn());
    answer.drawer = "open";
    await agent.kick("no_sale");
    await vi.advanceTimersByTimeAsync(4000);
    answer.drawer = "timeout";
    await lock.guard(vi.fn());
    expect(blindReports(call).map((body) => body.cause)).toEqual(["no_answer", "no_answer"]);
    scope.stop();
  });

  it("agente lento (2 s por leitura): o aviso chega dentro dos 3 s da janela", async () => {
    stubAgent({ drawer: "closed" });
    const { agent, call, scope } = balcao();
    const slow = (ms = 4000) => new Promise<DrawerState>((done) => setTimeout(() => done({ known: true, open: false, raw: "0x16" }), Math.min(ms, 2000)));
    const lock = scope.run(() => useDrawerLock({ drawer: { readState: slow }, actions: computed(() => []), action: { call: call as <T = unknown>(...args: unknown[]) => Promise<T> }, lockState: () => ({ status: "armed", cause: null }) }))!;
    await agent.kick("cash_sale");
    await vi.advanceTimersByTimeAsync(3400);
    expect((lock as { blind?: { value: Blind } }).blind?.value).toBe("pulse_unseen");
    scope.stop();
  });

  it("agente lento: o aviso da prova chega em até 3,0 s, sem o intervalo depois da leitura que estoura o prazo", async () => {
    stubAgent({ drawer: "closed" });
    const { agent, call, scope } = balcao();
    const slow = (ms = 4000) => new Promise<DrawerState>((done) => setTimeout(() => done({ known: true, open: false, raw: "0x16" }), Math.min(ms, 2000)));
    const lock = scope.run(() => useDrawerLock({ drawer: { readState: slow }, actions: computed(() => []), action: { call: call as <T = unknown>(...args: unknown[]) => Promise<T> }, lockState: () => ({ status: "armed", cause: null }) }))!;
    await agent.kick("cash_sale");
    await vi.advanceTimersByTimeAsync(3000);
    expect((lock as { blind?: { value: Blind } }).blind?.value).toBe("pulse_unseen");
    scope.stop();
  });

  it("sem resposta depois do pulso também é trava que não prova", async () => {
    stubAgent({ drawer: "timeout" });
    const { agent, call, scope } = balcao();
    await agent.kick("cash_sale");
    await vi.advanceTimersByTimeAsync(4000);
    expect(blindReports(call)).toEqual([expect.objectContaining({ cause: "pulse_unseen" })]);
    scope.stop();
  });
});

describe("campos novos do agente (#5691): contradicted e unproven", () => {
  beforeEach(() => vi.mocked(toast.warning).mockClear());
  afterEach(() => vi.unstubAllGlobals());

  function stubDrawer(body: Record<string, unknown>) {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(body) })));
  }
  function balcaoCom(lockState: () => health.DrawerLockState) {
    const pos = ref<POSProjection | null>(makeProjection({ cash_drawer: AGENT }));
    const agent = useCounterAgent(computed(() => pos.value));
    const call = vi.fn().mockResolvedValue({ ok: true });
    const scope = effectScope();
    const lock = scope.run(() => useDrawerLock({ drawer: agent, actions: computed(() => []), action: { call: call as <T = unknown>(...args: unknown[]) => Promise<T> }, lockState }))!;
    return { call, lock, scope };
  }

  it("contradicted: true vira pulse_unseen, com aviso no cabeçalho, toast e uma linha no livro", async () => {
    stubDrawer({ known: false, calibrated: true, contradicted: true, reason: "A gaveta abriu pelo sistema e o sensor não viu. Meça a gaveta de novo." });
    const { call, lock, scope } = balcaoCom(() => ({ status: "armed", cause: null }));
    const proceed = vi.fn().mockResolvedValue(undefined);
    await lock.guard(proceed);
    await lock.guard(proceed);
    expect(proceed).toHaveBeenCalledTimes(2);
    expect(blindReports(call)).toEqual([expect.objectContaining({ cause: "pulse_unseen" })]);
    expect(toast.warning).toHaveBeenCalledTimes(1);
    expect(headerAlert(lock).alert?.title).toBe("A trava da gaveta não é confiável: o sensor não viu a gaveta abrir.");
    scope.stop();
  });

  it("unproven: true com a trava armada vira cegueira reportada uma vez, mesmo com a gaveta lida fechada", async () => {
    stubDrawer({ known: true, open: false, raw: "0x16" });
    const { call, lock, scope } = balcaoCom(() => ({ status: "armed", cause: null, unproven: true }));
    const proceed = vi.fn().mockResolvedValue(undefined);
    await lock.guard(proceed);
    await lock.guard(proceed);
    expect(proceed).toHaveBeenCalledTimes(2);
    expect(blindReports(call)).toEqual([expect.objectContaining({ cause: "pulse_unseen" })]);
    expect(toast.warning).toHaveBeenCalledTimes(1);
    expect(headerAlert(lock).alert?.title).toBe("A trava da gaveta não é confiável: o sensor não viu a gaveta abrir.");
    scope.stop();
  });

  it("agente sem os campos não muda nada", async () => {
    stubDrawer({ known: true, open: false, raw: "0x16" });
    const { call, lock, scope } = balcaoCom(() => ({ status: "armed", cause: null }));
    await lock.guard(vi.fn().mockResolvedValue(undefined));
    expect(blindReports(call)).toEqual([]);
    expect(toast.warning).not.toHaveBeenCalled();
    expect(headerAlert(lock).alert ?? null).toBeNull();
    scope.stop();
  });

  it("a sonda leva o unproven do /health até o estado da trava, e sem o campo não leva nada", async () => {
    const lockOf = (drawer_lock: Record<string, unknown>) => {
      vi.stubGlobal("fetch", vi.fn(() => Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ ok: true, queue: "Q", build: "b1", drawer_lock }) })));
      const agent = useCounterAgent(computed(() => makeProjection({ cash_drawer: AGENT })));
      return agent.probe().then((result) => health.drawerLockState({ ok: result.ok, message: result.message, drawerLock: result.drawerLock, build: result.build }, true, "b1"));
    };
    expect(await lockOf({ calibrated: true, unproven: true })).toEqual({ status: "armed", cause: null, unproven: true });
    expect(await lockOf({ calibrated: true })).toEqual({ status: "armed", cause: null });
  });
});
