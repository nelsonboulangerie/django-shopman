import { ref } from "vue";
import { fixtureActions } from "../support/orderActions";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { installNuxtGlobals } from "../../../operator-kit/tests/support/composableEnv";
import { useStationLock } from "../../../operator-kit/app/composables/useStationLock";
import {
  GESTOR_ALERT,
  gestorAttentionDecision,
  gestorServiceDayBoundaryDelay,
  useOrdersBoard,
} from "../../app/composables/useOrdersBoard";
import {
  announcedStorageKey,
  readAnnounced,
  type AnnouncedStorage,
} from "../../../operator-kit/app/utils/announcedFacts";
import type { TwoZoneQueueProjection } from "../../app/types/orders";

/** O `localStorage` do tablet, sobre um Map que o teste pode olhar. */
function mapStorage(map: Map<string, string>): AnnouncedStorage {
  return {
    getItem: (key) => map.get(key) ?? null,
    setItem: (key, value) => { map.set(key, value); },
    removeItem: (key) => { map.delete(key); },
    key: (index) => [...map.keys()][index] ?? null,
    get length() { return map.size; },
  };
}
const fakeStorage = (entries: Record<string, string>) => mapStorage(new Map(Object.entries(entries)));

const env = installNuxtGlobals();
vi.stubGlobal("useNuxtData", () => ({ data: ref({ operator: { id: 1 } }) }));

function emptyZone(): TwoZoneQueueProjection {
  return {
    intake: [],
    preparing_count: 0,
    prep: [],
    expedition_pickup: [],
    expedition_delivery: [],
    expedition_delivery_transit: [],
    expedition_delivery_count: 0,
    expedition_count: 0,
    total_count: 0,
    service_day: "2026-09-16",
    service_day_ends_at: "2026-09-17T00:00:00-03:00",
  };
}

describe("useOrdersBoard — derivação da fila", () => {
  beforeEach(() => env.reset());

  it("deriva queue/zones/totalCount da projection", () => {
    const queue = { ...emptyZone(), intake: [{ ref: "WEB-1" }] as never[], total_count: 3 };
    env.fetchData.value = { queue };
    const board = useOrdersBoard();
    expect(board.queue.value).toEqual(queue);
    expect(board.totalCount.value).toBe(3);
    expect(board.zones.value[0]!.key).toBe("intake");
    expect(board.zones.value[0]!.count).toBe(1);
  });

  it("degrada para null/[]/0 quando o payload vem vazio", () => {
    env.fetchData.value = null;
    const board = useOrdersBoard();
    expect(board.queue.value).toBeNull();
    expect(board.zones.value).toEqual([]);
    expect(board.totalCount.value).toBe(0);
  });

  it("expõe `realtime` começando em 'polling' (SSE liga no onMounted, browser)", () => {
    // Sem componente montado (harness node), o SSE não conecta → sinal honesto de poll.
    expect(useOrdersBoard().realtime.value).toBe("polling");
  });

  it("expõe o som de pedido tratável (kit): nasce ligado e o toggle alterna", () => {
    env.fetchData.value = { queue: emptyZone() };
    const board = useOrdersBoard();
    expect(board.soundOn.value).toBe(true);
    board.toggleSound();
    expect(board.soundOn.value).toBe(false);
    board.toggleSound();
    expect(board.soundOn.value).toBe(true);
  });

  it("pede permissão local somente no gesto que religa o som", async () => {
    env.fetchData.value = { queue: emptyZone() };
    const requestPermission = vi.fn().mockResolvedValue("granted");
    const notificationApi = { permission: "default", requestPermission };
    const priorWindow = globalThis.window;
    const priorNotification = globalThis.Notification;
    vi.stubGlobal("window", { Notification: notificationApi });
    vi.stubGlobal("Notification", notificationApi);
    try {
      const board = useOrdersBoard();
      expect(requestPermission).not.toHaveBeenCalled();
      board.toggleSound();
      expect(requestPermission).not.toHaveBeenCalled();
      board.toggleSound();
      expect(requestPermission).toHaveBeenCalledOnce();
      await Promise.resolve();
    } finally {
      vi.stubGlobal("window", priorWindow);
      vi.stubGlobal("Notification", priorNotification);
    }
  });
});

