import {
  appendResponseHeader,
  createError,
  getQuery,
  getRequestHeader,
  getRequestURL,
  readRawBody,
  setResponseHeader,
  setResponseStatus,
  splitCookiesString,
  type H3Event
} from 'h3'
import { withQuery } from 'ufo'
import { warnOnApiVersionMismatch } from './apiVersion'
import { resolveDjangoBaseUrl } from './djangoBaseUrl'
import { ssrErrorCode } from './ssrRead'

const UNSAFE_METHODS = new Set(['POST', 'PUT', 'PATCH', 'DELETE'])

// Prazo do Django (laudo 23/10, U2/T9). Sem prazo, um upstream que aceita a
// conexão e não responde (deploy no meio, worker preso) segurava a requisição do
// cliente até o ingress cortar, e o que chegava ao navegador era um erro genérico
// sem dizer de quem era a culpa. Com o prazo, o BFF responde ele mesmo, com um
// `error_code` que a tela distingue de uma recusa do Django: 504
// `upstream_timeout` (o Django pode ter feito o pedido, a tela deve conferir) e
// 502 `upstream_unreachable` (a conexão nem abriu). O checkout trata os dois como
// "não sabemos se entrou" e confere pelo `checkout/recover/`.
//
// 25 s cabe o checkout mais lento medido (gera o Pix no gateway dentro do
// pedido) e fica abaixo do corte do ingress, para que a resposta seja nossa.
export const UPSTREAM_TIMEOUT_MS = 25_000
// A semente é um meio: se ela demora, a mutação segue sem token e sem sessão.
export const SESSION_SEED_TIMEOUT_MS = 5_000
// Pede ao Django que a leitura da semente também garanta a sessão
// (`shopman/storefront/api/surface.py`, `SESSION_SEED_HEADER`).
export const SESSION_SEED_HEADER = 'x-shopman-session-seed'


export const UPSTREAM_TIMEOUT_DETAIL = 'A loja demorou para responder. Confira antes de tentar de novo.'
export const UPSTREAM_UNREACHABLE_DETAIL = 'Não foi possível falar com a loja agora. Tente de novo em instantes.'

/** O `$fetch` desistiu pelo prazo (AbortSignal.timeout) ou outra coisa? */
export function isUpstreamTimeout (error: unknown): boolean {
  let current: unknown = error
  for (let depth = 0; depth < 4 && current; depth++) {
    const name = (current as { name?: unknown }).name
    if (name === 'TimeoutError' || name === 'AbortError') return true
    current = (current as { cause?: unknown }).cause
  }
  return false
}

function shouldSanitizeHtmlError (status: number, contentType: string | null, path: string): boolean {
  return status >= 400 && /^text\/html\b/i.test(contentType || '') && path.startsWith('/api/')
}

export function csrfTokenFromCookieHeader (cookie: string | undefined): string {
  return cookie
    ?.split(';')
    .map(part => part.trim())
    .find(part => part.startsWith('csrftoken='))
    ?.slice('csrftoken='.length) || ''
}

export function mergeSetCookieIntoCookieHeader (cookie: string | undefined, setCookie: string): string {
  const [pair = ''] = setCookie.split(';')
  const [name, ...valueParts] = pair.split('=')
  const value = valueParts.join('=')
  if (!name || value == null) return cookie || ''

  const next = new Map<string, string>()
  for (const part of (cookie || '').split(';')) {
    const [cookieName, ...cookieValue] = part.trim().split('=')
    if (cookieName) next.set(cookieName, cookieValue.join('='))
  }
  next.set(name, value)
  return Array.from(next.entries()).map(([cookieName, cookieValue]) => `${cookieName}=${cookieValue}`).join('; ')
}

export function storefrontSetCookieHeader (setCookie: string): string {
  // Customer storefront cookies are host-only by project contract. The upstream
  // Django request may be served through an API/operator alias; when the Nuxt BFF
  // relays that cookie to the public store host, preserving Domain would either
  // make the browser reject it or broaden the customer's session incorrectly.
  // Keep Path/SameSite/Secure/HttpOnly exactly as Django emitted them.
  return setCookie
    .split(';')
    .filter(part => !/^\s*domain=/i.test(part))
    .join(';')
}

