export interface CategoryProjection {
  ref: string
  name: string
  icon: string
  url: string
}

// Escolhas no produto (Fase 1): grupos de opções do produto (sabor obrigatório,
// adicionais com preço). `min` = quantas são obrigatórias (0 = opcional); `max` =
// teto de opções no grupo. Cada opção se escolhe no máximo uma vez.
// Os avisos da opção (`DietaryNotices`) dizem o que ELA acrescenta, a quem marcou restrição (#6339).
export interface ProductOption extends DietaryNotices {
  ref: string
  label: string
  price_q: number
  // false = existe mas está fora hoje: aparece desabilitada, "Indisponível".
  available: boolean
}

export interface ProductOptionGroup {
  ref: string
  label: string
  min: number
  max: number
  options: ProductOption[]
}

// O que a loja manda por opção escolhida: só a referência. Preço e nome o
// servidor relê do catálogo.
export interface ProductOptionSelection {
  group: string
  ref: string
}

export interface PriceAdjustment {
  code: string
  label: string
  amount_q: number
  badge_label: string | null
}

export interface PriceQuote {
  qty: string
  listing_ref: string | null
  list_unit_price_q: number
  list_line_total_q: number
  final_unit_price_q: number
  final_line_total_q: number
  adjustments: PriceAdjustment[]
}

// Quando o item fica pronto, escrito pelo servidor (shopman/storefront/
// presentation/promise.py): UMA função para o card, o produto e a linha da
// sacola, lendo a fornada, a hora de pronto e a mesma grade de horários do
// checkout. A tela mostra `text` como veio e nunca recalcula "hoje" no aparelho.
// `kind`: 'ready' (pronto agora), 'batch' (espera uma fornada, hoje mais tarde
// ou num dia planejado), 'preorder' (hoje já não dá: casa fechada, corte do dia
// ou dia sem expediente; fica para o próximo dia com horário).
// `date` ISO do dia; `ready_at` "HH:MM" do primeiro horário que o checkout
// oferece; `day_label` "hoje" | "amanhã, terça" | "quinta, 19/11".
export interface ReadyPromise {
  kind: 'ready' | 'batch' | 'preorder'
  date: string
  ready_at: string
  day_label: string
  text: string
}

// Dá para pedir agora, e para quando (OC-04), escrito pelo servidor
// (`presentation/promise.py`, `OrderingProjection`): o resumo das MESMAS promessas
// dos cards. 'now': algo tem horário hoje; 'preorder': o primeiro horário é de
// outro dia (`next_date` ISO, `day_label` "amanhã, terça" | "quinta, 19/11");
// 'none': nenhum item do cardápio pode ir à sacola, e a tela não oferece
// finalização. A frase da home e da sacola escolhe por aqui, nunca por constante.
export interface OrderingProjection {
  state: 'now' | 'preorder' | 'none'
  next_date: string | null
  day_label: string
}

// A loja onde a cliente retira (nome e endereço, da `Shop`). A página do produto
// a nomeia e o JSON-LD de Offer a declara como local de retirada (#2652).
export interface PickupStoreProjection {
  name: string
  address: string
}

/** Um selo de urgência como o servidor o deriva (`presentation/fomo.py`). */
export interface FomoBadgeProjection {
  type: 'fresh' | 'low_stock' | 'promo_countdown' | 'demand' | 'sold_today' | string
  label: string
  priority: number
  expires_at: string | null
  meta: Record<string, unknown>
}

export interface CatalogItemProjection {
  sku: string
  slug: string
  name: string
  short_description: string
  image_url: string | null
  category: string | null
  tags: string[]
  search_terms: string[]
  quote: PriceQuote
  unit_weight_label: string | null
  availability: 'available' | 'low_stock' | 'planned_ok' | 'unavailable'
  availability_label: string
  can_add_to_cart: boolean
  dietary_info: string[]
  is_new: boolean
  is_featured: boolean
  qty_in_cart: number
  available_qty: number | null
  allergens: string[]
  // O quanto a lista responde por si: conferida, gravada sem revisão ou nunca informada (#5851).
  allergens_status: 'informed' | 'partial' | 'unknown'
  // O item serve para as restrições de quem está vendo? O filtro do cardápio segue esta resposta; só `free` é compatível.
  dietary_answer: DietaryAnswer
  // O que o item pode conter (contato na produção) e o cliente evita; vazio quando a composição já conflita.
  dietary_may_contain: string[]
  // A leitura das restrições do cliente falhou: ninguém sabe se o item serve. O aviso vem em `dietary_warnings` (#5957).
  dietary_unread: boolean
  // O cliente marcou Vegetariano ou Vegano, e nada no cadastro responde por este item (#5861).
  dietary_unknown: boolean
  // O que ninguém informou sobre o item, para quem marcou restrição ("Alérgenos não informados"): vai no card (#5868).
  dietary_missing: string[]
  // Flag técnico, nunca rótulo: a decisão da casa de suspender o item não aparece
  // para o cliente (ele lê só "Indisponível"). Serve para separar o esgotado
  // honesto — é `is_notifiable` que habilita o CTA "Me avise" (WP-3).
  is_paused: boolean
  is_notifiable: boolean
  // "Me avise" já assinado por este viewer — persiste o estado do sino entre reloads.
  is_notify_subscribed: boolean
  // Favorito do cliente logado (WP-4); false p/ anônimo.
  is_favorite: boolean
  // Avisos de preferência alimentar (WP-5), ex.: "Contém glúten". Vazio sem conflito.
  dietary_warnings: string[]
  // Apresentação da coleção primária (Collection.metadata): cor hex da paleta NB
  // e nome de ícone Lucide — vestem o card-fallback de produto sem foto.
  category_color: string | null
  category_icon: string | null
  // Cartão de escolha (Product.metadata["choice_group"], escrito no Admin): itens
  // com o mesmo nome viram UM cartão no cardápio, que abre a escolha entre eles.
  // Cada opção continua sendo o próprio SKU. null/ausente = card próprio.
  choice_group?: string | null
  // Rótulo do que se escolhe no cartão de escolha (ex.: "Sabor"). null/ausente =
  // o cartão abre como sempre, sem título da escolha.
  choice_group_label?: string | null
  // Grupos de opções do produto; [] quando não tem. Com grupos, o card não usa o
  // stepper por SKU: "Adicionar" abre a folha de opções.
  option_groups?: ProductOptionGroup[]
  // Quando fica pronto (ver ReadyPromise). null = nada a prometer.
  promise?: ReadyPromise | null
  // Selos de urgência (#2807): até dois, do mais urgente; a tela escreve o tempo.
  fomo_badges?: FomoBadgeProjection[]
}

// O que a API manda: a seção diz QUAIS cards mostra (`skus`, na ordem dela) e o
// card mora uma vez só, em `CatalogProjection.items`. Repetir o card inteiro em
// cada seção era 62% do corpo do cardápio (P5, 29/09/2026).
export interface CatalogSectionProjection {
  ref: string
  label: string
  icon: string
  description: string
  is_dynamic: boolean
  dynamic_ref: string | null
  category: CategoryProjection | null
  skus: string[]
}

// O que a tela usa: a mesma seção com os SKUs já resolvidos em cards, por
// `resolveCatalogSections` (presentation/menu). Nenhuma página lê `skus`.
export interface CatalogSection extends Omit<CatalogSectionProjection, 'skus'> {
  items: CatalogItemProjection[]
}

