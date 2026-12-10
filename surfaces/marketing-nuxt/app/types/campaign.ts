// Tipos v1 permanecem abaixo durante o cutover. O contrato v2 é reexportado do
// cliente gerado a partir do OpenAPI; não o redescrever manualmente neste arquivo.
import type { MarketingActionProjectionV2 } from "~/generated/marketingClient";

export type {
  ActionConfirmationProjectionV2,
  AnnouncementProjectionV2,
  AudienceSummaryProjectionV2,
  DeliveryAggregateProjectionV2,
  DeliveryCountsProjectionV2,
  FreshnessProjectionV2,
  MarketingHistoryActor,
  MarketingHistoryDataV2,
  MarketingHistoryOutcome,
  MarketingHistoryPeriod,
  MarketingHistoryPlatform,
  MarketingActionKind,
  MarketingActionProjectionV2,
  MarketingAnnouncementDataV2,
  MarketingBoardDataV2,
  MarketingEnvelopeV2,
  MarketingFreshnessState,
  OperationalCountersProjectionV2,
  PlatformDeliveryProjectionV2,
  PlatformReadinessProjectionV2,
  ReadinessProjectionV2,
} from "~/generated/marketingClient";

export interface PlatformResult {
  platform: string;
  label: string;
  status: "published" | "pending_manual" | "failed" | "queued" | string;
  detail: string;
  url: string;
}

/** Explicit consequence carried from the CTA to the command receipt. */
export type PublishMode = "now" | "scheduled";

export interface Announcement {
  pk: number;
  /** Compare-and-set token required by mutating commands. */
  version: number;
  status: string;
  status_label: string;
  body: string;
  image_url: string;
  hashtags: string[];
  link: string;
  platforms: string[];
  /** Snapshot editorial exato usado pela prévia e pela aprovação. */
  platform_content: Record<string, Record<string, unknown>>;
  audience: Record<string, number>;
  audience_total: number;
  platform_results: PlatformResult[];
  trigger: string;
  trigger_label: string;
  rule_name: string;
  template_name: string;
  sku: string;
  created_at: string;
  expires_at: string;
  /** -1 = não expira; 0 = o prazo já passou. */
  expires_in_minutes: number;
  /** Suggested or confirmed exact instant, always offset-bearing when present. */
  scheduled_for: string;
  published_at: string;
  approved_by: string;
  /** Quem recusou, e por quê. Vazios em tudo que não foi recusado. */
  rejected_by: string;
  rejected_reason: string;
  /** Review-only AI suggestion opted in by the template. */
  ai_suggestion_enabled?: boolean;
  /** O fato do lote que gerou o anúncio (quantas unidades e quando ficou pronto). */
  lot_quantity?: string;
  lot_finished_at?: string;
}

export interface CampaignStats {
  pending_count: number;
  published_today: number;
  audience_reached_today: number;
  failed_today: number;
}

/** O que impede ou limita a entrega de UMA plataforma, visto antes de publicar.
 *
 *  `blocking` separa dois estados que não podem parecer iguais: bloqueio (nada sai por
 *  ali) e limitação (sai, mas não para todo mundo).
 */
export interface ReachLimit {
  code: string;
  platform: string;
  platform_label: string;
  title: string;
  detail: string;
  action: string;
  blocking: boolean;
}

export interface CampaignBoard {
  pending: Announcement[];
  recent: Announcement[];
  stats: CampaignStats;
  reach_limits: ReachLimit[];
  /** Credencial de IA presente neste ambiente. */
  ai_assist_available: boolean;
  /** IANA timezone owned by the backend; browser timezone never overrides it. */
  shop_timezone: string;
  /** True only when the hermetic local simulator suspends quiet hours for a rehearsal. */
  quiet_hours_suspended_for_local_simulation: boolean;
}

