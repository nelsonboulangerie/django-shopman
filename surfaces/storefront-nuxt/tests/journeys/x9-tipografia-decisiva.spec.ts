import { expect, test, type Page, type TestInfo } from '@playwright/test'
import { addReadyProductFromMenu, checkoutSigningInByCode } from './support/customer'
import { capture, newCustomerPhone, settled } from './support/stack'
import { auditTypographyInPage } from './support/typographyAudit.mjs'

// X9 e X11 (docs/reports/2026-11-23-etapa-ii-omnicanal-espec-e-plano.md, §6; OC-30): o que
// decide a compra se lê sem esforço, em todas as rotas essenciais da loja.
//
//   X9:  todo `[data-decisive]` (preço, disponibilidade, total, estado, erro) tem 14 px ou
//        mais e contraste AA contra o fundo de verdade, no tema claro e no escuro; todo
//        `.shop-reading` tem 16 px.
//   X11: com a fonte raiz a 200 %, nenhum decisivo nem ação some, sai da tela ou é cortado.
//
// A cliente nova percorre a loja como a J1 (cardápio, produto, sacola, entrar pelo código,
// finalizar, Pix, acompanhamento, conta) e, em cada parada, a página é medida no celular a
// 320, 375 e 390 px (projeto `cliente-375`) e no computador a 1366 px (`cliente-1366`).
// A medida é a mesma que a prévia do PR usa (support/typographyAudit.mjs).
const PRODUCT = 'Croissant' // pronto agora no seed `--profile qa`
// Quem volta com endereço guardado ("Casa", padrão) e sem CPF no cadastro: o Carlos
// (CLI-006), que nenhuma outra jornada usa (a mesma pessoa em duas jornadas cairia na espera
// de reenvio do código).
const RETURNING_WITH_HOME = { phone: '43996666666' }
// O preço dele é o da equipe: três Croissants passam do mínimo da entrega.
const UNITS_FOR_DELIVERY = 3
// CPF de teste (dígitos válidos, de ninguém), só para a loja oferecer guardá-lo.
const TEST_TAX_ID = '52998224725'

function widthsOf (testInfo: TestInfo): number[] {
  return testInfo.project.name === 'cliente-375' ? [320, 375, 390] : [1366]
}

async function layoutSettled (page: Page): Promise<void> {
  await page.evaluate(async () => {
    await document.fonts.ready
    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))
  })
  // Trocar o tema anima as cores (transition-colors): medir no meio da transição dá um
  // contraste que a cliente nunca vê parado. Espera as transições finitas terminarem.
  await page.waitForFunction(() => document.getAnimations()
    .filter(a => a.effect?.getTiming().iterations !== Infinity)
    .every(a => a.playState !== 'running'), undefined, { timeout: 5_000 }).catch(() => undefined)
}

