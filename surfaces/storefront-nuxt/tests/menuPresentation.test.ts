import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import {
  buildSectionsBySku,
  choiceGroupCard,
  choiceGroupsByName,
  collectionDisplayLabel,
  collectionListIcon,
  collectionTargetForSearchOption,
  collectionSearchOptions,
  dynamicCollectionMenuTarget,
  dynamicCollectionPublicSlug,
  filteredSections,
  filterKey,
  itemMatchesAnyFilter,
  keywordDisplayLabel,
  keywordSearchActionLabel,
  keywordSearchOptions,
  orderedSections,
  parseFilterKey,
  primarySectionBySku,
  productSearchOptions,
  resolveCatalogSections,
  resolveSectionRefFromParam,
  searchPanelView,
  searchTextMatches,
  searchTokens,
  sectionEntries,
  sectionPublicSlug,
  productPageBadge,
  tileBadge,
  uniqueItemsBySku
} from '~/presentation/menu'
import type { CatalogItemProjection, CatalogSection, CatalogSectionProjection } from '~/types/shopman'

function item (overrides: Partial<CatalogItemProjection> = {}): CatalogItemProjection {
  return {
    sku: 'PAO-001',
    slug: 'pao-frances',
    name: 'Pão Francês',
    short_description: 'Crocante por fora.',
    image_url: null,
    category: 'Rústicos',
    tags: [],
    search_terms: [],
    quote: { qty: '1', listing_ref: 'web', list_unit_price_q: 150, list_line_total_q: 150, final_unit_price_q: 150, final_line_total_q: 150, adjustments: [] },
    unit_weight_label: null,
    availability: 'available',
    availability_label: 'Disponível',
    can_add_to_cart: true,
    dietary_info: [],
    is_new: false,
    is_featured: false,
    qty_in_cart: 0,
    available_qty: null,
    allergens: [],
    category_color: null,
    category_icon: null,
    ...overrides
  }
}

function section (overrides: Partial<CatalogSection> = {}): CatalogSection {
  return {
    ref: 'rusticos',
    label: 'Rústicos',
    icon: '',
    description: 'Pães de fermentação longa',
    is_dynamic: false,
    dynamic_ref: null,
    category: null,
    items: [item()],
    ...overrides
  }
}

const croissant = item({ sku: 'CROIS-001', name: 'Croissant', category: 'Folhados', tags: ['manteiga'], search_terms: ['café da manhã'] })
const brigadeiro = item({ sku: 'BRIG-001', name: 'Brigadeiro', category: 'Doces', tags: ['chocolate'] })

const sections = [
  section(),
  section({ ref: 'folhados', label: 'Folhados', description: 'Massa folhada', items: [croissant] }),
  section({ ref: 'featured', label: 'Destaques', description: '', is_dynamic: true, dynamic_ref: 'featured', items: [croissant, brigadeiro] }),
  section({ ref: 'doces', label: 'Doces', description: '', items: [brigadeiro] })
]
const allItems = uniqueItemsBySku(sections.flatMap(s => s.items))
const sectionsBySku = buildSectionsBySku(sections)
const sectionBySku = primarySectionBySku(sectionsBySku)

