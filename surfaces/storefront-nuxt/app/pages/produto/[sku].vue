<script setup lang="ts">
import { fomoBadgeViews, fomoCoversLowStock } from '~/presentation/fomo'
import { dietaryNotices, productPageBadge } from '~/presentation/menu'
import { detailDescription, galleryImages, nutritionTable } from '~/presentation/product'
import { inCartWhenLine, pickupStoreLines, productPromiseLine, promiseAddLabel } from '~/presentation/promise'
import {
  absoluteImage,
  breadcrumbJsonLd,
  jsonLdText,
  metaDescription,
  priceFromQ,
  productCollectionCrumb,
  productJsonLd
} from '~/presentation/seo'
import type { ProductMutationMeta, ProductResponse } from '~/types/shopman'
import { hasOptionGroups } from '~/presentation/productOptions'
import { compactUnitWeightLabel, formatCount } from '~/utils/display'
import { adjustmentLabel, quoteOriginalPriceDisplay, quotePriceDisplay } from '~/presentation/priceQuote'

const route = useRoute()
const apiPath = useShopmanApiPath()
const requestUrl = useRequestURL()
const sku = computed(() => String(route.params.sku || ''))
const { setFromServer, qtyForSku } = useCartState()

const { data, pending, error, refresh } = await useFetch<ProductResponse>(
  () => apiPath(`/api/v1/storefront/products/${encodeURIComponent(sku.value)}/`),
  { credentials: 'include', lazy: true, $fetch: useStorefrontPageFetch() }
)
usePageContentPending(pending)
// Loja viva (WP-L04): o produto que esgota, ou que fica pronto, muda na frente da
// cliente. A releitura troca o dado no lugar, sem esqueleto; se ela já foi para
// outro produto, a resposta atrasada é descartada. Só relê quando o aviso é DESTE
// produto (#2784). O pacote também tem aviso com o próprio SKU: o shop reavalia os
// pacotes que usam o item que mudou (`public_shelf.bundles_using`).
useLiveRevalidate(
  data,
  () => $fetch<ProductResponse>(apiPath(`/api/v1/storefront/products/${encodeURIComponent(sku.value)}/`), { credentials: 'include' }),
  { scope: () => sku.value, skus: () => [sku.value] }
)

// Pré-go-live não há redirecionamento de SKU antigo.
if (import.meta.server && error.value?.statusCode === 404) {
  throw createError({ statusCode: 404, statusMessage: 'Produto não encontrado', fatal: true })
}
if (import.meta.client) {
  watch(error, (failure) => {
    if (failure?.statusCode === 404) {
      showError(createError({ statusCode: 404, statusMessage: 'Produto não encontrado', fatal: true }))
    }
  })
}
// Backend fora do ar: 503, nunca 200 com a casca vazia — ver `useContentGuard`.
requireContentOnSsr(error.value, !!data.value?.product, 'Produto')

watch(() => data.value?.cart, cart => {
  setFromServer(cart)
}, { immediate: true })

const product = computed(() => data.value?.product || null)
const meta = computed<ProductMutationMeta | null>(() => product.value
  ? {
      sku: product.value.sku,
      name: product.value.name,
      price_q: product.value.quote.final_unit_price_q,
      price_display: quotePriceDisplay(product.value.quote),
      image_url: product.value.image_url
    }
  : null)
const currentQty = computed(() => product.value ? qtyForSku(product.value.sku) : 0)
// Selos de urgência (#2807), os mesmos do card: o de estoque com o número
// substitui o "Últimas unidades" genérico.
const now = useMinuteClock()
const fomo = computed(() => product.value && product.value.availability !== 'unavailable'
  ? fomoBadgeViews(product.value.fomo_badges, now.value)
  : [])