// Copy de empty-state acionável (título/mensagem + CTA opcional). cta_* podem vir
// vazios (ex.: catálogo vazio não oferece ação). Fallback fica na própria tela.
export interface EmptyStateCtaCopy {
  title: string
  message: string
  cta_label: string
  cta_href: string
}

export interface CatalogProjection {
  items: CatalogItemProjection[]
  categories: CategoryProjection[]
  sections: CatalogSectionProjection[]
  active_category_ref: string | null
  favorite_category_ref: string | null
  has_items: boolean
  // Copy de vitrine vazia / busca sem resultado (backend); opcional + fallback na tela.
  empty_state?: EmptyStateCtaCopy | null
  search_empty_state?: EmptyStateCtaCopy | null
  // O "Para quando?" (OC-33 B1): os dias que dá para escolher e o escolhido.
  days?: CatalogDaysProjection | null
  // O aviso geral da casa ("pode conter traços de..."), do cadastro da loja; vazio sem aviso.
  food_safety_notice?: string
  // O cliente marcou restrição alimentar: é o que põe a chave de preferências na tela.
  has_food_restrictions?: boolean
}

// O dia escolhido no cardápio (OC-33 B1). `label` é o dia como a loja o diz
// ("amanhã, quarta", "quinta, 26/11"); `opens_at` ("HH:MM") é o primeiro horário do dia.
export interface CatalogDayProjection {
  date: string
  label: string
  opens_at: string
}

// Os dias que o "Para quando?" pode oferecer (OC-33 B1), lidos do calendário da casa.
export interface CatalogDaysProjection {
  today: string
  // Hoje ainda tem horário (falso: encerrado ou casa fechada).
  today_open: boolean
  // Próximos dias em que a casa opera, depois de hoje (ISO).
  next_days: string[]
  max_date: string
  // 0 = segunda.
  closed_weekdays: number[]
  selected: CatalogDayProjection | null
}

export interface ComponentProjection {
  sku: string
  name: string
  qty_display: string
}

export interface ProductAllergenProjection {
  allergens: string[]
  dietary_info: string[]
  serves: string | null
  has_any?: boolean
}

export interface ProductConservationProjection {
  shelf_life_label: string | null
  storage_tip: string | null
  has_any?: boolean
}

export interface NutritionRowProjection {
  field: string
  label: string
  value_display: string
  unit: string
  percent_daily_value: number | null
}

export interface ProductNutritionProjection {
  serving_size_display: string
  servings_per_container: number
  energy_kcal_display: string | null
  energy_pdv: number | null
  rows: NutritionRowProjection[]
  has_any?: boolean
}

export interface ProductDetailProjection {
  sku: string
  slug: string
  name: string
  short_description: string
  long_description: string
  image_url: string | null
  gallery: string[]
  quote: PriceQuote
  availability: CatalogItemProjection['availability']
  availability_label: string
  can_add_to_cart: boolean
  available_qty: number | null
  max_qty: number
  qty_in_cart: number
  // Disponibilidade fina (WP-2/WP-3) + favorito (WP-4) + avisos dietéticos (WP-5).
  is_paused: boolean
  is_notifiable: boolean
  // "Me avise" já assinado por este viewer — persiste o estado do sino na PDP.
  is_notify_subscribed: boolean
  is_favorite: boolean
  dietary_warnings: string[]
  is_bundle: boolean
  components: ComponentProjection[]
  unit_weight_label: string | null
  approx_dimensions_label: string | null
  // Preparado na hora: promessa DECLARADA da casa
  // (`Product.metadata.made_to_order`), não dedução de availability_policy.
  // Mora no bloco de atributos da ficha — e NÃO no selo do card do cardápio,
  // que é slot de exceção ("Últimas unidades", "Lista de espera", "Pausado").
  is_made_to_order: boolean
  made_to_order_label: string
  allergen: ProductAllergenProjection | null
  // O que falta na lista de alérgenos, já em frase; vazio quando ela foi conferida.
  allergens_notice: string
  // O que ninguém informou, para quem marcou restrição: vai com os avisos (#5868).
  dietary_missing: string[]
  // "Pode conter: soja.": o contato na produção, que não é ingrediente; vazio sem a informação.
  may_contain_notice: string
  conservation: ProductConservationProjection | null
  ingredients_text: string | null
  trace_notice: string
  nutrition: ProductNutritionProjection | null
  seo_description: string
  seo_keywords: string[]
  // Identidade comercial do Catálogo do Gestor — a mesma do feed Google/Meta.
  // '' = não informado (a PDP não completa com a marca da loja).
  brand: string
  gtin: string
  mpn: string
  item_condition: string
  breadcrumb_category: CategoryProjection | null
  // Apresentação da coleção primária (Collection.metadata): cor hex da paleta NB
  // e nome de ícone Lucide — vestem o hero-fallback da PDP sem foto.
  category_color: string | null
  category_icon: string | null
  // Grupos de opções do produto; [] quando não tem (ver CatalogItemProjection).
  option_groups?: ProductOptionGroup[]
  // Quando fica pronto: a mesma promessa do card (ver ReadyPromise).
  promise?: ReadyPromise | null
  // Selos de urgência (#2807): até dois, do mais urgente; a tela escreve o tempo.
  fomo_badges?: FomoBadgeProjection[]
  // Onde retirar; null quando a casa não tem endereço cadastrado.
  pickup_store?: PickupStoreProjection | null
}

export interface MinimumOrderProgressProjection {
  minimum_q: number
  remaining_q: number
  percent: number
  minimum_display: string
  remaining_display: string
  warning_prefix: string
  warning_middle: string
  add_more_cta: string
}

export interface FreeDeliveryProgressProjection {
  threshold_q: number
  remaining_q: number
  percent: number
  threshold_display: string
  remaining_display: string
}

// O item leva o que a pessoa evita? `unknown` é a dúvida, que nunca vira "não leva".
export type DietaryAnswer = 'contains' | 'may_contain' | 'unknown' | 'free'

// O que a loja diz do item a quem marcou restrição alimentar. A linha que acabou de entrar na sacola ainda não tem a
// resposta do servidor: sem os campos, nada se afirma até ela chegar.
export interface DietaryNotices {
  dietary_warnings?: string[]
  dietary_missing?: string[]
}

