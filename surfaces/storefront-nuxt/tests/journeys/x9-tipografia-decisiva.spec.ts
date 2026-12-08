import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { expect, test, type Page, type TestInfo } from '@playwright/test'
import { addReadyProductFromMenu, checkoutSigningInByCode } from './support/customer'
import { capture, inboxMark, newCustomerPhone, readLoginCode, settled, stack, withInbox } from './support/stack'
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
// Cartão fidelidade com casas vazias (2 de 10 selos), que nenhuma outra jornada usa: CLI-004.
const WITH_STAMPS = { phone: '43994444444' }
// O axe-core da comparação A/B, para o X10 que a medida de tipografia não cobre (DEV-2026-267).
const AXE_SOURCE = readFileSync(createRequire(import.meta.url).resolve('axe-core/axe.min.js'), 'utf8')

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

/** Os alvos que o axe acusa numa regra, na página ou só dentro de `scope`. */
async function axeTargets (page: Page, rule: string, scope?: string): Promise<string[]> {
  if (!(await page.evaluate(() => 'axe' in window))) await page.evaluate(AXE_SOURCE)
  return await page.evaluate(async ({ rule, scope }) => {
    const axe = (window as unknown as { axe: { run: (context: unknown, options: object) => Promise<{ violations: Array<{ nodes: Array<{ target: unknown[] }> }> }> } }).axe
    const result = await axe.run(scope ? { include: [[scope]] } : document, { runOnly: { type: 'rule', values: [rule] }, resultTypes: ['violations'] })
    return result.violations.flatMap(v => v.nodes.map(n => n.target.map(String).join(' ')))
  }, { rule, scope })
}

/** #3581: a linha inteira é o rótulo da chave; o texto a muda e a margem vazia a devolve. */
async function expectRowTogglesSwitch (page: Page, route: string, row: string): Promise<void> {
  const line = page.locator(row)
  await expect(line, `${route}: a chave Mostrar só disponíveis à vista`).toBeVisible()
  const toggle = line.getByRole('switch', { name: 'Mostrar só disponíveis' })
  const before = (await toggle.getAttribute('aria-checked'))!
  const box = (await line.boundingBox())!
  expect.soft(Math.min(box.width, box.height), `${route}: a linha que aciona a chave tem pelo menos 24 px`).toBeGreaterThanOrEqual(24)
  await line.getByText('Mostrar só disponíveis', { exact: true }).click()
  await expect.soft(toggle, `${route}: o toque no texto muda a chave`).not.toHaveAttribute('aria-checked', before, { timeout: 5_000 })
  const changed = (await toggle.getAttribute('aria-checked'))!
  await line.click({ position: { x: box.width / 2, y: 4 } })
  await expect.soft(toggle, `${route}: o toque na margem vazia da linha muda a chave`).not.toHaveAttribute('aria-checked', changed, { timeout: 5_000 })
  if ((await toggle.getAttribute('aria-checked')) !== before) await toggle.click()
  await expect(toggle, `${route}: a chave volta como estava`).toHaveAttribute('aria-checked', before)
}

/** #3500: o texto com cara de decisivo (preço, disponibilidade) à vista dentro de `scope` e
 *  fora de um `[data-decisive]` não entra na medida do X9; aqui ele aparece. */
