import { mockNuxtImport, mountSuspended, registerEndpoint } from "@nuxt/test-utils/runtime";
import { flushPromises, type VueWrapper } from "@vue/test-utils";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { computed, ref } from "vue";

import SessionPage from "~/pages/session/index.vue";
import type { POSProjection } from "~/types/pos";
import { makeProjection } from "../composables/_posSaleHarness";

// "Corrigir fundo" (prévia aprovada pelo dono em 28/12/2026): só enquanto o servidor deixa, e assinado.
const [call, refresh] = [vi.fn(), vi.fn()];
const runtime = ref<Record<string, unknown> | null>({}); // `null`: a leitura falhou

mockNuxtImport("usePosTerminal", () => async () => ({
  pos: computed(() => runtime.value && makeProjection({
    has_open_cash_session: runtime.value.shift_id !== null,
    managers: [{ username: "gerente", name: "Gerente" }],
    cash_runtime: {
      has_open_shift: true, shift_id: 1, terminal_ref: "T1", terminal_label: "Caixa 1",
      operator_username: "ana", opened_by_username: "ana", opened_by_name: "Ana", opened_at: "2026-12-28T06:52:00-03:00", ...runtime.value,
    },
  } as unknown as Partial<POSProjection>)),
  shift: ref({ count: 0 }),
  actions: computed(() => []),
  pending: ref(false),
  refresh,
}));
mockNuxtImport("useOperatorLock", () => () => ({ operator: ref({ name: "Ana" }), lock: vi.fn() }));
mockNuxtImport("usePosAction", () => () => ({ call }));
registerEndpoint("/api/v1/backstage/closing/", () => ({ closing: null }));

let page: VueWrapper | null = null;
async function openPage() {
  page = await mountSuspended(SessionPage) as unknown as VueWrapper;
  await flushPromises();
  expect(page.find("[data-float-correction]").exists()).toBe(true);
  return page;
}
const plain = (text?: string | null) => (text ?? "").replace(/\s+/g, " ");
const dialog = () => document.body.querySelector<HTMLElement>('[data-session-dialog="correct_float"][data-state="open"]');
const button = (label: string) =>
  [...dialog()!.querySelectorAll<HTMLButtonElement>("button")].find((b) => b.textContent?.trim() === label)!;
const press = async (label: string) => { button(label).click(); await flushPromises(); };
const card = () => page!.find("[data-float-correction]");
const openCorrection = async () => { await card().find("button").trigger("click"); await flushPromises(); };
async function fillIn() {
  const field = dialog()!.querySelector("input")!;
  field.value = "150,00";
  field.dispatchEvent(new Event("input", { bubbles: true }));
  await flushPromises();
}
const auth = () => page!.findComponent({ name: "OperatorManagerAuth" });
const sign = async () => { auth().vm.$emit("authorize", "gerente", "4321"); await flushPromises(); };
async function signCorrection() {
  await openPage();
  await openCorrection();
  expect(button("Continuar").disabled).toBe(true);
  await fillIn();
  expect(button("Continuar").disabled).toBe(true);
  await press("Digitei errado");
  await press("Continuar");
  await sign();
}

beforeEach(() => {
  runtime.value = { float_q: 150000, float_lock: "" };
  call.mockReset();
  refresh.mockReset();
});
afterEach(() => {
  page?.unmount();
  document.body.innerHTML = "";
});