export interface CartItemProjection extends DietaryNotices {
  line_id: string
  sku: string
  name: string
  qty: number
  unit_price_q: number
  total_price_q: number
  price_display: string
  image_url: string | null
  discount_label: string | null
  // Preço por unidade da promoção da linha (o mesmo do cardápio); a linha mostra
  // price_display riscado e este ao lado. null sem promoção (cupom fica no resumo).
  promo_price_display: string | null
  // O total da linha como a cliente paga e o cheio para riscar ao lado (decisão
  // do dono 1, 16/11/2026). Com promoção do produto: o total com desconto e o
  // cheio; sem promoção: o total cheio e null. Cupom não entra (mora no resumo).
  line_total_display: string
  line_total_struck_display: string | null
  // Preço de lista por unidade, em centavos: refaz o total da linha enquanto a
  // resposta da troca de quantidade não chega.
  list_price_q: number
  is_available: boolean
  availability_warning: string | null
  available_qty: number | null
  // Esgotado honesto na sacola: caiu por FALTA, não por pausa, e não sobrou
  // nenhuma unidade para o "Usar N" — é o único caso em que a linha oferece o
  // sino. Pausado continua vendo só "Indisponível", sem promessa de volta.
  is_notifiable: boolean
  is_notify_subscribed: boolean
  // Preparado na hora: PROMESSA da casa sobre o produto (finalizado no momento
  // de servir), declarada em `Product.metadata.made_to_order`. Eixo próprio,
  // independente de is_awaiting_confirmation: um croque que espera a fornada de
  // amanhã é as duas coisas — o selo diz o que ele É, a fila diz quando vem.
  // ⚠️ NÃO deduzir de availability_policy: `demand_ok` é conferência de estoque.
  is_made_to_order: boolean
  made_to_order_label: string
  is_awaiting_confirmation: boolean
  is_ready_for_confirmation: boolean
  confirmation_deadline_iso: string | null
  confirmation_deadline_display: string | null
  planned_for_date: string | null
  planned_for_notice: string | null
  // Data anterior à fornada prevista em que a linha inteira já tem saldo
  // (fornada extra, pão pronto); null = o pedido começa na fornada prevista.
  earlier_available_date: string | null
  // Observação deste item para a cozinha (`meta.notes` da linha); '' = nenhuma.
  notes: string
  // Escolhas da linha. O `name` já vem com o resumo ("Croque (+ Ovo frito)");
  // `options_summary` é só o resumo ('' sem opções). Linha com opções muda
  // SEMPRE pela `line_id`: duas linhas podem ter o mesmo SKU.
  options_summary?: string
  has_options?: boolean
  // Quando fica pronto: a mesma promessa do card e do produto (ver ReadyPromise).
  promise?: ReadyPromise | null
  // O aviso de fila da linha, escrito pelo servidor ("Envie o pedido para
  // garantir a sua prioridade."), ou ''. Só a linha em espera SEM promessa o
  // tem: com dia e hora garantidos a linha já diz quando (DEV-2026-1235). O selo
  // "Lista de espera" da sacola e da revisão segue este campo.
  waitlist_notice?: string
}

export interface CartDiscountLine {
  label: string
  amount_q: number
  amount_display: string
  requires_pickup?: boolean
}

export interface CartProjection {
  revision?: number
  draft_context?: string
  items: CartItemProjection[]
  items_count: number
  is_empty: boolean
  empty_title: string
  empty_message: string
  summary_pending?: boolean
  subtotal_q: number
  subtotal_display: string
  original_subtotal_q: number
  discount_total_q: number
  discount_total_display: string
  has_discount: boolean
  // Todo desconto do pedido, um por origem. É o dado (o checkout lê
  // `requires_pickup` daqui); o que o resumo SUBTRAI é `order_discount_lines`.
  discount_lines: CartDiscountLine[]
  // O resumo como a cliente lê (decisão do dono 1, 16/11/2026): a promoção do
  // produto já abateu na linha. `lines_subtotal_*` é o Subtotal (a soma das
  // linhas como a tela as mostra); `promo_savings_display` diz quanto as
  // promoções já abateram (informa, não subtrai; null sem promoção);
  // `order_discount_lines` são as linhas que o resumo subtrai (cupom, pontos,
  // desconto de pedido).
  lines_subtotal_q: number
  lines_subtotal_display: string
  promo_savings_q: number
  promo_savings_display: string | null
  order_discount_lines: CartDiscountLine[]
  delivery_fee_q: number | null
  delivery_fee_display: string | null
  delivery_is_free: boolean
  delivery_zone_error: boolean
  delivery_distance_km: number | null
  delivery_distance_display: string | null
  grand_total_q: number
  grand_total_display: string
  loyalty_applied: boolean
  // Economia do grupo ("Hoje você economizou R$ X por ser [grupo]"). Vazia
  // quando não houve desconto do grupo.
  group_savings_message: string
  coupon_code: string | null
  coupon_discount_q: number | null
  coupon_discount_display: string | null
  // Cupom com desconto zero: o motivo vem do servidor (pricing.coupon.reason).
  coupon_zero_reason: '' | 'unavailable' | 'customer' | 'fulfillment' | 'minimum' | 'items' | 'already_discounted'
  coupon_missing_q: number
  coupon_missing_display: string | null
  coupon_fulfillment_types: string[]
  has_unavailable_items: boolean
  has_awaiting_confirmation_items: boolean
  has_ready_for_confirmation_items: boolean
  unavailable_banner: string
  // Reserva com prazo à vista (WP-L11): até quando a sacola guarda os itens. É o
  // menor prazo das reservas vivas da sessão; null quando nada tem prazo correndo
  // (sacola vazia, só item de fornada futura). `reserved_until_display` já vem no
  // formato da casa ("19h18"). O prazo é contado pelo relógio do servidor, que vem
  // no envelope da leitura da sacola (`CartResponse.server_now_iso`).
  reserved_until_iso: string | null
  reserved_until_display: string | null
  // A reserva que venceu e não foi renovada (#2767): até quando ela valia, no
  // formato da casa ("19h18"; de outro dia, "18/11 às 19h18"). É o que diz a
  // quem abre a sacola depois do prazo que a reserva acabou. null com reserva viva.
  reservation_lapsed_display: string | null
  // Sacolas abertas da mesma cliente em outros canais (OC-17, C06): aviso, nunca
  // sincronização. Ausente ou vazio para visitante e para link encaminhado.
  open_elsewhere?: CartOpenElsewhere[]
  // "Continuar pelo WhatsApp" (OC-16): só vem quando a passagem para a conversa é
  // possível agora (X1). Ausente ou null: a tela não oferece o gesto.
  continue_in_conversation?: Action | null
  // O que entrou vindo de outro canal ("Entraram 3 itens da sacola do WhatsApp.") e
  // o que mudou, só se mudou (#3517).
  transfer_arrival?: CartTransferArrival | null
  // Só na sacola vazia (com itens, cada linha já diz quando fica pronta): null
  // com a sacola cheia. Ver `OrderingProjection`.
  ordering?: OrderingProjection | null
  // Para que dia é a sacola, quando é de OUTRO dia (OC-33 B1): o dia em que ela
  // reserva. null para hoje (o padrão não se anuncia).
  day?: CartDayProjection | null
  minimum_order_progress: MinimumOrderProgressProjection | null
  delivery_minimum_progress: MinimumOrderProgressProjection | null
  free_delivery_progress: FreeDeliveryProgressProjection | null
  upsell: ({ sku: string, name: string, unit_price_q: number, price_display: string, image_url: string | null } & DietaryNotices) | null
  actions: Action[]
}

// O dia da sacola (OC-33 B1): `date` ISO e `label` como a loja diz ("quinta, 26/11").
export interface CartDayProjection {
  date: string
  label: string
}

// A recusa do "Trocar" (OC-33 B1, 409 `cart_day_change_refused`): nada mudou; cada
// item que não dá no dia novo vem nomeado, e a frase é a da casa.
export interface CartDayChangeRefusal {
  error_code: 'cart_day_change_refused'
  title: string
  detail: string
  date: string
  date_label: string
  // `ref`: o que volta em `without` para seguir sem o item (o SKU, ou a linha de lote).
  items: Array<{ ref: string, sku: string, name: string, requested_qty: number, available_qty: number }>
}

