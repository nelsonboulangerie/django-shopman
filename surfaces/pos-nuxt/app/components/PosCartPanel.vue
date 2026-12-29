<script setup lang="ts">
import type { POSCartItem, POSPlanBacking } from "~/types/pos";
import { planLineFact } from "~/presentation/payment";
import { WRAP_TEXT } from "../../../operator-kit/app/presentation/wrapText";
import type { ActionAffordance } from "~/presentation/actions";
import { formatBRL } from "~/utils/posIntent";
import { globalKeysBlocked } from "~/utils/keyboardGuard";
import {
  clampPercent,
  clampQty,
  popDigit,
  pushDigit,
} from "~/presentation/numpad";
import { SCAN_KEY_GAP_MAX_MS } from "~/presentation/ticketScan";
import {
  fireBarView,
  kitchenBadge,
  type KitchenBadgeView,
  kitchenLineState,
} from "~/presentation/kitchen";
import {
  countUnits,
  pruneSelection,
  selectionView,
} from "~/presentation/selection";
import {
  discountReachText,
  draftDiscountOutcome,
  lineDiscountBadge,
  lineDiscountCompact,
  lineDiscountDetail,
  lineListTotalDisplay,
  lineTotalQ,
  manualDiscountLabel,
  unitChargedQ,
  type DiscountPreview,
} from "~/presentation/lineDiscounts";
import { saleTotalText, type SaleTotalView } from "~/presentation/saleTotal";
import { isWeighedLine, lineQtyLabel } from "~/presentation/weighed";
import { toast } from "vue-sonner";
import { createReusableTemplate, useEventListener } from "@vueuse/core";
import { fireCellView, kitchenProgressParts, kitchenStateView, markedSummary, markRange, toggleMark as toggleMarkRule } from "~/presentation/ticketColumn";
import {
  cancelledFact,
  type FiredLineShrink,
  firedLineIncrease,
  firedLineShrink,
  firedLineShrinkMessage,
  offersResendWithNote,
} from "~/presentation/firedLineChange";

import type { OperatorActionBarAction } from "../../../operator-kit/app/presentation/actionBar";
import OperatorFitGroup from "../../../operator-kit/app/components/OperatorFitGroup.vue";
import { formatDateClock } from "../../../operator-kit/app/presentation/clock";

const props = defineProps<{
  items: POSCartItem[];
  /** A prévia do desconto digitado, respondida pela revisão do servidor. */
  discountPreview?: DiscountPreview | null;
  /** O total da revisão do servidor, ou o estado sem número (`saleTotalView`). */
  total: SaleTotalView;
  requiresTab: boolean;
  hasOpenTab: boolean;
  loading: boolean;
  saving: boolean;
  /** Kitchen handoff affordances (Projection `Action`s) — labels, not invented. */
  fireAction: ActionAffordance;
  unfireAction: ActionAffordance;
  firing: boolean;
  discountReasons?: Array<{ ref: string; label?: string } | string>;
  /**
   * O gesto principal do carrinho. Na venda é "Pagamento"; na edição de uma
   * encomenda (a mesma tela, em modo edição) é "Salvar alterações" — o carrinho
   * não cobra, grava a encomenda.
   */
  primaryLabel?: string;
  primaryIcon?: string;
  /**
   * Esconde "Transferir" linhas entre comandas: não existe na edição de
   * encomenda. (Negativo de propósito: prop booleana ausente vira `false`.)
   */
  hideMove?: boolean;
  /**
   * Quando presente, desconto e observação de ITEM ficam fora da tela, e esta é
   * a frase que diz por quê. Na edição de encomenda o serviço não os grava:
   * mostrar o gesto seria deixar o operador fazer algo que some ao salvar.
   */
  lineAdjustmentsBlockedReason?: string;
  /**
   * A comanda é a FOLHA de baixo (tablet e celular, v4 `pos-tablet.jpg`): fechada,
   * resumo e Pagamento; aberta, as linhas e o editor. No desktop ela é a coluna.
   */
  sheet?: boolean;
  /**
   * Para onde cada produto vai na cozinha (sku → estação), lido do roteamento
   * real (`kitchen_station` do catálogo). A linha nova com preparo diz "vai à
   * cozinha" ANTES do envio (v4); sem estação, a linha não carrega fato nenhum.
   */
  kitchenStations?: Record<string, string>;
  /** O nome da comanda ("Mesa 6"), que a folha aberta lê no cabeçalho ("Mesa 6 · 4 itens"). */
  tabTitle?: string;
  /** Alguma linha desta comanda é de estação com envio automático ligado. */
  autoFire?: boolean;
  /** Os SKUs que vão sozinhos (estação com envio automático): a linha diz "vai sozinho". */
  autoFireSkus?: string[];
  /**
   * O PDV está sem conexão (a venda de balcão segue). O que precisa do servidor fica
   * apagado com o motivo em palavra, nunca escondido: enviar, desconto, transferir,
   * juntar, liberar e cancelar envio.
   */
  offline?: boolean;
  /**
   * A venda não segue AGORA (sem rede, com a venda sem conexão desligada na loja):
   * o Pagamento e o pagar direto ficam apagados, com esta razão escrita abaixo.
   */
  saleBlockedReason?: string;
  /**
   * Os meios eletrônicos que a folha oferece direto (v4 tablet, `pos-tablet.jpg`
   * b): PIX e Maquininha. Vazio, a folha mostra só o Pagamento de sempre.
   */
  quickPayments?: Array<{ ref: string; label: string; icon: string; hint?: string; secondary?: boolean }>;
  /** O Envio (Auto · Manual) está sendo gravado nas estações. */
  autoFireBusy?: boolean;
  /**
   * Encomenda de outro dia (WP-E2): o lastro de cada SKU na data, do servidor
   * (`/pos/schedule/`). A linha diz "22 planejadas para 17/11"; acima do livre,
   * em âmbar, porque o Validar vai pedir o gerente.
   */
  planBySku?: Record<string, POSPlanBacking>;
  /** A data da encomenda (AAAA-MM-DD) a que `planBySku` responde. */
  planDate?: string;
}>();
/** O fato do plano da data na linha da encomenda; o mesmo SKU em duas linhas soma. */
function planFact(item: POSCartItem) {
  const backing = props.planBySku?.[item.sku];
  if (!backing || !props.planDate) return null;
  const total = props.items.filter((line) => line.sku === item.sku).reduce((sum, line) => sum + (Number(line.qty) || 0), 0);
  return planLineFact(total, backing, props.planDate);
}
// Folha aberta: PIX e Maquininha são o gesto principal; o dinheiro (V6-CAIXA)
// vem embaixo, secundário.
const primaryQuickPayments = computed(() => (props.quickPayments || []).filter((m) => !m.secondary));
const secondaryQuickPayments = computed(() => (props.quickPayments || []).filter((m) => m.secondary));
const sheetOpen = ref(false);
const lineAdjustmentsBlocked = computed(() => Boolean(props.lineAdjustmentsBlockedReason));
const primaryText = computed(() => props.primaryLabel || "Pagamento");
const primaryIconName = computed(() => props.primaryIcon || "lucide:credit-card");
const canMove = computed(() => !props.hideMove);

// ⚠️ Cada evento de linha carrega o `line_id`, nunca o sku. Com duas linhas do
// mesmo produto na comanda — que é o que este WP passou a permitir — o sku
// endereça as duas ao mesmo tempo: o desconto do segundo chá caía no primeiro e
// a observação aparecia nos dois.
const emit = defineEmits<{
  increment: [string];
  decrement: [string];
  remove: [string];
  /** "Desfazer" do toast de remoção: devolve a linha exatamente como estava. */
  restore: [POSCartItem];
  setQty: [string, number];
  /** Observação da linha (padrão Odoo Note): viaja no intent e chega ao KDS. */
  setNotes: [string, string];
  /** line_id, valor (% ou reais, conforme o formato), motivo, formato. */
  setDiscount: [string, number, string, "percent" | "fixed"];
  /** O desconto que o operador está digitando (antes do Aplicar), para a prévia
   *  perguntar ao servidor o que ele faz na linha. Valor 0 limpa a prévia. */
  previewDiscount: [lineId: string, kind: "percent" | "fixed", value: number];
  /** Operator unit-price override (numpad "Preço"); gated by manager approval. */
  prepare: [];
  /** Transferir: com linhas marcadas (ou "Transferir esta linha") o diálogo nasce com
   *  elas. Os três destinos (outra comanda, comanda nova, juntar) moram no diálogo. */
  move: [lineIds?: string[]];
  /** + numa linha que já está na cozinha: as unidades novas vão numa linha nova, a
   *  enviar. `done` devolve o line_id dela, para o editor seguir a linha nova. */
  addLike: [lineId: string, qty: number, done: (lineId: string) => void];
  /** "Reenviar com a observação": cancela na cozinha e envia de novo esta linha. */
  resend: [lineId: string];
  /** "Liberar comanda" do menu da comanda (a confirmação mora no cabeçalho da venda). */
  release: [];
  /** Há rascunho aberto (desconto, observação) ou linhas marcadas: o envio automático espera. */
  autoFireHold: [held: boolean];
  /**
   * Linha já na cozinha que SAIU ou DIMINUIU na conta (decisão do dono, 10/10/2026):
   * cancelar na cozinha pelo caminho canônico (o "cancelar envio" do servidor). `units`
   * ausente = a linha inteira; presente = só a diferença. `done(ok)` diz se a cozinha
   * recebeu, e a coluna diz isso em palavra.
   */
  cancelInKitchen: [entries: Array<{ lineId: string; units?: number }>, done: (ok: boolean) => void];
  fire: [];
  unfire: [string];
  /** Multi-select batch (spec §2.2): fire/unfire exatamente estas linhas. */
  fireLines: [string[], (success: boolean) => void];
  unfireLines: [string[], (success: boolean) => void];
  requestTab: [];
  /** Pagar direto na folha por um meio (PIX, Maquininha): abre o Pagamento já nele. */
  pay: [method: string];
  /** Envio Auto (true) ou Manual (false) para as estações desta comanda. */
  autoFireChange: [on: boolean];
}>();

// A SELEÇÃO É O ALVO (dono, 13/10/2026): tudo o que age sobre itens (quantidade,
// desconto, observação, enviar, transferir, remover) age no que está MARCADO, e a marca
// aparece na caixa no mesmo toque. Tocar uma linha marca só ela (e abre a quantidade);
// a caixa, o Espaço e o toque longo somam ou tiram uma; Shift + clique marca o
// intervalo; com duas ou mais, tocar uma linha soma ou tira (um toque distraído não joga
// as marcas fora). Nada marcado: Enviar e Transferir valem para a comanda inteira, e o
// teclado físico digita a quantidade da última linha lançada. Lançar um produto não
// marca nada: o F9 de quem lança três itens continua mandando os três.
// A seleção é um conjunto de `line_id`s, a mesma chave que fire/unfire mandam ao servidor.
const selected = ref<Set<string>>(new Set());
const selection = computed(() => selectionView(props.items, selected.value));
const marked = computed(() => markedSummary(props.items, selected.value));
// O cabeçalho da comanda conta ITENS, não linhas — a mesma grandeza da cozinha,
// do resumo do pagamento, do quadro de comandas e da tela virada para o
// cliente. Era o último lugar do app que ainda falava linha, e o mais lido.
const cartUnits = computed(() => countUnits(props.items));
/** Duas ou mais marcadas: o bloco do lote (a quantidade, que é de uma linha, sai). */
const selectMode = computed(() => selection.value.count >= 2);
/** A única marcada (o bloco de uma linha, com a quantidade), ou "". */
const selectedLineId = computed(() => (selection.value.count === 1 ? selection.value.lineIds[0]! : ""));
function isSelected(lineId: string) {
  return selected.value.has(lineId);
}
const markAnchor = ref("");
function applyMark(next: Set<string>) {
  const before = selected.value.size;
  selected.value = next;
  const after = next.size;
  if ((before >= 2) !== (after >= 2) || after === 0) {
    // Trocar de objeto fecha o rascunho que era do outro.
    discountOpen.value = false;
    noteDraft.value = null;
    numpadMode.value = "qty";
  }
  if (after === 1) qtyWas.value = qtyOf([...next][0]!);
  syncBufferToMode();
}
function toggleSelect(lineId: string, range = false) {
  const anchor = markAnchor.value && selected.value.has(markAnchor.value) ? markAnchor.value : selectedLineId.value;
  if (range && anchor) {
    applyMark(markRange(props.items, selected.value, anchor, lineId));
  } else {
    applyMark(toggleMarkRule(selected.value, lineId));
  }
  markAnchor.value = lineId;
}
function clearSelection() {
  selected.value = new Set();
}
/** Esc, "Desmarcar" ou o ✕ do bloco: nada marcado, os rascunhos fecham. */
function unmarkAll() {
  applyMark(new Set());
}
// A seleção acompanha a comanda: linha que saiu sai da seleção. E LANÇAR LIMPA A
// SELEÇÃO DE UMA (o teclado passa a digitar a quantidade da linha nova), a não ser que
// a marcada seja a própria linha nova (o "+" numa linha da cozinha abre a linha nova).
watch(
  () => props.items.map((item) => item.line_id).join("|"),
  (ids, previous) => {
    const pruned = pruneSelection(selected.value, props.items);
    const grew = ids.split("|").length > (previous ? previous.split("|").length : 0) && Boolean(previous);
    const newest = props.items[props.items.length - 1]?.line_id;
    if (grew && pruned.size === 1 && !pruned.has(newest || "")) applyMark(new Set());
    else if (pruned.size !== selected.value.size) applyMark(pruned);
  },
);
/** Tocar a linha marca SÓ ela (e abre a quantidade); tocar a única marcada desmarca.
 *  Com duas ou mais, o toque soma ou tira; Shift + clique marca o intervalo. O toque
 *  longo já marcou: o clique que o segue não faz nada. */
// O foco por teclado (Tab) marca a linha como o toque; o foco que vem de um clique
// espera o clique, que decide.
let rowPointer = false;
function onRowFocus(lineId: string) {
  if (rowPointer) return;
  if (!selectMode.value && selectedLineId.value !== lineId) selectLine(lineId);
}
function onRowClick(lineId: string, event: MouseEvent) {
  rowPointer = false;
  if (pressMarked.value) {
    pressMarked.value = false;
    return;
  }
  if (event.shiftKey || selectMode.value) {
    toggleSelect(lineId, event.shiftKey);
    return;
  }
  if (selectedLineId.value === lineId) {
    unmarkAll();
    return;
  }
  selectLine(lineId);
  markAnchor.value = lineId;
}
// Toque longo marca (tablet e celular): o toque curto continua abrindo a linha.
let pressTimer: ReturnType<typeof setTimeout> | null = null;
const pressMarked = ref(false);
function startPress(lineId: string, event: PointerEvent) {
  rowPointer = true;
  if (event.pointerType === "mouse") return;
  pressMarked.value = false;
  pressTimer = setTimeout(() => {
    pressMarked.value = true;
    toggleSelect(lineId);
  }, 500);
}
function endPress() {
  if (pressTimer) clearTimeout(pressTimer);
  pressTimer = null;
}
// O ENVIO AUTOMÁTICO ESPERA o rascunho e as marcas: ninguém quer a linha indo à cozinha
// no meio da observação que está sendo escrita.
const batchPending = ref(false);
// ATO EM LOTE CONCLUÍDO LIMPA AS MARCAS (regra única do estudo); no erro, ficam.
function completeBatch(success: boolean) {
  batchPending.value = false;
  if (success) clearSelection();
}
function batchFire() {
  if (
    props.loading ||
    props.saving ||
    props.firing ||
    props.offline ||
    batchPending.value ||
    !props.fireAction.present ||
    !props.fireAction.enabled
  )
    return;
  if (!selection.value.canFire) return;
  batchPending.value = true;
  emit("fireLines", selection.value.lineIds, completeBatch);
}
function batchUnfire() {
  if (
    props.loading ||
    props.saving ||
    props.firing ||
    props.offline ||
    batchPending.value ||
    !props.unfireAction.present ||
    !props.unfireAction.enabled
  )
    return;
  if (!selection.value.canUnfire) return;
  batchPending.value = true;
  emit("unfireLines", selection.value.lineIds, completeBatch);
}
// Remover o LOTE confirma e oferece Desfazer, como remover uma (uma regra só para
// destruir, 1 ou N): a seleção pode ter linha já enviada e o operador pode ter marcado a mais.
function batchRemove() {
  if (props.loading || props.saving) return;
  const lineIds = selection.value.lineIds;
  if (!lineIds.length) return;
  const hasFired = lineIds.some(
    (lineId) => props.items.find((item) => item.line_id === lineId)?.fired,
  );
  confirmAction.value = { kind: "batch", lineIds, units: selection.value.units, hasFired };
}

