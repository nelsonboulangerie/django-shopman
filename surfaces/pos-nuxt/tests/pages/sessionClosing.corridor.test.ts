import { describe, expect, it, vi } from "vitest";
import { flushPromises } from "@vue/test-utils";
import { mockNuxtImport, mountSuspended, registerEndpoint } from "@nuxt/test-utils/runtime";

import ClosingPage from "~/pages/session/closing.vue";
import type { DayClosingProjection } from "~/types/closing";

// V4-PDV (`fim-do-dia.jpg`): o fim do dia é um corredor de três passos. Contar a
// vitrine leva ao resumo (peças, nunca reais), e o resumo pergunta do dia estranho
// quando o sistema notou um sinal. Selar continua sendo um gesto só, confirmado.

function projection(overrides: Partial<DayClosingProjection> = {}): DayClosingProjection {
  return {
    today: "2026-10-03",
    today_display: "03/10",
    items: [
      { sku: "BAG", name: "Baguete", classification: "keep" },
      { sku: "CRO", name: "Croissant", classification: "expired" },
    ],
    has_items: true,
    already_closed: false,
    existing_closing_display: "",
    reconciliation_errors: [],
    pending_production: [],
    has_pending_production: false,
    upcoming_preorders: [],
    has_upcoming_preorders: false,
    pending_episodes: [{ id: 7, signal: "nenhuma venda entre 14h e 16h", window_display: "14:05 → 16:20" }],
    episode_options: [
      { ref: "chuva", label: "Chuva", hint: "" },
      { ref: "evento", label: "Evento", hint: "" },
    ],
    has_pending_episodes: true,
    ...overrides,
  };
}

let servido: DayClosingProjection;
registerEndpoint("/api/v1/backstage/closing/", () => ({ closing: servido }));
// Os comandos passam pelo `usePosAction` (CSRF, re-gate): é nele que a resposta chega.
const { call } = vi.hoisted(() => ({ call: vi.fn(async () => ({ ok: true })) }));
mockNuxtImport("usePosAction", () => () => ({ call }));

async function openScreen(closing: DayClosingProjection) {
  servido = closing;
  clearNuxtData("day-closing");
  // A contagem mora no estado do app para sobreviver ao "Sair" (PDV-04): cada
  // cenário começa de uma contagem vazia.
  clearNuxtState((key) => key.startsWith("pos-closing:"));
  return mountSuspended(ClosingPage, { attachTo: document.body });
}

const PENDING = [
  {
    ref: "WO-2026-00023",
    output_sku: "PCHOC",
    status: "planned",
    status_label: "Planejada",
    quantity: "36",
    target_date: "2026-10-03",
    target_date_display: "03/10",
    is_overdue: false,
  },
];

