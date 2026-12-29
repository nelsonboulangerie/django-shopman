<script setup lang="ts">
import {
  FILTERED_SECTION_VALUE,
  availableOnlyHint,
  availableOnlySections,
  buildSectionsBySku,
  choiceGroupsByName,
  collectionDisplayLabel,
  compatibleItems,
  dietaryCounts,
  dietaryFilterHint,
  mayContainNames,
  uninformedWhat,
  dynamicCollectionPublicSlug,
  filteredSections,
  hiddenUnavailableCount,
  orderableItems,
  resolveCatalogSections,
  resolveSectionRefFromParam,
  sectionEntries,
  uniqueItemsBySku
} from '~/presentation/menu'
import {
  catalogFromStructureSnapshot,
  continuumFeatureEnabled,
  isCatalogStructureSnapshot,
  installCatalogStructureSnapshot
} from '~/presentation/continuumCatalog'
import { collectionJsonLd, jsonLdText, listingDescription, sitePageSeo } from '~/presentation/seo'
// EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
import { useElementSize } from '@vueuse/core'

import { initialMenuDay, isTodayChoice, needsDayBeforeAdd, shortDayLabel, showsDayStep } from '~/presentation/menuDay'
import type { CatalogStructureState } from '~/types/continuum'
import type { CartDayChangeRefusal, CatalogResponse, ProductMutationMeta, ProductOptionSelection } from '~/types/shopman'

const apiPath = useShopmanApiPath()
const { openSearch } = useSearchOverlay()
const router = useRouter()
const session = useShopSession()
const { site: siteSeo, ready: siteSeoReady } = useSiteSeo()
const runtimeConfig = useRuntimeConfig()
const continuumEnabled = continuumFeatureEnabled(runtimeConfig.public.continuumCatalogEnabled)
const continuum = continuumEnabled
  ? await useContinuousProjection<CatalogStructureState>({
      key: 'storefront-menu-continuum-v0.2',
      path: '/api/v1/storefront/continuum/v0.2/catalog-structure/',
      enabled: true,
      accepts: isCatalogStructureSnapshot,
      install: installCatalogStructureSnapshot,
      pollMs: 30_000
    })
  : null
const structureCatalog = computed(() => catalogFromStructureSnapshot(continuum?.data.value))
// EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
// B (OC-33 B1, direção E2 do dono, 25/11/2026): quem só olha não é interrompido. O
// primeiro "+" com a casa fechada abre a folha "Quando"; com o dia escolhido, o
// cardápio lê aquele dia (`?date=`; hoje com data é o de sempre no servidor, X13) e o
// dia vira a etapa feita do checkout no topo da lista.
const { is: menuExperienceIs } = useExperience('cardapio-dia-primeiro')
// EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
const dayFirst = computed(() => menuExperienceIs('b'))
// EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
const chosenMenuDay = useChosenMenuDay()
// EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
const menuDayRoute = useRoute()
// EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
if (dayFirst.value && typeof menuDayRoute.query.dia === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(menuDayRoute.query.dia)) {
  chosenMenuDay.value = menuDayRoute.query.dia
}
// EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
// Sem dia, a query é `undefined`, nunca `{}`: o servidor já começou a ler o cardápio
// antes do shell chegar (`server/plugins/ssrRead.ts`), e o `reuseSsrRead` só reaproveita
// essa leitura quando a página não manda query. Um `{}` é "query" para ele, e o SSR fazia
// um segundo GET do cardápio (o contrato `tests/ssr/ssrRead.test.mjs`). Na A, a leitura
// fica idêntica à do main: sem query, a mesma chave no servidor e no cliente.
const menuQuery = computed((): Record<string, string> | undefined => (
  dayFirst.value && chosenMenuDay.value ? { date: chosenMenuDay.value } : undefined
))
// Se o snapshot falhar ou estiver desligado, o SSR volta integralmente ao menu
// canônico. Com snapshot utilizável, preço/estoque/sessão convergem no cliente.
const canonicalOnServer = import.meta.server && (!continuumEnabled || !structureCatalog.value)
const {
  data,
  pending: canonicalPending,
  error: canonicalError,
  refresh: refreshCanonical
} = await useFetch<CatalogResponse>(apiPath('/api/v1/storefront/catalog/'), {
  credentials: 'include',
  // EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
  // No servidor, resolvida uma vez antes da leitura (nada muda a query depois no SSR);
  // no cliente, o dia escolhido segue reativo.
  query: import.meta.server ? menuQuery.value : menuQuery,
  $fetch: useStorefrontPageFetch(),
  server: canonicalOnServer,
  lazy: import.meta.client || !canonicalOnServer
})
await siteSeoReady
// Loja viva (WP-L04): disponibilidade e preço dos cards mudam sozinhos. A estrutura
// (seções, ordem) segue no ritmo próprio do snapshot; aqui só a leitura canônica.
useLiveRevalidate(
  data,
  // EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
  () => $fetch<CatalogResponse>(apiPath('/api/v1/storefront/catalog/'), { credentials: 'include', query: menuQuery.value }),
  // EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
  // A releitura que saiu com um dia e volta depois de a cliente escolher outro é
  // descartada: o cardápio de quinta não pode cobrir a escolha de sexta.
  { minIntervalMs: LIVE_CATALOG_MIN_INTERVAL_MS, scope: () => menuQuery.value?.date || '' }
)

