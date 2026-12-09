import type {
  AccountLoyalty,
  AccountSummary,
  Action,
  OrderHistoryItem
} from '~/types/shopman'
import { httpError } from '~/utils/httpError'

// Lógica pura da Conta. O contrato vem dos endpoints /api/v1/account/* (SAGRADO):
// a UI deriva apresentação aqui — nunca inventa estado. Sem dependência de Vue/Nuxt
// para ficar 100% testável (vitest).

// ── Saudação ───────────────────────────────────────────────────────────────
export function accountGreeting (firstName: string | null | undefined, prefix?: string | null): string {
  const name = (firstName || '').trim()
  const hello = (prefix || '').trim() || 'Olá'
  return name ? `${hello}, ${name}` : hello
}

// ── Fidelidade (vitrine de valor) ──────────────────────────────────────────
export interface LoyaltyStampSlot {
  index: number
  filled: boolean
}

export interface LoyaltyView {
  available: boolean
  tierDisplay: string
  pointsBalance: number
  stampsCurrent: number
  stampsTarget: number
  slots: LoyaltyStampSlot[]
  remaining: number
  cardComplete: boolean
  progressPercent: number
  stampsLabel: string
  hasStamps: boolean
  hasTransactions: boolean
}

// Selos da cartela: um slot por posição do alvo, preenchido até o atual.
// Usa stamps_range do backend (lista de posições) quando presente; senão deriva
// do alvo. Mantém a ordem e nunca passa do alvo.
export function loyaltyStampSlots (loyalty: Pick<AccountLoyalty, 'stamps_current' | 'stamps_target' | 'stamps_range'> | null | undefined): LoyaltyStampSlot[] {
  if (!loyalty) return []
  const target = Math.max(0, loyalty.stamps_target || 0)
  const current = Math.max(0, Math.min(loyalty.stamps_current || 0, target || loyalty.stamps_current || 0))
  const positions = Array.isArray(loyalty.stamps_range) && loyalty.stamps_range.length
    ? loyalty.stamps_range.slice()
    : Array.from({ length: target }, (_, i) => i + 1)
  return positions.map((position, i) => ({
    index: position,
    filled: i < current
  }))
}

export function loyaltyView (loyalty: AccountLoyalty | null | undefined): LoyaltyView {
  if (!loyalty) {
    return {
      available: false,
      tierDisplay: '',
      pointsBalance: 0,
      stampsCurrent: 0,
      stampsTarget: 0,
      slots: [],
      remaining: 0,
      cardComplete: false,
      progressPercent: 0,
      stampsLabel: '',
      hasStamps: false,
      hasTransactions: false
    }
  }
  const slots = loyaltyStampSlots(loyalty)
  const target = Math.max(0, loyalty.stamps_target || 0)
  const current = Math.max(0, Math.min(loyalty.stamps_current || 0, target || loyalty.stamps_current || 0))
  const remaining = Math.max(0, target - current)
  const cardComplete = target > 0 && current >= target
  const progressPercent = target > 0 ? Math.round((current / target) * 100) : 0
  return {
    available: true,
    tierDisplay: (loyalty.tier_display || '').trim(),
    pointsBalance: Math.max(0, loyalty.points_balance || 0),
    stampsCurrent: current,
    stampsTarget: target,
    slots,
    remaining,
    cardComplete,
    progressPercent,
    stampsLabel: loyaltyStampsLabel(remaining, cardComplete, target),
    hasStamps: slots.length > 0,
    hasTransactions: Array.isArray(loyalty.transactions) && loyalty.transactions.length > 0
  }
}

export function loyaltyStampsLabel (remaining: number, cardComplete: boolean, target: number): string {
  if (target <= 0) return ''
  if (cardComplete) return 'Cartela completa! Sua recompensa está pronta.'
  if (remaining === 1) return 'Falta 1 selo para a próxima recompensa'
  return `Faltam ${remaining} selos para a próxima recompensa`
}

// ── Pedidos ────────────────────────────────────────────────────────────────
// Acento do status na borda (mesma gramática do tracking: cor só na borda
// esquerda, painel neutro). Recebe o `status_tone` keyword do backend (o
// read-side carrega o tom; cada superfície traduz tom→classe — regra R-B).
export function orderStatusAccentClass (tone: string | null | undefined): string {
  switch (tone) {
    case 'success': return 'border-l-emerald-500'
    case 'warning': return 'border-l-amber-500'
    case 'danger': return 'border-l-destructive'
    case 'neutral': return 'border-l-muted-foreground/40'
    default: return 'border-l-blue-500'
  }
}

