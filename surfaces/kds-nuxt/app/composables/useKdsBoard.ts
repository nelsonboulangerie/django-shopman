// KDS board read-side (Arc 2). Single source for a station's board:
//   - useFetch the canonical projection (GET /api/v1/backstage/kds/<ref>/);
//   - poll every 15s only while the SSE is down (`shouldPollTick`, o mesmo do PDV) or
//     the last read failed;
//     com ele vivo, o relógio do card anda na tela e as viradas de tempo releem;
//   - SSE realtime: EventSource same-origin no BFF (/sse/kds/<ref> → proxy do
//     eventstream do Django) → refresh on push, and the fanfare while a ticket
//     nobody at the station has seen yet is on the board.
// SSE/poll/beep are client-only (EventSource + Web Audio are browser APIs).
//
// O "Visto" é da ESTAÇÃO, no servidor (K20, prévia v4 nota 3): o ticket chega com
// `seen`, e quem dá Visto numa tela cala as outras telas da mesma estação. O quadro
// é sempre o de hoje (a prévia de outra data foi para a Produção/Encomendas).
// Densidade e som também são da estação (nota 1): o cadastro guarda, e os Ajustes
// gravam lá (`useKdsStationSettings`).
import type { KDSBoardProjection, KDSBoardResponse, KDSTicketProjection } from "~/types/kds";
import { boardAt, boardTurned, boardView, hasChanges, KDS_UNDO_WINDOW_MS, type KDSBoardView } from "~/presentation/board";
import { useNowTick } from "../../../operator-kit/app/composables/useNowTick";
import {
  openResilientEventSource,
  shouldPollTick,
  SSE_SILENCE_MS,
  type RealtimeState,
  type ResilientEventSource,
} from "../../../operator-kit/app/utils/resilientEventSource";
import { ssePath } from "../../../operator-kit/app/utils/ssePath";
import { deviceDay, readAnnounced, rememberAnnounced } from "../../../operator-kit/app/utils/announcedFacts";

/** A memória, neste dispositivo, dos avisos da Cozinha já ouvidos (a do kit). A
 *  identidade do aviso leva o pk do ticket, único entre estações. */
const ANNOUNCED_SCOPE = "kds";

/**
 * O aviso de ticket novo do KDS — a FANFARRA.
 *
 * ⚠️ Escolhido pelo dono ouvindo os candidatos por cima de um ruído de salão
 * sintetizado, junto com o do Gestor. Não é achismo, e não se mexe sem passar
 * pelo mesmo teste: o que soa bem no fone não sobrevive ao balcão.
 *
 * A VOZ é a da casa (`HOUSE_VOICE`, herdada do kit): gongo macio, ataque de
 * feltro, banda de saguão. É a mesma do Gestor de propósito — as telas do
 * operador têm de soar como a mesma casa.
 *
 * O que muda é a FIGURA, e a figura é a mensagem. O Gestor DESCE (fá → dó:
 * "atenção, vem informação"). A cozinha COMEMORA: três notas correndo para
 * cima e um acorde de dó aberto em três oitavas. Assim dá para saber de que
 * tela veio o som sem olhar para nenhuma das duas.
 *
 * Os pesos por nota (`g`) não são enfeite: as três primeiras entram em
 * crescendo (0,55 → 0,7 → 0,85) e o acorde chega inteiro. É o crescendo que
 * faz isto ser fanfarra em vez de escala.
 *
 * ⚠️ Dura ~2,3 s, e ticket novo chega em RAJADA numa manhã cheia. Se a cozinha
 * achar longo, o ajuste é encurtar as durações do acorde final — não trocar a
 * figura.
 */
export const KDS_ALERT = {
  notes: [
    { f: 783.99, t: 0, d: 0.4, g: 0.55 },
    { f: 1046.5, t: 0.11, d: 0.4, g: 0.7 },
    { f: 1318.51, t: 0.22, d: 0.4, g: 0.85 },
    { f: 1046.5, t: 0.34, d: 2.0 },
    { f: 1567.98, t: 0.34, d: 1.9, g: 0.6 },
    { f: 2093, t: 0.34, d: 1.7, g: 0.35 },
  ],
};

