// Presentation — inventário de receitas (RECIPE-INVENTORY-PLAN §9). Transforms
// puras sobre o contrato de shopman/backstage/projections/recipe_book.py. A conta
// oficial (porcentagem do padeiro, hidratação, mistura final, BOM) é da LENTE do
// servidor; aqui só há o que a tela precisa antes da resposta chegar: rótulos,
// filtros, edição imutável da fórmula, um percentual de feedback imediato do
// editor e a matemática do tamanho-alvo da foto (o canvas fica no composable).
import type {
  AnchorKind,
  CaptureItemProjection,
  Formula,
  FormulaItem,
  FormulaItemProjection,
  FormulaQuantity,
  FormulaUnit,
  IngredientRole,
  LensTone,
  RecipeCaptureDraftProjection,
  RecipeCompareProjection,
  RecipeEntryCardProjection,
  RecipeUsageProjection,
  RecipeKind,
  ReferenceRangeProjection,
  RecipeStepInput,
  RecipeStepProjection,
  VersionStatus,
  VersionUsageProjection,
} from "~/types/recipeBook";
import { joinQty } from "~/presentation/production";

// ── Vocabulário (rótulos em pt-BR; identificador em inglês) ─────────────────

export const ROLE_OPTIONS: readonly { value: IngredientRole; label: string }[] = [
  { value: "flour", label: "Farinha" },
  { value: "liquid", label: "Líquido" },
  { value: "salt", label: "Sal" },
  { value: "yeast", label: "Fermento" },
  { value: "fat", label: "Gordura" },
  { value: "sugar", label: "Açúcar" },
  { value: "egg", label: "Ovos" },
  { value: "dairy", label: "Laticínio" },
  { value: "inclusion", label: "Inclusão" },
  { value: "other", label: "Outro" },
] as const;

export function roleLabel(role: string): string {
  return ROLE_OPTIONS.find((entry) => entry.value === role)?.label ?? "Outro";
}

export const KIND_OPTIONS: readonly { value: RecipeKind; label: string }[] = [
  { value: "bread", label: "Pão" },
  { value: "viennoiserie", label: "Viennoiserie" },
  { value: "sweet_dough", label: "Massa doce" },
  { value: "cookie", label: "Biscoito" },
  { value: "filling", label: "Recheio" },
  { value: "cream", label: "Creme" },
  { value: "sauce", label: "Molho" },
  { value: "beverage", label: "Bebida" },
  { value: "other", label: "Outra" },
] as const;

export function kindLabel(kind: string): string {
  return KIND_OPTIONS.find((entry) => entry.value === kind)?.label ?? "Outra";
}

/** Orientação curta, sempre consultiva: faixa literária nunca vira bloqueio. */
export function referenceGuidance(range: ReferenceRangeProjection | null | undefined): string {
  if (!range) return "";
  const band = range.low_display && range.high_display
    ? `Referência técnica: ${range.low_display} a ${range.high_display}.`
    : range.high_display
      ? `Referência técnica: até ${range.high_display}.`
      : "";
  const review = range.max_display && range.max_display !== range.high_display
    ? ` Acima de ${range.max_display}, revise a fórmula.`
    : "";
  return `${band}${review}`.trim();
}

export const ANCHOR_OPTIONS: readonly { value: AnchorKind; label: string }[] = [
  { value: "flour", label: "Farinhas totais" },
  { value: "total", label: "Massa total" },
  { value: "ingredient", label: "Um ingrediente" },
] as const;

export function anchorLabel(kind: string): string {
  return ANCHOR_OPTIONS.find((entry) => entry.value === kind)?.label ?? kind;
}

export const UNIT_OPTIONS: readonly FormulaUnit[] = ["g", "kg", "ml", "L", "un"] as const;
export const YIELD_UNIT_OPTIONS: readonly string[] = ["g", "kg", "un", "L", "ml"] as const;

/** Padrão da casa: a âncora soma 1000 g (§3). */
export const HOUSE_BASIS_G = 1000;

// ── Tom ────────────────────────────────────────────────────────────────────

export function statusTone(status: string): LensTone {
  if (status === "draft") return "warning";
  if (status === "published") return "ok";
  return "muted";
}

