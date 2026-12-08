import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { nextTick } from "vue";
import { installNuxtGlobals } from "../../../operator-kit/tests/support/composableEnv";
import { defaultPlanningDate, useProductionBoard } from "~/composables/useProductionBoard";

const env = installNuxtGlobals();

function boardPayload(overrides: Record<string, unknown> = {}) {
  return {
    board: {
      selected_date: "2026-07-06",
      selected_date_display: "domingo, 6 de julho",
      selected_position_ref: "forno",
      default_position_pk: 1,
      positions: [{ pk: 1, ref: "forno", name: "Forno", is_default: true }],
      access: {},
      generated_at: "2099-01-01T11:59:00Z",
      source_revision: "board:1",
      fresh_until: "2099-01-01T12:01:00Z",
      contract_version: 1,
      actions: [
        {
          ref: "plan:5:2026-07-06:forno",
          enabled: true,
          proof: "plan-proof",
          expected_rev: null,
        },
        {
          ref: "plan_suggested:5:2026-07-06:forno:8",
          enabled: true,
          proof: "suggested-proof",
          expected_rev: null,
        },
        {
          ref: "start:42",
          enabled: true,
          proof: "start-proof",
          expected_rev: 3,
        },
        {
          ref: "void:42",
          enabled: true,
          proof: "void-proof",
          expected_rev: 3,
        },
      ],
      base_recipes: [],
      matrix_rows: [{ output_sku: "PAO-001", recipe_name: "Pão", planned_qty: "0" }],
      counts: { planned: 3, started: 1, finished: 0 },
      ...overrides,
    },
  };
}

describe("useProductionBoard — default date", () => {
  beforeEach(() => env.reset());

  it("honra a data inicial recebida (Produção abre em HOJE, não no default de planejamento)", () => {
    env.fetchData.value = boardPayload();
    const { selectedDate } = useProductionBoard("2026-01-15");
    // A grade da Produção passa HOJE explicitamente; o composable não force o
    // default de planejamento (amanhã à tarde) por cima.
    expect(selectedDate.value).toBe("2026-01-15");
  });

  it("sem argumento, mantém o default de planejamento (compatível)", () => {
    env.fetchData.value = boardPayload();
    const { selectedDate } = useProductionBoard();
    expect(selectedDate.value).toBe(defaultPlanningDate());
  });
});

describe("useProductionBoard — read derivations", () => {
  beforeEach(() => env.reset());

  it("derives board/rows/counts/dateDisplay from the fetch payload", () => {
    env.fetchData.value = boardPayload();
    const { board, rows, counts, dateDisplay } = useProductionBoard();
    expect(board.value?.selected_date).toBe("2026-07-06");
    expect(rows.value).toHaveLength(1);
    expect(counts.value?.planned).toBe(3);
    expect(dateDisplay.value).toBe("domingo, 6 de julho");
  });

  it("degrades to safe empties when the payload is null (never throws)", () => {
    env.fetchData.value = null;
    const { board, rows, counts, dateDisplay } = useProductionBoard();
    expect(board.value).toBeNull();
    expect(rows.value).toEqual([]);
    expect(counts.value).toBeNull();
    expect(dateDisplay.value).toBe("");
  });
});

// #3670 (resto do WP-F15): com o Django parado, a releitura falha e o `useFetch` zera o
// dado; o quadro fica com a última leitura boa do dia que mostra, como o quiosque.
describe("useProductionBoard — dado velho visível (#3670)", () => {
  beforeEach(() => env.reset());

  const fetched = () =>
    env.useFetchMock.mock.results[0]!.value.data as { value: unknown };

  it("a releitura que falha não apaga o quadro: fica a última leitura boa", async () => {
    env.fetchData.value = boardPayload();
    const { board, rows } = useProductionBoard("2026-07-06");
    expect(rows.value).toHaveLength(1);
    fetched().value = null;
    await nextTick();
    expect(board.value?.selected_date).toBe("2026-07-06");
    expect(rows.value).toHaveLength(1);
  });

  it("trocar de dia descarta a leitura do dia anterior", async () => {
    env.fetchData.value = boardPayload();
    const { board, selectedDate } = useProductionBoard("2026-07-06");
    fetched().value = null;
    selectedDate.value = "2026-07-07";
    await nextTick();
    expect(board.value).toBeNull();
  });
});

