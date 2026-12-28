// Presentation — order board shaping. Pure transforms over the order queue
// projection (served by shopman/backstage/api/operations.py). The projection is
// already screen-ready (status_label, timer_class, channel_name, the label of each
// action, can_* flags pre-resolved); this layer only derives the view shape, the
// functional-color tone, and the action affordances. No status arithmetic (the
// backend owns the lifecycle), and no naming: o nome do canal e o nome de cada gesto
// são os do servidor.
import type {
  EquipmentOptionProjection,
  EquipmentOutProjection,
} from "~/generated/ordersContract";
import type {
  OrderCardProjection,
  OrderScheduleState,
  OrderTimerClass,
  TwoZoneQueueProjection,
} from "~/types/orders";
// A custódia do entregador (troco, maquininha) mora no kit: o PDV chama o mesmo.
import {
  freeMachines,
  moneyInput,
} from "../../../operator-kit/app/presentation/custody";
import {
  timeTone,
  type TimeTone,
} from "../../../operator-kit/app/presentation/timeTone";

// ── Status tone, ícone do canal e "fatos numa linha" ──────────────────────
// Moram no kit (`operator-kit/app/presentation/orderDetail.ts`) porque o detalhe
// do pedido é o mesmo no Gestor e no PDV; o board lê as mesmas peças.
import { joinFacts } from "../../../operator-kit/app/presentation/orderDetail";
import { readingCsvText } from "../../../operator-kit/app/presentation/readingChart";
import { formatClock, formatDateClock } from "../../../operator-kit/app/presentation/clock";
import { STORE_TIME_ZONE } from "../../../operator-kit/app/presentation/dates";
import { blockWaits, promiseWaitLines } from "./orderPromise";

export {
  joinFacts,
  lucideIcon,
  statusTone,
  toneBadge,
} from "../../../operator-kit/app/presentation/orderDetail";
export type { Tone } from "../../../operator-kit/app/presentation/orderDetail";

// ── Timer tone (urgency of the elapsed clock) ──────────────────────────────

export type TimerTone = TimeTone;

export function timerTone(timerClass: OrderTimerClass): TimerTone {
  if (timerClass === "timer-urgent") return timeTone("late");
  if (timerClass === "timer-warning") return timeTone("warning");
  return timeTone("on_time");
}

/** Classes do relógio vivo segundo o mapa único do tempo. */
export function timerChip(tone: TimerTone): string {
  switch (tone) {
    case "late":
      return "border-destructive/60 bg-destructive/15 font-bold text-destructive";
    case "warning":
      return "border-warning/40 bg-warning/10 text-warning";
    case "ready":
      return "border-success/40 bg-success/10 text-success";
    default:
      return "border-border bg-muted text-muted-foreground";
  }
}

/** Split an order ref into the repetitive {channel-date-} prefix and the short
 *  CODE the operator actually calls (the suffix after the last hyphen). */
export function splitRef(ref: string): { prefix: string; code: string } {
  const i = ref.lastIndexOf("-");
  if (i < 0) return { prefix: "", code: ref };
  return { prefix: ref.slice(0, i + 1), code: ref.slice(i + 1) };
}

/** Elapsed seconds → compact label. Seconds only in the first minute, then whole
 *  minutes, then "1h 5m", then days ("4d 23h") — calmer and glanceable. Capar em
 *  dias evita o "119h" que grita sem informar. */
export function elapsedLabel(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m}m`;
  const h = Math.floor(m / 60);
  if (h < 24) return m % 60 ? `${h}h ${m % 60}m` : `${h}h`;
  const d = Math.floor(h / 24);
  return h % 24 ? `${d}d ${h % 24}h` : `${d}d`;
}

/**
 * Countdown regressivo até o prazo da confirmação otimista.
 * Retorna "" quando não há prazo; "0:00" quando já venceu; "M:SS" abaixo de uma
 * hora; "4h03" de uma hora para cima; "3 dias" a partir de 48 horas.
 * Puro e testável — o card passa um `nowMs` que tica no cliente.
 */
/**
 * Tom do prazo pelo que FALTA, não pelo que passou.
 *
 * O decorrido nunca fica vermelho sozinho — um pedido de 7 minutos com 10 de prazo
 * está tranquilo, e um de 7 com 8 de prazo está para vencer. Os cortes valem para
 * qualquer canal: o prazo do iFood e o timer da casa pedem a mesma leitura.
 */
export function deadlineTone(deadlineIso: string, nowMs: number): TimerTone {
  if (!deadlineIso) return timeTone("on_time");
  const deadlineMs = Date.parse(deadlineIso);
  if (Number.isNaN(deadlineMs)) return timeTone("on_time");
  const secondsLeft = (deadlineMs - nowMs) / 1000;
  if (secondsLeft < 0) return timeTone("late");
  if (secondsLeft <= 180) return timeTone("warning");
  return timeTone("on_time");
}

export function confirmationRemainingLabel(
  deadlineIso: string,
  nowMs: number,
): string {
  if (!deadlineIso) return "";
  const deadlineMs = Date.parse(deadlineIso);
  if (Number.isNaN(deadlineMs)) return "";
  const left = Math.max(0, Math.round((deadlineMs - nowMs) / 1000));
  // M:SS é instrumento de contagem curta (o prazo do iFood, a janela de
  // desfazer). Prazo de horas (o aceite que vence 5 ou 60 min depois da abertura)
  // saía "cancela sozinho em 252:11", e o operador tinha de fazer a conta
  // (beta 06/11, F8/PIXEXP-11/SMS-18). De uma hora para cima, horas e minutos.
  if (left < 3600) {
    const m = Math.floor(left / 60);
    return `${m}:${String(left % 60).padStart(2, "0")}`;
  }
  const totalMinutes = Math.floor(left / 60);
  const hours = Math.floor(totalMinutes / 60);
  if (hours >= 48) return `${Math.floor(hours / 24)} dias`;
  return `${hours}h${String(totalMinutes % 60).padStart(2, "0")}`;
}

// ── Cartão autorizado esperando aceite (P1-4) ──────────────────────────────

/** O aviso do cartão autorizado: a reserva vence no Stripe e o pedido espera aceite. */
export interface CardAuthorizationNotice {
  /** `warning` com folga; `error` nas últimas 24 h e depois de vencida. */
  tone: "warning" | "error";
  /** Rótulo curto da pílula do cartão. */
  label: string;
  title: string;
  description: string;
  expired: boolean;
}

/** "20/10 às 15h25", no fuso da loja. */
export function cardDeadlineLabel(iso: string): string {
  return formatDateClock(
    iso,
    { day: "2-digit", month: "2-digit" },
    { timeZone: "America/Sao_Paulo", joiner: " às " },
  );
}

function plural(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`;
}

/** Quanto falta, por extenso: "6 dias", "5 horas", "40 minutos". */
function timeLeftLabel(ms: number): string {
  const minutes = Math.max(1, Math.floor(ms / 60_000));
  if (minutes < 60) return plural(minutes, "minuto", "minutos");
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return plural(hours, "hora", "horas");
  return plural(Math.floor(hours / 24), "dia", "dias");
}

export function cardAuthorizationNotice(
  expiresIso: string | undefined,
  nowMs: number,
): CardAuthorizationNotice | null {
  if (!expiresIso) return null;
  const deadline = Date.parse(expiresIso);
  if (Number.isNaN(deadline)) return null;
  const left = deadline - nowMs;
  if (left <= 0)
    return {
      tone: "error",
      label: "Cartão venceu",
      title: "A autorização do cartão venceu",
      description:
        "Nada foi cobrado e o pedido vai ser cancelado. Para atender, combine um pagamento novo com o cliente.",
      expired: true,
    };
  const span = timeLeftLabel(left);
  return {
    tone: left <= 24 * 60 * 60_000 ? "error" : "warning",
    label: `Cartão vence em ${span}`,
    title: `A autorização do cartão vence em ${span}`,
    description: `Até ${cardDeadlineLabel(expiresIso)}. Aceite para cobrar ou recuse para liberar o valor no cartão do cliente.`,
    expired: false,
  };
}

// ── O aceite que não chegou ao iFood (P1-3) ────────────────────────────────

export interface IFoodAcceptNotice {
  /** Rótulo curto da pílula do cartão. */
  label: string;
  title: string;
  /** O prazo do iFood contando, ou a frase do servidor quando não há prazo. */
  description: string;
  /** A ação do aviso: reenviar o aceite. Desligada traz o motivo. */
  action: { label: string; enabled: boolean; reason: string } | null;
}

type AcceptSource = Pick<
  OrderCardProjection,
  | "ifood_accept_failed"
  | "ifood_accept_notice"
  | "confirmation_deadline_iso"
  | "confirmation_action"
  | "actions"
>;

/** O aviso "O iFood ainda não recebeu o aceite", com o prazo dele contando.
 *
 *  Sem o aviso, o pedido aceito aqui parecia resolvido: a cozinha trabalhava e o
 *  iFood cancelava sozinho no fim do prazo dele. O prazo é o mesmo do canto do
 *  cartão (``confirmation_deadline_iso``), que o servidor mantém enquanto o aceite
 *  não chega; a frase diz quanto falta, sem o operador ter de somar. */
