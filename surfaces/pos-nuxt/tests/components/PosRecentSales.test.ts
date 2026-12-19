import { mockNuxtImport, mountSuspended } from "@nuxt/test-utils/runtime";
import { toast } from "vue-sonner";
import { describe, expect, it, vi } from "vitest";

import PosRecentSales from "~/components/PosRecentSales.vue";

const { fetchMock } = vi.hoisted(() => ({ fetchMock: vi.fn() }));
mockNuxtImport("$fetch", () => fetchMock);
// `importOriginal` mantém o `Toaster` (o shell o monta); só o `toast` é espionado.
vi.mock("vue-sonner", async (importOriginal) => ({
  ...(await importOriginal<typeof import("vue-sonner")>()),
  toast: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() },
}));

function sale(overrides: Record<string, unknown> = {}) {
  return {
    order_ref: "PDV-042",
    status: "confirmed",
    created_at_display: "10:12",
    total_display: "42,00",
    payment_label: "Pix",
    customer_name: "",
    fiscal_status: "pending",
    fiscal_label: "Rótulo do servidor",
    fiscal_links: [],
    nfce_number: "",
    email_sent: false,
    receipt_email: "",
    can_print_danfe: false,
    can_resend_email: false,
    can_requeue_fiscal: false,
    can_cancel: false,
    ...overrides,
  };
}

// A lista tem DOIS diálogos de gerente (cancelar a venda e emitir a nota), os dois
// o `OperatorManagerAuth` canônico. O da emissão se acha pelo ato que ele assina.
function emitFiscalAuth(w: Awaited<ReturnType<typeof mountSuspended>>) {
  return w.findAllComponents({ name: "OperatorManagerAuth" }).find((c) => c.props("action") === "emit_fiscal")!;
}

async function montar(sales: Record<string, unknown>[]) {
  fetchMock.mockResolvedValue({ sales });
  // A lista carrega ao ABRIR (watcher de `open`), como na tela.
  const w = await mountSuspended(PosRecentSales, { props: { open: false, pos: null } });
  await w.setProps({ open: true });
  await vi.waitFor(() => expect(fetchMock).toHaveBeenCalled());
  await vi.waitFor(() => expect(document.body.querySelectorAll("[data-fiscal-chip]").length).toBe(sales.length));
  return w;
}

/**
 * O chip fiscal da lista fala o MESMO estado da tela de resultado quando o
 * servidor manda `fiscal_state`; sem ele, o rótulo pronto de sempre.
 */
describe("PosRecentSales — o chip fiscal segue `fiscal_state` quando existe", () => {
  const chips = () => Array.from(document.body.querySelectorAll("[data-fiscal-chip]")).map((el) => el.textContent?.trim());

  it("os cinco estados viram o rótulo canônico", async () => {
    const w = await montar([
      sale({ order_ref: "A", fiscal_state: "authorized" }),
      sale({ order_ref: "B", fiscal_state: "queued" }),
      sale({ order_ref: "C", fiscal_state: "awaiting_payment" }),
      sale({ order_ref: "D", fiscal_state: "failed" }),
      sale({ order_ref: "E", fiscal_state: "not_expected" }),
    ]);
    expect(chips()).toEqual(["NFC-e autorizada", "NFC-e em emissão", "NFC-e sai quando o pagamento confirmar", "NFC-e não autorizada", "NFC-e não solicitada"]);
    w.unmount();
  });

  it("sem `fiscal_state`, vale o rótulo do servidor", async () => {
    const w = await montar([sale()]);
    expect(chips()).toEqual(["Rótulo do servidor"]);
    w.unmount();
  });
});

/**
 * A encomenda paga há dias e retirada hoje entra na lista pela SAÍDA (#1173): a
 * linha diz quando a mercadoria saiu, além de quando o pedido nasceu.
 */
describe("PosRecentSales — a encomenda que saiu hoje", () => {
  it("mostra a saída da mercadoria quando é ela que traz o pedido", async () => {
    const w = await montar([
      sale({ order_ref: "PDV-ENC", created_at_display: "25/09 09:40", handoff_display: "Retirada hoje às 14:10" }),
      sale({ order_ref: "PDV-BALCAO" }),
    ]);
    const handoffs = Array.from(document.body.querySelectorAll("[data-sale-handoff]")).map((el) => el.textContent?.trim());
    expect(handoffs).toEqual(["Retirada hoje às 14:10"]);
    expect(document.body.textContent).toContain("25/09 09:40");
    w.unmount();
  });
});

