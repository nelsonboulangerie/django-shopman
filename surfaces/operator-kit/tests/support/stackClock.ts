import { existsSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";

// O relógio da rodada das suítes ao vivo (DEV-2026-1455, DEV-2026-1457), comum ao Gestor e
// ao PDV. À noite o harness adianta a pilha para a manhã seguinte e grava o instante em
// `clock-base` na pasta de controle (mesmo formato do `clock` de config/test_clock.py: o
// instante vale no momento da gravação e anda dali). Sem o arquivo, é a hora real.

/** A pilha vive num relógio que não é o real (o harness gravou `clock-base`)? */
export function stackClockShifted(controlDir: string): boolean {
  return Boolean(controlDir) && existsSync(join(controlDir, "clock-base"));
}

/** A hora da rodada agora: a real, ou a do `clock-base` da pasta de controle. */
export function stackClockNow(controlDir: string): Date {
  if (!stackClockShifted(controlDir)) return new Date();
  const base = join(controlDir, "clock-base");
  const offset = Date.parse(readFileSync(base, "utf8").trim()) - statSync(base).mtimeMs;
  return new Date(Date.now() + offset);
}