/** A cor do selo de estado da versão (`NuxtBadge`, sempre `soft`). */
export function statusBadgeColor(status: string): "success" | "warning" | "neutral" {
  const tone = statusTone(status as VersionStatus);
  if (tone === "ok") return "success";
  if (tone === "warning") return "warning";
  return "neutral";
}

/** Classes tonais de um chip/valor: calmo por padrão; só o aviso carrega cor. */
export function toneClass(tone: string): string {
  switch (tone) {
    case "warning":
      return "text-amber-700 dark:text-amber-300";
    case "ok":
      return "text-foreground";
    default:
      return "text-muted-foreground";
  }
}

/** Classes de um chip de métrica/aviso (borda + fundo + texto). */
export function toneChip(tone: string): string {
  switch (tone) {
    case "warning":
      return "border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300";
    case "ok":
      return "border-border bg-card text-foreground";
    default:
      return "border-border bg-muted text-muted-foreground";
  }
}

// ── Referência de versão (`<ref>@<n>`) ──────────────────────────────────────

export function versionRefLabel(ref: string, number: number): string {
  return `${ref}@${number}`;
}

export function parseVersionRef(value: string): { ref: string; number: number } | null {
  const at = value.lastIndexOf("@");
  if (at <= 0) return null;
  const ref = value.slice(0, at);
  const number = Number(value.slice(at + 1));
  if (!ref || !Number.isInteger(number) || number < 1) return null;
  return { ref, number };
}

// ── Fórmula vazia e edição imutável ─────────────────────────────────────────

export function emptyFormula(anchorKind: AnchorKind = "flour", anchorSku = ""): Formula {
  return {
    anchor: anchorKind === "ingredient" ? { kind: "ingredient", sku: anchorSku } : { kind: anchorKind },
    basis_g: null,
    standardized: false,
    ingredients: [],
  };
}

let ingredientRefSequence = 0;

export function newIngredientRef(): string {
  ingredientRefSequence += 1;
  if (import.meta.client && typeof globalThis.crypto?.randomUUID === "function") {
    return `ingredient-${globalThis.crypto.randomUUID()}`;
  }
  return `ingredient-local-${ingredientRefSequence}`;
}

export function emptyItem(over: Partial<FormulaItem> = {}): FormulaItem {
  return {
    ref: newIngredientRef(),
    sku: "",
    name: "",
    role: "other",
    quantity: exactQuantity(0, "g"),
    composition: "additional",
    note: "",
    ...over,
  };
}

export type QuantityPreset = "exact" | "minimum" | "maximum" | "range";

export function exactQuantity(target = 0, unit: FormulaUnit = "g"): FormulaQuantity {
  return { kind: "fixed", minimum: target, target, maximum: target, unit };
}

export function quantityPreset(quantity: FormulaQuantity): QuantityPreset {
  if (quantity.minimum === quantity.target && quantity.maximum === quantity.target) return "exact";
  if (quantity.minimum === quantity.target && quantity.maximum == null) return "minimum";
  if (quantity.minimum == null && quantity.maximum === quantity.target) return "maximum";
  return "range";
}

export function withQuantityPreset(quantity: FormulaQuantity, preset: QuantityPreset): FormulaQuantity {
  const target = quantity.target;
  if (preset === "exact") return { ...quantity, minimum: target, maximum: target };
  if (preset === "minimum") return { ...quantity, minimum: target, maximum: null };
  if (preset === "maximum") return { ...quantity, minimum: null, maximum: target };
  const delta = target > 0 ? target * 0.1 : 1;
  return {
    ...quantity,
    minimum: quantity.minimum != null && quantity.minimum !== target ? quantity.minimum : Math.max(0, target - delta),
    maximum: quantity.maximum != null && quantity.maximum !== target ? quantity.maximum : target + delta,
  };
}

export function addItem(formula: Formula, item: FormulaItem = emptyItem()): Formula {
  return { ...formula, ingredients: [...formula.ingredients, item] };
}

