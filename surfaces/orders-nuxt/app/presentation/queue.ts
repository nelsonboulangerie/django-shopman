// A Fila "Precisa de você" (V4-G4, prévia v4 `gestor-fila4.html`): só o que espera um
// fato humano, por urgência (tempo contra a meta da etapa), com o resto resumido num
// número e no agregado "Em andamento". O servidor diz o fato (`attention`), desde quando
// a etapa conta (`attention_since_iso`) e a meta (`goal_minutes`, `goal_label`); aqui só
// se mede contra o relógio e se ordena. Puro: testado em `tests/queue.test.ts`.
import type { OrderCardProjection } from "~/types/orders";
import {
  cardAffordances,
  kitchenWait,
  secondsSince,
  splitRef,
  type Affordance,
} from "./board";
import { blockedReasonLines, lockedButtonRepeatsPill } from "./cardBlocks";
import { blockWaits } from "./orderPromise";
import {
  timeTone,
  type TimeTone,
} from "../../../operator-kit/app/presentation/timeTone";

export type QueueTone = Exclude<TimeTone, "ready">;

/** O recorte da Fila (v4): "Precisa de você" (o padrão), "Todos" e "Atrasados". */
export type QueueScope = "attention" | "all" | "late";
/** A ordem da Fila ("Urgência ▾"): tempo contra a meta, chegada ou os mais novos. */
export type QueueSort = "urgency" | "arrival" | "recent";

export const QUEUE_SORT_OPTIONS: {
  key: QueueSort;
  label: string;
  hint: string;
}[] = [
  {
    key: "urgency",
    label: "Urgência",
    hint: "Mais urgente primeiro (tempo contra a meta)",
  },
  { key: "arrival", label: "Chegada", hint: "Quem chegou primeiro no topo" },
  {
    key: "recent",
    label: "Mais recentes",
    hint: "O que acabou de chegar no topo",
  },
];

/** Quantos itens a Fila mostra em foco; o resto vira "+N" (SPEC4 §4, densidade pela atenção). */
export const QUEUE_FOCUS = 4;

export interface QueueItem {
  card: OrderCardProjection;
  /** O fato que o pedido espera; ``""`` no recorte "Todos" para o que não pede ninguém. */
  kind: string;
  /** Segundos na etapa (desde `attention_since_iso`). */
  seconds: number;
  /** "27 min" */
  timeLabel: string;
  /** "meta 30 min" · "no balcão" · o estado ("Em preparo") de quem não pede ninguém */
  goalLabel: string;
  tone: QueueTone;
  /** Fração da meta já gasta (1 = venceu). Ordena a Fila. */
  urgency: number;
  /** Segundos até o sistema CANCELAR sozinho (prazo duro); ``null`` sem prazo de perda. */
  cancelsIn: number | null;
  /** "Vai para a Cozinha às 16h15": a encomenda do dia que ainda espera a hora dela.
   *  Sem relógio e sem meta; a Fila mostra a frase no lugar do tempo. */
  waits: string;
}

/** Minutos inteiros, como a prévia escreve ("27 min", "1h 5 min"). */
export function minutesLabel(seconds: number): string {
  const m = Math.floor(Math.max(0, seconds) / 60);
  if (m < 60) return `${m} min`;
  const h = Math.floor(m / 60);
  if (h >= 24) return h % 24 ? `${Math.floor(h / 24)}d ${h % 24}h` : `${Math.floor(h / 24)}d`;
  const rest = m % 60;
  return rest ? `${Math.floor(m / 60)}h ${rest} min` : `${Math.floor(m / 60)}h`;
}

/** O tom do número, como o iFood (dono, 13/11/2026): passou da meta é atraso; a partir
 *  da metade dela, atenção. */
export function goalTone(seconds: number, goalMinutes: number): QueueTone {
  if (!goalMinutes) return timeTone("on_time");
  const ratio = seconds / (goalMinutes * 60);
  if (ratio >= 1) return timeTone("late");
  if (ratio >= 0.5) return timeTone("warning");
  return timeTone("on_time");
}

/** A cor do tempo: vermelho atrasado, âmbar perto da meta, neutro no prazo. */
export function queueToneClass(tone: QueueTone): string {
  if (tone === "late") return "font-bold text-destructive";
  if (tone === "warning") return "text-warning";
  return "text-foreground";
}

