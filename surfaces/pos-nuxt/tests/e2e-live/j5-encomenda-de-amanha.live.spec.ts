// JORNADA J5, a encomenda de outro dia pelo cartão (issue #2579, WP-E10).
//
// A Caixa (Fran) abre uma encomenda nova, identifica a cliente, escolhe Retirada no
// próximo dia em que a loja abre ("Amanhã" quando amanhã abre, #2976), lança um
// croissant e fecha em dinheiro. Em Encomendas, a encomenda nova aparece no dia dela,
// como Retirada; e o dia de hoje abre pela encomenda pronta, a próxima ação do balcão
// (`nextActionFirst`): a primeira linha de hoje é a que diz "Pronto". No fim a Fran
// cancela a encomenda nova pela tela, com a Gerente (o cancelamento responde 200), para a
// passada seguinte partir do mesmo banco. É arrumação, não prova: o lote que volta é da J5
// acima do plano.
// No celular (375 px) e no balcão (1366 px). Como rodar: README.md desta pasta.
import { capture, expect, settled, test, type Page } from "./support/operator";
import { identifiesCustomer as identifiesCustomerOf, opensOrder, ordersQuantity, schedulesNextOpenDayPickup } from "./support/order";
import { cancelsPaidPreorder } from "./support/preorder";

const PRODUCT = process.env.PDV_LIVE_J5_PRODUCT || "Croissant";
const CUSTOMER = process.env.PDV_LIVE_J5_CUSTOMER || "Ana Ferreira";
const CUSTOMER_PHONE = process.env.PDV_LIVE_J5_PHONE || "43995555555";

const identifiesCustomer = (page: Page) => identifiesCustomerOf(page, { name: CUSTOMER, phone: CUSTOMER_PHONE });

test.describe.configure({ mode: "serial" });

for (const device of ["phone", "counter"] as const) {
  test.describe(`J5 Encomenda de amanhã · ${device === "phone" ? "375 px" : "1366 px"}`, () => {
    test.use({ device });

    test("Retirada no próximo dia aberto, pelo cartão; em Encomendas ela está no dia dela e hoje abre pela pronta", async (
      { cashierAtCounter: page },
      testInfo,
    ) => {
      test.setTimeout(8 * 60_000);

      // 1 · Nova encomenda: a cliente, o próximo dia aberto, Retirada.
      await opensOrder(page);
      await identifiesCustomer(page);
      const day = await schedulesNextOpenDayPickup(page);
      await capture(page, testInfo, "encomenda-para-o-proximo-dia-aberto");

      // 2 · Um croissant, em dinheiro; o número vem do fechamento.
      await ordersQuantity(page, PRODUCT, "1");
      await page.getByRole("button", { name: /^Pagamento|^Outras formas/ }).locator("visible=true").first().click();
      await page.getByRole("button", { name: /^Dinheiro/ }).and(page.locator(":enabled")).locator("visible=true").first().click();
      const closed = page.waitForResponse((r) => r.url().includes("/pos/sale/close/") && r.request().method() === "POST", { timeout: 90_000 });
      await page.getByRole("button", { name: /^Validar/ }).and(page.locator(":enabled")).locator("visible=true").first().click({ timeout: 30_000 });
      const response = await closed;
      expect(response.status(), "a encomenda fecha").toBe(200);
      const ref = String(((await response.json()) as { order_ref?: string }).order_ref || "");
      expect(ref, "o fechamento devolve o número da encomenda").not.toBe("");
      await expect(page.getByText(/Encomenda registrada|CONFIRME COM O CLIENTE|Confirme com o cliente/).locator("visible=true").first())
        .toBeVisible({ timeout: 60_000 });
      await capture(page, testInfo, "encomenda-registrada");

      // 3 · Encomendas abre em hoje, pela pronta: a primeira linha é a que diz "Pronto".
      await page.goto("/preorders");
      await settled(page);
      const first = page.locator("[data-preorder-card]").locator("visible=true").first();
      await expect(first, "a primeira linha de hoje é a encomenda pronta").toContainText("Pronto", { timeout: 60_000 });
      await capture(page, testInfo, "hoje-abre-pela-pronta");

      // 4 · A nova está no dia dela, como Retirada, para a cliente. No celular a tela
      // mostra um dia por vez ("Próximo dia"); no balcão, a semana, com hoje aberto e
      // os outros dias fechados ("Sex 18/12. … Abrir o dia.").
      const created = page.locator(`[data-preorder-card="${ref}"]`).locator("visible=true").first();
      const openDay = page.getByRole("button", { name: new RegExp(`${day.dayMonth}\\..*Abrir o dia`) }).locator("visible=true").first();
      await expect(async () => {
        if (!(await created.isVisible().catch(() => false))) {
          if (await openDay.isVisible().catch(() => false)) await openDay.click({ timeout: 2000 });
          else await page.getByRole("button", { name: "Próximo dia" }).locator("visible=true").first().click({ timeout: 2000 });
        }
        await expect(created).toBeVisible({ timeout: 3000 });
      }, "a encomenda nova aparece em Encomendas").toPass({ timeout: 60_000 });
      await expect(created).toContainText(CUSTOMER);
      await expect(created).toContainText("Retirada");
      await expect(created, `a encomenda é do dia ${day.dayMonth}`).toContainText(day.isTomorrow ? /amanhã/i : day.dayMonth);
      await capture(page, testInfo, "encomenda-no-dia-dela");

      // 5 · Arrumação: a Fran cancela a encomenda nova, com a Gerente (#2981).
      await cancelsPaidPreorder(page, ref);
    });
  });
}
