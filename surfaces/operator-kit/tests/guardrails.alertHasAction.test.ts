import { existsSync, readdirSync, readFileSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

import { OPERATOR_KIT_SURFACES } from "./support/surfaceRegistry";

// O2 (Omotenashi-first, Constituição §0, ADR-053): todo aviso traz a ação que o resolve.
//
// A irmã `guardrails.alertActions.test.ts` cuida da COR da ação; esta cuida de a ação
// EXISTIR. Aviso de cor `warning` ou `error` sem saída diz à pessoa que há um problema e
// não diz onde ele se resolve: ela ignora ou liga para alguém. A trava lê os `.vue` do kit
// e dos apps de operador e reprova `NuxtAlert`/`UAlert` de cor estática `warning`/`error`
// sem `:actions`, sem `#actions` e sem botão ou link no corpo.
//
// Quando a saída já está na tela fora do aviso (o próprio formulário, o botão do diálogo) ou
// não existe gesto possível, o aviso diz isso logo acima, num comentário:
//   <!-- O2: o próprio formulário (corrigir o campo e salvar) -->
//   <!-- O2: sem gesto: a impressora é do fornecedor e volta sozinha -->
// A declaração é lida na revisão: declarar o que não é verdade é defeito, não exceção.
//
// Cor ligada (`:color="tone"`) não é julgada aqui: o AST de template não sabe o valor.
// ⚠️ Lê os ARQUIVOS, não a branch: num worktree, verde só vale para o que está ali.

const kitDir = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const surfacesDir = resolve(kitDir, "..");

function vueFiles(dir: string): string[] {
  if (!existsSync(dir)) return [];
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) {
      return entry.name === "node_modules" || entry.name.startsWith(".") ? [] : vueFiles(path);
    }
    return entry.name.endsWith(".vue") ? [path] : [];
  });
}

function openingTagEnd(source: string, start: number): number {
  let quote = "";
  for (let i = start; i < source.length; i += 1) {
    const char = source[i]!;
    if (quote) {
      if (char === quote) quote = "";
    } else if (char === '"' || char === "'") {
      quote = char;
    } else if (char === ">") {
      return i;
    }
  }
  return source.length;
}

const DECLARED = /<!--\s*O2:\s*(?:sem gesto:\s*)?(?!sem gesto:)[^\s:-][^>]*-->\s*$/;
const ACTION_IN_BODY = /<(NuxtButton|UButton|NuxtLink|ULink|OperatorTimedButton|a)\b|#actions\b/;

