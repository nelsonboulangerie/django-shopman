// A receita relida do servidor volta como objeto NOVO: duplicar com ela aberta não pode
// perder o nome digitado (DEV-2026-2053).
import { computed, nextTick, reactive, ref, watch } from "vue";
import { mount } from "@vue/test-utils";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import RecipeDuplicatePanel from "../../app/components/RecipeDuplicatePanel.vue";
import { nuxtUiStubs } from "../support/nuxtUiStubs";

beforeEach(() => {
  for (const [name, value] of Object.entries({ computed, nextTick, reactive, ref, watch })) vi.stubGlobal(name, value);
});
afterEach(() => vi.unstubAllGlobals());

it("reler a mesma receita mantém o nome digitado; outra receita recomeça", async () => {
  const recipe = (over = {}) => ({ ref: "pao-b", name: "Pão B", revision: "r1", current_version_number: 3, ...over }) as never;
  const wrapper = mount(RecipeDuplicatePanel, { props: { open: true, source: recipe(), fromVersion: 3 }, global: { stubs: nuxtUiStubs } });
  const label = () => (wrapper.findAll("input")[0]!.element as HTMLInputElement).value;
  await wrapper.findAll("input")[0]!.setValue("Pão B integral");

  await wrapper.setProps({ source: recipe() });
  expect(label()).toBe("Pão B integral");

  await wrapper.setProps({ source: recipe({ ref: "pao-c", name: "Pão C" }) });
  expect(label()).toBe("Pão C (cópia)");
});
