import { beforeEach, describe, expect, it, vi } from "vitest";
import { computed, nextTick, ref, type Ref } from "vue";
import { mockNuxtImport } from "@nuxt/test-utils/runtime";
import { toast } from "vue-sonner";

import { usePosCashSession } from "~/composables/usePosCashSession";
import type { POSProjection } from "~/types/pos";

import { makeProjection } from "./_posSaleHarness";

// #2952: a fila sem conexão que barra o fechamento não pode virar toast atrás
// do véu do diálogo. A recusa mora no aviso do gesto, com a saída que a resolve.
let fila: { unsent: Ref<number>; conflicts: Ref<number>; flush: ReturnType<typeof vi.fn> };
mockNuxtImport("usePosOfflineSales", () => () => ({
  unsentCount: fila.unsent,
  conflictCount: fila.conflicts,
  sales: ref([]),
  sending: ref(false),
  durable: ref(true),
  isOnline: ref(true),
  flush: fila.flush,
  retry: vi.fn(),
  sendWithServerTotal: vi.fn(),
}));

const call = vi.fn(async () => ({}));
function session(projection: POSProjection = makeProjection()) {
  return usePosCashSession({
    pos: computed(() => projection),
    actions: computed(() => []),
    refresh: vi.fn(async () => {}),
    action: { call },
  });
}

describe("fechar o caixa com vendas sem conexão (#2952)", () => {
  beforeEach(() => {
    fila = { unsent: ref(1), conflicts: ref(0), flush: vi.fn() };
    call.mockClear();
  });

  it("a recusa fica no gesto, com a saída de enviar, e não vai ao servidor", async () => {
    const erro = vi.spyOn(toast, "error").mockImplementation(() => "");
    const cash = session();

    await expect(cash.closeCashShift({ amount: "100,00", notes: "" })).resolves.toBe(false);

    expect(cash.cashFailure.value).toMatchObject({
      gesture: "close_shift",
      resolution: "send_offline_sales",
    });
    expect(cash.cashFailure.value?.message).toContain("1 venda feita sem conexão");
    expect(cash.cashFailure.value?.message).toContain("Envie antes de fechar o caixa");
    expect(call).not.toHaveBeenCalled();
    expect(erro).not.toHaveBeenCalled();
    erro.mockRestore();
  });

  it("com venda recusada pelo servidor, a saída é abrir a lista", async () => {
    fila = { unsent: ref(2), conflicts: ref(1), flush: vi.fn() };
    const cash = session();

    await expect(cash.closeCashShift({ amount: "100,00", notes: "" })).resolves.toBe(false);

    expect(cash.cashFailure.value).toMatchObject({ resolution: "review_offline_sales" });
    expect(cash.cashFailure.value?.message).toContain("Uma delas não entrou");
    expect(call).not.toHaveBeenCalled();
  });

  it("quando a fila zera, o aviso que mandava enviar sai da tela", async () => {
    const cash = session();
    await cash.closeCashShift({ amount: "100,00", notes: "" });
    expect(cash.cashFailure.value).not.toBeNull();

    fila.unsent.value = 0;
    await nextTick();

    expect(cash.cashFailure.value).toBeNull();
  });
});
