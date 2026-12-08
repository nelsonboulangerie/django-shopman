import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { expect, test } from '@playwright/test'

// Aceite pendente da DEV-2026-262, tarefa 2 (#3590): com `shop-action-dock--folded` o cartão
// some da vista (visibility hidden) mas segue fixo e com altura, e a reserva da página encolhe.
// O CSS é o do repositório, cru, num <style>: o Chromium aplica as regras do cartão e da reserva.

const css = readFileSync(resolve(process.cwd(), 'app/assets/css/tailwind.css'), 'utf8')

const PAGE = `<!doctype html><html lang="pt-BR"><head><style>${css}</style></head><body style="margin:0">
  <main class="shop-dock-reserve" id="reserva">
    <p>Conteúdo da página do produto.</p>
    <div style="height:1500px"></div>
    <div class="shop-action-dock" id="cartao">
      <p>Croissant</p>
      <p>R$ 9,00</p>
      <button type="button">Adicionar</button>
    </div>
  </main>
</body></html>`

async function medir (page: import('@playwright/test').Page) {
  return page.evaluate(() => {
    const cartao = document.getElementById('cartao')!
    const cs = getComputedStyle(cartao)
    return {
      visibility: cs.visibility,
      position: cs.position,
      altura: cartao.offsetHeight,
      reserva: getComputedStyle(document.getElementById('reserva')!).paddingBottom
    }
  })
}

test('X11 (#3590): no celular o cartão dobrado fica fixo, medido e invisível; a reserva encolhe', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 })
  await page.setContent(PAGE)

  await page.evaluate(() => document.getElementById('cartao')!.classList.add('shop-action-dock--folded'))
  const dobrado = await medir(page)
  expect(dobrado.visibility, 'o cartão dobrado sai da vista').toBe('hidden')
  expect(dobrado.position).toBe('fixed')
  expect(dobrado.altura, 'a medida segue lendo a altura').toBeGreaterThan(0)
  expect(dobrado.reserva).toBe('96px')

  await page.evaluate(() => document.getElementById('cartao')!.classList.remove('shop-action-dock--folded'))
  const solto = await medir(page)
  expect(solto.visibility).toBe('visible')
  expect(solto.position).toBe('fixed')
  expect(solto.reserva).toBe('224px')
})

test('X11 (#3590): a 1366 px a regra do cartão dobrado não vale', async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 })
  await page.setContent(PAGE)
  await page.evaluate(() => document.getElementById('cartao')!.classList.add('shop-action-dock--folded'))
  expect((await medir(page)).visibility).toBe('visible')
})