/**
 * A semente: antes da primeira escrita, o navegador precisa do `csrftoken` E da
 * sessão do Django.
 *
 * O token, para o endpoint que cobra CSRF. A sessão, para que a escrita não
 * seja a que a cria (laudo da loja, P2-06): se o BFF desiste da escrita pelo
 * prazo, o Django já reservou, e o `sessionid` que nasceu nela se perde com a
 * resposta. A nova tentativa chegava sem sessão, abria outra sacola e outra
 * reserva, e a primeira ficava segurando o item. Com a sessão garantida aqui, a
 * resposta da semente já leva o `sessionid` ao navegador, e a nova tentativa
 * cai na mesma sacola.
 */
async function seedDjangoSession (event: H3Event, djangoBaseUrl: string, cookie: string | undefined): Promise<{ cookie: string | undefined, token: string }> {
  // A semente é um meio, não o pedido. Se ela cai (rede, timeout), a mutação
  // segue como veio e quem decide é o Django: a sacola do anônimo não exige CSRF
  // (DRF só cobra de sessão autenticada) e o endpoint que exige responde 403
  // explícito. Derrubar o pedido aqui fazia o PRIMEIRO clique, o único que
  // semeia, falhar por um passo que o segundo clique nem dá.
  const response = await $fetch.raw(`${djangoBaseUrl}/api/v1/storefront/cart/`, {
    method: 'GET',
    headers: {
      accept: 'application/json',
      [SESSION_SEED_HEADER]: '1',
      ...(cookie ? { cookie } : {})
    },
    ignoreResponseError: true,
    signal: AbortSignal.timeout(SESSION_SEED_TIMEOUT_MS)
  }).catch((error: unknown) => {
    console.warn('[bff] semente da sessão falhou; a mutação segue sem ela', error)
    return null
  })
  if (!response) {
    const token = csrfTokenFromCookieHeader(cookie)
    return { cookie, token: token ? decodeURIComponent(token) : '' }
  }

  let mergedCookie = cookie
  const setCookie = response.headers.get('set-cookie')
  if (setCookie) {
    for (const cookieHeader of splitCookiesString(setCookie)) {
      appendResponseHeader(event, 'set-cookie', storefrontSetCookieHeader(cookieHeader))
      mergedCookie = mergeSetCookieIntoCookieHeader(mergedCookie, cookieHeader)
    }
  }

  const token = csrfTokenFromCookieHeader(mergedCookie)
  return { cookie: mergedCookie, token: token ? decodeURIComponent(token) : '' }
}

// Leituras com GÊMEA pública no Django (`storefront/public/…`), cacheável na borda.
// A Cloudflare ignora `Vary: Cookie`, então público e privado não podem dividir
// URL: a gêmea recusa cookie, e o corpo dela é o do anônimo para todos. Ver
// shopman/storefront/api/public_cache.py.
//
// A PDP pública devolve só o produto: a sacola vem do shell. A mesma cerca
// de sessão protege preço, favorito e quantidade do cliente; o TTL é o mesmo
// do catálogo. O rail de sugestões mantém sua própria gêmea de 60 s.
const PUBLIC_TWIN_PATH = /^\/api\/v1\/storefront\/(home|shell|catalog(?:\/[-a-zA-Z0-9_]+)?|products\/[^/]+(?:\/recommendations)?)\/?$/
// O Django identifica o cliente só pela sessão (SESSION_COOKIE_NAME, travado em
// shopman/storefront/tests/api/test_public_edge_cache.py). Sem ela, é anônimo.
const DJANGO_SESSION_COOKIE = 'sessionid'

function cookieNames (cookie: string | undefined): string[] {
  return (cookie || '')
    .split(';')
    .map(part => part.trim().split('=')[0] || '')
    .filter(Boolean)
}