function cancelSeconds(
  card: OrderCardProjection,
  nowMs: number,
): number | null {
  // A negociação do iFood também decide sozinha no prazo: entra na mesma régua do
  // pedido que o sistema cancela (o prazo é o fim da meta, contada da chegada).
  if (card.attention === "negotiation") {
    const since = Date.parse(card.attention_since_iso);
    if (!Number.isFinite(since) || !card.goal_minutes) return null;
    return Math.max(
      0,
      Math.round((since + card.goal_minutes * 60_000 - nowMs) / 1000),
    );
  }
  if (card.confirmation_action !== "cancel" || !card.confirmation_deadline_iso)
    return null;
  const at = Date.parse(card.confirmation_deadline_iso);
  return Number.isFinite(at)
    ? Math.max(0, Math.round((at - nowMs) / 1000))
    : null;
}

/** O tempo de um pedido na Lista, com o relógio vivo (P1-8 do laudo do Gestor): o
 *  mesmo número, a mesma base e o mesmo formato da Grade ("7 min", da chegada ou de
 *  quando passou a pedir você). A Lista lia `elapsed_seconds`, a foto da última
 *  leitura, e ficava parada em "10m" para todos. */
export function liveAge(
  card: OrderCardProjection,
  nowMs: number,
): { label: string; tone: QueueTone } {
  const item = itemFor(card, nowMs);
  return { label: item.timeLabel, tone: item.tone };
}

/** De quando o relógio do pedido conta: a chegada à Cozinha, na encomenda; a criação, no
 *  pedido de agora (`clock_since_iso`). Contar a encomenda desde a compra fazia a Fila
 *  dizer "3d 4h" e "o mais antigo há 3d" como tempo de preparo (WP-G02, P1-05). */
export function clockSince(
  card: Pick<OrderCardProjection, "clock_since_iso" | "created_at_iso">,
): string {
  return card.clock_since_iso || card.created_at_iso;
}

function itemFor(card: OrderCardProjection, nowMs: number): QueueItem {
  const wait = kitchenWait(card);
  if (!card.attention && wait)
    return {
      card,
      kind: "",
      seconds: 0,
      timeLabel: wait.label,
      goalLabel: card.status_label,
      tone: timeTone("on_time"),
      urgency: 0,
      cancelsIn: null,
      waits: wait.label,
    };
  if (!card.attention) {
    const seconds =
      secondsSince(clockSince(card), nowMs) ?? card.elapsed_seconds ?? 0;
    return {
      card,
      kind: "",
      seconds,
      timeLabel: minutesLabel(seconds),
      goalLabel: card.status_label,
      tone: timeTone("on_time"),
      urgency: 0,
      cancelsIn: null,
      waits: "",
    };
  }
  const seconds =
    secondsSince(card.attention_since_iso, nowMs) ?? card.elapsed_seconds ?? 0;
  const goal = card.goal_minutes || 0;
  return {
    card,
    kind: card.attention,
    seconds,
    timeLabel: minutesLabel(seconds),
    goalLabel: card.goal_label,
    tone: goalTone(seconds, goal),
    urgency: goal ? seconds / (goal * 60) : 0,
    cancelsIn: cancelSeconds(card, nowMs),
    waits: "",
  };
}

/** A ordem "mais urgente primeiro" (G11): o pedido que o sistema vai CANCELAR sozinho,
 *  e a negociação que o iFood decide sozinho, passam à frente (não se desfaz), o de prazo mais curto primeiro; depois,
 *  o tempo contra a meta; empate, o mais antigo. */
function byUrgency(a: QueueItem, b: QueueItem): number {
  if (a.cancelsIn !== null || b.cancelsIn !== null) {
    if (a.cancelsIn === null) return 1;
    if (b.cancelsIn === null) return -1;
    if (a.cancelsIn !== b.cancelsIn) return a.cancelsIn - b.cancelsIn;
  }
  return (
    b.urgency - a.urgency ||
    b.seconds - a.seconds ||
    a.card.ref.localeCompare(b.card.ref)
  );
}

/** Os pedidos do recorte, na ordem pedida. "Precisa de você": só o que espera alguém;
 *  "Atrasados": desses, os que passaram da meta; "Todos": também o que está andando. */