const catalog = computed(() => data.value?.catalog || structureCatalog.value || null)
const pending = computed(() => !catalog.value && (canonicalPending.value || continuum?.pending.value))
const error = computed(() => !catalog.value ? (canonicalError.value || continuum?.error.value) : null)
const continuumPending = computed(() => !!structureCatalog.value && !data.value?.catalog)
const continuumFailed = computed(() => continuumPending.value && !!canonicalError.value)
// Um só narrador da espera: o aviso de navegação cobre a espera inteira, da
// vitrine ("Abrindo o cardápio…") à confirmação de preços e disponibilidade,
// trocando só a frase. A falha da confirmação não é espera: sai do aviso e fica
// na página, com "Tentar de novo".
const confirmingCatalog = computed(() => continuumPending.value && !continuumFailed.value)
usePageContentPending(
  () => pending.value || confirmingCatalog.value,
  () => confirmingCatalog.value
    ? { title: 'Confirmando preços e disponibilidade…', detail: 'Só um instante.' }
    : null
)

async function refresh () {
  await Promise.all([
    continuum?.refresh(),
    refreshCanonical()
  ])
}

requireContentOnSsr(error.value, !!catalog.value, 'Cardápio')

// EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
// O dia em que o cardápio abre: o da URL, o guardado na aba ou o da sacola. Sem
// nenhum, o cardápio é o de sempre, e ninguém é interrompido.
const { cart: menuCart, changeCartDay, setSkuQty, addLineWithOptions } = useCartState()
// EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
const menuDays = computed(() => catalog.value?.days || null)
// EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
watch([dayFirst, menuDays], ([enabled, days]) => {
  if (!enabled || !days) return
  const resolved = initialMenuDay(days, [chosenMenuDay.value, menuCart.value.day?.date])
  if (resolved !== chosenMenuDay.value) chosenMenuDay.value = resolved
}, { immediate: true })
// EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
// Dia que o servidor recusou (passou, a casa fechou): volta ao cardápio de sempre.
watch(canonicalError, failure => {
  if (dayFirst.value && failure && chosenMenuDay.value) chosenMenuDay.value = ''
})
// EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
const menuOnDay = computed(() => dayFirst.value && !!chosenMenuDay.value && !isTodayChoice(menuDays.value, chosenMenuDay.value))
// EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
const dayStepSummary = computed(() => (
  dayFirst.value && showsDayStep(menuDays.value, chosenMenuDay.value) ? shortDayLabel(chosenMenuDay.value) : ''
))

// EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
// A folha "Quando": no primeiro "+" (modo "add", com o item esperando) e no "Editar"
// da etapa feita (modo "change": a sacola inteira muda de dia, ou nada muda).
const daySheetOpen = ref(false)
// EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
const pendingAdd = ref<{ meta: ProductMutationMeta, qty: number, options?: ProductOptionSelection[] } | null>(null)
// EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
const dayChangeRefusal = ref<CartDayChangeRefusal | null>(null)
// EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
const dayChangeError = ref('')
// EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
const dayChanging = ref(false)

// EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
provideMenuDay({
  date: computed(() => (dayFirst.value ? chosenMenuDay.value : '')),
  onDay: menuOnDay,
  ask: (meta, qty, options) => {
    if (!dayFirst.value || !needsDayBeforeAdd(menuDays.value, chosenMenuDay.value)) return false
    pendingAdd.value = { meta, qty, options }
    openDaySheet()
    return true
  }
})

// EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
function openDaySheet () {
  dayChangeRefusal.value = null
  dayChangeError.value = ''
  daySheetOpen.value = true
}

// EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
// "Editar" na sacola leva a `/menu?trocar=1`: a folha abre com o dia da sacola marcado.
if (dayFirst.value && menuDayRoute.query.trocar === '1') onMounted(openDaySheet)

// EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
function settleMenuDay (value: string) {
  chosenMenuDay.value = value
  dayChangeRefusal.value = null
  dayChangeError.value = ''
  daySheetOpen.value = false
  const { trocar: _closedSheet, ...query } = menuDayRoute.query
  void router.replace({ query: { ...query, dia: value } })
}

// EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
// Com a sacola cheia, trocar o dia é um comando só do servidor (X3, X4): a sacola
// inteira vai para o dia novo, ou nada muda e o que não dá vem nomeado.
async function moveCartTo (value: string, without: string[] = []) {
  dayChanging.value = true
  dayChangeError.value = ''
  try {
    await changeCartDay(value, without)
    settleMenuDay(value)
  } catch (failure: unknown) {
    const { status, data } = httpError(failure)
    if (status === 409 && data?.error_code === 'cart_day_change_refused') {
      dayChangeRefusal.value = data as unknown as CartDayChangeRefusal
    } else {
      dayChangeRefusal.value = null
      dayChangeError.value = String(data?.detail || 'Não conseguimos trocar o dia agora. Tente de novo.')
    }
  } finally {
    dayChanging.value = false
  }
}

// EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
async function confirmDay (value: string) {
  const cartDayNow = menuCart.value.is_empty ? '' : (menuCart.value.day?.date || menuDays.value?.today || '')
  if (cartDayNow && value !== cartDayNow) {
    await moveCartTo(value)
    return
  }
  settleMenuDay(value)
  const pending = pendingAdd.value
  pendingAdd.value = null
  if (!pending) return
  const meta = { ...pending.meta, date: value }
  // silêncio-deliberado: o erro do Adicionar já tem a tela dele (a folha de substitutos, o aviso da sacola).
  if (pending.options) void addLineWithOptions(meta, pending.qty, pending.options).catch(() => {})
  else void setSkuQty(meta, pending.qty).catch(() => {}) // silêncio-deliberado: idem acima
}

// EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
function proceedWithoutRefused () {
  const refusal = dayChangeRefusal.value
  if (refusal) void moveCartTo(refusal.date, refusal.items.map(item => item.ref || item.sku))
}

// EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
function keepCartDay () {
  dayChangeRefusal.value = null
  daySheetOpen.value = false
}

// EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
// A etapa feita some ao descer a lista e volta ao subir (não fica presa no topo).
// Mostrar ou esconder a etapa muda a altura do cabeçalho, e o navegador compensa a
// rolagem (scroll anchoring) com um evento de scroll que não é gesto da cliente: por um
// instante depois de cada troca, a posição só é anotada, para a etapa não piscar de volta.
const dayStepVisible = ref(true)
// EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
// A etapa fica logo abaixo da faixa de latão, fora dela (a faixa troca as cores da casa
// pelas suas): o topo fixo dela é o fim da faixa, que muda de altura com a largura.
const menuFilterbar = ref<HTMLElement | null>(null)
// EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
const { height: menuFilterbarHeight } = useElementSize(menuFilterbar, undefined, { box: 'border-box' })
// EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
let lastScrollY = 0
// EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
let dayStepSettlingUntil = 0
// EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
if (import.meta.client) {
  useEventListener(window, 'scroll', () => {
    const y = window.scrollY
    if (performance.now() < dayStepSettlingUntil) {
      lastScrollY = y
      return
    }
    if (Math.abs(y - lastScrollY) < 8) return
    const visible = y < 80 || y < lastScrollY
    lastScrollY = y
    if (visible === dayStepVisible.value) return
    dayStepVisible.value = visible
    dayStepSettlingUntil = performance.now() + 250
  }, { passive: true })
}

const route = useRoute()
const activeSection = ref('all')
const pillRailTailWidth = ref(160)
const appliedFilterKeys = ref<string[]>([])
// "Só compatível com minhas preferências" (WP-5): off por padrão; esconde itens
// com aviso dietético, de forma transparente e reversível (contador de ocultos).
const dietaryFilterOn = ref(false)
// O item sem lista de alérgenos conferida também sai (#5851); este gesto o traz de volta, marcado.
const showUninformed = ref(false)
// O item que PODE conter o que o cliente evita sai com motivo e gesto próprios.
const showMayContain = ref(false)
watch(dietaryFilterOn, () => { showUninformed.value = false; showMayContain.value = false })
// "Mostrar só disponíveis": padrão da casa (Admin), escolha do cliente vence.
const { availableOnly, setAvailableOnly } = useAvailableOnly()

const sections = computed(() => resolveCatalogSections(catalog.value))
const allItems = computed(() => catalog.value?.items || [])
const uniqueItems = computed(() => uniqueItemsBySku(allItems.value))
const favoriteRef = computed(() => catalog.value?.favorite_category_ref || '')
const hasAppliedFilters = computed(() => appliedFilterKeys.value.length > 0)
// Enquanto a leitura canônica não chega, o topo do cardápio (a chave de disponíveis
// e as seções vivas) fica guardado, para o conteúdo não saltar quando ela chegar.
// Só na visão inteira: com seção ou filtro escolhido, o topo é outro.
const reservesTop = computed(() => confirmingCatalog.value && activeSection.value === 'all' && !hasAppliedFilters.value)
const sectionsBySku = computed(() => buildSectionsBySku(sections.value))
// Cartões de escolha (mesmo `choice_group`): o grupo inteiro do cardápio, para o
// cartão abrir a mesma escolha em qualquer seção onde aparece.
// Com a chave ligada, a opção indisponível sai da escolha (e o grupo que fica
// com uma opção só volta a ser item).
const choiceGroups = computed(() => {
  const items = availableOnly.value ? orderableItems(allItems.value) : allItems.value
  return choiceGroupsByName(dietaryFilterOn.value ? compatibleItems(items, showUninformed.value, showMayContain.value) : items)
})
// A chave aparece porque o cliente marcou restrição, haja ou não conflito nesta lista. Ligada, ela fica até ele
// desligar: o filtro nunca esconde item sem dizer quantos e sem o gesto que os traz de volta (#5866).
// A leitura das restrições falhou (#5957): o cartão aparece e diz isso, e a chave ligada não deixa item nenhum passar.
const restrictionsUnread = computed(() => allItems.value.some(item => item.dietary_unread))
const showDietaryFilter = computed(() => dietaryFilterOn.value || restrictionsUnread.value || !!catalog.value?.has_food_restrictions)
// O que os filtros (pílulas e preferências) deixam, ANTES da chave de
// disponíveis: a base do contador de escondidos.
const pillMatchedSections = computed(() => filteredSections(sections.value, '', appliedFilterKeys.value, sectionsBySku.value))
const filterMatchedSections = computed(() => {
  if (!dietaryFilterOn.value) return pillMatchedSections.value
  return pillMatchedSections.value
    .map(section => ({ ...section, items: compatibleItems(section.items, showUninformed.value, showMayContain.value) }))
    .filter(section => section.items.length > 0)
})
const activeSections = computed(() => (
  availableOnly.value ? availableOnlySections(filterMatchedSections.value) : filterMatchedSections.value
))
const hiddenUnavailable = computed(() => (
  availableOnly.value ? hiddenUnavailableCount(filterMatchedSections.value.flatMap(section => [...section.items])) : 0
))
// A chave aparece quando há o que esconder, ou quando já está ligada (para o
// cliente poder desligar). Cardápio todo disponível e chave desligada: nada.
const showAvailableOnlyToggle = computed(() => (
  availableOnly.value || hiddenUnavailableCount(allItems.value) > 0
))
const availableOnlyFilterHint = computed(() => availableOnlyHint(availableOnly.value, hiddenUnavailable.value))
const dietaryItems = computed(() => pillMatchedSections.value.flatMap(section => [...section.items]))
const dietaryHidden = computed(() => dietaryCounts(dietaryItems.value))
const mayContainWhat = computed(() => mayContainNames(dietaryItems.value))

