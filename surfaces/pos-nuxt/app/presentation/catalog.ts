// Presentation — catalog shaping for the Sale Workspace grid.
//
// Pure transforms over the catalog Projection: ordering the category rail,
// filtering the product grid, and the calm tile fallback visual. No price or
// availability arithmetic — those are sealed in the Projection (price_display)
// and only rendered here.

import type { POSCartItem, POSCollectionProjection, POSProductProjection } from "~/types/pos";
import { formatClock } from "../../../operator-kit/app/presentation/clock";
import { lineUnits, productBlockedLabel } from "~/presentation/weighed";

/**
 * Quanto DESTE PRODUTO já entrou no pedido — o número do selo no card do grid.
 *
 * ⚠️ SOMA todas as linhas do SKU, e é a única leitura da tela que ainda agrega
 * por produto. A comanda passou a admitir duas linhas do mesmo item (uma já na
 * cozinha, outra recém-lançada); para quem olha o grid, são dois. A pergunta
 * aqui é de catálogo ("quanto deste produto o cliente pediu"), não de linha — e
 * de identidade para agregado se vai sempre.
 */
export function cartQtyForSku(items: POSCartItem[], sku: string): number {
  // Peça pesada conta como UMA no selo (duas peças de queijo = 2, não 0,6 kg).
  return items.reduce((total, item) => (item.sku === sku ? total + lineUnits(item) : total), 0);
}

/** Favourites first (Projection-driven), then alphabetical (pt-BR). */
export function orderCollections(
  collections: POSCollectionProjection[],
  favoriteRefs: Iterable<string>,
): POSCollectionProjection[] {
  const favorites = new Set(favoriteRefs);
  return [...collections].sort((a, b) => {
    const aFavorite = favorites.has(a.ref) ? 0 : 1;
    const bFavorite = favorites.has(b.ref) ? 0 : 1;
    return aFavorite - bFavorite || a.name.localeCompare(b.name, "pt-BR");
  });
}

/**
 * Normalização de busca: minúsculas SEM diacríticos, para "pao" achar
 * "Pão de Queijo" — o operador digita rápido e sem acento no balcão.
 */
export function normalizeSearchText(value: string): string {
  return (value || "")
    .toLowerCase()
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "");
}

/** O match começa no início de alguma palavra do texto? ("que" em "pão de queijo") */
function matchesWordStart(normalizedText: string, normalizedQuery: string): boolean {
  if (normalizedText.startsWith(normalizedQuery)) return true;
  return normalizedText.includes(` ${normalizedQuery}`);
}

/**
 * Filter the grid by active collection and a free-text query (name, SKU or
 * barcode), accent-insensitive. Matches at the START of a word rank first —
 * typing "pa" should surface "Pão…" before anything that merely contains "pa".
 *
 * ⚠️ O leitor de código de barras do balcão DIGITA aqui: ele é um teclado que
 * manda os dígitos e um Enter. Por isso o GTIN entra no índice, e casa
 * INTEIRO — um código de barras não é prefixo de nada, e casar por pedaço
 * faria a bipada cair no produto errado. O casamento exato vem na frente da
 * fila, para o Enter que o leitor manda em seguida pegar o produto bipado.
 */
export function filterProducts(
  products: POSProductProjection[],
  options: { collectionRef?: string; query?: string } = {},
): POSProductProjection[] {
  const collectionRef = options.collectionRef || "";
  const normalized = normalizeSearchText((options.query || "").trim());
  const exact: POSProductProjection[] = [];
  const wordStart: POSProductProjection[] = [];
  const contains: POSProductProjection[] = [];
  for (const product of products) {
    if (collectionRef && product.collection_ref !== collectionRef) continue;
    if (!normalized) {
      wordStart.push(product);
      continue;
    }
    const name = normalizeSearchText(product.name);
    const sku = normalizeSearchText(product.sku);
    const gtin = normalizeSearchText(product.gtin || "");
    if (gtin && gtin === normalized) {
      exact.push(product);
    } else if (matchesWordStart(name, normalized) || sku.startsWith(normalized)) {
      wordStart.push(product);
    } else if (name.includes(normalized) || sku.includes(normalized)) {
      contains.push(product);
    }
  }
  return exact.concat(wordStart, contains);
}

// ── Ocultar indisponíveis ──────────────────────────────────────────────────
// Preferência de EXIBIÇÃO do dispositivo, não regra de disponibilidade: o
// produto inerte (esgotado ou sem preço, o mesmo critério do selo do tile) sai
// da grade, e só. Padrão = mostrar, porque sumir da grade faz o operador
// procurar um botão que "sumiu"; quem quer a grade enxuta liga no olho.

