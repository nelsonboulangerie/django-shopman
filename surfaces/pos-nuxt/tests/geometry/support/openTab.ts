import { expect, type Page } from "@playwright/test";

/**
 * Abre a comanda `name` na grade e espera a venda dela (a busca de produto aparece).
 *
 * O primeiro teste de cada worker paga o `nuxt dev` a frio: a grade demora a montar, o clique
 * antes disso não abre nada e o Vite ainda pode recarregar a página ao otimizar dependências.
 * Por isso o gesto se repete pelo `toPass`, e por isso cada tentativa olha a tela antes de
 * clicar: com a venda já aberta, não há comanda para clicar.
 *
 * Sem essa conferência (o bloco nasceu no #5488), a tentativa que achava a comanda no fim dos
 * 3 s clicava, a venda abria, o `click` estourava o próprio prazo esperando a navegação, e as
 * tentativas seguintes procuravam na venda o botão que só existe na grade, até os 110 s (#5542).
 */
export async function openTab(page: Page, name: RegExp): Promise<void> {
  const sale = page.getByPlaceholder(/Buscar produto/).first();
  await expect(async () => {
    if (!(await sale.isVisible())) await page.getByRole("button", { name }).first().click({ timeout: 3_000 });
    await sale.waitFor({ timeout: 3_000 });
  }).toPass({ timeout: 110_000 });
}
