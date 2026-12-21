import { existsSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import type { BrowserContext } from "@playwright/test";
import { stackClockNow } from "../../../../operator-kit/tests/support/stackClock";

// O relógio de teste da pilha (#2585, config/test_clock.py): o arquivo `clock` da pasta de
// controle fixa o "agora" do Django (runserver e worker, sem reiniciar). O navegador de
// cada dispositivo acerta o próprio relógio pelo Playwright, para a tela e o servidor
// contarem a mesma hora. O servidor do Nuxt segue a hora real; a jornada não recarrega a
// página depois de viajar. Sem a pasta declarada, a jornada que viaja no tempo pula. O
// mesmo do Gestor (`orders-nuxt/tests/operator/support/clock.ts`), sem importar de lá:
// duas cópias do Playwright no mesmo processo quebram a suíte.

export const controlDir = (process.env.OPERATOR_CONTROL_DIR || "").replace(/\/$/, "");

/**
 * A hora da rodada (DEV-2026-1455): à noite o harness adianta a pilha para a manhã
 * seguinte e grava o instante em `clock-base`; o seed semeia esse dia. Sem o arquivo, é a
 * hora real. Toda conta de "hoje" das jornadas sai daqui.
 */
export function stackNow(): Date {
  return stackClockNow(controlDir);
}

/**
 * A hora que o Django está valendo agora: a da última viagem (`clock`, que vale no momento
 * da gravação e anda dali), ou a da rodada. É a hora em que o navegador de um dispositivo
 * novo nasce, para a tela e o servidor contarem o mesmo minuto.
 */
export function djangoNow(): Date {
  const clock = controlDir ? join(controlDir, "clock") : "";
  if (!clock || !existsSync(clock)) return stackNow();
  const offset = Date.parse(readFileSync(clock, "utf8").trim()) - statSync(clock).mtimeMs;
  return new Date(Date.now() + offset);
}

/** Fuso da casa. O Brasil não tem horário de verão desde 2019. */
const SHOP_ZONE = "America/Sao_Paulo";
const SHOP_OFFSET = "-03:00";

/** A data de hoje na casa (YYYY-MM-DD), deslocada de `days`. */
export function shopDate(days = 0, from: Date = stackNow()): string {
  const today = new Intl.DateTimeFormat("en-CA", { timeZone: SHOP_ZONE }).format(from);
  const date = new Date(`${today}T12:00:00${SHOP_OFFSET}`);
  date.setUTCDate(date.getUTCDate() + days);
  return new Intl.DateTimeFormat("en-CA", { timeZone: SHOP_ZONE }).format(date);
}

/** O instante na casa: `shopInstant("2026-11-23", 23, 57)` = 2026-11-23T23:57:00-03:00. */
export function shopInstant(date: string, hour: number, minute = 0): string {
  return `${date}T${String(hour).padStart(2, "0")}:${String(minute).padStart(2, "0")}:00${SHOP_OFFSET}`;
}

/** "ter 24/11": o dia como o seletor de data da Produção o escreve. */
export function shopDayLabel(date: string): string {
  const [year, month, day] = date.split("-").map(Number);
  const weekday = ["dom", "seg", "ter", "qua", "qui", "sex", "sáb"][new Date(Date.UTC(year!, month! - 1, day!)).getUTCDay()];
  return `${weekday} ${String(day).padStart(2, "0")}/${String(month).padStart(2, "0")}`;
}

/** Viaja: o Django passa a valer `iso` agora, e os navegadores dados também. */
export async function travelTo(iso: string, contexts: BrowserContext[] = []): Promise<void> {
  if (!controlDir) throw new Error("OPERATOR_CONTROL_DIR não declarada: a pilha não tem relógio de teste.");
  writeFileSync(join(controlDir, "clock"), iso, "utf8");
  for (const context of contexts) await context.clock.setSystemTime(new Date(iso));
}

/** Volta à hora da rodada: a real (apaga o arquivo), ou a do `clock-base`. Chamar no fim
 *  de toda jornada que viajou. */
export function backToStackTime(): void {
  if (!controlDir) return;
  const clock = join(controlDir, "clock");
  if (existsSync(join(controlDir, "clock-base"))) writeFileSync(clock, stackNow().toISOString(), "utf8");
  else rmSync(clock, { force: true });
}