export const HIDE_UNAVAILABLE_STORAGE_KEY = "pos.hideUnavailable";

/** O produto não pode entrar no pedido agora (mesmo critério do selo do tile). */
export function isUnavailableProduct(
  product: Pick<POSProductProjection, "price_q" | "sold_out" | "sold_out_reason">,
): boolean {
  return Boolean(productBlockedLabel(product));
}

/** "30/11" de "2026-11-30"; "" quando a data não se lê. */
function dayMonthOf(dateIso: string): string {
  const [, month = "", day = ""] = (dateIso || "").split("-");
  return day && month ? `${day}/${month}` : "";
}

/**
 * A frase do item sem lote planejado na data da encomenda (WP-E3, D2): o que a
 * linha e o toque dizem. A Produção planeja LOTES (vocabulário da suíte, §4), e
 * a encomenda dela vira pedido: "Ainda sem lote planejado para 30/11: vira pedido
 * à Produção".
 */
export function unplannedOrderNote(dateIso: string): string {
  const day = dayMonthOf(dateIso);
  return day ? `Ainda sem lote planejado para ${day}: vira pedido à Produção` : "Ainda sem lote planejado: vira pedido à Produção";
}

/** A pílula curta do tile: a consequência, que é o que o operador precisa saber ao tocar. */
export const UNPLANNED_TILE_LABEL = "Vira pedido à Produção";

/**
 * O saldo em número no tile (#2610, WP-E8): "Restam 3", "Resta 1". Vazio quando a
 * projeção não dá o número (sem rastreio, só fornada futura, vendido por peso) ou
 * quando o tile já está bloqueado: aí o selo de bloqueio é quem fala.
 */
export function unitsLeftLabel(product: Pick<POSProductProjection, "units_left" | "sold_out">): string {
  const left = product.units_left;
  if (product.sold_out || left == null || !Number.isFinite(left) || left <= 0) return "";
  return left === 1 ? "Resta 1" : `Restam ${left}`;
}

/** Só o lote de hoje cobre e não há hora a dizer: o nome que o Gestor já dá a essa espera. */
export const WAITING_BATCH_LABEL = "Esperando o lote";

/**
 * O QUANDO da venda na hora (DEV-2026-1673): "Disponível a partir das 14h30", as
 * palavras da encomenda (`readinessNote`), quando a vitrine não cobre a próxima
 * unidade e o lote de hoje ainda não fechou. `qty` é o que já está no pedido: com 2
 * na vitrine e 2 lançadas, a terceira é a do lote. Vazio sem lote ou com vitrine que
 * cobre. Lote atrasado ou sem previsão não promete hora, mas também não se cala
 * (DEV-2026-1677): tile igual ao do pão pronto mentiria ao balcão.
 */
export function batchNote(
  product: Pick<POSProductProjection, "shelf_left" | "batch_ready_at" | "sold_out">,
  qty: number,
  now: () => number,
): string {
  const at = product.batch_ready_at || "";
  if (product.sold_out || product.shelf_left == null || qty < product.shelf_left) return "";
  if (!at || !(Date.parse(at) > now())) return WAITING_BATCH_LABEL;
  return `Disponível a partir das ${formatClock(at.slice(11, 16))}`;
}

/**
 * A grade da ENCOMENDA PARA OUTRO DIA: o esgotado é o daquele dia, não o de hoje.
 *
 * Beta test de 05/11/2026 (PDV2-04). O selo do catálogo é o saldo de AGORA: o
 * pão que acabou hoje não entrava numa encomenda para amanhã, e o que a grade
 * deixava entrar o salvamento recusava por falta de saldo na data. O
 * agendamento traz, para a data escolhida, o que não tem saldo
 * (`sold_out_skus`), pela régua da reserva; aqui só se aplica.
 *
 * Duas réguas, duas respostas (WP-E3, P1-1). Plano esgotado (a data tem lote
 * planejado e ele acabou) segue bloqueado: "Sem saldo para 30/11". Sem lote
 * planejado na data (`unplanned_skus`), o item ENTRA, como pedido à Produção, e
 * leva a frase que a tela diz (`unplanned_note`). Antes, as duas viravam "Sem
 * saldo", e com a data a dez dias trinta e cinco pães da casa ficavam de fora.
 *
 * Bloqueio com motivo próprio do catálogo (ex.: "Sem caixa") continua valendo:
 * ele não é saldo do dia. Sem a resposta da data escolhida, a grade fica como
 * está (o salvamento confere de qualquer jeito).
 */