export function orderStatusDotClass (tone: string | null | undefined): string {
  switch (tone) {
    case 'success': return 'bg-emerald-500'
    case 'warning': return 'bg-amber-500'
    case 'danger': return 'bg-destructive'
    case 'neutral': return 'bg-muted-foreground/50'
    default: return 'bg-blue-500'
  }
}

// O botão que abre o pedido. "Acompanhar" é para o que ainda está andando; no
// pedido encerrado (entregue, cancelado) não há o que acompanhar: "Ver pedido".
export function orderOpenLabel (order: { is_active?: boolean }): string {
  return order.is_active ? 'Acompanhar' : 'Ver pedido'
}

export function orderOpenIcon (order: { is_active?: boolean }): string {
  return order.is_active ? 'lucide:radar' : 'lucide:receipt-text'
}

// O gesto de repetir tem um nome só na loja inteira ("Repetir pedido"), e ele vem
// do servidor, no rótulo da ação.
export function reorderActionFrom (order: Pick<OrderHistoryItem, 'actions'>): Action | null {
  return order.actions?.find(action => action.ref === 'reorder' && action.enabled) || null
}

// Frase de contagem: "2 pedidos em andamento (8 pedidos no total)". O que está
// em andamento lidera; sem nada ativo, só o total; sem nada, convite ao cardápio.
export function ordersCountLabel (active: number, total: number): string {
  const safeActive = Math.max(0, active || 0)
  const safeTotal = Math.max(safeActive, total || 0)
  if (safeTotal === 0) return 'Nenhum pedido ainda'
  const totalLabel = safeTotal === 1 ? '1 pedido no total' : `${safeTotal} pedidos no total`
  if (safeActive === 0) return safeTotal === 1 ? '1 pedido' : `${safeTotal} pedidos`
  const activeLabel = safeActive === 1 ? '1 pedido em andamento' : `${safeActive} pedidos em andamento`
  return `${activeLabel} (${totalLabel})`
}

// A regra "em andamento" tem dono único no backend (`is_active`, espelho de
// ACTIVE_STATUSES no serviço); aqui só se agrupa — nunca se reinterpreta status.
export function splitOrdersByActive (orders: OrderHistoryItem[]): { active: OrderHistoryItem[], past: OrderHistoryItem[] } {
  const active: OrderHistoryItem[] = []
  const past: OrderHistoryItem[] = []
  for (const order of orders) (order.is_active ? active : past).push(order)
  return { active, past }
}

// Pedido finalizado recua com elegância: menos saturação e opacidade, voltando
// ao vivo no hover/focus — legível nos dois temas, sem trocar a paleta.
export function orderRowEmphasisClass (isActive: boolean | undefined): string {
  return isActive
    ? ''
    : 'opacity-70 saturate-50 transition hover:opacity-100 hover:saturate-100 focus-within:opacity-100 focus-within:saturate-100'
}

export interface OrderFilterOption {
  value: 'todos' | 'ativos' | 'anteriores'
  label: string
}

export const ORDER_FILTER_OPTIONS: OrderFilterOption[] = [
  { value: 'todos', label: 'Todos' },
  { value: 'ativos', label: 'Em andamento' },
  { value: 'anteriores', label: 'Finalizados' }
]

// Vazio acolhedor por filtro — nunca um "nada aqui" seco.
export function ordersEmptyCopy (filter: 'todos' | 'ativos' | 'anteriores'): { title: string, message: string } {
  if (filter === 'ativos') {
    return {
      title: 'Nenhum pedido em andamento',
      message: 'Quando você fizer um pedido, ele aparece aqui para você acompanhar de pertinho.'
    }
  }
  if (filter === 'anteriores') {
    return {
      title: 'Nenhum pedido finalizado ainda',
      message: 'Seus pedidos concluídos ficam guardados aqui para você repetir quando quiser.'
    }
  }
  return {
    title: 'Você ainda não fez pedidos',
    message: 'Que tal começar? Escolha algo fresquinho no cardápio.'
  }
}

// ── Endereços ──────────────────────────────────────────────────────────────
export function addressSheetTitle (mode: 'create' | 'edit'): string {
  return mode === 'create' ? 'Adicionar endereço' : 'Editar endereço'
}

export function addressSheetDescription (mode: 'create' | 'edit'): string {
  return mode === 'create'
    ? 'Informe o local de entrega uma vez. Na próxima compra ele aparece pronto.'
    : 'Ajuste o que mudou e salve para os próximos pedidos.'
}

// ── Aparelhos confiáveis ───────────────────────────────────────────────────
export function deviceIcon (label: string | null | undefined): string {
  const normalized = (label || '').toLowerCase()
  if (normalized.includes('iphone') || normalized.includes('android')) return 'lucide:smartphone'
  if (normalized.includes('mac') || normalized.includes('windows')) return 'lucide:laptop'
  return 'lucide:monitor'
}

