// Mock backend mínimo p/ os e2e: responde rápido a qualquer /api/* com JSON vazio,
// para o BFF/SSR do Nuxt não pendurar nem estourar. Não simula dados de negócio —
// os e2e daqui cobrem comportamentos do app independentes de backend (shell
// degradado, guard de conta, banner offline, 404), mais o primeiro clique do
// produto. Fluxos com dados ricos (menu→carrinho→checkout) rodam contra o Django
// real (reviewer local).
import { readFileSync } from 'node:fs'
import { createServer } from 'node:http'

const port = Number(process.env.MOCK_PORT || 8799)
const product = JSON.parse(readFileSync(
  new URL('../../../../contracts/projections/storefront_product_detail.json', import.meta.url),
  'utf8'
))
const SKU = product.sku

// O mesmo produto com três fotos (#5014): a galeria só existe com mais de uma foto, e o
// `productGallery.spec.ts` roda o axe nela. As fotos são arquivos do próprio build.
const GALLERY_SKU = 'CROISSANT-GALERIA'
const galleryProduct = {
  ...product,
  sku: GALLERY_SKU,
  image_url: '/pwa/pwa-512x512.png',
  gallery: ['/pwa/maskable-512x512.png', '/pwa/monochrome-512x512.png']
}

function cartWith (qty) {
  const unit = product.quote.final_unit_price_q
  const subtotal = unit * qty
  return {
    items: qty > 0
      ? [{
          line_id: `line-${SKU}`,
          sku: SKU,
          name: product.name,
          qty,
          unit_price_q: unit,
          total_price_q: subtotal,
          price_display: `R$ ${(unit / 100).toFixed(2).replace('.', ',')}`,
          image_url: null,
          discount_label: null,
          promo_price_display: null,
          line_total_display: `R$ ${(subtotal / 100).toFixed(2).replace('.', ',')}`,
          line_total_struck_display: null,
          list_price_q: unit,
          is_available: true,
          availability_warning: null,
          available_qty: product.available_qty,
          is_notifiable: false,
          is_notify_subscribed: false,
          is_made_to_order: false,
          made_to_order_label: '',
          is_awaiting_confirmation: false,
          is_ready_for_confirmation: false,
          confirmation_deadline_iso: null,
          confirmation_deadline_display: null,
          planned_for_date: null
        }]
      : [],
    items_count: qty,
    is_empty: qty === 0,
    subtotal_q: subtotal,
    subtotal_display: `R$ ${(subtotal / 100).toFixed(2).replace('.', ',')}`
  }
}

// A semente de CSRF é do BFF, não do mock. O navegador de e2e começa limpo, e é
// o BFF que pede a semente (`GET /api/v1/storefront/cart/` com
// `x-shopman-session-seed`) antes da primeira escrita. A resposta planta token e
// sessão, como o `ensure_csrf_cookie` + `SessionMiddleware` do Django. Sem isso,
// todo e2e nascia com o cookie que o primeiro clique de um navegador limpo ainda
// não tem (docs/reports/go-live-acceleration-20260929/04-bug-segundo-clique.md).
const server = createServer(async (req, res) => {
  const path = (req.url || '/').split('?')[0]
  res.setHeader('content-type', 'application/json')

  if (req.headers['x-shopman-session-seed']) {
    res.setHeader('set-cookie', [
      'csrftoken=e2e-mock; Path=/',
      'sessionid=e2e-mock; Path=/; HttpOnly; SameSite=Lax'
    ])
  }

  const productMatch = path.match(/^\/api\/v1\/storefront\/(?:public\/)?products\/([^/]+)\/$/)
  const skuMatch = path.match(/^\/api\/v1\/cart\/skus\/([^/]+)\/$/)
  const railMatch = path.match(/^\/api\/v1\/storefront\/(?:public\/)?products\/([^/]+)\/recommendations\/$/)
  // As sugestões saem no HTML do servidor (DEV-2026-1462): o mock responde no
  // formato da projection, sem itens, para a página renderizar como no ar.
  if (railMatch) {
    res.end(JSON.stringify({ recommendations: { sku: decodeURIComponent(railMatch[1]), heading: 'Você também pode gostar', items: [] } }))
    return
  }
  if (productMatch && decodeURIComponent(productMatch[1]) === SKU) {
    res.end(JSON.stringify({ product, cart: cartWith(0) }))
    return
  }
  if (productMatch && decodeURIComponent(productMatch[1]) === GALLERY_SKU) {
    res.end(JSON.stringify({ product: galleryProduct, cart: cartWith(0) }))
    return
  }
  if (skuMatch && req.method === 'PUT' && decodeURIComponent(skuMatch[1]) === SKU) {
    let raw = ''
    for await (const chunk of req) raw += chunk
    let qty = 1
    try {
      const requested = Number(JSON.parse(raw || '{}').qty)
      if (Number.isFinite(requested)) qty = Math.max(0, requested)
    } catch {
      // corpo vazio ou inválido: o clique padrão leva 1
    }
    res.end(JSON.stringify({ cart: cartWith(qty) }))
    return
  }
  if (path === '/api/v1/storefront/cart/') {
    res.end(JSON.stringify({ cart: cartWith(0) }))
    return
  }

  res.statusCode = 200
  res.end('{}')
})

server.listen(port, '127.0.0.1', () => {
  // eslint-disable-next-line no-console
  console.log(`[mock-backend] listening on http://127.0.0.1:${port}`)
})
