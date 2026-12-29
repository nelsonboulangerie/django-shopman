import { normalizeSearchText, formatCount } from '~/utils/display'
import type { CatalogItemProjection, CatalogProjection, CatalogSection } from '~/types/shopman'
import { quotePriceDisplay } from '~/presentation/priceQuote'
import { promiseBadgeLabel } from '~/presentation/promise'

// Transforms puros do cardápio: busca com scoring, filtros multi-select e
// badges de disponibilidade. Nenhum estado de UI aqui — a página orquestra.

export type SearchFilterKind = 'collection' | 'product' | 'keyword'

export type SearchListOption = {
  key: string
  kind: SearchFilterKind
  value: string
  label: string
  meta: string
  count?: number
  icon: string
  imageUrl?: string
  item?: CatalogItemProjection
  section?: CatalogSection
}

// O painel de busca tem três zonas: sem busca, a lista vertical de coleções
// (navega até a seção); com busca, chips filtram ao vivo (keywords e
// coleções) e linhas de produto navegam para a PDP.
export type SearchPanelView = {
  collections: SearchListOption[]
  chips: SearchListOption[]
  products: SearchListOption[]
}

export type TileBadge = {
  label: string
  variant: 'warning' | 'outline' | 'destructive'
}

export const FILTERED_SECTION_VALUE = 'filtered'

const COLLECTION_LABEL_BY_REF: Record<string, string> = {
  featured: 'Destaques',
  fresh_from_oven: 'Acabaram de ficar prontos',
  new_arrivals: 'Novidades',
  favorites: 'Seus favoritos'
}

const PUBLIC_DYNAMIC_SECTION_SLUG_BY_REF: Record<string, string> = {
  featured: 'destaques',
  fresh_from_oven: 'acabaram-de-ficar-prontos',
  new_arrivals: 'novidades',
  favorites: 'favoritos'
}

const DYNAMIC_SECTION_REF_BY_PUBLIC_SLUG = Object.fromEntries(
  Object.entries(PUBLIC_DYNAMIC_SECTION_SLUG_BY_REF).map(([ref, slug]) => [slug, ref])
) as Record<string, string>

const SEARCH_TOKEN_ALIASES: Record<string, string[]> = {
  pao: ['paes'],
  paes: ['pao']
}

const KEYWORD_LABEL_BY_KEY: Record<string, string> = {
  cafe: 'Café',
  pao: 'Pão',
  paes: 'Pães',
  'pao doce': 'Pão doce'
}

export function searchTokens (search: string): string[] {
  return Array.from(new Set(
    normalizeSearchText(search)
      .split(/[^\p{Letter}\p{Number}]+/gu)
      .map(token => token.trim())
      .filter(token => token.length >= 2)
  ))
}

function searchTokenCandidates (token: string): string[] {
  const candidates = new Set([token, ...(SEARCH_TOKEN_ALIASES[token] || [])])
  if (token.length > 2 && !token.endsWith('s')) candidates.add(`${token}s`)
  if (token.length > 3 && token.endsWith('s')) candidates.add(token.slice(0, -1))
  if (token.length > 4 && token.endsWith('is')) candidates.add(`${token.slice(0, -2)}l`)
  if (token.length > 4 && token.endsWith('l')) candidates.add(`${token.slice(0, -1)}is`)
  if (token.length > 4 && token.endsWith('ns')) candidates.add(`${token.slice(0, -2)}m`)
  if (token.length > 3 && token.endsWith('m')) candidates.add(`${token.slice(0, -1)}ns`)
  if (token.length > 4 && token.endsWith('oes')) candidates.add(`${token.slice(0, -3)}ao`)
  if (token.length > 3 && token.endsWith('ao')) {
    candidates.add(`${token.slice(0, -2)}oes`)
    candidates.add(`${token.slice(0, -2)}aes`)
  }
  return Array.from(candidates)
}

function allSearchTokensMatchText (tokens: string[], text: string): boolean {
  if (!tokens.length) return false
  const haystackTokens = searchTokens(text)
  return tokens.every(token => searchTokenCandidates(token).some(candidate => {
    if (text.includes(candidate)) return true
    if (candidate.length >= 5) {
      const maxDistance = candidate.length >= 9 ? 2 : 1
      if (haystackTokens.some(haystackToken =>
        editDistanceWithin(candidate, haystackToken, maxDistance) || missingLettersOnly(candidate, haystackToken)
      )) return true
    }
    const folded = foldSpelling(candidate)
    if (folded.length < 5) return false
    const foldedDistance = folded.length >= 9 ? 2 : 1
    return haystackTokens.some(haystackToken => {
      const foldedToken = foldSpelling(haystackToken)
      return editDistanceWithin(folded, foldedToken, foldedDistance) || missingLettersOnly(folded, foldedToken)
    })
  }))
}

