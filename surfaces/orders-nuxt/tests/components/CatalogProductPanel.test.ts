import { afterEach, describe, expect, it, vi } from "vitest";
import { computed, reactive, ref, watch } from "vue";
import { flushPromises, mount } from "@vue/test-utils";
import CatalogProductPanel from "../../app/components/CatalogProductPanel.vue";
import type { ProductDetailProjection } from "../../app/types/catalog";
import OperatorConfirmDialog from "../../../operator-kit/app/components/OperatorConfirmDialog.vue";
import {
  answerConfirm,
  useConfirm,
} from "../../../operator-kit/app/composables/useConfirm";

vi.stubGlobal("computed", computed);
vi.stubGlobal("reactive", reactive);
vi.stubGlobal("ref", ref);
vi.stubGlobal("watch", watch);
vi.stubGlobal("useConfirm", useConfirm);
let archiveDialog: ReturnType<typeof mount> | null = null;
afterEach(() => {
  answerConfirm(false);
  archiveDialog?.unmount();
  archiveDialog = null;
});
const detail = {
  sku: "A",
  name: "Original",
  base_price_q: 500,
  unit: "un",
  availability_policy: "planned_ok",
  is_active: true,
  is_published: true,
  is_sellable: true,
  keywords: [],
  allergens: [],
  dietary_info: [],
  short_description: "",
  long_description: "",
  image_url: "",
  storage_tip: "",
  ingredients_text: "",
  unit_weight_g: null,
  shelf_life_days: null,
  production_cycle_hours: null,
  allows_next_day_sale: false,
  serves: "",
  approx_dimensions: "",
  social: {
    condition: "new",
    brand: "",
    gtin: "",
    mpn: "",
    google_product_category: "",
    tiktok_category_id: "",
    social_caption: "",
    hashtags: [],
  },
  fiscal: { profile: "standard", ncm: "", cest: "", unit: "UN", origin: "0" },
} as ProductDetailProjection;
function panel() {
  return mount(CatalogProductPanel, {
    props: {
      open: true,
      sku: "A",
      detail,
      loading: false,
      busy: false,
      assist: vi.fn(),
      assistBusy: () => false,
    },
    global: {
      stubs: {
        NuxtSlideover: {
          template:
            '<div><slot name="actions" /><slot name="body" /><slot name="footer" /></div>',
        },
        UiSheet: { template: "<div><slot /></div>" },
        UiSheetContent: { template: "<div><slot /></div>" },
        Icon: true,
        CatalogAiSuggest: true,
      },
    },
  });
}

