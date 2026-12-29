import { mockNuxtImport, mountSuspended, registerEndpoint } from "@nuxt/test-utils/runtime";
import { flushPromises, type VueWrapper } from "@vue/test-utils";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { computed, ref } from "vue";

import SessionPage from "~/pages/session/index.vue";
import type { POSProjection } from "~/types/pos";
import { makeProjection } from "../composables/_posSaleHarness";

// "Corrigir fundo" (prévia aprovada pelo dono em 28/12/2026): o botão aparece enquanto o servidor diz
// que ainda se corrige, e o gerente assina vendo de quanto para quanto.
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
const NEEDS_PIN = { data: { detail: "Exige gerente.", error: { code: "manager_approval_required" } } };
async function openCorrection() {
  const wrapper = await openPage();
  await wrapper.find("[data-float-correction]").find("button").trigger("click");
  await flushPromises();
  return wrapper;
}
async function fillIn() {
  const field = dialog()!.querySelector("input")!;
  field.value = "150,00";
  field.dispatchEvent(new Event("input", { bubbles: true }));
  await flushPromises();
}
const sign = async (wrapper: VueWrapper) => { wrapper.findComponent({ name: "OperatorManagerAuth" }).vm.$emit("authorize", "gerente", "4321"); await flushPromises(); };

beforeEach(() => {
  runtime.value = { float_q: 150000, float_lock: "" };
  call.mockReset();
  refresh.mockReset();
});
afterEach(() => {
  page?.unmount();
  document.body.innerHTML = "";
});

it("mostra o fundo, pede valor certo e motivo, e o gerente vê o que assina", async () => {
  const card = (await openPage()).find("[data-float-correction]");
  expect(plain(card.text())).toContain("R$ 1.500,00");
  expect(card.text()).toContain("Aberto por Ana. Nenhuma venda ainda.");
  await card.find("button").trigger("click");
  await flushPromises();
  expect(dialog()?.textContent).toContain("Conte a gaveta de novo.");
  await fillIn();
  expect(button("Continuar").disabled).toBe(true);
  await press("Digitei errado");
  expect(button("Continuar").disabled).toBe(false);

  call.mockRejectedValueOnce(NEEDS_PIN);
  await press("Continuar");
  expect(call.mock.calls[0]![0]).toBe("/api/v1/backstage/pos/cash/float-correction/");
  expect(call.mock.calls[0]![1].body).toMatchObject({ amount_q: 15000, reason: "Digitei errado" });
  for (const text of ["Autorizar a correção do fundo", "O fundo passa de R$ 1.500,00 para R$ 150,00. Motivo: Digitei errado."]) expect(plain(document.body.textContent)).toContain(text);
});

// A resposta real do servidor, que test_corrigir_fundo_na_tela.py confere no mesmo arquivo.
const [SOLD] = Object.values(import.meta.glob("../fixtures/correcao-do-fundo-recusada.json", { eager: true, import: "default" }));
const MOVED = { status: 409, data: { detail: "O caixa mudou.", error: { code: "cash_float_changed" } } };
async function refusedWhileSigning(reread: Record<string, unknown> | null, refusal: unknown = MOVED) {
  const wrapper = await openCorrection();
  await fillIn();
  await press("Digitei errado");
  call.mockRejectedValueOnce(NEEDS_PIN);
  await press("Continuar");
  runtime.value = { shift_id: 9, float_q: 99900, float_lock: "" };
  await flushPromises();
  expect(plain(document.body.textContent)).toContain("O fundo passa de R$ 1.500,00 para R$ 150,00."); // o que ele assina não troca sozinho
  refresh.mockImplementation(async () => { runtime.value = reread; });
  call.mockRejectedValueOnce(refusal);
  await sign(wrapper);
  expect(call.mock.calls[1]![1].body).toMatchObject({ amount_q: 15000, shift: 1, previous_q: 150000, manager_approval: { pin: "4321" } });
  return wrapper;
}

it.each([["o turno", 2, 30000, "R$ 300,00"], ["o fundo", 1, 20000, "R$ 200,00"]])("trocaram %s durante o PIN: mostra o de agora, pede o PIN de novo e confirma com o que o servidor gravou", async (_, shift_id, float_q, now) => {
  const wrapper = await refusedWhileSigning({ shift_id, float_q, float_lock: "" });
  for (const text of [`aberto com ${now}`, "O caixa mudou."]) expect(plain(dialog()!.textContent)).toContain(text);

  call.mockRejectedValueOnce(NEEDS_PIN);
  await press("Continuar");
  expect(call.mock.calls[2]![1].body).toMatchObject({ shift: shift_id, previous_q: float_q });
  expect(call.mock.calls[2]![1].body).not.toHaveProperty("manager_approval");
  expect(plain(document.body.textContent)).toContain(`O fundo passa de ${now} para R$ 150,00.`);
  call.mockResolvedValueOnce({ ok: true, previous_q: 99900, float_q: 88800, reason: "Do servidor" });
  await sign(wrapper);
  expect(plain(wrapper.find("[data-float-correction] [role=status]").text()))
    .toBe("Fundo corrigido de R$ 999,00 para R$ 888,00. Do servidor. Assinado pela gerência.");
});

it.each([
  ["fechou o turno", { shift_id: null, float_q: null, float_lock: "" }, "O caixa foi fechado em outro dispositivo. O fundo não mudou.", MOVED],
  ["já vendeu", { shift_id: 1, float_q: 150000, float_lock: "Já houve venda" }, "Já houve venda: o fundo não muda mais.", SOLD],
])("outro dispositivo %s durante o PIN: a correção fecha e a tela diz por quê", async (_, reread, notice, refusal) => {
  const wrapper = await refusedWhileSigning(reread, refusal);
  expect(dialog()).toBeNull();
  expect(wrapper.find("[data-session-screen]").text()).toContain(notice);
  expect(wrapper.find("[data-float-correction]").exists()).toBe(reread.shift_id !== null);
});

it("a releitura falhou: nenhum fundo inventado, e o Atualizar fica depois que o aviso se fecha", async () => {
  await refusedWhileSigning(null);
  expect(plain(dialog()!.textContent)).toContain("Não deu para reler o caixa.");
  expect(plain(dialog()!.textContent)).not.toMatch(/aberto com|R\$ 0,00/);
  refresh.mockImplementation(async () => { runtime.value = { shift_id: 2, float_q: 30000, float_lock: "" }; });
  dialog()!.querySelector<HTMLButtonElement>("[data-cash-failure] button[aria-label]")!.click();
  await flushPromises();
  await press("Atualizar");
  expect(plain(dialog()!.textContent)).toContain("aberto com R$ 300,00");
  expect(button("Continuar").disabled).toBe(false); // o que foi digitado ficou
});

it("a rede caiu: nada se relê, e tentar de novo repete o mesmo pedido", async () => {
  await refusedWhileSigning(null, new TypeError("Failed to fetch"));
  expect(refresh).not.toHaveBeenCalled();
  await press("Tentar de novo");
  expect(call.mock.calls[2]![1].body).toMatchObject({ amount_q: 15000, shift: 1, previous_q: 150000 });
});

it("depois da primeira venda o botão sai, e o fundo fica com o porquê", async () => {
  runtime.value = { float_q: 150000, float_lock: "Já houve venda" };
  const card = (await openPage()).find("[data-float-correction]");
  expect(plain(card.text())).toContain("R$ 1.500,00");
  expect(card.text()).toContain("Aberto por Ana. Já houve venda: o fundo não muda mais.");
  expect(card.find("button").exists()).toBe(false);
});