// Kitchen handoff (spec §2.5): the fire bar and per-line state are shaped from
// the Projection's Actions + per-line `fired`, never decided here.
const fireBar = computed(() =>
  fireBarView({
    items: props.items,
    affordance: props.fireAction,
    hasOpenTab: props.hasOpenTab,
    busy: props.loading || props.firing,
  }),
);
// O Enviar segue a seleção: com marcados, "Enviar marcados" (e o F9 também).
const fireCell = computed(() =>
  fireCellView({
    unfired: fireBar.value.unfired,
    label: fireBar.value.label,
    disabled: fireBar.value.disabled,
    markedLines: selection.value.count,
    markedFirable: selection.value.firableLineIds.length,
    offline: Boolean(props.offline),
  }),
);
function onFireCell() {
  if (fireCell.value.onlyMarked) batchFire();
  else emit("fire");
}
function lineKitchenState(item: POSCartItem) {
  return kitchenLineState(item, { canUnfire: props.unfireAction.present });
}

// Cor só onde tem significado (PDV neutro): pronto é verde, cancelado é
// vermelho, o resto é cinza como toda a tela.
function badgeTone(tone: KitchenBadgeView["tone"]): string {
  if (tone === "success") return "bg-success/10 text-success";
  if (tone === "destructive") return "bg-destructive/10 text-destructive";
  // Divergência não é erro da cozinha nem cancelamento: é uma conta que não
  // fecha, e pede o âmbar de "olhe para isto", não o vermelho de "deu errado".
  if (tone === "warning")
    return "bg-warning/10 text-warning";
  return "bg-muted text-muted-foreground";
}

// O total da comanda é o do SERVIDOR (a revisão), nunca a soma local: regra do
// dono (09/10), total que ainda pode mudar não aparece como definitivo. Sem a
// revisão, o lugar do número diz "Calculando…" (ou "Não calculado", quando ela
// falhou; o Pagamento diz o motivo e oferece "Tentar de novo").
const totalText = computed(() => saleTotalText(props.total));
// Sem conexão o número aparece (a venda de balcão segue), com o rótulo dizendo de
// onde ele veio: é a soma da tela pela última leitura de preços.
const totalConfirmed = computed(() => props.total.status === "confirmed" || props.total.status === "offline");
const totalShown = computed(() => props.total.status !== "hidden");

/** O selo do desconto que venceu a linha. Usa `reasonOptions`, que normaliza a
 *  lista do servidor e cai nos motivos padrão: o selo diz "Cortesia", não o ref. */
function discountBadge(item: POSCartItem) {
  // Com o preço da linha ainda a caminho, o selo diz o desconto PEDIDO: o
  // vencedor anterior (e a etiqueta riscada) são da linha de antes do toque.
  if (item.price_pending) {
    return manualDiscountLabel(item, reasonOptions.value) || lineDiscountBadge(item, reasonOptions.value);
  }
  return (
    lineDiscountBadge(item, reasonOptions.value) ||
    (lineListTotalDisplay(item) ? "Desconto aplicado" : "")
  );
}
/** O selo na linha: o alcance do desconto, sem o motivo. "−R$ 1,00 por unidade ·
 *  −R$ 3,00 na linha" quando a linha tem mais de uma unidade (o desconto em R$ é
 *  por unidade, regra do kernel); em %, o percentual e o valor na linha. */
function compactDiscount(item: POSCartItem) {
  return lineDiscountCompact(item, reasonOptions.value) || discountBadge(item);
}
/** O detalhe da linha aberta: o motivo e o alcance. */
function discountDetail(item: POSCartItem) {
  return lineDiscountDetail(item, reasonOptions.value) || discountBadge(item);
}
// O teclado age sobre a linha selecionada, em três modos: "qty" (inteiro, o
// primeiro dígito substitui), "disc" (desconto em %) e "disc_brl" (desconto em
// R$ — entrada decimal, reais primeiro, vírgula → centavos).
//
// ⚠️ O terceiro modo era PREÇO: o operador digitava o preço unitário à mão. Ele
// saiu inteiro. Preço à mão não passava pela régua do desconto — não tinha
// limite da loja, não tinha motivo, não competia no "maior desconto ganha", não
// aparecia como desconto em lugar nenhum, e ainda CONGELAVA a linha contra
// reprecificação, com um portão de gerente só dele. Eram dois modelos
// concorrentes para a mesma pergunta ("quanto o cliente paga a menos"), e o
// segundo furava a régua do primeiro.
//
// O que ficou é o MESMO mecanismo em dois formatos: % ou R$, com motivo, com
// limite, e com o gerente sendo chamado pela mesma régua. A entrada decimal com
// vírgula é herança direta do modo preço — ela some do preço e reaparece aqui.
const MAX_QTY = 999;
const expandedLineId = ref("");

// O card da cozinha da linha: estação, itens, disparo, estado — e o "Pronto" da
// estação sem tela. Guarda o line_id (não a linha): o push da cozinha troca o
// array de itens, e o diálogo aberto acompanha o estado novo.
const kitchenLineId = ref("");
const kitchenLine = computed(() => props.items.find((item) => item.line_id === kitchenLineId.value) ?? null);
function hasKitchenCard(item: POSCartItem): boolean {
  return Boolean(item.fired && item.kitchen_tickets?.length);
}
const detailsPrefix = useId();
function detailsId(lineId: string) {
  return `${detailsPrefix}-${encodeURIComponent(lineId)}`;
}
watch(
  () => props.items.map((item) => item.line_id),
  (ids) => {
    if (!ids.includes(expandedLineId.value)) expandedLineId.value = "";
  },
);
const numpadBuffer = ref("");
const numpadFresh = ref(true);
const numpadMode = ref<"qty" | "disc" | "disc_brl">("qty");
/** A digitação acaba quando a linha para de piscar: sem tecla por este tempo. */
const TYPING_END_MS = 1200;
/** A digitação em curso: a quantidade de antes, e se já se provou que era um código. */
let qtyTyping: { before: number; refused: boolean } | null = null;
let typingTimer: ReturnType<typeof setTimeout> | null = null;
let lastKeyAt = 0;
/** Só vale no fim da digitação: na linha enviada (cancelar na cozinha não se desfaz) e no zero. */
const qtyHeld = ref(false);
/** O formato que o teclado está digitando agora. */
const discountKind = computed<"percent" | "fixed">(() =>
  numpadMode.value === "disc_brl" ? "fixed" : "percent",
);
/** Os dois modos de desconto, para os guardas que não se importam com o formato. */
const inDiscountMode = computed(() => numpadMode.value !== "qty");

const defaultReasons = [
  { ref: "cortesia", label: "Cortesia" },
  { ref: "fidelidade", label: "Fidelidade" },
  { ref: "qualidade", label: "Qualidade" },
];
const reasonOptions = computed(() => {
  const raw = props.discountReasons;
  if (raw?.length) {
    return raw.map((r) =>
      typeof r === "string"
        ? { ref: r, label: r }
        : { ref: r.ref, label: r.label || r.ref },
    );
  }
  return defaultReasons;
});
const discountReason = ref("");

// The numpad always targets a line: the explicitly selected one, or — when none
// is selected — the last added/edited line. So a single-item ticket is editable
// without tapping it first.
const activeLineId = computed(() => selectedLineId.value || (props.items[props.items.length - 1]?.line_id ?? ""));
const activeItem = computed(
  () => props.items.find((item) => item.line_id === activeLineId.value) || null,
);

function qtyOf(lineId: string): number {
  return props.items.find((item) => item.line_id === lineId)?.qty || 0;
}

/** Segurada à espera da cozinha, a quantidade não some calada quando a linha ou a tela muda. */
function dropHeldQty() {
  if (qtyHeld.value) toast.info("A quantidade digitada não entrou. Confira a linha e digite de novo.");
  qtyHeld.value = false;
}
function syncBufferToMode() {
  dropHeldQty();
  qtyTyping = null;
  numpadFresh.value = true;
  if (numpadMode.value === "qty") {
    numpadBuffer.value = String(qtyOf(activeLineId.value));
    return;
  }
  const item = activeItem.value;
  discountReason.value =
    item?.discount?.reason || reasonOptions.value[0]?.ref || "cortesia";
  // Só semeia o campo com o desconto que já existe se ele for do MESMO formato:
  // um "10" de dez por cento aparecendo como dez reais ao trocar de aba é o
  // operador dando um desconto que ele não pediu.
  const vigente =
    item?.discount?.value &&
    (item.discount.type || "percent") === discountKind.value
      ? item.discount.value
      : 0;
  numpadBuffer.value = vigente
    ? discountKind.value === "fixed"
      ? vigente.toFixed(2).replace(".", ",")
      : String(vigente)
    : "";
}

watch(activeLineId, () => syncBufferToMode());
watch(numpadMode, () => syncBufferToMode());

// "Quantidade de Cappuccino (era 1)" (v4 tablet): o número de quando o editor
// abriu a linha, para o operador conferir o que mudou.
const qtyWas = ref(0);
/** Marca só esta linha: o bloco de uma linha, com a quantidade. */
function selectLine(lineId: string) {
  if (selectedLineId.value === lineId) return;
  applyMark(new Set([lineId]));
}
/** A linha vai à cozinha quando for enviada (há estação para o produto dela). */
function goesToKitchen(item: POSCartItem): boolean {
  return !item.fired && Boolean(props.kitchenStations?.[item.sku]);
}
// Com itens a enviar, a folha fechada promove "Enviar à cozinha" a primária e o
// Pagamento fica ao lado, contornado (v4 `pos-tablet-fluxo` 1).
const sheetFirePrimary = computed(() => Boolean(props.sheet && fireBar.value.visible && fireBar.value.unfired && !fireBar.value.disabled));

// O corpo da comanda é um só: a coluna da mesa e a gaveta do celular reusam o mesmo
// molde (`DefineTicketBody` / `ReuseTicketBody`).
const [DefineTicketBody, ReuseTicketBody] = createReusableTemplate();
const [DefineFireButton, ReuseFireButton] = createReusableTemplate();
const [DefineBlockTitle, ReuseBlockTitle] = createReusableTemplate();
const [DefineEditPanels, ReuseEditPanels] = createReusableTemplate();
const [DefineBlockNotices, ReuseBlockNotices] = createReusableTemplate();
const [DefineControlGrid, ReuseControlGrid] = createReusableTemplate<{ rows: ControlCell[][]; block: "line" | "marked" | "tab" }>();
// O estado da cozinha em palavra (o que falta e o que já foi), no lugar do botão
// apagado de quando não há nada a enviar.
// A GRADE DE CONTROLES DA COMANDA (dono, 10/10): duas colunas de mesma largura,
// tudo alinhado, em dois blocos com um separador discreto entre eles.
// · O bloco da LINHA, só com uma linha aberta no editor (mouse e teclado):
//   quantidade | Remover; Desconto | Observação.
// · O bloco da COMANDA, sempre, numa posição fixa logo acima do Pagamento (não pula
//   quando o editor abre ou fecha): Enviar à cozinha | Transferir. As duas na mesma
//   linha porque são da comanda e às vezes são as únicas. Dividir conta mora SÓ no
//   Pagamento (dono, 13/10/2026): é pagar em partes, e a venda não paga.
// Célula sem par ocupa as duas colunas: sem buraco.
type ControlCell = "qty" | "move" | "remove" | "fire" | "discount" | "transfer" | "note";
const lineControlsInGrid = computed(() => Boolean(activeItem.value) && editorVisible.value && !touchEditor.value);
// O Transferir do pé é o mesmo ato do F10: com marcadas, só elas; sem marcas, o diálogo
// abre para escolher. Só numa comanda aberta, e nunca na edição de encomenda.
const canTransferTab = computed(() => canMove.value && props.hasOpenTab && !props.primaryLabel);
// A folha aberta do tablet e do celular troca o pé pelos meios de pagar direto: lá o
// Transferir não tem o pé, e continua no ⋯ do cabeçalho (o único lugar dele ali).
const sheetPayFoot = computed(() => Boolean(props.sheet && props.quickPayments?.length && !props.primaryLabel));
const footTransfer = computed(() => canTransferTab.value && !sheetPayFoot.value);
// Com marcados, o Transferir segue a seleção como o Enviar ("Transferir marcados").
const transferMarked = computed(() => selection.value.count);
const transferFit = computed(() => {
  const n = transferMarked.value;
  return n
    ? { label: "Transferir marcados", shortLabel: "Transferir", icon: "i-lucide-arrow-right-left" }
    : { label: "Transferir itens", shortLabel: "Transferir", icon: "i-lucide-arrow-right-left" };
});
const lineRows = computed<ControlCell[][]>(() => {
  if (!lineControlsInGrid.value) return [];
  return lineAdjustmentsBlocked.value ? [["qty", "remove"]] : [["qty", "remove"], ["discount", "note"]];
});
// A edição em curso da linha (o desconto ou a observação) toma o lugar da grade.
const lineEditing = computed<"discount" | "note" | "">(() => {
  if (noteDraft.value) return "note";
  if (discountOpen.value && !lineAdjustmentsBlocked.value) return "discount";
  return "";
});
// O BLOCO DE N, nas MESMAS posições do bloco de 1 (posição fixa por verbo): o canto da
// Quantidade (que é de uma linha) sai. Com o Transferir no pé (dono, 13/10), ele segue o
// foco ali, como o Enviar, e o bloco não repete o botão: Remover ocupa a linha de cima.
// Na folha que paga direto (sem o pé), o canto continua sendo do Transferir.
const batchRows = computed<ControlCell[][]>(() => {
  const top: ControlCell[] = canMove.value && props.hasOpenTab && !footTransfer.value ? ["move", "remove"] : ["remove"];
  return lineAdjustmentsBlocked.value ? [top] : [top, ["discount", "note"]];
});
const tabRows = computed<ControlCell[][]>(() => {
  const row: ControlCell[] = [];
  if (fireBar.value.visible) row.push("fire");
  if (footTransfer.value) row.push("transfer");
  return row.length ? [row] : [];
});
// O rótulo que cabe (`OperatorButton`/`OperatorFitGroup` do kit): as ações da grade
// com o curto escrito à mão; o que vai ao lado do rótulo (contagem, tecla) entra na
// conta pelo `reserve` do grupo, em rem.
const COUNT_RESERVE_REM = 2;
const REMOVE_FIT = { label: "Remover", icon: "i-lucide-trash-2" } as const;
const fireFit = computed(() => ({
  label: fireCell.value.label,
  shortLabel: fireCell.value.shortLabel,
  icon: props.firing ? undefined : "i-lucide-chef-hat",
}));
const fireReserve = computed(() => (fireCell.value.count ? COUNT_RESERVE_REM : 0));
// O pé como um grupo de colunas iguais: as ações na ordem das células, cada uma com o
// que leva ao lado (a contagem do Enviar) e a tecla anunciada (cai junto com a irmã).
const tabFitActions = computed(() =>
  (tabRows.value[0] || []).map((cell) =>
    cell === "fire"
      ? {
          ...fireFit.value,
          reserve: fireReserve.value,
          shortcut: coarsePointer.value || fireCell.value.disabled ? undefined : "F9",
        }
      : { ...transferFit.value, shortcut: coarsePointer.value ? undefined : "F10" },
  ),
);
const kitchenState = computed(() => kitchenStateView({ unfired: fireBar.value.unfired, inKitchen: fireBar.value.inKitchen, ready: fireBar.value.ready }));
const kitchenStateText = computed(() => kitchenState.value.counts);
// ENVIO: AUTO · MANUAL (dono, 13/10/2026): o mesmo significado do interruptor da
// estação, agora como controle. A dica diz o QUANDO e o alcance (as estações desta
// comanda, em todas as comandas).
const AUTO_FIRE_OPTIONS = [
  { value: "auto", label: "Auto", on: true },
  { value: "manual", label: "Manual", on: false },
] as const;
const commandStations = computed(() => {
  const names = new Set<string>();
  for (const item of props.items) {
    const station = props.kitchenStations?.[item.sku];
    if (station) names.add(station);
  }
  return [...names];
});
const autoFireTitle = computed(() => {
  const where = commandStations.value.length ? ` Vale para ${commandStations.value.join(" e ")}, em todas as comandas.` : " Vale para todas as comandas.";
  return props.autoFire
    ? `Envio Auto: os itens a enviar vão sozinhos ao sair da comanda ou depois de 90 s sem mudança.${where}`
    : `Envio Manual: os itens só vão à cozinha no Enviar.${where}`;
});
const autoFireSkuSet = computed(() => new Set(props.autoFireSkus || []));

