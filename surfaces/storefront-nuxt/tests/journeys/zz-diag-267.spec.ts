import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { expect, test, type Page, type TestInfo } from '@playwright/test'
import { addReadyProductFromMenu, checkoutSigningInByCode, placePickupTodayWithPix } from './support/customer'
import { capture, inboxMark, newCustomerPhone, readLoginCode, settled, withInbox } from './support/stack'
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

test('diag 267 c', async ({ page }, testInfo) => {
  test.setTimeout(600_000)
  for (const name of ['Tabatière', 'Melonpan', 'Madeleine', 'Fendu']) {
    await guarded(testInfo, `substituto-${name}`, async () => {
      await page.goto('/menu')
      await settled(page)
      const link = page.getByRole('link', { name: new RegExp(name) }).first()
      log(testInfo, `substituto-${name}-link`, await link.count())
      await link.click()
      await expect(page).toHaveURL(/\/produto\//)
      await settled(page)
      const buttons = await page.getByRole('button').evaluateAll(els => els.filter(e => (e as HTMLElement).offsetParent).map(e => (e.getAttribute('aria-label') || e.textContent || '').trim().slice(0, 50)).filter(Boolean).slice(0, 30))
      log(testInfo, `substituto-${name}-botoes`, buttons)
      const add = page.getByRole('button', { name: /^(Adicionar|Reservar|Encomendar)/ }).first()
      if (await add.count()) {
        for (let i = 0; i < 4; i++) {
          await add.click().catch(() => undefined)
          await page.waitForTimeout(800)
          const plus = page.getByRole('button', { name: /^Aumentar/ }).first()
          if (await plus.isVisible().catch(() => false) && await plus.isEnabled().catch(() => false)) await plus.click().catch(() => undefined)
          await page.waitForTimeout(800)
          if (await page.locator('[data-substitute-sheet]').isVisible().catch(() => false)) break
        }
      }
      const sheet = page.locator('[data-substitute-sheet]')
      const shown = await sheet.isVisible().catch(() => false)
      log(testInfo, `substituto-${name}-folha`, shown)
      if (shown) {
        await capture(page, testInfo, `substituto-${name}`)
        log(testInfo, `substituto-${name}-texto`, (await sheet.innerText()).slice(0, 400))
        await audit(page, testInfo, `substituto-${name}`, '[data-substitute-sheet]', { obscured: true })
        await page.keyboard.press('Escape')
      }
    })
  }

  await guarded(testInfo, 'recibo', async () => {
    await addReadyProductFromMenu(page, testInfo, 'Croissant')
    await checkoutSigningInByCode(page, testInfo, { phone: newCustomerPhone(), name: 'Lúcia' })
    await page.locator('h1').first().click().catch(() => undefined)
    await page.keyboard.press('Escape').catch(() => undefined)
    await page.waitForTimeout(800)
    const open = page.locator('[data-checkout-open-receipt]').first()
    log(testInfo, 'recibo-visivel', { count: await open.count(), visible: await open.isVisible().catch(() => false), dock: await page.locator('[data-checkout-action-card]').isVisible().catch(() => false) })
    if (!(await open.isVisible().catch(() => false))) return
    await open.click()
    const sheet = page.locator('[role="dialog"]').last()
    await expect(sheet).toBeVisible()
    await settle(page)
    await capture(page, testInfo, 'recibo')
    log(testInfo, 'recibo-titulo', (await sheet.innerText()).slice(0, 200))
    await audit(page, testInfo, 'recibo', '[role="dialog"]', { obscured: true })
    await page.keyboard.press('Escape')
  })

  await guarded(testInfo, 'cli004', async () => {
    if (testInfo.project.name !== 'cliente-375') return
    await page.context().clearCookies()
    await page.goto('/entrar')
    await settled(page)
    await page.getByRole('button', { name: 'Prefere receber um código por SMS?' }).click()
    const phone = page.getByRole('textbox', { name: 'Telefone', exact: true })
    await phone.click()
    await phone.pressSequentially('43994444444')
    const code = await withInbox(async () => {
      const mark = inboxMark()
      await page.getByRole('button', { name: 'Receber por SMS' }).click()
      return await readLoginCode(mark)
    })
    await page.getByRole('textbox', { name: 'Dígito 1 de 6' }).click()
    await page.keyboard.type(code)
    await expect(page).not.toHaveURL(/\/entrar/)
    log(testInfo, 'cli004-url', page.url())
    await page.goto('/conta')
    await settled(page)
    const stamps = page.locator('[role="img"][aria-label$=" selos"]')
    log(testInfo, 'cli004-selos', { count: await stamps.count(), label: await stamps.getAttribute('aria-label').catch(() => null) })
    await capture(page, testInfo, 'cli004-conta')
    for (const scheme of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme: scheme })
      await settle(page)
      log(testInfo, `cli004-axe-${scheme}`, await axe(page, '[role="img"][aria-label$=" selos"]', ['color-contrast']))
    }
  })
})
