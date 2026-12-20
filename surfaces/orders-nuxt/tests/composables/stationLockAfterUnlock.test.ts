import { nextTick, ref } from "vue";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { $fetch as ofetch } from "ofetch";
import { createError } from "h3";

// #5552: no Gestor, o 403 `station_locked` de uma leitura que saiu ANTES do desbloqueio e
// chega DEPOIS dele não trava a tela de novo (a ordem do trace da J10 do run 50348099859).
// A rede entra ANTES do harness, que anota a saída de cada pedido no `fetch` como o plugin
// da layer; o pedido vai pelo ofetch real e o erro chega como o `useFetch` o entrega.
const network = vi.fn<(input: unknown, init?: unknown) => Promise<Response>>();
vi.stubGlobal("fetch", network);

const { installNuxtGlobals } = await import("../../../operator-kit/tests/support/composableEnv");
const { useStationLock } = await import("../../../operator-kit/app/composables/useStationLock");
const { useOrdersBoard } = await import("../../app/composables/useOrdersBoard");
const { useOrderDetail } = await import("../../app/composables/useOrderDetail");

const env = installNuxtGlobals();
vi.stubGlobal("useNuxtData", () => ({ data: ref({ operator: { id: 1 } }) }));
vi.stubGlobal("useOperatorResourceKey", (key: string) => key);
vi.stubGlobal("useOrderIntention", () => ({}));

function stationLocked(): Response {
  return new Response(JSON.stringify({ detail: "Estação travada.", error: { code: "station_locked" } }), {
    status: 403,
    headers: { "content-type": "application/json" },
  });
}

const readError = ref<unknown>(null); // o `error` que o `useFetch` entrega ao quadro

async function read(path: string, reply: Promise<Response>): Promise<unknown> {
  network.mockReturnValueOnce(reply);
  return ofetch(path).then(
    () => null,
    (failure) => createError(failure),
  );
}

describe("o desbloqueio vence as respostas que ele atravessou, fora do PDV (#5552)", () => {
  beforeEach(() => {
    env.reset();
    network.mockReset();
    readError.value = null;
    env.useFetchMock.mockImplementation(() => ({
      data: ref(null),
      pending: ref(false),
      status: ref("success"),
      error: readError,
      refresh: env.refresh,
    }));
    useStationLock().denied.value = true; // a estação começa travada pelo servidor
  });

  it.each([
    ["a fila do Gestor", () => useOrdersBoard(), "/api/v1/backstage/orders/"],
    ["o detalhe do pedido", () => useOrderDetail("WEB-7"), "/api/v1/backstage/orders/WEB-7/"],
  ])("%s: a leitura que saiu antes do PIN volta 403 e a tela segue destravada", async (_name, mount, path) => {
    mount();
    let answer!: (reply: Response) => void;
    const reading = read(path, new Promise((ok) => { answer = ok; })); // sai com a estação travada

    useStationLock().clear(); // o PIN é aceito
    expect(useStationLock().denied.value).toBe(false);

    answer(stationLocked()); // e a recusa chega depois
    readError.value = await reading;
    await nextTick();

    expect(useStationLock().denied.value, "a resposta velha não reergue o cadeado").toBe(false);
  });

  it("a recusa de uma leitura feita depois do PIN trava, porque o cadeado fechou de novo", async () => {
    useOrdersBoard();
    useStationLock().clear(); // o PIN é aceito

    readError.value = await read("/api/v1/backstage/orders/", Promise.resolve(stationLocked()));
    await nextTick();

    expect(useStationLock().denied.value).toBe(true);
  });
});
