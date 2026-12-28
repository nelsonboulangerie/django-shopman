// A pergunta de custo antes de gravar: mostra o que o servidor perguntou, deixa corrigir
// item a item e deixa seguir. Recusa de outro tipo não abre pergunta nenhuma.
import { computed } from "vue";
import { mount } from "@vue/test-utils";
import { describe, expect, it, vi } from "vitest";

import ReceiptCostQuestions from "../../app/components/ReceiptCostQuestions.vue";
import { receiptCostFixField, receiptCostQuestionsFrom } from "../../app/presentation/purchase";
import type { ReceiptCostQuestion } from "../../app/types/purchase";

vi.stubGlobal("computed", computed);

const geleia: ReceiptCostQuestion = {
  lineId: "l1",
  name: "Geleia de figo",
  kind: "above_price",
  message: "Cada unidade sai a R$ 240,00 e é vendida a R$ 42,00.",
};
const fermento: ReceiptCostQuestion = {
  lineId: "l2",
  name: "Fermento",
  kind: "first_manual",
  message: "Entram 25 g de Fermento, a R$ 4.800,00 o quilo. Está certo?",
};

const NuxtModal = {
  props: ["open"],
  template: `<div v-if="open"><slot name="body" /><slot name="footer" /></div>`,
};
const NuxtButton = { props: ["label"], template: `<button>{{ label }}</button>` };

function abre(questions: ReceiptCostQuestion[], asksPackage = false) {
  return mount(ReceiptCostQuestions, {
    props: { questions, pending: false, asksPackage },
    global: { stubs: { NuxtModal, NuxtButton, NuxtCard: { template: "<div><slot /></div>" } } },
  });
}

describe("pergunta de custo ao receber", () => {
  it("sem pergunta, nada abre", () => {
    expect(abre([]).text()).toBe("");
  });

  it("mostra cada item com a frase do servidor, corrige um e confirma todos", async () => {
    const tela = abre([geleia, fermento]);
    expect(tela.text()).toContain("Custa mais do que se cobra");
    expect(tela.text()).toContain("Primeira compra sem nota");
    expect(tela.text()).toContain(fermento.message);

    await tela.find('[data-cost-question="l2"] [data-cost-fix]').trigger("click");
    expect(tela.emitted("fix")).toEqual([[fermento]]);

    await tela.find("[data-cost-confirm]").trigger("click");
    expect(tela.emitted("confirm")).toHaveLength(1);
  });

  // Os dois botões da prévia que o dono aprovou, e só quando a pergunta está sozinha.
  it.each([
    ["só o preço, item contado em unidade", [geleia], true, "Dizer quantas vêm na caixa", "O custo é esse mesmo"],
    ["só o preço, item sem embalagem a dizer", [geleia], false, "Corrigir", "O custo é esse mesmo"],
    ["só a primeira compra sem nota", [fermento], false, "Corrigir", "Está certo, confirmar entrada"],
    ["duas perguntas juntas", [geleia, fermento], true, "Corrigir", "Está certo, confirmar entrada"],
  ])("botões: %s", async (_caso, questions, asksPackage, corrigir, confirmar) => {
    const tela = abre(questions, asksPackage);
    expect(tela.findAll("[data-cost-fix]").map((botao) => botao.text())).toEqual(questions.map(() => corrigir));
    expect(tela.find("[data-cost-confirm]").text()).toBe(confirmar);

    await tela.find("[data-cost-fix]").trigger("click");
    expect(tela.emitted("fix")).toEqual([[questions[0]]]);
    await tela.find("[data-cost-confirm]").trigger("click");
    expect(tela.emitted("confirm")).toHaveLength(1);
  });

  it("a correção leva ao campo que resolve", () => {
    expect(receiptCostFixField(geleia, "un", false)).toBe("package");
    expect(receiptCostFixField(geleia, "un", true)).toBe("conversion");
    expect(receiptCostFixField(geleia, "kg", true)).toBe("qty");
    expect(receiptCostFixField(fermento, "un", false)).toBe("qty");
  });

  it("só a recusa de custo vira pergunta", () => {
    const recusa = (code: string) => ({ status: 400, data: { detail: "x", error: { code, lines: [geleia] } } });
    expect(receiptCostQuestionsFrom(recusa("cost_confirmation_required"))).toEqual([geleia]);
    expect(receiptCostQuestionsFrom(recusa("receipt_already_received"))).toEqual([]);
    expect(receiptCostQuestionsFrom(new Error("rede"))).toEqual([]);
  });
});
