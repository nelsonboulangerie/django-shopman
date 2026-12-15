// O cenário das jornadas do Gestor no celular (#3825, `phoneJourneys.spec.ts`), com o
// cookie `e2e_journey=on`. Um estado por arquivo de spec (cookie `e2e_ns`), como o das
// corridas da casa.
//
// Quatro pedidos, cada um no ponto da jornada que o celular repete:
//   - W1 (Marta, 10 Kuro Pan): a fila do lote de hoje até a vaga paga. O que acontece
//     fora do Gestor (a Produção finaliza o lote, a cliente confirma a vaga e paga) chega
//     por `POST /e2e/journey/w1?stage=<etapa>`, como o worker faria chegar;
//   - J2 (Lia, Pix pago): recusar com motivo, lendo o destino do dinheiro;
//   - P1 (Rui, Pix por pagar): a busca acha o pedido recolhido em "Aguardando pagamento";
//   - J7 (Ana Ferreira, concluído ontem): achar no Histórico, ampliando o período.
//
// O cartão segue a projeção de HOJE do servidor, inclusive no que ela erra: na fila,
// antes de existir cobrança, `awaits_online_payment` vem verdadeiro, porque a régua
// (`shop/policies/order_payment.awaits_online_payment`) só pergunta se o dinheiro
// entrou (medido em 14/12/2026, #5185). Quem conserta o servidor muda
// `QUEUED_AWAITS_PIX` para `false`, e a entrada `KNOWN` do spec que deixou de quebrar
// reprova até sair da lista. Enquanto isso, o spec prova que a quebra é só essa: com
// `POST /e2e/journey/server?queued_awaits_pix=false` o cenário responde como o servidor
// consertado responderia, e o passo inteiro tem de passar.
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));

/** A régua de hoje do servidor para o pedido na fila, sem cobrança (#5185). */
export const QUEUED_AWAITS_PIX = true;

export const W1_REF = "WEB-20261201-0X83";
export const J2_REF = "WEB-20261201-0A11";
export const P1_REF = "WEB-20261201-0P19";
export const J7_REF = "WEB-20261130-0R07";

const W1_STAGES = ["fermata", "confirming", "confirmed", "accepted"];
// Os selos e as frases do servidor (`backstage/projections/order_queue._WAITLIST_LABELS`,
// `shop/services/operator_orders._waitlist_wait_reason`).
const WAITLIST_LABELS = {
  fermata: "Na fila de espera",
  confirming: "Aguardando o cliente confirmar",
  confirmed: "Confirmado pelo cliente",
};
const FERMATA_REASON = "Na fila de espera: o pedido espera o lote ficar pronto. Nada foi cobrado do cliente.";
const CONFIRMING_REASON = "O lote ficou pronto e a vez é do cliente: ele tem até 10:15 para confirmar a vaga. Nada foi cobrado ainda.";

const nsOf = (req) => (req.headers.cookie || "").match(/(?:^|;\s*)e2e_ns=([\w-]+)(?:;|$)/)?.[1] ?? "";
const freshState = () => ({ w1: "fermata", queuedAwaitsPix: QUEUED_AWAITS_PIX, rejected: false, posts: [], workstations: null });
const stores = new Map();
function journeyStore(req) {
  const ns = nsOf(req);
  if (!stores.has(ns)) stores.set(ns, freshState());
  return stores.get(ns);
}

const minutesAgo = (n) => new Date(Date.now() - n * 60_000).toISOString();
const minutesAhead = (n) => new Date(Date.now() + n * 60_000).toISOString();

function action(ref, label, { enabled = true, reason = "", priority = "primary", revision = "journey" } = {}) {
  return {
    ref, kind: "mutation", label, priority, enabled, reason, href: "", method: "POST",
    payload_schema: { base_revision: `${revision}-${ref}` }, idempotency: "required", confirmation: {},
  };
}

function w1Card(base, stage, queuedAwaitsPix) {
  const queued = stage === "fermata" || stage === "confirming";
  const accepted = stage === "accepted";
  const confirmed = stage === "confirmed";
  const reason = stage === "fermata" ? FERMATA_REASON : stage === "confirming" ? CONFIRMING_REASON : "";
  const waitlist = accepted ? "confirmed" : stage;
  return {
    ...base,
    ref: W1_REF,
    status: accepted ? "accepted" : "new",
    status_label: accepted ? "Aceito" : "Novo",
    customer_name: "Marta",
    items_summary: "10× Kuro Pan",
    items_count: 10,
    total_display: "R$ 220,00",
    created_at_iso: minutesAgo(1),
    elapsed_seconds: 60,
    payment_method: "pix",
    payment_method_label: "Pix",
    payment_status: queued ? "" : "captured",
    payment_pending: queued,
    can_confirm: confirmed,
    can_advance: accepted,
    next_status: accepted ? "preparing" : "accepted",
    waitlist_state: waitlist,
    waitlist_label: WAITLIST_LABELS[waitlist],
    awaiting_work_orders: stage === "fermata"
      ? [{ ref: "WO-KURO-0001", status: "started", status_label: "Em andamento", output_sku: "KURO-PAN", recipe_name: "Kuro Pan",
        planned_qty: "9", finished_qty: "0", progress_pct: 50 }]
      : [],
    actions: accepted
      ? [action("advance", "Iniciar preparo", { revision: stage })]
      : [
          action("confirm", "Aceitar", { enabled: confirmed, reason, revision: stage }),
          action("reject", "Recusar", { priority: "secondary", revision: stage }),
        ],
    awaits_online_payment: queued ? queuedAwaitsPix : false,
    attention: confirmed ? "confirm" : accepted ? "start" : "",
    attention_since_iso: confirmed || accepted ? minutesAgo(0) : "",
    goal_minutes: confirmed ? 5 : 0,
    goal_label: confirmed ? "meta 5 min" : "",
    confirmation_deadline_iso: confirmed ? minutesAhead(5) : "",
    confirmation_action: "cancel",
  };
}