/** O navegador já tem a sessão do Django? */
export function hasDjangoSession (cookie: string | undefined): boolean {
  return cookieNames(cookie).includes(DJANGO_SESSION_COOKIE)
}

/**
 * Para onde vai uma leitura que pode ser servida pela borda: a gêmea pública,
 * ou `null` (fica na rota privada de sempre).
 *
 * Só GET/HEAD, sem query string e SEM cookie de sessão. Quem tem sessão (logado,
 * ou anônimo que já montou sacola) nunca vai para a gêmea: o que é dele não
 * existe lá.
 */
export function publicTwinPath (method: string, fullPath: string, cookie: string | undefined, hasQuery: boolean): string | null {
  if (method !== 'GET' && method !== 'HEAD') return null
  if (hasQuery) return null
  if (hasDjangoSession(cookie)) return null
  const match = PUBLIC_TWIN_PATH.exec(fullPath)
  return match ? `/api/v1/storefront/public/${match[1]}/` : null
}

/**
 * O caminho tenta ESCAPAR do prefixo em que foi admitido?
 *
 * O catch-all do Nitro entrega `event.context.params.path` CRU e sem
 * normalizar, e o parser de URL do `$fetch` colapsa `..` ao montar o alvo. Sem
 * esta trava, `GET /api/v1/cart/../backstage/pos/cash/movement/` passava pela
 * allowlist (começa com `cart/`) e chegava no backstage — e é o PRÓPRIO BFF que
 * fornece o `X-CSRFToken` e forja `Origin`/`Referer`. Como o cookie de operador
 * é de domínio-pai, um foothold same-site na loja deixava de "incomodar o
 * cliente" e passava a MOVER DINHEIRO no caixa.
 *
 * Decodifica até estabilizar (no máximo 3 voltas) porque `%2e%2e` e
 * `%252e%252e` são o mesmo pedido escrito de outro jeito. Percent-encoding
 * malformado é recusa, não tentativa de adivinhação.
 */
export function hasPathTraversal (path: string): boolean {
  let current = path
  for (let i = 0; i < 3; i++) {
    if (current.includes('\\')) return true
    if (current.split('/').some((seg) => seg === '.' || seg === '..')) return true
    let next: string
    try {
      next = decodeURIComponent(current)
    } catch {
      return true // silêncio-deliberado: encoding malformado é recusa, não adivinhação
    }
    if (next === current) return false
    current = next
  }
  return true // não estabilizou em 3 voltas: recusa
}

const COURIER_LINK_PATH = /^\/api\/v1\/courier\/rides\//

/** A chamada é da página do entregador da casa? (sem cookie, com `X-Courier-Device`) */
export function isCourierLinkPath (fullPath: string): boolean {
  return COURIER_LINK_PATH.test(fullPath)
}

export async function proxyDjangoApi (event: H3Event, path: string) {
  return proxyDjangoPath(event, `/api/v1/${path}`)
}

