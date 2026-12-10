import { createOfflineSaleQueue, type OfflineSaleQueue } from "~/utils/offlineSaleQueue";
import { deferredOfflineSaleStore, memoryOfflineSaleStore, openOfflineSaleStore } from "~/utils/offlineSaleStore";
import { offlineQueueAlert, offlineQueueReport, type OfflineSale } from "~/presentation/offlineSales";

const CLOSE_SALE_PATH = "/api/v1/backstage/pos/sale/close/";
const OFFLINE_QUEUE_PATH = "/api/v1/backstage/pos/offline-queue/";
const FLUSH_LOCK = "shopman:pos:offline-sales-flush";
/** Com a conexão de pé e venda na fila, tenta de novo nesta cadência. */
const RETRY_EVERY_MS = 30_000;

let queue: OfflineSaleQueue | null = null;
let reporter: ReturnType<typeof createOfflineQueueReporter> | null = null;
let wired = false;

/**
 * Declara a fila deste dispositivo ao servidor: o fechamento do caixa feito em OUTRO
 * dispositivo vê a venda guardada aqui (DEV-2026-298, #3758). Relê a fila do disco (é de
 * todas as abas) e manda quando ela difere da última aceita (a primeira conta como a vazia),
 * um envio por vez. `stale`: conta da `revision` devolvida e manda de novo. Recusa do
 * servidor vai a `failed` uma vez por motivo; rede caída espera a volta da conexão.
 */
export function createOfflineQueueReporter(deps: {
  sales: () => OfflineSale[];
  reload: () => Promise<void>;
  send: (body: { revision: number; sales: ReturnType<typeof offlineQueueReport> }) => Promise<unknown>;
  online: () => boolean;
  failed: (error: unknown) => void;
}) {
  let [revision, accepted, failure, running, again] = [0, "[]", "", false, false];

  async function once(): Promise<void> {
    if (!deps.online()) return;
    await deps.reload();
    const sales = offlineQueueReport(deps.sales());
    const key = JSON.stringify(sales);
    if (key === accepted) return;
    revision = Math.max(Date.now(), revision + 1);
    let response: { stale?: unknown; revision?: unknown } | null;
    try {
      response = (await deps.send({ revision, sales })) as typeof response;
    } catch (error) {
      const reason = isTransientError(error) ? "" : `${httpError(error).status}:${httpErrorCode(error)}`;
      if (reason && reason !== failure) deps.failed(error);
      failure = reason || failure;
      return;
    }
    failure = "";
    if (response?.stale !== true) accepted = key;
    else [revision, again] = [typeof response.revision === "number" ? response.revision : revision, true];
  }

  async function report(): Promise<void> {
    again = true;
    if (running) return;
    running = true;
    try {
      while (again) {
        again = false;
        await once();
      }
    } finally {
      running = false;
    }
  }

  return { report };
}

/**
 * A fila de vendas sem conexão do PDV, uma por aba (WP-PDV-SEM-CONEXAO).
 *
 * No cliente, abre o IndexedDB, carrega o que sobrou de antes (recarregou a tela,
 * reiniciou o dispositivo) e reenvia sozinha: ao voltar a conexão
 * (`useConnectivity().onReconnect`, que conta também a volta do servidor
 * quando só o link tinha caído), ao abrir a tela e a cada 30 s enquanto houver
 * venda pendente. No servidor (SSR) a fila existe vazia, na memória, e não envia.
 */