describe('menu presentation — resolveCatalogSections', () => {
  // A API manda o card uma vez só, em `items`; a seção traz só os SKUs dela.
  function wire (section: CatalogSection): CatalogSectionProjection {
    const { items, ...meta } = section
    return { ...meta, skus: items.map(entry => entry.sku) }
  }

  it('devolve as mesmas seções que o payload antigo, com os mesmos cards e na mesma ordem', () => {
    const resolved = resolveCatalogSections({ items: allItems, sections: sections.map(wire) })
    expect(resolved).toEqual(sections)
    // O card é o MESMO objeto de `items` em toda seção onde o SKU aparece: preço,
    // disponibilidade e selos não podem divergir entre a seção e a busca.
    const croissantInFolhados = resolved.find(s => s.ref === 'folhados')?.items[0]
    const croissantInFeatured = resolved.find(s => s.ref === 'featured')?.items[0]
    expect(croissantInFolhados).toBe(croissantInFeatured)
    expect(croissantInFolhados).toBe(allItems.find(entry => entry.sku === 'CROIS-001'))
  })

  it('preserva a ordem da seção, que não é a ordem de items', () => {
    const resolved = resolveCatalogSections({
      items: [croissant, brigadeiro],
      sections: [wire(section({ ref: 'featured', is_dynamic: true, items: [brigadeiro, croissant] }))]
    })
    expect(resolved[0]?.items.map(entry => entry.sku)).toEqual(['BRIG-001', 'CROIS-001'])
  })

  it('não inventa card para SKU que não está em items, nem deixa skus na seção resolvida', () => {
    const resolved = resolveCatalogSections({
      items: [croissant],
      sections: [{ ...wire(section({ items: [croissant] })), skus: ['CROIS-001', 'FANTASMA'] }]
    })
    expect(resolved[0]?.items).toEqual([croissant])
    expect(resolved[0]).not.toHaveProperty('skus')
  })

  it('com SKU repetido em items (produto em duas coleções), usa o primeiro card', () => {
    const first = item({ sku: 'MELON', name: 'Melon' })
    const repeated = item({ sku: 'MELON', name: 'Melon' })
    const resolved = resolveCatalogSections({
      items: [first, repeated],
      sections: [wire(section({ items: [repeated] }))]
    })
    expect(resolved[0]?.items[0]).toBe(first)
  })

  it('sem catálogo não há seção', () => {
    expect(resolveCatalogSections(null)).toEqual([])
    expect(resolveCatalogSections(undefined)).toEqual([])
  })
})

describe('menu presentation — tileBadge', () => {
  it('omits the badge for plainly available items', () => {
    expect(tileBadge(item())).toBeNull()
  })

  it('diz a hora do item disponível com promessa de fornada de hoje', () => {
    const later = item({
      availability: 'available',
      promise: { kind: 'batch', date: '2026-11-17', ready_at: '15:00', day_label: 'hoje', text: 'Disponível a partir das 15h' }
    })
    expect(tileBadge(later)).toEqual({ label: 'Disponível a partir das 15h', variant: 'outline' })
  })

  it('diz o dia do item disponível com promessa de fornada de amanhã', () => {
    const tomorrow = item({
      availability: 'available',
      promise: { kind: 'batch', date: '2026-11-18', ready_at: '15:00', day_label: 'amanhã, quarta', text: 'Disponível amanhã, quarta, a partir das 15h' }
    })
    expect(tileBadge(tomorrow)).toEqual({ label: 'Disponível amanhã', variant: 'outline' })
  })

  it('diz o dia do item disponível com promessa preorder de amanhã', () => {
    const preorder = item({
      availability: 'available',
      promise: { kind: 'preorder', date: '2026-11-18', ready_at: '07:00', day_label: 'amanhã, quarta', text: 'Disponível amanhã, quarta, a partir das 7h' }
    })
    expect(tileBadge(preorder)).toEqual({ label: 'Disponível amanhã', variant: 'outline' })
  })

  it('não anuncia o item pronto nem o item sem promessa', () => {
    const ready = item({
      availability: 'available',
      promise: { kind: 'ready', date: '2026-11-17', ready_at: null, day_label: 'hoje', text: 'Disponível agora' }
    })
    expect(tileBadge(ready)).toBeNull()
    expect(tileBadge(item({ availability: 'available' }))).toBeNull()
  })

  it('keeps server copy for meaningful states', () => {
    expect(tileBadge(item({ availability: 'low_stock', availability_label: 'Últimas 3 unidades' })))
      .toEqual({ label: 'Últimas 3 unidades', variant: 'warning' })
    expect(tileBadge(item({ availability: 'planned_ok', availability_label: 'Encomenda para amanhã' })))
      .toEqual({ label: 'Encomenda para amanhã', variant: 'outline' })
    expect(tileBadge(item({ availability: 'unavailable', availability_label: 'Esgotado' })))
      .toEqual({ label: 'Esgotado', variant: 'destructive' })
  })

  it('troca "Lista de espera" pela promessa de quando (WP-L02)', () => {
    const tomorrow = item({
      availability: 'planned_ok',
      availability_label: 'Lista de espera',
      promise: { kind: 'batch', date: '2026-11-18', ready_at: '15:00', day_label: 'amanhã, quarta', text: 'Disponível amanhã, quarta, a partir das 15h' }
    })
    expect(tileBadge(tomorrow)).toEqual({ label: 'Disponível amanhã', variant: 'outline' })
    const later = item({
      availability: 'planned_ok',
      availability_label: 'Lista de espera',
      promise: { kind: 'batch', date: '2026-11-17', ready_at: '15:30', day_label: 'hoje', text: 'Disponível a partir das 15h30' }
    })
    expect(tileBadge(later)).toEqual({ label: 'Disponível a partir das 15h30', variant: 'outline' })
  })

  it('gives the paused item the same badge as any other unavailable one', () => {
    // Para o cliente não existe motivo: pausado pela casa e esgotado saem iguais
    // (AVAILABILITY-PLAN §2). O flag `is_paused` segue no contrato — ele decide o
    // sino "Me avise", não o rótulo.
    const paused = item({ availability: 'unavailable', availability_label: 'Não disponível agora', is_paused: true })
    const soldOut = item({ availability: 'unavailable', availability_label: 'Não disponível agora', is_paused: false })

    expect(tileBadge(paused)).toEqual(tileBadge(soldOut))
    expect(tileBadge(paused)).toEqual({ label: 'Não disponível agora', variant: 'destructive' })
  })
})