// A sacola aberta em outro canal (OC-17). `bring` é a ação de trazê-la para cá:
// nasce desligada (`enabled: false`) até a passagem entre canais existir, e a
// tela só oferece o gesto com ela ligada (X1).
export interface CartOpenElsewhere {
  channel: string
  channel_label: string
  items_count: number
  items_phrase: string
  subtotal_q: number
  subtotal_display: string
  bring: Action
}

export interface CartTransferArrival {
  channel: string
  title: string
  lines: string[]
}

// Resposta de "Trazer a sacola do WhatsApp" (`/api/v1/cart/bring/`).
export interface CartTransferResponse {
  cart: CartProjection
  cart_transfer?: { status: 'accepted' | 'refused' | string, code?: string, differences?: unknown[] }
}

// "Continuar pelo WhatsApp": a mensagem pronta com o código NB.
export interface CartConversationStart {
  code: string
  message: string
  deep_link: string
  wa_number: string
}

export interface SocialLinkProjection {
  url: string
  platform: string
  label: string
  icon_svg: string
}

export interface ShopDesignTokensProjection {
  background?: string
  foreground?: string
  card?: string
  card_foreground?: string
  popover?: string
  popover_foreground?: string
  primary?: string
  primary_foreground?: string
  secondary?: string
  secondary_foreground?: string
  muted?: string
  muted_foreground?: string
  accent?: string
  accent_foreground?: string
  destructive?: string
  destructive_foreground?: string
  success?: string
  success_foreground?: string
  warning?: string
  warning_foreground?: string
  info?: string
  info_foreground?: string
  border?: string
  input?: string
  ring?: string
  surface?: string
  surface_hover?: string
  foreground_muted?: string
  border_strong?: string
  primary_hover?: string
  secondary_hover?: string
  accent_hover?: string
  error?: string
  error_foreground?: string
  header?: string
  header_foreground?: string
  footer?: string
  footer_foreground?: string
  help?: string
  help_foreground?: string
  ink?: string
  ink_foreground?: string
  bottomnav?: string
  cta?: string
  cta_foreground?: string
  promotion?: string
  background_hex?: string
  theme_hex?: string
  heading_font?: string
  body_font?: string
  color_mode?: string
  dark?: Record<string, string>
}

export interface ShopProjection {
  brand_name: string
  short_name: string
  tagline: string
  description: string
  description_html: string
  logo_url: string
  color_mode: string
  theme_color: string
  background_color?: string
  whatsapp_url: string
  phone: string
  phone_display: string
  phone_url: string
  email: string
  document_display: string
  full_address: string
  maps_url: string
  default_city: string
  copyright: string
  social_links: SocialLinkProjection[]
  design_tokens?: ShopDesignTokensProjection
}

export interface OmotenashiProjection {
  moment: 'madrugada' | 'manha' | 'almoco' | 'tarde' | 'fechando' | 'fechado'
  greeting: string
  greeting_with_name: string
  shop_hint: string
  customer_name: string | null
  is_birthday: boolean
  audience: 'anon' | 'new' | 'returning' | 'vip'
  // A pergunta de novidades ainda não foi respondida (anônimo: sempre false).
  // Chega em toda visita — é daqui que o sheet de novidades sabe se sobe para
  // quem entra pelo aparelho reconhecido, sem passar pelo login.
  marketing_prompt_pending: boolean
}

export interface ShopStatusProjection {
  is_open: boolean
  label: string
  message: string | null
  // Loja fechada: a próxima abertura em frase ("amanhã às 9h"); null aberta
  // ou sem abertura conhecida. Mesmo dado do selo da home.
  next_opening: string | null
  opens_at: string | null
  closes_at: string | null
}

export interface HomeNoticeProjection {
  ref: string
  tone: 'success' | 'warning' | 'danger' | 'info' | string
  title: string
  message: string
  priority: 'global' | 'contextual' | string
  actions: Action[]
}

export interface CopyEntryProjection {
  title: string
  message: string
}

export interface HomeHeroCopyProjection {
  birthday_heading: CopyEntryProjection
  birthday_sub: CopyEntryProjection
  order_title_prefix: CopyEntryProjection
  order_title_suffix: CopyEntryProjection
  order_subtitle: CopyEntryProjection
  reorder_title_prefix: CopyEntryProjection
  reorder_title_suffix: CopyEntryProjection
  reorder_subtitle: CopyEntryProjection
  handmade_title_prefix: CopyEntryProjection
  handmade_title_suffix: CopyEntryProjection
  handmade_subtitle: CopyEntryProjection
  menu_cta: CopyEntryProjection
  birthday_cta: CopyEntryProjection
}

export interface HomeFacetProjection {
  ref: 'delivery' | 'preorder' | 'quality' | 'tracking' | string
  message: string
}

export interface HomeSectionsCopyProjection {
  availability_heading: CopyEntryProjection
  full_menu_cta: CopyEntryProjection
  how_it_works_heading: CopyEntryProjection
  how_it_works_intro: CopyEntryProjection
  how_it_works_meta_description: CopyEntryProjection
  how_online_heading: CopyEntryProjection
  how_store_heading: CopyEntryProjection
  how_step_choose: CopyEntryProjection
  how_step_pay: CopyEntryProjection
  how_step_fulfill: CopyEntryProjection
  how_self_service_label: CopyEntryProjection
  how_counter_label: CopyEntryProjection
  how_hours_label: CopyEntryProjection
  how_hours_empty: CopyEntryProjection
  how_online_choose_message: CopyEntryProjection
  how_online_pay_message: CopyEntryProjection
  how_online_track_message: CopyEntryProjection
  how_store_self_service_message: CopyEntryProjection
  how_store_counter_message: CopyEntryProjection
  how_facets: HomeFacetProjection[]
  tomorrow_label: CopyEntryProjection
  tomorrow_hook: CopyEntryProjection
  whatsapp_cta: CopyEntryProjection
  whatsapp_cta_label: CopyEntryProjection
  faq_heading: CopyEntryProjection
}

export interface PwaCopyProjection {
  offline_title: CopyEntryProjection
  offline_message: CopyEntryProjection
  offline_retry_cta: CopyEntryProjection
  install_title: CopyEntryProjection
  install_message: CopyEntryProjection
  install_cta: CopyEntryProjection
  install_dismiss_cta: CopyEntryProjection
  manual_title: CopyEntryProjection
  manual_done_cta: CopyEntryProjection
  update_title: CopyEntryProjection
  update_cta: CopyEntryProjection
}

export interface FAQItemProjection {
  ref: string
  question: string
  answer: string
}

// ── Identidade pública do site (GET /api/v1/storefront/site/) ────────────────
// O que o Google, o WhatsApp e os verificadores de domínio leem: título e
// descrição por página, imagem de compartilhamento, códigos de verificação e o
// estabelecimento (LocalBusiness). Qualquer string pode vir vazia, `geo` e
// `founding_year` podem vir nulos e listas podem vir vazias.
export interface SitePageSeoProjection {
  title: string
  description: string
}

export interface SitePagesProjection {
  home: SitePageSeoProjection
  menu: SitePageSeoProjection
  faq: SitePageSeoProjection
}

