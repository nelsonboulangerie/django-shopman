// A memória, por dispositivo, dos fatos que uma tela já anunciou (DEV-2026-1555).
//
// O aviso sonoro toca uma vez por FATO NOVO, e o fato tem identidade (o ticket, a
// mudança, a comanda pronta, o pedido). A memória da montagem não basta: o KDS
// recarrega sozinho a cada versão nova (`idleReloadPaths`), e cada recarga tocava de
// novo o ciclo inteiro de todo ticket ainda sem Visto ("cada vez que recarrega algo",
// dono, 22/12). O Gestor já guardava o que viu assim (`gestor_seen_<dia>`); aqui a
// regra mora uma vez, para todas as telas.
//
// Guardado por dia (a chave muda à meia-noite) e lido com a véspera: o pedido aberto
// de ontem não toca de novo às 00:00 (WP-G02, P1-04). Na primeira leitura do dia a
// véspera passa para o dia novo, senão voltaria a tocar na segunda virada. Teto de
// `ANNOUNCED_CAP` identidades por dia, e os dias velhos saem: um tablet ligado por
// meses não enche o `localStorage`.
//
// Sem `localStorage` (janela privada, cota cheia), a tela segue com a memória da
// montagem: nada quebra, só a recarga volta a anunciar.

/** Quantas identidades um dia guarda. As mais antigas saem primeiro. */
export const ANNOUNCED_CAP = 500;

/** O que a memória precisa do `localStorage` (injetável nos testes). */
export interface AnnouncedStorage {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
  key(index: number): string | null;
  readonly length: number;
}

export const announcedStorageKey = (scope: string, day: string) => `${scope}_seen_${day}`;

/** O dia anterior a "AAAA-MM-DD", no mesmo formato; "" quando a data não se lê. Conta
 *  em UTC de propósito: é aritmética de calendário, sem fuso do tablet no meio. */
export function previousDay(day: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(day);
  if (!match) return "";
  const at = Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]) - 1);
  return Number.isFinite(at) ? new Date(at).toISOString().slice(0, 10) : "";
}

/** O dia do relógio deste dispositivo, "AAAA-MM-DD", para a tela que não recebe o dia
 *  de operação do servidor. A identidade do fato (o pk do ticket) já é única; o dia só
 *  decide quando a memória pode ir embora. */
export function deviceDay(now: Date = new Date()): string {
  const pad = (value: number) => String(value).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

function browserStorage(): AnnouncedStorage | null {
  if (typeof window === "undefined") return null;
  try {
    return window.localStorage;
  } catch {
    // silêncio-deliberado: navegador sem storage; a tela segue com a memória da montagem.
    return null;
  }
}

function readDay(storage: AnnouncedStorage, scope: string, day: string): string[] {
  try {
    const value = JSON.parse(storage.getItem(announcedStorageKey(scope, day)) || "[]");
    return Array.isArray(value) ? value.map(String) : [];
  } catch {
    // silêncio-deliberado: memória ilegível de um dia não apaga a do outro.
    return [];
  }
}

function writeDay(storage: AnnouncedStorage, scope: string, day: string, ids: Iterable<string>): void {
  const kept = [...new Set(ids)].slice(-ANNOUNCED_CAP);
  try {
    storage.setItem(announcedStorageKey(scope, day), JSON.stringify(kept));
  } catch {
    // silêncio-deliberado: cota cheia; a memória da montagem segue valendo nesta tela.
  }
}

/** Os dias que não são este nem a véspera saem. */
function dropStaleDays(storage: AnnouncedStorage, scope: string, day: string): void {
  const prefix = `${scope}_seen_`;
  const keep = new Set([announcedStorageKey(scope, day), announcedStorageKey(scope, previousDay(day))]);
  const stale: string[] = [];
  for (let index = 0; index < storage.length; index++) {
    const key = storage.key(index);
    if (key && key.startsWith(prefix) && !keep.has(key)) stale.push(key);
  }
  for (const key of stale) storage.removeItem(key);
}

/**
 * O que esta tela já anunciou e vale para `day`: o do dia e o da véspera. Na primeira
 * leitura de um dia, a véspera passa para ele.
 */
export function readAnnounced(
  scope: string,
  day: string,
  storage: AnnouncedStorage | null = browserStorage(),
): Set<string> {
  if (!storage) return new Set();
  dropStaleDays(storage, scope, day);
  const previous = previousDay(day);
  const today = readDay(storage, scope, day);
  const yesterday = previous ? readDay(storage, scope, previous) : [];
  if (yesterday.length && storage.getItem(announcedStorageKey(scope, day)) === null) {
    writeDay(storage, scope, day, yesterday);
  }
  return new Set([...yesterday, ...today]);
}

/** Guarda que estes fatos já foram anunciados neste dispositivo. */
export function rememberAnnounced(
  scope: string,
  day: string,
  ids: Iterable<string>,
  storage: AnnouncedStorage | null = browserStorage(),
): void {
  if (!storage) return;
  // Pela leitura do dia (que traz a véspera): a tela que vira o dia aberta e grava
  // antes de ler não deixa a véspera para trás.
  writeDay(storage, scope, day, [...readAnnounced(scope, day, storage), ...ids]);
}