async function expectMarked (page: Page, route: string, scope: string): Promise<void> {
  const unmarked = await page.evaluate((scope) => {
    const root = document.querySelector(scope) ?? document.body
    const looksDecisive = /R\$\s?\d|esgot|últimas|indispon|não (est\S* )?disponíve|disponível a partir|lista de espera/i
    const found = new Set<string>()
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT)
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      const text = (node.textContent ?? '').trim()
      const element = node.parentElement
      if (!element || !looksDecisive.test(text) || element.closest('[data-decisive], [aria-hidden="true"], .sr-only')) continue
      const box = element.getBoundingClientRect()
      if (getComputedStyle(element).visibility === 'hidden' || box.width < 1 || box.height < 1) continue
      found.add(text.slice(0, 60))
    }
    return [...found]
  }, scope)
  expect.soft(unmarked, `${route}: preço ou disponibilidade à vista sem [data-decisive]`).toEqual([])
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
      // (3,73:1 com letra branca), mantido por decisão do dono até o âmbar escurecer (#3523);
      // e, só no escuro, o aviso do pedido na home: a letra creme no Brass escuro da marca dá
      // 4,02:1, e a cor é da paleta escura (#3501).
      const declared = colorScheme === 'dark' ? ['ambar-da-marca-3523', 'brass-escuro-3501'] : ['ambar-da-marca-3523']
      expect(normal.exceptions.map(e => e.exception).filter(e => !declared.includes(e)), `${route} a ${width} px: exceção de contraste não declarada`).toEqual([])
      if (normal.exceptions.length) testInfo.annotations.push({ type: 'exceção de contraste (#3523, #3501)', description: `${route} ${width} px ${colorScheme}: ${[...new Set(normal.exceptions.map(e => `${e.text} ${e.contrast}:1`))].join(', ')}` })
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
    await expectRowTogglesSwitch(page, 'cardápio', '[data-menu-available-only]')
    // A coleção dos rústicos tem o Fendu, o esgotado do seed: lá a mesma chave aparece.
    await page.goto('/colecao/rusticos')
    await settled(page)
    await expectRowTogglesSwitch(page, 'coleção', '[data-collection-available-only]')

    await page.goto('/menu')
    await settled(page)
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
    // #3610: o nome falado contém o texto à vista (WCAG 2.5.3), em toda largura.
    const beforeBag = page.viewportSize()!
    for (const width of widthsOf(testInfo)) {
      await page.setViewportSize({ width, height: beforeBag.height })
      await layoutSettled(page)
      expect.soft(await axeTargets(page, 'label-content-name-mismatch'), `sacola a ${width} px: nome acessível sem o texto à vista`).toEqual([])
    }
    await page.setViewportSize(beforeBag)
    await layoutSettled(page)
    await checkoutSigningInByCode(page, testInfo, { phone: newCustomerPhone(), name: 'Lúcia' })
    await expectReadable(page, testInfo, 'finalizar', { decisive: true })
    // #3500: a folha "Seu pedido" só existe abaixo de lg. Abre pelo total, com o foco fora do
    // campo (com o teclado aberto o cartão da base esconde o toque).
    if (testInfo.project.name === 'cliente-375') {
      await page.locator('h1').first().click()
      const openReceipt = page.locator('[data-checkout-open-receipt]').first()
      await expect(openReceipt).toBeVisible()
      await openReceipt.click()
      const receipt = page.getByRole('dialog', { name: 'Seu pedido' })
      await expect(receipt).toBeVisible()
      await layoutSettled(page)
      await capture(page, testInfo, 'seu-pedido')
      await expectMarked(page, 'folha Seu pedido', '[role="dialog"]')
      await expectZoomedClear(page, testInfo, 'folha Seu pedido', { obscured: true })
      await expectReadable(page, testInfo, 'folha Seu pedido', { decisive: true })
      await page.keyboard.press('Escape')
      await expect(receipt).toBeHidden()
    }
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
    await expectMarked(page, 'revisão do pedido', '[role="dialog"]')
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
    // #3579 e #3611: o aviso do pedido, numa linha a 100 %, quebrado a 200 %, e a pílula com AA.
    await page.goto('/')
    await settled(page)
    const activeOrder = page.locator('[data-home-active-order]')
    await expect(activeOrder).toBeVisible()
    await capture(page, testInfo, 'home-pedido-em-andamento')
    // A pílula se acha pelo texto, que o `main` também tem: a vermelha mede, não tropeça.
    const stateLine = activeOrder.locator('[data-decisive="state"]')
    const track = activeOrder.getByText('Acompanhar', { exact: true })
    const original = page.viewportSize()!
    for (const width of widthsOf(testInfo)) {
      await page.setViewportSize({ width, height: original.height })
      await layoutSettled(page)
      const state = (await stateLine.boundingBox())!
      const pill = (await track.boundingBox())!
      expect.soft(pill.y < state.y + state.height && state.y < pill.y + pill.height, `home a ${width} px: "Acompanhar" na linha do estado`).toBe(true)
      if (testInfo.project.name !== 'cliente-375') continue
      await page.evaluate(() => { document.documentElement.style.fontSize = '200%' })
      await layoutSettled(page)
      const zoomedState = await stateLine.boundingBox()
      const zoomedPill = await track.boundingBox()
      await page.evaluate(() => { document.documentElement.style.fontSize = '' })
      expect.soft(Boolean(zoomedState?.height && zoomedPill && zoomedPill.y >= zoomedState.y + zoomedState.height - 1), `home a ${width} px com a fonte a 200 %: "Acompanhar" abaixo do estado`).toBe(true)
    }
    await page.setViewportSize(original)
    // O axe no aviso, só o que cai na pílula: o estado no escuro é a exceção declarada (#3501).
    for (const colorScheme of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme })
      await layoutSettled(page)
      const targets = await axeTargets(page, 'color-contrast', '[data-home-active-order]')
      const onPill = await page.evaluate(selectors => selectors.filter(selector => document.querySelector(selector)?.textContent?.includes('Acompanhar')), targets)
      expect.soft(onPill, `a pílula Acompanhar no tema ${colorScheme}`).toEqual([])
    }
    await page.emulateMedia({ colorScheme: 'light' })
    await expectZoomedClear(page, testInfo, 'home com pedido em andamento', { obscured: true })
    await expectReadable(page, testInfo, 'home com pedido em andamento', { decisive: true })
  })
})

