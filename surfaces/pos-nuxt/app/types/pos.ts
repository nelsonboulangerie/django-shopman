import type { PosPaymentCollection, PosPaymentMethod } from "~/generated/posContract";

export interface Action {
  ref: string;
  kind: string;
  label: string;
  priority: "primary" | "secondary" | "quiet" | string;
  enabled: boolean;
  reason: string;
  href: string;
  method: string;
  payload_schema: Record<string, unknown>;
  idempotency: string;
  confirmation: Record<string, unknown>;
}

export interface POSProductProjection {
  sku: string;
  name: string;
  /** A estação da cozinha para onde o produto vai quando a linha é enviada
   *  (roteamento real); "" ou ausente = não vai à cozinha. */
  kitchen_station?: string;
  /** A estação tem o envio automático ligado: a linha nova vai sozinha. */
  kitchen_auto_fire?: boolean;
  /** A estação é de preparo (feito na hora). No balcão, só este vai à cozinha ao finalizar. */
  kitchen_prep?: boolean;
  /** O preço que o motor cobra AGORA (com a Hora da Xepa aberta, já descontado). */
  price_q: number;
  price_display: string;
  /** A etiqueta cheia, para riscar ao lado do preço; 0/"" = sem desconto agora. */
  list_price_q?: number;
  list_price_display?: string;
  /** O nome do desconto que vale agora (ex.: "Hora da Xepa"). */
  discount_label?: string;
  collection_ref: string
  // Apresentação da coleção primária (Collection.metadata): cor hex da paleta
  // NB e nome de ícone Lucide — vestem o tile sem foto. Vazio sem configuração.
  collection_color: string
  collection_icon: string;
  image_url: string;
  /** Código de barras da embalagem, para o leitor do balcão. Vazio no que a
   *  casa faz — pão não tem código de barras. */
  gtin?: string;
  /** Esgotado no escopo do canal do PDV: tile visível porém inerte. */
  sold_out?: boolean;
  /** Motivo do bloqueio quando não é o genérico "Esgotado" (ex.: "Sem caixa"). */
  sold_out_reason?: string;
  /** Unidades que a casa ainda promete hoje (só com pronto na prateleira); `null` = não diz. */
  units_left?: number | null;
  /** O item está ACABANDO (DEV-2026-077): o saldo chegou à porcentagem do SKU.
   *  Só então o tile mostra o saldo à vista; fora disso, no hover e no foco. */
  running_low?: boolean;
  /** Há lote de HOJE ainda não fechado (DEV-2026-1673): quantas estão prontas na
   *  vitrine e o instante (ISO, fuso da casa) em que o lote chega a ela. Sem lote:
   *  `null`. Com lote e sem hora à frente (atrasado, sem previsão): a hora é "". */
  shelf_left?: number | null;
  batch_ready_at?: string;
  /** Encomenda para outro dia sem lote planejado do item na data (WP-E3): o item
   *  entra, como pedido à Produção, e esta é a frase que a tela diz. Vazio fora disso. */
  unplanned_note?: string;
  /** Vendido por peso: `price_q` é o preço DO QUILO, e tocar o tile pede o valor
   *  da etiqueta (ou o peso) em vez de somar uma unidade. */
  sold_by_weight?: boolean;
  /** Cartão de escolha (`metadata["choice_group"]`, escrito no Admin): produtos
   *  com o mesmo nome viram UM tile na grade, que abre a escolha entre eles.
   *  Vazio = tile próprio. */
  choice_group?: string;
  /** O rótulo do que se escolhe no cartão de escolha (ex.: "Sabor"). "" quando
   *  o Admin não deu nome: o diálogo fica como sempre foi. */
  choice_group_label?: string;
  /** Escolhas no produto (sabor obrigatório, adicionais com preço). `[]` quando
   *  não tem: o toque soma uma unidade, como sempre. Com grupo, o toque abre a
   *  escolha. */
  option_groups?: POSProductOptionGroup[];
}

/** Uma opção de um grupo de escolha do produto. */
export interface POSProductOption {
  ref: string;
  label: string;
  /** Acréscimo por unidade, em centavos (0 = não muda o preço). */
  price_q: number;
  /** `false` = existe, mas está fora hoje: aparece desabilitada. */
  available: boolean;
}

/** Grupo de escolha do produto: `min` obrigatórias (0 = opcional), até `max`. */
export interface POSProductOptionGroup {
  ref: string;
  label: string;
  min: number;
  max: number;
  options: POSProductOption[];
}

/** A escolha gravada na linha. O servidor só lê `group` e `ref`; o resto é para
 *  a tela não precisar reabrir o catálogo. */
export interface POSCartItemOption {
  group: string;
  ref: string;
  group_label: string;
  name: string;
  unit_price_q: number;
}

/** O que o operador digitou numa linha vendida por peso. `weight_g` é sempre o
 *  peso resolvido (a quantidade da linha é `weight_g / 1000` kg). */
/** Como ler a etiqueta da balança (EAN-13 de prefixo 2), por loja
 *  (`Shop.defaults.pos.scale_label`). `codes`: código da balança → SKU. */
export interface POSScaleLabelFormat {
  code_digits: number;
  value_digits: number;
  codes: Record<string, string>;
}

export interface POSWeighedEntry {
  entry: "label" | "weight";
  label_q?: number;
  weight_g: number;
}

export interface POSCollectionProjection {
  ref: string;
  name: string;
}

export interface POSPaymentMethodProjection {
  ref: PosPaymentMethod | string;
  label: string;
  /** Em quais modos do PDV a forma aparece. `link` é só `order` (Encomendas). */
  sales_modes?: Array<"counter" | "order">;
}

export interface POSPaymentConstraintProjection {
  provider: string;
  environment: string;
  mode: string;
  is_test: boolean;
  max_amount_q: number;
  max_amount_display: string;
  message: string;
}

export type POSPaymentConstraintsProjection = Partial<Record<string, POSPaymentConstraintProjection>>;

export interface POSFulfillmentOptionProjection {
  ref: "pickup" | "delivery";
  label: string;
  description: string;
  requires_address: boolean;
}

/**
 * O ESTADO da NFC-e desta venda, dito pelo servidor no fechamento e na lista de
 * últimas vendas. O botão "Imprimir DANFE" era oferecido por PREVISÃO
 * (`fiscal_expected`) e o endpoint respondia 409 até a nota autorizar — no Pix,
 * durante TODA a espera. Opcional porque o backend pode chegar depois: sem ele a
 * tela deriva de `fiscal_expected` (`queued` / `not_expected`).
 */
