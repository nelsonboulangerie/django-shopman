import type { ComputedRef } from "vue";
import { toast } from "vue-sonner";

import { danfeSays, paperFailedNotice, PAPER_REPRINT_LABEL, paperSentNotice, type DanfePaperState, type PaperNotice } from "~/presentation/saleResult";
import type { POSProjection } from "~/types/pos";

import type { PrintOutcome } from "./useCounterAgent";

type CounterAgent = Pick<ReturnType<typeof useCounterAgent>, "print">;

/** Os papéis do pedido que o balcão relata ao servidor (`counter_print` em Order.data). */
export type CounterPaper = "danfe" | "receipt";

/**
 * A DANFE na bobina, esperando a nota autorizar: um caminho só para a venda de
 * balcão (`pages/index.vue`) e a encomenda entregue no balcão
 * (`usePosPreorderActions`, P2-27 do mapa de cenários).
 *
 * A NFC-e é assíncrona: no instante do gesto ela ainda não autorizou (o
 * endpoint responde 409 até lá). Então espera, com fim: ~90s (30 tentativas de
 * 3s). Quando desiste, não desiste calado.
 *
 * ⚠️ Falha calada é proibida (DEV-2026-1487, PDV-261221-N85: a DANFE foi
 * composta, não saiu, e a tela não disse nada). Por isso:
 * - cada pedido tem a sua espera, e sair da tela de resultado ou fechar outra
 *   venda não cancela a espera de ninguém;
 * - todo fim é relatado ao servidor (fato no pedido; falha vira alerta
 *   `pos_print_failed`, e a varredura pega quem nunca relatou);
 * - a falha fica na tela até alguém agir: aviso sem prazo, com Imprimir de novo.
 */
export const DANFE_WAIT_TRIES = 30;
export const DANFE_WAIT_INTERVAL_MS = 3000;

/**
 * A chave do aviso de papel de uma via: um aviso por via, não empilha. A DANFE é a via
 * padrão; as outras levam o nome ("receipt", "ticket", "cash").
 */
export function paperNoticeId(key: string, paper = "danfe"): string {
  return paper === "danfe" ? `pos-paper-${key}` : `pos-paper-${paper}-${key}`;
}

// O aviso vivo de cada via. O novo tira o anterior e entra com id novo: trocado no lugar, herdaria
// o prazo do velho, que o vue-sonner lê só ao montar (o verde depois da falha ficava para sempre);
// e o id recriado logo depois de dispensado perde o aviso novo (o dispensar chega um quadro depois).
const livePaper = new Map<string, string>();
let paperSeq = 0;

/** Tira o aviso vivo da via (a linha na tela assumiu, ou o papel saiu). */
export function dismissPaper(key: string): void {
  const id = livePaper.get(key);
  if (id) toast.dismiss?.(id);
  livePaper.delete(key);
}

/** O id do próximo aviso da via: tira o anterior e nunca repete um id. */
export function paperToastId(key: string): string {
  dismissPaper(key);
  const id = `${key}#${++paperSeq}`;
  livePaper.set(key, id);
  return id;
}

/**
 * O aviso do papel de uma via, o mesmo em todo o PDV (a tela do pedido mostra a
 * linha; fora dela, este aviso): impresso, sucesso; sem confirmação, atenção com
 * Imprimir de novo; não saiu, o motivo com Imprimir de novo, até alguém agir. Um
 * aviso por via (`id`, a chave): o novo tira o velho (`paperToastId`). `alsoOnFailure` é a segunda
 * saída da falha, quando há (a nota na tela).
 */
