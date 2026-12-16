import { afterEach, describe, expect, it } from "vitest";
import { mountSuspended } from "@nuxt/test-utils/runtime";

import PosPaymentWorkspace from "~/components/PosPaymentWorkspace.vue";
import { review, workspaceProps } from "../support/paymentWorkspaceProps";

/**
 * O cupom no balcão: o mesmo da loja, com as mesmas regras. A tela pede o código,
 * a revisão confere; a recusa diz o motivo e o que fazer, onde o operador olha.
 */
describe("PosPaymentWorkspace: o cupom que o cliente trouxe", () => {
  afterEach(() => { document.body.innerHTML = ""; });

  it("o operador digita o código e aplica; a tela não decide nada sozinha", async () => {
    const w = await mountSuspended(PosPaymentWorkspace, { props: workspaceProps() });
    expect(w.find("[data-pos-coupon-button]").exists(), "o Pagamento não tem o botão do cupom").toBe(true);
    await w.find("[data-pos-coupon-button]").trigger("click");
    await w.vm.$nextTick();
    const field = document.body.querySelector<HTMLInputElement>("[data-pos-coupon-input] input, input[data-pos-coupon-input]");
    expect(field, "o diálogo do cupom não abriu").not.toBeNull();
    field!.value = "natal10";
    field!.dispatchEvent(new Event("input"));
    await w.vm.$nextTick();
    document.body.querySelector("[data-pos-coupon-form]")!.dispatchEvent(new Event("submit", { cancelable: true }));
    await w.vm.$nextTick();
    expect(w.emitted("applyCoupon")).toEqual([["natal10"]]);
  });

  it("aplicado, o botão diz o código; a revisão diz quanto ele tirou", async () => {
    const w = await mountSuspended(PosPaymentWorkspace, {
      props: workspaceProps({
        couponCode: "NATAL10",
        review: review({ coupon: { code: "NATAL10", discount_q: 120, discount_display: "R$ 1,20" } }),
      }),
    });
    const button = w.find("[data-pos-coupon-button]");
    expect(button.exists(), "o Pagamento não tem o botão do cupom").toBe(true);
    expect(button.text()).toContain("NATAL10");
    expect(button.attributes("aria-pressed")).toBe("true");
    await button.trigger("click");
    await w.vm.$nextTick();
    expect(document.body.textContent).toContain("Cupom NATAL10 tirou R$ 1,20");
  });

  it("recusado, o motivo e a saída ficam na tela, junto do botão e no diálogo", async () => {
    const refusal = "O cupom NATAL10 está fora da validade. Confira o código com o cliente ou tire o cupom para seguir.";
    const w = await mountSuspended(PosPaymentWorkspace, { props: workspaceProps({ couponRefusal: refusal }) });
    expect(w.find("[data-pos-coupon-refusal]").exists(), "a recusa do cupom não aparece").toBe(true);
    expect(w.find("[data-pos-coupon-refusal]").text()).toBe(refusal);
    await w.find("[data-pos-coupon-button]").trigger("click");
    await w.vm.$nextTick();
    expect(document.body.querySelector("[data-pos-coupon-modal-refusal]")?.textContent).toBe(refusal);
  });
});