export function ifoodAcceptNotice(
  card: AcceptSource,
  nowMs: number,
): IFoodAcceptNotice | null {
  if (!card.ifood_accept_failed) return null;
  const projected = (card.actions ?? []).find(
    (a) => a.ref === "ifood-accept-retry",
  );
  const left =
    card.confirmation_action === "cancel"
      ? confirmationRemainingLabel(card.confirmation_deadline_iso, nowMs)
      : "";
  let description = card.ifood_accept_notice;
  if (left && left !== "0:00")
    description = `A cozinha segue com o pedido. Se o aceite não chegar em ${left}, o iFood cancela sozinho.`;
  else if (left)
    description =
      "O prazo do iFood para o aceite acabou. Confira no iFood se o pedido segue ativo.";
  return {
    label: "Aceite não chegou",
    title: "O iFood ainda não recebeu o aceite",
    description,
    action: projected
      ? {
          label: projected.label || "Tentar de novo",
          enabled: projected.enabled,
          reason: projected.reason ?? "",
        }
      : null,
  };
}

// ── O sistema fez · desfazer (SUITE-UX §5.1) ───────────────────────────────

export interface UndoLine {
  kind: "auto_ready" | "handoff";
  /** O fato: "Pronto pela Cozinha", "Pronto marcado na Saída", "Entregue às 14:02". */
  label: string;
  /** O que a janela segura, ou o carimbo depois dela. */
  detail: string;
  /** Segundos que faltam; 0 = janela fechada (o fato fica, o gesto some). */
  secondsLeft: number;
  /** "0:24" (pronto automático) ou "5 s" (saída). Vazio sem janela. */
  countdown: string;
  canUndo: boolean;
  action: AffordanceRef;
  /** O que não esperou a janela e já saiu ("iFood já avisado"); vazio se nada. */
  alreadyOut: string;
  /** Fim e começo da janela (ISO do servidor): o botão com prazo conta até o fim, e o
   *  começo diz quanto do fundo ainda está cheio. Vazios sem janela. */
  untilIso: string;
  sinceIso: string;
}

type UndoSource = Pick<OrderCardProjection, "undo" | "actions">;

/** A linha "o sistema fez · desfazer" do card e do detalhe, ou ``null``.
 *
 *  O servidor decide o fato e a janela (``undo``); a tela só conta o tempo. O
 *  gesto existe enquanto há segundos e a ação projetada está habilitada. */
export function undoLine(source: UndoSource, nowMs: number): UndoLine | null {
  const undo = source.undo;
  if (!undo) return null;
  const kind = undo.kind === "handoff" ? "handoff" : "auto_ready";
  const deadline = undo.undo_until_iso ? Date.parse(undo.undo_until_iso) : NaN;
  const secondsLeft = Number.isNaN(deadline)
    ? 0
    : Math.max(0, Math.ceil((deadline - nowMs) / 1000));
  const action = (source.actions ?? []).find((a) => a.ref === undo.action_ref);
  const canUndo = secondsLeft > 0 && Boolean(action?.enabled);
  let detail = undo.detail;
  let countdown = "";
  if (secondsLeft > 0) {
    if (kind === "auto_ready") {
      countdown = confirmationRemainingLabel(undo.undo_until_iso, nowMs);
      detail = `aviso ao cliente sai em ${countdown}`;
    } else {
      countdown = `${secondsLeft} s`;
    }
  }
  return {
    kind,
    label: undo.label,
    detail,
    secondsLeft,
    countdown,
    canUndo,
    action: kind === "handoff" ? "undo_handoff" : "undo_ready",
    alreadyOut: undo.already_out ?? "",
    untilIso: secondsLeft > 0 ? undo.undo_until_iso : "",
    sinceIso: secondsLeft > 0 ? (undo.undo_since_iso ?? "") : "",
  };
}

// ── Zones (Entrada / Preparo / Saída) ──────────────────────────────────────

export interface ZoneView {
  /** As três etapas do painel, mais a aba "Negociação" do painel em abas
   *  (`negotiationZoneView`), que não é etapa nem coluna do desktop. */
  key: "intake" | "prep" | "expedition" | "negotiation";
  title: string;
  subtitle: string;
  icon: string;
  cards: OrderCardProjection[];
  count: number;
  /** Só na coluna Novos: o pedido que espera o Pix ou o cartão cair (DEV-2026-091).
   *  Fora de `cards` e de `count`; a coluna o mostra recolhido no fim. */
  awaiting?: OrderCardProjection[];
}

/** O pedido novo que só espera o dinheiro online, e ninguém pode fazer nada ainda. */
function waitsOnlinePayment(card: OrderCardProjection): boolean {
  return Boolean(card.awaits_online_payment) && !card.attention;
}

/** O estado vazio de cada coluna, nomeando a zona.
 *
 *  As três colunas repetiam "Nada por aqui agora." — a mesma frase três vezes na
 *  mesma tela, e "aqui" nunca dizia qual das três estava vazia. Quem olha de longe
 *  precisa saber se o que acabou foi a entrada, o preparo ou a saída. */
export function zoneEmptyText(key: ZoneView["key"]): string {
  switch (key) {
    case "intake":
      return "Nenhum pedido novo agora.";
    case "prep":
      return "Nenhum pedido em preparo agora.";
    case "negotiation":
      return "Nenhuma negociação do iFood esperando resposta.";
    default:
      return "Nenhum pedido para retirada ou entrega agora.";
  }
}

/** Group the two-zone queue projection into the three action columns the board
 *  renders. Expedition merges pickup + delivery (ready) + delivery-in-transit. */
/** Prontos em duas partes (dono, 13/11/2026): "A coletar" (no balcão, esperando o
 *  cliente ou o entregador) e "Saiu para entrega" (em trânsito, o controle do que
 *  ainda está na rua). Retirado pelo cliente vai direto para o Histórico. A ordem de
 *  cada parte é a que veio; o rótulo vai no primeiro cartão de cada uma. */
export interface ExitRow {
  card: OrderCardProjection;
  /** O rótulo da parte que começa neste cartão; vazio no resto. */
  heading: string;
}

export function exitRows(cards: OrderCardProjection[]): ExitRow[] {
  const toCollect = cards.filter((card) => card.status !== "dispatched");
  const onRoad = cards.filter((card) => card.status === "dispatched");
  return [
    ...toCollect.map((card, i) => ({ card, heading: i === 0 ? "A coletar" : "" })),
    ...onRoad.map((card, i) => ({ card, heading: i === 0 ? "Saiu para entrega" : "" })),
  ];
}

export function zonesView(queue: TwoZoneQueueProjection): ZoneView[] {
  const expedition = [
    ...queue.expedition_pickup,
    ...queue.expedition_delivery,
    ...queue.expedition_delivery_transit,
  ];
  return [
    {
      key: "intake",
      title: "Novos",
      subtitle: "Aceitar ou recusar",
      icon: "lucide:inbox",
      cards: queue.intake.filter((card) => !waitsOnlinePayment(card)),
      count: queue.intake.filter((card) => !waitsOnlinePayment(card)).length,
      awaiting: queue.intake.filter(waitsOnlinePayment),
    },
    {
      key: "prep",
      title: "Em preparo",
      subtitle: "Confirmados e na cozinha",
      icon: "lucide:cooking-pot",
      cards: queue.prep,
      count: queue.prep.length,
    },
    {
      key: "expedition",
      title: "Prontos",
      subtitle: "A coletar e saiu para entrega",
      icon: "lucide:package-check",
      cards: expedition,
      count: expedition.length,
    },
  ];
}

/** A aba "Negociação" do painel em abas (celular e tablet em pé): o pedido do iFood
 *  com negociação aberta que não está em etapa nenhuma (já entregue, o cliente reclamou
 *  depois). No desktop ele entra no "Precisa de você" da Fila; no painel em abas, sem
 *  esta aba, ele não aparecia em lugar nenhum. O que ainda está numa etapa já mostra a
 *  negociação no próprio cartão, e não se repete aqui. Sem nenhum, a aba não existe. */
export function negotiationZoneView(
  queue: TwoZoneQueueProjection,
): ZoneView | null {
  const inStage = new Set(
    zonesView(queue).flatMap((zone) => zone.cards.map((card) => card.ref)),
  );
  // O contrato gerado tipa `timer_class` como texto; o cartão do painel, como a régua.
  const cards = (
    (queue.ifood_negotiation_orders ?? []) as OrderCardProjection[]
  ).filter((card) => !inStage.has(card.ref));
  if (!cards.length) return null;
  return {
    key: "negotiation",
    title: "Negociação",
    subtitle: "O iFood espera resposta",
    icon: "lucide:message-square-warning",
    cards,
    count: cards.length,
  };
}

// ── Encomendas (pedidos confirmados para datas futuras) ────────────────────

// ── O combinado (WP-G01) ──────────────────────────────────────────────────────

export interface SchedulePromise {
  /** A frase inteira, a mesma no cartão, na Fila, na Tabela e no sino. */
  label: string;
  color: "neutral" | "error";
  icon: string;
  state: Exclude<OrderScheduleState, "">;
}