// A folha fechada é a barra da ação do momento (`OperatorActionBar`): a linha de
// contexto diz a comanda, os itens e a cozinha; o número é o total da revisão do
// servidor, e só quando confirmado. Enquanto a revisão corre, "Calculando…" fica na
// linha de contexto, em texto comum: nunca no lugar do número, como se fosse final.
const sheetTitle = computed(() => `${props.tabTitle ? `${props.tabTitle} · ` : ""}${cartUnits.value} ${cartUnits.value === 1 ? "item" : "itens"}`);
const sheetContextLabel = computed(() => {
  const bar = fireBar.value;
  const kitchen = bar.visible && bar.unfired
    ? `${bar.unfired} ainda não ${bar.unfired === 1 ? "foi" : "foram"} à cozinha`
    : kitchenProgressParts(bar).join(" · ");
  const pendingTotal = totalShown.value && !totalConfirmed.value ? totalText.value : "";
  return [sheetTitle.value, kitchen, pendingTotal].filter(Boolean).join(" · ");
});
const sheetAction = computed<OperatorActionBarAction>(() => {
  if (sheetFirePrimary.value) {
    return {
      label: fireBar.value.label,
      icon: "i-lucide-chef-hat",
      loading: props.firing,
      disabled: fireBar.value.disabled || props.firing,
      onSelect: () => emit("fire"),
    };
  }
  return {
    label: primaryText.value,
    icon: primaryIconName.value,
    loading: props.loading,
    disabled: !props.items.length || props.loading || props.saving || Boolean(props.saleBlockedReason),
    reason: props.items.length ? props.saleBlockedReason || undefined : "Escolha um produto para começar.",
    onSelect: () => emit("prepare"),
  };
});
// O curto "Comanda" deixa a ação principal com o rótulo no celular: as duas trocam de
// degrau juntas (o rótulo que cabe, kit), e sem curto o par pulava de "Ver a comanda ·
// Enviar à cozinha" direto para dois ícones, com o gesto do momento sem nome.
const sheetSecondary: OperatorActionBarAction = {
  label: "Ver a comanda",
  shortLabel: "Comanda",
  icon: "i-lucide-receipt-text",
  onSelect: () => {
    sheetOpen.value = true;
  },
};

// ── Editor da linha, sob demanda (v4) ─────────────────────────────────────────
// Aberto para a linha ativa (a tocada, ou a última lançada); "Fechar" (Esc) devolve
// a lista inteira até a próxima linha tocada, o próximo produto lançado ou o próximo
// dígito do teclado físico (o teclado continua editando a linha ativa, como sempre).
// No toque (tablet, prévia `pos-tablet.jpg`) o editor e o numérico só aparecem ao
// tocar a linha: a lista fica inteira enquanto se lança.
const coarsePointer = useMediaQuery("(pointer: coarse)");
// O tamanho dos controles da comanda no conjunto mínimo: `md` no mouse, `xl` no toque.
const controlSize = computed(() => (coarsePointer.value ? "xl" : "md"));
// A coluna de ações do numérico do toque: rótulo de ação não se corta ("Obser…" não
// diz nada); na coluna estreita do celular ele quebra a linha em vez de truncar.
const SIDE_KEY_UI = { label: `${WRAP_TEXT} text-center leading-tight`, leadingIcon: "size-4" };
/** Uma linha marcada: o bloco dela, com a quantidade. */
const editorVisible = computed(() => Boolean(selectedLineId.value) && Boolean(activeItem.value));
/** O bloco de ação existe: uma linha aberta ou várias marcadas. */
const blockVisible = computed(() => editorVisible.value || selectMode.value);
function closeEditor() {
  unmarkAll();
}

// O desconto abre no mesmo lugar do editor: formato (% ou R$), valor e motivo. Na
// seleção, vale para as linhas marcadas.
const discountOpen = ref(false);
const discountModes = [
  { ref: "disc", label: "Em %" },
  { ref: "disc_brl", label: "Em R$" },
] as const;
function toggleDiscount() {
  if (mutationBusy.value || lineAdjustmentsBlocked.value || props.offline) return;
  noteDraft.value = null;
  discountOpen.value = !discountOpen.value;
  const fixed = !selectMode.value && activeItem.value?.discount?.type === "fixed";
  if (discountOpen.value) setMode(fixed ? "disc_brl" : "disc");
  else setMode("qty");
}
// EDITAR UMA LINHA É SEMPRE NO MESMO LUGAR (dono, 10/10): o desconto e a observação
// abrem no bloco, no lugar da grade, e terminam em Cancelar ou Aplicar. O desconto é um
// RASCUNHO na mesa E no toque: o número e o motivo só valem no Aplicar (Enter, ou o
// Aplicar do numérico do toque); Cancelar (Esc) devolve a linha como estava.
const discountDraft = computed(() => true);
function applyDiscount() {
  const wasBatch = selectMode.value;
  commitDiscount();
  discountOpen.value = false;
  setMode("qty");
  if (wasBatch) unmarkAll();
}
function cancelDiscount() {
  discountOpen.value = false;
  setMode("qty");
}
// Na célula estreita o desconto vigente diz só o valor ("10%"), com o ícone.
/** O valor que o teclado tem agora, no formato do modo. */
const draftDiscountValue = computed(() =>
  discountKind.value === "fixed" ? moneyEntryToReais(numpadBuffer.value) : clampPercent(numpadBuffer.value),
);
// A prévia pergunta ao SERVIDOR (a revisão, com o desconto digitado na linha):
// a tela não faz a conta do motor. Só na linha aberta; no lote cada linha tem a
// sua conta, e o painel não soma.
watch(
  () => [discountOpen.value, selectMode.value, activeLineId.value, discountKind.value, draftDiscountValue.value] as const,
  ([open, batch, lineId, kind, value]) => {
    if (!open || batch || !lineId) return;
    emit("previewDiscount", lineId, kind, value);
  },
);
/** O alcance do que está sendo digitado, na linha aberta, dito pelo servidor:
 *  "R$ 1,00 por unidade · R$ 3,00 na linha" (só com mais de uma unidade) ou
 *  "10% · R$ 2,07 na linha". Se o automático da linha é maior, diz que não vale.
 *  Enquanto a revisão corre, "Calculando…", no mesmo lugar e na mesma linha. */
const discountDraftReach = computed<{ text: string; tone: "value" | "pending" | "warning" } | null>(() => {
  const item = activeItem.value;
  if (selectMode.value || !item || !discountOpen.value) return null;
  const value = draftDiscountValue.value;
  if (!(value > 0)) return null;
  const preview = props.discountPreview;
  const answered = preview && preview.lineId === item.line_id && preview.kind === discountKind.value && preview.value === value;
  if (!answered || preview.status === "pending") return { text: "Calculando…", tone: "pending" };
  if (preview.status !== "ready" || !preview.price) return null;
  const outcome = draftDiscountOutcome(item, discountKind.value, value, preview.price);
  if (!outcome) return null;
  if (outcome.kind === "discarded") return { text: `Não vale: "${outcome.winner}" é maior`, tone: "warning" };
  const reach = outcome.reach;
  if (reach.percent === null && !reach.multiUnit) return null;
  return { text: discountReachText(reach), tone: "value" };
});
const discountShortLabel = computed(() => {
  const discount = activeItem.value?.discount;
  if (!discount?.value) return "";
  return discount.type === "fixed"
    ? formatBRL(Math.round(discount.value * 100))
    : `${String(discount.value).replace(".", ",")}%`;
});
const discountButtonLabel = computed(() => {
  const discount = activeItem.value?.discount;
  if (!discount?.value) return "Desconto";
  return discount.type === "fixed"
    ? `Desconto: ${formatBRL(Math.round(discount.value * 100))}`
    : `Desconto: ${String(discount.value).replace(".", ",")}%`;
});

// O numérico da tela: no desconto (valor com vírgula) e, nos dispositivos de toque
// (tablet, sem teclado físico), também para a quantidade. No balcão com teclado, a
// quantidade se digita direto (a dica fica no pé da lista).
const numpadVisible = computed(() => {
  if (selectMode.value) return discountOpen.value && !lineAdjustmentsBlocked.value;
  if (!editorVisible.value) return false;
  // No toque o numérico mora DENTRO do editor (um instrumento só, v4 tablet b).
  if (touchEditor.value) return false;
  return discountOpen.value;
});
/** O editor de toque (v4 `pos-tablet.jpg` b): "Quantidade de X (era 1)", a caixa
 *  grande, o numérico 3×4 de 64 px e a coluna Desconto · Observação · Remover ·
 *  Pronto. Um instrumento só para a quantidade, sem −/+ duplicado. */
const touchEditor = computed(() => coarsePointer.value && editorVisible.value);
/** O que a caixa grande mostra: a quantidade, ou o desconto que se digita. */
const touchEditorValue = computed(() => {
  const item = activeItem.value;
  if (!item) return "";
  if (inDiscountMode.value) return numpadMode.value === "disc_brl" ? `R$ ${numpadBuffer.value || "0"}` : `${numpadBuffer.value || "0"}%`;
  return isWeighedLine(item) ? lineQtyLabel(item) : String(item.qty);
});
/** Quem lançou e quem editou a linha ativa, numa frase (era o "⌄" da linha). */
const activeAuthorship = computed(() => {
  const a = activeItem.value?.authorship;
  if (!a) return "";
  const parts = [];
  if (a.created_by) parts.push(`Lançado por ${a.created_label || a.created_by}`);
  if (a.updated_by) parts.push(`editado por ${a.updated_label || a.updated_by}`);
  return parts.join(", ");
});

/** "Na cozinha 21:52": o selo da cozinha com a hora do envio, quando ela existe. */
function kitchenFact(item: POSCartItem): string {
  const badge = kitchenBadge(item);
  const firedAt = item.kitchen_tickets?.[0]?.fired_at_display || "";
  return badge.label === "Na cozinha" && firedAt ? `${badge.label} ${firedAt}` : badge.label;
}

function setMode(mode: "qty" | "disc" | "disc_brl") {
  numpadMode.value = mode;
}
/** O botão da quantidade TOMA o teclado: com a busca de produto ainda focada
 *  (o Enter que lançou o item mantém o foco nela), o "5" digitado depois caía na
 *  busca e a quantidade não mudava (beta test de 05/11/2026, PDV2-10). Sem campo
 *  focado, os dígitos chegam ao numpad da linha (`onWindowKeydown`). */
function takeKeyboardForQty() {
  if (!import.meta.client) return;
  const active = document.activeElement;
  if (active instanceof HTMLInputElement || active instanceof HTMLTextAreaElement) active.blur();
}

// Observação da linha (Odoo Note): o texto da linha ativa, escrito NO EDITOR (o mesmo
// lugar do desconto), com Cancelar ou Aplicar. Enter aplica; Shift Enter quebra a linha.
// O dado já existia (POSCartItem.notes, intent, KDS). Nas marcadas, a mesma observação
// vai para todas ("para viagem", "sem glúten"); o rascunho nasce com a que elas já
// dividem, ou vazio quando cada uma tem a sua.
const noteDraft = ref<{ lineIds: string[]; text: string } | null>(null);
const noteField = ref<{ textareaRef?: HTMLTextAreaElement; $el?: HTMLElement } | null>(null);
function openNoteDialog() {
  if (lineAdjustmentsBlocked.value) return;
  discountOpen.value = false;
  setMode("qty");
  if (selectMode.value) {
    const chosen = props.items.filter((item) => selected.value.has(item.line_id));
    const notes = new Set(chosen.map((item) => (item.notes || "").trim()));
    noteDraft.value = { lineIds: chosen.map((item) => item.line_id), text: notes.size === 1 ? [...notes][0]! : "" };
  } else {
    const item = activeItem.value;
    if (!item) return;
    noteDraft.value = { lineIds: [item.line_id], text: item.notes || "" };
  }
  void nextTick(() => {
    const field = noteField.value?.textareaRef || noteField.value?.$el?.querySelector?.("textarea");
    field?.focus();
  });
}
// "Reenviar com a observação" (a linha já na cozinha, que ainda pode cancelar).
const resendOffer = ref("");
function saveNote() {
  const draft = noteDraft.value;
  noteDraft.value = null;
  if (!draft) return;
  const text = draft.text.trim();
  const single = draft.lineIds.length === 1 ? props.items.find((item) => item.line_id === draft.lineIds[0]) : null;
  draft.lineIds.forEach((lineId) => emit("setNotes", lineId, text));
  if (single && offersResendWithNote({
    fired: Boolean(single.fired),
    cancellable: lineKitchenState(single) === "fired_cancellable" && props.unfireAction.enabled,
    before: single.notes || "",
    after: text,
  })) {
    resendOffer.value = single.line_id;
  }
  if (draft.lineIds.length > 1) unmarkAll();
}
function resendWithNote() {
  const lineId = resendOffer.value;
  resendOffer.value = "";
  if (lineId) emit("resend", lineId);
}
watch(activeLineId, (lineId) => {
  if (resendOffer.value && resendOffer.value !== lineId) resendOffer.value = "";
});
function cancelNote() {
  noteDraft.value = null;
}
function onNoteKeydown(event: KeyboardEvent) {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    saveNote();
  } else if (event.key === "Escape") {
    event.preventDefault();
    event.stopPropagation();
    cancelNote();
  }
}
// Trocar de linha fecha a edição que estava aberta (nada fica pendurado em outra linha).
watch(activeLineId, () => {
  const draft = noteDraft.value;
  if (draft && draft.lineIds.length === 1 && draft.lineIds[0] !== activeLineId.value) noteDraft.value = null;
});

// Remover item PERGUNTA, sempre. Já foi "direto com Desfazer", e o balcão
// discordou: o gesto que mais remove é o backspace zerando a quantidade, e ali
// ninguém teve intenção de excluir — o item sumia e o operador ficava
// procurando um toast que já tinha passado. Um modal custa um toque; recontar o
// pedido do cliente custa a venda.
const confirmAction = ref<
  | { kind: "line"; lineId: string; name: string; fired: boolean; shrink: FiredLineShrink }
  | { kind: "batch"; lineIds: string[]; units: number; hasFired: boolean }
  | null