// Quem escreve como ouve ("croasant", "briox") cai na mesma grafia de quem escreve
// certo: "ch" e "sh" soam "x", "ph" soa "f", "y" soa "i" e letra dobrada vale uma.
// Texto já normalizado (minúsculo, sem acento); a ordem das trocas importa.
export function foldSpelling (word: string): string {
  return word
    .replace(/[cs]h/g, 'x')
    .replace(/ph/g, 'f')
    .replace(/y/g, 'i')
    .replace(/(.)\1+/g, '$1')
}

// Letra que faltou é o erro mais comum de quem digita no celular: "crosant" é
// "croissant" sem o "i" e um "s". Até duas letras a menos, na ordem certa, acham o
// produto; trocar letra continua no limite da distância de edição, que é o que
// segura "crocante" longe de "crosant" (beta 05/11, LOJA-12).
function missingLettersOnly (typed: string, word: string): boolean {
  if (typed.length < 6) return false
  const missing = word.length - typed.length
  if (missing < 1 || missing > 2) return false
  let cursor = 0
  for (const letter of word) {
    if (letter === typed[cursor]) cursor += 1
    if (cursor === typed.length) return true
  }
  return false
}

export function searchTextMatches (search: string, text: string): boolean {
  const needle = normalizeSearchText(search)
  if (!needle) return true
  const haystack = normalizeSearchText(text)
  if (haystack.includes(needle)) return true
  return allSearchTokensMatchText(searchTokens(needle), haystack)
}

function editDistanceWithin (left: string, right: string, maxDistance: number): boolean {
  if (Math.abs(left.length - right.length) > maxDistance) return false
  if (left === right) return true
  let previous = Array.from({ length: right.length + 1 }, (_, index) => index)
  for (let leftIndex = 1; leftIndex <= left.length; leftIndex += 1) {
    const current = [leftIndex]
    let rowMin = current[0]!
    for (let rightIndex = 1; rightIndex <= right.length; rightIndex += 1) {
      const cost = left[leftIndex - 1] === right[rightIndex - 1] ? 0 : 1
      const value = Math.min(
        previous[rightIndex]! + 1,
        current[rightIndex - 1]! + 1,
        previous[rightIndex - 1]! + cost
      )
      current[rightIndex] = value
      rowMin = Math.min(rowMin, value)
    }
    if (rowMin > maxDistance) return false
    previous = current
  }
  return previous[right.length]! <= maxDistance
}

function humanizeRefLabel (ref: string): string {
  const label = ref.replace(/[-_]+/g, ' ').trim()
  return label ? label.charAt(0).toLocaleUpperCase('pt-BR') + label.slice(1) : 'Coleção'
}

function normalizedKeywordKey (term: string): string {
  return normalizeSearchText(term).replace(/[-_]+/g, ' ').replace(/\s+/g, ' ').trim()
}

export function keywordDisplayLabel (term: string): string {
  const normalized = normalizedKeywordKey(term)
  return KEYWORD_LABEL_BY_KEY[normalized] || term.replace(/[-_]+/g, ' ').replace(/\s+/g, ' ').trim()
}

export function collectionDisplayLabel (section: Pick<CatalogSection, 'ref' | 'label' | 'dynamic_ref'>): string {
  const label = section.label.trim()
  if (label) return label
  return COLLECTION_LABEL_BY_REF[section.dynamic_ref || section.ref] || humanizeRefLabel(section.ref)
}