/**
 * O combinado do pedido como o Gestor o diz, em toda forma em que o pedido aparece.
 *
 * O servidor manda a frase (`schedule_label`, a mesma do detalhe) e o estado; aqui
 * só entra a palavra "Encomenda" no pedido de outro dia e a cor do que venceu. Uma
 * função só, para o Painel, a Fila, a Tabela e o sino não falarem cada um a sua.
 *
 * - `future`: "Encomenda · Amanhã · A partir das 15h"
 * - `today`: "Hoje · 14h às 14h30" (pedido de hoje com hora combinada)
 * - `overdue`: "Era para ontem · A partir das 15h", em vermelho
 */
export function schedulePromise(source: {
  schedule_label?: string | null;
  schedule_state?: string | null;
}): SchedulePromise | null {
  const label = String(source.schedule_label ?? "").trim();
  const state = source.schedule_state;
  if (!label) return null;
  if (state === "future")
    return { label: `Encomenda · ${label}`, color: "neutral", icon: "i-lucide-calendar-clock", state };
  if (state === "today")
    return { label, color: "neutral", icon: "i-lucide-clock", state };
  if (state === "overdue")
    return { label, color: "error", icon: "i-lucide-calendar-x", state };
  return null;
}

/** O aviso do sino com o combinado do pedido à frente: quem toca "Aceitar" lê para quando. */
export function alertMessageWithSchedule(alert: {
  message: string;
  order_schedule_label?: string | null;
  order_schedule_state?: string | null;
}): string {
  const promise = schedulePromise({
    schedule_label: alert.order_schedule_label,
    schedule_state: alert.order_schedule_state,
  });
  return promise ? `${promise.label}. ${alert.message}` : alert.message;
}

export interface KitchenWait {
  /** "Vai para a Cozinha às 16h15", a frase do servidor. */
  label: string;
  icon: string;
}

/**
 * A encomenda do dia que ainda espera a hora da Cozinha (WP-G02).
 *
 * O servidor decide (`kitchen_release_label` só vem enquanto ela espera); aqui só entra
 * o ícone. Quem espera não tem relógio a contar nem pede gesto: o cartão, a Fila e a
 * Tabela dizem a hora em que ela chega, e "Adiantar" fica em segundo plano.
 */
export function kitchenWait(source: {
  kitchen_release_label?: string | null;
}): KitchenWait | null {
  const label = String(source.kitchen_release_label ?? "").trim();
  return label ? { label, icon: "i-lucide-chef-hat" } : null;
}

export interface PreorderGroup {
  /** ISO date the group is committed to (sort key). */
  date: string;
  /** Operator-facing label ("amanhã", "sáb, 19/07"). */
  label: string;
  cards: OrderCardProjection[];
}

/** Group the queue's future preorders by commitment date, soonest first.
 *  The server already sorts cards by agreed day and time. */
export function preorderGroups(
  queue: Pick<TwoZoneQueueProjection, "preorders">,
): PreorderGroup[] {
  const groups = new Map<string, PreorderGroup>();
  for (const card of queue.preorders ?? []) {
    const date = card.commitment_date || "";
    const existing = groups.get(date);
    if (existing) {
      existing.cards.push(card);
    } else {
      groups.set(date, {
        date,
        label: card.commitment_date_display || date,
        cards: [card],
      });
    }
  }
  return [...groups.values()];
}

// ── Action affordances ─────────────────────────────────────────────────────

export type AffordanceRef =
  | "confirm"
  | "advance"
  | "reject"
  | "settle_cash"
  | "equipment_back"
  | "courier_back"
  | "undo_handoff"
  | "undo_ready"
  // O "Dispensar" do lembrete de chamar o entregador (aviso do cartão, não botão largo).
  | "dismiss_courier_reminder"
  | "ifood_accept_retry"
  // O "Resolver" da promessa em risco (aviso do cartão e linha da Fila): abre o diálogo.
  | "resolve_promise"
  // O "Chamar entregador" do cartão Pronto de entrega: abre o sheet de chamar (#2876).
  | "call_courier";

export interface Affordance {
  ref: AffordanceRef;
  label: string;
  icon: string;
  priority: "primary" | "secondary" | "danger";
  /** Needs a typed reason/amount → the surface opens a small dialog first. */
  needsInput: boolean;
  /** Afordância informativa: mostra o porquê, não aceita clique. */
  disabled?: boolean;
  /** Motivo completo (title/tooltip) quando desabilitada. */
  reason?: string;
}

/** Por que o cartão não deixa este gesto agora, ou "" quando deixa. A projeção desliga a
 *  ação com o porquê, pela mesma régua da porta (DEV-2026-1382): quem a porta recusaria
 *  recebe o botão desligado com o motivo, nunca a recusa depois do toque (DEV-2026-1398). */
export function cardActionRefusal(
  card: Pick<OrderCardProjection, "actions">,
  ref: string,
  fallback = "Você não pode fazer isso neste pedido.",
): string {
  const projected = card.actions?.find((item) => item.ref === ref);
  return projected && !projected.enabled ? projected.reason || fallback : "";
}

/** The actions a card offers, derived from the projection's pre-resolved flags.
 *  Order = visual priority (primary first). Mirrors the Admin action cell. */
export function cardAffordances(card: OrderCardProjection): Affordance[] {
  const projected = card.actions ?? [];
  // Saída tocada e ainda na janela: o gesto do card é o "Desfazer" da linha do
  // fato (``undoLine``), nenhum outro. Avançar de novo repetiria a saída.
  if (projected.some((a) => a.ref === "undo-handoff")) return [];
  const icons: Record<string, string> = {
    confirm: "lucide:check",
    advance: "lucide:arrow-right",
    reject: "lucide:x",
  };
  // ``priority: "menu"``: o "Marcar pronto" enquanto a Cozinha trabalha. O
  // pronto vem sozinho quando ela conclui (L1); o gesto à mão fica no menu do
  // pedido (detalhe), para a estação sem tela e o caso que o sistema não viu.
  const out: Affordance[] = projected
    .filter(
      (a) => a.ref !== "reject" && a.ref in icons && a.priority !== "menu",
    )
    .map((a) => ({
      ref: a.ref as AffordanceRef,
      // Avanço travado diz o que espera ("Aguardando o dia da encomenda"), não o
      // verbo que não vai acontecer: "Bloqueado" e "Iniciar preparo" no mesmo
      // cartão se contradiziam (beta 05/11, PDV2-03). O mesmo par do detalhe.
      label:
        a.ref === "advance" && !a.enabled && card.advance_block_label
          ? card.advance_block_label.replace(/…$/, "")
          : a.label,
      icon: a.enabled ? icons[a.ref]! : "lucide:clock",
      priority: a.enabled
        ? (a.priority as Affordance["priority"])
        : "secondary",
      needsInput: false,
      disabled: !a.enabled,
      reason: a.reason,
    }));
  // "Entregador voltou" fecha a saída inteira (entrega, dinheiro, troco e
  // maquininha): quando existe, é o ÚNICO gesto do card — os passos avulsos
  // (entregue, acertar, maquininha voltou) ficam no detalhe, para exceção.
  const courierBack = projected.find((a) => a.ref === "courier-back");
  if (courierBack) {
    return [
      {
        ref: "courier_back",
        label: courierBack.label,
        icon: "lucide:undo-2",
        priority: "primary",
        needsInput: true,
        disabled: !courierBack.enabled,
        reason: courierBack.reason,
      },
    ];
  }
  if (card.can_settle_delivery_cash) {
    const settle = projected.find(
      (action) => action.ref === "settle-delivery-cash",
    );
    out.push({
      ref: "settle_cash",
      label:
        card.fulfillment_type === "pickup"
          ? "Receber na retirada"
          : "Acertar entrega",
      icon: "lucide:banknote",
      priority: "secondary",
      needsInput: true,
      disabled: !settle?.enabled,
      reason:
        settle?.reason ||
        (!settle ? "Atualize o pedido para conferir o caixa." : ""),
    });
  }
  // A maquininha saiu e não voltou; sem acerto em dinheiro para marcar, o card
  // oferece o gesto sozinho (pedido em cartão, ou acerto já feito sem ela).
  if (card.equipment_back_pending) {
    out.push({
      ref: "equipment_back",
      label: "Maquininha voltou",
      icon: "lucide:smartphone-nfc",
      priority: "secondary",
      needsInput: false,
    });
  }
  const reject = projected.find((a) => a.ref === "reject");
  if (reject) {
    out.push({
      ref: "reject",
      label: reject.label,
      icon: "lucide:x",
      priority: "danger",
      needsInput: true,
      disabled: !reject.enabled,
      reason: reject.reason,
    });
  }
  return out;
}

/** Filter cards by a free-text query over ref, customer, items summary and
 *  the channel's own number (iFood #4994 when the ref was drawn instead). */
export function matchesQuery(
  card: OrderCardProjection,
  rawQuery: string,
): boolean {
  const q = rawQuery.trim().toLowerCase();
  if (!q) return true;
  return [
    card.ref,
    card.channel_display_id,
    card.customer_name,
    card.items_summary,
  ]
    .join(" ")
    .toLowerCase()
    .includes(q);
}

// ── Triage: channel filter, sort, view-mode (Arc 1) ─────────────────────────

export interface ChannelOption {
  ref: string;
  label: string;
  count: number;
}

/** Distinct channels present in the queue, with counts, for the filter control.
 *  Derived from the data so the control only ever offers channels that exist. O nome
 *  é o que o servidor manda em cada cartão (`channel_name`, o mesmo do detalhe): a tela
 *  não tem tabela de nomes de canal. */