describe("rascunho do produto", () => {
  it("conflito conserva a digitação e aguarda revisão explícita", async () => {
    const w = panel();
    await w.find('input[type="text"]').setValue("Meu rascunho");
    await w.setProps({
      conflict: {
        product: { ...detail, name: "Outra pessoa" },
        conflicting_fields: ["name"],
      },
    });
    expect(
      (w.find('input[type="text"]').element as HTMLInputElement).value,
    ).toBe("Meu rascunho");
    expect(w.text()).toContain("Nome. Valor atual: Outra pessoa");
    expect(w.find("[data-panel-save]").attributes("disabled")).toBeDefined();
    await w
      .findAll("button")
      .find((b) => b.text() === "Manter meu rascunho")!
      .trigger("click");
    expect(w.emitted("review-conflict")).toEqual([[true]]);
    expect(w.emitted("save")).toBeUndefined();
  });

  it("conflito de coleções mostra nome, primária e ordem sem serialização técnica", async () => {
    const w = panel();
    await w.setProps({
      conflict: {
        product: {
          ...detail,
          collections: [{ ref: "sweet", is_primary: true, sort_order: 4 }],
          collection_choices: [
            { ref: "sweet", name: "Doces", is_active: true },
          ],
        },
        conflicting_fields: ["collections"],
      },
    });
    expect(w.text()).toContain(
      "Coleções. Valor atual: Doces (primária), ordem 4",
    );
    expect(w.text()).not.toContain("[object Object]");
  });

  it.each([
    ["12.50", 1250],
    ["12,50", 1250],
    ["1.234,50", 123450],
  ])("preço digitado %s salva %d centavos", async (text, cents) => {
    const w = panel();
    await w.get('input[placeholder="0,00"]').setValue(text);
    await w.find("[data-panel-save]").trigger("click");
    expect(w.emitted("save")).toEqual([[{ base_price_q: cents }]]);
  });

  it("fechar um rascunho requer descarte explícito e não salva", async () => {
    archiveDialog = mount(OperatorConfirmDialog, { attachTo: document.body });
    const w = panel();
    await w.find('input[type="text"]').setValue("Meu rascunho");
    await w.find("[data-panel-discard]").trigger("click");
    await flushPromises();
    expect(w.emitted("update:open")).toBeUndefined();
    expect(document.body.textContent).toContain(
      "Há alterações não salvas neste produto",
    );
    await archiveDialog.get("[data-operator-confirm-keep]").trigger("click");
    await flushPromises();
    expect(
      (w.find('input[type="text"]').element as HTMLInputElement).value,
    ).toBe("Meu rascunho");
    await w.find("[data-panel-discard]").trigger("click");
    await flushPromises();
    await archiveDialog.get("[data-operator-confirm-act]").trigger("click");
    await flushPromises();
    expect(w.emitted("update:open")).toEqual([[false]]);
    expect(w.emitted("save")).toBeUndefined();
  });
});

describe("Arquivar produto", () => {
  it("é gesto na barra, fora do rascunho e nunca vira checkbox", async () => {
    const w = panel();
    const action = w.get("[data-product-archive]");
    expect(action.text()).toContain("Arquivar");
    archiveDialog = mount(OperatorConfirmDialog, { attachTo: document.body });
    await action.trigger("click");
    await flushPromises();
    expect(document.body.textContent).toContain(
      "O produto sai do cardápio, dos canais e das listas.",
    );
    await archiveDialog.get("[data-operator-confirm-act]").trigger("click");
    await flushPromises();
    expect(w.emitted("set-active")).toEqual([[false]]);
    expect(w.emitted("dirty-change")?.at(-1)).toEqual([false]);
    expect(w.find('input[name="is_active"]').exists()).toBe(false);
  });

  it("arquivado mostra estado e o gesto Desarquivar", async () => {
    const w = panel();
    await w.setProps({ detail: { ...detail, is_active: false } });
    expect(w.text()).toContain("Arquivado");
    const action = w.get("[data-product-archive]");
    expect(action.text()).toContain("Desarquivar");
    archiveDialog = mount(OperatorConfirmDialog, { attachTo: document.body });
    await action.trigger("click");
    await flushPromises();
    await archiveDialog.get("[data-operator-confirm-act]").trigger("click");
    await flushPromises();
    expect(w.emitted("set-active")).toEqual([[true]]);
  });
});

it("informa rascunho à página para proteger navegação e descarte", async () => {
  const w = panel();
  await w.find('input[type="text"]').setValue("Rascunho para retomar");
  expect(w.emitted("dirty-change")?.at(-1)).toEqual([true]);
  await w.setProps({ open: false });
  expect(w.emitted("dirty-change")?.at(-1)).toEqual([false]);
});

describe("Vendido por peso", () => {
  it("vira kg, o mesmo campo passa a ser o preço do quilo, e avisa que é só no balcão", async () => {
    const w = panel();
    const toggle = w.get('[data-testid="sold-by-weight"]');
    expect(w.text()).not.toContain("Preço por kg");
    await toggle.trigger("click");
    expect(w.text()).toContain("Preço por kg");
    expect(w.text()).toContain("Vendido só no balcão");
    await w.find("[data-panel-save]").trigger("click");
    expect(w.emitted("save")).toEqual([[{ unit: "kg" }]]);
  });

  it("desligar volta a vender por unidade e o rótulo volta a Preço", async () => {
    const w = panel();
    await w.setProps({ detail: { ...detail, unit: "kg" } });
    await w.get('[data-testid="sold-by-weight"]').trigger("click");
    expect(w.text()).not.toContain("Preço por kg");
    await w.find("[data-panel-save]").trigger("click");
    expect(w.emitted("save")).toEqual([[{ unit: "un" }]]);
  });
});