const filteredCount = computed(() => uniqueItemsBySku(activeSections.value.flatMap(section => [...section.items])).length)
const sectionOptions = computed(() => {
  const source = (hasAppliedFilters.value || dietaryFilterOn.value || availableOnly.value) ? activeSections.value : sections.value
  return source.map(section => ({
    ref: section.ref,
    label: collectionDisplayLabel(section),
    count: uniqueItemsBySku([...section.items]).length,
    isFavorite: !!favoriteRef.value && [section.ref, section.category?.ref, section.dynamic_ref].includes(favoriteRef.value)
  }))
})
const activeSectionLabel = computed(() => {
  if (activeSection.value === 'all') return 'Tudo'
  if (activeSection.value === FILTERED_SECTION_VALUE) return 'Filtrado'
  return sections.value.find(section => section.ref === activeSection.value)?.label || 'Seção'
})
const activeSectionCount = computed(() => {
  if (activeSection.value === 'all' || activeSection.value === FILTERED_SECTION_VALUE) return filteredCount.value
  return sectionOptions.value.find(section => section.ref === activeSection.value)?.count || 0
})
const menuFocusLabel = computed(() => {
  if (pending.value) return 'Carregando o cardápio.'
  if (continuumPending.value) return 'Cardápio aberto. Confirmando preços e disponibilidade.'
  const count = formatCount(activeSectionCount.value, 'item encontrado', 'itens encontrados')
  if (hasAppliedFilters.value) return `${count} no filtro ativo.`
  if (activeSection.value !== 'all') return `${count} em ${activeSectionLabel.value}.`
  // Neutro de propósito: a contagem é de cards na tela, e a seção mostra também
  // o que está indisponível — dizer "disponíveis" afirmava o que não foi medido.
  return `${formatCount(filteredCount.value, 'item no cardápio', 'itens no cardápio')}.`
})

function sectionDomId (ref: string) {
  return `menu-section-${ref.replace(/[^a-zA-Z0-9_-]/g, '-')}`
}

function menuScrollOffset () {
  if (!import.meta.client) return 140
  // O header mantém 100px no fluxo mesmo colapsado, mas só a navbar de 64px
  // permanece visível durante a navegação entre seções. Medir o header inteiro
  // deixava todo destino 36px abaixo do lugar e motivou reancoragens tardias.
  const headerHeight = document.querySelector('.shop-navbar-bar')?.getBoundingClientRect().height || 64
  const filterHeight = document.querySelector('[data-menu-filterbar]')?.getBoundingClientRect().height || 56
  return headerHeight + filterHeight + 16
}

function scrollBehavior (): ScrollBehavior {
  if (!import.meta.client) return 'auto'
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth'
}

function updatePillRailTailWidth () {
  if (!import.meta.client) return
  const rail = document.querySelector<HTMLElement>('[data-menu-pillrail]')
  pillRailTailWidth.value = Math.max(112, (rail?.clientWidth || 224) - 24)
}

function centerSectionPill (ref: string, behavior: ScrollBehavior = 'auto') {
  if (!import.meta.client) return false
  updatePillRailTailWidth()
  const pill = Array.from(document.querySelectorAll<HTMLElement>('[data-menu-pill-ref]'))
    .find(element => element.dataset.menuPillRef === ref)
  const rail = pill?.closest<HTMLElement>('[data-menu-pillrail]')
  if (!pill || !rail) return false
  const pillRect = pill.getBoundingClientRect()
  const railRect = rail.getBoundingClientRect()
  const left = rail.scrollLeft + (pillRect.left - railRect.left)
  const maxLeft = Math.max(0, rail.scrollWidth - rail.clientWidth)
  rail.scrollTo({
    left: Math.min(maxLeft, Math.max(0, left)),
    behavior
  })
  return true
}

function alignActiveSectionPill (ref: string, behavior?: ScrollBehavior) {
  const shouldAnimate = lastCenteredPillRef && lastCenteredPillRef !== ref
  const didCenter = centerSectionPill(ref, behavior || (shouldAnimate ? scrollBehavior() : 'auto'))
  if (didCenter) lastCenteredPillRef = ref
}

function sectionElement (ref: string) {
  return (ref === 'all' || ref === FILTERED_SECTION_VALUE)
    ? document.querySelector<HTMLElement>('[data-menu-results]')
    : document.getElementById(sectionDomId(ref))
}

function scrollToSection (ref: string) {
  if (!import.meta.client) return
  const target = sectionElement(ref)
  if (!target) return

  shopScrollToElement(target, menuScrollOffset(), scrollBehavior())
}

function selectSection (value: string | number | undefined) {
  const ref = resolveSectionRefFromParam(String(value || 'all'), sections.value)
  if (ref === 'clear-filter') {
    clearMenuFilters()
    return
  }
  holdActiveSection(ref)
  activeSection.value = ref
  void nextTick(() => {
    centerSectionPill(ref, scrollBehavior())
    // Um gesto, uma rolagem. Repetir aos 180ms/900ms reiniciava o smooth scroll,
    // fazia a pill chegar antes do conteúdo e deixava a tela se corrigindo sozinha.
    scrollToSection(ref)
  })
}

// O /menu não tem campo de texto — a busca é overlay. O vazio daqui é SEMPRE filtro
// (pílulas ou a chave de preferências), então ele não pode pedir "outro termo" nem
// dizer "nada por aqui": o cardápio tem itens, o filtro é que não casou. E o controle
// que resolve é nomeado, com o botão dentro do próprio vazio.
const dietaryHint = computed(() => dietaryFilterHint(dietaryFilterOn.value, dietaryHidden.value, showUninformed.value, showMayContain.value, mayContainWhat.value, uninformedWhat(dietaryItems.value), restrictionsUnread.value))

