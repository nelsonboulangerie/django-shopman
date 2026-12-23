import type { Action, POSOperatorProjection, POSProjection, POSResponse, POSShiftSummaryProjection, POSTabProjection } from "~/types/pos";
import { priceWindowRefreshDelayMs } from "~/presentation/catalog";
import { mergeAvailability, type PosAvailabilityEntry } from "~/presentation/events";

/** As comandas da última leitura da Projection, para o selo das Comandas no shell. */
export function usePosTabsState() {
  return useState<POSTabProjection[]>("pos-tabs", () => []);
}

/**
 * Uma releitura inteira da Projection por vez, e no máximo uma na fila.
 *
 * A leitura inteira (catálogo com disponibilidade, turno, operadores) custa
 * segundos de CPU no servidor do alpha (1 vCPU). O `useFetch` deduplica do lado
 * do navegador cancelando o pedido anterior, mas o servidor calcula os dois: no
 * alpha (10/10/2026) três releituras seguidas depois de abrir a comanda e de
 * fechar a venda disputavam a CPU com a revisão e o fechamento. Quem pede durante
 * uma leitura em voo ganha UMA leitura nova logo depois dela (que enxerga o que
 * ele acabou de gravar), dividida com todos que pedirem até ela começar.
 *
 * Só no navegador: no servidor o módulo é compartilhado entre requests.
 */
let refreshInFlight: Promise<void> | null = null;
let refreshQueued: Promise<void> | null = null;
export function coalescePosRefresh(run: () => Promise<void>): Promise<void> {
  if (!import.meta.client) return run();
  if (!refreshInFlight) {
    refreshInFlight = Promise.resolve(run()).finally(() => {
      refreshInFlight = null;
    });
    return refreshInFlight;
  }
  if (!refreshQueued) {
    refreshQueued = refreshInFlight
      // silêncio-deliberado: a falha da leitura em voo já chegou a quem a pediu; a fila só segue.
      .catch(() => {})
      .then(() => {
        refreshQueued = null;
        return coalescePosRefresh(run);
      });
  }
  return refreshQueued;
}

/**
 * Uma releitura dos selos por vez, e no máximo uma na fila. Uma venda avisa
 * várias vezes (uma por SKU, e de novo na reserva e na baixa): sem isto, cada
 * aviso virava uma leitura. Mesma mecânica de `coalescePosRefresh`, fila própria:
 * a leitura dos selos não espera a inteira, nem a inteira espera a dos selos.
 */
let availabilityInFlight: Promise<void> | null = null;
let availabilityQueued: Promise<void> | null = null;
export function coalesceAvailabilityRefresh(run: () => Promise<void>): Promise<void> {
  if (!import.meta.client) return run();
  if (!availabilityInFlight) {
    availabilityInFlight = Promise.resolve(run()).finally(() => {
      availabilityInFlight = null;
    });
    return availabilityInFlight;
  }
  if (!availabilityQueued) {
    availabilityQueued = availabilityInFlight
      // silêncio-deliberado: a falha da leitura em voo já chegou a quem a pediu; a fila só segue.
      .catch(() => {})
      .then(() => {
        availabilityQueued = null;
        return coalesceAvailabilityRefresh(run);
      });
  }
  return availabilityQueued;
}

/**
 * Read-side of the POS terminal: the single fetch of the serialized Projection
 * (`{ pos, shift, tabs, operator }`) plus the slices screens consume.
 *
 * This is the surface's window onto the orchestrator's data — `pos.actions`
 * carries the command contract; screens render affordances over it (see
 * `presentation/actions`). Awaiting it (in the shell's `<script setup>`) keeps
 * SSR data ready so a reload stays on the right screen. The operator-lock
 * identity layer lives in the shell setup, where Vue lifecycle hooks survive
 * the await — this composable stays a pure read window.
 */
