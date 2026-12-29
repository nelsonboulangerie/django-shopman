import { mockNuxtImport, mountSuspended, registerEndpoint } from "@nuxt/test-utils/runtime";
import { flushPromises, type VueWrapper } from "@vue/test-utils";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { computed, ref } from "vue";

import SessionPage from "~/pages/session/index.vue";
import type { POSProjection } from "~/types/pos";
import { makeProjection } from "../composables/_posSaleHarness";

// "Corrigir fundo" (prévia aprovada pelo dono em 28/12/2026, DEV-2026-1967): o fundo
// aparece com o botão enquanto o servidor diz que ainda se corrige, e o gerente assina
// vendo de quanto para quanto.
const call = vi.fn();
const runtime = ref<Record<string, unknown>>({});

mockNuxtImport("usePosTerminal", () => async () => ({
  pos: computed(() => makeProjection({
    has_open_cash_session: true,
    managers: [{ username: "gerente", name: "Gerente" }],
    cash_runtime: {
      has_open_shift: true, shift_id: 1, terminal_ref: "T1", terminal_label: "Caixa 1",
      operator_username: "ana", opened_by_username: "ana", opened_by_name: "Ana", opened_at: "2026-12-28T06:52:00-03:00", ...runtime.value,
    },
  } as unknown as Partial<POSProjection>)),
  shift: ref({ count: 0 }),
  actions: computed(() => []),
  pending: ref(false),
  refresh: vi.fn().mockResolvedValue(undefined),
}));
mockNuxtImport("useOperatorLock", () => () => ({ operator: ref({ name: "Ana" }), lock: vi.fn() }));
mockNuxtImport("usePosAction", () => () => ({ call }));
registerEndpoint("/api/v1/backstage/closing/", () => ({ closing: null }));

let page: VueWrapper | null = null;
async function openPage() {
  page = await mountSuspended(SessionPage) as unknown as VueWrapper;
  await flushPromises();
  return page;
}
const dialog = () => document.body.querySelector<HTMLElement>('[data-session-dialog="correct_float"]');
const button = (label: string) =>
  [...dialog()!.querySelectorAll<HTMLButtonElement>("button")].find((b) => b.textContent?.trim() === label)!;

beforeEach(() => {
  runtime.value = { float_q: 150000, float_lock: "" };
  call.mockReset();
});
afterEach(() => {
  page?.unmount();
  document.body.innerHTML = "";
});

it("mostra o fundo, pede valor certo e motivo, e o gerente vê o que assina", async () => {
  const wrapper = await openPage();
  const card = wrapper.find("[data-float-correction]");
  expect(card.exists()).toBe(true);
  expect(card.text().replace(/\s+/g, " ")).toContain("R$ 1.500,00");
  expect(card.text()).toContain("Aberto por Ana. Nenhuma venda ainda.");

  await card.find("button").trigger("click");
  await flushPromises();
  expect(dialog()?.textContent).toContain("Conte a gaveta de novo.");
  expect(button("Continuar").disabled).toBe(true);

  const field = dialog()!.querySelector("input")!;
  field.value = "150,00";
  field.dispatchEvent(new Event("input", { bubbles: true }));
  await flushPromises();
  expect(button("Continuar").disabled).toBe(true);
  button("Digitei errado").click();
  await flushPromises();
  expect(button("Continuar").disabled).toBe(false);

  call.mockRejectedValueOnce({ data: { detail: "Exige gerente.", error: { code: "manager_approval_required" } } });
  button("Continuar").click();
  await flushPromises();

  expect(call.mock.calls[0]![0]).toBe("/api/v1/backstage/pos/cash/float-correction/");
  expect(call.mock.calls[0]![1].body).toMatchObject({ amount_q: 15000, reason: "Digitei errado" });
  const body = document.body.textContent!.replace(/\s+/g, " ");
  expect(body).toContain("Autorizar a correção do fundo");
  expect(body).toContain("O fundo passa de R$ 1.500,00 para R$ 150,00. Motivo: Digitei errado.");
});

// Os dois cenários do revisor: outro dispositivo troca o turno, ou o fundo, enquanto o PIN é digitado.
it.each([["o turno", 2, 30000, "R$ 300,00"], ["o fundo", 1, 20000, "R$ 200,00"]])("trocaram %s durante o PIN: relê, pede o PIN de novo e confirma com o que o servidor gravou", async (_, shift_id, float_q, agora) => {
  const wrapper = await openPage();
  expect(wrapper.find("[data-float-correction] button").exists()).toBe(true);
  await wrapper.find("[data-float-correction] button").trigger("click");
  await flushPromises();
  const field = dialog()!.querySelector("input")!;
  field.value = "150,00";
  field.dispatchEvent(new Event("input", { bubbles: true }));
  button("Digitei errado").click();
  await flushPromises();
  const texto = () => document.body.textContent!.replace(/\s+/g, " ");
  const pede = { data: { detail: "Exige gerente.", error: { code: "manager_approval_required" } } };
  const toca = async () => { button("Continuar").click(); await flushPromises(); };
  const assina = async () => { wrapper.findComponent({ name: "OperatorManagerAuth" }).vm.$emit("authorize", "gerente", "4321"); await flushPromises(); };

  call.mockRejectedValueOnce(pede);
  await toca();
  runtime.value = { shift_id, float_q, float_lock: "" };
  await flushPromises();
  expect(texto()).toContain("O fundo passa de R$ 1.500,00 para R$ 150,00."); // o que ele assina não troca sozinho
  call.mockRejectedValueOnce({ data: { detail: "O caixa mudou.", error: { code: "cash_float_changed" } } });
  await assina();
  expect(call.mock.calls[1]![1].body).toMatchObject({ amount_q: 15000, shift: 1, previous_q: 150000, manager_approval: { pin: "4321" } });
  const relido = dialog()!.textContent!.replace(/\s+/g, " ");
  for (const frase of [`aberto com ${agora}`, "O caixa mudou."]) expect(relido).toContain(frase);

  call.mockRejectedValueOnce(pede);
  await toca();
  expect(call.mock.calls[2]![1].body).toMatchObject({ shift: shift_id, previous_q: float_q });
  expect(call.mock.calls[2]![1].body).not.toHaveProperty("manager_approval");
  expect(texto()).toContain(`O fundo passa de ${agora} para R$ 150,00.`);
  call.mockResolvedValueOnce({ ok: true, previous_q: 99900, float_q: 88800, reason: "Do servidor" });
  await assina();
  expect(wrapper.find("[data-float-correction] [role=status]").text().replace(/\s+/g, " "))
    .toBe("Fundo corrigido de R$ 999,00 para R$ 888,00. Do servidor. Assinado pela gerência.");
});

it("depois da primeira venda o botão sai, e o fundo fica com o porquê", async () => {
  runtime.value = { float_q: 150000, float_lock: "Já houve venda" };
  const card = (await openPage()).find("[data-float-correction]");
  expect(card.exists()).toBe(true);
  expect(card.text().replace(/\s+/g, " ")).toContain("R$ 1.500,00");
  expect(card.text()).toContain("Aberto por Ana. Já houve venda: o fundo não muda mais.");
  expect(card.find("button").exists()).toBe(false);
});
