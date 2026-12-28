// EventSource que se recria sozinho, com backoff — o SSE das superfícies de operador.
//
// O EventSource do navegador só reconecta sozinho quando a conexão cai no meio do
// stream. Se a RECONEXÃO recebe status diferente de 200 (o 502 do BFF/ingress em
// todo deploy, várias vezes por dia), ele fica CLOSED para sempre: a tela seguia
// só no poll até alguém recarregar. E quando o Django recusa o canal (convidado
// sem sessão no painel de retirada), a resposta é 200 com um `stream-error` e o
// stream fecha — o navegador reconecta a cada ~3 s, num laço sem fim.
//
// Aqui os dois casos viram a mesma coisa: fecha, espera (2 s, 4 s, 8 s… teto de
// 60 s) e cria um EventSource novo. O backoff só volta ao começo depois de um
// stream que ficou de pé (`STABLE_MS`); um canal que abre e cai na hora continua
// esticando a espera. ADR-016: o push é só o sinal; quem segura a tela nesse meio
// tempo é o poll, e cada reabertura avisa (`onOpen(true)`) para o chamador refazer
// o fetch canônico e cobrir o que passou.

/** `EventSource.CLOSED` — numérico para não depender do construtor global. */
const CLOSED = 2;

/** Um stream aberto por este tempo conta como saudável e zera o backoff. */
const STABLE_MS = 30_000;

/** O Django manda um `keep-alive` nomeado a cada 20 s de stream ocioso. */
const KEEP_ALIVE_EVENT = "keep-alive";

/** Três `keep-alive` perdidos: o prazo de silêncio do canal que o vigia (`silenceMs`).
 *  É o mesmo que o BFF usa para o lado de lá (`server/utils/eventStream.ts`). */
export const SSE_SILENCE_MS = 60_000;
/** Prazo da leitura que o push e o poll pedem: acima dos 25 s em que o BFF desiste do
 *  Django. Passou disso, a conexão do dispositivo morreu calada, e a próxima lê de novo. */
export const LIVE_READ_TIMEOUT_MS = 30_000;

export interface ResilientEventSourceOptions {
  /** URL same-origin do BFF (use `ssePath`). */
  url: string;
  /** Eventos nomeados que significam "algo mudou" (além de `message`). */
  events: readonly string[];
  onEvent: (event: MessageEvent) => void;
  /** Stream de pé. `reconnected` é true a partir da segunda abertura. */
  onOpen?: (reconnected: boolean) => void;
  /** Stream caiu (o poll segura até voltar). */
  onDown?: () => void;
  /** Primeira espera. Padrão 2 s. */
  baseDelayMs?: number;
  /** Teto da espera. Padrão 60 s. */
  capMs?: number;
  /**
   * Prazo de silêncio: sem evento nem `keep-alive` por este tempo, o stream conta como
   * morto, avisa (`onDown`) e se recria. Cobre o que o navegador não vê: o Wi-Fi que
   * troca de antena ou o roteador que esquece a conexão não fecham nada, o EventSource
   * fica aberto para sempre, mudo, e a tela diz "Ao vivo" sem receber mais pedido.
   *
   * Só para canal em que `events` lista TODOS os nomes que o servidor publica: um evento
   * fora da lista prova que o stream vive e não chega aqui.
   */
  silenceMs?: number;
}

export interface ResilientEventSource {
  /** Tenta agora (aba voltou, rede voltou), sem esperar o backoff. */
  reconnectNow(): void;
  /** Encerra de vez. */
  close(): void;
}

export function openResilientEventSource(options: ResilientEventSourceOptions): ResilientEventSource {
  const baseDelayMs = options.baseDelayMs ?? 2_000;
  const capMs = options.capMs ?? 60_000;
  let source: EventSource | null = null;
  let timer: ReturnType<typeof setTimeout> | null = null;
  let attempt = 0;
  let openedAt = 0;
  let everOpened = false;
  let closed = false;
  let heardAt = 0;
  let silence: ReturnType<typeof setTimeout> | null = null;

  function clearSilence() {
    if (silence) clearTimeout(silence);
    silence = null;
  }

  /** O stream deu sinal de vida: o prazo de silêncio recomeça. */
  function heard() {
    if (!options.silenceMs) return;
    heardAt = Date.now();
    clearSilence();
    silence = setTimeout(scheduleReconnect, options.silenceMs);
  }

  /** Aberto e calado por mais tempo que um `keep-alive` com folga: o dispositivo dormiu
   *  ou trocou de rede com o stream de pé, e ele não vai avisar. */
  function isStale(): boolean {
    return Boolean(options.silenceMs && heardAt && Date.now() - heardAt >= options.silenceMs / 2);
  }

  function drop() {
    clearSilence();
    heardAt = 0;
    if (!source) return;
    source.onopen = null;
    source.onerror = null;
    source.close();
    source = null;
  }

  function scheduleReconnect() {
    drop();
    options.onDown?.();
    if (closed || timer) return;
    if (openedAt && Date.now() - openedAt >= STABLE_MS) attempt = 0;
    openedAt = 0;
    const delay = Math.min(capMs, baseDelayMs * 2 ** attempt);
    attempt += 1;
    timer = setTimeout(() => {
      timer = null;
      connect();
    }, delay);
  }

  function connect() {
    if (closed || source) return;
    let created: EventSource;
    try {
      created = new EventSource(options.url, { withCredentials: true });
    } catch {
      scheduleReconnect();
      return;
    }
    source = created;
    const onEvent = (event: Event) => {
      if (source === created) heard();
      options.onEvent(event as MessageEvent);
    };
    for (const name of ["message", ...options.events]) created.addEventListener(name, onEvent);
    created.addEventListener(KEEP_ALIVE_EVENT, () => {
      if (source === created) heard();
    });
    // O Django recusou o canal: 200 + `stream-error` e o stream fecha. Deixar o
    // navegador reconectar sozinho é o laço de 3 s; aqui vira backoff.
    created.addEventListener("stream-error", () => {
      if (source === created) scheduleReconnect();
    });
    created.onopen = () => {
      openedAt = Date.now();
      heard();
      options.onOpen?.(everOpened);
      everOpened = true;
    };
    created.onerror = () => {
      if (source !== created) return;
      // CLOSED = o navegador desistiu (status não-200 na reconexão). Fora isso,
      // ele mesmo reconecta; só avisamos que o push está fora.
      clearSilence();
      heardAt = 0;
      if (created.readyState === CLOSED) scheduleReconnect();
      else options.onDown?.();
    };
  }

  connect();

  return {
    reconnectNow() {
      if (closed) return;
      const stale = isStale();
      if (source && source.readyState !== CLOSED && !stale) return;
      if (timer) {
        clearTimeout(timer);
        timer = null;
      }
      drop();
      if (stale) options.onDown?.();
      connect();
    },
    close() {
      closed = true;
      if (timer) {
        clearTimeout(timer);
        timer = null;
      }
      drop();
    },
  };
}

/** O tempo real honesto de uma tela: "ao vivo" só com o stream de fato aberto. */
export type RealtimeState = "connecting" | "live" | "polling";

/**
 * O poll é FALLBACK em cadência calma, não um segundo canal: com o SSE vivo, o
 * tick não refaz nada (o push já refez). Ele só carrega a tela quando o stream
 * não está de pé (proxy sem streaming, 403 na conexão, rede que caiu). Até o
 * `onopen`, "conectando" ainda não é vivo: quem garante dado é o poll. Subiu do
 * PDV ao kit com a Cozinha (#5263).
 */
export function shouldPollTick(state: RealtimeState): boolean {
  return state !== "live";
}