const badge = computed(() => {
  const base = product.value ? productPageBadge(product.value) : null
  return base && product.value?.availability === 'low_stock' && fomoCoversLowStock(product.value.fomo_badges) ? null : base
})
// Quando fica pronto e onde retirar (WP-L02, #2652): a promessa do servidor
// como veio, e a loja da `Shop`. Tudo vem na resposta do produto, então sai no
// HTML do servidor (o robô do Google lê sem JavaScript). Sem promessa, nada é
// prometido: nem "hoje", nem a loja.
const promise = computed(() => product.value?.promise || null)
const promiseLine = computed(() => productPromiseLine(promise.value))
const storeLines = computed(() => pickupStoreLines(promise.value, product.value?.pickup_store))
const addLabel = computed(() => promiseAddLabel(promise.value))
const inCartWhen = computed(() => inCartWhenLine(currentQty.value, promise.value))
// O cliente lê o ESTADO, nunca o motivo: esgotado, pausado pela casa ou fora do
// canal chegam à tela como o mesmo "Não disponível agora" (dono, 02/12/2026). O porquê é assunto da casa
// (AVAILABILITY-PLAN §2) e vive nas superfícies de operador.
const unavailableReason = computed(() => {
  if (!product.value || product.value.can_add_to_cart) return ''
  return product.value.availability_label || 'Não está disponível agora.'
})
// Nem comprar nem avisar: o botão "Indisponível" é um botão morto, e a palavra já está
// na etiqueta da foto. No lugar dele, uma saída de verdade — a seção de onde o item veio.
const deadEnd = computed(() => !!product.value && !product.value.can_add_to_cart && !product.value.is_notifiable)
const similarItemsTo = computed(() => {
  const ref = product.value?.breadcrumb_category?.ref
  return ref ? `/menu?secao=${encodeURIComponent(ref)}` : '/menu'
})
const longDescription = computed(() => product.value ? detailDescription(product.value) : '')
// Carrossel: lista vazia = foto única (moldura estática de sempre). A principal
// (image_url) abre o carrossel; o índice segue o scroll real do slider.
const carouselImages = computed(() => product.value ? galleryImages(product.value) : [])
const sliderEl = ref<HTMLElement | null>(null)
const slideIndex = ref(0)
watch(sku, () => {
  slideIndex.value = 0
  sliderEl.value?.scrollTo({ left: 0, behavior: 'instant' })
})
function onSliderScroll () {
  const el = sliderEl.value
  if (!el || !el.clientWidth) return
  slideIndex.value = Math.min(carouselImages.value.length - 1, Math.max(0, Math.round(el.scrollLeft / el.clientWidth)))
}
function goToSlide (index: number) {
  // Otimista: o ponto acende já no clique; o evento de scroll (a verdade do
  // gesto) corrige se a animação parar no meio. O scroll-smooth do container
  // anima — smooth é pedido, não garantia.
  slideIndex.value = Math.min(carouselImages.value.length - 1, Math.max(0, index))
  sliderEl.value?.scrollTo({ left: slideIndex.value * (sliderEl.value?.clientWidth || 0) })
}
const nutrition = computed(() => nutritionTable(product.value?.nutrition || null))
// O cartão de Adicionar da base só flutua enquanto deixa a página à vista (#3590, a régua da
// sacola: #3573). Quando não cabe (a fonte do sistema a 200 %), ele some e a ação aparece ao
// lado do preço: no fluxo, ele iria para depois das recomendações, longe do preço.
const actionDock = ref<HTMLElement | null>(null)
const actionDockFloats = useActionDockFit(actionDock)

const canonicalUrl = computed(() => `${requestUrl.origin}${route.path}`)
// A coleção do produto entra na trilha só quando tem página própria
// (/colecao/<ref>); nunca como `/menu#ref`, que é fragmento e não é página.
const collectionCrumb = computed(() => productCollectionCrumb(product.value?.breadcrumb_category))
const ogImage = computed(() => absoluteImage(requestUrl.origin, product.value?.image_url))
const pageDescription = computed(() => metaDescription(product.value) || 'Produto')

useSeoMeta({
  title: () => product.value?.name || 'Produto',
  description: () => pageDescription.value,
  ogTitle: () => product.value?.name || 'Produto',
  ogDescription: () => pageDescription.value,
  ogUrl: () => canonicalUrl.value,
  ogImage: () => ogImage.value || undefined,
  twitterCard: 'summary_large_image',
  twitterTitle: () => product.value?.name || 'Produto',
  twitterDescription: () => pageDescription.value,
  twitterImage: () => ogImage.value || undefined
})