function newCard(base, fields) {
  return {
    ...base,
    status: "new",
    status_label: "Novo",
    payment_method: "pix",
    payment_method_label: "Pix",
    can_advance: false,
    next_status: "accepted",
    attention_since_iso: "",
    goal_minutes: 0,
    goal_label: "",
    ...fields,
  };
}

const j2Card = (base) => newCard(base, {
  ref: J2_REF,
  customer_name: "Lia",
  items_summary: "2× Croissant · 1× Pão de campanha",
  items_count: 3,
  total_display: "R$ 37,40",
  created_at_iso: minutesAgo(2),
  elapsed_seconds: 120,
  payment_status: "captured",
  payment_pending: false,
  can_confirm: true,
  actions: [action("confirm", "Aceitar"), action("reject", "Recusar", { priority: "secondary" })],
  awaits_online_payment: false,
  attention: "confirm",
  attention_since_iso: minutesAgo(2),
  goal_minutes: 5,
  goal_label: "meta 5 min",
  confirmation_deadline_iso: minutesAhead(3),
  confirmation_action: "confirm",
});

const p1Card = (base) => newCard(base, {
  ref: P1_REF,
  customer_name: "Rui",
  items_summary: "1× Baguete",
  items_count: 1,
  total_display: "R$ 14,00",
  created_at_iso: minutesAgo(3),
  elapsed_seconds: 180,
  payment_status: "pending",
  payment_pending: true,
  can_confirm: false,
  actions: [],
  awaits_online_payment: true,
  attention: "",
});

function journeyCards(base, state) {
  const intake = [p1Card(base)];
  const prep = [];
  if (!state.rejected) intake.unshift(j2Card(base));
  (state.w1 === "accepted" ? prep : intake).unshift(w1Card(base, state.w1, state.queuedAwaitsPix));
  return { intake, prep };
}

function journeyQueue(queue, base, state) {
  const { intake, prep } = journeyCards(base, state);
  return {
    queue: {
      ...queue,
      intake,
      prep: [...prep, ...queue.prep],
      total_count: queue.prep.length + intake.length + prep.length,
    },
  };
}

function j7Order(base, extra) {
  return {
    ...base,
    ...extra,
    ref: J7_REF,
    status: "completed",
    status_label: "Concluído",
    customer_name: "Ana Ferreira",
    items_summary: "1× Pão de campanha · 2× Croissant",
    items_count: 3,
    total_display: "R$ 41,80",
    payment_method: "pix",
    payment_method_label: "Pix",
    payment_status: "captured",
    payment_pending: false,
    can_confirm: false,
    can_advance: false,
    next_status: "",
    actions: [],
    attention: "",
    attention_since_iso: "",
    can_cancel: false,
    pending: [],
  };
}

const isoDay = (date) => date.toISOString().slice(0, 10);
function dayBefore(iso) {
  const date = new Date(`${iso}T12:00:00Z`);
  date.setUTCDate(date.getUTCDate() - 1);
  return isoDay(date);
}

/** O Histórico: Ana Ferreira fechou ontem. No período padrão (hoje), nada; ampliado, ela. */
function historyPayload(url) {
  const params = new URL(url, "http://mock").searchParams;
  const today = params.get("date_to") || isoDay(new Date());
  const from = params.get("date_from") || today;
  const q = (params.get("q") || "").trim().toLowerCase();
  const yesterday = dayBefore(today);
  const found = (!q || "ana ferreira".includes(q) || J7_REF.toLowerCase().includes(q)) && from <= yesterday;
  const items = found
    ? [{
        ref: J7_REF, status: "completed", status_label: "Concluído", status_tone: "success", channel_ref: "web",
        channel_label: "Loja online", customer_label: "Ana Ferreira", fulfillment: "pickup", fulfillment_label: "Retirada",
        payment_method: "pix", payment_label: "Pix", total_q: 4180, total_display: "R$ 41,80",
        closed_at: `${yesterday}T14:20:00-03:00`, closed_display: "ontem, 14:20", closed_label: "Fechado ontem às 14:20",
        money_outcome: "", money_outcome_pending: false,
      }]
    : [];
  const single = from === today;
  return {
    history: {
      date_from: from, date_to: today, today, period_label: single ? "hoje" : "últimos 28 dias", query: q, sku: "", sku_name: "",
      facets: [], items, page: 1, page_size: 30, total: items.length, has_next: false,
      total_label: items.length ? "1 pedido" : single ? "Nenhum pedido fechado hoje" : "Nenhum pedido neste recorte",
    },
    generated_at: new Date().toISOString(),
    contract_version: 1,
  };
}