describe("useProductionBoard — plan/start writes", () => {
  beforeEach(() => env.reset());

  it("plan POSTs to the plan endpoint and reconciles via refresh on success", async () => {
    env.fetchData.value = boardPayload();
    const { plan } = useProductionBoard();
    const res = await plan("PAO-001", {
      recipe_id: 5,
      quantity: "12",
      target_date: "2026-07-06",
      position_ref: "forno",
      expected_rev: null,
    });
    expect(res.ok).toBe(true);
    expect(env.fetchMock).toHaveBeenCalledWith(
      "/api/v1/backstage/production/plan/",
      expect.objectContaining({
        method: "POST",
        body: expect.objectContaining({
          recipe_id: 5,
          quantity: "12",
          expected_rev: null,
          projection_generated_at: "2099-01-01T11:59:00Z",
          source_revision: "board:1",
          fresh_until: "2099-01-01T12:01:00Z",
          contract_version: 1,
          action_ref: "plan:5:2026-07-06:forno",
          action_proof: "plan-proof",
          idempotency_key: expect.any(String),
        }),
      }),
    );
    expect(env.refresh).toHaveBeenCalledOnce();
  });

  it("start POSTs to the per-WO start endpoint", async () => {
    env.fetchData.value = boardPayload();
    const { start } = useProductionBoard();
    const res = await start("PAO-001", 42, 3, "30");
    expect(res.ok).toBe(true);
    expect(env.fetchMock).toHaveBeenCalledWith(
      "/api/v1/backstage/production/42/start/",
      expect.objectContaining({
        method: "POST",
        body: expect.objectContaining({
          quantity: "30",
          expected_rev: 3,
          projection_generated_at: "2099-01-01T11:59:00Z",
          source_revision: "board:1",
          fresh_until: "2099-01-01T12:01:00Z",
          contract_version: 1,
          action_ref: "start:42",
          action_proof: "start-proof",
          idempotency_key: expect.any(String),
        }),
      }),
    );
  });

  // #3438: "Abrir com N" e "Abrir assim mesmo" repetem a MESMA tentativa (a mesma chave),
  // cada um com a sua prova; sem prova, o corpo não leva o campo.
  it("start leva as provas do lote curto e da falta de insumo na mesma tentativa", async () => {
    env.fetchData.value = boardPayload();
    const { start } = useProductionBoard();
    env.fetchMock.mockRejectedValueOnce({ data: { error: { code: "order_shortage", possibilities: [] } } });
    await start("PAO-001", 42, 3, "4");
    const first = env.fetchMock.mock.calls.at(-1)![1].body;
    expect(first).not.toHaveProperty("short_lot_proof");
    expect(first).not.toHaveProperty("material_shortage_proof");

    await start("PAO-001", 42, 3, "4", { shortLot: "curto" });
    const second = env.fetchMock.mock.calls.at(-1)![1].body;
    expect(second.short_lot_proof).toBe("curto");
    expect(second).not.toHaveProperty("material_shortage_proof");
    expect(second.idempotency_key).toBe(first.idempotency_key);

    await start("PAO-001", 42, 3, "4", { materialShortage: "aviso", shortLot: "curto" });
    const third = env.fetchMock.mock.calls.at(-1)![1].body;
    expect(third).toMatchObject({ short_lot_proof: "curto", material_shortage_proof: "aviso" });
  });

  it("void POSTs to the per-WO void endpoint with the action of THIS board (#2957)", async () => {
    env.fetchData.value = boardPayload();
    const { voidOrder } = useProductionBoard();
    const res = await voidOrder("PAO-001", 42, 3, "queimou");
    expect(res.ok).toBe(true);
    expect(env.fetchMock).toHaveBeenCalledWith(
      "/api/v1/backstage/production/42/void/",
      expect.objectContaining({
        method: "POST",
        body: expect.objectContaining({
          reason: "queimou",
          expected_rev: 3,
          source_revision: "board:1",
          action_ref: "void:42",
          action_proof: "void-proof",
          idempotency_key: expect.any(String),
        }),
      }),
    );
  });

  it("void of a lot the board does not offer says so, and sends nothing", async () => {
    env.fetchData.value = boardPayload();
    const { voidOrder } = useProductionBoard();
    const res = await voidOrder("PAO-001", 99, 1, "queimou");
    expect(res.ok).toBe(false);
    expect(env.fetchMock).not.toHaveBeenCalledWith("/api/v1/backstage/production/99/void/", expect.anything());
    expect(env.sonner.error).toHaveBeenCalled();
  });

  it("uses the quantity-bound suggested action and preserves an override proof", async () => {
    env.fetchData.value = boardPayload();
    const { plan } = useProductionBoard();

    await plan("PAO-001", {
      recipe_id: 5,
      quantity: "8.000",
      target_date: "2026-07-06",
      position_ref: "forno",
      expected_rev: null,
      source: "suggested",
      force: true,
      reason: "autorizado",
      override_proof: "shortage-proof",
    });

    expect(env.fetchMock).toHaveBeenCalledWith(
      "/api/v1/backstage/production/plan/",
      expect.objectContaining({
        body: expect.objectContaining({
          action_ref: "plan_suggested:5:2026-07-06:forno:8",
          action_proof: "suggested-proof",
          override_proof: "shortage-proof",
        }),
      }),
    );
  });

  it("guards against a second in-flight write on the same row (optimistic dedup)", async () => {
    env.fetchData.value = boardPayload();
    let release!: () => void;
    env.fetchMock.mockImplementationOnce(() => new Promise<void>((r) => (release = r)));
    const { plan, isBusy } = useProductionBoard();

    const first = plan("PAO-001", {
      recipe_id: 5,
      quantity: "12",
      target_date: "2026-07-06",
      position_ref: "forno",
      expected_rev: null,
    });
    expect(isBusy("PAO-001")).toBe(true);
    const second = await plan("PAO-001", {
      recipe_id: 5,
      quantity: "9",
      target_date: "2026-07-06",
      position_ref: "forno",
      expected_rev: null,
    });
    expect(second.ok).toBe(false); // rejected while first still in flight
    expect(env.fetchMock).toHaveBeenCalledTimes(1);

    release();
    await first;
    expect(isBusy("PAO-001")).toBe(false); // rolled back after settle
  });

  it("surfaces a structured shortage instead of a toast when the server reports one", async () => {
    env.fetchData.value = boardPayload();
    env.fetchMock.mockRejectedValueOnce({ data: { error: { code: "material_shortage", missing: [] } } });
    const { plan } = useProductionBoard();
    const res = await plan("PAO-001", {
      recipe_id: 5,
      quantity: "12",
      target_date: "2026-07-06",
      position_ref: "forno",
      expected_rev: null,
    });
    expect(res.ok).toBe(false);
    expect(res.shortage?.code).toBe("material_shortage");
    expect(env.sonner.error).not.toHaveBeenCalled();
  });

  // WP-F14 (P1-13): depois da recusa, "Salvar com justificativa" repete a MESMA
  // tentativa (mesma chave); "Revisar quantidade" com outro número é outra tentativa.
  // Com a chave velha, o servidor recusava o número revisado como conflito.
  it("após a recusa, o mesmo número repete a chave e outro número ganha chave nova", async () => {
    env.fetchData.value = boardPayload();
    env.fetchMock.mockRejectedValueOnce({ data: { error: { code: "order_shortage", possibilities: [] } } });
    const { plan } = useProductionBoard();
    const base = { recipe_id: 5, target_date: "2026-07-06", position_ref: "forno", expected_rev: null };

    await plan("PAO-001", { ...base, quantity: "8" });
    await plan("PAO-001", { ...base, quantity: "8", force: true, reason: "ok", override_proof: "p" });
    await plan("PAO-001", { ...base, quantity: "12" });

    const keys = env.fetchMock.mock.calls
      .filter(([url]) => url === "/api/v1/backstage/production/plan/")
      .map(([, init]) => (init as { body: { idempotency_key: string } }).body.idempotency_key);
    expect(keys).toHaveLength(3);
    expect(keys[1]).toBe(keys[0]);
    expect(keys[2]).not.toBe(keys[0]);
  });

  it("toasts a friendly message on a generic failure", async () => {
    env.fetchData.value = boardPayload();
    env.fetchMock.mockRejectedValueOnce({ data: { detail: "Banco fora do ar" } });
    const { start } = useProductionBoard();
    const res = await start("PAO-001", 42, 3, "30");
    expect(res.ok).toBe(false);
    expect(env.sonner.error).toHaveBeenCalledWith("Banco fora do ar");
  });

  // ── Números vencidos na tela (a mensagem "dados desatualizados", 21/09) ──
  // A projeção vale 90 s a partir de quando CHEGOU a este dispositivo. Vencida,
  // a própria tela busca números novos antes de desistir do toque.

  const T0 = Date.parse("2026-09-21T15:00:00Z");
  const boardData = () =>
    env.useFetchMock.mock.results.at(-1)!.value.data as { value: unknown };

  // boardPayload vale 120 s (11:59:00 → 12:01:00).
  function expireAfterReceipt(seconds = 121) {
    vi.setSystemTime(T0 + seconds * 1_000);
  }

  it("expired and the server does not answer: blocks before POST, preserves the input, says nothing was saved", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(T0);
    try {
      env.fetchData.value = boardPayload();
      const payload = {
        recipe_id: 5,
        quantity: "12",
        target_date: "2026-07-06",
        position_ref: "forno",
        expected_rev: null,
      };
      const { plan } = useProductionBoard();
      expireAfterReceipt();
      const result = await plan("PAO-001", payload);

      expect(env.refresh).toHaveBeenCalledOnce(); // tentou buscar antes de desistir
      expect(result.blocked?.code).toBe("stale_projection");
      expect(env.fetchMock).not.toHaveBeenCalled();
      expect(payload.quantity).toBe("12");
      const [detail, options] = env.sonner.error.mock.calls[0]!;
      expect(detail).toMatch(/^Nada foi salvo/);
      expect(detail).toContain("continua aqui");
      expect(options).toEqual(
        expect.objectContaining({ action: expect.objectContaining({ label: "Tentar de novo" }) }),
      );
    } finally {
      vi.useRealTimers();
    }
  });

  it("expired but nothing changed: fetches fresh numbers and sends the tap without bothering the operator", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(T0);
    try {
      env.fetchData.value = boardPayload();
      const { start } = useProductionBoard();
      const data = boardData();
      env.refresh.mockImplementationOnce(async () => {
        data.value = boardPayload({
          generated_at: "2099-01-01T12:01:30Z",
          source_revision: "board:2",
          fresh_until: "2099-01-01T12:03:00Z",
        });
      });
      expireAfterReceipt();
      const res = await start("PAO-001", 42, 3, "30");

      expect(res.ok).toBe(true);
      expect(env.sonner.error).not.toHaveBeenCalled();
      expect(env.fetchMock).toHaveBeenCalledWith(
        "/api/v1/backstage/production/42/start/",
        expect.objectContaining({
          body: expect.objectContaining({ expected_rev: 3, source_revision: "board:2" }),
        }),
      );
    } finally {
      vi.useRealTimers();
    }
  });

  it("the device clock running ahead of the server no longer refuses a board that just arrived", async () => {
    // Relógio do tablet 10 min à frente: o `fresh_until` do servidor já "passou"
    // pelo relógio local no instante em que chega. Antes: toda ação recusada.
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(Date.parse("2099-01-01T12:10:00Z"));
    try {
      env.fetchData.value = boardPayload();
      const res = await useProductionBoard().start("PAO-001", 42, 3, "30");
      expect(res.ok).toBe(true);
      expect(env.refresh).toHaveBeenCalledOnce(); // só o reconcile pós-POST
    } finally {
      vi.useRealTimers();
    }
  });

  it("the board refreshed under an open dialog and the batch changed elsewhere: refuses instead of overwriting in silence", async () => {
    // O diálogo mostrava rev 3; o poll trouxe rev 4 (outra bancada ajustou).
    // Antes, o POST mandava a rev 4 da projeção e sobrescrevia a outra tela.
    env.fetchData.value = boardPayload({
      actions: [
        { ref: "plan:42", enabled: true, proof: "plan-42-proof", expected_rev: 4 },
        { ref: "start:42", enabled: true, proof: "start-proof", expected_rev: 4 },
      ],
    });
    const { plan, start } = useProductionBoard();

    const planned = await plan("PAO-001", {
      recipe_id: 5,
      work_order_id: 42,
      quantity: "40",
      target_date: "2026-07-06",
      position_ref: "forno",
      expected_rev: 3,
    });
    const started = await start("PAO-001", 42, 3, "30");

    expect(planned.blocked?.code).toBe("changed_elsewhere");
    expect(started.blocked?.code).toBe("changed_elsewhere");
    expect(env.fetchMock).not.toHaveBeenCalled();
    expect(env.sonner.error).toHaveBeenCalledWith(
      expect.stringContaining("outra tela alterou este lote"),
    );
  });

  it("a server-side stale refusal refreshes on its own and asks only to confirm again", async () => {
    env.fetchData.value = boardPayload();
    env.fetchMock.mockRejectedValueOnce({
      data: {
        detail: "Nada foi salvo: os números desta tela passaram do prazo antes de o pedido chegar.",
        error: {
          code: "stale_projection",
          age_seconds: 91,
          sent_rev: 3,
          current_rev: null,
          current: null,
          recovery: { action: "refresh", label: "Atualizar os números" },
        },
      },
    });

    const result = await useProductionBoard().start("PAO-001", 42, 3, "30");
    expect(result.ok).toBe(false);
    expect(env.sonner.error).toHaveBeenCalledWith(
      "Nada foi salvo: os números desta tela passaram do prazo antes de o pedido chegar.",
      { description: "Os números já foram atualizados. Confira e confirme de novo." },
    );
    expect(env.refresh).toHaveBeenCalledOnce(); // sem depender de um toque
  });
});