export function queueItems(
  cards: OrderCardProjection[],
  nowMs: number,
  opts: { scope?: QueueScope; sort?: QueueSort } = {},
): QueueItem[] {
  const scope = opts.scope ?? "attention";
  const seen = new Set<string>();
  const items: QueueItem[] = [];
  for (const card of cards) {
    if (seen.has(card.ref) || (!card.attention && scope !== "all")) continue;
    // Esperando o Pix ou o cartão: mora na faixa "Aguardando pagamento", nem no
    // "Todos" (DEV-2026-091). O prazo vencido devolve o attention e o pedido.
    if (!card.attention && card.awaits_online_payment) continue;
    seen.add(card.ref);
    const item = itemFor(card, nowMs);
    if (scope === "late" && item.tone !== "late") continue;
    items.push(item);
  }
  const sort = opts.sort ?? "urgency";
  if (sort === "arrival")
    return items.sort((a, b) =>
      a.card.created_at_iso.localeCompare(b.card.created_at_iso),
    );
  if (sort === "recent")
    return items.sort((a, b) =>
      b.card.created_at_iso.localeCompare(a.card.created_at_iso),
    );
  // No "Todos", o que pede alguém vem antes do que só está andando.
  return items.sort(
    (a, b) => Number(!a.kind) - Number(!b.kind) || byUrgency(a, b),
  );
}

/** As contagens dos recortes: "Precisa de você N · Todos N · ● Atrasados N". */
export function queueScopeCounts(
  cards: OrderCardProjection[],
  nowMs: number,
): Record<QueueScope, number> {
  const attention = queueItems(cards, nowMs);
  return {
    attention: attention.length,
    late: attention.filter((item) => item.tone === "late").length,
    all: new Set(
      cards
        .filter((card) => card.attention || !card.awaits_online_payment)
        .map((card) => card.ref),
    ).size,
  };
}

export interface AwaitingPaymentRow {
  ref: string;
  /** "K12": o código que a casa fala. */
  code: string;
  /** "Ana · R$ 48,70" */
  who: string;
  /** "Aguardando Pix há 2 min" */
  wait: string;
}

/**
 * A faixa "Aguardando pagamento (N)" no fim da Fila (DEV-2026-091, escolha do dono,
 * 25/11/2026): o pedido novo que só espera o Pix ou o cartão cair. Não pede ninguém,
 * não conta como pendência e não toca; fica recolhido e só para leitura. No instante
 * em que o pagamento cai, o servidor dá a ele o `attention` e ele sobe para a Fila
 * tocando como pedido novo. O prazo do pagamento vencido também devolve o
 * `attention` ("Cancelar não pago"), e aí ele sai daqui.
 */
export function awaitingPayment(
  cards: OrderCardProjection[],
  nowMs: number,
): AwaitingPaymentRow[] {
  const seen = new Set<string>();
  return cards
    .filter((card) => card.awaits_online_payment && !card.attention)
    .filter((card) => (seen.has(card.ref) ? false : (seen.add(card.ref), true)))
    .sort((a, b) => a.created_at_iso.localeCompare(b.created_at_iso))
    .map((card) => {
      const seconds = secondsSince(card.created_at_iso, nowMs) ?? card.elapsed_seconds ?? 0;
      const method = String(card.payment_method_label || "pagamento");
      return {
        ref: card.ref,
        code: splitRef(card.ref).code,
        who: [card.customer_name, card.total_display].filter(Boolean).join(" · "),
        wait: `Aguardando ${method} há ${minutesLabel(seconds)}`,
      };
    });
}

export interface ProgressLine {
  key: "kitchen" | "road";
  label: string;
  icon: string;
  count: number;
  /** "o mais antigo há 18 min" · "" sem pedido */
  detail: string;
}

const ROAD = new Set(["dispatched", "delivered"]);

/** O pedido está DE FATO na Cozinha? Em preparo, ou aceito com ticket já aberto
 *  numa estação (preparo automático). Aceito sem ticket ainda pede "Iniciar preparo"
 *  e não foi para a cozinha (lifecycle: o aceito NÃO vai sozinho), e a encomenda de
 *  outro dia só entra na cozinha no dia dela: contar qualquer um dos dois em "Na
 *  Cozinha" mentia sobre o mesmo pedido que a Fila mostra esperando você.
 *
 *  Quem diz que a encomenda é de outro dia é o servidor (`is_preorder`, medido contra
 *  o `service_day` da mesma leitura). A tela comparava a data com o "hoje" do
 *  dispositivo, e um tablet em outro fuso (ou com o relógio errado) contava a encomenda
 *  de amanhã como "Na Cozinha" (laudo do Gestor, P2-06). */