// #2304: o preparo da encomenda na Cozinha, o MESMO valor do Admin.
describe("Preparo da encomenda", () => {
  it("em branco diz quanto vale o padrão da loja, e o tempo digitado vai no Salvar", async () => {
    const w = panel();
    await w.setProps({ detail: { ...detail, preorder_prep_minutes: null, preorder_prep_default_minutes: 30 } });
    const field = w.get('[data-testid="preorder-prep"]');
    expect(field.text()).toContain("Preparo da encomenda (min)");
    expect(field.text()).toContain("antes da hora combinada");
    const input = field.get("input");
    expect(input.attributes("placeholder")).toBe("Em branco = preparo padrão (30 min)");
    await input.setValue(20);
    await w.find("[data-panel-save]").trigger("click");
    expect(w.emitted("save")).toEqual([[{ preorder_prep_minutes: 20 }]]);
  });

  it("apagar o tempo próprio devolve o produto ao padrão", async () => {
    const w = panel();
    await w.setProps({ detail: { ...detail, preorder_prep_minutes: 45, preorder_prep_default_minutes: 30 } });
    const input = w.get('[data-testid="preorder-prep"] input');
    expect((input.element as HTMLInputElement).value).toBe("45");
    await input.setValue("");
    await w.find("[data-panel-save]").trigger("click");
    expect(w.emitted("save")).toEqual([[{ preorder_prep_minutes: null }]]);
  });
});

// DEV-2026-077: a porcentagem do SKU que diz quando ele está acabando.
describe("Avisar que está acabando", () => {
  it("em branco diz quanto vale o padrão da loja, e a porcentagem digitada vai no Salvar", async () => {
    const w = panel();
    await w.setProps({ detail: { ...detail, running_low_percent: null, running_low_default_percent: 20 } });
    const field = w.get('[data-testid="running-low"]');
    expect(field.text()).toContain("Avisar que está acabando (%)");
    expect(field.text()).toContain("botão do produto");
    const input = field.get("input");
    expect(input.attributes("placeholder")).toBe("Em branco = padrão da loja (20%)");
    await input.setValue(40);
    await w.find("[data-panel-save]").trigger("click");
    expect(w.emitted("save")).toEqual([[{ running_low_percent: 40 }]]);
  });

  it("apagar a porcentagem própria devolve o produto ao padrão", async () => {
    const w = panel();
    await w.setProps({ detail: { ...detail, running_low_percent: 35, running_low_default_percent: 20 } });
    const input = w.get('[data-testid="running-low"] input');
    expect((input.element as HTMLInputElement).value).toBe("35");
    await input.setValue("");
    await w.find("[data-panel-save]").trigger("click");
    expect(w.emitted("save")).toEqual([[{ running_low_percent: null }]]);
  });
});

