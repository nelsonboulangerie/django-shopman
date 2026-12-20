import { existsSync, readFileSync, statSync } from "node:fs";
import { expect, type Browser, type BrowserContext } from "@playwright/test";

import { newDevice } from "../../../../operator-kit/tests/support/operatorGestures";
import { stackNow, syncBrowserClock } from "./clock";

// A pilha que a suíte usa: URLs vindas do ambiente (playwright.operator.config.ts recusa
// rodar sem elas) e os papéis do elenco de dev (shopman/shop/management/commands/
// setup_operators.py). Nada aqui cria estado: os helpers só fazem o que a pessoa faz.
export const stack = {
  django: process.env.OPERATOR_DJANGO_URL!.replace(/\/$/, ""),
  store: process.env.OPERATOR_STORE_URL!.replace(/\/$/, ""),
  kitchen: process.env.OPERATOR_KITCHEN_URL!.replace(/\/$/, ""),
  // A Produção só entra nas jornadas que a pedem (J6); sem ela, essas jornadas pulam.
  production: (process.env.OPERATOR_PRODUCTION_URL || "").replace(/\/$/, ""),
  // O PDV também: só a jornada das Encomendas do PDV (E1) o pede.
  pos: (process.env.OPERATOR_POS_URL || "").replace(/\/$/, ""),
  otpFile: process.env.OPERATOR_OTP_FILE!,
};

// O elenco de setup_operators.py, a espera de hidratação e a captura numerada são os
// do operator-kit (#2580), comuns ao PDV ao vivo. O superusuário nunca entra aqui.
export { capture, cast, settled } from "../../../../operator-kit/tests/support/operatorGestures";

/** Um contexto por papel: o balcão de 1366 px, ou o celular de 375 px da cliente. É o
 *  dispositivo novo do kit: cookies em 127.0.0.1 valem para todas as portas, e dois
 *  papéis no mesmo pote trocariam a sessão um do outro. O navegador conta a mesma hora que
 *  o Django: `clockAt`, ou a hora da rodada (DEV-2026-1455). */
export async function roleContext(
  browser: Browser,
  baseURL: string,
  phone = false,
  clockAt = stackNow().toISOString(),
): Promise<BrowserContext> {
  const context = await newDevice(browser, phone ? "phone" : "counter", baseURL);
  await syncBrowserClock(context, clockAt);
  return context;
}

/** Quando o arquivo do código foi escrito por último: o código escrito DEPOIS é o nosso. */
export function loginCodeMark(): number {
  return existsSync(stack.otpFile) ? statSync(stack.otpFile).mtimeMs : 0;
}

/** O código de entrada que a loja mandou, pelo sender de arquivo da pilha (E2EFileSender,
 *  o mesmo das jornadas da loja). O log do Django não serve: ele redige o código (#3736). */
export async function readLoginCode(mark: number): Promise<string> {
  let code = "";
  await expect
    .poll(
      () => {
        if (!existsSync(stack.otpFile) || statSync(stack.otpFile).mtimeMs <= mark) return "";
        return (code = readFileSync(stack.otpFile, "utf8").trim());
      },
      { message: `código de entrada no arquivo do sender (${stack.otpFile})`, timeout: 30_000 },
    )
    .toMatch(/^\d{6}$/);
  return code;
}

/** Um celular que nunca comprou na loja: DDD 43, nono dígito, sorteado por execução. */
export function newCustomerPhone(): string {
  const tail = String(Date.now() % 100_000_000).padStart(8, "0");
  return `439${tail}`;
}
