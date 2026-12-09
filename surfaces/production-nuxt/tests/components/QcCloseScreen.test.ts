import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  computed,
  nextTick,
  onBeforeUnmount,
  onMounted,
  ref,
  watch,
} from "vue";
import { flushPromises, mount, type VueWrapper } from "@vue/test-utils";

import QcCloseScreen from "../../app/components/QcCloseScreen.vue";
import type {
  QCDefectProjection,
  QCGradeProjection,
  QCYieldReasonProjection,
} from "../../app/types/production";
import { nuxtUiStubs } from "../support/nuxtUiStubs";

const GRADES: QCGradeProjection[] = [
  {
    ref: "excellent",
    label: "Ótimo",
    rank: 40,
    markdown_percent: 0,
    is_default: false,
  },
  {
    ref: "standard",
    label: "Normal",
    rank: 30,
    markdown_percent: 0,
    is_default: true,
  },
  {
    ref: "fair",
    label: "Razoável",
    rank: 20,
    markdown_percent: 20,
    is_default: false,
  },
  {
    ref: "minimal",
    label: "Mínimo",
    rank: 10,
    markdown_percent: 50,
    is_default: false,
  },
];

// O catálogo que o servidor manda (#3395): três motivos por lista e unidade.
const YIELD_REASONS: QCYieldReasonProjection[] = (
  [
    ["shortfall", "count", "Peças maiores que o padrão"],
    ["shortfall", "count", "Massa perdida antes do forno"],
    ["shortfall", "count", "Receita feita com menos massa"],
    ["shortfall", "measured", "Ficou na bacia e no batedor"],
    ["shortfall", "measured", "Evaporou mais no cozimento"],
    ["shortfall", "measured", "Receita feita com menos insumo"],
    ["overshoot", "count", "Peças menores que o padrão"],
    ["overshoot", "count", "Sobra de massa aproveitada"],
    ["overshoot", "count", "Receita feita com mais massa"],
    ["overshoot", "measured", "Evaporou menos no cozimento"],
    ["overshoot", "measured", "Sobra aproveitada no preparo"],
    ["overshoot", "measured", "Receita feita com mais insumo"],
  ] as const
).map(([kind, measure, label], index) => ({ ref: `yield_${index}`, label, kind, measure }));

const DEFECTS: QCDefectProjection[] = [
  {
    ref: "shape",
    label: "Formato",
    hint: "Fora do padrão visual",
    forces_discard: false,
  },
  {
    ref: "color",
    label: "Cor",
    hint: "Assamento fora do ponto",
    forces_discard: false,
  },
  {
    ref: "burned",
    label: "Queimado",
    hint: "Sem condição de venda",
    forces_discard: true,
  },
];

const stubs = {
  Icon: true,
  OperatorNumpad: {
    props: ["disabled"],
    emits: ["digit", "backspace", "clear"],
    template: `
      <div>
        <button v-for="digit in ['0', '1', '2', '3', '4', '5', '6', '7', '8', '9']"
          :key="digit" type="button" :disabled="disabled" :data-digit="digit" @click="$emit('digit', digit)">
          {{ digit }}
        </button>
        <button type="button" :disabled="disabled" data-backspace @click="$emit('backspace')">⌫</button>
        <button type="button" :disabled="disabled" data-clear @click="$emit('clear')">Limpar</button>
      </div>
    `,
  },
  ...nuxtUiStubs,
  // A barra da base do kit: a ação como dados, desenhada como um botão.
  OperatorActionBar: {
    props: ["action", "contextLabel", "contextValue", "label"],
    template: `
      <footer :aria-label="label">
        <span data-bar-context>{{ contextLabel }} {{ contextValue }}</span>
        <button type="button" data-bar-action :disabled="action.disabled || action.loading"
          @click="action.onSelect && action.onSelect($event)">{{ action.label }}</button>
        <p v-if="action.disabled && action.reason" data-bar-reason>{{ action.reason }}</p>
      </footer>
    `,
  },
};

// O diálogo da casa (`useConfirm` do kit) no lugar do `window.confirm`.
const confirmDiscard = vi.fn(async () => true);

function installGlobals() {
  confirmDiscard.mockReset();
  confirmDiscard.mockResolvedValue(true);
  vi.stubGlobal("useConfirm", () => confirmDiscard);
  vi.stubGlobal("computed", computed);
  vi.stubGlobal("ref", ref);
  vi.stubGlobal("onMounted", onMounted);
  vi.stubGlobal("onBeforeUnmount", onBeforeUnmount);
  vi.stubGlobal("watch", watch);
  vi.stubGlobal("useSonner", { warning: vi.fn() });
}

