<script setup lang="ts">
// Catalog matrix — produto × canal. The catalog side of the Gestor hub.
// Design: a glanceable availability heatmap (tinted cells) with one-click pause and
// inline reprice per cell; the collection axis (chips) scopes the view; selection +
// a floating bulk bar act on the active recorte. Desktop-first, horizontal scroll on
// narrow screens. The backend owns availability rules; this renders intent + reconciles.
import {
  catalogCsv,
  cellPrice,
  rowValidities,
  cellSyncView,
  cellView,
  channelPriceError,
  importTotalLabels,
  letterTile,
  phoneChannelChips,
  rowStatus,
  surfaceDisplayIcon,
  syncBadge,
  syncErrorCount,
} from "~/presentation/catalog";
import {
  filtersFromQuery,
  serverCatalogDimensions,
  vocationPendingFilters,
} from "~/presentation/catalogFilters";
import { vocationNotice } from "~/presentation/vocation";
import { realtimeIndicator } from "~/presentation/board";
import type {
  Action,
  CatalogPricePreview,
  CatalogPublicationPreview,
} from "~/generated/ordersContract";
import type { ActiveFilters } from "../../../operator-kit/app/types/filters";
import type { OperatorBulkItem } from "../../../operator-kit/app/presentation/bulkBar";
import { filterBarActiveFilters } from "../../../operator-kit/app/presentation/filterBar";
import type {
  AssistableField,
  BulkCellsResponse,
  ProductSheet,
  ProductSheetReceipt,
  ProductSheetRowPatch,
  CatalogRowProjection,
  BulkCell,
  CatalogOrder,
  CollectionProjection,
  CreateProductPayload,
  DuplicateSnapshot,
  ImportPreview,
  ProductDetailPatch,
  ProductDetailProjection,
  ProductArchiveReceipt,
  ProductDraft,
  SkuRoles,
  SurfaceCellProjection,
  SurfaceProjection,
} from "~/types/catalog";
import { refDebounced } from "@vueuse/core";

import { alertActions } from "../../../operator-kit/app/utils/alertActions";
import type { OperatorScreenAlert } from "../../../operator-kit/app/presentation/screenState";
import type { OperatorHeaderAction } from "../../../operator-kit/app/presentation/pageHeader";

import { periodLabel, resolvePeriod, todayIso, STORE_TIME_ZONE, type PeriodSelection } from "../../../operator-kit/app/presentation/dates";
import { formatClock } from "../../../operator-kit/app/presentation/clock";
const DEFAULT_PERIOD: PeriodSelection = { preset: "day", from: "", to: "" };
const validityPeriod = ref<PeriodSelection>({ ...DEFAULT_PERIOD });
const today = useState("catalog-validity-today", () => todayIso(new Date(), STORE_TIME_ZONE));
const validityRange = computed(() => resolvePeriod(validityPeriod.value, { today: today.value }));
const validityLabel = computed(() => filters.value.validity?.includes("any")
  ? "Qualquer data"
  : `Vigência: ${periodLabel(validityPeriod.value, validityRange.value, today.value)}`);
const collectionRef = ref("");
// A busca, a ordenação e a página são do SERVIDOR (onda 1, fatia B): mudar
// qualquer um refaz a consulta, e a matriz não vem mais inteira.
const query = ref("");
// A busca só vira consulta 300 ms depois da última tecla: cada tecla não é um GET.
const searchTerm = refDebounced(query, 300);
const catalogPage = ref(1);
const catalogOrder = ref<CatalogOrder>("validity");
// O cabeçalho "Produto" ordena no BANCO; a tabela é quem manda o estado.
const catalogSorting = ref<{ id: string; desc: boolean }[]>([]);
// Facetas: TODAS as dimensões do painel filtram no SERVIDOR. O recorte pode vir
// da URL (o checklist de um canal abre já recortado); valor desconhecido morre na
// leitura, em `filtersFromQuery`.
const filters = ref<ActiveFilters>(filtersFromQuery(useRoute().query));
const {
  readMetadata,
  realtime,
  matrix,
  pending,
  error,
  refresh,
  isBusy,
  cellKey,
  productKey,
  detailKey,
  setCell,
  setProduct,
  bulkSet,
  previewBulkSet,
  bulkPrice,
  previewBulkPrice,
  resync,
  fetchProductDetail,
  saveProductDetail,
  setPurchasable,
  productConflict,
  acknowledgeProductConflict,
  errorMsg,
  reorderCollections,
  reorderItems,
  curationAction,
  verifyOrder,
  bulkBusy,
  aiAssist,
  aiAssistKey,
  createAction,
  createProduct,
  fetchProductDraft,
  fetchDuplicateSnapshot,
  duplicateProduct,
  enhancePhoto,
  uploadPhoto,
  saveCells,
  loadProductSheet,
  saveProductRows,
  duplicateProducts,
  setProductsActive,
  previewImport,
  applyImport,
} = useCatalogMatrix(collectionRef, {
  search: searchTerm,
  page: catalogPage,
  order: catalogOrder,
  period: validityRange,
  filters,
});

const surfaces = computed(() => matrix.value?.surfaces ?? []);
// Cabeçalho de uma linha (UX-KIT-V1): a hora da última leitura útil ao lado do título.
const readClock = computed(() => {
  const at = readMetadata.value?.generated_at;
  return at
    ? formatClock(new Date(at))
    : "";
});
// O tom da leitura: o mesmo do `OperatorLiveStatus` da mesa e do ponto no selo do
// trocador (`seal-tone`), para o chip de leitura não ficar solto no celular.
const liveTone = computed<"live" | "calm" | "late" | "off">(() =>
  error.value
    ? "off"
    : realtime.value === "live"
      ? "live"
      : realtime.value === "connecting"
        ? "late"
        : "calm",
);
// Collection navigation remains available while only the row resource changes.
const collections = shallowRef<CollectionProjection[]>(
  matrix.value?.collections ?? [],
);
watch(
  () => matrix.value?.collections,
  (value) => {
    if (value) collections.value = value;
  },
  { flush: "sync" },
);
// Superfícies = canais (transacionam) + feeds (só empurram dados). Índice p/ a
// célula saber o papel da coluna e onde começa a banda de feeds. No backend o model
// do feed chama-se ``Feed`` — daí os nomes internos aqui.
const surfaceByRef = computed(
  () => new Map(surfaces.value.map((s) => [s.ref, s])),
);
const isCellTransactional = (cell: SurfaceCellProjection) =>
  surfaceByRef.value.get(cell.surface_ref)?.transactional ?? true;

// ── colunas visíveis ("Exibir" da `OperatorTable`) ─────────────────────────────
// A escolha é do operador e vale por dispositivo (cookie da tabela, lido também no
// servidor: a matriz nasce com as colunas certas, sem piscar). A tabela guarda as
// OCULTAS: canal ou feed novo nasce visível. Todas as superfícies entram como coluna
// (para o Exibir listá-las); a tabela some com as ocultas.
const catalogView = useOperatorTableView("orders-catalog");
const surfaceColumnId = (ref: string) =>
  `surface_${ref.replace(/[^a-zA-Z0-9_]/g, "_")}`;
const visibleSurfaces = computed(() =>
  surfaces.value.filter(
    (s) => !catalogView.view.value.hidden.includes(surfaceColumnId(s.ref)),
  ),
);
// A divisória da banda de feeds acompanha o recorte: cai no primeiro feed VISÍVEL.
const firstFeedRef = computed(
  () => visibleSurfaces.value.find((s) => !s.transactional)?.ref ?? "",
);
const cellFor = (row: CatalogRowProjection, surfaceRef: string) =>
  row.cells.find((cell) => cell.surface_ref === surfaceRef)!;
const catalogColumns = computed(() => [
  {
    id: "product",
    header: "Produto",
    enableHiding: false,
    enableSorting: true,
    meta: {
      class: { th: "sm:min-w-[260px]", td: "sm:min-w-[260px] py-2" },
    },
  },
  ...surfaces.value.map((surface: SurfaceProjection) => ({
    id: surfaceColumnId(surface.ref),
    accessorFn: (row: CatalogRowProjection) => cellFor(row, surface.ref),
    header: surface.short_name,
    meta: {
      label: surface.name,
      // No celular o canal desce para a linha do produto (pílulas): a tabela de
      // 1008 px não cabe em 343 px (GES-19).
      supporting: true,
      class: {
        th: [
          "align-top",
          firstFeedRef.value === surface.ref ? "border-s border-s-default" : "",
        ].join(" "),
        td: [
          "py-2",
          firstFeedRef.value === surface.ref ? "border-s border-s-default" : "",
        ].join(" "),
      },
    },
  })),
  // O ⋯ da linha mora na última coluna, fixada à direita: perto do nome ele
  // ficava a meia tela do texto, e a coluna do produto esticava para guardá-lo.
  {
    id: "actions",
    header: "",
    enableHiding: false,
    meta: { class: { th: "w-px", td: "w-px py-2" } },
  },
]);
// A linha que se arrasta (e o alvo de soltar) é estado da tela: a tabela só aplica.
const catalogRowClass = (row: CatalogRowProjection) =>
  [
    "group transition-[opacity,box-shadow]",
    rowDragKey.value === row.sku ? "opacity-40" : "",
    rowDragKey.value &&
    rowOverKey.value === row.sku &&
    rowDragKey.value !== row.sku
      ? "shadow-[inset_0_2px_0_0_var(--color-primary)]"
      : "",
  ].join(" ");
const channelsCount = computed(
  () => surfaces.value.filter((s) => s.transactional).length,
);
const feedsCount = computed(
  () => surfaces.value.filter((s) => !s.transactional).length,
);
const syncColor = (
  status: string,
): "success" | "warning" | "error" | "neutral" =>
  status === "ok"
    ? "success"
    : status === "error"
      ? "error"
      : status === "never"
        ? "warning"
        : "neutral";
const catalogCountLine = computed(() => {
  const total = matrix.value?.total ?? rows.value.length;
  const shown = rows.value.length;
  const products =
    shown === total
      ? `${total} ${total === 1 ? "produto" : "produtos"}`
      : `${shown} de ${total} produtos`;
  const parts = [
    products,
    `${channelsCount.value} ${channelsCount.value === 1 ? "canal" : "canais"}`,
  ];
  if (feedsCount.value)
    parts.push(
      `${feedsCount.value} ${feedsCount.value === 1 ? "feed" : "feeds"}`,
    );
  return parts.join(" · ");
});
// A página já chega recortada pelo servidor. Nada é filtrado de novo aqui:
// faceta que só alcança a página mente no total e no has_next.
const searched = computed<CatalogRowProjection[]>(
  () => matrix.value?.rows ?? [],
);
// Conjunto novo (busca, coleção ou faceta) volta para a primeira página.
watch(validityRange, () => {
  catalogPage.value = 1;
  if (filters.value.validity) {
    const next = { ...filters.value };
    delete next.validity;
    filters.value = next;
  }
});
watch(searchTerm, () => {
  catalogPage.value = 1;
});
watch(collectionRef, () => {
  catalogPage.value = 1;
});
watch(
  filters,
  () => {
    catalogPage.value = 1;
  },
  { deep: true },
);
const totalPages = computed(() =>
  Math.max(
    1,
    Math.ceil((matrix.value?.total ?? 0) / (matrix.value?.page_size || 50)),
  ),
);
watch(catalogSorting, (sorting) => {
  const first = sorting[0];
  if (!first || first.id !== "product") return;
  catalogOrder.value = first.desc ? "-name" : "name";
  catalogPage.value = 1;
});
// Só as dimensões que o servidor filtra aparecem no painel.
const dimensions = computed(() =>
  serverCatalogDimensions(surfaces.value, matrix.value?.facets),
);
const rows = computed<CatalogRowProjection[]>(() => searched.value);
// status por linha (esmaecer/foto P&B/selo) computado uma vez por refresh.
const rowStatuses = computed(() =>
  Object.fromEntries(rows.value.map((r) => [r.sku, rowStatus(r)])),
);
// há alguma superfície que projeta? (iFood/Meta/…) — gateia a UI de sync/PIM.
const hasProjectionTargets = computed(() =>
  surfaces.value.some((s) => s.is_projection_target),
);
const activeCollection = computed(
  () => collections.value.find((c) => c.ref === collectionRef.value) ?? null,
);

