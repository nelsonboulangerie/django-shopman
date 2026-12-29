import { beforeEach, describe, expect, it, vi } from "vitest";
import { toast } from "vue-sonner";
import { computed, ref } from "vue";

import type { Action, POSProjection } from "~/types/pos";
import { usePosCashSession } from "~/composables/usePosCashSession";

import { makeProjection } from "./_posSaleHarness";

vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), warning: vi.fn() } }));

// O "Estornei na maquininha" leva o valor que a tela mostrou: é o que o operador
// estornou NA maquininha. Se a encomenda mudou entre a tela e o toque, o servidor
// recusa sem gravar (409 `card_machine_refund_changed`), e a tela relê o valor.
function makeCashSession(actionCall: ReturnType<typeof vi.fn>) {
  const posValue = ref<POSProjection | null>(makeProjection());
  // O aviso já na tela quando a projeção é relida: a lista que zera não fecha o diálogo.
  const avisoNaReleitura: unknown[] = [];
  const refresh = vi.fn(async () => {
    avisoNaReleitura.push(session.cashFailure.value);
  });
  const session = usePosCashSession({
    pos: computed(() => posValue.value),
    actions: computed(() => [] as Action[]),
    refresh,
    action: { call: actionCall },
  });
  return { session, refresh, avisoNaReleitura };
}

const MUDOU =
  "Nada foi registrado agora. O valor a estornar na maquininha deste pedido mudou: era R$ 30,00, agora é R$ 15,00. "
  + "Se você já fez o estorno na maquininha, pare e chame o gerente.";

describe("usePosCashSession: o estorno na maquininha leva o valor da tela", () => {
  beforeEach(() => vi.mocked(toast.error).mockClear());

  it("envia o valor que a tela mostrou", async () => {
    const actionCall = vi.fn().mockResolvedValue({ ok: true, refunded_q: 3000 });
    const { session, refresh } = makeCashSession(actionCall);

    const ok = await session.recordCardMachineRefund({ orderRef: "ENC-1", amountQ: 3000 });

    expect(ok).toBe(true);
    expect(actionCall).toHaveBeenCalledWith(
      "/api/v1/backstage/pos/card-machine-refund/ENC-1/",
      { body: expect.objectContaining({ amount_q: 3000 }) },
    );
    expect(refresh).toHaveBeenCalled();
  });

  it("a encomenda mudou: mostra a recusa do servidor, relê o valor e não oferece repetir o velho", async () => {
    const actionCall = vi.fn().mockRejectedValue({
      status: 409,
      data: {
        detail: MUDOU,
        field: "amount_q",
        errors: { amount_q: [MUDOU] },
        error: { code: "card_machine_refund_changed", message: MUDOU, field: "amount_q" },
      },
    });
    const { session, refresh, avisoNaReleitura } = makeCashSession(actionCall);

    const ok = await session.recordCardMachineRefund({ orderRef: "ENC-1", amountQ: 3000 });

    expect(ok).toBe(false);
    expect(refresh).toHaveBeenCalled();
    expect(avisoNaReleitura[0], "relida antes do aviso: a lista vazia fecha o diálogo").toMatchObject({ resolution: "review_amount" });
    expect(session.cashFailure.value).toEqual({
      gesture: "card_machine_refund",
      orderRef: "ENC-1",
      message: MUDOU,
      resolution: "review_amount",
    });
    // "O estorno segue pendente" contradiria a frase do servidor.
    expect(session.cashFailure.value?.message).not.toContain("segue pendente");
    expect(toast.error).not.toHaveBeenCalled();
  });

  it.each([
    ["refundCash", "cash_refund_changed"],
    ["recordCardMachineRefund", "card_machine_refund_changed"],
  ] as const)("%s: a recusa de B não apaga a de A, e cada uma sai quando a pessoa fecha ou resolve", async (toque, code) => {
    const actionCall = vi.fn().mockResolvedValue({ ok: true });
    for (const detail of ["era A", "era B", "era B de novo"]) actionCall.mockRejectedValueOnce({ status: 409, data: { detail, error: { code } } });
    const { session } = makeCashSession(actionCall);
    const avisos = () => session.cashFailures.value.map((f) => `${f.orderRef}: ${f.message}`);
    for (const [orderRef, depois] of [["A", "A: era A"], ["B", "A: era A, B: era B"], ["B", "A: era A, B: era B de novo"], ["B", "A: era A"]]) {
      await session[toque]({ orderRef: orderRef!, amountQ: 1500 });
      expect(avisos().join(", ")).toBe(depois);
    }
    session.dismissCashFailure(session.cashFailures.value[0]);
    expect(avisos()).toEqual([]);
  });

  it("o toque seguinte, com o valor novo, é outro gesto: chave nova", async () => {
    const actionCall = vi.fn()
      .mockRejectedValueOnce({ status: 409, data: { detail: MUDOU, error: { code: "card_machine_refund_changed" } } })
      .mockResolvedValueOnce({ ok: true, refunded_q: 1500 });
    const { session } = makeCashSession(actionCall);

    await session.recordCardMachineRefund({ orderRef: "ENC-1", amountQ: 3000 });
    const ok = await session.recordCardMachineRefund({ orderRef: "ENC-1", amountQ: 1500 });

    expect(ok).toBe(true);
    const [primeiro, segundo] = actionCall.mock.calls.map((call) => call[1].body);
    expect(segundo.amount_q).toBe(1500);
    expect(segundo.client_request_id).not.toBe(primeiro.client_request_id);
    expect(session.cashFailure.value).toBeNull();
  });
});
