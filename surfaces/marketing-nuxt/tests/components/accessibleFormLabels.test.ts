import { existsSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { mount } from "@vue/test-utils";
import {
  computed,
  defineComponent,
  h,
  onBeforeUnmount,
  onMounted,
  ref,
  watch,
} from "vue";
import { beforeAll, beforeEach, describe, expect, it } from "vitest";
import { installMemoryLocalStorage } from "../support/localStorage";

/**
 * O outro lado do aceite (#2399): além de o texto ter uma fonte só, a TELA tem
 * de ler essa fonte. O teste troca a constante por um sentinela e monta cada
 * formulário: se o rótulo renderizado não acompanhar, existe cópia local no
 * componente, mesmo que o texto seja montado por concatenação ou alias.
 *
 * Na base de antes o módulo não existe: `carregar` falha na primeira asserção,
 * antes de qualquer import de componente.
 */
beforeAll(() => {
  Object.assign(globalThis, {
    computed,
    flagMarketingSessionError: () => false,
    httpErrorMessage: (_error: unknown, fallback: string) => fallback,
    onBeforeUnmount,
    onMounted,
    ref,
    watch,
  });
  installMemoryLocalStorage();
});

beforeEach(() => window.localStorage.clear());

const MODULO = resolve(
  dirname(fileURLToPath(import.meta.url)),
  "../../app/presentation/formLabels.ts",
);

// Specifier montado em runtime: o Vite não resolve o import na transformação da
// base de antes, então a primeira asserção (`existsSync`) falha por assertion e
// não por erro de import antes de o teste rodar.
const CAMINHO_DO_MODULO = ["..", "..", "app", "presentation", "formLabels"].join("/");

async function carregar(): Promise<Record<string, string>> {
  expect(existsSync(MODULO)).toBe(true);
  const modulo = await import(/* @vite-ignore */ CAMINHO_DO_MODULO);
  return modulo.MARKETING_FORM_LABELS as Record<string, string>;
}

const DateRangeFieldStub = defineComponent({
  name: "UiDateRangeField",
  props: { label: String },
  setup: (props) => () => h("div", { "data-range-label": "" }, props.label),
});

const TimeRangeFieldStub = defineComponent({
  name: "UiTimeRangeField",
  props: { label: String },
  setup: (props) => () => h("div", { "data-time-label": "" }, props.label),
});

const FormFieldStub = defineComponent({
  name: "NuxtFormField",
  props: { label: String },
  setup:
    (props, { slots }) =>
    () =>
      h("div", { "data-form-field-label": props.label ?? "" }, [
        props.label,
        slots.default?.(),
      ]),
});

const STUBS = {
  DraftRecoveryNotice: true,
  GoogleBusinessPostOptions: true,
  Icon: true,
  NuxtLink: true,
  PlatformCompositionEditor: true,
  UiDateRangeField: DateRangeFieldStub,
  UiTimeRangeField: TimeRangeFieldStub,
};

function announcement() {
  return {
    pk: 7,
    version: 1,
    status: "pending_review",
    status_label: "aguardando aprovação",
    body: "Corpo do anúncio",
    image_url: "",
    hashtags: ["padaria"],
    link: "",
    platforms: ["instagram"],
    audience: { favorites_count: 0, alerts_count: 0, total: 0 },
    audience_total: 0,
    platform_results: [],
    trigger: "manual",
    trigger_label: "Manual",
    rule_name: "",
    template_name: "",
    sku: "",
    created_at: "2026-07-18T07:00:00-03:00",
    expires_at: "",
    expires_in_minutes: 0,
    published_at: "",
    approved_by: "",
    rejected_by: "",
    rejected_reason: "",
    scheduled_for: "",
    ai_suggestion_enabled: false,
  };
}

describe("a tela lê a fonte única do rótulo acessível", () => {
  it("o cartão de anúncio acompanha a constante", async () => {
    const labels = await carregar();
    const original = { ...labels };
    labels.announcementBody = "Sentinela corpo";
    labels.announcementHashtags = "Sentinela hashtags";
    labels.dispatchVia = "Sentinela via";
    try {
      const { default: AnnouncementCard } = await import(
        "../../app/components/AnnouncementCard.vue"
      );
      const wrapper = mount(AnnouncementCard, {
        props: {
          announcement: announcement(),
          platformOptions: [{ value: "instagram", label: "Instagram" }],
          draftOwner: "",
          shopTimezone: "America/Sao_Paulo",
          aiAssistAvailable: false,
          quietHoursSuspendedForLocalSimulation: false,
        },
        global: { stubs: STUBS },
      });

      expect(wrapper.text()).toContain("Sentinela corpo");
      expect(wrapper.text()).toContain("Sentinela via");
      // Nenhuma cópia local sobrevive: se o rótulo original ainda aparece, a
      // tela não leu a fonte (o valor original foi trocado pelo sentinela).
      expect(wrapper.text()).not.toContain("Texto");
      expect(wrapper.text()).not.toContain("Hashtags");
      expect(wrapper.text()).not.toContain("Disparado via");
      expect(
        wrapper
          .get('input[name="announcement_hashtags"]')
          .attributes("aria-label"),
      ).toBe("Sentinela hashtags");
    } finally {
      Object.assign(labels, original);
    }
  });

  it("o formulário de oferta acompanha a constante", async () => {
    const labels = await carregar();
    const original = { ...labels };
    labels.offerCouponCode = "Sentinela cupom";
    labels.offerProducts = "Sentinela produtos";
    labels.offerValidityPeriod = "Sentinela período";
    labels.offerValidityTimes = "Sentinela horário";
    try {
      const { default: MarketingOfferForm } = await import(
        "../../app/components/MarketingOfferForm.vue"
      );
      const wrapper = mount(MarketingOfferForm, {
        props: {
          kind: "coupon",
          options: {
            types: [{ value: "percent", label: "Percentual" }],
            products: [{ value: "CRO-1", label: "Croissant" }],
            collections: [],
            channels: [],
            customer_segments: [],
            fulfillment_types: [],
            shop_timezone: "America/Sao_Paulo",
          },
        },
        global: { stubs: { ...STUBS, NuxtFormField: FormFieldStub } },
      });

      const texto = wrapper.text();
      expect(texto).toContain("Sentinela cupom");
      expect(texto).toContain("Sentinela produtos");
      expect(texto).not.toContain("Código do cupom");
      expect(texto).not.toContain("Produtos");
      expect(texto).toContain("Sentinela período");
      expect(texto).toContain("Sentinela horário");
      expect(texto).not.toContain("Período de validade");
      expect(texto).not.toContain("Horário de início e fim");
      // O nome acessível que a spec consulta vem do label INTERNO do campo de
      // intervalo, não do rótulo externo do NuxtFormField: os dois têm de ler a
      // mesma constante.
      expect(wrapper.get("[data-range-label]").text()).toBe("Sentinela período");
      expect(wrapper.get("[data-time-label]").text()).toBe("Sentinela horário");
      const campos = wrapper.findAll("[data-form-field-label]");
      const validade = campos.find((campo) =>
        campo.find("[data-range-label]").exists(),
      );
      const horario = campos.find((campo) =>
        campo.find("[data-time-label]").exists(),
      );
      expect(validade?.attributes("data-form-field-label")).toBe(
        "Sentinela período",
      );
      expect(horario?.attributes("data-form-field-label")).toBe(
        "Sentinela horário",
      );
    } finally {
      Object.assign(labels, original);
    }
  });

  it("o formulário de campanha acompanha a constante", async () => {
    const labels = await carregar();
    const original = { ...labels };
    labels.campaignName = "Sentinela nome";
    labels.campaignWhen = "Sentinela quando";
    labels.dispatchVia = "Sentinela via";
    try {
      const { default: CampaignForm } = await import(
        "../../app/components/CampaignForm.vue"
      );
      const wrapper = mount(CampaignForm, {
        props: {
          rule: null,
          triggers: [{ value: "schedule", label: "Agendado" }],
          platformOptions: [{ value: "whatsapp", label: "WhatsApp" }],
          templates: [],
          offers: [],
          priceTiers: [],
          tags: [],
          rfmSegments: [],
          platformLabels: { whatsapp: "WhatsApp" },
          deliveryCapabilities: [],
          shopTimezone: "America/Sao_Paulo",
          draftOwner: "",
        },
        global: { stubs: STUBS },
      });

      const texto = wrapper.text();
      expect(texto).toContain("Sentinela nome");
      expect(texto).toContain("Sentinela quando");
      expect(texto).toContain("Sentinela via");
      expect(texto).not.toContain("Nome da campanha");
      expect(texto).not.toContain("Quando acontecer");
      expect(texto).not.toContain("Disparado via");
    } finally {
      Object.assign(labels, original);
    }
  });

  it("o formulário de modelo de anúncio acompanha a constante", async () => {
    const labels = await carregar();
    const original = { ...labels };
    labels.announcementBody = "Sentinela corpo";
    try {
      const { default: AnnouncementTemplateForm } = await import(
        "../../app/components/AnnouncementTemplateForm.vue"
      );
      const wrapper = mount(AnnouncementTemplateForm, {
        props: {
          template: {
            pk: 1,
            name: "Modelo",
            body: "Corpo do modelo",
            platform_variants: {},
            variables: [],
            use_ai_generation: false,
            ai_prompt: "",
            image_source: "none",
            is_active: true,
            updated_at: "2026-07-18T07:00:00-03:00",
          },
          variables: [],
          deliveryCapabilities: [],
        },
        global: { stubs: STUBS },
      });

      expect(wrapper.text()).toContain("Sentinela corpo");
      expect(wrapper.text()).not.toContain("Texto");
    } finally {
      Object.assign(labels, original);
    }
  });
});
