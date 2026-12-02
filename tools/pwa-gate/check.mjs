import { spawn } from 'node:child_process'
import { createServer } from 'node:net'
import { readFile, stat } from 'node:fs/promises'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

function check (condition, message) {
  if (!condition) throw new Error(message)
  process.stdout.write(`✓ ${message}\n`)
}

async function freePort () {
  const server = createServer()
  await new Promise((resolve, reject) => server.once('error', reject).listen(0, '127.0.0.1', resolve))
  const address = server.address()
  check(typeof address === 'object' && address !== null, 'porta local resolvida')
  const port = address.port
  await new Promise(resolve => server.close(resolve))
  return port
}

async function waitForServer (url, child) {
  for (let attempt = 0; attempt < 120; attempt += 1) {
    if (child.exitCode !== null) throw new Error(`preview Nitro encerrou com código ${child.exitCode}`)
    try {
      const response = await fetch(url)
      if (response.ok) return
    } catch {
      // O socket ainda não abriu; a próxima tentativa mantém o teto explícito.
    }
    await new Promise(resolve => setTimeout(resolve, 250))
  }
  throw new Error('preview Nitro não respondeu em 30 segundos')
}

async function pngSize (path) {
  const bytes = await readFile(path)
  check(bytes.subarray(1, 4).toString() === 'PNG', `${path} é PNG`)
  return [bytes.readUInt32BE(16), bytes.readUInt32BE(20)]
}

const repository = dirname(dirname(dirname(fileURLToPath(import.meta.url))))
// Identidade canônica dos apps de operador: rótulo, símbolo e cor. O gate NÃO repete
// nenhum dos três — pergunta ao mesmo arquivo que o gerador de ícones e o manifesto
// leem. Era a terceira cópia da cor, e cópia é como o ícone da Central (ardósia) ficou
// com barra de título vinho.
const identity = JSON.parse(await readFile(join(repository, 'surfaces/operator-kit/app-identity.json'), 'utf8'))
const operatorProfile = (surface, { display = 'standalone', orientation = 'any', shortcuts = true } = {}) => ({
  surface: `${surface}-nuxt`,
  manifestUrl: '/manifest.webmanifest',
  manifestHref: '/manifest.webmanifest',
  manifestCache: 'public, max-age=3600',
  packageWithPwaDependency: 'operator-kit',
  storefront: false,
  display,
  orientation,
  shortcuts,
  identity: identity.apps[surface],
})
const profiles = {
  storefront: {
    surface: 'storefront-nuxt',
    manifestUrl: '/manifest.webmanifest?v=7',
    manifestHref: '/manifest.webmanifest?v=7',
    manifestCache: 'private, no-store',
    packageWithPwaDependency: 'storefront-nuxt',
    storefront: true,
    display: 'standalone',
    orientation: 'portrait',
  },
  // A venda do PDV abre sem conexão (`offlineShellPaths`, WP-PDV-SEM-CONEXAO §8).
  pos: { ...operatorProfile('pos'), offlineShell: ['/'] },
  // Desde a virada o hub serve o manifesto da instalação única (Nelson · Shopman), com os
  // ícones da suíte: sobe junto com OPERATOR_SUITE_ICON_VERSION do operator-kit.
  hub: { ...operatorProfile('hub'), suiteManifest: true },
  orders: operatorProfile('orders'),
  // Kiosks giram livres (tablets); quem trava é o operador, no rail (useOrientationLock).
  kds: operatorProfile('kds', { display: 'fullscreen', shortcuts: false }),
  production: operatorProfile('production', { display: 'fullscreen' }),
  marketing: operatorProfile('marketing'),
  purchase: operatorProfile('purchase'),
  bi: operatorProfile('bi'),
  // Perfil técnico disponível para ensaio explícito. O catálogo interno não declara
  // a capability `pwa` em contracts.json e, portanto, não entra na matriz operacional.
  kitchensink: operatorProfile('kitchensink', { shortcuts: false }),
  status: {
    surface: 'status-nuxt',
    manifestUrl: '/manifest.webmanifest?v=2',
    manifestHref: '/manifest.webmanifest?v=2',
    manifestCache: 'public, max-age=3600',
    packageWithPwaDependency: 'status-nuxt',
    storefront: false,
    publicStatus: true,
    display: 'standalone',
    orientation: 'any',
    shortcuts: false,
  },
}
const requestedApp = process.argv.find(value => value.startsWith('--app='))?.split('=', 2)[1]
const profile = profiles[requestedApp]
check(Boolean(profile), `app=${requestedApp || '<ausente>'} optou pela capability PWA`)
check(process.versions.node.startsWith('22.'), `Node 22 em uso (${process.version})`)

