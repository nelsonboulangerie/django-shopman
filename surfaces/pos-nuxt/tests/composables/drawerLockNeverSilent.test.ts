// A trava da gaveta nunca fica desligada em silêncio (DEV-2026-1486). O dono, 21/12:
// "falhar silenciosamente, algo proibido no nosso sistema". Só a gaveta de chave cala.
import { describe, expect, it, vi } from "vitest";
import { computed } from "vue";

import type { DrawerState } from "~/composables/useCounterAgent";
import { useDrawerCalibration } from "~/composables/useDrawerCalibration";
import { useDrawerLock } from "~/composables/useDrawerLock";
import * as health from "~/presentation/terminalHealth";
import type { AgentProbe } from "~/presentation/terminalHealth";

vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), warning: vi.fn() } }));

const EXPECTED = "9c57ef28";
const probe = (extra: Partial<AgentProbe>): AgentProbe => ({ ok: true, message: "", ...extra });
const { drawerLockState, drawerLockAlert } = health as Partial<typeof health> & {
  drawerLockState?: (p: AgentProbe | null, canKick: boolean, expected?: string) => { status: string; cause: string | null };
};

describe("drawerLockState: todo estado não armado tem causa", () => {
  it("existe", () => {
    expect(typeof drawerLockState).toBe("function");
  });

  it.each([
    ["agente de setembro: responde a trava sem medição, carimbo antigo", probe({ build: "97388d53", drawerLock: { calibrated: false } }), "agent_outdated"],
    ["agente antigo demais para falar da trava", probe({ build: "f738f115" }), "agent_outdated"],
    ["agente sem resposta", { ok: false, message: "O agente não respondeu." }, "agent_unreachable"],
    ["agente atual sem medição", probe({ build: EXPECTED, drawerLock: { calibrated: false } }), "never_measured"],
  ] as const)("%s", (_nome, p, cause) => {
    expect(drawerLockState?.(p, true, EXPECTED)).toEqual({ status: "off", cause });
  });

  it("armada, gaveta de chave e sonda no ar: sem causa", () => {
    expect(drawerLockState?.(probe({ build: "97388d53", drawerLock: { calibrated: true } }), true, EXPECTED)?.status).toBe("armed");
    expect(drawerLockState?.(probe({ drawerLock: { calibrated: false } }), false, EXPECTED)?.status).toBe("not_applicable");
    expect(drawerLockState?.({ ok: null, message: "" }, true, EXPECTED)?.status).toBe("pending");
    expect(drawerLockState?.(null, true, EXPECTED)?.status).toBe("pending");
  });
});