// zoom da foto (clique na thumbnail amplia num lightbox)
const zoom = ref<{ url: string; name: string } | null>(null);
// A foto que não carregou vira a letra no quadrado colorido (G20, v3/v4): o texto
// alternativo do navegador ("Bague") nunca aparece no lugar da imagem.
const brokenImages = ref<Set<string>>(new Set());
function imageFailed(sku: string) {
  brokenImages.value = new Set(brokenImages.value).add(sku);
}
// A foto que já falhou antes de a tela hidratar (desenhada no servidor) não dispara
// mais o `error`: confere as que terminaram sem imagem, ao montar e a cada leitura.
function sweepBrokenImages() {
  for (const img of document.querySelectorAll<HTMLImageElement>(
    "img[data-catalog-thumb]",
  )) {
    if (img.complete && img.naturalWidth === 0 && img.dataset.catalogThumb)
      imageFailed(img.dataset.catalogThumb);
  }
}
onMounted(() => {
  nextTick(sweepBrokenImages);
});
watch(
  () => matrix.value?.rows,
  () => {
    if (import.meta.client) nextTick(sweepBrokenImages);
  },
);
// ⋯ do cabeçalho (v3): a última leitura útil, Atualizar e Exportar.
function exportCatalog() {
  const csv = catalogCsv(rows.value, visibleSurfaces.value);
  const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `catalogo-${new Date().toISOString().slice(0, 10)}.csv`;
  a.click();
  URL.revokeObjectURL(url);
}

// ── reordenar coleções (pills arrastáveis) ─────────────────────────────────────
// Override = null → ordem do servidor (determinístico p/ SSR); só é setado durante o
// drag otimista, e zerado após o POST+refresh (que já vem reordenado).
function reorderView<T extends { ref?: string; sku?: string }>(
  server: T[],
  override: string[] | null,
  key: (t: T) => string,
): T[] {
  if (!override) return server;
  const byKey = new Map(server.map((t) => [key(t), t]));
  const out = override.map((k) => byKey.get(k)).filter(Boolean) as T[];
  return out.length === server.length ? out : server;
}

const orderDraft = ref<{
  operation: "reorder-collections" | "reorder-items";
  ref: string;
  ordered: string[];
  action?: Action;
} | null>(null);
const orderSaving = ref(false);
const confirmDiscard = useConfirm();
onBeforeRouteLeave(() => {
  if (
    orderSaving.value ||
    bulkBusy.value ||
    (detailSku.value && isBusy(detailKey(detailSku.value))) ||
    (editing.value && isBusy(cellKey(editing.value.sku, editing.value.surface)))
  )
    return false;
  return (
    !hasUnsavedDraft.value ||
    confirmDiscard({
      title: "Sair sem salvar as alterações do catálogo?",
      description:
        "O que você alterou e ainda não salvou se perde (ordem, preço, publicação, Tabelão ou ficha do produto). O que já foi salvo continua salvo.",
      confirmLabel: "Descartar e sair",
    })
  );
});
let observedCollectionAction: Action | undefined;
let observedItemAction: Action | undefined;
let observedCollectionRef = "";
async function saveOrderDraft(useCurrent = false, checkOnly = false) {
  const draft = orderDraft.value;
  if (!draft || orderSaving.value) return;
  const action = useCurrent
    ? curationAction(draft.operation, draft.ref)
    : draft.action;
  if (useCurrent && !action) return;
  orderSaving.value = true;
  try {
    const ok = checkOnly
      ? await verifyOrder(draft.operation, draft.ref)
      : draft.operation === "reorder-items"
        ? await reorderItems(draft.ref, draft.ordered, action)
        : await reorderCollections(draft.ordered, action);
    if (ok && orderDraft.value === draft) orderDraft.value = null;
  } finally {
    orderSaving.value = false;
    collectionOverride.value = null;
    rowOverride.value = null;
  }
}
const currentOrder = computed(() =>
  orderDraft.value?.operation === "reorder-items"
    ? orderDraft.value.ref === collectionRef.value
      ? (matrix.value?.rows ?? []).map((row) => row.sku)
      : []
    : collections.value.map((group) => group.ref),
);
const canReviewOrder = computed(
  () =>
    !!orderDraft.value &&
    !!curationAction(orderDraft.value.operation, orderDraft.value.ref) &&
    currentOrder.value.length === orderDraft.value.ordered.length &&
    currentOrder.value.every((key) => orderDraft.value!.ordered.includes(key)),
);
function orderLabel(key: string) {
  return orderDraft.value?.operation === "reorder-items"
    ? matrix.value?.rows.find((row) => row.sku === key)?.name || key
    : collections.value.find((group) => group.ref === key)?.name || key;
}
const collectionOverride = ref<string[] | null>(null);
const orderedCollections = computed(() =>
  reorderView<CollectionProjection>(
    collections.value,
    collectionOverride.value,
    (c) => c.ref,
  ),
);
// Celular (abaixo de `sm`, a régua da toolbar do kit): a coleção é o primário da linha,
// numa lista (são mais de quatro e as pílulas rolavam para fora); os recortes e as
// colunas moram no painel "Filtros", com os ativos como chips removíveis. Lista no
// celular e pílulas na mesa decididas pelo CSS (`sm:hidden`/`max-sm:hidden`): o
// primeiro desenho do servidor já é o certo. O `NuxtSelect` não aceita valor vazio:
// "Todas" é `ALL_COLLECTIONS` só aqui.
const ALL_COLLECTIONS = "all";
const collectionSelectItems = computed(() =>
  collectionTabs.value.map((tab) => ({
    label: `${tab.label} (${tab.count})`,
    value: tab.value || ALL_COLLECTIONS,
  })),
);
const activeFilters = computed(() =>
  filterBarActiveFilters(dimensions.value, filters.value, (next) => {
    filters.value = next;
  }),
);
const collectionTabs = computed(() => [
  {
    label: "Todas",
    value: "",
    // O catálogo inteiro (a régua das coleções), nunca o tamanho da página (GES-08).
    count: matrix.value?.all_product_count ?? matrix.value?.total ?? 0,
  },
  ...orderedCollections.value.map((collection) => ({
    label: collection.name,
    value: collection.ref,
    icon: collection.is_smart ? "i-lucide-sparkles" : undefined,
    count: collection.product_count,
  })),
]);
const {
  dragKey: _collDragKey,
  onPointerDown: collPointerDown,
  onKeyDown: collKeyDown,
} = useDragReorder(
  () => orderedCollections.value.map((c) => c.ref),
  (order) => {
    if (orderDraft.value) return;
    collectionOverride.value = order;
    orderDraft.value = {
      operation: "reorder-collections",
      ref: "",
      ordered: order,
      action: observedCollectionAction,
    };
    saveOrderDraft();
  },
  () => {
    observedCollectionAction = curationAction("reorder-collections");
  },
);

// ── reordenar produtos (handle na linha) — só numa coleção MANUAL, sem busca ────
// Arrastar só faz sentido sobre a coleção INTEIRA: com busca ou filtro ativo a lista
// é um recorte, e a ordem gravada sairia errada.
const canReorderRows = computed(
  () =>
    collectionRef.value !== "" &&
    !activeCollection.value?.is_smart &&
    query.value.trim() === "" &&
    Object.keys(filters.value).length === 0,
);
const rowOverride = ref<string[] | null>(null);
const orderedRows = computed(() =>
  reorderView<CatalogRowProjection>(
    rows.value,
    rowOverride.value,
    (r) => r.sku,
  ),
);
const displayRows = computed(() =>
  canReorderRows.value ? orderedRows.value : rows.value,
);
const {
  dragKey: rowDragKey,
  overKey: rowOverKey,
  onPointerDown: rowPointerDown,
  onKeyDown: rowKeyDown,
} = useDragReorder(
  () => displayRows.value.map((r) => r.sku),
  (order) => {
    if (orderDraft.value) return;
    rowOverride.value = order;
    orderDraft.value = {
      operation: "reorder-items",
      ref: observedCollectionRef,
      ordered: order,
      action: observedItemAction,
    };
    saveOrderDraft();
  },
  () => {
    observedCollectionRef = collectionRef.value;
    observedItemAction = curationAction("reorder-items", observedCollectionRef);
  },
);

// ── selection + floating bulk bar (acts on the active recorte) ─────────────────
const selected = ref<Set<string>>(new Set());
// A tabela da suíte marca (coluna de seleção e o "todos" no cabeçalho); o Set guarda,
// e a barra de lote lê dele.
const catalogRowSelection = computed<Record<string, boolean>>({
  get: () => Object.fromEntries([...selected.value].map((sku) => [sku, true])),
  set: (next) => {
    selected.value = new Set(Object.keys(next).filter((sku) => next[sku]));
  },
});
function clearSelection() {
  selected.value = new Set();
}
watch(collectionRef, clearSelection);

const bulkSurface = ref("");
watchEffect(() => {
  if (!bulkSurface.value && surfaces.value.length)
    bulkSurface.value = surfaces.value[0]!.ref;
});
// Feed pausa e oculta em lote como o canal, mas não reprecifica (não transaciona).
const bulkSurfaceIsFeed = computed(() => {
  const s = surfaceByRef.value.get(bulkSurface.value);
  return !!s && !s.transactional;
});
const channelSurfaces = computed(() =>
  surfaces.value.filter((s) => s.transactional),
);
const feedSurfaces = computed(() =>
  surfaces.value.filter((s) => !s.transactional),
);
const bulkSurfaceItems = computed(() => [
  { label: "Todos os canais", value: "*" },
  ...(channelSurfaces.value.length
    ? [
        { type: "label" as const, label: "Canais" },
        ...channelSurfaces.value.map((surface) => ({
          label: surface.name,
          value: surface.ref,
        })),
      ]
    : []),
  ...(feedSurfaces.value.length
    ? [
        { type: "label" as const, label: "Feeds" },
        ...feedSurfaces.value.map((surface) => ({
          label: surface.name,
          value: surface.ref,
        })),
      ]
    : []),
]);
type PublicationDraft = {
  surface: string;
  skus: string[];
  patch: { is_sellable?: boolean; is_published?: boolean };
  preview: CatalogPublicationPreview;
};
const publicationDraft = ref<PublicationDraft | null>(null);
async function bulk(patch: PublicationDraft["patch"]) {
  if (!bulkSurface.value || selected.value.size === 0 || publicationDraft.value)
    return;
  const surface = bulkSurface.value,
    skus = [...selected.value];
  const preview = await previewBulkSet(surface, { skus }, patch);
  if (preview) publicationDraft.value = { surface, skus, patch, preview };
}
async function reviewPublication() {
  const draft = publicationDraft.value;
  if (!draft) return;
  const preview = await previewBulkSet(
    draft.surface,
    { skus: draft.skus },
    draft.patch,
  );
  if (preview && publicationDraft.value === draft)
    publicationDraft.value = { ...draft, preview };
}
async function confirmPublication() {
  const draft = publicationDraft.value;
  if (!draft) return;
  const count = await bulkSet(
    draft.surface,
    { skus: draft.skus },
    draft.patch,
    draft.preview,
  );
  if (count !== null && publicationDraft.value === draft) {
    publicationDraft.value = null;
    selected.value = new Set(
      [...selected.value].filter((sku) => !draft.skus.includes(sku)),
    );
  }
}
function publicationState(value: Record<string, boolean>) {
  return [
    value.is_published === undefined
      ? ""
      : value.is_published
        ? "Exibido"
        : "Oculto",
    value.is_sellable ? "Habilitado nesta célula" : "Pausado nesta célula",
  ]
    .filter(Boolean)
    .join(" · ");
}