describe('menu presentation — productPageBadge', () => {
  it('cala o disponível, que a promiseLine da página já diz', () => {
    const later = item({
      availability: 'available',
      promise: { kind: 'batch', date: '2026-11-17', ready_at: '15:00', day_label: 'hoje', text: 'Disponível a partir das 15h' }
    })
    expect(productPageBadge(later)).toBeNull()
  })

  it.each([
    { availability: 'low_stock' as const, availability_label: 'Últimas 3 unidades' },
    { availability: 'planned_ok' as const, availability_label: 'Encomenda para amanhã' },
    { availability: 'unavailable' as const, availability_label: 'Esgotado' }
  ])('em $availability é o mesmo selo do cartão', (overrides) => {
    const it_ = item(overrides)
    expect(productPageBadge(it_)).toEqual(tileBadge(it_))
    expect(productPageBadge(it_)).not.toBeNull()
  })
})

describe('página do produto — selo', () => {
  it('usa productPageBadge e não o tileBadge do cartão', () => {
    const page = readFileSync(new URL('../app/pages/produto/[sku].vue', import.meta.url), 'utf8')
    expect(page).toContain('productPageBadge(')
    expect(page).not.toContain('tileBadge(')
  })
})

describe('menu presentation — sections and filters', () => {
  it('maps each sku to its first static section', () => {
    expect(sectionBySku.get('CROIS-001')?.ref).toBe('folhados')
    expect(sectionBySku.get('BRIG-001')?.ref).toBe('doces')
  })

  it('keeps natural order outside search and moves dynamic sections last inside search', () => {
    expect(orderedSections(sections, false).map(s => s.ref)).toEqual(['rusticos', 'folhados', 'featured', 'doces'])
    expect(orderedSections(sections, true).map(s => s.ref)).toEqual(['rusticos', 'folhados', 'doces', 'featured'])
  })

  it('deduplicates skus across sections only in search mode', () => {
    const neutral = filteredSections(sections, '', [], sectionsBySku)
    expect(neutral.flatMap(s => s.items).filter(i => i.sku === 'CROIS-001')).toHaveLength(2)

    const searched = filteredSections(sections, 'croissant', [], sectionsBySku)
    expect(searched.flatMap(s => s.items)).toHaveLength(1)
    expect(searched[0]!.ref).toBe('folhados')
  })

  it('matches search across tags, terms and section labels without diacritics', () => {
    const byTag = filteredSections(sections, 'chocolate', [], sectionsBySku)
    expect(byTag.flatMap(s => s.items).map(i => i.sku)).toEqual(['BRIG-001'])

    const bySection = filteredSections(sections, 'rusticos', [], sectionsBySku)
    expect(bySection.flatMap(s => s.items).map(i => i.sku)).toContain('PAO-001')
  })

  it('matches natural multi-term queries without requiring contiguous text', () => {
    expect(searchTokens(' Croissant + café da manhã ')).toEqual(['croissant', 'cafe', 'da', 'manha'])
    expect(searchTextMatches('manha cafe', 'café da manhã')).toBe(true)

    const byTerms = filteredSections(sections, 'croissant cafe', [], sectionsBySku)
    expect(byTerms.flatMap(s => s.items).map(i => i.sku)).toEqual(['CROIS-001'])

    const byContext = filteredSections(sections, 'doces chocolate', [], sectionsBySku)
    expect(byContext.flatMap(s => s.items).map(i => i.sku)).toEqual(['BRIG-001'])

    expect(searchTextMatches('croisant', 'Croissant')).toBe(true)
    const byTypo = filteredSections(sections, 'croisant', [], sectionsBySku)
    expect(byTypo.flatMap(s => s.items).map(i => i.sku)).toEqual(['CROIS-001'])
  })

  it('beta 05/11 (LOJA-12): dois erros de digitação ainda acham o produto', () => {
    expect(searchTextMatches('crosant', 'Croissant')).toBe(true)
    const byTwoTypos = filteredSections(sections, 'crosant', [], sectionsBySku)
    expect(byTwoTypos.flatMap(s => s.items).map(i => i.sku)).toEqual(['CROIS-001'])
    // Palavra curta continua exigente: "pao" não vira "pau".
    expect(searchTextMatches('brigadeirx', 'Brigadeiro')).toBe(true)
    expect(searchTextMatches('xyzwvut', 'Croissant')).toBe(false)
  })

  it('DEV-2026-192: quem escreve como ouve acha o produto (ch/sh = x, ph = f, y = i, letra dobrada)', () => {
    const casos: Array<[string, string]> = [
      ['croasant', 'Croissant'],
      ['ratatuie', 'Ratatouille 90g'],
      ['briox', 'Brioche'],
      ['brioxe', 'Brioche Burger Bun'],
      ['xocolate', 'Pain au Chocolat'],
      ['xocupan', 'Shokupan'],
      ['sofie', 'Chá Sophie'],
      ['sidnei', 'Sydney'],
      ['aabcdefghij', 'abxdeyghij'],
      ['croasant manteiga', 'Croissant de manteiga'],
      ['xocola', 'Chocolate']
    ]
    for (const [busca, texto] of casos) expect(searchTextMatches(busca, texto), `${busca} / ${texto}`).toBe(true)

    const falsos: Array<[string, string]> = [
      ['crosant', 'crocante'],
      ['xa', 'Chá'],
      ['briox', 'Brigadeiro'],
      ['croasant inexistente', 'Croissant'],
      ['paaoo', 'Pau'],
      ['aabbc', 'abd'],
      ['abbcdefgh', 'abxdefgj']
    ]
    for (const [busca, texto] of falsos) expect(searchTextMatches(busca, texto), `${busca} / ${texto}`).toBe(false)

    const bySpelling = filteredSections(sections, 'croasant', [], sectionsBySku)
    expect(bySpelling.flatMap(s => s.items).map(i => i.sku)).toEqual(['CROIS-001'])
    const options = productSearchOptions(allItems, 'croasant', sectionBySku, sectionsBySku)
    expect(options.map(o => o.value)).toEqual(['CROIS-001'])
  })

  it('applies multi-select filters as OR', () => {
    const keys = [filterKey('product', 'PAO-001'), filterKey('keyword', 'chocolate')]
    expect(itemMatchesAnyFilter(item(), sections[0], keys, sectionsBySku)).toBe(true)
    expect(itemMatchesAnyFilter(brigadeiro, sections[3], keys, sectionsBySku)).toBe(true)
    expect(itemMatchesAnyFilter(croissant, sections[1], keys, sectionsBySku)).toBe(false)
  })

  it('round-trips filter keys including values with colons', () => {
    expect(parseFilterKey(filterKey('keyword', 'café: especial'))).toEqual({ kind: 'keyword', value: 'café: especial' })
    expect(parseFilterKey('nonsense')).toBeNull()
  })
})

