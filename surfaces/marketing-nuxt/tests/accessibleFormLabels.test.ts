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
 * texto.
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

const COMPONENTES = {
  "app/components/AnnouncementCard.vue": [
    "announcementBody",
    "announcementHashtags",
    "dispatchVia",
  ],
  "app/components/AnnouncementTemplateForm.vue": ["announcementBody"],
  "app/components/CampaignForm.vue": [
    "campaignName",
    "campaignWhen",
    "dispatchVia",
  ],
  "app/components/MarketingOfferForm.vue": [
    "offerCouponCode",
    "offerProducts",
    "offerValidityPeriod",
    "offerValidityTimes",
  ],
} as const;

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

    for (const [caminho, chaves] of Object.entries(COMPONENTES)) {
      const texto = ler(`../${caminho}`);
      expect(texto).toContain('from "~/presentation/formLabels"');
      for (const chave of chaves) {
        expect(texto).toContain(`MARKETING_FORM_LABELS.${chave}`);
        // A cópia local pode vir com aspas duplas, simples ou template literal. As
        // três formas mantêm o texto no componente e o aceite tem de recusar todas.
        expect(texto).not.toContain(`"${ESPERADOS[chave]}"`);
        expect(texto).not.toContain(`'${ESPERADOS[chave]}'`);
        expect(texto).not.toContain(`\`${ESPERADOS[chave]}\``);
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