export function inKitchen(card: OrderCardProjection): boolean {
  if (card.is_preorder) return false;
  if (card.status === "preparing") return true;
  return card.status === "accepted" && (card.kitchen?.stations?.length ?? 0) > 0;
}

/** "Em andamento": o que não pede ninguém, agregado (Na Cozinha, Na rua). */
export function inProgress(
  cards: OrderCardProjection[],
  nowMs: number,
): ProgressLine[] {
  const quiet = cards.filter((card) => !card.attention);
  const oldest = (
    list: OrderCardProjection[],
    since: (card: OrderCardProjection) => string,
  ) => {
    const ages = list.map(
      (card) => secondsSince(since(card), nowMs) ?? card.elapsed_seconds ?? 0,
    );
    return ages.length ? Math.max(...ages) : 0;
  };
  const kitchen = quiet.filter((card) => inKitchen(card));
  const road = quiet.filter((card) => ROAD.has(card.status));
  const detail = (count: number, seconds: number) =>
    count ? `o mais antigo há ${minutesLabel(seconds)}` : "";
  return [
    {
      key: "kitchen",
      label: "Na Cozinha",
      icon: "lucide:cooking-pot",
      count: kitchen.length,
      detail: kitchenDetail(
        kitchen,
        nowMs,
        oldest(kitchen, clockSince),
      ),
    },
    {
      key: "road",
      label: "Na rua",
      icon: "lucide:bike",
      count: road.length,
      detail: detail(
        road.length,
        oldest(road, (card) => card.dispatched_at_iso || card.created_at_iso),
      ),
    },
  ];
}

/** "próximo pronto em ~4 min" (G10): a previsão mais próxima entre os pedidos na Cozinha
 *  (`ready_eta_iso`, do início real mais o tempo que os preparos estão levando). Sem
 *  previsão, ou com ela vencida, o fato que se sabe: o mais antigo e há quanto tempo. */
export function kitchenDetail(
  kitchen: OrderCardProjection[],
  nowMs: number,
  oldestSeconds: number,
): string {
  if (!kitchen.length) return "";
  const etas = kitchen
    .map((card) => Date.parse(card.ready_eta_iso || ""))
    .filter((at) => Number.isFinite(at));
  const oldest = `o mais antigo há ${minutesLabel(oldestSeconds)}`;
  if (!etas.length) return oldest;
  const left = (Math.min(...etas) - nowMs) / 1000;
  if (left <= 0) return `${oldest} · passou da previsão`;
  return `próximo pronto em ~${Math.max(1, Math.ceil(left / 60))} min`;
}

/** O excedente da Fila, sem paginação e sem somar grandezas (P1-7 do laudo do Gestor):
 *  os que pedem você e os que andam sem pedir são duas contagens diferentes, cada uma
 *  com o seu nome; o "+12" que somava as duas não dizia de quê. "Mais 5 pedem você ·
 *  Seguem sozinhos: 5 na cozinha, 2 na rua"; sem fila escondida, só a segunda.
 *  "Seguem sozinhos" e não "em andamento": o painel Em andamento ao lado conta TODOS os
 *  que estão na cozinha, inclusive os que pedem você, e os dois números se
 *  contradiriam. `hidden` e `moving` ficam separados para quem precisar do número. */
export function restLine(
  lines: ProgressLine[],
  hidden = 0,
): { hidden: number; moving: number; text: string } {
  const moving = lines.reduce((n, line) => n + line.count, 0);
  const parts = lines
    .filter((line) => line.count)
    .map((line) => `${line.count} ${line.label.toLowerCase()}`);
  const ask = hidden
    ? `Mais ${hidden} ${hidden === 1 ? "pede" : "pedem"} você`
    : "";
  const going = parts.length ? `Seguem sozinhos: ${parts.join(", ")}` : "";
  return { hidden, moving, text: [ask, going].filter(Boolean).join(" · ") };
}

export interface QueueBlock {
  /** O nome do bloqueio ("Pix expirado", "Esperando o lote"); sem nome, "Bloqueado". */
  label: string;
  /** O porquê, escrito na linha. */
  reason: string;
  /** Vermelho só no bloqueio que pede alguém; a espera que anda sozinha é neutra. */
  color: "error" | "neutral";
  icon: string;
  /** A cobrança venceu e não destrava sozinha: a linha oferece "Cancelar pedido". */
  cancelUnpaid: boolean;
}

