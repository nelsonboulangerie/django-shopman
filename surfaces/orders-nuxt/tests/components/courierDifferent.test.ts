import { mount } from "@vue/test-utils";
import { describe, expect, it, vi } from "vitest";
import { computed, nextTick, ref, watch } from "vue";
import CourierDifferentDialog from "../../app/components/CourierDifferentDialog.vue";
import { agreedAnswer, differentBody, handLines, isAnswered, methodOptions, modeOptions } from "../../app/presentation/courierBack";

vi.stubGlobal("computed", computed);
vi.stubGlobal("ref", ref);
vi.stubGlobal("watch", watch);

const ana = { ref: "WEB-261228-0412", name: "Ana", amount_q: 7400, method: "cash", change_q: 2600, not_received_block: "" };
const bruno = { ref: "WEB-261228-0415", name: "Bruno", amount_q: 3800, method: "debit", change_q: 0, not_received_block: "" };
const plain = (lines: string[]) => lines.map((line) => line.replace(/\u00a0/g, " "));

describe("Voltou diferente", () => {
  it("como combinado: a mão recebe o de sempre e nada diferente é enviado", () => {
    const answers = { [ana.ref]: agreedAnswer(), [bruno.ref]: agreedAnswer() };
    expect(plain(handLines([ana, bruno], answers, "Maquininha Azul"))).toEqual([
      "Maquininha Azul",
      "R$ 38,00 no débito do pedido 0415: confira o comprovante",
      "R$ 100,00 em dinheiro, com o troco",
    ]);
    expect(differentBody(answers)).toEqual({});
  });

  it("a sacola voltou e o outro pagou em outra forma: uma resposta por pedido", () => {
    const answers = {
      [ana.ref]: { mode: "not_received" as const, method: "", why: "Ninguém atendeu" },
      [bruno.ref]: { mode: "other" as const, method: "cash", why: "" },
    };
    expect(plain(handLines([ana, bruno], answers, "Maquininha Azul"))).toEqual([
      "Maquininha Azul", "A sacola do pedido 0412", "R$ 64,00 em dinheiro, com o troco",
    ]);
    expect(differentBody(answers)).toEqual({
      not_received: { [ana.ref]: "Ninguém atendeu" }, paid_with: { [bruno.ref]: "cash" },
    });
  });

  it("não oferece a forma combinada como outra, e diz por que a do iFood não vale", () => {
    expect(methodOptions(ana).map((o) => o.value)).toEqual(["debit", "credit"]);
    const blocked = modeOptions({ ...ana, not_received_block: "Pedido do iFood: a devolução é feita no portal do iFood." })[2];
    expect(blocked).toMatchObject({ disabled: true, description: expect.stringContaining("portal do iFood") });
  });

  it("só confere quando toda resposta está completa", async () => {
    expect(isAnswered({ mode: "other", method: "", why: "" })).toBe(false);
    const Group = { name: "NuxtRadioGroup", props: ["modelValue", "items"], emits: ["update:modelValue"], template: "<div />" };
    const w = mount(CourierDifferentDialog, {
      props: { open: true, order: { courier_return_stops: [ana], courier_return_machine: "" } },
      global: {
        stubs: {
          NuxtModal: { template: "<div><slot name='body' /><slot name='footer' /></div>" },
          NuxtRadioGroup: Group, NuxtFormField: { template: "<div><slot /></div>" }, NuxtAlert: { template: "<div><slot name='description' /></div>" },
          NuxtButton: { props: ["label", "disabled"], template: "<button :disabled='disabled'>{{ label }}</button>" },
        },
      },
    });
    const confirm = () => w.get("[data-different-confirm]");
    expect(confirm().attributes("disabled")).toBeUndefined();
    w.findAllComponents(Group)[0]!.vm.$emit("update:modelValue", "not_received");
    await nextTick();
    expect(confirm().attributes("disabled")).toBeDefined();
    w.findAllComponents(Group)[1]!.vm.$emit("update:modelValue", "O cliente recusou");
    await nextTick();
    await confirm().trigger("click");
    expect(w.emitted("confirm")).toEqual([[{ not_received: { [ana.ref]: "O cliente recusou" } }]]);
  });
});