describe('menu presentation — search options', () => {
  it('ranks collections by label proximity', () => {
    const options = collectionSearchOptions(sections, 'folhados')
    expect(options[0]!.value).toBe('folhados')
  })

  it('matches pt-BR singular/plural collection terms and hides internal refs from labels', () => {
    const paes = section({ ref: 'paes', label: 'Pães' })
    expect(collectionSearchOptions([paes], 'pao')[0]!.label).toBe('Pães')

    const featured = section({ ref: 'featured', label: '', is_dynamic: true, dynamic_ref: 'featured' })
    expect(collectionDisplayLabel(featured)).toBe('Destaques')
    expect(sectionPublicSlug(featured)).toBe('destaques')
    expect(dynamicCollectionPublicSlug('featured')).toBe('destaques')
    expect(dynamicCollectionPublicSlug('destaques')).toBe('destaques')
    expect(dynamicCollectionMenuTarget('featured')).toBe('/menu?secao=destaques')
    expect(dynamicCollectionMenuTarget('destaques')).toBe('/menu?secao=destaques')
    expect(resolveSectionRefFromParam('destaques', [featured])).toBe('featured')
    expect(collectionTargetForSearchOption({
      key: filterKey('collection', 'featured'),
      kind: 'collection',
      value: 'featured',
      label: 'Destaques',
      meta: '1 item',
      count: 1,
      icon: 'lucide:rows-3',
      section: featured
    })).toBe('/menu?secao=destaques')
    expect(collectionTargetForSearchOption({
      key: filterKey('collection', 'paes'),
      kind: 'collection',
      value: 'paes',
      label: 'Pães',
      meta: '1 item',
      count: 1,
      icon: 'lucide:rows-3',
      section: paes
    })).toBe('/colecao/paes')
  })

  it('ranks products by name, then tags, then catalog context', () => {
    const options = productSearchOptions(allItems, 'croissant', sectionBySku, sectionsBySku)
    expect(options[0]!.value).toBe('CROIS-001')
    const byTag = productSearchOptions(allItems, 'manteiga', sectionBySku, sectionsBySku)
    expect(byTag.map(o => o.value)).toContain('CROIS-001')
    const byMixedTerms = productSearchOptions(allItems, 'cafe croissant', sectionBySku, sectionsBySku)
    expect(byMixedTerms[0]!.value).toBe('CROIS-001')
    const byTypo = productSearchOptions(allItems, 'croisant', sectionBySku, sectionsBySku)
    expect(byTypo[0]!.value).toBe('CROIS-001')
  })

  it('aggregates keyword options with item counts', () => {
    const options = keywordSearchOptions(allItems, 'chocolate', sectionBySku, sectionsBySku)
    expect(options).toHaveLength(1)
    expect(options[0]!.label).toBe('Buscar por “chocolate”')
    expect(options[0]!.meta).toBe('1 item')
  })

  it('shows keyword aliases as pt-BR display text instead of raw search tokens', () => {
    expect(keywordDisplayLabel('pao')).toBe('Pão')
    expect(keywordDisplayLabel('pao-doce')).toBe('Pão doce')
    expect(keywordDisplayLabel('cafe')).toBe('Café')

    const pao = item({ sku: 'PAO-DOCE', name: 'Pão doce', category: 'Pães', search_terms: ['pao', 'pao-doce', 'cafe'] })
    const options = keywordSearchOptions([pao], 'pao', sectionBySku, sectionsBySku)
    expect(options.map(o => o.label)).toContain('Buscar por “Pão”')
    expect(options.map(o => o.label)).not.toContain('pao')
    expect(options.map(o => o.label)).not.toContain('pao-doce')
  })

  it('does not surface sku-like search terms as keyword chips', () => {
    const leaky = item({ sku: 'CROIS-001', name: 'Croissant', search_terms: ['CROISSANT', 'MINI-CROISSANT', 'café da manhã'] })
    const options = keywordSearchOptions([leaky], 'croissant', sectionBySku, sectionsBySku)
    expect(options.map(o => o.label)).toEqual([])
    const legit = keywordSearchOptions([leaky], 'cafe', sectionBySku, sectionsBySku)
    expect(legit.map(o => o.label)).toEqual(['Buscar por “café da manhã”'])
  })

  it('lists all collections vertically when the query is empty and marks the favorite', () => {
    const view = searchPanelView({ sections, items: allItems, search: '', favoriteRef: 'doces', sectionBySku, sectionsBySku })
    expect(view.products).toHaveLength(0)
    expect(view.chips).toHaveLength(0)
    expect(view.collections.map(c => c.value)).toEqual(['rusticos', 'folhados', 'featured', 'doces'])
    expect(view.collections.find(c => c.value === 'doces')?.icon).toBe('lucide:heart')
    expect(view.collections[0]!.count).toBe(1)
  })

  it('splits an active query into filter chips and product rows', () => {
    const view = searchPanelView({ sections, items: allItems, search: 'croissant', favoriteRef: '', sectionBySku, sectionsBySku })
    expect(view.collections).toHaveLength(0)
    expect(view.products.map(p => p.value)).toEqual(['CROIS-001'])
    expect(view.chips.every(c => c.kind !== 'product')).toBe(true)
  })
})