export async function usePosTerminal() {
  const apiPath = useApiPath();
  const requestHeaders = import.meta.server ? useRequestHeaders(["cookie"]) : undefined;
  // A leitura é o primeiro lugar onde a estação travada aparece — antes de o
  // operador tentar qualquer comando. Sem isto o 403 ficava só no `error`, a
  // Projection ficava nula e a tela desenhava um PDV sem barra e sem comandas,
  // como se a loja não tivesse nada aberto. Agora o servidor decide o cadeado.
  // Resolvido ANTES do await: depois dele o contexto do Nuxt já não existe.
  // A recusa só vale se a leitura saiu depois do último desbloqueio: cada pedido
  // guarda o `mark()` da saída, e a que o desbloqueio atravessou não trava de novo.
  const { mark, flagIfStationLocked } = useStationLock();
  // Antes do `await`: depois dele o contexto do Nuxt já não está garantido.
  const sharedTabs = usePosTabsState();
  // O escopo de quem chamou, guardado antes do `await`: o relógio da Hora da
  // Xepa (abaixo) precisa morrer junto com a tela.
  const scope = getCurrentScope();

  let readSince = mark();
  const { data, pending, error, refresh: fetchAgain } = await useFetch<POSResponse>(
    () => apiPath("/api/v1/backstage/pos/"),
    { credentials: "include", headers: requestHeaders, onRequest: () => { readSince = mark(); } },
  );
  const refresh = () => coalescePosRefresh(() => fetchAgain());

  watch(error, (value) => { if (value) flagIfStationLocked(value, readSince); }, { immediate: true });

  const pos = computed<POSProjection | null>(() => data.value?.pos ?? null);
  const shift = computed<POSShiftSummaryProjection | null>(() => data.value?.shift ?? null);
  const tabs = computed<POSTabProjection[]>(() => data.value?.tabs ?? []);
  // O selo das Comandas no rail (camada da suíte) conta as em uso em qualquer tela
  // do PDV; o rail lê daqui, sem uma segunda leitura.
  // Só a leitura que VOLTOU entra no quadro compartilhado. Na falha (o 502 de todo
  // deploy, a rede) o `useFetch` do Nuxt zera o `data`: copiar o `[]` dele apagava o
  // quadro conhecido, e a leitura boa seguinte tocava de novo o "pronto" de toda
  // comanda que já tinha tocado (DEV-2026-1557).
  watch(tabs, (value) => { if (data.value) sharedTabs.value = value; }, { immediate: true });
  if (import.meta.client) {
    scope?.run(() => watchPriceWindow(() => pos.value?.price_window?.next_change_at, refresh));
  }
  const operators = computed<POSOperatorProjection[]>(() => pos.value?.operators ?? []);
  const station = computed(() => data.value?.station ?? null);
  const actions = computed<Action[]>(() => pos.value?.actions ?? []);

  /**
   * Relê SÓ o quadro de comandas (`?only=tabs`) e o encaixa na leitura atual.
   * É a resposta ao aviso de comanda (SSE `/sse/tabs`): cada salvar de qualquer
   * balcão avisa todas as estações, e reler a projeção inteira a cada aviso
   * (catálogo com disponibilidade, turno, operadores) enchia o servidor nas
   * pausas de quem está vendendo. Falhou, ou ainda não há leitura: a inteira.
   */
  async function refreshTabs() {
    if (!data.value) return refresh();
    const since = mark();
    try {
      const response = await $fetch<{ tabs: POSTabProjection[] }>(
        apiPath("/api/v1/backstage/pos/?only=tabs"),
        { credentials: "include", headers: requestHeaders },
      );
      if (data.value && Array.isArray(response?.tabs)) data.value = { ...data.value, tabs: response.tabs };
    } catch (failure) {
      flagIfStationLocked(failure, since);
      await refresh();
    }
  }

  /**
   * Relê SÓ os selos da grade (`?only=availability`) e os encaixa nos produtos da
   * leitura atual. É a resposta ao aviso de estoque (SSE `/sse/stock`): outro
   * balcão vendeu a última unidade e o tile vira "Esgotado" sem ninguém tocar.
   * Preço, coleção e comandas não mudam com o estoque. Falhou, ou ainda não há
   * leitura: a inteira.
   */
  function refreshAvailability() {
    return coalesceAvailabilityRefresh(async () => {
      if (!data.value?.pos) return refresh();
      const since = mark();
      try {
        const response = await $fetch<{ availability: PosAvailabilityEntry[] }>(
          apiPath("/api/v1/backstage/pos/?only=availability"),
          { credentials: "include", headers: requestHeaders },
        );
        const current = data.value?.pos;
        if (!current || !Array.isArray(response?.availability)) return;
        const products = mergeAvailability(current.products, response.availability);
        if (products !== current.products) {
          data.value = { ...data.value!, pos: { ...current, products: [...products] } };
        }
      } catch (failure) {
        flagIfStationLocked(failure, since);
        await refresh();
      }
    });
  }

  return { data, pos, shift, tabs, operators, actions, station, pending, error, refresh, refreshTabs, refreshAvailability };
}

const PRICE_WINDOW_RETRY_MS = 30_000;

/**
 * A Hora da Xepa abre ou fecha: a grade relê a projeção NESSE instante, e o
 * preço do tile troca sem recarregar. A projeção diz quando (`next_change_at`);
 * a leitura nova traz a próxima virada, e o relógio se arma de novo.
 */
export function watchPriceWindow(nextChangeAt: () => string | null | undefined, refresh: () => unknown) {
  let timer: ReturnType<typeof setTimeout> | null = null;
  const clear = () => {
    if (timer) clearTimeout(timer);
    timer = null;
  };
  let disposed = false;
  const arm = (value: string | null | undefined, atLeastMs = 0) => {
    clear();
    const due = priceWindowRefreshDelayMs(value, Date.now());
    if (due === null || disposed) return;
    const delay = Math.max(due, atLeastMs);
    timer = setTimeout(async () => {
      timer = null;
      try {
        await refresh();
      } catch {
        // silêncio-deliberado: a leitura que falhou tem o próprio aviso; aqui só se tenta de novo
      }
      // A leitura voltou com a MESMA virada (relógio do servidor atrás, rede
      // fora): o watch não dispara, então o relógio se arma de novo sozinho.
      // Calmo: uma releitura a cada meio minuto até a virada aparecer.
      if (nextChangeAt() === value) arm(value, PRICE_WINDOW_RETRY_MS);
    }, delay);
  };
  watch(nextChangeAt, (value) => arm(value), { immediate: true });
  onScopeDispose(() => {
    disposed = true;
    clear();
  });
}
