import { expect, test } from "@playwright/test";
import { adds, backToTheBoard, CounterAgent, counterOpens, goesToPayment, paysWith, takesNextTab, validateButton, visible, watchesCloses } from "../support/counter";
import { capture, cast, settled } from "../support/stack";

// X6, a rede e os dois terminais no mesmo caixa: a internet cai no Validar, a venda espera, e
// fecha uma vez quando ela volta e a pessoa valida; a resposta que se perde depois de o servidor gravar não
// vira segunda venda; e dois dispositivos no mesmo posto não vendem a mesma comanda duas vezes.
const PRODUCT = "Espresso";

test("X6a: a internet cai no Validar e a venda conclui uma vez só", async ({ browser }, testInfo) => {
  test.setTimeout(900_000);
  const { context, pos } = await counterOpens(browser, { agent: new CounterAgent() });
  const closes = watchesCloses(pos);
  await takesNextTab(pos);
  await adds(pos, PRODUCT);
  await goesToPayment(pos);
  await paysWith(pos, "cash");
  await expect(validateButton(pos)).toBeEnabled({ timeout: 30_000 });

  await context.setOffline(true);
  await validateButton(pos).click({ timeout: 10_000 }).catch(() => undefined);
  await expect(visible(pos.getByText(/a venda espera a rede voltar/i))).toBeVisible({ timeout: 45_000 });
  await capture(pos, testInfo, "sem-conexao-no-validar");
  await expect(pos.locator("[data-sale-result]").filter({ visible: true })).toHaveCount(0);
  await expect(validateButton(pos), "sem rede não se cobra").toBeDisabled();

  await context.setOffline(false);
  const result = visible(pos.locator("[data-sale-result]"));
  await expect(validateButton(pos), "a rede voltou").toBeEnabled({ timeout: 60_000 });
  await validateButton(pos).click();
  await expect(result).toContainText("Venda concluída", { timeout: 60_000 });
  await capture(pos, testInfo, "rede-voltou-venda-concluida");
  await pos.waitForTimeout(35_000); // a sincronização do balcão roda a cada 30 s
  const accepted = closes.filter((close) => close.status === 200);
  expect(new Set(accepted.map((close) => close.ref)).size, JSON.stringify(closes)).toBe(1);
  await context.close();
});

test("X6b: a resposta do fechamento se perde, o segundo toque não faz outra venda", async ({ browser }, testInfo) => {
  test.setTimeout(900_000);
  const { context, pos } = await counterOpens(browser, { agent: new CounterAgent() });
  await takesNextTab(pos);
  await adds(pos, PRODUCT);
  await goesToPayment(pos);
  await paysWith(pos, "cash");
  const refs: string[] = [];
  await pos.route("**/sale/close/", async (route) => {
    const response = await route.fetch();
    refs.push(String(((await response.json().catch(() => ({}))) as { order_ref?: string }).order_ref ?? response.status()));
    if (refs.length === 1) return route.abort("connectionreset");
    return route.fulfill({ response });
  });
  await validateButton(pos).click();
  await expect.poll(() => refs.length, { timeout: 60_000 }).toBeGreaterThan(0);
  // A tela não finge sucesso nem erro: diz que não sabe, e oferece perguntar pela mesma venda.
  await expect(visible(pos.getByText("Resultado da cobrança não confirmado"))).toBeVisible({ timeout: 30_000 });
  await capture(pos, testInfo, "resposta-perdida");
  await expect(validateButton(pos), "não dá para cobrar de novo").toBeDisabled();
  await visible(pos.getByRole("button", { name: "Conferir agora" })).click();
  await expect(visible(pos.locator("[data-sale-result]"))).toContainText("Venda concluída", { timeout: 60_000 });
  await capture(pos, testInfo, "conferida");
  expect(new Set(refs).size, JSON.stringify(refs)).toBe(1);
  await context.close();
});

