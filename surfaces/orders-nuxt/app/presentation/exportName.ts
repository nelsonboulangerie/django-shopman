import { STORE_TIME_ZONE, todayIso } from "../../../operator-kit/app/presentation/dates";

/** O nome da planilha exportada, com o dia da casa: "clientes-2026-12-28.csv". Com `time`,
 *  também a hora ("pedidos-2026-12-28-22h15.csv"). Nunca `toISOString`: ele é UTC, e
 *  depois das 21h de Londrina já é amanhã. */
export function exportFileName(base: string, now: Date, options: { time?: boolean } = {}): string {
  const day = todayIso(now, STORE_TIME_ZONE);
  if (!options.time) return `${base}-${day}.csv`;
  const clock = new Intl.DateTimeFormat("pt-BR", {
    timeZone: STORE_TIME_ZONE,
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).format(now);
  return `${base}-${day}-${clock.replace(":", "h")}.csv`;
}
