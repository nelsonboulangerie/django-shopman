<script setup lang="ts">
// Sale Workspace · product grid (spec §2.2) — image-forward grade + rail de
// categorias. Consumes the catalog Projection through `presentation/catalog`
// (favourite-ordered categories, name/code filter); price and availability are
// sealed in the Projection (price_display) and only rendered. Search and
// the active collection are grid-local presentation state. Emits `add`; the
// shell resolves the session command.
import { toast } from "vue-sonner";
import type {
  POSCartItem,
  POSCollectionProjection,
  POSProductProjection,
  POSScaleLabelFormat,
  POSTabProjection,
  POSWeighedEntry,
} from "~/types/pos";
import {
  FAVORITES_COLLECTION,
  HIDE_UNAVAILABLE_STORAGE_KEY,
  collapseViewControls,
  favoriteProducts,
  matchOpenTabs,
  cartQtyForSku,
  collectionColorMap,
  enterTargetProduct,
  filterProducts,
  gridEntries,
  hiddenUnavailableLabel,
  hideUnavailableProducts,
  orderCollections,
  parseHideUnavailable,
  productSearchPlaceholder,
} from "~/presentation/catalog";
import { isNumericQuery } from "~/presentation/customerSearch";
import { PRODUCT_CODE_FORMAT } from "~/presentation/productScan";
import { isScaleLabelCode, readScaleLabel } from "~/presentation/scaleLabel";
import { globalKeysBlocked } from "~/utils/keyboardGuard";
import { useCodeScanner } from "../../../operator-kit/app/composables/useCodeScanner";
import type { OperatorViewGroup } from "../../../operator-kit/app/presentation/viewMenu";

const props = defineProps<{
  products: POSProductProjection[];
  collections: POSCollectionProjection[];
  favoriteRefs: string[];
  cartItems: POSCartItem[];
  pending: boolean;
  /** As comandas do quadro: a busca acha comanda pelo número, nome ou cliente. */
  tabs?: POSTabProjection[];
  /** A comanda aberta agora (fica fora do que a busca acha). */
  currentTabRef?: string;
  /** A busca oferece "Buscar cliente" (só na venda com a barra de cliente). */
  customerSearch?: boolean;
  /** Como ler a etiqueta da balança (`POSProjection.scale_label`). */
  scaleLabel?: POSScaleLabelFormat | null;
}>();

const emit = defineEmits<{
  add: [POSProductProjection, POSWeighedEntry?];
  openTab: [ref: string];
  findCustomer: [query: string];
}>();

// Toque (tablet, celular): sem teclas impressas, chips de 48 px com "Favoritos"
// primeiro, tile sem SKU, grade pela largura do dedo e "Ler código" pela câmera.
const coarsePointer = useMediaQuery("(pointer: coarse)");
const searchBarRef = ref<HTMLElement | null>(null);
const { width: searchBarWidth } = useElementSize(searchBarRef);
const searchPlaceholder = computed(() => productSearchPlaceholder({
  coarse: coarsePointer.value,
  customerSearch: Boolean(props.customerSearch),
  width: searchBarWidth.value,
}));
// A faixa das coleções: setas, roda do mouse e a escolhida sempre à vista.
const collectionsStrip = useTemplateRef<HTMLElement>("collectionsStrip");
const strip = useScrollStrip(collectionsStrip);
const stripScrolls = computed(() => strip.canBack.value || strip.canForward.value);
// O esmaecer na borda diz que há mais daquele lado (os dois, no meio da faixa).
const stripMask = computed(() => {
  if (strip.canBack.value && strip.canForward.value) {
    return "[mask-image:linear-gradient(to_right,transparent,#000_1.5rem,#000_calc(100%-1.5rem),transparent)]";
  }
  if (strip.canForward.value) return "[mask-image:linear-gradient(to_right,#000_calc(100%-1.5rem),transparent)]";
  if (strip.canBack.value) return "[mask-image:linear-gradient(to_right,transparent,#000_1.5rem)]";
  return "";
});
const scannerOpen = ref(false);