/**
 * O aviso de MUDANÇA no que já estava na cozinha (dono, 10/10/2026: "com alarde, a
 * cada mudança"). Não é figura nova: é a do Gestor, a que o dono escolheu para
 * "atenção, vem informação" (fá → dó, descendo), na voz da casa. A fanfarra sobe e
 * comemora pedido novo; esta desce e pede atenção, então dá para saber pelo ouvido
 * se entrou trabalho ou se algo mudou. Curta (~2 s) e insiste como o pedido novo,
 * até alguém dar a ciência no card.
 */
export const KDS_CHANGE_ALERT = {
  notes: [
    { f: 698.46, t: 0, d: 1.5 },
    { f: 523.25, t: 0.28, d: 1.9 },
  ],
};

/** As mudanças que TOCAM. A troca de nome (comanda paga, renomeada, transferida:
 *  "Era a comanda X") é só aviso visual, sem som (dono, 10/10/2026): o card mostra até
 *  a ciência, mas não dispara o toque nem a repetição. */
export function soundingChanges(card: Pick<KDSTicketProjection, "changes">): number {
  return (card.changes ?? []).filter((change) => change.kind !== "moved").length;
}

/** Os pedidos novos que pedem atenção agora: ticket aberto que ninguém da estação
 *  viu (`seen` vem do servidor). O que mudou e toca, toca o aviso de mudança, não este. */
export function kdsAttentionIds(current: KDSBoardView): string[] {
  return current.cards
    .filter((card) => !card.seen && !soundingChanges(card) && !current.finishingPks.has(card.pk))
    .map((card) => `active:${card.pk}`)
    .sort();
}

/** O conteúdo das mudanças que tocam, curto: a contagem e o que elas dizem. Só a
 *  contagem calava a SEGUNDA observação no mesmo ticket depois da ciência da primeira,
 *  porque o id repetia e já estava na memória do dispositivo (DEV-2026-1562). */
export function changesFingerprint(card: Pick<KDSTicketProjection, "changes">): string {
  const sounding = (card.changes ?? []).filter((change) => change.kind !== "moved");
  // Por unidade UTF-16, não por caractere: o `for..of` entrega o emoji inteiro e o
  // `charCodeAt(0)` só lia a metade alta, igual para 🧄 e 🧅 (DEV-2026-1564).
  const text = sounding.map((change) => `${change.kind}=${change.text}`).join("|");
  let hash = 5381;
  for (let index = 0; index < text.length; index++) {
    hash = ((hash * 33) ^ text.charCodeAt(index)) >>> 0;
  }
  return `${sounding.length}.${hash.toString(36)}`;
}

/** As mudanças sem ciência na tela: cada uma tem identidade própria (o card, os
 *  cancelados que ela resume e o que ela diz), para que uma mudança NOVA no mesmo card
 *  toque de novo. */
export function kdsChangeIds(current: KDSBoardView): string[] {
  return [
    ...current.cards
      .filter((card) => soundingChanges(card) > 0)
      .map((card) => `change:${card.pk}:${card.change_ticket_pks.join(".")}:${changesFingerprint(card)}`),
    ...current.cancelled.map((card) => `cancelled:${card.pk}`),
  ].sort();
}

/** A mesma régua do pedido novo, para as mudanças: toca o que ainda não anunciou,
 *  cala quando não sobra nenhuma sem ciência. */
export function kdsChangeDecision(
  current: KDSBoardView,
  announced: ReadonlySet<string>,
): { signature: string; shouldAlert: boolean; shouldStop: boolean } {
  return announcedDecision(kdsChangeIds(current), announced);
}