export function announcePaper(
  notice: PaperNotice,
  { id, reprint, alsoOnFailure }: { id: string; reprint: () => void; alsoOnFailure?: { label: string; onClick: () => void } },
): void {
  const fresh = paperToastId(id);
  if (notice.tone === "ok") {
    // Papel confirmado troca o aviso de antes (atenção ou falha) pelo fato, e a próxima via
    // sem confirmação troca este: nunca ficam os dois.
    toast.success(notice.text, { id: fresh });
  } else if (notice.tone === "check") {
    toast.warning(notice.text, { id: fresh, action: { label: PAPER_REPRINT_LABEL, onClick: reprint } });
  } else {
    const also = alsoOnFailure ? { cancel: alsoOnFailure } : {};
    toast.error(notice.text, { id: fresh, duration: Infinity, action: { label: PAPER_REPRINT_LABEL, onClick: reprint }, ...also });
  }
}

/**
 * Conta ao servidor o que aconteceu com o papel. Nunca lança: o papel já tem o
 * aviso na tela, e quem nunca relatou é pego pela varredura do servidor.
 */
export async function reportPaperOutcome(
  apiPath: (path: string) => string,
  orderRef: string,
  document: CounterPaper,
  outcome: PrintOutcome,
): Promise<void> {
  try {
    await $fetch(apiPath(`/api/v1/backstage/pos/orders/${encodeURIComponent(orderRef)}/print-outcome/`), {
      method: "POST",
      credentials: "include",
      body: outcome.status === "printed"
        ? { document, status: outcome.confirmed ? "printed" : "sent", detail: outcome.detail }
        // Falha sempre leva o motivo: o servidor recusa falha calada.
        : { document, status: "failed", detail: outcome.detail || "a impressora do balcão não respondeu" },
    });
  } catch {
    // silêncio-deliberado: a tela já disse ao operador; o servidor alerta pela varredura (sweep_pos_print_outcomes)
  }
}

/**
 * O aviso do papel mora num lugar só (pedido do dono, 21/12/2026: "o aviso vai ficar
 * em 2 lugares na tela?"). `lineShows(pedido)` diz se a tela mostra agora a linha do
 * papel daquele pedido (a "Venda concluída" dele): ali o aviso é a linha, sem toast.
 * Fora dela (a espera da nota passou da saída da tela, o Pix confirmou em segundo
 * plano, a encomenda entregue no balcão, que não tem linha), o aviso é o toast. Quem
 * sai da tela com a falha sem ação chama `leftScreen`, e a falha vira o aviso sem prazo.
 */
export interface DanfePaperPlace {
  lineShows?: (orderRef: string) => boolean;
}

