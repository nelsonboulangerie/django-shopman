import type { ComputedRef } from "vue";
import { toast } from "vue-sonner";

import type { POSProjection } from "~/types/pos";
import { ticketSays, ticketsSays } from "~/presentation/orderTickets";
import type { PrintPlan } from "~/presentation/preorders";
import { paperOutcomeNotice } from "~/presentation/saleResult";

import { announcePaper, paperNoticeId } from "./usePosDanfePrint";

/**
 * A Via Pedido: uma, ou o lote do que a tela das Encomendas mostra, na bobina.
 *
 * O desenho é o mesmo do recibo e da DANFE (`pages/index.vue`): o SERVIDOR
 * compõe os bytes ESC/POS, esta camada só relaia ao agente do balcão. O lote
 * sai num trabalho só — os bytes já vêm concatenados, com o corte parcial entre
 * uma via e a seguinte.
 *
 * ⚠️ **Não há queda para `window.print()` aqui, e é deliberado.** No recibo a
 * queda existe porque há um recibo DESENHADO na tela para o diálogo do
 * navegador imprimir. A Via Pedido não tem gêmea em HTML, e inventar uma criaria
 * um segundo leiaute com um segundo dono — exatamente o que a docstring do
 * `receipt_escpos` proíbe ("se cada máquina compusesse, dois balcões
 * imprimiriam diferente"). Então a falha é ALTA e explicada, nunca silenciosa:
 * o operador fica sabendo que esta estação não tem impressora e o que fazer.
 *
 * O papel fala como a tela do pedido (#5644): "impressa" só com o papel confirmado;
 * sem confirmação, atenção com o gesto e Imprimir de novo; não saiu, o motivo e o
 * Imprimir de novo. Um aviso por via (o do lote é um só).
 */
interface TicketPrintResponse {
  payload_b64: string;
  title: string;
  count?: number;
  reprint_count?: number;
}

export function usePosOrderTickets(pos: ComputedRef<POSProjection | null>) {
  const apiPath = useApiPath();
  const agent = useCounterAgent(pos);

  const printing = ref(false);
  const printingRef = ref("");

  /** A queda avisada: sem agente, dizer o que falta em vez de falhar mudo. */
  function warnNoAgent() {
    toast.error(
      `Esta estação não imprime: ${agent.printUnavailableReason.value} `
      + "A Via Pedido sai no balcão que tem impressora.",
    );
  }

  // POST: pedir os bytes é emitir a via, e o servidor carimba a primeira.
  async function fetchPrintable(path: string, body?: Record<string, string>) {
    return await $fetch<TicketPrintResponse>(apiPath(path), {
      method: "POST",
      credentials: "include",
      body,
    });
  }

  /**
   * O lote do que está VISÍVEL: o período da tela, recortado pelos refs que os
   * filtros deixaram. Cada pedido é carimbado no servidor (a próxima sai 2ª via).
   */
  async function printBatch(plan: PrintPlan): Promise<boolean> {
    if (!import.meta.client || printing.value || !plan.refs.length) return false;
    if (!agent.canPrint.value) {
      warnNoAgent();
      return false;
    }
    printing.value = true;
    const notice = { id: paperNoticeId("batch", "ticket"), reprint: () => void printBatch(plan) };
    try {
      const job = await fetchPrintable("/api/v1/backstage/orders/tickets/escpos/", {
        date_from: plan.date_from,
        date_to: plan.date_to,
        refs: plan.refs.join(","),
      });
      const outcome = await agent.print(job.payload_b64, job.title);
      announcePaper(paperOutcomeNotice(outcome, ticketsSays(job.count ?? plan.refs.length, job.reprint_count || 0)), notice);
      return outcome.status === "printed";
    } catch (error) {
      toast.error(`${httpErrorMessage(error, "As vias não ficaram prontas.")} Nada saiu na bobina. Tente de novo.`);
      return false;
    } finally {
      printing.value = false;
    }
  }

  /** Uma via só — a que caiu, a que rasgou, a que chegou agora. */
  async function printOne(ref: string): Promise<boolean> {
    if (!import.meta.client || printingRef.value) return false;
    if (!agent.canPrint.value) {
      warnNoAgent();
      return false;
    }
    printingRef.value = ref;
    const notice = { id: paperNoticeId(ref, "ticket"), reprint: () => void printOne(ref) };
    try {
      const job = await fetchPrintable(
        `/api/v1/backstage/orders/${encodeURIComponent(ref)}/ticket-escpos/`,
      );
      const outcome = await agent.print(job.payload_b64, job.title);
      announcePaper(paperOutcomeNotice(outcome, ticketSays(ref)), notice);
      return outcome.status === "printed";
    } catch (error) {
      toast.error(`${httpErrorMessage(error, "A Via Pedido não ficou pronta.")} Nada saiu na bobina. Tente de novo.`);
      return false;
    } finally {
      printingRef.value = "";
    }
  }

  return {
    printing,
    printingRef,
    hasPrinter: agent.canPrint,
    printerUnavailableReason: agent.printUnavailableReason,
    printBatch,
    printOne,
  };
}