export interface Campaign {
  pk: number;
  /** Compare-and-set token required by operational commands. */
  version: number;
  name: string;
  trigger: string;
  trigger_label: string;
  trigger_filter: CampaignTriggerFilter;
  template_id: number;
  template_name: string;
  platforms: string[];
  audience_rules: AudienceRules;
  /** Grupos (`PriceTier.ref`) que têm a campanha como aviso exclusivo. Vazio =
   *  não é exclusiva; com grupos, só os membros delas recebem, qualquer que seja o
   *  público. O servidor grava em `PriceTierAdvantage.config.campaign_refs`. */
  exclusive_price_tiers: string[];
  /** `ref` da oferta anunciada. Vazio = campanha sem desconto atrás. */
  promotion_ref: string;
  schedule: CampaignSchedule;
  /** Frase pronta do agendamento — decidida no servidor, nunca reinterpretada aqui. */
  schedule_label: string;
  /** A próxima ocasião que ainda vai sair ("Sai em 12/12 às 17h30"); vazio quando não há. */
  next_run_label: string;
  /** Cria a ocasião sozinho (`once`/`recurring`), em vez de só adiar um evento. */
  fires_on_its_own: boolean;
  /** Desempenho: as três perguntas que dizem se a campanha funciona. */
  sent_count: number;
  reached_total: number;
  failed_count: number;
  /** A razão da última falha, por extenso. */
  last_failure: string;
  /** Dispara sozinho, mas já não tem próxima ocasião: data passada ou período findo. */
  exhausted: boolean;
  requires_approval: boolean;
  expires_after_minutes: number;
  is_active: boolean;
  /** Read version used only to isolate/reconcile local drafts. */
  updated_at: string;
}

/** Como as regras se combinam: `any` soma (união), `all` cruza (interseção). */
export type AudienceMatch = "any" | "all";

export interface CampaignTriggerFilter {
  collections?: string[];
  skus?: string[];
  quality_min?: string;
  quality_min_share?: number;
  max_remaining?: number;
  [key: string]: unknown;
}

export interface CampaignSchedule {
  type?: "immediate" | "preferred_hours" | "once" | "recurring";
  at?: string;
  windows?: string[][];
  weekdays?: number[];
  starts_on?: string;
  ends_on?: string;
  timezone?: string;
  [key: string]: unknown;
}

export interface AudienceRules {
  favorites?: boolean;
  alerts?: boolean;
  bought_within_days?: number;
  vip_first_minutes?: number;
  /** Ausente = soma, o padrão de sempre. */
  match?: AudienceMatch;
  price_tiers?: string[];
  /** `CustomerTag.slug` — o público que o operador monta sozinho. */
  tags?: string[];
  rfm_segments?: string[];
  churn_risk_min?: number;
  birthday_today?: boolean;
  bought_skus?: string[];
  bought_collections?: string[];
  preferred_hour_window_hours?: number;
}

export interface AnnouncementTemplate {
  pk: number;
  name: string;
  body: string;
  platform_variants: Record<string, Record<string, unknown>>;
  variables: string[];
  /** A ocorrência precisa trazer um produto para resolver o texto fielmente. */
  requires_product: boolean;
  use_ai_generation: boolean;
  /** Instrução da IA. A projection devolve para o gestor poder conferir o que escreveu. */
  ai_prompt: string;
  image_source: string;
  is_active: boolean;
  /** Read version used only to isolate/reconcile local drafts. */
  updated_at: string;
  /** Nomes das campanhas que impedem exclusão segura. */
  used_by_campaigns?: string[];
}

export interface Choice {
  value: string;
  label: string;
}

export interface MarketingCoupon {
  code: string;
  max_uses: number;
  uses_count: number;
  is_active: boolean;
  available: boolean;
}

export interface MarketingOffer {
  ref: string;
  name: string;
  type: "percent" | "fixed" | "free_delivery";
  type_label: string;
  value: number;
  valid_from: string;
  valid_until: string;
  skus: string[];
  collections: string[];
  min_order_q: number;
  fulfillment_types: string[];
  customer_segments: string[];
  birthday_only: boolean;
  channels: string[];
  is_active: boolean;
  status: "live" | "scheduled" | "expired" | "inactive";
  available_for_campaign: boolean;
  coupons: MarketingCoupon[];
}

export interface MarketingOfferOptions {
  types: Choice[];
  products: Choice[];
  collections: Choice[];
  channels: Choice[];
  customer_segments: Choice[];
  fulfillment_types: Choice[];
  shop_timezone: string;
}

export interface MarketingOffersResponse {
  offers: MarketingOffer[];
  options: MarketingOfferOptions;
}

export interface MarketingFormatCapability {
  ref: string;
  label: string;
  provider_fields: string[];
  required_provider_fields: string[];
  media_required: boolean;
}

