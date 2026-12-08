import { expect, test } from '@playwright/test'
import { auditTypographyInPage } from '../journeys/support/typographyAudit.mjs'

// X11 (#3568): com a fonte a 200 %, o controle que outra camada cobre de verdade é achado
// "encoberto", ligado ou desligado. A régua da comparação A/B vale pelo que ela acusa; este é o
// caso que ela tem de seguir acusando quando alguém mexer na medida (a #3607 mexe).

const PAGE = `<!doctype html><html lang="pt-BR"><body style="margin:0">
  <div style="margin:40px 40px 40px 800px;width:420px">
    <button type="button" style="width:200px;height:40px">Coberto ligado</button>
    <button type="button" disabled style="width:200px;height:40px;pointer-events:none !important;opacity:.5">Coberto desligado</button>
  </div>
  <div style="position:fixed;top:0;bottom:0;left:700px;right:0;background:#fff;z-index:50"></div>
  <div style="height:2000px"></div>
</body></html>`

test('X11: o controle coberto de verdade por outra camada é encoberto, ligado ou desligado', async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 })
  await page.setContent(PAGE)
  await page.evaluate(() => { document.documentElement.style.fontSize = '200%' })
  const audit = await page.evaluate(auditTypographyInPage, { zoomed: true, obscured: true })
  const covered = audit.findings.filter(f => f.rule === 'encoberto com fonte 200 %').map(f => f.text)

  expect(covered, 'o botão ligado debaixo da camada fixa').toContain('Coberto ligado')
  expect(covered, 'o botão desligado debaixo da camada fixa').toContain('Coberto desligado')
})