export function updateItem(formula: Formula, index: number, patch: Partial<FormulaItem>): Formula {
  if (index < 0 || index >= formula.ingredients.length) return formula;
  return {
    ...formula,
    ingredients: formula.ingredients.map((item, i) => (i === index ? { ...item, ...patch } : item)),
  };
}

export function removeItem(formula: Formula, index: number): Formula {
  if (index < 0 || index >= formula.ingredients.length) return formula;
  return { ...formula, ingredients: formula.ingredients.filter((_, i) => i !== index) };
}

export function moveItem(formula: Formula, from: number, to: number): Formula {
  const last = formula.ingredients.length - 1;
  if (from < 0 || from > last || to < 0 || to > last || from === to) return formula;
  const items = [...formula.ingredients];
  const [moved] = items.splice(from, 1);
  items.splice(to, 0, moved as FormulaItem);
  return { ...formula, ingredients: items };
}

export function setAnchor(formula: Formula, kind: AnchorKind, sku = ""): Formula {
  return {
    ...formula,
    anchor: kind === "ingredient" ? { kind, sku } : { kind },
  };
}

/** Há farinha na fórmula? Sugere a âncora `flour` (a lente vem do conteúdo, §1). */
export function formulaHasFlour(formula: Formula): boolean {
  return formula.ingredients.some((item) => item.role === "flour");
}

export function suggestedAnchor(formula: Formula): AnchorKind {
  return formulaHasFlour(formula) ? "flour" : "total";
}

// ── Feedback imediato do editor (a conta oficial é a lente do servidor) ─────

/** Gramas aproximados de um item para a prévia local. Volume assume 1,0 sem
 *  densidade; contagem sem `grams_per_unit` fica fora (0) — como o servidor. */
export function itemGrams(item: FormulaItem): number {
  const quantity = Number(item.quantity.target) || 0;
  switch (item.quantity.unit) {
    case "kg":
      return quantity * 1000;
    case "L":
      return quantity * 1000 * (item.density_g_per_ml ?? 1);
    case "ml":
      return quantity * (item.density_g_per_ml ?? 1);
    case "un":
      return item.grams_per_unit ? quantity * item.grams_per_unit : 0;
    default:
      return quantity;
  }
}

export function anchorTotalOf(formula: Formula): number {
  const kind = formula.anchor.kind;
  if (kind === "flour") {
    return formula.ingredients.filter((item) => item.role === "flour").reduce((sum, item) => sum + itemGrams(item), 0);
  }
  if (kind === "ingredient") {
    const sku = formula.anchor.sku ?? "";
    return formula.ingredients.filter((item) => item.sku && item.sku === sku).reduce((sum, item) => sum + itemGrams(item), 0);
  }
  return formula.ingredients.reduce((sum, item) => sum + itemGrams(item), 0);
}

export function totalMassOf(formula: Formula): number {
  return formula.ingredients.reduce((sum, item) => sum + itemGrams(item), 0);
}

/** Percentual exibido no editor. Razão preserva o percentual informado; peso é
 *  convertido sobre a âncora local. Retorna "" quando não há valor calculável. */
export function pctOf(item: FormulaItem, anchorTotal: number): string {
  if (item.quantity.kind === "ratio") {
    const ratio = Number(item.quantity.target) || 0;
    return ratio > 0 ? formatNumber(ratio, 1) : "";
  }
  if (!anchorTotal || anchorTotal <= 0) return "";
  const grams = itemGrams(item);
  if (!grams) return "";
  return formatNumber((grams / anchorTotal) * 100, 1);
}

/** Número em pt-BR (vírgula decimal, sem milhar) — só para o feedback local. */
export function formatNumber(value: number, decimals = 0): string {
  if (!Number.isFinite(value)) return "";
  return value.toFixed(decimals).replace(".", ",");
}

/** Gramas formatados para o antes/depois da padronização. */
export function gramsLabel(value: number): string {
  return joinQty(formatNumber(Math.round(value)), "g");
}

// ── Rascunho da captura → fórmula editável ──────────────────────────────────

function asNumber(value: unknown): number {
  if (typeof value === "number") return Number.isFinite(value) ? value : 0;
  if (typeof value === "string") {
    const parsed = Number(value.replace(",", "."));
    return Number.isFinite(parsed) ? parsed : 0;
  }
  return 0;
}

