// O <head> das páginas do entregador: manifesto próprio (escopo `/rota/`, "Rotas · Nelson"),
// nada de índice e nada de referer (o token do link não vaza para o Waze nem para o mapa).
export const COURIER_MANIFEST_HREF = '/rota/manifest.webmanifest'

export function useCourierPageHead () {
  useHead({
    title: 'Rotas',
    link: [
      { key: 'manifest', rel: 'manifest', href: COURIER_MANIFEST_HREF },
      { key: 'icon-svg', rel: 'icon', type: 'image/svg+xml', href: '/pwa/rota/favicon.svg?v=1' },
      { key: 'icon-ico', rel: 'icon', sizes: 'any', href: '/pwa/rota/favicon.ico?v=1' },
      { key: 'apple-touch-icon', rel: 'apple-touch-icon', href: '/pwa/rota/apple-touch-icon-180x180.png?v=1' }
    ],
    meta: [
      { key: 'robots', name: 'robots', content: 'noindex, nofollow' },
      { key: 'referrer', name: 'referrer', content: 'no-referrer' },
      { key: 'apple-mobile-web-app-title', name: 'apple-mobile-web-app-title', content: 'Rotas' }
    ]
  })
}
