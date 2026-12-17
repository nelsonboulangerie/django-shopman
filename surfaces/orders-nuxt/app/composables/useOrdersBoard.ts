import { useReadMetadata } from "./useReadMetadata";
import { useOperatorResourceKey } from "./useOperatorResourceKey";
import { coalesceRefresh } from "../utils/coalesceRefresh";
import { mutationFieldErrors } from "../utils/mutationFieldErrors";
import { useOrderIntention } from "./useOrderIntention";
// Order board read-side. Single source for the live queue:
//   - useFetch the canonical two-zone projection (GET /api/v1/backstage/orders/);
//   - poll every 30s as a robust fallback (mirrors the Admin queue `every 30s`);
//   - SSE realtime: EventSource same-origin no BFF (/sse/orders → proxy do
//     /events/orders/ do Django) → refresh on push.
// Writes go through the django proxy (CSRF handled there) and reconcile via refresh.
// SSE/poll are client-only (EventSource is a browser API).
import type {
  OrderQueueResponse,
  TwoZoneQueueProjection,
} from "~/types/orders";
import {
  attentionKeyRef,
  isLateAttentionKey,
  nextStageLateAt,
  stageLateMessage,
  preorderGroups,
  situationAfterContinua,
  treatableAttentionKeys,
  zonesView,
  type PreorderGroup,
  type ZoneView,
  splitRef,
} from "~/presentation/board";
import {
  stationReadyPath,
  stationRecallPath,
  stationReprintPath,
} from "~/presentation/kitchen";
import { showTreatableOrderNotification } from "~/utils/treatableNotification";
import { useOperatorAppName } from "../../../operator-kit/app/composables/useOperatorWindowTitle";
import { windowTitle } from "../../../operator-kit/app/presentation/windowTitle";
import {
  openResilientEventSource,
  type ResilientEventSource,
} from "../../../operator-kit/app/utils/resilientEventSource";

// ── pedido tratável: som (mutável) + aviso mesmo com a aba oculta ─────────
// ⚠️ Este bloco é DECISÃO DO DONO, tomada ouvindo os candidatos lado a lado
// por cima de um ruído de salão sintetizado. Não é achismo, e não se mexe
// nele sem passar pelo mesmo teste — o que soa bem no fone não sobrevive ao
// balcão. O escolhido foi o "Bing-bong": os dois tons que dizem "atenção,
// vem informação", em quarta descendente (fá → dó).
//
// O que faz este som ser o que é:
//   · as notas se SOBREPÕEM (1,5 s e 1,9 s, separadas por 0,28 s) — quando a
//     segunda entra, a primeira ainda soa, e as duas viram acorde. Sem a
//     sobreposição isto vira melodia e perde a identidade de aviso.
//   · ataque de 22 ms: baqueta de feltro, não martelo. É o "macio".
//   · parciais 1 · 2 · 2,76 · 4 — gongo, não barra de xilofone. A parcial
//     quebrada em 2,76 é o que dá o corpo; é ela que faz soar como sino.
//   · banda 300–5000 Hz: é a resposta de um alto-falante de saguão, e é ela,
//     mais que qualquer nota, que o ouvido reconhece como "anúncio".
//
// O KDS NÃO usa isto: fica com a tríade padrão do kit, de propósito, para o
// operador distinguir "pedido tratável" de "ticket novo" só pelo ouvido.
//
// Volume 0,4: o dono pediu um terço a menos (21/09/2026) sobre o 0,6 de antes.
// O ganho é linear, então 0,6 × 2/3 = 0,4 é exatamente "33,3% mais baixo".
export const GESTOR_ALERT = {
  volume: 0.4,
  wave: "sine" as const,
  shape: "ping" as const,
  attack: 0.022,
  partials: [
    { r: 1, g: 1, d: 1 },
    { r: 2, g: 0.5, d: 0.72 },
    { r: 2.76, g: 0.34, d: 0.5 },
    { r: 4, g: 0.15, d: 0.3 },
  ],
  filters: [
    { type: "highpass" as const, freq: 300 },
    { type: "lowpass" as const, freq: 5000 },
  ],
  space: { time: 0.09, feedback: 0.28, mix: 0.3 },
  notes: [
    { f: 698.46, t: 0, d: 1.5 },
    { f: 523.25, t: 0.28, d: 1.9 },
  ],
};