describe('cartão de escolha (choice_group)', () => {
  const group = 'Chás da casa'
  const camille = item({ sku: 'CHCAM', name: 'Chá Camille', quote: { ...item().quote, list_unit_price_q: 1400, list_line_total_q: 1400, final_unit_price_q: 1400, final_line_total_q: 1400 }, choice_group: group, image_url: '/camille.jpg' })
  const rouge = item({ sku: 'CHROU', name: 'Chá Rouge', quote: camille.quote, choice_group: group })
  const hibisco = item({ sku: 'CHHIB', name: 'Chá Hibisco', quote: { ...camille.quote, list_unit_price_q: 1800, list_line_total_q: 1800, final_unit_price_q: 1800, final_line_total_q: 1800 }, choice_group: group })
  const espresso = item({ sku: 'SP', name: 'Espresso', quote: { ...camille.quote, list_unit_price_q: 800, list_line_total_q: 800, final_unit_price_q: 800, final_line_total_q: 800 } })

  it('junta os itens do mesmo grupo num cartão só, no lugar do primeiro', () => {
    const groups = choiceGroupsByName([espresso, camille, rouge, hibisco])
    const entries = sectionEntries([espresso, camille, rouge], groups)
    expect(entries.map(entry => entry.key)).toEqual(['item:SP', `group:${group}`])
    const card = entries[1]
    expect(card?.kind).toBe('group')
    if (card?.kind !== 'group') return
    // As opções são o grupo inteiro do cardápio, não só as da seção.
    expect(card.group.options.map(option => option.sku)).toEqual(['CHCAM', 'CHROU', 'CHHIB'])
    expect(card.group.summary).toBe('3 opções: Chá Camille, Chá Rouge, Chá Hibisco')
  })

  it('grupo de uma opção só não vira cartão', () => {
    const groups = choiceGroupsByName([espresso, hibisco])
    expect(groups.size).toBe(0)
    expect(sectionEntries([hibisco], groups).map(entry => entry.key)).toEqual(['item:CHHIB'])
  })

  it('preço: igual diz o preço; diferente diz "a partir de" o menor', () => {
    expect(choiceGroupCard(group, [camille, rouge]).priceLabel).toBe('R$ 14,00')
    expect(choiceGroupCard(group, [hibisco, camille]).priceLabel).toBe('a partir de R$ 14,00')
    // Quadro estrutural (sem preço ainda): nada de inventar número.
    expect(choiceGroupCard(group, [item({ ...camille, quote: { ...camille.quote, list_unit_price_q: 0, list_line_total_q: 0, final_unit_price_q: 0, final_line_total_q: 0 } }), item({ ...rouge, quote: { ...rouge.quote, list_unit_price_q: 0, list_line_total_q: 0, final_unit_price_q: 0, final_line_total_q: 0 } })]).priceLabel).toBe('')
  })

  it('só diz Indisponível quando nenhuma opção pode ser pedida', () => {
    const off = (option: CatalogItemProjection) => item({ ...option, availability: 'unavailable', can_add_to_cart: false })
    expect(choiceGroupCard(group, [off(camille), rouge]).allUnavailable).toBe(false)
    expect(choiceGroupCard(group, [off(camille), off(rouge)]).allUnavailable).toBe(true)
  })

  it('a foto do cartão é a da primeira opção disponível com foto', () => {
    const off = item({ ...camille, availability: 'unavailable' })
    const withPhoto = item({ ...rouge, image_url: '/rouge.jpg' })
    expect(choiceGroupCard(group, [off, withPhoto]).cover.sku).toBe('CHROU')
    expect(choiceGroupCard(group, [camille, rouge]).cover.sku).toBe('CHCAM')
  })

  it('rótulo da escolha vem de choice_group_label; ausente, fica vazio', () => {
    expect(choiceGroupCard(group, [camille, rouge]).choiceLabel).toBe('')
    expect(choiceGroupCard(group, [item({ ...camille, choice_group_label: null }), item({ ...rouge, choice_group_label: ' Sabor ' })]).choiceLabel).toBe('Sabor')
  })
})