// ── reprecificação em lote (popover) ───────────────────────────────────────────
const priceOpen = ref(false);
// A barra de seleção (OperatorBulkBar): "N selecionados | Canal | Pausar/Ativar |
// Ocultar/Exibir | Preço | ×" (dono, 09/10/2026). Os pares opostos são um grupo só,
// com o mesmo peso. Feed pausa e oculta como o canal, mas não transaciona: sem Preço.
// A barra existe em dois lugares (toolbar na mesa, base abaixo do `lg`); o
// painel do preço abre só no da largura da vez, senão abririam os dois.
const { belowLg: bulkAtBase } = useScreen();
const [DefineBulkPrice, ReuseBulkPrice] = createReusableTemplate();
const bulkScope = computed(() => activeCollection.value?.name ?? "");
function bulkItems(placement: "toolbar" | "base"): OperatorBulkItem[] {
  const busy = bulkBusy.value;
  return [
    [
      {
        label: "Pausar",
        icon: "i-lucide-pause",
        disabled: busy,
        onSelect: () => bulk({ is_sellable: false }),
      },
      {
        label: "Ativar",
        icon: "i-lucide-play",
        disabled: busy,
        onSelect: () => bulk({ is_sellable: true }),
      },
    ],
    [
      {
        label: "Ocultar",
        icon: "i-lucide-eye-off",
        disabled: busy,
        onSelect: () => bulk({ is_published: false }),
      },
      {
        label: "Exibir",
        icon: "i-lucide-eye",
        disabled: busy,
        onSelect: () => bulk({ is_published: true }),
      },
    ],
    ...(bulkSurfaceIsFeed.value
      ? []
      : [
          {
            label: "Preço…",
            icon: "i-lucide-tag",
            disabled: busy,
            panel: "price",
            open:
              priceOpen.value && (placement === "base") === bulkAtBase.value,
            onUpdateOpen: (open: boolean) => (priceOpen.value = open),
          },
        ]),
  ];
}
const priceOp = ref<"set" | "pct" | "delta">("pct");
const priceOps = [
  { k: "set", l: "Definir" },
  { k: "pct", l: "Ajustar %" },
  { k: "delta", l: "Ajustar R$" },
] as const;
const priceInputBulk = ref("");
const pricePreview = ref<CatalogPricePreview | null>(null);
let priceRequest = 0;
const priceBase = () =>
  JSON.stringify([
    priceOp.value,
    priceInputBulk.value,
    bulkSurface.value,
    [...selected.value].sort(),
  ]);
watch(
  priceBase,
  () => {
    priceRequest++;
    pricePreview.value = null;
  },
  { flush: "sync" },
);
const surfaceLabel = (ref_: string) =>
  ref_ === "*"
    ? "Todos os canais"
    : (surfaces.value.find((s) => s.ref === ref_)?.name ?? ref_);
// número digitado (aceita vírgula/percentual/negativo); em centavos p/ set/delta.
function parsedPriceValue(): number | null {
  const raw = priceInputBulk.value
    .replace(/[^0-9,.-]/g, "")
    .replace(/\./g, "")
    .replace(",", ".");
  const n = Number.parseFloat(raw);
  if (!Number.isFinite(n)) return null;
  return priceOp.value === "pct" ? Math.round(n) : Math.round(n * 100);
}
const priceValid = computed(() => {
  const v = parsedPriceValue();
  return v !== null && (priceOp.value !== "set" || v >= 0);
});
async function applyBulkPrice() {
  const value = parsedPriceValue();
  if (value === null || !bulkSurface.value || selected.value.size === 0) return;
  if (!pricePreview.value) {
    const request = ++priceRequest;
    const base = priceBase();
    const preview = await previewBulkPrice(
      bulkSurface.value,
      { skus: [...selected.value] },
      { op: priceOp.value, value },
    );
    if (request === priceRequest && base === priceBase() && priceOpen.value)
      pricePreview.value = preview;
    return;
  }
  const base = priceBase();
  const ok = await bulkPrice(
    bulkSurface.value,
    { skus: [...selected.value] },
    { op: priceOp.value, value },
    pricePreview.value,
  );
  if (ok === null || base !== priceBase()) return;
  priceOpen.value = false;
  priceInputBulk.value = "";
  clearSelection();
}

// ── product-level actions ("globalzinho" + publish) — via menu ⋯ da linha ───────
function toggleProduct(row: CatalogRowProjection) {
  setProduct(row.sku, { is_sellable: !row.is_sellable });
  menuOpen.value = null;
}
function toggleProductPublish(row: CatalogRowProjection) {
  setProduct(row.sku, { is_published: !row.is_published });
  menuOpen.value = null;
}

// row actions menu (⋯) — casa das ações menos corriqueiras (editar, pausar tudo,
// (des)publicar). Um menu por vez; keyed por sku.
const menuOpen = ref<string | null>(null);
const headerMenuItems = computed(() => [
  [
    {
      type: "label" as const,
      slot: "freshness",
      label: "Leitura do catálogo",
    },
  ],
  [
    {
      label: "Atualizar",
      icon: "i-lucide-refresh-cw",
      loading: pending.value,
      onSelect: () => refresh(),
    },
    {
      label: "Exportar esta página em CSV",
      icon: "i-lucide-download",
      onSelect: exportCatalog,
    },
    {
      label: "Importar CSV",
      icon: "i-lucide-upload",
      onSelect: () => {
        importOpen.value = true;
      },
    },
  ],
]);
// A barra do topo no celular (regra da suíte): "Novo produto" disputa a vaga de ícone
// com a Busca; o resto mora no ⋯. Sem isto, os botões da mesa iam espremidos na barra de
// 56 px e empurravam o título e o selo para linhas soltas (dono, 02/11/2026).
const phoneHeaderActions = computed<OperatorHeaderAction[]>(() => [
  {
    label: "Novo produto",
    icon: "i-lucide-plus",
    priority: 1,
    disabled: !createAction()?.enabled,
    onSelect: openCreate,
  },
  {
    label: "Tabelão por canal: preço e publicação",
    icon: "i-lucide-table-2",
    disabled: !rows.value.length,
    onSelect: () => {
      bulkGridOpen.value = true;
    },
  },
  {
    label: "Tabelão de produtos: nome, preço, peso e fiscal",
    icon: "i-lucide-sheet",
    disabled: !rows.value.length,
    onSelect: () => void openProductSheet(),
  },
  { label: "Atualizar", icon: "i-lucide-refresh-cw", onSelect: () => void refresh() },
  { label: "Exportar esta página em CSV", icon: "i-lucide-download", onSelect: exportCatalog },
  {
    label: "Importar CSV",
    icon: "i-lucide-upload",
    onSelect: () => {
      importOpen.value = true;
    },
  },
]);
function rowMenuItems(row: CatalogRowProjection) {
  const primary = [
    {
      label: "Editar detalhes",
      icon: "i-lucide-pencil",
      onSelect: () => openDetail(row),
    },
    {
      label: "Duplicar",
      icon: "i-lucide-copy",
      onSelect: () => void openDuplicate(row),
    },
    {
      label: row.is_sellable
        ? "Pausar em todos os canais"
        : "Ativar em todos os canais",
      icon: row.is_sellable ? "i-lucide-pause" : "i-lucide-play",
      disabled: isBusy(productKey(row.sku)) || !row.product_action?.enabled,
      onSelect: () => toggleProduct(row),
    },
    {
      label: row.is_published ? "Ocultar no catálogo" : "Exibir no catálogo",
      icon: row.is_published ? "i-lucide-eye-off" : "i-lucide-eye",
      disabled: isBusy(productKey(row.sku)) || !row.product_action?.enabled,
      onSelect: () => toggleProductPublish(row),
    },
  ];
  const projection = hasProjectionTargets.value
    ? [
        {
          label: "Dados para redes sociais",
          icon: "i-lucide-sparkles",
          badge: row.pim_complete ? undefined : "Incompleto",
          onSelect: () => openDetail(row, "social"),
        },
        {
          label: "Reenviar às plataformas",
          icon: "i-lucide-refresh-cw",
          disabled: isBusy(productKey(row.sku)) || !row.resync_action?.enabled,
          onSelect: () => resyncRow(row),
        },
      ]
    : [];
  return projection.length ? [primary, projection] : [primary];
}

// host do Django (não o do Gestor) — usado nos deep-links de saída dos feeds.
const djangoBase = useRuntimeConfig().public.djangoBaseUrl as string;

// ── cell pause/resume + inline reprice ─────────────────────────────────────────
// A pausa por célula vale para canal (vende) e feed (só exibe). No feed o backend
// grava em Feed.options[paused_skus]; aqui é o mesmo gesto.
const surfaceWord = (cell: SurfaceCellProjection) =>
  isCellTransactional(cell) ? "canal" : "feed";
function toggleCell(row: CatalogRowProjection, cell: SurfaceCellProjection) {
  if (!cell.in_listing) return;
  setCell(row.sku, cell.surface_ref, { is_sellable: !cell.is_sellable });
}
// O "Pausar" por canal do painel (G22): o MESMO interruptor da célula da tabela.
const adminBaseUrl = useRuntimeConfig().public.adminBaseUrl as string;
const detailChannelCells = computed(() => {
  const row = (matrix.value?.rows ?? []).find(
    (item) => item.sku === panelSku.value,
  );
  if (!row) return {};
  return Object.fromEntries(
    row.cells
      .filter((cell) => cell.in_listing)
      .map((cell) => [
        cell.surface_ref,
        {
          paused: !cell.is_sellable,
          enabled: Boolean(cell.action?.enabled ?? true),
          busy: isBusy(cellKey(row.sku, cell.surface_ref)),
        },
      ]),
  );
});
async function pauseDetailChannel(surface: string, pause: boolean) {
  const sku = detailSku.value;
  if (!sku) return;
  if (!(await setCell(sku, surface, { is_sellable: !pause }))) return;
  // Relê só a disponibilidade: o rascunho aberto no painel não se perde.
  const fresh = await fetchProductDetail(sku);
  if (fresh && detailSku.value === sku)
    detailAvailability.value = fresh.channel_availability ?? [];
}
const detailAvailability = ref<
  ProductDetailProjection["channel_availability"] | null