const menuFilterEmptyCopy = computed(() => {
  if (availableOnly.value && hiddenUnavailable.value > 0) {
    return {
      title: 'Nada disponível por aqui agora',
      message: hiddenUnavailable.value === 1
        ? '1 item que não está disponível agora está escondido.'
        : `${hiddenUnavailable.value} itens que não estão disponíveis agora estão escondidos.`
    }
  }
  return dietaryFilterOn.value && !hasAppliedFilters.value
    ? {
        title: restrictionsUnread.value ? 'Não sabemos o que é compatível agora' : 'Nenhum item compatível nesta seção',
        message: `${dietaryHint.value} Desligue o filtro para ver todos.`
      }
    : {
        title: 'Nenhum item com esses filtros',
        message: 'Limpe os filtros para ver o cardápio inteiro.'
      }
})

function clearAllMenuFilters () {
  dietaryFilterOn.value = false
  if (availableOnly.value) setAvailableOnly(false)
  clearMenuFilters()
}

function clearMenuFilters () {
  appliedFilterKeys.value = []
  activeSection.value = 'all'
  holdActiveSection('all')
  void nextTick(() => {
    scrollToSection('all')
    queueActiveSectionSync()
  })
}

let scrollRaf = 0
let programmaticScrollRef = ''
let programmaticScrollUntil = 0
let lastCenteredPillRef = ''
let pageScrollTarget: ShopScrollTarget | null = null
let canonicalRefreshTimer: ReturnType<typeof setTimeout> | undefined
const PROGRAMMATIC_SCROLL_TIMEOUT_MS = 1_800

function scheduleCanonicalRefresh () {
  if (!import.meta.client || !continuumEnabled) return
  const delay = Math.round(30_000 * (0.9 + Math.random() * 0.2))
  canonicalRefreshTimer = setTimeout(async () => {
    if (document.visibilityState === 'visible') await refreshCanonical()
    scheduleCanonicalRefresh()
  }, delay)
}

function holdActiveSection (ref: string) {
  programmaticScrollRef = ref
  programmaticScrollUntil = Date.now() + PROGRAMMATIC_SCROLL_TIMEOUT_MS
}

function cancelProgrammaticScroll () {
  programmaticScrollRef = ''
  programmaticScrollUntil = 0
}

function programmaticScrollSettled (ref: string) {
  const target = sectionElement(ref)
  if (!target) return true

  const scrollTarget = pageScrollTarget || shopScrollTarget()
  const metrics = shopScrollMetrics(scrollTarget)
  if (metrics.top + metrics.height >= metrics.scrollHeight - 8) return true

  const viewportTop = scrollTarget === window
    ? 0
    : (scrollTarget as HTMLElement).getBoundingClientRect().top
  const targetTop = target.getBoundingClientRect().top - viewportTop
  return Math.abs(targetTop - menuScrollOffset()) <= 3
}

function syncActiveSectionFromScroll () {
  if (!import.meta.client) return
  if (programmaticScrollRef) {
    const selectedRef = programmaticScrollRef
    if (Date.now() < programmaticScrollUntil && !programmaticScrollSettled(selectedRef)) {
      activeSection.value = selectedRef
      return
    }
    cancelProgrammaticScroll()
  }

  const sectionEls = Array.from(document.querySelectorAll<HTMLElement>('[data-menu-section-ref]'))
  if (!sectionEls.length) {
    activeSection.value = 'all'
    alignActiveSectionPill('all')
    return
  }

  const offset = menuScrollOffset()
  const activationLine = offset + 48
  const firstSection = sectionEls[0]
  const lastSection = sectionEls[sectionEls.length - 1]
  if (!firstSection || !lastSection) return
  const metrics = shopScrollMetrics()
  const nearDocumentEnd = metrics.top + metrics.height >= metrics.scrollHeight - 8
  if (nearDocumentEnd && lastSection) {
    const current = lastSection.dataset.menuSectionRef || 'all'
    activeSection.value = current
    alignActiveSectionPill(current)
    return
  }

  if (firstSection.getBoundingClientRect().top > activationLine) {
    const current = hasAppliedFilters.value ? FILTERED_SECTION_VALUE : 'all'
    activeSection.value = current
    alignActiveSectionPill(current)
    return
  }

  let current = firstSection.dataset.menuSectionRef || 'all'
  for (const section of sectionEls) {
    if (section.getBoundingClientRect().top <= activationLine) {
      current = section.dataset.menuSectionRef || current
    }
  }
  activeSection.value = current
  alignActiveSectionPill(current)
}

function queueActiveSectionSync () {
  if (!import.meta.client || scrollRaf) return
  scrollRaf = window.requestAnimationFrame(() => {
    scrollRaf = 0
    syncActiveSectionFromScroll()
  })
}

function routeQueryText (raw: unknown): string {
  return Array.isArray(raw) ? String(raw[0] || '').trim() : String(raw || '').trim()
}

function applyRouteSection (raw: unknown) {
  const secao = routeQueryText(raw)
  if (!secao) return
  const publicSlug = dynamicCollectionPublicSlug(secao)
  if (publicSlug && secao !== publicSlug) {
    void router.replace({ query: { ...route.query, secao: publicSlug } })
  }
  void nextTick(() => selectSection(secao))
}

watch(sectionOptions, options => {
  if (
    activeSection.value !== 'all' &&
    activeSection.value !== FILTERED_SECTION_VALUE &&
    !options.some(section => section.ref === activeSection.value)
  ) {
    activeSection.value = hasAppliedFilters.value ? FILTERED_SECTION_VALUE : 'all'
  }
  void nextTick(queueActiveSectionSync)
})