export interface MarketingPlatformCapability {
  platform: string;
  label: string;
  delivery_kind: "publication" | "direct_message";
  formats: MarketingFormatCapability[];
  default_format: string;
}

export type MarketingProviderImplementationState =
  "ready" | "partial" | "planned" | "gated";

export interface MarketingProviderFieldCapability {
  ref: string;
  label: string;
  kind:
    "text" | "url" | "boolean" | "choice" | "datetime" | "template_variable";
  required: boolean;
  max_length: number | null;
  choices: string[];
  availability_note: string;
}

export interface MarketingProviderMediaCapability {
  min_items: number;
  max_items: number | null;
  kinds: string[];
  image_formats: string[];
  video_formats: string[];
  notes: string[];
}

export interface MarketingProviderFormatCapability {
  ref: string;
  label: string;
  delivery_kind: "publication" | "direct_message" | "creator_handoff";
  implementation_state: MarketingProviderImplementationState;
  implemented_variants: string[];
  fields: MarketingProviderFieldCapability[];
  media: MarketingProviderMediaCapability;
  cta_model: "none" | "link" | "provider_choice" | "template_defined";
  operational_format_refs?: string[];
  notes: string[];
}

export interface MarketingProviderCapability {
  platform: string;
  label: string;
  connector_state: "active" | "dormant";
  formats: MarketingProviderFormatCapability[];
  notes: string[];
}

export interface CampaignOptions {
  triggers: Choice[];
  platforms: Choice[];
  /** Contrato canônico projetado pelo servidor; evita que cada tela reinvente
   *  modalidade, formatos ou exigências de mídia por plataforma. */
  delivery_capabilities: MarketingPlatformCapability[];
  /** Inventário informativo do provider. Não amplia a allow-list executável. */
  provider_capability_schema_version?: number;
  provider_capabilities?: MarketingProviderCapability[];
  templates: AnnouncementTemplate[];
  variables: string[];
  /** Vocabulário de público — vem do backend para a tela nunca oferecer o que o
   *  resolvedor não conhece. */
  price_tiers: Choice[];
  /** Etiquetas existentes, com a contagem de gente no rótulo. */
  tags: Choice[];
  rfm_segments: Choice[];
  /** Produtos publicáveis, já nomeados para a escolha da ocorrência manual. */
  products: Choice[];
  /** Ofertas vivas que MONTAM sacola. O servidor já tirou as que valem para tudo:
   *  oferecê-las daria ao gestor um botão que promete o que não cumpre. */
  offers: Choice[];
  /** Named IANA timezone used to resolve every wall-clock field. */
  shop_timezone: string;
}

/** Público escolhido para UM disparo. Não altera a campanha salva. */
export interface ChosenAudience {
  /** Ausente = soma as regras (padrão). `all` cruza: só quem se encaixa em todas. */
  match?: AudienceMatch;
  price_tiers?: string[];
  /** `CustomerTag.slug` — o público que o operador monta sozinho. */
  tags?: string[];
  rfm_segments?: string[];
  churn_risk_min?: number;
  birthday_today?: boolean;
  bought_skus?: string[];
  bought_collections?: string[];
  bought_within_days?: number;
  vip_first_minutes?: number;
}

/** Quanta gente UMA regra achou, por si só (antes da combinação). */
export interface AudiencePart {
  label: string;
  count: number;
}

/** O tamanho do público antes de enviar — espelha `AudienceCountProjection`.
 *
 *  ⚠️ `parts` são contagens de ANTES de somar ou cruzar. Ler as duas coisas juntas é o
 *  que ensina o que a combinação faz: "leais 5, atacado 2, total 5" contra
 *  "leais 5, atacado 2, total 2".
 */
export interface AudienceCount {
  total: number;
  match: AudienceMatch;
  match_label: string;
  parts: AudiencePart[];
  vip_count: number;
  /** Nada escolhido ainda — diferente de "escolhi e não achei ninguém". */
  empty_selection: boolean;
  /** A fila de "me avise" do produto: quantos esperam e quantos já foram avisados.
   *  `-1` = a regra `alerts` nem rodou, que é diferente de "rodou e achou zero". */
  alerts_pending: number;
  alerts_notified: number;
  /** Quem as regras acharam mas o envio NÃO alcança, por motivo (chaves do resolvedor:
   *  `age_not_declared`, `missing_consent`, `global_optout`, `known_minor`,
   *  `rule_mismatch`, `invalid_contact`, `consent_unavailable`). É o que faz um zero
   *  dizer QUAL zero é: "1 favoritou, mas está sem confirmação de maioridade" em vez de
   *  "ninguém se encaixa". */
  excluded_by_reason: Record<string, number>;
  /** `false` = alguma fonte da audiência não respondeu; o número está incompleto e o
   *  disparo fica bloqueado. `blocked_reason` é a frase do servidor para esse caso. */
  can_approve: boolean;
  blocked_reason: string;
  degraded_sources: string[];
}