/** O vocabulário de `fiscal_service.FISCAL_STATES`. `awaiting_pickup`/`awaiting_delivery`:
 *  encomenda paga antes — a nota sai na saída da mercadoria (decisão de 26/09/2026).
 *  `not_issued`: venda cancelada sem nenhuma tentativa de emissão, a nota não sai (#3130). */
export type PosFiscalState =
  | "not_expected"
  | "queued"
  | "awaiting_payment"
  | "awaiting_pickup"
  | "awaiting_delivery"
  | "authorized"
  | "failed"
  | "not_issued";

export interface POSPaymentCollectionProjection {
  ref: PosPaymentCollection;
  label: string;
  description: string;
  fulfillment_types: Array<"pickup" | "delivery">;
  payment_method_refs: string[];
}

export interface POSCheckoutOptionProjection {
  ref: string;
  label: string;
  description: string;
}

export interface POSCheckoutFieldProjection {
  ref: string;
  payload_key: string;
  section_ref: string;
  label: string;
  input_type: string;
  required: boolean;
  required_when: Record<string, unknown>;
  placeholder: string;
  help_text: string;
  max_length: number;
  options: POSCheckoutOptionProjection[];
  capability_ref: string;
}

export interface POSCheckoutSectionProjection {
  ref: string;
  label: string;
  description: string;
  field_refs: string[];
}

// Sub-objetos do mapa `capabilities` do contrato de checkout. Só os campos que a
// superfície lê são tipados; o index signature preserva as demais chaves (o servidor
// pode carregar mais) e mantém cada capability atribuível a `Record<string, unknown>`.
/** Uma cédula ou moeda que o balcão pode pedir como troco. */
export interface POSChangeDenomination {
  /** Valor em centavos — é o que viaja na API. */
  q: number;
  /** Como se lê no botão: "20", "0,50". */
  label: string;
  /** Só o desenho do botão: cédula é retangular, moeda é redonda. */
  shape: "note" | "coin";
}

export interface POSCashManagementCapability {
  movement_kinds?: string[];
  /**
   * Motivos por tipo de movimento. SAÍDA pergunta para onde o dinheiro foi;
   * ENTRADA vem com lista vazia de propósito — "entrada de caixa" já é a
   * resposta inteira. Quem exige o motivo da saída é o servidor.
   */
  movement_reasons?: Record<string, string[]>;
  /** A lista vem do SERVIDOR para não existirem duas listas de dinheiro. */
  change_denominations?: POSChangeDenomination[];
  requires_open_shift_for_sale?: boolean;
  /** Venda sem conexão ainda na fila do dispositivo barra o fechamento do caixa. */
  blocks_close_when_offline_queue_pending?: boolean;
  [key: string]: unknown;
}
export interface POSKitchenHandoffCapability {
  fire_action_ref?: string;
  [key: string]: unknown;
}
export interface POSTabManipulationCapability {
  rename_action_ref?: string;
  [key: string]: unknown;
}
export interface POSSaleCorrectionCapability {
  cancel_recent_action_ref?: string;
  max_age_minutes?: number;
  [key: string]: unknown;
}
export interface POSCheckoutCapabilities {
  cash_management?: POSCashManagementCapability | null;
  kitchen_handoff?: POSKitchenHandoffCapability | null;
  tab_manipulation?: POSTabManipulationCapability | null;
  sale_correction?: POSSaleCorrectionCapability | null;
  /** Pedir o comprovante ("Impressa?" / "Por e-mail?") é pedir a NOTA? Quando a
   *  regra fiscal lê esses canais e emite, a tela promete que o papel e o e-mail
   *  saem; sem isso eles só saem quando outra regra (CPF, cartão, Pix) emitir.
   *  ⚠️ Mora em `capabilities`, ao lado de `supports_fiscal_document` — é onde
   *  o servidor publica. Lida no topo do contrato, ela vinha sempre `undefined`
   *  e a tela dizia ao operador que o papel NÃO pedia a nota. Ausente é "não
   *  promete". */
  receipt_requests_emission?: boolean;
  [key: string]: unknown;
}

export interface POSCheckoutContractProjection {
  intent_version: string;
  allowed_payload_keys: string[];
  sections: POSCheckoutSectionProjection[];
  fields: POSCheckoutFieldProjection[];
  receipt_channels: POSCheckoutOptionProjection[];
  tender_methods: POSCheckoutOptionProjection[];
  cash_tender_delta_presets_q: number[];
  discount_types: POSCheckoutOptionProjection[];
  discount_reasons: POSCheckoutOptionProjection[];
  customer_memory_actions: POSCheckoutOptionProjection[];
  // O tipo detalhado existia e não estava ligado aqui: `Record<string, unknown>`
  // fazia cada leitura virar `unknown` e obrigava um cast na chamada. O gate da
  // antesala ("sem turno aberto não há venda") lia daí — se o contrato mudasse a
  // chave, ele receberia `undefined` em silêncio e a antesala nunca dispararia.
  capabilities: POSCheckoutCapabilities;
}

/**
 * Um pedido de troco pendente, à espera de alguém trazer.
 *
 * O troco não sai andando: o operador pede, o gerente traz, e a troca acontece
 * no balcão à vista de todos. Nada aqui é dinheiro do fechamento — trocar é net
 * zero, o total da gaveta não muda.
 */
export interface POSChangeRequestProjection {
  ref: string;
  amount_q: number;
  /** Vazio só em linha antiga do livro — o livro é imutável e guarda o que já foi. */
  amount_display: string;
  /** Cédulas/moedas pedidas, em centavos, do maior para o menor. Vazio = "me traz o valor". */
  denominations: number[];
  note: string;
  requested_by: string;
  requested_at: string;
}

/**
 * Um pedido cancelado cujo dinheiro ainda não saiu de nenhuma gaveta.
 *
 * Cancelar não é devolver: o gestor cancela às 22h e ninguém abriu gaveta. A
 * pendência fica na antesala até alguém com turno aberto entregar as notas.
 */
export interface POSPendingCashRefundProjection {
  order_ref: string;
  amount_q: number;
  amount_display: string;
  customer_name: string;
  cancelled_at: string;
  /**
   * "cancelled" / "returned" (venda cancelada ou devolvida inteira: devolve tudo) ·
   * "not_picked_up" (pedido pronto que o cliente não veio buscar: devolve só o que
   * não ficou com a loja) ·
   * "partial_return" (devolução de parte da venda) · "reduced" (encomenda que ficou
   * mais barata): esses dois devolvem a diferença.
   */
  reason?: "cancelled" | "not_picked_up" | "returned" | "partial_return" | "reduced";
  reason_label?: string;
}