// ── Hub: cartões de navegação ──────────────────────────────────────────────
export interface AccountNavCard {
  to: string
  label: string
  description: string
  icon: string
  count: number | null
}

// Cartões da landing. Contagens derivadas do summary (quando conhecidas); o
// resto fica null (a sub-página carrega o detalhe). Toque grande, idosos first.
export function accountNavCards (summary: AccountSummary | null | undefined): AccountNavCard[] {
  return [
    {
      to: '/conta/pedidos',
      label: 'Pedidos',
      description: 'Histórico completo, acompanhar e repetir',
      icon: 'lucide:receipt',
      // Badge = o que pede atenção agora (ativos); sem ativos, cai para o total
      // (decisão pinada em accountPresentation.test.ts: o cartão é a porta do
      // histórico, e um badge vazio ali não ajudaria ninguém).
      count: summary ? summary.active_order_count || summary.total_order_count : null
    },
    {
      to: '/conta/enderecos',
      label: 'Endereços',
      description: 'Locais de entrega salvos',
      icon: 'lucide:map-pin',
      count: null
    },
    {
      to: '/conta/favoritos',
      label: 'Favoritos',
      description: 'Produtos que você salvou',
      icon: 'lucide:heart',
      count: null
    },
    {
      to: '/conta/perfil',
      label: 'Perfil',
      description: 'Seus dados de contato',
      icon: 'lucide:user-round',
      count: null
    },
    {
      to: '/conta/preferencias',
      label: 'Preferências',
      description: 'Alimentação e notificações',
      icon: 'lucide:sliders-horizontal',
      count: null
    },
    {
      to: '/conta/seguranca',
      label: 'Segurança e dados',
      description: 'Aparelhos, exportar e excluir',
      icon: 'lucide:shield-check',
      count: null
    }
  ]
}

// ── Recusa do perfil: motivo + saída ───────────────────────────────────────
//
// Salvar o perfil podia falhar por um motivo que o cliente resolve — o e-mail já
// é de outra conta — e a tela dizia "não foi possível salvar seu perfil agora",
// que manda tentar de novo o que tentar de novo não conserta. O backend passou a
// nomear a recusa (`error_code`, `field`, `actions`); aqui ela vira o que a tela
// mostra: a frase, o campo que fica marcado, e os caminhos.
//
// ⚠️ As saídas vêm do servidor e são deliberadamente ANÔNIMAS: a loja nunca diz
// de quem é o e-mail. Entrar (se a conta for sua, o OTP prova) ou falar com a
// padaria (se não for, quem resolve é gente).
export interface ProfileIssue {
  message: string
  field: string
  actions: Action[]
}

export function profileIssueFrom (
  body: Record<string, unknown> | null | undefined,
  fallback: string
): ProfileIssue {
  const detail = typeof body?.detail === 'string' ? body.detail.trim() : ''
  const field = typeof body?.field === 'string' ? body.field.trim() : ''
  const rawActions = Array.isArray(body?.actions) ? (body.actions as Action[]) : []
  return {
    message: detail || fallback,
    field,
    // Ação sem rótulo ou sem destino não é saída nenhuma — não vai para a tela.
    actions: rawActions.filter(action => Boolean(action?.label) && Boolean(action?.href))
  }
}

// Link interno abre na navegação do app; `external` (WhatsApp) sai do app.
export function profileActionIsExternal (action: Pick<Action, 'kind' | 'href'>): boolean {
  return action.kind === 'external' || /^https?:\/\//.test(action.href || '')
}

// A conta excluída (#3242): o fim do gesto mais grave da conta não é silêncio. Repete o que a
// Política de Privacidade promete (seção "Por quanto tempo"), nada a mais: o que se apaga, e
// que pedidos e notas ficam pelo prazo da lei fiscal sem apontar para a pessoa.
export const ACCOUNT_DELETED_MESSAGE =
  'Pronto, sua conta foi excluída. Apagamos seu nome, telefone, e-mail, endereços e preferências. ' +
  'Os pedidos já feitos ficam guardados pelo prazo da lei fiscal, sem nenhum dado seu.'

// ── Confirmação por código ─────────────────────────────────────────────────
// A API recusa com 403 `step_up_required` quando a sessão só conhece o número (link
// encaminhado) e o gesto mexe no cadastro. Quem decide é o servidor; a tela só reconhece a
// recusa para oferecer o código em vez de um beco (#3451).
export function isStepUpRequired (error: unknown): boolean {
  return httpError(error).data?.code === 'step_up_required'
}