describe("Fim do dia em corredor", () => {
  it("três passos no topo, com estado e sem valor", async () => {
    const page = await openScreen(projection());
    // O stepper do kit, o mesmo da Nova encomenda (DEV-2026-1446): só mostra.
    const steps = page.findAll("[data-closing-steps] [data-slot='item']");
    expect(steps.map((s) => s.find("[data-slot='title']").text().replace(/, pronta$/, ""))).toEqual([
      "1. Fechar caixa",
      "2. Contar a vitrine",
      "3. Fechar o dia",
    ]);
    expect(steps[1]!.attributes("aria-current")).toBe("true");
    expect(steps[1]!.find("[data-slot='description']").text()).toContain("0 de 2");
    expect(page.findAll("[data-closing-steps] [data-slot='trigger']").every((t) => t.attributes("disabled") !== undefined)).toBe(true);
    expect(page.find("[data-closing-steps]").text()).not.toContain("R$");
  });

  it("uma sobra negativa permanece visível e impede revisar a contagem", async () => {
    const page = await openScreen(projection());
    const [bag, cro] = page.findAll("input[data-count-input]");
    await bag!.setValue("-1");
    await cro!.setValue("0");
    expect((bag!.element as HTMLInputElement).value).toBe("-1");
    expect(bag!.attributes("aria-invalid")).toBe("true");
    expect(page.text()).toContain("Informe zero ou uma quantidade inteira positiva.");
    expect(page.find("[data-closing-review]").attributes("disabled")).toBeDefined();
    await bag!.setValue("1");
    expect(bag!.attributes("aria-invalid")).not.toBe("true");
    expect(page.find("[data-closing-review]").attributes("disabled")).toBeUndefined();
    page.unmount();
  });

  it("contar tudo leva ao resumo em peças, e o resumo pergunta do dia estranho", async () => {
    const page = await openScreen(projection());
    const [bag, cro] = page.findAll("input[data-count-input]");
    await bag!.setValue("22");
    await cro!.setValue("9");
    expect(page.find("[data-closing-review]").text()).toContain("Contei 31 peças");
    await page.find("[data-closing-review]").trigger("click");
    expect(page.find("[data-closing-day]").exists()).toBe(true);
    const showcase = page.find("[data-closing-showcase]").text();
    expect(showcase).toContain("Ficam para amanhã");
    expect(showcase).toContain("22 peças");
    expect(showcase).toContain("9 peças");
    expect(page.find("[data-closing-production]").text()).toContain("todos os lotes de hoje fechados");
    expect(page.find("[data-closing-cash]").text()).toContain("valores só na auditoria");
    expect(page.text()).not.toContain("R$");
    const episode = page.find("[data-closing-episode]");
    expect(episode.text()).toContain("nenhuma venda entre 14h e 16h");
    expect(episode.text()).toContain("Chuva");
    expect(page.find("[data-closing-seal]").text()).toContain("Fechar o dia 03/10");
  });

  it("o resumo lê o turno fechado com as causas prováveis; sem diferença nem veredito para quem a loja não deixa ver", async () => {
    const page = await openScreen(projection({
      cash_review: [{
        shift_id: 3,
        terminal_label: "PDV principal",
        closed_display: "Fechado às 19:02 por joyce",
        causes: [
          { kind: "high_change", label: "Troco maior que a venda", detail: "Venda PDV-T1 às 14:10: recebidos R$ 100,00 para R$ 12,00, troco de R$ 88,00." },
          { kind: "drawer_no_sale", label: "Gaveta aberta sem venda", detail: "Às 15:20 por fran: conferir troco." },
        ],
        difference_display: "",
      }],
    }));
    const [bag, cro] = page.findAll("input[data-count-input]");
    await bag!.setValue("22");
    await cro!.setValue("9");
    await page.find("[data-closing-review]").trigger("click");

    const review = page.find("[data-closing-cash-review]");
    expect(review.text()).toContain("PDV principal · Fechado às 19:02 por joyce");
    expect(review.findAll("[data-closing-cash-cause]").map((li) => li.text())).toEqual([
      "Troco maior que a venda: Venda PDV-T1 às 14:10: recebidos R$ 100,00 para R$ 12,00, troco de R$ 88,00.",
      "Gaveta aberta sem venda: Às 15:20 por fran: conferir troco.",
    ]);
    expect(review.find("[data-closing-cash-difference]").exists()).toBe(false);
    expect(review.find("[data-closing-cash-verdict]").exists()).toBe(false);
    page.unmount();
  });

  it("o dono lê a diferença e o veredito juntos; turno sem causa diz que o livro não mostra nada", async () => {
    const page = await openScreen(projection({
      cash_review: [{
        shift_id: 4, terminal_label: "PDV principal", closed_display: "Fechado às 19:02 por dono",
        causes: [], difference_display: "-R$ 20,00",
        verdict: "outside", verdict_display: "Fora da tolerância de R$ 2,00",
      }],
    }));
    const [bag, cro] = page.findAll("input[data-count-input]");
    await bag!.setValue("1");
    await cro!.setValue("1");
    await page.find("[data-closing-review]").trigger("click");

    const review = page.find("[data-closing-cash-review]");
    expect(review.find("[data-closing-cash-difference]").text().replace(/\s+/g, " ")).toBe("Diferença: -R$ 20,00. Fora da tolerância de R$ 2,00");
    expect(review.find('[data-closing-cash-verdict="outside"]').exists()).toBe(true);
    expect(review.text()).toContain("Nada no livro deste turno que costume explicar diferença.");
    page.unmount();
  });

  it("a resposta do dia estranho vai para o serviço do episódio, com o detalhe", async () => {
    call.mockClear();
    const page = await openScreen(projection());
    for (const input of page.findAll("input[data-count-input]")) await input.setValue("1");
    await page.find("[data-closing-review]").trigger("click");
    await page.find('[data-closing-episode] input').setValue("temporal às 14h");
    const chuva = page.findAll("[data-closing-episode] button").find((b) => b.text().includes("Chuva"))!;
    await chuva.trigger("click");
    await flushPromises();
    expect(call).toHaveBeenCalledWith("/api/v1/backstage/closing/episodes/7/", {
      body: { kind_ref: "chuva", note: "temporal às 14h" },
    });
  });

  it("sem sinal, nenhuma pergunta: o resumo segue sem formulário em branco", async () => {
    const page = await openScreen(projection({ pending_episodes: [], episode_options: [], has_pending_episodes: false }));
    for (const input of page.findAll("input[data-count-input]")) await input.setValue("0");
    await page.find("[data-closing-review]").trigger("click");
    expect(page.find("[data-closing-episode]").exists()).toBe(false);
  });
});