/**
 * Venda paga na maquininha cujo dinheiro precisa voltar NELA: cancelada,
 * devolvida (toda ou em parte) ou encomenda que ficou mais barata. Estornar na
 * maquininha e registrar; só o "Estornei" grava o estorno.
 */
/**
 * Um item de venda sem conexão "a conferir": o catálogo não explica o preço
 * cobrado. A venda entrou; o turno só fecha com o gerente.
 */
export interface POSOfflineReviewSaleProjection {
  order_ref: string;
  sku: string;
  name: string;
  qty_display: string;
  /** "R$ 12,00"; "" quando o catálogo não tinha o item. */
  catalog_price_display: string;
  charged_price_display: string;
  operator: string;
  /** "14:32". */
  captured_at_display?: string;
}

export interface POSPendingCardMachineRefundProjection {
  order_ref: string;
  amount_q: number;
  amount_display: string;
  customer_name: string;
  method_label: string;
  /** "cancelled" · "not_picked_up" · "returned" · "partial_return" · "reduced". */
  reason?: "cancelled" | "not_picked_up" | "returned" | "partial_return" | "reduced";
  /** "Venda cancelada" · "Pedido não retirado" · "Venda devolvida" · "Devolução de parte da venda" · "Encomenda ficou mais barata". */
  reason_label?: string;
  /** Como achar a transação na maquininha: "Aprovado em 13/10 às 14:32 · NSU 123456". */
  lookup_display?: string;
}

/**
 * Um cliente com conta na casa e saldo em aberto (Σ das vendas "em conta" ainda
 * não acertadas, derivado do Payman; nunca tabela de saldo).
 */
export interface POSAccountBalanceProjection {
  customer_ref: string;
  customer_name: string;
  balance_q: number;
  balance_display: string;
  intents: number;
  oldest_at: string;
}

/** Uma coisa pendurada que quem fecha o caixa vê pelo nome (WP-E11). */
export interface POSClosePendencyProjection {
  key: string;
  kind: "kitchen_tab" | "change_request" | "cash_refund" | string;
  /** "Comanda 7" · "Troco de R$ 50,00" · "Devolução da venda PDV-…" */
  label: string;
  detail: string;
}

export interface POSCashRuntimeProjection {
  has_open_shift: boolean;
  shift_id: number | null;
  terminal_ref: string;
  terminal_label: string;
  operator_username: string;
  opened_at: string;
  /** Quem ABRIU a gaveta; `operator_username` é quem opera agora (PDV-19). */
  opened_by_username?: string;
  status?: "open" | "closed" | string;
  /**
   * Pode ver a APURAÇÃO (esperado, contado, diferença, faturamento)?
   *
   * `false` para quase todo mundo, de propósito — inclusive para o gerente.
   * Quem sabe o esperado não conta às cegas: confere um gabarito.
   */
  can_audit_cash?: boolean;
  /** Só os PENDENTES: atendido e cancelado ficam na trilha do turno, não na tela. */
  pending_change_requests?: POSChangeRequestProjection[];
  /** Devoluções em dinheiro de vendas canceladas, à espera de uma gaveta aberta. */
  pending_cash_refunds?: POSPendingCashRefundProjection[];
  pending_card_machine_refunds?: POSPendingCardMachineRefundProjection[];
  /** Vendas sem conexão deste turno a conferir: o fechamento só sai com o gerente. */
  offline_review_sales?: POSOfflineReviewSaleProjection[];
  /**
   * O que ficou pendurado e o fechamento confere (WP-E11): comanda que foi à
   * cozinha e não foi paga, troco pedido e não atendido, devolução em dinheiro
   * não feita. O fechamento devolve as `key` mostradas (`acknowledged_pending`).
   */
  close_pendencies?: POSClosePendencyProjection[];
  /** Contas na casa com saldo em aberto: quem está com a gaveta aberta recebe o acerto. */
  account_balances?: POSAccountBalanceProjection[];
  /**
   * Sugestão FIXA de fundo de troco para a abertura guiada (config do
   * terminal, escolhida pelo gestor no Admin). Nunca derivada do contado ou
   * do esperado de turnos — o regime de contagem cega não vaza por aqui.
   */
  default_float_q?: number;
  /** "R$ 200,00"; "" quando não configurado. */
  default_float_display?: string;
  /**
   * Dispositivos com confiança válida NESTE balcão. Vários no mesmo terminal
   * dividem gaveta e turno (D-007). Informação, não bloqueio.
   */
  station_devices?: number;
  /**
   * A gaveta abriu num dia anterior e ninguém fechou: as vendas de hoje entram no
   * caixa daquele dia. A venda não para; a tela avisa com o dia e o que fazer.
   */
  opened_before_today?: boolean;
  /** "14/12": o dia em que a gaveta abriu; "" sem turno aberto. */
  opened_day_display?: string;
}

export interface POSAddressAutocompleteProjection {
  enabled: boolean;
  provider: "google_places" | string;
  public_api_key: string;
  language: string;
  region: string;
  countries: string[];
  types: string[];
  fields: string[];
  structured_fields: string[];
  reverse_geocode_action_ref: string;
  shop_latitude: number | null;
  shop_longitude: number | null;
  bias_radius_m: number;
  /** A loja confirma o ponto no mapa depois da sugestão (a mesma chave do site). */
  map_confirmation_enabled?: boolean;
}

export interface StructuredAddressProjection {
  formatted_address?: string;
  route?: string;
  street_number?: string;
  neighborhood?: string;
  city?: string;
  state?: string;
  state_code?: string;
  postal_code?: string;
  country?: string;
  country_code?: string;
  latitude?: number | null;
  longitude?: number | null;
  place_id?: string | null;
  complement?: string;
  delivery_instructions?: string;
  reference?: string;
  is_verified?: boolean;
}

export interface SavedAddressProjection extends StructuredAddressProjection {
  id: number;
  label: string;
  label_key: string;
  label_custom: string;
  formatted_address: string;
  complement: string;
  delivery_instructions: string;
  is_default: boolean;
}

export interface POSCustomerMemoryProjection {
  total_orders: number;
  average_order_display: string;
  favorite_product: string;
  favorite_item: Record<string, unknown>;
  last_order_items: Array<Record<string, unknown>>;
}

