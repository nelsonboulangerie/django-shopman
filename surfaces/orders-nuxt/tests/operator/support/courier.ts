import { createHmac, randomUUID } from "node:crypto";
import { expect } from "@playwright/test";
import { stack } from "./stack";

// A central de entregas simulada: a corrida é aberta pelo `courier_mock` do Django, e o aviso
// chega pelo webhook de verdade, assinado como o dela (HMAC-SHA-512 do corpo cru).
export const courierStack = process.env.OPERATOR_TAON === "1";

/** O aviso de estado da corrida: A aceitou, E coletou, F terminou. */
export async function courierSays(orderRef: string, letter: "A" | "E" | "F", at: string): Promise<void> {
  const body = JSON.stringify({ event_id: randomUUID(), datetime: at, company_id: 1, request_id: `MOCK-${orderRef}`, status_code: letter });
  const response = await fetch(`${stack.django}/api/webhooks/machine/?token=${process.env.MACHINE_WEBHOOK_TOKEN}`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "Signature-V2": createHmac("sha512", process.env.MACHINE_API_KEY ?? "").update(body).digest("hex"),
    },
    body,
  });
  const answer = await response.text();
  expect(response.status, `o aviso ${letter} foi aceito: ${answer}`).toBe(200);
  expect(answer, `o aviso ${letter} achou a corrida`).not.toContain("unknown_ride");
}