export function usePosOfflineSales(options: {
  /**
   * A chave da loja (`offline_sale_enabled`, da projeção do PDV). Desligada, o
   * aviso sem rede diz que a venda espera a conexão em vez de "o balcão continua
   * vendendo". A fila segue: a venda guardada antes não some, e o servidor a
   * recusa com o motivo.
   */
  saleEnabled?: () => boolean;
} = {}) {
  const action = usePosAction();
  const { isOnline, onReconnect } = useConnectivity();

  async function flushAndTell() {
    const report = await queue!.flush();
    void reporter!.report();
    if (report.sent.length) {
      const refs = report.sent.map((row) => row.orderRef).join(", ");
      useSonner.success(report.sent.length === 1
        ? `Venda guardada enviada: pedido ${refs}.`
        : `${report.sent.length} vendas guardadas enviadas: pedidos ${refs}.`);
    }
    if (report.conflicts) {
      useSonner.error(report.conflicts === 1
        ? "1 venda guardada não entrou. Abra a lista para ver por quê."
        : `${report.conflicts} vendas guardadas não entraram. Abra a lista para ver por quê.`);
    }
    return report;
  }

  if (!queue) {
    const client = import.meta.client;
    queue = createOfflineSaleQueue({
      store: client
        ? deferredOfflineSaleStore(openOfflineSaleStore(), (store) => {
            if (queue) queue.state.durable = store.durable;
          })
        : memoryOfflineSaleStore(),
      // A MESMA chave do fechamento interrompido: o servidor devolve o pedido se
      // ele já nasceu. O prazo é o do fechamento (`POS_CLOSE_SALE_TIMEOUT_MS`).
      send: (body) => action.call(CLOSE_SALE_PATH, { body, timeoutMs: POS_CLOSE_SALE_TIMEOUT_MS }),
      readFailure: (error) => httpError(error),
      withLock: async (run) => {
        const locks = globalThis.navigator?.locks;
        if (!locks?.request) return run();
        return locks.request(FLUSH_LOCK, { ifAvailable: true }, async (lock) => (lock ? run() : null));
      },
    });
    reporter = createOfflineQueueReporter({
      sales: () => queue!.state.sales,
      reload: () => queue!.load(),
      send: (body) => action.call(OFFLINE_QUEUE_PATH, { body }),
      online: () => isOnline.value !== false,
      // A recusa diz o que resolve (o `recovery` do servidor) e vira fato na observabilidade.
      failed: (error) => {
        const recovery = (httpError(error).data as { error?: { recovery?: string } } | null)?.error?.recovery ?? "";
        useSonner.error(`${httpErrorMessage(error, "O caixa não recebeu as vendas guardadas aqui. Tente de novo.")} ${recovery}`.trim());
        void reportClientError(error, { source: "pos-offline-queue", kind: httpErrorCode(error) || "http" });
      },
    });
    if (client) {
      void queue.load().then(() => {
        void reporter?.report();
        if (isOnline.value && queue?.pending.value.length) void flushAndTell();
      });
    }
  }

  if (import.meta.client) {
    // Cada tela que usa a fila registra o próprio reconciliador (o registro morre
    // com a tela); rodadas simultâneas viram uma só pela guarda da fila.
    onReconnect(async () => { await flushAndTell(); });
  }
  if (import.meta.client && !wired) {
    wired = true;
    setInterval(() => {
      void reporter?.report();
      const current = queue;
      if (!current || current.state.sending || !current.pending.value.length) return;
      // Sem conexão (rede OU servidor fora do alcance), quem dispara o envio é a
      // volta (`onReconnect`, pela sonda do `useReachability`), não o relógio.
      if (!isOnline.value) return;
      void flushAndTell();
    }, RETRY_EVERY_MS);
  }

  const current = queue;
  const declare = reporter!;
  const pendingCount = computed(() => current.pending.value.length);
  const conflictCount = computed(() => current.conflicts.value.length);
  const alert = computed(() => offlineQueueAlert({
    online: isOnline.value !== false,
    pending: pendingCount.value,
    conflicts: conflictCount.value,
    sending: current.state.sending,
    saleEnabled: options.saleEnabled ? options.saleEnabled() : false,
  }));

  return {
    isOnline,
    sales: computed(() => current.state.sales),
    sending: computed(() => current.state.sending),
    durable: computed(() => current.state.durable),
    /** Chave da venda guardada → pedido que o servidor devolveu ao enviá-la. */
    sentOrderRefs: computed(() => current.state.sentOrderRefs),
    pendingCount,
    conflictCount,
    /** Tudo que ainda não chegou ao servidor: é o que barra o fechamento do caixa. */
    unsentCount: computed(() => current.unsent.value),
    alert,
    enqueue: async (sale: OfflineSale) => { await current.enqueue(sale); void declare.report(); },
    flush: flushAndTell,
    retry: async (id: string) => { await current.retry(id); void declare.report(); },
    sendWithServerTotal: async (id: string) => { await current.sendWithServerTotal(id); void declare.report(); },
  };
}
