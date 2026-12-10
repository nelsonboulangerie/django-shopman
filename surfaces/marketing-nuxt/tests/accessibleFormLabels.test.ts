import { existsSync, readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

/**
 * O defeito que este aceite mede (#2399): o rótulo acessível de formulário
 * consultado pela spec visual morava duas vezes, no componente e na spec.
 * Renomear no componente não alcançava a spec, e a falha aparecia como retrato
 * visual. A fonte única é `app/presentation/formLabels.ts`.
 *
 * Na base de antes o módulo não existe: a primeira asserção falha. No PR, o
 * componente e a spec importam a mesma constante e nenhum dos dois copia o
 * texto. O aceite exige o vínculo DIRETO da constante no atributo do rótulo:
 * cópia local, concatenação ou alias no meio não passam.
 */
const ESPERADOS = {
  announcementBody: "Texto",
  announcementHashtags: "Hashtags",
  dispatchVia: "Disparado via",
  campaignName: "Nome da campanha",
  campaignWhen: "Quando acontecer",
  offerCouponCode: "Código do cupom",
  offerProducts: "Produtos",
  offerValidityPeriod: "Período de validade",
  offerValidityTimes: "Horário de início e fim",
} as const;

type Chave = keyof typeof ESPERADOS;

/** O vínculo direto que cada tela tem de ter com a constante, por chave. */
const USOS = {
  "app/components/AnnouncementCard.vue": {
    announcementBody: [
      ':label="MARKETING_FORM_LABELS.announcementBody"',
      "body: MARKETING_FORM_LABELS.announcementBody",
    ],
    announcementHashtags: [
      ':aria-label="MARKETING_FORM_LABELS.announcementHashtags"',
      "hashtags: MARKETING_FORM_LABELS.announcementHashtags",
    ],
    dispatchVia: ["{{ MARKETING_FORM_LABELS.dispatchVia }}"],
  },
  "app/components/AnnouncementTemplateForm.vue": {
    announcementBody: [
      ':label="MARKETING_FORM_LABELS.announcementBody"',
      "body: MARKETING_FORM_LABELS.announcementBody",
    ],
  },
  "app/components/CampaignForm.vue": {
    campaignName: [':label="MARKETING_FORM_LABELS.campaignName"'],
    campaignWhen: [':label="MARKETING_FORM_LABELS.campaignWhen"'],
    dispatchVia: ["{{ MARKETING_FORM_LABELS.dispatchVia }}"],
  },
  "app/components/MarketingOfferForm.vue": {
    offerCouponCode: [
      ':label="MARKETING_FORM_LABELS.offerCouponCode"',
      "coupon_code: MARKETING_FORM_LABELS.offerCouponCode",
    ],
    offerProducts: [
      ':legend="MARKETING_FORM_LABELS.offerProducts"',
      "skus: MARKETING_FORM_LABELS.offerProducts",
    ],
    offerValidityPeriod: [
      ':label="MARKETING_FORM_LABELS.offerValidityPeriod"',
    ],
    offerValidityTimes: [':label="MARKETING_FORM_LABELS.offerValidityTimes"'],
  },
} satisfies Record<string, Partial<Record<Chave, readonly string[]>>>;

function ler(caminho: string): string {
  return readFileSync(new URL(caminho, import.meta.url), "utf8");
}

describe("rótulo acessível de formulário do Marketing", () => {
  it("tem uma fonte só, importada pelo componente e pela spec visual", async () => {
    const modulo = new URL("../app/presentation/formLabels.ts", import.meta.url);
    expect(existsSync(modulo)).toBe(true);
    const fonte = readFileSync(modulo, "utf8");

    for (const [chave, valor] of Object.entries(ESPERADOS)) {
      expect(fonte).toContain(`${chave}: "${valor}"`);
    }

    const { MARKETING_FORM_LABELS } = await import(
      "../app/presentation/formLabels"
    );
    expect(MARKETING_FORM_LABELS).toEqual(ESPERADOS);

    for (const [caminho, usos] of Object.entries(USOS)) {
      const texto = ler(`../${caminho}`);
      expect(texto).toContain('from "~/presentation/formLabels"');

      for (const [chave, vinculos] of Object.entries(usos)) {
        const esperado = ESPERADOS[chave as Chave];
        for (const vinculo of vinculos) {
          expect(texto).toContain(vinculo);
        }
        // A cópia local pode vir com aspas duplas, simples ou template literal.
        // Nenhuma das três pode sobreviver ao lado do vínculo direto.
        expect(texto).not.toContain(`"${esperado}"`);
        expect(texto).not.toContain(`'${esperado}'`);
        expect(texto).not.toContain(`\`${esperado}\``);
      }
    }
  });

  it("a spec visual consulta os mesmos rótulos, sem copiar o texto", () => {
    const spec = ler("./visual/marketing-matrix.spec.ts");
    expect(spec).toContain('from "../../app/presentation/formLabels"');

    const usadosNaSpec = [
      "announcementBody",
      "announcementHashtags",
      "dispatchVia",
      "campaignName",
      "campaignWhen",
      "offerCouponCode",
      "offerProducts",
      "offerValidityPeriod",
    ] as const;

    for (const chave of usadosNaSpec) {
      expect(spec).toContain(`MARKETING_FORM_LABELS.${chave}`);
      expect(spec).not.toContain(`"${ESPERADOS[chave]}"`);
      expect(spec).not.toContain(`'${ESPERADOS[chave]}'`);
      expect(spec).not.toContain(`\`${ESPERADOS[chave]}\``);
    }
  });
});
