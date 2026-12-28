import { expect, test } from "@playwright/test";
import { adds, CounterAgent, counterOpens, goesToPayment, paysWith, takesNextTab, validates, visible } from "../support/counter";
import { capture } from "../support/stack";

// X8, o Pix da venda: valida, o código aparece com "Aguardando Pix", e a venda conclui sozinha
// quando o banco confirma, mesmo com a página recarregada no meio. O banco é o simulador da
// pilha, que confirma por conta própria só com SHOPMAN_MOCK_PIX_AUTO_CONFIRM.
test.skip(process.env.SHOPMAN_MOCK_PIX_AUTO_CONFIRM !== "true", "pede o simulador que confirma o Pix (SHOPMAN_MOCK_PIX_AUTO_CONFIRM=true)");

test("X8: o Pix da venda confirma sozinho", async ({ browser }, testInfo) => {
  test.setTimeout(900_000);
  const agent = new CounterAgent();
  const { context, pos } = await counterOpens(browser, { agent });
  await takesNextTab(pos);
  await adds(pos, "Espresso");
  await goesToPayment(pos);
  await paysWith(pos, "pix");
  const ref = await validates(pos);
  expect(ref).not.toBe("");
  const result = visible(pos.locator("[data-sale-result]"));
  await expect(result).toContainText("Aguardando Pix", { timeout: 60_000 });
  await capture(pos, testInfo, "aguardando-pix");
  await expect(result).not.toContainText("Venda concluída");
  await expect(result, "o banco confirmou").toContainText("Venda concluída", { timeout: 120_000 });
  await capture(pos, testInfo, "pix-confirmado");
  expect(agent.kicks.length, "Pix não abre a gaveta").toBe(0);
  await context.close();
});
