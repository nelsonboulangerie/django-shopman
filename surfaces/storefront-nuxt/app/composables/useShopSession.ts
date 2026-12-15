import type { HomeNoticeProjection, OmotenashiProjection, OpeningHoursEntry, PublicConfigProjection, ShopProjection, ShopStatusProjection } from '~/types/shopman'
import { removeCheckoutDraft } from '~/utils/checkoutDraft'
import { NELSON_FALLBACK_SHOP } from '~/utils/nelsonFallback'

interface ShopSessionState {
  customerName: string | null
  customerPhone: string | null
  isAuthenticated: boolean
  // O gate de boas-vindas do login é SÓ o nome (vazio/importado sujo).
  requiresWelcome: boolean
  welcomeAsksName: boolean
  // A pergunta de novidades (nunca respondida) não abre o gate: sobe como sheet
  // na página de destino (MarketingPromptSheet) e se apaga ao ser respondida.
  // Alimentada pela home (toda visita) e pelo payload de sessão do login.
  welcomeAsksMarketing: boolean
  // Respondida ou fechada nesta sessão de navegador: nenhuma resposta tardia do
  // servidor (home ou sessão lidas antes do carimbo) a traz de volta.
  marketingPromptAnswered: boolean
  welcomeSuggestedName: string | null
  lastOrderRef: string | null
  shop: ShopProjection | null
  shopStatus: ShopStatusProjection | null
  homeNotices: HomeNoticeProjection[]
  openingHours: OpeningHoursEntry[]
  omotenashi: OmotenashiProjection | null
  publicConfig: PublicConfigProjection | null
}

interface AuthSessionProjection {
  is_authenticated: boolean
  customer_ref?: string
  customer_name?: string
  customer_phone?: string
  customer_email?: string
  requires_welcome?: boolean
  welcome_asks_name?: boolean
  welcome_asks_marketing?: boolean
  welcome_suggested_name?: string
}

function cleanOptionalText (value: unknown): string | null {
  if (typeof value !== 'string') return null
  const trimmed = value.trim()
  if (!trimmed || trimmed.toLowerCase() === 'null') return null
  return trimmed
}

function emptyState (): ShopSessionState {
  return {
    customerName: null,
    customerPhone: null,
    isAuthenticated: false,
    requiresWelcome: false,
    welcomeAsksName: false,
    welcomeAsksMarketing: false,
    marketingPromptAnswered: false,
    welcomeSuggestedName: null,
    lastOrderRef: null,
    shop: NELSON_FALLBACK_SHOP,
    shopStatus: null,
    homeNotices: [],
    openingHours: [],
    omotenashi: null,
    publicConfig: null
  }
}

