import tailwindcss from "@tailwindcss/vite";
import splashScreens from './pwa-splash-screens.json'
import { EARLY_TAP_SCRIPT } from './app/utils/earlyTap'

type AppleStartupImage = readonly [number, number, number, 'portrait' | 'landscape']

const appleStartupImages: readonly AppleStartupImage[] = splashScreens.map((screen) => {
  const [width, height, scale, orientation] = screen
  if (
    screen.length !== 4
    || typeof width !== 'number'
    || typeof height !== 'number'
    || typeof scale !== 'number'
    || (orientation !== 'portrait' && orientation !== 'landscape')
  ) {
    throw new TypeError('Configuração inválida em pwa-splash-screens.json')
  }
  return [width, height, scale, orientation]
})

const appleStartupLinks = appleStartupImages.map(([width, height, scale, orientation]) => ({
  rel: 'apple-touch-startup-image' as const,
  href: `/pwa/apple-splash-${width}-${height}.png`,
  media: `(device-width: ${width / scale}px) and (device-height: ${height / scale}px) and (-webkit-device-pixel-ratio: ${scale}) and (orientation: ${orientation})`
}))

// https://nuxt.com/docs/api/configuration/nuxt-config
export default defineNuxtConfig({
  compatibilityDate: '2026-05-16',
  devtools: { enabled: false },

  // O tsconfig gerado pelo Nuxt zera `types`; o namespace global `google` usado por
  // AddressPicker/useGoogleMaps vem de @types/google.maps e precisa ser registrado.
  typescript: {
    tsConfig: {
      compilerOptions: {
        types: ['google.maps']
      }
    }
  },

  runtimeConfig: {
    djangoBaseUrl: process.env.NUXT_DJANGO_BASE_URL || 'http://127.0.0.1:8000',
    // Segredo que prova ao Django que a chamada veio deste BFF, para ele ler o
    // IP do cliente um salto mais fundo no X-Forwarded-For. Só no servidor (nunca
    // em `public`); em runtime vem de NUXT_DJANGO_PROXY_SECRET. Vazio = desligado.
    djangoProxySecret: '',
    public: {
      // O runtime já contém o fallback monolítico. A flag abre o consumidor
      // Continuum sem novo build e permite rollback junto da flag do Django.
      continuumCatalogEnabled: false,
      // Versão deste build, a mesma régua do `operator-kit/pwa.config.ts`: sha do
      // App Platform (`SOURCE_VERSION`) no deploy, "local" na máquina de quem
      // desenvolve. Vai no relatório de erro do cliente (`app_version`), que é como
      // se separa "erro novo" de "cliente preso numa versão velha".
      appVersion: process.env.NUXT_PUBLIC_APP_VERSION || process.env.SOURCE_VERSION || 'local'
    }
  },

  // Foto de catálogo é imutável por convenção: trocar a foto = trocar o NOME do
  // arquivo (ct.v2.webp), nunca sobrescrever — é isso que torna o cache longo
  // seguro. Sem esta regra o Nitro serve public/ com cache curto e cada volta à
  // loja rebaixa o catálogo inteiro.
  routeRules: {
    // Cloudflare Email Address Obfuscation mutates plain email text in the SSR
    // document before Vue hydrates it. The documented no-transform contract is
    // scoped to the home, the only route whose backend FAQ contains plain email.
    '/': {
      headers: { 'cache-control': 'private, no-transform' }
    },
    '/img/products/**': {
      headers: { 'cache-control': 'public, max-age=31536000, immutable' }
    },
    '/sw.js': {
      headers: { 'cache-control': 'no-cache, no-store, must-revalidate' }
    }
  },

  app: {
    baseURL: process.env.NUXT_APP_BASE_URL || '/',
    head: {
      htmlAttrs: { lang: 'pt-BR' },
      // titleTemplate vive no app.vue (useHead): lá é função com a marca dinâmica do
      // tenant — e nuxt.config só aceita string, então aqui ele não tem vez.
      meta: [
        { name: 'viewport', content: 'width=device-width, initial-scale=1, viewport-fit=cover, interactive-widget=resizes-content' },
        // Primeiro paint e overscroll nativo antes da hidratação: Dark Burgundy/ink.
        { name: 'theme-color', content: '#531D22' },
        { name: 'apple-mobile-web-app-capable', content: 'yes' },
        { name: 'apple-mobile-web-app-status-bar-style', content: 'default' }
      ],
      link: [
        // `key`: a página das rotas do entregador troca pelo manifesto e pelos ícones dela (`/rota/`).
        { key: 'manifest', rel: 'manifest', href: '/manifest.webmanifest?v=7' },
        { key: 'icon-svg', rel: 'icon', href: '/pwa/favicon.svg?v=7', type: 'image/svg+xml' },
        { key: 'icon-ico', rel: 'icon', href: '/pwa/favicon.ico?v=7', sizes: 'any' },
        { key: 'apple-touch-icon', rel: 'apple-touch-icon', href: '/pwa/apple-touch-icon-180x180.png?v=7' },
        ...appleStartupLinks
      ],
      // Toque antes da hidratação é guardado e repetido quando o app fica pronto
      // (app/utils/earlyTap.ts). Inline e no topo do <head>: precisa ouvir antes de
      // o primeiro botão aparecer, e não pode esperar o bundle que ele cobre.
      script: [
        { key: 'early-tap', innerHTML: EARLY_TAP_SCRIPT, tagPosition: 'head', tagPriority: 'critical' }
      ]
    }
  },

  modules: [
    '@nuxtjs/color-mode',
    'motion-v/nuxt',
    '@vueuse/nuxt',
    '@nuxt/icon',
    '@nuxt/fonts',
    '@vite-pwa/nuxt',
    "@yuta-inoue-ph/nuxt-vcalendar",
    "vue-sonner/nuxt",
    '@nuxt/eslint',
    '@nuxt/test-utils/module'
  ],

  pwa: {
    manifest: false,
    strategies: 'generateSW',
    registerType: 'prompt',
    injectRegister: false,
    client: {
      registerPlugin: false,
      installPrompt: false,
      periodicSyncForUpdates: 0
    },
    workbox: {
      navigateFallback: null,
      navigationPreload: false,
      cleanupOutdatedCaches: true,
      clientsClaim: false,
      skipWaiting: false,
      globPatterns: ['**/*.{js,css,html,ico,png,svg,woff2}'],
      // `documentos-legais/` é o arquivo permanente de Termos/Privacidade citado pelos pedidos:
      // abre por link, uma versão cresce a cada revisão e nenhuma precisa estar offline.
      // Cada iPhone usa só o splash que casa com sua tela. Precachear as 40
      // variantes fazia toda instalação/atualização baixar ~5 MB que nunca seriam
      // vistos; elas continuam públicas e o <link media> escolhe a necessária.
      globIgnores: ['pwa/screenshots/**', 'pwa/apple-splash-*.png', 'documentos-legais/**'],
      manifestTransforms: [async entries => ({ manifest: entries, warnings: [] })],
      runtimeCaching: [
        {
          urlPattern: ({ request }) => request.mode === 'navigate',
          handler: 'NetworkOnly',
          options: {
            precacheFallback: { fallbackURL: '/offline.html' }
          }
        },
        {
          urlPattern: ({ url }) => url.origin === self.location.origin && url.pathname.startsWith('/img/products/'),
          handler: 'CacheFirst',
          options: {
            cacheName: 'storefront-product-images'
          }
        },
        {
          urlPattern: ({ url }) => url.origin === self.location.origin && url.pathname.startsWith('/fonts/'),
          handler: 'CacheFirst',
          options: {
            cacheName: 'storefront-fonts'
          }
        }
      ]
    },
    devOptions: {
      enabled: false
    }
  },

  // ESLint com o flat config gerado pelo Nuxt (stylistic OFF; Prettier cuida do estilo).
  eslint: {
    config: {
      stylistic: false
    }
  },

  // Tipografia canônica, servida do NOSSO repo (`public/fonts/`):
  //  · Instrument Sans → corpo (--font-sans canônica; o eixo wght cobre o 500 que as
  //    primitivas Ui usam). É a fonte oficial do tema, não um <link> de runtime da marca.
  //  · Fraunces (serif) → títulos (.shop-display/.shop-title). O arquivo é o VARIÁVEL com
  //    eixo opsz, que é o que faz `font-optical-sizing: auto` cortar diferente nos títulos
  //    grandes — uma instância estática perderia isso.
  //
  // ⚠️ Eram `provider: 'google'`, e o @nuxt/fonts baixava os woff2 DURANTE o build. Em
  // 2026-08-11 o deploy do staging morreu inteiro assim, sem uma linha de código mudada:
  //
  //     FetchError: [GET] "https://fonts.gstatic.com/s/fraunces/v38/…woff2": 404 Not Found
  //     ERROR: failed to build: exit status 1
  //
  // O Google rotacionou a URL de um arquivo e levou o build com ela. Fonte no repo tira
  // um terceiro do caminho do deploy — e o `src` explícito continua dando ao módulo o
  // arquivo para calcular a métrica de fallback (`fallbacks`), que é o que garante o zero
  // CLS (o CSS gerado sai com `size-adjust`/`ascent-override`, conferido no build).
  //
  // Os arquivos são o subset `latin` do Google: cobre ã/ç/é/õ, travessão, aspas curvas,
  // setas, € e ™. `latin-ext` custaria +70 KB em caracteres que uma loja pt-br não usa, e
  // caractere fora do subset cai no próximo da pilha por glifo (comportamento normal do
  // CSS), não em retângulo.
  fonts: {
    families: [
      {
        name: 'Instrument Sans',
        src: '/fonts/instrument-sans-latin.woff2',
        weight: [400, 700],  // arquivo variável: um só cobre 400/500/600
        style: 'normal',
        display: 'swap',
        fallbacks: ['Helvetica Neue', 'Arial']
      },
      {
        name: 'Fraunces',
        src: '/fonts/fraunces-latin.woff2',
        weight: [400, 700],
        style: 'normal',
        display: 'swap',
        fallbacks: ['Georgia', 'Times New Roman']
      }
    ]
  },

  imports: {
    imports: [{
      from: 'tailwind-variants',
      name: 'tv'
    }, {
      from: 'tailwind-variants',
      name: 'VariantProps',
      type: true
    }, {
      from: 'vue-sonner',
      name: 'toast',
      as: 'useSonner'
    }]
  },

  colorMode: {
    storageKey: 'storefront-nuxt-color-mode',
    storage: 'cookie',
    classSuffix: ''
  },

  icon: {
    clientBundle: {
      scan: true,
      sizeLimitKb: 0
    },

    mode: 'svg',
    class: 'shrink-0',
    fetchTimeout: 2000,
    serverBundle: 'local'
  },

  css: ['~/assets/css/tailwind.css'],

  // O servidor usa só parte da biblioteca. O bundle final elimina os exports
  // não usados, em vez de importar o índice externo inteiro no primeiro SSR.
  nitro: { externals: { inline: ['reka-ui'] } },

  vite: {
    plugins: [tailwindcss()],
    optimizeDeps: {
      include: ['reka-ui', 'tailwind-variants', 'v-calendar']
    }
  }
})