export function productsForOrderDate(
  products: POSProductProjection[],
  schedule: { date: string; is_today: boolean; sold_out_skus?: string[]; unplanned_skus?: string[] } | null | undefined,
  deliveryDate: string,
): POSProductProjection[] {
  if (!schedule || !deliveryDate || schedule.is_today || schedule.date !== deliveryDate) return products;
  // O "Restam 3" é o saldo de HOJE: na encomenda para outro dia ele não diz nada
  // sobre a data, e sai do tile (#2610), junto com o "acabando" (DEV-2026-077) e
  // com a hora do lote de hoje (DEV-2026-1673).
  products = products.map((product) => (
    product.units_left == null && !product.running_low && product.shelf_left == null
      ? product
      : { ...product, units_left: null, running_low: false, shelf_left: null, batch_ready_at: "" }
  ));
  if (!Array.isArray(schedule.sold_out_skus)) return products;
  const soldOut = new Set(schedule.sold_out_skus);
  const unplanned = new Set(schedule.unplanned_skus ?? []);
  const reason = `Sem saldo para ${dayMonthOf(deliveryDate)}`;
  const note = unplannedOrderNote(deliveryDate);
  return products.map((product) => {
    if (product.sold_out && product.sold_out_reason) return product;
    const sold = soldOut.has(product.sku);
    const unplannedNote = !sold && unplanned.has(product.sku) ? note : "";
    if (!sold && !product.sold_out && !unplannedNote) return product;
    const next = { ...product, sold_out: sold, sold_out_reason: sold ? reason : "" };
    return unplannedNote ? { ...next, unplanned_note: unplannedNote } : next;
  });
}

/** Tira os indisponíveis quando `hide` está ligado, e diz quantos saíram. */
export function hideUnavailableProducts(
  products: POSProductProjection[],
  hide: boolean,
): { products: POSProductProjection[]; hiddenCount: number } {
  if (!hide) return { products, hiddenCount: 0 };
  const visible = products.filter((product) => !isUnavailableProduct(product));
  return { products: visible, hiddenCount: products.length - visible.length };
}

/** "1 indisponível oculto" / "3 indisponíveis ocultos". */
export function hiddenUnavailableLabel(count: number): string {
  return count === 1 ? "1 indisponível oculto" : `${count} indisponíveis ocultos`;
}

// ── Exibir no estreito ─────────────────────────────────────────────────
// Dono, 07/11/2026: no celular, a densidade, a vista (Grade ou Lista) e o olho não
// são gestos primários e roubavam a linha da busca e a das coleções. Abaixo desta
// largura da ÁREA de produtos (não da tela: a comanda ao lado também estreita), os
// três viram um botão "Exibir" com menu (`OperatorViewMenu` do kit). 32rem cobre
// todo celular em pé (até ~430 px) e deixa o tablet com os segmentados à vista.
export const VIEW_MENU_MAX_WIDTH = 512;

/** A área de produtos é estreita a ponto de juntar os controles de visualização? */
export function collapseViewControls(width: number): boolean {
  // Sem medida (servidor, antes de montar) fica o desenho da mesa.
  return width > 0 && width < VIEW_MENU_MAX_WIDTH;
}

/** Só "1" liga; qualquer outra coisa (vazio, storage bloqueado) é o padrão: mostrar. */
export function parseHideUnavailable(raw: unknown): boolean {
  return raw === "1";
}

/**
 * O produto que o Enter adiciona a partir da busca: o PRIMEIRO resultado
 * DISPONÍVEL na ordem do filtro (esgotado não entra na comanda — pula). Com um
 * único resultado disponível, é ele. Busca vazia não decide nada: Enter só age
 * sobre uma busca digitada (senão adicionaria o primeiro produto da grade).
 */
export function enterTargetProduct(
  filtered: POSProductProjection[],
  query: string,
): POSProductProjection | null {
  if (!(query || "").trim()) return null;
  return filtered.find((product) => !product.sold_out && product.price_q > 0) ?? null;
}

/**
 * O tile sem foto veste a cor da coleção primária (`collection_color`, hex NB
 * de `Collection.metadata` via Projection) como custom property; o CSS deriva
 * os tints por `color-mix` sobre `--background`/`--foreground` (regra
 * `.pos-tile-fallback` × `.dark`), acompanhando a polaridade do tema. Sem cor
 * configurada não sai property nenhuma — o CSS cai no par neutro do tema.
 */
