import { expect, type Page, type TestInfo } from "@playwright/test";
import { capture, loginCodeMark, readLoginCode, settled } from "./stack";

// O cliente na loja, pelo celular: cardápio, sacola, entrar com o código que chegou,
// finalizar e pagar. Os passos são os da pessoa; o único "atalho" é ler o código no
// log do Django, que é onde a pilha entrega o SMS.

export interface PickupOrder {
  product: string;
  /** Quantas unidades (o seletor da sacola); padrão: 1. */
  quantity?: number;
  phone: string;
  name: string;
  /** O dia da retirada como a loja o oferece ("Hoje", "Amanhã"); padrão: hoje. */
  day?: "Hoje" | "Amanhã";
  /** A janela como a loja a escreve: meia hora hoje ("17h às 17h30"), turno na encomenda
   *  ("A partir das 15h"); padrão: a primeira livre. */
  window?: string;
  /** CPF ou CNPJ na nota (o "CPF na nota?" da retirada, no passo do pagamento). */
  taxId?: string;
  /** `false`: a cliente envia o pedido e não paga o Pix (fica no acompanhamento). */
  pays?: boolean;
  /** `true`: a loja está fechada agora e a cliente encomenda para a próxima abertura (L1). */
  storeClosed?: boolean;
  /** `true`: o item é da fornada de hoje que ainda não ficou pronta. A cliente envia e
   *  entra na fila de espera, sem Pix: a cobrança só nasce quando ela confirma a vaga. */
  queued?: boolean;
}

/** Cliente novo pede retirada (hoje, ou amanhã: a encomenda) e paga com Pix (pagamento
 *  simulado da pilha). Devolve o código do pedido, como a loja mostra no acompanhamento. */
export async function customerOrdersPickupToday(page: Page, testInfo: TestInfo, order: PickupOrder): Promise<string> {
  await customerReachesCheckout(page, testInfo, order);

  await page.getByRole("radio", { name: /^Retirada/ }).click();
  await page.getByRole("button", { name: "Continuar", exact: true }).click();
  // O passo "Quando": a escolha do dia ("Hoje"; ou "Amanhã" quando hoje já encerrou).
  await expect(page.getByRole("radio", { name: /^(Hoje|Amanhã)/ }).first()).toBeVisible();
  const day = order.day ?? "Hoje";
  if (day === "Hoje") await page.getByRole("radio", { name: /^Hoje/ }).click().catch(() => undefined);
  else await page.getByRole("radio", { name: new RegExp(`^${day}`) }).click();
  // A janela pedida, ou o primeiro horário livre do dia, no formato da casa: meia hora
  // hoje ("10h às 10h30"), turno na encomenda ("A partir das 9h").
  let chosenWindow = order.window ?? "";
  if (order.window) {
    // Trocar o dia relê os horários: a janela clicada antes disso some com a lista velha.
    await page.waitForLoadState("networkidle", { timeout: 5_000 }).catch(() => undefined);
    const window = page.getByRole("radio", { name: order.window, exact: true });
    await window.click();
    await expect(window).toBeChecked();
    await page.waitForLoadState("networkidle", { timeout: 5_000 }).catch(() => undefined);
    await expect(window, `a janela ${order.window} continua escolhida`).toBeChecked();
  } else {
    // Hoje é a grade de meias horas; a encomenda é a lista de turnos da casa ("A partir
    // das 9h", `usesWindowGrid` da loja). Os nomes não se cruzam: o turno só aparece com
    // a lista do dia novo, e a grade velha de hoje nunca é escolhida por engano.
    const slot = page
      .getByRole("radio", { name: day === "Hoje" ? /^\d{1,2}h(\d{2})? às \d{1,2}h(\d{2})?$/ : /^A partir das \d{1,2}h(\d{2})?$/ })
      .first();
    chosenWindow = (await slot.getAttribute("aria-label")) ?? "";
    await slot.click();
    await expect(slot, "o horário continua escolhido").toBeChecked();
  }
  await page.getByRole("button", { name: "Continuar", exact: true }).click();
  await page.getByRole("radio", { name: /^Pix/ }).click();
  if (order.taxId) {
    await page.getByRole("switch", { name: /CPF ou CNPJ na nota\?/ }).click();
    const taxId = page.getByRole("textbox", { name: "CPF ou CNPJ na nota", exact: true });
    await taxId.click();
    await taxId.pressSequentially(order.taxId);
    // Com o campo em foco o teclado do celular está aberto e o card do total recolhe:
    // a cliente fecha o teclado antes de revisar.
    await taxId.blur();
  }
  await capture(page, testInfo, "loja-finalizar");
  await page.getByRole("button", { name: "Revisar pedido" }).click();
  await expect(page.getByText(new RegExp(`Retirada · ${day}`)).last()).toBeVisible();
  // A revisão diz o horário escolhido: a lista trocada pelo dia novo não passa calada.
  if (order.window || day !== "Hoje") {
    expect(chosenWindow, "o horário escolhido tem nome").not.toBe("");
    await expect(page.getByText(chosenWindow).last(), "a revisão mostra o horário escolhido").toBeVisible();
  }
  await capture(page, testInfo, "loja-revisar");
  if (order.queued) return customerSendsIntoTheQueue(page, testInfo);
  return customerSendsAndPaysPix(page, testInfo, order.pays ?? true);
}

