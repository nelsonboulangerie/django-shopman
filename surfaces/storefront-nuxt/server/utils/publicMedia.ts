import { getRequestURL, setResponseHeader, setResponseStatus, type H3Event } from 'h3'
import { resolveDjangoBaseUrl } from './djangoBaseUrl'
import { hasPathTraversal } from './djangoProxy'

const UPSTREAM_TIMEOUT_MS = 25_000
// O logotipo pode ser SVG: aberto direto no navegador, ele não roda nada em nome da loja.
const IMAGE_CONTENT_SECURITY_POLICY = "default-src 'none'; style-src 'unsafe-inline'; sandbox"

/**
 * `/media/<arquivo>`: o endereço fixo da foto que a equipe enviou (DEV-2026-1691). É ele
 * que fica no banco, no Google e nas redes. O Django lê o arquivo do balde fechado e diz
 * por quanto tempo a borda guarda; nada do visitante (cookie, consulta) vai junto.
 */
export async function servePublicMedia (event: H3Event): Promise<Uint8Array | string> {
  const path = getRequestURL(event).pathname.replace(/^.*?\/media\//, '')
  const refuse = (status: number) => {
    setResponseStatus(event, status)
    setResponseHeader(event, 'cache-control', 'no-store')
    return ''
  }
  if (!path || hasPathTraversal(path)) return refuse(404)
  const djangoBaseUrl = resolveDjangoBaseUrl(useRuntimeConfig(event).djangoBaseUrl)
  try {
    const upstream = await fetch(`${djangoBaseUrl}/api/v1/storefront/media/${path}`, {
      signal: AbortSignal.timeout(UPSTREAM_TIMEOUT_MS)
    })
    if (!upstream.ok) return refuse(upstream.status)
    const body = new Uint8Array(await upstream.arrayBuffer())
    setResponseHeader(event, 'content-type', upstream.headers.get('content-type') || 'application/octet-stream')
    setResponseHeader(event, 'cache-control', upstream.headers.get('cache-control') || 'no-store')
    setResponseHeader(event, 'content-length', body.byteLength)
    setResponseHeader(event, 'content-security-policy', IMAGE_CONTENT_SECURITY_POLICY)
    return body
  } catch (error) {
    console.warn('[bff] a foto não veio do servidor', { path, error })
    return refuse(502)
  }
}