export interface POSCustomerLookupProjection {
  ref: string;
  name: string;
  phone: string;
  email: string;
  /** CPF/CNPJ do cadastro — valor padrão do "CPF na nota"; editável por venda. */
  tax_id: string;
  /** O cliente já optou antes: pré-marca o checkout (editável por venda). */
  fiscal_prefs: { cpf_na_nota?: boolean; email_receipt?: boolean };
  /** Observações do balcão — editável no painel do cliente. */
  notes: string;
  /** Restrições alimentares — dado de SEGURANÇA: chip de alerta. */
  dietary_restrictions: string;
  /** "15/05"; os bools dirigem o chip do mês e o aviso do DIA. */
  birthday_display: string;
  is_birthday_today: boolean;
  is_birthday_month: boolean;
  /** Promoção de aniversariante ATIVA (Core aplica sozinha no reprice). Vazio = nenhuma. */
  birthday_promo_label: string;
  /** A faixa de preço do cliente (`PriceTier.ref`) — é ela que decide o preço. */
  price_tier: string;
  is_staff: boolean;
  default_address: SavedAddressProjection | null;
  saved_addresses: SavedAddressProjection[];
  memory: POSCustomerMemoryProjection;
  /** Conta na casa: só o Admin liga; sem ela o PDV nem mostra "Em conta". */
  house_account?: boolean;
  /** Quanto o cliente deve hoje (centavos), quando tem conta. */
  account_balance_q?: number;
  /** O desconto do GRUPO do cliente no balcão ("Aliança Francesa · 10%"). O Core
   *  o aplica sozinho no reprice; aqui ele só ganha nome. Vazio = nenhum. */
  group_discount_label?: string;
}

export interface POSCustomerLookupResponse {
  customer: POSCustomerLookupProjection | null;
  /** Só no resolve: o cadastro foi CRIADO agora (true) ou encontrado (false). */
  created?: boolean;
}

/** A unificação de dois cadastros pedida pelo balcão — `target` sobrevive. */
export interface POSCustomerMergeResponse {
  ok: boolean;
  customer: POSCustomerLookupProjection | null;
  merge: {
    source_ref: string;
    target_ref: string;
    /** O comprovante para desfazer dentro da janela. */
    audit_id: string;
    undo_deadline: string;
    migrated: {
      contact_points: number;
      identifiers: number;
      addresses: number;
      orders: number;
      loyalty: boolean;
    };
  };
}

export interface POSCustomerSearchResult {
  ref: string;
  name: string;
  phone: string;
  document: string;
  email: string;
}

export interface POSCustomerSearchResponse {
  results: POSCustomerSearchResult[];
}

export interface POSTerminalComponentProjection {
  key: string;
  label: string;
  /**
   * `deferred` = a resposta existe, mas só a estação alcança quem a tem (o
   * agente do balcão vive na loopback do balcão). O servidor dizer `ready` aí
   * seria repetir a mentira antiga do adapter "simulated".
   */
  status: "ready" | "warning" | "error" | "absent" | "deferred" | string;
  message: string;
}

/** Como ESTE balcão abre a gaveta. `can_kick: false` = abre com a chave. */
export interface POSCashDrawerProjection {
  adapter: "manual" | "agent" | string;
  can_kick: boolean;
  open_on_cash_sale: boolean;
  /** Por que não dá, quando `can_kick` é false. A tela mostra em vez de sumir. */
  reason?: string;
  agent_url?: string;
  token?: string;
  pulse?: { pin: number; on_ms: number; off_ms: number };
  /**
   * Minutos de gaveta aberta ENTRE vendas até virar aviso. `0` desliga.
   *
   * A trava cuida do instante da venda; isto cobre a hora morta, quando
   * ninguém inicia venda nenhuma e uma gaveta aberta não seria vista por
   * ninguém. Configurável no Admin (regra `pos_drawer_idle_alert`).
   */
  idle_open_alert_minutes?: number;
}

/**
 * Como ESTE balcão IMPRIME. Capacidade separada da gaveta.
 *
 * O agente do dispositivo é o mesmo processo que chuta a gaveta, mas as duas
 * capacidades são ligadas de forma independente no Admin: há balcão com
 * impressora e gaveta de chave. `can_print: false` = não há caminho de bobina
 * nesta estação, e `reason` é a frase DE IMPRESSORA que a tela mostra.
 */
export interface POSDeviceAgentProjection {
  can_print: boolean;
  /** Por que não dá, quando `can_print` é false. Frase de impressora, nunca de gaveta. */
  reason?: string;
  agent_url?: string;
  token?: string;
}

export interface POSOperatorProjection {
  id: number;
  username: string;
  name: string;
}

/** Quem pode ASSINAR uma exceção (sangria, desconto acima do teto).
 *
 * Só identidade: o `username` é o que o servidor exige no contrato
 * `{username, pin}` da aprovação. A projection não publica id nem e-mail, e a
 * tela não tem por que pedi-los. */
export interface POSManagerProjection {
  username: string;
  name: string;
}

