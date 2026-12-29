<script setup lang="ts">
import { fomoBadgeViews, fomoCoversLowStock } from '~/presentation/fomo'
import { dietaryNotices, tileBadge } from '~/presentation/menu'
import { promiseAddLabel } from '~/presentation/promise'
import { hasOptionGroups } from '~/presentation/productOptions'
import type { CatalogItemProjection, ProductMutationMeta } from '~/types/shopman'
import { compactUnitWeightLabel, formatCount } from '~/utils/display'
import { adjustmentLabel, quoteOriginalPriceDisplay, quotePriceDisplay } from '~/presentation/priceQuote'

const props = defineProps<{
  item: CatalogItemProjection
  sectionLabel?: string
}>()

// Selos de urgência (#2807) sobre a foto, empilhados com o de estado; o de estoque
// com o número substitui o "Últimas unidades" genérico.
const now = useMinuteClock()
const fomo = computed(() => fomoBadgeViews(props.item.fomo_badges, now.value))
const badge = computed(() => {
  const base = tileBadge(props.item)
  return base && props.item.availability === 'low_stock' && fomoCoversLowStock(props.item.fomo_badges) ? null : base
})

const { qtyForSku } = useCartState()
const meta = computed<ProductMutationMeta>(() => ({
  sku: props.item.sku,
  name: props.item.name,
  price_q: props.item.quote.final_unit_price_q,
  price_display: quotePriceDisplay(props.item.quote),
  image_url: props.item.image_url
}))
const currentQty = computed(() => qtyForSku(props.item.sku))
// Com escolhas, o botão segue "Adicionar" (abre a folha) e a contagem da sacola,
// somando as linhas do SKU, aparece ao lado do preço.
const withOptions = computed(() => hasOptionGroups(props.item.option_groups))

function productRoute (sku: string) {
  return `/produto/${encodeURIComponent(sku)}`
}
</script>