const search = ref("");
// A etiqueta da balança que não entrou: o porquê e a saída, abaixo da busca, até a
// próxima leitura ou o fechar. Toda leitura passa pela busca (teclado, leitor, câmera,
// comanda), e `sync` vê o código mesmo quando ela o põe e o tira no mesmo tick.
const scaleRefusal = ref("");
watch(search, (value) => {
  if (value.trim()) scaleRefusal.value = "";
}, { flush: "sync" });
const activeCollection = ref("");
// A coleção escolhida (por toque, atalho ou leitura) nunca fica fora da faixa.
watch(activeCollection, () => {
  void nextTick(() => strip.reveal(collectionsStrip.value?.querySelector('[aria-pressed="true"]')));
});

// Grid density is a grid-local presentation preference (not data, not policy).
// Persisted per terminal in localStorage; defaults to "cozy" on the server so
// hydration stays stable, then the stored choice is applied after mount.
type Density = "compact" | "cozy" | "roomy";
const DENSITIES: { key: Density; label: string; icon: string; cols: string }[] = [
  // As colunas seguem a largura da GRADE (container query), não a da tela: com a
  // barra lateral estendida e a comanda ao lado, 1024px de tela davam quatro
  // tiles de 77px, e "Cappuccino" não cabia numa linha. Cada densidade garante
  // um tile mínimo (~120px compacta, ~135px padrão, ~185px ampla).
  { key: "compact", label: "Compacta", icon: "lucide:grid-3x3", cols: "grid-cols-3 @lg:grid-cols-4 @2xl:grid-cols-5 @3xl:grid-cols-6 @4xl:grid-cols-7 @5xl:grid-cols-8" },
  { key: "cozy", label: "Padrão", icon: "lucide:layout-grid", cols: "grid-cols-2 @md:grid-cols-3 @xl:grid-cols-4 @3xl:grid-cols-5 @5xl:grid-cols-6" },
  { key: "roomy", label: "Ampla", icon: "lucide:grid-2x2", cols: "grid-cols-2 @xl:grid-cols-3 @4xl:grid-cols-4" },
];
// No toque, a grade é pela largura do dedo (v3 tablet deitado: 3 colunas ao lado
// da comanda; v4 tablet em pé: 4 colunas de 188 px), sem seletor de densidade.
const TOUCH_COLS = "grid-cols-2 @lg:grid-cols-3 @3xl:grid-cols-4 @5xl:grid-cols-5";
const DENSITY_STORAGE_KEY = "pos.productDensity";
const density = ref<Density>("cozy");
const densityCols = computed(() => coarsePointer.value
  ? TOUCH_COLS
  : DENSITIES.find((d) => d.key === density.value)?.cols ?? DENSITIES[1]!.cols);
// Grade ou Lista (dono, 03/11/2026: "caso o operador prefira"): os mesmos nomes da
// visão do Gestor (dono, 07/10/2026). Preferência do dispositivo, como a densidade e o
// olho; vale no toque também. A densidade é só da grade.
type ProductLayout = "grid" | "list";
const LAYOUT_STORAGE_KEY = "pos.productLayout";
const LAYOUTS: { key: ProductLayout; label: string; icon: string }[] = [
  { key: "grid", label: "Grade", icon: "lucide:layout-grid" },
  { key: "list", label: "Lista", icon: "lucide:list" },
];
const layout = ref<ProductLayout>("grid");
const itemsCols = computed(() => (layout.value === "list" ? "grid-cols-1 gap-1.5 @3xl:grid-cols-2" : `gap-2.5 ${densityCols.value}`));
function setLayout(value: ProductLayout) {
  layout.value = value;
  try {
    localStorage.setItem(LAYOUT_STORAGE_KEY, value);
  } catch {
    // silêncio-deliberado: sem storage, a escolha vale até recarregar.
  }
}
// O ponto colorido do chip de cada coleção (v4): a cor que os produtos dela já trazem.
const collectionColors = computed(() => collectionColorMap(props.products));