describe("Permitir compra", () => {
  it("é gesto na hora, com cara de botão, fora do rascunho (GES-20)", async () => {
    const w = panel();
    await w.setProps({
      roles: {
        purchasable: false,
        sellable: true,
        produced: false,
        used_in_recipe: true,
      },
    });
    // Nada de quadrado dentro do rascunho: ele prometia "Descartar" e gravava na hora.
    expect(
      w.find('[data-testid="purchase-toggle"] [role="checkbox"]').exists(),
    ).toBe(false);
    const action = w.get("[data-purchase-action]");
    expect(action.text()).toContain("Permitir compra");
    expect(w.find('[data-testid="purchase-toggle"]').text()).toContain(
      "Vale na hora, sem o Salvar.",
    );
    expect(w.find('[data-testid="purchase-toggle"]').text()).toContain(
      "Vendável",
    );
    expect(w.find('[data-testid="purchase-toggle"]').text()).toContain(
      "Usado em receita",
    );
    await action.trigger("click");
    await flushPromises();
    expect(w.emitted("set-purchasable")).toEqual([[true]]);
    expect(w.emitted("dirty-change")?.at(-1) ?? [false]).toEqual([false]);
  });

  it("desligar a compra confirma antes (D9)", async () => {
    const w = panel();
    await w.setProps({
      roles: {
        purchasable: true,
        sellable: true,
        produced: false,
        used_in_recipe: false,
      },
    });
    archiveDialog = mount(OperatorConfirmDialog, { attachTo: document.body });
    const action = w.get("[data-purchase-action]");
    expect(action.text()).toContain("Desligar compra");
    await action.trigger("click");
    await flushPromises();
    expect(document.body.textContent).toContain("O item sai do Compras.");
    expect(w.emitted("set-purchasable")).toBeUndefined();
    await archiveDialog.get("[data-operator-confirm-act]").trigger("click");
    await flushPromises();
    expect(w.emitted("set-purchasable")).toEqual([[false]]);
  });

  it("o que é produzido aqui não oferece o interruptor", async () => {
    const w = panel();
    await w.setProps({
      roles: {
        purchasable: false,
        sellable: true,
        produced: true,
        used_in_recipe: false,
      },
    });
    expect(
      w.find('[data-testid="purchase-toggle"] [role="checkbox"]').exists(),
    ).toBe(false);
    expect(w.find('[data-testid="purchase-toggle"]').text()).toContain(
      "É produzido aqui",
    );
  });
});

describe("Modo de produção (ADR-040)", () => {
  it("o feito na hora diz a estação e leva à receita, só leitura", async () => {
    const w = panel();
    await w.setProps({
      detail: {
        ...detail,
        production: {
          mode: "made_to_order",
          mode_label: "Na hora",
          station: "Cafés",
          summary:
            "Feito na hora na estação Cafés: os insumos baixam a cada venda.",
          recipe_ref: "espresso",
          recipe_name: "Espresso",
          url: "https://prod.example.test/recipes/sheets?open=espresso",
        },
      },
    });
    const block = w.get('[data-testid="production-mode"]');
    expect(block.text()).toContain(
      "Feito na hora na estação Cafés: os insumos baixam a cada venda.",
    );
    expect(block.text()).not.toContain("—");
    const link = block.get("a");
    expect(link.attributes("href")).toBe(
      "https://prod.example.test/recipes/sheets?open=espresso",
    );
    expect(link.text()).toContain("Abrir a receita Espresso na Produção");
    expect(block.find("input").exists()).toBe(false);
    expect(block.find('[role="checkbox"]').exists()).toBe(false);
  });

  it("em lote diz que é produzido em lote", async () => {
    const w = panel();
    await w.setProps({
      detail: {
        ...detail,
        production: {
          mode: "batch",
          mode_label: "Em lote",
          station: "",
          summary: "Produzido em lote: planejado e estocado pela Produção.",
          recipe_ref: "batard",
          recipe_name: "Bâtard",
          url: "",
        },
      },
    });
    const block = w.get('[data-testid="production-mode"]');
    expect(block.text()).toContain(
      "Produzido em lote: planejado e estocado pela Produção.",
    );
    expect(block.find("a").exists()).toBe(false);
  });

  it("revenda, sem receita, não mostra nada", async () => {
    const w = panel();
    await w.setProps({ detail: { ...detail, production: null } });
    expect(w.find('[data-testid="production-mode"]').exists()).toBe(false);
  });
});