/** Mede a página nas larguras do projeto, com a fonte normal e a 200 %. */
async function expectReadable (page: Page, testInfo: TestInfo, route: string, opts: { decisive: boolean }): Promise<void> {
  const original = page.viewportSize()!
  // O resumo do finalizar e o acompanhamento chegam depois da hidratação: espera o primeiro
  // decisivo à vista, por elemento (a loja mantém SSE aberto e "networkidle" pode não vir).
  if (opts.decisive) {
    await expect.poll(() => page.locator('[data-decisive]:visible').count(), { message: `${route}: algum [data-decisive] à vista` }).toBeGreaterThan(0)
  }
  for (const width of widthsOf(testInfo)) {
    await page.setViewportSize({ width, height: original.height })
    // O contraste vale nos dois temas: a loja segue o tema do sistema da cliente.
    for (const colorScheme of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme })
      await expect(page.locator('html')).toHaveClass(new RegExp(`\\b${colorScheme}\\b`))
      await layoutSettled(page)
      // Trocar a largura pode remontar o bloco (o resumo do finalizar some e volta entre o
      // celular e o computador): espera os decisivos reaparecerem antes de medir.
      if (opts.decisive) {
        await expect.poll(async () => (await page.evaluate(auditTypographyInPage, {})).measured.length, { message: `${route} a ${width} px: algum [data-decisive] medido` }).toBeGreaterThan(0)
      }
      const normal = await page.evaluate(auditTypographyInPage, {})
      expect(normal.findings, `${route} a ${width} px no tema ${colorScheme}: decisivo abaixo de 14 px ou sem AA, corpo de leitura abaixo de 16 px, rolagem lateral`).toEqual([])
      if (opts.decisive) expect(normal.measured.length, `${route} a ${width} px: nenhum [data-decisive] à vista`).toBeGreaterThan(0)
      // Exceção de contraste só a declarada, com a issue que a tira: o selo âmbar da marca
      // (3,73:1 com letra branca), mantido por decisão do dono até o âmbar escurecer (#3523).
      expect(normal.exceptions.map(e => e.exception).filter(e => e !== 'ambar-da-marca-3523'), `${route} a ${width} px: exceção de contraste não declarada`).toEqual([])
      if (normal.exceptions.length) testInfo.annotations.push({ type: 'exceção de contraste (#3523)', description: `${route} ${width} px ${colorScheme}: ${[...new Set(normal.exceptions.map(e => `${e.text} ${e.contrast}:1`))].join(', ')}` })
    }
    await page.emulateMedia({ colorScheme: 'light' })

    await page.evaluate(() => { document.documentElement.style.fontSize = '200%' })
    await layoutSettled(page)
    const zoomed = await page.evaluate(auditTypographyInPage, { zoomed: true })
    await page.evaluate(() => { document.documentElement.style.fontSize = '' })
    expect(zoomed.findings, `${route} a ${width} px com a fonte a 200 %: decisivo ou ação sumiu, saiu da tela ou foi cortado, ou o cartão fixo da base cobre a página`).toEqual([])
    // Exceção a 200 % só a declarada, com a issue que a tira: o cartão de Adicionar do
    // produto ainda cobre a página (#3590); o da sacola e o do finalizar já não (#3573).
    expect(zoomed.exceptions.map(e => e.exception).filter(e => e !== 'cartao-do-produto-3590'), `${route} a ${width} px com a fonte a 200 %: exceção não declarada`).toEqual([])
    if (zoomed.exceptions.length) testInfo.annotations.push({ type: 'exceção a 200 % (#3590)', description: `${route} ${width} px: ${[...new Set(zoomed.exceptions.map(e => `${e.text} ${e.share}`))].join(', ')}` })
  }
  await page.setViewportSize(original)
  await layoutSettled(page)
}

/** Só o X11, nas larguras do projeto: a 200 %, nada decisivo nem ação some, sai da tela, é
 *  cortado ou, com `obscured`, fica embaixo de outra camada (a medida da comparação A/B). */
async function expectZoomedClear (page: Page, testInfo: TestInfo, route: string, opts: { obscured?: boolean } = {}): Promise<void> {
  const original = page.viewportSize()!
  for (const width of widthsOf(testInfo)) {
    await page.setViewportSize({ width, height: original.height })
    await page.evaluate(() => { document.documentElement.style.fontSize = '200%' })
    await layoutSettled(page)
    const zoomed = await page.evaluate(auditTypographyInPage, { zoomed: true, obscured: Boolean(opts.obscured) })
    await page.evaluate(() => { document.documentElement.style.fontSize = '' })
    expect(zoomed.findings, `${route} a ${width} px com a fonte a 200 %: decisivo ou ação sumiu, saiu da tela, foi cortado ou ficou encoberto`).toEqual([])
  }
  await page.setViewportSize(original)
  await layoutSettled(page)
}