function mountQc(
  overrides: Partial<InstanceType<typeof QcCloseScreen>["$props"]> = {},
  attachToDocument = false,
) {
  return mount(QcCloseScreen, {
    props: {
      title: "Pão francês",
      subtitle: "WO-001",
      planned: 40,
      started: 40,
      grades: GRADES,
      defects: DEFECTS,
      yieldCatalog: YIELD_REASONS,
      submitting: false,
      ...overrides,
    },
    global: { stubs },
    ...(attachToDocument ? { attachTo: document.body } : {}),
  });
}

const buttonByText = (wrapper: VueWrapper, text: string) =>
  wrapper.findAll("button").find((button) => button.text().includes(text));

async function enter(wrapper: VueWrapper, value: string) {
  for (const digit of value) {
    await wrapper.find(`[data-digit="${digit}"]`).trigger("click");
  }
}

beforeEach(installGlobals);
afterEach(() => vi.unstubAllGlobals());

describe("QcCloseScreen — classificação por grau", () => {
  it("usa Normal como saldo e envia no máximo um bucket por cada grau", async () => {
    const wrapper = mountQc();

    await buttonByText(wrapper, "Ótimo")!.trigger("click");
    await enter(wrapper, "10");
    await buttonByText(wrapper, "Razoável")!.trigger("click");
    await enter(wrapper, "5");
    await buttonByText(wrapper, "Mínimo")!.trigger("click");
    await enter(wrapper, "3");
    await buttonByText(wrapper, "Finalizar")!.trigger("click");

    await buttonByText(wrapper, "Formato")!.trigger("click");
    await nextTick();
    await buttonByText(wrapper, "Cor")!.trigger("click");

    const payload = wrapper.emitted("confirm")?.[0]?.[0] as {
      partition: Array<{
        quantity: string;
        quality_grade_ref?: string;
        quality_defect_ref?: string;
      }>;
    };
    expect(payload.partition).toEqual([
      { quantity: "10", quality_grade_ref: "excellent" },
      { quantity: "22", quality_grade_ref: "standard" },
      {
        quantity: "5",
        quality_grade_ref: "fair",
        quality_defect_ref: "shape",
      },
      {
        quantity: "3",
        quality_grade_ref: "minimal",
        quality_defect_ref: "color",
      },
    ]);
    expect(
      new Set(payload.partition.map((group) => group.quality_grade_ref)).size,
    ).toBe(payload.partition.length);
  });

  it("Ótimo pede somente quantidade e fecha sem motivo", async () => {
    const wrapper = mountQc();

    await buttonByText(wrapper, "Ótimo")!.trigger("click");
    await enter(wrapper, "40");
    await buttonByText(wrapper, "Finalizar")!.trigger("click");

    expect(wrapper.emitted("confirm")?.[0]?.[0]).toMatchObject({
      quantity: "40",
      partition: [{ quantity: "40", quality_grade_ref: "excellent" }],
    });
    expect(wrapper.text()).not.toContain("O que houve");
  });

  it("Usar o saldo leva ao grau o que falta, com o nome do gesto à vista", async () => {
    // P2-09: dois toques num grau levavam o lote inteiro para ele sem querer.
    const wrapper = mountQc();
    const fair = buttonByText(wrapper, "Razoável")!;

    await fair.trigger("click");
    await fair.trigger("click");
    expect(fair.attributes("aria-label")).toContain("0 unidades");

    const useBalance = wrapper.find("[data-qc-use-balance]");
    expect(useBalance.text()).toBe("Usar o saldo: 40");
    await useBalance.trigger("click");

    expect(fair.attributes("aria-label")).toContain("40 unidades");
    expect(
      wrapper.find('[data-grade-ref="standard"]').attributes("aria-label"),
    ).toContain("0 unidades");
    expect(wrapper.find("[data-qc-use-balance]").exists()).toBe(false);

    await buttonByText(wrapper, "Finalizar")!.trigger("click");
    await buttonByText(wrapper, "Formato")!.trigger("click");

    expect(wrapper.emitted("confirm")?.[0]?.[0]).toMatchObject({
      quantity: "40",
      partition: [
        {
          quantity: "40",
          quality_grade_ref: "fair",
          quality_defect_ref: "shape",
        },
      ],
    });
  });

  it("Usar o saldo preserva outros graus e Perda e toma somente o que resta", async () => {
    const wrapper = mountQc();

    await buttonByText(wrapper, "Ótimo")!.trigger("click");
    await enter(wrapper, "7");
    await buttonByText(wrapper, "Perda")!.trigger("click");
    await enter(wrapper, "3");

    const fair = buttonByText(wrapper, "Razoável")!;
    await fair.trigger("click");
    await wrapper.find("[data-qc-use-balance]").trigger("click");

    expect(fair.attributes("aria-label")).toContain("30 unidades");
    expect(
      wrapper.find('[data-grade-ref="excellent"]').attributes("aria-label"),
    ).toContain("7 unidades");
    expect(
      wrapper.find('button[aria-label="Perda: 3 unidades"]').exists(),
    ).toBe(true);
  });

  it("Razoável exige motivo mesmo com markdown configurado em zero", async () => {
    const grades = GRADES.map((grade) =>
      grade.ref === "fair" ? { ...grade, markdown_percent: 0 } : grade,
    );
    const wrapper = mountQc({ grades });

    await buttonByText(wrapper, "Razoável")!.trigger("click");
    await enter(wrapper, "5");
    await buttonByText(wrapper, "Finalizar")!.trigger("click");

    expect(wrapper.emitted("confirm")).toBeUndefined();
    await buttonByText(wrapper, "Formato")!.trigger("click");
    expect(wrapper.emitted("confirm")?.[0]?.[0]).toMatchObject({
      partition: expect.arrayContaining([
        {
          quantity: "5",
          quality_grade_ref: "fair",
          quality_defect_ref: "shape",
        },
      ]),
    });
  });

  it("mantém Perda separada, com quantidade e motivo próprios", async () => {
    const wrapper = mountQc();

    await buttonByText(wrapper, "Perda")!.trigger("click");
    await enter(wrapper, "4");
    await buttonByText(wrapper, "Finalizar")!.trigger("click");
    await buttonByText(wrapper, "Queimado")!.trigger("click");

    expect(wrapper.emitted("confirm")?.[0]?.[0]).toMatchObject({
      quantity: "40",
      partition: [
        { quantity: "36", quality_grade_ref: "standard" },
        {
          quantity: "4",
          quality_defect_ref: "burned",
          loss: true,
        },
      ],
    });
  });

  it("rendeu menos: o Normal aceita número, o motivo vem em um toque e a diferença fica como perda", async () => {
    // Beta 05/11: Normal era só saldo, e fechar abaixo do previsto exigia lançar
    // a diferença como Perda com motivo de defeito. P1-07: o motivo não pede teclado.
    // Dono, 24/11: a diferença nunca some; a folha diz que ela fica como perda.
    const wrapper = mountQc();

    await wrapper.find('[data-grade-ref="standard"]').trigger("click");
    expect(wrapper.find('[data-digit="1"]').attributes("disabled")).toBeUndefined();
    await enter(wrapper, "38");
    expect(wrapper.text()).not.toContain("Saldo automático");
    await buttonByText(wrapper, "Finalizar")!.trigger("click");

    expect(wrapper.text()).toContain("Rendeu 38 de 40 previstos?");
    const sheet = wrapper.find("[data-shortfall]").text().replace(/\s+/g, " ");
    expect(sheet).toContain(
      "A diferença de 2 un. fica registrada como perda, com este motivo, seu nome e a hora.",
    );
    expect(sheet).not.toContain("não entra");
    expect(wrapper.find("[data-shortfall] textarea").exists()).toBe(false);
    expect(wrapper.emitted("confirm")).toBeUndefined();
    await buttonByText(wrapper, "Massa perdida antes do forno")!.trigger("click");

    expect(wrapper.emitted("confirm")?.[0]?.[0]).toEqual({
      quantity: "38",
      partition: [{ quantity: "38", quality_grade_ref: "standard" }],
      yield_deviation_confirmed: true,
      yield_deviation_reason: "Massa perdida antes do forno",
      reason: "",
    });
  });

  it("rendeu menos por outro motivo: Outro abre o texto e envia a palavra do operador", async () => {
    const wrapper = mountQc();

    await wrapper.find('[data-grade-ref="standard"]').trigger("click");
    await enter(wrapper, "32");
    await buttonByText(wrapper, "Finalizar")!.trigger("click");
    await wrapper.find("[data-yield-other]").trigger("click");

    const confirm = buttonByText(wrapper, "Confirmar 32\u00a0un.")!;
    expect(confirm.attributes("disabled")).toBeDefined();
    await wrapper
      .find('textarea[aria-label="Motivo de ter rendido menos que o previsto"]')
      .setValue("Forno 2 desligou no meio");
    await buttonByText(wrapper, "Confirmar 32\u00a0un.")!.trigger("click");

    expect(wrapper.emitted("confirm")?.[0]?.[0]).toMatchObject({
      quantity: "32",
      yield_deviation_reason: "Forno 2 desligou no meio",
    });
  });

  it("rendeu mais: o motivo também vem em um toque", async () => {
    const wrapper = mountQc();

    await wrapper.find('[data-grade-ref="standard"]').trigger("click");
    await enter(wrapper, "42");
    await buttonByText(wrapper, "Finalizar")!.trigger("click");

    expect(wrapper.text()).toContain("Saíram 42, mais que os 40 previstos?");
    await buttonByText(wrapper, "Sobra de massa aproveitada")!.trigger("click");

    expect(wrapper.emitted("confirm")?.[0]?.[0]).toMatchObject({
      quantity: "42",
      yield_deviation_confirmed: true,
      yield_deviation_reason: "Sobra de massa aproveitada",
    });
  });

  it("Voltar ao saldo automático devolve o Normal ao saldo", async () => {
    const wrapper = mountQc();
    const normal = wrapper.find('[data-grade-ref="standard"]');
    await normal.trigger("click");
    await enter(wrapper, "5");
    const restore = wrapper.find("[data-qc-use-balance]");
    expect(restore.text()).toBe("Voltar ao saldo automático");
    await restore.trigger("click");
    expect(normal.attributes("aria-label")).toContain("40 unidades, saldo");
  });

  it("perda maior que o lote trava e diz isso, nunca 'realizado acima'", async () => {
    // Beta 05/11: Perda 99 num lote de 3 perguntava "Por que o realizado ficou
    // acima do previsto?" e deixava confirmar 99 unidades.
    const wrapper = mountQc({ planned: 3, started: 3 });

    await buttonByText(wrapper, "Perda")!.trigger("click");
    await enter(wrapper, "99");
    await buttonByText(wrapper, "Finalizar")!.trigger("click");

    expect(wrapper.text()).toContain("A perda (99) é maior que o lote (3). Confira.");
    expect(wrapper.text()).not.toContain("acima do previsto");
    expect(buttonByText(wrapper, "Confirmar 99")).toBeUndefined();
    await buttonByText(wrapper, "Corrigir a perda")!.trigger("click");
    expect(wrapper.emitted("confirm")).toBeUndefined();
    expect(wrapper.find("[data-loss-exceeds]").exists()).toBe(false);
  });

  it("registra perda total como conclusão auditável, nunca como estorno", async () => {
    const wrapper = mountQc();

    await buttonByText(wrapper, "Perda")!.trigger("click");
    await enter(wrapper, "40");
    await buttonByText(wrapper, "Finalizar")!.trigger("click");
    await buttonByText(wrapper, "Queimado")!.trigger("click");

    expect(wrapper.emitted("confirm")?.[0]?.[0]).toMatchObject({
      quantity: "40",
      partition: [
        {
          quantity: "40",
          quality_defect_ref: "burned",
          loss: true,
        },
      ],
    });
    expect(wrapper.text()).not.toContain("estorno");
  });

  it("não oferece ações paralelas de detalhamento ou variação", () => {
    const wrapper = mountQc();

    expect(wrapper.text()).not.toContain("Detalhar");
    expect(wrapper.text()).not.toContain("Registrar variação");
  });

  it("não sequestra Tab/Enter de botões interativos", async () => {
    const wrapper = mountQc();
    const grade = buttonByText(wrapper, "Razoável")!;
    const tab = new KeyboardEvent("keydown", {
      key: "Tab",
      bubbles: true,
      cancelable: true,
    });

    grade.element.dispatchEvent(tab);
    await grade.trigger("keydown", { key: "Enter" });

    expect(tab.defaultPrevented).toBe(false);
    expect(wrapper.emitted("confirm")).toBeUndefined();
  });

  it("digita pelo teclado físico mesmo com o botão do grau em foco", async () => {
    const wrapper = mountQc({}, true);
    const grade = wrapper.find('[data-grade-ref="fair"]');
    await grade.trigger("click");

    grade.element.dispatchEvent(
      new KeyboardEvent("keydown", {
        key: "1",
        code: "Numpad1",
        bubbles: true,
        cancelable: true,
      }),
    );
    grade.element.dispatchEvent(
      new KeyboardEvent("keydown", {
        key: "5",
        code: "Numpad5",
        bubbles: true,
        cancelable: true,
      }),
    );
    await nextTick();

    expect(grade.attributes("aria-label")).toContain("15 unidades");

    grade.element.dispatchEvent(
      new KeyboardEvent("keydown", {
        key: "Enter",
        code: "NumpadEnter",
        bubbles: true,
        cancelable: true,
      }),
    );
    await nextTick();
    await buttonByText(wrapper, "Formato")!.trigger("click");

    expect(wrapper.emitted("confirm")?.[0]?.[0]).toMatchObject({
      partition: expect.arrayContaining([
        {
          quantity: "15",
          quality_grade_ref: "fair",
          quality_defect_ref: "shape",
        },
      ]),
    });
    wrapper.unmount();
  });

  it("aceita Backspace e C do teclado físico pelo mesmo alvo do numpad", async () => {
    const wrapper = mountQc({}, true);
    const grade = wrapper.find('[data-grade-ref="fair"]');
    await grade.trigger("click");
    for (const [key, code] of [
      ["1", "Digit1"],
      ["2", "Digit2"],
      ["Backspace", "Backspace"],
    ]) {
      grade.element.dispatchEvent(
        new KeyboardEvent("keydown", {
          key,
          code,
          bubbles: true,
          cancelable: true,
        }),
      );
    }
    await nextTick();
    expect(grade.attributes("aria-label")).toContain("1 unidades");

    grade.element.dispatchEvent(
      new KeyboardEvent("keydown", {
        key: "c",
        code: "KeyC",
        bubbles: true,
        cancelable: true,
      }),
    );
    await nextTick();
    expect(grade.attributes("aria-label")).toContain("0 unidades");
    wrapper.unmount();
  });

  it("pergunta no diálogo da casa antes de descartar um QC preenchido", async () => {
    const nativeConfirm = vi.fn(() => true);
    vi.stubGlobal("confirm", nativeConfirm);
    confirmDiscard.mockResolvedValue(false);
    const wrapper = mountQc();
    await buttonByText(wrapper, "Razoável")!.trigger("click");
    await enter(wrapper, "5");

    await buttonByText(wrapper, "Voltar")!.trigger("click");
    await flushPromises();
    expect(wrapper.emitted("back")).toBeUndefined();
    expect(confirmDiscard).toHaveBeenCalledWith(
      expect.objectContaining({
        title: "Descartar as quantidades e os motivos informados?",
        confirmLabel: "Descartar e sair",
      }),
    );

    confirmDiscard.mockResolvedValue(true);
    await buttonByText(wrapper, "Voltar")!.trigger("click");
    await flushPromises();
    expect(wrapper.emitted("back")).toHaveLength(1);
    expect(nativeConfirm).not.toHaveBeenCalled();
  });

  it("expõe o que foi digitado para a página segurar o ‹ › entre lotes", async () => {
    const wrapper = mountQc();
    const screen = wrapper.vm as unknown as {
      isDirty: boolean;
      confirmDiscardChanges: (action: "leave" | "switch") => Promise<boolean>;
    };
    expect(screen.isDirty).toBe(false);
    await expect(screen.confirmDiscardChanges("switch")).resolves.toBe(true);
    expect(confirmDiscard).not.toHaveBeenCalled();

    await buttonByText(wrapper, "Razoável")!.trigger("click");
    await enter(wrapper, "5");
    expect(screen.isDirty).toBe(true);
    confirmDiscard.mockResolvedValue(false);
    await expect(screen.confirmDiscardChanges("switch")).resolves.toBe(false);
    expect(confirmDiscard).toHaveBeenCalledWith(
      expect.objectContaining({
        title: "Descartar as quantidades e os motivos informados?",
        confirmLabel: "Descartar e trocar de lote",
      }),
    );
    wrapper.unmount();
  });

  it("desabilita o numpad enquanto Normal é apenas o saldo automático", () => {
    const wrapper = mountQc();

    expect(wrapper.find('[data-digit="1"]').attributes("disabled")).toBe("");
  });
});