// Ocultar indisponíveis: preferência de exibição deste dispositivo (o olho ao
// lado da densidade). Padrão = mostrar; a regra de disponibilidade não muda.
const hideUnavailable = ref(false);

onMounted(() => {
  if (coarsePointer.value && props.favoriteRefs.length) activeCollection.value = FAVORITES_COLLECTION;
  const stored = localStorage.getItem(DENSITY_STORAGE_KEY);
  if (stored === "compact" || stored === "cozy" || stored === "roomy") density.value = stored;
  try {
    const storedLayout = localStorage.getItem(LAYOUT_STORAGE_KEY);
    if (storedLayout === "grid" || storedLayout === "list") layout.value = storedLayout;
  } catch {
    layout.value = "grid";
  }
  try {
    hideUnavailable.value = parseHideUnavailable(localStorage.getItem(HIDE_UNAVAILABLE_STORAGE_KEY));
  } catch {
    hideUnavailable.value = false;
  }
});

function setHideUnavailable(value: boolean) {
  hideUnavailable.value = value;
  try {
    localStorage.setItem(HIDE_UNAVAILABLE_STORAGE_KEY, value ? "1" : "0");
  } catch {
    // silêncio-deliberado: sem storage, a escolha vale até recarregar.
  }
}
const hideUnavailableActionLabel = computed(() => (hideUnavailable.value ? "Mostrar indisponíveis" : "Ocultar indisponíveis"));

function setDensity(value: Density) {
  density.value = value;
  if (import.meta.client) localStorage.setItem(DENSITY_STORAGE_KEY, value);
}

const orderedCollections = computed(() => orderCollections(props.collections, props.favoriteRefs));
// Coleção nova (ou que sumiu) muda a largura da faixa: as setas se medem de novo.
watch(orderedCollections, () => { void nextTick(strip.measure); });
const matchedProducts = computed(() => {
  // A busca procura em TUDO: o chip ligado é filtro de navegação, não de busca.
  if (search.value.trim()) return filterProducts(props.products, { query: search.value });
  if (activeCollection.value === FAVORITES_COLLECTION) {
    return filterProducts(favoriteProducts(props.products, props.favoriteRefs), {});
  }
  return filterProducts(props.products, { collectionRef: activeCollection.value });
});
// "produto, código, comanda ou cliente" (v4): as comandas em uso que casam.
const matchedTabs = computed(() => matchOpenTabs(props.tabs || [], search.value, props.currentTabRef || ""));
function openMatchedTab(ref: string) {
  search.value = "";
  emit("openTab", ref);
}
function findCustomer() {
  const query = search.value.trim();
  if (!query) return;
  search.value = "";
  emit("findCustomer", query);
}
// "Ler código": o que a câmera lê entra na busca como se o leitor do balcão
// tivesse digitado (o código de barras está no índice, `gtin`), e o Enter lança.
function onScanned(code: string, launch: () => void = onSearchEnter) {
  scaleRefusal.value = ""; // a recusa da leitura anterior não fica ao lado desta
  search.value = code;
  if (isScaleLabelCode(code) || enterTargetProduct(filteredProducts.value, code)) {
    launch();
    return;
  }
  const tab = matchedTabs.value[0];
  if (tab) openMatchedTab(tab.ref);
}
// Com o olho fechado, o indisponível sai depois da busca/coleção: o que sobra é
// a grade, e `hiddenCount` diz quantos casaram mas estão ocultos.
const visibility = computed(() => hideUnavailableProducts(matchedProducts.value, hideUnavailable.value));
const filteredProducts = computed(() => visibility.value.products);
const hiddenCount = computed(() => visibility.value.hiddenCount);