const UNITS = new Set<string>(["g", "kg", "ml", "L", "un"]);
const ROLES = new Set<string>(ROLE_OPTIONS.map((entry) => entry.value));
const ANCHORS = new Set<string>(["flour", "total", "ingredient"]);

function asUnit(value: unknown): FormulaUnit {
  if (typeof value !== "string") return "g";
  if (value === "l") return "L";
  return UNITS.has(value) ? (value as FormulaUnit) : "g";
}

function asRole(value: unknown): IngredientRole {
  return typeof value === "string" && ROLES.has(value) ? (value as IngredientRole) : "other";
}

function asAnchorKind(value: unknown): AnchorKind {
  return typeof value === "string" && ANCHORS.has(value) ? (value as AnchorKind) : "total";
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>) : null;
}

/** Um item de captura (com o `sku` que o operador escolheu entre os candidatos)
 *  vira uma linha da fórmula. */
export function itemFromCapture(item: CaptureItemProjection, index = 0): FormulaItem {
  return {
    ref: `ingredient-${index + 1}`,
    sku: item.sku ?? "",
    name: item.name,
    role: asRole(item.role),
    quantity: exactQuantity(asNumber(item.quantity), asUnit(item.unit)),
    composition: "additional",
    note: item.original_text && item.original_text !== item.name ? item.original_text : "",
  };
}

/** O rascunho lido (anotação/foto) vira a fórmula editável: os itens vêm da
 *  lista casada (com o `sku` escolhido) e a âncora que o
 *  servidor montou quando existirem, senão sugeridas pelo conteúdo. */
export function formulaFromDraft(draft: RecipeCaptureDraftProjection): Formula {
  const ingredients = (draft.items ?? []).map(itemFromCapture);
  const served = asRecord(draft.formula);
  const servedAnchor = asRecord(served?.anchor);
  const anchorKind =
    servedAnchor && typeof servedAnchor.kind === "string" && ANCHORS.has(servedAnchor.kind)
      ? (servedAnchor.kind as AnchorKind)
      : ingredients.some((item) => item.role === "flour")
        ? "flour"
        : "total";
  const anchorSku = typeof servedAnchor?.sku === "string" ? servedAnchor.sku : "";
  const basis = served?.basis_g;
  return {
    anchor: anchorKind === "ingredient" ? { kind: "ingredient", sku: anchorSku } : { kind: anchorKind },
    basis_g: typeof basis === "number" ? basis : null,
    standardized: served?.standardized === true,
    ingredients,
  };
}

/** O `formula: dict` de uma versão servida vira `Formula` editável (nova versão
 *  copia a atual). Sem inventar: campos desconhecidos ficam como vieram. */
export function formulaFromServed(served: Record<string, unknown>): Formula {
  const anchor = asRecord(served.anchor);
  const anchorKind =
    anchor && typeof anchor.kind === "string" && ANCHORS.has(anchor.kind) ? (anchor.kind as AnchorKind) : "flour";
  const anchorSku = typeof anchor?.sku === "string" ? anchor.sku : "";
  const rawIngredients = Array.isArray(served.ingredients) ? served.ingredients : [];
  const ingredients = (rawIngredients as Record<string, unknown>[]).map((raw, index) => {
      const rawQuantity = asRecord(raw.quantity);
      const rawBasis = asRecord(rawQuantity?.basis);
      const target = rawQuantity ? asNumber(rawQuantity.target) : asNumber(raw.quantity);
      const unit = asUnit(rawQuantity?.unit ?? raw.unit);
      return {
        ...raw,
        ref: typeof raw.ref === "string" && raw.ref ? raw.ref : `ingredient-${index + 1}`,
        sku: typeof raw.sku === "string" ? raw.sku : "",
        name: typeof raw.name === "string" ? raw.name : "",
        role: asRole(raw.role),
        quantity: rawQuantity
          ? {
              kind: rawQuantity.kind === "ratio" ? "ratio" as const : "fixed" as const,
              minimum: rawQuantity.minimum == null ? null : asNumber(rawQuantity.minimum),
              target,
              maximum: rawQuantity.maximum == null ? null : asNumber(rawQuantity.maximum),
              ...(rawQuantity.kind === "ratio"
                ? { basis: { kind: asAnchorKind(rawBasis?.kind), ...(typeof rawBasis?.sku === "string" ? { sku: rawBasis.sku } : {}) } }
                : { unit }),
            }
          : exactQuantity(target, unit),
        composition: raw.composition === "included" ? "included" as const : "additional" as const,
        note: typeof raw.note === "string" ? raw.note : "",
      };
    });
  return {
    anchor: anchorKind === "ingredient" ? { kind: "ingredient", sku: anchorSku } : { kind: anchorKind },
    basis_g: typeof served.basis_g === "number" ? served.basis_g : null,
    standardized: served.standardized === true,
    ingredients,
  };
}

