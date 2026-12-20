import { vi } from "vitest";
import {
  computed,
  nextTick,
  reactive,
  readonly,
  ref,
  shallowRef,
  watch,
} from "vue";

// Utilitários REAIS do kit (auto-imports em runtime) — implementação verdadeira (não
// mock) para o teste exercitar o narrowing/mensagem de fato (os `catch` dos composables
// dos apps usam httpError/httpErrorMessage do kit).
import {
  httpError,
  httpErrorCode,
  httpErrorMessage,
} from "../../app/utils/httpError";
import { retryWithBackoff } from "../../app/utils/retryBackoff";
import { useApiPath } from "../../app/composables/useApiPath";
import { useStationLock } from "../../app/composables/useStationLock";
import { recordRequestDepartures } from "../../app/utils/requestDeparture";
import { useAlertSound } from "../../app/composables/useAlertSound";

/**
 * Harness ÚNICO para testar composables de operador em env `node` — do próprio kit e
 * dos apps que fazem `extends` (kds/orders/production importam DAQUI; não há cópia
 * por app).
 *
 * Por que node e não o env `nuxt`: o `@nuxt/test-utils` 4.0.3 quebra no SETUP para
 * apps COM router/pages — `nuxtApp._route` fica undefined e o ambiente nem inicia
 * (correção provada em orders-nuxt, B-ORD.1, e replicada em kds/production).
 *
 * Por que NÃO é gambiarra: a REATIVIDADE é o Vue REAL — `computed`/`ref`/`reactive`/
 * `watch` são as implementações verdadeiras, então os derivados recomputam de fato.
 * Só a **fronteira de dados/framework** é mockada (`useFetch`/`$fetch`/`useSonner`/
 * config e os auto-imports de app: `operatorSessionOnError`, `useAdaptivePoll`,
 * `refreshNuxtData`) — exatamente o que se mocka em QUALQUER teste unitário desses
 * composables. Lifecycle (onMounted/onBeforeUnmount/onUnmounted) vira no-op:
 * SSE/poll/beep/timers são território de e2e e de testes dedicados.
 *
 * ⚠️ Instância única do Vue: os projetos `unit` dos apps consumidores declaram
 * `resolve.dedupe: ["vue"]` no vitest.config para que o `vue` importado aqui e o
 * importado pelos testes do app sejam o MESMO módulo (reatividade não rastreia entre
 * cópias distintas).
 *
 * Se um composable passar a usar um auto-import não previsto aqui, o teste falha ALTO
 * (ReferenceError), nunca silenciosamente errado — o harness é auto-revelador.
 */
export interface ComposableEnv {
  /** Payload que o `useFetch` mockado devolve (definir ANTES de chamar o composable). */
  fetchData: { value: unknown };
  /** Erro que o `useFetch` mockado devolve (definir ANTES de chamar o composable).
   *  Existe porque o `error` fixo em `null` deixava passar tudo que a leitura faz
   *  COM o erro — foi assim que "403 station_locked vira banner de falha de rede"
   *  atravessou a suíte inteira verde. */
  fetchError: { value: unknown };
  /** Estado assíncrono que o `useFetch` mockado devolve. */
  fetchStatus: { value: "idle" | "pending" | "success" | "error" };
  /** Spy do `useFetch`, inclusive URL e query de capability. */
  useFetchMock: ReturnType<typeof vi.fn>;
  /** `refresh` do useFetch. */
  refresh: ReturnType<typeof vi.fn>;
  /** `$fetch` (transporte de ação/escrita). */
  fetchMock: ReturnType<typeof vi.fn>;
  /** `useSonner` (toast). */
  sonner: {
    error: ReturnType<typeof vi.fn>;
    success: ReturnType<typeof vi.fn>;
  };
  /** `refreshNuxtData` (usado pelo unlock e pelo operatorSessionOnError). */
  refreshNuxtData: ReturnType<typeof vi.fn>;
  /** `reportClientError` (observabilidade — fronteira, mockada). */
  clientErrorReport: ReturnType<typeof vi.fn>;
  /** `useAdaptivePoll` — no-op observável (o poll de verdade é testado à parte). */
  adaptivePoll: ReturnType<typeof vi.fn>;
  /** Conectividade controlável para guards de mutation dos apps consumidores. */
  isOnline: ReturnType<typeof ref<boolean>>;
  /** `useRuntimeConfig()`. */
  runtimeConfig: Record<string, unknown>;
  /** Estado compartilhado do `useState` (por chave), para inspeção e limpeza. */
  states: Map<string, ReturnType<typeof ref>>;
  /** O `nuxtApp` do teste: o que o kit compartilha por app (`useSharedLive`) mora nele. */
  nuxtApp: Record<string, unknown>;
  /** Zera histórico dos mocks e o payload (chamar no `beforeEach`). */
  reset(): void;
}