describe("defaultPlanningDate", () => {
  it("plans today in the morning, tomorrow after noon (baker's calm-afternoon rhythm)", () => {
    expect(defaultPlanningDate(new Date("2026-07-06T12:00:00Z"))).toBe("2026-07-06");
    expect(defaultPlanningDate(new Date("2026-07-06T16:00:00Z"))).toBe("2026-07-07");
  });

  it("uses the bakery clock during the UTC/BRT date gap", () => {
    // 23:30 BRT ainda é 09/set, mas o planejamento já aponta para amanhã.
    expect(defaultPlanningDate(new Date("2026-09-10T02:30:00Z"))).toBe("2026-09-10");
  });
});

/** EventSource de mentira: `failForGood` é a reconexão que recebeu 502 (CLOSED). */
class FakeEventSource {
  static instances: FakeEventSource[] = [];
  readyState = 0;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  listeners = new Map<string, Array<() => void>>();
  close = vi.fn(() => {
    this.readyState = 2;
  });
  constructor(public url: string) {
    FakeEventSource.instances.push(this);
  }
  addEventListener(name: string, handler: () => void) {
    this.listeners.set(name, [...(this.listeners.get(name) ?? []), handler]);
  }
  emit(name: string) {
    for (const handler of this.listeners.get(name) ?? []) handler();
  }
  open() {
    this.readyState = 1;
    this.onopen?.();
  }
  failForGood() {
    this.readyState = 2;
    this.onerror?.();
  }
}