// #3500 (DEV-2026-267): as telas que a varredura do OC-30 deixou de fora, sem entrar. A
// oferta vem por último: ela põe os itens na sacola.
test('X9 e X11: a busca, as escolhas, a coleção e a oferta', async ({ page }, testInfo) => {
  await page.goto('/')
  await settled(page)
  await page.getByRole('button', { name: 'Buscar no cardápio' }).first().click()
  const searchOpen = '[data-search-overlay][data-state="open"]'
  const search = page.locator(searchOpen)
  await expect(search).toHaveCSS('opacity', '1')
  await search.getByRole('searchbox', { name: 'Buscar no cardápio' }).pressSequentially('pão')
  await expect(search.locator('[data-search-results]').getByRole('link').first()).toBeVisible()
  await capture(page, testInfo, 'busca')
  await expectMarked(page, 'busca', searchOpen)
  await expectReadable(page, testInfo, 'busca', { decisive: true })

  await page.goto('/menu')
  await settled(page)
  await page.getByRole('button', { name: /^Escolher/ }).first().click()
  const options = page.getByRole('dialog')
  await expect(options).toBeVisible()
  await layoutSettled(page)
  await capture(page, testInfo, 'escolhas')
  await expectMarked(page, 'folha das escolhas', '[role="dialog"]')
  await expectReadable(page, testInfo, 'folha das escolhas', { decisive: true })
  await page.keyboard.press('Escape')
  await expect(options).toBeHidden()

  await page.goto('/colecao/folhados')
  await settled(page)
  await expect(page.getByRole('heading', { name: 'Folhados', level: 1 })).toBeVisible()
  await expectMarked(page, 'coleção', 'main')
  await expectReadable(page, testInfo, 'coleção', { decisive: true })

  await page.goto('/oferta/semana-do-pao')
  await settled(page)
  await expect(page.locator('main [aria-busy="true"]')).toHaveCount(0, { timeout: 30_000 })
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
  await capture(page, testInfo, 'oferta')
  await expectMarked(page, 'oferta', 'main')
  await expectReadable(page, testInfo, 'oferta', { decisive: true })
})

// #3500 (DEV-2026-267): as subpáginas da conta, com uma cliente nova. Ela não tem o que
// decidir ali (decisive: false); a medida cobra o que aparecer.
test('X9 e X11: as subpáginas da conta', async ({ page }, testInfo) => {
  await page.goto('/entrar')
  await settled(page)
  await page.getByRole('button', { name: 'Prefere receber um código por SMS?' }).click()
  const phone = page.getByRole('textbox', { name: 'Telefone', exact: true })
  await phone.click()
  await phone.pressSequentially(newCustomerPhone())
  const code = await withInbox(async () => {
    const mark = inboxMark()
    await page.getByRole('button', { name: 'Receber por SMS' }).click()
    return await readLoginCode(mark)
  })
  await page.getByRole('textbox', { name: 'Dígito 1 de 6' }).click()
  await page.keyboard.type(code)
  // Cliente nova: a loja pergunta como chamar, ainda no /entrar.
  const name = page.getByRole('textbox', { name: 'Nome', exact: true })
  await expect(name).toBeVisible()
  await name.pressSequentially('Lúcia')
  await page.getByRole('button', { name: 'Continuar', exact: true }).click()
  await expect(page).not.toHaveURL(/\/entrar/)
  for (const [path, route] of [['enderecos', 'endereços'], ['favoritos', 'favoritos'], ['preferencias', 'preferências'], ['seguranca', 'segurança']]) {
    await page.goto(`/conta/${path}`)
    await settled(page)
    await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
    await capture(page, testInfo, `conta-${path}`)
    await expectMarked(page, route, 'main')
    await expectReadable(page, testInfo, route, { decisive: false })
  }
})

