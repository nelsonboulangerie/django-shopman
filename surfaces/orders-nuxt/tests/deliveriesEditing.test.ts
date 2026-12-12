// A coluna Editando honesta (F4b): ordem do percurso, cotação em duas linhas, uma
// maquininha por corrida, troco conferido e o balanço de cada chamada.
import { readFileSync } from "node:fs";
import { nextTick, ref } from "vue";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { installNuxtGlobals } from "../../operator-kit/tests/support/composableEnv";
import type { DeliveriesProjection, DeliveryStopProjection } from "~/generated/ordersContract";
import {
  assignMachines,
  callSummary,
  changeValue,
  failureStops,
  machineShortfall,
  quoteLines,
  rideCalls,
  rideFailureTitle,
  ridesNeedingMachine,
  routeOrder,
  type EditingQuote,
  type EditingRide,
  type RoutePoint,
} from "~/presentation/deliveries";

// O defeito #4559 mora no estado da edição (`useCourierCall`), não numa função pura: o
// teste conduz a mesma chamada da página, com a projeção chegando no meio dela.
const env = installNuxtGlobals();
const execute = vi.fn(async () => true);
const executeRide = vi.fn(async () => ({ outcome: "applied" }));
const executePath = vi.fn(async () => ({ outcome: "applied" }));
vi.stubGlobal("useOrderIntention", () => ({ execute, executeRide, executePath }));
vi.stubGlobal("useEditingQuotes", () => ref({}));
vi.stubGlobal("useHouseCrew", () => ({
  crew: ref(null), values: ref({}), valuesQ: ref({}), refresh: vi.fn(), toggleShift: vi.fn(), toggling: ref(""),
}));
const { useCourierCall } = await import("../../app/composables/useCourierCall");

function deliveries(waiting: DeliveryStopProjection[]): DeliveriesProjection {
  const group = {
    ref: "courier-ride", kind: "mutation", label: "Chamar juntos", priority: "", enabled: true, reason: "", href: "",
    method: "POST", idempotency: "required", confirmation: {}, payload_schema: { base_revisions: {} },
  };
  const action = (ref: string) => ({
    ...group, ref: "courier-dispatch", payload_schema: { base_revision: `r-${ref}` },
  });
  return {
    origin: { latitude: -23.33, longitude: -51.18 },
    waiting: waiting.map((item) => ({ ...item, dispatch_action: action(item.ref) as never })),
    rides: [], max_stops: 4, machines: [], courier_on: true, house_on: false, maps_key: "",
    group_action: group as never, free_numbers: [4, 5, 6, 7], next_number: 4,
    ride_plan: null, service_day: "2026-12-12",
  };
}

function stop(ref: string, extra: Partial<DeliveryStopProjection> = {}): DeliveryStopProjection {
  return {
    ref, code: ref.slice(-3), customer: "Ana", place: "Centro", address: "", latitude: 0, longitude: 0,
    stage: "Pronto", volumes: 1, done: false, change_out_suggested_q: 0, needs_machine: false,
    change_label: "", group_refusal: "", error: "", dispatch_action: null, dispatch_again_action: null,
    charge_outdated: null, ...extra,
  };
}

const quote = (extra: Partial<EditingQuote> = {}): EditingQuote => ({
  value_q: 1000, display: "R$ 10,00 · 10 min · 5 km", stops: ["A", "B"], ...extra,
});

describe("ordem do percurso", () => {
  interface Case {
    name: string;
    origin: { latitude: number; longitude: number } | null;
    stops: RoutePoint[];
    expected: string[];
  }
  const fixture = JSON.parse(
    readFileSync(new URL("./fixtures/route-order.json", import.meta.url), "utf8"),
  ) as { cases: Case[] };

  it.each(fixture.cases.map((item) => [item.name, item] as const))("%s (a mesma fixture do pytest)", (_, item) => {
    expect(routeOrder(item.origin, item.stops).map((point) => point.ref)).toEqual(item.expected);
  });

  it("não mexe na lista que recebeu", () => {
    const stops = fixture.cases[0]!.stops;
    const before = stops.map((point) => point.ref);
    routeOrder(fixture.cases[0]!.origin, stops);
    expect(stops.map((point) => point.ref)).toEqual(before);
  });
});