/**
 * O bloqueio do avanço na linha da Fila: o nome, o motivo escrito e a saída (resto do
 * P1-12 do laudo: era pílula com o motivo e nenhum gesto).
 *
 * Aparece em quem a Fila chama de bloqueado, em quem não pede ninguém (o recorte
 * "Todos": o pedido que só espera o lote) e em quem está com a promessa em risco. Nos
 * outros fatos (aceitar, iniciar, despachar) o gesto da linha já diz o que fazer.
 */
export function queueBlock(item: QueueItem): QueueBlock | null {
  const card = item.card;
  const reason = String(card.advance_block_reason ?? "").trim();
  if (!reason) return null;
  if (item.kind && item.kind !== "blocked" && item.kind !== "promise") return null;
  const waits = blockWaits(card);
  return {
    label: String(card.advance_block_label || "Bloqueado").replace(/…$/, ""),
    reason,
    color: item.kind === "blocked" && !waits ? "error" : "neutral",
    icon: waits ? "i-lucide-hourglass" : "i-lucide-lock",
    cancelUnpaid: Boolean(card.payment_lapsed),
  };
}

export interface QueueGesture {
  /** O gesto principal, com o nome que o servidor dá ("Aceitar", "Entregar a Ana", "Despachar M09"). */
  primary: (Affordance & { verb: string }) | null;
  /** O secundário, quando a prévia mostra um ("Recusar"). */
  secondary: Affordance | null;
  /** Atalho impresso no botão. */
  shortcut: string;
}

/** O botão da linha: só o fato humano é botão (v4), com o nome que o servidor dá. */
export function queueGesture(item: QueueItem): QueueGesture {
  // A negociação do iFood se responde no pedido (motivo, prova, contraproposta), não
  // com o gesto do cartão: a linha oferece "Responder", que é um link. A promessa em
  // risco tem as saídas dela escritas na linha (WP-G08), e nenhum gesto de etapa.
  if (!item.kind || item.kind === "negotiation" || item.kind === "promise")
    return { primary: null, secondary: null, shortcut: "" };
  // O aceite que não chegou ao iFood: o gesto é reenviar, não avançar o pedido.
  if (item.kind === "ifood_accept") {
    const retry = (item.card.actions ?? []).find(
      (a) => a.ref === "ifood-accept-retry",
    );
    if (!retry) return { primary: null, secondary: null, shortcut: "" };
    return {
      primary: {
        ref: "ifood_accept_retry",
        label: retry.label,
        icon: retry.enabled ? "lucide:refresh-cw" : "lucide:clock",
        priority: retry.enabled ? "primary" : "secondary",
        needsInput: false,
        disabled: !retry.enabled,
        reason: retry.reason,
        verb: retry.label,
      },
      secondary: null,
      shortcut: "Enter",
    };
  }
  const affordances = cardAffordances(item.card);
  const found =
    affordances.find((aff) => aff.priority === "primary" || aff.disabled) ??
    null;
  // O avanço travado que só leva o nome do bloqueio não vira botão morto: a linha já
  // mostra o selo com esse nome e o motivo ao lado (P1-16, como no cartão).
  const primary =
    found &&
    lockedButtonRepeatsPill({
      primary: found,
      primaryLabel: found.label,
      blockLabel: item.card.advance_block_label,
      blockAnnounced: Boolean(queueBlock(item)),
    })
      ? null
      : found;
  const secondary =
    item.kind === "confirm"
      ? (affordances.find((aff) => aff.ref === "reject") ?? null)
      : null;
  if (!primary) return { primary: null, secondary, shortcut: "" };
  // Um nome por gesto em toda a suíte (coordenação, 21/11/2026; #2758 item 4): o botão
  // diz o que o servidor nomeia, o mesmo do Painel e da Tabela ("Aceitar", "Entregar a
  // Ana", "Despachar M09"). A Fila montava verbos próprios ("Saiu", "Retirou").
  return {
    primary: { ...primary, verb: primary.label },
    secondary,
    shortcut: primary.ref === "confirm" && !primary.disabled ? "A" : "Enter",
  };
}

/**
 * Por que um gesto da linha está travado, escrito sob os botões: o `title` não existe
 * no toque (sobra do WP-G06, #2710). O que o selo do bloqueio da linha já diz não se
 * repete.
 */
