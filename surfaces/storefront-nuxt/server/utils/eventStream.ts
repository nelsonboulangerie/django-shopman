import {
  getRequestHeader,
  setResponseHeader,
  setResponseStatus,
  type H3Event
} from 'h3'
import { resolveDjangoBaseUrl } from './djangoBaseUrl'

// O Django manda keep-alive a cada 20 s (django-eventstream). 60 s é o triplo:
// três keep-alives perdidos significam upstream mudo, não stream ocioso. O prazo
// de conexão cobre o Django que aceita o TCP e não responde cabeçalho.
const UPSTREAM_CONNECT_TIMEOUT_MS = 15_000
const UPSTREAM_IDLE_TIMEOUT_MS = 60_000

// Proxy SSE same-origin genérico (reutilizável cross-surface). O EventSource do
// app conecta em uma rota /sse/... do BFF e aqui repassamos o cookie de sessão e
// fazemos streaming do eventstream do Django, sem materializar o corpo.
//
// Same-origin de propósito: não há CORS no projeto e o cookie `.boulangerie`
// viaja no proxy. Diferente do proxyDjangoApi (que bufferiza), SSE é corpo
// infinito — precisa de `fetch` nativo devolvendo o ReadableStream. Se o Django
// recusar (404 p/ não-autorizado), propagamos o status para o EventSource falhar
// de vez (não reconecta) e a página seguir no fallback (poll).
//
// Mesmo transporte do operator-kit (server/utils/eventStream.ts de lá): a loja não
// estende a layer, então o `followUpstream` mora aqui também (#3673).
//
// Ver ADR SSE-first (docs/decisions) — a preferência é push por SSE em cima de um
// fetch canônico que continua sendo a fonte da verdade.
export async function proxyEventStream (
  event: H3Event,
  upstreamPath: string
): Promise<ReadableStream<Uint8Array> | string> {
  const config = useRuntimeConfig(event)
  const djangoBaseUrl = resolveDjangoBaseUrl(config.djangoBaseUrl)

  const controller = new AbortController()
  // Cliente fechou o EventSource (troca de página/aba) → aborta o upstream para o
  // Django derrubar a inscrição em vez de deixar uma conexão pendurada.
  event.node.req.on('close', () => controller.abort())

  const target = `${djangoBaseUrl}${upstreamPath}`
  const headers: Record<string, string> = { accept: 'text/event-stream' }

  const cookie = getRequestHeader(event, 'cookie')
  if (cookie) headers.cookie = cookie

  // Resume após reconexão do EventSource, quando o canal é reliable.
  const lastEventId = getRequestHeader(event, 'last-event-id')
  if (lastEventId) headers['last-event-id'] = lastEventId

  let upstream: Response
  const connectTimeout = setTimeout(
    () => controller.abort(),
    UPSTREAM_CONNECT_TIMEOUT_MS
  )
  try {
    upstream = await fetch(target, { method: 'GET', headers, signal: controller.signal })
  } catch {
    // Django fora do ar, rede caiu ou não respondeu no prazo → 502; o fallback
    // da página cobre a lacuna.
    setResponseStatus(event, 502)
    return ''
  } finally {
    clearTimeout(connectTimeout)
  }

  if (!upstream.ok || !upstream.body) {
    setResponseStatus(event, upstream.status || 502)
    return ''
  }

  setResponseHeader(event, 'content-type', 'text/event-stream')
  setResponseHeader(event, 'cache-control', 'no-cache, no-transform')
  setResponseHeader(event, 'connection', 'keep-alive')
  // Desliga o buffering de proxies (nginx) para o SSE fluir em tempo real.
  setResponseHeader(event, 'x-accel-buffering', 'no')
  return followUpstream(upstream.body, event, controller)
}

/**
 * O corpo do upstream, repassado pedaço a pedaço, que DERRUBA a resposta quando o
 * upstream morre no meio do stream (Django parado, deploy, rede). Devolver o
 * `upstream.body` cru não basta: no h3 1.15 o erro do stream não chega ao navegador e
 * a conexão fica aberta, muda; o EventSource não vê erro, não reconecta, e a página
 * fica sem push até recarregar (medido no operator-kit em 26/11, WP-F15; #3673).
 * Destruída a resposta, o EventSource reconecta e o poll segura a tela no meio tempo.
 * O fim limpo segue igual.
 *
 * O prazo de silêncio cobre o upstream que fica mudo sem fechar o TCP: sem evento
 * nem keep-alive por `UPSTREAM_IDLE_TIMEOUT_MS`, aborta e derruba a resposta para o
 * EventSource reconectar. Cada pedaço rearma o prazo.
 */
function followUpstream (
  body: ReadableStream<Uint8Array>,
  event: H3Event,
  controller: AbortController
): ReadableStream<Uint8Array> {
  const reader = body.getReader()
  let idleTimeout: ReturnType<typeof setTimeout> | undefined
  let idleExpired = false

  const clearIdle = () => {
    if (idleTimeout !== undefined) {
      clearTimeout(idleTimeout)
      idleTimeout = undefined
    }
  }

  const armIdle = (stream: ReadableStreamDefaultController<Uint8Array>) => {
    clearIdle()
    idleTimeout = setTimeout(() => {
      idleTimeout = undefined
      idleExpired = true
      controller.abort()
      stream.error(new Error('SSE upstream idle timeout'))
      event.node.res.destroy()
    }, UPSTREAM_IDLE_TIMEOUT_MS)
  }

  return new ReadableStream<Uint8Array>({
    start (stream) {
      armIdle(stream)
    },
    async pull (stream) {
      try {
        const { done, value } = await reader.read()
        if (done) {
          clearIdle()
          stream.close()
        } else {
          armIdle(stream)
          stream.enqueue(value)
        }
      } catch (err) {
        clearIdle()
        if (!idleExpired) {
          stream.error(err)
          event.node.res.destroy()
        }
      }
    },
    cancel (reason) {
      clearIdle()
      controller.abort()
      return reader.cancel(reason)
    }
  })
}
