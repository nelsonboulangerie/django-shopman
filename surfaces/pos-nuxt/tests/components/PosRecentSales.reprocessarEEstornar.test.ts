import { mockNuxtImport, mountSuspended } from "@nuxt/test-utils/runtime";
import { toast } from "vue-sonner";
import { beforeEach, describe, expect, it, vi } from "vitest";

import PosRecentSales from "~/components/PosRecentSales.vue";

/**
 * Duas ações das Últimas vendas que o ensaio de 28/12 toca (DEV-2026-1730): reprocessar a nota que falhou
 * (o POST ia sem corpo e o servidor recusava) e cancelar a venda paga na maquininha (a tela não dizia do estorno).
 */
const { fetchMock } = vi.hoisted(() => ({ fetchMock: vi.fn() }));
mockNuxtImport("$fetch", () => fetchMock);
vi.mock("vue-sonner", async (importOriginal) => ({
  ...(await importOriginal<typeof import("vue-sonner")>()),
  toast: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() },
}));

const REQUEUE = { base_revision: "rev-1", expected_actor_id: 7 };
const VENDA = {
  order_ref: "PDV-042", status: "completed", created_at_display: "10:12", total_display: "6,00", payment_label: "Débito",
  customer_name: "", fiscal_status: "failed", fiscal_label: "NFC-e não autorizada", fiscal_state: "failed", fiscal_links: [],
  nfce_number: "", email_sent: false, receipt_email: "", can_print_danfe: false, can_resend_email: false,
  can_requeue_fiscal: true, fiscal_requeue: REQUEUE, can_cancel: true,
};

const calls = (path: string) => fetchMock.mock.calls.filter(([url]) => String(url).includes(path));
const bodyOf = (call: unknown[] | undefined) => (call?.[1] as { body?: Record<string, unknown> } | undefined)?.body ?? {};
const button = (text: string) =>
  Array.from(document.body.querySelectorAll<HTMLButtonElement>("button")).find((b) => b.textContent?.trim() === text)!;

/** A lista responde sempre; `gestures` responde, em ordem, os POSTs. */
async function mount(gestures: Array<() => Promise<unknown>>) {
  fetchMock.mockImplementation((url: string) =>
    String(url).includes("recent-sales") ? Promise.resolve({ sales: [VENDA] }) : gestures.shift()!());
  const w = await mountSuspended(PosRecentSales, { props: { open: false, pos: null } });
  await w.setProps({ open: true });
  await vi.waitFor(() => expect(button("Reprocessar NFC-e")).toBeTruthy());
  return w;
}

beforeEach(() => vi.clearAllMocks());

describe("PosRecentSales: reprocessar a NFC-e", () => {
  it("manda a nota que a lista leu, quem leu e a chave do toque", async () => {
    const w = await mount([() => Promise.resolve({ ok: true })]);
    button("Reprocessar NFC-e").click();
    await vi.waitFor(() => expect(calls("/requeue-fiscal/")).toHaveLength(1));
    const body = bodyOf(calls("/requeue-fiscal/")[0]);
    expect(body).toMatchObject(REQUEUE);
    expect(String(body?.idempotency_key)).toMatch(/^pos:.+/);
    await vi.waitFor(() => expect(toast.success).toHaveBeenCalled());
    w.unmount();
  });

  it("sem resposta, não afirma que falhou, e o toque seguinte repete a mesma chave", async () => {
    const w = await mount([() => Promise.reject(new Error("Failed to fetch")), () => Promise.resolve({ ok: true })]);
    button("Reprocessar NFC-e").click();
    await vi.waitFor(() => expect(toast.error).toHaveBeenCalled());
    expect(String(vi.mocked(toast.error).mock.calls[0]?.[0])).not.toContain("não foi enviada de novo");
    await vi.waitFor(() => expect(button("Reprocessar NFC-e").disabled).toBe(false));
    button("Reprocessar NFC-e").click();
    await vi.waitFor(() => expect(calls("/requeue-fiscal/")).toHaveLength(2));
    const [first, second] = calls("/requeue-fiscal/").map(bodyOf);
    expect(first?.idempotency_key).toBeTruthy();
    expect(second?.idempotency_key).toBe(first?.idempotency_key);
    w.unmount();
  });
});

describe("PosRecentSales: cancelar a venda paga na maquininha", () => {
  async function cancel(response: Record<string, unknown>) {
    const w = await mount([() => Promise.resolve(response)]);
    button("Cancelar venda").click();
    const dialog = w.findComponent({ name: "PosCancelSaleDialog" });
    await vi.waitFor(() => expect(dialog.props("open")).toBe(true));
    dialog.vm.$emit("confirm", "joyce", "1234");
    await vi.waitFor(() => expect(w.emitted("cancelled")).toBeTruthy());
    return w;
  }

  it("avisa o estorno que falta, com o valor e onde registrar", async () => {
    const w = await cancel({ ok: true, card_machine_refund: { amount_display: "R$ 6,00", method_label: "débito" } });
    expect(toast.success).not.toHaveBeenCalled();
    const [title, options] = vi.mocked(toast.warning).mock.calls[0] ?? [];
    expect(title).toBe("Venda cancelada. Falta estornar na maquininha");
    expect(String((options as { description?: string })?.description)).toMatch(/R\$ 6,00 no débito.*Caixa/);
    w.unmount();
  });

  it("em dinheiro, só confirma o cancelamento", async () => {
    const w = await cancel({ ok: true, card_machine_refund: null });
    expect(toast.warning).not.toHaveBeenCalled();
    expect(vi.mocked(toast.success).mock.calls[0]?.[0]).toBe("Venda cancelada");
    w.unmount();
  });
});