export function installNuxtGlobals(): ComposableEnv {
  const env: ComposableEnv = {
    fetchData: { value: null },
    fetchError: { value: null },
    fetchStatus: { value: "success" },
    useFetchMock: vi.fn(),
    refresh: vi.fn(),
    fetchMock: vi.fn(),
    sonner: { error: vi.fn(), success: vi.fn() },
    refreshNuxtData: vi.fn(),
    clientErrorReport: vi.fn(),
    adaptivePoll: vi.fn(),
    isOnline: ref(true),
    runtimeConfig: { app: { baseURL: "/" }, public: { djangoBaseUrl: "" } },
    states: new Map(),
    nuxtApp: {},
    reset() {
      env.fetchData.value = null;
      env.fetchError.value = null;
      env.fetchStatus.value = "success";
      env.useFetchMock.mockClear();
      env.refresh.mockReset();
      env.fetchMock.mockReset().mockResolvedValue({});
      env.sonner.error.mockReset();
      env.sonner.success.mockReset();
      env.refreshNuxtData.mockReset();
      env.clientErrorReport.mockReset().mockResolvedValue(true);
      env.adaptivePoll.mockReset();
      env.isOnline.value = true;
      // Estado compartilhado é por-app em runtime; entre testes ele tem que morrer,
      // senão uma estação travada num teste vaza travada para o seguinte.
      env.states.clear();
      // Um app novo por teste: a caixa compartilhada de um não atende o seguinte.
      env.nuxtApp = {};
      // O runtime config é FIXO por app em produção — um teste que o ajusta está
      // simulando OUTRO app, e deixá-lo de pé faria o seguinte medir esse outro
      // sem saber. Vale para o `operatorSessionPath`, que é a antessala do app.
      env.runtimeConfig.app = { baseURL: "/" };
      env.runtimeConfig.public = { djangoBaseUrl: "" };
    },
  };

  // Reatividade REAL do Vue.
  vi.stubGlobal("computed", computed);
  vi.stubGlobal("ref", ref);
  vi.stubGlobal("reactive", reactive);
  vi.stubGlobal("readonly", readonly);
  vi.stubGlobal("shallowRef", shallowRef);
  vi.stubGlobal("watch", watch);
  vi.stubGlobal("nextTick", nextTick);
  // Lifecycle: sem componente montado → no-op.
  vi.stubGlobal("onMounted", () => {});
  vi.stubGlobal("onBeforeUnmount", () => {});
  vi.stubGlobal("onUnmounted", () => {});
  vi.stubGlobal("onScopeDispose", () => {});
  // Fronteira de dados/framework — mockada.
  vi.stubGlobal("useRuntimeConfig", () => env.runtimeConfig);
  // No ambiente Nuxt de verdade (`@nuxt/test-utils`) o `useNuxtApp` é o do runtime,
  // que o próprio test-utils usa para montar o app: trocá-lo derruba a suíte.
  const nuxtRuntime = typeof window !== "undefined"
    && Boolean((window as unknown as { __NUXT_VITEST_ENVIRONMENT__?: boolean }).__NUXT_VITEST_ENVIRONMENT__);
  if (!nuxtRuntime) vi.stubGlobal("useNuxtApp", () => env.nuxtApp);
  // `useState`: um ref REAL por chave, compartilhado entre chamadas — é o que o Nuxt
  // dá, e é o que faz dois composables enxergarem o mesmo cadeado.
  vi.stubGlobal("useState", (key: string, init?: () => unknown) => {
    if (!env.states.has(key))
      env.states.set(key, ref(init ? init() : undefined));
    return env.states.get(key)!;
  });
  vi.stubGlobal("useSonner", env.sonner);
  vi.stubGlobal("refreshNuxtData", env.refreshNuxtData);
  vi.stubGlobal("operatorSessionOnError", () => {});
  vi.stubGlobal("useAdaptivePoll", env.adaptivePoll);
  vi.stubGlobal("useConnectivity", () => ({
    isOnline: readonly(env.isOnline),
  }));
  vi.stubGlobal("httpError", httpError); // implementação REAL do kit (narrowing tipado)
  vi.stubGlobal("httpErrorMessage", httpErrorMessage); // implementação REAL do kit
  // O código TIPADO do erro — é por ele que a superfície distingue um desafio
  // de gerente (`manager_approval_required`) de uma falha de verdade.
  vi.stubGlobal("httpErrorCode", httpErrorCode); // implementação REAL do kit
  vi.stubGlobal("retryWithBackoff", retryWithBackoff); // implementação REAL do kit
  vi.stubGlobal("useApiPath", useApiPath); // implementação REAL do kit (sobre o useRuntimeConfig mockado)
  vi.stubGlobal("useStationLock", useStationLock); // implementação REAL do kit (sobre o useState mockado)
  // O que o plugin da layer faz no navegador: anota em todo pedido que sai pelo `fetch`
  // a geração do desbloqueio. O teste que leva pedido de verdade à rede põe a rede dele
  // (`vi.stubGlobal("fetch", …)`) ANTES de chamar este harness.
  recordRequestDepartures(globalThis, () => useStationLock().mark());
  vi.stubGlobal("useAlertSound", useAlertSound); // implementação REAL do kit (AudioContext ausente em node → beep no-op)
  vi.stubGlobal("reportClientError", env.clientErrorReport);
  env.useFetchMock.mockImplementation(() => ({
    data: ref(env.fetchData.value),
    pending: ref(env.fetchStatus.value === "pending"),
    status: ref(env.fetchStatus.value),
    error: ref(env.fetchError.value),
    refresh: env.refresh,
  }));
  vi.stubGlobal("useFetch", env.useFetchMock);
  vi.stubGlobal("$fetch", env.fetchMock);

  return env;
}