describe("cotação em duas linhas, com o ✔ na mais barata", () => {
  it("juntas mais barato: a linha de juntas leva o ✔ e o destaque", () => {
    expect(quoteLines(quote({ separate_value_q: 1500, saving_q: 500 }), 2)).toEqual([
      { text: "Juntas: R$ 10,00 · 10 min · 5 km ✔", strong: true },
      { text: "Separadas sairiam R$ 15,00", strong: false },
    ]);
  });

  it("separadas mais barato: o ✔ e o destaque passam para separadas", () => {
    expect(quoteLines(quote({ separate_value_q: 700, saving_q: -300 }), 2)).toEqual([
      { text: "Juntas: R$ 10,00 · 10 min · 5 km", strong: false },
      { text: "Separadas sai mais barato: R$ 7,00 ✔", strong: true },
    ]);
  });

  it("sem a comparação (alguma sozinha não cotou), só a de juntas", () => {
    expect(quoteLines(quote(), 2)).toEqual([{ text: "Juntas: R$ 10,00 · 10 min · 5 km", strong: true }]);
  });

  it("uma parada: uma linha, sem 'Juntas'", () => {
    expect(quoteLines(quote(), 1)).toEqual([{ text: "R$ 10,00 · 10 min · 5 km", strong: true }]);
  });

  it("sem cotação: a frase do servidor; sem frase, nada", () => {
    expect(quoteLines(null, 2, "A TaOn não cotou esta corrida agora. Dá para chamar mesmo assim.")).toEqual([
      { text: "A TaOn não cotou esta corrida agora. Dá para chamar mesmo assim.", strong: false },
    ]);
    expect(quoteLines(null, 2)).toEqual([]);
  });

  it("o total na barra só quando todas as corridas cotaram", () => {
    expect(callSummary(5, 2, [quote({ value_q: 1840 }), quote({ value_q: 1290 })])).toBe(
      "5 pedidos em 2 corridas · R$ 31,30",
    );
    expect(callSummary(5, 2, [quote({ value_q: 1840 }), null])).toBe("5 pedidos em 2 corridas");
    expect(callSummary(1, 1, [])).toBe("1 pedido em 1 corrida");
  });
});

describe("uma maquininha por corrida (P1-12)", () => {
  const stops = [
    stop("NB-A01", { needs_machine: true }),
    stop("NB-A02", { needs_machine: true }),
    stop("NB-A03"),
  ];
  const editing = [
    { number: 2, refs: ["NB-A02"] },
    { number: 1, refs: ["NB-A01", "NB-A03"] },
    { number: 3, refs: ["NB-A03"] },
  ];

  it("só as corridas que levam cartão, na ordem das letras", () => {
    expect(ridesNeedingMachine(editing, stops)).toEqual([1, 2]);
  });

  it("cada corrida recebe uma diferente, e a escolha do operador fica", () => {
    expect(assignMachines([1, 2], ["m:1", "m:2"])).toEqual({ 1: "m:1", 2: "m:2" });
    expect(assignMachines([1, 2], ["m:1", "m:2"], { 2: "m:1" })).toEqual({ 1: "m:2", 2: "m:1" });
  });

  it("escolha repetida não passa: a segunda corrida recebe outra", () => {
    expect(assignMachines([1, 2], ["m:1", "m:2"], { 1: "m:1", 2: "m:1" })).toEqual({ 1: "m:1", 2: "m:2" });
  });

  it("faltando maquininha, a corrida fica sem, e a frase diz quantas faltam", () => {
    expect(assignMachines([1, 2], ["m:1"])).toEqual({ 1: "m:1", 2: "" });
    expect(machineShortfall(2, 1)).toBe("Faltam maquininhas: 2 corridas levam cartão e só 1 está livre.");
    expect(machineShortfall(3, 0)).toBe("Faltam maquininhas: 3 corridas levam cartão e nenhuma está livre.");
    expect(machineShortfall(3, 2)).toBe("Faltam maquininhas: 3 corridas levam cartão e só 2 estão livres.");
    expect(machineShortfall(2, 2)).toBe("");
  });

  it("a chamada leva a maquininha DA corrida, nunca a mesma para todas", () => {
    const calls = rideCalls(editing.slice(0, 2), stops, { 1: "m:1", 2: "m:2" });
    expect(calls.map((call) => [call.number, call.machine])).toEqual([[1, "m:1"], [2, "m:2"]]);
  });
});

