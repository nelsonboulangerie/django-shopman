// A campanha relida do servidor volta como objeto NOVO. Se a versão é a mesma, o público
// que a pessoa estava montando continua (DEV-2026-2053).
import { mount } from "@vue/test-utils";
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { useAudienceCount } from "~/composables/useAudienceCount";
import FireCampaignPanel from "~/components/FireCampaignPanel.vue";

const rule = (over = {}) => ({ pk: 3, version: 1, name: "Novidade", trigger: "manual", platforms: ["whatsapp"], audience_rules: { tags: ["casa"] }, ...over });

beforeEach(() => {
  vi.useFakeTimers();
  const globals = { computed, ref, watch, onBeforeUnmount, useAudienceCount, flagMarketingSessionError: () => false, $fetch: async () => ({ total: 2, parts: [], can_approve: true, excluded_by_reason: {}, degraded_sources: [] }) };
  for (const [name, value] of Object.entries(globals)) vi.stubGlobal(name, value);
});
afterEach(() => void vi.useRealTimers().unstubAllGlobals());

it("reler a mesma versão mantém o público montado; versão nova recomeça", async () => {
  const wrapper = mount(FireCampaignPanel, {
    props: { rule: rule(), priceTiers: [{ value: "atacado", label: "Atacado" }], tags: [], rfmSegments: [] } as never,
    global: { stubs: { Icon: true } },
  });
  await wrapper.findAll('[role="radio"]')[1]!.trigger("click");
  const wholesale = wrapper.findAll('[role="checkbox"]').find((box) => box.element.closest('[data-slot="item"], [data-slot="checkbox"]')?.textContent?.includes("Atacado"))!;
  await wholesale.trigger("click");

  await wrapper.setProps({ rule: rule() } as never);
  await wrapper.find("form").trigger("submit");
  expect(wrapper.emitted("submit")?.at(-1)).toMatchObject([{ audience: { price_tiers: ["atacado"] } }]);

  await wrapper.setProps({ rule: rule({ version: 2 }) } as never);
  await wrapper.find("form").trigger("submit");
  expect(wrapper.emitted("submit")?.at(-1)).toMatchObject([{ audience: {} }]);
});
