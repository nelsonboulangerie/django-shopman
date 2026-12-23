import { toValue } from "vue";

import { shouldConnectSse, type PosRealtimeState } from "~/presentation/events";
import {
  openResilientEventSource,
  shouldPollTick,
  type ResilientEventSource,
} from "../../../operator-kit/app/utils/resilientEventSource";

export interface PosEventChannel {
  /** Rota SSE same-origin do BFF (`server/routes/sse/*`). */
  path: string;
  /** O evento nomeado que o django-eventstream empurra naquele canal. */
  event: string;
  /** Outros eventos do MESMO canal, que mudam o que a tela tem e pedem a releitura
   *  inteira (`refreshScopeForChannel` decide pelo nome). */
  alsoEvents?: readonly string[];
}

/** Os canais que o balcão assina, e o evento nomeado de cada um. Um stream por
 *  assunto: cada um relê só o que muda com ele (`refreshScopeForChannel`). */
export const POS_TERMINAL_CHANNELS: readonly PosEventChannel[] = [
  { path: "/sse/cash", event: "backstage-cash-update" },
  // A cozinha mexeu numa comanda deste balcão: o quadro relê, e a comanda ABERTA
  // relê o GET dela (`usePosKitchenSignal`), para o selo da linha passar por
  // "Preparando" e "Pronto" sem ninguém apertar "Atualizar".
  { path: "/sse/tabs", event: "backstage-tabs-update" },
  // O estoque do canal do PDV mexeu (outro balcão vendeu a última unidade, a
  // lote entrou): o tile troca o selo "Esgotado" sem ninguém tocar. No mesmo canal,
  // produto pausado e mutação do canal (`product-paused`, `listing-changed`) mudam
  // QUEM está na grade, e a tela relê tudo (#2586).
  { path: "/sse/stock", event: "stock-update", alsoEvents: ["product-paused", "listing-changed"] },
];

/** O canal dos PEDIDOS (o mesmo do Gestor, `shop.manage_orders`): as Encomendas
 *  refazem a leitura quando um pedido nasce, muda de status ou é pago. */
export const POS_ORDER_CHANNELS: readonly PosEventChannel[] = [
  { path: "/sse/orders", event: "backstage-orders-update" },
];

/**
 * Tempo real entre estações do PDV: SSE push + poll de fallback + wake.
 *
 * EventSource same-origin no BFF: /sse/cash (canal `backstage-cash-main`),
 * /sse/tabs (canal `backstage-tabs-main`, a cozinha mexendo numa comanda) e
 * /sse/stock (canal `stock-<canal do PDV>`, o estoque da grade). O canal anuncia o que OUTRA estação fez e esta
 * precisa ver sem F5: pedido de troco (pedido/atendido/cancelado), devolução
 * pendente/entregue, turno aberto/fechado. Todo evento dispara o MESMO
 * `onPush` — o refetch da Projection do terminal, que é o fetch canônico onde
 * pendências, turno e comandas já vivem (ADR-016: o push é sinal, o fetch é a
 * verdade).
 *
 * `channels` troca os streams (padrão: cash + tabs + stock). As Encomendas assinam o
 * canal dos pedidos (`POS_ORDER_CHANNELS`) com a mesma mecânica.
 *
 * Fallback: poll calmo (60s) só enquanto o SSE não está vivo — se o stream
 * conecta, o tick não refaz nada. Cada stream se recria sozinho com backoff
 * (`openResilientEventSource`): o 502 de todo deploy deixava o EventSource cru
 * CLOSED e a estação no poll até alguém recarregar. Ao REABRIR, o canal refaz o
 * fetch canônico (o que mudou enquanto o push esteve fora não chegou por ele).
 * Tablet que dormiu/voltou à aba refaz na hora e tenta reconectar sem esperar
 * o backoff.
 */
