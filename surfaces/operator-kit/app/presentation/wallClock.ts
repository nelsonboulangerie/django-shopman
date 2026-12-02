// O relógio de parede da suíte, a parte PURA: a hora em destaque (a hora da casa,
// `formatClock`) e, embaixo, o dia por extenso. Nasceu no cabeçalho do KDS ("a hora em
// destaque ficou ótima", dono, 01/12/2026) e é a mesma peça na Central.
import { formatClock } from "./clock";

/** "Terça-feira, 1 de dezembro": o dia, com a inicial maiúscula. Vazio quando não dá para ler. */
export function wallDayLabel(nowMs: number, timeZone?: string): string {
  if (!Number.isFinite(nowMs)) return "";
  const day = new Intl.DateTimeFormat("pt-BR", { weekday: "long", day: "numeric", month: "long", timeZone }).format(
    new Date(nowMs),
  );
  return `${day.charAt(0).toUpperCase()}${day.slice(1)}`;
}

/** A hora e o dia do relógio de parede. `offsetMs` corrige o relógio do dispositivo pelo do servidor. */
export function wallClock(deviceMs: number, offsetMs = 0, timeZone?: string): { time: string; day: string } {
  const nowMs = deviceMs + (Number.isFinite(offsetMs) ? offsetMs : 0);
  if (!Number.isFinite(nowMs)) return { time: "", day: "" };
  return { time: formatClock(nowMs, timeZone), day: wallDayLabel(nowMs, timeZone) };
}
