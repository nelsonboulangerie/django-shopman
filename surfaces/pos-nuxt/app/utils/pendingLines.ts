/**
 * O que o operador lançou na comanda e a última gravação aceita ainda não levou.
 *
 * O PDV não para enquanto grava ou envia à Cozinha: a pessoa toca no próximo item com a resposta
 * a caminho. A comanda que volta é a de antes do toque, e carregá-la por cima apagava o item
 * calado. Aqui mora a conta, por linha: a identidade é do cliente, e o servidor a preserva.
 */

import type { POSCartItem } from "~/types/pos";
import type { TabDraftFields } from "~/utils/tabDraft";

/** O que é do operador em cada linha. Preço, autoria e Cozinha são do servidor. */
const said = (item: POSCartItem): string => JSON.stringify([item.qty, item.notes || "", item.discount ?? null]);

/** O retrato das linhas na hora da gravação: `line_id` → o que o operador dizia. */
export type SavedLines = ReadonlyMap<string, { said: string; qty: number }>;

export function savedLinesOf(items: readonly POSCartItem[]): SavedLines {
  return new Map(items.map((item) => [item.line_id, { said: said(item), qty: item.qty }]));
}

export function hasPendingLines(screen: readonly POSCartItem[], saved: SavedLines): boolean {
  return screen.length !== saved.size || screen.some((item) => saved.get(item.line_id)?.said !== said(item));
}

/**
 * A comanda do servidor com o que está pendente na tela por cima. Linha que foi à Cozinha no meio
 * do caminho não encolhe nem some calada: as unidades a mais viram linha a enviar, e a removida
 * volta em `sentMeanwhile`, para a tela dizer.
 */
export function keepPendingLines(
  server: readonly POSCartItem[], screen: readonly POSCartItem[], saved: SavedLines, newLineId: () => string,
): { items: POSCartItem[]; sentMeanwhile: POSCartItem[] } {
  const onScreen = new Map(screen.map((item) => [item.line_id, item]));
  const fromServer = new Set(server.map((item) => item.line_id));
  const items: POSCartItem[] = [];
  const extra: POSCartItem[] = [];
  const sentMeanwhile: POSCartItem[] = [];
  for (const line of server) {
    const mine = onScreen.get(line.line_id);
    const before = saved.get(line.line_id);
    if (!mine && before) {
      if (!line.fired) continue;
      sentMeanwhile.push(line);
      items.push(line);
    } else if (!mine || before?.said === said(mine)) {
      items.push(line);
    } else if (line.fired && !mine.fired && mine.qty > line.qty) {
      items.push(line);
      extra.push({ ...mine, line_id: newLineId(), qty: mine.qty - line.qty });
    } else {
      items.push({ ...line, qty: mine.qty, notes: mine.notes, discount: mine.discount });
    }
  }
  const added = screen.filter((item) => !fromServer.has(item.line_id) && !saved.has(item.line_id));
  // A linha saiu daqui (transferida, tirada em outra estação): só as unidades lançadas depois ficam.
  for (const mine of screen) {
    const more = mine.qty - (saved.get(mine.line_id)?.qty ?? mine.qty);
    if (!fromServer.has(mine.line_id) && more > 0) extra.push({ ...mine, line_id: newLineId(), qty: more, fired: false, fired_qty: 0 });
  }
  return { items: [...items, ...extra, ...added], sentMeanwhile };
}

/**
 * Os outros campos da comanda, por assunto: quem corrige o telefone falou do CLIENTE, e metade dele
 * com metade do que voltou seria uma terceira pessoa. O assunto mudado na tela fica inteiro.
 */
const SUBJECTS: ReadonlyArray<ReadonlyArray<Exclude<keyof TabDraftFields, "items">>> = [
  ["customerName", "customerRef", "customerPhone", "customerTaxId", "customerEmail"],
  ["salesMode", "fulfillmentConfirmed", "fulfillmentType", "deliveryAddress", "deliveryAddressStructured", "deliveryStreetNumber",
    "deliveryNeighborhood", "deliveryComplement", "deliveryInstructions", "deliveryDate", "deliveryTimeSlot",
    "deliveryFeeOverrideInput", "deliveryFeeOverride"],
  ["orderNotes"],
  ["counterService"],
];

/** O que está na tela e ainda não foi gravado, pronto para voltar por cima da leitura. */
export function pendingFields(screen: TabDraftFields, saved: TabDraftFields | null): Partial<TabDraftFields> {
  if (!saved) return {};
  const changed = SUBJECTS.filter((fields) => fields.some((field) => JSON.stringify(screen[field]) !== JSON.stringify(saved[field])));
  return Object.fromEntries(changed.flat().map((field) => [field, screen[field]]));
}

/** As linhas (`line_id`) e os campos que a tela tem diferentes da última gravação aceita. */
export function pendingKeys(screen: TabDraftFields, lines: SavedLines, fields: TabDraftFields | null): string[] {
  const onScreen = savedLinesOf(screen.items);
  return [...new Set([...onScreen.keys(), ...lines.keys()])].filter((id) => onScreen.get(id)?.said !== lines.get(id)?.said)
    .concat(Object.keys(pendingFields(screen, fields)));
}

/** Do que foi mexido na tela (`touched`), o que o servidor não tem, na fala do balcão; vazio se ele tem tudo. */
export function unsavedText(screen: TabDraftFields, touched: readonly string[], server: TabDraftFields): string {
  const saved = new Map(server.items.map((item) => [item.line_id, item]));
  const missing = ({ line_id, ...item }: POSCartItem) => [
    `${String(item.qty).replace(".", ",")} ${item.name}`,
    item.notes || (saved.get(line_id)?.notes && "sem observação"),
    item.discount ? "com desconto" : saved.get(line_id)?.discount && "sem desconto",
  ];
  const parts: Array<Array<string | false | null | undefined>> = pendingKeys(screen, savedLinesOf(server.items), server)
    .filter((key) => touched.includes(key)).map((key) => {
      const line = screen.items.find((item) => item.line_id === key);
      if (line) return missing(line);
      if (saved.has(key)) return [`tirar ${saved.get(key)!.name}`];
      if (key === "customerName") return [`cliente ${screen.customerName || "nenhum"}`, screen.customerPhone];
      if (key === "orderNotes") return [`observação: ${screen.orderNotes || "nenhuma"}`];
      if (key === "counterService") return [screen.counterService === "to_go" ? "para levar" : "consumir aqui"];
      if (key !== "fulfillmentType") return [];
      return [screen.fulfillmentType === "delivery" ? "entrega" : "retirada", screen.deliveryAddress, screen.deliveryStreetNumber,
        screen.deliveryComplement, screen.deliveryInstructions, screen.deliveryDate.split("-").reverse().join("/"), screen.deliveryTimeSlot];
    });
  return parts.map((part) => part.filter(Boolean).join(", ")).filter(Boolean).join("; ");
}