describe("troco conferido", () => {
  const withChange = stop("NB-A01", { change_out_suggested_q: 2000 });

  it("vale o que o operador digitou; sem mexer, o sugerido", () => {
    expect(changeValue(withChange, {})).toBe("20,00");
    expect(changeValue(withChange, { "NB-A01": " 30,00 " })).toBe("30,00");
  });

  it("apagar o troco é mandar sem troco", () => {
    const calls = rideCalls([{ number: 1, refs: ["NB-A01"] }], [withChange], {}, { "NB-A01": "" });
    expect(calls[0]!.change_out).toEqual({});
  });

  it("troco digitado vai na chamada", () => {
    const calls = rideCalls([{ number: 1, refs: ["NB-A01"] }], [withChange], {}, { "NB-A01": "50,00" });
    expect(calls[0]!.change_out).toEqual({ "NB-A01": "50,00" });
  });
});

describe("balanço por corrida", () => {
  it("recusa do servidor (4xx) é desta corrida: as outras seguem", () => {
    expect(failureStops(400)).toBe(false);
    expect(failureStops(409)).toBe(false);
    expect(failureStops(429)).toBe(false);
  });

  it("sem rede ou servidor fora: para", () => {
    expect(failureStops(0)).toBe(true);
    expect(failureStops(500)).toBe(true);
    expect(failureStops(503)).toBe(true);
  });

  it("o cartão diz qual corrida e quais pedidos", () => {
    expect(rideFailureTitle(2, ["A47", "C03"])).toBe("A corrida B não abriu (A47, C03)");
  });
});

describe("chamar não deixa corrida fantasma em Editando (#4559)", () => {
  const A47 = "WEB-0A47";
  const C03 = "WEB-0C03";
  const D12 = "WEB-0D12";

  beforeEach(() => {
    env.reset();
    execute.mockReset().mockResolvedValue(true);
    executeRide.mockReset().mockResolvedValue({ outcome: "applied" });
    executePath.mockReset().mockResolvedValue({ outcome: "applied" });
  });

  it("as 3 corridas chamadas saem da edição mesmo quando a projeção chega antes da resposta", async () => {
    const source = ref<DeliveriesProjection | null>(deliveries([stop(A47), stop(C03), stop(D12)]));
    const editing = ref([
      { number: 4, refs: [A47] },
      { number: 5, refs: [C03] },
      { number: 6, refs: [D12] },
    ]);
    // O evento da chamada relê a projeção no meio do laço: os pedidos já saíram de
    // Aguardando antes de a resposta da chamada voltar. É a ordem do defeito real.
    execute.mockImplementation(async () => {
      source.value = deliveries([]);
      await nextTick();
      return true;
    });
    const flow = useCourierCall({ data: source, refresh: vi.fn(async () => undefined), editing });

    await flow.call();

    expect(editing.value).toEqual([]);
  });

  it("a corrida que não abriu fica na edição, com o pedido e o motivo", async () => {
    const source = ref<DeliveriesProjection | null>(deliveries([stop(A47), stop(C03)]));
    const editing = ref([
      { number: 4, refs: [A47] },
      { number: 5, refs: [C03] },
    ]);
    execute.mockImplementation(async (ref: string) => {
      if (ref === A47) {
        source.value = deliveries([stop(C03)]);
        await nextTick();
        return true;
      }
      throw { status: 409, data: { detail: "A corrida mudou. Atualize a tela." } };
    });
    const flow = useCourierCall({ data: source, refresh: vi.fn(async () => undefined), editing });

    await flow.call();

    expect(editing.value.map((ride) => [ride.number, ride.refs])).toEqual([[5, [C03]]]);
    expect(flow.failures.value[5]?.title).toBe("A corrida E não abriu (C03)");
  });
});