// Postos: o cadastro gravado do Django real (fixture da matriz visual do Gestor).
const recorded = JSON.parse(readFileSync(join(here, "../visual/fixtures/recorded-django.json"), "utf8"));
function workstations(state) {
  if (!state.workstations) state.workstations = JSON.parse(JSON.stringify(recorded["/api/v1/backstage/workstations/"]));
  return state.workstations;
}

/**
 * Atende o pedido do cenário das jornadas e devolve `true` quando respondeu.
 * `ctx`: `{ base, queue, detailExtra, readBody, json }` do mock principal.
 */
export function journeyRoute(req, res, ctx) {
  const url = req.url || "";
  const { json } = ctx;
  const state = journeyStore(req);

  if (/\/e2e\/journey\/?(\?|$)/.test(url)) {
    if (req.method === "DELETE") stores.set(nsOf(req), freshState());
    json(res, 200, journeyStore(req));
    return true;
  }
  const server = url.match(/\/e2e\/journey\/server\/?\?queued_awaits_pix=(true|false)/)?.[1];
  if (server) {
    state.queuedAwaitsPix = server === "true";
    json(res, 200, state);
    return true;
  }
  const stage = url.match(/\/e2e\/journey\/w1\/?\?stage=(\w+)/)?.[1];
  if (stage) {
    if (!W1_STAGES.includes(stage)) json(res, 400, { detail: `etapa desconhecida: ${stage}` });
    else {
      state.w1 = stage;
      json(res, 200, state);
    }
    return true;
  }
  if (/\/backstage\/orders\/history\/?(\?|$)/.test(url)) {
    json(res, 200, historyPayload(url));
    return true;
  }
  if (/\/backstage\/workstations\/?(\?|$)/.test(url)) {
    if (req.method !== "POST") {
      json(res, 200, workstations(state));
      return true;
    }
    ctx.readBody(req).then((body) => {
      const current = workstations(state);
      const kind = current.kinds.find((k) => k.kind === body.kind);
      state.posts.push({ path: "workstations", body });
      current.workstations.push({
        ref: `posto-${current.workstations.length + 1}`, label: body.label, kind: body.kind, kind_label: kind?.label ?? body.kind,
        has_cash_desk: false, context_label: `Posto ${body.label}`, is_active: true, devices: [],
      });
      json(res, 201, current);
    });
    return true;
  }
  const gesture = url.match(/\/backstage\/orders\/([A-Z0-9-]+)\/(confirm|reject)\/?(\?|$)/);
  if (gesture && req.method === "POST") {
    ctx.readBody(req).then((body) => {
      const [, ref, op] = gesture;
      state.posts.push({ path: `${ref}/${op}`, body });
      if (ref === W1_REF && op === "confirm" && state.w1 === "confirmed") state.w1 = "accepted";
      else if (ref === J2_REF && op === "reject") state.rejected = true;
      else return json(res, 409, { detail: "O pedido mudou de estado antes da ação chegar.", outcome: "not_applied" });
      json(res, 200, { ok: true, outcome: "applied", ref });
    });
    return true;
  }
  if (/\/backstage\/orders\/?(\?|$)/.test(url)) {
    json(res, 200, journeyQueue(ctx.queue, ctx.base, state));
    return true;
  }
  const detailRef = url.match(/\/backstage\/orders\/([A-Z0-9-]+)\/?(\?|$)/)?.[1];
  if (!detailRef) return false;
  const { intake, prep } = journeyCards(ctx.base, state);
  const card = [...intake, ...prep].find((item) => item.ref === detailRef);
  if (card) {
    const money = card.ref === J2_REF
      ? {
          cancel_money_effect: "R$ 37,40 voltam ao Pix do cliente.",
          items: [
            { sku: "CROISSANT", name: "Croissant", qty: "2", unit_price_display: "R$ 11,70", total_display: "R$ 23,40" },
            { sku: "CAMPANHA", name: "Pão de campanha", qty: "1", unit_price_display: "R$ 14,00", total_display: "R$ 14,00" },
          ],
        }
      : {};
    json(res, 200, { order: { ...card, ...ctx.detailExtra, pending: [], ...money } });
    return true;
  }
  if (detailRef === J7_REF) {
    json(res, 200, { order: j7Order(ctx.base, ctx.detailExtra) });
    return true;
  }
  return false;
}