describe("useOrdersBoard — atenção diária", () => {
  const dueQueue = (ref_: string): TwoZoneQueueProjection => ({
    ...emptyZone(),
    intake: [{ ref: ref_, can_confirm: true, attention: "confirm" } as never],
    total_count: 1,
  });

  it("avisa na primeira abertura quando o pedido já está tratável", () => {
    expect(gestorAttentionDecision(dueQueue("PRE-1"), new Set(), "", "2026-09-16").firstUnseen).toBe("PRE-1");
  });

  it("não repete depois que alguém viu o mesmo pedido", () => {
    const decision = gestorAttentionDecision(dueQueue("PRE-1"), new Set(["PRE-1"]), "2026-09-16:PRE-1", "2026-09-16");
    expect(decision.firstUnseen).toBe("");
    expect(decision.shouldStop).toBe(true);
  });

  it("uma troca com a mesma contagem ainda avisa pelo novo ref", () => {
    const decision = gestorAttentionDecision(
      dueQueue("PRE-2"),
      new Set(["PRE-1"]),
      "2026-09-16:PRE-1",
      "2026-09-16",
    );
    expect(decision.firstUnseen).toBe("PRE-2");
  });

  it("encomenda ainda futura fica silenciosa", () => {
    const queue = {
      ...emptyZone(),
      preorders: [{ ref: "PRE-AMANHA", can_confirm: true, can_advance: true } as never],
      total_count: 1,
    };
    expect(gestorAttentionDecision(queue, new Set(), "", "2026-09-15").firstUnseen).toBe("");
  });

  it("usa o dia canônico do servidor na chave mesmo com tablet em outro fuso", () => {
    expect(announcedStorageKey("gestor", "2026-09-16")).toBe("gestor_seen_2026-09-16");
    // 23h59m59 em São Paulo ainda são 02h59m59 UTC do dia seguinte no tablet.
    expect(
      gestorServiceDayBoundaryDelay(
        "2026-09-17T00:00:00-03:00",
        "2026-09-17T02:59:59Z",
      ),
    ).toBe(1_250);
  });

  it("na virada do dia o pedido já visto ontem não toca de novo (WP-G02, P1-04)", () => {
    const queue = dueQueue("PRE-1");
    const yesterday = gestorAttentionDecision(queue, new Set(["PRE-1"]), "", "2026-09-15");
    // A memória do dia novo carrega a da véspera (`readAnnounced`).
    const seen = readAnnounced(
      "gestor",
      "2026-09-16",
      fakeStorage({ [announcedStorageKey("gestor", "2026-09-15")]: '["PRE-1"]' }),
    );
    const today = gestorAttentionDecision(queue, seen, yesterday.signature, "2026-09-16");

    expect(today.firstUnseen).toBe("");
    expect(today.shouldStop).toBe(true);
    expect(today.signature).toBe("2026-09-16:PRE-1");
  });

  it.each([
    ["", "hidden", 1],
    ["vapid-public", "hidden", 1],
    ["", "visible", 0],
    ["vapid-public", "visible", 0],
  ] as const)(
    "VAPID=%s e aba=%s preservam o alerta local esperado",
    async (vapidPublicKey, visibilityState, notificationCount) => {
      env.reset();
      vi.useFakeTimers();
      env.fetchData.value = { queue: dueQueue("PRE-LOCAL") };
      (env.runtimeConfig.public as Record<string, unknown>).vapidPublicKey = vapidPublicKey;
      let mounted!: () => void;
      let unmount!: () => void;
      const listeners = { addEventListener: vi.fn(), removeEventListener: vi.fn() };
      const showNotification = vi.fn().mockResolvedValue(undefined);
      const registration = { showNotification } as unknown as ServiceWorkerRegistration;
      const serviceWorker = {
        getRegistration: vi.fn().mockResolvedValue(registration),
        ready: Promise.resolve(registration),
      };
      const notificationApi = { permission: "granted", requestPermission: vi.fn() };
      const source = vi.fn(function () { return { addEventListener: vi.fn(), close: vi.fn() }; });
      const prior = {
        onMounted: globalThis.onMounted,
        onBeforeUnmount: globalThis.onBeforeUnmount,
        document: globalThis.document,
        window: globalThis.window,
        navigator: globalThis.navigator,
        Notification: globalThis.Notification,
        EventSource: globalThis.EventSource,
        ssePath: globalThis.ssePath,
      };
      vi.stubGlobal("onMounted", (callback: () => void) => { mounted = callback; });
      vi.stubGlobal("onBeforeUnmount", (callback: () => void) => { unmount = callback; });
      vi.stubGlobal("document", { ...listeners, title: "Pedidos", visibilityState });
      vi.stubGlobal("window", {
        ...listeners,
        Notification: notificationApi,
        location: { pathname: "/", search: "?view=board", hash: "" },
      });
      vi.stubGlobal("navigator", { serviceWorker });
      vi.stubGlobal("Notification", notificationApi);
      vi.stubGlobal("EventSource", source);
      vi.stubGlobal("ssePath", (await import("../../../operator-kit/app/utils/ssePath")).ssePath);
      try {
        const board = useOrdersBoard();
        mounted();
        await vi.waitFor(() => expect(showNotification).toHaveBeenCalledTimes(notificationCount));
        expect(board.alerting.value).toBe(true);
        expect(notificationApi.requestPermission).not.toHaveBeenCalled();
      } finally {
        unmount?.();
        vi.stubGlobal("onMounted", prior.onMounted);
        vi.stubGlobal("onBeforeUnmount", prior.onBeforeUnmount);
        vi.stubGlobal("document", prior.document);
        vi.stubGlobal("window", prior.window);
        vi.stubGlobal("navigator", prior.navigator);
        vi.stubGlobal("Notification", prior.Notification);
        vi.stubGlobal("EventSource", prior.EventSource);
        vi.stubGlobal("ssePath", prior.ssePath);
        vi.useRealTimers();
      }
    },
  );
});