test("X6c: dois terminais no mesmo caixa, a mesma comanda recebida uma vez", async ({ browser }, testInfo) => {
  test.setTimeout(900_000);
  const first = await counterOpens(browser, { agent: new CounterAgent() });
  const second = await counterOpens(browser, { who: cast.manager });
  const closes = [watchesCloses(first.pos), watchesCloses(second.pos)];
  for (const [who, { pos }] of [["primeiro", first], ["segundo", second]] as const) {
    pos.on("response", async (response) => {
      if (!/\/pos\/(tabs|sale)\//.test(response.url()) || response.request().method() !== "POST") return;
      const body = (await response.text().catch(() => "")).slice(0, response.ok() ? 0 : 300);
      console.log(`X6c ${who} ${new URL(response.url()).pathname} ${response.status()} ${body}`);
    });
  }

  // Os dois tocam na próxima livre ao mesmo tempo: cada um fica com a sua.
  const [a, b] = await Promise.all([takesNextTab(first.pos), takesNextTab(second.pos)]);
  await capture(second.pos, testInfo, "dois-terminais-segundo");
  await adds(first.pos, PRODUCT);
  await expect(visible(first.pos.locator("[data-item-select]"))).toContainText(PRODUCT);
  await capture(first.pos, testInfo, "dois-terminais-primeiro");
  expect(a, "o servidor reserva uma comanda para cada um").not.toBe(b);

  // A mesma comanda aberta nos dois, no pagamento, e os dois validam.
  await first.pos.waitForTimeout(3_000);
  await backToTheBoard(second.pos);
  await second.pos.reload();
  await settled(second.pos);
  await backToTheBoard(second.pos);
  const shared = second.pos.locator("[data-pos-tab-card]").and(second.pos.getByRole("button", { name: new RegExp(`^Comanda #${a},`) })).filter({ visible: true });
  await expect(shared).toBeVisible({ timeout: 60_000 });
  await shared.click();
  await expect(visible(second.pos.locator("[data-item-select]"))).toContainText(PRODUCT, { timeout: 60_000 });
  // O segundo vai ao Pagamento e salva a comanda; a do primeiro ficou velha. O primeiro toca em
  // Pagamento, a venda não abre, e o aviso traz o botão que resolve.
  await goesToPayment(second.pos);
  await expect(second.pos.locator("[data-pos-total]")).toBeVisible({ timeout: 30_000 });
  await visible(first.pos.getByRole("button", { name: /^Pagamento/ })).click();
  const refresh = visible(first.pos.getByRole("button", { name: "Descartar minhas alterações e atualizar" }));
  const more = visible(first.pos.getByRole("button", { name: /^e mais \d+ aviso/ }));
  await expect(refresh.or(more).first()).toBeVisible({ timeout: 30_000 });
  await capture(first.pos, testInfo, "comanda-mudou");
  if (!(await refresh.isVisible())) {
    console.log("X6c: a saída ficou em 'e mais N avisos'");
    await more.click();
  }
  await refresh.click();
  await expect(refresh).toBeHidden({ timeout: 30_000 });
  await goesToPayment(first.pos);
  for (const { pos } of [first, second]) {
    await paysWith(pos, "cash");
    await expect(validateButton(pos)).toBeEnabled({ timeout: 30_000 });
  }
  await Promise.all([validateButton(first.pos).click(), validateButton(second.pos).click()]);
  await expect.poll(() => closes.flat().filter((close) => close.status !== null).length, { timeout: 60_000 }).toBeGreaterThanOrEqual(2);
  await first.pos.waitForTimeout(2_000);
  await capture(first.pos, testInfo, "dois-validam-primeiro");
  await capture(second.pos, testInfo, "dois-validam-segundo");
  const refs = new Set(closes.flat().filter((close) => close.status === 200).map((close) => close.ref));
  expect(refs.size, `uma venda só: ${JSON.stringify(closes)}`).toBe(1);
  await second.context.close();
  await first.context.close();
});
