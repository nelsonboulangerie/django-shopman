import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { expect, test, type Page, type TestInfo } from '@playwright/test'
import { addReadyProductFromMenu, checkoutSigningInByCode, placePickupTodayWithPix } from './support/customer'
import { capture, newCustomerPhone, settled } from './support/stack'
import { auditTypographyInPage } from './support/typographyAudit.mjs'

// DIAGNÓSTICO DESCARTÁVEL (DEV-2026-267): mede o main antes da ficha. Nunca vai ao main.
const AXE = readFileSync(createRequire(import.meta.url).resolve('axe-core/axe.min.js'), 'utf8')

function log (testInfo: TestInfo, what: string, data: unknown): void {
  console.log(`DIAG267 ${testInfo.project.name} ${what} ${JSON.stringify(data)}`)
}

async function settle (page: Page): Promise<void> {
  await page.evaluate(async () => {
    await document.fonts.ready
    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))
  })
  await page.waitForFunction(() => document.getAnimations()
    .filter(a => a.effect?.getTiming().iterations !== Infinity)
    .every(a => a.playState !== 'running'), undefined, { timeout: 5_000 }).catch(() => undefined)
}

async function axe (page: Page, context: string | null, rules: string[]) {
  const loaded = await page.evaluate(() => typeof (window as Window & { axe?: unknown }).axe !== 'undefined')
  if (!loaded) await page.evaluate(AXE)
  return await page.evaluate(async ({ context, rules }) => {
    const a = (window as unknown as { axe: { run: (ctx: unknown, opts: object) => Promise<{ violations: Array<{ id: string, nodes: Array<{ target: unknown[], html: string, any: Array<{ message: string }> }> }> }> } }).axe
    const exclude = [['.fixed.pointer-events-none[aria-hidden="true"]']]
    const ctx = context ? { include: [[context]], exclude } : { exclude }
    const r = await a.run(ctx, { runOnly: { type: 'rule', values: rules }, resultTypes: ['violations'] })
    return r.violations.flatMap(v => v.nodes.map(n => ({ id: v.id, target: n.target.map(String).join(' '), html: n.html.slice(0, 160), msg: n.any.map(x => x.message).join(' | ').slice(0, 200) })))
  }, { context, rules })
}

/** Texto à vista com cara de decisivo (preço, disponibilidade) fora de [data-decisive]. */
async function unmarked (page: Page, scope: string) {
  return await page.evaluate((scope) => {
    const root = document.querySelector(scope) || document.body
    const out: string[] = []
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT)
    const re = /R\$\s?\d|esgot|últimas|indispon|não (está|estava)? ?disponíve|disponível a partir/i
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      const t = (n.textContent || '').trim()
      if (!t || !re.test(t)) continue
      const el = n.parentElement!
      const cs = getComputedStyle(el)
      const r = el.getBoundingClientRect()
      if (cs.visibility === 'hidden' || r.width < 1 || r.height < 1 || el.closest('[aria-hidden="true"], .sr-only')) continue
      if (el.closest('[data-decisive]')) continue
      out.push(`${t.slice(0, 50)} <${el.tagName.toLowerCase()} class="${(el.getAttribute('class') || '').slice(0, 60)}">`)
    }
    return [...new Set(out)].slice(0, 25)
  }, scope)
}

async function audit (page: Page, testInfo: TestInfo, name: string, scope: string, opts: { obscured?: boolean } = {}) {
  const widths = testInfo.project.name === 'cliente-375' ? [320, 375, 390] : [1366]
  const original = page.viewportSize()!
  const out: Record<string, unknown> = { unmarked: await unmarked(page, scope) }
  for (const width of widths) {
    await page.setViewportSize({ width, height: original.height })
    for (const scheme of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme: scheme })
      await settle(page)
      const n = await page.evaluate(auditTypographyInPage, {})
      out[`${width}-${scheme}`] = { measured: n.measured.length, findings: n.findings, exceptions: n.exceptions.map(e => e.exception) }
    }
    await page.emulateMedia({ colorScheme: 'light' })
    await page.evaluate(() => { document.documentElement.style.fontSize = '200%' })
    await settle(page)
    const z = await page.evaluate(auditTypographyInPage, { zoomed: true, obscured: Boolean(opts.obscured) })
    await page.evaluate(() => { document.documentElement.style.fontSize = '' })
    out[`${width}-200`] = { findings: z.findings, exceptions: z.exceptions.map(e => e.exception) }
  }
  await page.setViewportSize(original)
  await settle(page)
  log(testInfo, `audit:${name}`, out)
}

async function guarded (testInfo: TestInfo, name: string, fn: () => Promise<void>): Promise<void> {
  try { await fn() } catch (e) { log(testInfo, `erro:${name}`, String(e).slice(0, 600)) }
}

