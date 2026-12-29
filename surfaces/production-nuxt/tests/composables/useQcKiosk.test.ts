import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { nextTick, ref } from "vue";
import { installNuxtGlobals } from "../../../operator-kit/tests/support/composableEnv";
import { useQcKiosk } from "~/composables/useQcKiosk";

const env = installNuxtGlobals();
// O dia de verdade; o tique de 15 s só existe com a tela montada, então aqui o teste o dá.
let tick = () => {};
vi.mock("~/composables/useProductionDay", async (original) => {
  const { useProductionDay } = await original<typeof import("~/composables/useProductionDay")>();
  return { useProductionDay: () => { const day = useProductionDay(); tick = day.tick; return day; } };
});

function qcPayload(overrides: Record<string, unknown> = {}) {
  return {
    qc: {
      selected_date: "2026-09-08",
      selected_date_display: "Hoje",
      orders: [],
      closed_count: 0,
      total_count: 0,
      grades: [],
      defects: [],
      recipes: [],
      previous_open_count: 0,
      previous_open_date: "",
      access: {},
      generated_at: "2099-01-01T11:59:00Z",
      source_revision: "qc:1",
      fresh_until: "2099-01-01T12:01:00Z",
      contract_version: 1,
      actions: [
        {
          ref: "finish:42",
          enabled: true,
          proof: "finish-proof",
          expected_rev: 3,
        },
        {
          ref: "quick_finish:7",
          enabled: true,
          proof: "quick-proof",
          expected_rev: null,
        },
        {
          ref: "correct_qc:42",
          enabled: true,
          proof: "correct-proof",
          expected_rev: 4,
        },
        {
          ref: "review_qc:42",
          enabled: true,
          proof: "review-proof",
          expected_rev: 4,
        },
      ],
      ...overrides,
    },
  };
}