export function channelOptions(cards: OrderCardProjection[]): ChannelOption[] {
  const found = new Map<string, { label: string; count: number }>();
  for (const c of cards) {
    const entry = found.get(c.channel_ref);
    if (entry) entry.count += 1;
    else found.set(c.channel_ref, { label: c.channel_name, count: 1 });
  }
  return [...found.entries()]
    .map(([ref, { label, count }]) => ({ ref, label, count }))
    .sort((a, b) => a.label.localeCompare(b.label, "pt-BR"));
}

/** `"all"` (or empty) matches everything; otherwise exact channel match. */
export function matchesChannel(
  card: OrderCardProjection,
  channel: string,
): boolean {
  return !channel || channel === "all" || card.channel_ref === channel;
}

// Fulfillment é o eixo que muda o FLUXO (rota vs balcão) — por isso é filtro de
// primeira classe no board, ao lado do canal (que é só a origem).
export type FulfillmentFilter = "all" | "delivery" | "pickup";

/** `"all"` matches everything; senão bate o fulfillment_type do card. */
export function matchesFulfillment(
  card: OrderCardProjection,
  mode: FulfillmentFilter,
): boolean {
  return mode === "all" || card.fulfillment_type === mode;
}

export type RealtimeState = "connecting" | "live" | "polling";

export interface RealtimeIndicatorView {
  label: string;
  /** O curto do selo quando a barra aperta (kit `OperatorLiveStatus`, degrau 2). */
  shortLabel?: string;
  /** true SÓ quando o SSE está aberto — a bolinha verde não mente. */
  live: boolean;
  dotClass: string;
  title: string;
}

/**
 * Como apresentar o estado de realtime do board (honestidade da resiliência): "ao vivo"
 * (verde) só com SSE aberto; caso contrário um sinal neutro de que o board ainda atualiza
 * sozinho, a cada 30s (poll) — nunca prometendo tempo-real que não há.
 */
export function realtimeIndicator(state: RealtimeState): RealtimeIndicatorView {
  if (state === "live") {
    return {
      label: "Ao vivo",
      live: true,
      dotClass: "bg-success",
      title: "Recebendo atualizações em tempo real",
    };
  }
  if (state === "connecting") {
    return {
      label: "Conectando…",
      live: false,
      dotClass: "bg-warning",
      title: "Estabelecendo tempo real; enquanto isso, atualiza a cada 30 s",
    };
  }
  return {
    label: "Atualiza sozinho a cada 30 s",
    shortLabel: "A cada 30 s",
    live: false,
    dotClass: "bg-muted-foreground/40",
    title: "Sem tempo real; o painel atualiza sozinho a cada 30 s",
  };
}

/** A fonte do som é a projeção canônica após o refresh, nunca o sinal SSE cru. */
export function treatableOrderRefs(
  queue: TwoZoneQueueProjection | null,
): Set<string> {
  if (!queue) return new Set();
  // Encomenda futura pode até ter ação administrativa disponível (aceitar,
  // corrigir, cancelar), mas não é trabalho do turno de agora. Incluí-la aqui
  // fazia o sino do Gestor tocar no instante da venda, embora o próprio board a
  // colocasse corretamente em "Encomendas". Quando a data chega, a projeção (e,
  // quando aplicável, o despertador do lifecycle) leva o card ao fluxo do dia;
  // só então ele entra neste conjunto e a atenção toca uma única vez. A exceção é a
  // promessa em risco: ela pede alguém agora, na data que for, e a Fila já a mostra.
  const cards = [
    ...queue.intake,
    ...queue.prep,
    ...queue.expedition_pickup,
    ...queue.expedition_delivery,
    ...queue.expedition_delivery_transit,
    ...(queue.ifood_negotiation_orders ?? []),
    ...preordersAtRisk(queue),
  ];
  return new Set(treatableCards(cards).map((card) => card.ref));
}

/** O que a régua do "tratável" lê do cartão. Estrutural de propósito: as zonas do quadro
 *  e as negociações do iFood chegam com tipos diferentes do mesmo contrato. */
type TreatableSource = Pick<
  OrderCardProjection,
  "ref" | "attention" | "kitchen_released_at_iso"
>;

/** Os cartões que pedem alguém agora: os do "Precisa de você" da Fila, que o servidor
 *  decide (`attention`). Decisão do dono (21/11/2026, #2758 item 3): o som segue a Fila.
 *  Antes a tela tinha régua própria (o gesto disponível), e as duas divergiam: o pedido
 *  em preparo com a Cozinha trabalhando tocava, e o pedido novo sem estoque, a negociação
 *  do iFood e a promessa em risco não. A encomenda do dia que espera a hora da Cozinha
 *  não pede ninguém, e o servidor já a deixa fora (WP-G02, P1-04). */
function treatableCards<C extends TreatableSource>(cards: C[]): C[] {
  return cards.filter((card) => Boolean(card.attention));
}

/** As encomendas da lista "Encomendas" cuja promessa está em risco. */
function preordersAtRisk(queue: TwoZoneQueueProjection): OrderCardProjection[] {
  return (queue.preorders ?? []).filter((card) => card.attention === PROMISE_ATTENTION);
}

const PROMISE_ATTENTION = "promise";
const PROMISE_MARK = "@promessa";
const IFOOD_ACCEPT_MARK = "@aceite-ifood";
const NEGOTIATION_MARK = "@negociacao:";
const KITCHEN_ARRIVAL_MARK = "@cozinha";
const LATE_MARK = "@atraso:";

/** As etapas de depois do aceite em que o pedido parado além da meta toca de novo
 *  (DEV-2026-1383). O aceite tem prazo e aviso próprios; a promessa em risco também. */
const LATE_STAGES = new Set([
  "start",
  "station",
  "mark_ready",
  "handoff",
  "dispatch",
  "courier_back",
  "settle",
]);

type LateSource = Pick<
  OrderCardProjection,
  "attention" | "attention_since_iso" | "goal_minutes"
>;

/** O instante em que o cartão passa da meta da etapa (a mesma régua do `goalTone` da
 *  Fila: o tempo na etapa chega à meta), ou `null` quando a etapa não conta atraso. */
export function stageLateAt(card: LateSource): number | null {
  if (!LATE_STAGES.has(card.attention) || !card.goal_minutes) return null;
  const since = Date.parse(card.attention_since_iso);
  return Number.isFinite(since) ? since + card.goal_minutes * 60_000 : null;
}

/** O cartão que passou da meta da etapa de depois do aceite, agora. */
export function isStageLate(card: LateSource, nowMs: number): boolean {
  const at = stageLateAt(card);
  return at !== null && at <= nowMs;
}

/** O próximo instante em que algum cartão da fila passa da meta (para tocar na hora). */
export function nextStageLateAt(
  queue: TwoZoneQueueProjection | null,
  nowMs: number,
): number | null {
  const ahead = attentionCards(queue)
    .map(stageLateAt)
    .filter((at): at is number => at !== null && at > nowMs);
  return ahead.length ? Math.min(...ahead) : null;
}

/** Os cartões da fila que passaram da meta da etapa de depois do aceite, agora. */
export function stageLateOrders(
  queue: TwoZoneQueueProjection | null,
  nowMs: number,
): OrderCardProjection[] {
  return attentionCards(queue).filter((card) => isStageLate(card, nowMs)) as OrderCardProjection[];
}

/** Os cartões da fila que podem pedir alguém, em todas as zonas. */
function attentionCards(queue: TwoZoneQueueProjection | null) {
  if (!queue) return [];
  return [
    ...queue.intake,
    ...queue.prep,
    ...queue.expedition_pickup,
    ...queue.expedition_delivery,
    ...queue.expedition_delivery_transit,
    ...(queue.ifood_negotiation_orders ?? []),
  ];
}

/** O que dizer do pedido que passou da meta: o que houve, o efeito e o gesto (O1). */
export function stageLateMessage(
  card: Pick<OrderCardProjection, "ref" | "attention" | "goal_minutes" | "goal_label">,
): string {
  const code = splitRef(card.ref).code;
  const deadline =
    card.goal_label && card.goal_label !== "no balcão"
      ? card.goal_label
      : `meta ${card.goal_minutes} min`;
  switch (card.attention) {
    case "start":
      return `${code} passou do prazo para iniciar (${deadline}) e o preparo não começou. Inicie o preparo.`;
    case "station":
      return `${code} passou do prazo de preparo (${deadline}) e falta o pronto da estação sem tela. Marque o pronto da estação.`;
    case "mark_ready":
      return `${code} passou do prazo de preparo (${deadline}) e o cliente está esperando. Marque pronto ou avise o cliente.`;
    case "handoff":
      return `${code} está no balcão além do prazo (${deadline}) e o cliente ainda não retirou. Entregue ou avise o cliente.`;
    case "dispatch":
      return `${code} passou do prazo da entrega (${deadline}) e ainda não saiu. Despache ou avise o cliente.`;
    case "courier_back":
      return `${code}: o entregador voltou e o acerto passou do prazo (${deadline}). Receba o dinheiro e a maquininha.`;
    default:
      return `${code}: o acerto da entrega passou do prazo (${deadline}). Acerte o dinheiro da entrega.`;
  }
}