>(null);
const editing = ref<{
  sku: string;
  surface: string;
  action?: Action;
  original: string;
} | null>(null);
const priceInput = ref("");
async function startEdit(
  row: CatalogRowProjection,
  cell: SurfaceCellProjection,
) {
  if (!cell.in_listing) return;
  if (editing.value && !(await closePrice())) return;
  priceInput.value = ((cell.price_q ?? 0) / 100).toFixed(2).replace(".", ",");
  editing.value = {
    sku: row.sku,
    surface: cell.surface_ref,
    action: cell.action ?? undefined,
    original: priceInput.value,
  };
}
function priceConflict(cell: SurfaceCellProjection) {
  const before = editing.value?.action?.payload_schema.base_revisions as
    Record<string, string> | undefined;
  const current = cell.action?.payload_schema.base_revisions as
    Record<string, string> | undefined;
  return !!before && before.price_q !== current?.price_q;
}
async function closePrice() {
  if (
    editing.value &&
    isBusy(cellKey(editing.value.sku, editing.value.surface))
  )
    return false;
  if (
    editing.value &&
    priceInput.value !== editing.value.original &&
    !(await confirmDiscard({
      title: "Descartar o preço digitado?",
      description:
        "O novo preço não foi salvo. O produto continua com o preço atual.",
    }))
  )
    return false;
  editing.value = null;
  return true;
}
function keepPrice(cell: SurfaceCellProjection) {
  if (editing.value && cell.action) editing.value.action = cell.action;
}
const isEditing = (sku: string, surface: string) =>
  editing.value?.sku === sku && editing.value?.surface === surface;
// A recusa do campo de preço do popover, dita no campo (GES-05).
const priceError = ref("");
watch(priceInput, () => {
  priceError.value = "";
});
function parseBrl(text: string): number | null {
  const cleaned = text
    .replace(/[^0-9,.-]/g, "")
    .replace(/\./g, "")
    .replace(",", ".");
  const value = Number.parseFloat(cleaned);
  return Number.isFinite(value) && value >= 0 ? Math.round(value * 100) : null;
}
async function commitPrice(
  row: CatalogRowProjection,
  cell: SurfaceCellProjection,
) {
  if (priceConflict(cell)) return;
  priceError.value = channelPriceError(priceInput.value);
  if (priceError.value) return;
  const price_q = parseBrl(priceInput.value);
  if (price_q === null) return;
  if (price_q === cell.price_q) {
    editing.value = null;
    return;
  }
  const originalEditor = editing.value;
  const ok = await setCell(
    row.sku,
    cell.surface_ref,
    { price_q },
    editing.value?.action,
  );
  if (ok && editing.value === originalEditor) editing.value = null;
}

// nome do canal (para o rótulo do popover de preço) + tooltip do valor no ícone $.
const surfaceName = (ref: string) =>
  surfaces.value.find((s) => s.ref === ref)?.name ?? ref;
function priceTitle(
  row: CatalogRowProjection,
  cell: SurfaceCellProjection,
): string {
  const p = cellPrice(row, cell);
  return p.differs
    ? `${cell.price_display} · ${p.delta === "up" ? "acima" : "abaixo"} do base`
    : cell.price_display;
}

// ── sync por célula + PIM (Arc H) ──────────────────────────────────────────────
// Selo de sync por (produto × plataforma): resolve a superfície p/ saber se projeta.
const cellSync = (cell: SurfaceCellProjection) =>
  cellSyncView(surfaceByRef.value.get(cell.surface_ref), cell);
const rowSyncErrors = (row: CatalogRowProjection) =>
  syncErrorCount(row, surfaces.value);
function resyncCell(row: CatalogRowProjection, cell: SurfaceCellProjection) {
  resync(row.sku, cell.surface_ref);
}
function resyncRow(row: CatalogRowProjection) {
  resync(row.sku);
  menuOpen.value = null;
}

// painel de produto (edição completa) — abre pelo menu ⋯ da linha. A matriz não
// carrega os campos longos: buscamos o detalhe sob demanda ao abrir. Os dados
// sociais (PIM) são uma ABA daqui: o produto é um só, e antes eram dois painéis
// que salvavam pedaços diferentes do mesmo registro.
const detailSku = ref<string | null>(null);
const detail = ref<ProductDetailProjection | null>(null);
const detailLoading = ref(false);
const detailTab = ref("geral");
const detailDirty = ref(false);
// Células do Tabelão alteradas e não salvas (o grid informa por update:dirty).
const bulkGridDirty = ref(0);
const hasUnsavedDraft = computed(
  () =>
    !!orderDraft.value ||
    !!publicationDraft.value ||
    detailDirty.value ||
    bulkGridDirty.value > 0 ||
    !!(editing.value && priceInput.value !== editing.value.original) ||
    !!(priceOpen.value && priceInputBulk.value.trim()),
);
function beforeUnload(event: BeforeUnloadEvent) {
  if (!hasUnsavedDraft.value) return;
  event.preventDefault();
  event.returnValue = "";
}
onMounted(() => window.addEventListener("beforeunload", beforeUnload));
onBeforeUnmount(() => window.removeEventListener("beforeunload", beforeUnload));
async function selectCollection(next: string) {
  if (next === collectionRef.value) return;
  if (editing.value && !(await closePrice())) return;
  if (
    priceOpen.value &&
    priceInputBulk.value.trim() &&
    !(await confirmDiscard({
      title: "Trocar de coleção sem aplicar o preço em lote?",
      description:
        "O preço em lote que você digitou se perde, e nenhum preço muda.",
      confirmLabel: "Descartar e trocar",
    }))
  )
    return;
  priceOpen.value = false;
  collectionRef.value = next;
}
let detailRequest = 0;
const detailRoles = ref<SkuRoles | null>(null);
const detailArchiveReceipt = ref<ProductArchiveReceipt | null>(null);
// O produto que o painel MOSTRA. Aberto, é o `detailSku`. Fechando, segue o último
// produto carregado: o painel sai de cena com o que estava na tela, sem trocar o
// título por "Produto" nem o formulário por "Não foi possível carregar" (#5149).
const panelSku = computed(() => detailSku.value ?? detail.value?.sku ?? null);
async function openDetail(row: Pick<CatalogRowProjection, "sku">, tab = "geral") {
  const request = ++detailRequest;
  menuOpen.value = null;
  detailTab.value = tab;
  detailSku.value = row.sku;
  detail.value = null;
  detailRoles.value = null;
  detailArchiveReceipt.value = null;
  detailAvailability.value = null;
  detailLoading.value = true;
  try {
    const result = await fetchProductDetail(row.sku);
    if (request === detailRequest && detailSku.value === row.sku) {
      detail.value = result;
      detailRoles.value = result?.roles ?? null;
    }
  } finally {
    if (request === detailRequest) detailLoading.value = false;
  }
}
// Chegando de um alerta (`?sku=AGUA-500&tab=social`, o GTIN que a SEFAZ recusou),
// a tela abre aquele produto já na aba certa. Espera a matriz ter a linha.
const route = useRoute();
const queryText = (value: unknown) => (typeof value === "string" ? value : "");
const skuFromLink = ref(queryText(route.query.sku));
watch(
  () => route.query.sku,
  (value) => {
    skuFromLink.value = queryText(value);
  },
);
watch(
  [skuFromLink, () => matrix.value?.rows],
  ([sku, rows]) => {
    if (import.meta.server || !sku || !rows) return;
    // O produto pode não estar NESTA página (ou no recorte): o painel abre pelo
    // SKU mesmo assim, como a busca global da suíte promete (GES-04).
    skuFromLink.value = "";
    void openDetail({ sku }, queryText(route.query.tab) || "geral");
  },
  { immediate: true },
);
// Vocação (só para o B.I.): o aviso da lista conta os produtos à venda
// sem vocação, da loja inteira. "Classificar" recorta a lista neles (todas as
// coleções) e abre o primeiro já na aba "Preço e config", onde a vocação mora.
const vocation = computed(() => vocationNotice(matrix.value?.vocation_pending));
const skuToClassify = ref("");
// Os avisos da tela moram no cabeçalho do kit: um inteiro, o resto em "e mais N", e
// todo aviso se fecha. Fechado, volta no próximo carregamento enquanto a causa durar;
// a vocação volta antes se o número mudar (o `id` leva a contagem).
const screenAlerts = computed<OperatorScreenAlert[]>(() => [
  ...(errorMsg.value
    ? [{
        id: `error:${errorMsg.value}`,
        title: errorMsg.value,
        color: "error" as const,
        action: { label: "Tentar de novo", onSelect: () => void refresh() },
      }]
    : []),
  ...(vocation.value
    ? [
        {
          id: `vocation:${vocation.value.count}`,
          title: vocation.value.headline,
          description: vocation.value.names,
          color: "info" as const,
          icon: "i-lucide-tags",
          action: { label: "Classificar", onSelect: () => void classifyVocation() },
        },
      ]
    : []),
]);
async function classifyVocation() {
  const notice = vocation.value;
  if (!notice) return;
  filters.value = vocationPendingFilters();
  query.value = "";
  await selectCollection("");
  // Painel aberto com rascunho: recorta a lista, mas não troca o produto aberto.
  if (collectionRef.value !== "" || detailDirty.value) return;
  skuToClassify.value = notice.firstSku;
}
watch([skuToClassify, () => matrix.value?.rows], ([sku, rows]) => {
  if (!sku || !rows) return;
  const row = rows.find((candidate) => candidate.sku === sku);
  if (!row) return;
  skuToClassify.value = "";
  void openDetail(row, "config");
});
// Fechar tira o produto de `detailSku` (é ele que abre o painel e guarda cada gesto).
// O detalhe, os selos e o recibo ficam até a próxima abertura (`openDetail` os zera):
// desmontar o formulário inteiro no toque de fechar custava o toque (#5149).
function closeDetail() {
  detailRequest++;
  detailSku.value = null;
  detailDirty.value = false;
}
async function saveDetailComponents(rows: NonNullable<ProductDetailPatch["components"]>) {
  if (!detailSku.value) return false;
  const sku = detailSku.value;
  const ok = await saveProductDetail(sku, { components: rows });
  if (ok && detailSku.value === sku) {
    const fresh = await fetchProductDetail(sku, ["components"]);
    if (fresh && detail.value) Object.assign(detail.value, { components: fresh.components });
  }
  return ok;
}
async function searchDetailComponents(query: string) {
  const response = await $fetch<{ products: { sku: string; name: string; unit: string }[] }>("/api/v1/backstage/catalog/products/options/", { query: { q: query } });
  return response.products;
}
async function saveDetailCollections(
  rows: NonNullable<ProductDetailProjection["collections"]>,
) {
  if (!detailSku.value) return false;
  const sku = detailSku.value;
  const ok = await saveProductDetail(sku, { collections: rows });
  if (ok && detailSku.value === sku) {
    const fresh = await fetchProductDetail(sku, ["collections"]);
    if (fresh && detail.value)
      Object.assign(detail.value, {
        collections: fresh.collections,
        collection_choices: fresh.collection_choices,
        listing_links: fresh.listing_links,
        primary_collection: fresh.primary_collection,
        primary_collection_name: fresh.primary_collection_name,
      });
  }
  return ok;
}
async function saveDetailListing(
  link: NonNullable<ProductDetailProjection["listing_links"]>[number],
  patch: {
    price_q: number;
    min_qty: string;
    is_published: boolean;
    is_sellable: boolean;
  },
) {
  if (!detailSku.value) return false;
  const sku = detailSku.value;
  const ok = await setCell(sku, link.surface_ref, patch, link.action);
  if (ok && detailSku.value === sku) {
    const fresh = await fetchProductDetail(sku, []);
    if (fresh && detail.value)
      Object.assign(detail.value, { listing_links: fresh.listing_links });
  }
  return ok;
}
async function saveDetail(patch: ProductDetailPatch) {
  if (!detailSku.value) return;
  const sku = detailSku.value;
  const request = detailRequest;
  const ok = await saveProductDetail(sku, patch);
  if (ok && sku === detailSku.value && request === detailRequest) closeDetail();
}

