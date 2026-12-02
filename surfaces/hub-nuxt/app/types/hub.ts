// Contrato da Central — espelha `OperatorHubProjection` do Django
// (shopman/backstage/projections/hub.py). Os tiles já vêm FILTRADOS por permissão:
// se está na lista, o operador pode abrir.

export interface HubTileProjection {
  ref: string;
  label: string;
  description: string;
  /** Nome Lucide do ícone forte da superfície (DS §6), sem o prefixo `lucide:`. */
  icon: string;
  url: string;
  /** "launch" = superfície de operador (mesma aba); "external" = fora da zona, nova aba (ex.: loja do cliente). */
  kind: "launch" | "external";
  /** A parte da linha de estado que pede alguém ("1 para aceitar"); vazia quando nada pede. */
  status_attention: string;
  /** Quantas coisas a `status_attention` conta: o número no canto do ícone. Zero: nada pede alguém. */
  attention_count: number;
  /** O resto da linha de estado, calmo ("11 ativos"); vazio quando o app não tem fonte. */
  status_summary: string;
  /** O estado bom e sabido ("Caixa aberto", "Aberta"): ponto verde quando nada pede alguém. */
  status_positive: string;
}

/** A fila das filas resumida: quantas pendências há (os itens vão em `needs`). */
export interface HubQueueProjection {
  /** Quantas pendências o operador tem, somando todos os apps. */
  total_count: number;
  /** A hora do servidor quando a fila foi montada (ISO), para contar o tempo sem depender do relógio do dispositivo. */
  server_now: string;
}

/** Uma linha da faixa "Hoje": o estado da casa de relance, nunca valor. */
export interface HubTodayLine {
  key: "store" | "cash" | "next_day" | string;
  text: string;
  /** `positive` leva o ponto verde; `neutral`, nenhum. */
  tone: "positive" | "off" | "neutral" | string;
}

/** Um item de "Precisa de você" (a seção da barra lateral), com o gesto que o abre no app. */
export interface HubNeedItem {
  key: string;
  app: string;
  app_label: string;
  kind: string;
  title: string;
  detail: string;
  waiting_since: string;
  due_at: string;
  due_label: string;
  due_style: string;
  due_clock: string;
  time_mode: string;
  attention: boolean;
  action_label: string;
  url: string;
}

export interface OperatorHubProjection {
  operator_name: string;
  tiles: HubTileProjection[];
  queue: HubQueueProjection;
  /** O nome inteiro da casa (`Shop.name`), para "Shopman · Nelson Boulangerie". */
  shop_name: string;
  /**
   * Onde abre "Configurações" (o Admin, por enquanto; `/config` depois do go-live, #3798).
   * Vazio para quem não entra no Admin: a entrada não aparece.
   */
  settings_url?: string;
  /** A faixa "Hoje" (loja, caixa, o próximo dia do calendário vivo). */
  today?: HubTodayLine[];
  /** "Precisa de você", na ordem de urgência. */
  needs?: HubNeedItem[];
}

export interface HubResponse {
  hub: OperatorHubProjection;
}
