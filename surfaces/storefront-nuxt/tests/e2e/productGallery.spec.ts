import { createRequire } from 'node:module'
import { readFileSync, writeFileSync } from 'node:fs'
import { expect, test } from '@playwright/test'

// #5014 (origem #3580): no navegador, com a loja compilada, o axe não acusa
// `scrollable-region-focusable` nem `target-size` na galeria do produto. O teste de
// componente (tests/pages/productGallery.test.ts) prende a estrutura (tabindex, papel,
// nome, alvo de 24 px); aqui o axe-core roda de verdade sobre a página renderizada, no
// celular e no computador, e o resultado sai em `audit.json` no artefato do job.
//
// A galeria só existe com mais de uma foto: o mock serve o produto com três
// (`CROISSANT-GALERIA`). O service worker fica de fora: a medida é da página.
const SKU = 'CROISSANT-GALERIA'
const RULES = ['scrollable-region-focusable', 'target-size'] as const
const PANEL = '.shop-pdp-media-panel'
const AXE_SOURCE = readFileSync(createRequire(import.meta.url).resolve('axe-core/axe.min.js'), 'utf8')

type AxeEntry = { id: string, nodes: Array<{ target: unknown[], failureSummary?: string }> }
type AxeResult = { violations: AxeEntry[], passes: AxeEntry[], incomplete: AxeEntry[], inapplicable: AxeEntry[] }

test.use({ serviceWorkers: 'block' })

for (const viewport of [{ width: 375, height: 812 }, { width: 1366, height: 768 }] as const) {
  test.describe(`${viewport.width} px`, () => {
    test.use({ viewport })

    test('o axe não acusa a faixa de fotos nem os pontos da galeria', async ({ page }, testInfo) => {
      await page.goto(`/produto/${SKU}`)
      const strip = page.locator('[data-pdp-gallery]')
      await expect(strip).toBeVisible()
      await page.waitForLoadState('networkidle')

      const geometry = await strip.evaluate(el => ({ scroll: el.scrollWidth, client: el.clientWidth }))
      const dots = await page.getByRole('button', { name: /^Ir para a foto \d$/ }).count()

      await page.addScriptTag({ content: AXE_SOURCE })
      const result = await page.evaluate(async ({ panel, rules }) => {
        const axe = (window as unknown as { axe: { run: (context: object, options: object) => Promise<AxeResult> } }).axe
        return await axe.run({ include: [panel] }, { runOnly: { type: 'rule', values: [...rules] } })
      }, { panel: PANEL, rules: RULES })

      const summary = (entries: AxeEntry[]) => entries.map(entry => ({
        rule: entry.id,
        nodes: entry.nodes.map(node => ({ target: node.target, failure: node.failureSummary ?? null }))
      }))
      const audit = {
        issue: '#5014',
        sku: SKU,
        viewport,
        scope: PANEL,
        rules: RULES,
        strip: geometry,
        dots,
        violations: summary(result.violations),
        incomplete: summary(result.incomplete),
        passes: summary(result.passes),
        inapplicable: result.inapplicable.map(entry => entry.id)
      }
      const auditPath = testInfo.outputPath('audit.json')
      writeFileSync(auditPath, JSON.stringify(audit, null, 2))
      await testInfo.attach('audit.json', { path: auditPath, contentType: 'application/json' })
      await page.locator(PANEL).screenshot({ path: testInfo.outputPath(`galeria-${viewport.width}.png`) })

      // As asserções vêm depois do audit.json e da captura: a evidência sai também quando reprova.
      // A trava só vale com a faixa rolável de verdade e os três pontos na tela.
      expect(geometry.scroll, 'a faixa de fotos rola na horizontal').toBeGreaterThan(geometry.client)
      expect(dots, 'um ponto por foto').toBe(3)
      expect(audit.violations, 'regra do axe violada na galeria do produto').toEqual([])
      expect(audit.incomplete, 'regra do axe sem veredito na galeria do produto').toEqual([])
      // As duas regras mediram a galeria: regra que não se aplica não prova nada.
      expect(audit.passes.map(entry => entry.rule).sort()).toEqual([...RULES])
    })
  })
}
