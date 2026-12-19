// A barra do lote com exceção da Qualidade é a peça canônica de várias partes do Nuxt UI
// (`NuxtProgressGroup`, a mesma da vitrine do kit e do Compras), não spans com largura à mão:
//
// 1. as partes (aprovado, rebaixado, perda) contra o total do lote, cada uma num nome de
//    cor do tema (`success`, `warning`, `error`), sem classe de cor copiada;
// 2. o leitor de tela lê UM rótulo, as partes em fila ("8 padrão, 1 razoável (−20%), 1 perda"),
//    como antes: `role="img"` com o `aria-label` em volta da barra, e os `progressbar` de
//    cada parte (o componente desenha um por parte) fora da leitura (`aria-hidden`);
// 3. a legenda escrita logo abaixo segue igual.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { computed, ref } from "vue";
import { mount } from "@vue/test-utils";

import QualityGatePanel from "../../app/components/QualityGatePanel.vue";
import type {
  QCGradeProjection,
  QCOrderCardProjection,
} from "../../app/types/production";
import { nuxtUiStubs } from "../support/nuxtUiStubs";

const GRADES: QCGradeProjection[] = [
  { ref: "standard", label: "Padrão", rank: 30, markdown_percent: 0, is_default: true },
  { ref: "fair", label: "Razoável", rank: 20, markdown_percent: 20, is_default: false },
];

function exceptionLot(partition: QCOrderCardProjection["partition"]): QCOrderCardProjection {
  return {
    pk: 7,
    ref: "WO-7",
    rev: 1,
    recipe_name: "Croissant",
    output_sku: "CROISSANT",
    position_ref: "",
    status: "finished",
    planned_qty: "10",
    started_qty: "10",
    started_at_display: "",
    elapsed_minutes: 0,
    can_close: false,
    closed: true,
    can_correct: true,
    quality_reviewed: false,
    partition,
    correction_count: 0,
    last_correction_at_display: "",
    full_price_qty: "8",
    discounted_qty: "1",
    loss_qty: "1",
    quality_exception: true,
    closed_by: "Rafael",
    closed_at_display: "07:00",
    typical_loss_qty: "",
    alert_waiting_count: 0,
  };
}

function mountLot(partition: QCOrderCardProjection["partition"]) {
  return mount(QualityGatePanel, {
    props: {
      orders: [exceptionLot(partition)],
      grades: GRADES,
      defects: [],
      isToday: true,
      batchAvailable: true,
      submitting: false,
      reviewAvailable: () => true,
      correctionAvailable: () => true,
    },
    global: { stubs: { Icon: true, ...nuxtUiStubs } },
  });
}

function bar(wrapper: ReturnType<typeof mount>) {
  const group = wrapper.findComponent({ name: "NuxtProgressGroup" });
  expect(group.exists(), "a barra do lote é o NuxtProgressGroup do Nuxt UI").toBe(true);
  const img = wrapper.get("[data-quality-exception]").find('[role="img"]');
  return {
    label: img.attributes("aria-label"),
    groupInsideImg: img.findComponent({ name: "NuxtProgressGroup" }).exists(),
    groupHidden: group.attributes("aria-hidden"),
    segments: group.findAll('[role="progressbar"]').map((segment) => ({
      color: segment.attributes("data-color"),
      value: Number(segment.attributes("aria-valuenow")),
      max: Number(segment.attributes("aria-valuemax")),
    })),
  };
}

beforeEach(() => {
  vi.stubGlobal("computed", computed);
  vi.stubGlobal("ref", ref);
});
afterEach(() => vi.unstubAllGlobals());

const THREE_PARTS: QCOrderCardProjection["partition"] = [
  { quantity: "8", quality_grade_ref: "standard", quality_defect_ref: "", loss: false },
  { quantity: "1", quality_grade_ref: "fair", quality_defect_ref: "", loss: false },
  { quantity: "1", quality_grade_ref: "", quality_defect_ref: "", loss: true },
];

describe("a barra do lote com exceção é o NuxtProgressGroup", () => {
  it("as três partes contra o total do lote, nas cores do tema", () => {
    expect(bar(mountLot(THREE_PARTS)).segments).toEqual([
      { color: "success", value: 8, max: 10 },
      { color: "warning", value: 1, max: 10 },
      { color: "error", value: 1, max: 10 },
    ]);
  });

  it("o leitor de tela lê um rótulo só, com as partes em fila", () => {
    const { label, groupInsideImg, groupHidden } = bar(mountLot(THREE_PARTS));
    expect(label).toBe("8 padrão, 1 razoável (−20%), 1 perda");
    expect(groupInsideImg, "a barra mora dentro da imagem rotulada").toBe(true);
    expect(groupHidden, "os progressbar de cada parte ficam fora da leitura").toBe("true");
  });

  it("a legenda escrita segue logo abaixo, com a cor de cada parte", () => {
    const legend = mountLot(THREE_PARTS)
      .get("[data-quality-exception]")
      .findAll("ul > li")
      .map((item) => ({ text: item.text(), tone: item.classes().find((name) => name.startsWith("text-")) }));
    expect(legend).toEqual([
      { text: "8 padrão", tone: "text-foreground" },
      { text: "1 razoável (−20%)", tone: "text-warning" },
      { text: "1 perda", tone: "text-destructive" },
    ]);
  });
});
