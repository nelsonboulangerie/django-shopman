import { existsSync, readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

/**
 * O defeito que este aceite mede (#2399): o rótulo acessível de formulário
 * consultado pela spec visual morava duas vezes, no componente e na spec.
 * Renomear no componente não alcançava a spec, e a falha aparecia como retrato
 * visual. A fonte única é `app/presentation/formLabels.ts`.
 *
 * Na base de antes o módulo não existe: a primeira asserção falha por assertion
 * antes de qualquer import. No PR, os componentes e a spec importam a mesma
 * constante. O vínculo da TELA com a constante também é provado por
 * `tests/components/accessibleFormLabels.test.ts`, que troca o valor por um
 * sentinela e monta os quatro formulários.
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

/** O vínculo direto que cada tela tem de ter com a constante. */
const VINCULOS = {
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
    offerValidityPeriod: [':label="MARKETING_FORM_LABELS.offerValidityPeriod"'],
    offerValidityTimes: [':label="MARKETING_FORM_LABELS.offerValidityTimes"'],
  },
} satisfies Record<string, Partial<Record<Chave, readonly string[]>>>;

function ler(caminho: string): string {
  return readFileSync(new URL(caminho, import.meta.url), "utf8");
}

function semComentarios(source: string): string {
  return source
    .replace(/<!--[\s\S]*?-->/g, "")
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/^\s*\/\/.*$/gm, "");
}

describe("rótulo acessível de formulário do Marketing", () => {
  it("tem uma fonte só, exportada pelo módulo compartilhado", () => {
    const modulo = new URL("../app/presentation/formLabels.ts", import.meta.url);
    expect(existsSync(modulo)).toBe(true);

    const fonte = readFileSync(modulo, "utf8");
    expect(fonte).toContain("export const MARKETING_FORM_LABELS");
    for (const [chave, valor] of Object.entries(ESPERADOS)) {
      expect(fonte).toContain(`${chave}: "${valor}"`);
    }
  });

  it("os quatro formulários leem a constante no próprio vínculo", () => {
    for (const [caminho, usos] of Object.entries(VINCULOS)) {
      const texto = semComentarios(ler(`../${caminho}`));
      expect(texto).toContain('from "~/presentation/formLabels"');

      for (const [chave, vinculos] of Object.entries(usos)) {
        const esperado = ESPERADOS[chave as Chave];
        for (const vinculo of vinculos) {
          expect(texto).toContain(vinculo);
        }
        // A cópia local pode vir com aspas duplas, simples ou template literal.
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
      // A spec não pode voltar a copiar o texto em nenhuma das três aspas.
      expect(spec).not.toContain(`"${ESPERADOS[chave]}"`);
      expect(spec).not.toContain(`'${ESPERADOS[chave]}'`);
      expect(spec).not.toContain(`\`${ESPERADOS[chave]}\``);
    }
  });
});