export interface SiteVerificationsProjection {
  google: string
  bing: string
  facebook: string
  pinterest: string
}

export interface SiteAddressProjection {
  street: string
  neighborhood: string
  locality: string
  region: string
  postal_code: string
  country_code: string
}

export interface SiteGeoProjection {
  latitude: number
  longitude: number
}

export interface SiteOpeningHoursProjection {
  days: string[]
  opens: string
  closes: string
}

export interface SiteBusinessProjection {
  type: string
  name: string
  legal_name: string
  description: string
  url: string
  telephone: string
  email: string
  logo_url: string
  price_range: string
  founding_year: number | null
  address: SiteAddressProjection
  geo: SiteGeoProjection | null
  opening_hours: SiteOpeningHoursProjection[]
  maps_url: string
  same_as: string[]
}

export interface SiteProjection {
  pages: SitePagesProjection
  share_image_url: string
  verifications: SiteVerificationsProjection
  business: SiteBusinessProjection
  faq: FAQItemProjection[]
}

export interface SiteResponse {
  site: SiteProjection
}

export interface AuthCopyProjection {
  phone_heading: CopyEntryProjection
  phone_subtitle: CopyEntryProjection
  wa_cart_kept: CopyEntryProjection
  wa_why: CopyEntryProjection
  wa_steps: CopyEntryProjection
  wa_waiting: CopyEntryProjection
  wa_steps_phone: CopyEntryProjection
  wa_waiting_phone: CopyEntryProjection
  wa_manual_title: CopyEntryProjection
  wa_manual_intro: CopyEntryProjection
  phone_cta_wa: CopyEntryProjection
  phone_cta_sms: CopyEntryProjection
  change_phone_cta: CopyEntryProjection
  trusted_device_message: CopyEntryProjection
  trusted_device_cta: CopyEntryProjection
  trusted_other_phone: CopyEntryProjection
  terms_note: CopyEntryProjection
  code_heading: CopyEntryProjection
  code_help: CopyEntryProjection
  name_heading: CopyEntryProjection
  name_subtitle: CopyEntryProjection
  name_cta: CopyEntryProjection
  auth_confirmed: CopyEntryProjection
  device_trust_prompt: CopyEntryProjection
  device_trust_cta: CopyEntryProjection
  device_trust_skip_cta: CopyEntryProjection
  device_trust_redirecting: CopyEntryProjection
  device_trust_saved: CopyEntryProjection
}

export interface OpeningHoursEntry {
  label: string
  hours: string
}

export interface LastOrderItemProjection {
  sku: string
  name: string
  qty: number
}

export interface PublicConfigProjection {
  google_maps_api_key: string
  address_map_confirmation_enabled: boolean
  hide_unavailable_by_default: boolean
  address_location_divergence: {
    mode: 'off' | 'measure' | 'visible'
    threshold_m: number
    max_accuracy_m: number
    maximum_age_ms: number
    policy_version: string
  }
  whatsapp_url: string
  shop_latitude: number | null
  shop_longitude: number | null
  default_ddd: string
  /** "Ambiente de testes" e afins. Vazio em produção — a tarja não renderiza. */
  environment_notice: string
}

export interface HomeProjection {
  omotenashi: OmotenashiProjection
  hero_copy: HomeHeroCopyProjection
  sections_copy: HomeSectionsCopyProjection
  auth_copy: AuthCopyProjection
  pwa_copy: PwaCopyProjection
  shop: ShopProjection
  shop_status: ShopStatusProjection
  notices: HomeNoticeProjection[]
  opening_hours: OpeningHoursEntry[]
  faq: FAQItemProjection[]
  last_order_ref: string | null
  last_order_items: LastOrderItemProjection[]
  actions: Action[]
  featured_items: CatalogItemProjection[]
  origin_channel: string | null
  public_config: PublicConfigProjection
  ordering?: OrderingProjection
}

/**
 * Uma versão que esta sessão vê de um experimento (R4 do release, OC-20).
 * Quem decide é o servidor, pela coorte configurada no Admin; nada no cliente
 * escolhe a versão. Experimento ausente da lista = versão padrão.
 */
export interface ExperienceProjection {
  ref: string
  variant: string
}

export interface StorefrontShellProjection {
  omotenashi: OmotenashiProjection
  auth_copy: AuthCopyProjection
  pwa_copy: PwaCopyProjection
  shop: ShopProjection
  shop_status: ShopStatusProjection
  notices: HomeNoticeProjection[]
  opening_hours: OpeningHoursEntry[]
  faq: FAQItemProjection[]
  origin_channel: string | null
  public_config: PublicConfigProjection
  /**
   * Opcional durante a convivência (campo aditivo). A tela lê por `useExperience`;
   * `useStorefrontShell` torna privado o documento que traz versão fora da padrão.
   * Ausente ou vazio = todos os experimentos na versão padrão.
   */
  experience?: ExperienceProjection[]
  /**
   * O selo da versão de teste da equipe (DEV-2026-096). Só vem para quem vê, ou veria sem
   * ter pedido a versão de sempre, alguma versão fora do padrão por ser da equipe. Cliente
   * comum e anônimo: ausente.
   */
  team_preview?: TeamPreviewProjection
}

export interface TeamPreviewProjection {
  /** A pessoa pediu a versão de sempre (vale até sair da conta ou voltar). */
  opted_out: boolean
  /** A frase pronta, em linguagem de gente. */
  message: string
  /** As novidades em teste, sem código de experimento. */
  features: string[]
  /** "Ver a versão de sempre" ou "Voltar à versão de teste". */
  action_label: string
}

export interface ShellResponse {
  shell: StorefrontShellProjection
  cart: CartProjection
}

export interface HomeResponse {
  home: HomeProjection
  cart: CartProjection
}

export interface AuthSessionResponse {
  is_authenticated: boolean
  customer_ref: string
  customer_name: string
  customer_phone: string
  customer_email: string
  requires_welcome?: boolean
  // O gate de boas-vindas abre por duas perguntas independentes; a tela mostra só o que falta.
  welcome_asks_name?: boolean
  welcome_asks_marketing?: boolean
  welcome_suggested_name?: string
}

export interface MenuResponse {
  catalog: CatalogProjection
  cart: CartProjection
}

export interface CatalogResponse {
  catalog: CatalogProjection
}

export interface ProductResponse {
  product: ProductDetailProjection
  // A leitura pública não inclui sacola; o shell continua sendo seu dono.
  cart?: CartProjection
}

export interface CartResponse {
  cart: CartProjection
  // O relógio do servidor na hora da resposta (só na leitura da sacola).
  server_now_iso?: string
}

export interface ReorderConflictItemProjection {
  sku: string
  name: string
  qty: number
}

export interface ReorderConflictCopyProjection {
  title: CopyEntryProjection
  message: CopyEntryProjection
  current_cart_label: CopyEntryProjection
  previous_order_label: CopyEntryProjection
  append_help: CopyEntryProjection
  replace_help: CopyEntryProjection
  replace_ack_label: CopyEntryProjection
  cancel_label: CopyEntryProjection
}

export interface ReorderConflictProjection {
  detail: string
  error_code: 'cart_not_empty'
  order_ref: string
  cart: CartProjection
  items: ReorderConflictItemProjection[]
  copy: ReorderConflictCopyProjection
  actions: Action[]
}

