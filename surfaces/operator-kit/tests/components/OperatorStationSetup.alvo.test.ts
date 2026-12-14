import { beforeEach, describe, expect, it, vi } from "vitest";
import { mountSuspended } from "@nuxt/test-utils/runtime";
import OperatorStationSetup from "../../app/components/OperatorStationSetup.vue";

// O aviso de posto no Gestor ("Vincular", "Postos" e "Agora não") desenhava os botões
// no `xs` do Nuxt UI: `py-1` + `text-xs` dá 24 px de altura, medidos na prévia de 17/11
// (#2608, item 4; #5069). O conjunto mínimo da suíte só admite `md` e `xl` no botão,
// e a ação de aviso é `md` (`alertActions`): `py-1.5` + `text-sm` dá a altura do token
// `--spacing-control`. A trava monta a peça no modo `inline`, o do Gestor.

const holder = vi.hoisted(() => ({ state: null as any }));
vi.mock("../../app/composables/useStationProvision", async () => {
  const { ref } = await import("vue");
  holder.state = {
    workstations: ref<unknown[]>([]),
    copy: ref({
      setup_title: "Vincular este dispositivo a um posto de trabalho?",
      setup_lead: "Depois disso ele abre sozinho e pede PIN.",
      setup_empty: "Ainda não há posto cadastrado.",
      setup_confirm: "Vincular",
      manage_title: "Postos",
    }),
    allowed: ref(true),
    loaded: ref(true),
    busy: ref(false),
    error: ref(""),
    confirmFor: ref(""),
    load: vi.fn(async () => {}),
    provision: vi.fn(async () => true),
  };
  return { useStationProvision: () => holder.state };
});

const STATION = { ref: "caixa-1", label: "Caixa 1", kind_label: "Caixa", hint: "" };

function actions(wrapper: Awaited<ReturnType<typeof mountSuspended>>) {
  return wrapper.get("[data-station-setup-actions]").findAll("a, button");
}

/** A altura `md` do botão do Nuxt UI, e nunca a `xs`. */
function expectMdHeight(classes: string[], label: string) {
  expect(classes, `${label}: botão no xs (24 px)`).not.toContain("py-1");
  expect(classes, `${label}: botão no xs (24 px)`).not.toContain("text-xs");
  expect(classes, `${label}: botão fora da altura md`).toContain("py-1.5");
  expect(classes, `${label}: botão fora da altura md`).toContain("text-sm");
}

describe("OperatorStationSetup inline: os botões do aviso de posto têm a altura md", () => {
  beforeEach(() => {
    holder.state.workstations.value = [];
    holder.state.allowed.value = true;
    holder.state.loaded.value = true;
  });

  it("sem posto cadastrado: Postos e Agora não", async () => {
    const wrapper = await mountSuspended(OperatorStationSetup, {
      props: { mode: "inline", emptyTo: "/workstations" },
    });
    const buttons = actions(wrapper);
    expect(buttons.map((b) => b.text())).toEqual(["Postos", "Agora não"]);
    for (const button of buttons) expectMdHeight(button.classes(), button.text());
  });

  it("com posto cadastrado: Vincular e Agora não", async () => {
    holder.state.workstations.value = [STATION];
    const wrapper = await mountSuspended(OperatorStationSetup, {
      props: { mode: "inline", emptyTo: "/workstations" },
    });
    const buttons = actions(wrapper);
    expect(buttons.map((b) => b.text())).toEqual(["Vincular", "Agora não"]);
    for (const button of buttons) expectMdHeight(button.classes(), button.text());
  });
});