/** A receita COMO FOI INFORMADA (`origin`, imutável) em linhas legíveis — a
 *  referência histórica ao lado do editor. O schema é livre (§2: quantidades,
 *  unidades, texto); só o que se reconhece vira linha, e nunca se inventa. */
export function originLines(origin: Record<string, unknown> | null | undefined): string[] {
  const record = asRecord(origin);
  if (!record) return [];
  const lines: string[] = [];
  const yieldQuantity = record.yield_quantity;
  const yieldUnit = typeof record.yield_unit === "string" ? record.yield_unit : "";
  if ((typeof yieldQuantity === "string" && yieldQuantity) || typeof yieldQuantity === "number") {
    lines.push(`Rendimento ${joinQty(String(yieldQuantity), yieldUnit)}`);
  }
  if (Array.isArray(record.items)) {
    for (const raw of record.items) {
      const item = asRecord(raw);
      if (!item) continue;
      const name = typeof item.name === "string" ? item.name : "";
      const quantity = item.quantity;
      const unit = typeof item.unit === "string" ? item.unit : "";
      const amount =
        (typeof quantity === "string" && quantity) || typeof quantity === "number" ? joinQty(String(quantity), unit) : "";
      const text = [name, amount].filter(Boolean).join(": ");
      if (text) lines.push(text);
    }
  }
  if (typeof record.text === "string" && record.text.trim() && !lines.length) {
    lines.push(...record.text.split("\n").map((line) => line.trim()).filter(Boolean));
  }
  return lines;
}

/** O que a etapa gravada tem além do nome, no formato de escrita da API. */
function stepInput(step: RecipeStepInput | RecipeStepProjection): RecipeStepInput {
  const out: RecipeStepInput = { name: step.name };
  if (step.instructions) out.instructions = step.instructions;
  if (step.target_seconds) out.target_seconds = step.target_seconds;
  if (typeof step.temperature_celsius === "number") out.temperature_celsius = step.temperature_celsius;
  if (step.note) out.note = step.note;
  return out;
}

/**
 * Etapas em textarea: uma linha por etapa (vazias fora). O textarea só edita
 * nomes; a etapa que continua com o MESMO nome guarda instruções, tempo alvo,
 * temperatura e anotação que já tinha (`previous`). Nome repetido casa com o próximo ainda
 * não usado (espelho de `recipe_steps.steps_from_names` no Craftsman).
 */
export function stepsFromText(
  text: string,
  previous: readonly (RecipeStepInput | RecipeStepProjection)[] = [],
): RecipeStepInput[] {
  const pool = new Map<string, (RecipeStepInput | RecipeStepProjection)[]>();
  for (const step of previous) pool.set(step.name, [...(pool.get(step.name) ?? []), step]);
  return text
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean)
    .map((name) => {
      const match = pool.get(name)?.shift();
      return match ? stepInput(match) : { name };
    });
}

export function stepsToText(steps: readonly { name: string }[]): string {
  return steps.map((step) => step.name).join("\n");
}

/** Cópia de etapas projetadas para o corpo de uma versão nova. */
export function stepsForPayload(steps: readonly RecipeStepProjection[]): RecipeStepInput[] {
  return steps.map(stepInput);
}

/** Itens da lente ainda sem insumo casado — publicar exige todo `sku` (§3). */
export function unmatchedItems(items: readonly FormulaItemProjection[]): FormulaItemProjection[] {
  return items.filter((item) => !item.matched || !item.sku);
}