<template>
  <div class="flex min-w-0 flex-col" data-product-tile>
    <!-- Foto como retrato vintage: paspatur branco recortado + sombra + leve inclinação. -->
    <div class="drop-shadow-md transition-transform duration-200 hover:-rotate-1 motion-reduce:hover:rotate-0">
      <div class="shop-photo-frame">
        <div class="shop-photo-mat relative block bg-white">
          <UiAspectRatio :ratio="4 / 3" class="overflow-hidden bg-muted">
            <img
              v-if="item.image_url"
              :src="item.image_url"
              :alt="item.name"
              loading="lazy"
              decoding="async"
              class="size-full object-cover"
              :class="item.availability === 'unavailable' ? 'shop-photo-unavailable' : ''"
            >
            <ProductImageFallback
              v-else
              :color="item.category_color"
              :icon="item.category_icon"
              :sku="item.sku"
              fallback-icon="lucide:image"
              icon-class="size-7"
            />
            <UiButton
              :to="productRoute(item.sku)"
              variant="ghost"
              class="absolute inset-0 z-10 size-full rounded-none bg-transparent p-0 hover:bg-black/5"
              :aria-label="`Ver detalhes de ${item.name}`"
            >
              <span class="sr-only">Ver detalhes de {{ item.name }}</span>
            </UiButton>
            <!-- Indisponível: etiqueta de VIDRO translúcida em tokens da marca (cream +
                 marrom), harmonizando com a sépia; demais estados seguem o tileBadge. -->
            <div v-if="item.availability === 'unavailable'" class="absolute inset-x-2 top-2 z-20 flex">
              <UiBadge class="border-transparent bg-background/75 font-normal text-foreground shadow-sm backdrop-blur-sm" data-decisive="availability">Não disponível agora</UiBadge>
            </div>
            <!-- `inset-x-2` (e não só `left-2`): a caixa tem largura certa, e o selo quebra a
                 linha dentro da foto em vez de vazar com a fonte grande (X11, OC-30). -->
            <div v-else-if="badge || fomo.length" class="absolute inset-x-2 top-2 z-20 flex flex-col items-start gap-1" data-product-badges>
              <UiBadge v-for="selo in fomo" :key="selo.type" :variant="selo.variant" class="font-normal shadow-sm" :data-fomo-badge="selo.type" data-decisive="availability">{{ selo.label }}</UiBadge>
              <!-- O selo "contorno" (fornada: "Fica pronto amanhã") não tem fundo e,
                   sobre a foto, ficava ilegível; aqui ele ganha o fundo do cartão. -->
              <UiBadge
                v-if="badge"
                :variant="badge.variant"
                class="font-normal shadow-sm"
                :class="badge.variant === 'outline' ? 'bg-background text-foreground' : ''"
                data-decisive="availability"
              >{{ badge.label }}</UiBadge>
            </div>
          </UiAspectRatio>
        </div>
      </div>
    </div>

    <div class="flex min-w-0 flex-1 flex-col">
      <div class="shop-stack-tight px-1 pt-3">
        <div class="min-w-0">
          <h3 class="shop-item-title line-clamp-2">{{ item.name }}</h3>
          <!-- Sem descrição, o nome da seção aparecia com a tipografia da descrição e o
               cliente lia "Rústicos" como o que o produto É. O espaço já está reservado
               pelo `min-h`, então a linha pode ficar vazia. -->
          <p class="mt-1 line-clamp-2 shop-meta sm:min-h-10">
            {{ item.short_description || (sectionLabel ? `Em ${sectionLabel}` : '') }}
          </p>
          <DietaryWarningBadges :warnings="dietaryNotices(item)" class="mt-2" />
        </div>

        <div class="hidden flex-wrap gap-1 sm:flex">
          <UiBadge v-for="adjustment in item.quote.adjustments" :key="adjustment.code" variant="promotion" class="font-normal" :title="adjustmentLabel(adjustment)" data-decisive="price">{{ adjustmentLabel(adjustment) }}</UiBadge>
          <UiBadge v-if="item.is_new" variant="secondary" class="font-normal">Novo</UiBadge>
          <UiBadge v-if="item.is_featured" variant="secondary" class="font-normal">Destaque</UiBadge>
          <!-- tags secundárias (dieta): mesma cor/peso/tamanho da descrição -->
          <UiBadge v-for="tag in item.dietary_info.slice(0, 2)" :key="tag" variant="outline" class="border-muted-foreground/40 font-normal text-muted-foreground">{{ tag }}</UiBadge>
        </div>

        <!-- O preço tem largura mínima: com `min-w-0` ele encolhia até uma letra por
             linha quando o botão era longo ("Encomendar para amanhã") num card
             estreito (vitrine da home a 375 px, prévia do OC-04); assim o botão desce. -->
        <div class="flex flex-wrap items-end justify-between gap-x-3 gap-y-2">
          <div class="min-w-28 flex-1">
            <p v-if="quoteOriginalPriceDisplay(item.quote)" class="shop-meta" data-decisive="price">
              antes <span class="line-through">{{ quoteOriginalPriceDisplay(item.quote) }}</span>
            </p>
            <p class="shop-price" data-decisive="price">{{ quotePriceDisplay(item.quote) }}</p>
            <p v-if="item.unit_weight_label" class="shop-meta">
              {{ compactUnitWeightLabel(item.unit_weight_label) }}
            </p>
            <p v-if="withOptions && currentQty" class="shop-meta" data-product-options-in-cart>
              {{ formatCount(currentQty, 'na sacola', 'na sacola') }}
            </p>
          </div>

          <div class="ml-auto shrink-0">
            <StockNotifyButton v-if="item.is_notifiable" :sku="item.sku" :name="item.name" :subscribed="item.is_notify_subscribed" compact />
            <!-- O rótulo segue o contrato: `can_add_to_cart` falso só acontece com
                 `availability === 'unavailable'`, e aí o botão cinza não pode
                 continuar convidando a "Adicionar". Mesma régua da PDP. -->
            <CartQuantityAction
              v-else
              :meta="meta"
              :qty="currentQty"
              :disabled="!item.can_add_to_cart"
              :max-qty="item.available_qty"
              :add-label="item.can_add_to_cart ? promiseAddLabel(item.promise) : 'Não disponível agora'"
              :option-groups="item.option_groups"
              compact
            />
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