>(null);
const confirmTitle = computed(() => {
  const action = confirmAction.value;
  if (!action) return "";
  if (action.kind === "batch") {
    // ITENS, não linhas: o que sai do pedido são os três croissants, não "1".
    return action.units === 1
      ? "Remover o item selecionado?"
      : `Remover ${action.units} itens selecionados?`;
  }
  // Item já na cozinha é outra conversa: sair da conta o tira do fogão também.
  return action.fired
    ? "Remover item enviado à cozinha?"
    : `Remover ${action.name}?`;
});
const confirmCta = computed(() => {
  const action = confirmAction.value;
  if (action?.kind === "line" && action.shrink.kind === "cancel") return "Remover e cancelar na cozinha";
  if (action?.kind === "batch" && action.hasFired) return action.units > 1 ? "Remover e cancelar na cozinha" : "Remover e cancelar na cozinha";
  return action?.kind === "batch" && action.units > 1 ? "Remover itens" : "Remover item";
});
/** A cozinha ainda pode cancelar esta linha (ticket não pronto e o servidor oferece). */
function kitchenCancellable(item: POSCartItem): boolean {
  return lineKitchenState(item) === "fired_cancellable" && props.unfireAction.present && props.unfireAction.enabled;
}
// O fato que fica na linha depois de cancelar PARTE dela ("2 cancelados na cozinha"):
// estado de tela, some quando a linha sai.
const cancelledUnits = ref<Record<string, number>>({});
watch(
  () => props.items.map((item) => item.line_id).join("|"),
  () => {
    const present = new Set(props.items.map((item) => item.line_id));
    const next = Object.fromEntries(Object.entries(cancelledUnits.value).filter(([id]) => present.has(id)));
    if (Object.keys(next).length !== Object.keys(cancelledUnits.value).length) cancelledUnits.value = next;
  },
);
/**
 * A conta tirou unidades de uma linha enviada: a cozinha recebe o cancelamento (só a
 * diferença, ou a linha inteira) pelo caminho canônico, e a coluna diz o que houve.
 * Pronto já não se cancela: sai só da conta, e a frase diz isso. Sem conexão a
 * cozinha não recebe, e a frase manda avisar de voz. `undo`: o Desfazer da remoção.
 */
function applyShrink(item: POSCartItem, shrink: FiredLineShrink, undo?: () => void) {
  const action = undo ? { action: { label: "Desfazer", onClick: undo } } : undefined;
  if (shrink.kind === "none") return;
  if (shrink.kind === "account-only" || props.offline) {
    toast(firedLineShrinkMessage(item.name, shrink, shrink.kind === "account-only" ? "done" : "failed"), action);
    return;
  }
  emit("cancelInKitchen", [{ lineId: item.line_id, units: shrink.whole ? undefined : shrink.units }], (ok) => {
    toast(firedLineShrinkMessage(item.name, shrink, ok ? "done" : "failed"), action);
    if (ok && !shrink.whole) {
      cancelledUnits.value = { ...cancelledUnits.value, [item.line_id]: (cancelledUnits.value[item.line_id] || 0) + shrink.units };
    }
  });
}
/** Desfazer depois de a cozinha cancelar: a linha volta A ENVIAR (a cozinha já não a tem). */
function restorable(item: POSCartItem, cancelled: boolean): POSCartItem {
  if (!cancelled) return { ...item };
  const { fired: _fired, fired_qty: _firedQty, kitchen_status: _status, kitchen_tickets: _tickets, ...rest } = item;
  return { ...rest, fired: false };
}
function askRemove(lineId: string) {
  if (props.loading || props.saving) return;
  const item = props.items.find((entry) => entry.line_id === lineId);
  if (!item) return;
  confirmAction.value = {
    kind: "line",
    lineId,
    name: item.name || "item",
    fired: Boolean(item.fired),
    shrink: firedLineShrink(item, 0, kitchenCancellable(item)),
  };
}
/** O "Desfazer" continua existindo depois do SIM: confirmar não torna o engano
 *  impossível, só deliberado. */
function removeWithUndo(item: POSCartItem) {
  const shrink = firedLineShrink(item, 0, kitchenCancellable(item));
  const snapshot = restorable(item, shrink.kind === "cancel");
  if (selected.value.has(item.line_id)) applyMark(new Set([...selected.value].filter((id) => id !== item.line_id)));
  emit("remove", item.line_id);
  const undo = () => emit("restore", snapshot);
  if (shrink.kind === "none") {
    toast(`${snapshot.name} removido.`, { action: { label: "Desfazer", onClick: undo } });
    return;
  }
  applyShrink(item, shrink, undo);
}
function cancelConfirm() {
  confirmAction.value = null;
}
function runConfirm() {
  const action = confirmAction.value;
  confirmAction.value = null;
  if (!action) return;
  if (action.kind === "batch") {
    // N como 1: confirma E oferece Desfazer (devolve cada linha como estava).
    const chosen = action.lineIds
      .map((lineId) => props.items.find((entry) => entry.line_id === lineId))
      .filter((item): item is POSCartItem => Boolean(item));
    const shrinks = chosen.map((item) => ({ item, shrink: firedLineShrink(item, 0, kitchenCancellable(item)) }));
    const toCancel = shrinks.filter(({ shrink }) => shrink.kind === "cancel");
    const ready = shrinks.filter(({ shrink }) => shrink.kind === "account-only").length;
    const snapshots = shrinks.map(({ item, shrink }) => restorable(item, shrink.kind === "cancel"));
    unmarkAll();
    chosen.forEach((item) => emit("remove", item.line_id));
    const units = action.units;
    const base = `${units} ${units === 1 ? "item removido" : "itens removidos"}`;
    const readyNote = ready ? `; ${ready === 1 ? "1 já estava pronto e saiu" : `${ready} já estavam prontos e saíram`} só da conta` : "";
    const undo = { action: { label: "Desfazer", onClick: () => snapshots.forEach((item) => emit("restore", item)) } };
    if (!toCancel.length) {
      toast(`${base}${readyNote}.`, undo);
      return;
    }
    const cancelled = toCancel.length;
    const say = (ok: boolean) => ok
      ? `${base}: ${cancelled === 1 ? "1 cancelado" : `${cancelled} cancelados`} na cozinha${readyNote}.`
      : `${base}, mas a cozinha não recebeu o cancelamento: avise de voz${readyNote}.`;
    if (props.offline) {
      toast(say(false), undo);
      return;
    }
    emit("cancelInKitchen", toCancel.map(({ item }) => ({ lineId: item.line_id })), (ok) => toast(say(ok), undo));
    return;
  }
  const item = props.items.find((entry) => entry.line_id === action.lineId);
  if (item) removeWithUndo(item);
}

// ── As portas do raro (o ⋯ único da suíte, `OperatorMoreMenu`) ──────────────────────
// "Ações da comanda" no cabeçalho: só o que age na comanda INTEIRA e não tem botão
// (Liberar). Juntar NÃO mora aqui: é um dos três destinos do Transferir (outra comanda,
// comanda nova, juntar), e duas portas para o mesmo ato confundem (dono, 13/10/2026). Na
// folha que paga direto (sem o pé), o Transferir também mora aqui, porque lá não há pé.
// Sem conexão, apagado com o motivo escrito sob o rótulo (o toque não tem dica de ponteiro).
const OFFLINE_REASON = "Volta com a conexão.";
type MoreItem = Record<string, unknown>;
const tabMenuItems = computed<MoreItem[][]>(() => {
  const offline = Boolean(props.offline);
  const reason = offline ? OFFLINE_REASON : undefined;
  const groups: MoreItem[][] = [];
  if (canMove.value && sheetPayFoot.value) {
    groups.push([{
      label: "Transferir itens",
      icon: "i-lucide-arrow-right-left",
      disabled: offline || !props.items.length || props.loading,
      reason,
      onSelect: () => emit("move", selection.value.count ? selection.value.lineIds : undefined),
    }]);
  }
  groups.push([{
    label: "Liberar comanda",
    icon: "i-lucide-x",
    color: "error",
    disabled: offline || props.loading,
    reason,
    onSelect: () => emit("release"),
  }]);
  return groups;
});
const showTabMenu = computed(() => props.hasOpenTab && !props.primaryLabel);
// O ⋯ do bloco de 1: o raro da linha aberta (dois toques), longe da grade de um toque.
const lineMenuItems = computed<MoreItem[]>(() => {
  const item = activeItem.value;
  if (!item) return [];
  const offline = Boolean(props.offline);
  const reason = offline ? OFFLINE_REASON : undefined;
  const state = lineKitchenState(item);
  const acts: MoreItem[] = [];
  if (canMove.value && props.hasOpenTab) {
    acts.push({
      label: "Transferir esta linha",
      icon: "i-lucide-arrow-right-left",
      disabled: offline || props.loading,
      reason,
      onSelect: () => emit("move", [item.line_id]),
    });
  }
  if (state === "unfired" && fireBar.value.visible) {
    acts.push({
      label: "Enviar só esta à cozinha",
      icon: "i-lucide-chef-hat",
      disabled: offline || props.firing || !props.fireAction.enabled,
      reason,
      onSelect: () => emit("fireLines", [item.line_id], () => {}),
    });
  }
  if (state === "fired_cancellable") {
    acts.push({
      label: props.unfireAction.label || "Cancelar envio à cozinha",
      icon: "i-lucide-undo-2",
      disabled: offline || props.firing || !props.unfireAction.enabled,
      reason,
      onSelect: () => emit("unfire", item.line_id),
    });
  }
  if (hasKitchenCard(item)) {
    acts.push({ label: "Ver na cozinha", icon: "i-lucide-chef-hat", onSelect: () => { kitchenLineId.value = item.line_id; } });
  }
  if (acts.length && activeAuthorship.value) acts.unshift({ type: "label", label: activeAuthorship.value });
  return acts;
});
// O ⋯ do bloco de N: o raro das marcadas.
const batchMenuItems = computed<MoreItem[]>(() => {
  if (!selection.value.canUnfire || !props.unfireAction.present) return [];
  return [{
    label: "Cancelar envio dos marcados",
    icon: "i-lucide-undo-2",
    disabled: Boolean(props.offline) || props.firing || !props.unfireAction.enabled,
    reason: props.offline ? OFFLINE_REASON : undefined,
    onSelect: () => batchUnfire(),
  }];
});

function commitQty() {
  if (props.loading || props.saving) return;
  const lineId = activeLineId.value;
  if (!lineId) return;
  const next = clampQty(numpadBuffer.value, MAX_QTY);
  if (next <= 0) {
    askRemove(lineId);
    return;
  }
  const item = props.items.find((entry) => entry.line_id === lineId);
  const extra = item ? firedLineIncrease(item, next) : 0;
  if (extra) {
    addLike(lineId, extra);
    return;
  }
  // Decisão 5 do dono: diminuir uma linha enviada cancela na cozinha só a diferença.
  // A medida vem ANTES do emit: o pai muda a quantidade da mesma linha na hora.
  // Enquanto a cozinha responde a um cancelamento, a linha enviada não diminui de novo
  // (a conta de "quanto foi à cozinha" ainda é a velha, e cancelaria a mais).
  if (item?.fired && next < item.qty && props.firing) return;
  const shrink = item?.fired && next < item.qty ? firedLineShrink(item, next, kitchenCancellable(item)) : null;
  const before = item ? { ...item } : null;
  emit("setQty", lineId, next);
  if (shrink && before) applyShrink(before, shrink);
}
/** MAIS numa linha que já está na cozinha vai numa linha NOVA, a enviar; o editor segue
 *  a linha nova (é nela que o próximo + e o próximo dígito vão). */
function addLike(lineId: string, qty: number) {
  emit("addLike", lineId, qty, (newLineId: string) => {
    if (newLineId) selectLine(newLineId);
  });
}

// Discount targets: the whole selection in multi-select, else the active line.
const discountTargets = computed(() =>
  selectMode.value
    ? selection.value.lineIds
    : activeLineId.value
      ? [activeLineId.value]
      : [],
);

// O valor em REAIS que o operador digitou (vírgula → centavos, no máximo duas
// casas). O contrato do desconto fixo fala em reais, igual ao do pedido.
function moneyEntryToReais(entry: string): number {
  const n = Number.parseFloat((entry || "0").replace(",", "."));
  return Number.isFinite(n) && n >= 0
    ? Math.min(999_999, Math.round(n * 100) / 100)
    : 0;
}

function commitDiscount() {
  if (props.loading || props.saving || lineAdjustmentsBlocked.value) return;
  const targets = discountTargets.value;
  if (!targets.length) return;
  const value =
    discountKind.value === "fixed"
      ? moneyEntryToReais(numpadBuffer.value)
      : clampPercent(numpadBuffer.value);
  targets.forEach((lineId) =>
    emit(
      "setDiscount",
      lineId,
      value,
      discountReason.value || "cortesia",
      discountKind.value,
    ),
  );
}

// In multi-select the numpad is discount-only (batch quantity is meaningless).
// A peça pesada não tem quantidade digitável: o peso veio da etiqueta, e "2"
// no teclado viraria 2 kg. Trocar a peça é remover e lançar a outra etiqueta.
// E o desconto em R$ é POR UNIDADE — na peça pesada seria "por quilo", que
// ninguém no balcão quer dizer; nela, desconto é em %.
/** Desconto em R$ é por unidade: na peça pesada seria "por quilo". Vale para a linha
 *  aberta e para o lote (com uma peça pesada entre as marcadas, só %). */
const fixedDiscountBlocked = computed(() =>
  selectMode.value ? marked.value.hasWeighed : Boolean(activeItem.value && isWeighedLine(activeItem.value)),
);
const numpadCanType = computed(() => {
  // Sem desconto de item, a seleção múltipla não tem o que digitar.
  if (lineAdjustmentsBlocked.value && (selectMode.value || inDiscountMode.value)) return false;
  const weighedActive = !!activeItem.value && isWeighedLine(activeItem.value);
  if (!inDiscountMode.value) return !!activeLineId.value && !weighedActive;
  if (numpadMode.value === "disc_brl" && fixedDiscountBlocked.value) return false;
  return discountTargets.value.length > 0;
});
// O que o pad está editando, para os rótulos de leitor de tela acompanharem o modo.

function keepTyping() {
  qtyTyping ??= { before: qtyOf(activeLineId.value), refused: false };
  if (typingTimer) clearTimeout(typingTimer);
  typingTimer = setTimeout(endTyping, TYPING_END_MS);
}
function typeQty(hold = false) {
  qtyHeld.value = hold || Boolean(activeItem.value?.fired);
  if (!qtyHeld.value) commitQty();
}
function refuseQty(typing: NonNullable<typeof qtyTyping>) {
  typing.refused = true;
  if (!qtyHeld.value) emit("setQty", activeLineId.value, typing.before);
  qtyHeld.value = false;
  numpadBuffer.value = String(typing.before);
  toast.info("Isso não é quantidade. Para ler um código, toque na busca e passe de novo.", { id: "pos-not-a-quantity" });
}
function endTyping() {
  if (!qtyTyping) return;
  if (qtyHeld.value && (props.loading || props.saving || props.firing)) return keepTyping();
  // Três dígitos estão cheios: o próximo é digitação nova, e começa do zero.
  if (qtyTyping.refused || numpadBuffer.value.length >= 3) numpadFresh.value = true;
  qtyTyping = null;
  const held = qtyHeld.value;
  qtyHeld.value = false;
  if (held) commitQty();
}
/** O que não é dígito encerra a digitação, e a quantidade vale. Letra ou sinal em ritmo de leitor
 *  (o corte do comprovante da Cozinha) prova que era um código: a tecla morre aqui. O Shift da mão vem antes do sinal e não conta no ritmo. */