describe("useQcKiosk — guarded writes", () => {
  beforeEach(() => env.reset());

  it("starts on the date carried by an alert deep link", () => {
    env.fetchData.value = qcPayload();

    const { selectedDate } = useQcKiosk("2026-09-07");

    expect(selectedDate.value).toBe("2026-09-07");
  });

  it("sends projection metadata on finish and quick-finish", async () => {
    env.fetchData.value = qcPayload();
    const { finish, quickFinish } = useQcKiosk();
    const partition = [{ quantity: "12", quality_grade_ref: "excellent" }];

    await finish(42, 3, "12", partition);
    expect(env.fetchMock).toHaveBeenCalledWith(
      "/api/v1/backstage/production/42/finish/",
      expect.objectContaining({
        body: expect.objectContaining({
          projection_generated_at: "2099-01-01T11:59:00Z",
          source_revision: "qc:1",
          fresh_until: "2099-01-01T12:01:00Z",
          contract_version: 1,
          action_ref: "finish:42",
          action_proof: "finish-proof",
        }),
      }),
    );

    await quickFinish(7, "12", partition);
    expect(env.fetchMock).toHaveBeenCalledWith(
      "/api/v1/backstage/production/quick-finish/",
      expect.objectContaining({
        body: expect.objectContaining({
          source_revision: "qc:1",
          contract_version: 1,
          action_ref: "quick_finish:7",
          action_proof: "quick-proof",
        }),
      }),
    );
  });

  it("blocks both closing paths on stale data and leaves the partition untouched", async () => {
    env.fetchData.value = qcPayload({ fresh_until: "2020-01-01T00:00:00Z" });
    const partition = [{ quantity: "8", quality_grade_ref: "standard" }];
    const { finish, quickFinish, reviewQuality, correctQuality, submitting } =
      useQcKiosk();

    expect((await finish(42, 3, "8", partition)).blocked?.code).toBe(
      "stale_projection",
    );
    expect((await quickFinish(7, "8", partition)).blocked?.code).toBe(
      "stale_projection",
    );
    expect(
      (await correctQuality(42, 3, partition, "Reavaliação")).blocked?.code,
    ).toBe("stale_projection");
    expect((await reviewQuality(42, 3)).blocked?.code).toBe("stale_projection");
    expect(env.fetchMock).not.toHaveBeenCalled();
    expect(submitting.value).toBe(false);
    expect(partition).toEqual([
      { quantity: "8", quality_grade_ref: "standard" },
    ]);
  });

  it("rejects a QC correction without an audit reason before dispatch", async () => {
    env.fetchData.value = qcPayload();
    const { correctQuality, submitting } = useQcKiosk();
    const partition = [{ quantity: "8", quality_grade_ref: "standard" }];

    expect((await correctQuality(42, 3, partition, "   ")).ok).toBe(false);
    expect(env.fetchMock).not.toHaveBeenCalled();
    expect(submitting.value).toBe(false);
  });

  it("confirms manager QC with the projected revision and proof", async () => {
    env.fetchData.value = qcPayload();
    const { reviewQuality } = useQcKiosk();

    await reviewQuality(42, 3);

    expect(env.fetchMock).toHaveBeenCalledWith(
      "/api/v1/backstage/production/42/quality-review/",
      expect.objectContaining({
        method: "POST",
        body: expect.objectContaining({
          expected_rev: 4,
          action_ref: "review_qc:42",
          action_proof: "review-proof",
          idempotency_key: expect.any(String),
        }),
      }),
    );
  });

  it("confirms every clean lot of the day in one guarded request", async () => {
    const card = (pk: number, rev: number, extra = {}) => ({
      pk,
      rev,
      closed: true,
      quality_reviewed: false,
      quality_exception: false,
      ...extra,
    });
    env.fetchData.value = qcPayload({
      orders: [
        card(42, 4),
        card(43, 2),
        card(44, 1, { quality_exception: true }),
        card(45, 3, { quality_reviewed: true }),
        card(46, 0, { closed: false }),
      ],
      actions: [
        {
          ref: "review_qc_batch:digest",
          kind: "review_qc_batch",
          enabled: true,
          proof: "batch-proof",
          expected_rev: null,
        },
      ],
    });
    const { reviewQualityBatch } = useQcKiosk();

    expect((await reviewQualityBatch()).ok).toBe(true);

    expect(env.fetchMock).toHaveBeenCalledTimes(1);
    expect(env.fetchMock).toHaveBeenCalledWith(
      "/api/v1/backstage/production/quality-review/batch/",
      expect.objectContaining({
        method: "POST",
        body: expect.objectContaining({
          target_date: "2026-09-08",
          items: [
            { work_order_id: 42, expected_rev: 4 },
            { work_order_id: 43, expected_rev: 2 },
          ],
          action_ref: "review_qc_batch:digest",
          action_proof: "batch-proof",
          idempotency_key: expect.any(String),
        }),
      }),
    );
  });

  it("does nothing when the projection offers no batch action", async () => {
    env.fetchData.value = qcPayload();
    const { reviewQualityBatch } = useQcKiosk();

    expect((await reviewQualityBatch()).ok).toBe(false);
    expect(env.fetchMock).not.toHaveBeenCalled();
  });

  it("sends one guarded quality correction with audit metadata while pending", async () => {
    env.fetchData.value = qcPayload();
    let resolveRequest!: (value: unknown) => void;
    env.fetchMock.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveRequest = resolve;
        }),
    );
    const { correctQuality, submitting } = useQcKiosk();
    const partition = [
      {
        quantity: "8",
        quality_grade_ref: "fair",
        quality_defect_ref: "shape",
      },
    ];

    const first = correctQuality(42, 3, partition, "  Reavaliação do gestor  ");
    expect(submitting.value).toBe(true);
    expect(env.fetchMock).toHaveBeenCalledWith(
      "/api/v1/backstage/production/42/quality-correction/",
      expect.objectContaining({
        method: "POST",
        body: expect.objectContaining({
          partition,
          reason: "Reavaliação do gestor",
          expected_rev: 4,
          projection_generated_at: "2099-01-01T11:59:00Z",
          source_revision: "qc:1",
          contract_version: 1,
          action_ref: "correct_qc:42",
          action_proof: "correct-proof",
          idempotency_key: expect.any(String),
        }),
      }),
    );

    expect((await correctQuality(42, 3, partition, "Clique repetido")).ok).toBe(
      false,
    );
    expect(env.fetchMock).toHaveBeenCalledTimes(1);

    resolveRequest({ ok: true });
    await expect(first).resolves.toEqual({ ok: true });
    expect(submitting.value).toBe(false);
  });

  it("leva a prova de que é outra massa e a do lote curto no fechamento e no avulso, sem forçar", async () => {
    env.fetchData.value = qcPayload();
    const { finish, quickFinish } = useQcKiosk();
    const partition = [{ quantity: "12", quality_grade_ref: "standard" }];

    await finish(42, 3, "12", partition, false, "", false, "", "", "curto", "outra-massa");
    await quickFinish(7, "12", partition, false, "", "", "curto", "outra-massa");

    const sent = env.fetchMock.mock.calls.map(([url, options]) => [
      url, options.body.short_lot_proof, options.body.material_shortage_proof, options.body.force,
    ]);
    expect(sent).toEqual([
      ["/api/v1/backstage/production/42/finish/", "curto", "outra-massa", false],
      ["/api/v1/backstage/production/quick-finish/", "curto", "outra-massa", false],
    ]);
  });

  it("carries the shortage continuation proof on the force retry", async () => {
    env.fetchData.value = qcPayload();
    const { finish } = useQcKiosk();
    const partition = [{ quantity: "12", quality_grade_ref: "standard" }];

    await finish(
      42,
      3,
      "12",
      partition,
      true,
      "autorizado pelo gestor",
      false,
      "",
      "signed-shortage-proof",
    );

    expect(env.fetchMock).toHaveBeenCalledWith(
      "/api/v1/backstage/production/42/finish/",
      expect.objectContaining({
        body: expect.objectContaining({
          force: true,
          reason: "autorizado pelo gestor",
          override_proof: "signed-shortage-proof",
        }),
      }),
    );
  });
});