it("refaz a leitura na meia-noite operacional do servidor, não na do tablet", async () => {
  env.reset();
  vi.useFakeTimers();
  // Mesmo que o relógio civil do tablet esteja absurdo, a conta usa apenas os
  // dois timestamps canônicos devolvidos pelo servidor.
  vi.setSystemTime(new Date("2038-01-01T00:00:00Z"));
  env.fetchData.value = {
    generated_at: "2026-09-17T02:59:59Z",
    contract_version: 1,
    queue: emptyZone(),
  };
  let mounted!: () => void;
  let unmount!: () => void;
  const listeners = { addEventListener: vi.fn(), removeEventListener: vi.fn() };
  const source = vi.fn(function () { return { addEventListener: vi.fn(), close: vi.fn() }; });
  const prior = {
    onMounted: globalThis.onMounted,
    onBeforeUnmount: globalThis.onBeforeUnmount,
    document: globalThis.document,
    window: globalThis.window,
    EventSource: globalThis.EventSource,
    ssePath: globalThis.ssePath,
  };
  vi.stubGlobal("onMounted", (callback: () => void) => { mounted = callback; });
  vi.stubGlobal("onBeforeUnmount", (callback: () => void) => { unmount = callback; });
  vi.stubGlobal("document", { ...listeners, title: "Pedidos", visibilityState: "visible" });
  vi.stubGlobal("window", listeners);
  vi.stubGlobal("EventSource", source);
  vi.stubGlobal("ssePath", (await import("../../../operator-kit/app/utils/ssePath")).ssePath);
  try {
    useOrdersBoard();
    mounted();
    await vi.advanceTimersByTimeAsync(1_250);
    expect(env.refresh).toHaveBeenCalledTimes(1);
  } finally {
    unmount?.();
    vi.stubGlobal("onMounted", prior.onMounted);
    vi.stubGlobal("onBeforeUnmount", prior.onBeforeUnmount);
    vi.stubGlobal("document", prior.document);
    vi.stubGlobal("window", prior.window);
    vi.stubGlobal("EventSource", prior.EventSource);
    vi.stubGlobal("ssePath", prior.ssePath);
    vi.useRealTimers();
  }
});