export async function proxyDjangoPath (event: H3Event, fullPath: string) {
  const bffStarted = performance.now()
  if (hasPathTraversal(fullPath)) {
    throw createError({ statusCode: 400, statusMessage: 'Bad Request' })
  }
  const config = useRuntimeConfig(event)
  const djangoBaseUrl = resolveDjangoBaseUrl(config.djangoBaseUrl)
  const method = event.method || 'GET'
  const isUnsafeMethod = UNSAFE_METHODS.has(method.toUpperCase())
  const query = getQuery(event)
  const twinPath = publicTwinPath(
    method.toUpperCase(),
    fullPath,
    getRequestHeader(event, 'cookie'),
    Object.keys(query).length > 0
  )
  const upstreamPath = twinPath || fullPath
  const normalizedPath = upstreamPath.endsWith('/') ? upstreamPath : `${upstreamPath}/`
  const target = withQuery(
    `${djangoBaseUrl}${normalizedPath}`,
    query
  )
  const djangoOrigin = new URL(djangoBaseUrl).origin

  const headers: Record<string, string> = {
    accept: getRequestHeader(event, 'accept') || 'application/json'
  }

  for (const name of ['idempotency-key', 'x-idempotency-key', 'x-stock-alert-capability']) {
    const value = getRequestHeader(event, name)
    if (value) headers[name] = value
  }
  // A página do entregador da casa (`/rota/<token>`, DEV-2026-030): quem abre é o token e
  // a chave do celular, nunca a sessão de cliente que o mesmo navegador tenha na loja.
  const courierLink = isCourierLinkPath(upstreamPath)
  if (courierLink) {
    const device = getRequestHeader(event, 'x-courier-device')
    if (device) headers['x-courier-device'] = device
  }
  // Authenticated API responses must never become a shared-cache snapshot.
  setResponseHeader(event, 'cache-control', 'private, no-store')

  // A gêmea pública e o link do entregador recusam cookie: nada do visitante vai junto.
  let cookie = twinPath || courierLink ? undefined : getRequestHeader(event, 'cookie')
  if (cookie) headers.cookie = cookie

  const contentType = getRequestHeader(event, 'content-type')
  if (contentType) headers['content-type'] = contentType

  // O IP do cliente tem de atravessar o BFF, senão TODO visitante anônimo vira
  // um balde de rate limit só. O navegador fala com o Nitro same-origin, e o
  // Nitro abre conexão NOVA para o Django: sem repassar o XFF, o único IP que o
  // Django vê é o de saída deste processo — idêntico para todo mundo. Efeito
  // medido: ~20 chamadas em /auth/request-code/ e ninguém mais entra na loja
  // por uma hora; checkout anônimo em 3/min para a loja INTEIRA.
  //
  // Repassar o valor CRU é seguro porque quem lê conta da DIREITA
  // (`doorman.get_client_ip(trusted_proxy_depth)` e o `NUM_PROXIES` do DRF): o
  // edge da plataforma acrescenta o IP real à direita, então um XFF forjado
  // pelo cliente entra à esquerda e não desloca a contagem.
  const forwardedFor = getRequestHeader(event, 'x-forwarded-for')
  if (forwardedFor) headers['x-forwarded-for'] = forwardedFor

  // O navegador do cliente também tem de atravessar o BFF (beta 05/11, LOJA-02).
  // Sem isso o Django lia o UA do Node: todo celular virava computador no login
  // pelo WhatsApp (a escada de `access.site_origin_is_phone` invertia), e o
  // dispositivo confiável e a auditoria de entrada gravavam o UA errado.
  for (const name of ['user-agent', 'accept-language']) {
    const value = getRequestHeader(event, name)
    if (value) headers[name] = value
  }

  // Só repassar não basta: o BFF chama o `api.` pela rede pública, e a borda de
  // lá acrescenta o IP de SAÍDA deste processo à direita. Contando da direita, o
  // Django gravava esse IP (igual para todo visitante) como evidência de
  // consentimento. O segredo autoriza o Django a ler um salto a mais — e só a
  // quem o tem, senão qualquer cliente direto escolheria o IP que fica gravado.
  // Vem da config do servidor, nunca de cabeçalho do navegador.
  const proxySecret = String(config.djangoProxySecret || '')
  if (proxySecret) headers['x-shopman-proxy-secret'] = proxySecret

  if (isUnsafeMethod) {
    const origin = getRequestHeader(event, 'origin')
    const site = getRequestHeader(event, 'sec-fetch-site')
    if ((origin && origin !== getRequestURL(event).origin) || site === 'cross-site' || site === 'same-site') {
      throw createError({ statusCode: 403, statusMessage: 'Origem não autorizada.' })
    }
    headers.origin = djangoOrigin
    headers.referer = `${djangoOrigin}/`
  }

  const clientCsrfHeader = getRequestHeader(event, 'x-csrftoken') || getRequestHeader(event, 'x-csrf-token')
  const csrfCookie = csrfTokenFromCookieHeader(cookie)
  if (csrfCookie) headers['x-csrftoken'] = decodeURIComponent(csrfCookie)
  else if (clientCsrfHeader) headers['x-csrftoken'] = clientCsrfHeader

  // Duração da semente, em separado do total: só o primeiro pedido unsafe de um
  // navegador sem `csrftoken` ou sem sessão paga esta ida a mais, e o `bff;dur`
  // sozinho não distingue o clique 1 do clique 2.
  let seedTiming = ''
  // O link do entregador não usa sessão (o Django não confere CSRF ali): semear a
  // sessão e o `csrftoken` só deixaria cookie no celular dele.
  if (isUnsafeMethod && !courierLink && (!headers['x-csrftoken'] || !hasDjangoSession(cookie))) {
    const seedStarted = performance.now()
    const seed = await seedDjangoSession(event, djangoBaseUrl, cookie)
    seedTiming = `seed;dur=${Math.max(0, performance.now() - seedStarted).toFixed(2)}`
    cookie = seed.cookie
    if (cookie) headers.cookie = cookie
    if (seed.token) headers['x-csrftoken'] = seed.token
  }

  const body = ['GET', 'HEAD'].includes(method)
    ? undefined
    : await readRawBody(event, false)

  let response
  try {
    response = await $fetch.raw(target, {
      method,
      headers,
      body,
      ignoreResponseError: true,
      signal: AbortSignal.timeout(UPSTREAM_TIMEOUT_MS)
    })
  } catch (error) {
    // Sem resposta do Django: quem responde é o BFF, e diz qual dos dois casos foi.
    const timedOut = isUpstreamTimeout(error)
    const failureCode = ssrErrorCode(error)
    console.warn('[bff] upstream sem resposta', { path: normalizedPath, method, timedOut, failureCode: failureCode || 'unclassified' })
    setResponseHeader(event, 'server-timing', [
      `bff;dur=${Math.max(0, performance.now() - bffStarted).toFixed(2)}`,
      failureCode ? `upstream_error;desc="${failureCode}"` : ''
    ].filter(Boolean).join(', '))
    setResponseStatus(event, timedOut ? 504 : 502)
    setResponseHeader(event, 'content-type', 'application/json; charset=utf-8')
    return timedOut
      ? { detail: UPSTREAM_TIMEOUT_DETAIL, error_code: 'upstream_timeout' }
      : { detail: UPSTREAM_UNREACHABLE_DETAIL, error_code: 'upstream_unreachable' }
  }

  // Sanidade de contrato: o Django carimba /api/v1/ com X-API-Version; major
  // divergente vira warning estruturado no Nitro (server/utils/apiVersion.ts,
  // auto-importado) — nunca bloqueia a resposta.
  warnOnApiVersionMismatch(response.headers.get('x-api-version'), { path: normalizedPath })

  const upstreamServerTiming = response.headers.get('server-timing')
  const bffTiming = `bff;dur=${Math.max(0, performance.now() - bffStarted).toFixed(2)}`
  setResponseHeader(
    event,
    'server-timing',
    [upstreamServerTiming, seedTiming, bffTiming].filter(Boolean).join(', ')
  )

  const setCookie = response.headers.get('set-cookie')
  if (setCookie && !courierLink) {
    for (const cookieHeader of splitCookiesString(setCookie)) {
      appendResponseHeader(event, 'set-cookie', storefrontSetCookieHeader(cookieHeader))
    }
  }

  const retryAfter = response.headers.get('retry-after')
  if (retryAfter) event.node.res.setHeader('Retry-After', retryAfter)
  setResponseStatus(event, response.status)
  const contentTypeResponse = response.headers.get('content-type')
  if (shouldSanitizeHtmlError(response.status, contentTypeResponse, normalizedPath)) {
    setResponseHeader(event, 'content-type', 'application/json; charset=utf-8')
    return { detail: 'Não foi possível responder agora.' }
  }

  if (contentTypeResponse) setResponseHeader(event, 'content-type', contentTypeResponse)

  const contentDisposition = response.headers.get('content-disposition')
  if (contentDisposition) appendResponseHeader(event, 'content-disposition', contentDisposition)

  return response._data
}