describe("useQcKiosk — dado velho visível (WP-F15)", () => {
  beforeEach(() => env.reset());

  /** O `data` que o `useFetch` devolveu: o `useFetch` zera ele quando a leitura falha. */
  const fetched = () =>
    env.useFetchMock.mock.results[0]!.value.data as { value: unknown };

  // Medido no servidor: com a chave velha, ou com a leitura de antes, o lote avulso revisado
  // era recusado como "outra tentativa" até recarregar a tela.
  it("lote avulso recusado: a mesma contagem repete a chave, e outra ganha chave e leitura novas", async () => {
    env.fetchData.value = qcPayload();
    env.fetchMock.mockRejectedValue({ status: 409, data: { error: { code: "material_shortage", missing: [], possibilities: [] } } });
    const { quickFinish } = useQcKiosk();
    const send = async (quantity: string) => {
      await quickFinish(7, quantity, [{ quantity, quality_grade_ref: "standard" }]);
      return env.fetchMock.mock.lastCall![1].body.idempotency_key;
    };
    const first = await send("3");
    expect(await send("3")).toBe(first);
    expect(env.refresh).not.toHaveBeenCalled();
    const revised = await send("4");
    expect(revised).not.toBe(first);
    expect(env.refresh).toHaveBeenCalledTimes(1);
    expect(await send("4")).toBe(revised);
  });

  it("a releitura que falha não apaga o painel: fica a última leitura boa", async () => {
    env.fetchData.value = { qc: { selected_date: "2026-11-26", orders: [], actions: [] } };
    const { kiosk } = useQcKiosk();
    expect(kiosk.value?.selected_date).toBe("2026-11-26");
    fetched().value = null;
    await nextTick();
    expect(kiosk.value?.selected_date).toBe("2026-11-26");
  });

  it("trocar de dia descarta a leitura do dia anterior", async () => {
    env.fetchData.value = { qc: { selected_date: "2026-11-26", orders: [], actions: [] } };
    const { kiosk, selectedDate } = useQcKiosk();
    fetched().value = null;
    selectedDate.value = "2026-11-25";
    await nextTick();
    expect(kiosk.value).toBeNull();
  });
});

// Recusado às 23h55 e confirmado às 0h05: em "hoje", a releitura trocava o dia debaixo do lote.
describe("useQcKiosk: a meia-noite com um lote aberto (#6385)", () => {
  beforeEach(() => {
    env.reset();
    vi.setSystemTime("2026-09-08T23:55:00-03:00");
    env.fetchData.value = qcPayload();
  });
  afterEach(() => void vi.useRealTimers());
  const afterMidnight = () => {
    vi.setSystemTime("2026-09-09T00:05:00-03:00");
    tick();
    return nextTick();
  };
  const sent = () => env.useFetchMock.mock.lastCall![1].query.value;

  it("a releitura leva o dia que a tela mostra, e o dia só vira quando o lote sai", async () => {
    const gestureOpen = ref(true);
    useQcKiosk("", gestureOpen);
    expect(sent()).toEqual({ date: "2026-09-08" });

    await afterMidnight();
    expect(sent()).toEqual({ date: "2026-09-08" });
    expect(env.refresh).not.toHaveBeenCalled();

    gestureOpen.value = false;
    await nextTick();
    expect(sent()).toEqual({});
    expect(env.refresh).toHaveBeenCalledTimes(1);
  });

  it("sem lote aberto, a tela em hoje vira o dia sozinha; em outro dia, fica nele", async () => {
    const { selectedDate } = useQcKiosk();
    await afterMidnight();
    expect(sent()).toEqual({});
    expect(env.refresh).toHaveBeenCalledTimes(1);
    selectedDate.value = "2026-09-07";
    await nextTick();
    expect(sent()).toEqual({ date: "2026-09-07" });
    expect(env.refresh).toHaveBeenCalledTimes(2);
  });
});