/**
 * As chaves do aviso do Gestor: uma por fato que merece um toque, com o pedido de cada.
 *
 * O pedido comum tem uma chave só, o próprio ref. A encomenda ganha uma segunda quando
 * chega à Cozinha (`kitchen_released_at_iso`): quem a aceitou ontem já "viu" o ref, e
 * sem a segunda chave a chegada dela ao fluxo do dia passaria em silêncio. O pedido
 * que passa da meta da etapa (`isStageLate`) também é fato novo: uma chave por etapa.
 * O que nasce depois do aceite tem chave própria (`laterFactKey`).
 */
export function treatableAttentionKeys(
  queue: TwoZoneQueueProjection | null,
  nowMs = Date.now(),
): Map<string, string> {
  const keys = new Map<string, string>();
  if (!queue) return keys;
  const refs = treatableOrderRefs(queue);
  for (const card of [...attentionCards(queue), ...preordersAtRisk(queue)]) {
    if (!refs.has(card.ref)) continue;
    const later = laterFactKey(card);
    if (later) {
      keys.set(later, card.ref);
      continue;
    }
    const arrived = card.status === "accepted" && card.kitchen_released_at_iso;
    keys.set(arrived ? `${card.ref}${KITCHEN_ARRIVAL_MARK}` : card.ref, card.ref);
    if (isStageLate(card, nowMs))
      keys.set(`${card.ref}${LATE_MARK}${card.attention}:${card.attention_since_iso}`, card.ref);
  }
  return keys;
}

/** A chave do que nasce depois do aceite: a promessa em risco, o aceite que não chegou ao
 *  iFood e a negociação do iFood (uma por abertura). Quem aceitou o pedido de manhã já
 *  "viu" o ref, e sem chave própria o fato da tarde passaria em silêncio. O aviso fora do
 *  painel usa a mesma, para o que foi ouvido numa tela não tocar de novo na outra. */
export function laterFactKey(
  card: Pick<OrderCardProjection, "ref" | "attention" | "attention_since_iso">,
): string {
  switch (card.attention) {
    case PROMISE_ATTENTION:
      return `${card.ref}${PROMISE_MARK}`;
    case "ifood_accept":
      return `${card.ref}${IFOOD_ACCEPT_MARK}`;
    case "negotiation":
      return `${card.ref}${NEGOTIATION_MARK}${card.attention_since_iso}`;
    default:
      return "";
  }
}

/** O ref do pedido de uma chave de aviso (`treatableAttentionKeys`). */
export function attentionKeyRef(key: string): string {
  const opened = [LATE_MARK, NEGOTIATION_MARK].map((mark) => key.indexOf(mark)).find((at) => at >= 0);
  if (opened !== undefined) return key.slice(0, opened);
  const mark = [KITCHEN_ARRIVAL_MARK, PROMISE_MARK, IFOOD_ACCEPT_MARK].find((end) => key.endsWith(end));
  return mark ? key.slice(0, -mark.length) : key;
}

/** Onde mora o pedido que fez o aviso tocar: a zona do quadro, ou a lista de Encomendas
 *  (`zone` nulo), que fica fora das zonas. `null` quando ele já saiu da leitura. */
export function attentionCard(
  zones: readonly Pick<ZoneView, "key" | "cards">[],
  preorders: readonly Pick<PreorderGroup, "cards">[],
  ref_: string,
): { zone: ZoneView["key"] | null; card: OrderCardProjection } | null {
  for (const zone of zones) {
    const card = zone.cards.find((item) => item.ref === ref_);
    if (card) return { zone: zone.key, card };
  }
  const card = preorders.flatMap((group) => group.cards).find((item) => item.ref === ref_);
  return card ? { zone: null, card } : null;
}

/** A chave é a do atraso de uma etapa (`treatableAttentionKeys`)? */
export function isLateAttentionKey(key: string): boolean {
  return key.includes(LATE_MARK);
}

/** Refs que passaram de espera passiva para trabalho possível no Gestor. */
export function newlyTreatableOrderRefs(
  before: TwoZoneQueueProjection | null,
  after: TwoZoneQueueProjection | null,
): string[] {
  const prior = treatableOrderRefs(before);
  return [...treatableOrderRefs(after)].filter((ref) => !prior.has(ref));
}

/** Contagem por fulfillment na fila corrente (para os selos dos filtros). */
export function fulfillmentCounts(cards: OrderCardProjection[]): {
  delivery: number;
  pickup: number;
} {
  let delivery = 0;
  let pickup = 0;
  for (const c of cards) {
    if (c.fulfillment_type === "delivery") delivery++;
    else pickup++;
  }
  return { delivery, pickup };
}

export type SortKey = "arrival" | "urgency" | "recent";

export interface SortOption {
  key: SortKey;
  label: string;
}

// Um gesto, um nome: sair do modo de seleção chama-se assim no ⋯ e na barra de lote.
// "Concluir" ali mentia: no mesmo app é o rótulo de concluir o pedido entregue.
export const EXIT_SELECTION_LABEL = "Sair da seleção";

export const SORT_OPTIONS: SortOption[] = [
  { key: "arrival", label: "Chegada" },
  { key: "urgency", label: "Urgência" },
  { key: "recent", label: "Mais recentes" },
];

/** Order cards for display. `arrival` keeps the projection's own order (oldest
 *  first, as the backend serves it); `urgency` puts the longest-waiting on top;
 *  `recent` puts the newest arrivals on top. Pure — never mutates the input. */
export function sortCards(
  cards: OrderCardProjection[],
  key: SortKey,
): OrderCardProjection[] {
  const out = [...cards];
  if (key === "urgency") {
    out.sort((a, b) => b.elapsed_seconds - a.elapsed_seconds);
  } else if (key === "recent") {
    out.sort((a, b) => b.created_at_iso.localeCompare(a.created_at_iso));
  }
  return out;
}

/** A triagem da página: a busca, o canal, Entrega/Retirada e a ordem. */
export interface TriageOptions {
  query: string;
  channel: string;
  sort: SortKey;
  fulfillment?: FulfillmentFilter;
}

/** Apply channel filter + free-text query + sort to one zone's cards. The board
 *  and the table both render through this, so they always agree. */
export function triageCards(
  cards: OrderCardProjection[],
  opts: TriageOptions,
): OrderCardProjection[] {
  const fulfillment = opts.fulfillment ?? "all";
  const filtered = cards.filter(
    (c) =>
      matchesChannel(c, opts.channel) &&
      matchesFulfillment(c, fulfillment) &&
      matchesQuery(c, opts.query),
  );
  return sortCards(filtered, opts.sort);
}

/** A faixa "Aguardando pagamento" da coluna sob a mesma busca e os mesmos filtros dos
 *  cartões (#5189): a busca que acha um Pix recolhido o mostra ali, e só ele. */
export function triageAwaiting(
  zone: Pick<ZoneView, "awaiting">,
  opts: TriageOptions,
): OrderCardProjection[] {
  return zone.awaiting?.length ? triageCards(zone.awaiting, opts) : [];
}

/** Quantos pedidos a busca e os filtros deixam na tela: os cartões das colunas
 *  (`cards`, a triagem da página) e os recolhidos que a visão desenha na faixa
 *  "Aguardando pagamento" (`band`, #5189). O vazio "Nenhum pedido para os filtros
 *  atuais" só vale com zero aqui: contando só as colunas, a busca pelo código de um
 *  Pix recolhido dizia que não havia pedido. */
export function foundOnBoard(
  zones: readonly ZoneView[],
  cards: (zone: ZoneView) => OrderCardProjection[],
  band: (zone: ZoneView) => OrderCardProjection[],
): number {
  return zones.reduce((n, zone) => n + cards(zone).length + band(zone).length, 0);
}

/** "queue": a Grade, os cartões da Fila "Precisa de você" (um toque no controle de modo);
 *  "board": o painel de três colunas; "table": a Lista, a tabela densa. */
export type ViewMode = "queue" | "board" | "table";

export interface FlatRow {
  card: OrderCardProjection;
  zoneKey: ZoneView["key"];
  zoneTitle: string;
}

/** Flatten the three zones into one list (with the zone each card belongs to)
 *  for the dense table view. Preserves zone order, then per-zone order. */
export function flattenZones(zones: ZoneView[]): FlatRow[] {
  return zones.flatMap((z) =>
    z.cards.map((card) => ({ card, zoneKey: z.key, zoneTitle: z.title })),
  );
}

/** Serialise the (already triaged) queue rows to CSV — the operator's "saída"
 *  for a shift handover or a quick print. Pure so the columns/escaping are
 *  testable; the page owns the download. Escrito pelo kit (`readingCsvText`):
 *  ";" entre colunas e BOM, como a planilha em português lê. */
export function rowsToCsv(rows: FlatRow[]): string {
  return readingCsvText({
    header: [
      "Código",
      "Situação",
      "Canal",
      "Cliente",
      "Itens",
      "Total",
      "Tempo",
      "Atendente",
    ],
    rows: rows.map((r) => [
      r.card.ref,
      r.zoneTitle,
      r.card.channel_name ?? "",
      r.card.customer_name ?? "",
      r.card.items_summary ?? "",
      r.card.total_display ?? "",
      elapsedLabel(r.card.elapsed_seconds),
      r.card.assigned_operator ?? "",
    ]),
  });
}

// ── Keyboard shortcuts (Arc 3) ──────────────────────────────────────────────