export function productFallbackStyle(product: POSProductProjection): Record<string, string> {
  const color = (product.collection_color || "").trim();
  return color ? { "--tile-color": color } : {};
}

/**
 * A cor de cada coleção, para o ponto do chip na grade (v4). A coleção não traz cor
 * na Projection; os produtos dela trazem (`collection_color`, a mesma do tile), e a
 * primeira configurada vale. Coleção sem cor fica fora do mapa (o chip cai no neutro).
 */
export function collectionColorMap(products: POSProductProjection[]): Map<string, string> {
  const colors = new Map<string, string>();
  for (const product of products) {
    const ref = product.collection_ref || "";
    const color = (product.collection_color || "").trim();
    if (ref && color && !colors.has(ref)) colors.set(ref, color);
  }
  return colors;
}

/**
 * Ícone Lucide genérico da coleção primária (`collection_icon`, de
 * `Collection.metadata`). Sem ícone configurado, um pacote neutro — calmo,
 * sem fingir saber o que o produto é.
 */
export function productFallbackIcon(product: POSProductProjection): string {
  const icon = (product.collection_icon || "").trim();
  return icon ? `lucide:${icon}` : "lucide:package";
}

// ── Cartão de escolha ──────────────────────────────────────────────────────
// Produtos com o mesmo `choice_group` (dado do Admin, ex.: "Chás da casa") viram
// UM tile na grade, que abre a escolha entre eles. Nada aqui conhece "chá". Cada
// escolha lança o próprio SKU, pelo mesmo `add` de sempre.

export interface POSChoiceGroup {
  name: string;
  options: POSProductProjection[];
  /** O menor preço ("R$ 14,00"); "" quando nenhuma opção tem preço. */
  price: string;
  /** As opções custam diferente: a tela antepõe "a partir de". Separado do valor para
   *  o valor nunca ser cortado: quando não cabe, o prefixo fica numa linha e o valor
   *  inteiro na de baixo (dono, 14/11). */
  priceFrom: boolean;
  /** Inerte só quando NENHUMA opção pode entrar no pedido. */
  allBlocked: boolean;
  /** A foto do tile: a da primeira opção vendável que tem foto. */
  cover: POSProductProjection;
  /** O que se escolhe (`choice_group_label`, ex.: "Sabor"): o título da escolha
   *  no diálogo. "" quando o Admin não deu nome. */
  label: string;
}

export type POSGridEntry =
  | { kind: "product"; key: string; product: POSProductProjection }
  | { kind: "group"; key: string; group: POSChoiceGroup };

function choiceGroupName(product: POSProductProjection): string {
  return (product.choice_group || "").trim();
}

/** Grupos do catálogo inteiro; grupo de uma opção só não é escolha. */
export function choiceGroupsByName(products: POSProductProjection[]): Map<string, POSProductProjection[]> {
  const groups = new Map<string, POSProductProjection[]>();
  for (const product of products) {
    const name = choiceGroupName(product);
    if (!name) continue;
    groups.set(name, [...(groups.get(name) || []), product]);
  }
  for (const [name, members] of groups) {
    if (members.length < 2) groups.delete(name);
  }
  return groups;
}

export function choiceGroup(name: string, options: POSProductProjection[]): POSChoiceGroup {
  const sellable = options.filter((option) => !productBlockedLabel(option));
  const priced = options.filter((option) => option.price_q > 0);
  let price = "";
  let priceFrom = false;
  if (priced.length) {
    const cheapest = priced.reduce((min, option) => (option.price_q < min.price_q ? option : min));
    price = cheapest.price_display;
    priceFrom = !priced.every((option) => option.price_q === cheapest.price_q);
  }
  const cover =
    sellable.find((option) => option.image_url?.trim()) ||
    options.find((option) => option.image_url?.trim()) ||
    sellable[0] ||
    options[0]!;
  const label = options.map((option) => (option.choice_group_label || "").trim()).find(Boolean) || "";
  return { name, options, price, priceFrom, allBlocked: sellable.length === 0, cover, label };
}

/**
 * O que a grade mostra. Com busca digitada, cada produto aparece sozinho: quem
 * digita "camille" (ou bipa um código) quer o produto, e o Enter da busca lança
 * o primeiro resultado. Sem busca, os membros de um grupo saem da grade e um tile
 * do grupo entra no lugar do primeiro; as opções são o grupo inteiro do catálogo,
 * mesmo com uma categoria ativa.
 */