export function usePosDanfePrint(
  pos: ComputedRef<POSProjection | null>,
  agent: CounterAgent,
  { lineShows = () => false }: DanfePaperPlace = {},
) {
  const apiPath = useApiPath();
  const runtimeConfig = useRuntimeConfig();
  // O Django mora em outro subdomínio: o link da nota na tela é absoluto.
  const djangoOrigin = computed(() => String(runtimeConfig.public.djangoBaseUrl || ""));
  const timers = new Map<string, ReturnType<typeof setTimeout>>();
  /** O estado do papel por pedido: a tela de resultado lê o da venda que mostra. */
  const papers = reactive<Record<string, DanfePaperState>>({});

  /** A nota aberta na tela (host do Django): a mesma DANFE da bobina, para leitura. */
  function screenUrl(orderRef: string): string {
    return `${djangoOrigin.value}/fiscal/danfe/${encodeURIComponent(orderRef)}/`;
  }

  async function fetchDanfe(orderRef: string) {
    return await $fetch<{ payload_b64: string; title: string }>(
      apiPath(`/api/v1/backstage/pos/orders/${encodeURIComponent(orderRef)}/danfe-escpos/`),
      // POST: compor é emitir a via, e o servidor carimba a primeira.
      { method: "POST", credentials: "include" },
    );
  }

  /**
   * A falha fica até alguém agir: aviso sem prazo, um por pedido, com o gesto
   * que resolve. Sai sozinha quando o papel do pedido for enviado.
   */
  function failNotice(orderRef: string, reason: string) {
    announcePaper(paperFailedNotice(danfeSays(orderRef).notOut, reason), {
      id: paperNoticeId(orderRef),
      reprint: () => void printNow(orderRef),
    });
  }

  /** O fim de todo caminho: estado na tela, relato ao servidor, aviso num lugar só. */
  function settle(orderRef: string, outcome: PrintOutcome) {
    void reportPaperOutcome(apiPath, orderRef, "danfe", outcome);
    const onLine = lineShows(orderRef);
    if (outcome.status === "printed") {
      const confirmed = Boolean(outcome.confirmed);
      papers[orderRef] = { kind: "sent", confirmed };
      // Na tela a linha diz tudo; o aviso de antes (falha, atenção) sai.
      if (onLine) dismissPaper(paperNoticeId(orderRef));
      // Fora dela, o aviso do papel: sem confirmação não é sucesso; troca o de antes.
      else announcePaper(paperSentNotice(confirmed, danfeSays(orderRef)), { id: paperNoticeId(orderRef), reprint: () => void printNow(orderRef) });
      return;
    }
    const reason = outcome.detail || "a impressora do balcão não está configurada nesta estação";
    papers[orderRef] = { kind: "failed", reason };
    if (onLine) dismissPaper(paperNoticeId(orderRef));
    else failNotice(orderRef, reason);
  }

  /**
   * A pessoa saiu da tela do pedido: a falha que ela não resolveu vira o aviso sem
   * prazo. O papel sem confirmação, já visto na linha, não se repete.
   */
  function leftScreen(orderRef: string) {
    const paper = papers[orderRef];
    if (paper?.kind === "failed") failNotice(orderRef, paper.reason);
  }

  async function send(orderRef: string, onAuthorized?: () => void): Promise<PrintOutcome> {
    const danfe = await fetchDanfe(orderRef);
    onAuthorized?.();
    papers[orderRef] = { kind: "printing" };
    return await agent.print(danfe.payload_b64, danfe.title);
  }

  /** O gesto "Imprimir DANFE" (e o Imprimir de novo do aviso): a nota já existe. */
  async function printNow(orderRef: string, options: { onAuthorized?: () => void } = {}): Promise<void> {
    if (!import.meta.client) return;
    stopOne(orderRef);
    let outcome: PrintOutcome;
    try {
      outcome = await send(orderRef, options.onAuthorized);
    } catch (error) {
      outcome = { status: "failed", detail: httpErrorMessage(error, "a DANFE não ficou pronta") };
    }
    settle(orderRef, outcome);
  }

  function stopOne(orderRef: string) {
    const timer = timers.get(orderRef);
    if (timer) clearTimeout(timer);
    timers.delete(orderRef);
  }

  /** Só quando a página sai de vez: as esperas são da página, não da tela de resultado. */
  function stop() {
    for (const timer of timers.values()) clearTimeout(timer);
    timers.clear();
  }

  /**
   * Espera a nota autorizar e imprime. `onAuthorized` avisa quem mostra o estado
   * da nota (o 409 virou 200: a nota EXISTE). Uma espera por pedido.
   */
  async function printWhenAuthorized(
    orderRef: string,
    options: { onAuthorized?: () => void } = {},
    tries = 0,
  ): Promise<void> {
    if (!import.meta.client) return;
    if (tries === 0) {
      stopOne(orderRef);
      papers[orderRef] = { kind: "waiting" };
    }
    timers.delete(orderRef);
    let outcome: PrintOutcome;
    try {
      outcome = await send(orderRef, options.onAuthorized);
    } catch (error) {
      // 409 enquanto a SEFAZ não autoriza: tentar de novo é o comportamento certo.
      if (tries + 1 < DANFE_WAIT_TRIES) {
        timers.set(orderRef, setTimeout(() => void printWhenAuthorized(orderRef, options, tries + 1), DANFE_WAIT_INTERVAL_MS));
        return;
      }
      outcome = {
        status: "failed",
        detail: httpErrorMessage(error, "a nota demorou mais que o esperado para autorizar"),
      };
    }
    settle(orderRef, outcome);
  }

  return { screenUrl, fetchDanfe, papers, printNow, printWhenAuthorized, leftScreen, stop };
}