test('X9 e X11: preço, disponibilidade, total, estado e erro se leem sem esforço nas rotas essenciais', async ({ page }, testInfo) => {
  await test.step('home, cardápio e produto, sem entrar', async () => {
    await page.goto('/')
    await settled(page)
    await expect(page.locator('[data-product-tile]').first()).toBeVisible()
    await expectReadable(page, testInfo, 'home', { decisive: true })

    await page.goto('/menu')
    await settled(page)
    await expect(page.locator('[data-product-list-item], [data-product-tile]').first()).toBeVisible()
    await expectReadable(page, testInfo, 'cardápio', { decisive: true })

    await page.getByRole('link', { name: PRODUCT }).first().click()
    await expect(page).toHaveURL(/\/produto\//)
    await settled(page)
    await expect(page.getByRole('heading', { name: PRODUCT, level: 1 })).toBeVisible()
    await expectReadable(page, testInfo, 'produto', { decisive: true })

    await page.goto('/entrar')
    await settled(page)
    await expectReadable(page, testInfo, 'entrar', { decisive: false })
  })

  await test.step('sacola, entrar e finalizar', async () => {
    await addReadyProductFromMenu(page, testInfo, PRODUCT)
    await expectReadable(page, testInfo, 'sacola', { decisive: true })
    await checkoutSigningInByCode(page, testInfo, { phone: newCustomerPhone(), name: 'Lúcia' })
    await expectReadable(page, testInfo, 'finalizar', { decisive: true })
  })

  await test.step('acompanhamento e conta', async () => {
    // Retirada hoje, Pix (como `placePickupTodayWithPix`), com a folha da revisão medida a
    // 200 % antes de enviar: a dica de rolagem não cobre o preço (#3608, DEV-2026-263).
    await page.getByRole('radio', { name: /^Retirada/ }).click()
    await page.getByRole('button', { name: 'Continuar', exact: true }).click()
    await expect(page.getByText('Horário da retirada')).toBeVisible()
    await page.getByRole('radio', { name: /^Hoje/ }).click().catch(() => undefined)
    await page.getByRole('radio', { name: /^\d{1,2}h(\d{2})? às \d{1,2}h(\d{2})?$/ }).first().click()
    await page.getByRole('button', { name: 'Continuar', exact: true }).click()
    await page.getByRole('radio', { name: /^Pix/ }).click()
    await page.getByRole('button', { name: 'Revisar pedido' }).click()
    await expect(page.getByRole('heading', { name: 'Revise seu pedido' })).toBeVisible()
    // No celular a revisão é a folha de baixo, onde a dica mora (#3608). No computador ela é
    // uma caixa no meio da tela, e o que a medida acha é a dica da PÁGINA, por baixo da
    // caixa aberta: inerte enquanto a caixa está aberta, não defeito.
    if (testInfo.project.name === 'cliente-375') await expectZoomedClear(page, testInfo, 'revisão do pedido', { obscured: true })
    await capture(page, testInfo, 'revisar')
    await page.getByRole('button', { name: 'Enviar pedido' }).click()
    await expect(page).toHaveURL(/\/pedido\/[^/]+$/, { timeout: 60_000 })
    await settled(page)
    await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
    await expectReadable(page, testInfo, 'acompanhamento', { decisive: true })
    await capture(page, testInfo, 'acompanhamento')

    await page.goto('/conta')
    await settled(page)
    await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
    await expectReadable(page, testInfo, 'conta', { decisive: true })
  })
})

// #3609 (DEV-2026-263): com o endereço guardado e o CPF digitado, o "Editar este endereço" e
// o interruptor do "Guardar no seu cadastro?" ficam na tela a 200 %. As larguras são as do
// celular; no computador a linha cabe e a medida não diz nada.
test('X11: o endereço guardado e o guardar o CPF cabem na tela com a fonte a 200 %', async ({ page }, testInfo) => {
  test.skip(testInfo.project.name !== 'cliente-375', 'a medida é das larguras do celular')
  await addReadyProductFromMenu(page, testInfo, PRODUCT)
  const quantity = page.getByRole('group', { name: `Quantidade de ${PRODUCT}` })
  for (let units = 2; units <= UNITS_FOR_DELIVERY; units += 1) {
    await quantity.getByRole('button', { name: /Adicionar|Aumentar|Mais/i }).first().click()
    await expect(quantity).toContainText(String(units))
  }
  await checkoutSigningInByCode(page, testInfo, RETURNING_WITH_HOME)
  await page.getByRole('radio', { name: /^Entrega/ }).click()
  await expect(page.locator('[data-checkout-delivery-minimum]')).toHaveCount(0)
  const editSaved = page.locator('[data-address-edit-saved]').first()
  if (!(await editSaved.isVisible().catch(() => false))) await page.getByRole('button', { name: 'Continuar', exact: true }).click()
  await expect(editSaved).toBeVisible()
  const taxId = page.locator('#checkout-tax-id')
  await expect(taxId).toBeVisible()
  if (!(await taxId.inputValue())) await taxId.pressSequentially(TEST_TAX_ID)
  await expect(page.locator('[data-checkout-save-tax-id]').first()).toBeVisible()
  await capture(page, testInfo, 'entrega-endereco-guardado')
  await expectZoomedClear(page, testInfo, 'finalizar, entrega com endereço guardado')
})