// og:type=product + product:price (cards do WhatsApp/Facebook) e canonical —
// via meta crua (TS-safe). JSON-LD Product/Offer + BreadcrumbList p/ rich results.
useHead({
  link: [{ rel: 'canonical', href: () => canonicalUrl.value }],
  meta: [
    { property: 'og:type', content: 'product' },
    { property: 'product:price:amount', content: () => priceFromQ(product.value?.quote.final_unit_price_q) },
    { property: 'product:price:currency', content: 'BRL' }
  ],
  script: () => product.value
    ? [
        {
          type: 'application/ld+json',
          innerHTML: jsonLdText(productJsonLd({
            product: product.value,
            origin: requestUrl.origin,
            url: canonicalUrl.value
          }))
        },
        {
          type: 'application/ld+json',
          innerHTML: jsonLdText(breadcrumbJsonLd([
            { name: 'Início', url: `${requestUrl.origin}/` },
            { name: 'Cardápio', url: `${requestUrl.origin}/menu` },
            ...(collectionCrumb.value
              ? [{
                  name: collectionCrumb.value.name,
                  url: `${requestUrl.origin}${collectionCrumb.value.path}`
                }]
              : []),
            { name: product.value.name, url: canonicalUrl.value }
          ]))
        }
      ]
    : []
})
</script>