export interface CartMutationResponse {
  ok: true
  action: 'add' | 'update' | 'remove'
  sku: string
  line: {
    sku: string
    line_id: string | null
    qty: number
    unit_price_q: number
    line_total_q: number
    line_total_display: string
    name: string
  }
  summary: {
    count: number
    subtotal_q: number
    subtotal_display: string
    grand_total_q: number
    grand_total_display: string
    minimum_order_progress: MinimumOrderProgressProjection | null
    checkout_enabled: boolean
  }
  cart: CartProjection
}

export interface ProductMutationMeta {
  sku: string
  name: string
  price_q: number
  price_display: string
  image_url: string | null
  // O dia do "Para quando?" do cardápio (OC-33 B1, AAAA-MM-DD): vai com o
  // Adicionar, e a reserva cai nele. Ausente fora do cardápio da variante B.
  date?: string
}

// Alternativa em estoque oferecida quando o item escolhido falta. O backend
// (shop/services/substitutes.py::find) já entrega tudo o que o swap em 1 toque
// precisa: target_qty é a quantidade a adicionar; can_order decide se a ação age.
export interface SubstituteProjection {
  sku: string
  name: string
  price_q: number
  price_display: string | null
  image_url: string | null
  available_qty: number | null
  can_order: boolean
  target_qty: number | null
  reason?: string
}

export interface PaymentMethodProjection {
  ref: string
  label: string
  is_default: boolean
}

export interface PaymentConstraintProjection {
  provider: string
  environment: string
  mode: string
  is_test: boolean
  max_amount_q: number
  max_amount_display: string
  message: string
}

export type PaymentConstraintsProjection = Partial<Record<string, PaymentConstraintProjection>>

export interface PickupSlotProjection {
  ref: string
  label: string
  starts_at: string
  enabled: boolean
  reason: string
  is_earliest: boolean
}

export interface SavedAddressProjection {
  id: number
  label: string
  label_key?: 'home' | 'work' | 'other' | string
  label_custom?: string
  formatted_address: string
  complement: string
  delivery_instructions: string
  is_default: boolean
  route?: string
  street_number?: string
  neighborhood?: string
  city?: string
  state_code?: string
  postal_code?: string
  latitude?: number | null
  longitude?: number | null
  place_id?: string | null
}

export interface StructuredAddressProjection {
  formatted_address?: string
  route?: string
  street_number?: string
  neighborhood?: string
  city?: string
  state_code?: string
  postal_code?: string
  country?: string
  country_code?: string
  latitude?: number | null
  longitude?: number | null
  place_id?: string | null
  coordinates_source?: 'pin' | 'geocoded' | 'saved'
}

export interface Action {
  ref: string
  kind: 'mutation' | 'link' | 'external' | 'copy' | 'instruction' | string
  label: string
  priority: 'primary' | 'secondary' | 'danger' | 'quiet' | string
  enabled: boolean
  reason: string
  method: string
  href: string
  payload_schema: Record<string, unknown>
  idempotency: 'none' | 'recommended' | 'required' | string
  confirmation: Record<string, unknown>
  /** O que a ação `copy` copia (o copia-e-cola do Pix); vazio nas demais. */
  value?: string
}

export interface CheckoutCopyProjection {
  when_required: string
  switch_account_title: string
  switch_account_message: string
  switch_account_confirm: string
  switch_account_keep: string
  loyalty_savings_prefix: string
}

export interface CheckoutProjection {
  copy: CheckoutCopyProjection
  cart: CartProjection
  customer_phone: string
  customer_name: string
  is_authenticated: boolean
  requires_authentication: boolean
  auth_action: Action | null
  saved_addresses: SavedAddressProjection[]
  preselected_address_id: number | null
  payment_methods: PaymentMethodProjection[]
  payment_constraints?: PaymentConstraintsProjection
  default_payment_method: string
  actions: Action[]
  fulfillment_options: Array<'pickup' | 'delivery' | string>
  default_fulfillment_type: 'pickup' | 'delivery'
  has_pickup: boolean
  has_delivery: boolean
  pickup_slots: PickupSlotProjection[]
  earliest_slot_ref: string | null
  /** Hoje, as meias horas que ainda dão (`half_hour`); encomenda, os turnos da casa (`canonical`). */
  pickup_grid: 'half_hour' | 'canonical'
  /** Janelas de entrega da data pedida: a grade da concierge, conferida no commit. */
  delivery_windows: PickupSlotProjection[]
  earliest_delivery_window_ref: string | null
  loyalty_balance_q: number
  loyalty_value_display: string | null
  max_preorder_days: number
  closed_dates_json: string
  is_debug: boolean
  support_whatsapp_url: string
  pickup_hint: string
  delivery_hint: string
  group_savings_message: string
  card_provider: string
  // Cartões de teste do Stripe. Vem VAZIO fora do modo de teste — o backend
  // deriva isso da chave (`pk_test_`), então chave live não manda os números.
  stripe_test_cards: StripeTestCard[]
  default_ddd: string
  available_dates: string[]
  closed_weekdays: number[]
  // Hoje é dia de loja aberta e as retiradas e entregas de hoje já acabaram:
  // "Hoje" não vem em `available_dates` e a tela diz por quê.
  today_over?: boolean
  // O "hoje" da loja (ISO), no fuso dela: a tela calcula "hoje", "amanhã" e os
  // limites do calendário a partir daqui, não do relógio do aparelho.
  today?: string
  // A frase do dinheiro de cada forma de pagamento, para a revisão: paga agora,
  // até quando a loja confirma e o que acontece se não confirmar. Vazio quando
  // não há prazo a prometer.
  money_notices?: Array<{ method: string, text: string }>
  // NOTA DA ENTREGA: toda entrega pede CPF/CNPJ. `prefill_tax_id` é o documento
  // que já vem no campo (do cadastro ou da última entrega); `prefill_tax_id_source`
  // diz de onde (`document` | `last_delivery`). Vazios quando a casa não conhece.
  prefill_tax_id?: string
  prefill_tax_id_source?: '' | 'document' | 'last_delivery'
  // A pessoa é conhecida e o cadastro dela ainda não tem documento: a tela pode
  // PERGUNTAR "guardar no seu cadastro?" (desmarcada).
  offer_save_tax_id?: boolean
}

export interface StripeTestCard {
  label: string
  number: string
  hint: string
}

export interface CheckoutResponse {
  checkout: CheckoutProjection
}

export interface CheckoutMutationResponse {
  convenience_pending?: string[]
  order_ref: string
  status: string
  next_url?: string
}

export interface TrackingPromiseProjection {
  state: string
  title: string
  message: string
  tone: 'success' | 'warning' | 'danger' | 'info' | string
  deadline_at: string | null
  deadline_kind: string | null
  timer_mode: string
  deadline_action: string
  requires_active_notification: boolean
  footnote: string
  notification_topic: string | null
  actions: Action[]
  // Bloco de pagamento inline (PAYMENT-TRACKING-MERGE): a tela de pagamento
  // deixou de existir. Preenchido só nos degraus com o que pagar.
  payment_method: string
  // Rótulo humano do método, resolvido pelo registro omotenashi (editável no
  // Admin) — dono único do nome, o mesmo que o checkout mostra.
  payment_method_label: string
  pix_qr_code: string | null
  pix_copy_paste: string | null
  pix_expires_at: string | null
  checkout_url: string | null
  fulfillment_wait_kind: string
  fulfillment_wait_until: string | null
}