it("mostra mudança de origem mesmo quando o valor não mudou", async () => {
  const w = panel();
  await w.setProps({
    detail: {
      ...detail,
      allergens: ["leite"],
      field_sources: { allergens: "recipe" },
    },
  });
  await w.setProps({
    conflict: {
      product: {
        ...detail,
        allergens: ["leite"],
        field_sources: { allergens: "manual" },
      },
      conflicting_fields: ["allergens"],
    },
  });
  expect(w.text()).toContain("Origem: ficha técnica → edição manual.");
  expect(w.find("[data-panel-save]").attributes("disabled")).toBeDefined();
  expect(w.emitted("save")).toBeUndefined();
});

describe("GTIN recusado pela SEFAZ", () => {
  const recusa = {
    gtin: "7896064200011",
    code: "890",
    reason: "Rejeicao: GTIN inexistente no CCG",
    at: "2026-09-24T10:00:00-03:00",
    order_ref: "WEB-7",
    confirmed: false,
    confirmed_by: "",
    confirmed_at: "",
  };
  const recusado = {
    ...detail,
    social: { ...detail.social, gtin: recusa.gtin },
    gtin_rejected: recusa,
  } as ProductDetailProjection;

  it("diz o que houve e o que fazer, e Manter sem GTIN na nota salva num toque", async () => {
    const w = panel();
    await w.setProps({ detail: recusado });
    const bloco = w.find("[data-gtin-rejected]");
    expect(bloco.text()).toContain(
      "A SEFAZ recusou o GTIN 7896064200011 na NFC-e do pedido WEB-7",
    );
    expect(bloco.text()).toContain("Compare com o código da embalagem");
    expect(bloco.text()).not.toContain("gtin_nf_rejected");
    expect(bloco.text()).not.toContain("—");
    await w.find("[data-gtin-keep-without]").trigger("click");
    expect(w.emitted("save")).toEqual([
      [{ gtin_rejected: { confirmed: true } }],
    ]);
  });

  it("com o código corrigido, o botão sai e o Salvar leva o GTIN novo", async () => {
    const w = panel();
    await w.setProps({ detail: recusado });
    await w
      .find('input[placeholder="8, 12, 13 ou 14 dígitos"]')
      .setValue("3088542500285");
    expect(w.find("[data-gtin-keep-without]").exists()).toBe(false);
    expect(w.find("[data-gtin-rejected-corrected]").text()).toContain(
      "o código novo volta a ir na nota",
    );
    await w.find("[data-panel-save]").trigger("click");
    expect(w.emitted("save")).toEqual([
      [{ social: { gtin: "3088542500285" } }],
    ]);
  });

  it("depois de conferido, só registra quem conferiu e como voltar atrás", async () => {
    const w = panel();
    await w.setProps({
      detail: {
        ...recusado,
        gtin_rejected: { ...recusa, confirmed: true, confirmed_by: "maria" },
      },
    });
    expect(w.find("[data-gtin-rejected-confirmed]").text()).toContain(
      "maria conferiu a embalagem",
    );
    expect(w.find("[data-gtin-keep-without]").exists()).toBe(false);
  });
});