<template>
  <main class="shop-dock-reserve pt-0 md:pb-6 lg:pb-8">
    <!-- Breadcrumb full-width encostando na navbar. Mobile: sem respiro (a barra
         dourada encosta direto na foto full-bleed). Desktop: respiro (lg:mb-6)
         antes do card contido, no mesmo ritmo da tela de conta. -->
    <div v-if="product" class="shop-breadcrumb-bar lg:mb-6">
      <div class="shop-container py-2">
        <!-- A coleção do produto vem em `breadcrumb_category`; a trilha fixa
             Início/Cardápio/nome descartava esse nível e tirava do cliente o
             caminho de volta para a categoria. O link é a página da coleção. -->
        <UiBreadcrumbs
          :items="[
            { label: 'Início', link: '/' },
            { label: 'Cardápio', link: '/menu' },
            ...(collectionCrumb
              ? [{ label: collectionCrumb.name, link: collectionCrumb.path }]
              : []),
            { label: product.name }
          ]"
        />
      </div>
    </div>
    <div class="shop-container">
      <div v-if="pending" class="space-y-4">
        <UiSkeleton class="-mx-4 aspect-[4/3] rounded-none sm:-mx-6 lg:mx-0 lg:h-96 lg:w-1/2 lg:rounded-lg" />
        <UiSkeleton class="h-8 w-2/3" />
        <UiSkeleton class="h-4 w-full" />
        <UiSkeleton class="h-10 w-1/3" />
      </div>

      <UiAlert v-else-if="error" variant="destructive" class="mt-4">
        <UiAlertTitle>Não foi possível abrir este produto</UiAlertTitle>
        <UiAlertDescription>
          <div class="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <span>Tivemos um percalço ao carregar. Tente de novo em instantes.</span>
            <UiButton size="sm" variant="outline" @click="refresh">Tentar de novo</UiButton>
          </div>
        </UiAlertDescription>
      </UiAlert>

      <template v-else-if="product && meta">
        <!-- Imagem emoldurada + informações num único card claro. -->
        <article class="-mx-4 overflow-hidden border-b bg-card sm:-mx-6 lg:mx-0 lg:grid lg:grid-cols-[minmax(0,1fr)_420px] lg:items-stretch lg:rounded-lg lg:border">
          <section class="shop-pdp-media-panel min-w-0 p-4 sm:p-6">
            <div class="drop-shadow-md transition-transform duration-200 hover:-rotate-1 motion-reduce:hover:rotate-0">
              <div class="shop-photo-frame">
                <div class="shop-photo-mat relative block bg-white">
                  <UiAspectRatio :ratio="4 / 3" class="overflow-hidden bg-muted">
                    <!-- Mais de uma foto: carrossel com swipe (scroll-snap); o
                         estado segue o scroll REAL, então gesto e setas nunca
                         divergem do que está na tela. A faixa recebe foco e rola
                         pelas setas do teclado (#3580, WCAG 2.1.1); o contorno de
                         foco fica por dentro, porque a moldura corta o que passa. -->
                    <div
                      v-if="carouselImages.length"
                      ref="sliderEl"
                      data-pdp-gallery
                      tabindex="0"
                      role="group"
                      :aria-label="`Fotos de ${product.name}`"
                      class="flex size-full snap-x snap-mandatory overflow-x-auto scroll-smooth [scrollbar-width:none] [&::-webkit-scrollbar]:hidden focus-visible:outline-3 focus-visible:-outline-offset-3 focus-visible:outline-ring"
                      @scroll.passive="onSliderScroll"
                    >
                      <img
                        v-for="(image, index) in carouselImages"
                        :key="image"
                        :src="image"
                        :alt="`${product.name}, foto ${index + 1} de ${carouselImages.length}`"
                        class="size-full shrink-0 snap-center object-cover"
                        :class="product.availability === 'unavailable' ? 'shop-photo-unavailable' : ''"
                        :fetchpriority="index === 0 ? 'high' : undefined"
                        :loading="index === 0 ? undefined : 'lazy'"
                      >
                    </div>
                    <img
                      v-else-if="product.image_url"
                      :src="product.image_url"
                      :alt="product.name"
                      class="size-full object-cover"
                      :class="product.availability === 'unavailable' ? 'shop-photo-unavailable' : ''"
                      fetchpriority="high"
                    >
                    <ProductImageFallback
                      v-else
                      :color="product.category_color"
                      :icon="product.category_icon"
                      :sku="product.sku"
                      fallback-icon="lucide:croissant"
                      icon-class="size-10"
                    />
                    <!-- Indisponível: etiqueta de VIDRO translúcida em tokens da marca (cream +
                         marrom), harmonizando com a sépia, consistente com os cards. -->
                    <div v-if="product.availability === 'unavailable'" class="absolute bottom-3 left-3 z-10">
                      <UiBadge class="border-transparent bg-background/75 font-normal text-foreground shadow-sm backdrop-blur-sm" data-decisive="availability">Não disponível agora</UiBadge>
                    </div>
                  </UiAspectRatio>
                  <template v-if="carouselImages.length">
                    <!-- Pontos SOBRE a foto, sem fundo (pedido do dono): brancos
                         com sombra para ler em qualquer foto. Zero altura no
                         fluxo: o vão foto→nome é o da PDP sem carrossel. O alvo
                         do toque é de 24 px (#3580, WCAG 2.5.8) e o ponto desenhado
                         segue de 8 px, no meio dele: a 4 px da base, o ponto fica
                         a 12 px, onde sempre esteve. -->
                    <div class="absolute inset-x-0 bottom-1 z-10 flex items-center justify-center">
                      <UiButton
                        v-for="(image, index) in carouselImages"
                        :key="image"
                        variant="ghost"
                        class="size-6 min-w-0 rounded-full p-0 hover:bg-transparent dark:hover:bg-transparent"
                        :aria-label="`Ir para a foto ${index + 1}`"
                        :aria-current="index === slideIndex"
                        @click="goToSlide(index)"
                      >
                        <span
                          aria-hidden="true"
                          data-pdp-gallery-dot
                          class="size-2 rounded-full shadow-[0_0_2px_rgba(0,0,0,0.6)]"
                          :class="index === slideIndex ? 'bg-white' : 'bg-white/50 group-hover:bg-white/75'"
                        />
                      </UiButton>
                    </div>
                    <UiButton
                      variant="ghost"
                      size="icon-sm"
                      icon="lucide:chevron-left"
                      class="absolute top-1/2 left-2 z-10 hidden -translate-y-1/2 rounded-full bg-background/75 shadow-sm backdrop-blur-sm hover:bg-background/90 lg:inline-flex"
                      :disabled="slideIndex === 0"
                      aria-label="Foto anterior"
                      @click="goToSlide(slideIndex - 1)"
                    />
                    <UiButton
                      variant="ghost"
                      size="icon-sm"
                      icon="lucide:chevron-right"
                      class="absolute top-1/2 right-2 z-10 hidden -translate-y-1/2 rounded-full bg-background/75 shadow-sm backdrop-blur-sm hover:bg-background/90 lg:inline-flex"
                      :disabled="slideIndex === carouselImages.length - 1"
                      aria-label="Próxima foto"
                      @click="goToSlide(slideIndex + 1)"
                    />
                  </template>
                </div>
              </div>
            </div>

          </section>

          <!-- Coluna única (até lg): a moldura da foto já deixa o respiro embaixo,
               e o topo zerado evita o vão em dobro antes do nome (#3343). -->
          <div class="min-w-0 px-4 pt-0 pb-4 sm:px-6 sm:pb-6 lg:pt-6">

            <div v-if="(badge && product.availability !== 'unavailable') || fomo.length || product.quote.adjustments.length" class="mb-2 flex flex-wrap gap-2" data-product-badges>
              <UiBadge v-for="selo in fomo" :key="selo.type" :variant="selo.variant" class="font-normal" :data-fomo-badge="selo.type" data-decisive="availability">{{ selo.label }}</UiBadge>
              <UiBadge v-if="badge && product.availability !== 'unavailable'" :variant="badge.variant" class="font-normal" data-decisive="availability">{{ badge.label }}</UiBadge>
              <UiBadge v-for="adjustment in product.quote.adjustments" :key="adjustment.code" variant="promotion" class="font-normal" :title="adjustmentLabel(adjustment)" data-decisive="price">{{ adjustmentLabel(adjustment) }}</UiBadge>
            </div>

            <div class="flex items-start justify-between gap-3">
              <!-- O nome é o que o cliente compra: no celular ele aparece inteiro
                 (a coluna ocupa a largura toda e a página rola). Na coluna estreita
                 do desktop cabe até 3 linhas; só o que passar disso trunca. -->
              <h1 class="shop-title text-balance lg:line-clamp-3" :title="product.name">{{ product.name }}</h1>
              <FavoriteHeart :sku="product.sku" :name="product.name" :initial="product.is_favorite" class="-mr-1 shrink-0" />
            </div>
            <!-- Preço e promessa logo abaixo do nome (#3343): no celular o card
                 flutuante de Adicionar cobre o pé da primeira tela, e o que vinha
                 depois da descrição ficava atrás dele. Quanto custa e quando fica
                 pronto são o que se decide primeiro; a descrição vem depois. -->
            <div class="mt-2 flex flex-wrap items-end justify-between gap-4">
              <div>
                <!-- O risco mudo não dizia que o desconto já está no valor grande. O "antes"
                     vem na linha do preço, não acima dela: cada linha a mais empurra a
                     promessa para trás do card flutuante no celular (#3343). -->
                <div class="flex flex-wrap items-baseline gap-x-2 gap-y-1">
                  <p class="shop-price-strong" data-decisive="price">{{ quotePriceDisplay(product.quote) }}</p>
                  <p v-if="quoteOriginalPriceDisplay(product.quote)" class="shop-meta" data-decisive="price">
                    antes <span class="line-through">{{ quoteOriginalPriceDisplay(product.quote) }}</span>
                  </p>
                  <!-- "~70 g/un.", a mesma forma do cardápio (dono, 24/11/2026). -->
                  <p v-if="product.unit_weight_label" class="shop-meta">
                    {{ compactUnitWeightLabel(product.unit_weight_label) }}
                  </p>
                </div>
                <!-- Só quando a disponibilidade difere do normal: "Disponível a partir das
                     15h", "Disponível amanhã, quarta, a partir das 7h". Disponível agora não
                     se diz (dono, 24/11/2026). -->
                <p v-if="promiseLine" class="mt-1 flex items-center gap-1 shop-body" data-pdp-ready-promise data-decisive="availability">
                  <Icon name="lucide:clock" class="size-3.5 shrink-0" />
                  {{ promiseLine }}
                </p>
                <p v-if="inCartWhen" class="shop-meta" data-pdp-in-cart-when>{{ inCartWhen }}</p>
                <p v-else-if="hasOptionGroups(product.option_groups) && currentQty" class="shop-meta" data-product-options-in-cart>
                  {{ formatCount(currentQty, 'na sacola', 'na sacola') }}
                </p>
              </div>
              <div data-pdp-inline-action :class="actionDockFloats ? 'hidden md:block' : 'block'">
                <StockNotifyButton v-if="product.is_notifiable" :sku="product.sku" :name="product.name" :subscribed="product.is_notify_subscribed" />
                <UiButton v-else-if="deadEnd" variant="outline" :to="similarItemsTo">Ver itens parecidos</UiButton>
                <CartQuantityAction
                  v-else
                  :meta="meta"
                  :qty="currentQty"
                  :disabled="!product.can_add_to_cart"
                  :max-qty="product.available_qty ?? product.max_qty"
                  :option-groups="product.option_groups"
                  :add-label="addLabel"
                />
                <p v-if="unavailableReason" class="mt-2 max-w-48 text-right shop-meta" data-decisive="availability">{{ unavailableReason }}</p>
              </div>
            </div>

            <p class="mt-3 line-clamp-3 shop-muted" :title="product.short_description">{{ product.short_description }}</p>
            <p v-if="longDescription" class="mt-2 shop-reading text-muted-foreground">{{ longDescription }}</p>
            <DietaryWarningBadges :warnings="dietaryNotices(product)" class="mt-3" />

            <!-- Preparado na hora: o que o item É, ao lado dos outros atributos
                 constantes da ficha. Não vai para o selo do card do cardápio: lá
                 o slot é de exceção ("Últimas unidades", "Lista de espera"), e um
                 selo permanente em ~1 de cada 4 produtos ensinaria o cliente a
                 parar de ler justamente o aviso que o faz agir. -->
            <div v-if="product.is_made_to_order && product.made_to_order_label" class="mt-3" data-pdp-made-to-order>
              <UiBadge variant="outline">
                <Icon name="lucide:chef-hat" class="mr-1 size-3.5" />
                {{ product.made_to_order_label }}
              </UiBadge>
            </div>

            <!-- A loja e o estado de hoje: só para cumprir o Google (#2652), sem destaque
                 (dono, 24/11/2026: "Quero apenas cumpri-la, não dar destaque"). A ajuda do
                 Google para páginas com disponibilidade na loja não pede posição nem tamanho:
                 basta a página dizer a disponibilidade e a loja. Por isso fica no fim das
                 informações, em texto de rodapé, sem ícone e sem endereço. -->
            <p v-if="storeLines" class="mt-3 shop-meta" data-pdp-in-store-pickup>
              <span :data-pdp-available-today="storeLines.availableToday" data-decisive="availability">{{ storeLines.availability }}</span>
            </p>

            <UiAccordion type="multiple" class="-mx-4 mt-6 border-t sm:-mx-6 lg:mx-0 [&_[data-slot=accordion-trigger]]:font-semibold sm:[&_[data-slot=accordion-trigger]]:px-6 lg:[&_[data-slot=accordion-trigger]]:px-4 [&_[data-slot=accordion-content]>div]:px-8 [&_[data-slot=accordion-content]>div]:pt-3 [&_[data-slot=accordion-content]>div]:pb-6 sm:[&_[data-slot=accordion-content]>div]:px-10 lg:[&_[data-slot=accordion-content]>div]:px-4 lg:[&_[data-slot=accordion-content]>div]:pt-2 lg:[&_[data-slot=accordion-content]>div]:pb-4">
              <UiAccordionItem v-if="product.components.length" value="components">
                <UiAccordionTrigger>Itens do combo</UiAccordionTrigger>
                <UiAccordionContent>
                  <div v-for="component in product.components" :key="component.sku" class="flex justify-between gap-3 py-1 shop-body">
                    <span>{{ component.name }}</span>
                    <span>{{ component.qty_display }}</span>
                  </div>
                </UiAccordionContent>
              </UiAccordionItem>
              <UiAccordionItem v-if="product.allergen?.has_any || product.allergens_notice || product.may_contain_notice || product.ingredients_text || product.trace_notice" value="ingredients">
                <UiAccordionTrigger>Ingredientes e restrições</UiAccordionTrigger>
                <UiAccordionContent>
                  <div class="space-y-2 shop-muted">
                    <p v-if="product.ingredients_text">{{ product.ingredients_text }}</p>
                    <p v-if="product.allergen?.allergens.length">Alérgenos: {{ product.allergen.allergens.join(', ') }}</p>
                    <p v-if="product.may_contain_notice" data-pdp-may-contain>{{ product.may_contain_notice }}</p>
                    <p v-if="product.allergens_notice" data-pdp-allergens-notice>{{ product.allergens_notice }}</p>
                    <p v-if="product.allergen?.dietary_info.length">Dieta: {{ product.allergen.dietary_info.join(', ') }}</p>
                    <p v-if="product.trace_notice">{{ product.trace_notice }}</p>
                  </div>
                </UiAccordionContent>
              </UiAccordionItem>
              <UiAccordionItem v-if="nutrition" value="nutrition">
                <UiAccordionTrigger>Informação nutricional</UiAccordionTrigger>
                <UiAccordionContent>
                  <div class="space-y-1 shop-body">
                    <p v-if="nutrition.serving" class="pb-1 shop-meta">Porção: {{ nutrition.serving }}</p>
                    <div
                      v-for="row in nutrition.rows"
                      :key="row.label"
                      class="flex items-baseline justify-between gap-3 border-b border-border/60 py-1.5 last:border-b-0"
                    >
                      <span class="text-muted-foreground">{{ row.label }}</span>
                      <span class="text-right">
                        <span class="shop-price">{{ row.value }}</span>
                        <span v-if="row.pdv != null" class="ml-2 shop-meta tabular-nums">{{ row.pdv }}% VD</span>
                      </span>
                    </div>
                    <!-- "% VD" é sigla de rótulo de embalagem: quem não a decorou fica
                         sem saber de que porcentagem se trata. -->
                    <p class="pt-2 shop-meta">% VD: percentual do valor diário de referência.</p>
                  </div>
                </UiAccordionContent>
              </UiAccordionItem>
              <UiAccordionItem v-if="product.conservation?.has_any || product.unit_weight_label || product.approx_dimensions_label" value="care">
                <!-- Peso e dimensões não são conservação: o rótulo nomeia as duas coisas. -->
                <UiAccordionTrigger>Conservação e medidas</UiAccordionTrigger>
                <UiAccordionContent>
                  <div class="space-y-2 shop-muted">
                    <p v-if="product.conservation?.shelf_life_label">{{ product.conservation.shelf_life_label }}</p>
                    <p v-if="product.conservation?.storage_tip">{{ product.conservation.storage_tip }}</p>
                    <p v-if="product.unit_weight_label">Peso: {{ product.unit_weight_label }}</p>
                    <p v-if="product.approx_dimensions_label">Dimensões: {{ product.approx_dimensions_label }}</p>
                  </div>
                </UiAccordionContent>
              </UiAccordionItem>
            </UiAccordion>
          </div>
        </article>

        <ProductRecommendations :sku="sku" />

        <!-- Fixo na base enquanto cabe (#3573). Quando não cabe (#3590), dobra: segue fixo e
             medido, mas sai da vista, do foco e da árvore de acessibilidade, e deixa de ser
             obstáculo; a ação ao lado do preço aparece no lugar dele. -->
        <div
          ref="actionDock"
          class="shop-action-dock mt-4 rounded-lg border border-ink bg-ink p-3 text-ink-foreground shadow-lg md:hidden"
          :class="{ 'shop-action-dock--folded': !actionDockFloats }"
          :data-focus-obstruction="actionDockFloats ? '' : undefined"
        >
          <!-- Com a fonte do sistema a 200 %, o botão (largo e sem encolher) espremia o nome
               e o PREÇO até sumirem (X11, OC-30). A coluna tem piso de 4rem, que cresce com a
               fonte, e o botão desce para a linha de baixo quando os dois não cabem. -->
          <div class="flex flex-wrap items-center justify-between gap-3">
            <div class="min-w-16 flex-1 basis-0">
              <!-- Uma linha: o nome inteiro está logo acima, na página, e cada linha
                   a mais do card cobre mais da primeira tela (#3343). -->
              <p class="truncate shop-body" :title="product.name">{{ product.name }}</p>
              <!-- Peso ao lado do preço: uma linha a menos no card que cobre a tela (#3343).
                   Sem espaço, ele desce sozinho (flex-wrap). -->
              <div class="flex flex-wrap items-baseline gap-x-2">
                <p class="shop-price-strong text-ink-foreground" data-decisive="price">{{ quotePriceDisplay(product.quote) }}</p>
                <p v-if="product.unit_weight_label" class="text-sm text-ink-foreground/80">
                  {{ compactUnitWeightLabel(product.unit_weight_label) }}
                </p>
              </div>
              <p v-if="unavailableReason" class="mt-1 text-sm text-ink-foreground/80" data-decisive="availability">{{ unavailableReason }}</p>
            </div>
            <StockNotifyButton v-if="product.is_notifiable" :sku="product.sku" :name="product.name" :subscribed="product.is_notify_subscribed" compact inverted />
            <!-- Sobre o card escuro, o tom invertido, como as outras ações do card: o
                 "outline" herdava letra e fundo claros e o botão sumia (#3558). -->
            <UiButton v-else-if="deadEnd" variant="outline" size="sm" class="shop-action-inverted" :to="similarItemsTo">Ver itens parecidos</UiButton>
            <CartQuantityAction
              v-else
              :meta="meta"
              :qty="currentQty"
              :disabled="!product.can_add_to_cart"
              :max-qty="product.available_qty ?? product.max_qty"
              :option-groups="product.option_groups"
              :add-label="addLabel"
              tone="inverted"
            />
          </div>
        </div>
      </template>
    </div>
  </main>
</template>