export interface POSProjection {
  products: POSProductProjection[];
  collections: POSCollectionProjection[];
  payment_methods: POSPaymentMethodProjection[];
  payment_constraints?: POSPaymentConstraintsProjection;
  fulfillment_options: POSFulfillmentOptionProjection[];
  payment_collections: POSPaymentCollectionProjection[];
  checkout: POSCheckoutContractProjection;
  actions: Action[];
  has_open_cash_session: boolean;
  cash_runtime: POSCashRuntimeProjection;
  terminal_ref: string;
  terminal_label: string;
  terminal_default_fulfillment_type: "pickup" | "delivery" | string;
  terminal_health_status: "ready" | "warning" | "error" | string;
  terminal_components: POSTerminalComponentProjection[];
  cash_drawer?: POSCashDrawerProjection;
  device_agent?: POSDeviceAgentProjection;
  /**
   * O pulso pelo RELAY: o tablet (que não alcança o agente do Balcão) pede ao
   * servidor, e o agente do terminal abre a gaveta. `available` = há caminho;
   * `online` = o agente buscou trabalho há pouco; `reason` = por que não, ou o aviso.
   */
  drawer_relay?: { available: boolean; online: boolean; terminal_label: string; reason: string };
  /**
   * O build do agente do balcão que o servidor entrega (sha256[:8], o mesmo do
   * `/health`). Diferente do que a estação roda = agente desatualizado, e a trava
   * da gaveta diz isso na venda (DEV-2026-1486). Vazio = o servidor não sabe.
   */
  agent_build?: string;
  favorite_collection_refs: string[];
  /** As mesas do Salão de hoje, para o vínculo OPCIONAL comanda × mesa (renomear). */
  seating_spots?: POSSeatingSpotOption[];
  delivery_minimum_q: number;
  delivery_minimum_display: string;
  fiscal_status: "ready" | "warning" | "error" | string;
  fiscal_label: string;
  fiscal_message: string;
  /** A nota na tela (host do Django) abre para QUEM está logado? O servidor
   * decide; a tela não renderiza porta que devolve 404. É consulta — a via do
   * cliente sai na bobina, e essa não depende deste gate. */
  danfe_screen_allowed: boolean;
  /** O operador fecha o dia (Gerente)? Sem isso, o "Fim do dia" não aparece na barra. */
  can_close_day?: boolean;
  /** Hoje pelo relógio da LOJA — o padrão da data de entrega. */
  delivery_today: string;
  /** As janelas de hoje, para o formulário abrir já respondendo. A review
   * assume quando o operador escolhe OUTRA data. */
  delivery_slots_today: Array<{ ref: string; label: string }>;
  /** Os slots CANÔNICOS da casa ("A partir das 9h/12h/15h"), com o rótulo real.
   * Uma comanda salva com `slot-09` para HOJE mostrava o ref cru porque a grade
   * de hoje ainda não tinha sido buscada; o rótulo do servidor resolve primeiro,
   * a humanização (`humanizeWindowRef`) fica de rede. Opcional: pode chegar depois. */
  delivery_slots_canonical?: Array<{ ref: string; label: string; starts_at: string }>;
  operators: POSOperatorProjection[];
  managers: POSManagerProjection[];
  auto_lock_seconds: number;
  // Geometria do rolo declarada pelo terminal; 0 = não declarou e vale o default
  // do print CSS (80mm). Ver presentation/printGeometry.
  terminal_roll_width_mm: number;
  terminal_roll_margin_mm: number;
  // Nome fantasia da loja (Shop singleton): a tela do cliente dá as boas-vindas
  // em nome da LOJA, não do terminal.
  shop_name: string;
  /** Venda por peso: a loja deixa digitar o PESO além do valor da etiqueta
   *  (balança no balcão). Desligado = só valor, e a opção nem aparece. */
  weighed_weight_entry?: boolean;
  /** Como ler a etiqueta da balança: tamanho dos campos e código da balança → SKU. */
  scale_label?: POSScaleLabelFormat;
  /** A loja deixa o balcão vender SEM CONEXÃO (`Shop.pos_offline_sale_enabled`)?
   *  Desligada por padrão até existir NFC-e em contingência: sem rede, o PDV não
   *  cobra nem guarda venda, avisa e espera a conexão voltar. */
  offline_sale_enabled?: boolean;
  /** A janela de desconto por horário (Hora da Xepa); null sem regra para o PDV. */
  price_window?: POSPriceWindowProjection | null;
}

/** A janela de desconto por horário vista na leitura: `next_change_at` é quando
 *  ela abre ou fecha, e a tela relê a projeção nesse instante. */
export interface POSPriceWindowProjection {
  active: boolean;
  label: string;
  discount_percent: number;
  starts_at: string;
  ends_at: string;
  next_change_at: string;
}

/** Só CONTAGENS: o dinheiro do dia não viaja para o balcão (D4, contagem cega). */
export interface POSShiftSummaryProjection {
  count: number;
  pickup_count: number;
  delivery_count: number;
  last_ref: string;
  cod_pending_count: number;
}

export interface POSTabProjection {
  ref: string;
  display_ref: string;
  session_key: string;
  state: "empty" | "in_use" | string;
  status_label: string;
  status_class: string;
  customer_name: string;
  customer_phone: string;
  item_count: number;
  line_count: number;
  total_display: string;
  last_touched_display: string;
  items_preview: string;
  fired?: boolean;
  /** Hora em que a comanda abriu ("21:48"). */
  opened_at_display?: string;
  /** Quem abriu a comanda (primeiro nome); não muda quando outra estação a abre. */
  opened_by_display?: string;
  /** A mesa do Salão vinculada (opcional). */
  seating_spot_ref?: string;
  /** A cozinha terminou tudo o que foi disparado: o balcão chama o cliente. */
  kitchen_ready?: boolean;
}

export interface POSResponse {
  pos: POSProjection;
  shift: POSShiftSummaryProjection;
  tabs: POSTabProjection[];
  operator: POSOperatorProjection | null;
  // O operador ativo recebeu um PIN temporário (reset do gerente) e precisa
  // trocá-lo antes de operar — a lock screen força a troca quando true.
  pin_must_change: boolean;
  /** Este dispositivo pode calcular e cobrar (a régua das mutações de dinheiro). */
  station?: { ready: boolean; reason: "" | "none" | "ambiguous" | "inactive" };
}

export interface POSLineAuthorship {
  created_by?: string;
  created_label?: string;
  created_at?: string;
  updated_by?: string;
  updated_label?: string;
  updated_at?: string;
}