export type BoardShortcut =
  "focus-search" | "refresh" | "toggle-view" | "cycle-sort" | "clear-filters";

/** Map a keydown's `key` to a board shortcut, or null if none. Pure so the
 *  mapping is testable; the page owns the side effects (focus, refresh, …) and
 *  the "ignore while typing" guard. */
export function resolveShortcut(key: string): BoardShortcut | null {
  switch (key) {
    case "/":
      return "focus-search";
    case "r":
    case "R":
      return "refresh";
    case "v":
    case "V":
      return "toggle-view";
    case "s":
    case "S":
      return "cycle-sort";
    case "Escape":
      return "clear-filters";
    default:
      return null;
  }
}

/** Cycle the sort key in the order the control lists them. */
export function nextSort(current: SortKey): SortKey {
  const i = SORT_OPTIONS.findIndex((o) => o.key === current);
  return SORT_OPTIONS[(i + 1) % SORT_OPTIONS.length]!.key;
}

// ── Bulk actions (Arc 4) ────────────────────────────────────────────────────

export type BulkAction = "confirm" | "advance";

/** Refs among the selected cards that can take the given bulk action right now,
 *  read from the projection's pre-resolved flags (the backend owns the gate, as
 *  always). Pure → the batch bar's enabled/count state is testable. */
export function bulkableRefs(
  cards: OrderCardProjection[],
  selected: ReadonlySet<string>,
  action: BulkAction,
): string[] {
  // Despacho que pede troco não entra no lote: precisa de um valor por pedido
  // (o servidor recusa sem ele), e o lote não tem onde perguntar. Nem o que sai
  // com maquininha: a escolha (ou a saída junto) mora no diálogo de saída.
  const can =
    action === "confirm"
      ? (c: OrderCardProjection) => c.can_confirm
      : (c: OrderCardProjection) =>
          c.can_advance && !dispatchAsksChange(c) && !c.dispatch_needs_machine;
  return cards.filter((c) => selected.has(c.ref) && can(c)).map((c) => c.ref);
}

// ── Pagamento (WP-G09) ──────────────────────────────────────────────────────

type PaymentSource = Pick<
  OrderCardProjection,
  "payment_method_label" | "payment_status_label"
>;

/**
 * O pagamento do pedido como o servidor o diz: o meio e a situação, numa frase.
 *
 * "Pix · Pago", "Cartão · Cobrança recusada", "Pix · Pagamento simulado, sem dinheiro",
 * "Dinheiro na entrega" (sem situação, quando ainda não há o que dizer). A mesma frase
 * do detalhe. O cartão escrevia só o meio, e "Pagamento simulado" e "Cobrança recusada"
 * existiam no servidor sem nunca chegar à tela (laudo do Gestor, P2-09).
 */
export function paymentLabel(card: PaymentSource): string {
  return joinFacts(card.payment_method_label, card.payment_status_label);
}

export interface PaymentAlert {
  label: string;
  color: "warning" | "error";
  icon: string;
}

/**
 * O pagamento que pede um olhar, para o cartão enxuto do Painel (que não tem a linha
 * do pagamento): só quando o tom do servidor é de aviso (`payment_tone`: o simulado, a
 * cobrança recusada, o que o canal não informou). Quem ainda espera o pagamento já tem
 * o fato na pílula do bloqueio ("Aguardando Pix", "Pix expirado", "Cobrança recusada"),
 * e não se repete aqui.
 */
export function paymentAlert(
  card: PaymentSource &
    Pick<OrderCardProjection, "payment_tone" | "payment_pending">,
): PaymentAlert | null {
  const tone = card.payment_tone;
  if (tone !== "warning" && tone !== "danger") return null;
  if (card.payment_pending) return null;
  const label = paymentLabel(card);
  if (!label) return null;
  return tone === "danger"
    ? { label, color: "error", icon: "i-lucide-triangle-alert" }
    : { label, color: "warning", icon: "i-lucide-circle-alert" };
}

// ── Troco da entrega (WP-9) ─────────────────────────────────────────────────
// O livro do caixa é a fonte (courier_out/courier_in); o card só traz os números
// e a frase pronta. Aqui mora o que a tela decide com eles: quando perguntar.

/** O próximo passo é "saiu para entrega" e a loja sugere troco: perguntar o
 *  valor antes de avançar (o servidor recusa com 409 se ninguém disser). */
export function dispatchAsksChange(
  card: Pick<OrderCardProjection, "next_status" | "change_out_suggested_q">,
): boolean {
  return card.next_status === "dispatched" && card.change_out_suggested_q > 0;
}

/** Um pedido pronto para sair para entrega pelas mãos do operador (candidato a ir junto). */
export function readyToDispatch(card: OrderCardProjection): boolean {
  const advance = (card.actions ?? []).find((a) => a.ref === "advance");
  return (
    card.status === "ready" &&
    card.fulfillment_type === "delivery" &&
    card.next_status === "dispatched" &&
    Boolean(advance?.enabled)
  );
}

/** Os outros pedidos prontos que podem ir na MESMA saída deste. */
export function tripCandidates(
  card: OrderCardProjection,
  cards: OrderCardProjection[],
): OrderCardProjection[] {
  return cards.filter(
    (other) => other.ref !== card.ref && readyToDispatch(other),
  );
}

export interface DispatchStep {
  ref: string;
  changeOut?: string;
  equipment?: string[];
  tripRef?: string;
}

/** A saída em passos: quem precisa de maquininha abre a saída (reserva a
 *  escolhida); os outros entram nela (``tripRef``) e a compartilham. */
export function dispatchSteps(
  cards: OrderCardProjection[],
  opts: { machineRef?: string; changeOut?: Record<string, string> } = {},
): DispatchStep[] {
  const anchor = cards.find((c) => c.dispatch_needs_machine) ?? cards[0];
  if (!anchor) return [];
  const change = (c: OrderCardProjection) =>
    dispatchAsksChange(c)
      ? {
          changeOut:
            (opts.changeOut?.[c.ref] ?? "").trim() ||
            moneyInput(c.change_out_suggested_q),
        }
      : {};
  return [
    {
      ref: anchor.ref,
      ...change(anchor),
      ...(anchor.dispatch_needs_machine && opts.machineRef
        ? { equipment: [opts.machineRef] }
        : {}),
    },
    ...cards
      .filter((c) => c.ref !== anchor.ref)
      .map((c) => ({ ref: c.ref, ...change(c), tripRef: anchor.ref })),
  ];
}

/** Um toque: sem troco a informar, sem outro pedido pronto para ir junto e,
 *  se precisa de maquininha, exatamente UMA livre (o sistema escolhe). Nulo = diálogo. */
export function oneTapDispatch(
  card: OrderCardProjection,
  cards: OrderCardProjection[],
): DispatchStep[] | null {
  if (dispatchAsksChange(card) || tripCandidates(card, cards).length)
    return null;
  if (!card.dispatch_needs_machine) return dispatchSteps([card]);
  const free = freeMachines(card.equipment_options);
  return free.length === 1
    ? dispatchSteps([card], { machineRef: free[0]!.ref })
    : null;
}

function joinRefs(refs: string[]): string {
  return refs.length <= 1
    ? (refs[0] ?? "")
    : `${refs.slice(0, -1).join(", ")} e ${refs[refs.length - 1]}`;
}

/** Nenhuma livre: onde elas estão ("As duas maquininhas estão na rua: pedidos 0415 e 0418."). */
export function machinesOutSentence(
  options: EquipmentOptionProjection[],
): string {
  const out = options.filter(
    (opt) => opt.ref.startsWith("card_machine:") && opt.order_ref,
  );
  if (!out.length) return "Nenhuma maquininha livre.";
  const refs = [...new Set(out.map((opt) => splitRef(opt.order_ref).code))];
  const subject =
    out.length === 1
      ? "A maquininha está na rua"
      : out.length === 2
        ? "As duas maquininhas estão na rua"
        : `As ${out.length} maquininhas estão na rua`;
  return `${subject}: ${refs.length === 1 ? "pedido" : "pedidos"} ${joinRefs(refs)}.`;
}

/** Os pedidos que "Entregador voltou" fecha, para a confirmação ("Fecha os pedidos 0415 e 0418."). */
export function courierReturnOrders(
  card: Pick<OrderCardProjection, "courier_return_orders">,
): string {
  const refs = (card.courier_return_orders ?? []).map(
    (ref) => splitRef(ref).code,
  );
  return refs.length > 1 ? `Fecha a saída dos pedidos ${joinRefs(refs)}.` : "";
}

/** A linha do card na rua: "Saiu com a maquininha Azul · junto com 0415". */
export function onRoadLine(
  card: Pick<OrderCardProjection, "equipment_label" | "trip_with">,
): string {
  const others = card.trip_with ?? [];
  const together = others.length
    ? `junto com ${joinRefs(others.map((ref) => splitRef(ref).code))}`
    : "";
  if (!card.equipment_label) return together ? `Saiu ${together}` : "";
  return joinFacts(card.equipment_label, together);
}