describe("useOrdersBoard — ações (act)", () => {
  beforeEach(() => {
    env.reset();
    env.fetchData.value = { queue: emptyZone() };
  });

  it("confirm posta em /orders/{ref}/confirm/ e reconcilia via refresh", async () => {
    env.fetchData.value = { queue: { ...emptyZone(), intake: [{ ref: "WEB-1", actions: fixtureActions({ can_confirm: true }) }] } };
    env.fetchMock.mockResolvedValueOnce({ outcome: "applied" });
    const board = useOrdersBoard();
    const ok = await board.confirm("WEB-1");
    expect(ok).toBe(true);
    const [path, opts] = env.fetchMock.mock.calls[0]!;
    expect(String(path)).toBe("/api/v1/backstage/orders/WEB-1/confirm/");
    expect(opts.method).toBe("POST");
    expect(env.refresh).toHaveBeenCalledTimes(1);
    expect(board.isBusy("WEB-1")).toBe(false);
  });

  it("devolução após conclusão usa a ação da pendência de equipamento", async () => {
    env.fetchData.value = { queue: { ...emptyZone(), equipment_out: [{ order_ref: "COMPLETED", actions: [{ ...fixtureActions({ can_advance: true })[0], ref: "equipment-back" }] }] } };
    env.fetchMock.mockResolvedValueOnce({ outcome: "applied" });
    const board = useOrdersBoard();
    expect(await board.equipmentBack("COMPLETED")).toBe(true);
    expect(String(env.fetchMock.mock.calls[0]![0])).toBe("/api/v1/backstage/orders/COMPLETED/equipment-back/");
    expect(env.fetchMock.mock.calls[0]![1].headers["Idempotency-Key"]).toBeTruthy();
  });

  it("reject envia a chave da lista única e a nota interna, em qualquer canal (dono, 07/11)", async () => {
    env.fetchData.value = { queue: { ...emptyZone(), intake: [{ ref: "IFOOD-9", actions: fixtureActions({ can_confirm: true }) }] } };
    env.fetchMock.mockResolvedValueOnce({ outcome: "applied" });
    const board = useOrdersBoard();
    await board.reject("IFOOD-9", { reasonKey: "high_demand", internalNote: "" });
    const [path, opts] = env.fetchMock.mock.calls[0]!;
    expect(String(path)).toBe("/api/v1/backstage/orders/IFOOD-9/reject/");
    expect(opts.body).toMatchObject({ reason_key: "high_demand", internal_note: "" });
  });

  it("falha na ação acende erro inline por-ref (um lugar só, sem toast), devolve false e reconcilia via refresh", async () => {
    env.fetchMock.mockRejectedValueOnce({ status: 400, data: { detail: "Pagamento não confirmado" } });
    env.fetchData.value = { queue: { ...emptyZone(), intake: [{ ref: "WEB-2", actions: fixtureActions({ can_confirm: true }) }] } };
    const board = useOrdersBoard();
    const ok = await board.confirm("WEB-2");
    expect(ok).toBe(false);
    expect(board.actionError("WEB-2")).toBe("Pagamento não confirmado");
    expect(env.sonner.error).not.toHaveBeenCalled();
    // Mesmo em erro o board refaz o fetch canônico: o estado no servidor pode
    // ter mudado por baixo (auto-confirmação, outra estação).
    expect(env.refresh).toHaveBeenCalledTimes(1);
  });

  it("409 (conflito de estado) mostra mensagem honesta e refaz o fetch canônico", async () => {
    env.fetchMock.mockRejectedValueOnce({
      status: 409,
      data: { detail: "Pedido não está mais aguardando confirmação (status atual: confirmado)." },
    });
    env.fetchData.value = { queue: { ...emptyZone(), intake: [{ ref: "WEB-5", actions: fixtureActions({ can_confirm: true }) }] } };
    const board = useOrdersBoard();
    const ok = await board.reject("WEB-5", "Sem estoque");
    expect(ok).toBe(false);
    const message = board.actionError("WEB-5");
    expect(message).toContain("Pedido não está mais aguardando confirmação");
    expect(message).toContain("Atualizamos o painel: confira o pedido antes de tentar de novo.");
    expect(env.sonner.error).not.toHaveBeenCalled();
    expect(env.refresh).toHaveBeenCalledTimes(1);
  });

  it("falha sem motivo do servidor diz em que pé o pedido ficou e QUAL gesto não chegou (F8, frase do dono 09/10)", async () => {
    env.fetchMock.mockRejectedValueOnce({ status: 500 });
    env.fetchData.value = { queue: { ...emptyZone(), intake: [{ ref: "WEB-261118-K42", status_label: "Novo", actions: fixtureActions({ can_confirm: true }) }] } };
    const board = useOrdersBoard();
    expect(await board.confirm("WEB-261118-K42")).toBe(false);
    // O pedido vai pelo código que o cartão mostra, não pela referência inteira.
    expect(board.actionError("WEB-261118-K42")).toBe("K42 continua novo: o Aceitar não chegou. Tente de novo.");
    expect(board.actionError("WEB-261118-K42")).not.toContain("Falha na ação");
  });

  it("sem a situação na projeção, a falha diz só o gesto que não chegou", async () => {
    env.fetchMock.mockRejectedValueOnce({ status: 500 });
    env.fetchData.value = { queue: { ...emptyZone(), intake: [{ ref: "WEB-7", actions: fixtureActions({ can_confirm: true }) }] } };
    const board = useOrdersBoard();
    expect(await board.confirm("WEB-7")).toBe(false);
    expect(board.actionError("WEB-7")).toBe("O Aceitar não chegou. Tente de novo.");
  });

  it("saiu para entrega: a falha cita o estado com o nome do selo, sem apelido (dono, 09/10)", async () => {
    env.fetchMock.mockRejectedValueOnce({ status: 500 });
    env.fetchData.value = { queue: { ...emptyZone(), prep: [{ ref: "H58", status_label: "Saiu para entrega", actions: fixtureActions({ can_advance: true }) }] } };
    const board = useOrdersBoard();
    expect(await board.advance("H58")).toBe(false);
    expect(board.actionError("H58")).toMatch(/^H58 continua em “Saiu para entrega”: o .+ não chegou\. Tente de novo\.$/);
  });

  it("sem o nome do botão na projeção, a falha usa a frase aprovada", async () => {
    env.fetchMock.mockRejectedValueOnce({ status: 500 });
    env.fetchData.value = { queue: { ...emptyZone(), intake: [{ ref: "WEB-8", status_label: "Novo" }] } };
    const board = useOrdersBoard();
    expect(await board.confirm("WEB-8")).toBe(false);
    expect(board.actionError("WEB-8")).toBe("O pedido não foi atualizado. Tente de novo.");
  });

  // WP-G06: a recusa mora num diálogo, e o `field` do dialeto `{detail, field,
  // errors}` precisa chegar a ele para marcar o campo.
  it("a recusa do servidor guarda o campo que ela apontou, e a nova tentativa o limpa", async () => {
    env.fetchMock.mockRejectedValueOnce({
      status: 400,
      data: { detail: "Escolha um dos motivos da lista.", field: "reason_key", errors: { reason_key: ["Escolha um dos motivos da lista."] } },
    });
    env.fetchData.value = { queue: { ...emptyZone(), intake: [{ ref: "WEB-4", actions: fixtureActions({ can_confirm: true }) }] } };
    const board = useOrdersBoard();
    expect(await board.reject("WEB-4", { reasonKey: "gone", internalNote: "" })).toBe(false);
    expect(board.actionError("WEB-4")).toBe("Escolha um dos motivos da lista.");
    expect(board.actionErrorField("WEB-4")).toBe("reason_key");
    env.fetchMock.mockRejectedValueOnce({ status: 500 });
    expect(await board.reject("WEB-4", { reasonKey: "other", internalNote: "" })).toBe(false);
    expect(board.actionErrorField("WEB-4")).toBe("");
  });

  it("uma nova tentativa limpa o erro anterior do ref", async () => {
    env.fetchMock.mockRejectedValueOnce({ status: 400, data: { detail: "boom" } });
    env.fetchData.value = { queue: { ...emptyZone(), prep: [{ ref: "WEB-3", actions: fixtureActions({ can_advance: true }) }] } };
    const board = useOrdersBoard();
    await board.advance("WEB-3");
    expect(board.actionError("WEB-3")).toBe("boom");
    env.fetchMock.mockResolvedValueOnce({ outcome: "applied" });
    await board.advance("WEB-3");
    expect(board.actionError("WEB-3")).toBe("");
  });

  it("guarda de reentrância: 2º clique enquanto em voo não dispara 2º POST", async () => {
    let release!: () => void;
    env.fetchMock.mockReturnValueOnce(new Promise((res) => { release = () => res({ outcome: "applied" }); }));
    env.fetchData.value = { queue: { ...emptyZone(), prep: [{ ref: "WEB-4", actions: fixtureActions({ can_advance: true }) }] } };
    const board = useOrdersBoard();
    const first = board.advance("WEB-4");
    expect(board.isBusy("WEB-4")).toBe(true);
    const second = await board.advance("WEB-4");
    expect(second).toBe(false);
    expect(env.fetchMock).toHaveBeenCalledTimes(1);
    release();
    await first;
    expect(board.isBusy("WEB-4")).toBe(false);
  });
});

