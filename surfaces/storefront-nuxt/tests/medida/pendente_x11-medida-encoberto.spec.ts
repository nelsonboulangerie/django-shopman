import { expect, test } from '@playwright/test'
import { auditTypographyInPage } from '../journeys/support/typographyAudit.mjs'

// Aceite pendente da DEV-2026-262, tarefa 3 (#3607): a medida de encoberto pergunta quem está
// PINTADO no ponto. O botão desligado (pointer-events: none, por classe ou em linha) por cima
// da foto não é achado; o coberto de verdade por outra camada segue sendo, ligado ou desligado.
// E a medida devolve o estilo em linha de cada botão como o encontrou.

const PAGE = `<!doctype html><html lang="pt-BR"><head><style>
  .desligado:disabled { pointer-events: none; }
</style></head><body style="margin:0">
  <div style="position:relative;margin:20px;width:600px;height:300px">
    <img alt="" style="display:block;width:600px;height:300px;background:#ccc"
         src="data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7">
    <button id="anterior" class="desligado" type="button" disabled style="position:absolute;z-index:10;top:134px;left:8px;width:200px;height:40px">Foto anterior</button>
    <button id="proxima" type="button" disabled style="position:absolute;z-index:10;top:134px;right:8px;width:200px;height:40px;pointer-events:none !important">Próxima foto</button>
  </div>
  <div style="margin:40px 40px 40px 800px;width:420px">
    <button id="ligado" type="button" style="width:200px;height:40px">Coberto ligado</button>
    <button id="desligado" type="button" disabled style="width:200px;height:40px;pointer-events:none;opacity:.5">Coberto desligado</button>
  </div>
  <div style="position:fixed;top:0;bottom:0;left:700px;right:0;background:#fff;z-index:50"></div>
  <div style="height:2000px"></div>
</body></html>`

test('X11 (#3607): encoberto é quem está pintado no ponto, e o estilo em linha volta como estava', async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 })
  await page.setContent(PAGE)
  await page.evaluate(() => { document.documentElement.style.fontSize = '200%' })
  const ids = ['anterior', 'proxima', 'ligado', 'desligado']
  const cssText = () => page.evaluate(
    names => names.map(n => document.getElementById(n)!.style.cssText), ids)
  const before = await cssText()

  const audit = await page.evaluate(auditTypographyInPage, { zoomed: true, obscured: true })
  const covered = audit.findings.filter(f => f.rule === 'encoberto com fonte 200 %').map(f => f.text)

  expect(covered, 'o desligado por classe sobre a foto está pintado, não encoberto').not.toContain('Foto anterior')
  expect(covered, 'o desligado em linha sobre a foto está pintado, não encoberto').not.toContain('Próxima foto')
  expect(covered, 'o botão ligado debaixo da camada fixa').toContain('Coberto ligado')
  expect(covered, 'o botão desligado debaixo da camada fixa').toContain('Coberto desligado')
  expect(await cssText(), 'o estilo em linha de cada botão é o de antes').toEqual(before)
})