describe("QcCloseScreen — correção auditável", () => {
  const initialPartition = [
    { quantity: "30", quality_grade_ref: "standard" },
    {
      quantity: "6",
      quality_grade_ref: "fair",
      quality_defect_ref: "shape",
    },
    { quantity: "4", quality_defect_ref: "burned", loss: true },
  ];

  it("mantém o total, edita Perda com um número e integra cada motivo ao bucket", async () => {
    const wrapper = mountQc({
      mode: "correct",
      initialPartition,
    });

    expect(wrapper.text()).toContain("Correção de qualidade");
    expect(
      wrapper.find('[data-grade-ref="standard"]').attributes("aria-label"),
    ).toContain("30 unidades");
    const fairReason = wrapper.find(
      'button[aria-label="Editar motivo de Razoável: Formato"]',
    );
    const fairQuantity = wrapper.find('[data-grade-ref="fair"]');
    expect(fairReason.text()).toBe("Formato");
    expect(fairReason.classes()).toContain("h-8");
    expect(fairReason.classes()).toContain("rounded-md");
    expect(fairReason.classes()).toContain("ml-3");
    expect(fairReason.classes()).toContain("mr-2");
    expect(fairReason.classes()).toContain("w-[calc(100%-1.25rem)]");
    expect(fairReason.classes()).toContain("mt-14");
    expect(fairReason.classes()).toContain("z-20");
    expect(fairQuantity.classes()).toContain("absolute");
    expect(fairQuantity.classes()).toContain("inset-0");
    expect(wrapper.find("[data-qc-layout]").classes()).toContain("items-start");
    expect(fairReason.find('icon-stub[name="lucide:pencil"]').exists()).toBe(
      true,
    );
    expect(
      wrapper
        .find('[data-grade-card="fair"]')
        .text()
        .match(/Formato/g),
    ).toHaveLength(1);
    const lossReason = wrapper.find(
      'button[aria-label="Editar motivo da perda: Queimado"]',
    );
    expect(lossReason.text()).toBe("Queimado");
    expect(lossReason.classes()).toContain("h-8");
    expect(lossReason.classes()).toContain("rounded-md");
    expect(lossReason.classes()).toContain("w-[calc(100%-1rem)]");
    expect(lossReason.find('icon-stub[name="lucide:pencil"]').exists()).toBe(
      true,
    );
    expect(wrapper.text().match(/Queimado/g)).toHaveLength(1);

    await buttonByText(wrapper, "Perda")!.trigger("click");
    await enter(wrapper, "8");
    expect(
      wrapper.find('button[aria-label="Perda: 8 unidades"]').exists(),
    ).toBe(true);
    expect(
      wrapper.find('[data-grade-ref="standard"]').attributes("aria-label"),
    ).toContain("26 unidades");

    await wrapper
      .find('button[aria-label="Editar motivo de Razoável: Formato"]')
      .trigger("click");
    await buttonByText(wrapper, "Cor")!.trigger("click");
    await wrapper
      .find('button[aria-label="Editar motivo da perda: Queimado"]')
      .trigger("click");
    await buttonByText(wrapper, "Formato")!.trigger("click");

    const submit = buttonByText(wrapper, "Salvar correção")!;
    expect(submit.attributes("disabled")).toBeUndefined();
    await submit.trigger("click");

    // O motivo é perguntado ao operador; a tela nunca o escreve sozinha.
    expect(wrapper.emitted("confirm")).toBeUndefined();
    expect(wrapper.text()).toContain(
      "Por que a qualidade deste lote está sendo corrigida?",
    );
    await buttonByText(wrapper, "Contagem errada na finalização")!.trigger(
      "click",
    );
    await wrapper
      .find("[data-correction-reason]")
      .findAll("button")
      .find((button) => button.text() === "Salvar correção")!
      .trigger("click");

    const payload = wrapper.emitted("confirm")?.[0]?.[0] as {
      quantity: string;
      reason: string;
      partition: Array<{
        quantity: string;
        quality_grade_ref?: string;
        quality_defect_ref?: string;
        loss?: boolean;
      }>;
    };
    expect(payload).toEqual({
      quantity: "40",
      partition: [
        { quantity: "26", quality_grade_ref: "standard" },
        {
          quantity: "6",
          quality_grade_ref: "fair",
          quality_defect_ref: "color",
        },
        {
          quantity: "8",
          quality_defect_ref: "shape",
          loss: true,
        },
      ],
      yield_deviation_confirmed: false,
      yield_deviation_reason: "",
      reason: "Contagem errada na finalização",
    });
    expect(payload.partition.filter((group) => group.loss)).toEqual([
      { quantity: "8", quality_defect_ref: "shape", loss: true },
    ]);
  });

  it("permite criar e zerar Perda sem alterar a âncora", async () => {
    const wrapper = mountQc({
      mode: "correct",
      initialPartition: [{ quantity: "40", quality_grade_ref: "standard" }],
    });

    expect(wrapper.text()).toContain("Saldo automático");
    expect(wrapper.text()).toContain("Sem perda");

    await buttonByText(wrapper, "Perda")!.trigger("click");
    await enter(wrapper, "5");
    expect(
      wrapper.find('[data-grade-ref="standard"]').attributes("aria-label"),
    ).toContain("35 unidades");

    await wrapper.find("[data-clear]").trigger("click");
    expect(
      wrapper.find('[data-grade-ref="standard"]').attributes("aria-label"),
    ).toContain("40 unidades");
    expect(
      wrapper.find('button[aria-label^="Editar motivo da perda"]').exists(),
    ).toBe(false);
  });

  it("exige motivo escrito pelo operador e envia o texto dele", async () => {
    const wrapper = mountQc({
      mode: "correct",
      initialPartition,
    });
    await buttonByText(wrapper, "Perda")!.trigger("click");
    await enter(wrapper, "2");
    await buttonByText(wrapper, "Salvar correção")!.trigger("click");

    const sheet = wrapper.find("[data-correction-reason]");
    const sheetSubmit = sheet
      .findAll("button")
      .find((button) => button.text() === "Salvar correção")!;
    expect(sheetSubmit.attributes("disabled")).toBeDefined();
    await sheetSubmit.trigger("click");
    expect(wrapper.emitted("confirm")).toBeUndefined();

    await sheet
      .find('textarea[aria-label="Motivo da correção de qualidade"]')
      .setValue("  Duas peças estavam em outra bandeja  ");
    await sheetSubmit.trigger("click");

    expect(wrapper.emitted("confirm")?.[0]?.[0]).toMatchObject({
      reason: "Duas peças estavam em outra bandeja",
    });
  });

  it("não trata o preenchimento inicial como alteração e mostra o estado de envio", async () => {
    const wrapper = mountQc({
      mode: "correct",
      initialPartition,
    });

    await buttonByText(wrapper, "Voltar")!.trigger("click");
    await flushPromises();
    expect(confirmDiscard).not.toHaveBeenCalled();
    expect(wrapper.emitted("back")).toHaveLength(1);

    await wrapper.setProps({ submitting: true });
    const submit = buttonByText(wrapper, "Salvando correção…")!;
    expect(submit.attributes("disabled")).toBeDefined();
  });
});