describe("a montagem sobrevive a sair da tela (#4557)", () => {
  const A47 = "WEB-0A47";
  const C03 = "WEB-0C03";
  const D12 = "WEB-0D12";
  const KEY = "orders:delivery-draft:2026-12-12";

  // O rascunho mora no navegador do dispositivo (por loja e dia): o teste usa a mesma
  // interface do `localStorage` para sair da tela e voltar sem recarregar o módulo.
  function memoryStorage(): Storage {
    const data = new Map<string, string>();
    return {
      get length() { return data.size; },
      clear: () => data.clear(),
      getItem: (key) => data.get(key) ?? null,
      key: (index) => [...data.keys()][index] ?? null,
      removeItem: (key) => { data.delete(key); },
      setItem: (key, value) => { data.set(key, String(value)); },
    };
  }

  beforeEach(() => {
    env.reset();
    execute.mockReset().mockResolvedValue(true);
    executeRide.mockReset().mockResolvedValue({ outcome: "applied" });
    executePath.mockReset().mockResolvedValue({ outcome: "applied" });
  });

  it("montar, sair e voltar mantém as corridas e a letra ativa", async () => {
    const storage = memoryStorage();
    const first = ref<DeliveriesProjection | null>(deliveries([stop(A47), stop(C03), stop(D12)]));
    const editing = ref<EditingRide[]>([]);
    const active = ref(0);
    useCourierCall({ data: first, refresh: vi.fn(async () => undefined), editing, active, draftKey: ref(KEY), draftStorage: storage });
    editing.value = [{ number: 4, refs: [A47, C03] }, { number: 5, refs: [D12] }];
    active.value = 5;
    await nextTick();

    // A segunda visita é uma tela nova: refs novos, a mesma chave do dispositivo.
    const second = ref<DeliveriesProjection | null>(deliveries([stop(A47), stop(C03), stop(D12)]));
    const restored = ref<EditingRide[]>([]);
    const restoredActive = ref(0);
    useCourierCall({ data: second, refresh: vi.fn(async () => undefined), editing: restored, active: restoredActive, draftKey: ref(KEY), draftStorage: storage });

    expect(restored.value).toEqual([{ number: 4, refs: [A47, C03] }, { number: 5, refs: [D12] }]);
    expect(restoredActive.value).toBe(5);
  });

  it("pedido que deixou de esperar sai do rascunho sozinho", async () => {
    const storage = memoryStorage();
    storage.setItem(KEY, JSON.stringify({ version: 1, active: 4, rides: [{ number: 4, refs: [A47, C03] }] }));
    const source = ref<DeliveriesProjection | null>(deliveries([stop(A47)]));
    const editing = ref<EditingRide[]>([]);
    const active = ref(0);

    useCourierCall({ data: source, refresh: vi.fn(async () => undefined), editing, active, draftKey: ref(KEY), draftStorage: storage });

    expect(editing.value).toEqual([{ number: 4, refs: [A47] }]);
    expect(JSON.parse(storage.getItem(KEY)!).rides).toEqual([{ number: 4, refs: [A47] }]);
  });

  it("chamar a corrida limpa o rascunho deste dispositivo", async () => {
    const storage = memoryStorage();
    const source = ref<DeliveriesProjection | null>(deliveries([stop(A47)]));
    const editing = ref<EditingRide[]>([]);
    const active = ref(0);
    const flow = useCourierCall({ data: source, refresh: vi.fn(async () => undefined), editing, active, draftKey: ref(KEY), draftStorage: storage });
    editing.value = [{ number: 4, refs: [A47] }];
    active.value = 4;
    await nextTick();
    expect(storage.getItem(KEY)).not.toBeNull();

    // O evento da chamada relê a projeção antes da resposta: o pedido já não espera.
    execute.mockImplementation(async () => {
      source.value = deliveries([]);
      await nextTick();
      return true;
    });
    await flow.call();
    await nextTick();

    expect(editing.value).toEqual([]);
    expect(storage.getItem(KEY)).toBeNull();
  });
});