// ── Erro no dialeto canônico (`{detail, field, errors}`) ────────────────────

/** O `field` apontado pelo servidor, ou "" — para a tela acender o campo certo. */
export function errorField(data: unknown): string {
  const field = asRecord(data)?.field;
  return typeof field === "string" ? field : "";
}

// ── Inventário: filtros ─────────────────────────────────────────────────────

// ── Modo de produção (ADR-040) ───────────────────────────────────────────────

/** O recorte sem modo: valor próprio, porque o Select do Nuxt UI recusa item vazio. */
export const PRODUCTION_MODE_ALL = "all";

export const PRODUCTION_MODE_BATCH = "batch";
export const PRODUCTION_MODE_MADE_TO_ORDER = "made_to_order";

/** As escolhas do seletor quando o servidor ainda não as mandou (ficha nova). */
export const PRODUCTION_MODE_OPTIONS: readonly { value: string; label: string }[] = [
  { value: PRODUCTION_MODE_BATCH, label: "Em lote" },
  { value: PRODUCTION_MODE_MADE_TO_ORDER, label: "Na hora" },
] as const;

export const PRODUCTION_MODE_FILTER_OPTIONS: readonly { value: string; label: string }[] = [
  { value: PRODUCTION_MODE_ALL, label: "Todos os modos" },
  ...PRODUCTION_MODE_OPTIONS,
] as const;

/** A linha de ajuda do seletor, a mesma na ficha e na operação da receita. */
export const PRODUCTION_MODE_HELP = "Em lote: planejado e estocado. Na hora: feito quando vende, baixa os insumos na venda.";

/** O valor do filtro que vai ao servidor (`?mode=`); vazio quando é "todos". */
export function productionModeQuery(mode: string): string {
  return mode && mode !== PRODUCTION_MODE_ALL ? mode : "";
}

export function filterEntries(
  entries: readonly RecipeEntryCardProjection[],
  term: string,
  kind: string,
  onlyWithoutSku: boolean,
  onlyWithDraft: boolean,
  onlyFavorites = false,
  onlyUnreviewed = false,
  mode = "",
): RecipeEntryCardProjection[] {
  const needle = term.trim().toLowerCase();
  const wantedMode = productionModeQuery(mode);
  return entries.filter((entry) => {
    if (kind && entry.kind !== kind) return false;
    if (wantedMode && entry.production_mode !== wantedMode) return false;
    if (onlyWithoutSku && entry.output_sku) return false;
    if (onlyWithDraft && entry.draft_count <= 0) return false;
    if (onlyFavorites && !entry.is_favorite) return false;
    if (onlyUnreviewed && (!entry.review_status || entry.review_status === "confirmed")) return false;
    if (!needle) return true;
    return (
      entry.name.toLowerCase().includes(needle) ||
      entry.ref.toLowerCase().includes(needle) ||
      entry.output_sku.toLowerCase().includes(needle) ||
      entry.output_name.toLowerCase().includes(needle)
    );
  });
}

/**
 * A estrela é um botão de alternar (`aria-pressed`): o nome acessível é fixo e
 * diz DE QUAL receita (numa grade, "Favorita" sozinho não diz qual); a dica de
 * mouse (`title`) diz o que o toque faz agora.
 */
export function favoriteToggleLabel(name: string): string {
  const label = name.trim();
  return label ? `Favorita: ${label}` : "Favorita";
}

export function favoriteActionHint(isFavorite: boolean): string {
  return isFavorite ? "Tirar das favoritas" : "Marcar como favorita";
}