// #3253: o filtro de palavra-chave não pode ter o mesmo nome de uma coleção, e a lista de
// coleções usa o ícone do cadastro de cada uma.
describe('menu presentation — busca sem colisão e com o ícone do cadastro', () => {
  const croissant = item({ sku: 'CROIS', name: 'Croissant', category: 'Folhados', search_terms: ['folhado'] })
  const sections = [
    section({ ref: 'folhados', label: 'Folhados', icon: 'croissant', items: [croissant] }),
    section({ ref: 'combos', label: 'Combos', icon: '', items: [croissant] })
  ]
  const bySku = buildSectionsBySku(sections)
  const panelFor = (search: string) => searchPanelView({
    sections,
    items: [croissant],
    search,
    favoriteRef: '',
    sectionBySku: primarySectionBySku(bySku),
    sectionsBySku: bySku
  })

  it('o filtro de palavra-chave diz que é uma busca', () => {
    expect(keywordSearchActionLabel('folhado')).toBe('Buscar por “folhado”')
  })

  it('a coleção usa o ícone do cadastro, e o padrão da lista quando não há', () => {
    expect(collectionListIcon({ icon: 'croissant' })).toBe('lucide:croissant')
    expect(collectionListIcon({ icon: '' })).toBe('lucide:rows-3')
    expect(collectionListIcon({ icon: '  ' })).toBe('lucide:rows-3')
  })

  it('com a busca vazia, cada coleção da lista leva o próprio ícone', () => {
    expect(panelFor('').collections.map(c => c.icon)).toEqual(['lucide:croissant', 'lucide:rows-3'])
  })

  it('com um termo, a palavra-chave e a coleção não têm o mesmo nome', () => {
    const labels = panelFor('folha').chips.map(c => c.label)
    expect(labels).toContain('Folhados')
    expect(labels).toContain('Buscar por “folhado”')
  })
})