describe("Fim do dia: o que foi contado sobrevive ao Sair (beta 05/11, PDV-04)", () => {
  it("sair e voltar mantém as contagens da vitrine e o passo", async () => {
    const page = await openScreen(projection());
    const [bag, cro] = page.findAll("input[data-count-input]");
    await bag!.setValue("17");
    await cro!.setValue("3");
    page.unmount();

    clearNuxtData("day-closing");
    const back = await mountSuspended(ClosingPage);
    const values = back.findAll("input[data-count-input]").map((input) => (input.element as HTMLInputElement).value);
    expect(values).toEqual(["17", "3"]);
    expect(back.find("[data-closing-review]").text()).toContain("Contei 20 peças");
    back.unmount();
  });
});

describe("Fim do dia: produção aberta impede selar (decisão do dono, 05/11)", () => {
  it("o selo abre a liberação em vez de fechar, e não manda nada ao servidor", async () => {
    call.mockClear();
    const page = await openScreen(
      projection({ pending_production: PENDING as never, has_pending_production: true, pending_episodes: [], has_pending_episodes: false }),
    );
    for (const input of page.findAll("input[data-count-input]")) await input.setValue("0");
    await page.find("[data-closing-review]").trigger("click");
    await page.find("[data-closing-seal]").trigger("click");
    await flushPromises();

    expect(call).not.toHaveBeenCalled();
    const release = document.body.querySelector("[data-closing-release]");
    expect(release?.textContent).toContain("Uma ordem de produção segue aberta.");
    expect(release?.textContent).toContain("WO-2026-00023");
    const ask = document.body.querySelector<HTMLButtonElement>("[data-closing-release-ask]");
    // Sem o porquê, não há o que o gerente assinar.
    expect(ask?.disabled).toBe(true);
    page.unmount();
  });

  it("o diálogo do gerente diz que o dia fecha e não reabre", async () => {
    // A liberação sela direto, sem o "Fechar o dia?" do caminho comum: a
    // consequência tem de estar onde o PIN é digitado.
    call.mockClear();
    const page = await openScreen(
      projection({ pending_production: PENDING as never, has_pending_production: true, pending_episodes: [], has_pending_episodes: false }),
    );
    for (const input of page.findAll("input[data-count-input]")) await input.setValue("0");
    await page.find("[data-closing-review]").trigger("click");
    await page.find("[data-closing-seal]").trigger("click");
    await flushPromises();
    const reason = document.body.querySelector<HTMLTextAreaElement>("[data-closing-release-reason]");
    reason!.value = "o lote da noite segue no forno";
    reason!.dispatchEvent(new Event("input"));
    await flushPromises();
    document.body.querySelector<HTMLButtonElement>("[data-closing-release-ask]")!.click();
    await flushPromises();
    const auth = document.body.querySelector("[data-drawer-manager-auth]");
    expect(auth?.textContent).toContain("Uma ordem de produção segue aberta.");
    expect(auth?.textContent).toContain("fecha e não reabre.");
    expect(call).not.toHaveBeenCalled();
    page.unmount();
  });

  it("o resumo diz que fechar pede o gerente, sem o selo 'automático'", async () => {
    const page = await openScreen(
      projection({ pending_production: PENDING as never, has_pending_production: true, pending_episodes: [], has_pending_episodes: false }),
    );
    for (const input of page.findAll("input[data-count-input]")) await input.setValue("0");
    await page.find("[data-closing-review]").trigger("click");
    const card = page.find("[data-closing-production]").text();
    expect(card).toContain("Fechar o dia pede a liberação de um gerente.");
    expect(card).not.toContain("automático");
    expect(page.find("[data-closing-production-resolve]").exists()).toBe(true);
    page.unmount();
  });
});

const READY = [
  {
    ref: "NB-261121-W77",
    customer_name: "Ana",
    promised_display: "Combinado para 15h",
    state: "resolve",
    reason: "",
    money_sentence: "R$ 13,00 serão estornados ao Pix do cliente.",
    revision: "rev-w77",
  },
  {
    ref: "NB-261121-K10",
    customer_name: "Caio",
    promised_display: "Combinado para 17h30",
    state: "in_time",
    reason: "A retirada foi combinada para as 17h30: o não retirado libera às 18h30.",
    money_sentence: "",
    revision: "",
  },
];

const OPEN = [
  {
    ref: "NB-261121-P05",
    customer_name: "Rita",
    status_label: "Em preparo",
    promised_display: "Combinado para 16h",
    path: "conclude_or_cancel",
    path_sentence: "Já está na Cozinha: conclua ou cancele no Gestor.",
  },
  {
    ref: "NB-261121-N02",
    customer_name: "",
    status_label: "Novo",
    promised_display: "",
    path: "cancel_or_reschedule",
    path_sentence: "Cancele ou remarque no Gestor.",
  },
];