function onTypingGesture(event: Event) {
  const scanned = Date.now() - lastKeyAt <= SCAN_KEY_GAP_MAX_MS;
  if (scanned || (event as KeyboardEvent).key !== "Shift") lastKeyAt = Date.now();
  const over = (selector: string) => (event.target as Element | null)?.closest?.(selector);
  if (!qtyTyping || globalKeysBlocked() || over("input, textarea, select, [contenteditable]")) return;
  if (!(event instanceof KeyboardEvent)) return qtyTyping.refused || !over("[data-pos-line-numpad]") ? endTyping() : undefined;
  if (/^(\d|Shift|CapsLock)$/.test(event.key) || (event.key === "Backspace" && !qtyTyping.refused)) return;
  if (!scanned || event.key.length > 1 || event.ctrlKey || event.altKey || event.metaKey) return endTyping();
  event.preventDefault();
  event.stopPropagation();
  keepTyping();
  if (!qtyTyping.refused) refuseQty(qtyTyping);
}
function onDigit(digit: string) {
  if (props.loading || props.saving) return;
  if (!numpadCanType.value) return;
  if (numpadMode.value === "disc_brl") {
    const entry = numpadFresh.value ? "" : numpadBuffer.value;
    if (entry.includes(",")) {
      if ((entry.split(",")[1] ?? "").length >= 2) return;
    } else if (entry.replace(/^0+/, "").length >= 6) {
      return;
    }
    numpadBuffer.value = entry + digit;
    numpadFresh.value = false;
    if (!discountDraft.value) commitDiscount();
    return;
  }
  if (numpadMode.value === "qty") {
    keepTyping();
    if (qtyTyping?.refused) return;
    if (qtyTyping && !numpadFresh.value && numpadBuffer.value.length >= 3) return refuseQty(qtyTyping);
  }
  numpadBuffer.value = pushDigit(numpadBuffer.value, digit, {
    fresh: numpadFresh.value,
    maxLength: 3,
  });
  numpadFresh.value = false;
  if (numpadMode.value === "qty") typeQty(clampQty(numpadBuffer.value, MAX_QTY) === 0);
  else if (!discountDraft.value) commitDiscount();
}

// A tecla de vírgula existe só no desconto em R$: o teclado compartilhado é
// inteiro, e centavos precisam de separador.
function onComma() {
  if (props.loading || props.saving) return;
  if (numpadMode.value !== "disc_brl" || !numpadCanType.value) return;
  let entry = numpadFresh.value ? "0" : numpadBuffer.value || "0";
  if (!entry.includes(",")) entry += ",";
  numpadBuffer.value = entry;
  numpadFresh.value = false;
  if (!discountDraft.value) commitDiscount();
}

function onBackspace() {
  if (props.loading || props.saving) return;
  if (!numpadCanType.value) return;
  if (numpadMode.value === "disc_brl") {
    numpadBuffer.value = (numpadFresh.value ? "" : numpadBuffer.value).slice(
      0,
      -1,
    );
    numpadFresh.value = false;
    if (!discountDraft.value) commitDiscount();
    return;
  }
  if (numpadMode.value === "qty") keepTyping();
  numpadBuffer.value = popDigit(numpadBuffer.value);
  numpadFresh.value = false;
  if (numpadMode.value === "qty") typeQty();
  else if (!discountDraft.value) commitDiscount();
}


function bump(lineId: string, emitName: "increment" | "decrement") {
  if (props.loading || props.saving) return;
  const line = props.items.find((entry) => entry.line_id === lineId);
  if (line && isWeighedLine(line)) return;
  if (!selectMode.value) selectLine(lineId);
  if (emitName === "increment" && line?.fired) {
    addLike(lineId, 1);
    return;
  }
  if (emitName === "decrement") {
    if (qtyOf(lineId) <= 1) {
      askRemove(lineId);
      return;
    }
    if (line?.fired && props.firing) return;
    const shrink = line?.fired ? firedLineShrink(line, line.qty - 1, kitchenCancellable(line)) : null;
    const before = line ? { ...line } : null;
    emit("decrement", lineId);
    if (shrink && before) applyShrink(before, shrink);
    return;
  }
  emit("increment", lineId);
}

// Physical keyboard feeds the active line (Odoo-style): select/add a product,
// then type a number to set its quantity. Ignored while typing in a field — e
// DESLIGADO com o terminal travado ou um diálogo aberto (globalKeysBlocked):
// a página segue montada sob o overlay, e o crachá/PIN digitado ali reescrevia
// quantidades e salvava no servidor.
function onWindowKeydown(event: KeyboardEvent) {
  if (
    globalKeysBlocked() ||
    props.loading ||
    props.saving ||
    event.altKey ||
    event.ctrlKey ||
    event.metaKey ||
    event.defaultPrevented
  )
    return;
  const target = event.target as HTMLElement | null;
  const editing =
    !!target &&
    (target.tagName === "INPUT" ||
      target.tagName === "TEXTAREA" ||
      target.tagName === "SELECT" ||
      target.isContentEditable);
  if (editing || !props.items.length || !activeLineId.value) return;
  if (discountOpen.value && discountDraft.value && (event.key === "Enter" || event.key === "Escape")) {
    // O desconto em rascunho: Enter aplica, Esc cancela (a dica do editor diz isso).
    event.preventDefault();
    if (event.key === "Enter") applyDiscount();
    else cancelDiscount();
    return;
  }
  // Com marcas, DÍGITO NÃO FAZ NADA (a quantidade é de uma linha): só o desconto aberto
  // nas marcadas recebe número.
  const typing = !selectMode.value || discountOpen.value;
  if (event.key >= "0" && event.key <= "9") {
    if (!typing) return;
    event.preventDefault();
    revealForKeyboard();
    onDigit(event.key);
  } else if (event.key === "Backspace") {
    if (!typing) return;
    event.preventDefault();
    revealForKeyboard();
    onBackspace();
  } else if (selectMode.value && event.key === "Escape") {
    // Esc desmarca tudo.
    event.preventDefault();
    unmarkAll();
  } else if (editorVisible.value && event.key === "Escape") {
    // v4: "Fechar · Esc". Fora de campo, o Esc da venda não tinha outro dono.
    event.preventDefault();
    closeEditor();
  } else if (event.key === "Delete") {
    // "Del remove" o objeto em foco (sempre com a confirmação e o Desfazer).
    event.preventDefault();
    if (selectMode.value) batchRemove();
    else askRemove(activeLineId.value);
  } else if (editorVisible.value && (event.key === "ArrowUp" || event.key === "ArrowDown")) {
    // v4: "↑↓ troca a linha" com o editor aberto.
    event.preventDefault();
    const index = props.items.findIndex((entry) => entry.line_id === activeLineId.value);
    const next = props.items[Math.max(0, Math.min(props.items.length - 1, index + (event.key === "ArrowDown" ? 1 : -1)))];
    if (next) selectLine(next.line_id);
  }
}
/** O teclado físico digitou sem nada marcado: a quantidade vai à última lançada, e a
 *  linha dela pisca para o operador ver onde caiu (sem marcar: o F9 segue a comanda). */
const keyedLineId = ref("");
let keyedTimer: ReturnType<typeof setTimeout> | null = null;
function revealForKeyboard() {
  if (selected.value.size) return;
  keyedLineId.value = activeLineId.value;
  if (keyedTimer) clearTimeout(keyedTimer);
  keyedTimer = setTimeout(() => { keyedLineId.value = ""; }, TYPING_END_MS);
  revealLine(activeLineId.value);
}
onMounted(() => window.addEventListener("keydown", onWindowKeydown));
onBeforeUnmount(() => window.removeEventListener("keydown", onWindowKeydown));
useEventListener(["keydown", "pointerdown"], onTypingGesture, { capture: true });
onBeforeUnmount(dropHeldQty);
const mutationBusy = computed(() => props.loading || props.saving);
/** O que o editor da linha escolhe: quantidade, desconto (% ou R$) ou observação. */
type LineMode = "qty" | "disc" | "disc_brl" | "note";
function chooseMode(mode: LineMode) {
  if (mutationBusy.value) return;
  if (lineAdjustmentsBlocked.value && mode !== "qty") return;
  if (mode === "note") openNoteDialog();
  else setMode(mode);
}
const receiptList = ref<HTMLElement | null>(null);
async function focusItem(lineId = activeLineId.value) {
  const buttons = Array.from(
    receiptList.value?.querySelectorAll<HTMLButtonElement>(
      "[data-item-select]",
    ) || [],
  );
  const button =
    buttons.find((el) => el.dataset.itemSelect === lineId) || buttons[0];
  if (!button) return;
  selectLine(button.dataset.itemSelect!);
  await nextTick();
  button.focus({ preventScroll: true });
  button.closest("li")?.scrollIntoView?.({ block: "nearest" });
}
function enterList(event: KeyboardEvent) {
  if (
    event.altKey &&
    !event.ctrlKey &&
    !event.metaKey &&
    (event.code === "KeyS" || event.key.toLowerCase() === "s") &&
    !globalKeysBlocked() &&
    !props.loading &&
    !props.saving &&
    !(props.requiresTab && !props.hasOpenTab)
  ) {
    event.preventDefault();
    focusItem();
  }
}
onMounted(() => window.addEventListener("keydown", enterList));
onBeforeUnmount(() => window.removeEventListener("keydown", enterList));
async function navigateItems(event: KeyboardEvent) {
  if (
    event.altKey ||
    event.ctrlKey ||
    event.metaKey ||
    event.shiftKey ||
    globalKeysBlocked() ||
    props.loading ||
    props.saving
  )
    return;
  const target = event.target as HTMLElement;
  if (
    target.closest(
      'input, textarea, select, [contenteditable="true"], [role="dialog"]',
    )
  )
    return;
  const row = target.closest("li");
  const primary = row?.querySelector<HTMLButtonElement>("[data-item-select]");
  if (!primary) return;
  const id = primary.dataset.itemSelect!;
  const buttons = Array.from(
    receiptList.value?.querySelectorAll<HTMLButtonElement>(
      "[data-item-select]",
    ) || [],
  );
  const index = buttons.indexOf(primary);
  if (
    event.key === " " &&
    target === primary
  ) {
    event.preventDefault();
    event.stopPropagation();
    toggleSelect(id);
  } else if (event.key === "ArrowUp" || event.key === "ArrowDown") {
    event.preventDefault();
    event.stopPropagation();
    const next =
      buttons[
        Math.max(
          0,
          Math.min(
            buttons.length - 1,
            index + (event.key === "ArrowDown" ? 1 : -1),
          ),
        )
      ];
    if (next) await focusItem(next.dataset.itemSelect!);
  } else if (
    (event.key === "ArrowRight" ||
      event.key === "ArrowLeft" ||
      (event.key === "Enter" && target === primary))
  ) {
    event.preventDefault();
    event.stopPropagation();
    selectLine(id);
    expandedLineId.value =
      event.key === "ArrowRight"
        ? id
        : event.key === "ArrowLeft"
          ? ""
          : expandedLineId.value === id
            ? ""
            : id;
  } else if (!selectMode.value && ["+", "-", "Delete"].includes(event.key)) {
    event.preventDefault();
    event.stopPropagation();
    if (event.key === "Delete") askRemove(id);
    else bump(id, event.key === "+" ? "increment" : "decrement");
  } else if (event.key === "Escape") {
    event.preventDefault();
    event.stopPropagation();
    if (expandedLineId.value) expandedLineId.value = "";
    else if (selectMode.value) unmarkAll();
    else closeEditor();
  }
}
// A LINHA EM FOCO FICA À VISTA, ACIMA DO BLOCO (regra do próximo foco): abrir uma
// linha, lançar um produto ou marcar faz o bloco de ação aparecer ou crescer, e a lista
// encolhe; a linha aberta (ou a última marcada) rola para dentro da área visível. É
// `block: "nearest"` na lista e não o `useNextFocus`: o foco de teclado fica onde está
// (na busca, no teclado físico) e a lista não salta para o topo a cada linha. A linha
// tem `scroll-mb-[80px]` (a altura da dica "Tem mais abaixo", 80px): ela para ACIMA do degradê,
// nunca embaixo dele.
function revealLine(lineId: string) {
  if (!lineId || !import.meta.client) return;
  void nextTick(() => requestAnimationFrame(() => {
    const row = receiptList.value?.querySelector<HTMLElement>(`[data-item-select="${CSS.escape(lineId)}"]`)?.closest("li");
    row?.scrollIntoView?.({ block: "nearest" });
  }));
}
watch(() => [activeLineId.value, blockVisible.value, selectMode.value] as const, ([lineId, visible]) => {
  if (visible && !selectMode.value) revealLine(lineId);
});
watch(() => markAnchor.value, (lineId) => { if (selectMode.value) revealLine(lineId); });
// A comanda que chega (abrir a comanda, o push da cozinha) também: a lista nasce com o
// editor aberto na última linha, e ela precisa estar à vista, não sob o bloco.
watch(() => props.items.map((item) => item.line_id).join("|"), () => {
  if (blockVisible.value && !selectMode.value) revealLine(activeLineId.value);
}, { flush: "post" });
onMounted(() => { if (blockVisible.value) revealLine(activeLineId.value); });
watch(() => [lineEditing.value, resendOffer.value] as const, () => {
  const lineId = selectMode.value ? markAnchor.value : activeLineId.value;
  if (blockVisible.value) revealLine(lineId);
});

// O envio automático espera o rascunho e as marcas (o relógio mora na página).
const autoFireHeld = computed(() => Boolean(noteDraft.value) || discountOpen.value || selection.value.count > 0);
watch(autoFireHeld, (held) => emit("autoFireHold", held), { immediate: true });

// F9 e F10 com marcas agem SÓ nelas (decisão 4 do dono; a tecla anunciada no botão faz o
// que o botão faz). Devolvem false sem marcas, e a página faz o de sempre.
function fireSelection(): boolean {
  if (!selection.value.count) return false;
  batchFire();
  return true;
}
function moveSelection(): boolean {
  if (!canMove.value || !props.hasOpenTab || !selection.value.count) return false;
  if (!props.loading && !props.offline) emit("move", selection.value.lineIds);
  return true;
}

defineExpose({ focusItem, onDigit, onBackspace, fireSelection, moveSelection });
</script>