describe("useOrdersBoard — bulk + reasons", () => {
  beforeEach(() => {
    env.reset();
    env.fetchData.value = { queue: emptyZone() };
  });

  it("actMany dispara todos, reconcilia UMA vez e conta falhas", async () => {
    env.fetchMock
      .mockResolvedValueOnce({ outcome: "applied" })
      .mockRejectedValueOnce({ status: 400, data: { detail: "x" } })
      .mockResolvedValueOnce({ outcome: "applied" });
    env.fetchData.value = { queue: { ...emptyZone(), intake: ["WEB-1", "WEB-2", "WEB-3"].map(ref => ({ ref, actions: fixtureActions({ can_confirm: true }) })) } };
    const board = useOrdersBoard();
    const failures = await board.confirmMany(["WEB-1", "WEB-2", "WEB-3"]);
    expect(failures).toBe(1);
    expect(env.fetchMock).toHaveBeenCalledTimes(3);
    expect(env.refresh).toHaveBeenCalledTimes(1);
    expect(board.actionError("WEB-2")).toBe("x");
    expect(env.sonner.error).toHaveBeenCalledWith("1 pedido ficou como estava. O cartão diz por quê.");
  });

  it("actMany com várias falhas diz quantos ficaram como estavam (frase do dono, 09/10)", async () => {
    env.fetchMock
      .mockRejectedValueOnce({ status: 400, data: { detail: "x" } })
      .mockRejectedValueOnce({ status: 400, data: { detail: "y" } });
    env.fetchData.value = { queue: { ...emptyZone(), intake: ["WEB-1", "WEB-2"].map(ref => ({ ref, actions: fixtureActions({ can_confirm: true }) })) } };
    const board = useOrdersBoard();
    expect(await board.confirmMany(["WEB-1", "WEB-2"])).toBe(2);
    expect(env.sonner.error).toHaveBeenCalledWith("2 pedidos ficaram como estavam. Cada cartão diz por quê.");
  });
});

describe("useOrdersBoard — estação travada não é falha de leitura", () => {
  beforeEach(() => env.reset());

  // Antes do destravamento por PIN toda leitura do backstage volta 403
  // `station_locked`. O board só guardava isso em `error` e a tela desenhava
  // "Falha ao carregar a fila. Reconectando…", mandando o operador chamar
  // suporte de rede na abertura de todo turno. O PDV já erguia a bandeira do
  // cadeado na leitura; o Gestor não erguia em lugar nenhum.
  //
  // O harness devolvia `error: ref(null)` fixo, então NENHUM teste de composable
  // deste repositório exercitava o que a leitura faz com um erro. Por isso a
  // suíte inteira ficou verde sobre este defeito.
  const travada = { status: 403, data: { detail: "Estação travada.", error: { code: "station_locked" } } };

  it("ergue a bandeira do cadeado quando a leitura da fila volta 403 station_locked", () => {
    env.fetchError.value = travada;
    useOrdersBoard();
    expect(useStationLock().denied.value).toBe(true);
  });

  it("não confunde uma falha comum com cadeado", () => {
    env.fetchError.value = { status: 500, data: { detail: "boom" } };
    useOrdersBoard();
    expect(useStationLock().denied.value).toBe(false);
  });
});

describe("GESTOR_ALERT — o som escolhido pelo dono", () => {
  // O Bing-bong foi escolhido ouvindo os candidatos por cima de um ruído de
  // salão. Estes testes guardam as PROPRIEDADES que fazem dele o que é — não
  // os números por gosto, mas o que quebraria o som em silêncio se alguém
  // mexesse sem ouvir.

  it("toca um terço mais baixo que o 0,6 original — pedido do dono", () => {
    expect(GESTOR_ALERT.volume).toBeCloseTo(0.6 * (2 / 3), 5);
  });

  it("as notas se SOBREPÕEM — é acorde, não melodia", () => {
    const [primeira, segunda] = GESTOR_ALERT.notes;
    // A segunda entra ANTES da primeira acabar: é isso que faz as duas soarem
    // juntas. Sem a sobreposição, o aviso vira duas notas seguidas e perde a
    // identidade de "atenção, vem informação".
    expect(segunda.t).toBeGreaterThan(primeira.t);
    expect(segunda.t).toBeLessThan(primeira.t + primeira.d);
  });

  it("desce — o «bing» é mais agudo que o «bong»", () => {
    const [primeira, segunda] = GESTOR_ALERT.notes;
    expect(segunda.f).toBeLessThan(primeira.f);
  });

  it("o ataque é de feltro, não de martelo", () => {
    // 4 ms é estalo de xilofone; o dono ouviu e pediu "mais macio".
    expect(GESTOR_ALERT.attack).toBeGreaterThanOrEqual(0.015);
  });

  it("a banda é de alto-falante de saguão, e nessa ordem", () => {
    const [corteGrave, corteAgudo] = GESTOR_ALERT.filters;
    expect(corteGrave.type).toBe("highpass");
    expect(corteAgudo.type).toBe("lowpass");
    expect(corteGrave.freq).toBeLessThan(corteAgudo.freq);
  });

  it("tem parcial inarmônica — é gongo, não instrumento afinado", () => {
    // Razão quebrada (2,76) é o que faz soar como sino em vez de nota pura.
    const inarmonicas = GESTOR_ALERT.partials.filter((p) => !Number.isInteger(p.r));
    expect(inarmonicas.length).toBeGreaterThan(0);
  });
});

