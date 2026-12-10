import { expect, test } from '@playwright/test'
import { auditStep } from './support/audit'
import { hydrated } from './support/experience'
import { addsFromMenu, goesToCheckout, opens, reviewsAndSends } from './support/steps'

// §5.1 · Encomendar (outro dia). A cliente quer o pão que só fica pronto amanhã: o produto
// diz o dia antes da sacola, a sacola e o checkout já vêm no dia da fornada, e o
// acompanhamento repete o mesmo dia. Com a loja fechada (JOURNEY_STORE_CLOSED), ela começa
// pelo "+" do cardápio, que na versão B abre a folha "Quando" com o próximo dia: issue #3575.
const PRODUCT = 'Tabatière' // só tem fornada amanhã no seed `--profile qa`
const CLOSED = process.env.JOURNEY_STORE_CLOSED === '1'

test('encomendar para outro dia: a fornada de amanhã, do produto ao acompanhamento', async ({ page }, testInfo) => {
  await opens(page)
  if (CLOSED) {
    await test.step('a casa fechada: o "+" do cardápio e o dia de amanhã', async () => {
      await page.goto('/menu')
      await hydrated(page)
      await expect(page.getByRole('link', { name: PRODUCT }).first()).toBeVisible()
      await auditStep(page, testInfo, 'cardapio')
      await page.getByRole('button', { name: `Adicionar ${PRODUCT}` }).first().click()
      const sheet = page.locator('[data-menu-day-sheet]')
      if (await sheet.isVisible().catch(() => false)) {
        await expect(sheet.getByText('Hoje já encerramos.')).toBeVisible()
        await expect(sheet.getByRole('button', { name: /^Encomendar para/ })).toBeVisible()
        await auditStep(page, testInfo, 'quando-fechada', { widths: ['375'] })
        await sheet.getByRole('button', { name: /^Encomendar para/ }).click()
      }
      await expect(page.getByRole('link', { name: /^Sacola, \d+ ite(m|ns)$/ }).first()).toBeVisible()
      await page.getByRole('link', { name: /^Sacola, \d+ ite(m|ns)$/ }).first().click()
      await expect(page.getByRole('heading', { name: 'Sua sacola' })).toBeVisible()
      await hydrated(page)
      await auditStep(page, testInfo, 'sacola')
    })
  } else {
    await test.step('produto, "Encomendar para amanhã" e sacola', async () => {
      await addsFromMenu(page, testInfo, PRODUCT, 'Encomendar para amanhã')
    })
  }
  await test.step('finalizar: retirada no dia da fornada, Pix, revisar e enviar', async () => {
    await goesToCheckout(page)
    await page.getByRole('radio', { name: /^Retirada/ }).click()
    await page.getByRole('button', { name: 'Continuar', exact: true }).click()
    // A sacola da B já tem o dia (a folha "Quando" o escolheu); a da A escolhe aqui.
    const day = page.getByRole('radio', { name: /^(Amanhã|Próxima fornada)/ })
    if (await day.count()) {
      await expect(day.first()).toBeChecked()
    }
    await page.getByRole('radio', { name: /^A partir das \d{1,2}h(\d{2})?$/ }).first().click()
    await auditStep(page, testInfo, 'finalizar-quando')
    await page.getByRole('button', { name: 'Continuar', exact: true }).click()
    await page.getByRole('radio', { name: /^Pix/ }).click()
    await reviewsAndSends(page, testInfo)
  })
  await test.step('o acompanhamento diz para quando é a encomenda', async () => {
    await expect(page.getByRole('button', { name: 'Simular pagamento' })).toBeVisible()
    await auditStep(page, testInfo, 'acompanhamento')
  })
})