export interface POSCartItem {
  /** Optional server-authored audit data; absent on older projections. */
  authorship?: POSLineAuthorship;
  /** A IDENTIDADE da linha, e a única chave dela. O cliente gera ao criar
   *  (`L-` + 8 caracteres) e o servidor preserva.
   *
   *  ⚠️ Já foi o SKU que fazia esse papel, e o modelo é que estava errado: com
   *  uma linha por SKU, "mais um chá" virava `qty: 2` numa linha já disparada, o
   *  fire deduplicava por `line_id` e o segundo chá nunca era feito. Duas linhas
   *  do mesmo SKU são legítimas — e é o que permite observação, desconto e
   *  estado de cozinha por rodada. */
  line_id: string;
  sku: string;
  name: string;
  price_q: number;
  /** Unidades; na linha pesada, quilos (`weight_g / 1000`) — ver `weighed`. */
  qty: number;
  /** Venda por peso: o que o operador digitou (etiqueta ou peso). A linha
   *  pesada é sempre UMA peça, e o valor é `peso × preço do quilo`. */
  weighed?: POSWeighedEntry | null;
  /** Escolhas no produto. A linha é a mesma só com o mesmo SKU E a mesma
   *  assinatura de escolhas (`optionsSignature`); `price_q` já soma os
   *  acréscimos e `name` já traz o resumo ("Croque Monsieur (+ Ovo frito)"). */
  options?: POSCartItemOption[];
  notes: string;
  fired?: boolean;
  /** QUANTAS unidades desta linha foram à cozinha. A linha vai INTEIRA (não
   *  existe meia-linha), então isto serve a uma pergunta só: detectar SOBRA —
   *  linha enviada com 3 que o operador depois baixou para 1. */
  fired_qty?: number;
  /** Em que pé a COZINHA está com esta LINHA nesta comanda: "" (nada
   *  disparado), "pending", "in_progress", "done", "cancelled". Vem do ticket do
   *  KDS e chega por push (canal SSE `tabs`) — o selo da linha segue o ticket em
   *  vez de congelar no estado do minuto do disparo. */
  kitchen_status?: string;
  /** Os tickets da cozinha que levam esta linha — o card que o toque no selo
   *  abre (estação, itens, disparo, estado, e o "Pronto" da estação sem tela). */
  kitchen_tickets?: POSKitchenTicket[];
  /** Desconto MANUAL desta linha. `value` é percentual em `percent` e REAIS em
   *  `fixed` — a mesma convenção do desconto do pedido. O R$ é POR UNIDADE:
   *  é assim que ele compete com o automático no "maior desconto ganha", que é
   *  medido por unidade contra o preço de etiqueta. */
  discount?: { value: number; reason: string; type?: "percent" | "fixed" };
  /** Desconto AUTOMÁTICO de pricing que venceu a linha (lote/liquidação, happy
   *  hour, grupo de clientes), carimbado pelo kernel e exposto pelo payload da
   *  comanda. Informativo: o `price_q` da linha já vem reduzido. */
  pricing_discount?: { type: string; label: string; amount_q: number; percent: number } | null;
  /** Preço de ETIQUETA por unidade, antes de qualquer desconto. Igual a
   *  `charged_price_q` quando não houve desconto nenhum. */
  list_price_q?: number;
  /** O que se COBRA por unidade, depois de todos os descontos (automático e
   *  manual). ⚠️ Não é `price_q`: aquele é o número de restauração — pré-desconto
   *  manual — e com desconto na linha ele é MAIOR do que o cliente paga. */
  charged_price_q?: number;
  /** O TOTAL da linha como o servidor a precificou, quando ele não é
   *  ``qty × charged_price_q``: a linha partida pelo rateio do desconto fixo
   *  tem 2 unidades a um preço e 1 a outro, e só o total do grupo fecha o
   *  centavo. Vale enquanto ``priced_qty`` for a quantidade da tela. */
  line_total_q?: number;
  /** A quantidade que o servidor precificou junto de ``line_total_q``. Se o
   *  operador mudou a quantidade, o total volta a ser ``qty × charged_price_q``
   *  até a próxima resposta do servidor. */
  priced_qty?: number;
  /** A linha mudou o desconto e o servidor ainda não disse o que ela cobra: a
   *  tela mostra "calculando" no total da linha, sem fazer a conta do motor. Só
   *  da tela; nunca viaja nem entra na chave da revisão. */
  price_pending?: boolean;
}

/** Um ticket da cozinha, como o PDV o mostra (``projections/pos._kitchen_tickets_by_line``). */
export interface POSKitchenTicket {
  pk: number;
  station_name: string;
  /** A estação recebe o pedido impresso (não tem tela). */
  prints: boolean;
  status: "pending" | "in_progress" | "done" | string;
  status_label: string;
  fired_at_display: string;
  paper_label: string;
  paper_failed: boolean;
  /** O agente pegou o papel e caiu antes de responder: pode ter saído ou não. */
  paper_uncertain: boolean;
  items: { name: string; qty: number; notes: string }[];
  /** O balcão pode dar o "Pronto" desta estação (sem tela, ticket aberto). */
  can_mark_ready: boolean;
  /** O balcão pode mandar o papel de novo à impressora da estação (sem tela, ticket aberto). */
  can_reprint: boolean;
}

/** O aviso do "Pronto" dado pelo balcão ou pelo leitor (``KDSPrintedTicketReceiptProjection``). */
export interface POSKitchenTicketReceipt {
  ticket_pk: number;
  station_name: string;
  order_ref: string;
  order_code: string;
  customer_name: string;
  status: string;
  completed_now: boolean;
  message: string;
}

export interface POSPaymentTenderDraft {
  method: string;
  amount_q: number;
  collection: PosPaymentCollection;
  reference?: string;
  /** O gesto "Recebi o Pix" da venda mista (P1-7): o operador conferiu que o Pix
   *  entrou. Só o booleano viaja; quem e quando o servidor carimba. */
  pix_confirmed?: boolean;
  /** Internal: amount is still the untouched system auto-fill (first cédula
   *  replaces it). Stripped before the intent — never sent to the server. */
  _virgin?: boolean;
  /** Internal: de quem é a linha na conta dividida (a posição na lista de partes). */
  _part?: number;
}

/** A conta dividida, como a comanda a guarda: por pessoa, quanto deve e o que já deu. Sem partes = "Não dividir". */
export interface POSSplitBill {
  total_q: number;
  parts: Array<{ owed_q: number; payments: Array<Pick<POSPaymentTenderDraft, "method" | "amount_q" | "pix_confirmed">> }>;
}

export interface POSSeatingSpotOption {
  ref: string;
  label: string;
  short_label: string;
  area: string;
  kind: string;
}

