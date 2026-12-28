import { POS_REQUEST_TIMEOUT_MS } from "~/composables/usePosAction";
import type { POSPaymentDeliveryProjection } from "~/types/pos";
import { timeoutSignal } from "../../../operator-kit/app/composables/useReachability";

/** O que o status por pedido responde (`pos/payment/<ref>/status/`). */
export interface PixStatusRead {
  is_paid?: boolean;
  is_terminal?: boolean;
  /** O pedido foi cancelado sem pagar: não há mais o que receber nele. */
  is_cancelled?: boolean;
  /** O prazo do Pix passou. Sem `is_terminal`, o servidor ainda pergunta ao banco e decide. */
  is_expired?: boolean;
  payment_delivery?: POSPaymentDeliveryProjection;
}

/** O servidor respondeu que está resolvendo o Pix vencido: a tela espera, não desiste por conta própria. */
export function pixBeingSettled(status: PixStatusRead | null | undefined): boolean {
  return Boolean(status?.is_expired && !status.is_terminal && !status.is_paid);
}

/** Como a espera do Pix acabou: pagou, morreu no servidor, ou passou do prazo. */
export type PixPollOutcome = "paid" | "terminal" | "deadline";

/**
 * A ESPERA DO PIX NO BALCÃO, uma só: a venda (`usePosSale`) e o saldo da encomenda
 * (`PosPreorderBalancePayment`) acompanham o Pix pelo MESMO status por pedido
 * (`pos/payment/<ref>/status/`, gateado por `operate_pos`), na mesma cadência.
 *
 * Quem decide que o Pix venceu é o status (`is_terminal`); a desistência local só
 * vale quando o servidor nem responde, e espera o prazo do Pix mais a folga
 * (`pendingPixDeadlineMs`). A tentativa isolada que falha não fala: a desistência
 * é que fala, e fala alto (quem chama decide o aviso).
 */
export function usePixStatusPoll() {
  const apiPath = useApiPath();
  let timer: ReturnType<typeof setInterval> | null = null;
  let generation = 0;

  function stop(expectedGeneration?: number) {
    if (expectedGeneration !== undefined && expectedGeneration !== generation) return;
    generation += 1;
    if (timer) { clearInterval(timer); timer = null; }
  }

  function start(orderRef: string, options: {
    deadlineMs: number;
    onStatus?: (status: PixStatusRead) => void;
    onOutcome: (outcome: PixPollOutcome, status?: PixStatusRead) => void;
  }): void {
    stop();
    let inFlight = false;
    let settling = false;
    const current = generation;
    timer = setInterval(async () => {
      if (current !== generation) return;
      if (!settling && Date.now() >= options.deadlineMs) {
        stop(current);
        options.onOutcome("deadline");
        return;
      }
      if (inFlight) return;
      inFlight = true;
      try {
        const status = await $fetch<PixStatusRead>(
          apiPath(`/api/v1/backstage/pos/payment/${encodeURIComponent(orderRef)}/status/`),
          { credentials: "include", signal: timeoutSignal(POS_REQUEST_TIMEOUT_MS) },
        );
        if (current !== generation) return;
        settling = pixBeingSettled(status);
        options.onStatus?.(status);
        if (status?.is_paid) {
          stop(current);
          options.onOutcome("paid");
        } else if (status?.is_terminal) {
          stop(current);
          options.onOutcome("terminal", status);
        }
      } catch { settling = false; /* silêncio-deliberado: falha transiente de rede, segue tentando até o prazo */ }
      finally { inFlight = false; }
    }, 2500);
  }

  return { start, stop };
}