it("mantém a última fila após falha sem autorizar escrita desatualizada", async () => {
  const { ref } = await import("vue");
  const data = ref<any>({ queue: { intake: [], prep: [], expedition_pickup: [], expedition_delivery: [], expedition_delivery_transit: [], preorders: [], equipment_out: [] } });
  const error = ref<any>(null);
  const prior = globalThis.useFetch;
  vi.stubGlobal("useFetch", () => ({ data, error, pending: ref(false), refresh: env.refresh }));
  try {
    env.fetchMock.mockClear();
    const board = useOrdersBoard();
    error.value = { statusCode: 503 };
    data.value = null;
    expect(board.queue.value).not.toBeNull();
    expect(await board.confirm("READ-1")).toBe(false);
    expect(env.fetchMock).not.toHaveBeenCalled();
    expect(board.actionError("READ-1")).toContain("desatualizada");
  } finally { vi.stubGlobal("useFetch", prior); }
});

it("SSE aguarda recuperação do primeiro GET mesmo após transições com erro", async () => {
  const { nextTick } = await import("vue");
  env.reset();
  vi.useFakeTimers();
  const pending = ref(true);
  const failure = ref<unknown>(null);
  const data = ref({ queue: emptyZone() });
  let mounted!: () => void;
  let unmount!: () => void;
  vi.stubGlobal("onMounted", (callback: () => void) => { mounted = callback; });
  vi.stubGlobal("onBeforeUnmount", (callback: () => void) => { unmount = callback; });
  vi.stubGlobal("useFetch", () => ({ data, pending, error: failure, refresh: env.refresh }));
  const listeners = { addEventListener: vi.fn(), removeEventListener: vi.fn() };
  vi.stubGlobal("document", { ...listeners, title: "Pedidos", visibilityState: "visible" });
  vi.stubGlobal("window", listeners);
  const close = vi.fn();
  const source = vi.fn(function () { return { addEventListener: vi.fn(), close }; });
  vi.stubGlobal("EventSource", source);
  vi.stubGlobal("ssePath", (await import("../../../operator-kit/app/utils/ssePath")).ssePath);
  try {
    useOrdersBoard();
    mounted();
    failure.value = { status: 503 };
    pending.value = false;
    await nextTick();
    expect(source).not.toHaveBeenCalled();
    pending.value = true;
    await nextTick();
    pending.value = false;
    failure.value = null;
    await nextTick();
    expect(source).toHaveBeenCalledTimes(1);
    pending.value = true;
    await nextTick();
    pending.value = false;
    await nextTick();
    expect(source).toHaveBeenCalledTimes(1);
  } finally {
    unmount?.();
    vi.useRealTimers();
  }
});

it("SSE só toca depois do refresh tornar o pedido tratável", async () => {
  env.reset();
  vi.useFakeTimers();
  const data = ref({
    queue: {
      ...emptyZone(),
      intake: [{ ref: "PIX-1", can_confirm: false, can_advance: false } as never],
    },
  });
  let releasePayment = false;
  const refresh = vi.fn(async () => {
    data.value = {
      queue: {
        ...emptyZone(),
        intake: [{ ref: "PIX-1", can_confirm: false, can_advance: releasePayment, attention: releasePayment ? "dispatch" : "" } as never],
      },
    };
  });
  let mounted!: () => void;
  let unmount!: () => void;
  const pushHandlers = new Map<string, () => void>();
  const listeners = { addEventListener: vi.fn(), removeEventListener: vi.fn() };
  const close = vi.fn();
  const source = vi.fn(function () {
    return {
      addEventListener: vi.fn((name: string, handler: (event: Event) => void) => pushHandlers.set(name, () => handler(new Event(name)))),
      close,
    };
  });
  const startAlert = vi.fn();
  const stopAlert = vi.fn();
  const prior = {
    useFetch: globalThis.useFetch,
    useAlertSound: globalThis.useAlertSound,
    onMounted: globalThis.onMounted,
    onBeforeUnmount: globalThis.onBeforeUnmount,
  };
  vi.stubGlobal("useFetch", () => ({ data, pending: ref(false), error: ref(null), refresh }));
  vi.stubGlobal("useAlertSound", () => ({
    soundOn: ref(true),
    soundBlocked: ref(false),
    alerting: ref(false),
    playbackCount: ref(0),
    toggleSound: vi.fn(),
    activateSound: vi.fn(async () => true),
    startAlert,
    stopAlert,
  }));
  vi.stubGlobal("onMounted", (callback: () => void) => { mounted = callback; });
  vi.stubGlobal("onBeforeUnmount", (callback: () => void) => { unmount = callback; });
  vi.stubGlobal("document", { ...listeners, title: "Pedidos", visibilityState: "visible" });
  vi.stubGlobal("window", listeners);
  vi.stubGlobal("EventSource", source);
  vi.stubGlobal("ssePath", (await import("../../../operator-kit/app/utils/ssePath")).ssePath);
  try {
    useOrdersBoard();
    mounted();
    pushHandlers.get("backstage-orders-update")!();
    await vi.waitFor(() => expect(refresh).toHaveBeenCalledTimes(1));
    expect(startAlert).not.toHaveBeenCalled();

    releasePayment = true;
    pushHandlers.get("backstage-orders-update")!();
    await vi.waitFor(() => expect(startAlert).toHaveBeenCalledTimes(1));
  } finally {
    unmount?.();
    vi.stubGlobal("useFetch", prior.useFetch);
    vi.stubGlobal("useAlertSound", prior.useAlertSound);
    vi.stubGlobal("onMounted", prior.onMounted);
    vi.stubGlobal("onBeforeUnmount", prior.onBeforeUnmount);
    vi.useRealTimers();
  }
});