/** Revisado, com item da fornada que ainda não saiu: envia e cai na fila, sem cobrança. */
async function customerSendsIntoTheQueue(page: Page, testInfo: TestInfo): Promise<string> {
  await page.getByRole("button", { name: "Enviar pedido" }).click();
  await expect(page).toHaveURL(/\/pedido\/[^/]+$/, { timeout: 60_000 });
  const ref = decodeURIComponent(new URL(page.url()).pathname.split("/").pop()!);
  await settled(page);
  const queue = page.locator('[data-waitlist="fermata"]');
  await expect(queue).toContainText("Você está na fila", { timeout: 60_000 });
  await expect(queue).toContainText("Nada foi cobrado ainda.");
  await expect(page.getByRole("button", { name: "Simular pagamento" })).toHaveCount(0);
  await capture(page, testInfo, "loja-na-fila");
  return ref;
}

/** A fornada saiu: no acompanhamento, a cliente confirma a vaga e paga o Pix simulado. */
export async function customerConfirmsTheSlotAndPays(page: Page, testInfo: TestInfo): Promise<void> {
  await page.reload();
  await settled(page);
  await expect(page.getByText("Chegou a sua vez!").first()).toBeVisible({ timeout: 60_000 });
  const slot = page.locator('[data-waitlist="confirming"]');
  await expect(slot).toContainText(/Faltam \d+ min/);
  await capture(page, testInfo, "loja-chegou-a-vez");
  await slot.getByRole("button", { name: "Confirmar meu pedido" }).click();
  await page.getByRole("button", { name: "Simular pagamento" }).click({ timeout: 60_000 });
  await expect(page.getByText("Pagamento recebido").first()).toBeVisible({ timeout: 60_000 });
  await capture(page, testInfo, "loja-vaga-paga");
}