/** Monta o composable com lifecycle e browser mínimos, e devolve o desmontar. */
async function withMountedBrowser<T>(build: () => T): Promise<{ value: T; unmount: () => void }> {
  const mounts: Array<() => void> = [];
  const unmounts: Array<() => void> = [];
  FakeEventSource.instances = [];
  vi.stubGlobal("onMounted", (callback: () => void) => {
    mounts.push(callback);
  });
  vi.stubGlobal("onBeforeUnmount", (callback: () => void) => {
    unmounts.push(callback);
  });
  vi.stubGlobal("EventSource", FakeEventSource);
  vi.stubGlobal("ssePath", (await import("../../../operator-kit/app/utils/ssePath")).ssePath);
  const value = build();
  mounts.forEach((callback) => callback());
  return { value, unmount: () => unmounts.forEach((callback) => callback()) };
}

describe("useProductionBoard — SSE da Produção (ADR-016, P2-18)", () => {
  beforeEach(() => {
    env.reset();
    env.fetchData.value = boardPayload();
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("ouve o canal backstage-production e refaz o GET canônico a cada lote que muda", async () => {
    const { value, unmount } = await withMountedBrowser(() => useProductionBoard("2026-07-06"));
    try {
      const source = FakeEventSource.instances[0]!;
      expect(source.url).toBe("/sse/production");
      expect(source.listeners.has("backstage-production-update")).toBe(true);
      source.open();
      expect(value.realtime.value).toBe("live");
      env.refresh.mockClear();
      source.emit("backstage-production-update"); // o forno abriu um lote
      await vi.advanceTimersByTimeAsync(0);
      expect(env.refresh).toHaveBeenCalledTimes(1);
    } finally {
      unmount();
    }
  });

  it("rajada de avisos (plano em massa) vira uma releitura em voo e uma depois, não uma por aviso", async () => {
    const releases: Array<() => void> = [];
    env.refresh.mockImplementation(
      () =>
        new Promise<void>((resolve) => {
          releases.push(resolve);
        }),
    );
    const { unmount } = await withMountedBrowser(() => useProductionBoard("2026-07-06"));
    try {
      const source = FakeEventSource.instances[0]!;
      source.open();
      env.refresh.mockClear();
      for (let i = 0; i < 5; i++) source.emit("backstage-production-update");
      expect(env.refresh).toHaveBeenCalledTimes(1);
      releases.shift()?.();
      await vi.advanceTimersByTimeAsync(0);
      expect(env.refresh).toHaveBeenCalledTimes(2);
      releases.shift()?.();
      await vi.advanceTimersByTimeAsync(0);
      expect(env.refresh).toHaveBeenCalledTimes(2);
    } finally {
      unmount();
    }
  });

  it("volta a ouvir depois do 502 de deploy e cobre o que passou no meio", async () => {
    const { value, unmount } = await withMountedBrowser(() => useProductionBoard("2026-07-06"));
    try {
      FakeEventSource.instances[0]!.open();
      FakeEventSource.instances[0]!.failForGood();
      expect(value.realtime.value).toBe("polling");
      await vi.advanceTimersByTimeAsync(2_000);
      expect(FakeEventSource.instances).toHaveLength(2);
      env.refresh.mockClear();
      FakeEventSource.instances[1]!.open();
      await vi.advanceTimersByTimeAsync(0);
      expect(value.realtime.value).toBe("live");
      expect(env.refresh).toHaveBeenCalledTimes(1);
    } finally {
      unmount();
    }
  });

  it("desmontar fecha o stream", async () => {
    const { unmount } = await withMountedBrowser(() => useProductionBoard("2026-07-06"));
    const source = FakeEventSource.instances[0]!;
    unmount();
    expect(source.close).toHaveBeenCalled();
  });
});
