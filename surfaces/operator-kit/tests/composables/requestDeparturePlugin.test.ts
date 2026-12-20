// #5552: com o plugin `requestDeparture.client.ts` carregado (runtime Nuxt real, `$fetch` real),
// o `operatorSessionOnError` (BI, Pedidos, Produção, KDS, visões salvas, checklists do PDV)
// descarta o 403 `station_locked` de um pedido que o desbloqueio atravessou.
import { beforeEach, describe, expect, it } from "vitest";
import { registerEndpoint } from "@nuxt/test-utils/runtime";
import { setResponseStatus } from "h3";
import { operatorSessionOnError } from "../../app/utils/operatorSession";
import { useStationLock } from "../../app/composables/useStationLock";

const READING = "/api/v1/backstage/test/request-departure/";
let answer = Promise.resolve();

registerEndpoint(READING, async (event) => {
  await answer;
  setResponseStatus(event, 403);
  return { detail: "Estação travada.", error: { code: "station_locked" } };
});

function read(): Promise<unknown> {
  return $fetch(READING, { onResponseError: operatorSessionOnError }).catch((failure) => failure);
}

describe("o desbloqueio vence as respostas que ele atravessou, em todo quadro do kit (#5552)", () => {
  beforeEach(() => {
    answer = Promise.resolve();
    useStationLock().denied.value = true; // a estação começa travada pelo servidor
  });

  it("a leitura que saiu antes do PIN volta 403 e a tela segue destravada", async () => {
    let release!: () => void;
    answer = new Promise<void>((ok) => { release = ok; });
    const reading = read(); // a leitura sai com a estação travada

    useStationLock().clear(); // o PIN é aceito
    release(); // e a recusa chega depois
    await reading;

    expect(useStationLock().denied.value, "a resposta velha não reergue o cadeado").toBe(false);
  });

  it("a recusa de uma leitura feita depois do PIN trava, porque o cadeado fechou de novo", async () => {
    useStationLock().clear(); // o PIN é aceito

    await read();

    expect(useStationLock().denied.value).toBe(true);
  });
});