/** Cardápio → sacola → entrar com o código → nome: a cliente nova chega ao Finalizar. */
async function customerReachesCheckout(
  page: Page,
  testInfo: TestInfo,
  order: { product: string; phone: string; name: string; quantity?: number; storeClosed?: boolean },
): Promise<void> {
  await page.goto("/menu");
  await settled(page);
  if (order.storeClosed) await expect(page.getByRole("banner").first(), "a loja da pilha precisa estar fechada agora").toContainText(/Fechado agora/);
  // Na última hora antes de fechar a loja diz "Últimos pedidos até", e ainda está aberta.
  else await expect(page.getByText(/^(Aberto|Últimos pedidos)/).first(), "a loja da pilha precisa estar aberta agora (README: expediente)").toBeVisible();
  await page.getByRole("button", { name: `Adicionar ${order.product}`, exact: true }).first().click();
  // A sacola tem dois caminhos no celular: o ícone do topo e a aba da barra de baixo.
  const bag = page.getByRole("link", { name: /^Sacola, 1 item/ }).first();
  await expect(bag).toBeVisible();
  await capture(page, testInfo, "loja-cardapio");

  await bag.click();
  await expect(page.getByRole("heading", { name: "Sua sacola" })).toBeVisible();
  const quantity = order.quantity ?? 1;
  if (quantity > 1) {
    const stepper = page.getByRole("group", { name: `Quantidade de ${order.product}` });
    for (let n = 2; n <= quantity; n++) {
      await stepper.getByRole("button", { name: /Adicionar|Aumentar|Mais/i }).first().click();
      await expect(stepper).toContainText(String(n));
    }
  }
  await page.getByRole("link", { name: "Finalizar pedido" }).last().click();

  // Entrar: código por SMS, que nesta pilha cai no log do Django.
  await expect(page).toHaveURL(/\/entrar/);
  await settled(page);
  await page.getByRole("button", { name: "Prefere receber um código por SMS?" }).click();
  const phone = page.getByRole("textbox", { name: "Telefone", exact: true });
  await phone.click();
  await phone.pressSequentially(order.phone);
  const mark = loginCodeMark();
  await page.getByRole("button", { name: "Receber por SMS" }).click();
  const code = await readLoginCode(mark);
  await page.getByRole("textbox", { name: "Dígito 1 de 6" }).click();
  await page.keyboard.type(code);
  await capture(page, testInfo, "loja-codigo");

  // Cliente novo: a loja pergunta como chamar.
  const name = page.getByRole("textbox", { name: "Nome", exact: true });
  await expect(name).toBeVisible();
  await name.pressSequentially(order.name);
  await page.getByRole("button", { name: "Continuar", exact: true }).click();

  // Finalizar, uma etapa por vez.
  await expect(page).toHaveURL(/\/finalizar/);
  await settled(page);
}

/** Revisado: envia e paga com o Pix simulado da pilha (ou não paga, com `pays` falso).
 *  Devolve o código do pedido. */
async function customerSendsAndPaysPix(page: Page, testInfo: TestInfo, pays = true): Promise<string> {
  await page.getByRole("button", { name: "Enviar pedido" }).click();
  await expect(page).toHaveURL(/\/pedido\/[^/]+$/, { timeout: 60_000 });
  const ref = decodeURIComponent(new URL(page.url()).pathname.split("/").pop()!);
  await settled(page);
  if (!pays) {
    await expect(page.getByRole("button", { name: "Simular pagamento" })).toBeVisible({ timeout: 60_000 });
    await capture(page, testInfo, "loja-pix-sem-pagar");
    return ref;
  }
  await page.getByRole("button", { name: "Simular pagamento" }).click();
  await expect(page.getByText("Pagamento recebido")).toBeVisible({ timeout: 60_000 });
  await capture(page, testInfo, "loja-pago");
  return ref;
}

export interface DeliveryOrder {
  product: string;
  /** Quantas unidades: a entrega tem pedido mínimo. */
  quantity: number;
  phone: string;
  name: string;
  /** O endereço como a cliente digita (o caminho manual: a pilha não tem Google). */
  address: { route: string; number: string; neighborhood: string; cep: string; city: string; state: string };
}