/**
 * Emissão avulsa: a venda não pediu nota, o cliente voltou pedindo. O botão
 * segue o servidor (`can_emit_fiscal`) e a emissão só sai com o gerente — o
 * MESMO `OperatorManagerAuth` das outras exceções do PDV.
 */
describe("PosRecentSales — emitir a NFC-e que a regra não emitiu", () => {
  const emitButton = () => document.body.querySelector<HTMLButtonElement>('[data-action="emit-fiscal"]');

  it("o chip da venda sem nota pedida é neutro, não alarme", async () => {
    const w = await montar([sale({ fiscal_state: "not_expected" })]);
    const chip = document.body.querySelector("[data-fiscal-chip]")!;
    expect(chip.className).toContain("bg-muted");
    expect(chip.className).not.toContain("destructive");
    expect(chip.className).not.toContain("warning");
    w.unmount();
  });

  it("sem `can_emit_fiscal`, nenhum botão", async () => {
    const w = await montar([sale({ fiscal_state: "not_expected" })]);
    expect(emitButton()).toBeNull();
    w.unmount();
  });

  it("o toque pede o gerente; a assinatura vai no corpo do POST", async () => {
    const w = await montar([sale({ fiscal_state: "not_expected", can_emit_fiscal: true })]);
    expect(emitButton()?.textContent?.trim()).toBe("Solicitar NFC-e…");
    const auth = emitFiscalAuth(w);
    expect(auth.props("open")).toBe(false);

    emitButton()!.click();
    await vi.waitFor(() => expect(auth.props("open")).toBe(true));
    expect(auth.props("action")).toBe("emit_fiscal");
    // Nada sai antes da assinatura.
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes("emit-fiscal"))).toBe(false);

    fetchMock.mockResolvedValueOnce({ ok: true, detail: "NFC-e de PDV-042 em emissão. A nota sai com a data e a hora de agora." });
    auth.vm.$emit("authorize", "pablo", "4321");
    await vi.waitFor(() => expect(auth.props("open")).toBe(false));

    const call = fetchMock.mock.calls.find(([url]) => String(url).includes("/pos/orders/PDV-042/emit-fiscal/"));
    expect(call?.[1]).toMatchObject({ method: "POST", body: { manager_approval: { username: "pablo", pin: "4321" } } });
    expect(toast.success).toHaveBeenCalledWith(expect.stringContaining("data e a hora de agora"));
    w.unmount();
  });

  it("PIN recusado fica no diálogo, que continua aberto", async () => {
    const w = await montar([sale({ fiscal_state: "not_expected", can_emit_fiscal: true })]);
    const auth = emitFiscalAuth(w);
    emitButton()!.click();
    await vi.waitFor(() => expect(auth.props("open")).toBe(true));

    fetchMock.mockRejectedValueOnce(Object.assign(new Error("422"), {
      data: { detail: "Aprovação gerencial inválida.", error: { field: "manager_approval", message: "Aprovação gerencial inválida.", recovery: "Revise o gerente e o PIN." } },
    }));
    auth.vm.$emit("authorize", "pablo", "0000");
    await vi.waitFor(() => expect(auth.props("error")).toBe("Revise o gerente e o PIN."));
    expect(auth.props("open")).toBe(true);
    w.unmount();
  });

  it("recusa de negócio (venda antiga) fecha o diálogo e diz o porquê", async () => {
    const w = await montar([sale({ fiscal_state: "not_expected", can_emit_fiscal: true })]);
    const auth = emitFiscalAuth(w);
    emitButton()!.click();
    await vi.waitFor(() => expect(auth.props("open")).toBe(true));

    fetchMock.mockRejectedValueOnce(Object.assign(new Error("409"), {
      data: { detail: "Só dá para emitir nota de venda do mesmo dia." },
    }));
    auth.vm.$emit("authorize", "pablo", "4321");
    await vi.waitFor(() => expect(auth.props("open")).toBe(false));
    expect(toast.error).toHaveBeenCalledWith(expect.stringContaining("mesmo dia"));
    w.unmount();
  });
});

/**
 * Pedir os bytes é emitir a via: o servidor carimba a primeira, então a tela
 * pede por POST. Um GET nunca gasta a primeira via (A8-1).
 */