describe("useOrdersBoard — o aviso de pedido novo insiste até o operador reconhecer", () => {
  // O kit real toca e conta a reprodução; aqui `startAlert` simula o primeiro
  // bipe que SAIU pelo alto-falante (playbackCount sobe), ou o bloqueado pelo
  // autoplay (não sobe).
  async function mountWithTreatableOrder(audible: boolean) {
    env.reset();
    vi.useFakeTimers();
    const data = ref({
      queue: { ...emptyZone(), intake: [{ ref: "WEB-NOVO", can_confirm: true, attention: "confirm" } as never], total_count: 1 },
    });
    const playbackCount = ref(0);
    const startAlert = vi.fn(() => { if (audible) playbackCount.value += 1; });
    const stopAlert = vi.fn();
    const storage = new Map<string, string>();
    const windowListeners = new Map<string, () => void>();
    let mounted!: () => void;
    let unmount!: () => void;
    vi.stubGlobal("useFetch", () => ({ data, pending: ref(false), error: ref(null), refresh: env.refresh }));
    vi.stubGlobal("useAlertSound", () => ({
      soundOn: ref(true),
      soundBlocked: ref(!audible),
      alerting: ref(false),
      playbackCount,
      toggleSound: vi.fn(),
      activateSound: vi.fn(async () => true),
      startAlert,
      stopAlert,
    }));
    vi.stubGlobal("onMounted", (callback: () => void) => { mounted = callback; });
    vi.stubGlobal("onBeforeUnmount", (callback: () => void) => { unmount = callback; });
    vi.stubGlobal("document", { addEventListener: vi.fn(), removeEventListener: vi.fn(), title: "Pedidos", visibilityState: "visible" });
    vi.stubGlobal("window", {
      addEventListener: vi.fn((name: string, handler: () => void) => windowListeners.set(name, handler)),
      removeEventListener: vi.fn(),
      localStorage: mapStorage(storage),
    });
    vi.stubGlobal("EventSource", vi.fn(function () { return { addEventListener: vi.fn(), close: vi.fn() }; }));
    vi.stubGlobal("ssePath", (await import("../../../operator-kit/app/utils/ssePath")).ssePath);
    const board = useOrdersBoard();
    mounted();
    await vi.advanceTimersByTimeAsync(0);
    return { board, startAlert, stopAlert, storage, windowListeners, unmount: () => unmount() };
  }

  afterEach(() => { vi.useRealTimers(); });

  it("o primeiro bipe que soou NÃO cala a repetição nem marca o pedido como visto", async () => {
    const view = await mountWithTreatableOrder(true);
    try {
      expect(view.startAlert).toHaveBeenCalledTimes(1);
      expect(view.stopAlert).not.toHaveBeenCalled();
      expect(view.board.attentionPending.value).toBe(true);
      expect(view.storage.get(announcedStorageKey("gestor", "2026-09-16"))).toBeUndefined();
    } finally { view.unmount(); }
  });

  it("um toque na tela depois de o aviso ter soado reconhece: cala e guarda como visto", async () => {
    const view = await mountWithTreatableOrder(true);
    try {
      view.windowListeners.get("pointerdown")!();
      expect(view.stopAlert).toHaveBeenCalled();
      expect(view.board.attentionPending.value).toBe(false);
      expect(JSON.parse(view.storage.get(announcedStorageKey("gestor", "2026-09-16"))!)).toEqual(["WEB-NOVO"]);
    } finally { view.unmount(); }
  });

  it("o toque que só destrava o autoplay (nada soou ainda) não reconhece", async () => {
    const view = await mountWithTreatableOrder(false);
    try {
      view.windowListeners.get("pointerdown")!();
      expect(view.stopAlert).not.toHaveBeenCalled();
      expect(view.board.attentionPending.value).toBe(true);
    } finally { view.unmount(); }
  });

  it("o Visto reconhece mesmo sem som", async () => {
    const view = await mountWithTreatableOrder(false);
    try {
      view.board.acknowledgeAttention();
      expect(view.stopAlert).toHaveBeenCalled();
      expect(view.board.attentionPending.value).toBe(false);
    } finally { view.unmount(); }
  });
});