function publicRouteSlug (value: string): string {
  return normalizeSearchText(value)
    .replace(/['’]/g, '')
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
}

export function sectionPublicSlug (section: Pick<CatalogSection, 'ref' | 'label' | 'dynamic_ref' | 'is_dynamic'>): string {
  const internalRef = section.dynamic_ref || section.ref
  if (section.is_dynamic && PUBLIC_DYNAMIC_SECTION_SLUG_BY_REF[internalRef]) {
    return PUBLIC_DYNAMIC_SECTION_SLUG_BY_REF[internalRef]
  }
  return section.ref || publicRouteSlug(collectionDisplayLabel(section))
}

export function resolveSectionRefFromParam (
  raw: string,
  sections: ReadonlyArray<Pick<CatalogSection, 'ref' | 'label' | 'dynamic_ref' | 'is_dynamic'>>
): string {
  const wanted = publicRouteSlug(raw)
  if (!wanted) return ''
  for (const section of sections) {
    const candidates = [
      section.ref,
      section.dynamic_ref || '',
      sectionPublicSlug(section),
      collectionDisplayLabel(section)
    ].map(publicRouteSlug).filter(Boolean)
    if (candidates.includes(wanted)) return section.ref
  }
  return raw
}

export function dynamicCollectionPublicSlug (raw: string): string | null {
  const value = String(raw || '').trim()
  const normalized = publicRouteSlug(value)
  const ref = PUBLIC_DYNAMIC_SECTION_SLUG_BY_REF[value]
    ? value
    : DYNAMIC_SECTION_REF_BY_PUBLIC_SLUG[normalized]
  if (!ref) return null
  return PUBLIC_DYNAMIC_SECTION_SLUG_BY_REF[ref]!
}

export function dynamicCollectionMenuTarget (raw: string): string | null {
  const slug = dynamicCollectionPublicSlug(raw)
  return slug ? `/menu?secao=${encodeURIComponent(slug)}` : null
}

export function collectionTargetForSearchOption (option: SearchListOption): string {
  const section = option.section
  if (section && !section.is_dynamic) {
    return `/colecao/${encodeURIComponent(section.ref)}`
  }
  const publicSlug = section
    ? sectionPublicSlug(section)
    : PUBLIC_DYNAMIC_SECTION_SLUG_BY_REF[option.value] || publicRouteSlug(option.label || option.value)
  return `/menu?secao=${encodeURIComponent(publicSlug)}`
}

// Badge só quando informa: disponível é o estado default e não ganha selo.
// Aceita qualquer projeção com estado de disponibilidade (item de catálogo, PDP).
// `unavailable` tem UM rótulo só (AVAILABILITY-PLAN §2): esgotado, pausado pela
// casa e fora do canal chegam ao cliente iguais — o motivo é assunto do operador.
//
// O item que espera fornada (`planned_ok`) diz QUANDO fica pronto, pela promessa
// do servidor (WP-L02): "Fica pronto amanhã", "Fica pronto hoje às 15h". O
// rótulo antigo ("Lista de espera") só sobra quando a promessa não veio.
export function tileBadge (
  item: Pick<CatalogItemProjection, 'availability' | 'availability_label'> & Partial<Pick<CatalogItemProjection, 'promise'>>
): TileBadge | null {
  if (item.availability === 'low_stock') return { label: item.availability_label, variant: 'warning' }
  if (item.availability === 'planned_ok') {
    return { label: promiseBadgeLabel(item.promise) || item.availability_label, variant: 'outline' }
  }
  if (item.availability === 'unavailable') return { label: item.availability_label, variant: 'destructive' }
  const label = item.availability === 'available' ? promiseBadgeLabel(item.promise) : ''
  return label ? { label, variant: 'outline' } : null
}

// Na página do produto a promiseLine já diz a hora: o selo do disponível repetiria.
export function productPageBadge (item: Parameters<typeof tileBadge>[0]): TileBadge | null {
  return item.availability === 'available' ? null : tileBadge(item)
}

export function uniqueItemsBySku (items: ReadonlyArray<CatalogItemProjection>): CatalogItemProjection[] {
  const seen = new Set<string>()
  return items.filter(item => {
    if (seen.has(item.sku)) return false
    seen.add(item.sku)
    return true
  })
}

// A API manda cada card uma vez só, em `items`, e a seção só com os SKUs dela
// (na ordem da seção). Aqui a seção volta a ter os cards, resolvidos pelo índice
// de `items`: mesma ordem, mesmo objeto de card (mesmo preço, disponibilidade e
// selos), em todas as seções onde o SKU aparece. É a ÚNICA porta de leitura das
// seções nas telas. Todo SKU de seção tem card em `items` por construção do BE
// (teste de contrato lá); um SKU sem card não vira card vazio, sai da seção.
export function resolveCatalogSections (
  catalog: Pick<CatalogProjection, 'items' | 'sections'> | null | undefined
): CatalogSection[] {
  if (!catalog) return []
  const itemBySku = new Map<string, CatalogItemProjection>()
  for (const item of catalog.items || []) {
    if (!itemBySku.has(item.sku)) itemBySku.set(item.sku, item)
  }
  return (catalog.sections || []).map(({ skus, ...section }) => ({
    ...section,
    items: (skus || [])
      .map(sku => itemBySku.get(sku))
      .filter((item): item is CatalogItemProjection => !!item)
  }))
}

export function buildSectionsBySku (sections: ReadonlyArray<CatalogSection>): Map<string, CatalogSection[]> {
  const map = new Map<string, CatalogSection[]>()
  for (const section of sections) {
    for (const item of section.items) {
      const memberships = map.get(item.sku) || []
      memberships.push(section)
      map.set(item.sku, memberships)
    }
  }
  return map
}

export function primarySectionBySku (sectionsBySku: Map<string, CatalogSection[]>): Map<string, CatalogSection> {
  const map = new Map<string, CatalogSection>()
  for (const [sku, memberships] of sectionsBySku.entries()) {
    const firstStaticSection = memberships.find(section => !section.is_dynamic)
    const primary = firstStaticSection || memberships[0]
    if (primary) map.set(sku, primary)
  }
  return map
}

export function matchesItem (item: CatalogItemProjection, section: CatalogSection | undefined, search: string): boolean {
  return searchTextMatches(search, [
    item.name,
    item.short_description,
    item.category,
    section ? collectionDisplayLabel(section) : '',
    (item.tags || []).join(' '),
    (item.search_terms || []).join(' '),
    (item.allergens || []).join(' '),
    (item.dietary_info || []).join(' ')
  ].join(' '))
}

export function matchesProductAcrossCatalog (
  item: CatalogItemProjection,
  search: string,
  sectionsBySku: Map<string, CatalogSection[]>
): boolean {
  return searchTextMatches(search, [
    item.name,
    item.short_description,
    item.category,
    ...((sectionsBySku.get(item.sku) || []).flatMap(section => [collectionDisplayLabel(section), section.description, section.ref])),
    (item.tags || []).join(' '),
    (item.search_terms || []).join(' '),
    (item.allergens || []).join(' '),
    (item.dietary_info || []).join(' ')
  ].join(' '))
}

export function collectionSearchScore (section: CatalogSection, search: string): number {
  const displayLabel = collectionDisplayLabel(section)
  const label = normalizeSearchText(displayLabel)
  const haystack = normalizeSearchText([displayLabel, section.description, section.ref].join(' '))
  if (label === search) return 0
  if (label.startsWith(search)) return 1
  if (label.includes(search)) return 2
  if (haystack.includes(search)) return 3
  if (allSearchTokensMatchText(searchTokens(search), haystack)) return 4
  return Number.POSITIVE_INFINITY
}

export function productSearchScore (
  item: CatalogItemProjection,
  search: string,
  sectionsBySku: Map<string, CatalogSection[]>
): number {
  const name = normalizeSearchText(item.name)
  const directTerms = normalizeSearchText([
    item.name,
    (item.tags || []).join(' '),
    (item.search_terms || []).join(' ')
  ].join(' '))
  const tokens = searchTokens(search)
  if (name === search) return 0
  if (name.startsWith(search)) return 1
  if (name.includes(search)) return 2
  if (directTerms.includes(search)) return 3
  if (allSearchTokensMatchText(tokens, directTerms)) return 4
  if (matchesProductAcrossCatalog(item, search, sectionsBySku)) return 5
  return Number.POSITIVE_INFINITY
}

export function keywordLabelsForItem (item: CatalogItemProjection): string[] {
  const itemName = normalizedKeywordKey(item.name)
  const itemCategory = normalizedKeywordKey(item.category || '')
  const labels: string[] = []
  const seen = new Set<string>()
  for (const rawTerm of [
    ...(item.tags || []),
    ...(item.search_terms || []),
    ...(item.allergens || []),
    ...(item.dietary_info || [])
  ]) {
    const term = rawTerm.trim()
    const normalized = normalizedKeywordKey(term)
    if (!normalized || normalized === itemName || normalized === itemCategory) continue
    if (term.length > 32 || /[,.]/.test(term)) continue
    // SKUs vazam pelos search_terms; código de produto não é chip de keyword.
    if (/^[A-Z0-9_-]+$/.test(term) && /[A-Z]/.test(term)) continue
    if (normalized.split(/\s+/).length > 3) continue
    const label = keywordDisplayLabel(term)
    const labelKey = normalizedKeywordKey(label)
    if (seen.has(labelKey)) continue
    seen.add(labelKey)
    labels.push(label)
  }
  return labels
}

export function filterKey (kind: SearchFilterKind, value: string): string {
  return `${kind}:${value}`
}

export function parseFilterKey (key: string): { kind: SearchFilterKind, value: string } | null {
  const [kind, ...rest] = key.split(':')
  if (!kind || !['collection', 'product', 'keyword'].includes(kind) || !rest.length) return null
  return { kind: kind as SearchFilterKind, value: rest.join(':') }
}

export function itemMatchesFilter (
  item: CatalogItemProjection,
  section: CatalogSection | undefined,
  key: string,
  sectionsBySku: Map<string, CatalogSection[]>
): boolean {
  const parsed = parseFilterKey(key)
  if (!parsed) return false
  if (parsed.kind === 'product') return item.sku === parsed.value
  if (parsed.kind === 'collection') return section?.ref === parsed.value
  return matchesProductAcrossCatalog(item, normalizeSearchText(parsed.value), sectionsBySku)
}

export function itemMatchesAnyFilter (
  item: CatalogItemProjection,
  section: CatalogSection | undefined,
  keys: string[],
  sectionsBySku: Map<string, CatalogSection[]>
): boolean {
  if (!keys.length) return true
  return keys.some(key => itemMatchesFilter(item, section, key, sectionsBySku))
}

export function itemPassesMenuFilters (
  item: CatalogItemProjection,
  section: CatalogSection | undefined,
  search: string,
  appliedFilterKeys: string[],
  sectionsBySku: Map<string, CatalogSection[]>
): boolean {
  if (search && !matchesItem(item, section, search)) return false
  if (appliedFilterKeys.length && !itemMatchesAnyFilter(item, section, appliedFilterKeys, sectionsBySku)) return false
  return true
}

// Em busca/filtro as seções estáticas vêm antes das dinâmicas e cada SKU
// aparece uma vez só (a primeira seção que o contém fica com ele).
export function orderedSections (
  sections: ReadonlyArray<CatalogSection>,
  searchOrFilterMode: boolean
): CatalogSection[] {
  if (!searchOrFilterMode) return [...sections]
  const staticSections = sections.filter(section => !section.is_dynamic)
  const dynamicSections = sections.filter(section => section.is_dynamic)
  return [...staticSections, ...dynamicSections]
}

export function filteredSections (
  sections: ReadonlyArray<CatalogSection>,
  search: string,
  appliedFilterKeys: string[],
  sectionsBySku: Map<string, CatalogSection[]>
): CatalogSection[] {
  const searchOrFilterMode = Boolean(search || appliedFilterKeys.length)
  const seenSkus = new Set<string>()
  return orderedSections(sections, searchOrFilterMode)
    .map(section => ({
      ...section,
      items: section.items.filter(item => {
        if (!itemPassesMenuFilters(item, section, search, appliedFilterKeys, sectionsBySku)) return false
        if (!searchOrFilterMode) return true
        if (seenSkus.has(item.sku)) return false
        seenSkus.add(item.sku)
        return true
      })
    }))
    .filter(section => section.items.length)
}

export function collectionSearchOptions (
  sections: ReadonlyArray<CatalogSection>,
  search: string
): SearchListOption[] {
  if (!search) return []
  return sections
    .map(section => ({ section, score: collectionSearchScore(section, search) }))
    .filter(result => result.score < Number.POSITIVE_INFINITY)
    .sort((a, b) => a.score - b.score || collectionDisplayLabel(a.section).localeCompare(collectionDisplayLabel(b.section)))
    .map(result => {
      const count = uniqueItemsBySku([...result.section.items]).length
      const label = collectionDisplayLabel(result.section)
      return {
        key: filterKey('collection', result.section.ref),
        kind: 'collection' as const,
        value: result.section.ref,
        label,
        meta: formatCount(count, 'item', 'itens'),
        count,
        icon: 'lucide:rows-3',
        section: result.section
      }
    })
    .slice(0, 12)
}

export function productSearchOptions (
  items: ReadonlyArray<CatalogItemProjection>,
  search: string,
  sectionBySku: Map<string, CatalogSection>,
  sectionsBySku: Map<string, CatalogSection[]>
): SearchListOption[] {
  if (!search) return []
  return items
    .map(item => ({
      item,
      section: sectionBySku.get(item.sku),
      score: productSearchScore(item, search, sectionsBySku)
    }))
    .filter(result => result.score < Number.POSITIVE_INFINITY)
    .sort((a, b) => a.score - b.score || a.item.name.localeCompare(b.item.name))
    .map(result => ({
      key: filterKey('product', result.item.sku),
      kind: 'product' as const,
      value: result.item.sku,
      label: result.item.name,
      meta: quotePriceDisplay(result.item.quote),
      icon: 'lucide:utensils',
      imageUrl: result.item.image_url || undefined,
      item: result.item,
      section: result.section
    }))
    .slice(0, 12)
}

// O filtro de palavra-chave é uma AÇÃO de busca, e diz isso: "Buscar por “folhado”".
// Com o nome solto, "folhado" ficava ao lado da coleção "Folhados", os dois com a mesma
// contagem e levando a lugares diferentes (#3253). A coleção mantém o nome do cadastro.
export function keywordSearchActionLabel (keyword: string): string {
  return `Buscar por “${keyword}”`
}

// O ícone da coleção é o do cadastro (`metadata.icon`, nome Lucide sem prefixo, o mesmo
// do card de produto sem foto); sem ícone no cadastro, o padrão da lista (#3253).
export function collectionListIcon (section: Pick<CatalogSection, 'icon'>): string {
  const icon = (section.icon || '').trim()
  return icon ? `lucide:${icon}` : 'lucide:rows-3'
}

export function keywordSearchOptions (
  items: ReadonlyArray<CatalogItemProjection>,
  search: string,
  sectionBySku: Map<string, CatalogSection>,
  sectionsBySku: Map<string, CatalogSection[]>
): SearchListOption[] {
  if (!search) return []
  const options = new Map<string, SearchListOption & { skus: Set<string> }>()
  for (const item of items) {
    const section = sectionBySku.get(item.sku)
    for (const keyword of keywordLabelsForItem(item)) {
      const normalized = normalizeSearchText(keyword)
      if (!normalized || !searchTextMatches(search, normalized)) continue
      const key = filterKey('keyword', keyword)
      if (!options.has(key)) {
        options.set(key, {
          key,
          kind: 'keyword',
          value: keyword,
          label: keywordSearchActionLabel(keyword),
          meta: '0 itens',
          icon: 'lucide:tag',
          section,
          skus: new Set()
        })
      }
      options.get(key)?.skus.add(item.sku)
    }
  }
  return Array.from(options.values())
    .map(option => {
      const count = items.filter(item => matchesProductAcrossCatalog(item, normalizeSearchText(option.value), sectionsBySku)).length
      return { ...option, count, meta: formatCount(count, 'item', 'itens') }
    })
    .sort((a, b) => (b.count || 0) - (a.count || 0) || a.label.localeCompare(b.label))
    .map(({ skus: _skus, ...option }) => option)
    .slice(0, 8)
}

export function searchPanelView (input: {
  sections: ReadonlyArray<CatalogSection>
  items: ReadonlyArray<CatalogItemProjection>
  search: string
  favoriteRef: string
  sectionBySku: Map<string, CatalogSection>
  sectionsBySku: Map<string, CatalogSection[]>
}): SearchPanelView {
  const { sections, items, search, favoriteRef, sectionBySku, sectionsBySku } = input
  if (!search) {
    return {
      collections: sections.map(section => {
        const count = uniqueItemsBySku([...section.items]).length
        const label = collectionDisplayLabel(section)
        return {
          key: filterKey('collection', section.ref),
          kind: 'collection' as const,
          value: section.ref,
          label,
          meta: formatCount(count, 'item', 'itens'),
          count,
          icon: !!favoriteRef && [section.ref, section.category?.ref, section.dynamic_ref].includes(favoriteRef) ? 'lucide:heart' : collectionListIcon(section),
          section
        }
      }),
      chips: [],
      products: []
    }
  }

  const keywords = keywordSearchOptions(items, search, sectionBySku, sectionsBySku)
  const collections = collectionSearchOptions(sections, search)
  return {
    collections: [],
    chips: [...keywords, ...collections].slice(0, 10),
    products: productSearchOptions(items, search, sectionBySku, sectionsBySku)
  }
}

// ── Cartão de escolha ──────────────────────────────────────────────────────
// Itens com o mesmo `choice_group` (dado do Admin, ex.: "Chás da casa") viram UM
// cartão no cardápio, que abre a escolha entre eles. Nada aqui conhece "chá": o
// grupo é o nome que veio do servidor. Cada opção segue sendo o card do próprio
// SKU (preço, disponibilidade, sacola); o cartão só resume.

export type ChoiceGroupCard = {
  name: string
  options: CatalogItemProjection[]
  // "R$ 14,00" quando todas custam o mesmo; "a partir de R$ 14,00" quando não.
  // Vazio enquanto o preço não chegou (quadro estrutural do continuum).
  priceLabel: string
  // "Indisponível" só quando NENHUMA opção pode ser pedida.
  allUnavailable: boolean
  summary: string
  // A foto do cartão é a da primeira opção disponível que tem foto.
  cover: CatalogItemProjection
  // O que se escolhe ("Sabor"), escrito no Admin. '' = a folha abre sem título
  // da escolha, como sempre.
  choiceLabel: string
}

export type MenuEntry =
  | { kind: 'item', key: string, item: CatalogItemProjection }
  | { kind: 'group', key: string, group: ChoiceGroupCard }

function choiceGroupName (item: Pick<CatalogItemProjection, 'choice_group'>): string {
  return (item.choice_group || '').trim()
}

// Grupo com uma opção só não é escolha: o item aparece sozinho.
export function choiceGroupsByName (
  items: ReadonlyArray<CatalogItemProjection>
): Map<string, CatalogItemProjection[]> {
  const groups = new Map<string, CatalogItemProjection[]>()
  for (const item of uniqueItemsBySku(items)) {
    const name = choiceGroupName(item)
    if (!name) continue
    const members = groups.get(name) || []
    members.push(item)
    groups.set(name, members)
  }
  for (const [name, members] of groups) {
    if (members.length < 2) groups.delete(name)
  }
  return groups
}

export function choiceGroupCard (name: string, options: CatalogItemProjection[]): ChoiceGroupCard {
  const orderable = options.filter(option => option.availability !== 'unavailable')
  const priced = options.filter(option => option.quote.final_unit_price_q > 0)
  let priceLabel = ''
  if (priced.length) {
    const cheapest = priced.reduce((min, option) => option.quote.final_unit_price_q < min.quote.final_unit_price_q ? option : min)
    const samePrice = priced.every(option => option.quote.final_unit_price_q === cheapest.quote.final_unit_price_q)
    const display = quotePriceDisplay(cheapest.quote)
    priceLabel = samePrice ? display : `a partir de ${display}`
  }
  const cover = orderable.find(option => option.image_url)
    || options.find(option => option.image_url)
    || orderable[0]
    || options[0]!
  const choiceLabel = options
    .map(option => (option.choice_group_label || '').trim())
    .find(label => label) || ''
  return {
    name,
    options,
    priceLabel,
    choiceLabel,
    allUnavailable: orderable.length === 0,
    summary: `${formatCount(options.length, 'opção', 'opções')}: ${options.map(option => option.name).join(', ')}`,
    cover
  }
}

// O cartão entra no lugar do PRIMEIRO membro do grupo na seção, e os outros
// membros da seção saem dela. As opções do cartão são o grupo inteiro do
// cardápio (`groups`), não só os da seção: o cartão abre a mesma escolha em
// qualquer seção onde aparece.
export function sectionEntries (
  sectionItems: ReadonlyArray<CatalogItemProjection>,
  groups: Map<string, CatalogItemProjection[]>
): MenuEntry[] {
  const entries: MenuEntry[] = []
  const placed = new Set<string>()
  for (const item of sectionItems) {
    const name = choiceGroupName(item)
    const members = name ? groups.get(name) : undefined
    if (!members) {
      entries.push({ kind: 'item', key: `item:${item.sku}`, item })
      continue
    }
    if (placed.has(name)) continue
    placed.add(name)
    entries.push({ kind: 'group', key: `group:${name}`, group: choiceGroupCard(name, members) })
  }
  return entries
}

// ── Mostrar só disponíveis ─────────────────────────────────────────────────
// Escolha de EXIBIÇÃO, não de disponibilidade: o item indisponível continua no
// catálogo e na PDP (com o "Me avise"); a chave só tira o card do cardápio. A
// casa decide o padrão no Admin (`public_config.hide_unavailable_by_default`) e
// o cliente pode virar a chave; a escolha dele, quando existe, vence o padrão.

export const AVAILABLE_ONLY_STORAGE_KEY = 'shop.menu.availableOnly'

export function isOrderableNow (item: Pick<CatalogItemProjection, 'availability'>): boolean {
  return item.availability !== 'unavailable'
}

// O valor guardado no navegador: 'on' / 'off'. Qualquer outra coisa (vazio,
// lixo, storage bloqueado) é "o cliente não escolheu", e vale o padrão da casa.
export function parseAvailableOnlyChoice (raw: unknown): boolean | null {
  if (raw === 'on') return true
  if (raw === 'off') return false
  return null
}

export function resolveAvailableOnly (choice: boolean | null, houseDefault: boolean | null | undefined): boolean {
  return choice ?? Boolean(houseDefault)
}

// Os itens sem os indisponíveis (para os cartões de escolha e a coleção).
export function orderableItems (items: ReadonlyArray<CatalogItemProjection>): CatalogItemProjection[] {
  return items.filter(isOrderableNow)
}

// As seções sem os indisponíveis; seção que fica vazia sai do cardápio.
export function availableOnlySections (sections: ReadonlyArray<CatalogSection>): CatalogSection[] {
  return sections
    .map(section => ({ ...section, items: orderableItems(section.items) }))
    .filter(section => section.items.length > 0)
}

// Quantos SKUs DIFERENTES a chave tira da tela (um SKU em duas seções conta um).
export function hiddenUnavailableCount (items: ReadonlyArray<CatalogItemProjection>): number {
  const hidden = new Set<string>()
  for (const item of items) if (!isOrderableNow(item)) hidden.add(item.sku)
  return hidden.size
}

// A linha de apoio da chave. Para o cliente a frase é só "não está disponível agora": nunca
// esgotado, pausado ou fora do canal. Ligada com zero, o zero se explica.
export function availableOnlyHint (on: boolean, hiddenCount: number): string {
  if (!on) return 'Esconde o que não dá para pedir agora.'
  if (!hiddenCount) return 'Tudo o que está no cardápio pode ser pedido agora.'
  return hiddenCount === 1
    ? '1 item que não está disponível agora está escondido.'
    : `${hiddenCount} itens que não estão disponíveis agora estão escondidos.`
}

// ── Só compatível com minhas preferências ──────────────────────────────────
// Falta de informação não é compatibilidade (#5851): só passa o item sem aviso E com a
// lista de alérgenos conferida. O que não tem lista sai da tela, contado, e volta por um
// gesto do cliente, marcado no próprio card.
// Quem marcou Vegetariano ou Vegano depende também da dieta dos ingredientes: sem ela, falta informação (#5861).
// Sem as restrições lidas (falha), nenhum item passa por compatível nem por conflito: falta informação (#5957).
// "Pode conter" (contato na produção, não ingrediente) também não é compatível: sai com o
// próprio motivo e o próprio gesto.
export type DietaryFit = 'compatible' | 'conflict' | 'mayContain' | 'uninformed'

export function dietaryFit (item: Pick<CatalogItemProjection, 'dietary_warnings' | 'dietary_may_contain' | 'dietary_unknown' | 'dietary_unread' | 'allergens_status'>): DietaryFit {
  if (item.dietary_unread) return 'uninformed'
  if (item.dietary_may_contain?.length) return 'mayContain'
  if (item.dietary_warnings?.length) return 'conflict'
  return item.allergens_status === 'informed' && !item.dietary_unknown ? 'compatible' : 'uninformed'
}

const MISSING_MARKS = { diet: 'Dieta não informada', partial: 'Lista de alérgenos incompleta', allergens: 'Alérgenos não informados' }

export function compatibleItems (
  items: ReadonlyArray<CatalogItemProjection>,
  showUninformed = false,
  showMayContain = false
): CatalogItemProjection[] {
  return items.flatMap(item => {
    const fit = dietaryFit(item)
    if (fit === 'compatible') return [item]
    if (fit === 'conflict' || !(fit === 'mayContain' ? showMayContain : showUninformed)) return []
    const marks = item.dietary_unknown ? [MISSING_MARKS.diet] : []
    if (item.allergens_status !== 'informed') {
      marks.push(item.allergens_status === 'partial' ? MISSING_MARKS.partial : MISSING_MARKS.allergens)
    }
    return [marks.length ? { ...item, dietary_warnings: [...item.dietary_warnings, ...marks] } : item]
  })
}

// Os avisos do cartão de escolha: o que vale para todas as opções. A falta de informação de uma opção só, ou
// diferente em cada uma, também se diz no cartão; qual falta em qual opção está na folha.
export function choiceGroupWarnings (options: ReadonlyArray<Pick<CatalogItemProjection, 'dietary_warnings'>>): string[] {
  const missing = Object.values(MISSING_MARKS)
  const [first, ...others] = options.map(option => option.dietary_warnings || [])
  const shared = (first || []).filter(warning => others.every(warnings => warnings.includes(warning)))
  const someMissing = options.some(option => (option.dietary_warnings || []).some(warning => missing.includes(warning)))
  return someMissing && !shared.some(warning => missing.includes(warning)) ? [...shared, 'Há opção sem informação completa'] : shared
}

// Quantos SKUs DIFERENTES saem por conflito, por contato e por falta de informação.
export function dietaryCounts (items: ReadonlyArray<CatalogItemProjection>): Record<DietaryFit, number> {
  const counts = { compatible: 0, conflict: 0, mayContain: 0, uninformed: 0 }
  for (const item of uniqueItemsBySku(items)) counts[dietaryFit(item)] += 1
  return counts
}

// "leite ou soja": o que os itens do contato podem conter, para dizer no motivo e no gesto.
export function mayContainNames (items: ReadonlyArray<CatalogItemProjection>): string {
  const names = new Set(items.flatMap(item => item.dietary_may_contain || []))
  return new Intl.ListFormat('pt-BR', { type: 'disjunction' }).format(names)
}

// Do que falta informação nos itens que saem por isso: a dieta só entra quando o cliente depende dela.
export function uninformedWhat (items: ReadonlyArray<CatalogItemProjection>): string {
  return items.some(item => item.dietary_unknown && dietaryFit(item) === 'uninformed') ? 'alérgenos ou dieta' : 'alérgenos'
}

export function dietaryFilterHint (
  on: boolean,
  counts: Omit<Record<DietaryFit, number>, 'compatible'>,
  showUninformed: boolean,
  showMayContain = false,
  mayContainWhat = '',
  missing = 'alérgenos',
  unread = false
): string {
  if (unread) {
    return on && !showUninformed
      ? 'Não conseguimos ler suas restrições agora, então nenhum item aparece como compatível. Atualize a página para tentar de novo.'
      : 'Não conseguimos ler suas restrições agora. Confira os ingredientes de cada item antes de pedir ou atualize a página.'
  }
  if (!on) return `Esconder itens que conflitam com suas restrições ou estão sem ${missing} conferidos. Ver quais em Conta › Preferências.`
  const { conflict, mayContain, uninformed } = counts
  if (!conflict && !mayContain && !uninformed) return 'Nenhum item desta lista conflita com suas restrições.'
  const lines: string[] = []
  if (conflict) {
    lines.push(conflict === 1
      ? '1 item escondido por conflitar com suas restrições.'
      : `${conflict} itens escondidos por conflitarem com suas restrições.`)
  }
  if (mayContain) {
    const verb = mayContain === 1 ? 'pode conter' : 'podem conter'
    lines.push(showMayContain
      ? `${formatCount(mayContain, 'item', 'itens')} que ${verb} ${mayContainWhat} ${mayContain === 1 ? 'aparece marcado' : 'aparecem marcados'}.`
      : `${formatCount(mayContain, 'item escondido', 'itens escondidos')} porque ${verb} ${mayContainWhat}.`)
  }
  if (uninformed && showUninformed) {
    lines.push(uninformed === 1
      ? `1 item sem informação completa de ${missing} aparece marcado. Pergunte à equipe antes de pedir.`
      : `${uninformed} itens sem informação completa de ${missing} aparecem marcados. Pergunte à equipe antes de pedir.`)
  } else if (uninformed) {
    lines.push(`${formatCount(uninformed, 'item escondido', 'itens escondidos')} por falta de informação completa de ${missing}.`)
  }
  return lines.join(' ')
}