async function setDetailActive(active: boolean) {
  const current = detail.value;
  if (!current || !detailSku.value) return;
  const undo = Boolean(
    detailArchiveReceipt.value?.applied.some(
      (row) => row.sku === current.sku && row.before_is_active === active,
    ),
  );
  const receipt = await setProductsActive(
    [{ sku: current.sku, base_is_active: current.is_active }],
    active,
  );
  if (!receipt?.applied.length) return;
  detail.value = { ...current, is_active: active };
  detailArchiveReceipt.value = undo ? null : receipt;
}

async function togglePurchasable(enabled: boolean) {
  if (!detailSku.value) return;
  const sku = detailSku.value;
  const request = detailRequest;
  const product = await setPurchasable(sku, enabled);
  // Só os selos mudam, e moram fora de `detail`: trocar o detalhe reidrataria o
  // painel e apagaria o rascunho que o gestor ainda não salvou.
  if (product && sku === detailSku.value && request === detailRequest)
    detailRoles.value = product.roles ?? null;
}

function reviewProductConflict(keepDraft: boolean) {
  if (!detailSku.value) return;
  const current = acknowledgeProductConflict(detailSku.value, keepDraft);
  if (!keepDraft && current) detail.value = current;
}

// assist de IA — o painel é presentacional, então a página injeta a chamada e o
// predicado de ocupado.
function assistFor(sku: Ref<string | null>) {
  return {
    assist: (field: AssistableField, currentValue: string) =>
      sku.value
        ? aiAssist(sku.value, field, currentValue)
        : Promise.resolve(""),
    assistBusy: (field: AssistableField) =>
      sku.value ? isBusy(aiAssistKey(sku.value, field)) : false,
  };
}
const detailAssist = assistFor(detailSku);

// ── criar e duplicar produto (7.2, onda 1) ─────────────────────────────────
// Criar do zero e duplicar. O rascunho do GTIN é leitura pura; o aceite campo a
// campo vai no corpo da criação, que o servidor aplica pelo mesmo caminho do Admin.
const createOpen = ref(false);
const createMode = ref<"create" | "duplicate">("create");
const createBusy = ref(false);
const createError = ref("");
const createDraft = ref<ProductDraft | null>(null);
const createDraftBusy = ref(false);
const createDraftError = ref("");
const duplicateSnapshot = ref<DuplicateSnapshot | null>(null);

const duplicateSource = computed(() => duplicateSnapshot.value?.source ?? null);
const duplicateSuggestedSku = computed(
  () => duplicateSnapshot.value?.suggested_sku ?? "",
);
const duplicateSuggestedName = computed(
  () => duplicateSnapshot.value?.suggested_name ?? "",
);

function openCreate() {
  createMode.value = "create";
  createError.value = "";
  createDraft.value = null;
  createDraftError.value = "";
  duplicateSnapshot.value = null;
  createOpen.value = true;
}

async function openDuplicate(row: CatalogRowProjection) {
  createError.value = "";
  createDraft.value = null;
  createDraftError.value = "";
  const snapshot = await fetchDuplicateSnapshot(row.sku);
  if (!snapshot) {
    createError.value = "Não foi possível preparar a cópia. Tente de novo.";
    return;
  }
  duplicateSnapshot.value = snapshot;
  createMode.value = "duplicate";
  createOpen.value = true;
}

async function lookupDraft(gtin: string) {
  createDraftError.value = "";
  createDraftBusy.value = true;
  try {
    const draft = await fetchProductDraft(gtin);
    if (!draft) {
      createDraftError.value =
        errorMsg.value || "Não foi possível buscar os dados deste código.";
      return;
    }
    createDraft.value = draft;
  } finally {
    createDraftBusy.value = false;
  }
}

// Import CSV: a prévia é lida antes; o apply leva a revisão da prévia.
const importOpen = ref(false);
const importPreview = ref<ImportPreview | null>(null);
const importCsv = ref("");
const importPreviewBusy = ref(false);
const importColumns = [
  { id: "sku", header: "SKU", accessorKey: "sku" },
  { id: "action", header: "Ação", accessorKey: "action" },
  { id: "name", header: "Nome", accessorKey: "name" },
  { id: "before", header: "Preço atual", accessorKey: "before" },
];
const importPreviewForKit = computed(() => {
  if (!importPreview.value) return null;
  return {
    ...importPreview.value,
    changes: importPreview.value.changes.map((change) => ({
      sku: change.sku,
      action: change.action === "new" ? "Novo" : "Atualiza",
      name: change.name,
      before: change.before
        ? (change.before.base_price_q / 100).toLocaleString("pt-BR", {
            style: "currency",
            currency: "BRL",
          })
        : "",
    })),
  };
});
async function previewImportCsv(csv: string) {
  importCsv.value = csv;
  importPreviewBusy.value = true;
  try {
    importPreview.value = await previewImport(csv);
  } finally {
    importPreviewBusy.value = false;
  }
}
async function applyImportCsv() {
  if (!importPreview.value || !importCsv.value) return;
  const result = await applyImport(importCsv.value, importPreview.value);
  if (result) {
    importOpen.value = false;
    importPreview.value = null;
    importCsv.value = "";
  }
}
// Tabelão: o lote inteiro numa ida. O recibo linha a linha volta no toast/erro.
const bulkGridOpen = ref(false);
// Dois tabelões: por canal (preço e publicação em cada canal) e de produtos (o
// produto em si: nome, descrição, preço, peso e fiscal). O botão abre o menu.
const bulkMenuItems = computed(() => [
  {
    label: "Por canal: preço e publicação",
    icon: "i-lucide-table-2",
    onSelect: () => {
      bulkGridOpen.value = true;
    },
  },
  {
    label: "Produtos: nome, preço, peso e fiscal",
    icon: "i-lucide-sheet",
    onSelect: () => void openProductSheet(),
  },
]);
const productSheetOpen = ref(false);
const productSheet = ref<ProductSheet | null>(null);
const productSheetReceipt = ref<ProductSheetReceipt | null>(null);
async function openProductSheet() {
  productSheetReceipt.value = null;
  productSheet.value = null;
  productSheetOpen.value = true;
  productSheet.value = await loadProductSheet();
}
async function saveProductSheet(patches: ProductSheetRowPatch[]) {
  productSheetReceipt.value = null;
  const receipt = await saveProductRows(patches);
  if (!receipt) return;
  productSheetReceipt.value = receipt;
  // A revisão de cada campo salvo mudou: relê a planilha para o próximo lote.
  productSheet.value = (await loadProductSheet()) ?? productSheet.value;
}
async function duplicateFromSheet(skus: string[]) {
  const receipt = await duplicateProducts(skus);
  if (receipt) productSheet.value = (await loadProductSheet()) ?? productSheet.value;
}
const bulkCellsReceipt = ref<BulkCellsResponse | null>(null);
const bulkArchiveReceipt = ref<ProductArchiveReceipt | null>(null);
// (c) "Só compro (insumo)": não cria Product; conduz ao cadastro de compra.
function goPurchase() {
  createOpen.value = false;
  window.open(
    `${adminBaseUrl}/admin/buyman/material/add/`,
    "_blank",
    "noopener",
  );
}

async function saveBulkCells(cells: BulkCell[]) {
  bulkCellsReceipt.value = null;
  const result = await saveCells(cells);
  if (!result) return;
  bulkCellsReceipt.value = result;
  if (!result.conflicts.length && !result.errors.length)
    bulkGridOpen.value = false;
}

async function setBulkActive(
  products: { sku: string; base_is_active: boolean }[],
  active: boolean,
) {
  const undo = Boolean(
    bulkArchiveReceipt.value?.applied.length &&
    bulkArchiveReceipt.value.applied.every(
      (row) => row.before_is_active === active,
    ),
  );
  const receipt = await setProductsActive(products, active);
  if (receipt) bulkArchiveReceipt.value = undo ? null : receipt;
}
async function saveNewProduct(payload: CreateProductPayload) {
  createError.value = "";
  createBusy.value = true;
  try {
    const result =
      createMode.value === "duplicate" && duplicateSnapshot.value
        ? await duplicateProduct(duplicateSnapshot.value, {
            sku: payload.sku,
            name: payload.name,
          })
        : await createProduct(payload);
    if (!result) {
      createError.value =
        errorMsg.value || "Não foi possível salvar. Confira os campos.";
      return;
    }
    const enrichment = result.enrichment;
    if (enrichment && Object.keys(enrichment.conflicts || {}).length) {
      errorMsg.value =
        "Produto criado. Campos sugeridos que você já tinha digitado ficaram com o seu valor.";
    }
    if (enrichment && Object.keys(enrichment.refused || {}).length) {
      errorMsg.value =
        "Produto criado. " + Object.values(enrichment.refused).join(" ");
    }
    createOpen.value = false;
    // A cópia (ou o produto novo) nasce fora de venda e o painel manda conferir
    // e publicar: abre direto, sem caçar no Tabelão (GES-04).
    if (result.product?.sku) void openDetail({ sku: result.product.sku });
  } finally {
    createBusy.value = false;
  }
}

useHead({ title: "Catálogo" });
</script>