/** Templates aprovados da plataforma + o escolhido agora. */
export interface WhatsAppTemplateResponse {
  current: string;
  current_name: string;
  current_active: boolean;
  version: number;
  available: { ns: string; name: string }[];
  /** `false` = não foi possível consultar a plataforma (≠ "não há template"). */
  can_list: boolean;
  configured: boolean;
  command_available: boolean;
  command_disabled_reason: string;
  catalog_state: "fresh" | "stale" | "unavailable" | "not_configured";
  catalog_checked_at: string;
  catalog_as_of: string | null;
  catalog_fresh_until: string | null;
  catalog_hash: string;
  notification_templates: WhatsAppNotificationTemplateBinding[];
  readiness_state: "ready" | "degraded" | "blocked" | "unknown";
  readiness_reason_code: string;
  can_send_test: boolean;
  test_targets: { ref: string; label: string; backend: string }[];
}

export interface WhatsAppNotificationTemplateBinding {
  event: string;
  label: string;
  current: string;
  current_name: string;
  current_active: boolean;
  version: number;
  available: boolean;
  configured: boolean;
}

export interface MarketingTestReceipt {
  ok: boolean;
  backend: string;
  target_ref: string;
  event: string;
  fields: Record<string, string>;
  receipt_ref: string;
  state:
    | "processing"
    | "accepted_unconfirmed"
    | "failed_final"
    | "unknown"
    | "denied";
  sandbox: true;
  max_targets: 1;
  replayed: boolean;
  detail: string;
}

export interface BoardResponse {
  board: CampaignBoard;
}

export interface RulesResponse {
  rules: Campaign[];
  actions: MarketingActionProjectionV2[];
}

export interface OptionsResponse {
  options: CampaignOptions;
}

/** Receipt persistido pelo command service. Nunca contém recipient, conteúdo ou segredo. */
export interface MarketingCommandReceipt {
  ref: string;
  kind: string;
  state: string;
  base_version: number;
  resulting_version: number | null;
  resource_ref: string;
  outcome: Record<string, unknown>;
  created_at: string;
  completed_at: string | null;
}

export interface MarketingCommandResponse {
  ok: true;
  replayed: boolean;
  receipt: MarketingCommandReceipt;
  announcement: Announcement;
}

/** Consequência exata emitida pelo servidor antes de qualquer efeito externo. */
export interface MarketingConfirmationChallenge {
  token: string;
  ref: string;
  expires_at: string;
  mode: "none" | "simple" | "summary" | "typed";
  step_up: "none" | "password" | "totp";
  dual_control: boolean;
  typed_phrase: string;
  consequence: string;
  resource_ref: string;
  base_version: number;
  audience_count: number;
  platforms: string[];
  scheduled_for: string | null;
  /** A digital deste operador já está cadastrada (o selo oferece "Confirmar com a digital"). */
  device_available?: boolean;
  /** A partir de quantas mensagens outra pessoa confirma. */
  dual_control_threshold?: number;
}

/** Edições do card enviadas junto com a aprovação. */
export interface AnnouncementEdits {
  body?: string;
  hashtags?: string[];
  platforms?: string[];
  image_url?: string;
  publish_at?: string;
  /** Tipo e botão do post do Google; só vai quando o Google está entre as plataformas. */
  google_business?: Record<string, string>;
  /** Trace only; publishing still requires the independent approval command. */
  ai_suggestion_ref?: string;
}

export interface MarketingAIFact {
  id: string;
  label: string;
  value: string;
}

export interface MarketingAISuggestion {
  ref: string;
  body: string;
  hashtags: string[];
  used_fact_ids: string[];
  warnings: string[];
  policy_version: string;
  model_ref: string;
  suggestion_hash: string;
  facts_hash: string;
  base_version: number;
  facts: MarketingAIFact[];
}
