import { expect, test } from "@playwright/test";
import { adds, backToTheBoard, CounterAgent, counterOpens, goesToPayment, managerSigns, paysWith, takesNextTab, validateButton, visible, watchesCloses } from "../support/counter";
import { simulatedNote } from "../support/fiscal";
import { capture, settled } from "../support/stack";

// X2, a nota e o cartão: a venda em dinheiro com CPF sai com NFC-e autorizada no CPF
// digitado; crédito e débito pedem a conferência da maquininha e não abrem a gaveta; e a
// venda no débito cancelada logo depois fica como estorno a fazer na maquininha até alguém
// dizer que estornou.
const PRODUCT = "Espresso";
const CPF = "52998224725";

test("X2: CPF na nota, crédito, débito, e o débito cancelado com o estorno na maquininha", async ({ browser }, testInfo) => {
  test.setTimeout(900_000);
  const agent = new CounterAgent();
  const { context, pos } = await counterOpens(browser, { agent });
  const closes = watchesCloses(pos);

  // 1 · Dinheiro com CPF.
  await takesNextTab(pos);
  await adds(pos, PRODUCT);
  await goesToPayment(pos);
  await paysWith(pos, "cash");
  await pos.getByLabel("CPF na nota", { exact: true }).click();
  await pos.getByLabel("CPF que sai na nota").fill(CPF);
  await pos.keyboard.press("Tab");
  await capture(pos, testInfo, "cpf-na-nota");
  // Sem cliente na venda, o PDV pergunta uma vez se o CPF vira cadastro.
  await validateButton(pos).click();
  const onlyHere = visible(pos.getByRole("button", { name: /Usar dados só neste pedido/ }));
  await expect(onlyHere).toBeVisible({ timeout: 60_000 });
  await capture(pos, testInfo, "cpf-vira-cadastro");
  const paid = pos.waitForResponse((r) => r.url().includes("/sale/close/") && r.status() === 200, { timeout: 60_000 });
  await onlyHere.click();
  const withTaxId = String((await (await paid).json()).order_ref);
  const result = visible(pos.locator("[data-sale-result]"));
  await expect(result).toContainText("Venda concluída", { timeout: 60_000 });
  await expect(visible(result.locator("[data-danfe-action]")), "a nota autoriza e a DANFE se oferece").toContainText("Imprimir DANFE", { timeout: 90_000 });
  expect(simulatedNote(withTaxId)?.customer_tax_id).toBe(CPF);
  await capture(pos, testInfo, "nota-autorizada");
  await backToTheBoard(pos);

  // 2 · Crédito e débito: a conferência da maquininha, e a gaveta quieta.
  const kicks = agent.kicks.length;
  let debit = "";
  for (const method of ["credit", "debit"] as const) {
    await takesNextTab(pos);
    await adds(pos, PRODUCT);
    await goesToPayment(pos);
    await paysWith(pos, method);
    await validateButton(pos).click();
    await expect(pos.getByRole("dialog", { name: "Cobre na maquininha" })).toBeVisible({ timeout: 30_000 });
    await capture(pos, testInfo, `maquininha-${method}`);
    const closed = pos.waitForResponse((r) => r.url().includes("/sale/close/") && r.request().method() === "POST");
    // O toque duplo do balcão com pressa: a venda fecha uma vez só.
    await pos.locator("[data-pos-machine-charged]").dblclick();
    const response = await closed;
    expect(response.status()).toBe(200);
    debit = String((await response.json()).order_ref);
    await expect(result).toContainText("Venda concluída", { timeout: 60_000 });
    await capture(pos, testInfo, `venda-no-${method}`);
    await backToTheBoard(pos);
  }
  expect(agent.kicks.length, "cartão não abre a gaveta").toBe(kicks);
  expect(closes.filter((close) => close.status === 200).length, "um fechamento por venda").toBe(3);

  // 3 · Cancelar o débito pelas Últimas vendas.
  await visible(pos.getByRole("button", { name: "Mais ações", exact: true })).click();
  await visible(pos.getByRole("menuitem", { name: /Últimas vendas/ })).click();
  const sheet = pos.getByRole("dialog", { name: "Últimas vendas" });
  await expect(sheet).toBeVisible();
  const sale = sheet.getByRole("listitem").filter({ hasText: debit.split("-").pop()! }).first();
  await sale.getByRole("button", { name: "Cancelar venda" }).click();
  await managerSigns(pos);
  await expect(visible(pos.getByText(/Falta estornar na maquininha/))).toBeVisible({ timeout: 60_000 });
  await capture(pos, testInfo, "cancelada-falta-estornar");
  await pos.keyboard.press("Escape");

  // 4 · No Caixa, o estorno a fazer some quando a pessoa diz que estornou.
  await pos.goto("/session");
  await settled(pos);
  await capture(pos, testInfo, "caixa-com-estorno");
  await visible(pos.locator("[data-session-screen]").getByRole("button", { name: /maquininha/i })).click();
  const refund = pos.getByRole("dialog", { name: "Estornos na maquininha" });
  const line = refund.getByRole("listitem").filter({ hasText: debit });
  await expect(line).toBeVisible();
  await line.getByRole("button", { name: "Estornei na maquininha" }).click();
  await managerSigns(pos);
  await expect(line).toHaveCount(0, { timeout: 60_000 });
  await capture(pos, testInfo, "estorno-registrado");
  await context.close();
});