// #3500 (DEV-2026-267): a folha do substituto só sobe com a recusa de estoque. Como a J3
// (j3-loja-viva.spec.ts): com o aviso da vitrine derrubado, outra cliente leva as últimas
// unidades do Melonpan e esta toca em Adicionar na página que ainda as oferece. No fim, as
// unidades voltam à vitrine, e a J3 segue achando o produto como o seed o deixou.
const LAST_UNITS = { name: 'Melonpan', path: '/produto/MELON', units: 2 }

test('X9 e X11: a folha do substituto', async ({ page, browser }, testInfo) => {
  await page.route('**/sse/loja', route => route.abort())
  const otherContext = await browser.newContext({ baseURL: stack.store, viewport: { width: 1366, height: 768 }, locale: 'pt-BR', timezoneId: 'America/Sao_Paulo' })
  const other = await otherContext.newPage()
  const add = (p: Page) => p.getByRole('button', { name: 'Adicionar', exact: true }).first()
  const bagAnswered = (p: Page) => p.waitForResponse(r => /\/cart\//.test(r.url()) && r.request().method() !== 'GET' && r.ok())
  const putBack = async (p: Page) => {
    try {
      await p.goto('/sacola')
      await settled(p)
      const trash = p.getByRole('button', { name: `Remover ${LAST_UNITS.name}`, exact: true }).first()
      if (await trash.count()) await trash.click({ timeout: 5_000 })
      await expect(p.getByRole('group', { name: `Quantidade de ${LAST_UNITS.name}` })).toHaveCount(0)
    } catch {
      // A pilha caiu ou a página não abriu: o relatório já diz o que houve.
    }
  }
  try {
    await page.goto(LAST_UNITS.path)
    await settled(page)
    await expect(add(page)).toBeVisible()

    await other.goto(LAST_UNITS.path)
    await settled(other)
    let answered = bagAnswered(other)
    await add(other).click()
    await answered
    const quantity = other.getByRole('group', { name: `Quantidade de ${LAST_UNITS.name}` }).first()
    for (let units = 2; units <= LAST_UNITS.units; units += 1) {
      answered = bagAnswered(other)
      await quantity.getByRole('button', { name: `Aumentar ${LAST_UNITS.name}` }).click()
      await answered
      await expect(quantity).toContainText(String(units))
    }

    await add(page).click()
    const sheet = page.getByRole('dialog').filter({ hasText: 'Não está disponível agora.' })
    await expect(sheet).toBeVisible()
    await layoutSettled(page)
    await capture(page, testInfo, 'substituto')
    await expectMarked(page, 'folha do substituto', '[role="dialog"]')
    await expectZoomedClear(page, testInfo, 'folha do substituto', { obscured: true })
    await expectReadable(page, testInfo, 'folha do substituto', { decisive: true })
    await page.keyboard.press('Escape')
    await expect(sheet).toBeHidden()
  } finally {
    await putBack(other)
    await putBack(page)
    await otherContext.close()
  }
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

// #3612 (DEV-2026-267): as casas vazias do cartão têm AA nos dois temas (só no celular).
test('X10: as casas vazias do cartão fidelidade se leem na conta', async ({ page }, testInfo) => {
  test.skip(testInfo.project.name !== 'cliente-375', 'o contraste não muda com a largura')
  await page.goto('/entrar')
  await settled(page)
  await page.getByRole('button', { name: 'Prefere receber um código por SMS?' }).click()
  const phone = page.getByRole('textbox', { name: 'Telefone', exact: true })
  await phone.click()
  await phone.pressSequentially(WITH_STAMPS.phone)
  const code = await withInbox(async () => {
    const mark = inboxMark()
    await page.getByRole('button', { name: 'Receber por SMS' }).click()
    return await readLoginCode(mark)
  })
  await page.getByRole('textbox', { name: 'Dígito 1 de 6' }).click()
  await page.keyboard.type(code)
  await expect(page).not.toHaveURL(/\/entrar/)
  await page.goto('/conta')
  await settled(page)
  const stamps = '[role="img"][aria-label$=" selos"]'
  await expect(page.locator(stamps)).toBeVisible()
  await capture(page, testInfo, 'cartao-fidelidade')
  for (const colorScheme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme })
    await layoutSettled(page)
    expect.soft(await axeTargets(page, 'color-contrast', stamps), `cartão fidelidade no tema ${colorScheme}`).toEqual([])
  }
})