onMounted(() => {
  // A busca (overlay) aplica filtros e aponta seções por query param.
  const filtro = String(route.query.filtro || '').split(',').map(part => part.trim()).filter(Boolean)
  if (filtro.length) {
    appliedFilterKeys.value = filtro
    activeSection.value = FILTERED_SECTION_VALUE
  }
  applyRouteSection(route.query.secao)
  updatePillRailTailWidth()
  pageScrollTarget = shopScrollTarget()
  pageScrollTarget.addEventListener('scroll', queueActiveSectionSync, { passive: true })
  pageScrollTarget.addEventListener('wheel', cancelProgrammaticScroll, { passive: true })
  pageScrollTarget.addEventListener('touchstart', cancelProgrammaticScroll, { passive: true })
  window.addEventListener('resize', updatePillRailTailWidth, { passive: true })
  window.addEventListener('resize', queueActiveSectionSync, { passive: true })
  scheduleCanonicalRefresh()
  queueActiveSectionSync()
})

watch(() => route.query.secao, applyRouteSection)

onBeforeUnmount(() => {
  pageScrollTarget?.removeEventListener('scroll', queueActiveSectionSync)
  pageScrollTarget?.removeEventListener('wheel', cancelProgrammaticScroll)
  pageScrollTarget?.removeEventListener('touchstart', cancelProgrammaticScroll)
  pageScrollTarget = null
  window.removeEventListener('resize', updatePillRailTailWidth)
  window.removeEventListener('resize', queueActiveSectionSync)
  if (canonicalRefreshTimer) clearTimeout(canonicalRefreshTimer)
  if (scrollRaf) window.cancelAnimationFrame(scrollRaf)
})

// Título e descrição escritos no Admin vencem. Sem eles, a frase padrão diz o
// que é a casa, onde fica e as primeiras seções de verdade do cardápio — nunca
// "42 itens publicados.", que não diz nada a quem busca.
const menuPageSeo = computed(() => sitePageSeo(siteSeo.value, 'menu'))
const menuTitle = computed(() => menuPageSeo.value.title || 'Cardápio')
const menuDescription = computed(() => menuPageSeo.value.description || listingDescription({
  subject: 'Cardápio',
  brandName: session.shop.value?.brand_name || '',
  tagline: session.shop.value?.tagline,
  city: session.shop.value?.default_city,
  names: sections.value
    .filter(section => !section.is_dynamic && section.items.length)
    .map(section => collectionDisplayLabel(section))
}))
const requestUrl = useRequestURL()
const menuCanonical = computed(() => `${requestUrl.origin}/menu`)

useSeoMeta({
  title: () => menuTitle.value,
  description: () => menuDescription.value,
  ogTitle: () => menuTitle.value,
  ogDescription: () => menuDescription.value,
  ogUrl: () => menuCanonical.value,
  twitterTitle: () => menuTitle.value,
  twitterDescription: () => menuDescription.value
})
// Canonical sem query → variantes de filtro (?filtro=/?secao=) não duplicam.
useCanonical()

// JSON-LD CollectionPage (ItemList) — a vitrine do cardápio para o Google.
useHead({
  script: () => catalog.value && uniqueItems.value.length
    ? [{
        type: 'application/ld+json',
        innerHTML: jsonLdText(collectionJsonLd({
          name: 'Cardápio',
          url: menuCanonical.value,
          origin: requestUrl.origin,
          items: uniqueItems.value
        }))
      }]
    : []
})
</script>