const surface = join(repository, 'surfaces', profile.surface)
const output = join(surface, '.output')
const pwaPackage = JSON.parse(await readFile(join(repository, 'surfaces', profile.packageWithPwaDependency, 'package.json'), 'utf8'))
const surfacePackage = JSON.parse(await readFile(join(surface, 'package.json'), 'utf8'))
const splashScreens = profile.storefront
  ? JSON.parse(await readFile(join(surface, 'pwa-splash-screens.json'), 'utf8'))
  : []
check(pwaPackage.dependencies['@vite-pwa/nuxt'] === '1.1.1', '@vite-pwa/nuxt usa versão fixa 1.1.1')
if (profile.storefront) {
  check(splashScreens.length === 40, 'matriz canônica contém 40 splash screens iOS')
  check(new Set(splashScreens.map(([width, height]) => `${width}x${height}`)).size === 40, 'dimensões de splash screen não se repetem')
}
if (!profile.storefront && !profile.publicStatus) {
  check(Boolean(profile.identity), `${requestedApp} tem identidade em app-identity.json`)
  const assetScript = surfacePackage.scripts?.['pwa:assets'] || ''
  check(assetScript.includes(`--app=${requestedApp}`), `gerador de ícones recebe a chave --app=${requestedApp}`)
  check(!/--icon=|--background=|--foreground=/.test(assetScript), 'símbolo e cor não são repetidos na linha de comando')
}

const swPath = join(output, 'public/sw.js')
await stat(swPath)
const sw = await readFile(swPath, 'utf8')
const precache = [...sw.matchAll(/url:"([^"]+)"/g)].map(match => match[1])
// O id desta build (o mesmo `buildId` que o Nuxt escreve no HTML).
const shellBuildId = profile.offlineShell
  ? JSON.parse(await readFile(join(output, 'public/_nuxt/builds/latest.json'), 'utf8')).id
  : null
