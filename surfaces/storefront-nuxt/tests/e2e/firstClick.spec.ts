import { test, expect, type Request } from '@playwright/test'

// O primeiro clique do produto num navegador limpo (recomendação 7 do relatório
// docs/reports/go-live-acceleration-20260929/04-bug-segundo-clique.md). Antes, o
// mock plantava `csrftoken` em toda resposta e o e2e nunca via o clique 1 sem
// cookie. A leitura comum abaixo prova o estado limpo; o PUT prova que o BFF
// semeia a sessão sem o cliente inventar token.
const SKU = 'CROISSANT-CONTRATO'
const PUT_PATH = `/api/v1/cart/skus/${SKU}/`

test('o primeiro clique chega sem csrftoken e o BFF semeia a sessão', async ({ page, context }) => {
  const puts: Request[] = []
  page.on('request', (request) => {
    if (new URL(request.url()).pathname === PUT_PATH && request.method() === 'PUT') puts.push(request)
  })

  await page.goto(`/produto/${SKU}`)
  await expect(page.getByRole('heading', { name: 'Croissant do Contrato' })).toBeVisible()

  // Um navegador limpo de verdade: nada do SSR fica para trás.
  await context.clearCookies()
  await page.evaluate(async () => {
    await fetch('/api/v1/storefront/cart/', { credentials: 'include' })
  })
  expect((await context.cookies()).find(cookie => cookie.name === 'csrftoken')).toBeUndefined()

  await page.getByRole('button', { name: 'Adicionar' }).first().click()

  await expect.poll(() => puts.length).toBe(1)
  expect(puts[0]!.headers()['x-csrftoken']).toBeUndefined()

  await expect.poll(async () => {
    return (await context.cookies()).find(cookie => cookie.name === 'csrftoken')?.value
  }).toBe('e2e-mock')

  await expect(page.getByRole('group', { name: 'Quantidade de Croissant do Contrato' }).first()).toBeVisible()
})