export function gestorAttentionDecision(
  queue: TwoZoneQueueProjection | null,
  seenRefs: ReadonlySet<string>,
  previousSignature: string,
  serviceDay: string,
  nowMs = Date.now(),
): { signature: string; firstUnseen: string; shouldStop: boolean } {
  // Chaves, não refs: a encomenda que chega à Cozinha e o pedido que passa da meta da
  // etapa são fatos novos do mesmo pedido (`treatableAttentionKeys`).
  const refs = [...treatableAttentionKeys(queue, nowMs).keys()].sort();
  const signature = `${serviceDay}:${refs.join("|")}`;
  const noUnseen = refs.every((ref_) => seenRefs.has(ref_));
  if (signature === previousSignature) {
    return { signature, firstUnseen: "", shouldStop: noUnseen };
  }
  return {
    signature,
    firstUnseen: refs.find((ref_) => !seenRefs.has(ref_)) || "",
    shouldStop: noUnseen,
  };
}

const MAX_BROWSER_TIMEOUT_MS = 2_147_000_000;

/** Delay until the server's next operational day, independent of tablet TZ. */
export function gestorServiceDayBoundaryDelay(
  serviceDayEndsAt: string,
  serverGeneratedAt: string,
): number | null {
  const boundary = Date.parse(serviceDayEndsAt);
  const observedAt = Date.parse(serverGeneratedAt);
  if (!Number.isFinite(boundary) || !Number.isFinite(observedAt)) return null;
  // Dois timestamps do servidor: nem o timezone nem o relógio civil do tablet
  // participam do cálculo. A latência só pode atrasar a leitura por poucos ms.
  const remaining = boundary - observedAt;
  // Relógio do tablet adiantado ou resposta capturada na virada: não cria loop
  // apertado; o poll e esta retentativa buscarão o novo dia do servidor.
  if (remaining <= 0) return 30_000;
  return Math.min(remaining + 250, MAX_BROWSER_TIMEOUT_MS);
}

export const gestorAttentionStorageKey = (serviceDay: string) =>
  `gestor_seen_${serviceDay}`;

/** O dia anterior a "AAAA-MM-DD", no mesmo formato; "" quando a data não se lê. Conta
 *  em UTC de propósito: é aritmética de calendário, sem fuso do tablet no meio. */
export function previousServiceDay(serviceDay: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(serviceDay);
  if (!match) return "";
  const at = Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]) - 1);
  return Number.isFinite(at) ? new Date(at).toISOString().slice(0, 10) : "";
}

/**
 * O que já foi visto e vale para `serviceDay`: o do dia e o da véspera.
 *
 * A memória é guardada por dia, e à meia-noite a chave muda. Lendo só a do dia novo,
 * todo pedido aberto de ontem voltava a tocar o aviso às 00:00 para quem já estava
 * diante da tela (WP-G02, P1-04). `read` devolve o texto guardado na chave, ou `null`.
 */
export function gestorSeenKeys(
  read: (storageKey: string) => string | null,
  serviceDay: string,
): Set<string> {
  const seen = new Set<string>();
  const previous = previousServiceDay(serviceDay);
  for (const day of previous ? [previous, serviceDay] : [serviceDay]) {
    try {
      const value = JSON.parse(read(gestorAttentionStorageKey(day)) || "[]");
      if (Array.isArray(value)) for (const key of value) seen.add(String(key));
    } catch {
      // silêncio-deliberado: memória ilegível de um dia não apaga a do outro.
    }
  }
  return seen;
}

// O beep/mute é o do kit (mesmo do KDS), com chave própria do Gestor. O push
// O SSE só dispara o refetch; a mudança da projection para ação liberada avisa.
//
// Aqui o aviso INSISTE (`startAlert`), diferente do KDS: no KDS o operador
// está de frente para a tela; no Gestor o pedido chega enquanto a loja toca
// a vida dela, e um toque único já deixou passar pedido de cliente real.
// Quem cala é o operador: o "Visto", ou um toque/tecla na tela depois que o
// aviso já soou (presença de quem ouviu). O som tocar não cala nada.

