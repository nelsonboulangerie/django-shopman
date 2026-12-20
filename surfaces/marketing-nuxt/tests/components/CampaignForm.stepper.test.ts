import { mount } from "@vue/test-utils";
import { computed, ref, watch } from "vue";
import { beforeAll, describe, expect, it } from "vitest";
import CampaignForm from "~/components/CampaignForm.vue";
import KitUiStepper from "../../../operator-kit/app/components/UiStepper.vue";
import type { Campaign } from "~/types/campaign";
import { installMemoryLocalStorage } from "../support/localStorage";

// DEV-2026-1449: as etapas das Campanhas são a peça de etapas do kit (a mesma do PDV),
// e não o `NuxtStepper` com o status, a frase do celular e a tradução refeitos à mão.
// Aqui monta a `UiStepper` real do kit (o dublê do app fica de fora).
beforeAll(() => {
  Object.assign(globalThis, { computed, ref, watch });
  installMemoryLocalStorage();
});

function form(rule: Campaign | null) {
  return mount(CampaignForm, {
    props: {
      rule,
      triggers: [{ value: "production_finished", label: "lote pronto" }],
      platformOptions: [{ value: "instagram", label: "Instagram" }],
      templates: [
        {
          pk: 1,
          name: "Relâmpago",
          body: "oi",
          platform_variants: { instagram: { publication_format: "feed" } },
          variables: [],
          use_ai_generation: false,
          image_source: "",
        },
      ] as never,
      offers: [],
      platformLabels: { instagram: "Instagram" },
    },
    global: { components: { UiStepper: KitUiStepper }, stubs: { Icon: true } },
  });
}

const ready = {
  pk: 5,
  name: "Relâmpago das 17h30",
  trigger: "production_finished",
  trigger_label: "lote pronto",
  platforms: ["instagram"],
  template_id: 1,
  audience_rules: {},
  requires_approval: true,
  is_active: true,
} as unknown as Campaign;

describe("CampaignForm: as etapas são a UiStepper do kit", () => {
  it("a trilha é a peça do kit, com o rótulo e as cinco etapas da campanha", () => {
    const wrapper = form(null);
    const stepper = wrapper.findComponent(KitUiStepper);

    expect(stepper.exists(), "a trilha das Campanhas é a UiStepper do kit").toBe(true);
    expect(stepper.props("label")).toBe("Etapas da campanha");
    // As cinco etapas, com o mesmo texto de antes.
    expect(
      stepper
        .props("items")
        .map((item: { title: string; description?: string }) => [item.title, item.description]),
    ).toEqual([
      ["Objetivo", "Dê nome e escolha o que inicia a campanha."],
      ["Destinos", "Escolha onde cada consequência acontecerá."],
      ["Conteúdo", "Confira o modelo, a oferta e as composições."],
      ["Público e momento", "Defina público, horário e revisão."],
      ["Revisar", "Confira o que será salvo."],
    ]);
    // Rótulo e descrição embaixo do círculo: no `compact` as cinco descrições não cabem
    // numa linha (cortam a 4ª e a 5ª a 1280 px) e o `xl` quase dobra a altura da trilha.
    expect(stepper.props("size")).toBe("sm");
  });

  it("a etapa se anuncia uma vez só e a frase do celular é a da peça", () => {
    const wrapper = form(null);

    const status = wrapper.findAll('[role="status"]');
    expect(status.map((node) => node.text())).toEqual(["Etapa 1 de 5: Objetivo"]);
    const phrase = wrapper
      .findAll("p")
      .filter((node) => node.text().includes("Dê nome e escolha o que inicia a campanha."));
    expect(phrase.map((node) => node.text())).toEqual([
      "1. Objetivo · Dê nome e escolha o que inicia a campanha.",
    ]);
  });

  it("tocar numa etapa pronta leva a ela; a fechada não abre", async () => {
    const fresh = form(null);
    await fresh.find('button[aria-label="5. Revisar"]').trigger("mousedown", { button: 0 });
    expect(fresh.find('[aria-current="step"]').attributes("aria-label")).toBe("1. Objetivo");

    const wrapper = form(ready);
    await wrapper.find('button[aria-label="5. Revisar"]').trigger("mousedown", { button: 0 });
    expect(wrapper.find('[aria-current="step"]').attributes("aria-label")).toBe("5. Revisar");
    expect(wrapper.find('[role="status"]').text()).toBe("Etapa 5 de 5: Revisar");
  });
});
