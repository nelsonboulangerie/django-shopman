import { beforeEach, describe, expect, it, vi } from "vitest";
import { $fetch as ofetch } from "ofetch";

// #5552: no Marketing, o 403 `station_locked` de um pedido que saiu ANTES do desbloqueio e
// chega DEPOIS dele não trava a tela de novo, nas leituras (`marketingSessionOnError`) e nos
// comandos (`flagMarketingSessionError`). A rede entra ANTES do harness do kit, que anota a
// saída de cada pedido no `fetch` como o plugin da layer; ofetch e política reais.
const network = vi.fn<(input: unknown, init?: unknown) => Promise<Response>>();
vi.stubGlobal("fetch", network);

const { installNuxtGlobals } = await import("../../operator-kit/tests/support/composableEnv");
const { useStationLock } = await import("../../operator-kit/app/composables/useStationLock");
const { useOperatorSession } = await import("../../operator-kit/app/composables/useOperatorSession");
const { flagMarketingSessionError, marketingSessionOnError } = await import("~/utils/marketingSession");

const env = installNuxtGlobals();
vi.stubGlobal("useOperatorSession", useOperatorSession);
vi.stubGlobal("useNuxtData", () => ({ data: { value: null } }));

const PATH = "/api/v1/backstage/marketing/announcements/";

function stationLocked(): Response {
  return new Response(JSON.stringify({ detail: "Estação travada.", error: { code: "station_locked" } }), {
    status: 403,
    headers: { "content-type": "application/json" },
  });
}

const paths = {
  "a leitura (onResponseError)": (reply: Promise<Response>) => {
    network.mockReturnValueOnce(reply);
    return ofetch(PATH, { onResponseError: marketingSessionOnError }).catch(() => {});
  },
  "o comando (catch)": (reply: Promise<Response>) => {
    network.mockReturnValueOnce(reply);
    return ofetch(PATH, { method: "POST" }).catch((failure) => { flagMarketingSessionError(failure); });
  },
};

describe("o desbloqueio vence as respostas que ele atravessou, no Marketing (#5552)", () => {
  beforeEach(() => {
    env.reset();
    network.mockReset();
    useStationLock().denied.value = true; // a estação começa travada pelo servidor
  });

  it.each(Object.entries(paths))("%s que saiu antes do PIN volta 403 e a tela segue destravada", async (_name, send) => {
    let answer!: (reply: Response) => void;
    const sending = send(new Promise((ok) => { answer = ok; })); // sai com a estação travada

    useStationLock().clear(); // o PIN é aceito
    answer(stationLocked()); // e a recusa chega depois
    await sending;

    expect(useStationLock().denied.value, "a resposta velha não reergue o cadeado").toBe(false);
  });

  it.each(Object.entries(paths))("%s feito depois do PIN que volta 403 trava, porque o cadeado fechou de novo", async (_name, send) => {
    useStationLock().clear(); // o PIN é aceito

    await send(Promise.resolve(stationLocked()));

    expect(useStationLock().denied.value).toBe(true);
  });
});