export function useOrdersBoard() {
  const intentions = useOrderIntention();
  const config = useRuntimeConfig();
  // O título que pisca também começa pelo nome do app instalado ("Nelson · Gestor de
  // pedidos"): sem ele o Chrome prefixa "<nome> - " na barra da janela a cada troca.
  // O rótulo vem da identidade canônica; escrevê-lo aqui criava um segundo nome.
  const appName = useOperatorAppName();
  const path = "/api/v1/backstage/orders/";

  // Antes do destravamento por PIN toda leitura volta 403 `station_locked`, e o
  // board desenhava "Falha ao carregar a fila. Reconectando…" — a tela mandava
  // o operador chamar suporte de rede na abertura de todo turno, para um estado
  // que é só "você ainda não se identificou". O PDV já erguia esta bandeira na
  // leitura (`usePosTerminal`); o Gestor não erguia em lugar nenhum, e por isso
  // o `locked` do kit nunca sabia o que o servidor acabou de dizer.
  const { flagIfStationLocked } = useStationLock();

  // Fetch the canonical queue after session hydration, avoiding duplicate rendering of the full board.
  const {
    data,
    pending,
    error,
    refresh: fetchQueue,
  } = useFetch<OrderQueueResponse>(path, {
    key: useOperatorResourceKey("orders-queue"),
    dedupe: "defer",
    server: false,
    // Sessão expirou no meio do turno → o poll passa a 401/403. Reabre o gate de
    // operador (re-fetch da sessão) em vez de deixar "reconectando…" para sempre.
    onResponseError: operatorSessionOnError,
  });

  const refresh = coalesceRefresh(() => fetchQueue());

  watch(
    error,
    (value) => {
      if (value) flagIfStationLocked(value);
    },
    { immediate: true },
  );

  const readMetadata = useReadMetadata(data, error);
  const lastConfirmed = shallowRef<TwoZoneQueueProjection | null>(
    data.value?.queue ?? null,
  );
  watch(
    [data, error],
    ([value, failure]) => {
      if (value?.queue && !failure) lastConfirmed.value = value.queue;
    },
    { flush: "sync" },
  );
  const queue = computed<TwoZoneQueueProjection | null>(
    () => data.value?.queue ?? (error.value ? lastConfirmed.value : null),
  );
  const zones = computed<ZoneView[]>(() =>
    queue.value ? zonesView(queue.value) : [],
  );
  const totalCount = computed(() => queue.value?.total_count ?? 0);
  // Encomendas confirmadas para datas futuras, agrupadas pela data combinada.
  const preorders = computed<PreorderGroup[]>(() =>
    queue.value ? preorderGroups(queue.value) : [],
  );
  // Maquininhas na rua: o painel responde "onde está" sem abrir card.
  const equipmentAvailable = computed(
    () => queue.value?.equipment_available ?? [],
  );
  const equipmentOut = computed(() => queue.value?.equipment_out ?? []);
  // Os motivos de recusar: a lista única do backend, a mesma do detalhe.
  const cancelReasons = computed(() => queue.value?.cancel_reasons ?? []);
  // A impressora desta estação — a DANFE da sacola sai por ela (useDanfePrint).
  const deviceAgent = computed(() => data.value?.device_agent ?? null);

  // Realtime + polling (client only). `realtime` diz honestamente ao operador se o board
  // recebe pushes ao vivo (SSE aberto) ou caiu no poll de 30s — a bolinha "ao vivo" só
  // acende quando genuinamente vivo ([[feedback_transparent_timeouts]], [[feedback_no_overpromise_tracking]]).
  const realtime = ref<"connecting" | "live" | "polling">("polling");
  let pollTimer: ReturnType<typeof setInterval> | null = null;
  let source: ResilientEventSource | null = null;

  // O beep/mute é o do kit (mesmo do KDS), com chave própria do Gestor, mas a
  // VOZ é do Gestor (ver GESTOR_ALERT acima). Aqui o aviso INSISTE
  // (`startAlert`), diferente do KDS: no KDS o operador está de frente para a
  // tela; no Gestor o pedido chega enquanto a loja toca a vida dela, e um
  // toque único já deixou passar pedido de cliente real. Quem cala é o gesto
  // do operador (ver `acknowledgeOnGesture`), nunca a própria reprodução.
  const {
    soundOn,
    soundBlocked,
    alerting,
    playbackCount,
    toggleSound: toggleAlertSound,
    activateSound,
    startAlert,
    stopAlert,
  } = useAlertSound("gestor_sound", GESTOR_ALERT);

  let attentionReady = false;
  let lastAttentionSignature = "";
  const attentionPending = ref(false);
  // O pedido que fez o aviso tocar, para o aviso dizer qual é (não só "pedido novo").
  const attentionRef = ref("");
  let pendingAttentionRefs = new Set<string>();
  let pendingAttentionDay = "";
  // O aviso pendente já chegou ao alto-falante ao menos uma vez?
  let pendingAttentionHeard = false;

  function seenTreatableRefs(day: string): Set<string> {
    if (!import.meta.client) return new Set();
    try {
      const seen = gestorSeenKeys((key) => localStorage.getItem(key), day);
      // A véspera passa para o dia novo na primeira leitura: sem isso, o pedido visto
      // anteontem e ainda aberto voltaria a tocar na segunda virada.
      if (seen.size && localStorage.getItem(gestorAttentionStorageKey(day)) === null)
        localStorage.setItem(
          gestorAttentionStorageKey(day),
          JSON.stringify([...seen].slice(-500)),
        );
      return seen;
    } catch {
      return new Set();
    }
  }

  function rememberPendingTreatableRefs() {
    // Só roda a partir de evento do browser (Visto, gesto, reprodução); o
    // storage já é protegido pelo try/catch abaixo.
    const day = pendingAttentionDay;
    if (!day) return;
    const seen = seenTreatableRefs(day);
    for (const ref_ of pendingAttentionRefs) seen.add(ref_);
    try {
      localStorage.setItem(
        gestorAttentionStorageKey(day),
        JSON.stringify([...seen].slice(-500)),
      );
    } catch {
      // silêncio-deliberado: sem storage, a assinatura ainda impede repetição nesta montagem.
    }
    pendingAttentionRefs = new Set();
    pendingAttentionDay = "";
    pendingAttentionHeard = false;
    attentionPending.value = false;
    stopAlert();
    stopTitleAlert();
  }

  function acknowledgeAttention() {
    rememberPendingTreatableRefs();
  }

  async function activateAttentionSound() {
    await activateSound();
  }

  function toggleSound() {
    toggleAlertSound();
    // O mesmo gesto que liga o som pode pedir a permissão da notificação local.
    // A assinatura Web Push continua sendo uma ação própria e explícita.
    if (
      soundOn.value &&
      typeof window !== "undefined" &&
      "Notification" in window &&
      Notification.permission === "default"
    ) {
      void Notification.requestPermission().catch(() => {
        // silêncio-deliberado: som e título continuam mesmo se o prompt falhar
      });
    }
  }

  // Título piscando enquanto a aba está oculta — restaurado ao voltar (o
  // listener de visibilitychange abaixo chama stopTitleAlert).
  let titleTimer: ReturnType<typeof setInterval> | null = null;
  let baseTitle = "";
  function stopTitleAlert() {
    if (!titleTimer) return;
    clearInterval(titleTimer);
    titleTimer = null;
    document.title = baseTitle;
  }
  function startTitleAlert(ref_: string) {
    if (titleTimer) return;
    baseTitle = document.title;
    let flip = false;
    titleTimer = setInterval(() => {
      flip = !flip;
      document.title = flip
        ? windowTitle(appName, `● Pedido para tratar${ref_ ? ` ${ref_}` : ""}`)
        : baseTitle;
    }, 1_500);
  }

  function announceTreatableOrder(ref_: string, body?: string) {
    startAlert();
    if (document.visibilityState !== "visible") {
      startTitleAlert(ref_);
      const worker =
        "serviceWorker" in navigator ? navigator.serviceWorker : undefined;
      const location = window.location;
      void showTreatableOrderNotification(ref_, {
        permission:
          "Notification" in window ? Notification.permission : "denied",
        serviceWorker: worker,
        actionUrl: location
          ? `${location.pathname || "/"}${location.search || ""}${location.hash || ""}`
          : "/",
        body,
      });
    }
  }

  // O relógio do atraso é o do servidor, o mesmo da Fila (`useNowTick` ancorado no
  // `generated_at`): o tablet adiantado não toca antes da meta que a tela mostra.
  // Conta da leitura pelo relógio monotônico, como o `useNowTick`: o acerto do relógio
  // civil do tablet no meio do turno não adianta nem atrasa o toque.
  let serverAnchor: { server: number; monotonic: number } | null = null;
  watch(
    () => data.value?.generated_at,
    (at) => {
      const server = Date.parse(at || "");
      serverAnchor = Number.isFinite(server)
        ? { server, monotonic: performance.now() }
        : null;
    },
    { immediate: true },
  );
  const serverNowMs = () =>
    serverAnchor
      ? serverAnchor.server + (performance.now() - serverAnchor.monotonic)
      : Date.now();

  function evaluateTreatableAttention() {
    if (!attentionReady) return;
    const day = queue.value?.service_day || "";
    if (!day) return;
    const now = serverNowMs();
    const decision = gestorAttentionDecision(
      queue.value,
      seenTreatableRefs(day),
      lastAttentionSignature,
      day,
      now,
    );
    lastAttentionSignature = decision.signature;
    if (decision.shouldStop) {
      pendingAttentionRefs = new Set();
      pendingAttentionDay = "";
      pendingAttentionHeard = false;
      attentionPending.value = false;
      stopAlert();
      stopTitleAlert();
    }
    if (decision.firstUnseen) {
      const seen = seenTreatableRefs(day);
      pendingAttentionRefs = new Set(
        [...treatableAttentionKeys(queue.value, now).keys()].filter(
          (key) => !seen.has(key),
        ),
      );
      pendingAttentionDay = day;
      pendingAttentionHeard = false;
      attentionPending.value = pendingAttentionRefs.size > 0;
      const ref_ = attentionKeyRef(decision.firstUnseen);
      attentionRef.value = ref_;
      const late = isLateAttentionKey(decision.firstUnseen)
        ? zones.value.flatMap((zone) => zone.cards).find((card) => card.ref === ref_)
        : undefined;
      announceTreatableOrder(ref_, late ? stageLateMessage(late) : undefined);
    }
    scheduleStageLate();
  }

  // O pedido parado passa da meta sem nenhuma leitura nova chegar: a régua roda de
  // novo no instante em que o próximo cartão passa da meta (DEV-2026-1383).
  let stageLateTimer: ReturnType<typeof setTimeout> | null = null;
  function scheduleStageLate() {
    if (stageLateTimer) clearTimeout(stageLateTimer);
    stageLateTimer = null;
    if (!attentionReady) return;
    const now = serverNowMs();
    const at = nextStageLateAt(queue.value, now);
    if (at !== null)
      stageLateTimer = setTimeout(
        evaluateTreatableAttention,
        Math.min(at - now + 250, MAX_BROWSER_TIMEOUT_MS),
      );
  }

  // Reprodução real é recibo de que o som SAIU, não de que alguém ouviu. Antes
  // ela marcava o pedido como visto e parava o aviso: o primeiro bipe calava a
  // repetição e o título piscando, e o pedido novo soava UMA vez só. Agora ela
  // só habilita o gesto a reconhecer; tentar tocar com autoplay bloqueado
  // continua não valendo como recibo.
  watch(playbackCount, (count, previous) => {
    if (count > previous && attentionPending.value)
      pendingAttentionHeard = true;
  });

  // Toque/tecla na tela depois de o aviso ter soado = o operador está ali e
  // ouviu. O gesto que destrava o autoplay não conta (ainda não soou): ele faz
  // o kit tocar, e o próximo gesto (ou o Visto) reconhece.
  const acknowledgeOnGesture = () => {
    if (attentionPending.value && pendingAttentionHeard)
      rememberPendingTreatableRefs();
  };

  // Uma única régua para SSE, poll, retorno da aba e primeira abertura. Assim
  // a encomenda que virou tratável com a tela fechada não depende de ter havido
  // um evento SSE exatamente depois que o browser conectou.
  let serviceDayTimer: ReturnType<typeof setTimeout> | null = null;
  let serviceDayClockReady = false;
  function scheduleServiceDayRefresh() {
    if (serviceDayTimer) clearTimeout(serviceDayTimer);
    serviceDayTimer = null;
    // Só é habilitado em onMounted, portanto nunca agenda no SSR.
    if (!serviceDayClockReady) return;
    const delay = gestorServiceDayBoundaryDelay(
      queue.value?.service_day_ends_at || "",
      data.value?.generated_at || "",
    );
    if (delay == null) return;
    serviceDayTimer = setTimeout(() => {
      serviceDayTimer = null;
      void Promise.resolve(refresh()).finally(scheduleServiceDayRefresh);
    }, delay);
  }
  watch(
    queue,
    () => {
      evaluateTreatableAttention();
      scheduleServiceDayRefresh();
    },
    { flush: "post" },
  );

  function connectSse() {
    if (source) return;
    // Same-origin sempre: o BFF (server/routes/sse/orders.ts) faz streaming do
    // eventstream do Django, em dev e em prod — nada de gate por origem.
    // SSE é somente um sinal. A atenção nasce do watch da projection
    // canônica, compartilhado com poll/primeira abertura.
    let attentionRefresh: Promise<void> | null = null;
    let attentionQueued = false;
    const onPush = () => {
      attentionQueued = true;
      if (attentionRefresh) return;
      attentionRefresh = (async () => {
        do {
          attentionQueued = false;
          await refresh();
        } while (attentionQueued);
      })()
        .catch(() => {}) // silêncio-deliberado: o refresh do useFetch não lança; a falha aparece em "Falha ao atualizar os pedidos"
        .finally(() => {
          attentionRefresh = null;
          // Evento chegado na última microjanela não fica órfão.
          if (attentionQueued) onPush();
        });
    };
    realtime.value = "connecting";
    // O stream se recria sozinho depois do 502 de deploy (o EventSource cru
    // ficaria CLOSED e o board, só no poll de 30 s, até alguém recarregar).
    source = openResilientEventSource({
      url: ssePath("/sse/orders", config.app.baseURL),
      events: ["backstage-orders-update"],
      onEvent: onPush,
      onOpen: () => {
        realtime.value = "live";
        refresh();
      },
      onDown: () => {
        realtime.value = "polling";
      },
    });
  }

  // SSE conecta só depois do primeiro fetch do board (sessão/canal prontos):
  // conectar antes disparava um 400 no /sse/orders a cada load.
  let stopWaitingForRead: (() => void) | undefined;
  function connectWhenReady() {
    if (source) return;
    if (!pending.value && !error.value) {
      connectSse();
      return;
    }
    stopWaitingForRead?.();
    stopWaitingForRead = watch([pending, error], ([p, e]) => {
      if (p || e) return;
      stopWaitingForRead?.();
      stopWaitingForRead = undefined;
      connectSse();
    });
  }

  const onVisible = () => {
    if (document.visibilityState !== "visible") return;
    stopTitleAlert(); // o operador voltou — o título para de gritar
    refresh();
    source?.reconnectNow();
  };
  onMounted(() => {
    attentionReady = true;
    serviceDayClockReady = true;
    evaluateTreatableAttention();
    scheduleServiceDayRefresh();
    pollTimer = setInterval(() => refresh(), 30_000);
    connectWhenReady();
    // Voltou à aba / reconectou: refetch imediato (o poll de 30s é longo demais
    // para um pedido iFood novo esperar quando o tablet acabou de acordar).
    document.addEventListener("visibilitychange", onVisible);
    window.addEventListener("online", onVisible);
    window.addEventListener("pointerdown", acknowledgeOnGesture);
    window.addEventListener("keydown", acknowledgeOnGesture);
  });
  onBeforeUnmount(() => {
    stopWaitingForRead?.();
    if (pollTimer) clearInterval(pollTimer);
    if (serviceDayTimer) clearTimeout(serviceDayTimer);
    // O atraso agendado não toca depois que a tela sai.
    attentionReady = false;
    if (stageLateTimer) clearTimeout(stageLateTimer);
    if (source) {
      source.close();
      source = null;
    }
    stopTitleAlert();
    document.removeEventListener("visibilitychange", onVisible);
    window.removeEventListener("online", onVisible);
    window.removeEventListener("pointerdown", acknowledgeOnGesture);
    window.removeEventListener("keydown", acknowledgeOnGesture);
  });

  // ── write-side: per-ref in-flight guard + reconcile ──────────────────────
  // Order actions move a card across zones, so an optimistic local move is fragile;
  // instead we mark the ref busy (disables its buttons), POST, then refresh to the
  // server truth. Local + fast, so the refresh feels instant.
  const busy = ref<Set<string>>(new Set());
  const isBusy = (ref_: string) => busy.value.has(ref_);

  // Per-ref action error: the backend's specific, operator-facing reason
  // (e.g. "Pagamento ainda não foi confirmado…"). Kept inline on the card/row —
  // a toast is transient and easy to miss; this persists until dismissed, the
  // next attempt, or a refresh that drops the card.
  const actionErrors = ref<Map<string, string>>(new Map());
  const actionError = (ref_: string) => actionErrors.value.get(ref_) ?? "";
  function setActionError(ref_: string, message: string) {
    const next = new Map(actionErrors.value);
    next.set(ref_, message);
    actionErrors.value = next;
  }
  function clearActionError(ref_: string) {
    actionErrorFields.delete(ref_);
    if (!actionErrors.value.has(ref_)) return;
    const next = new Map(actionErrors.value);
    next.delete(ref_);
    actionErrors.value = next;
  }
  // O campo que a recusa do servidor apontou (`field` do dialeto `{detail, field,
  // errors}`), para o gesto que mora num diálogo marcar o próprio campo (WP-G06). Lido
  // logo depois da falha, por quem abriu o diálogo; some com o erro.
  const actionErrorFields = new Map<string, string>();
  const actionErrorField = (ref_: string) => actionErrorFields.get(ref_) ?? "";
  // A falha diz em que pé o pedido ficou e QUAL gesto não chegou (F8 do laudo do
  // Gestor; frase do dono, 09/10/2026): "K42 continua novo: o Aceitar não chegou.
  // Tente de novo." O pedido vai pelo CÓDIGO que o cartão mostra ("K42"), não pela
  // referência inteira ("WEB-261118-K42"): é o nome pelo qual quem opera o conhece
  // (auditoria da prévia do WP-G06, 18/11/2026). A situação e o nome do botão vêm da
  // projeção.
  function failureMessage(ref_: string, action: string): string {
    const card = [
      ...zones.value.flatMap((zone) => zone.cards),
      ...(queue.value?.preorders ?? []),
    ].find((item) => item.ref === ref_);
    const label = card?.actions
      ?.find((item) => item.ref === action)
      ?.label?.trim();
    const situation = situationAfterContinua(card?.status_label);
    if (!label) return "O pedido não foi atualizado. Tente de novo.";
    return card?.ref && situation
      ? `${splitRef(card.ref).code} continua ${situation}: o ${label} não chegou. Tente de novo.`
      : `O ${label} não chegou. Tente de novo.`;
  }

  // ``send``: o gesto fala com outro endpoint que não o do pedido (o "Pronto" da
  // estação sem tela e o "Voltar para…" da Cozinha), com a mesma trava por pedido,
  // o mesmo erro no cartão e a mesma releitura.
  async function act(
    ref_: string,
    action: string,
    body?: Record<string, unknown>,
    send?: () => Promise<unknown>,
  ): Promise<boolean> {
    if (busy.value.has(ref_)) return false;
    if (error.value) {
      setActionError(
        ref_,
        "A leitura está desatualizada. Atualize o painel antes de confirmar.",
      );
      return false;
    }
    clearActionError(ref_); // a fresh attempt clears the previous reason
    busy.value = new Set(busy.value).add(ref_);
    try {
      if (send) await send();
      else if (
        [
          "confirm",
          "advance",
          "reject",
          "cancel",
          "notes",
          "assign",
          "unassign",
          "equipment-back",
          "courier-back",
          "comment",
          "settle-delivery-cash",
          "undo-handoff",
          "undo-ready",
          "volumes",
          "ifood-accept-retry",
        ].includes(action)
      ) {
        const card = [
          ...zones.value.flatMap((zone) => zone.cards),
          ...(queue.value?.preorders ?? []),
        ].find((item) => item.ref === ref_);
        const equipment = queue.value?.equipment_out?.find(
          (item) => item.order_ref === ref_,
        );
        await intentions.execute(
          ref_,
          action,
          (card?.actions ?? equipment?.actions)?.find(
            (item) => item.ref === action,
          ),
          body ?? {},
        );
      } else {
        await $fetch(
          `/api/v1/backstage/orders/${encodeURIComponent(ref_)}/${action}/`,
          {
            method: "POST",
            body: body ?? {},
          },
        );
      }
      try {
        await refresh();
      } catch {
        setActionError(
          ref_,
          "Ação confirmada. A leitura atualizada falhou; atualize antes da próxima ação.",
        );
      }
      if (error.value)
        setActionError(
          ref_,
          "Ação confirmada. A leitura atualizada falhou; atualize antes da próxima ação.",
        );
      return true;
    } catch (error) {
      // 409 = o pedido mudou de estado antes da ação chegar (ex.: a confirmação
      // otimista confirmou enquanto o operador recusava). Mensagem honesta, sem
      // fingir que a ação "falhou por bug".
      const conflict = httpError(error).status === 409;
      const message = conflict
        ? httpErrorMessage(
            error,
            "O pedido mudou de estado antes da ação chegar.",
          ) + " Atualizamos o painel: confira o pedido antes de tentar de novo."
        : httpErrorMessage(error, failureMessage(ref_, action));
      // Um lugar só: o aviso no cartão (ou na linha), que fica até a próxima tentativa.
      // O toast repetia a mesma frase ao mesmo tempo (laudo do Gestor, P1-6).
      setActionError(ref_, message);
      const field = Object.keys(mutationFieldErrors(error))[0];
      if (field) actionErrorFields.set(ref_, field);
      // Refetch canônico: o estado no servidor pode ter mudado (é justamente o
      // caso do 409) — o painel precisa mostrar a verdade, não a foto velha.
      await refresh();
      return false;
    } finally {
      const next = new Set(busy.value);
      next.delete(ref_);
      busy.value = next;
    }
  }

  const confirm = (ref_: string) => act(ref_, "confirm");
  // O "Dispensar" do lembrete de chamar o entregador: vale para todos os dispositivos.
  const dismissCourierReminder = (ref_: string) =>
    act(ref_, "courier-reminder-dismiss");
  // A Cozinha no cartão (SUITE-UX §15): o "Pronto" da estação que só recebe papel
  // e o ticket que volta à cozinha. Os endpoints são os da Saída da Cozinha.
  const markStationReady = (
    ref_: string,
    orderPk: number,
    stationRef: string,
  ) =>
    act(ref_, "station-ready", undefined, () =>
      $fetch<unknown>(stationReadyPath(orderPk, stationRef), {
        method: "POST",
      }),
    );
  // O papel da estação sem tela que não saiu (ou não se sabe): vai de novo à
  // impressora. A leitura seguinte mostra a cópia nova na fila.
  const reprintStation = (ref_: string, orderPk: number, stationRef: string) =>
    act(ref_, "station-reprint", undefined, () =>
      $fetch<unknown>(stationReprintPath(orderPk, stationRef), {
        method: "POST",
      }),
    );
  const recallStation = (ref_: string, ticketPk: number) =>
    act(ref_, "station-recall", undefined, () =>
      $fetch<unknown>(stationRecallPath(ticketPk), { method: "POST" }),
    );
  // ``change_out``: troco que o entregador leva da gaveta no despacho (reais);
  // só quando a tela perguntou. O servidor exige o valor quando o pedido pede troco.
  // ``tripRef``: sai na MESMA saída de outro pedido (mesmo entregador, mesma maquininha).
  const advance = (
    ref_: string,
    changeOut?: string,
    equipment?: string[],
    tripRef?: string,
  ) => {
    const body: Record<string, unknown> = {};
    if (changeOut !== undefined) body.change_out = changeOut;
    if (equipment && equipment.length) body.equipment = equipment;
    if (tripRef) body.trip_ref = tripRef;
    return act(ref_, "advance", Object.keys(body).length ? body : undefined);
  };
  // Desfazer o que ainda está na janela: a saída tocada (Entregar/Despachar) ou
  // o pronto que veio sozinho da Cozinha. O servidor só aceita dentro do prazo.
  const undoHandoff = (ref_: string) => act(ref_, "undo-handoff");
  const undoReady = (ref_: string) => act(ref_, "undo-ready");
  // O aceite que não chegou ao iFood: o servidor põe o ``confirm`` para sair agora.
  const retryIFoodAccept = (ref_: string) => act(ref_, "ifood-accept-retry");
  // A maquininha voltou com o entregador (pedido que a levou no despacho).
  const equipmentBack = (ref_: string) => act(ref_, "equipment-back");
  // "Entregador voltou": fecha a saída inteira (entrega, dinheiro, troco e maquininha).
  const courierBack = (ref_: string) => act(ref_, "courier-back");
  // Recusar: a chave da lista única de motivos (`reason_key`, em qualquer canal; no
  // iFood o código dele sai da chave, no servidor) e a observação interna.
  const reject = (ref_: string, choice: { reasonKey: string; internalNote: string }) =>
    act(ref_, "reject", { reason_key: choice.reasonKey, internal_note: choice.internalNote });
  // ``change_back``: o troco que voltou com o entregador (reais, zero vale);
  // obrigatório no servidor quando saiu troco no despacho.
  const settleCash = (
    ref_: string,
    amount: string,
    changeBack?: string,
    equipmentBack?: boolean,
    baseRevision?: string,
  ) =>
    act(ref_, "settle-delivery-cash", {
      amount,
      ...(changeBack === undefined ? {} : { change_back: changeBack }),
      ...(equipmentBack ? { equipment_back: true } : {}),
      ...(baseRevision ? { base_revision: baseRevision } : {}),
    });

  const assign = (ref_: string) => act(ref_, "assign");
  // Volumes declarados por quem embalou (0 apaga a declaração). ``surface`` diz de onde:
  // o ⋯ do cartão ("orders") ou a coluna/posto Saída ("exit"); o evento guarda as duas.
  const declareVolumes = (
    ref_: string,
    volumes: number,
    surface: "orders" | "exit" = "orders",
  ) => act(ref_, "volumes", { volumes, surface });
  const unassign = (ref_: string) => act(ref_, "unassign");

  // Bulk action over many refs: fire all POSTs, capture per-ref failures inline,
  // then refresh once (not per order). Returns how many failed.
  async function actMany(refs: string[], action: string): Promise<number> {
    const targets = refs.filter((r) => !busy.value.has(r));
    if (!targets.length) return 0;
    busy.value = new Set([...busy.value, ...targets]);
    targets.forEach((r) => clearActionError(r));
    let failures = 0;
    await Promise.all(
      targets.map(async (r) => {
        try {
          const card = [
            ...zones.value.flatMap((zone) => zone.cards),
            ...(queue.value?.preorders ?? []),
          ].find((item) => item.ref === r);
          await intentions.execute(
            r,
            action,
            card?.actions?.find((item) => item.ref === action),
            {},
          );
        } catch (error) {
          failures += 1;
          setActionError(r, httpErrorMessage(error, failureMessage(r, action)));
        }
      }),
    );
    const next = new Set(busy.value);
    targets.forEach((r) => next.delete(r));
    busy.value = next;
    await refresh();
    if (failures)
      useSonner.error(
        failures === 1
          ? "1 pedido ficou como estava. O cartão diz por quê."
          : `${failures} pedidos ficaram como estavam. Cada cartão diz por quê.`,
      );
    return failures;
  }
  const confirmMany = (refs: string[]) => actMany(refs, "confirm");
  const advanceMany = (refs: string[]) => actMany(refs, "advance");

  return {
    readMetadata,
    queue,
    zones,
    totalCount,
    deviceAgent,
    preorders,
    realtime,
    pending,
    error,
    refresh,
    isBusy,
    actionError,
    actionErrorField,
    clearActionError,
    confirm,
    advance,
    reject,
    settleCash,
    equipmentBack,
    courierBack,
    equipmentOut,
    equipmentAvailable,
    cancelReasons,
    assign,
    unassign,
    declareVolumes,
    confirmMany,
    advanceMany,
    undoHandoff,
    undoReady,
    dismissCourierReminder,
    retryIFoodAccept,
    markStationReady,
    reprintStation,
    recallStation,
    soundOn,
    soundBlocked,
    alerting,
    attentionPending,
    attentionRef,
    toggleSound,
    activateAttentionSound,
    acknowledgeAttention,
  };
}