/** O aviso da cozinha à comanda aberta: `sessionKey` é a comanda que a cozinha mexeu
 *  (`""` = a aberta, qualquer que seja; o push esteve fora), e `seq` conta os avisos.
 *  É SINAL, não estado (ADR-016): quem tem a comanda aberta relê o GET dela. O shell
 *  assina o stream; a venda (`usePosSale`) escuta aqui. */
export interface PosKitchenSignal {
  sessionKey: string;
  seq: number;
}

export function usePosKitchenSignal() {
  return useState<PosKitchenSignal>("pos-kitchen-signal", () => ({ sessionKey: "", seq: 0 }));
}

export function usePosEvents(
  /** `channel` diz qual stream avisou, `event` qual aviso e `data` o corpo dele (a
   *  chave da comanda, no aviso da cozinha); sem eles (poll, volta à aba,
   *  reconexão) é a releitura inteira. */
  onPush: (channel?: PosEventChannel, event?: string, data?: unknown) => void,
  opts?: { pollMs?: number; enabled?: () => boolean; channels?: readonly PosEventChannel[] },
) {
  /** O stream so conecta com a estacao identificada: no gate os canais sao
   *  negados e o EventSource entraria no ciclo de reconexao com 400. */
  const isEnabled = () => shouldConnectSse(opts?.enabled ? toValue(opts.enabled()) : undefined);
  const config = useRuntimeConfig();
  const realtime = ref<PosRealtimeState>("polling");
  let pollTimer: ReturnType<typeof setInterval> | null = null;
  let sources: ResilientEventSource[] = [];
  /** Quais canais estão de pé agora. Um stream vivo já tira a tela do poll; o
   *  outro caindo não a devolve para lá, senão o canal saudável passaria a
   *  refazer fetch de graça. */
  const live = new Set<string>();

  const channels = opts?.channels ?? POS_TERMINAL_CHANNELS;

  function connectSse() {
    if (!isEnabled() || sources.length) return;
    realtime.value = "connecting";
    for (const channel of channels) {
      sources.push(
        openResilientEventSource({
          url: ssePath(channel.path, config.app.baseURL),
          // django-eventstream empurra eventos nomeados; qualquer um = refetch.
          events: [channel.event, ...(channel.alsoEvents ?? [])],
          onEvent: (event) => onPush(channel, event.type, event.data),
          onOpen: (reconnected) => {
            live.add(channel.path);
            realtime.value = "live";
            if (reconnected) onPush(channel);
          },
          onDown: () => {
            live.delete(channel.path);
            if (!live.size) realtime.value = "polling";
          },
        }),
      );
    }
  }

  function closeSse() {
    sources.forEach((source) => source.close());
    sources = [];
    live.clear();
    // Sem stream de pe, o tick de poll volta a ser o dono do refresh.
    realtime.value = "polling";
  }

  const onVisible = () => {
    if (!isEnabled()) {
      closeSse();
      return;
    }
    if (document.visibilityState !== "visible") return;
    onPush();
    // Stream esperando o backoff (ex.: recusado antes do login)? Tenta já: a
    // sessão pode ter nascido desde então.
    if (sources.length) sources.forEach((source) => source.reconnectNow());
    else connectSse();
  };

  onMounted(() => {
    pollTimer = setInterval(() => {
      if (shouldPollTick(realtime.value)) onPush();
    }, opts?.pollMs ?? 60_000);
    connectSse();
    document.addEventListener("visibilitychange", onVisible);
    window.addEventListener("online", onVisible);
  });
  onBeforeUnmount(() => {
    if (pollTimer) clearInterval(pollTimer);
    closeSse();
    document.removeEventListener("visibilitychange", onVisible);
    window.removeEventListener("online", onVisible);
  });

  // Liga/desliga junto com a identificacao da estacao: destravar reconecta,
  // travar derruba os streams (o ciclo de 400 do gate nao volta a ocorrer).
  watch(isEnabled, (on) => {
    if (on) connectSse();
    else closeSse();
  });

  return { realtime };
}