<template>
  <main class="flex min-h-0 flex-1 flex-col">
    <!-- Cabeçalho de uma linha (UX-KIT-V1, prévia v3 `orders-catalog3.html`): título +
         ao vivo + busca e filtro + colunas; as coleções na segunda linha. -->
    <!-- O painel do preço em lote, escrito uma vez e usado pelas duas barras. -->
    <DefineBulkPrice>
      <div class="w-72 space-y-3 p-4">
        <p class="text-sm font-medium">
          <span class="tabular-nums">{{ selected.size }}</span>
          selecionado{{ selected.size === 1 ? "" : "s" }} em
          {{ surfaceLabel(bulkSurface) }}
        </p>
        <NuxtTabs
          v-model="priceOp"
          :items="
            priceOps.map((option) => ({
              label: option.l,
              value: option.k,
            }))
          "
          :content="false"
        />
        <div class="flex items-center gap-1.5">
          <span
            class="w-5 shrink-0 text-center text-sm text-muted-foreground"
            >{{ priceOp === "pct" ? "%" : "R$" }}</span
          >
          <NuxtInput
            v-model="priceInputBulk"
            type="text"
            inputmode="decimal"
            autofocus
            :placeholder="
              priceOp === 'set'
                ? '15,00'
                : priceOp === 'pct'
                  ? '+10 ou -20'
                  : '+1,00 ou -0,50'
            "
            @keyup.enter="applyBulkPrice"
          />
        </div>
        <p class="mt-1.5 text-xs leading-tight text-muted-foreground">
          {{
            priceOp === "set"
              ? "Define o preço de todos os selecionados."
              : priceOp === "pct"
                ? "Aumenta (+) ou reduz (−) por porcentagem."
                : "Soma (+) ou subtrai (−) do preço atual."
          }}
          A mudança é permanente. Para promoção, use as regras.
        </p>
        <NuxtCard v-if="pricePreview" variant="soft" aria-live="polite">
          <div class="grid grid-cols-[minmax(0,1fr)] gap-2">
            <p class="text-xs font-semibold" data-card-title>
              Revise {{ pricePreview.cells.length }} células antes de confirmar
            </p>
            <ul class="space-y-1 text-xs">
              <li v-for="cell in pricePreview.cells" :key="cell.id">
                {{ cell.sku }} · {{ surfaceLabel(cell.surface_ref) }} · mínimo
                {{ cell.tier }}:
                {{
                  (cell.before_q / 100).toLocaleString("pt-BR", {
                    style: "currency",
                    currency: "BRL",
                  })
                }}
                →
                {{
                  (cell.after_q / 100).toLocaleString("pt-BR", {
                    style: "currency",
                    currency: "BRL",
                  })
                }}
              </li>
            </ul>
          </div>
        </NuxtCard>
        <div class="mt-2.5 flex justify-end gap-1.5">
          <NuxtButton
            color="neutral"
            variant="ghost"
            label="Cancelar"
            @click="priceOpen = false"
          />
          <NuxtButton
            :label="
              pricePreview ? 'Confirmar alterações' : 'Revisar alterações'
            "
            :disabled="!priceValid || bulkBusy"
            @click="applyBulkPrice"
          />
        </div>
      </div>
    </DefineBulkPrice>

    <OperatorPageHeader
      :seal-tone="liveTone"
      :seal-time="readClock"
      :seal-conn-label="realtimeIndicator(realtime).label"
      title="Catálogo"
      :filters-wrap="false"
      desk-only-filters
      :phone-actions="phoneHeaderActions"
      actions-label="Mais ações do catálogo"
      :active-filters="activeFilters"
      :alerts="screenAlerts"
    >
      <template #status>
        <OperatorLiveStatus
          :tone="liveTone"
          :time="readClock"
          :label="
            error ? 'Atualização falhou' : realtimeIndicator(realtime).label
          "
          :short-label="realtimeIndicator(realtime).shortLabel"
          :detail="realtimeIndicator(realtime).title"
        />
      </template>
      <template #search>
        <OperatorSuiteSearch
          v-model="query"
          screen-label="filtrando o catálogo"
          placeholder="Buscar produto ou SKU"
          aria-label="Buscar produto ou SKU"
        />
      </template>
      <template #actions>
        <NuxtDropdownMenu
          :items="bulkMenuItems"
          :content="{ align: 'end' }"
          :disabled="!rows.length"
        >
          <NuxtButton
            icon="i-lucide-table-2"
            label="Tabelão"
            trailing-icon="i-lucide-chevron-down"
            color="neutral"
            variant="outline"
            :disabled="!rows.length"
            data-testid="catalog-bulk-grid"
          />
        </NuxtDropdownMenu>
        <NuxtButton
          icon="i-lucide-plus"
          label="Novo produto"
          :disabled="!createAction()?.enabled"
          data-testid="catalog-create"
          @click="openCreate"
        />
        <!-- ⋯ (v3): a última leitura útil, Atualizar e Exportar moram aqui -->
        <OperatorMoreMenu
          :items="headerMenuItems"
          label="Mais ações do catálogo"
          data-catalog-more
        >
          <template #freshness>
            <ReadFreshness
              inline
              :metadata="readMetadata"
              :failed="Boolean(error)"
            />
          </template>
        </OperatorMoreMenu>
      </template>
      <!-- O painel de filtros único (favoritos e recortes): no celular, o ícone com o
           número na ponta da linha; na mesa, o botão e os chips. -->
      <template #filter-panel>
        <OperatorFilterPanel
          v-model="filters"
          v-model:period="validityPeriod"
          :default-period="DEFAULT_PERIOD"
          :period-presets="['day', 'week', 'month', 'next7d', 'next28d']"
          :today="today"
          custom-period
          :dimensions="dimensions"
          surface="orders"
          screen="catalog"
        />
      </template>
      <!-- Na mesa: Exibir e as coleções. No celular a coleção é o primário da linha. -->
      <template #filters>
        <NuxtBadge color="neutral" data-catalog-validity-period>{{ validityLabel }}</NuxtBadge>
        <OperatorTableView v-if="surfaces.length" table-key="orders-catalog" />
        <!-- No celular a coleção é o primário da linha (o `NuxtSelect` abaixo); aqui,
             só do `sm` para cima, pelo CSS. -->
        <span
          v-if="collections.length"
          class="me-1 shrink-0 op-eyebrow text-muted-foreground max-sm:hidden"
          >Coleção</span
        >
        <!-- coleções: arraste os chips para reordenar as seções da vitrine (Collection.sort_order) -->
        <NuxtTabs
          v-if="collections.length"
          class="max-sm:hidden"
          :model-value="collectionRef"
          :items="collectionTabs"
          :content="false"
          variant="pill"
          aria-label="Coleção do catálogo"
          data-collection-tabs
          @update:model-value="selectCollection(String($event))"
          @keydown.up.prevent.stop="
            collectionRef && collKeyDown(collectionRef, $event)
          "
          @keydown.down.prevent.stop="
            collectionRef && collKeyDown(collectionRef, $event)
          "
        >
          <template #default="{ item }">
            <span
              class="touch-none"
              :data-dragkey="item.value || undefined"
              :title="
                item.value
                  ? `${item.label}. Para reordenar, use as setas para cima ou para baixo.`
                  : item.label
              "
              @pointerdown="
                item.value && collPointerDown(String(item.value), $event)
              "
              >{{ item.label }}</span
            >
          </template>
          <template #trailing="{ item }"
            ><OperatorCountChip :count="item.count"
          /></template>
        </NuxtTabs>
        <!-- "23 de 131 produtos · 4 canais · 4 feeds" no fim da linha das coleções (v3),
             inteiro: a frase não se corta na borda. -->
        <p
          class="hidden shrink-0 op-micro whitespace-nowrap text-muted-foreground lg:block"
          data-catalog-counts
        >
          <span class="tabular-nums">{{ catalogCountLine }}</span>
        </p>
      </template>
      <template v-if="collections.length" #filters-primary>
        <NuxtSelect
          :model-value="collectionRef || ALL_COLLECTIONS"
          :items="collectionSelectItems"
          aria-label="Coleção do catálogo"
          class="min-w-0 max-w-full sm:hidden"
          data-collection-select
          @update:model-value="
            selectCollection(
              String($event) === ALL_COLLECTIONS ? '' : String($event),
            )
          "
        />
      </template>
      <template v-if="selected.size" #selection>
        <OperatorBulkBar
          :count="selected.size"
          :scope="bulkScope"
          :items="bulkItems('toolbar')"
          data-catalog-bulk
          @clear="clearSelection"
        >
          <template #lead="{ size, block }">
            <NuxtSelect
              v-model="bulkSurface"
              :items="bulkSurfaceItems"
              :size="size"
              :class="block ? 'w-full' : 'min-w-56'"
              aria-label="Aplicar seleção em"
            />
          </template>
          <template #price><ReuseBulkPrice /></template>
        </OperatorBulkBar>
      </template>
    </OperatorPageHeader>

    <section class="flex min-h-0 flex-1 flex-col gap-4 p-4 sm:p-6">
      <NuxtAlert
        v-if="orderDraft"
        color="warning"
        variant="subtle"
        icon="i-lucide-list-restart"
        :title="
          orderSaving
            ? 'Confirmando a ordenação…'
            : 'A ordenação ainda precisa de conferência'
        "
      >
        <template #description
          ><div class="space-y-2">
            <p>
              {{
                orderSaving
                  ? "Confirmando a ordenação…"
                  : "A ordenação ainda precisa de conferência. Seu arraste foi preservado."
              }}
            </p>
            <p>
              Seu arraste: {{ orderDraft.ordered.map(orderLabel).join(" → ") }}
            </p>
            <p v-if="!orderSaving">
              Ordem atual:
              {{
                currentOrder.map(orderLabel).join(" → ") ||
                "Abra a coleção deste arraste para conferir."
              }}
            </p>
            <div v-if="!orderSaving" class="flex flex-wrap gap-2">
              <NuxtButton
                type="button"
                label="Verificar esta gravação"
                @click="saveOrderDraft(false, true)"
              />
              <NuxtButton
                v-if="canReviewOrder"
                type="button"
                label="Aplicar meu arraste à ordem atual"
                color="warning"
                variant="outline"
                @click="saveOrderDraft(true)"
              />
              <NuxtButton
                type="button"
                label="Descartar o rascunho de ordem"
                color="neutral"
                variant="ghost"
                @click="orderDraft = null"
              />
            </div></div
        ></template>
      </NuxtAlert>

      <NuxtCard v-if="publicationDraft" aria-label="Prévia de publicação">
        <div class="grid grid-cols-[minmax(0,1fr)] gap-3">
          <h2 class="font-semibold" data-card-title>
            Confira {{ publicationDraft.preview.cells.length }} células em
            {{ surfaceLabel(publicationDraft.surface) }}
          </h2>
          <div class="space-y-3">
            <p class="text-sm text-muted-foreground">
              Esta prévia mostra o escopo da decisão. Após confirmar, acompanhe
              a sincronização das plataformas separadamente nas células.
            </p>
            <ul class="max-h-64 space-y-1 overflow-auto text-sm">
              <li
                v-for="cell in publicationDraft.preview.cells"
                :key="`${cell.sku}:${cell.surface_ref}:${cell.tier}`"
              >
                {{ cell.sku }} · {{ surfaceLabel(cell.surface_ref)
                }}<span v-if="cell.tier"> · mínimo {{ cell.tier }}</span
                >: {{ publicationState(cell.before) }} →
                {{ publicationState(cell.after) }}
              </li>
              <li
                v-for="cell in publicationDraft.preview.skipped"
                :key="`${cell.sku}:${cell.surface_ref}`"
              >
                {{ cell.sku }} · {{ surfaceLabel(cell.surface_ref) }}:
                {{ cell.reason }} Nenhuma alteração.
              </li>
            </ul>
          </div>
          <div class="flex flex-wrap gap-2" data-card-actions>
            <NuxtButton
              type="button"
              label="Confirmar este lote"
              :disabled="bulkBusy"
              @click="confirmPublication"
            />
            <NuxtButton
              type="button"
              label="Atualizar esta prévia"
              color="neutral"
              variant="outline"
              :disabled="bulkBusy"
              @click="reviewPublication"
            />
            <NuxtButton
              type="button"
              label="Descartar esta prévia"
              color="neutral"
              variant="ghost"
              :disabled="bulkBusy"
              @click="publicationDraft = null"
            />
          </div>
        </div>
      </NuxtCard>

      <!-- A matriz é a tabela da suíte (`OperatorTable`, compacta por padrão): colunas
           dinâmicas, Produto fixado à esquerda e o ⋯ à direita, cabeçalho preso e a
           rolagem por dentro do cartão (`fill`). -->
      <CatalogMatrixFrame>
      <OperatorTable
        v-model:row-selection="catalogRowSelection"
        v-model:sorting="catalogSorting"
        :data="displayRows"
        :columns="catalogColumns"
        :row-key="(row: CatalogRowProjection) => row.sku"
        :row-label="(row: CatalogRowProjection) => row.name"
        :row-class="catalogRowClass"
        :loading="pending"
        :error="Boolean(error)"
        what="o catálogo"
        :error-description="
          matrix ? 'Exibindo a última leitura disponível.' : ''
        "
        empty-icon="i-lucide-package-search"
        :empty-title="
          Object.keys(filters).length || query.trim()
            ? 'Nenhum produto com esses filtros.'
            : `Nenhum produto ${activeCollection ? `na coleção ${activeCollection.name}` : 'no catálogo'}.`
        "
        selectable
        pinned="product"
        pinned-end="actions"
        fill
        view-key="orders-catalog"
        caption="Produtos e disponibilidade por canal"
        data-catalog-matrix
        retryable
        @retry="refresh()"
      >
        <template v-if="Object.keys(filters).length" #empty-actions>
          <NuxtButton
            label="Limpar filtros"
            color="neutral"
            variant="outline"
            @click="filters = {}"
          />
        </template>

        <template
          v-for="surface in surfaces"
          :key="`head-${surface.ref}`"
          #[`${surfaceColumnId(surface.ref)}-header`]
        >
          <div class="flex flex-col gap-0.5">
            <span
              class="flex items-center gap-1 text-muted-foreground"
              :title="
                surface.transactional
                  ? surface.name
                  : `${surface.name}: feed (só exibe, não vende)`
              "
              data-surface-head
            >
              <Icon
                :name="surfaceDisplayIcon(surface)"
                class="size-3.5 shrink-0"
                :class="
                  surface.transactional
                    ? 'text-muted-foreground'
                    : 'text-primary/70'
                "
              />
              <span class="op-eyebrow whitespace-nowrap">{{
                surface.short_name
              }}</span>
              <NuxtButton
                v-if="surface.output_path"
                :to="`${djangoBase}${surface.output_path}`"
                target="_blank"
                icon="i-lucide-external-link"
                color="neutral"
                variant="ghost"
                square
                :aria-label="`Abrir ${surface.name}`"
                :title="`Abrir ${surface.name}`"
                @click.stop
              />
            </span>
            <NuxtBadge
              v-if="syncBadge(surface.sync_status)"
              :color="syncColor(surface.sync_status)"
              :label="syncBadge(surface.sync_status)!.label"
              :title="syncBadge(surface.sync_status)!.title"
            />
          </div>
        </template>

        <template #product-cell="{ row: tableRow }">
          <CatalogMatrixCell v-slot="{ row }" :row="tableRow.original">
            <div
              :data-dragkey="row.sku"
              class="flex items-center gap-3 sm:min-w-[260px]"
            >
              <!-- handle de arrastar (pointer events): aparece só quando a coleção ativa é reordenável -->
              <span v-if="canReorderRows" class="touch-none">
                <NuxtButton
                  type="button"
                  icon="i-lucide-grip-vertical"
                  color="neutral"
                  variant="ghost"
                  square
                  aria-label="Arrastar para reordenar"
                  aria-keyshortcuts="ArrowUp ArrowDown"
                  aria-description="Use as setas para cima ou para baixo para mover este produto."
                  title="Arrastar ou usar as setas para reordenar nesta coleção"
                  @pointerdown="rowPointerDown(row.sku, $event)"
                  @keydown="rowKeyDown(row.sku, $event)"
                  @click.stop
                />
              </span>
              <div class="flex min-w-0 flex-1 items-center gap-3">
                <!-- UAvatar mantém foto e fallback na mesma geometria canônica. -->
                <NuxtButton
                  v-if="row.image_url && !brokenImages.has(row.sku)"
                  color="neutral"
                  variant="ghost"
                  square
                  :aria-label="`Ampliar foto de ${row.name}`"
                  :data-catalog-thumb="row.sku"
                  @click.stop.prevent="
                    zoom = { url: row.image_url, name: row.name }
                  "
                >
                  <NuxtAvatar
                    :src="row.image_url"
                    :alt="row.name"
                    size="md"
                    :class="
                      rowStatuses[row.sku]?.off ? 'opacity-50 grayscale' : ''
                    "
                    @error="imageFailed(row.sku)"
                  />
                </NuxtButton>
                <!-- Sem foto (ou foto quebrada), o fallback continua sendo UAvatar. -->
                <span
                  v-else
                  class="inline-flex shrink-0 p-1.5"
                  aria-hidden="true"
                  data-letter-tile
                >
                  <NuxtAvatar
                    :text="letterTile(row.name).letter"
                    color="primary"
                    size="md"
                    :class="
                      rowStatuses[row.sku]?.off ? 'opacity-50 grayscale' : ''
                    "
                  />
                </span>
                <div class="flex min-w-0 flex-col">
                  <span
                    class="flex flex-wrap items-center gap-1.5 font-medium"
                    :class="
                      rowStatuses[row.sku]?.off
                        ? 'text-muted-foreground'
                        : 'text-foreground'
                    "
                  >
                    <!-- O nome abre o produto (GES-25): o ⋯ > Editar detalhes eram dois toques. -->
                    <NuxtButton
                      type="button"
                      variant="ghost"
                      color="neutral"
                      class="p-0 text-start font-medium hover:bg-transparent"
                      :label="row.name"
                      :aria-label="`Abrir ${row.name}`"
                      data-catalog-open
                      :loading="detailLoading && detailSku === row.sku"
                      @click.stop="openDetail(row)"
                    />
                    <NuxtBadge
                      v-if="rowStatuses[row.sku]?.label"
                      :color="
                        rowStatuses[row.sku]?.tone === 'danger'
                          ? 'error'
                          : rowStatuses[row.sku]?.tone === 'amber'
                            ? 'warning'
                            : 'neutral'
                      "
                      :label="rowStatuses[row.sku]?.label"
                      :title="rowStatuses[row.sku]?.hint || undefined"
                    />
                    <!-- esgotado que repõe por produção: o próximo lote reativa sozinho -->
                    <span
                      v-if="row.sold_out && row.replenish_qty"
                      class="shrink-0 text-xs font-normal text-muted-foreground"
                      >Repõe {{ row.replenish_qty }} no lote</span
                    >
                    <!-- acabando pela % do SKU (DEV-2026-077), a mesma régua do PDV:
                         o mesmo selo, "Resta 1" / "Restam 6" -->
                    <NuxtBadge
                      v-else-if="!rowStatuses[row.sku]?.off && row.low_stock"
                      color="warning"
                      :label="row.stock_qty === 1 ? 'Resta 1' : `Restam ${row.stock_qty}`"
                    />
                    <!-- sync com erro em N plataforma(s): salta à vista + atalho p/ reenviar tudo -->
                    <NuxtButton
                      v-if="rowSyncErrors(row)"
                      type="button"
                      icon="i-lucide-triangle-alert"
                      :label="String(rowSyncErrors(row))"
                      color="error"
                      variant="ghost"
                      :disabled="
                        isBusy(productKey(row.sku)) ||
                        !row.resync_action?.enabled
                      "
                      :title="`Erro de sincronização em ${rowSyncErrors(row)} plataforma(s). Toque para reenviar tudo.`"
                      @click.stop="resyncRow(row)"
                    />
                  </span>
                  <!-- uma linha só: com a coluna em largura fixa, sem `nowrap` o SKU +
                         preço + coleção quebram e a linha da matriz cresce. -->
                  <span
                    class="flex items-center gap-1.5 overflow-hidden whitespace-nowrap text-xs text-muted-foreground"
                  >
                    <span class="shrink-0 font-mono">{{ row.sku }}</span>
                    <span class="shrink-0 text-muted-foreground/40">·</span>
                    <span class="shrink-0 tabular-nums">{{
                      row.base_price_display
                    }}</span>
                    <template v-if="row.primary_collection_name"
                      ><span class="shrink-0 text-muted-foreground/40">·</span
                      ><span class="truncate">{{
                        row.primary_collection_name
                      }}</span></template
                    >
                  </span>
                  <div
                    v-if="phoneChannelChips(row, surfaces).length"
                    class="mt-1 flex flex-wrap gap-1 sm:hidden"
                    data-catalog-phone-channels
                  >
                    <NuxtBadge
                      v-for="chip in phoneChannelChips(row, surfaces)"
                      :key="chip.ref"
                      :color="chip.tone"
                      :label="chip.label"
                    />
                  </div>
                  <div v-if="rowValidities(row, surfaces).length" class="mt-1 flex flex-wrap gap-1">
                    <NuxtBadge