export function gridEntries(
  filtered: POSProductProjection[],
  allProducts: POSProductProjection[],
  query: string,
): POSGridEntry[] {
  const asProducts = filtered.map((product) => ({ kind: "product" as const, key: `product:${product.sku}`, product }));
  if ((query || "").trim()) return asProducts;
  const groups = choiceGroupsByName(allProducts);
  if (!groups.size) return asProducts;
  const entries: POSGridEntry[] = [];
  const placed = new Set<string>();
  for (const product of filtered) {
    const name = choiceGroupName(product);
    const members = name ? groups.get(name) : undefined;
    if (!members) {
      entries.push({ kind: "product", key: `product:${product.sku}`, product });
      continue;
    }
    if (placed.has(name)) continue;
    placed.add(name);
    entries.push({ kind: "group", key: `group:${name}`, group: choiceGroup(name, members) });
  }
  return entries;
}

/** O chip "Favoritos" (v4 tablet): o primeiro da fila no toque, e o ligado ao abrir. */
export const FAVORITES_COLLECTION = "__favoritos__";

/** Os produtos das coleções favoritas do terminal, na ordem da grade. */
export function favoriteProducts(
  products: POSProductProjection[],
  favoriteRefs: string[],
): POSProductProjection[] {
  const refs = new Set(favoriteRefs);
  return products.filter((product) => refs.has(product.collection_ref));
}

export interface TabMatchSource {
  ref: string;
  display_ref: string;
  customer_name: string;
  state: string;
}

/**
 * A busca da venda é "produto, código, comanda ou cliente" (v4): o que ela acha
 * de COMANDA vem daqui. Só comanda em uso (a livre se abre pelo quadro), casando
 * o número, o nome ("Mesa 6") ou o cliente dela. A comanda aberta agora fica de
 * fora: ela já é a tela.
 */
export function matchOpenTabs<T extends TabMatchSource>(tabs: T[], query: string, currentRef = ""): T[] {
  const normalized = normalizeSearchText((query || "").trim().replace(/^#/, ""));
  if (!normalized) return [];
  return tabs
    .filter((tab) => tab.state === "in_use" && tab.ref !== currentRef)
    .filter((tab) => [tab.ref, tab.display_ref, tab.customer_name]
      .map((value) => normalizeSearchText(value || ""))
      .some((value) => Boolean(value) && (value.startsWith(normalized) || matchesWordStart(value, normalized))))
    .slice(0, 4);
}

// ── Hora da Xepa na grade ───────────────────────────────────────────────────
// Com a janela de desconto por horário aberta, o `price_q` do tile já é o que o
// motor cobra agora, e a etiqueta cheia vem para ser riscada ao lado. A tela não
// calcula desconto: só mostra o que a projeção selou.

/** A etiqueta cheia a riscar, ou "" quando o preço de agora é o cheio. */
export function productStrikePrice(
  product: Pick<POSProductProjection, "price_q" | "list_price_q" | "list_price_display">,
): string {
  const list = product.list_price_q ?? 0;
  return list > product.price_q && product.list_price_display ? product.list_price_display : "";
}

/** Folga depois da virada: o servidor precisa já estar do outro lado da janela. */
export const PRICE_WINDOW_REFRESH_GRACE_MS = 1500;
const MAX_TIMER_MS = 2_147_483_647;

/**
 * Daqui a quanto a grade relê a projeção para o preço trocar sozinho (a janela
 * abre ou fecha). `null` = não há virada a esperar (sem janela, data inválida).
 */
export function priceWindowRefreshDelayMs(nextChangeAt: string | null | undefined, nowMs: number): number | null {
  if (!nextChangeAt) return null;
  const at = Date.parse(nextChangeAt);
  if (!Number.isFinite(at)) return null;
  return Math.min(MAX_TIMER_MS, Math.max(0, at - nowMs) + PRICE_WINDOW_REFRESH_GRACE_MS);
}

/**
 * O convite da busca de produtos, pelo espaço que ela tem. Em 1024 px a frase
 * longa saía cortada ("Buscar produto, có"; beta test de 05/11/2026, PDV-16):
 * abaixo de 560 px de campo vale a curta, a mesma do toque. Largura 0 é "ainda
 * não medido", e fica a longa.
 */
export const SEARCH_PLACEHOLDER_SHORT_BELOW_PX = 560;
export function productSearchPlaceholder(input: { coarse: boolean; customerSearch: boolean; width: number }): string {
  if (input.coarse || (input.width > 0 && input.width < SEARCH_PLACEHOLDER_SHORT_BELOW_PX)) return "Buscar produto ou comanda";
  return input.customerSearch ? "Buscar produto, código, comanda ou cliente" : "Buscar produto, código ou comanda";
}
