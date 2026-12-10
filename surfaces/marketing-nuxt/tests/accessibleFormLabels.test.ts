import { existsSync, readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

/**
 * O defeito que este aceite mede (#2399): o rótulo acessível de formulário
 * consultado pela spec visual morava duas vezes, no componente e na spec.
 * Renomear no componente não alcançava a spec, e a falha aparecia como retrato
 * visual. A fonte única é `app/presentation/formLabels.ts`.
 *
 * Na base de antes o módulo não existe: a primeira asserção falha. No PR, os
 * componentes e a spec importam a mesma constante. O vínculo da TELA com a
 * constante é provado por `tests/components/accessibleFormLabels.test.ts`, que
 * troca o valor por um sentinela e monta os quatro formulários.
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

const COMPONENTES = [
  "app/components/AnnouncementCard.vue",
  "app/components/AnnouncementTemplateForm.vue",
  "app/components/CampaignForm.vue",
  "app/components/MarketingOfferForm.vue",
] as const;

function ler(caminho: string): string {
  return readFileSync(new URL(caminho, import.meta.url), "utf8");
}

describe("rótulo acessível de formulário do Marketing", () => {
  it("tem uma fonte só, exportada pelo módulo compartilhado", async () => {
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
  });

  it("os quatro formulários importam a fonte", () => {
    for (const caminho of COMPONENTES) {
      expect(ler(`../${caminho}`)).toContain(
        'from "~/presentation/formLabels"',
      );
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