/** Query da lista — omite filtros vazios (URLs limpas). */
export function bookQuery(
  term: string,
  kind: string,
  archived: boolean,
  options: {
    withoutSku?: boolean;
    withDraft?: boolean;
    favorites?: boolean;
    unreviewed?: boolean;
    mode?: string;
    sort?: string;
    page?: number;
    pageSize?: number;
  } = {},
): Record<string, string> {
  const query: Record<string, string> = {};
  const q = term.trim();
  if (q) query.q = q;
  if (kind) query.kind = kind;
  const mode = productionModeQuery(options.mode ?? "");
  if (mode) query.mode = mode;
  if (archived) query.archived = "1";
  if (options.withoutSku) query.without_sku = "1";
  if (options.withDraft) query.with_draft = "1";
  if (options.favorites) query.favorites = "1";
  if (options.unreviewed) query.unreviewed = "1";
  if (options.sort && options.sort !== "updated") query.sort = options.sort;
  if ((options.page ?? 1) > 1) query.page = String(options.page);
  if (options.pageSize && options.pageSize !== 48) query.page_size = String(options.pageSize);
  return query;
}

// ── Comparação ──────────────────────────────────────────────────────────────

export function compareQuery(aRef: string, aNumber: number, bRef: string, bNumber: number): { a: string; b: string } {
  return { a: versionRefLabel(aRef, aNumber), b: versionRefLabel(bRef, bNumber) };
}

export function comparePath(aRef: string, aNumber: number, bRef = "", bNumber = 0): string {
  const params = new URLSearchParams({ a: versionRefLabel(aRef, aNumber) });
  if (bRef && bNumber > 0) params.set("b", versionRefLabel(bRef, bNumber));
  return `/recipes/compare?${params.toString()}`;
}

// ── Foto: tamanho-alvo (a parte do canvas fica no composable) ──────────────

export const MAX_IMAGE_EDGE = 1600;

/** Dimensões-alvo para o maior lado caber em `maxEdge`; nunca amplia. */
export function downscaleTarget(
  width: number,
  height: number,
  maxEdge = MAX_IMAGE_EDGE,
): { width: number; height: number; scale: number } {
  const w = Math.max(0, Math.floor(width));
  const h = Math.max(0, Math.floor(height));
  const longest = Math.max(w, h);
  if (!longest || longest <= maxEdge) return { width: w, height: h, scale: 1 };
  const scale = maxEdge / longest;
  return {
    width: Math.max(1, Math.round(w * scale)),
    height: Math.max(1, Math.round(h * scale)),
    scale,
  };
}

/** `data:image/jpeg;base64,AAAA` → `{ media_type, data_base64 }`. */
export function splitDataUrl(dataUrl: string): { media_type: string; data_base64: string } | null {
  const match = /^data:([^;,]+);base64,(.+)$/s.exec(dataUrl);
  if (!match) return null;
  return { media_type: match[1] as string, data_base64: match[2] as string };
}

/** Tipo de saída do canvas: PNG só quando a entrada era PNG (transparência);
 *  todo o resto vira JPEG, que é o que a foto de uma ficha é. */
export function outputMediaType(inputType: string): "image/png" | "image/jpeg" {
  return inputType === "image/png" ? "image/png" : "image/jpeg";
}

// ── Conferência (WP-RECEITAS-DA-CASA F1/F2) ─────────────────────────────────

/** A versão em uso ainda pede o olho de alguém da casa? */
export function needsReview(status: string): boolean {
  return status === "pending" || status === "changed";
}

/** O ícone da procedência: o padeiro, o caderno ou o cadastro inicial. */
export function provenanceIcon(kind: string): string {
  if (kind === "house") return "i-lucide-chef-hat";
  if (kind === "notebook") return "i-lucide-notebook-pen";
  return "i-lucide-bot";
}

/** "Conferida por Maysa em 19/10/2026 14:02", ou vazio sem conferência. */
export function reviewSignature(byName: string, atDisplay: string): string {
  if (!byName) return "";
  return atDisplay ? `Conferida por ${byName} em ${atDisplay}` : `Conferida por ${byName}`;
}

// ── Rendimento digitado ──────────────────────────────────────────────────────
// O rendimento entra por `NuxtInputNumber` pt-BR (o mesmo do editor), que lê
// "1.500" como mil e quinhentos. Para a porta ele viaja em formato de máquina,
// ponto decimal e sem milhar: o campo de texto cru mandava "1.500" e o servidor
// gravava 1,5 (beta 05/11/2026, PROD-03).

/** O rendimento servido ("1500", "1.5") como número do campo, ou `null`. */
export function yieldNumberFromServed(value: string | null | undefined): number | null {
  const parsed = Number(String(value ?? "").trim());
  return Number.isFinite(parsed) && parsed > 0 ? parsed : null;
}