// Exibir no estreito (dono, 07/11/2026): na área de produtos de celular, a vista, a
// densidade e o olho viram UM botão com menu, no fim da faixa das coleções. A busca
// fica com a linha inteira. Na mesa e no tablet, os segmentados continuam à vista.
const gridRoot = useTemplateRef<HTMLElement>("gridRoot");
const { width: gridWidth } = useElementSize(gridRoot);
const narrowView = computed(() => collapseViewControls(gridWidth.value));
const viewGroups = computed<OperatorViewGroup[]>(() => [
  {
    kind: "choice",
    key: "layout",
    label: "Vista",
    value: layout.value,
    options: LAYOUTS.map(({ key, label, icon }) => ({ value: key, label, icon })),
    select: (value) => setLayout(value as ProductLayout),
  },
  // A densidade é só da grade e só na mesa (no toque a grade vai pela largura do dedo).
  ...(layout.value === "grid" && !coarsePointer.value
    ? [{
        kind: "choice" as const,
        key: "density",
        label: "Densidade",
        value: density.value,
        options: DENSITIES.map(({ key, label, icon }) => ({ value: key, label, icon })),
        select: (value: string) => setDensity(value as Density),
      }]
    : []),
  {
    kind: "toggle",
    key: "hide-unavailable",
    label: "Ocultar indisponíveis",
    onLabel: "indisponíveis ocultos",
    checked: hideUnavailable.value,
    detail: hiddenCount.value ? `${hiddenCount.value} ${hiddenCount.value === 1 ? "oculto" : "ocultos"}` : undefined,
    icon: "lucide:eye-off",
    toggle: setHideUnavailable,
  },
]);

// Cartão de escolha: sem busca, produtos do mesmo `choice_group` viram um tile só
// que abre a escolha; com busca, cada produto aparece sozinho (o Enter lança).
// Oculto, a opção indisponível também sai da escolha.
const groupSource = computed(() => hideUnavailableProducts(props.products, hideUnavailable.value).products);
const entries = computed(() => gridEntries(filteredProducts.value, groupSource.value, search.value));

function productQty(sku: string): number {
  return cartQtyForSku(props.cartItems, sku);
}

// F3 focuses the search field (the shell owns the shortcut, the grid the field).
// `seed` é o search-as-you-type: uma letra digitada fora de input começa uma
// busca NOVA com aquele caractere (as teclas seguintes já caem no campo focado).
const searchInputRef = ref<{ inputRef?: HTMLInputElement | null } | null>(null);
function focusSearch(seed?: string) {
  if (seed !== undefined) search.value = seed;
  searchInputRef.value?.inputRef?.focus();
}
defineExpose({ focusSearch });

// O leitor do balcão com o foco fora da busca (depois do Esc, de tocar numa linha): o
// código segue o caminho da câmera, e não vira quantidade. O teclado fica onde estava:
// quem lê e digita "3" está dizendo quantos.
useCodeScanner({
  format: PRODUCT_CODE_FORMAT,
  // Com o foco num campo, o leitor digita nele, como sempre.
  enabled: () => !globalKeysBlocked() && !document.activeElement?.matches("input, textarea, select, [contenteditable]"),
  onCode: (code) => onScanned(code, launchSearch),
});

// Enter na busca adiciona o primeiro resultado DISPONÍVEL (esgotado não entra;
// com um único resultado, é ele). Depois limpa a busca e MANTÉM o foco — venda
// em sequência: digita, Enter, digita, Enter.
function onSearchEnter() {
  if (launchSearch()) searchInputRef.value?.inputRef?.focus();
}

