import { readFileSync } from "node:fs";
import { mount } from "@vue/test-utils";
import { computed, nextTick } from "vue";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import DraftRecoveryNotice from "~/components/DraftRecoveryNotice.vue";
import type { MarketingDraftConflict } from "~/utils/marketingDraft";

beforeAll(() => {
  Object.assign(globalThis, { computed });
});

function notice(
  conflicts: MarketingDraftConflict[],
  describe?: (field: string, value: unknown) => string | undefined,
) {
  return mount(DraftRecoveryNotice, {
    props: {
      state: "conflict",
      savedAt: 0,
      conflicts,
      labels: { audience_rules: "Público", platforms: "Plataformas" },
      describe,
    },
    global: { stubs: { Icon: true } },
  });
}

describe("DraftRecoveryNotice — conflito sem JSON na tela", () => {
  // ⚠️ Público e agendamento chegavam como `{"favorites":true,...}`: chave em inglês
  // e chaves na tela do gestor. Valor composto vira frase ou contagem.
  it("descreve o valor composto com a frase do dono do campo", () => {
    const text = notice(
      [
        {
          field: "audience_rules",
          base: {},
          current: { alerts: true },
          draft: { favorites: true, alerts: true },
        },
      ],
      (field, value) =>
        field === "audience_rules"
          ? Object.keys(value as object).join(" + ")
          : undefined,
    ).text();

    expect(text).toContain("Versão atual: alerts");
    expect(text).toContain("Seu rascunho: favorites + alerts");
    expect(text).not.toContain("{");
  });

  it("cai numa contagem quando ninguém descreve o campo — nunca em JSON", () => {
    const text = notice([
      {
        field: "audience_rules",
        base: {},
        current: { alerts: true },
        draft: { favorites: true, alerts: true },
      },
      {
        field: "platforms",
        base: [],
        current: ["whatsapp"],
        draft: [],
      },
    ]).text();

    expect(text).toContain("Versão atual: 1 critério");
    expect(text).toContain("Seu rascunho: 2 critérios");
    expect(text).toContain("Versão atual: 1 item");
    expect(text).toContain("Seu rascunho: nenhum");
    expect(text).not.toContain("{");
    expect(text).not.toContain("[");
    expect(text).not.toContain("whatsapp");
  });

  it("mantém as frases simples dos campos escalares", () => {
    const text = notice([
      { field: "name", base: "", current: "", draft: undefined },
      { field: "is_active", base: true, current: true, draft: false },
    ]).text();

    expect(text).toContain("Versão atual: em branco");
    expect(text).toContain("Seu rascunho: não preenchido");
    expect(text).toContain("Versão atual: sim");
    expect(text).toContain("Seu rascunho: não");
  });
});


function savedNotice(state: "saved" | "restored" | "rebased") {
  return mount(DraftRecoveryNotice, {
    props: { state, savedAt: Date.parse("2026-12-10T14:32:00-03:00"), conflicts: [] },
    global: { stubs: { Icon: true } },
  });
}

describe("DraftRecoveryNotice — o rascunho salvo é discreto e some sozinho", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  // Decisão do dono em #2444 (b): o aviso aparece discreto ao lado do botão de
  // enviar e some sozinho. O alerta de sucesso ocupava o topo do formulário e ficava
  // lá para sempre, competindo com o conteúdo que o gestor veio conferir.
  it("mostra o fato em uma linha, sem o bloco de alerta e sem 'neste dispositivo'", () => {
    const wrapper = savedNotice("saved");

    expect(wrapper.text()).not.toContain("neste dispositivo");
    const inline = wrapper.find("[data-draft-recovery-inline]");
    expect(inline.exists()).toBe(true);
    expect(inline.text()).toContain("Rascunho salvo");
    expect(inline.text()).toMatch(/\d{2}h\d{2}/);
    expect(inline.text()).not.toContain("neste dispositivo");
  });

  it("some sozinho depois de alguns segundos", async () => {
    const wrapper = savedNotice("saved");
    expect(wrapper.find("[data-draft-recovery-inline]").exists()).toBe(true);

    vi.advanceTimersByTime(4000);
    await nextTick();

    expect(wrapper.find("[data-draft-recovery-inline]").exists()).toBe(false);
  });

  it("o conflito continua pedindo os dois gestos, sem sumir sozinho", async () => {
    const wrapper = notice([
      { field: "name", base: "", current: "servidor", draft: "local" },
    ]);

    expect(wrapper.text()).toContain("Este conteúdo também mudou em outra sessão.");
    vi.advanceTimersByTime(10000);
    await nextTick();
    expect(wrapper.text()).toContain("Este conteúdo também mudou em outra sessão.");
  });
});

describe("DraftRecoveryNotice — lugar do aviso", () => {
  // O aviso discreto mora junto do rodapé de ação dos três formulários; no topo ele
  // disputava com o conteúdo que o gestor veio conferir.
  it("monta o aviso depois do rodapé de ação dos três formulários", () => {
    const components: Array<[string, string]> = [
      ["CampaignForm.vue", "flex flex-wrap items-center gap-2 border-t"],
      ["AnnouncementTemplateForm.vue", "flex items-center justify-end gap-2"],
      ["AnnouncementCard.vue", "data-review-actions"],
    ];
    for (const [file, marker] of components) {
      const source = readFileSync(`app/components/${file}`, "utf8");
      const start = source.indexOf(marker);
      const notice = source.indexOf("<DraftRecoveryNotice", start);
      expect(notice).toBeGreaterThan(start);
      expect(notice).toBeLessThan(source.indexOf("</div>", start));
    }
  });
});

describe("DraftRecoveryNotice — restaurado e combinado também somem", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("restaurado some sozinho depois de 4 s", async () => {
    const wrapper = savedNotice("restored");
    expect(wrapper.find("[data-draft-recovery-inline]").exists()).toBe(true);
    vi.advanceTimersByTime(4000);
    await nextTick();
    expect(wrapper.find("[data-draft-recovery-inline]").exists()).toBe(false);
  });

  it("combinado com a versão atual some sozinho depois de 4 s", async () => {
    const wrapper = savedNotice("rebased");
    expect(wrapper.find("[data-draft-recovery-inline]").exists()).toBe(true);
    vi.advanceTimersByTime(4000);
    await nextTick();
    expect(wrapper.find("[data-draft-recovery-inline]").exists()).toBe(false);
  });
});