/** Sugestão do que deve ter voltado: TUDO o que saiu.
 *
 *  Regra da casa: o entregador nunca fica com troco, ele só leva e traz. Numa
 *  entrega de R$ 26 paga com nota de R$ 50 ele leva R$ 24 da gaveta, entrega os
 *  R$ 24 ao cliente e volta com a nota de R$ 50: R$ 26 são a venda
 *  (`cod_settled`) e R$ 24 são o troco voltando (`courier_in`). O que voltou é
 *  o valor integral que saiu.
 *
 *  ⚠️ Antes daqui saía `change_out_q − change_out_suggested_q`, que é zero no
 *  caso normal (levou exatamente o troco devido). O livro então registrava
 *  −24 · +26 · +0 = +2, enquanto a gaveta ganhava R$ 26 de verdade: R$ 24 de
 *  SOBRA FANTASMA a cada entrega com troco, e sobra fantasma é o esconderijo
 *  perfeito de uma falta real na contagem cega. O campo continua editável — o
 *  entregador pode voltar com menos, e aí a diferença tem dono e motivo. */
export function changeBackSuggestionQ(
  card: Pick<OrderCardProjection, "change_out_q">,
): number {
  return Math.max(0, card.change_out_q);
}

// ── Kitchen note tags ───────────────────────────────────────────────────────

/** Append a preset tag to the operator's kitchen note, preserving the free text.
 *  One tap stacks tags separated by ", ". Idempotent: a tag already present in the
 *  note isn't added again (case-insensitive), so repeated taps don't duplicate it.
 *  Pure → the tag buttons' behaviour is testable without a DOM. */
export function appendTag(current: string, tag: string): string {
  const t = tag.trim();
  const base = current.trim();
  if (!t) return base;
  if (!base) return t;
  if (base.toLowerCase().includes(t.toLowerCase())) return base;
  return `${base}, ${t}`;
}

// ── O cartão no desenho da v4 (UX-KIT-V2, `gestor-colunas4.html` e `gestor-fila4.html`) ──
//
// Seis significados de estado, só eles (SPEC4 §2): precisa de você (primary), em
// andamento (info), feito (success), bloqueado com motivo (error), o sistema fez
// (neutro, com ícone de automático) e atenção ao tempo (um número com intensidade).
// Aqui se decide só a palavra e o tom; o ciclo continua do servidor.

export type SealTone =
  "primary" | "info" | "success" | "warning" | "error" | "muted";

export interface CardSeal {
  label: string;
  tone: SealTone;
}

const SEAL_TONE: Record<string, SealTone> = {
  new: "primary",
  accepted: "info",
  preparing: "info",
  dispatched: "info",
  ready: "success",
  delivered: "success",
  completed: "success",
  cancelled: "error",
};

type SealSource = Pick<
  OrderCardProjection,
  "status" | "status_label" | "can_confirm" | "advance_block_reason" | "actions"
> &
  Partial<Pick<OrderCardProjection, "promise" | "advance_block_label" | "advance_block_waits">>;

/** Selo do canto do cartão. Bloqueio primeiro (o motivo vem escrito no cartão); depois
 *  "Novo" (a decisão pendente) e "Próximo" (o primeiro da Saída a sair); senão o estado.
 *  Quem só espera algo que anda sozinho (o lote ficar pronto, o Pix cair, o dia da
 *  encomenda) não é "Bloqueado": a espera saudável não usa cor de erro (WP-G08 e #2721
 *  item 9; a pílula diz o fato). */
export function cardSeal(
  card: SealSource,
  opts: { next?: boolean } = {},
): CardSeal {
  const advance = (card.actions ?? []).find(
    (a) => a.ref === "advance" && a.priority !== "menu",
  );
  if (card.advance_block_reason && advance && !advance.enabled && !blockWaits(card))
    return { label: "Bloqueado", tone: "error" };
  if (card.can_confirm) return { label: "Novo", tone: "primary" };
  if (opts.next) return { label: "Próximo", tone: "primary" };
  return { label: card.status_label, tone: SEAL_TONE[card.status] ?? "muted" };
}

/** A situação do pedido como predicado de "<REF> continua …" (frase do dono, 09/10/2026):
 *  "WEB-6 continua novo", "continua em preparo". O rótulo vem da projeção
 *  (`status_label`); só a inicial desce. "Saiu para entrega" é verbo, não adjetivo, e não
 *  cabe solto depois de "continua": entra como o nome do estado, entre aspas e com "em",
 *  igual ao selo do cartão ("H58 continua em “Saiu para entrega”"). Nada de apelido: a
 *  frase cita o estado com o nome que o operador vê (dono, 09/10/2026).
 *  Sem rótulo, devolve "" e a frase cai na forma sem situação. */
export function situationAfterContinua(
  statusLabel: string | null | undefined,
): string {
  const label = (statusLabel ?? "").trim();
  if (!label) return "";
  if (/^saiu\b/i.test(label)) return `em “${label}”`;
  return label.charAt(0).toLocaleLowerCase("pt-BR") + label.slice(1);
}

/** "há 9 min": o tempo do pedido em palavras, como na v4. Abaixo de um minuto, "agora". */
export function agoLabel(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return "agora";
  const m = Math.floor(s / 60);
  if (m < 60) return `há ${m} min`;
  return `há ${elapsedLabel(s).replace(/(\d+)m$/, "$1 min")}`;
}

export interface CardClock {
  text: string;
  tone: TimerTone;
  /** Prazo correndo (confirmação otimista): o leitor de tela ouve como relógio. */
  countdown: boolean;
}

type ClockSource = Pick<
  OrderCardProjection,
  | "confirmation_deadline_iso"
  | "confirmation_action"
  | "elapsed_seconds"
  | "timer_class"
> &
  Partial<
    Pick<
      OrderCardProjection,
      "ready_at_iso" | "dispatched_at_iso" | "kitchen_release_label"
    >
  >;

/** Segundos desde um instante ISO do servidor; `null` quando o instante não existe. */
export function secondsSince(
  iso: string | undefined,
  nowMs: number,
): number | null {
  const at = iso ? Date.parse(iso) : Number.NaN;
  return Number.isFinite(at)
    ? Math.max(0, Math.round((nowMs - at) / 1000))
    : null;
}

/** A linha do tempo do canto: o prazo, quando há ("aceita sozinho em 2:40"); no pronto,
 *  desde quando está pronto ("pronto há 6 min"); na rua, desde a saída ("na rua há 18
 *  min"); senão, o decorrido desde a chegada ("há 9 min"). Um relógio só: quanto falta
 *  decide; quanto passou, não. Na encomenda, a chegada é a chegada à Cozinha: o servidor
 *  conta `elapsed_seconds` dali, nunca da compra (WP-G02, P1-05). */
export function cardClock(card: ClockSource, nowMs: number): CardClock {
  const left = confirmationRemainingLabel(
    card.confirmation_deadline_iso,
    nowMs,
  );
  if (left) {
    const verb =
      card.confirmation_action === "cancel"
        ? "cancela sozinho em"
        : "aceita sozinho em";
    return {
      text: `${verb} ${left}`,
      tone: deadlineTone(card.confirmation_deadline_iso, nowMs),
      countdown: true,
    };
  }
  // A encomenda que espera a hora da Cozinha não tem tempo a contar: o cartão diz a
  // hora em que ela chega (`kitchenWait`), e o relógio fica mudo.
  if (kitchenWait(card))
    return { text: "", tone: timeTone("on_time"), countdown: false };
  const tone = timerTone(card.timer_class as OrderTimerClass);
  const ready = secondsSince(card.ready_at_iso, nowMs);
  if (ready !== null)
    return {
      text: ready < 60 ? "pronto agora" : `pronto ${agoLabel(ready)}`,
      tone: timeTone("ready"),
      countdown: false,
    };
  const road = secondsSince(card.dispatched_at_iso, nowMs);
  if (road !== null)
    return {
      text: road < 60 ? "saiu agora" : `na rua ${agoLabel(road)}`,
      tone,
      countdown: false,
    };
  return { text: agoLabel(card.elapsed_seconds), tone, countdown: false };
}

/** "3 volumes" quando quem embalou declarou; senão a contagem de itens ("2 itens").
 *  Volume nunca é deduzido: sem declaração, o cartão conta itens. */
export function packLabel(
  card: Pick<OrderCardProjection, "items_count"> &
    Partial<Pick<OrderCardProjection, "volumes">>,
): string {
  const volumes = card.volumes ?? 0;
  if (volumes > 0) return `${volumes} ${volumes === 1 ? "volume" : "volumes"}`;
  if (!card.items_count) return "";
  return `${card.items_count} ${card.items_count === 1 ? "item" : "itens"}`;
}

/** O primeiro nome, quando o "nome" do cliente é mesmo um nome (não telefone nem vazio). */
export function customerFirstName(name: string): string {
  const clean = (name || "").trim();
  if (!clean || /\d/.test(clean)) return "";
  return clean.split(/\s+/)[0] ?? "";
}

function joinNames(names: string[]): string {
  return names.length <= 1
    ? (names[0] ?? "")
    : `${names.slice(0, -1).join(", ")} e ${names[names.length - 1]}`;
}

/** As estações que ainda devem este pedido ("Cafés e Lanches"); vazio sem Cozinha ou
 *  com todas prontas. O cartão diz "Aguardando Cafés e Lanches", sem barra: o que
 *  importa é quem falta, não a fração. */
