export const STOREFRONT_PWA_FALLBACK = {
  brand_name: 'Nelson Boulangerie',
  short_name: 'Nelson',
  description: 'Padaria artesanal brasileira inspirada na panificação francesa.',
  theme_color: '#7C3A40',
  background_color: '#FCF7EE'
} as const

export interface PwaShopSource {
  brand_name?: string | null
  short_name?: string | null
  description?: string | null
  theme_color?: string | null
  background_color?: string | null
}

function textOrFallback (value: string | null | undefined, fallback: string): string {
  return value?.trim() || fallback
}

export function shortPwaName (shop: PwaShopSource): string {
  const explicit = shop.short_name?.trim()
  if (explicit) return explicit.slice(0, 12).trimEnd()
  const brandName = shop.brand_name?.trim()
  if (!brandName) return STOREFRONT_PWA_FALLBACK.short_name
  return brandName
    .slice(0, 12)
    .trimEnd()
}

// A lista de ícones é a MESMA para todo navegador, como na família de operador
// (`operator-kit/server/utils/pwa.ts`). O Chrome no macOS monta o ícone do app a
// partir do `maskable`, recortado na grade do macOS (forma em 412/512 = 80,5% do
// quadro, com sombra); sem `maskable`, usa o `any` como está, de ponta a ponta
// (512/512), e o app fica ~24% maior que os vizinhos no Dock. Medido nos `app.icns`
// gerados pelo Chrome em 17/09/2026: não volte a esconder o `maskable` por aparelho.
export function buildStorefrontManifest (shop: PwaShopSource = {}) {
  const name = textOrFallback(shop.brand_name, STOREFRONT_PWA_FALLBACK.brand_name)

  return {
    id: '/',
    name,
    short_name: shortPwaName(shop),
    description: textOrFallback(shop.description, STOREFRONT_PWA_FALLBACK.description),
    lang: 'pt-BR',
    dir: 'ltr',
    start_url: '/?source=pwa',
    scope: '/',
    display: 'standalone',
    display_override: ['standalone'],
    orientation: 'portrait',
    theme_color: textOrFallback(shop.theme_color, STOREFRONT_PWA_FALLBACK.theme_color),
    background_color: textOrFallback(shop.background_color, STOREFRONT_PWA_FALLBACK.background_color),
    icons: [
      { src: '/pwa/pwa-64x64.png?v=7', sizes: '64x64', type: 'image/png', purpose: 'any' },
      { src: '/pwa/pwa-192x192.png?v=7', sizes: '192x192', type: 'image/png', purpose: 'any' },
      { src: '/pwa/pwa-512x512.png?v=7', sizes: '512x512', type: 'image/png', purpose: 'any' },
      { src: '/pwa/maskable-512x512.png?v=7', sizes: '512x512', type: 'image/png', purpose: 'maskable' },
      { src: '/pwa/monochrome-512x512.png?v=7', sizes: '512x512', type: 'image/png', purpose: 'monochrome' }
    ],
    shortcuts: [
      { name: 'Cardápio', short_name: 'Cardápio', url: '/menu', icons: [{ src: '/pwa/pwa-192x192.png?v=7', sizes: '192x192' }] },
      { name: 'Sacola', short_name: 'Sacola', url: '/sacola', icons: [{ src: '/pwa/pwa-192x192.png?v=7', sizes: '192x192' }] },
      { name: 'Meus pedidos', short_name: 'Pedidos', url: '/conta', icons: [{ src: '/pwa/pwa-192x192.png?v=7', sizes: '192x192' }] }
    ],
    screenshots: [
      { src: '/pwa/screenshots/home-narrow.png', sizes: '1080x1920', type: 'image/png', form_factor: 'narrow', label: 'Início da Nelson Boulangerie' },
      { src: '/pwa/screenshots/menu-narrow.png', sizes: '1080x1920', type: 'image/png', form_factor: 'narrow', label: 'Cardápio da Nelson Boulangerie' },
      { src: '/pwa/screenshots/home-wide.png', sizes: '1280x720', type: 'image/png', form_factor: 'wide', label: 'Início da Nelson Boulangerie em tela ampla' }
    ],
    categories: ['food', 'shopping']
  }
}

// O app das rotas do entregador da casa (DEV-2026-030, M2): o mesmo domínio da loja, outro
// app instalado. `id` e `scope` em `/rota/` separam os dois na tela inicial, e o nome diz
// de quem é. Neutro como a página (preto e branco), retrato e paisagem (suporte da moto).
// Ícone próprio de Rotas (trajeto entre dois pontos, `#33383E`), aprovado pelo dono em
// 30/11/2026 (DEV-2026-110). Antes o app do entregador usava o ícone da loja e, na tela
// inicial, os dois eram iguais. Trocou o desenho? Suba a versão.
export const COURIER_ICON_BASE = '/pwa/rota'
export const COURIER_ICON_VERSION = '?v=1'

export function buildCourierManifest () {
  return {
    id: '/rota/',
    name: 'Rotas · Nelson',
    short_name: 'Rotas',
    description: 'As corridas do entregador da casa.',
    lang: 'pt-BR',
    dir: 'ltr',
    start_url: '/rota/',
    scope: '/rota/',
    display: 'standalone',
    display_override: ['standalone'],
    orientation: 'any',
    theme_color: '#000000',
    background_color: '#ffffff',
    icons: [
      { src: `${COURIER_ICON_BASE}/pwa-64x64.png${COURIER_ICON_VERSION}`, sizes: '64x64', type: 'image/png', purpose: 'any' },
      { src: `${COURIER_ICON_BASE}/pwa-192x192.png${COURIER_ICON_VERSION}`, sizes: '192x192', type: 'image/png', purpose: 'any' },
      { src: `${COURIER_ICON_BASE}/pwa-512x512.png${COURIER_ICON_VERSION}`, sizes: '512x512', type: 'image/png', purpose: 'any' },
      { src: `${COURIER_ICON_BASE}/maskable-512x512.png${COURIER_ICON_VERSION}`, sizes: '512x512', type: 'image/png', purpose: 'maskable' }
    ]
  }
}