export interface OrderProgressStepProjection {
  label: string
  key: string
  state: 'completed' | 'current' | 'pending' | 'cancelled' | string
  timestamp_display: string | null
}

export interface TimelineEventProjection {
  label: string
  event_type: string
  timestamp_display: string
}

export interface OrderItemProjection {
  sku: string
  name: string
  qty: number
  unit_price_display: string
  total_display: string
  // O valor cheio riscado ao lado, quando a promoção do produto abateu a linha
  // (dono, 16/11/2026). Vazio sem promoção.
  full_total_display?: string
}

export interface TrackingFulfillmentProjection {
  status: string
  status_label: string
  tracking_label: string
  tracking_code: string | null
  tracking_url: string | null
  carrier: string | null
  dispatched_at: string | null
  delivered_at: string | null
}

export interface PickupInfoProjection {
  heading: string
  address: string
  opening_hours: string
  directions_label: string
  directions_url: string | null
  /** O horário combinado ("hoje · 19:30 às 20:00"), ou null sem horário escolhido. */
  when_display: string | null
}

export interface TrackingCopyProjection {
  stale_cta: string
  page_kicker: string
  order_ref_label: string
  menu_label: string
  support_label: string
  progress_heading: string
  live_badge: string
  polling_badge: string
  finished_badge: string
  items_heading: string
  total_label: string
  delivery_fee_label: string
  promise_fallback_message: string
  retry_label: string
  not_found_title: string
  not_found_description: string
  rate_limit_title: string
  cancel_success_title: string
  cancel_success_message: string
  cancel_failed_message: string
  cancel_cta: string
  cancel_dialog_title: string
  cancel_dialog_message: string
  cancel_dialog_confirm: string
  cancel_dialog_back: string
  mock_payment_success_title: string
  mock_payment_success_message: string
  mock_payment_failed_title: string
  mock_payment_failed_message: string
  rating_success_title: string
  rating_failed_message: string
  rating_comment_placeholder: string
  rating_comment_aria_label: string
  rating_submit_label: string
  rating_thanks: string
  rating_thanks_title: string
  rating_thanks_celebrate: string
  rating_contact_title: string
  rating_contact_message: string
  rating_contact_done: string
  cancellation_contact_title: string
  cancellation_contact_done_title: string
  cancellation_contact_message: string
  rating_google_title: string
  rating_google_share_title: string
  rating_google_message: string
  rating_google_cta: string
  rating_google_copied: string
  page_meta_description: string
  delivery_heading: string
  // Copy estática do bloco de pagamento inline (Pix/cartão).
  pix_instruction: string
  pix_copy_label: string
  pix_copy_btn: string
  pix_copied: string
  pix_expires_label: string
  pix_pending_note: string
  pix_auto_update_note: string
  card_intro: string
  card_security_note: string
  // Cancelamento pelo estabelecimento: rótulo do motivo.
  cancelled_reason_title: string
  // Fila de espera: cada fase tem a sua voz — esperar, confirmar, sair.
  waitlist_waiting_title: string
  waitlist_waiting_message: string
  waitlist_confirm_cta: string
  waitlist_confirmed_title: string
  waitlist_released_title: string
  waitlist_released_message: string
}

export interface FiscalNote {
  title: string
  number_display: string
  // A chave de acesso em grupos de 4, como no papel.
  access_key_display: string
  // Vazio quando a nota foi cancelada.
  url: string
  link_label: string
  // "Nota de teste, sem valor fiscal." / "Esta nota foi cancelada…" / vazio.
  note: string
}

// O recibo do valor retido de uma encomenda não retirada (#3538). Texto pronto.
export interface RetentionReceipt {
  title: string
  // Razão social (ou nome da loja) e CNPJ.
  issuer_lines: string[]
  order_line: string
  commitment_display: string
  closed_display: string
  // "40% de R$ 89,00" em `calculation_display`, e o resultado em `retained_display`.
  lines: { name: string, qty_display: string, value_display: string, calculation_display: string, retained_display: string }[]
  money_rows: { label: string, value_display: string }[]
  retained_label: string
  retained_display: string
  nature: string
  not_fiscal: string
}

export interface TrackingResponse {
  convenience_pending?: string[]
  ref: string
  status: string
  status_label: string
  status_color: string
  is_preorder: boolean
  when_display: string | null
  copy: TrackingCopyProjection
  promise: TrackingPromiseProjection
  promise_deadline_label: string
  progress_steps: OrderProgressStepProjection[]
  total_display: string
  delivery_fee_display: string | null
  delivery_distance_display: string | null
  is_delivery: boolean
  timeline: TimelineEventProjection[]
  items: OrderItemProjection[]
  delivery_fulfillments: TrackingFulfillmentProjection[]
  pickup_fulfillments: TrackingFulfillmentProjection[]
  fulfillments: TrackingFulfillmentProjection[]
  pickup_info: PickupInfoProjection | null
  actions: Action[]
  is_active: boolean
  server_now_iso: string
  payment_pending: boolean
  payment_expired: boolean
  payment_confirmed: boolean
  // `payment_status` NÃO viaja neste payload: o rótulo humano já carrega o estado,
  // e o nome cru colide com o `payment_status` (enum) do 409 de cancelamento —
  // o mesmo nome com dois significados (ver api/tracking.py::_tracking_payload).
  payment_status_label: string | null
  payment_expires_at: string | null
  // Captura simulada (DEBUG/staging) disponível — mostra a caixa "Simular
  // pagamento" dentro do bloco inline.
  mock_payment_enabled: boolean
  // Cancelamento: o cliente lê o porquê e o destino do dinheiro (nada cobrado,
  // reserva desfeita, devolvido com valor) na própria tela, sem depender da
  // notificação.
  cancellation_note: string
  cancellation_money_line?: string
  // Antes de confirmar o cancelamento: o que acontece com o dinheiro.
  cancel_dialog_money_line?: string
  // O preparo começou: no lugar do cancelar, falar com o responsável.
  // `requested`: o cliente já pediu. `null` antes do preparo e no fim.
  cancellation_contact: {
    requested: boolean
  } | null
  // Depois de avaliar: a ouvidoria (nota até 3) e o convite do Google (toda nota;
  // a política do Google proíbe convidar só quem gostou). `comment` é o que o
  // cliente escreveu, copiado no toque do convite. Ausente/`null` antes de avaliar.
  rating_followup?: {
    comment: string
    google_review_url: string
    contact_offered: boolean
    contact_requested: boolean
  } | null
  // A NFC-e autorizada, para o cliente abrir (a loja online não imprime nem
  // pede e-mail). Ausente/`null` enquanto não há nota.
  fiscal_note?: FiscalNote | null
  retention_receipt?: RetentionReceipt | null
  // Fila de espera: 'none' | 'fermata' | 'confirming' | 'confirmed' |
  // 'released'. Em confirming o deadline é o relógio do cliente.
  waitlist_state: string
  waitlist_deadline: string | null
  waitlist_planned_for_display: string | null
  confirmation_countdown: boolean
  confirmation_expires_at: string | null
  eta_display: string | null
  whatsapp_url: string
  support_url: string
  share_text: string
  /** O pedido já pode ser comemorado: não deve pagamento e não morreu. */
  placement_secured?: boolean
  /** O pedido deve pagamento agora: a tela pede a conferência (POST payment/check). */
  payment_due?: boolean
  share_cta: string
  // O Resumo: a conta inteira (subtotal de etiqueta, descontos, entrega, total)
  // e o que o cliente informou no checkout. `schedule_display` é o combinado
  // (data e janela) sempre que houve janela, não só na encomenda.
  subtotal_display?: string
  discount_lines?: { label: string, amount_display: string }[]
  schedule_display?: string | null
  gift?: { recipient_name: string, message: string } | null
  tax_id_display?: string
  customer_notes?: string
  delivery_address?: string
  // Como a tela foi aberta (DEV-2026-093): `full` ou `capability` (só o link do
  // aviso). Na capacidade o servidor já abreviou o endereço e tirou cancelar,
  // avaliar e pedir de novo; `login_invite` é o convite que ocupa o lugar deles.
  access_mode?: 'full' | 'capability'
  login_invite?: { message: string, cta_label: string, href: string } | null
  is_debug: boolean
  last_updated_iso: string
  last_updated_display: string
  stale_after_seconds: number
}

