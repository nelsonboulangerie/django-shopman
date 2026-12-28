// Recusa do envio por mudança na conta durante o checkout (#3286).
//
// A API manda a frase da casa e o `error_code`; a tela decide a saída, que depende
// da causa: a sessão que caiu pede entrar, a identidade que mudou
// pede entrar de novo, e a conta inativa ou a
// sacola anonimizada pedem falar com a loja. Antes, a frase do Core caía no toast
// genérico, sem caminho.

export const SIGN_IN_AGAIN_HREF = '/entrar?next=/finalizar'

export type CheckoutAccountRefusalKind =
  | 'authentication_required'
  | 'customer_inactive'
  | 'customer_identity_changed'
  | 'customer_identity_ambiguous'
  | 'customer_identity_mismatch'
  | 'session_anonymized'
  | 'locked'

export interface CheckoutAccountAction {
  label: string
  to?: string
  href?: string
  target?: string
}

export interface CheckoutAccountRefusal {
  kind: CheckoutAccountRefusalKind
  message: string
  action: CheckoutAccountAction
}

const IDENTITY_KINDS: CheckoutAccountRefusalKind[] = [
  'customer_identity_changed',
  'customer_identity_ambiguous',
  'customer_identity_mismatch'
]

const FALLBACK: Record<CheckoutAccountRefusalKind, string> = {
  authentication_required: 'Entre por telefone para continuar.',
  customer_inactive: 'Sua conta não está ativa. O pedido não foi enviado.',
  customer_identity_changed: 'Seus dados mudaram durante o envio. O pedido não foi enviado.',
  customer_identity_ambiguous: 'Seus dados mudaram durante o envio. O pedido não foi enviado.',
  customer_identity_mismatch: 'Seus dados mudaram durante o envio. O pedido não foi enviado.',
  session_anonymized: 'Sua conta foi excluída e esta sacola não pode mais ser usada. O pedido não foi enviado.',
  locked: 'Esta sacola não pode ser alterada. O pedido não foi enviado.'
}

function isKind (value: unknown): value is CheckoutAccountRefusalKind {
  return typeof value === 'string' && value in FALLBACK
}

function supportAction (supportUrl: string | undefined): CheckoutAccountAction {
  const href = (supportUrl || '').trim()
  if (/^https?:\/\//.test(href)) {
    return { label: 'Falar com a loja', href, target: '_blank' }
  }
  // Sem o WhatsApp da casa, a saída segura é recomeçar pelo cardápio: a sacola
  // desta conta não pode mais ser enviada.
  return { label: 'Ver o cardápio', to: '/menu' }
}

export function checkoutAccountRefusal (data: unknown, supportUrl?: string): CheckoutAccountRefusal | null {
  if (!data || typeof data !== 'object') return null
  const body = data as Record<string, unknown>
  const kind = body.error_code
  if (!isKind(kind)) return null
  const detail = typeof body.detail === 'string' ? body.detail.trim() : ''
  const message = detail || FALLBACK[kind]
  // A sessão caiu entre a revisão e o envio: a sacola e o rascunho ficam, falta entrar.
  if (kind === 'authentication_required') {
    return { kind, message, action: { label: 'Entrar', to: SIGN_IN_AGAIN_HREF } }
  }
  if (IDENTITY_KINDS.includes(kind)) {
    return { kind, message, action: { label: 'Entrar de novo', to: SIGN_IN_AGAIN_HREF } }
  }
  return { kind, message, action: supportAction(supportUrl) }
}