test('diag 267', async ({ page }, testInfo) => {
  test.setTimeout(600_000)
  await guarded(testInfo, 'busca', async () => {
    await page.goto('/')
    await settled(page)
    await page.getByRole('button', { name: 'Buscar no cardápio' }).first().click()
    const overlay = page.locator('[data-search-overlay][data-state="open"]')
    await expect(overlay).toHaveCSS('opacity', '1')
    await overlay.getByRole('searchbox', { name: 'Buscar no cardápio' }).pressSequentially('pão')
    await expect(overlay.locator('[data-search-results]').getByRole('link').first()).toBeVisible()
    await capture(page, testInfo, 'busca')
    await audit(page, testInfo, 'busca', '[data-search-overlay][data-state="open"]', { obscured: true })
  })

  await guarded(testInfo, 'cardapio-chave', async () => {
    await page.goto('/menu')
    await settled(page)
    const row = page.locator('[data-menu-available-only]')
    await expect(row).toBeVisible()
    const sw = row.getByRole('switch')
    const box = await sw.boundingBox()
    const rowBox = await row.boundingBox()
    const before = await sw.getAttribute('aria-checked')
    await row.getByText('Mostrar só disponíveis').click()
    await page.waitForTimeout(500)
    const after = await sw.getAttribute('aria-checked')
    log(testInfo, 'chave', { box, rowBox, before, afterClickOnText: after })
  })

  await guarded(testInfo, 'opcoes', async () => {
    await page.goto('/menu')
    await settled(page)
    const choose = page.getByRole('button', { name: /^Escolher/ }).first()
    log(testInfo, 'opcoes-nome', await choose.getAttribute('aria-label').catch(() => null))
    await choose.click()
    const sheet = page.locator('[role="dialog"]').last()
    await expect(sheet).toBeVisible()
    await settle(page)
    await capture(page, testInfo, 'opcoes')
    await audit(page, testInfo, 'opcoes', '[role="dialog"]', { obscured: true })
    await page.keyboard.press('Escape')
  })

  await guarded(testInfo, 'colecao', async () => {
    await page.goto('/colecao/folhados')
    await settled(page)
    await expect(page.getByRole('heading', { name: 'Folhados', level: 1 })).toBeVisible()
    log(testInfo, 'colecao-chave', await page.locator('[data-collection-available-only]').count())
    await audit(page, testInfo, 'colecao', 'main')
  })

  await guarded(testInfo, 'oferta', async () => {
    await page.goto('/oferta/semana-do-pao')
    await settled(page)
    await page.waitForTimeout(3000)
    await capture(page, testInfo, 'oferta')
    log(testInfo, 'oferta-texto', (await page.locator('main').innerText()).slice(0, 600))
    await audit(page, testInfo, 'oferta', 'main')
  })

  await addReadyProductFromMenu(page, testInfo, 'Croissant')
  await guarded(testInfo, 'sacola-axe', async () => {
    const widths = testInfo.project.name === 'cliente-375' ? [320, 375, 390] : [1366]
    for (const width of widths) {
      await page.setViewportSize({ width, height: 812 })
      await settle(page)
      log(testInfo, `sacola-axe-${width}`, await axe(page, null, ['label-content-name-mismatch', 'color-contrast', 'target-size']))
    }
  })

  await checkoutSigningInByCode(page, testInfo, { phone: newCustomerPhone(), name: 'Lúcia' })
  await guarded(testInfo, 'recibo', async () => {
    const open = page.locator('[data-checkout-open-receipt]').first()
    if (!(await open.isVisible().catch(() => false))) { log(testInfo, 'recibo', 'sem o toque do resumo'); return }
    await open.click()
    const sheet = page.locator('[role="dialog"]').last()
    await expect(sheet).toBeVisible()
    await settle(page)
    await capture(page, testInfo, 'recibo')
    await audit(page, testInfo, 'recibo', '[role="dialog"]', { obscured: true })
    await page.keyboard.press('Escape')
    await settle(page)
  })

  const ref = await placePickupTodayWithPix(page, testInfo)
  log(testInfo, 'pedido', ref)

  await guarded(testInfo, 'conta', async () => {
    await page.goto('/conta')
    await settled(page)
    await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
    await capture(page, testInfo, 'conta')
    log(testInfo, 'conta-fidelidade', await page.locator('[role="img"][aria-label*="selos"]').count())
    for (const scheme of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme: scheme })
      await settle(page)
      log(testInfo, `conta-axe-${scheme}`, await axe(page, null, ['color-contrast']))
    }
    await page.emulateMedia({ colorScheme: 'light' })
  })

  await guarded(testInfo, 'home-pedido', async () => {
    await page.goto('/')
    await settled(page)
    const banner = page.locator('[data-home-active-order]')
    await expect(banner).toBeVisible()
    await capture(page, testInfo, 'home-pedido')
    log(testInfo, 'home-banner-texto', await banner.innerText())
    for (const scheme of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme: scheme })
      await settle(page)
      log(testInfo, `home-axe-${scheme}`, await axe(page, '[data-home-active-order]', ['color-contrast']))
    }
    await page.emulateMedia({ colorScheme: 'light' })
    await audit(page, testInfo, 'home-pedido', '[data-home-active-order]')
  })

  for (const sub of ['enderecos', 'favoritos', 'preferencias', 'seguranca']) {
    await guarded(testInfo, sub, async () => {
      await page.goto(`/conta/${sub}`)
      await settled(page)
      await expect(page.getByRole('heading', { level: 1 })).toBeVisible()
      await capture(page, testInfo, sub)
      await audit(page, testInfo, sub, 'main')
    })
  }
})