export interface RemoteConversationProjection {
  order_ref: string
  order_status: string
  channel_ref: string
  source_projection: 'tracking' | 'payment' | string
  state: string
  title: string
  message: string
  tone: 'success' | 'warning' | 'danger' | 'info' | string
  actions: Action[]
  deadline_at: string | null
  items_summary: string[]
  total_display: string
  tracking_url: string
  payment_url: string | null
  supports_access_link: boolean
  requires_payment_gate: boolean
}

// ── Conta (Arc 9) ─────────────────────────────────────────────────────────
// Contrato dos endpoints /api/v1/account/* (SAGRADO). A UI deriva apresentação
// em presentation/account.ts; nada de inventar estado.

export interface AccountLoyaltyTransaction {
  points: number
  description: string
  date_display: string
  is_credit: boolean
}

export interface AccountLoyalty {
  tier?: string
  tier_display: string
  points_balance: number
  stamps_current: number
  stamps_target: number
  stamps_completed?: number
  stamps_range: number[]
  transactions: AccountLoyaltyTransaction[]
}

export interface AccountOrderRef {
  ref: string
  created_at_display: string
  total_display: string
  status_label: string
  item_count: number
  actions?: Action[]
}

export interface AccountFoodPreference {
  key: string
  label: string
  is_active: boolean
  // false: a loja ainda não tem o dado que responde por ela, e a Conta diz isso (#5958).
  changes_menu: boolean
}

export interface AccountNotificationPreference {
  key: string
  label: string
  description: string
  enabled: boolean
  order_notifications_enabled: boolean | null
}

export interface AccountStockAlertSubscription {
  ref: string
  sku: string
  product_name: string
  event_type: 'stock_back' | 'production_ready'
  event_label: string
  active: boolean
  requires_adult_confirmation: boolean
  expires_at: string | null
}

export interface AccountSummaryCopy {
  greeting_prefix: string
  page_title: string
  logout_farewell: string
}

export interface AccountSummary {
  copy: AccountSummaryCopy
  customer_first_name: string
  recent_order_count: number
  active_order_count: number
  total_order_count: number
  active_orders: OrderHistoryItem[]
  last_order: AccountOrderRef | null
  loyalty: AccountLoyalty | null
  food_preferences: AccountFoodPreference[]
  notification_preferences: AccountNotificationPreference[]
  stock_alert_subscriptions: AccountStockAlertSubscription[]
}

export interface AccountProfileCopy {
  section_title: string
  name_label: string
  name_field: string
  first_name_field: string
  last_name_field: string
  email_field: string
  birthday_field: string
  phone_field: string
  edit_cta: string
  missing_value: string
}

export interface AccountProfile {
  ref: string
  name: string
  first_name: string
  last_name: string
  phone: string
  email: string
  birthday: string
  copy?: AccountProfileCopy
}

export interface OrderHistoryItem {
  ref: string
  status: string
  status_label: string
  status_color?: string
  status_tone?: 'info' | 'warning' | 'success' | 'danger' | 'neutral' | string
  is_active?: boolean
  total_display: string
  item_count?: number
  created_at_display?: string
  actions?: Action[]
}

export interface EmptyStateCopy {
  title: string
  message: string
}

export interface OrderHistoryResponse {
  orders: OrderHistoryItem[]
  counts?: { total: number, active: number }
  copy: { empty: EmptyStateCopy }
}

export interface AddressListCopy {
  empty_title: string
  empty_message: string
}

export interface AddressListResponse {
  addresses: SavedAddressProjection[]
  copy: AddressListCopy
}

export interface AccountDeviceProjection {
  id: string
  label: string
  created_at: string | null
  created_at_display: string
  last_used_at: string | null
  last_used_at_display: string
  /**
   * "Londrina, PR · Brasil", ou "" quando a leitura do IP não foi confiável o bastante
   * para nomear a cidade. Vazio é comum e legítimo — não trate como erro nem preencha
   * com "Local desconhecido". Derivado no servidor a partir de base LOCAL, nunca gravado.
   */
  approximate_city: string
  is_current: boolean
}

export interface AccountDeviceCopy {
  page_message: string
  empty_title: string
  empty_message: string
  current_badge: string
  last_used_prefix: string
  near_prefix: string
  registered_prefix: string
  revoke_cta: string
  revoke_all_cta: string
  revoke_confirm: string
  revoke_all_confirm: string
  unknown_label: string
  delete_warning: string
}

export interface AccountDeviceResponse {
  devices: AccountDeviceProjection[]
  copy: AccountDeviceCopy
  privacy_requests_available?: boolean
}

export interface AccountAccessProjection {
  id: string
  device_label: string
  method_label: string
  approximate_city: string
  created_at: string | null
  created_at_display: string
  is_active: boolean
  is_current: boolean
}

export interface AccountAccessResponse {
  accesses: AccountAccessProjection[]
}

// POST/DELETE /api/v1/account/favorites/<sku>/. `is_notify_subscribed` é o sino
// DEPOIS do gesto; `stock_alert_noted` diz se este favorito criou o aviso.
export interface FavoriteToggleResponse {
  ok: boolean
  is_favorite: boolean
  is_notify_subscribed: boolean
  stock_alert_noted: boolean
}

export interface FavoritesResponse {
  items: CatalogItemProjection[]
  // Copy de empty-state (backend); opcional + fallback na própria tela.
  copy?: { empty?: EmptyStateCtaCopy | null }
}

/** Projeção das páginas legais — ver `shopman/storefront/presentation/legal.py`.
 *
 * A lista de operadores e a data vêm do servidor de propósito: texto que copia a
 * verdade envelhece em silêncio, e foi exatamente o que aconteceu com a lista antiga.
 */
export interface LegalProcessorProjection {
  name: string
  role: string
  shares: string
}

export interface LegalProjection {
  version: string
  updated_at: string
  processors: LegalProcessorProjection[]
}

export interface ProductRecommendationsProjection {
  sku: string
  items: CatalogItemProjection[]
  heading: string
}

export interface ProductRecommendationsResponse {
  recommendations: ProductRecommendationsProjection
}