describe("Vocação", () => {
  const choices = [
    { ref: "consome-aqui", label: "Consome aqui", hint: "Prato quente" },
    { ref: "leva", label: "Leva", hint: "Pão, geleia" },
    { ref: "hibrido", label: "Híbrido", hint: "Croissant" },
  ];
  const radios = (w: ReturnType<typeof panel>) =>
    w.findAll('[data-testid="vocation"] [role="radio"]');

  it("mostra as escolhas do servidor com a gravada marcada e a nota de que é só para o B.I.", async () => {
    const w = panel();
    await w.setProps({
      detail: { ...detail, vocation: "leva", vocation_choices: choices },
    });
    expect(radios(w).map((r) => r.text())).toEqual([
      "Consome aqui",
      "Leva",
      "Híbrido",
    ]);
    expect(radios(w).map((r) => r.attributes("aria-checked"))).toEqual([
      "false",
      "true",
      "false",
    ]);
    expect(w.find('[data-testid="vocation"]').text()).toContain(
      "só para o B.I.",
    );
  });

  it("escolher entra no rascunho e só grava no Salvar", async () => {
    const w = panel();
    await w.setProps({
      detail: { ...detail, vocation: "", vocation_choices: choices },
    });
    expect(w.text()).toContain(
      "Sem vocação: o B.I. não classifica as vendas deste produto.",
    );
    await radios(w)[2]!.trigger("click");
    expect(w.emitted("save")).toBeUndefined();
    expect(w.text()).toContain("1 campo alterado");
    await w.find("[data-panel-save]").trigger("click");
    expect(w.emitted("save")).toEqual([[{ vocation: "hibrido" }]]);
  });

  it("Deixar sem vocação manda vazio", async () => {
    const w = panel();
    await w.setProps({
      detail: { ...detail, vocation: "leva", vocation_choices: choices },
    });
    await w
      .findAll("button")
      .find((b) => b.text() === "Deixar sem vocação")!
      .trigger("click");
    await w.find("[data-panel-save]").trigger("click");
    expect(w.emitted("save")).toEqual([[{ vocation: "" }]]);
  });

  it("no conflito, o valor atual sai pelo rótulo, não pelo ref", async () => {
    const w = panel();
    await w.setProps({
      detail: { ...detail, vocation: "", vocation_choices: choices },
    });
    await w.setProps({
      conflict: {
        product: { ...detail, vocation: "hibrido", vocation_choices: choices },
        conflicting_fields: ["vocation"],
      },
    });
    expect(w.text()).toContain("Vocação. Valor atual: Híbrido");
  });
});

describe("disponibilidade nos canais (V4-G4)", () => {
  it("um estado só no topo e o porquê por canal; o automático é marcado", async () => {
    const w = panel();
    await w.setProps({
      detail: {
        ...detail,
        channel_availability: [
          {
            ref: "web",
            name: "Loja online",
            kind: "sale",
            state: "sold_out",
            since: "09:52",
            automatic: false,
          },
          {
            ref: "ifood",
            name: "iFood",
            kind: "sale",
            state: "sold_out",
            since: "09:52",
            automatic: true,
          },
          {
            ref: "pos",
            name: "PDV",
            kind: "sale",
            state: "available",
            since: "",
            automatic: false,
          },
        ],
      },
    });
    const block = w.find("[data-panel-availability]");
    expect(block.text()).toContain("Esgotado em 2 de 3 desde 09:52");
    const rows = w.findAll("[data-panel-channel]");
    expect(rows).toHaveLength(3);
    expect(rows[1]!.text()).toContain("automático");
    expect(rows[2]!.text()).toContain("À venda");
  });

  it("canal onde o produto não está diz 'Não incluído', e o selo não mente 'À venda em todos' (GES-03)", async () => {
    const w = panel();
    await w.setProps({
      detail: {
        ...detail,
        channel_availability: [
          { ref: "pdv", name: "PDV", kind: "sale", state: "available", since: "", automatic: false },
          { ref: "web", name: "Loja online", kind: "sale", state: "not_listed", since: "", automatic: false },
          { ref: "meta", name: "Catálogo Meta", kind: "display", state: "not_listed", since: "", automatic: true },
        ],
      },
    });
    const block = w.find("[data-panel-availability]");
    expect(block.text()).not.toContain("À venda em todos");
    expect(block.text()).toContain("À venda em 1 de 3");
    const rows = w.findAll("[data-panel-channel]");
    expect(rows[1]!.text()).toContain("Não incluído");
    expect(rows[2]!.text()).toContain("Não incluído");
    expect(rows[2]!.text()).not.toContain("automático");
  });

  it("sem a leitura, o bloco não aparece", () => {
    expect(panel().find("[data-panel-availability]").exists()).toBe(false);
  });
});