<template>
  <!-- O CORPO da comanda, escrito uma vez: na mesa é a coluna; abaixo do desktop é o
       que a gaveta de baixo (`NuxtDrawer`) mostra quando a comanda é puxada. -->
  <!-- ENVIAR À COZINHA: só aparece quando HÁ o que enviar (a contagem no chip), em
       contorno primário; o sólido é do Pagamento. Com tudo enviado, quem diz é o
       estado em palavra ("11 na cozinha"), não um botão apagado. -->
  <DefineFireButton>
    <!-- O contêiner é o grupo do pé (a grade de colunas iguais, `tabFitActions`): o
         rótulo conta com a contagem ao lado (`reserve` da ação). Quando aperta, as teclas
         caem primeiro, juntas; depois os dois rótulos descem o mesmo degrau. -->
      <OperatorButton
        v-bind="fireFit"
        :size="controlSize"
        :color="!fireCell.disabled ? 'primary' : 'neutral'"
        variant="outline"
        :loading="firing"
        block
        class="h-full justify-center bg-default font-semibold"
        :disabled="fireCell.disabled || firing"
        :aria-busy="firing || undefined"
        :shortcut="coarsePointer || fireCell.disabled ? undefined : 'F9'"
        aria-keyshortcuts="F9"
        :title="fireCell.title"
        data-pos-fire
        :data-pos-fire-marked="fireCell.onlyMarked ? '' : undefined"
        @click="onFireCell"
      >
        <template v-if="fireCell.count" #trailing>
          <OperatorCountChip
            :count="fireCell.count"
            :aria-label="`${fireCell.count} ${fireCell.count === 1 ? 'item' : 'itens'} a enviar`"
          />
        </template>
      </OperatorButton>
  </DefineFireButton>
  <!-- A GRADE DE CONTROLES (dono, 10/10): duas colunas de mesma largura, bordas e
       alturas batendo. Cada célula é um `@container`: o rótulo cabe na largura DELA
       (completo, curto escrito à mão ou só o ícone), nunca corta. -->
  <DefineControlGrid v-slot="{ rows, block }">
    <!-- O PÉ (bloco "tab") é UM grupo do kit em colunas iguais: Enviar e Transferir são
         irmãos e descem o mesmo degrau (dono, 13/10), nunca um completo ao lado do outro
         curto. As células dele não são contêiner; as dos blocos de cima são, cada uma. -->
    <component
      :is="block === 'tab' ? OperatorFitGroup : 'div'"
      v-bind="block === 'tab' ? { actions: tabFitActions, size: controlSize, equal: true } : {}"
      class="grid grid-cols-2 gap-2"
      data-pos-ticket-controls
      :data-pos-controls-block="block"
    >
      <template v-for="(row, rowIndex) in rows" :key="rowIndex">
        <div
          v-for="cell in row"
          :key="cell"
          class="min-w-0"
          :class="[block === 'tab' ? '' : '@container', row.length === 1 ? 'col-span-2' : '']"
          :data-pos-control-cell="cell"
        >
          <template v-if="cell === 'qty' && activeItem">
            <p
              v-if="isWeighedLine(activeItem)"
              class="flex h-full items-center op-micro text-muted-foreground"
            >Peça pesada: para trocar, remova e lance a outra etiqueta.</p>
            <NuxtFieldGroup
              v-else
              class="flex h-full w-full"
              :aria-label="`Quantidade de ${activeItem.name}`"
              title="Quantidade: −/+ ou digite"
              data-pos-line-qty
            >
              <NuxtButton
                :size="controlSize"
                color="neutral"
                variant="outline"
                icon="i-lucide-minus"
                square
                aria-label="Diminuir"
                :disabled="mutationBusy"
                @click="bump(activeItem.line_id, 'decrement')"
              />
              <NuxtButton
                :size="controlSize"
                color="neutral"
                variant="outline"
                class="min-w-0 flex-1 justify-center op-title tnum"
                active-color="primary"
                active-variant="solid"
                :active="numpadMode === 'qty' && !numpadFresh"
                :aria-label="`Editar quantidade de ${activeItem.name}`"
                :disabled="mutationBusy"
                :label="qtyHeld ? numpadBuffer || '0' : String(activeItem.qty)"
                @click="
                  selectLine(activeItem.line_id);
                  setMode('qty');
                  takeKeyboardForQty();
                "
              />
              <NuxtButton
                :size="controlSize"
                color="neutral"
                variant="outline"
                icon="i-lucide-plus"
                square
                aria-label="Aumentar"
                :disabled="mutationBusy"
                @click="bump(activeItem.line_id, 'increment')"
              />
            </NuxtFieldGroup>
          </template>
          <div v-else-if="cell === 'remove' && (activeItem || selectMode)" class="op-fit-scope h-full w-full">
            <OperatorButton
              v-bind="REMOVE_FIT"
              :size="controlSize"
              color="error"
              variant="outline"
              block
              class="h-full justify-center bg-default font-semibold"
              :shortcut="coarsePointer ? undefined : 'Del'"
              aria-keyshortcuts="Delete"
              :title="selectMode ? 'Remover os marcados (Del), com confirmação e desfazer' : 'Remover (Del), com confirmação e desfazer'"
              :disabled="mutationBusy"
              data-pos-line-remove
              @click="selectMode ? batchRemove() : activeItem && askRemove(activeItem.line_id)"
            />
          </div>
          <div v-else-if="cell === 'move'" class="op-fit-scope h-full w-full">
            <OperatorButton
              label="Transferir"
              icon="i-lucide-arrow-right-left"
              :size="controlSize"
              color="neutral"
              variant="outline"
              block
              class="h-full justify-center"
              :shortcut="coarsePointer ? undefined : 'F10'"
              aria-keyshortcuts="F10"
              :disabled="loading || offline"
              :title="offline ? 'Transferir volta com a conexão' : 'Transferir os marcados para outra comanda (F10)'"
              data-pos-batch-move
              @click="$emit('move', selection.lineIds)"
            />
          </div>
          <ReuseFireButton v-else-if="cell === 'fire'" />
          <OperatorButton
            v-else-if="cell === 'discount' && (activeItem || selectMode)"
            :label="selectMode ? 'Desconto' : discountButtonLabel"
            :short-label="(!selectMode && discountShortLabel) || undefined"
            icon="i-lucide-percent"
            :size="controlSize"
            color="neutral"
            variant="outline"
            active-color="primary"
            active-variant="solid"
            :active="discountOpen"
            block
            class="h-full justify-center"
            :class="!selectMode && !discountOpen && activeItem?.discount?.value ? 'font-semibold' : ''"
            :aria-pressed="discountOpen"
            :disabled="mutationBusy || offline"
            :title="offline ? 'Desconto volta com a conexão' : undefined"
            data-pos-line-discount
            @click="toggleDiscount"
          />
          <div v-else-if="cell === 'transfer'" class="h-full w-full">
            <OperatorButton
              v-bind="transferFit"
              :size="controlSize"
              color="neutral"
              variant="outline"
              block
              class="h-full justify-center"
              :shortcut="coarsePointer ? undefined : 'F10'"
              aria-keyshortcuts="F10"
              :disabled="!items.length || loading || offline"
              :title="offline ? 'Transferir volta com a conexão' : selectMode ? 'Transferir os marcados para outra comanda (F10)' : 'Transferir itens para outra comanda ou para uma nova (F10)'"
              data-pos-tab-transfer
              @click="$emit('move', selectMode ? selection.lineIds : undefined)"
            />
          </div>
          <OperatorButton
            v-else-if="cell === 'note' && (activeItem || selectMode)"
            label="Observação"
            icon="i-lucide-message-square-text"
            :size="controlSize"
            color="neutral"
            variant="outline"
            block
            class="h-full justify-center"
            :disabled="mutationBusy"
            data-pos-line-note
            @click="chooseMode('note')"
          />
        </div>
      </template>
    </component>
  </DefineControlGrid>
  <!-- O TÍTULO DO BLOCO (dono, 13/10): o OBJETO, numa linha só. A caixa marcada à
       esquerda amarra o título às caixas da lista; uma linha diz o nome e o preço,
       várias dizem quantos itens e quanto. O ✕ desmarca (Esc); o ⋯ guarda o raro. Sem
       dica de teclado escrita: as teclas moram nos botões e nas dicas. -->
  <DefineBlockTitle>
    <div class="flex items-start gap-2" data-pos-block-title>
      <Icon name="lucide:square-check" class="mt-1 size-4 shrink-0 text-primary" aria-hidden="true" />
      <p
        v-if="!selectMode && activeItem"
        class="flex min-w-0 flex-1 flex-wrap items-baseline gap-x-1 pt-0.5 op-label"
        data-pos-line-editor-title
      >
        <span v-if="lineEditing" class="text-muted-foreground">{{ lineEditing === "discount" ? "Desconto em" : "Observação em" }}</span>
        <b class="min-w-0 font-semibold text-foreground [overflow-wrap:anywhere]">{{ activeItem.name }}</b>
        <span class="whitespace-nowrap text-muted-foreground tnum">· {{ formatBRL(unitChargedQ(activeItem)) }}{{ isWeighedLine(activeItem) ? "/kg" : " cada" }}</span>
      </p>
      <p v-else class="flex min-w-0 flex-1 flex-wrap items-baseline gap-x-1 pt-0.5 op-label tnum" data-pos-marked-title>
        <span v-if="lineEditing" class="text-muted-foreground">{{ lineEditing === "discount" ? "Desconto em" : "Observação em" }}</span>
        <b class="font-semibold text-foreground">{{ marked.headline }}</b>
        <span class="whitespace-nowrap text-muted-foreground">· {{ marked.totalDisplay }}</span>
      </p>
      <OperatorMoreMenu
        v-if="!selectMode && lineMenuItems.length && !lineEditing"
        :items="lineMenuItems"
        label="Mais ações da linha"
        class="-mt-0.5 shrink-0"
        data-pos-line-menu
      />
      <OperatorMoreMenu v-else-if="selectMode && batchMenuItems.length && !lineEditing" :items="batchMenuItems" label="Mais ações nos marcados" class="-mt-0.5 shrink-0" data-pos-marked-menu />
      <NuxtButton
        color="neutral"
        variant="ghost"
        icon="i-lucide-x"
        square
        class="-mt-0.5 -mr-1 shrink-0"
        aria-label="Desmarcar"
        aria-keyshortcuts="Escape"
        title="Desmarcar (Esc)"
        :data-pos-line-editor-close="selectMode ? undefined : ''"
        :data-pos-unmark="selectMode ? '' : undefined"
        @click="unmarkAll"
      />
    </div>
  </DefineBlockTitle>
  <DefineEditPanels>
        <!-- OBSERVAÇÃO: escrita aqui mesmo (Enter aplica, Esc cancela). -->
    <div v-if="lineEditing === 'note' && noteDraft" class="grid grid-cols-2 gap-2" data-pos-note-panel>
      <NuxtTextarea
        ref="noteField"
        v-model="noteDraft.text"
        class="col-span-2"
        :rows="2"
        autoresize
        placeholder="Ex.: sem cebola, bem passado"
        aria-label="Observação da linha"
        data-pos-note-text
        @keydown="onNoteKeydown"
      />
      <p class="col-span-2 -mt-1 op-micro text-muted-foreground" data-pos-note-help>{{ offline ? "A observação vai quando a conexão voltar." : noteDraft.lineIds.length > 1 ? "Vale para todos os marcados e sai com eles para a cozinha." : "A observação sai junto com o item para a cozinha." }}</p>
      <NuxtButton :size="controlSize" color="neutral" variant="outline" block class="justify-center" label="Cancelar" data-pos-edit-cancel @click="cancelNote" />
      <NuxtButton :size="controlSize" color="primary" block class="justify-center" label="Aplicar" data-pos-edit-apply @click="saveNote" />
    </div>

    <!-- DESCONTO (da linha ou das marcadas): o formato ocupa as duas colunas da
         grade, o valor dito por extenso, o numérico, o motivo, e Cancelar/Aplicar. -->
    <div v-else-if="lineEditing === 'discount'" class="grid grid-cols-2 gap-2" data-pos-discount-panel>
      <NuxtButton
        v-for="mode in discountModes"
        :key="mode.ref"
        :size="controlSize"
        color="neutral"
        variant="outline"
        active-color="primary"
        active-variant="solid"
        block
        class="justify-center"
        :active="numpadMode === mode.ref"
        :aria-pressed="numpadMode === mode.ref"
        :disabled="mutationBusy || (mode.ref === 'disc_brl' && fixedDiscountBlocked)"
        :title="mode.ref === 'disc_brl' && fixedDiscountBlocked ? 'Peça pesada: desconto só em %' : undefined"
        :label="mode.label"
        @click="chooseMode(mode.ref)"
      />
      <p class="col-span-2 flex items-baseline justify-between gap-2 op-label text-muted-foreground" data-pos-discount-value>
        <!-- Com o valor digitado, o rótulo vira o alcance: "R$ 1,00 por unidade ·
             R$ 3,00 na linha" (o R$ é por unidade, regra do kernel) ou "10% · R$ 2,07
             na linha". -->
        <span
          v-if="discountDraftReach"
          class="tnum"
          :class="{
            'font-semibold text-foreground': discountDraftReach.tone === 'value',
            'text-muted-foreground': discountDraftReach.tone === 'pending',
            'font-semibold text-warning': discountDraftReach.tone === 'warning',
          }"
          :aria-busy="discountDraftReach.tone === 'pending' || undefined"
          data-pos-discount-reach
          >{{ discountDraftReach.text }}</span
        >
        <span v-else>{{
          selectMode
            ? `Desconto em ${selection.units} ${selection.units === 1 ? "item" : "itens"}`
            : numpadMode === "disc_brl"
              ? "Desconto por unidade"
              : "Desconto percentual"
        }}</span>
        <strong class="op-title text-foreground tnum">{{
          numpadMode === "disc_brl"
            ? `R$ ${numpadBuffer || "0"}`
            : `${numpadBuffer || "0"}%`
        }}</strong>
      </p>
        <div v-if="numpadVisible" class="col-span-2 grid grid-cols-3 gap-1.5" data-pos-line-numpad>
          <NuxtButton
            v-for="key in [1, 2, 3, 4, 5, 6, 7, 8, 9, 'decimal', 0, 'back']"
            :key="key"
            :color="key === 'back' ? 'error' : 'neutral'"
            variant="outline"
            class="justify-center op-title"
            :aria-label="
              typeof key === 'number'
                ? 'Dígito ' + key
                : key === 'back'
                  ? 'Apagar último dígito'
                  : 'Vírgula'
            "
            :disabled="
              mutationBusy ||
              !numpadCanType ||
              (key === 'decimal' && numpadMode !== 'disc_brl')
            "
            :label="typeof key === 'number' ? String(key) : key === 'back' ? '⌫' : ','"
            @click="
              typeof key === 'number'
                ? onDigit(String(key))
                : key === 'back'
                  ? onBackspace()
                  : onComma()
            "
          />
        </div>
      <NuxtSelect
        :model-value="discountReason || undefined"
        :items="reasonOptions.map((reason) => ({ label: reason.label, value: reason.ref }))"
        aria-label="Motivo do desconto"
        :disabled="mutationBusy"
        class="col-span-2 w-full"
        data-pos-discount-reason
        @update:model-value="(value) => { discountReason = String(value ?? ''); if (!discountDraft) commitDiscount(); }"
      />
      <template v-if="!touchEditor">
        <NuxtButton :size="controlSize" color="neutral" variant="outline" block class="justify-center" label="Cancelar" data-pos-edit-cancel @click="cancelDiscount" />
        <NuxtButton :size="controlSize" color="primary" block class="justify-center" label="Aplicar" :disabled="mutationBusy || !discountTargets.length" data-pos-edit-apply @click="applyDiscount" />
      </template>
    </div>
  </DefineEditPanels>
  <DefineBlockNotices>
        <!-- A LINHA JÁ NA COZINHA ganhou observação: a cozinha recebeu sem ela. O aviso
         oferece a ação (cancelar e enviar de novo, o que o servidor já faz), na cor
         do aviso, e se dispensa. -->
    <NuxtAlert
      v-if="resendOffer && !lineEditing && !selectMode"
      class="mt-2"
      color="info"
      variant="subtle"
      icon="i-lucide-chef-hat"
      title="A cozinha recebeu esta linha sem a observação."
      orientation="vertical"
      :actions="alertActions('info', [
        { label: 'Reenviar com a observação', disabled: offline || firing, onClick: resendWithNote },
        { label: 'Agora não', onClick: () => { resendOffer = ''; } },
      ])"
      data-pos-resend-offer
    />

    <!-- Sem conexão: o que precisa do servidor fica apagado, e a frase diz por quê. -->
    <p
      v-if="offline && !lineEditing && !lineAdjustmentsBlocked"
      class="mt-2 flex items-start gap-1.5 op-micro text-muted-foreground"
      data-pos-block-offline
    >
      <Icon name="lucide:wifi-off" class="mt-0.5 size-3.5 shrink-0" />
      <span>{{ selectMode ? "Desconto e transferir voltam" : "Desconto volta" }} com a conexão.</span>
    </p>
  </DefineBlockNotices>
  <DefineTicketBody>
      <!-- Z1 · O CABEÇALHO DA COMANDA (h-16, a altura da barra do topo da venda; as duas
           divisórias correm na mesma linha). Nunca troca de conteúdo: o que a comanda É
           (itens, linhas, a cozinha em palavra), o ENVIO como controle de verdade (Auto ·
           Manual, dono 13/10) e a porta do raro da comanda (⋯). -->
      <header
        class="shrink-0 border-b border-border"
        :class="sheet ? '' : 'h-16'"
        data-pos-ticket-header
      >
        <div class="flex h-full items-center gap-2 pr-2 pl-3.5" :class="sheet ? 'min-h-14 py-1.5' : ''">
          <div class="grid min-w-0 flex-1 gap-0.5">
            <h3 v-if="sheet" class="op-title tnum [overflow-wrap:anywhere]" data-pos-sheet-title>{{ tabTitle ? `${tabTitle} · ` : "" }}{{ cartUnits }} {{ cartUnits === 1 ? "item" : "itens" }}</h3>
            <div v-else class="flex items-baseline gap-x-1.5 whitespace-nowrap">
              <h3 class="op-title tnum" data-pos-ticket-count>{{ cartUnits }} {{ cartUnits === 1 ? "item" : "itens" }}</h3>
              <span v-if="items.length" class="hidden op-micro text-muted-foreground tnum @min-[27rem]:inline">em {{ items.length }} {{ items.length === 1 ? "linha" : "linhas" }}</span>
            </div>
            <!-- A cozinha em palavra: o que falta e o que já foi. Sem conexão, o motivo. -->
            <p v-if="fireBar.visible && (kitchenStateText || offline)" class="flex items-center gap-x-1.5 op-micro whitespace-nowrap text-muted-foreground" data-pos-kitchen-state>
              <Icon :name="offline ? 'lucide:wifi-off' : 'lucide:chef-hat'" class="size-3.5 shrink-0" aria-hidden="true" />
              <span v-if="kitchenStateText">{{ kitchenStateText }}</span>
              <template v-if="offline">
                <span v-if="kitchenStateText" aria-hidden="true">·</span>
                <span class="font-medium text-warning" data-pos-kitchen-offline><span class="hidden @min-[24rem]:inline">cozinha sem conexão: avise de voz</span><span class="@min-[24rem]:hidden">cozinha sem conexão</span></span>
              </template>
            </p>
          </div>
          <!-- ENVIO: Auto · Manual, um controle de verdade (dono, 13/10). Muda o envio das
               estações desta comanda (vale para todas as comandas; Ajustes › Envio à
               cozinha tem o mesmo interruptor por estação). O QUANDO do Auto mora na dica. -->
          <!-- Sem conexão o controle sai (não grava) e a linha de baixo diz o motivo. -->
          <div
            v-if="fireBar.visible && !sheet && !offline"
            class="flex shrink-0 items-center gap-1.5"
            :title="autoFireTitle"
            data-pos-auto-fire
            :data-auto-fire="autoFire ? 'on' : 'off'"
          >
            <span class="hidden op-micro text-muted-foreground @min-[24rem]:inline" aria-hidden="true">Envio</span>
            <NuxtFieldGroup :aria-label="`Envio à cozinha: ${autoFire ? 'Auto' : 'Manual'}`" data-pos-auto-fire-control>
              <NuxtButton
                v-for="option in AUTO_FIRE_OPTIONS"
                :key="option.value"
                :size="controlSize"
                color="neutral"
                :variant="autoFire === option.on ? 'solid' : 'outline'"
                :label="option.label"
                :aria-pressed="autoFire === option.on"
                :disabled="autoFireBusy"
                :loading="autoFireBusy && autoFire !== option.on"
                :data-pos-auto-fire-option="option.value"
                @click="autoFire !== option.on && $emit('autoFireChange', option.on)"
              />
            </NuxtFieldGroup>
          </div>
          <OperatorMoreMenu
            v-if="showTabMenu"
            :items="tabMenuItems"
            :label="canMove && sheetPayFoot ? 'Ações da comanda: transferir itens, liberar' : 'Ações da comanda: liberar'"
            :size="controlSize"
            class="shrink-0"
            data-pos-tab-menu
          />
          <NuxtButton
            v-if="sheet"
            size="xl"
            color="neutral"
            variant="ghost"
            icon="i-lucide-chevron-down"
            square
            class="shrink-0"
            aria-label="Recolher a comanda"
            @click="sheetOpen = false"
          />
        </div>
      </header>

      <div
        ref="receiptList"
        class="min-h-0 flex-1 overflow-y-auto"
        data-receipt-list
        @keydown="navigateItems"
      >
        <p
          v-if="!items.length"
          class="p-6 text-center op-body text-muted-foreground"
        >
          Escolha um produto para começar.
        </p>
        <ul>
          <!-- A CAIXA DE MARCAR mora na margem esquerda da linha (w-7, o lugar que antes era
               o recuo de 14 px), em posição ABSOLUTA: aparecer ou sumir nunca empurra a
               quantidade, o nome ou o preço. A margem é dela: o botão da linha começa depois
               (ml-7, não pl-7), e os dois alvos de toque nunca se empilham. No mouse ela aparece no hover e no foco da
               linha; com marcadas, fica em todas. No toque, com a linha aberta (sem hover)
               ou pelo toque longo. -->
          <li
            v-for="item in items"
            :key="item.line_id"
            class="group/line relative flex flex-wrap items-stretch border-b border-border scroll-mb-[80px]"
            :aria-current="activeLineId === item.line_id ? 'true' : undefined"
            :class="
              isSelected(item.line_id)
                ? 'bg-primary/10 shadow-[inset_3px_0_0_var(--primary)]'
                : keyedLineId === item.line_id
                  ? 'bg-muted'
                  : 'hover:bg-muted/50'
            "
            :data-pos-line-marked="isSelected(item.line_id) ? '' : undefined"
          >
            <span
              class="absolute inset-y-0 left-0 z-10 flex w-7 items-center justify-center transition-opacity motion-reduce:transition-none"
              :class="blockVisible || coarsePointer || isSelected(item.line_id) ? 'opacity-100' : 'opacity-0 group-hover/line:opacity-100 group-focus-within/line:opacity-100'"
              :data-pos-line-mark="item.line_id"
              @click.stop.prevent="toggleSelect(item.line_id, $event.shiftKey)"
            >
              <NuxtCheckbox
                :model-value="isSelected(item.line_id)"
                :aria-label="`Marcar ${item.name}`"
                tabindex="-1"
              />
            </span>
            <NuxtButton
              color="neutral"
              variant="ghost"
              class="grid min-h-12 min-w-0 flex-1 grid-cols-[2.25rem_minmax(0,1fr)_auto] items-center gap-x-2.5 rounded-none py-1.5 pr-3.5 ml-7 pl-0 text-left font-normal hover:bg-transparent focus-visible:outline-none"
              :data-item-select="item.line_id"
              :aria-label="`Editar ${item.name}`"
              :aria-pressed="isSelected(item.line_id)"
              :aria-expanded="expandedLineId === item.line_id"
              :aria-controls="detailsId(item.line_id)"
              @focus="onRowFocus(item.line_id)"
              @click="onRowClick(item.line_id, $event)"
              @pointerdown="startPress(item.line_id, $event)"
              @pointerup="endPress"
              @pointerleave="endPress"
              @pointercancel="endPress"
            >
              <span v-if="isWeighedLine(item)" class="op-label font-semibold tnum"
                >{{ lineQtyLabel(item) }}</span
              >
              <span v-else class="op-title tnum"
                >{{ qtyHeld && activeLineId === item.line_id ? numpadBuffer || 0 : item.qty }}×</span
              >
              <span class="min-w-0">
                <!-- O nome da casa QUEBRA a linha, nunca corta (dono, 10/10). -->
                <span
                  class="block op-body leading-5 [overflow-wrap:anywhere]"
                  :class="isSelected(item.line_id) ? 'font-semibold' : 'font-medium'"
                  data-pos-line-name
                  >{{ item.name }}</span
                >
                <!-- O fato da linha, numa linha só (v4): observação, desconto (preço
                     unitário só aqui ou no peso) e o estado na cozinha. -->
                <span
                  v-if="item.notes || discountBadge(item) || isWeighedLine(item) || lineKitchenState(item) !== 'unfired' || goesToKitchen(item) || cancelledUnits[item.line_id] || planFact(item)"
                  class="mt-0.5 flex min-w-0 flex-wrap items-center gap-x-2 op-micro text-muted-foreground tnum"
                >
                  <!-- O lastro da encomenda: a fornada da data. Acima do livre, âmbar
                       e escrito (a cor nunca anda sozinha): o Validar vai pedir o gerente.
                       Sem lote planejado na data, a linha diz que vira pedido à
                       Produção (WP-E3), sem âmbar: nada trava. -->
                  <span
                    v-if="planFact(item)"
                    class="inline-flex min-w-0 items-center gap-1"
                    :class="planFact(item)!.over ? 'rounded-sm bg-warning/10 px-1 font-semibold text-warning' : ''"
                    :data-pos-line-plan="planFact(item)!.over ? 'over' : planFact(item)!.unplanned ? 'unplanned' : 'within'"
                    ><Icon :name="planFact(item)!.over ? 'lucide:triangle-alert' : planFact(item)!.unplanned ? 'lucide:calendar-plus' : 'lucide:calendar-check'" class="size-3.5 shrink-0" aria-hidden="true" /><span class="[overflow-wrap:anywhere]">{{ planFact(item)!.over ? `Passa do plano: ${planFact(item)!.text}` : planFact(item)!.text }}</span></span
                  >
                  <span v-if="item.notes" class="min-w-0 text-foreground/80 [overflow-wrap:anywhere]">Obs.: {{ item.notes }}</span>
                  <span v-if="isWeighedLine(item)" class="shrink-0">{{ formatBRL(unitChargedQ(item)) }}/kg</span>
                  <span
                    v-if="discountBadge(item)"
                    class="inline-flex min-w-0 items-start gap-1 font-semibold text-primary"
                    data-line-discount-fact
                    :title="discountDetail(item)"
                    ><Icon name="lucide:percent" class="mt-0.5 size-3.5 shrink-0" aria-hidden="true" /><span class="flex min-w-0 flex-wrap gap-x-1"><span
                      v-for="(part, index) in compactDiscount(item).split(' · ')"
                      :key="index"
                      class="whitespace-nowrap"
                      >{{ index ? ` ${part}` : part }}{{ index < compactDiscount(item).split(' · ').length - 1 ? " ·" : "" }}</span></span></span
                  >
                  <!-- O fato da cozinha É a porta do card dela (estação, disparo, estado):
                       a linha não carrega enfeite à direita (v4). -->
                  <span
                    v-if="cancelledUnits[item.line_id]"
                    class="inline-flex shrink-0 items-center gap-1 rounded-sm bg-destructive/10 px-1 text-destructive"
                    data-pos-line-cancelled-units
                    ><Icon name="lucide:chef-hat" class="size-3.5" aria-hidden="true" />{{ cancelledFact(cancelledUnits[item.line_id]!) }}</span
                  >
                  <span
                    v-if="lineKitchenState(item) !== 'unfired'"
                    role="button"
                    tabindex="-1"
                    class="inline-flex shrink-0 items-center gap-1 rounded-sm px-1"
                    :class="[badgeTone(kitchenBadge(item).tone), hasKitchenCard(item) ? 'cursor-pointer underline-offset-2 hover:underline' : '']"
                    :aria-label="hasKitchenCard(item) ? `Ver ${item.name} na cozinha` : undefined"
                    :data-testid="hasKitchenCard(item) ? 'kitchen-card-open' : undefined"
                    @click.stop="hasKitchenCard(item) && (kitchenLineId = item.line_id)"
                    ><Icon name="lucide:chef-hat" class="size-3.5" aria-hidden="true" />{{ kitchenFact(item) }}</span
                  >
                  <span
                    v-else-if="goesToKitchen(item)"
                    class="inline-flex shrink-0 items-center gap-1"
                    :title="autoFireSkuSet.has(item.sku) ? `Vai sozinho para ${kitchenStations?.[item.sku]} ao sair da comanda ou depois de 90 s sem mudança` : `Vai para ${kitchenStations?.[item.sku]} quando for enviada`"
                    data-pos-line-goes-to-kitchen
                    ><Icon name="lucide:chef-hat" class="size-3.5" aria-hidden="true" />{{ autoFireSkuSet.has(item.sku) && !offline ? "vai sozinho" : "vai à cozinha" }}</span
                  >
                </span>
              </span>
              <!-- Desconto recém-aplicado: o total da linha espera o servidor
                   ("calculando"), no lugar e na largura do número de antes. -->
              <strong class="relative op-title tnum" :aria-busy="item.price_pending || undefined">
                <span :class="{ invisible: item.price_pending }">{{ formatBRL(lineTotalQ(item)) }}</span>
                <span
                  v-if="item.price_pending"
                  class="absolute inset-0 flex items-center justify-end text-muted-foreground"
                  title="Calculando"
                  data-pos-line-total-pending
                  ><Icon name="lucide:loader-circle" class="size-4 animate-spin" aria-hidden="true" /><span class="sr-only">Calculando</span></span
                >
              </strong>
            </NuxtButton>
            <div
              v-if="expandedLineId === item.line_id"
              :id="detailsId(item.line_id)"
              role="region"
              :aria-label="`Detalhes de ${item.name}`"
              class="w-full px-3.5 pb-2 op-micro leading-relaxed"
            >
              <p v-if="discountBadge(item)" class="mt-1">
                {{ discountDetail(item) }}
              </p>
              <p v-if="item.price_pending" class="text-muted-foreground">Calculando o desconto…</p>
              <p v-else-if="lineListTotalDisplay(item)" class="text-muted-foreground">
                De
                <span class="line-through" :title="discountDetail(item)">{{
                  lineListTotalDisplay(item)
                }}</span>
                por {{ formatBRL(lineTotalQ(item)) }}
              </p>
              <div v-if="item.authorship" class="text-muted-foreground">
                <p v-if="item.authorship.created_by">
                  Lançado por
                  {{
                    item.authorship.created_label || item.authorship.created_by
                  }}
                </p>
                <p v-if="item.authorship.updated_by">
                  Editado por
                  {{
                    item.authorship.updated_label || item.authorship.updated_by
                  }}
                </p>
              </div>
              <ClientOnly
                ><p
                  v-if="item.authorship?.updated_at"
                  class="text-muted-foreground"
                >
                  {{
                    formatDateClock(item.authorship.updated_at, {
                      day: "2-digit",
                      month: "2-digit",
                    })
                  }}
                </p></ClientOnly
              >
            </div>
          </li>
        </ul>
        <!-- TEM MAIS ABAIXO (regra da casa): a lista que passa da dobra não termina numa
             linha cortada sob o bloco de ação sem aviso. A dica é CONTIDA na lista que
             rola: o bloco de ação e o pé ficam fora dela por construção, então o fim só
             conta acima deles sem medir obstrução (marcar o bloco com
             `data-focus-obstruction` faria o resto da tela da venda, à esquerda, achar
             que a base inteira está coberta). -->
        <MoreBelow contained surface="card" />
      </div>

      <!-- Z3 · O BLOCO DAS MARCADAS (dono escolheu este desenho, 13/10/2026): colado
           no Pagamento, só com algo marcado. UM LUGAR SÓ para tudo o que age nos itens
           marcados (dono, 13/10): o título diz o objeto e a grade tem os verbos em posição
           fixa, por frequência e consequência. Uma linha: Quantidade | Remover; várias:
           Remover. Depois Desconto | Observação e, por último, Enviar | Transferir, na
           mesma altura de sempre (sem marcas, eles moram no pé, com a comanda inteira).
           Desconto e observação abrem AQUI, no lugar da grade, com Cancelar e Aplicar. -->
      <section
        v-if="blockVisible"
        class="shrink-0 border-t-2 border-primary bg-card px-3 pt-2 pb-2 shadow-[0_-10px_24px_rgb(0_0_0/.10)]"
        :aria-label="selectMode ? 'Itens marcados' : 'Item marcado'"
        data-pos-line-editor
        :data-pos-block="selectMode ? 'marked' : 'line'"
      >
        <!-- TOQUE (v4 tablet b): um instrumento só. A caixa grande mostra o número; o
             numérico 3×4 escreve nele; a coluna à direita tem Desconto, Observação,
             Remover e Pronto. -->
        <template v-if="touchEditor && activeItem && lineEditing !== 'note'">
          <div class="flex items-center gap-3" data-pos-touch-editor>
            <p class="min-w-0 flex-1 truncate op-label text-muted-foreground">
              <template v-if="inDiscountMode">Desconto em <b class="font-semibold text-foreground">{{ activeItem.name }}</b></template>
              <template v-else-if="isWeighedLine(activeItem)">Peça pesada: para trocar, remova e lance a outra etiqueta.</template>
              <template v-else>Quantidade de <b class="font-semibold text-foreground">{{ activeItem.name }}</b> <span class="tnum">(era {{ qtyWas }})</span></template>
            </p>
            <output
              class="grid h-12 min-w-20 shrink-0 place-items-center rounded-md border-2 border-foreground/80 bg-card px-3 text-3xl font-semibold tnum"
              :aria-label="inDiscountMode ? 'Desconto' : `Quantidade de ${activeItem.name}`"
              data-pos-touch-editor-value
            >{{ touchEditorValue }}</output>
            <OperatorMoreMenu v-if="lineMenuItems.length" :items="lineMenuItems" label="Mais ações da linha" size="xl" data-pos-line-menu />
          </div>
        </template>
        <ReuseBlockTitle v-else />
        <div class="mt-2 grid gap-2">
          <ReuseEditPanels />
          <template v-if="!lineEditing">
            <ReuseControlGrid v-if="selectMode" :rows="batchRows" block="marked" />
            <ReuseControlGrid v-else-if="lineControlsInGrid && activeItem" :rows="lineRows" block="line" />
            <ReuseControlGrid v-if="tabRows.length && !touchEditor" :rows="tabRows" block="tab" />
          </template>
        </div>
        <ReuseBlockNotices />
        <div v-if="touchEditor && activeItem && lineEditing !== 'note'" class="mt-2 grid grid-cols-[repeat(3,minmax(0,1fr))_minmax(0,1.6fr)] gap-2" data-pos-line-numpad>
          <template v-for="(row, rowIndex) in [[1, 2, 3], [4, 5, 6], [7, 8, 9], ['decimal', 0, 'back']]" :key="rowIndex">
            <!-- O numérico do toque é xl com a altura de tecla (h-14/h-16): a mesma
                 exceção de altura do numérico do Pagamento, alvo de polegar. -->
            <NuxtButton
              v-for="key in row"
              :key="String(key)"
              size="xl"
              color="neutral"
              variant="outline"
              class="h-14 justify-center text-3xl font-medium tnum sm:h-16"
              :icon="key === 'back' ? 'i-lucide-delete' : undefined"
              :aria-label="typeof key === 'number' ? 'Dígito ' + key : key === 'back' ? 'Apagar último dígito' : 'Vírgula'"
              :disabled="mutationBusy || !numpadCanType || (key === 'decimal' && numpadMode !== 'disc_brl')"
              :label="key === 'back' ? undefined : key === 'decimal' ? ',' : String(key)"
              @click="typeof key === 'number' ? onDigit(String(key)) : key === 'back' ? onBackspace() : onComma()"
            />
            <NuxtButton
              v-if="rowIndex === 0"
              size="xl"
              color="neutral"
              variant="outline"
              active-color="primary"
              active-variant="solid"
              :active="discountOpen"
              icon="i-lucide-percent"
              class="h-14 justify-center gap-1.5 px-1.5 text-sm font-semibold sm:h-16"
              :ui="SIDE_KEY_UI"
              :aria-pressed="discountOpen"
              :disabled="mutationBusy || lineAdjustmentsBlocked || offline"
              :label="discountOpen ? 'Cancelar' : 'Desconto'"
              data-pos-line-discount
              @click="discountOpen ? cancelDiscount() : toggleDiscount()"
            />
            <NuxtButton
              v-else-if="rowIndex === 1"
              size="xl"
              color="neutral"
              variant="outline"
              icon="i-lucide-message-square-text"
              class="h-14 justify-center gap-1.5 px-1.5 text-sm font-semibold sm:h-16"
              :ui="SIDE_KEY_UI"
              :disabled="mutationBusy || lineAdjustmentsBlocked"
              label="Observação"
              @click="chooseMode('note')"
            />
            <NuxtButton
              v-else-if="rowIndex === 2"
              size="xl"
              color="error"
              variant="outline"
              icon="i-lucide-trash-2"
              class="h-14 justify-center gap-1.5 px-1.5 text-sm font-semibold sm:h-16"
              :ui="SIDE_KEY_UI"
              :disabled="mutationBusy"
              label="Remover"
              @click="askRemove(activeItem.line_id)"
            />
            <NuxtButton
              v-else
              size="xl"
              icon="i-lucide-check"
              class="h-14 justify-center gap-1.5 px-1.5 text-sm font-semibold sm:h-16"
              :ui="SIDE_KEY_UI"
              :color="discountOpen ? 'primary' : 'neutral'"
              data-pos-line-editor-close
              @click="discountOpen ? applyDiscount() : closeEditor()"
            >{{ discountOpen ? "Aplicar" : "Pronto" }}</NuxtButton>
          </template>
        </div>
        <p
          v-if="lineAdjustmentsBlockedReason"
          class="mt-2 flex items-start gap-1.5 op-micro text-muted-foreground"
          data-line-adjustments-blocked
        >
          <Icon name="lucide:info" class="mt-0.5 size-3.5 shrink-0" />
          <span>{{ lineAdjustmentsBlockedReason }}</span>
        </p>
      </section>


      <!-- Z4 · O PÉ: o Pagamento, que é SEMPRE a comanda inteira (dinheiro não muda de
           sentido por causa de uma marca), e, sem nada marcado, Enviar | Transferir da
           comanda. -->
      <!-- FOLHA ABERTA (v4 tablet b): pagar direto daqui, pelos meios eletrônicos que
           o dispositivo leva à mesa. "Outras formas" abre o Pagamento de sempre. -->
      <div v-if="sheetPayFoot" class="shrink-0 border-t border-border p-3" data-pos-sheet-pay>
        <div class="mb-2 flex items-baseline gap-2">
          <span class="op-label text-muted-foreground">Pagar</span>
          <strong v-if="totalConfirmed" class="text-3xl font-semibold tnum" data-pos-sheet-pay-total>{{ totalText }}</strong>
          <span v-else class="op-title font-normal text-muted-foreground" data-pos-sheet-pay-total :data-total-state="total.status">{{ totalText }}</span>
          <span class="flex-1" />
          <NuxtButton
            size="xl"
            color="primary"
            variant="ghost"
            :disabled="!items.length || loading || saving || Boolean(saleBlockedReason)"
            label="Outras formas"
            data-pos-sheet-other-payment
            @click="$emit('prepare')"
          />
        </div>
        <div class="grid gap-2" :class="primaryQuickPayments.length > 1 ? 'grid-cols-2' : 'grid-cols-1'">
          <NuxtButton
            v-for="method in primaryQuickPayments"
            :key="method.ref"
            size="xl"
            color="primary"
            class="h-14 justify-center gap-2.5 text-lg font-semibold"
            :disabled="!items.length || loading || saving || Boolean(saleBlockedReason)"
            :data-pos-sheet-pay-method="method.ref"
            @click="$emit('pay', method.ref)"
          >
            <Icon :name="method.icon" class="size-6 shrink-0" />
            {{ method.label }}
          </NuxtButton>
          <!-- V6-CAIXA: dinheiro na mesa, secundário; a gaveta do Balcão abre pelo
               cartão que a venda deixa (nunca sozinha longe dela). -->
          <NuxtButton
            v-for="method in secondaryQuickPayments"
            :key="method.ref"
            size="xl"
            color="neutral"
            variant="outline"
            class="col-span-full h-12 justify-center gap-2.5 font-semibold"
            :disabled="!items.length || loading || saving || Boolean(saleBlockedReason)"
            :data-pos-sheet-pay-method="method.ref"
            @click="$emit('pay', method.ref)"
          >
            <Icon :name="method.icon" class="size-5 shrink-0" />
            {{ method.label }}
            <span v-if="method.hint" class="font-normal text-muted-foreground">· {{ method.hint }}</span>
          </NuxtButton>
        </div>
        <p v-if="saleBlockedReason" class="mt-2 flex items-start gap-1.5 op-micro text-muted-foreground" data-pos-sale-blocked-reason>
          <Icon name="lucide:wifi-off" class="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
          <span>{{ saleBlockedReason }}</span>
        </p>
      </div>
      <div
        v-else
        class="grid shrink-0 gap-2.5 px-3 pb-3"
        :class="blockVisible ? 'pt-0' : 'border-t border-border pt-3'"
        data-pos-ticket-foot
      >
        <!-- SEM NADA MARCADO, o pé diz o que vale para a comanda inteira: Enviar à cozinha
             (com a contagem do que falta) e Transferir itens (o diálogo pergunta quais), e
             uma linha diz como chegar ao resto. Com marcas, esses dois moram no bloco das
             marcadas, na mesma altura. -->
        <template v-if="tabRows.length && (!blockVisible || touchEditor)">
          <p v-if="!blockVisible && !sheet && items.length" class="flex items-center gap-1.5 op-micro text-muted-foreground" data-pos-foot-hint>
            <Icon name="lucide:pointer" class="size-3.5 shrink-0" aria-hidden="true" />
            <span>Toque num item: quantidade, desconto, observação.</span>
          </p>
          <ReuseControlGrid :rows="tabRows" block="tab" />
        </template>
        <!-- PAGAMENTO (dono, 10/10, refeito): uma linha só. À esquerda o gesto (ícone,
             rótulo, F4 discreto); à direita o total, grande, sem rótulo empilhado em
             cima. O TOTAL NUNCA CORTA: ele não encolhe; quem cede é o rótulo (vira o
             ícone) e a tecla. Sem conexão, o número vem com "total sem conexão" ao
             lado, na mesma linha (#1635). -->
        <NuxtButton
          size="xl"
          color="primary"
          block
          class="h-14 justify-between gap-3 px-4"
          :disabled="!items.length || loading || saving || Boolean(saleBlockedReason)"
          :aria-busy="loading || undefined"
          :aria-describedby="saleBlockedReason ? 'pos-sale-blocked-reason' : undefined"
          aria-keyshortcuts="F4"
          :title="`${primaryText} (F4)`"
          data-pos-primary
          @click="$emit('prepare')"
        >
          <span class="flex min-w-0 items-center gap-2.5">
            <Icon :name="loading ? 'lucide:loader-circle' : primaryIconName" class="size-5 shrink-0" :class="loading ? 'animate-spin motion-reduce:animate-none' : ''" />
            <!-- Sem conexão, o total ganha "total sem conexão" ao lado e o conjunto não
                 cabe com o rótulo abaixo de 30rem (a coluna mínima e a padrão): ali o
                 rótulo cede ao ícone (fica para o leitor de tela e no title) e a tecla
                 cai junto; o total segue inteiro. -->
            <span
              class="text-lg font-semibold whitespace-nowrap"
              :class="total.status === 'offline' ? 'sr-only @min-[30rem]:not-sr-only' : ''"
              data-pos-primary-label
            >{{ primaryText }}</span>
            <OperatorKbd
              v-if="!coarsePointer"
              variant="inverse"
              class="hidden opacity-80"
              :class="total.status === 'offline' ? '@min-[30rem]:inline-flex' : '@min-[24rem]:inline-flex'"
              aria-hidden="true"
            >F4</OperatorKbd>
          </span>
          <span v-if="totalShown" class="flex shrink-0 items-baseline gap-2" data-pos-primary-total :data-total-state="total.status">
            <span v-if="total.status === 'offline'" class="op-micro font-medium whitespace-nowrap opacity-90">total sem conexão</span>
            <span v-if="totalConfirmed" class="text-xl font-semibold whitespace-nowrap tnum @min-[24rem]:text-3xl" data-pos-primary-total-value>{{ totalText }}</span>
            <span v-else class="op-body font-medium whitespace-nowrap opacity-90">{{ totalText }}</span>
          </span>
        </NuxtButton>
        <p
          v-if="saleBlockedReason"
          id="pos-sale-blocked-reason"
          class="-mt-1 flex items-start gap-1.5 op-micro text-muted-foreground"
          data-pos-sale-blocked-reason
        >
          <Icon name="lucide:wifi-off" class="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
          <span>{{ saleBlockedReason }}</span>
        </p>
      </div>
  </DefineTicketBody>

  <div
    v-if="requiresTab && !hasOpenTab"
    class="grid content-center gap-4 bg-card p-6 text-center md:h-full md:min-h-0"
  >
    <div class="mx-auto grid size-12 place-items-center rounded-full bg-secondary">
      <Icon name="lucide:receipt-text" class="size-6 text-muted-foreground" />
    </div>
    <div class="grid gap-1">
      <p class="op-title">Abra uma comanda</p>
      <p class="op-body text-muted-foreground">
        Escolha uma comanda para este atendimento não se perder.
      </p>
    </div>
    <NuxtButton size="xl" color="primary" class="justify-self-center" :disabled="loading" label="Escolher comanda" @click="$emit('requestTab')" />
  </div>

  <!-- FOLHA (v4 tablet, `pos-tablet.jpg`): abaixo do desktop a comanda é a barra da
       ação do momento na base (`OperatorActionBar`, em fluxo, acima da barra
       inferior) e, puxada, a gaveta de baixo do kit (`NuxtDrawer`), com as linhas, o
       editor e o numérico. O véu é o da gaveta, ATRÁS dela: a folha nunca escurece a
       si mesma. -->
  <template v-else-if="sheet">
    <OperatorActionBar
      label="Comanda"
      :context-label="sheetContextLabel"
      :context-value="totalConfirmed ? totalText : ''"
      :action="sheetAction"
      :secondary="sheetSecondary"
      :data-pos-sheet="sheetOpen ? 'open' : 'closed'"
      :data-total-state="total.status"
      data-pos-sheet-bar
    />
    <NuxtDrawer
      v-model:open="sheetOpen"
      :title="sheetTitle"
      description="As linhas da comanda, o editor do item e o pagamento"
      data-pos-sheet-drawer
    >
      <template #content>
        <div
          class="@container flex max-h-[85dvh] min-h-0 flex-col bg-card text-card-foreground"
          data-pos-ticket
          data-pos-sheet="open"
        >
          <ReuseTicketBody />
        </div>
      </template>
    </NuxtDrawer>
  </template>


  <!-- COMPOSIÇÃO (v4, `pos-sale4.html`): a comanda é lista + total + Pagamento, e só.
       O editor da linha aparece sob demanda, colado no pé da lista; o numérico da
       tela só no desconto e nos dispositivos de toque (no balcão o teclado físico
       digita a quantidade). -->
  <div
    v-else
    class="@container relative flex min-h-0 flex-col overflow-hidden bg-card text-card-foreground md:h-full"
    data-pos-ticket
  >
    <ReuseTicketBody />
  </div>

  <NuxtModal
    :open="!!confirmAction"
    :title="confirmTitle"
    :ui="{ content: 'sm:max-w-sm' }"
    data-pos-confirm-remove
    @update:open="(value: boolean) => { if (!value) cancelConfirm(); }"
  >
    <template #description>
      <template v-if="confirmAction?.kind === 'line' && confirmAction.shrink.kind === 'cancel'">
        <strong>{{ confirmAction.name }}</strong> sai da conta e é cancelado na cozinha.
      </template>
      <template v-else-if="confirmAction?.kind === 'line' && confirmAction.fired">
        <strong>{{ confirmAction.name }}</strong> já está pronto: sai só da conta.
      </template>
      <template v-else-if="confirmAction?.kind === 'line'">
        A linha sai do pedido. Dá para desfazer logo depois.
      </template>
      <template v-else-if="confirmAction?.kind === 'batch'">
        {{
          confirmAction.hasFired
            ? "Os itens marcados saem da conta. Os que estão na cozinha são cancelados lá; os prontos saem só da conta."
            : "Os itens marcados saem da conta."
        }}
      </template>
    </template>
    <template #footer>
      <div class="flex w-full flex-col-reverse gap-2 sm:flex-row sm:justify-end">
        <NuxtButton color="neutral" variant="outline" label="Cancelar" @click="cancelConfirm" />
        <NuxtButton color="error" :label="confirmCta" @click="runConfirm" />
      </div>
    </template>
  </NuxtModal>

  <PosKitchenTicketDialog
    :open="kitchenLine != null"
    :line-name="kitchenLine?.name ?? ''"
    :tickets="kitchenLine?.kitchen_tickets ?? []"
    @update:open="(value) => { if (!value) kitchenLineId = ''; }"
  />
</template>