describe("PosRecentSales — reimprimir a DANFE é um comando", () => {
  it("o toque em DANFE pede os bytes por POST", async () => {
    const w = await montar([sale({ fiscal_state: "authorized", can_print_danfe: true })]);
    fetchMock.mockResolvedValueOnce({ ok: true, payload_b64: "REFORkU=", title: "danfe:PDV-042", reprint: true });
    const button = Array.from(document.body.querySelectorAll("button")).find((el) => el.textContent?.trim() === "DANFE");
    button!.click();

    const danfeCall = () => fetchMock.mock.calls.find(([url]) => String(url).includes("/pos/orders/PDV-042/danfe-escpos/"));
    await vi.waitFor(() => expect(danfeCall()).toBeTruthy());
    expect(danfeCall()?.[1]).toMatchObject({ method: "POST", credentials: "include" });
    w.unmount();
  });
});

/**
 * Cancelar pela lista (beta 07/11): o servidor exige `client_request_id` em toda
 * mutação de dinheiro, e a lista mandava o POST sem ele: 422 "Identifique a
 * tentativa antes de registrar" em TODO cancelamento, mesmo com o gerente.
 */
describe("PosRecentSales — cancelar a venda manda a chave da tentativa", () => {
  const cancelCalls = () => fetchMock.mock.calls.filter(([url]) => String(url).includes("/pos/sale/recent/cancel/"));
  const cancelDialog = (w: Awaited<ReturnType<typeof mountSuspended>>) => w.findComponent({ name: "PosCancelSaleDialog" });
  const cancelButton = () =>
    Array.from(document.body.querySelectorAll<HTMLButtonElement>("button")).find((b) => b.textContent?.trim() === "Cancelar venda");

  it("o POST leva `client_request_id`, e o PIN corrigido reusa a mesma chave", async () => {
    fetchMock.mockReset();
    const w = await montar([sale({ can_cancel: true })]);
    cancelButton()!.click();
    await vi.waitFor(() => expect(cancelDialog(w).props("open")).toBe(true));

    // 1ª tentativa: PIN errado. O erro fica no diálogo.
    fetchMock.mockRejectedValueOnce(Object.assign(new Error("pin"), { data: { error: { message: "PIN incorreto." } } }));
    cancelDialog(w).vm.$emit("confirm", "joyce", "0000");
    await vi.waitFor(() => expect(cancelCalls()).toHaveLength(1));
    await vi.waitFor(() => expect(cancelDialog(w).props("error")).toBe("PIN incorreto."));

    // 2ª tentativa: o mesmo cancelamento, a mesma chave.
    fetchMock.mockResolvedValueOnce({ ok: true });
    fetchMock.mockResolvedValue({ sales: [] });
    cancelDialog(w).vm.$emit("confirm", "joyce", "1234");
    await vi.waitFor(() => expect(cancelCalls()).toHaveLength(2));

    const [first, second] = cancelCalls().map(([, init]) => (init as { body: Record<string, unknown> }).body);
    expect(first).toMatchObject({ order_ref: "PDV-042", manager_approval: { username: "joyce", pin: "0000" } });
    expect(String(first!.client_request_id)).toMatch(/^pos:.+/);
    expect(second!.client_request_id).toBe(first!.client_request_id);
    w.unmount();
  });

  it("a recusa diz o motivo e a saída, não só a saída", async () => {
    // A venda pronta num canal cujo ciclo deixa o gestor cancelar: a tela dizia só
    // "Cancele pelo gestor de pedidos.", sem o porquê.
    fetchMock.mockReset();
    const w = await montar([sale({ can_cancel: true })]);
    cancelButton()!.click();
    await vi.waitFor(() => expect(cancelDialog(w).props("open")).toBe(true));

    fetchMock.mockRejectedValueOnce(Object.assign(new Error("422"), {
      data: {
        detail: "Pedido PDV-042 já está pronto.",
        error: { code: "pos_refused", message: "Pedido PDV-042 já está pronto.", recovery: "Cancele pelo gestor de pedidos." },
      },
    }));
    cancelDialog(w).vm.$emit("confirm", "joyce", "1234");

    await vi.waitFor(() => expect(cancelCalls()).toHaveLength(1));
    await vi.waitFor(() =>
      expect(cancelDialog(w).props("error")).toBe("Pedido PDV-042 já está pronto. Cancele pelo gestor de pedidos."));
    w.unmount();
  });
});