// Decisão da coordenação em 22/11/2026, reversível: o fechamento AVISA e oferece o
// gesto em lote, não trava (substitui o padrão da resposta 5 de 17/11).
describe("Fim do dia: pedido aberto avisa e não trava (#2684, #3169)", () => {
  async function toTheDay(overrides: Partial<DayClosingProjection>) {
    const page = await openScreen(projection({ pending_episodes: [], has_pending_episodes: false, ...overrides }));
    for (const input of page.findAll("input[data-count-input]")) await input.setValue("0");
    await page.find("[data-closing-review]").trigger("click");
    return page;
  }

  it("os prontos não retirados ficam no topo do dia, cada um com o valor dele, e o atalho em lote", async () => {
    const page = await toTheDay({ pending_ready_orders: READY as never });

    const day = page.find("[data-closing-day]").element;
    const card = page.find("[data-closing-ready-orders]");
    // No topo: antes do caixa e da vitrine.
    expect(day.compareDocumentPosition(card.element) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(card.element.compareDocumentPosition(page.find("[data-closing-cash]").element) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    const text = card.text();
    expect(text).toContain("Um pedido pronto passou do prazo e não foi retirado.");
    expect(text).toContain("Fechar o dia não depende disso.");
    expect(text).toContain("NB-261121-W77 · Ana");
    expect(text).toContain("R$ 13,00 serão estornados ao Pix do cliente.");
    expect(text).toContain("Vira não retirado");
    expect(card.find("[data-closing-ready-resolve-all]").text()).toContain("Encerrar todos como não retirado");
    // A frase conta o que está embaixo dela: o que ainda espera vai para um bloco próprio, sem atalho.
    expect(card.findAll("[data-closing-ready-order]").map((row) => row.attributes("data-closing-ready-order"))).toEqual(["resolve"]);
    expect(text).not.toContain("Ainda no prazo");
    const waiting = page.find("[data-closing-ready-waiting]");
    expect(waiting.text()).toContain("Um pedido pronto ainda espera a retirada. Ele não impede fechar o dia.");
    expect(waiting.text()).toContain("Ainda no prazo");
    expect(waiting.find("[data-closing-ready-resolve-all]").exists()).toBe(false);
    page.unmount();
  });

  it("fechar o dia não pede o gerente por causa deles", async () => {
    call.mockClear();
    const page = await toTheDay({ pending_ready_orders: READY as never, pending_open_orders: OPEN as never });

    await page.find("[data-closing-seal]").trigger("click");
    await flushPromises();
    expect(document.body.textContent).not.toContain("Encerrar como não retirado");
    expect(call).not.toHaveBeenCalledWith("/api/v1/backstage/closing/not-picked-up/", expect.anything());
    page.unmount();
  });

  it("o atalho em lote abre o gerente, que diz o que a assinatura faz e que o dia segue aberto", async () => {
    call.mockClear();
    const page = await toTheDay({ pending_ready_orders: READY as never });

    await page.find("[data-closing-ready-resolve-all]").trigger("click");
    await flushPromises();
    const auth = document.body.querySelector("[data-drawer-manager-auth]");
    expect(auth?.textContent).toContain("Encerrar como não retirado");
    expect(auth?.textContent).toContain("Um pedido pronto passou do prazo e não foi retirado.");
    expect(auth?.textContent).toContain("O dia segue aberto.");
    expect(auth?.textContent).not.toContain("fecha e não reabre");
    expect(call).not.toHaveBeenCalled();
    page.unmount();
  });

  it("só pedido no prazo: o aviso diz que nenhum impede, e não há atalho", async () => {
    const page = await toTheDay({ pending_ready_orders: [READY[1]] as never });

    expect(page.find("[data-closing-ready-orders]").exists()).toBe(false);
    expect(page.find("[data-closing-ready-waiting]").text()).toContain("Um pedido pronto ainda espera a retirada. Ele não impede fechar o dia.");
    expect(page.find("[data-closing-ready-resolve-all]").exists()).toBe(false);
    page.unmount();
  });

  it("os que não ficaram prontos aparecem com o caminho de cada um", async () => {
    const page = await toTheDay({ pending_open_orders: OPEN as never });

    const card = page.find("[data-closing-open-orders]").text();
    expect(card).toContain("2 pedidos seguem abertos e aparecem de novo no Gestor amanhã.");
    expect(card).toContain("aparecem de novo no Gestor amanhã");
    expect(card).toContain("Fechar o dia não depende deles.");
    expect(card).toContain("NB-261121-P05 · Rita");
    expect(card).toContain("Em preparo");
    expect(card).toContain("Já está na Cozinha: conclua ou cancele no Gestor.");
    expect(card).toContain("Cancele ou remarque no Gestor.");
    expect(page.findAll("[data-closing-open-order]").map((row) => row.attributes("data-closing-open-order"))).toEqual([
      "conclude_or_cancel",
      "cancel_or_reschedule",
    ]);
    expect(card).not.toContain("R$");
    page.unmount();
  });
});
