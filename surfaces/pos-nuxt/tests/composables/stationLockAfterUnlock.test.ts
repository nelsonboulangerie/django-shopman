import { beforeEach, describe, expect, it, vi } from "vitest";
import { nextTick, ref } from "vue";
import { mockNuxtImport } from "@nuxt/test-utils/runtime";

// #5550: a resposta 403 `station_locked` de um pedido que saiu ANTES do desbloqueio
// e chega DEPOIS dele não trava a tela de novo. A ordem é a do trace da J10 do run
// 50348099859: desbloqueio da Joyce de 11885 a 11954 ms, gravação da comanda saindo
// a 11934 ms e voltando 403 a 11956 ms. Ali a tela voltava ao PIN com a Joyce já
// identificada, e o teste ficava 60 s parado no teclado.
const { fetchMock, refreshNuxtDataMock, projection } = vi.hoisted(() => ({
  fetchMock: vi.fn(),
  refreshNuxtDataMock: vi.fn(),
  projection: { options: null as null | { onRequest?: (ctx: unknown) => void }, error: null as null | { value: unknown } },
}));

mockNuxtImport("$fetch", () => fetchMock);
mockNuxtImport("refreshNuxtData", () => refreshNuxtDataMock);
mockNuxtImport("useRequestHeaders", () => () => ({}));
mockNuxtImport("useRuntimeConfig", () => () => ({ app: { baseURL: "/" }, public: {} }));
// A antessala diz que há alguém no balcão; a projeção do PDV guarda as opções e o
// `error` para o teste fazer o papel da rede.
mockNuxtImport("useFetch", () => (url: unknown, options: { onRequest?: (ctx: unknown) => void }) => {
  const path = typeof url === "function" ? String(url()) : String(url);
  if (path.includes("/operator/session/")) {
    return {
      data: ref({ station: "balcao-1", operator: { id: 7, name: "Joyce" } }),
      refresh: vi.fn(async () => {}),
      status: ref("success"),
      error: ref(null),
    };
  }
  projection.options = options;
  projection.error = ref(null);
  return { data: ref(null), pending: ref(false), error: projection.error, refresh: vi.fn(async () => {}) };
});

const STATION_LOCKED = { status: 403, data: { error: { code: "station_locked" }, detail: "Estação travada." } };

function deferred<T = unknown>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((ok, fail) => { resolve = ok; reject = fail; });
  return { promise, resolve, reject };
}

describe("o desbloqueio vence as respostas que ele atravessou (#5550)", () => {
  beforeEach(() => {
    fetchMock.mockReset();
    refreshNuxtDataMock.mockReset().mockResolvedValue(undefined);
    // A tela começa travada pelo servidor: a leitura feita com a estação fechada voltou 403.
    useStationLock().denied.value = true;
  });

  it("a gravação da comanda que saiu durante o desbloqueio volta 403 e a tela segue destravada", async () => {
    const unlockReply = deferred();
    const saveReply = deferred();
    fetchMock.mockImplementation((url: string) =>
      String(url).includes("/operator/unlock/") ? unlockReply.promise : saveReply.promise,
    );
    const lock = useOperatorLock("cashman.operate_pos");
    const { call } = usePosAction();
    expect(lock.locked.value).toBe(true);

    const unlocking = lock.unlock({ operatorId: 7, pin: "1234" }); // 11885 ms
    const saving = call("/api/v1/backstage/pos/tabs/save/", { body: { tab_ref: "12" } }).catch((e) => e); // 11934 ms
    unlockReply.resolve({}); // 11954 ms
    await expect(unlocking).resolves.toBe(true);
    expect(lock.locked.value).toBe(false);

    saveReply.reject(STATION_LOCKED); // 11956 ms
    await expect(saving).resolves.toBe(STATION_LOCKED);

    expect(lock.locked.value, "a resposta velha não reergue o cadeado").toBe(false);
  });

  it("a leitura da projeção que saiu antes do desbloqueio volta 403 e a tela segue destravada", async () => {
    fetchMock.mockResolvedValue({});
    const terminal = await usePosTerminal();
    const lock = useOperatorLock("cashman.operate_pos");
    projection.options?.onRequest?.({}); // a leitura sai com a estação travada

    await expect(lock.unlock({ operatorId: 7, pin: "1234" })).resolves.toBe(true);
    projection.error!.value = STATION_LOCKED; // e a recusa chega depois do PIN aceito
    await nextTick();

    expect(terminal.error.value).toEqual(STATION_LOCKED);
    expect(lock.locked.value, "a resposta velha não reergue o cadeado").toBe(false);
  });

  it("a recusa de um pedido feito depois do desbloqueio trava, porque o cadeado fechou de novo", async () => {
    fetchMock.mockResolvedValueOnce({}).mockRejectedValueOnce(STATION_LOCKED);
    const lock = useOperatorLock("cashman.operate_pos");
    const { call } = usePosAction();
    await expect(lock.unlock({ operatorId: 7, pin: "1234" })).resolves.toBe(true);
    expect(lock.locked.value).toBe(false);

    await expect(call("/api/v1/backstage/pos/tabs/save/", { body: { tab_ref: "12" } })).rejects.toBe(STATION_LOCKED);

    expect(lock.locked.value).toBe(true);
  });
});
