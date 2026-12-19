// NO DIÁLOGO DO SUPORTE, O BLOCO QUE AGRUPA CAMPOS É CARTÃO `soft`, SEM BORDA (D1: a superfície
// do diálogo faz o papel do cartão de fora), e o campo dentro dele é branco no claro pela regra do
// kit (DEV-2026-1442). Triagem, Decisão do dono, Compromisso de dev e Novo chamado eram `section`
// e `div` com `rounded border`. O fundo de cada campo se resolve pelas classes renderizadas, pela
// variável que o ancestral declara (`[--field:...]`) e pelos tokens de `operator-theme.css`.
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { mountSuspended } from "@nuxt/test-utils/runtime";
import { afterEach, describe, expect, it, vi } from "vitest";
import { nextTick, ref } from "vue";

import SupportPanel from "../../app/components/SupportPanel.vue";

const THEME = readFileSync(resolve(dirname(fileURLToPath(import.meta.url)), "../../app/assets/css/operator-theme.css"), "utf8");
const ROOT: Record<string, string> = Object.fromEntries(
  [...THEME.matchAll(/(?:^|\n):root\s*\{([\s\S]*?)\n\}/g)].flatMap((b) =>
    [...b[1]!.matchAll(/--([\w-]+):\s*(#[0-9a-fA-F]{6}|var\(--[\w-]+\))\s*;/g)].map((m) => [m[1]!, m[2]!])),
);

function fieldTone(field: Element): string {
  expect([...field.classList], "o campo pinta `bg-field`").toContain("bg-field");
  const tone = (value: string, from: Element | null): string => {
    const name = value.match(/^var\(--([\w-]+)\)$/)?.[1];
    if (!name) return value.toLowerCase();
    for (let el = from; el; el = el.parentElement) {
      const own = [...el.classList].map((c) => c.match(/^\[--([\w-]+):(.+)\]$/)).find((m) => m?.[1] === name);
      if (own) return tone(own[2]!, el.parentElement);
    }
    expect(ROOT[name], `token --${name}`).toBeDefined();
    return tone(ROOT[name]!, null);
  };
  return tone("var(--field)", field);
}

const FIELDS = "input:not([type=checkbox]):not([type=hidden]), textarea, button[role=combobox]";

/** O bloco que leva o campo: o ancestral mais próximo com borda (o `div` antigo) ou com o fundo do `soft`. */
function expectSoftBlock(anchor: Element, label: string) {
  const block = anchor.parentElement!.closest<HTMLElement>("[class~='border'], [class*='bg-elevated/50']")!;
  expect(block, `${label}: o bloco no diálogo`).not.toBeNull();
  const fields = [...block.querySelectorAll(FIELDS)];
  expect(fields.length, `${label}: campos no bloco`).toBeGreaterThan(0);
  for (const field of fields) expect(fieldTone(field), `${label}: campo dentro do bloco do diálogo não é branco`).toBe("#ffffff");
  expect(block.className.split(/\s+/).filter((c) => /^border(-|$)/.test(c)), `${label}: o bloco tem borda`).toEqual([]);
  expect(block.dataset.slot, `${label}: o bloco é cartão do kit`).toBe("root");
}

const BASE = {
  ref: "SUP-1", audience: "staff", type: "bug", priority: "normal", subject: "Impressora", description: "Não imprime",
  context: {}, requester: "Ana", requester_role: "Caixa", assignee: null, sla_due: null, review_at: null,
  approved_by: null, approved_at: null, approval_basis: "", ledger_ref: "", resolution: "",
  created_at: "2026-12-19T10:00:00Z", updated_at: "2026-12-19T10:00:00Z", closed_at: null, messages: [], decisions: [],
};
const ALL = { create: true, triage: true, view_all: true, approve: true, link_dev: true, audit: true };
const ticket = ref<Record<string, unknown> | null>(null);
const tickets = ref<unknown[]>([]);
const capabilities = ref({ ...ALL });
const noop = vi.fn();
vi.mock("../../app/composables/useSupport", () => ({
  useSupport: () => ({
    tickets, ticket, capabilities, pending: ref(false), error: ref(""), loaded: ref(true),
    load: noop, select: noop, create: noop, reply: noop, triage: noop, decide: noop, linkDev: noop, clear: noop,
  }),
}));

let mounted: Awaited<ReturnType<typeof mountSuspended>> | null = null;
afterEach(() => {
  mounted?.unmount();
  mounted = null;
  document.body.innerHTML = "";
});

const heading = (text: string) => [...document.body.querySelectorAll("h4")].find((h) => h.textContent?.trim() === text)!;
const button = (text: string) => [...document.body.querySelectorAll("button")].find((b) => b.textContent?.trim() === text)!;

describe("Suporte: o bloco de campos do diálogo é soft sem borda e o campo é branco", () => {
  it("Triagem e Decisão do dono (com o motivo aberto)", async () => {
    ticket.value = { ...BASE, status: "triage" };
    mounted = await mountSuspended(SupportPanel, { props: { open: true }, attachTo: document.body });
    expectSoftBlock(heading("Triagem"), "Triagem");
    button("Recusar").click();
    await nextTick();
    expectSoftBlock(heading("Decisão do dono"), "Decisão do dono");
  });

  it("Compromisso de dev", async () => {
    ticket.value = { ...BASE, status: "approved" };
    mounted = await mountSuspended(SupportPanel, { props: { open: true }, attachTo: document.body });
    expectSoftBlock(heading("Compromisso de dev"), "Compromisso de dev");
  });

  it("Novo chamado", async () => {
    ticket.value = null;
    mounted = await mountSuspended(SupportPanel, { props: { open: true }, attachTo: document.body });
    button("Novo chamado").click();
    await nextTick();
    expectSoftBlock(document.body.querySelector("textarea[placeholder^='O que aconteceu?']")!, "Novo chamado");
  });
});