export function alertWithoutActionProblems(source: string): string[] {
  const problems: string[] = [];
  const pattern = /<(NuxtAlert|UAlert)\b/g;
  for (let match = pattern.exec(source); match; match = pattern.exec(source)) {
    const end = openingTagEnd(source, match.index);
    const tag = source.slice(match.index, end + 1);
    const color = /\scolor="(warning|error)"/.exec(tag);
    if (!color) continue;
    if (/\s:actions="/.test(tag)) continue;
    let body = "";
    if (!tag.endsWith("/>")) {
      const close = source.indexOf(`</${match[1]}>`, end);
      body = source.slice(end + 1, close < 0 ? undefined : close);
    }
    if (ACTION_IN_BODY.test(body)) continue;
    if (DECLARED.test(source.slice(0, match.index))) continue;
    const line = source.slice(0, match.index).split("\n").length;
    problems.push(`linha ${line}: aviso ${color[1]} sem a ação que o resolve`);
  }
  return problems;
}

/**
 * Dívida medida em 02/12/2026 (ADR-053), paga pelo WP-OK-O2 do plano
 * `docs/plans/OMOTENASHI-KAIZEN-PLANO.md`. Só encolhe: arquivo que sai não volta, e arquivo
 * novo nasce na regra.
 */
const KNOWN_DEBT: Readonly<Record<string, number>> = {
  "bi-nuxt/app/pages/cash.vue": 1,
  "marketing-nuxt/app/components/AnnouncementCard.vue": 3,
  "marketing-nuxt/app/components/AnnouncementPreview.vue": 3,
  "marketing-nuxt/app/components/AnnouncementResultPanel.vue": 2,
  "marketing-nuxt/app/components/CampaignForm.vue": 3,
  "marketing-nuxt/app/components/FireCampaignPanel.vue": 2,
  "marketing-nuxt/app/components/GoogleBusinessPostOptions.vue": 1,
  "marketing-nuxt/app/components/MarketingBoard.vue": 1,
  "marketing-nuxt/app/components/MarketingCommandConfirmationDialog.vue": 1,
  "marketing-nuxt/app/components/MarketingDecisionQueue.vue": 1,
  "marketing-nuxt/app/components/MarketingOfferForm.vue": 1,
  "marketing-nuxt/app/pages/announcements/[id].vue": 1,
  "marketing-nuxt/app/pages/history.vue": 1,
  "marketing-nuxt/app/pages/second-control/[ref].vue": 1,
  "marketing-nuxt/app/pages/settings/platforms.vue": 1,
  "operator-kit/app/components/OperatorCsvImport.vue": 2,
  "operator-kit/app/components/OperatorIdentify.vue": 2,
  "operator-kit/app/components/OperatorKitchenSink.vue": 4,
  "operator-kit/app/components/OperatorLock.vue": 1,
  "operator-kit/app/components/OperatorLoginForm.vue": 1,
  "operator-kit/app/components/OperatorManagerAuth.vue": 1,
  "operator-kit/app/components/OperatorOrderDetail.vue": 2,
  "operator-kit/app/components/OperatorPeriodPicker.vue": 1,
  "operator-kit/app/components/OperatorPinPad.vue": 1,
  "operator-kit/app/components/OperatorReasonDialog.vue": 1,
  "operator-kit/app/components/OperatorScreenState.vue": 1,
  "operator-kit/app/components/OperatorSuiteSearch.vue": 1,
  "operator-kit/app/components/SupportPanel.vue": 1,
  "orders-nuxt/app/components/CatalogAddonManager.vue": 1,
  "orders-nuxt/app/components/CatalogBindingReview.vue": 1,
  "orders-nuxt/app/components/CatalogBulkGrid.vue": 2,
  "orders-nuxt/app/components/CatalogCategoryManager.vue": 1,
  "orders-nuxt/app/components/CatalogProductCreatePanel.vue": 1,
  "orders-nuxt/app/components/CatalogProductPanel.vue": 2,
  "orders-nuxt/app/components/CatalogProductSheet.vue": 2,
  "orders-nuxt/app/components/ChannelSwitchDialog.vue": 2,
  "orders-nuxt/app/components/CourierCancelConfirm.vue": 1,
  "orders-nuxt/app/components/CourierRideDetail.vue": 2,
  "orders-nuxt/app/components/CustomerAddressFormPanel.vue": 1,
  "orders-nuxt/app/components/CustomerBulkTagsPanel.vue": 1,
  "orders-nuxt/app/components/CustomerDuplicatePanel.vue": 1,
  "orders-nuxt/app/components/CustomerFormPanel.vue": 1,
  "orders-nuxt/app/components/CustomerGroupAddMembersDialog.vue": 2,
  "orders-nuxt/app/components/CustomerGroupBulkDialog.vue": 1,
  "orders-nuxt/app/components/CustomerGroupFormPanel.vue": 1,
  "orders-nuxt/app/components/CustomerMergeDialog.vue": 3,
  "orders-nuxt/app/components/OrderCard.vue": 2,
  "orders-nuxt/app/components/OrderCourierPanel.vue": 2,
  "orders-nuxt/app/components/OrderCustomerNoticeDialog.vue": 1,
  "orders-nuxt/app/components/OrderIFoodNegotiations.vue": 2,
  "orders-nuxt/app/components/OrderIFoodSummary.vue": 1,
  "orders-nuxt/app/components/OrderPromiseResolveDialog.vue": 2,
  "orders-nuxt/app/components/QueueView.vue": 1,
  "orders-nuxt/app/pages/[ref].vue": 3,
  "orders-nuxt/app/pages/channels/[ref]/catalog.vue": 1,
  "orders-nuxt/app/pages/channels/[ref]/reviews.vue": 4,
  "orders-nuxt/app/pages/customers/merges.vue": 1,
  "orders-nuxt/app/pages/feeds.vue": 1,
  "orders-nuxt/app/pages/index.vue": 2,
  "orders-nuxt/app/pages/workstations.vue": 1,
  "pos-nuxt/app/components/PosClosePendencies.vue": 1,
  "pos-nuxt/app/components/PosCourierPanel.vue": 4,
  "pos-nuxt/app/pages/checklists.vue": 2,
  "pos-nuxt/app/pages/preorders/[ref].vue": 1,
  "pos-nuxt/app/pages/session/index.vue": 1,
  "production-nuxt/app/components/AuthorizeFormulaDeviationDialog.vue": 1,
  "production-nuxt/app/components/LotVoidStakes.vue": 1,
  "production-nuxt/app/components/RegisterOldDoughDialog.vue": 1,
  "purchase-nuxt/app/components/PurchaseCsvTools.vue": 1,
  "purchase-nuxt/app/components/PurchaseMaterialFormPanel.vue": 1,
  "purchase-nuxt/app/components/PurchaseSupplierFormPanel.vue": 1,
  "purchase-nuxt/app/components/ReceiptExceptionFlow.vue": 1,
  "purchase-nuxt/app/components/ReceiptLineSheet.vue": 2,
  "purchase-nuxt/app/pages/base/suppliers.vue": 1,
  "purchase-nuxt/app/pages/receive.vue": 1,
};

describe("O2: todo aviso traz a ação que o resolve", () => {
  it("a trava reconhece o certo e o errado", () => {
    expect(alertWithoutActionProblems(`<NuxtAlert color="error" title="Falhou" />`)).toHaveLength(1);
    expect(alertWithoutActionProblems(`<UAlert color="warning" title="x"><p>texto</p></UAlert>`)).toHaveLength(1);
    expect(alertWithoutActionProblems(`<NuxtAlert color="error" :actions="alertActions('error', a)" />`)).toEqual([]);
    expect(
      alertWithoutActionProblems(
        `<NuxtAlert color="warning"><template #actions><NuxtButton color="warning" /></template></NuxtAlert>`,
      ),
    ).toEqual([]);
    expect(alertWithoutActionProblems(`<NuxtAlert color="info" title="Só informa" />`)).toEqual([]);
    expect(alertWithoutActionProblems(`<NuxtAlert :color="tone" title="x" />`)).toEqual([]);
    expect(
      alertWithoutActionProblems(
        `<!-- O2: sem gesto: a impressora é do fornecedor e volta sozinha -->\n<NuxtAlert color="warning" title="x" />`,
      ),
    ).toEqual([]);
    expect(
      alertWithoutActionProblems(`<!-- O2: o próprio formulário -->\n  <NuxtAlert color="error" :title="erro" />`),
    ).toEqual([]);
    expect(alertWithoutActionProblems(`<!-- O2: sem gesto: -->\n<NuxtAlert color="error" />`)).toHaveLength(1);
    expect(alertWithoutActionProblems(`<!-- O2: -->\n<NuxtAlert color="error" />`)).toHaveLength(1);
  });

  it("o kit e os apps de operador seguem a regra (dívida só encolhe)", () => {
    const found: Record<string, number> = {};
    for (const dir of ["operator-kit", ...OPERATOR_KIT_SURFACES]) {
      for (const path of vueFiles(join(surfacesDir, dir, "app"))) {
        const problems = alertWithoutActionProblems(readFileSync(path, "utf8"));
        if (problems.length) found[relative(surfacesDir, path)] = problems.length;
      }
    }
    const beyondDebt = Object.fromEntries(
      Object.entries(found).filter(([path, count]) => count > (KNOWN_DEBT[path] ?? 0)),
    );
    expect(beyondDebt).toEqual({});
    const paid = Object.keys(KNOWN_DEBT).filter((path) => (found[path] ?? 0) < KNOWN_DEBT[path]!);
    expect(paid).toEqual([]);
  });
});