v-for="validity in rowValidities(row, surfaces)" :key="validity.label"
                      color="neutral" class="max-w-full whitespace-normal" data-catalog-validity>
                      {{ validity.channels }}: {{ validity.label }}
                    </NuxtBadge>
                  </div>
                </div>
              </div>
            </div>
          </CatalogMatrixCell>
        </template>

        <!-- O cabeçalho da coluna do ⋯ é só para o leitor de tela. Um `header: ""`
               virava um texto vazio que o servidor não manda, e a hidratação acusava
               mismatch na carga direta. -->
        <template #actions-header>
          <span class="sr-only">Ações</span>
        </template>

        <!-- ⋯ da linha: as ações menos corriqueiras (editar, pausar tudo, publicar) -->
        <template #actions-cell="{ row: tableRow }">
          <CatalogMatrixCell v-slot="{ row }" :row="tableRow.original">
            <OperatorMoreMenu
              :items="rowMenuItems(row)"
              :label="`Mais ações de ${row.name}`"
            />
          </CatalogMatrixCell>
        </template>

        <template
          v-for="surface in surfaces"
          :key="`cell-${surface.ref}`"
          #[`${surfaceColumnId(surface.ref)}-cell`]="{ row: tableRow }"
        >
          <CatalogMatrixCell
            v-slot="{ row, surfaceRef }"
            :row="tableRow.original"
            :surface-ref="surface.ref"
          >
            <template
              v-for="cell in [cellFor(row, surfaceRef)]"
              :key="cell.surface_ref"
            >
              <div
                v-if="cell.in_listing"
                class="flex items-center justify-center gap-1"
                :class="rowStatuses[row.sku]?.off ? 'opacity-50 grayscale' : ''"
              >
                <!-- ÁREA 1 — toggle: verde=ligado&disponível · cinza=pausado (posição off).
                     Linha "fora" (esgotado/oculto) mantém a POSIÇÃO e esmaece a célula, como a
                     foto da linha: o `neutral` do Switch pinta escuro e gritava mais que o verde.
                     Vale para canal (vende) E feed (só exibe) — a mesma pausa por item. -->
                <NuxtSwitch
                  color="success"
                  :model-value="cell.is_sellable"
                  :disabled="
                    isBusy(cellKey(row.sku, cell.surface_ref)) ||
                    !cell.action?.enabled
                  "
                  :aria-label="
                    cell.is_sellable
                      ? `${cellView(row, cell).label}. Toque para pausar neste ${surfaceWord(cell)}.`
                      : `Ativar neste ${surfaceWord(cell)}`
                  "
                  :title="
                    cell.is_sellable
                      ? `${cellView(row, cell).label}. Toque para pausar neste ${surfaceWord(cell)}.`
                      : `Pausado. Toque para ativar neste ${surfaceWord(cell)}.`
                  "
                  @update:model-value="toggleCell(row, cell)"
                />

                <span
                  v-if="cell.pause_audit"
                  class="max-w-40 text-xs text-muted-foreground"
                  >{{ cell.pause_audit }}</span
                >

                <!-- Feed não vende: sem divisória nem preço. Ocultar fica na barra de seleção. -->
                <template v-if="isCellTransactional(cell)">
                  <!-- divisória: deixa claro que toggle e preço são controles distintos -->
                  <NuxtSeparator orientation="vertical" class="h-5" />

                  <!-- ÁREA 2 — preço, ao lado do toggle: base = ícone $ apagado; ALTERADO =
                     seta ↑/↓ colorida + valor. title = valor; clique = popover. -->
                  <NuxtPopover
                    :open="isEditing(row.sku, cell.surface_ref)"
                    :content="{ align: 'center' }"
                    @update:open="
                      (v) => {
                        if (!v) void closePrice();
                      }
                    "
                  >
                    <NuxtButton
                      type="button"
                      color="neutral"
                      variant="ghost"
                      :disabled="
                        isBusy(cellKey(row.sku, cell.surface_ref)) ||
                        !cell.action?.enabled
                      "
                      :title="priceTitle(row, cell)"
                      :aria-label="`Preço em ${surfaceName(cell.surface_ref)}: ${cell.price_display}. Toque para editar.`"
                      @click="startEdit(row, cell)"
                    >
                      <span
                        v-if="cellPrice(row, cell).differs"
                        class="flex items-center gap-0.5"
                      >
                        <Icon
                          :name="
                            cellPrice(row, cell).delta === 'up'
                              ? 'lucide:arrow-up'
                              : 'lucide:arrow-down'
                          "
                          class="size-2.5 shrink-0"
                          :class="
                            rowStatuses[row.sku]?.off
                              ? 'text-muted-foreground/60'
                              : cellPrice(row, cell).delta === 'up'
                                ? 'text-warning'
                                : 'text-success'
                          "
                        />
                        <span
                          class="text-xs font-semibold tabular-nums"
                          :class="
                            cell.is_sellable
                              ? 'text-foreground'
                              : 'text-muted-foreground line-through'
                          "
                          >{{ cell.price_display.replace("R$ ", "") }}</span
                        >
                      </span>
                      <Icon
                        v-else
                        name="lucide:circle-dollar-sign"
                        class="size-3.5 text-muted-foreground/40"
                      />
                    </NuxtButton>
                    <template #content>
                      <div class="w-64 space-y-3 p-4">
                        <NuxtFormField
                          :label="`Preço · ${surfaceName(cell.surface_ref)}`"
                          :description="`Base do produto: ${row.base_price_display}`"
                          :error="priceError || undefined"
                        >
                          <NuxtInput
                            v-model="priceInput"
                            class="w-full"
                            type="text"
                            inputmode="decimal"
                            autofocus
                            @keyup.enter="commitPrice(row, cell)"
                            @keyup.esc="closePrice()"
                          />
                        </NuxtFormField>
                        <NuxtAlert
                          v-if="priceConflict(cell)"
                          color="warning"
                          variant="subtle"
                          title="O preço mudou"
                          :description="`Agora: ${cell.price_display}. Seu valor digitado foi mantido.`"
                          :actions="
                            alertActions('warning', [
                              {
                                label: 'Conferir e manter meu preço',
                                onClick: () => keepPrice(cell),
                              },
                            ])
                          "
                        />
                        <div class="flex justify-end gap-2">
                          <NuxtButton
                            color="neutral"
                            variant="ghost"
                            label="Cancelar"
                            @click="closePrice()"
                          />
                          <NuxtButton
                            label="Salvar preço"
                            :disabled="
                              priceConflict(cell) ||
                              isBusy(cellKey(row.sku, cell.surface_ref))
                            "
                            @click="commitPrice(row, cell)"
                          />
                        </div>
                      </div>
                    </template>
                  </NuxtPopover>
                </template>

                <!-- ÁREA 3 — selo de SYNC (produto × plataforma), inline ao lado do preço,
                     só em superfície que projeta. Acionável (erro/sincronizando/nunca) =
                     botão "reenviar agora"; senão só informa. Vem por último para não
                     empurrar o toggle de lugar nas colunas em que não aparece. -->
                <template v-if="cellSync(cell).show">
                  <NuxtButton
                    v-if="cellSync(cell).actionable"
                    type="button"
                    :icon="cellSync(cell).icon"
                    :color="cellSync(cell).color"
                    variant="ghost"
                    square
                    :disabled="
                      isBusy(cellKey(row.sku, cell.surface_ref)) ||
                      !row.resync_action?.enabled
                    "
                    :title="`${cellSync(cell).label}${cell.sync_error ? ' · ' + cell.sync_error : ''}. Toque para reenviar agora.`"
                    :aria-label="`${cellSync(cell).label} em ${surfaceName(cell.surface_ref)}. Toque para reenviar agora.`"
                    @click="resyncCell(row, cell)"
                  />
                  <Icon
                    v-else
                    :name="cellSync(cell).icon"
                    class="size-4 shrink-0"
                    :class="{
                      'text-success': cellSync(cell).color === 'success',
                      'text-warning': cellSync(cell).color === 'warning',
                      'text-error': cellSync(cell).color === 'error',
                      'text-muted-foreground':
                        cellSync(cell).color === 'neutral',
                    }"
                    :title="cellSync(cell).label"
                    :aria-label="`${cellSync(cell).label} em ${surfaceName(cell.surface_ref)}`"
                  />
                </template>
              </div>
              <div
                v-else
                class="grid h-10 place-items-center rounded-md text-xs text-muted-foreground/30"
              >
                {{ cellView(row, cell).label }}
              </div>
            </template>
          </CatalogMatrixCell>
        </template>
      </OperatorTable>
      </CatalogMatrixFrame>

      <!-- Paginação do SERVIDOR (fatia B): a matriz não vem inteira. -->
      <div
        v-if="
          (matrix?.total ?? 0) > (matrix?.page_size ?? 50) || catalogPage > 1
        "
        class="flex flex-wrap items-center justify-between gap-2"
        data-catalog-pagination
      >
        <p class="text-xs text-muted-foreground">
          Página {{ matrix?.page ?? 1 }} de {{ totalPages }} ·
          <span class="tabular-nums">{{ matrix?.total ?? 0 }}</span>
          {{ (matrix?.total ?? 0) === 1 ? "produto" : "produtos" }}
        </p>
        <div class="flex items-center gap-1.5">
          <NuxtButton
            color="neutral"
            variant="outline"
            label="Anterior"
            icon="i-lucide-chevron-left"
            :disabled="catalogPage <= 1 || pending"
            @click="catalogPage = Math.max(1, catalogPage - 1)"
          />
          <NuxtButton
            color="neutral"
            variant="outline"
            label="Próxima"
            trailing-icon="i-lucide-chevron-right"
            :disabled="!matrix?.has_next || pending"
            @click="catalogPage += 1"
          />
        </div>
      </div>
    </section>

    <!-- A barra de seleção da suíte: abaixo do `lg`, na base (a do topo mora no
         `#selection` do cabeçalho e toma o lugar da toolbar). -->
    <OperatorBulkBar
      v-if="selected.size"
      placement="base"
      :count="selected.size"
      :scope="bulkScope"
      :items="bulkItems('base')"
      data-catalog-bulk
      @clear="clearSelection"
    >
      <template #lead="{ size, block }">
        <NuxtSelect
          v-model="bulkSurface"
          :items="bulkSurfaceItems"
          :size="size"
          :class="block ? 'w-full' : 'min-w-56'"
          aria-label="Aplicar seleção em"
        />
      </template>
      <template #price><ReuseBulkPrice /></template>
    </OperatorBulkBar>

    <!-- painel de produto (edição completa, incluindo dados sociais e fiscais) —
         slide-over à direita -->
    <CatalogProductPanel
      :save-components="saveDetailComponents"
      :search-components="searchDetailComponents"
      :save-collections="saveDetailCollections"
      :save-listing="saveDetailListing"
      :open="detailSku !== null"
      :sku="panelSku"
      :detail="detail"
      :loading="detailLoading"
      :busy="detailSku !== null && isBusy(detailKey(detailSku))"
      :roles="detailRoles"
      :purchase-busy="detailSku !== null && isBusy(`purchase@${detailSku}`)"
      :archive-busy="isBusy('catalog:products-active')"
      :archive-undo="detailArchiveReceipt"
      :assist="detailAssist.assist"
      :assist-busy="detailAssist.assistBusy"
      :initial-tab="detailTab"
      :conflict="panelSku ? productConflict(panelSku) : null"
      :error="errorMsg"
      :channel-cells="detailChannelCells"
      :live-availability="detailAvailability"
      :admin-base-url="adminBaseUrl"
      :enhance="enhancePhoto"
      :upload="uploadPhoto"
      @review-conflict="reviewProductConflict"
      @dirty-change="detailDirty = $event"
      @update:open="
        (v) => {
          if (!v) closeDetail();
        }
      "
      @save="saveDetail"
      @set-purchasable="togglePurchasable"
      @pause-channel="pauseDetailChannel"
      @set-active="setDetailActive"
    />

    <!-- criar do zero e duplicar (7.2, onda 1) — o rascunho do GTIN é revisado aqui. -->
    <CatalogProductCreatePanel
      :open="createOpen"
      :mode="createMode"
      :source="duplicateSource"
      :suggested-sku="duplicateSuggestedSku"
      :suggested-name="duplicateSuggestedName"
      :busy="createBusy"
      :error="createError"
      :draft="createDraft"
      :draft-busy="createDraftBusy"
      :draft-error="createDraftError"
      :enhance="enhancePhoto"
      :upload="uploadPhoto"
      :admin-base-url="adminBaseUrl"
      @go-purchase="goPurchase"
      @update:open="
        (value) => {
          if (!value) createOpen = false;
        }
      "
      @lookup="lookupDraft"
      @save="saveNewProduct"
    />

    <!-- tabelão: preço e flags por superfície, com colar/desfazer/salvar em lote. -->
    <CatalogBulkGrid
      :open="bulkGridOpen"
      :rows="rows"
      :surfaces="surfaces"
      :busy="isBusy('catalog:cells')"
      :error="errorMsg"
      :receipt="bulkCellsReceipt"
      :archive-busy="isBusy('catalog:products-active')"
      :archive-receipt="bulkArchiveReceipt"
      @update:open="
        (value) => {
          if (!value) {
            bulkGridOpen = false;
            bulkCellsReceipt = null;
            bulkArchiveReceipt = null;
          }
        }
      "
      @update:dirty="(count) => (bulkGridDirty = count)"
      @save="saveBulkCells"
      @archive="setBulkActive"
    />

    <!-- tabelão de produtos: o produto linha a linha, e duplicar vários. -->
    <CatalogProductSheet
      :open="productSheetOpen"
      :rows="rows"
      :sheet="productSheet"
      :busy="isBusy('catalog:product-sheet')"
      :duplicate-busy="isBusy('catalog:products-duplicate')"
      :error="errorMsg"
      :receipt="productSheetReceipt"
      @update:open="
        (value) => {
          if (!value) {
            productSheetOpen = false;
            productSheetReceipt = null;
          }
        }
      "
      @save="saveProductSheet"
      @duplicate="duplicateFromSheet"
    />

    <!-- import CSV pt-BR: prévia sem gravar, erro por linha, apply numa ida. -->
    <OperatorCsvImport
      :open="importOpen"
      :preview="importPreviewForKit"
      :columns="importColumns"
      :row-key="(row) => String(row.sku)"
      :total-labels="importTotalLabels(importPreview?.totals)"
      description="Exporte esta página, edite Produto, Preço, Publicado ou À venda e importe o mesmo arquivo. Coleção e canais servem apenas como referência."
      :preview-busy="importPreviewBusy"
      :busy="isBusy('catalog:product-import')"
      :error="errorMsg"
      @update:open="
        (value) => {
          if (!value) importOpen = false;
        }
      "
      @preview="previewImportCsv"
      @apply="applyImportCsv"
      @reset="
        () => {
          importPreview = null;
          importCsv = '';
        }
      "
    />
    <!-- lightbox canônico: foco preso, Escape e retorno ao disparador são do Reka. -->
    <NuxtModal
      :open="Boolean(zoom)"
      fullscreen
      :title="zoom ? `Foto ampliada de ${zoom.name}` : 'Foto ampliada'"
      @update:open="
        (value) => {
          if (!value) zoom = null;
        }
      "
    >
      <template #body>
        <figure v-if="zoom" class="flex flex-col items-center gap-3">
          <img
            :src="zoom.url"
            :alt="zoom.name"
            class="max-h-[80vh] max-w-[85vw] rounded-lg object-contain"
          />
          <figcaption>{{ zoom.name }}</figcaption>
        </figure>
      </template>
    </NuxtModal>
  </main>
</template>