const forbidden = precache.filter(url => /^(?:\/)?(?:api|events|admin)(?:\/|$)/.test(url))
const html = precache.filter(url => url.endsWith('.html'))
check(precache.includes('offline.html'), 'offline.html está no precache')
check(forbidden.length === 0, 'precache não contém /api/, /events/ nem /admin/')
check(html.length === 1 && html[0] === 'offline.html', 'nenhuma navegação/HTML entra no precache além do casco offline')
check(sw.includes('=>"navigate"===') && sw.includes('NetworkOnly') && sw.includes('PrecacheFallbackPlugin'), 'navegação usa NetworkOnly com fallback offline')
check((sw.match(/\.CacheFirst\(/g) || []).length === 2, 'existem exatamente dois caches CacheFirst')
if (profile.offlineShell) {
  // O casco sem conexão guarda HTML em cache de RUNTIME, nunca no precache (o check
  // acima), e só o HTML da MESMA build: o `buildId` desta build tem de estar no sw.js.
  check((sw.match(/\.NetworkFirst\(/g) || []).length === 1, 'existe exatamente uma rota NetworkFirst (o casco sem conexão)')
  check(sw.includes(`"${requestedApp}-shell"`), 'o casco sem conexão tem cache próprio')
  check(sw.includes(JSON.stringify(profile.offlineShell)), `o casco sem conexão cobre só ${JSON.stringify(profile.offlineShell)}`)
  check(typeof shellBuildId === 'string' && sw.includes(JSON.stringify(shellBuildId)), 'o casco sem conexão só aceita o HTML desta build')
} else {
  check(!sw.includes('NetworkFirst'), 'nenhuma navegação abre de cache (sem casco sem conexão)')
}
if (profile.publicStatus) {
  check(sw.includes('startsWith("/fonts/")') && sw.includes('"/nelson-logo.svg"'), 'status cacheia somente fontes e marca')
} else {
  check(sw.includes('startsWith("/img/products/")') && sw.includes('startsWith("/fonts/")'), 'cache de runtime cobre somente produtos e fontes')
}
check(!sw.includes('startsWith("/api/') && !sw.includes('startsWith("/events/') && !sw.includes('startsWith("/admin/'), 'service worker não registra rotas proibidas')
check(/"SKIP_WAITING"===\w+\.data\.type&&self\.skipWaiting\(\)/.test(sw), 'skipWaiting depende de mensagem explícita')

const requiredAssets = [
  ['pwa-64x64.png', 64, 64],
  ['pwa-192x192.png', 192, 192],
  ['pwa-512x512.png', 512, 512],
  ['maskable-512x512.png', 512, 512],
  ['apple-touch-icon-180x180.png', 180, 180],
]
if (profile.storefront) requiredAssets.push(
  ['monochrome-512x512.png', 512, 512],
  ['screenshots/home-narrow.png', 1080, 1920],
  ['screenshots/menu-narrow.png', 1080, 1920],
  ['screenshots/home-wide.png', 1280, 720],
)
for (const [name, width, height] of requiredAssets) {
  const actual = await pngSize(join(surface, 'public/pwa', name))
  check(actual[0] === width && actual[1] === height, `${name} mede ${width}x${height}`)
}
if (!profile.storefront && !profile.publicStatus) {
  // Favicon da aba: a identidade do app gerada por `pwa:assets` (operator-kit/PWA_ICONS.md).
  for (const name of ['favicon.ico', 'favicon.svg']) {
    check(await stat(join(surface, 'public', name)).then(() => true, () => false), `${name} existe em public/`)
  }
}
if (profile.storefront) {
  await Promise.all(['favicon.ico', 'favicon.svg', 'nelson-logo.svg'].map(name => stat(join(surface, 'public/pwa', name))))
  const splashFiles = precache.filter(url => url.startsWith('pwa/apple-splash-') && url.endsWith('.png'))
  // O navegador escolhe uma única splash pela media query do <link>. Manter as
  // 40 no precache obrigava toda instalação/atualização a baixar ~5 MB que nunca
  // seriam usados; elas devem existir e ter dimensões corretas, mas ficar fora do SW.
  check(splashFiles.length === 0, 'splash screens iOS ficam fora do precache')
  for (const [width, height] of splashScreens) {
    const name = `apple-splash-${width}-${height}.png`
    const actual = await pngSize(join(surface, 'public/pwa', name))
    check(actual[0] === width && actual[1] === height, `${name} mede ${width}x${height}`)
    check(!precache.includes(`pwa/${name}`), `${name} não está no precache`)
  }
}

const port = await freePort()
const baseUrl = `http://127.0.0.1:${port}`
let logs = ''
const preview = spawn(process.execPath, [join(output, 'server/index.mjs')], {
  cwd: surface,
  env: {
    ...process.env,
    HOST: '127.0.0.1',
    PORT: String(port),
    NUXT_SHOPMAN_ENVIRONMENT: 'test',
    SHOPMAN_ALLOW_INSECURE_TEST_UPSTREAM: '1',
    NUXT_DJANGO_BASE_URL: 'http://127.0.0.1:1'
  },
  stdio: ['ignore', 'pipe', 'pipe']
})
preview.stdout.on('data', chunk => { logs += chunk })
preview.stderr.on('data', chunk => { logs += chunk })

try {
  await waitForServer(`${baseUrl}/offline.html`, preview)
  const manifestResponse = await fetch(`${baseUrl}${profile.manifestUrl}`)
  check(manifestResponse.ok, 'manifesto responde 200 mesmo sem Django')
  check(manifestResponse.headers.get('content-type')?.startsWith('application/manifest+json'), 'manifesto usa application/manifest+json')
  check(manifestResponse.headers.get('cache-control') === profile.manifestCache, `manifesto usa cache esperado (${profile.manifestCache})`)
  // O manifesto do storefront é o MESMO para todo dispositivo (#784): esconder o
  // `maskable` do macOS deixava o ícone do Dock ~24% maior que os vizinhos.
  if (profile.storefront) check(!/user-agent/i.test(manifestResponse.headers.get('vary') || ''), 'manifesto não varia por dispositivo')
  const manifest = await manifestResponse.json()
  const requiredManifestFields = ['id', 'name', 'short_name', 'description', 'lang', 'dir', 'start_url', 'scope', 'display', 'display_override', 'orientation', 'theme_color', 'background_color', 'icons', 'shortcuts']
  if (profile.storefront) requiredManifestFields.push('categories', 'screenshots')
  for (const field of requiredManifestFields) {
    check(field in manifest, `manifesto contém ${field}`)
  }
  // Sobe junto com a forma/desenho dos ícones (operator-kit/PWA_ICONS.md).
  const assetVersion = profile.storefront ? '7' : profile.publicStatus ? '2' : '3'
  const manifestIconVersion = profile.suiteManifest ? '1' : assetVersion
  check(manifest.icons.every(icon => new URL(icon.src, baseUrl).searchParams.get('v') === manifestIconVersion), `ícones do manifesto usam cache-busting v=${manifestIconVersion}`)
  check(manifest.icons.some(icon => icon.purpose === 'maskable'), 'manifesto declara ícone maskable')
  if (profile.storefront) {
    const macResponse = await fetch(`${baseUrl}${profile.manifestUrl}`, {
      headers: { 'user-agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36' }
    })
    const macManifest = await macResponse.json()
    check(macManifest.icons.some(icon => icon.purpose === 'maskable'), 'macOS também recebe o ícone maskable (tamanho do Dock)')
  }
  check(manifest.display === (profile.display || 'standalone'), `manifesto usa display ${profile.display || 'standalone'}`)
  check(manifest.orientation === (profile.orientation || 'any'), `manifesto usa orientação ${profile.orientation || 'any'}`)
  if (profile.storefront) {
    check(manifest.icons.some(icon => icon.purpose === 'monochrome'), 'manifesto declara ícone monochrome')
    check(manifest.screenshots.filter(item => item.form_factor === 'narrow').length === 2, 'manifesto declara duas screenshots narrow')
    check(manifest.screenshots.filter(item => item.form_factor === 'wide').length === 1, 'manifesto declara uma screenshot wide')
  } else if (!profile.publicStatus) {
    if (profile.shortcuts) check(manifest.shortcuts.length > 0, 'manifesto do operador declara atalhos')
    else check(manifest.shortcuts.length === 0, 'manifesto do kiosk não inventa atalhos')
    // A BARRA DE TÍTULO do app instalado é o `theme_color`. Ela tem de ser a cor do
    // ÍCONE: é por ela que o operador sabe em qual app está antes de ler uma palavra.
    // Oito apps no Mac, oito barras sem relação com o ícone — foi o que o dono viu.
    check(manifest.theme_color === profile.identity.color,
      `barra de título usa a cor do ícone (${profile.identity.color})`)
    check(manifest.background_color === (profile.identity.dark ? identity.canvas.dark : identity.canvas.light),
      'tela de abertura usa o fundo do tema do operador')
    // Sem casa configurada o BFF devolve só o rótulo; com ela, `"<casa> · <rótulo>"`.
    // A suíte leva o nome inteiro também no curto (dono, 01/12/2026): é o que o telefone propõe.
    check(manifest.name.endsWith(profile.identity.label) && manifest.short_name === (profile.suiteManifest ? manifest.name : profile.identity.label),
      `manifesto se chama pelo rótulo canônico ("${profile.identity.label}")`)
    check(!/\s[-–—|]\s/.test(manifest.name), 'nome do app não tem hífen, meia-risca, travessão nem barra')
    check(manifest.description === profile.identity.description, 'descrição vem da identidade canônica')
  } else {
    check(manifest.name === 'Status — Nelson Boulangerie', 'manifesto público usa a identidade Nelson')
    check(manifest.shortcuts.length === 0, 'status público não inventa atalhos')
  }

  const swResponse = await fetch(`${baseUrl}/sw.js`, { method: 'HEAD' })
  check(swResponse.ok, 'service worker responde 200')
  check(swResponse.headers.get('cache-control') === 'no-cache, no-store, must-revalidate', 'service worker nunca fica imutável')

  // Accept de navegador, porque o que se mede aqui e o DOCUMENTO. Sem ele o
  // Nitro responde JSON quando a home nao renderiza (a previa sobe sem backend,
  // e desde `useContentGuard` isso e um 503), e o JSON vem com a CSP dura do
  // framework -- o gate acusava a loja por uma pagina que nenhum navegador pede.
  const documentResponse = await fetch(`${baseUrl}/`, {
    headers: { 'x-forwarded-proto': 'https', accept: 'text/html,application/xhtml+xml' }
  })
  const document = await documentResponse.text()
  const csp = documentResponse.headers.get('content-security-policy') || ''
  if (profile.storefront) check(csp.includes("worker-src 'self' blob:") && csp.includes("manifest-src 'self'"), 'CSP existente libera worker e manifesto locais')
  check(document.includes(`href="${profile.manifestHref}"`), 'HTML referencia o manifesto da surface')
  if (profile.offlineShell) check(document.includes(shellBuildId), 'o HTML da venda carrega o buildId que o casco sem conexão confere')
  check(document.includes('rel="manifest"') && document.includes('name="theme-color"'), 'HTML contém manifesto e theme-color')
  if (!profile.storefront && !profile.publicStatus) {
    check(document.includes(`content="${profile.identity.color}"`), 'theme-color do HTML é a mesma cor do manifesto')
    const titleText = (document.match(/<title[^>]*>([^<]*)<\/title>/) || [])[1] || ''
    check(titleText.endsWith(profile.identity.label), `título da janela termina no rótulo canônico ("${profile.identity.label}", visto "${titleText}")`)
    check(!/\s[-–—|]\s/.test(titleText), 'título da janela não tem hífen, meia-risca, travessão nem barra')
  }
  check(document.includes(`/pwa/apple-touch-icon-180x180.png?v=${assetVersion}`), 'HTML referencia apple-touch-icon versionado')
  if (!profile.storefront && !profile.publicStatus) {
    check(document.includes('href="/favicon.svg?v=2"') && document.includes('href="/favicon.ico?v=2"'), 'HTML referencia favicon SVG e ICO versionados')
    const favicon = await fetch(`${baseUrl}/favicon.svg?v=2`)
    check(favicon.ok && (await favicon.text()).includes('<rect '), 'favicon.svg responde 200 com o retângulo arredondado')
  } else if (profile.publicStatus) {
    check(document.includes('href="/pwa/favicon.svg?v=2"'), 'HTML referencia favicon público versionado')
  }
  check(document.includes('apple-mobile-web-app-capable') && document.includes('apple-mobile-web-app-status-bar-style'), 'HTML contém metas iOS')
  if (profile.storefront) check((document.match(/rel="apple-touch-startup-image"/g) || []).length === 40, 'HTML contém 40 links apple-touch-startup-image')
} catch (error) {
  process.stderr.write(logs)
  throw error
} finally {
  preview.kill('SIGTERM')
}

process.stdout.write('✓ Gate PWA estrutural concluído\n')