describe("drawerLockAlert: uma linha com o porquê e o gesto", () => {
  const exits = (over: Partial<Parameters<typeof health.drawerLockAlert>[1]> = {}) => ({
    canKick: true,
    expectedBuild: EXPECTED,
    updateHref: "https://gestor.example/admin/pos/terminal/pdv-main/agent/",
    onArm: vi.fn(),
    onRecheck: vi.fn(),
    ...over,
  });
  const call = (p: AgentProbe | null, e: ReturnType<typeof exits>) =>
    (drawerLockAlert as unknown as (p: AgentProbe | null, e: unknown) => ReturnType<typeof health.drawerLockAlert>)(p, e);

  it("o balcão real (agente de setembro): diz que o agente está desatualizado e leva à atualização", () => {
    const e = exits();
    const open = vi.spyOn(window, "open").mockReturnValue(null);
    const alert = call(probe({ build: "97388d53", drawerLock: { calibrated: false } }), e);

    expect(alert?.title).toBe("A trava da gaveta está desligada: o agente deste balcão está desatualizado.");
    expect(alert?.action?.label).toBe("Atualizar o agente");
    alert?.action?.onSelect?.(new Event("click"));
    expect(open).toHaveBeenCalledWith(e.updateHref, "_blank", "noopener");
    alert?.secondaryAction?.onSelect?.(new Event("click"));
    expect(e.onRecheck).toHaveBeenCalledTimes(1);
    open.mockRestore();
  });

  it("quem não entra no Admin lê que deve chamar o gerente, sem botão morto", () => {
    const alert = call(probe({ build: "97388d53", drawerLock: { calibrated: false } }), exits({ updateHref: "" }));
    expect(alert?.description).toContain("Chame o gerente");
    expect(alert?.action).toBeUndefined();
    expect(alert?.noAction).toBeTruthy();
  });

  it("agente sem resposta: diz e oferece conferir de novo", () => {
    const e = exits();
    const alert = call({ ok: false, message: "O agente não respondeu." }, e);
    expect(alert?.title).toBe("A trava da gaveta está desligada: o agente deste balcão não respondeu.");
    alert?.action?.onSelect?.(new Event("click"));
    expect(e.onRecheck).toHaveBeenCalledTimes(1);
  });

  it("agente atual sem medição: Ligar a trava", () => {
    const e = exits();
    const p = probe({ build: EXPECTED, drawerLock: { calibrated: false } });
    expect(drawerLockState?.(p, true, EXPECTED)?.cause).toBe("never_measured");
    const alert = call(p, e);
    expect(alert?.action?.label).toBe("Ligar a trava");
    alert?.action?.onSelect?.(new Event("click"));
    expect(e.onArm).toHaveBeenCalledTimes(1);
  });

  it.each([
    ["sensor sem resposta", { calibrated: false, unreadable: true, unchanged: 0 }],
    ["duas aberturas sem mudança", { calibrated: false, unreadable: false, unchanged: 2 }],
  ])("medição sozinha falhou (%s): diz que este balcão não informa, nunca calado", (_nome, drawerLock) => {
    const e = exits();
    const p = probe({ build: EXPECTED, drawerLock });
    expect(drawerLockState?.(p, true, EXPECTED)?.cause).toBe("sensor_mute");
    const alert = call(p, e);
    // Trava de copy: frase inteira, sem jargão interno, com a saída certa (o equipamento).
    expect(alert?.title).toBe("Este balcão não informa se a gaveta está aberta.");
    expect(alert?.description).toBe(
      "A impressora não diz se a gaveta abriu, então a venda começa mesmo com ela aberta. Avise o gerente: o conserto é no equipamento do balcão. Depois, toque em Medir de novo.",
    );
    expect(alert?.noAction).toBeUndefined();
    expect(alert?.action?.label).toBe("Medir de novo");
    alert?.action?.onSelect?.(new Event("click"));
    expect(e.onArm).toHaveBeenCalledTimes(1);
  });

  it("uma abertura sem mudança ainda não condena o sensor", () => {
    const p = probe({ build: EXPECTED, drawerLock: { calibrated: false, unchanged: 1 } });
    expect(drawerLockState?.(p, true, EXPECTED)?.cause).toBe("never_measured");
  });

  it("nenhum texto usa travessão", () => {
    for (const p of [
      probe({ build: "97388d53", drawerLock: { calibrated: false } }),
      { ok: false, message: "x" } as AgentProbe,
      probe({ build: EXPECTED, drawerLock: { calibrated: false } }),
    ]) {
      const alert = call(p, exits());
      expect(`${alert?.title} ${alert?.description}`).not.toMatch(/[\u2013\u2014]/);
    }
  });

  it("só a gaveta de chave e a trava armada ficam sem aviso", () => {
    expect(call(probe({ build: "97388d53", drawerLock: { calibrated: false } }), exits({ canKick: false }))).toBeNull();
    expect(call(probe({ build: EXPECTED, drawerLock: { calibrated: true } }), exits())).toBeNull();
  });
});