/** Cliente nova pede entrega para hoje, SEM CPF na nota, e paga com o Pix simulado. */
export async function customerOrdersDeliveryToday(page: Page, testInfo: TestInfo, order: DeliveryOrder): Promise<string> {
  await customerReachesCheckout(page, testInfo, order);
  await page.getByRole("radio", { name: /^Entrega/ }).click();
  await expect(page.locator("[data-checkout-delivery-minimum]")).toHaveCount(0);

  const step = page.locator("[data-checkout-step='address']");
  await expect(step.locator("[data-address-picker]")).toBeVisible();
  const fresh = step.locator("[data-address-new]");
  if (await fresh.first().isVisible().catch(() => false)) await fresh.first().click();
  await step.locator("[data-address-manual]").click();
  // A consulta do CEP, que a loja faz no servidor dela, responde aqui, com o endereço da
  // cliente: um serviço de CEP de verdade lento ou fora do ar não reprova a F2.
  await page.context().route(/\/api\/v1\/geocode\/cep\/$/, (route) =>
    route.fulfill({
      status: 200,
      json: {
        route: order.address.route,
        neighborhood: order.address.neighborhood,
        city: order.address.city,
        state_code: order.address.state,
        postal_code: order.address.cep,
        formatted_address: `${order.address.route}, ${order.address.neighborhood}, ${order.address.city}/${order.address.state}`,
      },
    }),
  );
  // CEP primeiro, como a pessoa: o campo vem primeiro, e a consulta dele preenche rua,
  // bairro, cidade e UF e põe o foco no número. Enquanto ela responde, a linha "Buscando o
  // endereço deste CEP…" fica abaixo do campo; a cliente espera ela sair e confere o resto.
  await step.locator("#address-cep").fill(order.address.cep);
  await expect(step.locator("#address-cep-status"), "a busca do CEP terminou").toBeHidden();
  await expect(step.locator("#address-route")).toHaveValue(order.address.route);
  await expect(step.locator("#address-neighborhood")).toHaveValue(order.address.neighborhood);
  await expect(step.locator("#address-city")).toHaveValue(order.address.city);
  await expect(step.locator("#address-state")).toContainText(order.address.state);
  await step.locator("#address-number").fill(order.address.number);
  // O CPF da entrega mora no passo do endereço, e é opcional: esta cliente não informa.
  await expect(page.locator("#checkout-tax-id")).toHaveValue("");
  // Fecha o teclado e toca. Na emulação de celular não há teclado ocupando a base da tela:
  // com um campo em foco a loja recolhe a barra de baixo e o card de ação, e o botão pode
  // ficar onde eles moram. O clique do Playwright manda o mousedown e o mouseup separados: o
  // mousedown tira o foco, a barra volta por cima do botão e o mouseup cai nela (#5555; a J8
  // da loja mediu o mesmo). No celular o toque é um gesto só, e a barra volta onde o
  // teclado estava.
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
  await step.locator("[data-address-confirm]").click();
  const when = page.locator("[data-checkout-step='when']");
  await expect(when, "o endereço foi aceito: o passo agora é o Quando").toHaveAttribute("data-checkout-section-state", "current");

  const window = when.locator("[data-checkout-delivery-windows] [role='radio']:not([data-disabled]):not([disabled])").first();
  await expect(window).toBeVisible({ timeout: 30_000 });
  await window.click();
  await expect(window).toHaveAttribute("aria-checked", "true");
  await page.getByRole("button", { name: "Continuar", exact: true }).click();
  await page.getByRole("radio", { name: /^Pix/ }).click();
  await capture(page, testInfo, "loja-finalizar");
  await page.getByRole("button", { name: "Revisar pedido" }).click();
  await expect(page.getByText(/Entrega · Hoje/).last()).toBeVisible();
  await capture(page, testInfo, "loja-revisar");
  return customerSendsAndPaysPix(page, testInfo);
}

/** No acompanhamento, antes do preparo: a cliente cancela sozinha e confirma. */
export async function customerCancelsOwnOrder(page: Page, testInfo: TestInfo): Promise<void> {
  await page.getByRole("button", { name: "Cancelar pedido", exact: true }).click();
  const dialog = page.getByRole("alertdialog", { name: "Cancelar pedido?" });
  await expect(dialog).toBeVisible();
  await capture(page, testInfo, "loja-cancelar");
  await dialog.getByRole("button", { name: "Sim, cancelar", exact: true }).click();
  await expect(page.getByText("Cancelado", { exact: true }).first()).toBeVisible({ timeout: 60_000 });
  await capture(page, testInfo, "loja-cancelado");
}