export function queueBlockedReasons(item: QueueItem): string[] {
  const gesture = queueGesture(item);
  return blockedReasonLines({
    primary: gesture.primary,
    primaryLabel: gesture.primary?.verb ?? "",
    secondary: gesture.secondary ? [gesture.secondary] : [],
    blockAnnounced: Boolean(queueBlock(item)),
  });
}

/** "João Oliveira" e o resto da linha ("Entrega · Rua Paranaguá, 800 · iFood"). O nome
 *  do canal é o do servidor (`channel_name`). */
export function queueWho(card: OrderCardProjection): { name: string; rest: string } {
  const parts = [card.fulfillment_label];
  if (card.delivery_address) parts.push(card.delivery_address);
  if (card.channel_name) parts.push(card.channel_name);
  return {
    name: card.customer_name || "Sem cliente",
    rest: parts.filter(Boolean).join(" · "),
  };
}

/** O código curto da linha ("R7K"). */
export function queueCode(card: Pick<OrderCardProjection, "ref">): string {
  return splitRef(card.ref).code;
}

/** Uma estação de um pedido em andamento: onde está e o que foi para ela. */
export interface KitchenStationLine {
  ref: string;
  name: string;
  /** "na fila" · "em preparo" · "pronto" · "papel não saiu" */
  label: string;
  tone: "success" | "info" | "neutral" | "error";
  items: string[];
}

/** Um pedido em andamento, para conferir na cozinha ou na rua. */
export interface WorkingOrder {
  card: OrderCardProjection;
  /** "Na Cozinha": quantas estações prontas ("1 de 3 prontas"); "Na rua": quem leva. */
  summary: string;
  seconds: number;
  /** "12 min": o tempo na régua da Fila. */
  ageLabel: string;
  stations: KitchenStationLine[];
}

function stationLine(
  station: NonNullable<OrderCardProjection["kitchen"]>["stations"][number],
): KitchenStationLine {
  if (station.paper_failed)
    return {
      ref: station.station_ref,
      name: station.station_name,
      label: station.paper_uncertain ? "não se sabe se imprimiu" : "papel não saiu",
      tone: "error",
      items: [...(station.items ?? [])],
    };
  const tone =
    station.state === "done"
      ? "success"
      : station.state === "in_progress"
        ? "info"
        : "neutral";
  return {
    ref: station.station_ref,
    name: station.station_name,
    label: station.state_label,
    tone,
    items: [...(station.items ?? [])],
  };
}

/** "Em andamento" por pedido (dono, 07/10/2026): o que está de fato na cozinha, em
 *  que estação, e os itens que foram para cada uma; e o que está na rua. O mais
 *  antigo primeiro, que é o que mais pede um olhar. */
export function workingOrders(
  cards: OrderCardProjection[],
  nowMs: number,
): { kitchen: WorkingOrder[]; road: WorkingOrder[] } {
  const seen = new Set<string>();
  const unique = cards.filter((card) =>
    seen.has(card.ref) ? false : (seen.add(card.ref), true),
  );
  const age = (card: OrderCardProjection, since: string) =>
    secondsSince(since, nowMs) ?? card.elapsed_seconds ?? 0;
  const kitchen = unique
    .filter((card) => inKitchen(card))
    .map((card) => {
      const stations = (card.kitchen?.stations ?? []).map(stationLine);
      const done = stations.filter((s) => s.tone === "success").length;
      const seconds = age(card, clockSince(card));
      return {
        card,
        stations,
        seconds,
        ageLabel: minutesLabel(seconds),
        // Com entregador do iFood, onde ele está entra na mesma linha (12/11/2026).
        summary: [
          stations.length
            ? `${done} de ${stations.length} ${stations.length === 1 ? "pronta" : "prontas"}`
            : "Sem estação",
          card.ifood_logistics_label,
        ]
          .filter(Boolean)
          .join(" · "),
      };
    })
    .sort((a, b) => b.seconds - a.seconds);
  const road = unique
    .filter((card) => ROAD.has(card.status))
    .map((card) => {
      const seconds = age(card, card.dispatched_at_iso || card.created_at_iso);
      return {
        card,
        stations: [],
        seconds,
        ageLabel: minutesLabel(seconds),
        summary:
          card.ifood_logistics_label ||
          card.courier_status_label ||
          card.equipment_label ||
          "A caminho",
      };
    })
    .sort((a, b) => b.seconds - a.seconds);
  return { kitchen, road };
}