describe("QcCloseScreen — a ação do momento no celular", () => {
  it("a barra da base fecha o lote pelo mesmo caminho do botão da mesa", async () => {
    const wrapper = mountQc();
    const bar = wrapper.find('footer[aria-label="Ação do lote"]');

    expect(bar.find("[data-bar-context]").text()).toBe("Realizado 40 de 40");
    // Na mesa o botão continua sob o teclado; abaixo de lg ele sai e fica a barra.
    expect(wrapper.find("[data-qc-submit]").classes()).toContain("max-lg:hidden");

    await buttonByText(wrapper, "Perda")!.trigger("click");
    await enter(wrapper, "4");
    await bar.find("[data-bar-action]").trigger("click");

    // A folha de motivos continua: a barra só abre a pergunta que falta.
    expect(wrapper.emitted("confirm")).toBeUndefined();
    expect(wrapper.text()).toContain("Qual o motivo principal da perda de 4?");
    await buttonByText(wrapper, "Queimado")!.trigger("click");

    expect(wrapper.emitted("confirm")?.[0]?.[0]).toMatchObject({
      quantity: "40",
      partition: [
        { quantity: "36", quality_grade_ref: "standard" },
        { quantity: "4", quality_defect_ref: "burned", loss: true },
      ],
    });
    await nextTick();
    expect(bar.find("[data-bar-action]").text()).toBe("Finalizando o lote…");
    expect(bar.find("[data-bar-action]").attributes("disabled")).toBeDefined();
  });

  it("na correção sem mudança, a barra diz por que ainda não salva", async () => {
    const wrapper = mountQc({
      mode: "correct",
      initialPartition: [{ quantity: "40", quality_grade_ref: "standard" }],
    });
    const bar = () => wrapper.find('footer[aria-label="Ação do lote"]');

    expect(bar().find("[data-bar-action]").text()).toBe("Salvar correção");
    expect(bar().find("[data-bar-action]").attributes("disabled")).toBeDefined();
    expect(bar().find("[data-bar-reason]").text()).toBe(
      "Mude um grau, a perda ou um motivo para salvar a correção.",
    );

    await buttonByText(wrapper, "Perda")!.trigger("click");
    await enter(wrapper, "2");
    expect(bar().find("[data-bar-action]").attributes("disabled")).toBeUndefined();
    expect(bar().find("[data-bar-reason]").exists()).toBe(false);
  });
});