export function kitchenWaiting(kitchen: OrderCardProjection["kitchen"]): string {
  if (!kitchen) return "";
  return joinNames(
    kitchen.stations.filter((s) => s.state !== "done").map((s) => s.station_name),
  );
}

const PRODUCTION_STATE: Record<string, string> = {
  planned: "não começou",
  started: "em andamento",
  finished: "concluída",
  void: "cancelada",
};

/** Pedido que já tem o produto na mão: o vínculo com o lote não diz mais nada. */
const PRODUCT_IN_HAND = new Set([
  "ready",
  "dispatched",
  "delivered",
  "completed",
  "cancelled",
]);

type ProductionSource = Pick<OrderCardProjection, "awaiting_work_orders"> &
  Partial<
    Pick<OrderCardProjection, "promise" | "status" | "advance_block_reason">
  >;

/**
 * O lote que o pedido espera, uma frase por produto.
 *
 * Duas fontes falavam do mesmo lote, e a mais antiga não sabia a hora nem o que fazer
 * (P2-19). Agora vale uma só por pedido:
 *
 * - com a leitura da promessa (`card.promise`, WP-G08), as frases são as dela, com a
 *   hora do lote: "Baguete de tradição: O lote de hoje não começou. Fica pronto às
 *   12h.". O item em risco não entra (tem o aviso "Promessa em risco"), nem a frase
 *   que o bloqueio "Esperando o lote" já escreve;
 * - sem ela, vale o vínculo do pedido com o lote ("Produção de Croissant: não
 *   começou"), só enquanto o pedido ainda espera o produto. Em pedido pronto a linha
 *   era mentira: o vínculo fica gravado depois que o pão saiu.
 */
export function productionLines(
  card: ProductionSource,
): Array<{ ref: string; text: string }> {
  if (card.promise) return promiseWaitLines(card);
  if (card.status && PRODUCT_IN_HAND.has(card.status)) return [];
  return card.awaiting_work_orders.map((wo) => ({
    ref: wo.ref,
    text: `Produção de ${wo.recipe_name}: ${PRODUCTION_STATE[wo.status] ?? wo.status_label.toLowerCase()}`,
  }));
}

/** A Saída: o primeiro cartão com o gesto da saída à mão é o "Próximo". */
export function nextOutRef(cards: OrderCardProjection[]): string {
  const first = cards.find(
    (card) =>
      card.status === "ready" &&
      (card.actions ?? []).some(
        (a) => a.ref === "advance" && a.enabled && a.priority !== "menu",
      ),
  );
  return first?.ref ?? "";
}

/** O gesto da saída de um cartão no celular (F7, dono 09/10/2026): o mesmo ato do botão
 *  largo, com o código, porque no deslize e no polegar o cartão não está todo à vista.
 *  "Entregar U13 a Ana", "Entregar U13" (sem nome), "Despachar M09". Nulo quando o
 *  cartão não tem a saída à mão (ainda não pronto, pagamento segurando, já saiu). */
export function exitGesture(
  card: OrderCardProjection,
): { action: AffordanceRef; label: string } | null {
  if (card.status !== "ready") return null;
  const advance = cardAffordances(card).find(
    (aff) =>
      aff.ref === "advance" && aff.priority === "primary" && !aff.disabled,
  );
  if (!advance) return null;
  const code = splitRef(card.ref).code;
  if (card.next_status === "dispatched")
    return { action: "advance", label: `Despachar ${code}` };
  if (card.fulfillment_type === "pickup") {
    const name = customerFirstName(card.customer_name);
    return {
      action: "advance",
      label: name ? `Entregar ${code} a ${name}` : `Entregar ${code}`,
    };
  }
  return { action: "advance", label: `${advance.label} ${code}` };
}

/** A dica dos gestos no fim da coluna do celular: só o que vale ali, com o verbo de
 *  cada lado. "Deslize à direita para entregar, à esquerda para Atender · puxe para
 *  atualizar". Sem gesto nenhum, só o puxar. */
export function swipeHint(
  zoneKey: string,
  cards: OrderCardProjection[],
  canManage: boolean,
): string {
  const verbs = [
    ...new Set(
      cards.flatMap((card) => {
        const gesture = exitGesture(card);
        return gesture ? [gesture.label.split(" ")[0]!.toLowerCase()] : [];
      }),
    ),
  ];
  const right = verbs.length ? `à direita para ${verbs.join(" ou ")}` : "";
  const left = canManage
    ? zoneKey === "intake"
      ? "Atender ou Recusar"
      : "Atender"
    : "";
  if (right && left)
    return `Deslize ${right}, à esquerda para ${left} · puxe para atualizar`;
  if (right) return `Deslize ${right} · puxe para atualizar`;
  if (left) return `Deslize para ${left} · puxe para atualizar`;
  return "Puxe para atualizar";
}

/** O excedente da Saída larga vira número: "prontos esperando (K44, T18)". */
export function waitingStripText(cards: OrderCardProjection[]): string {
  if (!cards.length) return "";
  const codes = cards.slice(0, 4).map((card) => splitRef(card.ref).code);
  const more = cards.length > 4 ? ", …" : "";
  // "prontos" só quando todos estão prontos (a Saída também guarda o que saiu para entrega).
  const ready = cards.every((card) => card.status === "ready");
  const noun = ready
    ? cards.length === 1
      ? "pronto esperando"
      : "prontos esperando"
    : "esperando";
  return `${noun} (${codes.join(", ")}${more})`;
}

/** A frase curta da coluna recolhida: a urgência que sobrevive ao recolher.
 *  Atrasados primeiro; na Entrada, o prazo mais curto ("aceita sozinho em 1:10"). */
export function stripSummary(
  zoneKey: ZoneView["key"],
  cards: OrderCardProjection[],
  nowMs: number,
): { text: string; tone: "warning" | "late" | "" } {
  const late = cards.filter(
    (card) => timerTone(card.timer_class as OrderTimerClass) === "late",
  ).length;
  if (late)
    return {
      text: late === 1 ? "1 atrasado" : `${late} atrasados`,
      tone: "late",
    };
  if (zoneKey === "intake") {
    let best: { left: number; card: OrderCardProjection } | null = null;
    for (const card of cards) {
      const ms = Date.parse(card.confirmation_deadline_iso || "");
      if (Number.isNaN(ms)) continue;
      const left = ms - nowMs;
      if (left > 0 && (!best || left < best.left)) best = { left, card };
    }
    if (best)
      return { text: cardClock(best.card, nowMs).text, tone: "warning" };
  }
  return { text: "", tone: "" };
}

// ── Maquininhas na rua (cabeçalho do Gestor) ───────────────────────────────

/** "1 maquininha na rua", "2 maquininhas na rua": o rótulo do botão do cabeçalho. */
export function equipmentOutLabel(count: number): string {
  return count === 1 ? "1 maquininha na rua" : `${count} maquininhas na rua`;
}

/** Com quem a maquininha está: "Pedido A47 · Maria · saiu às 14:20". */
export function equipmentOutLine(
  item: Pick<
    EquipmentOutProjection,
    "order_ref" | "customer_name" | "out_at" | "shared_with"
  >,
): string {
  const outMs = item.out_at ? Date.parse(item.out_at) : Number.NaN;
  const refs = [item.order_ref, ...(item.shared_with ?? [])].map(
    (ref) => splitRef(ref).code,
  );
  return joinFacts(
    refs.length > 1 ? `Pedidos ${joinRefs(refs)}` : `Pedido ${refs[0]}`,
    item.customer_name,
    Number.isFinite(outMs) ? `saiu às ${formatClock(outMs, STORE_TIME_ZONE)}` : "",
  );
}

// ── Uma corrida para várias entregas (cabeçalho do Gestor) ─────────────────

/**
 * O cartão Pronto de entrega que dá para chamar agora (#2876, gesto 3 para 2): o
 * "Chamar entregador" vira o gesto principal do cartão e abre o MESMO sheet das
 * Entregas. O gesto que era principal (o "Despachar" de quem leva por conta própria)
 * segue no cartão, como secundário.
 */
export function withCourierCall(affordances: Affordance[], canCall: boolean): Affordance[] {
  if (!canCall) return affordances;
  return [
    { ref: "call_courier", label: "Chamar entregador", icon: "lucide:bike", priority: "primary", needsInput: false },
    ...affordances.map((aff) => (aff.priority === "primary" ? { ...aff, priority: "secondary" as const } : aff)),
  ];
}

/**
 * A faixa da Saída (decisão 4 = A do dono): "Aguardando entregador: 5", abrindo a parte
 * "A coletar". Some sem ninguém aguardando; com a contagem desconhecida, só sem número.
 */
export function waitingBandText(waiting: number | null | undefined): string {
  if (waiting === null) return "Aguardando entregador";
  if (!waiting) return "";
  return `Aguardando entregador: ${waiting}`;
}

/** Quantos pedidos uma corrida leva (espelho de `courier.MAX_RIDE_STOPS`). */
export const MAX_RIDE_STOPS = 4;

/**
 * O atalho do Painel para a página Entregas, onde se juntam as corridas (F5):
 * "Montar corridas (2 sugeridas)", com quantas o plano da casa sugere agora.
 */
export function buildRidesLabel(suggested: number): string {
  if (suggested < 1) return "Montar corridas";
  return `Montar corridas (${suggested} ${suggested === 1 ? "sugerida" : "sugeridas"})`;
}