/** Lança o que está na busca; `true` quando a busca foi resolvida e ficou limpa. */
function launchSearch(): boolean {
  // A etiqueta da balança traz o produto e o valor da peça: entra como a linha do
  // diálogo de peso, sem pedir nada. Etiqueta que não entra diz o porquê, e a
  // busca limpa para a próxima leitura não grudar nesta.
  const scale = readScaleLabel(search.value, props.scaleLabel, props.products);
  if (scale.kind !== "none") {
    search.value = "";
    if (scale.kind === "ok") {
      emit("add", scale.product, scale.weighed);
      if (scale.note) toast.info(scale.note);
    } else {
      scaleRefusal.value = scale.message;
    }
    return true;
  }
  const target = enterTargetProduct(filteredProducts.value, search.value);
  if (!target) {
    // Sem produto: a comanda que casou sozinha abre. A busca só vira cliente
    // quando o termo tem cara de telefone ou CPF: um código de produto que não
    // existe ("BAGUETE-3") ou um nome digitado errado abria o cadastro de
    // cliente com ele (beta test de 05/11/2026, PDV-15). Para o resto, o botão
    // "Buscar cliente" ao lado está à vista.
    if (matchedTabs.value.length === 1) openMatchedTab(matchedTabs.value[0]!.ref);
    else if (!matchedTabs.value.length && props.customerSearch && isNumericQuery(search.value)) findCustomer();
    return false;
  }
  emit("add", target);
  search.value = "";
  return true;
}

// Esc na busca: limpa E DEVOLVE O TECLADO. O foco aqui deixou de ser primordial
// quando a tela passou a capturar digitação globalmente — uma letra fora de
// campo já começa uma busca nova (`focusSearch(seed)`). Preso no campo, porém, o
// teclado fica sequestrado: os dígitos viram texto de busca em vez de alimentar
// o numpad da linha, que é o instrumento do balcão. Então Esc desfaz a busca e
// sai. (O `type="search"` do browser limpa sozinho, mas mantém o foco — e era
// justamente o foco o problema.)
function onSearchEscape() {
  search.value = "";
  searchInputRef.value?.inputRef?.blur();
}
</script>