/** Tocar ou calar. Toca quando aparece um aviso que este dispositivo ainda não anunciou;
 *  cala quando não sobra nenhum (alguém deu Visto aqui, em outra tela da estação, ou
 *  iniciou o ticket).
 *
 *  `announced` é TUDO o que este dispositivo já anunciou (a memória do kit, que
 *  sobrevive à recarga), não só a leitura anterior: com a leitura anterior, o ticket que
 *  saía da conta por um instante (a mudança no card, depois a ciência dela) e voltava
 *  tocava a fanfarra de novo, e cada recarga da tela recomeçava o ciclo (DEV-2026-1555). */
export function kdsAttentionDecision(
  current: KDSBoardView,
  announced: ReadonlySet<string>,
): { signature: string; shouldAlert: boolean; shouldStop: boolean } {
  return announcedDecision(kdsAttentionIds(current), announced);
}

function announcedDecision(
  ids: string[],
  announced: ReadonlySet<string>,
): { signature: string; shouldAlert: boolean; shouldStop: boolean } {
  return {
    signature: ids.join("|"),
    shouldAlert: ids.some((id) => !announced.has(id)),
    shouldStop: ids.length === 0,
  };
}

/** Prazo de cada escrita da estação. O BFF desiste do Django em 25 s e responde; passou
 *  disso, a resposta não vem mais. */
export const KDS_WRITE_TIMEOUT_MS = 30_000;