export interface POSTabPayload {
  /** Esta abertura pôs a comanda em uso (ela estava livre). Só na resposta do abrir. */
  created?: boolean;
  revision?: string;
  sales_mode?: "counter" | "order";
  session_key: string;
  tab_session_key: string;
  tab_ref: string;
  tab_display: string;
  /** O número da comanda como o balcão fala ("1007"); a barra mostra "#1007"
   *  pequeno ao lado do nome quando a comanda foi renomeada ("Mesa 6"). */
  tab_number?: string;
  /** Hora em que a comanda abriu ("21:48"). */
  opened_at_display?: string;
  /** A mesa do Salão vinculada (opcional); "" = sem mesa. */
  seating_spot_ref?: string;
  /** O rastro (dono, T1=1, 13/10/2026): a comanda nasceu de uma transferência. O selo
   *  diz `label` ("Transf. da #13"); a dica e o leitor de tela, `title`. */
  transferred_from?: { tab_display: string; label: string; title: string } | null;
  /** Ref da encomenda quando esta é a comanda virtual da EDIÇÃO dela; "" numa comanda comum. */
  edit_of?: string;
  items: POSCartItem[];
  customer_phone: string;
  customer_name: string;
  customer_ref: string;
  price_tier?: string;
  customer_tax_id: string;
  customer_email: string;
  fulfillment_type: "pickup" | "delivery" | "";
  delivery_address: string;
  delivery_address_structured: StructuredAddressProjection;
  delivery_date: string;
  delivery_time_slot: string;
  delivery_fee_override_q: number | null;
  order_notes: string;
  /** Comer aqui ou levar, no balcão (#3193). Vazio = a comanda ainda não disse. */
  counter_service?: string;
  payment_method: string;
  payment_collection: PosPaymentCollection;
  payment_tenders: POSIntentCartState["paymentTenders"];
  split_bill?: POSSplitBill | null;
  tendered_q: number | string;
  /** O CPF PEDIDO nesta venda (o que sai na nota), devolvido ao retomar a comanda. */
  fiscal_tax_id: string;
  receipt_channels: string[];
  receipt_email: string;
  discount_type: string;
  discount_value: string;
  discount_reason: string;
  /** O cupom da comanda; "" = nenhum. */
  coupon_code?: string;
}

export interface POSCloseSaleResponse {
  ok: boolean;
  order_ref?: string;
  tab_ref?: string;
  payment?: POSPaymentResultProjection;
  payment_delivery?: POSPaymentDeliveryProjection;
  /** Esta venda vai ter NFC-e. Quem responde é a regra fiscal no servidor: a
   *  emissão também dispara por forma de pagamento, sem o operador marcar nada,
   *  e a nota ainda não existe no instante do fechamento. */
  fiscal_expected?: boolean;
  /** O estado da nota no instante do fechamento (ver `PosFiscalState`). */
  fiscal_state?: PosFiscalState;
}

export interface POSPaymentDeliveryProjection {
  template: string;
  status: "not_sent" | "queued" | "sending" | "accepted" | "unknown" | "skipped" | "failed" | string;
  channel: "whatsapp" | "email" | "sms" | "" | string;
  channel_label: string;
  notice: string;
  reason_code: string;
  can_send: boolean;
  can_resend: boolean;
  action: "send" | "resend" | "";
  action_label: string;
}

export interface POSPaymentResultProjection {
  method: string;
  amount_q: number;
  amount_display: string;
  status: string;
  message: string;
  intent_ref?: string;
  qr_code?: string;
  copy_paste?: string;
  expires_at?: string;
  checkout_url?: string;
  error?: string;
}

export interface POSReceiptIdentityChoice {
  field: "tax_id" | "email";
  value: string;
  customer_ref: string;
  owner_ref: string;
  client_request_id: string;
  choice: "receipt_only";
}

export interface POSIntentCartState {
  expectedRevision?: string;
  salesMode?: "counter" | "order";
  tabRef: string;
  tabSessionKey: string;
  items: POSCartItem[];
  customerName: string;
  customerRef: string;
  customerPhone: string;
  customerTaxId: string;
  /** O CPF PEDIDO para a nota DESTA venda. O cadastro empresta o valor
   *  inicial; editar aqui não volta para o cadastro. */
  invoiceTaxId: string;
  customerEmail: string;
  customerMemoryAction: string;
  fulfillmentType: "pickup" | "delivery" | "";
  deliveryAddress: string;
  deliveryAddressStructured: StructuredAddressProjection;
  deliveryComplement: string;
  deliveryInstructions: string;
  deliveryDate: string;
  deliveryTimeSlot: string;
  /** A EXCEÇÃO que o operador assume (combinado de porta, cortesia). `null` =
   * sem exceção, e aí quem responde pela taxa é o motor de entrega no servidor.
   * Nunca 0 por omissão: ausente significa "resolva", não "cobre zero". */
  deliveryFeeOverrideQ: number | null;
  orderNotes: string;
  /** No balcão: comer aqui ou levar (#3193). Só viaja no modo balcão. */
  counterService: "here" | "to_go";
  paymentMethod: string;
  paymentCollection: PosPaymentCollection;
  paymentTenders: POSPaymentTenderDraft[];
  splitBill?: POSSplitBill;
  tenderedQ: number | null;
  /** "Troco para quanto?" do dinheiro na entrega, em centavos (0 = não informado). */
  changeForQ: number;
  receiptChannels: string[];
  receiptEmail: string;
  /** A ORDEM do operador de guardar o contato do comprovante no cadastro. O
   *  e-mail e o CPF pedidos na nota são fatos DA VENDA (podem ser os do
   *  contador, os da empresa) e nunca viram identidade sozinhos — a tela
   *  pergunta, e a resposta viaja aqui. */
  saveReceiptContact: boolean;
  saveReceiptTaxId: boolean;
  /** A SEGUNDA PALAVRA sobre o CPF — a reconfirmação que a tela cobra quando a
   *  ordem SOBRESCREVE o documento que o cadastro já tem. Viaja separada da
   *  ordem porque o servidor a exige por conta própria: trava que mora só na
   *  tela não é trava. */
  saveReceiptTaxIdConfirmed: boolean;
  receiptIdentityChoices?: POSReceiptIdentityChoice[];
  manualDiscount: Record<string, unknown> | null;
  /** O cupom que o cliente trouxe (vazio = nenhum). O servidor confere e aplica. */
  couponCode?: string;
  clientRequestId: string;
}

/** Resposta de `/pos/schedule/` — o "quando" perguntado na abertura. */
export interface POSScheduleResponse {
  ok: boolean;
  /** O hoje da LOJA (um tablet com fuso errado agendaria para ontem). */
  today: string;
  /** O dia a que estas janelas pertencem. */
  date: string;
  max_preorder_days: number;
  /** Datas em que a casa realmente opera — sem dia fechado, sem feriado. */
  available_dates: string[];
  windows: Array<{ ref: string; label: string; enabled?: boolean; reason?: string }>;
  earliest_window_ref: string;
  /** O gargalo por extenso, para a tela dizer o porquê uma vez só. */
  ready_at: string;
  bottleneck_name: string;
  /** `"half_hour"` (hoje) ou `"canonical"` (encomenda: os 3 turnos da casa). */
  grid: "half_hour" | "canonical";
  is_today: boolean;
  /** Não deu para apurar a prontidão — NÃO é "sem restrição". */
  readiness_unavailable: boolean;
  /** Outro dia: os SKUs da grade sem saldo NAQUELA data (vazio para hoje). Plano
   *  esgotado fica aqui; data sem lote planejado do item, não (`unplanned_skus`). */
  sold_out_skus?: string[];
  /** Outro dia: os SKUs da grade que a casa produz em lote e que ainda não têm lote
   *  planejado NAQUELA data. Entram como pedido à Produção (WP-E3, D2). */
  unplanned_skus?: string[];
  /** Outro dia: o lastro de cada SKU do carrinho na data (vazio para hoje). O SKU
   *  sem lote planejado na data vem com `planned_qty: 0` (vira pedido à Produção). */
  plan_by_sku?: Record<string, POSPlanBacking>;
}