<template>
  <section ref="gridRoot" class="@container flex h-full min-h-0 flex-col gap-2.5">
    <!-- Busca + densidade (v4): a busca é o instrumento do balcão (44 px, Enter
         adiciona, F3 ou / focam); a densidade é um seletor segmentado à vista. -->
    <div ref="searchBarRef" class="flex shrink-0 items-center gap-2">
      <PosSearchField
        ref="searchInputRef"
        v-model="search"
        :kbd="coarsePointer ? undefined : ['F3', '/']"
        :hint="coarsePointer ? undefined : 'Enter adiciona'"
        :placeholder="searchPlaceholder"
        :class="coarsePointer ? 'h-14' : ''"
        :autofocus="!coarsePointer"
        @keydown.enter.prevent="onSearchEnter"
        @keydown.esc.prevent="onSearchEscape"
      />
      <NuxtButton
        v-if="coarsePointer"
        size="xl"
        color="neutral"
        variant="outline"
        class="h-14 shrink-0"
        aria-label="Ler código pela câmera"
        data-pos-scan-code
        @click="scannerOpen = true"
      >
        <Icon name="lucide:scan-barcode" class="size-6" aria-hidden="true" />
        <span class="max-sm:sr-only">Ler código</span>
      </NuxtButton>
      <NuxtFieldGroup v-else-if="layout === 'grid' && !narrowView" class="shrink-0" role="group" aria-label="Densidade da grade" title="Densidade da grade">
        <NuxtButton
          v-for="opt in DENSITIES"
          :key="opt.key"
          color="neutral"
          variant="outline"
          active-color="primary"
          active-variant="solid"
          :active="density === opt.key"
          :square="density !== opt.key"
          :aria-label="`Densidade ${opt.label}`"
          :aria-pressed="density === opt.key"
          :title="opt.label"
          @click="setDensity(opt.key)"
        >
          <Icon :name="opt.icon" class="size-4 shrink-0" aria-hidden="true" />
          <span v-if="density === opt.key" class="sr-only">{{ opt.label }}</span>
          <span v-if="density === opt.key" class="hidden @min-[48rem]:inline" aria-hidden="true">{{ opt.label }}</span>
        </NuxtButton>
      </NuxtFieldGroup>
    </div>

    <!-- O2: a própria grade logo abaixo (ler de novo, ou tocar no produto e digitar o valor da etiqueta) -->
    <NuxtAlert
      v-if="scaleRefusal"
      color="warning"
      variant="subtle"
      icon="i-lucide-scan-barcode"
      role="alert"
      class="shrink-0"
      :title="scaleRefusal"
      close
      data-pos-scale-refusal
      @update:open="scaleRefusal = ''"
    />

    <!-- O que a busca achou além de produto: comanda em uso e, sem comanda, o
         cliente. Uma faixa só, acima da grade, e só enquanto há busca. -->
    <div v-if="search.trim() && (matchedTabs.length || (customerSearch && !coarsePointer))" class="flex shrink-0 flex-wrap items-center gap-1.5" data-pos-search-more>
      <NuxtButton
        v-for="tab in matchedTabs"
        :key="tab.ref"
        variant="outline"
        :data-pos-search-tab="tab.ref"
        @click="openMatchedTab(tab.ref)"
      >
        <Icon name="lucide:receipt-text" class="size-4" aria-hidden="true" />
        <span class="font-semibold">Comanda {{ tab.display_ref }}</span>
        <span v-if="tab.customer_name" class="max-w-40 truncate font-normal text-muted-foreground">{{ tab.customer_name }}</span>
        <span class="font-normal text-muted-foreground tnum">{{ tab.item_count }} {{ tab.item_count === 1 ? "item" : "itens" }}</span>
      </NuxtButton>
      <NuxtButton
        v-if="customerSearch && !coarsePointer"
        color="neutral"
        variant="outline"
        data-pos-search-customer
        @click="findCustomer"
      >
        <Icon name="lucide:user-round-search" class="size-4 text-muted-foreground" aria-hidden="true" />
        <!-- Aspas e termo num span só (o gap do botão separava as aspas do termo,
             "“ croisant ”"); só o termo digitado corta, o rótulo da casa não. -->
        <span>Buscar cliente <span class="inline-block max-w-40 truncate align-bottom" :title="search.trim()">“{{ search.trim() }}”</span></span>
      </NuxtButton>
    </div>

    <!-- Coleções em chips (v4): 32 px no balcão, 48 px no toque com "Favoritos"
         primeiro. Ocultar indisponíveis é preferência deste dispositivo e mora no fim
         da fila (a v4 não tem o olho ao lado da busca). -->
    <!-- As coleções rolam na faixa (com o esmaecer na borda dizendo que há mais); o
         "Ocultar indisponíveis" fica FORA dela, sempre à vista, e vira só o olho
         quando a área de produtos estreita. -->
    <!-- As setas ‹ › existem enquanto a faixa rola, e cada uma se desliga no seu extremo
         (nunca some: sumir mudaria a largura da faixa debaixo do dedo). A roda do mouse
         também rola (dono, 03/11/2026: no mouse as últimas eram inalcançáveis). -->
    <div class="flex shrink-0 items-start" :class="coarsePointer ? 'gap-2' : 'gap-1'">
    <NuxtButton
      v-if="stripScrolls"
      :disabled="!strip.canBack.value"
      :size="coarsePointer ? 'xl' : 'md'"
      color="neutral"
      variant="ghost"
      square
      icon="i-lucide-chevron-left"
      class="shrink-0 rounded-full"
      aria-label="Coleções anteriores"
      data-pos-collections-back
      @click="strip.step(-1)"
    />
    <div
      ref="collectionsStrip"
      class="-mx-1 flex min-w-0 flex-1 overflow-x-auto px-1 pb-1 no-scrollbar"
      :class="[coarsePointer ? 'gap-2' : 'gap-1', stripMask]"
      data-pos-collections
    >
      <NuxtButton
        v-if="coarsePointer && favoriteRefs.length"
        size="xl"
        color="neutral"
        variant="outline"
        active-color="primary"
        active-variant="solid"
        :active="activeCollection === FAVORITES_COLLECTION"
        class="shrink-0 whitespace-nowrap rounded-full"
        :aria-pressed="activeCollection === FAVORITES_COLLECTION"
        data-pos-chip-favorites
        @click="activeCollection = FAVORITES_COLLECTION"
      >
        <Icon name="lucide:star" class="size-4 text-primary" aria-hidden="true" />
        Favoritos
      </NuxtButton>
      <NuxtButton
        :size="coarsePointer ? 'xl' : 'md'"
        color="neutral"
        variant="outline"
        active-color="primary"
        active-variant="solid"
        :active="activeCollection === ''"
        class="shrink-0 whitespace-nowrap rounded-full"
        :aria-pressed="activeCollection === ''"
        @click="activeCollection = ''"
      >
        <Icon v-if="activeCollection === ''" name="lucide:check" class="size-3.5" aria-hidden="true" />
        Tudo
      </NuxtButton>
      <NuxtButton
        v-for="collection in orderedCollections"
        :key="collection.ref"
        :size="coarsePointer ? 'xl' : 'md'"
        color="neutral"
        variant="outline"
        active-color="primary"
        active-variant="solid"
        :active="activeCollection === collection.ref"
        class="shrink-0 whitespace-nowrap rounded-full"
        :aria-pressed="activeCollection === collection.ref"
        @click="activeCollection = collection.ref"
      >
        <Icon v-if="activeCollection === collection.ref" name="lucide:check" class="size-3.5" aria-hidden="true" />
        <span
          v-else
          class="size-2 shrink-0 rounded-full bg-muted-foreground"
          :style="collectionColors.get(collection.ref) ? { background: collectionColors.get(collection.ref) } : undefined"
          aria-hidden="true"
        />
        {{ collection.name }}
      </NuxtButton>
      <span class="w-4 shrink-0" aria-hidden="true" />
    </div>
    <NuxtButton
      v-if="stripScrolls"
      :disabled="!strip.canForward.value"
      :size="coarsePointer ? 'xl' : 'md'"
      color="neutral"
      variant="ghost"
      square
      icon="i-lucide-chevron-right"
      class="shrink-0 rounded-full"
      aria-label="Mais coleções"
      data-pos-collections-forward
      @click="strip.step(1)"
    />
      <!-- No toque a faixa das coleções é estreita: um botão só alterna a vista (o ícone e o
           nome dizem a vista que ele abre). Na mesa, o par Grade | Lista. -->
      <!-- No celular, a vista, a densidade e o olho são um botão só ("Exibir", o mesmo
           gesto das tabelas): ícone da vista atual, menu com cada opção marcada. -->
      <OperatorViewMenu
        v-if="narrowView"
        :groups="viewGroups"
        :size="coarsePointer ? 'xl' : 'md'"
        class="shrink-0 rounded-full"
        data-pos-view-menu
      />
      <NuxtButton
        v-else-if="coarsePointer"
        size="xl"
        color="neutral"
        variant="outline"
        class="shrink-0 whitespace-nowrap rounded-full"
        :aria-label="layout === 'grid' ? 'Ver em lista' : 'Ver em grade'"
        :title="layout === 'grid' ? 'Ver em lista' : 'Ver em grade'"
        :data-pos-product-layout-option="layout === 'grid' ? 'list' : 'grid'"
        data-pos-product-layout-toggle
        @click="setLayout(layout === 'grid' ? 'list' : 'grid')"
      >
        <!-- O mesmo desenho do olho ao lado: pílula do mesmo tamanho, ícone pequeno. -->
        <Icon :name="layout === 'grid' ? 'lucide:list' : 'lucide:layout-grid'" class="size-3.5" aria-hidden="true" />
      </NuxtButton>
      <NuxtFieldGroup v-else class="shrink-0" role="group" aria-label="Ver os produtos em grade ou em lista" data-pos-product-layout>
        <NuxtButton
          v-for="opt in LAYOUTS"
          :key="opt.key"
          color="neutral"
          variant="outline"
          active-color="primary"
          active-variant="solid"
          square
          :active="layout === opt.key"
          :aria-label="opt.label"
          :aria-pressed="layout === opt.key"
          :title="opt.label"
          :data-pos-product-layout-option="opt.key"
          @click="setLayout(opt.key)"
        >
          <Icon :name="opt.icon" class="size-4" aria-hidden="true" />
        </NuxtButton>
      </NuxtFieldGroup>
      <NuxtButton
        v-if="!narrowView"
        :size="coarsePointer ? 'xl' : 'md'"
        color="neutral"
        variant="outline"
        active-color="primary"
        active-variant="solid"
        :active="hideUnavailable"
        class="shrink-0 whitespace-nowrap rounded-full"
        :aria-label="hideUnavailableActionLabel"
        :aria-pressed="hideUnavailable"
        :title="hideUnavailableActionLabel"
        data-pos-hide-unavailable
        @click="setHideUnavailable(!hideUnavailable)"
      >
        <Icon :name="hideUnavailable ? 'lucide:eye-off' : 'lucide:eye'" class="size-3.5" aria-hidden="true" />
        <span class="hidden @min-[52rem]:inline" aria-hidden="true">{{ hideUnavailable ? `Indisponíveis ocultos${hiddenCount ? ` (${hiddenCount})` : ""}` : "Ocultar indisponíveis" }}</span>
        <span v-if="hideUnavailable && hiddenCount" class="tnum @min-[52rem]:hidden" aria-hidden="true">{{ hiddenCount }}</span>
      </NuxtButton>
    </div>

    <div class="@container -mx-1 px-1 md:min-h-0 md:flex-1 md:overflow-y-auto">
      <!-- Skeleton só no PRIMEIRO carregamento: um refresh de fundo com a grade
           já populada não pisca 12 tiles pulsando em cima do catálogo. -->
      <div v-if="pending && !products.length" class="grid gap-2.5" :class="densityCols">
        <UiSkeleton
          v-for="idx in 12"
          :key="idx"
          class="h-[150px] rounded-lg border"
          label="Carregando produto"
        />
      </div>
      <div
        v-else-if="!filteredProducts.length && hiddenCount > 0"
        class="flex flex-col items-center gap-3 rounded-lg border border-dashed p-8 text-center text-muted-foreground"
        data-pos-hidden-unavailable-empty
      >
        <p>Nenhum produto disponível encontrado. {{ hiddenUnavailableLabel(hiddenCount) }}.</p>
        <NuxtButton color="neutral" variant="outline" @click="setHideUnavailable(false)">
          <Icon name="lucide:eye" class="size-4" />
          Mostrar indisponíveis
        </NuxtButton>
      </div>
      <div v-else-if="!filteredProducts.length" class="rounded-lg border border-dashed p-8 text-center text-muted-foreground">
        Nenhum produto encontrado.
      </div>
      <div v-else class="grid content-start pb-2" :class="itemsCols" :data-pos-product-layout-view="layout">
        <template v-for="entry in entries" :key="entry.key">
          <PosProductGroupTile
            v-if="entry.kind === 'group'"
            :row="layout === 'list'"
            :touch="coarsePointer"
            :group="entry.group"
            :cart-items="cartItems"
            @add="emit('add', $event)"
          />
          <PosProductTile
            v-else
            :row="layout === 'list'"
            :touch="coarsePointer"
            :product="entry.product"
            :qty="productQty(entry.product.sku)"
            :disabled="entry.product.sold_out"
            @add="emit('add', $event)"
          />
        </template>
      </div>
    </div>
    <PosCodeScanner v-model:open="scannerOpen" title="Ler código do produto ou da comanda" @code="onScanned" @type="focusSearch()" />
  </section>
</template>
