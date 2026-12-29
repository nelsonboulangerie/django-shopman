import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'
import { formatCount } from '../app/utils/display'

const root = fileURLToPath(new URL('..', import.meta.url))
const surfaceRoots = ['app/pages', 'app/components']

function collectVueFiles (dir: string): string[] {
  const absolute = join(root, dir)
  const files: string[] = []
  for (const entry of readdirSync(absolute)) {
    const path = join(absolute, entry)
    const rel = relative(root, path)
    if (rel.startsWith('app/components/Ui')) continue
    if (statSync(path).isDirectory()) {
      files.push(...collectVueFiles(rel))
    } else if (path.endsWith('.vue')) {
      files.push(rel)
    }
  }
  return files
}

function read (path: string) {
  return readFileSync(join(root, path), 'utf8')
}

function templateOnly (source: string) {
  return source.match(/<template>([\s\S]*?)<\/template>/)?.[1] || ''
}

const surfaceVueFiles = surfaceRoots.flatMap(collectVueFiles)

describe('surface UX guardrails', () => {
  it('never leaves a trailing space inside <template>, which the compiler eats', () => {
    // `por {{ canal }} </template>para` foi ao ar como "por SMSpara": o Vue
    // descarta o nó de texto SÓ-ESPAÇO na borda dos filhos, e ninguém vê até a
    // tela. `> ou </template>` tem conteúdo no nó e sobrevive, então o alvo é a
    // borda colada em `}}` ou em tag, não qualquer espaço. Frase que muda de
    // forma conforme o dado se monta num transform puro (ver codeSentPrefix).
    // Lê a fonte crua, não templateOnly(): o regex daquele helper é não-guloso e
    // para no primeiro </template>, justo o do v-if que carrega o vício.
    const offenders = surfaceVueFiles
      .filter(file => /(\}\}|>) +<\/template>|<template[^>]*> +(\{\{|<)/.test(read(file)))
    expect(offenders).toEqual([])
  })

  it('keeps native controls wrapped behind UI Thing components', () => {
    const offenders = surfaceVueFiles
      .filter(file => /<(button|input|select|textarea)\b/.test(read(file)))
      .map(file => relative(root, join(root, file)))

    expect(offenders).toEqual([])
  })

  it('does not expose architecture vocabulary or placeholder plurals in templates', () => {
    const forbidden = /\b(backend|projection|mutation|canonic|ChannelConfig|payload|idempotente|servidor)\b|item\(ns\)|pedido\(s\)|salvo\(s\)|Disponibilidade projetada|Total projetado|Busca, secoes/i
    const offenders = surfaceVueFiles
      .filter(file => forbidden.test(templateOnly(read(file))))
      .map(file => relative(root, join(root, file)))

    expect(offenders).toEqual([])
  })

  it('uses a single add-or-quantity action instead of zero-value steppers', () => {
    const addSurfaces = [
      'app/components/ProductTile.vue',
      'app/pages/produto/[sku].vue'
    ]
    for (const file of addSurfaces) {
      expect(read(file)).toContain('<CartQuantityAction')
      expect(read(file)).not.toContain('<QuantityControl')
      expect(read(file)).not.toMatch(/lucide:(plus|minus)/)
    }

    expect(read('app/components/CartQuantityAction.vue')).toContain('<QuantityControl')
    expect(read('app/pages/sacola.vue')).toContain('<QuantityControl')
  })

  it('does not revive stale projected quantities after cart removal', () => {
    const joined = surfaceVueFiles.map(read).join('\n')
    expect(joined).not.toMatch(/qtyForSku\([^)]*\)\s*\|\|\s*[^\n]*qty_in_cart/)
  })

  it('keeps storefront operational status sourced from shop_status', () => {
    const typeSource = read('app/types/shopman.ts')
    const omotenashiType = typeSource.match(/export interface OmotenashiProjection \{([\s\S]*?)\n\}/)?.[1] || ''

    expect(read('app/pages/index.vue')).not.toContain('home.omotenashi.is_open')
    expect(read('app/pages/index.vue')).toContain('home.value?.shop_status')
    expect(read('app/pages/index.vue')).toContain('contextualNotices')
    expect(read('app/pages/index.vue')).not.toContain("home.origin_channel === 'whatsapp'")
    expect(read('app/components/ShopHeader.vue')).toContain('statusLabel')
    expect(read('app/composables/useShopSession.ts')).toContain('homeNotices')
    expect(read('app/types/shopman.ts')).toContain('label: string')
    expect(read('app/types/shopman.ts')).toContain('export interface HomeNoticeProjection')
    expect(read('app/types/shopman.ts')).toContain('notices: HomeNoticeProjection[]')
    expect(read('app/pages/index.vue')).toContain("label: status?.label?.trim() || ''")
    expect(read('app/pages/index.vue')).not.toContain("label: isOpen ? 'Aberto agora' : 'Fechado agora'")
    expect(read('app/pages/index.vue')).not.toContain('v-if="operationalStatus.message"')
    expect(read('app/components/HomeHeroThing.vue')).not.toContain('omo.shop_hint')
    // Loja fechada: o CTA sai do `ordering` (OC-04): "Fazer pedido" quando há o
    // que pedir (a casa confere na abertura), nunca "para depois" (beta 06/11).
    expect(read('app/pages/index.vue')).toContain(':closed-cta-label="closedHeroCtaLabel(home.ordering)"')
    expect(read('app/pages/index.vue')).not.toContain('para depois')
    expect(omotenashiType).not.toMatch(/\b(is_open|opens_at|closes_at)\b/)
  })

  it('syncs backend projections with explicit watch sources instead of self-tracking effects', () => {
    const forbidden = /watchEffect\(\s*\(\)\s*=>[\s\S]{0,320}\b(setFromHome|setFromAuthSession|setFromServer)\(/
    const offenders = surfaceVueFiles
      .filter(file => forbidden.test(read(file)))
      .map(file => relative(root, join(root, file)))

    expect(offenders).toEqual([])
  })

  it('keeps search in the overlay, menu only opens it', () => {
    const menu = read('app/pages/menu.vue')

    // O cardápio não tem campo de busca próprio: a lupa ABRE o overlay de busca
    // (mesma tela → foco/teclado confiável no iOS). Não há página de busca.
    expect(menu).not.toContain('<UiCommandInput')
    expect(menu).not.toContain('<UiCommand')
    expect(menu).not.toContain('<UiInput')
    expect(menu).not.toContain('searchPanelOpen')
    expect(menu).toContain('openSearch()')
    expect(menu).toContain('class="sr-only" aria-live="polite"')
    expect(menu).toContain('sectionOptions')
    expect(menu).toContain('filteredCount')
    expect(menu).toContain('uniqueItems')
    expect(menu).toContain('uniqueItemsBySku')
    expect(menu).toContain('sectionsBySku')
    expect(menu).toContain("from '~/presentation/menu'")
    // O overlay de busca (mesma tela) é a dona da experiência (a la iFood).
    const overlay = read('app/components/SearchOverlay.vue')
    expect(overlay).toContain('useSearchOverlay')
    expect(overlay).toContain('searchPanelView')
    expect(overlay).toContain('<ProductListItem')
    expect(menu).toContain('filteredSections')
    expect(menu).not.toContain('function collectionSearchScore')
    expect(menu).not.toContain('function productSearchScore')
    expect(menu).not.toContain('function matchesProductAcrossCatalog')
    const menuPresentation = read('app/presentation/menu.ts')
    expect(menuPresentation).toContain('export function collectionSearchScore')
    expect(menuPresentation).toContain('export function productSearchScore')
    expect(menuPresentation).toContain('export function keywordSearchOptions')
    expect(menuPresentation).toContain('export function tileBadge')
    expect(menu).toContain('data-menu-filterbar')
    expect(menu).toContain('<main class="min-w-0">')
    expect(menu).toContain('<h1 class="sr-only">Cardápio</h1>')
    // O cardápio NÃO tem breadcrumb: a pill bar dourada (sticky, flush sob a navbar)
    // já ancora a página — um segundo bar dourado de breadcrumb somaria/duplicaria.
    expect(menu).not.toContain('<UiBreadcrumbs')
    // top-16 = altura da navbar (h-16). A status bar COLAPSA ao rolar (ShopHeader),
    // então o chrome sticky vira só a navbar → a pill bar gruda limpo na sua base.
    expect(menu).toContain('shop-pillbar sticky top-16 z-30 bg-background shadow-sm')
    expect(menu).not.toContain('bg-background/92')
    expect(menu).not.toContain('backdrop-blur supports-[backdrop-filter]:bg-background/78')
    expect(menu).not.toContain('[margin-left:calc(50%_-_50vw)]')
    expect(menu).not.toContain('<h1 class="text-2xl')
    expect(menu).toContain('data-menu-pillrail')
    expect(menu).toContain('data-menu-pill-ref')
    expect(menu).toContain('data-menu-pillrail-tail')
    expect(menu).toContain('pillRailTailWidth')
    expect(menu).toContain('nearDocumentEnd')
    expect(menu).toContain('@update:model-value="selectSection"')
    expect(menu).not.toContain('<UiListbox')
    expect(menu).not.toContain('Aplicar filtro')
    expect(menu).toContain('hasAppliedFilters')
    expect(menu).toContain('FILTERED_SECTION_VALUE')
    expect(menu).toContain('data-menu-clear-filter-pill')
    expect(menu).toContain("route.query.filtro")
    expect(menu).toContain("route.query.secao")
    expect(menuPresentation).toContain('export function itemMatchesAnyFilter')
    expect(menuPresentation).toContain("kind: 'collection'")
    expect(menuPresentation).toContain("kind: 'product'")
    expect(menuPresentation).toContain("kind: 'keyword'")
    expect(menu).toContain('lucide:funnel')
    expect(menu).toContain('<span v-if="hasAppliedFilters"')
    expect(menu).not.toContain('<UiItemGroup')
    expect(menu).not.toContain('hasAppliedProductFilter')
    expect(menu).not.toContain('sectionBySku.get(item.sku)?.label')
    expect(menu).not.toMatch(/return allItems\.value\s+\.filter\(item => matches\(item/)
    expect(menu).not.toContain('const count = allItems.value.filter')
    expect(menu).toContain('scrollToSection')
    expect(menu).toContain('syncActiveSectionFromScroll')
    expect(menu).toContain("document.querySelector('.shop-navbar-bar')")
    expect(menu).toContain('programmaticScrollSettled')
    const selectSection = menu.slice(menu.indexOf('function selectSection'), menu.indexOf('// O /menu não tem campo de texto'))
    expect(selectSection.match(/scrollToSection\(ref\)/g)).toHaveLength(1)
    expect(selectSection).not.toContain('setTimeout')
    expect(menu).toContain('data-menu-section-ref')
    expect(menu).not.toContain('sections.value.filter(section => section.ref === activeSection.value)')
  })

  it('keeps collection pages from dead-ending after the product list', () => {
    const collection = read('app/pages/colecao/[ref].vue')

    expect(collection).toContain('useSearchOverlay()')
    expect(collection).toContain('data-collection-end-actions')
    expect(collection).toContain('rounded-lg border bg-card p-4')
    expect(collection).toContain('Ainda procurando algo?')
    expect(collection).toContain('Ver cardápio completo')
    expect(collection).toContain('Buscar no cardápio')
    expect(collection).toContain('to="/menu"')
    expect(collection).toContain('@click="openSearch()"')
    expect(collection).toContain('class="min-h-11 justify-center"')
  })

  it('renders the menu product grid once instead of duplicating it in hidden tab panels', () => {
    const menu = read('app/pages/menu.vue')

    expect(menu).not.toMatch(/<UiTabsContent[\s\S]*?v-for=/)
    expect((menu.match(/<ProductListItem/g) || [])).toHaveLength(1)
    expect(menu).not.toContain('<ProductTile')
  })

  it('uses canonical Card defaults intentionally for product media cards', () => {
    const productTile = read('app/components/ProductTile.vue')
    const home = read('app/pages/index.vue')

    expect(read('app/components/Ui/Card/Card.vue')).toContain('base: "bg-card text-card-foreground flex flex-col gap-6 rounded-lg border py-6 shadow-sm"')
    expect(read('app/components/Ui/AspectRatio.vue')).toContain('data-slot="aspect-ratio"')
    expect(read('app/components/Ui/AspectRatio.vue')).toContain('import { AspectRatio } from "reka-ui"')
    // ProductTile usa moldura vintage (retrato): paspatur branco recortado, sem UiCard.
    expect(productTile).toContain('data-product-tile')
    expect(productTile).toContain('shop-photo-frame')
    expect(productTile).toContain('shop-photo-mat')
    expect(productTile).toContain('<UiAspectRatio :ratio="4 / 3" class="overflow-hidden bg-muted">')
    expect(productTile).toContain('class="size-full object-cover"')
    expect(productTile).toContain(':to="productRoute(item.sku)"')
    expect(productTile).toContain(':aria-label="`Ver detalhes de ${item.name}`"')
    expect(productTile).toContain("import { dietaryNotices, tileBadge } from '~/presentation/menu'")
    // Indisponível = etiqueta neutra na foto (P&B); demais estados seguem tileBadge.
    expect(productTile).toContain('v-if="item.availability === \'unavailable\'"')
    expect(productTile).toContain('v-else-if="badge || fomo.length"')
    expect(productTile).not.toContain('<UiPopover')
    expect(productTile).not.toContain('availabilityVariant')
    expect(productTile).not.toContain('item.allergens.length || item.available_qty')
    expect(productTile).not.toContain('Alérgenos:')
    expect(productTile).not.toContain('<UiHoverCard')
    expect(productTile).not.toContain('Detalhes</UiButton>')
    expect(productTile).not.toContain('defineEmits')
    expect(productTile).not.toContain('lucide:info')
    expect(read('app/pages/menu.vue')).not.toContain('@select="openProduct"')
    expect(read('app/pages/menu.vue')).not.toContain('ProductDetailSheet')
    expect(read('app/pages/menu.vue')).not.toContain('detailOpen')
    expect(read('app/pages/menu.vue')).not.toContain('openProduct')
    expect(read('app/types/shopman.ts')).toContain('unit_weight_label: string | null')
    expect(read('app/utils/display.ts')).toContain('compactUnitWeightLabel')
    expect(productTile).toContain('compactUnitWeightLabel(item.unit_weight_label)')
    expect(productTile).toContain('class="flex flex-wrap items-end justify-between gap-x-3 gap-y-2"')
    expect(productTile).toContain('<div class="ml-auto shrink-0">')
    expect(productTile).not.toContain('<UiCardFooter class="mt-auto flex items-center justify-end gap-2')
    expect(read('app/pages/produto/[sku].vue')).toContain('{{ product.unit_weight_label }}')
    expect(read('app/pages/produto/[sku].vue')).toContain('compactUnitWeightLabel(product.unit_weight_label)')
    expect(home).toContain('<ProductTile')
    expect(home).toContain('v-for="item in featuredPreview"')
    expect(home).not.toContain('<UiCard v-for="item in featured')
    expect(home).not.toContain('<CartQuantityAction')
  })

  it('renders the home hero as a canonical carousel without a tabbed landing panel', () => {
    const hero = read('app/components/HomeHeroThing.vue')
    const home = read('app/pages/index.vue')

    expect(hero).not.toContain('<UiTabs')
    expect(hero).not.toContain('<UiTabsTrigger')
    expect(hero).not.toContain('<UiTabsContent')
    expect(hero).toContain('interface HeroSlide')
    expect(hero).toContain('const slides = computed<HeroSlide[]>')
    expect(hero).toContain("ref: 'birthday'")
    expect(hero).toContain("ref: 'order'")
    // A recompra mora num lugar só por vez: o slide dela só existe com a prop
    // `reorder`, que a home passa só quando NÃO mostra o cartão (dono, 01/12).
    expect(hero).toContain("ref: 'reorder'")
    expect(hero).toContain('reorder?: HeroReorder | null')
    expect(home).not.toContain('data-home-reorder-top')
    expect(hero).toContain("ref: 'handmade'")
    expect(hero).toMatch(/ref: 'greeting',\n\s+titleLines: \[greetingTitle\],\n\s+image/)
    // Saudação uma vez só: o slide que a repetia saiu com as fotos dele (#3496).
    expect(hero).not.toContain("ref: 'greeting-return'")
    expect(hero).not.toContain('/img/home/facade4.webp')
    expect(hero).not.toContain('/img/home/interior.webp')
    // Foto da casa, e uma por formato: o herói é faixa larga no computador e
    // tela cheia em pé no celular — uma foto só perde metade do assunto num
    // dos dois. Banco de imagem aqui é padaria de outra gente na nossa vitrine.
    expect(hero).not.toContain('images.unsplash.com')
    expect(hero).toContain('<source media="(min-width: 640px)"')
    for (const foto of ['facade6', 'facade2', 'selfservice', 'baguette']) {
      expect(hero).toContain(`/img/home/${foto}.webp`)
    }
    expect(hero).not.toContain('copy.reorder_title_prefix')
    expect(home).toContain('copy?.reorder_title_prefix')
    expect(hero).toContain('copy.handmade_title_prefix')
    expect(hero).toContain('data-home-hero-carousel')
    expect(hero).toContain('aria-roledescription="carousel"')
    // Altura FIXA (não min-h): todos os slides ocupam o mesmo espaço (uniforme),
    // reservando header+busca+bottom-nav e ciente do safe-area inferior (notch).
    expect(hero).toContain('h-[calc(100svh-15.25rem-env(safe-area-inset-bottom,0px))]')
    expect(hero).toContain('-mx-4 overflow-hidden rounded-none')
    expect(hero).toContain('items-center justify-center')
    expect(hero).toContain('text-center text-white')
    expect(hero).toContain('activateNextSlide')
    expect(hero).toContain('UiButton')
    expect(home).toContain('<main class="bg-background">')
    expect(home).toContain('<section class="shop-section-cta bg-background pb-6 pt-0 sm:py-8 lg:py-10">')
    expect(home).not.toContain(':reorder-action="reorderAction"')
    expect(home).not.toContain('@reorder="handleReorder"')
    expect(home).toContain('sectionsCopy.availability_heading.title')
    expect(home).toContain('sectionsCopy.how_it_works_heading.title')
    expect(home).toContain('sectionsCopy.whatsapp_cta.title')
    expect(home).toContain('class="shop-section border-y bg-background pt-8 md:pt-10"')
    expect(home).toContain('id="como-funciona" class="shop-section bg-background scroll-mt-20"')
    expect(home).toContain('class="border-y bg-background py-0 sm:py-8 lg:py-10"')
    expect(home).toContain('class="relative -mx-4 overflow-hidden rounded-none bg-ink text-ink-foreground sm:mx-0 sm:rounded-lg"')
    expect(home).not.toContain('v-if="operationalStatus.message"')
    expect(home).toContain('data-home-reorder-card')
    expect(home).toContain('const quickReorderImageItem = computed')
    expect(home).toContain('<UiCard v-if="!reorderOnTop && (reorderAction || quickReorderItems.length)" class="gap-0 overflow-hidden py-0" data-home-reorder-card>')
    expect(home).toContain('<div class="grid grid-cols-1 md:grid-cols-2">')
    expect(home).toContain('<UiAspectRatio :ratio="16 / 9" class="overflow-hidden bg-muted md:h-full">')
    expect(home).not.toContain('class="mx-auto max-w-3xl"')
    expect(home).not.toContain('filled')
    expect(home).not.toContain('Voltar ao que funcionou')
  })

  it('keeps checkout authentication driven by the projection contract', () => {
    const checkout = read('app/pages/finalizar.vue')
    const checkoutFlow = read('app/utils/checkoutFlow.ts')
    const types = read('app/types/shopman.ts')

    expect(checkout).toContain('buildCheckoutPayload')
    expect(checkout).toContain("from '~/utils/checkoutFlow'")
    // Gate de auth do checkout = middleware compartilhado (SSR, sem flash da tela gated);
    // a projection ainda dirige o auth_action (rota de login usada no "Trocar número").
    expect(checkout).toContain("definePageMeta({ middleware: 'account' })")
    expect(checkout).toContain('checkout.value?.auth_action')
    expect(checkout).toContain('navigateTo(authRoute.value)')
    expect(checkoutFlow).toContain("export type CheckoutStep = 'fulfillment' | 'address' | 'when' | 'payment'")
    expect(checkoutFlow).toContain('export function checkoutSteps')
    expect(checkoutFlow).toContain('export function checkoutStepState')
    expect(checkoutFlow).toContain('export function checkoutStepHeaderSummary')
    expect(checkoutFlow).toContain('export function reconciledWindowRef')
    expect(checkout).toContain('validateContact')
    expect(checkout).toContain('contactEditing')
    expect(checkout).toContain('phoneDisplay')
    expect(checkout).toContain('data-checkout-contact-card')
    expect(checkout).not.toContain('id="checkout-phone"')
    expect(checkout).not.toContain('continueFromIdentity')
    expect(checkout).toContain('continueFromFulfillment')
    expect(checkout).toContain('continueFromAddress')
    expect(checkout).toContain('continueFromWhen')
    expect(checkout).toContain('continueFromPayment')

    // ADDRESS-UX-PLAN: o passo de endereço é o AddressPicker canônico —
    // sem input livre de endereço, sem radio duplicado no checkout.
    const addressPicker = read('app/components/AddressPicker.vue')
    expect(checkout).toContain('<AddressPicker')
    expect(checkout).toContain('v-model:selection="addressSelection"')
    expect(checkout).not.toContain('id="checkout-address"')
    expect(checkout).not.toContain('geocodeHere')
    expect(addressPicker).toContain("from '~/presentation/address'")
    expect(addressPicker).toContain('data-address-search')
    expect(addressPicker).toContain('data-address-locate')
    expect(addressPicker).toContain('data-address-geo-candidate')
    expect(addressPicker).toContain('data-address-adjust-map')
    // Etiqueta-depois vive no componente compartilhado AddressLabelSheet,
    // reusado pela conta e pelo checkout (pós-pedido).
    expect(addressPicker).toContain('<AddressLabelSheet')
    const labelSheet = read('app/components/AddressLabelSheet.vue')
    expect(labelSheet).toContain('data-address-label-sheet')
    expect(labelSheet).toContain('Agora não')
    // Nomear o endereço é conveniência de cadastro: não interrompe mais a
    // compra nem o acesso ao acompanhamento depois do pedido confirmado.
    expect(checkout).not.toContain('<AddressLabelSheet')
    expect(checkout).not.toContain('findNewlySavedAddress')
    expect(checkout).toContain('fieldErrors.delivery_date')
    // Default = primeira data disponível do backend a partir da fornada que a
    // sacola espera (nunca um "hoje" local escolhido antes da projection lazy
    // terminar, nem "Hoje" para o pão de quarta: `initialCheckoutDate`).
    expect(checkout).toContain('if (!checkout.value) return')
    expect(checkout).toContain('initialCheckoutDate(')
    expect(checkout).toContain('checkout.value.available_dates || []')
    // O motivo do "Hoje" apagado é lido junto com as caixas de data.
    expect(checkout).toContain('id="checkout-batch-floor"')
    expect(checkout).toContain(":aria-describedby=\"batchFloorNotice ? 'checkout-batch-floor' : undefined\"")
    expect(checkout).toContain("watch(checkout, initializeDeliveryDate, { flush: 'post' })")
    expect(checkout).toContain('closed_weekdays')
    expect(checkout).not.toContain("type Step = 'identity'")
    expect(checkout).toContain('data-checkout-progress-stack')
    expect(checkout).toContain('data-checkout-step="fulfillment"')
    expect(checkout).toContain('data-checkout-step="address"')
    expect(checkout).toContain('data-checkout-step="when"')
    expect(checkout).toContain('data-checkout-step="payment"')
    expect(checkout).not.toContain('<UiTabsContent value="review">')
    expect(checkout).not.toContain('<UiTabs')
    expect(checkout).not.toContain('<UiStepper')
    // Confirmação do PEDIDO é o bottom-sheet canônico (BottomSheet). UiAlertDialog é
    // permitido para confirmações destrutivas pontuais (trocar telefone).
    expect(checkout).toContain('changePhoneOpen')
    expect(checkout).toContain('confirmOpen')
    expect(checkout).toContain('openConfirmSheet')
    expect(checkout).toContain('<BottomSheet')
    expect(checkout).toContain('v-model:open="confirmOpen"')
    const bottomSheet = read('app/components/BottomSheet.vue')
    expect(bottomSheet).toContain('side="bottom"')
    expect(bottomSheet).toContain('variant="floating"')
    expect(checkout).toContain('<CheckoutProgressSection')
    expect(checkout).toContain('stepState')
    expect(read('app/components/CheckoutProgressSection.vue')).toContain(':data-checkout-section-state="state"')
    expect(read('app/components/CheckoutProgressSection.vue')).toContain('class="shop-focus-ruler')
    expect(read('app/assets/css/tailwind.css')).toContain('scroll-margin-top: calc(4rem + 6px)')
    expect(checkout).toContain(':model-value="state.fulfillment_type"')
    expect(checkout).toContain('@update:model-value="onFulfillmentSelected(String($event))"')
    expect(checkout).toContain('<UiRadioGroup v-model="state.payment_method" class="grid gap-2 sm:grid-cols-2">')
    expect(checkout).toContain('<UiFieldLabel v-if="availableFulfillment.includes(\'pickup\')" for="checkout-fulfillment-pickup" class="bg-card')
    expect(checkout).toContain('<UiFieldLabel v-for="method in paymentMethods"')
    expect(checkout).toContain('<UiField orientation="horizontal">')
    expect(checkout).toContain('<UiFieldContent class="gap-1">')
    expect(checkout).toContain('paymentIcon(method.ref)')
    expect(checkout).toContain('{{ method.label }}')
    expect(checkout).not.toContain('class="flex gap-3 rounded-lg border p-4"')
    expect(checkout).not.toContain('<label v-for="method in paymentMethods"')
    expect(checkout).toContain('Confirmar pedido')
    // A lista de itens NÃO mora no card de ação: trunca no celular e o resumo
    // completo está a um toque, no bottom-sheet. O card carrega o total, que é
    // o único fato que não está em outro lugar da tela e que se move.
    expect(checkout).not.toContain('confirmItemSummary')
    expect(checkout).toContain('paymentMethodLabel')
    expect(checkout).toContain('fulfillmentSummary')
    expect(checkout).toContain('data-checkout-live-summary')
    expect(checkout).toContain('<CartSummaryBreakdown v-if="cart && !draftSyncing && !deliveryDraftFailed" :cart="cart" compact />')
    // O CHECKOUT USA O CARD SUSPENSO — o mesmo da sacola e da página de produto,
    // e o mesmo mecanismo (`.shop-action-dock` + card ink). Duas correções
    // moram nesta linha. A primeira: a barra `fixed bottom-0 z-40` que vivia
    // aqui empatava em empilhamento com a navegação inferior (topo 606 contra
    // 602, medido em 375x667) e ficava ESCONDIDA atrás dela — total e "Resumo"
    // invisíveis no celular. A segunda: o `sticky bottom-20` que a substituiu
    // não prendia de verdade, porque sticky só gruda na base enquanto o
    // CONTAINER cobre aquela linha. O dock flutua acima da navegação por
    // ALTURA, não por prioridade, e não larga a base no meio da rolagem.
    expect(checkout).toContain('shop-action-dock')
    expect(checkout).toContain('shop-dock-reserve')
    expect(checkout).toContain('v-show="!keyboardActive"')
    expect(checkout).toContain('useMobileFormViewport(checkoutRoot)')
    expect(checkout).not.toContain('class="sticky bottom-20')
    expect(checkout).toContain('data-checkout-action-card')
    // A ação segue o foco e existe UMA vez: nenhum rodapé de seção repete o CTA
    // (dois botões para a mesma intenção divergem no primeiro carregamento).
    expect(checkout).not.toContain('@click="continueFromWhen"\n')
    expect(checkout).toContain('Total do pedido')
    expect(checkout).toContain('checkoutActionLabel')
    expect(checkout).toContain('Revisar pedido')
    expect(checkout).not.toContain('Enviar pedido')
    expect(checkout).not.toContain('Compra sem senha')
    expect(types).toContain('requires_authentication: boolean')
    expect(types).toContain('auth_action: Action | null')
    // Telefone editorial formatado (não cru/truncado), assumindo o DDD padrão da
    // loja (fim do "(55) …" e do número sem máscara), e poka-yoke fora de área.
    expect(checkout).toContain('displayBrazilianPhone')
    expect(checkout).toContain('default_ddd')
    expect(checkout).toContain('shouldOfferPickupSwap')
    expect(checkout).toContain('data-checkout-pickup-swap')
    expect(checkout).toContain('Mudar para retirada')
  })

  it('keeps checkout entry points visible before authentication', () => {
    const app = read('app/app.vue')
    const bottomNav = read('app/components/AppBottomNav.vue')
    const header = read('app/components/ShopHeader.vue')
    const cartState = read('app/composables/useCartState.ts')
    const cartPage = read('app/pages/sacola.vue')
    const home = read('app/pages/index.vue')
    const types = read('app/types/shopman.ts')
    const reorder = read('app/composables/useReorder.ts')

    expect(types).toContain('actions: Action[]')
    expect(app).not.toContain('<CartDrawer')
    expect(cartState).not.toContain('drawerOpen')
    // Indisponibilidade (409) NÃO navega: o SubstituteSheet global sobe no lugar,
    // no momento exato do problema (menu/PDP/sacola). Reorder ainda navega (sucesso).
    expect(cartState).not.toContain("navigateTo('/sacola')")
    expect(app).toContain('<SubstituteSheet')
    expect(reorder).not.toContain('drawerOpen')
    expect(reorder).toContain("await navigateTo('/sacola')")
    expect(bottomNav).not.toContain("label: 'Finalizar'")
    expect(bottomNav).not.toContain("to: '/finalizar'")
    expect(bottomNav).toContain("to: '/sacola'")
    expect(bottomNav).not.toContain('drawerOpen')
    expect(bottomNav).toContain('cartPulse')
    expect(bottomNav).toContain('scale-125 ring-2 ring-primary/25')
    expect(header).not.toContain("label: 'Finalizar'")
    expect(header).not.toContain("to: '/finalizar'")
    expect(header).toContain('to="/sacola"')
    // O nome do link é o da barra de baixo, com a contagem (#2609).
    expect(header).toContain(':aria-label="cartLinkName(cart)"')
    expect(header).toContain('cartPulse')
    // Logo centralizado: sacola (badge) sempre visível à direita — não mais só no desktop.
    expect(header).toContain('lucide:shopping-bag')
    // Sticky no topo. A classe segue numa tag multi-linha porque o header também
    // desliza (transition-transform) — o invariante é sticky/top-0/z-40, não o formato.
    expect(header).toContain('class="shop-header-bar sticky top-0 z-40')
    // Barra utilitária: horário + ligar em 1 toque (omotenashi).
    expect(header).toContain('lucide:clock')
    expect(header).toContain('lucide:phone')
    // Hambúrguer (esq) abre um menu que BROTA verticalmente sob a navbar — seção
    // full-width em fundo da marca, lista estilo busca (decisão Pablo 2026-06-16).
    // A bottom-nav segue como navegação primária no mobile.
    expect(header).toContain('id="shop-menu-panel"')
    expect(header).toContain('data-shop-menu-panel')
    expect(header).toContain('Transition name="shop-menu-drop"')
    expect(header).toContain('aria-expanded="menuOpen"')
    expect(header).toContain('data-shop-menu-trigger')
    expect(header).toContain("'lucide:x' : 'lucide:menu'") // gatilho alterna menu↔x via <Icon>
    expect(header).toContain('Como funciona')
    expect(header).toContain('Redes sociais')
    expect(bottomNav).toContain("to: '/menu'")
    // O slot da conta continua existindo — mas ele deixou de ser um literal.
    // Deslogado ele é a PORTA ("Entrar", indo direto ao login com a página atual
    // guardada); logado ele é a conta. Antes dizia "Conta" nos dois casos, e quem
    // só queria se identificar acabava numa tela que não pediu.
    expect(bottomNav).toContain('accountNavEntry(')
    expect(header).toContain('accountNavEntry(')
    expect(header).not.toContain('shopping-basket')
    expect(header).not.toContain('session.shop.value?.tagline')
    expect(header).not.toContain('Compra rápida e acompanhada')
    expect(home).not.toContain('fixed bottom-20 right-4')
    expect(home).not.toContain('@click="drawerOpen = true"')
    expect(cartPage).toContain("action.ref === 'checkout'")
    expect(cartPage).toContain("checkoutAction?.label || 'Finalizar pedido'")
    expect(cartPage).toContain('<CartSummaryBreakdown :cart="cart" flat />')
    // O card de ação fica PRESO acima da navegação (`.shop-action-dock`), e a
    // página reserva o espaço dele (`.shop-dock-reserve`). Esta asserção pedia
    // `sticky bottom-20`, que é exatamente o que NÃO cumpre isso: sticky solta
    // o elemento quando o container acaba, e na sacola o container acaba 144px
    // antes do `<main>`, com o rodapé rolando mais ~590px depois. Medido em
    // 375x667, folga até a navegação: sticky 15 → 148 → 407 → fora da tela;
    // dock 15 em toda a rolagem, e igual no PWA iOS instalado.
    expect(cartPage).toContain('shop-action-dock')
    expect(cartPage).toContain('shop-dock-reserve')
    expect(cartPage).not.toContain('class="sticky bottom-20')
    expect(cartPage).toContain('rateLimitRecovery')
    // Indisponibilidade + substitutos saíram do banner inline da sacola e viraram
    // o SubstituteSheet global (bottom-sheet canônico, 1 toque, dispensável).
    const substituteSheet = read('app/components/SubstituteSheet.vue')
    expect(substituteSheet).toContain('data-substitute-sheet')
    expect(substituteSheet).toContain('<BottomSheet')
    expect(substituteSheet).toContain('addSubstitute')
    expect(substituteSheet).toContain('acceptAvailableQty')
    // Beco fechado (sem saldo, sem substituto, sem aviso): o "Tentar de novo" refazia a
    // mutação que acabara de falhar pelo mesmo motivo — placa apontando para a parede.
    // A saída é o cardápio de hoje.
    expect(substituteSheet).not.toContain('retryLastMutation')
    expect(substituteSheet).toContain('Ver o cardápio de hoje')
    expect(substituteSheet).toContain('dismissCartIssue')
    expect(substituteSheet).toContain('Agora não')
    expect(cartPage).not.toContain(':disabled="cart.is_empty || cart.has_unavailable_items"')
  })

  it('keeps mobile product add controls explicit before switching to quantity editing', () => {
    const action = read('app/components/CartQuantityAction.vue')
    const quantity = read('app/components/QuantityControl.vue')
    const productRoute = read('app/pages/produto/[sku].vue')
    const cartState = read('app/composables/useCartState.ts')
    const smoke = read('scripts/ux-smoke.mjs')

    expect(action).toContain('addTargetQty')
    expect(action).toContain("tone?: 'default' | 'inverted'")
    expect(action).toContain("const nextQty = props.addTargetQty ?? 1")
    // tone="inverted" = ação SOBRE o card escuro flutuante (CTA fixo mobile) → botão
    // Faubourg + texto Brass escuro (.shop-action-inverted), em vez do secondary/kraft.
    expect(action).toContain("tone === 'inverted' ? 'shop-action-inverted' : ''")
    // Pílula opaca (padrão iFood): nunca campo de form transparente sobre foto/CTA.
    expect(quantity).toContain('rounded-full border bg-background text-foreground shadow-sm')
    expect(quantity).toContain("tone === 'inverted' ? 'shop-qty-inverted' : ''")
    expect(quantity).not.toContain('<UiNumberField')
    // CTA sticky honesto: pílula com a qty real do carrinho, sem estado fantasma.
    expect(productRoute).not.toContain('mobileCtaTouched')
    // CTA flutuante mobile = card ink (burgundy escuro) + ação invertida (Faubourg/Brass escuro).
    expect(productRoute).toContain('shop-action-dock mt-4 rounded-lg border border-ink bg-ink p-3 text-ink-foreground shadow-lg md:hidden')
    expect(productRoute).toContain('shop-dock-reserve')
    expect(productRoute).not.toContain('class="sticky bottom-20')
    expect(productRoute).toContain(':qty="currentQty"')
    expect(productRoute).toContain('tone="inverted"')
    expect(cartState).not.toContain('drawerOpen')
    expect(smoke).toContain('cart page entry point should remain visible after add')
  })

  it('renders a projection-driven web footer in the shell', () => {
    const app = read('app/app.vue')
    const footer = read('app/components/ShopFooter.vue')
    const session = read('app/composables/useShopSession.ts')

    expect(app).toContain('<ShopFooter')
    expect(app).toContain('id="main-content"')
    expect(app).toContain('Pular para o conteúdo')
    expect(read('app/components/ShopHeader.vue')).toContain('bg-ink text-ink-foreground')
    // Status bar recolhida sai da tela: `inert` tira do leitor E do Tab. Só
    // `aria-hidden` deixava o "Ligar" focável e invisível (axe aria-hidden-focus).
    expect(read('app/components/ShopHeader.vue')).toContain(':inert="scrolled ? true : undefined"')
    expect(read('app/components/ShopHeader.vue')).not.toContain(':aria-hidden="scrolled')
    expect(footer).toContain('session.shop.value')
    expect(footer).toContain('session.openingHours.value')
    expect(footer).not.toContain('openingHours.slice')
    // Rodapé em tom médio-escuro neutro; texto secundário via opacity.
    // O safe-padding do bottom-nav vive NO footer (faixa fica escura, não clara).
    expect(footer).toContain('<footer class="shop-footer shop-bottom-safe">')
    expect(read('app/app.vue')).not.toContain('shop-bottom-safe')
    expect(footer).not.toContain('bg-muted/40')
    expect(footer).not.toContain('text-muted-foreground')
    expect(footer).toContain('Falar no WhatsApp')
    expect(session).toContain('openingHours')
  })

  it('keeps login copy and recovery actions projection-driven', () => {
    const login = read('app/pages/entrar.vue')
    const authPhone = read('app/utils/authPhone.ts')
    const authPresentation = read('app/presentation/auth.ts')

    // A home canônica já foi aguardada pelo shell; /entrar não duplica a busca.
    expect(login).toContain("useNuxtData<ShellResponse>('shopman-shell')")
    expect(login).not.toContain("key: 'storefront-login-home'")
    expect(login).toContain('shell.auth_copy')
    expect(login).toContain('shell.public_config.whatsapp_url')
    expect(login).toContain('const isCheckoutReturn')
    expect(login).toContain('const cartHasItems')
    // A copy da sacola pergunta pela SACOLA, não pela rota de origem: quem entra
    // pelo cabeçalho com a sacola cheia merece ler "Sua sacola está guardada"
    // tanto quanto quem volta do checkout.
    expect(login).toContain('const hasCartToKeep')
    expect(login).not.toContain('isCheckoutReturnWithCart')
    expect(login).toContain('if (hasCartToKeep.value) return copyMessage(authCopy.value?.wa_cart_kept')
    expect(login).toContain("hasCartToKeep.value ? 'Quero finalizar meu pedido' : 'Quero entrar na loja'")
    // As duas queixas de quem chega pelo site, respondidas na tela: o porquê
    // ("pra que eu tenho que fazer isso?") e os passos ("o que eu tenho que fazer?").
    expect(login).toContain('authCopy.value?.wa_why')
    expect(login).toContain('authCopy.value?.wa_steps')
    // A volta: a aba que apertou o botão entra sozinha quando a mensagem chega.
    expect(login).toContain('useWhatsappReturn(onWhatsappReturn)')
    expect(login).toContain(':waiting="waWaiting"')
    expect(login).toContain(':return-state="waReturnState"')
    expect(login).toContain('@check="waCheckNow"')
    expect(login).toContain('@use-sms="revealSms"')
    expect(login).toMatch(/function onWhatsappOpened \(\) \{\s*waArm\(\)\s*\}/)
    expect(read('app/composables/useWhatsappVerify.ts')).toContain("START_STORAGE_KEY = 'shopman:wa-verify-start'")
    expect(login).toContain('const stepTitle')
    expect(login).toContain('const stepDescription')
    // Campo claro sobre o cartão Faubourg do SMS (o canvas creme sumiria nele).
    expect(login).toContain('<UiInputGroup class="bg-card">')
    expect(login).toContain('<UiInputGroupAddon align="inline-start">')
    expect(login).toContain('<UiInputGroupInput')
    expect(login).toContain('name="phone"')
    expect(login).toContain('phoneRegion')
    expect(login).toContain('togglePhoneRegion')
    expect(login).toContain('authPhonePayload')
    expect(authPhone).toContain('phone_region')
    expect(authPhone).toContain('phone_normalized')
    expect(authPhone).toContain('target')
    // WhatsApp = a mensagem libera esta aba (e traz um access link de reserva);
    // SMS = fallback OTP push. O CTA é o próprio deep link (<a href>) no painel
    // apresentacional; o pai pré-aquece via waStart no mount (uma tela só).
    expect(login).toContain('useWhatsappVerify()')
    expect(login).toContain('<WhatsappVerifyPanel')
    expect(login).toContain(':deep-link="waDeepLink"')
    expect(read('app/composables/useWhatsappVerify.ts')).toContain('settleCart')
    expect(read('app/composables/useWhatsAppConfirm.ts')).toContain('settleCart')
    expect(login).toContain("requestCode('sms', $event)")
    expect(login).toContain('class="w-full justify-center"')
    // A PORTA DO SMS NOMEIA O QUE ENTREGA, e é a alternativa aceitável — não a
    // porta da frente. Link discreto, depois do único botão da tela.
    expect(login).toContain('Prefere receber um código por SMS?')
    expect(login).toContain('data-login-sms-door')
    // Sem `not.toContain` do rótulo antigo de propósito: ele aparece no
    // comentário que explica a troca, e uma asserção que obriga a escrever ao
    // redor dela não está medindo o código. Quem garante que a porta é uma só
    // são os testes de página, que clicam pelo rótulo.
    // O cartão do WhatsApp é CLARO; o envio manual é um cartão Faubourg dentro
    // dele, só na espera — ícone para copiar, link para abrir. O cartão que a
    // porta do SMS abre também é Faubourg. A ajuda é cartão transparente, e só
    // aparece esperando algo (código ou mensagem).
    const waPanel = read('app/components/WhatsappVerifyPanel.vue')
    expect(waPanel).toContain('class="rounded-lg border bg-card p-4 shop-stack-block"')
    expect(waPanel).not.toContain('bg-bottomnav')
    expect(waPanel).toMatch(/class="shop-surface-faubourg[^"]*"\s+data-login-whatsapp-manual/)
    expect(login).toMatch(/class="shop-surface-faubourg[^"]*"\s+data-login-sms-form/)
    expect(login).toContain('v-if="supportUrl && (step === \'code\' || waWaiting) && !authErrorOffersSupport(error)" class="rounded-lg border bg-transparent p-4 text-center" data-login-support')
    // AA do texto secundário sobre o Faubourg não pode depender do tema: a
    // superfície remapeia o muted a partir do próprio texto.
    expect(read('app/assets/css/tailwind.css')).toContain('--muted-foreground: color-mix(in srgb, var(--foreground) 78%, var(--shop-bottomnav));')
    expect(waPanel).not.toContain('bg-cta text-cta-foreground')
    expect(waPanel).not.toContain('data-login-whatsapp-or')
    expect(waPanel).toContain('size="icon-lg"')
    expect(waPanel).toContain('variant="link"')
    expect(login).not.toContain('Entrar com o rosto ou a digital')
    // A entrada pela chave existe, mas só onde a chave mora: nunca um botão para todos.
    expect(login).toContain('passkeyHere.value = passkeySupported() && passkeyRememberedHere()')
    expect(login).toContain('v-if="passkeyHere && !waWaiting"')
    expect(read('app/components/WhatsappVerifyPanel.vue')).toContain('Gerando link')
    expect(read('app/components/WhatsappVerifyPanel.vue')).toContain(':aria-busy="isStarting && !canOpenWhatsApp"')
    expect(login).toContain('<UiFieldLabel for="trusted-device" class="w-full">')
    expect(login).not.toContain('<UiButtonGroup')
    expect(login).not.toContain('max-w-xl')
    expect(login).not.toContain('class="rounded-md border p-3"')
    expect(login).toContain('response.dev_console_hint')
    expect(login).not.toContain('debug_otp_code')
    expect(login).not.toContain('data-testid="debug-otp-alert"')
    expect(login).toContain('Código no terminal local')
    // Login editorial: passos direto no background (sem card), h1 semântico,
    // máquina de passos/erros em presentation/auth.ts.
    expect(login).not.toContain('<UiCard')
    expect(login).toContain('<h1 class="shop-title">')
    expect(login).toContain("from '~/presentation/auth'")
    expect(authPresentation).toContain('export function authStep')
    expect(authPresentation).toContain('export function authErrorView')
    expect(authPresentation).toContain('export function resendCooldown')
    expect(authPresentation).toContain('export function welcomeNameValue')
    // Rate limit é recuperação calma (sem banner vermelho); reenviar tem cooldown.
    expect(login).toContain("error.kind === 'rate_limit'")
    expect(login).toContain('data-login-resend')
    expect(login).toContain('Reenviar código')
    expect(login).toContain('Trocar telefone')
    // Polish pass aprovado (2026-06-12): máscara BR no input, telefone legível,
    // TTL do código visível, foco segue o passo, momentos de feedback antes do
    // redirect (copy do servidor), tela sem breadcrumb (foco vence).
    expect(login).toContain('maskPhoneInput')
    expect(login).toContain('requestedPhoneDisplay')
    expect(login).toContain('code_expires_at')
    expect(login).toContain('Vale até')
    // O foco segue o passo pelo mecanismo canônico (useNextFocus), não por
    // rolagem/foco escritos à mão na página.
    expect(login).toContain('useNextFocus(step)')
    expect(login).toContain(':data-focus-target="step"')
    // O título do passo para na linha de foco COM respiro: 16px do bloco
    // (`-mt-4 pt-4`, o mesmo py-4 do passo do checkout), sem encostar no fio.
    expect(login).toContain('<section :data-focus-target="step" class="shop-stack-block -mt-4 pt-4 outline-none" tabindex="-1">')
    expect(login).not.toContain('scrollTo(')
    expect(login).not.toContain('.focus(')
    expect(login).toContain('data-login-moment')
    expect(login).toContain('device_trust_redirecting')
    expect(login).toContain('device_trust_saved')
    expect(login).toContain('O código não chegou?')
    expect(login).toContain('Falar com a loja')
    expect(login).not.toContain('<UiBreadcrumbs')
    // Visual aprovado (2026-06-12): PIN sem placeholder "0" fantasma; telefone
    // não quebra no meio; CTAs principais ≥40px; confiar-no-aparelho é linha
    // editorial (hairlines) com switch, não caixa com checkbox.
    expect(login).not.toContain('placeholder="0"')
    expect(login).toContain('whitespace-nowrap font-semibold tabular-nums')
    expect(login).toContain('size="lg"')
    expect(login).toContain('data-login-trust')
    expect(login).toContain('<UiSwitch id="trusted-device"')
    expect(login).not.toContain('<UiCheckbox')
    // Welcome gate omotenashi = SÓ o nome: PATCH profile, com saída discreta.
    expect(login).toContain('requires_welcome')
    expect(login).toContain('welcome_suggested_name')
    expect(login).toContain("apiPath('/api/v1/account/profile/')")
    expect(login).toContain('data-login-welcome')
    expect(login).toContain('Deixar para depois')
    expect(login).toContain("'Como podemos te chamar?'")
    // A pergunta de novidades NÃO é passo do login (decisão de 17/09): nada de
    // bloco de novidades, "Antes de entrar" ou marketing-prompt na tela de entrada.
    expect(login).not.toContain('marketing-prompt')
    expect(login).not.toContain('welcomeMarketing')
    expect(login).not.toContain('welcomeAsks')
    expect(login).not.toContain('Antes de entrar')
    expect(login).not.toContain('Uma pergunta rápida')
    expect(login).not.toContain('Novidades')
    expect(login).not.toContain('type="date"')
    expect(login).not.toContain('welcomeBirthday')
    // Ela é um bottom sheet na página de destino, montado UMA vez no shell e
    // dirigido pela sessão: chave que nasce DESLIGADA, SÓ consentimento — sem
    // data de nascimento, sem frase de idade —, e a resposta vai para o endpoint
    // do carimbo (fechar = `whatsapp: false`) — nunca um opt-out.
    const sheet = read('app/components/MarketingPromptSheet.vue')
    expect(read('app/app.vue')).toContain('<MarketingPromptSheet />')
    expect(sheet).toContain('<BottomSheet')
    expect(sheet).toContain('isShopInviteRouteExcluded(route.path)')
    expect(sheet).toContain('orderSecured.value')
    expect(sheet).toContain('session.welcomeAsksMarketing.value')
    expect(sheet).toContain('<UiSwitch')
    expect(sheet).toContain('id="marketing-prompt-whatsapp"')
    expect(sheet).toContain('const whatsapp = ref(false)')
    expect(sheet).toContain("apiPath('/api/v1/account/marketing-prompt/')")
    expect(sheet).toContain('body: { whatsapp: optIn }')
    expect(sheet).not.toContain("enabled: false")
    expect(sheet).not.toContain('type="date"')
    // Copy FINAL, três linhas + chave + fechar, e nada além.
    expect(sheet).toContain('title="Saber das fornadas antes de todo mundo?"')
    expect(sheet).toContain('Combinado. Você vai saber primeiro.')
    expect(templateOnly(sheet)).not.toMatch(/Continuar|Deixar para depois|Novidades da Nelson|Termos|Conta ›|\b18\b|maior|nascimento/i)
    // O rótulo da chave + a linha miúda são a evidência do consentimento: o
    // servidor grava exatamente estas (MARKETING_PROMPT_DISCLOSURE em
    // shopman/storefront/api/account.py).
    expect(sheet).toContain('Avisos pelo WhatsApp')
    expect(sheet).toContain('Mude quando quiser em Preferências.')
    // A maioridade é declarada ao ENTRAR, em toda porta com tela (login e access
    // link): frase fixa de presentation/auth.ts, com link para os Termos. Nunca
    // "18", "anos" ou "adulto" na copy voltada ao cliente.
    const access = read('app/pages/a.vue')
    for (const source of [login, access]) {
      expect(source).toContain('data-login-adult-declaration')
      expect(source).toContain('LOGIN_ADULT_DECLARATION_LEAD')
      expect(source).toContain('to="/termos"')
      expect(templateOnly(source)).not.toMatch(/\b18\b|\banos\b|\badult[oa]s?\b/i)
    }
    // Device trust e ajuda continuam server-driven/editorial.
    expect(login).toContain('device_trust_prompt')
    expect(login).toContain('data-login-support')
  })

  it('keeps passkey opt-in out of shopping flows and copy-neutral in security', () => {
    const checkout = read('app/pages/finalizar.vue')
    const account = read('app/pages/conta/index.vue')
    const security = read('app/pages/conta/seguranca.vue')
    const passkey = read('app/composables/usePasskey.ts')

    expect(surfaceVueFiles).not.toContain('app/components/PasskeyInviteCard.vue')
    expect(checkout).not.toContain('PasskeyInviteCard')
    expect(account).not.toContain('PasskeyInviteCard')
    // A entrada pela chave existe (/entrar chama `signIn`), então a Segurança promete
    // entrar com ela, e o ativar marca o navegador para a porta aparecer.
    expect(security).toContain('Com a chave deste aparelho, você entra num toque')
    expect(read('app/pages/entrar.vue')).toContain('Entrar com a chave deste aparelho')
    expect(passkey).toContain('rememberPasskeyHere()')
    expect(security).toContain('lucide:key-round')
    expect(`${security}\n${passkey}`).not.toMatch(/rosto|digital|scan-face/i)
  })

  it('pins Sair to the top-right of the account header, on the greeting line', () => {
    const account = read('app/pages/conta/index.vue')
    const header = account.slice(account.indexOf('<header'), account.indexOf('</header>'))

    // `flex-wrap` decide a quebra pelo tamanho MÁXIMO do conteúdo: assim que a
    // contagem de pedidos cresce, o botão "Sair" desce para a linha de baixo.
    expect(header).toContain('class="flex items-start justify-between gap-3"')
    expect(header).not.toContain('flex-wrap')
    // A coluna da saudação encolhe; o botão nunca.
    expect(header).toContain('min-w-0 flex-1')
    expect(header).toMatch(/<UiButton[^>]*icon="lucide:log-out"[^>]*class="shrink-0"/)
  })

  it('keeps auth routes themed without letting shell home clobber auth/cart state', () => {
    const app = read('app/app.vue')
    const access = read('app/pages/a.vue')
    const session = read('app/composables/useShopSession.ts')
    const shell = read('app/composables/useStorefrontShell.ts')

    expect(app).toContain('const AUTH_SHELL_ROUTES')
    expect(app).toContain('const authShellRoute')
    expect(app).toContain("new Set(['/entrar', '/a'])")
    expect(app).toContain('AUTH_SHELL_ROUTES.has(route.path)')
    expect(app).toContain('await useStorefrontShell()')
    expect(shell).toContain('server: true')
    expect(shell).toContain("dedupe: 'defer'")
    expect(app).toContain('preserveAuthenticated: authRoute')
    expect(app).toContain('if (!authRoute) setFromServer(value?.cart)')
    expect(session).toContain('preserveAuthenticated')
    expect(access).toContain('await exchangeToken()')
    expect(access).toContain('trySystemBrowserHandoff')
    expect(access).toContain('isInAppBrowser()')
    expect(access).toContain('systemBrowserUrl(handoff.url)')
    expect(access).toContain("apiPath('/api/v1/auth/handoff/')")
    expect(access).not.toContain('data-access-browser-handoff')
    expect(access).not.toContain('Abrir no meu navegador')
  })

  it('uses scaffolded UI Thing components for OTP, empty states and structured fields', () => {
    const login = read('app/pages/entrar.vue')
    const menu = read('app/pages/menu.vue')
    const productRoute = read('app/pages/produto/[sku].vue')
    const upsellRail = read('app/components/CartUpsellRail.vue')
    const cartPage = read('app/pages/sacola.vue')

    expect(read('app/components/Ui/PinInput/PinInput.vue')).toContain('PinInputRoot')
    expect(read('app/components/Ui/Field/Field.vue')).toContain('data-slot="field"')
    expect(read('app/components/Ui/Empty/Empty.vue')).toContain('data-slot="empty"')
    expect(read('app/components/Ui/DescriptionList/DescriptionList.vue')).toContain('data-slot="description-list"')
    expect(read('app/components/Ui/ScrollArea/ScrollArea.vue')).toContain('ScrollAreaRoot')
    expect(read('app/components/Ui/InputGroup/InputGroup.vue')).toContain('data-slot="input-group"')

    expect(login).toContain('<UiPinInput')
    expect(login).toContain('<UiField')
    expect(login).toContain('<UiInputGroup')
    expect(login).not.toContain('id="login-code" v-model="code"')
    expect(cartPage).toContain('<UiEmpty')
    expect(menu).toContain('<UiEmpty')
    // PDP editorial: informação direto no background, sem card branco.
    expect(productRoute).not.toContain('<UiCard')
    // Acordeão full-width no mobile: hairlines ponta a ponta; trigger alinhado
    // ao título e interior aberto com recuo extra (+16px sobre o trigger).
    expect(productRoute).toContain('class="-mx-4 mt-6 border-t sm:-mx-6 lg:mx-0 [&_[data-slot=accordion-trigger]]:font-semibold sm:[&_[data-slot=accordion-trigger]]:px-6 lg:[&_[data-slot=accordion-trigger]]:px-4 [&_[data-slot=accordion-content]>div]:px-8 [&_[data-slot=accordion-content]>div]:pt-3 [&_[data-slot=accordion-content]>div]:pb-6 sm:[&_[data-slot=accordion-content]>div]:px-10 lg:[&_[data-slot=accordion-content]>div]:px-4 lg:[&_[data-slot=accordion-content]>div]:pt-2 lg:[&_[data-slot=accordion-content]>div]:pb-4"')
    expect(productRoute).toContain('<ProductRecommendations :sku="sku"')
    // Título do cross-sell vem do registro omotenashi (PRODUCT_CROSS_SELL_HEADING).
    expect(read('app/components/ProductRecommendations.vue')).toContain('recommendations.heading')
    expect(read('app/components/ProductRecommendations.vue')).toContain('<ProductListItem')
    expect(productRoute).toContain('% VD')
    expect(upsellRail).toContain('<UiItem variant="outline" size="sm" class="w-full items-stretch gap-3 rounded-none border-0 bg-card p-3">')
    expect(upsellRail).toContain('<UiItemHeader>')
    expect(upsellRail).toContain('function productRoute (sku: string)')
    expect(upsellRail).toContain(':to="productRoute(upsell.sku)"')
    expect(upsellRail).toContain('class="shop-photo-frame shop-photo-frame-sm"')
    expect(upsellRail).toContain('class="block w-full rounded-none"')
    expect(upsellRail).toContain(':aria-label="`Ver detalhes de ${upsell.name}`"')
    expect(upsellRail).toContain('<UiItemMedia v-if="upsell.image_url" variant="image"')
    expect(upsellRail).toContain('class="aspect-[4/3] h-auto w-full rounded-none"')
    expect(upsellRail).toContain('aspect-[4/3]')
    expect(upsellRail).toContain('<UiItemFooter class="w-full">')
    expect(upsellRail).toContain('<div class="w-full [&>button]:w-full">')
    expect(upsellRail).toContain('<CartQuantityAction')
  })

  it('keeps cart lines editable with explicit remove instead of hidden decrement removal', () => {
    const cartPage = read('app/pages/sacola.vue')
    const quantity = read('app/components/QuantityControl.vue')

    expect(quantity).toContain('minQty')
    expect(cartPage).toContain(':min-qty="1"')
    expect(cartPage).toContain('removeLine(line)')
    // Carrinho editorial: linhas com hairline direto no background, sem cards.
    expect(cartPage).toContain('data-cart-line-item')
    expect(cartPage).not.toContain('<UiCard')
    expect(cartPage).toContain('icon="lucide:trash-2"')
    expect(cartPage).toContain(':aria-label="`Remover ${line.name}`"')
    // Lixeira sempre viva: mutações otimistas não bloqueiam remoção.
    expect(cartPage).not.toContain(':disabled="cart.summary_pending"')
    // Preço da linha na dupla do cardápio (beta 06/11), com a decisão do dono 1
    // de 16/11/2026: o unitário e o total falam o preço com desconto, cada um
    // com o cheio riscado ao lado e a palavra "antes" (risco mudo não se ouve).
    expect(cartPage).toContain('data-cart-line-price')
    expect(cartPage).toContain('cada, antes <span class="line-through">{{ linePrice(line).original }}</span>')
    expect(cartPage).toContain('{{ linePrice(line).current }}')
    expect(cartPage).toContain('<CartLineTotal :line="line" stacked')
    expect(cartPage).not.toContain('line.total_display')
    const lineTotal = read('app/components/CartLineTotal.vue')
    expect(lineTotal).toContain('antes <span class="line-through">{{ total.original }}</span>')
    // Quando fica pronto: a promessa do servidor na linha de fornada e, no alto,
    // para quando fica o pedido (WP-L03). "Previsto para" saiu da sacola.
    expect(cartPage).toContain('data-cart-line-promise')
    expect(cartPage).toContain('data-cart-ready-line')
    expect(cartPage).not.toContain('plannedForNotice')
    expect(cartPage).toContain('<CartUpsellRail v-if="cart.upsell"')
    // Planned-hold transparente: badges por linha + banner com countdown.
    expect(cartPage).toContain('data-cart-line-awaiting')
    expect(cartPage).toContain('data-cart-line-ready')
    expect(cartPage).toContain('data-cart-hold-banner')
    // O selo antigo só sobra quando a promessa não veio. O aviso de prioridade da
    // linha em espera é decisão do dono de 14/07/2026 e continua na sacola.
    // EXPERIMENT(cardapio-dia-primeiro) remove_after 2027-02-22
    // A linha da sacola datada (B) só traz a hora que difere da do pedido; em A, `linePromise` é o `cartLinePromise` de sempre.
    // O selo e o aviso de fila só na linha em espera SEM promessa (DEV-2026-1235).
    expect(cartPage).toContain("holdFor(line)!.kind === 'awaiting' && line.waitlist_notice")
    expect(cartPage).toContain('{{ line.waitlist_notice }}')
    // "Continuar comprando" uma vez por tela: embaixo da lista só no celular.
    expect(cartPage).toContain('md:hidden"\n              data-cart-continue-mobile')
    expect(cartPage).toContain('Tudo pronto! Confirme')
    expect(cartPage).toContain('Tempo restante:')
  })

  it('fecha o resumo com as linhas: Subtotal é a soma delas, e só cupom e pontos são subtraídos', () => {
    const summary = read('app/components/CartSummaryBreakdown.vue')
    const cartPage = read('app/pages/sacola.vue')
    const checkout = read('app/pages/finalizar.vue')

    const cartPresentation = read('app/presentation/cart.ts')
    expect(summary).toContain("import type { CartProjection } from '~/types/shopman'")
    // Decisão do dono 1 (16/11/2026): a promoção do produto abate na linha, o
    // Subtotal é a soma das linhas como a tela as mostra, a nota diz quanto as
    // promoções já abateram (sem subtrair de novo) e as linhas assinadas são só
    // as do pedido. A conta fecha (Subtotal − Descontos do pedido = Total). Nada
    // de strikethrough no resumo nem de desconto aparecendo duas vezes.
    expect(summary).toContain('{{ cart.lines_subtotal_display }}')
    expect(summary).toContain('promoSavingsNote(cart)')
    expect(summary).toContain('v-for="discount in cart.order_discount_lines"')
    expect(summary).not.toContain('original_subtotal')
    expect(summary).not.toContain('line-through')
    expect(summary).toContain('discountDisplay(discount.amount_display)')
    expect(cartPresentation).toContain("return value.startsWith('-') ? value : `- ${value}`")
    // A revisão do checkout conta a mesma conta, com o mesmo total de linha.
    expect(checkout).toContain('{{ cart.lines_subtotal_display }}')
    expect(checkout).toContain('v-for="discount in cart.order_discount_lines"')
    expect(checkout).toContain('<CartLineTotal :line="line"')
    expect(checkout).not.toContain('line.total_display')
    expect(cartPage).not.toContain('{{ cart.subtotal_display }}</span>')
    // Cupom mora no CHECKOUT (decisão Pablo 2026-06-16), não mais no carrinho —
    // aplicar/remover via cart state + refresh() do payload do checkout.
    expect(cartPage).not.toContain('data-cart-coupon')
    expect(checkout).toContain('data-checkout-coupon')
    // Cupom = toggle-card único: aplicado vira "Cupom XYZ aplicado" (toggle ON);
    // desligar o toggle remove (onCouponToggle → dropCoupon).
    expect(checkout).toContain('{{ cart.coupon_code }}')
    expect(checkout).toContain('onCouponToggle')
    expect(checkout).toContain('await applyCoupon(coupon.value.trim())')
    expect(checkout).toContain('await refresh()')
    expect(checkout).toContain('couponIssue')
    expect(checkout).toContain(':aria-invalid="!!couponIssue"')
    expect(checkout).toContain('id="checkout-coupon-error"')
  })

  it('keeps alpha-test search discoveries canonized in the UI source', () => {
    const overlay = read('app/components/SearchOverlay.vue')
    const menu = read('app/pages/menu.vue')

    expect(menu).toContain('resolveSectionRefFromParam')
    expect(menu).toContain('dynamicCollectionPublicSlug')
    expect(menu).toContain('watch(() => route.query.secao, applyRouteSection)')
    expect(menu).toContain('class="min-h-11 min-w-11 shrink-0 rounded-full"')
    expect(overlay).toContain(':placeholder="open ?')
    expect(overlay).toContain('v-if="open" class="min-h-0 flex-1 overflow-y-auto"')
    expect(overlay).toContain('data-search-filter-chips')
    expect(overlay).toContain(':to="collectionTargetForSearchOption(option)"')
    expect(overlay.indexOf('data-search-filter-chips')).toBeLessThan(overlay.indexOf('data-search-results'))
    expect(overlay).toContain('class="h-11 min-w-0 flex-1 rounded-none border-0 bg-transparent shadow-none focus-visible:ring-0 dark:bg-transparent"')
    expect(overlay).toContain('class="min-h-11 rounded-full px-3"')
    expect(overlay).toContain('<ProductListItem')
    expect(overlay).toContain('framed')
  })

  it('keeps alpha-test tap targets and test CTAs visibly actionable', () => {
    const header = read('app/components/ShopHeader.vue')
    const loginWhatsapp = read('app/components/WhatsappVerifyPanel.vue')
    const payment = read('app/components/PaymentBlock.vue')
    const accessBridge = read('app/pages/a.vue')

    expect(header).toContain('flex min-h-11 items-center gap-3')
    expect(header).toContain('inline-flex min-h-6 items-center text-sm font-semibold')
    // Este exigia `bg-cta text-cta-foreground` nos dois botões do envio manual:
    // prendia por teste a ênfase que fazia o rodapé manual competir com o CTA
    // principal. O que ele deve garantir é ALVO DE TOQUE, não cor — o copiar
    // tem a altura do CTA (`icon-lg`, 40px), com nome acessível, e o abrir é
    // link com altura de toque em vez de texto colado no parágrafo.
    expect(loginWhatsapp).toContain('size="icon-lg"')
    expect(loginWhatsapp).toContain('aria-label="codeCopied')
    expect(loginWhatsapp).not.toContain('class="h-auto px-0"')
    expect(payment).toContain('Pagamento de teste')
    expect(payment).toContain('size="lg"')
    expect(payment).toContain('{{ copy.pix_pending_note }}')
    expect(payment).toContain('{{ copy.pix_auto_update_note }}')
    expect(payment).not.toContain('Assim que o pagamento cair')
    expect(payment).not.toContain('começa quando o código aparecer.')
    expect(accessBridge).toContain("response.redirect || '/'")
  })

  it('keeps preference and unavailable-item fixes wired into storefront pages', () => {
    const menu = read('app/pages/menu.vue')
    const favorites = read('app/components/MenuFavoritesShelf.vue')
    const product = read('app/pages/produto/[sku].vue')

    expect(menu).toContain(':hide-dietary-warnings="dietaryFilterOn"')
    expect(menu).toContain(':available-only="availableOnly"')
    expect(favorites).toContain('visibleItems')
    expect(favorites).toContain('compatibleItems(available, props.showUninformed, props.showMayContain)')
    expect(product).toContain('unavailableReason')
    // Nem comprar nem avisar: o rótulo "Indisponível" era um botão morto, e a palavra já
    // está na etiqueta da foto. No lugar dele, uma saída de verdade.
    expect(product).toContain('deadEnd')
    expect(product).toContain('Ver itens parecidos')
  })

  it('keeps account logic in the pure presentation layer and guards every sub-page', () => {
    // Arc 9: conta deixa de ser monólito de tabs; vira hub + sub-páginas, com a
    // lógica pura (fidelidade, navegação, ícone de aparelho) em presentation/account.ts.
    const presentation = read('app/presentation/account.ts')
    expect(presentation).toContain('export function loyaltyView')
    expect(presentation).toContain('export function loyaltyStampSlots')
    expect(presentation).toContain('export function accountNavCards')
    expect(presentation).toContain('export function deviceIcon')
    expect(presentation).toContain('export function reorderActionFrom')
    expect(presentation).toContain('export function ordersEmptyCopy')

    // Guarda de auth compartilhada — sem fetch de sessão duplicado por página.
    const guard = read('app/middleware/account.ts')
    expect(guard).toContain('defineNuxtRouteMiddleware')
    expect(guard).toContain("apiPath('/api/auth/session/')")
    expect(guard).toContain('navigateTo(`/entrar?next=')
    for (const page of ['index', 'pedidos', 'enderecos', 'perfil', 'preferencias', 'seguranca']) {
      expect(read(`app/pages/conta/${page}.vue`)).toContain("definePageMeta({ middleware: 'account' })")
    }
  })

  it('uses Field + reka modelValue switches for preferences and Item for trusted devices', () => {
    const prefs = read('app/pages/conta/preferencias.vue')
    expect(prefs).toContain('<UiFieldLegend>Preferências alimentares</UiFieldLegend>')
    expect(prefs).toContain('orientation="horizontal"')
    expect(prefs).toContain('<UiSwitch')
    // reka 2.x: modelValue/update:model-value, NUNCA :checked/@update:checked.
    expect(prefs).toContain(':model-value="pref.is_active"')
    expect(prefs).toContain('@update:model-value="toggleFood(pref)"')
    expect(prefs).toContain(':model-value="pref.enabled"')
    expect(prefs).toContain('@update:model-value="setNotification(\'news\', pref.key, !pref.enabled)"')
    expect(prefs).toContain('@update:model-value="setNotification(\'order\', pref.key, !pref.order_notifications_enabled)"')
    expect(prefs).toContain('v-for="pref in group.prefs"')
    expect(prefs).toContain('v-for="pref in summary?.notification_preferences || []"')
    expect(prefs).not.toContain(':checked')
    expect(prefs).not.toContain('@update:checked')
    expect(prefs).toContain('@click="stockAlertCancelTarget = subscription"')
    expect(prefs).toContain('<UiAlertDialogTitle>Cancelar este aviso?</UiAlertDialogTitle>')
    expect(prefs).toContain("@click=\"changeStockAlert(stockAlertCancelTarget, 'cancel')\"")

    const security = read('app/pages/conta/seguranca.vue')
    expect(security).toContain("apiPath('/api/v1/account/devices/')")
    expect(security).toContain("apiPath('/api/v1/account/export/')")
    expect(security).toContain("apiPath('/api/v1/account/delete/')")
    expect(security).toContain('deleteAccountAcknowledged')
    expect(security).toContain('crypto.randomUUID()')
    expect(security).toContain("'Idempotency-Key': deleteAccountIdempotencyKey.value")
    expect(security).toContain('body: { code: stepUpCodeStr.value, purpose: pendingStepUpPurpose.value }')
    expect(security).toContain('Exportar meus dados')
    expect(security).toContain('Excluir minha conta')
    expect(security).toContain('privacy_requests_available')
    expect(security).toContain('Solicitações temporariamente indisponíveis')
    expect(security).toContain(':disabled="!privacyRequestsAvailable"')
    expect(security).toContain('<UiItem v-for="device in accountDevices" :key="device.id" variant="outline" class="bg-card">')
    expect(security).toContain('<UiItemMedia variant="icon"')
    expect(security).toContain(':name="deviceIcon(device.label)"')
    expect(security).toContain('askRevokeDevice(device)')
    expect(security).toContain('confirmRevokeDevice')

    const profile = read('app/pages/conta/perfil.vue')
    expect(profile).toContain("apiPath('/api/v1/account/profile/')")
    expect(profile).toContain('saveProfile')
    expect(profile).toContain('Salvar perfil')
  })

  it('lets the customer change the account phone number, and proves the new one first', () => {
    const security = read('app/pages/conta/seguranca.vue')

    // Os dois passos, nesta ordem: informar o número novo e confirmar o código
    // que chega NELE. Um botão que trocasse direto seria sequestro de conta —
    // apontar a conta de alguém para um número seu e esperar o próximo OTP.
    expect(security).toContain("apiPath('/api/v1/account/phone/request/')")
    expect(security).toContain("apiPath('/api/v1/account/phone/confirm/')")
    expect(security).toContain('Mudar número')
    expect(security).toContain('Enviar código')
    expect(security).toContain('Confirmar mudança')
    expect(security).toContain('<UiPinInput')

    // A recusa rica do servidor chega inteira à tela — com as saídas. Cair no
    // genérico apagaria o motivo, que foi o defeito que o PR #553 consertou no
    // e-mail e que esta tela não pode repetir no telefone.
    expect(security).toContain('profileIssueFrom')
    expect(security).toContain('phoneChangeIssue.actions')

    // ⚠️ Antes do número novo, o ATUAL (laudo 23/10, S2): sem isto, quem recebeu um link
    // encaminhado apontava a conta para o número dele. A troca abre pelo step-up e retoma
    // o passo quando a confirmação vence no meio.
    expect(security).toContain("void requireStepUp('phone', showPhoneChange)")
    expect(security).toContain("data?.code !== 'step_up_required'")
    expect(security).toContain('Antes de mudar o número, confirme que a conta é sua')

    // ⚠️ A tela nunca diz de quem é o número: quem pede a troca é um
    // desconhecido em relação ao dono, e aqui o número é a identidade de quem
    // entra. A frase vem do servidor, e o servidor não manda o dono.
    expect(security).not.toMatch(/pertence a|é de |candidates/i)

    // O perfil para de dizer que só existe "entrar com outra conta", agora que
    // existe o caminho que leva a conta junto.
    const profile = read('app/pages/conta/perfil.vue')
    expect(profile).toContain('/conta/seguranca')
    expect(profile).toContain('Leve a conta junto')

    // Trocar o e-mail também pede o código no número atual, e só quando o e-mail MUDA.
    expect(profile).toContain("body: { code: stepUpCodeStr.value, purpose: 'email' }")
    expect(profile).toContain('if (emailChanges()) {')
    expect(profile).toContain("apiPath('/api/auth/request-code/')")
  })

  it('lets authenticated customers manage addresses through the canonical AddressPicker', () => {
    const account = read('app/pages/conta/enderecos.vue')

    expect(account).toContain("apiPath('/api/v1/account/addresses/')")
    expect(account).toContain('refresh: refreshAddresses')
    expect(account).toContain('openCreateAddress')
    expect(account).toContain('openEditAddress(address)')
    expect(account).toContain('setDefaultAddress(address)')
    expect(account).toContain('askDeleteAddress(address)')
    expect(account).toContain('deleteAddress')
    expect(account).toContain("method: 'DELETE'")
    expect(account).toContain('<BottomSheet')
    expect(account).toContain('v-model:open="addressSheetOpen"')
    expect(account).toContain('<UiAlertDialog v-model:open="addressDeleteOpen">')
    // ADDRESS-UX-PLAN: componente único — a conta não duplica formulário.
    expect(account).toContain('<AddressPicker')
    expect(account).toContain('context="account"')
    expect(account).toContain(':editing-address="addressEditing"')
    expect(account).not.toContain('addressForm')
    expect(account).not.toContain('saveAddress')
    expect(account).toContain('Adicionar endereço')
    // Títulos do sheet (Adicionar/Editar) vêm da presentation pura.
    expect(account).toContain('addressSheetTitle(addressMode.value)')
    expect(read('app/presentation/account.ts')).toContain("return mode === 'create' ? 'Adicionar endereço' : 'Editar endereço'")
    expect(account).not.toMatch(/<(button|input|select|textarea)\b/)
  })

  it('drives SEO from the pure presentation layer (JSON-LD + canonical server-side)', () => {
    // SEO técnico mora em presentation/seo.ts (puro, testado), consumido por
    // PDP/home no SSR — canonical via useRequestURL, JSON-LD schema.org.
    const seo = read('app/presentation/seo.ts')
    expect(seo).toContain('export function productJsonLd')
    expect(seo).toContain('export function bakeryJsonLd')
    expect(seo).toContain('export function breadcrumbJsonLd')
    expect(seo).toContain("'@type': 'Product'")
    expect(seo).toContain("'@type': 'Bakery'")

    const pdp = read('app/pages/produto/[sku].vue')
    expect(pdp).toContain("from '~/presentation/seo'")
    expect(pdp).toContain('useRequestURL()')
    expect(pdp).toContain("rel: 'canonical'")
    expect(pdp).toContain('productJsonLd(')
    expect(pdp).toContain('breadcrumbJsonLd(')
    expect(pdp).toContain('application/ld+json')

    const home = read('app/pages/index.vue')
    expect(home).toContain('bakeryJsonLd(')
    expect(home).toContain("rel: 'canonical'")
  })

  it('keeps block-level badges out of <p> (hydration-safe content model)', () => {
    // `<p>` é conteúdo de fraseado: um `<div>` (ex.: UiBadge) dentro de `<p>` é
    // HTML inválido — o parser do browser auto-fecha o `<p>` no bloco e o vdom
    // do Vue espera o aninhado → hydration mismatch (revisão alpha 28/08, O7,
    // /conta/enderecos, badge "Padrão" em endereço default). O alvo para o
    // guardrail é o bloco dentro do `<p>` (lookahead temperado para não cruzar
    // o `</p>` e dar falso positivo em `<p>…</p><div>`).
    const blockInP = /<p\b[^>]*>(?:(?!<\/p>)[\s\S])*<(?:div|UiBadge)\b/
    const offenders = surfaceVueFiles
      .filter(file => blockInP.test(read(file)))
      .map(file => relative(root, join(root, file)))

    expect(offenders).toEqual([])
  })

  it('keeps badges discreet and reserves success tone for explicit alerts', () => {
    const offenders = surfaceVueFiles
      .filter(file => /<UiBadge[^>]*variant="success"/.test(read(file)))
      .map(file => relative(root, join(root, file)))

    expect(offenders).toEqual([])
    expect(read('app/utils/display.ts')).toContain("availability === 'available') return 'secondary'")
    expect(read('app/utils/display.ts')).not.toContain("availability === 'available') return 'success'")
  })

  it('keeps destructive promise alerts readable instead of full red banners', () => {
    const tracking = read('app/pages/pedido/[ref]/index.vue')
    const css = read('app/assets/css/tailwind.css')

    expect(css).toContain('--destructive-foreground: oklch(0.985 0 0)')
    expect(tracking).toContain('variant="default"')
    expect(tracking).toContain(':class="statusPanelClass"')
    // Sinal "ao vivo" vive no ícone, sem texto extra: halo que expande e some
    // (`animate-ping`) atrás dele. `animate-pulse` sozinho é opacidade 1→0.5 em
    // 2s — num ícone de 16px, imperceptível. Só enquanto o dado está fresco;
    // envelhecendo, quem fala é o carimbo. `motion-safe` respeita reduced-motion.
    expect(tracking).toContain('<template #icon>')
    expect(tracking).toContain('motion-safe:animate-ping')
    expect(tracking).toContain('tracking.is_active && !freshness.isStale')
    // Tracking: tom→classe/ícone do painel agora vive em presentation/orderTracking.ts;
    // o acento na borda esquerda (não banner cheio) permanece a regra.
    const trackingPresentation = read('app/presentation/orderTracking.ts')
    expect(trackingPresentation).toContain('border-l-4 border-border border-l-destructive bg-card text-foreground shadow-sm')
    expect(trackingPresentation).toContain("if (tone === 'danger') return 'lucide:triangle-alert'")
  })

  it('does not submit projected sensitive actions without idempotency when declared', () => {
    // PAYMENT-TRACKING-MERGE: o pagamento é inline no acompanhamento; a única
    // superfície com mutações projetadas é o próprio acompanhamento.
    const tracking = read('app/pages/pedido/[ref]/index.vue')

    expect(tracking).toContain("action.idempotency === 'required' || action.idempotency === 'recommended'")
    expect(tracking).toContain("headers['x-idempotency-key'] = newRemoteMutationKey(action.ref)")
  })

  it('keeps tracking recovery actionable and avoids repeated promise copy', () => {
    const tracking = read('app/pages/pedido/[ref]/index.vue')

    expect(tracking).toContain('const { performAction: performReorderAction, conflict, pending: reorderPending } = useReorder()')
    expect(tracking).toContain('const reorderAction = computed')
    expect(tracking).toContain('const statusPanelActions = computed')
    expect(tracking).toContain('const hasStatusPanelActions = computed')
    // Ordenação das ações vive em presentation/orderTracking.ts.
    const trackingPresentation = read('app/presentation/orderTracking.ts')
    expect(trackingPresentation).toContain("tone === 'danger' && reorderAction")
    expect(trackingPresentation).toContain('actions.unshift(reorderAction)')
    // Frescor vivo do dado (WP-S3): "Atualizado há X" que vira aviso ao perder um
    // poll — SÓ em pedido ativo (finalizado não mostra "Atualizado agora" mentiroso).
    expect(tracking).toContain('trackingFreshness(')
    // Frescor aparece só em pedido ativo E só quando o dado envelhece: fresco,
    // quem sinaliza vida é o pulso do ícone do painel.
    expect(tracking).toContain('tracking.is_active && freshness.isStale"')
    expect(tracking).toContain('Ações disponíveis')
    expect(tracking).toContain('handleStatusPanelAction')
    expect(tracking).toContain('showSupportInStatusPanel')
    expect(tracking).toContain('const showDeliveryTab = computed')
    // Rótulo da aba entrega/retirada vem do registro omotenashi (copy-burndown):
    // TRACKING_DELIVERY_HEADING via copy.delivery_heading, com fallback textual.
    expect(tracking).toContain('const deliveryTabLabel = computed')
    expect(tracking).toContain('copy.delivery_heading')
    expect(tracking).toContain('const trackingTabsListClass =')
    expect(tracking).toContain('relative flex h-auto w-full justify-start gap-6 overflow-x-auto border-b bg-transparent p-0')
    expect(tracking).toContain('const trackingTabsTriggerClass =')
    expect(tracking).toContain('rounded-none border-b-2 border-transparent bg-transparent px-1 py-2 text-muted-foreground shadow-none data-[state=active]:border-primary')
    expect(tracking).toContain('<UiTabs default-value="history"')
    expect(tracking).toContain('<UiTabsList :pill="false" :class="trackingTabsListClass">')
    expect(tracking).toContain('<UiTabsTrigger :pill="false" value="history" :class="trackingTabsTriggerClass">Histórico</UiTabsTrigger>')
    expect(tracking).toContain('<UiTabsTrigger :pill="false" value="summary" :class="trackingTabsTriggerClass">Resumo</UiTabsTrigger>')
    expect(tracking).toContain('<UiTabsTrigger v-if="showDeliveryTab" :pill="false" value="delivery" :class="trackingTabsTriggerClass">{{ deliveryTabLabel }}</UiTabsTrigger>')
    expect(tracking).toContain('<UiTabsContent value="history">')
    expect(tracking).toContain('<UiTabsContent value="summary">')
    expect(tracking).toContain('<UiTabsContent v-if="showDeliveryTab" value="delivery">')
    // Aba Resumo = mesma diagramação do overlay de revisão: itens qty×nome +
    // linhas ícone/valor (OrderSummaryRows compartilhado) + Total.
    expect(tracking).toContain('<OrderSummaryRows :rows="summaryRows" />')
    expect(tracking).toContain('{{ tracking.copy.total_label }}')
    expect(tracking).toContain('{{ tracking.total_display }}')
    expect(tracking).toContain('<UiAlertTitle>Endereço</UiAlertTitle>')
    expect(tracking).not.toContain("tracking.payment_status || 'Não informado'")
    expect(tracking).not.toContain('<UiAlertTitle>{{ tracking.pickup_info.heading }}</UiAlertTitle>')
    expect(tracking).not.toContain('Próximas ações')
    expect(tracking).not.toContain('<UiCardTitle>{{ tracking.copy.progress_heading }}</UiCardTitle>')
    expect(tracking).not.toContain('<UiTabsTrigger value="items">Itens</UiTabsTrigger>')
    expect(tracking).not.toContain('<UiTabsTrigger value="timeline">Timeline</UiTabsTrigger>')
    expect(tracking).not.toContain('value="timeline"')
    expect(tracking).not.toContain('<UiBadge')
    expect(tracking).not.toContain('<UiProgress :model-value="progressPercent"')
    expect(tracking).not.toContain('tracking.promise.next_event || tracking.last_updated_display')
    expect(tracking).not.toContain('<UiCardTitle>Próxima ação</UiCardTitle>')
    expect(tracking).toContain('<UiCardTitle>Ações</UiCardTitle>')
    expect(tracking).toContain('performReorderSafely')
  })

  it('submits coupon payload using the backend contract key', () => {
    const cartState = read('app/composables/useCartState.ts')

    expect(cartState).toContain('{ code: coupon_code }')
    expect(cartState).not.toContain('{ coupon_code }')
  })

  it('keeps the UI Thing neutral base (stone) intact as the brand-off fallback', () => {
    // O base neutro é o fallback quando a marca está desligada — não é reescrito
    // pela camada de marca, só sobrescrito por ela em runtime. Pinos do neutro:
    const css = read('app/assets/css/tailwind.css')
    const config = read('ui-thing.config.ts')

    expect(config).toContain('"theme": "stone"')
    expect(css).toContain('--radius: 0.5rem')
    expect(css).toContain('--radius-xl: var(--radius)')
    expect(css).toContain('--primary: oklch(0.374 0.010 67.558)')
    expect(css).toContain('--sidebar-primary: oklch(0.374 0.010 67.558)')
    expect(css).toContain('--destructive-foreground: oklch(0.985 0 0)')
    // Tipografia canônica do tema: corpo = Instrument Sans (self-hospedada), com o
    // stack do sistema como fallback. Não é "Inter" (fonte do theming rejeitado).
    expect(css).toContain('--font-sans: "Instrument Sans", ui-sans-serif, system-ui')
    expect(css).not.toContain('"Inter"')
    // O body NÃO pinta bg-background (fica transparente p/ o overscroll revelar o
    // canvas escuro do <html>); a base neutra vem do .shop-shell (min-h-dvh).
    expect(css).toMatch(/body \{[\s\S]*?@apply text-foreground;/)
    expect(css).toContain('@apply min-h-dvh min-w-0 bg-background text-foreground')
  })

  it('keeps native pull-to-refresh available without horizontal overscroll', () => {
    const css = read('app/assets/css/tailwind.css')
    const app = read('app/app.vue')
    const nuxtConfig = read('nuxt.config.ts')

    expect(css).toContain('overscroll-behavior-x: none')
    expect(css).not.toContain('overscroll-behavior: none')
    expect(css).not.toContain('overscroll-behavior-y: none')
    expect(css).toMatch(/html \{[\s\S]*?background-color: var\(--shop-ink\)/)
    expect(app).toContain("return '#531D22'")
    expect(nuxtConfig).toContain("{ name: 'theme-color', content: '#531D22' }")
  })

  it('dresses the brand as a reversible override of the neutral base', () => {
    // A marca é uma CAMADA DE OVERRIDE: design_tokens → as variáveis reais que os
    // componentes consomem (`--primary`, `--background`, …), num bloco :root{}/.dark{}.
    const theme = read('app/utils/shopTheme.ts')

    expect(theme).toContain('TOKEN_TO_CSS_VAR')
    expect(theme).toContain("primary: '--primary'")
    expect(theme).toContain("background: '--background'")
    expect(theme).toContain(':root:root {')
    expect(theme).toContain(':root.dark {')
    // Interruptor de reversibilidade: ausência de tokens / preview neutro ⇒ sem override.
    expect(theme).toContain("options.preview === 'neutral'")
    expect(theme).toContain('if (!tokens) return')
    // O override NÃO usa os resíduos do theming rejeitado anterior.
    expect(theme).not.toContain('--shop-brand-color')
  })

  it('keeps cart counters on canonical UiBadge without extending the component API', () => {
    const badge = read('app/components/Ui/Badge.vue')
    const header = read('app/components/ShopHeader.vue')
    const bottomNav = read('app/components/AppBottomNav.vue')

    expect(badge).not.toContain('counter:')
    // Header usa o UiBadge canônico (contador no ícone do carrinho + chip no menu) — sem hacks.
    expect(header).toContain('<UiBadge')
    expect(header).toContain('{{ cart.items_count }}')
    expect(bottomNav).toContain('<UiBadge')
    expect(bottomNav).toContain('size="sm"')
    expect(bottomNav).toContain('rounded-full')
    expect(header).not.toContain('-ml-3 -mt-7')
    expect(bottomNav).not.toContain('class="absolute right-2 top-1 px-1"')
  })

  it('uses canonical guide-line subcomponents for tracking timeline and keeps checkout as progressive sections', () => {
    const tracking = read('app/pages/pedido/[ref]/index.vue')
    const checkout = read('app/pages/finalizar.vue')
    const checkoutFlow = read('app/utils/checkoutFlow.ts')

    expect(tracking).toContain('<UiTimeline v-if="tracking.progress_steps.length" :model-value="progressTimelineStep"')
    expect(tracking).toContain(':step="index + 1"')
    expect(tracking).toContain('group-data-[orientation=vertical]/timeline:ms-10')
    expect(tracking).toContain('group-data-[orientation=vertical]/timeline:-left-7 group-data-[orientation=vertical]/timeline:h-[calc(100%-1.5rem-0.25rem)] group-data-[orientation=vertical]/timeline:translate-y-6.5')
    expect(tracking).toContain('group-data-completed/timeline-item:bg-primary group-data-completed/timeline-item:text-primary-foreground flex size-6 items-center justify-center group-data-completed/timeline-item:border-none')
    expect(tracking).toContain('name="lucide:check"')
    expect(tracking).toContain('class="group-not-data-completed/timeline-item:hidden"')
    expect(tracking).not.toContain("step.state === 'completed' ? 'bg-primary' : ''")
    expect(checkout).toContain('data-checkout-progress-stack')
    expect(checkout).toContain('stepIcon')
    expect(checkoutFlow).toContain('isCheckoutStepDone')
    expect(checkoutFlow).toContain('isCheckoutStepUpcoming')
    expect(checkout).not.toContain('<UiStepper')
    expect(checkout).not.toContain('hidden flex-1 sm:block')
  })

  it('does not shadow Vue refs in tracking after checkout navigation', () => {
    const tracking = read('app/pages/pedido/[ref]/index.vue')

    expect(tracking).toContain('const orderRef = computed')
    expect(tracking).not.toContain('const ref = computed')
    // Avaliação começa sem seleção (0) — exige um toque antes de enviar, sem
    // enviesar a nota em 5★ por padrão.
    expect(tracking).toContain('const rating = ref(0)')
  })

  // D1 (opção 3): desabilitar até hidratar deixava o cardápio com cara de
  // indisponível. O botão nasce ativo e o toque precoce é guardado e repetido
  // (utils/earlyTap.ts); a trava completa está em pendingActionGuardrails.test.ts.
  it('prevents dead add-to-cart taps before client hydration', () => {
    const action = read('app/components/CartQuantityAction.vue')

    expect(action).toContain('const hydrated = ref(false)')
    expect(action).toContain('onMounted')
    expect(action).toContain(':data-early-tap="earlyTap"')
    expect(action).not.toContain(':disabled="!hydrated')
  })

  it('serves the storefront locally on its reserved dev port at the root path', () => {
    const pkg = JSON.parse(read('package.json'))
    const smoke = read('scripts/ux-smoke.mjs')

    expect(pkg.scripts.dev).toContain('--port 3000')
    expect(smoke).toContain('http://127.0.0.1:3000')
  })

  it('formats simple Portuguese counts without placeholder copy', () => {
    expect(formatCount(1, 'item', 'itens')).toBe('1 item')
    expect(formatCount(2, 'item', 'itens')).toBe('2 itens')
  })

  it('keeps typography on the single-source grammar (papéis, degraus sancionados, sem deriva)', () => {
    // Espelha o que .shop-stack-* fez pelo espaço: a TIPOGRAFIA é uma gramática
    // única. Papéis semânticos no tailwind.css amarram size+weight+leading+tracking;
    // as telas consomem o papel. Escala FECHADA: 12/14/16/20/30 + display do hero;
    // lg(18) e 2xl(24) abolidos; pesos 400/600 nas telas (500 só no chrome Ui).
    const css = read('app/assets/css/tailwind.css')

    // 1) Fonte única: os papéis existem como primitivas reais.
    for (const role of [
      '.shop-display', '.shop-title', '.shop-heading', '.shop-item-title',
      '.shop-body', '.shop-meta', '.shop-price', '.shop-price-strong',
      '.shop-kicker', '.shop-muted'
    ]) {
      expect(css).toContain(role)
    }
    // Display serif (Fraunces) declarada e usada SÓ nos títulos.
    expect(css).toContain('--font-display: "Fraunces"')
    expect(css).toMatch(/\.shop-display\s*\{[\s\S]*?font-family: var\(--font-display\)/)
    expect(css).toMatch(/\.shop-title\s*\{[\s\S]*?font-family: var\(--font-display\)/)
    // Preços carregam tabular-nums (ritmo de valor).
    expect(css).toMatch(/\.shop-price\s*\{[\s\S]*?tabular-nums/)
    expect(css).toMatch(/\.shop-price-strong\s*\{[\s\S]*?tabular-nums/)
    // Kicker é uppercase tracking-wide muted (regra corrigida, não tracking-normal/primary).
    expect(css).toMatch(/\.shop-kicker\s*\{[\s\S]*?uppercase[\s\S]*?tracking-wide/)

    // 2) Os títulos das telas consomem os papéis de título (não voltam a text-* avulso).
    const greedyTemplate = (source: string) => source.match(/<template>([\s\S]*)<\/template>/)?.[1] || ''
    expect(greedyTemplate(read('app/components/HomeHeroThing.vue'))).toContain('shop-display')
    for (const page of ['sacola', 'finalizar', 'entrar', 'produto/[sku]', 'pedido/[ref]/index', 'conta/index']) {
      expect(greedyTemplate(read(`app/pages/${page}.vue`))).toContain('shop-title')
    }

    // 3) Sem deriva nas telas autorais (template inteiro; Ui/ excluído pelo coletor).
    const weight = []      // 500/700+ autoral — só 400/600 permitidos nas telas
    const abolished = []   // lg(18)/2xl(24) abolidos da escala
    const magicLead = []   // leading-[..]/leading-4/leading-none avulsos
    const magicSize = []   // text-[..px/rem/em] mágico (corpo nunca < 14)
    for (const file of surfaceVueFiles) {
      const t = greedyTemplate(read(file))
      if (/\bfont-(thin|extralight|light|medium|bold|extrabold|black)\b/.test(t)) weight.push(file)
      if (/\btext-(lg|2xl|4xl|5xl)\b/.test(t)) abolished.push(file)
      if (/\bleading-\[[^\]]+\]|\bleading-(?:4|none)\b/.test(t)) magicLead.push(file)
      if (/\btext-\[[0-9.]+(px|rem|em)/.test(t)) magicSize.push(file)
    }
    expect(weight).toEqual([])
    expect(abolished).toEqual([])
    expect(magicLead).toEqual([])
    expect(magicSize).toEqual([])
  })

  // Sistema de layout (LAYOUT-SYSTEM-PLAN): o ritmo vertical é a fonte única.
  // Telas consomem a escala de stack de 4 degraus; números mágicos avulsos somem.
  it('keeps vertical rhythm on the 4-step stack scale (fonte única de layout)', () => {
    const css = read('app/assets/css/tailwind.css')
    // As primitivas de composição existem e a largura de leitura é única.
    for (const primitive of ['.shop-container', '.shop-section', '.shop-stack-micro', '.shop-stack-tight', '.shop-stack-block', '.shop-stack-section']) {
      expect(css).toContain(primitive)
    }
    expect(css).toContain('max-w-6xl')

    // Pilhas verticais usam só a régua {1,2,4,8}; off-scale (3/5/6/7 e meio-degraus) é deriva.
    const offScaleStack = /\bspace-y-(0\.5|1\.5|2\.5|3|5|6|7)\b/
    const stackOffenders = surfaceVueFiles
      .filter(file => offScaleStack.test(read(file)))
      .map(file => relative(root, join(root, file)))
    expect(stackOffenders).toEqual([])

    // Gutters/paddings/margens autorais sem meio-degraus nem 5/7/9 (working set {1,2,3,4,6,8}).
    const offScaleGutter = /\bgap-(0\.5|1\.5|2\.5|5|7)\b|\b[pm][trblxy]?-(2\.5|3\.5|5|7|9)\b|\brounded-(xl|2xl)\b/
    const gutterOffenders = surfaceVueFiles
      .filter(file => offScaleGutter.test(read(file)))
      .map(file => relative(root, join(root, file)))
    expect(gutterOffenders).toEqual([])
  })

  // /privacy e /terms viraram /privacidade e /termos em 24/09/2026, sem 301
  // (pré-go-live, o Google reindexa). Link para o endereço antigo é 404.
  it('nenhum link da loja aponta para /privacy ou /terms', () => {
    const offenders = surfaceVueFiles.filter(file => /["'`]\/(privacy|terms)(?=[#?"'`])/.test(read(file)))
    expect(offenders).toEqual([])
  })
})

describe('environment ribbon', () => {
  // A fita é um SISTEMA de quatro números, não quatro escolhas. Ela já quebrou
  // duas vezes por alguém mexer em um só. O raciocínio está no componente; aqui
  // ficam as desigualdades que dizem quando ele parou de valer.
  const template = templateOnly(read('app/components/EnvironmentRibbon.vue'))
  const windowClass = /class="([^"]*\boverflow-hidden\b[^"]*)"/.exec(template)?.[1] || ''
  const barClass = /class="(absolute\b[^"]*)"/.exec(template)?.[1] || ''

  // Tailwind v4: uma unidade da escala = 0.25rem = 4px.
  function px (source: string, token: string) {
    const match = new RegExp(`(?:^|\\s)-?${token}-(\\d+)(?:\\s|$)`).exec(source)
    expect(match, `classe ${token}-<n> ausente em "${source}"`).not.toBeNull()
    return Number(match![1]) * 4
  }

  const janela = px(windowClass, 'size')
  const right = px(barClass, 'right')
  const top = px(barClass, 'top')
  const altura = px(barClass, 'h')
  const largura = px(barClass, 'w')
  const centro = top + altura / 2

  it('centres the bar on the corner diagonal so the label sits mid-chord', () => {
    // O texto é centrado na BARRA; para cair no meio do trecho VISÍVEL, o centro
    // da barra tem de pousar na antidiagonal do canto. Esta conta garante isso.
    expect(largura).toBe(2 * right + 2 * top + altura)
  })

  it('pushes all four corners past the edge of the screen', () => {
    // Quina que para dentro vira corte reto boiando na página — o defeito de origem.
    expect((largura - altura) / (2 * Math.SQRT2) - centro).toBeGreaterThan(16)
  })

  it('keeps the window big enough that its two fake edges never cut the bar', () => {
    // Só topo e direita da janela coincidem com a tela. Esquerda e baixo são
    // falsas: se a barra as alcança, o corte aparece. Aumentar a janela é seguro.
    expect(janela).toBeGreaterThan(centro * 2 + (altura / 2) * Math.SQRT2 + 16)
  })

  it('leaves the visible chord room for the longest notice the server sends', () => {
    // Trecho visível = 2·√2·centro. "AMBIENTE DE TESTES" mede ~105px a text-xs.
    expect(2 * Math.SQRT2 * centro).toBeGreaterThan(150)
  })

  it('takes its amber from the house token instead of a raw palette colour', () => {
    expect(barClass).toContain('bg-warning')
    expect(template).toContain('text-warning-foreground')
    expect(template).not.toContain('amber')
  })

  it('centres the label with flex, not padding around an inline span', () => {
    // Span inline assentava na linha de base de uma caixa de 24px: fora do centro.
    expect(barClass).toContain('flex')
    expect(barClass).toContain('items-center')
    expect(barClass).toContain('justify-center')
    expect(barClass).not.toMatch(/\bpy-/)
  })
})

// A loja do CLIENTE não conta por que o item sumiu. Esgotado, pausado pela casa
// ou fora do canal chegam à tela como o mesmo "Não disponível agora" (AVAILABILITY-PLAN
// §2, tabela de estados: "um único texto"). O WP-2 furou a regra em 17/06 com o
// selo "Pausado" e a frase "A loja pausou este item temporariamente"; este teste
// existe para que a próxima tentativa falhe aqui, e não na PDP em produção.
describe('customer surface never names the reason behind unavailability', () => {
  function collectSourceFiles (dir: string): string[] {
    const absolute = join(root, dir)
    const files: string[] = []
    for (const entry of readdirSync(absolute)) {
      const path = join(absolute, entry)
      const rel = relative(root, path)
      if (rel.startsWith('app/components/Ui')) continue
      if (statSync(path).isDirectory()) {
        files.push(...collectSourceFiles(rel))
        continue
      }
      if (path.endsWith('.vue') || path.endsWith('.ts')) files.push(rel)
    }
    return files
  }

  // Comentário pode (e deve) explicar a regra em português; o proibido é a copy
  // que o cliente lê. Por isso o teste olha o código sem os comentários.
  function withoutComments (source: string) {
    return source
      .replace(/<!--[\s\S]*?-->/g, '')
      .replace(/\/\*[\s\S]*?\*\//g, '')
      .replace(/(^|[^:])\/\/.*$/gm, '$1')
  }

  const forbidden = /pausad|pausou|em pausa/i

  it('keeps internal pause reasons out of product availability copy', () => {
    const offenders = collectSourceFiles('app')
      // "Pausado" is a customer-controlled state for a persistent alert, not
      // the internal reason a product is unavailable.
      .filter(file => ![
        'app/components/StockNotifyButton.vue',
        'app/pages/conta/preferencias.vue',
        'app/pages/gerenciar-aviso.vue'
      ].includes(file))
      .filter(file => forbidden.test(withoutComments(read(file))))

    expect(offenders).toEqual([])
    expect(read('app/pages/conta/preferencias.vue')).toContain("subscription.active ? 'Ativo' : 'Pausado'")
    expect(read('app/pages/gerenciar-aviso.vue')).toContain("alertState.value?.state === 'paused'")
  })

  it('every action on the dark floating card of the product page uses the inverted tone (#3558)', () => {
    // O "outline" sobre o card escuro herdava letra e fundo claros: no produto
    // pausado, o "Ver itens parecidos" (a única saída da cliente) ficava invisível.
    const pdp = read('app/pages/produto/[sku].vue')
    const dock = pdp.slice(pdp.indexOf('class="shop-action-dock'))
    const buttons = dock.match(/<UiButton[^>]*>/g) || []
    expect(buttons.length).toBeGreaterThan(0)
    for (const button of buttons) expect(button).toContain('shop-action-inverted')
    expect(dock).toContain('tone="inverted"')
    expect(dock).toMatch(/<StockNotifyButton[^>]*\binverted\b/)
  })

  it('keeps the store line for Google discreet, at the end of the product info (#2652)', () => {
    // O dono: "Quero apenas cumpri-la, não dar destaque" (24/11/2026). A linha fica
    // depois da descrição, em texto de rodapé, sem ícone e sem endereço.
    const pdp = read('app/pages/produto/[sku].vue')
    const line = pdp.slice(pdp.indexOf('data-pdp-in-store-pickup') - 200, pdp.indexOf('data-pdp-in-store-pickup') + 300)
    expect(pdp.indexOf('data-pdp-in-store-pickup')).toBeGreaterThan(pdp.indexOf('product.short_description'))
    expect(line).toContain('shop-meta')
    expect(line).not.toContain('lucide:store')
    expect(line).not.toContain('address')
  })

  it('promotion badges use the light promotion style on the card and the product page (B, 24/11/2026)', () => {
    // O dono escolheu "B nos dois": a cor da promoção a ~10% com o texto na cor da
    // promoção, no card e no produto. O burgundy cheio voltaria a pesar.
    for (const file of ['app/components/ProductTile.vue', 'app/pages/produto/[sku].vue']) {
      const source = read(file)
      expect(source).toMatch(/v-for="adjustment in [\w.]+\.quote\.adjustments" :key="adjustment\.code" variant="promotion"/)
    }
    expect(read('app/presentation/fomo.ts')).toContain("variant: 'promotion'")
    expect(read('app/components/Ui/Badge.vue')).toContain('promotion: "shop-badge-promotion border-transparent"')
    const css = read('app/assets/css/tailwind.css')
    expect(css).toContain('.shop-badge-promotion {')
    // No escuro, a cor da promoção como letra dava 2,8:1: o texto é clareado.
    expect(css).toMatch(/\.dark \.shop-badge-promotion \{[^}]*white 50%/)
  })

  it('shows one label for every unavailable cause on the product page', () => {
    const pdp = read('app/pages/produto/[sku].vue')

    expect(pdp).not.toContain('unavailableCtaLabel')
    expect(pdp).not.toContain('is_paused')
    // O estado é dito UMA vez, na etiqueta sobre a foto: o botão morto com a mesma
    // palavra saiu, e no lugar dele entrou o caminho para itens parecidos.
    expect((pdp.match(/'Adicionar' : 'Não disponível agora'/g) || [])).toHaveLength(0)
    expect((pdp.match(/Ver itens parecidos/g) || [])).toHaveLength(2)
  })

  it('does not branch the shortage sheet on the pause flag', () => {
    const sheet = read('app/components/SubstituteSheet.vue')

    expect(sheet).not.toContain('is_paused')
    expect(sheet).not.toContain('paused_title')
    expect(sheet).not.toContain('paused_message')
  })
})

// Semântica: o que a tela AFIRMA tem de estar escrito no contrato que ela recebeu.
// Cada caso aqui nasceu de uma tela dizendo mais (ou outra coisa) do que o payload.
describe('surface claims stay inside what the projection actually says', () => {
  it('never invites "Adicionar" on a card the contract says is not addable', () => {
    // `can_add_to_cart` falso só ocorre com `availability === 'unavailable'`
    // (presentation/catalog.py). O card mostrava o botão cinza escrito
    // "Adicionar" ao lado do próprio selo "Não disponível agora" — convite e recusa na
    // mesma peça. A PDP já fazia certo; só o tile mentia.
    const tile = read('app/components/ProductTile.vue')

    // O rótulo do addable vem da promessa ("Adicionar" ou "Encomendar para
    // amanhã", WP-L02); o não addable segue "Não disponível agora".
    expect(tile).toContain("item.can_add_to_cart ? promiseAddLabel(item.promise) : 'Não disponível agora'")
    expect(tile).not.toContain('is_paused')
  })

  it('does not announce availability in a count that includes unavailable items', () => {
    // O `aria-live` do cardápio contava TODOS os cards da seção — inclusive os
    // indisponíveis — e chamava o número de "itens disponíveis".
    const menu = read('app/pages/menu.vue')

    expect(menu).not.toContain('itens disponíveis')
    expect(menu).toContain('itens no cardápio')
  })

  it('does not read payment_status, a field deliberately dropped from tracking', () => {
    // api/tracking.py::_tracking_payload removeu o campo de propósito: o nome
    // colide com o `payment_status` (enum cru) do 409 de cancelamento. Enquanto
    // o tipo o declarava, bastava alguém reintroduzir para a tela exibir
    // "payment_pending" ao cliente.
    const tracking = read('app/pages/pedido/[ref]/index.vue')
    const types = read('app/types/shopman.ts')

    expect(tracking).not.toMatch(/t\.payment_status(?!_label)/)
    expect(types).not.toMatch(/^\s*payment_status: /m)
  })

  it('speaks the product name, not the SKU, in the favorite control', () => {
    const heart = read('app/components/FavoriteHeart.vue')

    expect(heart).not.toContain('`Remover ${sku} dos favoritos`')
    expect(heart).toContain('${spoken} dos favoritos')
  })

  it('does not stamp the completed check on the step that is happening now', () => {
    // `OrderProgressStepProjection.state` separa completed/current/pending/
    // cancelled. A timeline marcava `data-completed` até no passo atual, então
    // "Em preparo" saía com o mesmo ✓ verde de um passo já feito.
    const tracking = read('app/pages/pedido/[ref]/index.vue')

    expect(tracking).toContain("v-else-if=\"step.state === 'current'\"")
    // O estado é dito ao leitor de tela (o sufixo cala só o "Cancelado,
    // cancelado"; ver presentation/orderTracking.timelineStepSrSuffix).
    expect(tracking).toContain('timelineStepSrSuffix(step)')
  })

  it('offers the notify bell on a bag line that fell to a real stockout', () => {
    // A linha caída mostrava foto em sépia, aviso vermelho e stepper travado —
    // e a única saída era a lixeira. O sino só entra na falta honesta: pausado
    // segue vendo o mesmo "Não disponível agora", sem promessa de volta.
    const bag = read('app/pages/sacola.vue')

    expect(bag).toContain('<StockNotifyButton')
    expect(bag).toContain('line.is_notifiable')
    expect(bag).toContain(':subscribed="line.is_notify_subscribed"')
    expect(bag).not.toContain('line.is_paused')
  })

  it('puts the product collection back in the breadcrumb, on screen and in JSON-LD', () => {
    // `breadcrumb_category` já vinha calculado e ninguém lia: a trilha fixa
    // Início/Cardápio/nome tirava do cliente o caminho de volta para a coleção,
    // e o rich-result saía sem o nível que o servidor tinha resolvido.
    // O nível passa por `productCollectionCrumb`: aponta para /colecao/<ref>, e
    // nunca para o `/menu#ref` que o servidor manda em `url` (fragmento não é
    // página — o Google descarta e a trilha não leva a lugar nenhum).
    const pdp = read('app/pages/produto/[sku].vue')

    expect(pdp).toContain('productCollectionCrumb(product.value?.breadcrumb_category)')
    expect(pdp).toContain('link: collectionCrumb.path')
    expect(pdp).toContain('collectionCrumb.value.path')
    expect(pdp).not.toMatch(/breadcrumb_category(\?)?\.url/)
  })

  it('takes the payment-method name from the server, not a client map', () => {
    // O de-para vivia duplicado: renomear "Cartão" no Admin mudava o checkout e
    // não o acompanhamento — dois nomes para o mesmo pedido.
    const payment = read('app/presentation/payment.ts')
    const block = read('app/components/PaymentBlock.vue')

    expect(payment).not.toContain("=== 'pix') return 'Pix'")
    expect(block).toContain('promise.payment_method_label')
  })

  it('shows WHEN the order was promised for, not just what and how much', () => {
    // `when_display` e `eta_display` vinham prontos do servidor e não apareciam
    // em tela nenhuma: o resumo listava entrega, taxa e pagamento, nunca quando.
    const tracking = read('app/pages/pedido/[ref]/index.vue')

    expect(tracking).toContain('t.when_display')
    expect(tracking).toContain('t.eta_display')
  })

  it('opens the courier link the server sends on the order page (P1-11)', () => {
    // O link da TaOn para seguir o entregador ia só no aviso do WhatsApp. A
    // projeção agora o manda como ação `external` da promessa de "saiu para
    // entrega"; o painel de status desenhava só `link`, `mutation` e
    // `instruction`, e a ação externa sumia em silêncio.
    const tracking = read('app/pages/pedido/[ref]/index.vue')

    expect(tracking).toContain("action.kind === 'external' && action.href")
    expect(tracking).toContain("action.ref === 'track_courier'")
  })

  it('names what the offer could not add, and offers a way out', () => {
    // `skipped` chegava como lista de strings e a tela só CONTAVA ("alguns itens
    // ficaram de fora"). Quem clicou num anúncio ficava sem saber o quê e sem
    // nada a fazer.
    const offer = read('app/pages/oferta/[ref].vue')

    expect(offer).toContain('v-for="item in skipped"')
    expect(offer).toContain('<StockNotifyButton')
    expect(offer).not.toMatch(/const skipped\s*=\s*ref<string\[\]>/)
  })

  it('puts "Preparado na hora" on the product page and keeps it off the menu card', () => {
    // ⚠️ Decisão do dono (24/09), e ela é sobre ATENÇÃO, não sobre espaço.
    //
    // O selo do card só acende quando algo foge do normal — a regra está escrita
    // em `menu.ts`: "Badge só quando informa: disponível é o estado default e não
    // ganha selo". "Últimas unidades", "Lista de espera" e "Pausado" moram nesse
    // slot porque mudam e pedem decisão AGORA.
    //
    // "Preparado na hora" é o contrário: constante, nunca urgente, e verdadeira
    // para ~1 em cada 4 produtos da casa. Posta ali, seria selo permanente num
    // quarto dos cards — e o custo não é o selo novo, é o sinal que ele dilui:
    // quem aprende que o slot é decorativo para de ler "Últimas unidades".
    //
    // Na ficha ela é o oposto de ruído: é onde se decide, junto dos outros
    // atributos constantes (restrições, peso, medidas).
    const pdp = read('app/pages/produto/[sku].vue')
    expect(pdp).toContain('data-pdp-made-to-order')
    expect(pdp).toContain('{{ product.made_to_order_label }}')
    expect(read('app/types/shopman.ts')).toContain('is_made_to_order: boolean')

    // A sacola mantém o selo: lá ele explica a ausência de aviso de estoque.
    expect(read('app/pages/sacola.vue')).toContain('data-cart-line-made-to-order')

    // E o card do cardápio segue sem ele — em qualquer das duas superfícies de
    // listagem, porque acrescentar "só nesta" é como a regra se perde.
    expect(read('app/components/ProductTile.vue')).not.toContain('made_to_order')
    expect(read('app/components/ProductListItem.vue')).not.toContain('made_to_order')
  })

  it('keeps the progress timeline readable by assistive tech', () => {
    // O item da timeline carregava `aria-hidden` fixo — e com ele sumia o
    // conteúdo (rótulo do passo + hora), não só o enfeite. O indicador e o
    // separador, esses sim decorativos, seguem escondidos.
    const item = read('app/components/Ui/Timeline/Item.vue')
    const indicator = read('app/components/Ui/Timeline/Indicator.vue')

    expect(item.replace(/<!--[\s\S]*?-->/g, '')).not.toContain('aria-hidden')
    expect(indicator).toContain('aria-hidden="true"')
  })
})
