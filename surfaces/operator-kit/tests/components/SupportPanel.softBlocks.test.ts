// NO SUPORTE, TODO BLOCO DENTRO DO DIÁLOGO É CARTÃO `soft`, SEM BORDA (D1: "cartão de topo
// outline; cartão dentro de cartão soft sem borda"; a superfície do diálogo faz o papel do cartão
// de fora). O #5538 trocou os blocos com campo (Triagem, Decisão do dono, Compromisso de dev, Novo
// chamado); os blocos sem campo (Contexto do chamado, cada mensagem, Decisões) seguiam com
// `rounded border` e fundo de classe ao lado deles: duas linguagens no mesmo painel.
// Invariante: nenhum bloco do chamado aberto tem borda nem cor de fundo escrita na tela; cada um
// é o cartão `soft` do kit (`data-slot="root"`, o fundo que o tema dá ao `soft`).
import { mountSuspended } from "@nuxt/test-utils/runtime";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ref } from "vue";

import SupportPanel from "../../app/components/SupportPanel.vue";

const TICKET = {
  ref: "SUP-7", audience: "internal", type: "bug", priority: "normal", status: "triage",
  subject: "Impressora", description: "Não imprime", requester: "Ana", requester_role: "Caixa",
  context: { app: "pos", screen: "Venda", terminal_ref: "CX-1" },
  assignee: null, sla_due: null, review_at: null, approved_by: null, approved_at: null, approval_basis: "",
  ledger_ref: "", resolution: "", created_at: "2026-12-19T10:00:00Z", updated_at: "2026-12-19T10:00:00Z",
  closed_at: null,
  messages: [
    { id: 1, author: "Ana", body: "A impressora não imprime.", internal_note: false, channel: "app", ai_meta: {}, created_at: "2026-12-19T10:00:00Z" },
    { id: 2, author: "Bia", body: "Já troquei o cabo.", internal_note: true, channel: "app", ai_meta: {}, created_at: "2026-12-19T10:05:00Z" },
  ],
  decisions: [{ id: 1, decided_by: "Dono", decision: "defer", reason: "depois do Natal", created_at: "2026-12-19T10:10:00Z" }],
};
const ticket = ref<Record<string, unknown> | null>(null);
const capabilities = ref({ create: true, triage: true, view_all: true, approve: true, link_dev: true, audit: true });
const noop = vi.fn();
vi.mock("../../app/composables/useSupport", () => ({
  useSupport: () => ({
    tickets: ref([]), ticket, capabilities, pending: ref(false), error: ref(""), loaded: ref(true),
    load: noop, select: noop, create: noop, reply: noop, triage: noop, decide: noop, linkDev: noop, clear: noop,
  }),
}));

let mounted: Awaited<ReturnType<typeof mountSuspended>> | null = null;
afterEach(() => {
  mounted?.unmount();
  mounted = null;
  document.body.innerHTML = "";
});

const classes = (el: Element) => [...el.classList];
/** O bloco de um texto: o ancestral que é filho direto da coluna (o chamado ou a conversa). */
function blockOf(el: Element | null | undefined, column: Element): Element | null {
  for (let node = el ?? null; node; node = node.parentElement) if (node.parentElement === column) return node;
  return null;
}
const isBorder = (c: string) => /^border(?:-[trblxy])?(?:-\d+|-default)?$/.test(c);

/** O bloco: cartão do kit, `soft` (o fundo do tema), sem borda e sem fundo escrito na tela. */
function expectSoftCard(block: Element | null | undefined, label: string) {
  expect(block, `${label}: o bloco existe`).toBeTruthy();
  const el = block as HTMLElement;
  expect(classes(el).filter(isBorder), `${label}: o bloco do Suporte tem borda`).toEqual([]);
  expect(el.dataset.slot, `${label}: o bloco é cartão do kit`).toBe("root");
  expect(classes(el).filter((c) => c.startsWith("bg-")), `${label}: o fundo é o do cartão soft`).toEqual(["bg-elevated/50"]);
}

describe("Suporte: Contexto, mensagens e Decisões são cartão soft sem borda, como os blocos de campo", () => {
  it("chamado aberto com contexto, mensagem, nota interna e decisão", async () => {
    ticket.value = { ...TICKET };
    mounted = await mountSuspended(SupportPanel, { props: { open: true }, attachTo: document.body });
    const panel = document.body.querySelector("[data-support-ticket]")!;
    expect(panel).not.toBeNull();

    const contextLabel = [...panel.querySelectorAll("button")].find((b) => b.textContent?.trim() === "Contexto do chamado");
    expectSoftCard(blockOf(contextLabel, panel), "Contexto do chamado");

    const thread = panel.querySelector("[data-support-thread]")!;
    for (const body of ["A impressora não imprime.", "Já troquei o cabo."]) {
      const text = [...thread.querySelectorAll("p")].find((p) => p.textContent?.trim() === body);
      expectSoftCard(blockOf(text, thread), `mensagem "${body}"`);
    }
    // A nota interna segue dita pelo rótulo, na cor do aviso.
    expect(thread.textContent).toContain("Nota interna");

    const decisions = [...panel.querySelectorAll("h4")].find((h) => h.textContent?.trim() === "Decisões");
    expectSoftCard(blockOf(decisions, panel), "Decisões");

    // Nenhum bloco do chamado aberto tem moldura de classe (a linguagem é uma só).
    const framed = [...panel.querySelectorAll<HTMLElement>("div, section, article")].filter((el) => classes(el).some((c) => c === "border" || c === "border-default"));
    expect(framed.map((el) => el.outerHTML.slice(0, 80)), "bloco do Suporte com borda").toEqual([]);
  });
});