export function useShopSession () {
  const state = useState<ShopSessionState>('shopman-session', emptyState)

  function setFromHome (home: {
    omotenashi: OmotenashiProjection
    shop: ShopProjection
    shop_status: ShopStatusProjection
    notices?: HomeNoticeProjection[]
    opening_hours?: OpeningHoursEntry[]
    last_order_ref?: string | null
    public_config?: PublicConfigProjection
  } | null | undefined, options?: { preserveAuthenticated?: boolean }) {
    if (!home) return
    const homeAuthenticated = home.omotenashi.audience !== 'anon'
    const preserveAuthenticated = !!options?.preserveAuthenticated && state.value.isAuthenticated && !homeAuthenticated
    const keepIdentity = homeAuthenticated || preserveAuthenticated
    state.value = {
      ...state.value,
      customerName: homeAuthenticated
        ? cleanOptionalText(home.omotenashi.customer_name)
        : preserveAuthenticated ? state.value.customerName : null,
      customerPhone: keepIdentity ? state.value.customerPhone : null,
      isAuthenticated: keepIdentity,
      requiresWelcome: keepIdentity ? state.value.requiresWelcome : false,
      welcomeAsksName: keepIdentity ? state.value.welcomeAsksName : false,
      // A home é a fonte da pergunta para quem não passa pelo login (aparelho
      // reconhecido): autenticada, ela manda; anônima preservada, mantém.
      welcomeAsksMarketing: homeAuthenticated
        ? !state.value.marketingPromptAnswered && !!home.omotenashi.marketing_prompt_pending
        : preserveAuthenticated ? state.value.welcomeAsksMarketing : false,
      welcomeSuggestedName: keepIdentity ? state.value.welcomeSuggestedName : null,
      lastOrderRef: homeAuthenticated
        ? home.last_order_ref ?? null
        : preserveAuthenticated ? state.value.lastOrderRef : null,
      shop: home.shop,
      shopStatus: home.shop_status,
      homeNotices: home.notices || [],
      openingHours: home.opening_hours || [],
      omotenashi: home.omotenashi,
      publicConfig: home.public_config || state.value.publicConfig
    }
  }

  function setFromAuthSession (session: Partial<AuthSessionProjection> | null | undefined) {
    if (!session) return
    if (!session.is_authenticated) {
      state.value = {
        ...state.value,
        customerName: null,
        customerPhone: null,
        isAuthenticated: false,
        requiresWelcome: false,
        welcomeAsksName: false,
        welcomeAsksMarketing: false,
        welcomeSuggestedName: null,
        lastOrderRef: null
      }
      return
    }
    // Payload antigo (só `requires_welcome`, sem os `asks_*`): era o nome que faltava.
    const asksName = session.welcome_asks_name ?? !!session.requires_welcome
    state.value = {
      ...state.value,
      customerName: cleanOptionalText(session.customer_name),
      customerPhone: cleanOptionalText(session.customer_phone) || state.value.customerPhone,
      isAuthenticated: true,
      requiresWelcome: !!session.requires_welcome || asksName,
      welcomeAsksName: asksName,
      welcomeAsksMarketing: !state.value.marketingPromptAnswered && !!session.welcome_asks_marketing,
      welcomeSuggestedName: cleanOptionalText(session.welcome_suggested_name)
    }
  }

  function setIdentity (next: { name?: string | null, phone?: string | null, isAuthenticated?: boolean, requiresWelcome?: boolean }) {
    const requiresWelcome = next.requiresWelcome ?? state.value.requiresWelcome
    state.value = {
      ...state.value,
      customerName: next.name ?? state.value.customerName,
      customerPhone: next.phone ?? state.value.customerPhone,
      isAuthenticated: next.isAuthenticated ?? state.value.isAuthenticated,
      // Gate respondido (nome confirmado ou deixado para depois): o passo não
      // deve reaparecer nesta sessão. A pergunta de novidades é independente.
      requiresWelcome,
      welcomeAsksName: requiresWelcome ? state.value.welcomeAsksName : false
    }
  }

  // O sheet de novidades foi respondido ou fechado: não volta nesta sessão,
  // mesmo que o carimbo no servidor tenha falhado (não se insiste).
  function markMarketingPromptAnswered () {
    state.value = { ...state.value, welcomeAsksMarketing: false, marketingPromptAnswered: true }
  }

  // Sair da conta (e excluir a conta) passa por aqui: o que este navegador guardou
  // da pessoa vai junto, para o próximo a usar o aparelho encontrar o checkout vazio.
  function reset () {
    if (import.meta.client) {
      removeCheckoutDraft()
      try {
        for (const key of Object.keys(sessionStorage)) {
          if (key.startsWith('shopman-intention:')) sessionStorage.removeItem(key)
        }
      } catch { /* silêncio-deliberado: storage indisponível, nada foi guardado nele */ }
    }
    state.value = emptyState()
  }

  const customerName = computed(() => state.value.customerName)
  const customerPhone = computed(() => state.value.customerPhone)
  const isAuthenticated = computed(() => state.value.isAuthenticated)
  const requiresWelcome = computed(() => state.value.requiresWelcome)
  const welcomeAsksName = computed(() => state.value.welcomeAsksName)
  const welcomeAsksMarketing = computed(() => state.value.welcomeAsksMarketing)
  const welcomeSuggestedName = computed(() => state.value.welcomeSuggestedName)
  const lastOrderRef = computed(() => state.value.lastOrderRef)
  const shop = computed(() => state.value.shop)
  const shopStatus = computed(() => state.value.shopStatus)
  const homeNotices = computed(() => state.value.homeNotices)
  const openingHours = computed(() => state.value.openingHours)
  const omotenashi = computed(() => state.value.omotenashi)
  const publicConfig = computed(() => state.value.publicConfig)

  return {
    state,
    customerName,
    customerPhone,
    isAuthenticated,
    requiresWelcome,
    welcomeAsksName,
    welcomeAsksMarketing,
    welcomeSuggestedName,
    lastOrderRef,
    shop,
    shopStatus,
    homeNotices,
    openingHours,
    omotenashi,
    publicConfig,
    setFromHome,
    setFromAuthSession,
    setIdentity,
    markMarketingPromptAnswered,
    reset
  }
}