describe("QcCloseScreen — sem teclado e em qualquer tela (WP-F03)", () => {
  it("digitar só no Normal conta como alteração (P2-08)", async () => {
    const wrapper = mountQc();
    const screen = wrapper.vm as unknown as { isDirty: boolean };

    await wrapper.find('[data-grade-ref="standard"]').trigger("click");
    await enter(wrapper, "18");

    expect(screen.isDirty).toBe(true);
  });

  it("Realizado conta só o que se vende, nunca a perda (P2-10)", async () => {
    const wrapper = mountQc({ planned: 26, started: 26 });
    await wrapper.find('[data-grade-ref="standard"]').trigger("click");
    await enter(wrapper, "24");
    await buttonByText(wrapper, "Perda")!.trigger("click");
    await enter(wrapper, "2");

    expect(
      wrapper.find('footer[aria-label="Ação do lote"] [data-bar-context]').text(),
    ).toBe("Realizado 24 de 26");
  });

  it("o encomendado do lote aparece antes do gesto, na unidade do lote (#3439)", () => {
    expect(mountQc().find("[data-qc-ordered]").exists()).toBe(false);
    expect(mountQc({ ordered: 6 }).find("[data-qc-ordered]").text()).toBe("6\u00a0un. encomendadas");
    expect(mountQc({ ordered: 1 }).find("[data-qc-ordered]").text()).toBe("1\u00a0un. encomendada");
    expect(
      mountQc({ ordered: 1.2, unit: "kg", planned: 2.5, started: 2.5 }).find("[data-qc-ordered]").text(),
    ).toBe("1,2\u00a0kg encomendados");
  });

  it("sem catálogo do servidor, só o Outro responde ao rendeu menos (#3395)", async () => {
    const wrapper = mountQc({ yieldCatalog: [] });
    await wrapper.find('[data-grade-ref="standard"]').trigger("click");
    await enter(wrapper, "38");
    await buttonByText(wrapper, "Finalizar")!.trigger("click");

    expect(wrapper.text()).toContain("Rendeu 38 de 40 previstos?");
    expect(wrapper.text()).not.toContain("Massa perdida antes do forno");
    expect(buttonByText(wrapper, "Outro")).toBeDefined();
  });

  it("lote de massa em quilos: escreve a unidade e fecha com vírgula (P1-22)", async () => {
    const wrapper = mountQc({ planned: 2.5, started: 2.5, unit: "kg" });

    expect(wrapper.find("[data-qc-anchor]").text()).toBe("Previsto: 2,5\u00a0kg");
    await wrapper.find('[data-grade-ref="standard"]').trigger("click");
    await enter(wrapper, "2");
    await wrapper.find("[data-qc-comma]").trigger("click");
    await enter(wrapper, "35");
    expect(wrapper.find("[data-qc-active-qty]").text()).toBe("2,35kg");
    expect(
      wrapper.find('[data-grade-ref="standard"]').attributes("aria-label"),
    ).toContain("2,35 kg");

    await buttonByText(wrapper, "Finalizar")!.trigger("click");
    expect(wrapper.text()).toContain("Rendeu 2,35 de 2,5\u00a0kg previstos?");
    // Lote pesado não fala em peça: a lista é a do preparo.
    expect(wrapper.text()).not.toContain("Peças maiores");
    await buttonByText(wrapper, "Evaporou mais no cozimento")!.trigger("click");

    expect(wrapper.emitted("confirm")?.[0]?.[0]).toMatchObject({
      quantity: "2.35",
      partition: [{ quantity: "2.35", quality_grade_ref: "standard" }],
    });
  });

  it("lote de peça não tem vírgula", () => {
    const wrapper = mountQc();
    expect(wrapper.find("[data-qc-comma]").exists()).toBe(false);
    expect(wrapper.find("[data-qc-anchor]").text()).toBe("Previsto: 40\u00a0un.");
  });

  it("abaixo de 640 px a tela é uma coluna, com os graus antes do teclado (P1-08)", () => {
    const wrapper = mountQc();
    const layout = wrapper.find("[data-qc-layout]");

    expect(layout.classes()).toContain("grid-cols-1");
    expect(layout.classes()).toContain("sm:grid-cols-[minmax(0,1fr)_12rem]");
    expect(layout.classes()).not.toContain("grid-cols-[minmax(0,1fr)_12rem]");
  });

  it("o teto do teclado avisa em vez de cortar calado", async () => {
    const warning = vi.fn();
    vi.stubGlobal("useSonner", { warning });
    const wrapper = mountQc();
    await buttonByText(wrapper, "Razoável")!.trigger("click");
    await enter(wrapper, "99999");

    expect(
      wrapper.find('[data-grade-ref="fair"]').attributes("aria-label"),
    ).toContain("9.999 unidades");
    expect(warning).toHaveBeenCalledWith("O teclado vai até 9.999.");
  });
});