it("mostra o fundo, o gerente assina de quanto para quanto, e a tela confirma com o que o servidor gravou", async () => {
  await openPage();
  expect(plain(card().text())).toContain("R$ 1.500,00");
  expect(card().text()).toContain("Aberto por Ana. Nenhuma venda ainda.");
  await openCorrection();
  await fillIn();
  await press("Digitei errado");
  await press("Continuar");
  expect(call).not.toHaveBeenCalled(); // nada sai sem a assinatura
  runtime.value = { shift_id: 9, float_q: 99900, float_lock: "" };
  await flushPromises(); // o que ele assina não troca sozinho
  for (const text of ["Autorizar a correção do fundo", "O fundo passa de R$ 1.500,00 para R$ 150,00. Motivo: Digitei errado."]) expect(plain(document.body.textContent)).toContain(text);
  call.mockResolvedValueOnce({ ok: true, previous_q: 99900, float_q: 88800, reason: "Do servidor" });
  await sign();
  expect(call.mock.calls[0]![0]).toBe("/api/v1/backstage/pos/cash/float-correction/");
  expect(call.mock.calls[0]![1].body).toMatchObject({ amount_q: 15000, reason: "Digitei errado", shift: 1, previous_q: 150000, manager_approval: { pin: "4321" } });
  expect(dialog()).toBeNull();
  expect(plain(card().find("[role=status]").text())).toBe("Fundo corrigido de R$ 999,00 para R$ 888,00. Do servidor. Assinado pela gerência.");
});

// Toda recusa que o servidor tem, como ele a devolve: test_corrigir_fundo_na_tela.py confere o mesmo arquivo.
const [SERVER] = Object.values(import.meta.glob<Record<string, { status: number; data: { detail: string } }>>("../fixtures/correcao-do-fundo-recusas.json", { eager: true, import: "default" }));
const REFUSALS: [string, unknown, string][] = [
  ...Object.entries(SERVER ?? {}).map(([name, refusal]): [string, unknown, string] => [name, refusal, refusal.data.detail]),
  ["sem rede", new TypeError("Failed to fetch"), "Não deu para saber se o fundo mudou. Confira o valor de agora antes de corrigir de novo."],
];
const REREADS: [string, Record<string, unknown> | null][] = [
  ["uma venda entrou", { shift_id: 1, float_q: 150000, float_lock: "Já houve venda" }],
  ["o caixa fechou", { shift_id: null, float_q: null, float_lock: "" }],
  ["a releitura falhou", null],
  ["ainda se corrige", { shift_id: 2, float_q: 30000, float_lock: "" }],
];
it("a tabela tem todas as recusas", () => expect(REFUSALS).toHaveLength(6));

describe.each(REFUSALS)("recusa: %s", (_, refusal, sentence) => {
  it.each(REREADS)("%s, com o aviso fechado durante a releitura: um envio só, e a página manda", async (_, reread) => {
    let release = () => {};
    refresh.mockImplementationOnce(() => new Promise<void>((resolve) => { release = () => { runtime.value = reread; resolve(); }; }));
    call.mockRejectedValue(refusal);
    await signCorrection();

    const notice = page!.find("[data-page-header-alert]");
    expect(notice.text()).toContain(sentence);
    expect(card().find("button").attributes("disabled")).toBeDefined(); // só vale depois da releitura
    await notice.find("button[aria-label]").trigger("click");
    release();
    await flushPromises();

    expect(dialog()).toBeNull();
    expect(auth().props("open")).toBe(false);
    expect(call).toHaveBeenCalledTimes(1);
    if (reread?.shift_id !== 2) return expect(page!.findAll("button").some((b) => b.text() === "Corrigir fundo")).toBe(false);
    await openCorrection(); // tentar de novo é abrir outra vez: o fundo de agora, com o que foi digitado, sem o PIN
    expect(plain(dialog()!.textContent)).toContain("aberto com R$ 300,00");
    await press("Continuar");
    expect(plain(document.body.textContent)).toContain("O fundo passa de R$ 300,00 para R$ 150,00. Motivo: Digitei errado.");
    expect(call).toHaveBeenCalledTimes(1);
  });
});

it("depois da primeira venda o botão sai, e o fundo fica com o porquê", async () => {
  runtime.value = { float_q: 150000, float_lock: "Já houve venda" };
  await openPage();
  expect(plain(card().text())).toContain("R$ 1.500,00");
  expect(card().text()).toContain("Aberto por Ana. Já houve venda: o fundo não muda mais.");
  expect(card().find("button").exists()).toBe(false);
});