<template>
  <main class="min-w-0">
    <h1 class="sr-only">Cardápio</h1>

    <section ref="menuFilterbar" data-menu-filterbar class="shop-pillbar sticky top-16 z-30 bg-background shadow-sm">
      <div class="shop-container py-2">
        <div v-if="catalog" class="flex items-center gap-2">
          <UiButton
            variant="outline"
            size="icon"
            icon="lucide:search"
            aria-label="Buscar no cardápio"
            class="min-h-11 min-w-11 shrink-0 rounded-full"
            @click="openSearch()"
          />
          <UiTabs v-model="activeSection" class="min-w-0 flex-1" @update:model-value="selectSection">
            <div data-menu-pillrail class="no-scrollbar overflow-x-auto scroll-smooth motion-reduce:scroll-auto">
              <!-- A pílula inativa herda o texto inteiro, não os 70 % da lista: sobre a barra
                   Brass os 70 % davam 3,3:1, abaixo do AA (X9, OC-30). -->
              <UiTabsList :pill="false" class="gap-1 bg-transparent p-0 text-muted-foreground">
                <UiTabsTrigger
                  v-if="hasAppliedFilters"
                  :value="FILTERED_SECTION_VALUE"
                  :data-menu-pill-ref="FILTERED_SECTION_VALUE"
                  :pill="false"
                  class="h-9 rounded-full border bg-background px-3 transition-colors duration-150 ease-out data-[state=active]:border-cta data-[state=active]:bg-cta data-[state=active]:text-cta-foreground data-[state=active]:shadow-none"
                >
                  <Icon name="lucide:funnel" class="mr-1 size-3.5" />
                  Filtrado
                  <span class="ml-1 text-xs tabular-nums opacity-70">{{ filteredCount }}</span>
                </UiTabsTrigger>
                <UiButton
                  v-if="hasAppliedFilters"
                  variant="outline"
                  size="sm"
                  icon="lucide:x"
                  class="h-9 shrink-0 rounded-full px-3"
                  data-menu-clear-filter-pill
                  @click="clearMenuFilters"
                >
                  Limpar filtro
                </UiButton>
                <UiTabsTrigger
                  value="all"
                  data-menu-pill-ref="all"
                  :pill="false"
                  class="h-9 rounded-full border bg-background px-3 transition-colors duration-150 ease-out data-[state=active]:border-cta data-[state=active]:bg-cta data-[state=active]:text-cta-foreground data-[state=active]:shadow-none"
                >
                  Tudo
                  <span v-if="hasAppliedFilters" class="ml-1 text-xs tabular-nums opacity-70">{{ filteredCount }}</span>
                </UiTabsTrigger>
                <UiTabsTrigger
                  v-for="section in sectionOptions"
                  :key="section.ref"
                  :value="section.ref"
                  :data-menu-pill-ref="section.ref"
                  :pill="false"
                  class="h-9 rounded-full border bg-background px-3 transition-colors duration-150 ease-out data-[state=active]:border-cta data-[state=active]:bg-cta data-[state=active]:text-cta-foreground data-[state=active]:shadow-none"
                >
                  <Icon v-if="section.isFavorite" name="lucide:heart" class="mr-1 size-3.5" />
                  {{ section.label }}
                  <span v-if="hasAppliedFilters" class="ml-1 text-xs tabular-nums opacity-70">{{ section.count }}</span>
                </UiTabsTrigger>
                <span
                  aria-hidden="true"
                  data-menu-pillrail-tail
                  class="block h-px shrink-0"
                  :style="{ width: `${pillRailTailWidth}px` }"
                />
              </UiTabsList>
            </div>
          </UiTabs>
        </div>

        <p class="sr-only" aria-live="polite">{{ menuFocusLabel }}</p>
      </div>
    </section>
    <!-- EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22 -->
    <!-- O dia do pedido é a etapa feita do checkout, idêntica ("Quando", ✓ latão, "Editar"
         com lápis), na largura toda e logo abaixo da faixa de latão. Fica fixa sob a faixa,
         mas some ao descer a lista e volta ao subir. -->
    <div
      v-if="dayStepSummary"
      v-show="dayStepVisible"
      class="sticky z-20 bg-background shadow-sm"
      :style="{ top: `calc(4rem + ${menuFilterbarHeight}px)` }"
      data-menu-day-step
    >
      <div class="shop-container">
        <CheckoutProgressSection title="Quando" state="done" icon="lucide:clock" @edit="openDaySheet">
          <template #summary>
            <span class="text-xl font-semibold text-foreground" data-decisive="availability">{{ dayStepSummary }}</span>
          </template>
        </CheckoutProgressSection>
      </div>
    </div>

    <div class="shop-section">
      <div class="shop-container shop-stack-block">
        <MenuSkeletonRows v-if="pending" />

        <UiAlert v-else-if="error" variant="destructive">
          <UiAlertTitle>Não conseguimos abrir o cardápio agora</UiAlertTitle>
          <UiAlertDescription>
            <div class="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
              <span>Foi uma falha nossa. Tente de novo em instantes.</span>
              <UiButton size="sm" variant="outline" @click="refresh">Tentar de novo</UiButton>
            </div>
          </UiAlertDescription>
        </UiAlert>

        <template v-else-if="catalog">
          <UiAlert
            v-if="continuumFailed"
            variant="warning"
            icon="lucide:refresh-cw"
            data-continuum-catalog-status
          >
            <UiAlertTitle>A vitrine está aberta</UiAlertTitle>
            <UiAlertDescription>
              <div class="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                <span>Os produtos já estão visíveis, mas preços e disponibilidade precisam ser consultados novamente.</span>
                <UiButton size="sm" variant="outline" @click="refresh">Tentar de novo</UiButton>
              </div>
            </UiAlertDescription>
          </UiAlert>

          <!-- EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22 -->
          <MenuDaySheet
            v-if="dayFirst && menuDays"
            v-model:open="daySheetOpen"
            :days="menuDays"
            :chosen="chosenMenuDay"
            :refusal="dayChangeRefusal"
            :error="dayChangeError"
            :busy="dayChanging"
            @confirm="confirmDay"
            @proceed-without="proceedWithoutRefused"
            @keep="keepCartDay"
          />

          <section data-menu-results class="min-w-0 scroll-mt-40 space-y-4">
            <!-- Mostrar só disponíveis: padrão da casa, chave do cliente. A linha inteira é o
                 rótulo e aciona a chave (#3581): a chave sozinha tem 32x18 px. -->
            <label
              v-if="showAvailableOnlyToggle"
              for="menu-available-only"
              class="flex cursor-pointer items-center justify-between gap-3 rounded-lg border bg-card p-3"
              data-menu-available-only
            >
              <div class="min-w-0">
                <p class="shop-body font-semibold">Mostrar só disponíveis</p>
                <p class="shop-meta">{{ availableOnlyFilterHint }}</p>
              </div>
              <UiSwitch
                id="menu-available-only"
                :model-value="availableOnly"
                aria-label="Mostrar só disponíveis"
                @update:model-value="setAvailableOnly(Boolean($event))"
              />
            </label>
            <!-- A chave depende da disponibilidade, que só chega com a leitura canônica.
                 Enquanto ela não chega, o lugar da chave fica guardado com a MESMA
                 marcação (texto invisível), para a altura bater por construção. -->
            <div
              v-else-if="reservesTop"
              class="relative rounded-lg border bg-card p-3"
              aria-hidden="true"
              data-menu-available-only-placeholder
            >
              <div class="invisible min-w-0">
                <p class="shop-body font-semibold">Mostrar só disponíveis</p>
                <p class="shop-meta">{{ availableOnlyHint(false, 0) }}</p>
              </div>
              <UiSkeleton class="absolute inset-3" />
            </div>

            <!-- Filtro de preferências (WP-5): off por padrão, transparente e
                 reversível; só aparece quando o cliente tem preferências ativas. -->
            <div
              v-if="showDietaryFilter"
              class="flex items-center justify-between gap-3 rounded-lg border bg-card p-3"
              data-menu-dietary-filter
            >
              <div class="min-w-0">
                <p class="shop-body font-semibold">Só compatível com minhas preferências</p>
                <p class="shop-meta">{{ dietaryHint }}</p>
                <p class="shop-meta">O filtro usa os ingredientes informados. Não garante ausência de alérgenos ou contaminação cruzada.</p>
                <!-- "Compatível" fala da composição; o contato na produção quem diz é o aviso da casa. -->
                <p v-if="dietaryFilterOn && catalog?.food_safety_notice" class="mt-2 shop-meta" data-menu-food-safety-notice>{{ catalog.food_safety_notice }}</p>
                <UiButton
                  v-if="dietaryFilterOn && dietaryHidden.mayContain"
                  variant="outline"
                  size="sm"
                  class="mr-2 mt-2 h-auto min-h-8 whitespace-normal text-left"
                  data-menu-dietary-may-contain
                  @click="showMayContain = !showMayContain"
                >
                  {{ showMayContain ? 'Esconder' : 'Ver' }} itens que podem conter {{ mayContainWhat }}
                </UiButton>
                <UiButton
                  v-if="dietaryFilterOn && dietaryHidden.uninformed"
                  variant="outline"
                  size="sm"
                  class="mt-2"
                  data-menu-dietary-uninformed
                  @click="showUninformed = !showUninformed"
                >
                  {{ showUninformed ? 'Esconder itens sem informação' : 'Ver itens sem informação' }}
                </UiButton>
              </div>
              <UiSwitch v-model="dietaryFilterOn" aria-label="Só compatível com minhas preferências" />
            </div>

            <!-- "Seus favoritos": prateleira pessoal no topo, só logado e sem filtro ativo. -->
            <!-- EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22 -->
            <MenuFavoritesShelf v-if="!menuOnDay" :active="!hasAppliedFilters" :hide-dietary-warnings="dietaryFilterOn" :show-uninformed="showUninformed" :show-may-contain="showMayContain" :available-only="availableOnly" />

            <div v-if="activeSections.length" class="shop-stack-section">
              <!-- O cardápio não salta (P2-01). "Destaques" e as outras seções vivas
                   dependem do estoque e só chegam com a leitura canônica; antes delas a
                   tela já mostra as seções fixas do snapshot, e a chegada empurrava tudo
                   para baixo. O topo fica guardado por um esqueleto da altura da tela:
                   as seções fixas nascem abaixo da dobra, e o que troca na frente da
                   cliente é esqueleto por conteúdo, no mesmo lugar. -->
              <div
                v-if="reservesTop"
                class="min-h-svh space-y-1"
                aria-hidden="true"
                data-menu-live-sections-placeholder
              >
                <div class="shop-stack-micro">
                  <UiSkeleton class="h-7 w-40" />
                  <UiSkeleton class="h-5 w-64 max-w-full" />
                </div>
                <MenuSkeletonRows />
              </div>
              <div
                v-for="section in activeSections"
                :id="sectionDomId(section.ref)"
                :key="section.ref"
                :data-menu-section-ref="section.ref"
                class="scroll-mt-40 space-y-1"
              >
                <div class="shop-stack-micro">
                  <h2 class="shop-heading font-display">
                    <NuxtLink
                      v-if="!section.is_dynamic && section.ref"
                      :to="`/colecao/${encodeURIComponent(section.ref)}`"
                      class="hover:underline"
                    >{{ section.label }}</NuxtLink>
                    <template v-else>{{ section.label }}</template>
                  </h2>
                  <p v-if="section.description" class="shop-muted">{{ section.description }}</p>
                </div>
                <div class="grid grid-cols-1 gap-x-8 md:grid-cols-2 xl:grid-cols-3">
                  <template v-for="entry in sectionEntries(section.items, choiceGroups)" :key="`${section.ref}-${entry.key}`">
                    <ProductChoiceGroupItem
                      v-if="entry.kind === 'group'"
                      :group="entry.group"
                      :pending="continuumPending"
                      framed
                      class="border-b"
                    />
                    <ProductListItem
                      v-else
                      :item="entry.item"
                      :pending="continuumPending"
                      framed
                      class="border-b"
                    />
                  </template>
                </div>
              </div>
            </div>

            <UiEmpty v-else-if="catalog && !catalog.has_items" class="border">
              <UiEmptyMedia variant="icon">
                <Icon name="lucide:croissant" />
              </UiEmptyMedia>
              <UiEmptyHeader>
                <UiEmptyTitle>{{ catalog.empty_state?.title || 'Cardápio em preparo' }}</UiEmptyTitle>
                <UiEmptyDescription>{{ catalog.empty_state?.message || 'Estamos preparando as novidades. Volte em breve!' }}</UiEmptyDescription>
              </UiEmptyHeader>
            </UiEmpty>

            <UiEmpty v-else class="border">
              <UiEmptyMedia variant="icon">
                <Icon name="lucide:search-x" />
              </UiEmptyMedia>
              <UiEmptyHeader>
                <UiEmptyTitle>{{ menuFilterEmptyCopy.title }}</UiEmptyTitle>
                <UiEmptyDescription>{{ menuFilterEmptyCopy.message }}</UiEmptyDescription>
              </UiEmptyHeader>
              <div class="flex flex-wrap justify-center gap-2">
                <UiButton
                  v-if="availableOnly && hiddenUnavailable > 0"
                  data-menu-empty-show-unavailable
                  @click="setAvailableOnly(false)"
                >
                  Mostrar esses itens
                </UiButton>
                <UiButton
                  v-if="hasAppliedFilters || dietaryFilterOn"
                  variant="outline"
                  data-menu-empty-clear
                  @click="clearAllMenuFilters"
                >
                  Limpar filtros
                </UiButton>
              </div>
            </UiEmpty>
          </section>
        </template>
      </div>
    </div>
  </main>
</template>