export function useKdsBoard(stationRef: string) {
  const config = useRuntimeConfig();
  const path = `/api/v1/backstage/kds/${encodeURIComponent(stationRef)}/`;

  // useFetch (not useAsyncData) so the SSR payload transfers reliably (POS gotcha).
  const { data, pending, error, refresh } = useFetch<KDSBoardResponse>(path, {
    key: `kds-board-${stationRef}`,
    server: true,
    // O write-side é otimista e MUTA o board por dentro (status do ticket, splice
    // de listas). No Nuxt 4 o `data` do useFetch é raso por padrão: a mutação não
    // re-renderizava, e o toque só aparecia na reconciliação, ~500 ms depois.
    deep: true,
    // Sessão expirou no meio do turno → o poll passa a 401/403. Reabre o gate de
    // operador (re-fetch da sessão) em vez de deixar "reconectando…" para sempre.
    onResponseError: operatorSessionOnError,
  });

  // A estação sumiu do cadastro (reseed, renomeada, desativada no Admin): o Django
  // responde 404. Não é "sem conexão" — tentar de novo não traz a estação de volta,
  // e o board em cache seria de uma estação que não existe. A tela troca para
  // "escolha outra estação". O poll continua (barato): se a estação voltar com o
  // mesmo ref, o quadro volta sozinho.
  const stationMissing = computed(() => httpError(error.value).status === 404);

  // O relógio do card anda na tela (#5263): o relógio do kit, ancorado na hora da
  // leitura (`generated_at`), conta o que passou desde ela pelo relógio monotônico,
  // então nem o fuso nem o relógio errado do dispositivo entram na conta. O quadro
  // exposto é o da leitura avançado até agora; o write-side otimista segue mutando a
  // leitura (`read`).
  //
  // A leitura que falha não apaga a cozinha: o useFetch zera o `data` no erro, e no Wi-Fi
  // que pisca ou no 502 de deploy os tickets em preparo sumiam da tela. Fica o último quadro
  // lido, o mesmo objeto que os toques mudam, com o aviso de sem conexão em cima.
  const lastBoard = shallowRef<KDSBoardProjection | null>(data.value?.board ?? null);
  watch(
    [() => data.value?.board, stationMissing] as const,
    ([value, missing]) => {
      if (missing) lastBoard.value = null;
      else if (value) lastBoard.value = value;
    },
    { flush: "sync" },
  );
  const read = computed<KDSBoardProjection | null>(() => data.value?.board ?? lastBoard.value);
  const nowMs = useNowTick(() => read.value?.generated_at ?? "");
  const sinceRead = computed(() => {
    const at = Date.parse(read.value?.generated_at ?? "");
    return Number.isFinite(at) ? Math.max(0, Math.floor((nowMs.value - at) / 1000)) : 0;
  });
  const board = computed<KDSBoardProjection | null>(() =>
    read.value ? boardAt(read.value, sinceRead.value) : null,
  );
  // Virada de tempo (um card mudou de faixa, o Pronto saiu da janela, o dia virou):
  // uma releitura, que traz a ordem e o que entra ou sai do quadro.
  watch(
    () => (read.value ? boardTurned(read.value, sinceRead.value) : false),
    (turned) => { if (turned) refresh(); },
  );
  // Marcados Pronto dentro da janela de "Desfazer": o servidor ainda os tem abertos,
  // e a grade também — apagados, no mesmo lugar, com o "Desfazer" ali. A view os
  // tira dos contadores e do "a fazer", então o poll e o SSE não os devolvem ao
  // trabalho enquanto a janela está aberta.
  const finishing = ref<Set<number>>(new Set());
  // O prazo de cada janela aberta (epoch ms): o botão Desfazer conta até ele, e montar
  // o card de novo (foco do celular, recarga da grade) não reinicia a janela.
  const finishUntil = ref<ReadonlyMap<number, number>>(new Map());
  const view = computed<KDSBoardView | null>(() =>
    board.value ? boardView(board.value, finishing.value) : null,
  );

  // Realtime + polling + audio cue (client only). O bloco de áudio (beep 880Hz,
  // mute persistido, desbloqueio de autoplay) é o do kit — chave por estação.
  const {
    soundOn,
    soundBlocked,
    activateSound,
    startAlert,
    stopAlert,
    playbackCount,
  } = useAlertSound(
    `kds_sound_${stationRef}`,
    KDS_ALERT,
  );
  // O aviso de mudança: a mesma chave de som (ligar e desligar valem para os dois).
  const changeSound = useAlertSound(`kds_sound_${stationRef}`, KDS_CHANGE_ALERT);
  let pollTimer: ReturnType<typeof setInterval> | null = null;
  let source: ResilientEventSource | null = null;
  let attentionReady = false;
  // O que este dispositivo já anunciou: a memória do kit (carregada ao montar) mais o
  // que esta montagem anunciou. Um aviso entra na memória do kit quando SOA de fato
  // (`playbackCount`): o que ficou mudo pelo autoplay ainda toca depois de recarregar.
  const announced = new Set<string>();
  const unheard = { attention: new Set<string>(), change: new Set<string>() };
  function rememberHeard(kind: keyof typeof unheard) {
    if (!unheard[kind].size) return;
    rememberAnnounced(ANNOUNCED_SCOPE, deviceDay(), unheard[kind]);
    unheard[kind].clear();
  }
  watch(playbackCount, () => rememberHeard("attention"));
  watch(changeSound.playbackCount, () => rememberHeard("change"));
  // O que está tocando, para a faixa de avisos dizer QUAL pedido é novo ("Pedido novo
  // U13") em vez de um "Visto" solto no cabeçalho.
  const attentionKeys = ref<string[]>([]);
  const attentionPending = computed(() => attentionKeys.value.length > 0);
  // Tempo real honesto (o mesmo padrão do painel de retirada): "ao vivo" só com o SSE
  // de fato aberto; senão o quadro segue no poll de 15 s, e o cabeçalho diz isso.
  const realtime = ref<RealtimeState>("polling");

  // O som é da estação (o cadastro): quando o quadro chega, o que vale é ele, não o
  // que este dispositivo lembrava.
  watch(
    () => view.value?.soundEnabled,
    (enabled) => {
      if (enabled === undefined) return;
      soundOn.value = enabled;
      changeSound.soundOn.value = enabled;
    },
    { immediate: true },
  );

  function vibrate() {
    if (!import.meta.client || typeof navigator.vibrate !== "function") return;
    if (!window.matchMedia?.("(max-width: 767.98px)").matches) return;
    try {
      navigator.vibrate(400);
    } catch {
      // silêncio-deliberado: navegador sem vibração: o som e a faixa continuam avisando.
    }
  }

  /** Os avisos desta leitura que este dispositivo ainda não anunciou, já marcados
   *  como anunciados (e à espera de soar para irem à memória do kit). */
  function announce(signature: string, kind: keyof typeof unheard): void {
    for (const id of signature ? signature.split("|") : []) {
      if (announced.has(id)) continue;
      announced.add(id);
      unheard[kind].add(id);
    }
  }

  function alertForUnseenWork(current: KDSBoardView) {
    // `attentionReady` só liga no `onMounted`, que só roda no navegador.
    if (!attentionReady) return;
    const change = kdsChangeDecision(current, announced);
    if (change.shouldStop) changeSound.stopAlert();
    if (change.shouldAlert) {
      announce(change.signature, "change");
      changeSound.startAlert();
      vibrate();
    }
    const decision = kdsAttentionDecision(current, announced);
    attentionKeys.value = decision.signature ? decision.signature.split("|") : [];
    if (decision.shouldStop) stopAlert();
    if (decision.shouldAlert) {
      announce(decision.signature, "attention");
      startAlert();
      vibrate();
    }
  }

  // "Visto": grava no servidor, para a estação inteira (K20). Otimista: a faixa some
  // na hora nesta tela; as outras telas da estação calam no SSE que o servidor manda.
  function acknowledgeAttention() {
    const keys = [...attentionKeys.value];
    if (!keys.length) return;
    const pks = keys.map((key) => Number(key.split(":")[1])).filter((pk) => Number.isInteger(pk));
    for (const card of read.value?.tickets ?? []) if (pks.includes(card.pk)) card.seen = true;
    attentionKeys.value = [];
    stopAlert();
    postProxy(`/api/v1/backstage/kds/${encodeURIComponent(stationRef)}/seen/`, {
      method: "POST",
      body: { ticket_pks: pks },
    })
      .then(() => scheduleReconcile())
      .catch((err) => {
        useSonner.error(httpErrorMessage(err, "Não deu para registrar o Visto. Tente de novo."));
        refresh();
      });
  }

  async function activateAttentionSound() {
    await changeSound.primeAudio();
    await activateSound();
  }

  // Som só pertence a quem ninguém viu. A atenção é por identidade, não por
  // contagem: uma troca de tickets que preserve o total ainda precisa avisar.
  watch(() => view.value, (current) => {
    if (!current) return;
    alertForUnseenWork(current);
  }, { immediate: true });

  function connectSse() {
    if (source) return;
    realtime.value = "connecting";
    // Same-origin sempre: o BFF (server/routes/sse/kds/[ref].ts) faz streaming do
    // eventstream do Django, em dev e em prod — nada de gate por origem.
    // django-eventstream pushes named events; any of them means "refetch".
    // Depois do 502 de deploy o EventSource cru ficava CLOSED e a cozinha só
    // via ticket novo no poll de 15 s até recarregar; o do kit se recria, e a
    // reabertura refaz a leitura para cobrir o que passou no meio.
    source = openResilientEventSource({
      url: ssePath(`/sse/kds/${encodeURIComponent(stationRef)}`, config.app.baseURL),
      events: ["backstage-kds-update", "backstage-kds-created", "backstage-kds-status-changed", "backstage-kds-station-changed"],
      // Os quatro nomes acima são todos os do canal da Cozinha: silêncio é stream morto.
      silenceMs: SSE_SILENCE_MS,
      onEvent: () => { refresh(); },
      // Toda abertura relê, a primeira também: o ticket criado entre a leitura que
      // desenhou a página e o stream de pé não tem evento que o traga.
      onOpen: () => {
        realtime.value = "live";
        refresh();
      },
      onDown: () => { realtime.value = "polling"; },
    });
  }

  let removeVisibilityListeners: (() => void) | null = null;

  onMounted(() => {
    for (const id of readAnnounced(ANNOUNCED_SCOPE, deviceDay())) announced.add(id);
    attentionReady = true;
    if (view.value) alertForUnseenWork(view.value);
    // O poll é a queda do SSE, não um segundo canal (#5263): com o stream vivo, o
    // evento já releu e o relógio do card anda na tela. A leitura que FALHOU também é
    // queda, mesmo com o stream vivo: o evento dela já passou, e sem outra tentativa o
    // ticket novo ficava fora da tela até o próximo pedido.
    pollTimer = setInterval(() => {
      if (shouldPollTick(realtime.value) || error.value) refresh();
    }, 15_000);
    connectSse();
    // Tablet dormiu / voltou à aba: refetch imediato (setInterval é throttlado em
    // aba oculta), em vez de esperar até 15s por dados possivelmente muito velhos.
    // Tablet que dorme ou fecha com um "Desfazer" aberto: o Pronto vale na hora
    // (keepalive), em vez de sumir com a aba.
    // O envio aqui é SÍNCRONO (`flushFinishes({ unloading: true })`): recarregar ou
    // digitar outra URL mata a página antes de a fila serial soltar o POST (beta 05/11).
    const onVisible = () => {
      if (document.visibilityState === "visible") {
        refresh();
        source?.reconnectNow();
      } else flushFinishes({ unloading: true });
    };
    const onPageHide = () => flushFinishes({ unloading: true });
    document.addEventListener("visibilitychange", onVisible);
    window.addEventListener("online", onVisible);
    window.addEventListener("pagehide", onPageHide);
    removeVisibilityListeners = () => {
      document.removeEventListener("visibilitychange", onVisible);
      window.removeEventListener("online", onVisible);
      window.removeEventListener("pagehide", onPageHide);
    };
  });

  // ---- write-side: otimista + fila serial + reconciliação ----
  // Toque instantâneo: a UI muda na hora, o POST vai em segundo plano e a fila serial
  // preserva a ordem; uma reconciliação (refresh) ~500ms depois confere com a verdade
  // do servidor. Em falha, reverte o estado local + avisa. Sem `busy` bloqueando —
  // numa cozinha em ritmo, toques em sequência não podem ser descartados.
  let chain: Promise<unknown> = Promise.resolve();
  let reconcileTimer: ReturnType<typeof setTimeout> | null = null;

  // O `$fetch` tipado do Nitro estoura o typecheck (TS2321 excessive stack depth) ao casar
  // um path DINÂMICO contra o catch-all `/api/v1/**:path`. Estas escritas vão pro proxy BFF
  // (a resposta é JSON do Django, NÃO uma rota Nitro tipada), então aqui o $fetch é um cliente
  // HTTP simples — o cast declara isso com precisão (resposta `unknown`) e corta a recursão.
  const postProxy = $fetch as (
    path: string,
    opts: { method: string; body: Record<string, unknown>; keepalive?: boolean; timeout?: number },
  ) => Promise<unknown>;

  function scheduleReconcile() {
    if (reconcileTimer) clearTimeout(reconcileTimer);
    reconcileTimer = setTimeout(() => refresh(), 500);
  }

  // A fila é serial: sem prazo, um toque pendurado num Wi-Fi que caiu segurava todos os
  // Prontos seguintes, calado. Repetir é seguro: o servidor trata o gesto repetido como feito.
  function enqueue(path: string, body?: Record<string, unknown>) {
    const run = chain.then(() =>
      postProxy(path, { method: "POST", body: body ?? {}, keepalive: true, timeout: KDS_WRITE_TIMEOUT_MS }),
    );
    chain = run.then(() => undefined, () => undefined); // mantém a fila viva após erro
    return run;
  }

  function findTicket(pk: number): KDSTicketProjection | undefined {
    return read.value?.tickets?.find((x) => x.pk === pk);
  }

  // Primeiro toque: em preparo. Otimista; reverte e avisa se o servidor recusar.
  function start(pk: number) {
    const t = findTicket(pk);
    if (!t || t.status !== "pending") return;
    t.status = "in_progress";
    t.seen = true;
    enqueue(`/api/v1/backstage/kds/tickets/${pk}/start/`)
      .then(() => scheduleReconcile())
      .catch((err) => {
        t.status = "pending";
        useSonner.error(httpErrorMessage(err, "Falha ao iniciar o preparo."));
        refresh();
      });
  }

  // Remove um card de uma lista do board (tickets / cancelled / recent_done) na hora
  // e dispara o POST; recoloca + avisa em falha; reconcilia ~500ms depois.
  function removeFrom<T extends { pk: number }>(
    getList: () => T[] | undefined,
    pk: number,
    path: string,
    body?: Record<string, unknown>,
  ) {
    const list = getList();
    const idx = list?.findIndex((x) => x.pk === pk) ?? -1;
    if (!list || idx < 0) return;
    const [removed] = list.splice(idx, 1);
    enqueue(path, body)
      .then(() => scheduleReconcile())
      .catch((err) => {
        if (removed) getList()?.splice(idx, 0, removed);
        useSonner.error(httpErrorMessage(err, "Falha na ação. Tente de novo."));
        refresh();
      });
  }

  // Segundo toque: Pronto, com janela de "Desfazer". O POST só sai quando a
  // janela fecha (ou o tablet dorme), então um toque errado não vira "pedido
  // pronto" avisado ao cliente. O aviso e o desfazer vivem NO CARD, que fica no
  // lugar por 5 s: um toast no topo da tela não se alcança com a mão ocupada.
  const finishTimers = new Map<number, ReturnType<typeof setTimeout>>();

  function releaseFinish(pk: number) {
    if (!finishing.value.has(pk)) return;
    const next = new Set(finishing.value);
    next.delete(pk);
    finishing.value = next;
    const deadlines = new Map(finishUntil.value);
    deadlines.delete(pk);
    finishUntil.value = deadlines;
  }

  // Caminho de saída da página (pagehide, aba oculta): o fetch nativo com `keepalive`
  // sai DENTRO do handler, sem esperar a fila serial nem os awaits do `$fetch`. O
  // navegador garante a entrega de um keepalive disparado antes do unload; um POST
  // que só sairia numa microtask depois do `chain.then` morre com a página. O CSRF e o
  // cookie de operador o BFF resolve, como em toda escrita do app.
  function postNow(path: string): Promise<unknown> {
    const url = ssePath(path, config.app.baseURL);
    return fetch(url, {
      method: "POST",
      keepalive: true,
      credentials: "same-origin",
      headers: { "content-type": "application/json", accept: "application/json" },
      body: "{}",
    }).then(async (res) => {
      if (res.ok) return null;
      const data = await res.json().catch(() => null); // silêncio-deliberado: corpo ilegível; o erro segue com o status logo abaixo
      throw { status: res.status, data };
    });
  }

  function commitFinish(pk: number, opts: { unloading?: boolean } = {}) {
    const timer = finishTimers.get(pk);
    if (timer === undefined) return;
    clearTimeout(timer);
    finishTimers.delete(pk);
    const path = `/api/v1/backstage/kds/tickets/${pk}/done/`;
    (opts.unloading ? postNow(path) : enqueue(path))
      .then(async () => {
        await refresh();
        releaseFinish(pk);
      })
      .catch((err) => {
        releaseFinish(pk); // volta para a grade
        useSonner.error(httpErrorMessage(err, "Falha ao marcar Pronto. Tente de novo."));
        refresh();
      });
  }

  function undoFinish(pk: number) {
    const timer = finishTimers.get(pk);
    if (timer === undefined) return;
    clearTimeout(timer);
    finishTimers.delete(pk);
    releaseFinish(pk);
  }

  function flushFinishes(opts: { unloading?: boolean } = {}) {
    for (const pk of [...finishTimers.keys()]) commitFinish(pk, opts);
  }

  const finish = (pk: number) => {
    if (finishTimers.has(pk)) return;
    const t = findTicket(pk);
    if (!t) return;
    finishing.value = new Set(finishing.value).add(pk);
    finishUntil.value = new Map(finishUntil.value).set(pk, Date.now() + KDS_UNDO_WINDOW_MS);
    finishTimers.set(pk, setTimeout(() => commitFinish(pk), KDS_UNDO_WINDOW_MS));
  };
  // Recall: o concluído sai da lista de recentes; a reconciliação o traz de volta ao board ativo.
  const recall = (pk: number) => {
    removeFrom(() => read.value?.recent_done, pk, `/api/v1/backstage/kds/tickets/${pk}/recall/`);
  };
  // Reconhecer cancelado: some do board.
  const acknowledge = (pk: number) => {
    removeFrom(() => read.value?.cancelled_tickets, pk, `/api/v1/backstage/kds/tickets/${pk}/acknowledge/`);
  };

  // A ciência da mudança (dono, 10/10/2026). No card cancelado inteiro é o
  // "Recebi o cancelamento" de sempre (o card sai). No card vivo, o servidor dá baixa
  // nos cancelados que ele resumia e grava o nome e as notas que a tela mostrava: só o que a tela
  // mostrou, para uma mudança que chegou depois continuar pedindo ciência. Otimista:
  // a caixa vermelha some na hora e volta, com aviso, se o servidor recusar.
  function acknowledgeChange(pk: number) {
    if (read.value?.cancelled_tickets?.some((card) => card.pk === pk)) {
      acknowledge(pk);
      return;
    }
    const card = findTicket(pk);
    if (!card || !hasChanges(card)) return;
    const before = { changes: card.changes, change_ticket_pks: card.change_ticket_pks, seen: card.seen };
    card.changes = [];
    card.change_ticket_pks = [];
    card.seen = true;
    enqueue(`/api/v1/backstage/kds/tickets/${pk}/changes/seen/`, {
      cancelled_pks: [...before.change_ticket_pks],
      seen_ref: card.order_ref,
      seen_notes: { kitchen_note: card.kitchen_note, customer_note: card.customer_note },
    })
      .then(() => scheduleReconcile())
      .catch((err) => {
        Object.assign(card, before);
        useSonner.error(httpErrorMessage(err, "Não deu para registrar a ciência. Tente de novo."));
        refresh();
      });
  }

  // Volumes: quem embalou declara, onde estiver (dono, 04/10/2026). A MESMA porta do
  // Gestor (`orders/<ref>/volumes/`, protocolo de intenção: quem age, a base lida e a
  // chave da tentativa), com `surface: "kds"` para o histórico dizer de onde veio.
  // Zero apaga. Não é otimista: o número só muda na tela quando o servidor gravou.
  const { data: operatorSession } = useNuxtData<{ operator?: { id: number } | null }>("operator-session");
  const volumesBusy = ref(false);
  async function declareVolumes(ticket: KDSTicketProjection, volumes: number): Promise<boolean> {
    if (volumesBusy.value || !ticket.volumes_order_ref) return false;
    volumesBusy.value = true;
    try {
      await postProxy(`/api/v1/backstage/orders/${encodeURIComponent(ticket.volumes_order_ref)}/volumes/`, {
        method: "POST",
        body: {
          volumes,
          surface: "kds",
          expected_actor_id: operatorSession.value?.operator?.id ?? null,
          base_revision: ticket.volumes_revision,
          idempotency_key: crypto.randomUUID(),
        },
      });
      await refresh();
      return true;
    } catch (err) {
      useSonner.error(httpErrorMessage(err, "Não deu para gravar os volumes. Tente de novo."));
      await refresh();
      return false;
    } finally {
      volumesBusy.value = false;
    }
  }

  onBeforeUnmount(() => {
    flushFinishes();
    if (pollTimer) clearInterval(pollTimer);
    if (reconcileTimer) clearTimeout(reconcileTimer);
    if (source) { source.close(); source = null; }
    if (removeVisibilityListeners) removeVisibilityListeners();
  });

  return {
    board,
    view,
    pending,
    error,
    stationMissing,
    refresh,
    soundOn,
    soundBlocked,
    attentionPending,
    attentionKeys,
    realtime,
    activateAttentionSound,
    acknowledgeAttention,
    start,
    finish,
    finishUntil,
    flushFinishes,
    undoFinish,
    recall,
    acknowledge,
    acknowledgeChange,
    declareVolumes,
    volumesBusy,
  };
}