/** EventSource de mentira: `failForGood` é a reconexão que recebeu 502 (CLOSED). */
class FakeEventSource {
  static instances: FakeEventSource[] = [];
  readyState = 0;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  listeners = new Map<string, Array<(event: Event) => void>>();
  close = vi.fn(() => { this.readyState = 2; });
  constructor(public url: string) { FakeEventSource.instances.push(this); }
  addEventListener(name: string, handler: (event: Event) => void) {
    this.listeners.set(name, [...(this.listeners.get(name) ?? []), handler]);
  }
  emit(name: string) { for (const handler of this.listeners.get(name) ?? []) handler(new Event(name)); }
  open() { this.readyState = 1; this.onopen?.(); }
  failForGood() { this.readyState = 2; this.onerror?.(); }
}

/** Monta o composable com lifecycle e browser mínimos, e devolve o desmontar. */
async function withMountedBrowser<T>(build: () => T): Promise<{ value: T; unmount: () => void }> {
  const mounts: Array<() => void> = [];
  const unmounts: Array<() => void> = [];
  FakeEventSource.instances = [];
  vi.stubGlobal("onMounted", (callback: () => void) => { mounts.push(callback); });
  vi.stubGlobal("onBeforeUnmount", (callback: () => void) => { unmounts.push(callback); });
  const listeners = { addEventListener: vi.fn(), removeEventListener: vi.fn() };
  vi.stubGlobal("document", { ...listeners, title: "", visibilityState: "visible" });
  vi.stubGlobal("window", listeners);
  vi.stubGlobal("EventSource", FakeEventSource);
  vi.stubGlobal("ssePath", (await import("../../../operator-kit/app/utils/ssePath")).ssePath);
  const value = build();
  mounts.forEach((callback) => callback());
  return { value, unmount: () => unmounts.forEach((callback) => callback()) };
}

describe("useOrdersBoard — SSE do Gestor", () => {
  afterEach(() => { vi.useRealTimers(); });

  it("recria o stream depois do 502 de deploy e a bolinha volta a \"ao vivo\"", async () => {
    env.reset();
    vi.useFakeTimers();
    vi.stubGlobal("useFetch", () => ({ data: ref({ queue: emptyZone() }), pending: ref(false), error: ref(null), refresh: env.refresh }));
    vi.stubGlobal("useAlertSound", () => ({
      soundOn: ref(true), soundBlocked: ref(false), alerting: ref(false), playbackCount: ref(0),
      toggleSound: vi.fn(), activateSound: vi.fn(async () => true), startAlert: vi.fn(), stopAlert: vi.fn(),
    }));
    const { value: board, unmount } = await withMountedBrowser(() => useOrdersBoard());
    try {
      FakeEventSource.instances[0]!.open();
      expect(board.realtime.value).toBe("live");
      FakeEventSource.instances[0]!.failForGood();
      expect(board.realtime.value).toBe("polling");
      await vi.advanceTimersByTimeAsync(2_000);
      expect(FakeEventSource.instances).toHaveLength(2);
      FakeEventSource.instances[1]!.open();
      expect(board.realtime.value).toBe("live");
    } finally { unmount(); }
  });

  it("sem notícia nem keep-alive por 60 s, deixa de dizer Ao vivo e recria o stream; a posição do entregador é sinal de vida, não releitura", async () => {
    env.reset();
    vi.useFakeTimers();
    vi.stubGlobal("useFetch", () => ({ data: ref({ queue: emptyZone() }), pending: ref(false), error: ref(null), refresh: env.refresh }));
    vi.stubGlobal("useAlertSound", () => ({
      soundOn: ref(true), soundBlocked: ref(false), alerting: ref(false), playbackCount: ref(0),
      toggleSound: vi.fn(), activateSound: vi.fn(async () => true), startAlert: vi.fn(), stopAlert: vi.fn(),
    }));
    const { value: board, unmount } = await withMountedBrowser(() => useOrdersBoard());
    try {
      const stream = FakeEventSource.instances[0]!;
      stream.open();
      await vi.advanceTimersByTimeAsync(50_000);
      env.refresh.mockClear();
      stream.emit("backstage-courier-position");
      expect(env.refresh).not.toHaveBeenCalled();
      await vi.advanceTimersByTimeAsync(50_000);
      expect(board.realtime.value).toBe("live");
      await vi.advanceTimersByTimeAsync(10_000);
      expect(board.realtime.value).toBe("polling");
      await vi.advanceTimersByTimeAsync(2_000);
      expect(FakeEventSource.instances).toHaveLength(2);
    } finally { unmount(); }
  });

  it("a leitura da fila tem prazo: pendurada, ela não segura as seguintes para sempre", async () => {
    env.reset();
    const read = vi.fn((..._args: unknown[]) => ({ data: ref(null), pending: ref(false), error: ref(null), refresh: env.refresh }));
    vi.stubGlobal("useFetch", read);
    const { unmount } = await withMountedBrowser(() => useOrdersBoard());
    try {
      expect((read.mock.calls[0]?.[1] as { timeout?: number }).timeout).toBe(30_000);
    } finally { unmount(); }
  });
});