/** O lastro de um SKU na data da encomenda (WP-E2): o lote planejado PARA a data
 *  e o que dele está sem encomenda. A sobra de hoje não entra (dono, 18/11/2026). */
export interface POSPlanBacking {
  /** O lote planejado para a data, sem descontar reservas. */
  planned_qty: number;
  /** O que desse lote ainda não está preso a outra encomenda (≤ planejado). */
  unclaimed_qty: number;
}

/** Uma linha da encomenda acima do plano, como o gerente a vê e assina. */
export interface POSOverPlanLine {
  sku: string;
  name: string;
  /** AAAA-MM-DD, a data da encomenda. */
  date: string;
  requested_qty: number;
  planned_qty: number;
  unclaimed_qty: number;
}

/** A renúncia de frete que a loja aplicou (P2-21). `promotion`: a promoção
 *  `promotion_name`; `threshold`: compras a partir de `threshold_q`.
 *  `base_fee_q` é a taxa sem a renúncia. */
/** Resposta de `/pos/delivery-fee/`: a taxa na tela de venda, os campos da review (#2402). */
export interface POSDeliveryFeeQuote {
  delivery_fee_q: number;
  delivery_fee_source: string;
  delivery_distance_km: number | null;
  delivery_fee_waiver: POSDeliveryFeeWaiverProjection | null;
}

export interface POSDeliveryFeeWaiverProjection {
  reason: "promotion" | "threshold" | "group";
  promotion_name: string;
  /** O grupo do cliente que dá o frete grátis (reason "group"). */
  group_name?: string;
  threshold_q: number;
  base_fee_q: number;
  threshold_display?: string;
  base_fee_display?: string;
}

export interface POSSaleReviewProjection {
  intent_version: string;
  tab_ref: string;
  /** O cupom da venda e quanto tirou (já no preço das linhas, como a promoção).
   *  `null` sem cupom; desconto zero chega com o aviso `coupon_no_discount`. */
  coupon?: { code: string; discount_q: number; discount_display: string } | null;
  subtotal_q: number;
  subtotal_display: string;
  /** O desconto manual TOTAL — é ele que leva o subtotal ao total. */
  discount_q: number;
  discount_display: string;
  /** Os dois escopos do desconto manual, somando `discount_q`: o que o operador
   *  deu nas LINHAS (no carrinho) e o que deu na VENDA (no checkout). */
  line_discount_q: number;
  line_discount_display: string;
  order_discount_q: number;
  order_discount_display: string;
  delivery_fee_q: number;
  delivery_fee_display: string;
  total_q: number;
  total_display: string;
  payment_method: string;
  payment_collection: string;
  tender_total_q: number;
  tender_total_display: string;
  tender_count: number;
  tendered_q: number;
  tendered_amount_display: string;
  change_q: number;
  change_display: string;
  requires_manager_approval: boolean;
  manager_approval_threshold_q: number;
  /** Por que o gerente foi chamado — o diálogo de autorização diz o que assinar. */
  approval_reasons: string[];
  /** Conta na casa acima do limite (motivo `house_account_over_limit`): saldo
   *  em aberto antes da venda, limite, o que a venda põe na conta e quanto passa. */
  house_account_limit?: { balance_q: number; limit_q: number; charge_q: number; over_q: number } | null;
  /** Encomenda acima do plano da data (motivo `preorder_over_plan`, D-041): por
   *  linha, o pedido, o lote planejado e o que dele está sem encomenda. O Validar trava e o gerente
   *  vê os dois números antes de liberar. */
  preorder_over_plan?: POSOverPlanLine[];
  receipt_channels: string[];
  /** Vai sair nota com CPF? (o consumidor pediu o documento nesta venda) */
  fiscal_tax_id_requested: boolean;
  /** `sku` nas ressalvas de item (estoque, cardápio, lote): a tela marca o item. */
  warnings: Array<{ code: string; field: string; message: string; sku?: string }>;
  /** De onde a taxa saiu: "" (endereço em branco) · "zone" · "distance" ·
   * "default" · "manual" (exceção do operador) · "blocked" (fora da área). */
  delivery_fee_source: string;
  delivery_distance_km: number | null;
  /** Frete grátis (ou abatido) pela loja, e por qual regra; `null` sem renúncia.
   *  Opcional: a revisão sem conexão não sabe de promoção. */
  delivery_fee_waiver?: POSDeliveryFeeWaiverProjection | null;
  /** A data que o servidor usou — em branco no pedido, é hoje pelo relógio da loja. */
  delivery_date: string;
  /** Janelas de meia hora do expediente daquele dia. Vazio = não há janela. */
  // Anotadas com a prontidão do carrinho: a janela que não cabe volta
  // `enabled: false` com o motivo, nunca some da lista.
  delivery_slots: Array<{ ref: string; label: string; enabled?: boolean; reason?: string }>;
  /** A primeira janela oferecível deste dia para este carrinho, ou "". */
  delivery_earliest_slot?: string;
  /** O que cada linha cobra pelo motor (`line_id` → cobrado, etiqueta, desconto
   *  automático que venceu, desconto manual descartado). Sem comanda vêm todas;
   *  com comanda, as que o motor reviu com desconto manual (o resto, quem diz é o
   *  eco do salvar). Mesmo formato, aplicado por `applyLinePrices`. */
  line_prices?: Record<string, Pick<POSCartItem, "charged_price_q" | "list_price_q" | "pricing_discount" | "line_total_q" | "priced_qty"> & {
    manual_discount_discarded?: boolean;
  }>;
  /** Só na revisão montada pela TELA sem conexão (`offlineSaleReview`): a hora
   *  da leitura de preços usada. O servidor nunca manda este campo. */
  offline?: { prices_at: string };
}

export interface POSSaleReviewResponse {
  ok: boolean;
  review: POSSaleReviewProjection;
}
