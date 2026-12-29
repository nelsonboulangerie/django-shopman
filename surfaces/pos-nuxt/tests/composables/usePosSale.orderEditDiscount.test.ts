import { expect, it, vi } from "vitest";
import { toast } from "vue-sonner";

import * as orderEdit from "~/presentation/orderEdit";
import { makeSale, makeTabPayload } from "./_posSaleHarness";

vi.mock("vue-sonner", () => ({ toast: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() } }));

it.each([
  ["percent", "10.0", "NELSON5", "cortesia", "O preço já inclui 10% de desconto na venda (cortesia) e o cupom NELSON5. O que você acrescentar entra pelo preço de hoje. "],
  ["fixed", "7.5", "", "", "O preço já inclui R$ 7,50 de desconto na venda. O que você acrescentar entra pelo preço de hoje. "],
  ["", "", "", "", ""],
])("o aviso da edição: %s %s %s", (discount_type, discount_value, coupon_code, reason, text) => {
  expect(orderEdit).toHaveProperty("orderEditNotice");
  const notice = orderEdit.orderEditNotice({ discount_type, discount_value, coupon_code }, reason).replace(/\u00a0/g, " ");
  expect(notice).toBe(`${text}As mudanças valem para a encomenda depois de salvar.`);
});

it("a comanda do refazer que tinha desconto avisa, e os campos não o levam", async () => {
  const { sale, handles } = makeSale();
  await sale.loadPreparedTab(makeTabPayload({ discount_type: "percent", discount_value: "10", coupon_code: "NELSON5" }) as never);
  expect(vi.mocked(toast.info)).toHaveBeenCalledWith(expect.stringContaining("tinha 10% de desconto na venda e o cupom NELSON5"));
  expect(sale.editIntent()).not.toHaveProperty("manual_discount.value");
  handles.dispose();
});
