import { proxyEventStream } from '../../utils/eventStream'

// Rota SSE same-origin da espera da entrada pelo WhatsApp (#3810): /sse/entrar →
// streaming do canal da sessão deste navegador no Django. O aviso não leva nada: a
// tela pergunta o claim (o fetch canônico) e o poll dela segue como queda.
// Ver `whatsapp_login_events_view` em `shopman/storefront/api/whatsapp_verify.py`.
export default defineEventHandler(event => proxyEventStream(event, '/api/v1/auth/whatsapp/events/'))