describe("vender com a trava desligada vira fato, uma vez por causa, sem segurar a venda", () => {
  const UNMEASURED: DrawerState = { known: false, reason: "esta estacao nunca mediu a gaveta.", calibrated: false };
  const URL = "/api/v1/backstage/pos/cash/drawer-lock-off/";
  const lockWith = (state: DrawerState, lockState: () => health.DrawerLockState, call = vi.fn().mockResolvedValue({ ok: true })) => ({
    call,
    lock: useDrawerLock({
      drawer: { readState: vi.fn().mockResolvedValue(state) },
      actions: computed(() => []),
      action: { call: call as <T = unknown>(...args: unknown[]) => Promise<T> },
      lockState,
    } as Parameters<typeof useDrawerLock>[0]),
  });

  it("o guard sobe drawer_lock_off com a causa e a venda segue", async () => {
    const { lock, call } = lockWith(UNMEASURED, () => ({ status: "off", cause: "agent_outdated" }));
    const proceed = vi.fn().mockResolvedValue(undefined);
    await lock.guard(proceed);
    await lock.guard(proceed);
    expect(proceed).toHaveBeenCalledTimes(2);
    expect(call).toHaveBeenCalledTimes(1);
    expect(call).toHaveBeenCalledWith(URL, { body: { cause: "agent_outdated", reason: UNMEASURED.reason } });
  });

  it.each([
    ["agente respondeu sem medição", UNMEASURED, "never_measured"],
    ["agente não respondeu", { known: false, reason: "O agente não respondeu.", calibrated: false, reachable: false }, "agent_unreachable"],
  ] as const)("sonda ainda no ar na primeira venda (%s): registra pela leitura da gaveta", async (_nome, state, cause) => {
    const { lock, call } = lockWith(state, () => ({ status: "pending", cause: null }));
    const proceed = vi.fn().mockResolvedValue(undefined);
    await lock.guard(proceed);
    expect(proceed).toHaveBeenCalledTimes(1);
    expect(call).toHaveBeenCalledWith(URL, { body: { cause, reason: state.reason } });
  });

  it("gaveta de chave: nada a registrar", async () => {
    const { lock, call } = lockWith(UNMEASURED, () => ({ status: "not_applicable", cause: null }));
    await lock.guard(vi.fn().mockResolvedValue(undefined));
    expect(call).not.toHaveBeenCalled();
  });

  it("armada e a leitura não sabe: é sensor cego, nunca silêncio (DEV-2026-1526)", async () => {
    const { lock, call } = lockWith(UNMEASURED, () => ({ status: "armed", cause: null }));
    await lock.guard(vi.fn().mockResolvedValue(undefined));
    expect(call).toHaveBeenCalledWith("/api/v1/backstage/pos/cash/drawer-blind/", {
      body: { reason: UNMEASURED.reason, cause: "no_answer" },
    });
  });

  it("servidor fora: a venda segue e a próxima tenta registrar de novo", async () => {
    const failing = vi.fn().mockRejectedValueOnce(new Error("offline")).mockResolvedValue({ ok: true });
    const { lock, call } = lockWith(UNMEASURED, () => ({ status: "off", cause: "never_measured" }), failing);
    const proceed = vi.fn().mockResolvedValue(undefined);
    await lock.guard(proceed);
    await new Promise((resolve) => setTimeout(resolve, 0));
    await lock.guard(proceed);
    expect(proceed).toHaveBeenCalledTimes(2);
    expect(call).toHaveBeenCalledTimes(2);
  });
});

describe("depois de ligada, a próxima venda com a gaveta aberta não começa", () => {
  it("medição pela tela num agente com sensor falso, e o guard barra a venda", async () => {
    vi.useFakeTimers();
    // O agente falso: lê 0x16 com a gaveta fechada e 0x12 aberta (o balcão da
    // Nelson), e só responde `known` depois de medido, como o de verdade.
    const agent = { open: false, closedByte: null as number | null, calibrated: false };
    const byte = () => (agent.open ? 0x12 : 0x16);
    const calibrate = vi.fn(async (step: "closed" | "open") => {
      if (step === "closed") {
        agent.closedByte = byte();
        return { ok: true, reason: "" };
      }
      if (agent.closedByte === null || agent.closedByte === byte()) return { ok: false, reason: "igual" };
      agent.calibrated = true;
      return { ok: true, reason: "" };
    });
    const readState = vi.fn(async (): Promise<DrawerState> => agent.calibrated
      ? { known: true, open: byte() !== agent.closedByte, raw: `0x${byte().toString(16)}` }
      : { known: false, reason: "nunca mediu", calibrated: false });
    const calibration = useDrawerCalibration({
      calibrate,
      openDrawer: async () => { agent.open = true; return { ok: true, reason: "" }; },
      onArmed: vi.fn(),
    });

    const measuring = calibration.measure();
    await vi.advanceTimersByTimeAsync(1000);
    await measuring;
    expect(calibration.state.value).toBe("armed");

    // O operador NÃO fechou a gaveta depois da medição e toca no próximo item.
    const lock = useDrawerLock({
      drawer: { readState },
      actions: computed(() => []),
      action: { call: vi.fn().mockResolvedValue({ ok: true }) as <T = unknown>(...args: unknown[]) => Promise<T> },
    });
    const proceed = vi.fn().mockResolvedValue(undefined);
    await lock.guard(proceed);
    expect(proceed).not.toHaveBeenCalled();
    expect(lock.open.value).toBe(true);

    // Fechou a gaveta: a venda anda sozinha.
    agent.open = false;
    await vi.advanceTimersByTimeAsync(400);
    expect(proceed).toHaveBeenCalledTimes(1);
    expect(lock.open.value).toBe(false);
    lock.dismiss();
    vi.useRealTimers();
  });
});
