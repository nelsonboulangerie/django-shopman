// Decisão pura do tempo real do PDV (testável sem browser).
//
// Os canais carregam SINAL, não estado (ADR-016): o evento só diz que mudou, e a
// tela refaz o fetch canônico. As decisões de verdade são o que reler (o escopo
// por canal) e quando o tick de poll de fallback deve rodar.

export type PosRealtimeState = "connecting" | "live" | "polling";

export type PosRefreshScope = "tabs" | "availability" | "all";

/** No canal de estoque, os avisos que mudam QUEM está na grade, não o selo: produto
 *  pausado ou despausado, e mutação do canal (#2586). Pedem a releitura inteira. */
const STOCK_WHOLE_READ_EVENTS = new Set(["product-paused", "listing-changed"]);

/**
 * O que reler quando um stream avisa. O aviso de COMANDA (`/sse/tabs`) muda só o
 * quadro de comandas, e chega a todas as estações a cada salvar de qualquer
 * balcão: reler a projeção inteira nele enchia o servidor. O aviso de ESTOQUE
 * (`/sse/stock`) muda só os selos da grade ("Esgotado", "Sem caixa"), e chega a
 * cada venda, reserva e lote; produto pausado e mutação do canal, no mesmo stream,
 * mudam quem está na grade e relêem tudo. O resto (caixa, poll, volta à aba) relê tudo.
 */
export function refreshScopeForChannel(path: string | undefined, event?: string): PosRefreshScope {
  if (path === "/sse/tabs") return "tabs";
  if (path === "/sse/stock") return event && STOCK_WHOLE_READ_EVENTS.has(event) ? "all" : "availability";
  return "all";
}

/**
 * Qual comanda ABERTA precisa reler o estado da cozinha depois deste aviso.
 *
 * A cozinha mexeu num ticket (`backstage-tabs-update` com `kind: "kitchen"`, emitido
 * por `_sse_emitters.emit_kds_change` no Iniciar preparo, no Pronto e no cancelar):
 * o corpo diz a chave da comanda, e só a comanda aberta com essa chave relê. Sem
 * aviso nomeado (o stream de comandas que reabriu, o poll, a volta à aba), o que
 * mudou enquanto o push esteve fora não chegou por ele: a comanda aberta, qualquer
 * que seja, relê (`""`). O resto (caixa, estoque, o salvar de outro balcão) não
 * mexe na cozinha: `null`, nada a reler.
 */
export function openTabKitchenReread(path: string | undefined, event: string | undefined, data: unknown): string | null {
  if (path === undefined) return "";
  if (path !== "/sse/tabs") return null;
  if (event === undefined) return "";
  const body = typeof data === "string" ? safeJson(data) : data;
  if (!body || typeof body !== "object") return null;
  const { kind, session_key: sessionKey } = body as { kind?: unknown; session_key?: unknown };
  return kind === "kitchen" && typeof sessionKey === "string" && sessionKey ? sessionKey : null;
}

function safeJson(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    // silêncio-deliberado: corpo que não é JSON não diz qual comanda; o quadro já relê pelo mesmo aviso
    return null;
  }
}

/** Um selo da grade, como `?only=availability` devolve. */
export interface PosAvailabilityEntry {
  sku: string;
  sold_out: boolean;
  sold_out_reason: string;
  /** Unidades que restam hoje (#2610); ausente ou `null` = o tile não diz número. */
  units_left?: number | null;
  /** O item está acabando (DEV-2026-077): o saldo aparece à vista no tile. */
  running_low?: boolean;
  /** O lote de hoje ainda não fechado (DEV-2026-1673): o pronto na vitrine e a hora dele. */
  shelf_left?: number | null;
  batch_ready_at?: string;
}

/**
 * Encaixa os selos novos nos produtos da leitura atual, sem tocar no resto do
 * tile (preço, coleção, escolhas). Devolve a MESMA lista quando nenhum selo
 * mudou: a grade não redesenha a cada aviso de estoque que não a afeta. O SKU
 * que a leitura atual não tem fica de fora (sem preço, não está na grade).
 */
export function mergeAvailability<T extends { sku: string; sold_out?: boolean; sold_out_reason?: string; units_left?: number | null; running_low?: boolean; shelf_left?: number | null; batch_ready_at?: string }>(
  products: readonly T[],
  entries: readonly PosAvailabilityEntry[],
): readonly T[] {
  const bySku = new Map(entries.map((entry) => [entry.sku, entry]));
  let changed = false;
  const next = products.map((product) => {
    const entry = bySku.get(product.sku);
    if (!entry) return product;
    const soldOut = Boolean(entry.sold_out);
    const reason = entry.sold_out_reason || "";
    // O saldo em número vem no MESMO aviso de estoque que o selo (#2610): a venda
    // de outro balcão baixa o "Restam 3" para "Restam 2" sem ninguém tocar.
    const left = entry.units_left ?? null;
    const low = Boolean(entry.running_low);
    const shelf = entry.shelf_left ?? null;
    const batchAt = entry.batch_ready_at || "";
    if (
      Boolean(product.sold_out) === soldOut
      && (product.sold_out_reason || "") === reason
      && (product.units_left ?? null) === left
      && Boolean(product.running_low) === low
      && (product.shelf_left ?? null) === shelf
      && (product.batch_ready_at || "") === batchAt
    ) return product;
    changed = true;
    return { ...product, sold_out: soldOut, sold_out_reason: reason, units_left: left, running_low: low, shelf_left: shelf, batch_ready_at: batchAt };
  });
  return changed ? next : products;
}

/**
 * O SSE so faz sentido com a estacao identificada e desbloqueada: no gate
 * (login/lock) os canais sao negados e o EventSource entra no ciclo de
 * reconexao com 400. Enquanto desabilitado, o poll de fallback segue sendo a
 * fonte calma da tela.
 */
export function shouldConnectSse(enabled: boolean | undefined): boolean {
  return enabled !== false;
}

/** O "ao vivo" discreto do cabeçalho (kit `OperatorLiveStatus`), lido do estado real. */
export interface PosLiveStatusView {
  tone: "live" | "calm";
  label: string;
  /** O curto do selo quando a barra aperta (kit `OperatorLiveStatus`, degrau 2). */
  shortLabel?: string;
  detail: string;
}

/**
 * Com o push vivo: só o ponto e a hora. Enquanto o push não conecta, a tela segue
 * certa pelo poll calmo de 60 s, e é isso que se diz. SEM REDE O SELO SAI (`null`):
 * quem diz o estado é a faixa "Sem conexão" do kit, no topo de toda tela. O selo
 * repetia a faixa, e com o aviso da tela o PDV dizia "Sem conexão" três vezes
 * (WP-PDV-SEM-CONEXAO, 10/10/2026).
 */
export function posLiveStatus(input: { online: boolean; realtime: PosRealtimeState }): PosLiveStatusView | null {
  if (!input.online) return null;
  if (input.realtime === "live") {
    return { tone: "live", label: "Ao vivo", detail: "Mudanças de outras estações chegam na hora" };
  }
  return { tone: "calm", label: "Atualiza sozinho a cada 60 s", shortLabel: "A cada 60 s", detail: "O tempo real ainda não conectou; a tela relê sozinha" };
}
