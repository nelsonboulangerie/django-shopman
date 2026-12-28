// N2 e N3 da verificação das Entregas de 01/12/2026. Chamar o entregador pelo cartão do
// Painel ou pelo detalhe, e a chamada ser recusada: o sheet fechava sem dizer nada, e quem
// tocou achava que o entregador vinha. E "Chamar separadas" trocava o entregador da casa
// pela central, que cobra.
import { nextTick, ref } from "vue";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { installNuxtGlobals } from "../../../operator-kit/tests/support/composableEnv";
import type { DeliveriesProjection, DeliveryStopProjection } from "../../app/generated/ordersContract";

const env = installNuxtGlobals();
const execute = vi.fn(async (..._args: unknown[]) => true);
const executeRide = vi.fn(async (..._args: unknown[]) => ({ outcome: "applied" }));
const executePath = vi.fn(async (..._args: unknown[]) => ({ outcome: "applied" }));
const said = { error: vi.fn(), success: vi.fn(), info: vi.fn() };
const diego = { ref: "diego", name: "Diego", active: true, on_shift: true, state: "free", state_label: "Livre", value: "" };
vi.stubGlobal("useOrderIntention", () => ({ execute, executeRide, executePath }));
vi.stubGlobal("useEditingQuotes", () => ref({}));
vi.stubGlobal("useSonner", said);
vi.stubGlobal("window", { open: vi.fn(() => null) });
vi.stubGlobal("useHouseCrew", () => ({
  crew: ref({ active: true, service: { ref: "casa", name: "Casa" }, default: null, couriers: [diego] }),
  values: ref({}), valuesQ: ref({}), refresh: vi.fn(), toggleShift: vi.fn(), toggling: ref(""),
}));
const { useCourierCall } = await import("../../app/composables/useCourierCall");

const A47 = "WEB-0A47";
const C03 = "WEB-0C03";
const recusa = Object.assign(new Error("409"), {
  statusCode: 409, data: { detail: "O pedido mudou. Confira o troco antes de chamar." },
});
const action = (of: string) => ({
  ref: "courier-dispatch", kind: "mutation", label: "Chamar", priority: "", enabled: true, reason: "", href: "",
  method: "POST", idempotency: "required", confirmation: {}, payload_schema: { base_revision: `r-${of}` },
});
const stop = (of: string): DeliveryStopProjection => ({
  ref: of, code: of.slice(-3), customer: "Ana", place: "Centro", address: "", latitude: -23.32, longitude: -51.17,
  stage: "Pronto", volumes: 1, done: false, change_out_suggested_q: 2000, needs_machine: false, change_label: "",
  group_refusal: "", error: "", dispatch_action: action(of) as never, dispatch_again_action: null,
  charge_outdated: null, fiscal_status: "", danfe_state: "", danfe_problem: "",
});
const deliveries = (refs: string[]): DeliveriesProjection => ({
  origin: { latitude: -23.33, longitude: -51.18 }, waiting: refs.map(stop), rides: [], max_stops: 4, machines: [],
  courier_on: true, house_on: true, maps_key: "", group_action: { ...action("group"), ref: "courier-ride" } as never,
  free_numbers: [3, 4, 5], next_number: 3, ride_plan: null,
}) as unknown as DeliveriesProjection;

function painel(after: string[] = [A47]) {
  const data = ref<DeliveriesProjection | null>(deliveries([A47]));
  const flow = useCourierCall({ data, refresh: async () => { data.value = deliveries(after); await nextTick(); } });
  flow.openOrder(A47);
  flow.setChange(A47, "35,00");
  return flow;
}

beforeEach(() => {
  env.reset();
  for (const spy of [execute, executeRide, executePath, said.error, said.success, said.info]) spy.mockClear();
});

describe("a chamada recusada fora da página Entregas", () => {
  it("o sheet fica aberto com o motivo e o que a pessoa conferiu, e o toque seguinte chama", async () => {
    execute.mockRejectedValueOnce(recusa);
    const flow = painel();
    await flow.confirmSheet();
    expect(flow.sheet.value.open).toBe(true);
    expect(flow.sheet.value.reason).toBe(
      "A corrida C não abriu (A47). O pedido mudou. Confira o troco antes de chamar.",
    );
    expect(flow.sheet.value.rides[0]!.stops[0]!.change).toBe("35,00");
    expect(flow.sheet.value.canCall).toBe(true);

    await flow.confirmSheet();
    expect(execute).toHaveBeenCalledTimes(2);
    expect(flow.sheet.value.open).toBe(false);
    expect(said.success).toHaveBeenCalledTimes(1);
  });

  it("o pedido saiu da espera enquanto a chamada era recusada: o motivo sai num aviso", async () => {
    execute.mockRejectedValueOnce(recusa);
    const flow = painel([]);
    await flow.confirmSheet();
    expect(flow.sheet.value.open).toBe(false);
    expect(said.error).toHaveBeenCalledWith(
      "A corrida C não abriu (A47). O pedido mudou. Confira o troco antes de chamar.",
    );
  });

  it("chamou: o sheet fecha e nenhum erro aparece", async () => {
    const flow = painel([]);
    await flow.confirmSheet();
    expect(flow.sheet.value.open).toBe(false);
    expect(said.error).not.toHaveBeenCalled();
  });
});

describe("Chamar separadas", () => {
  it("a corrida da casa se separa em corridas da casa, com a mesma observação", async () => {
    const data = ref<DeliveriesProjection | null>(deliveries([A47, C03]));
    const editing = ref([{ number: 3, refs: [A47, C03] }]);
    const flow = useCourierCall({ data, refresh: async () => undefined, editing });
    flow.chooseCarrier(3, "diego");
    flow.setNote(3, "Portão azul");
    executePath.mockRejectedValueOnce(recusa);
    await flow.call([3]);
    executePath.mockClear();

    flow.callSeparately(3);
    await vi.waitFor(() => expect(flow.sending.value).toBe(false));
    await nextTick();
    await vi.waitFor(() => expect(executePath.mock.calls.length + execute.mock.calls.length).toBe(2));

    expect(execute).not.toHaveBeenCalled();
    expect(executePath.mock.calls.map((call) => call[3])).toEqual([
      expect.objectContaining({ courier: "diego", note: "Portão azul" }),
      expect.objectContaining({ courier: "diego", note: "Portão azul" }),
    ]);
  });
});