/** O número do campo para o corpo da requisição; sem número, a unidade mínima "1". */
export function yieldPayload(value: number | null | undefined): string {
  return typeof value === "number" && Number.isFinite(value) && value > 0 ? String(value) : "1";
}

// ── Tempo e temperatura da etapa do preparo ──────────────────────────────────
// O campo do modo de preparo apagava em silêncio o tempo negativo e aceitava
// 9999 °C (beta 05/11/2026, PROD-19). A leitura devolve o valor OU o aviso, e a
// tela mostra o aviso no campo. A faixa é a mesma da porta
// (`shopman/backstage/services/recipe_book.py`, STEP_TEMPERATURE_RANGE).

/** Do congelador ao forno a lenha: fora disso é erro de digitação. */
export const STEP_TEMPERATURE_RANGE = { min: -40, max: 450 } as const;

function stepNumber(raw: string): number | null {
  const text = raw.trim().replace(",", ".");
  if (!text) return null;
  return /^-?\d+(\.\d+)?$/.test(text) ? Number(text) : Number.NaN;
}

/** Minutos digitados → segundos da etapa, ou o aviso. Vazio limpa o tempo. */
export function readStepMinutes(raw: string): { seconds: number | null; error: string } {
  const minutes = stepNumber(raw);
  if (minutes === null) return { seconds: null, error: "" };
  if (!Number.isFinite(minutes)) return { seconds: null, error: "Use só números, em minutos." };
  if (minutes <= 0) return { seconds: null, error: "O tempo precisa ser maior que zero." };
  return { seconds: Math.round(minutes * 60), error: "" };
}

/** Graus digitados → temperatura da etapa, ou o aviso. Vazio limpa a temperatura. */
export function readStepTemperature(raw: string): { celsius: number | null; error: string } {
  const celsius = stepNumber(raw);
  if (celsius === null) return { celsius: null, error: "" };
  if (!Number.isFinite(celsius)) return { celsius: null, error: "Use só números, em °C." };
  const { min, max } = STEP_TEMPERATURE_RANGE;
  if (celsius < min || celsius > max) {
    return { celsius: null, error: `Use uma temperatura entre ${min} e ${max} °C.` };
  }
  return { celsius: Math.round(celsius * 10) / 10, error: "" };
}

// ── Qual é qual: a comparação e o uso por versão ────────────────────────────

export interface CompareSide {
  key: "a" | "b";
  title: string;
  status: string;
  statusLabel: string;
  isCurrent: boolean;
  when: string;
}

/** Os dois lados da comparação, cada um com o estado e de quando (P2-20). */
export function compareSides(compare: RecipeCompareProjection): CompareSide[] {
  return [
    {
      key: "a",
      title: compare.a_title,
      status: compare.a_status,
      statusLabel: compare.a_status_label,
      isCurrent: compare.a_is_current,
      when: compare.a_when_display,
    },
    {
      key: "b",
      title: compare.b_title,
      status: compare.b_status,
      statusLabel: compare.b_status_label,
      isCurrent: compare.b_is_current,
      when: compare.b_when_display,
    },
  ];
}

/** O que a casa produziu com uma versão (lotes finalizados), ou `null` sem lote. */
export function versionUsage(
  usage: RecipeUsageProjection | null | undefined,
  number: number | null | undefined,
): VersionUsageProjection | null {
  if (!usage || number == null) return null;
  return usage.versions.find((row) => row.version_number === number && row.batches > 0) ?? null;
}

/** A linha curta da linha do tempo: "12 lotes · aproveitamento 96%". */
export function versionUsageLine(row: VersionUsageProjection | null): string {
  if (!row) return "";
  return row.yield_display ? `${row.batches_display} · aproveitamento ${row.yield_display}` : row.batches_display;
}

/** A Base · Insumos do Compras, onde insumo novo se cadastra; "" sem o Compras. */
export function purchaseMaterialsHref(purchaseUrl: string): string {
  const base = purchaseUrl.trim().replace(/\/+$/, "");
  return base ? `${base}/base/materials` : "";
}
