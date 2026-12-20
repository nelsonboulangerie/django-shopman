/**
 * A geração do desbloqueio em que cada pedido SAIU, presa ao próprio pedido: a bandeira do
 * cadeado (`useStationLock`) descarta o 403 `station_locked` de um pedido que o desbloqueio
 * atravessou. Pedir a geração a cada chamada (cerca de 40, em sete apps) deixava toda chamada
 * nova travar a tela por esquecimento (#5552). Um ponto só resolve: todo `$fetch` e `useFetch`
 * saem pelo `fetch` da janela com o MESMO objeto de opções que o ofetch guarda em `ctx.options`
 * (o `onResponseError`) e em `FetchError.options` (que o `useFetch` põe em `error.cause`).
 */
const departures = new WeakMap<object, number>();

/** Passa a anotar, em cada pedido que sai pelo `fetch` de `host`, a geração corrente. */
export function recordRequestDepartures(host: { fetch: typeof fetch }, generation: () => number): void {
  const send = host.fetch;
  host.fetch = function fetchWithDeparture(input, init) {
    if (init && typeof init === "object") departures.set(init, generation());
    return send.call(host, input, init);
  } as typeof globalThis.fetch;
}

/**
 * A geração anotada na saída do pedido que deu este erro: o FetchError, o erro do
 * `useFetch` (FetchError em `cause`) ou a recusa do `onResponseError` (`refusalOf`).
 * `undefined` quando o pedido não passou pelo registro (leitura do SSR, erro montado à mão).
 */
export function departureOf(error: unknown): number | undefined {
  for (const candidate of [error, (error as { cause?: unknown } | null | undefined)?.cause]) {
    const options = (candidate as { options?: unknown } | null | undefined)?.options;
    if (options && typeof options === "object" && departures.has(options)) return departures.get(options);
  }
  return undefined;
}
