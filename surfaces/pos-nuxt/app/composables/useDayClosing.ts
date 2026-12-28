import { toast } from "vue-sonner";

import { POS_CLOSE_SALE_TIMEOUT_MS } from "~/composables/usePosAction";
import type { DayClosingResponse } from "~/types/closing";

/** A liberação do fechamento com produção aberta: o porquê e a assinatura do gerente. */
export interface ProductionRelease {
  reason: string;
  manager_approval: { username?: string; pin?: string; badge?: string };
}

/**
 * O gesto em lote do fechamento (#2684): encerra como não retirado os pedidos prontos
 * da lista. A base que a tela leu de cada um e o gerente; uma assinatura para todos.
 * Opcional: fechar o dia não depende dele.
 */
export interface ReadyOrdersRelease {
  orders: Array<{ ref: string; revision: string }>;
  manager_approval: { username?: string; pin?: string; badge?: string };
}

/** A correção da contagem de um caixa fechado: o valor recontado, o motivo e o gerente. */
export interface CountCorrection {
  shift_id: number;
  /** A gaveta recontada; ou, no lugar dela, os totais novos do cartão e do Pix (#5278). */
  counted?: string;
  noncash_count?: { card: string[]; pix: string };
  reason: string;
  manager_approval: { username?: string; pin?: string; badge?: string };
}

interface DayClosingDeps {
  action: { call: (path: string, opts?: { body?: Record<string, unknown>; timeoutMs?: number }) => Promise<unknown> };
}

/**
 * Fechamento do DIA na antesala: leitura da projection (mesma
 * `build_day_closing` da retaguarda) e o comando de registrar a contagem
 * cega. Gate é da API (`backstage.perform_closing`): 401/403 viram
 * `accessDenied` e a página explica em vez de quebrar. O POST idempotente
 * responde 409 quando o dia já fechou — o refresh resolve a tela sozinho. O dia fechado
 * na releitura vale mais que a falha da chamada: a resposta pode ter se perdido.
 *
 * O dia é o da tela aberta: a releitura, o fechamento e o gesto dos não retirados o mandam (`closing_date`), e a
 * contagem de 23h58 confirmada às 00h02 fecha o dia que acabou.
 */
export async function useDayClosing({ action }: DayClosingDeps) {
  const requestHeaders = import.meta.server ? useRequestHeaders(["cookie"]) : undefined;

  const shownDay = ref<string>();
  const { data, pending, error, refresh } = await useFetch<DayClosingResponse>("/api/v1/backstage/closing/", {
    key: "day-closing",
    credentials: "include",
    headers: requestHeaders,
    query: { closing_date: shownDay },
    watch: false,
  });
  // A primeira leitura escolhe o dia; dali em diante a tela não troca de dia sozinha.
  watch(() => data.value?.closing?.today, (day) => { shownDay.value ||= day; }, { immediate: true });

  const closing = computed(() => data.value?.closing ?? null);
  const accessDenied = computed(() => {
    const status = (error.value as { statusCode?: number } | null)?.statusCode;
    return status === 401 || status === 403;
  });

  // O dia da tela não vale mais: a frase diz o que fazer. Reler traria o mesmo dia velho.
  function refuseDay(err: unknown, fallback: string): false {
    toast.error(httpErrorMessage(err, fallback), {
      id: "closing-day-refused",
      duration: Infinity,
      action: { label: "Atualizar a tela", onClick: () => reloadNuxtApp({ force: true }) },
    });
    return false;
  }

  const submitting = ref(false);

  // Produção aberta IMPEDE selar o dia (decisão do dono, 05/11/2026): o servidor
  // recusa com 409 `pending_production`, e a página abre a liberação (motivo +
  // gerente da lista com PIN). A assinatura recusada (`manager_approval_*`) volta
  // ao diálogo do gerente, não a um toast: a saída É assinar de novo.
  const productionBlock = ref("");
  const releaseChallenge = ref<{ code: string; message: string } | null>(null);

  // "Encerrar todos como não retirado" (#2684): opcional, fora do fechamento. A lista
  // que mudou (409 `not_picked_up_refused`) relê a tela e avisa; a assinatura
  // recusada (`manager_approval_*`) volta ao diálogo do gerente.
  const resolvingNotPickedUp = ref(false);
  const readyChallenge = ref<{ code: string; message: string } | null>(null);
  async function resolveNotPickedUp(release: ReadyOrdersRelease): Promise<boolean> {
    if (resolvingNotPickedUp.value) return false;
    resolvingNotPickedUp.value = true;
    try {
      const result = (await action.call("/api/v1/backstage/closing/not-picked-up/", {
        body: { closing_date: closing.value?.today, ...release },
      })) as { orders?: string[] } | null;
      readyChallenge.value = null;
      await refresh();
      const many = (result?.orders?.length ?? release.orders.length) > 1;
      toast.success(many ? "Pedidos encerrados como não retirado." : "Pedido encerrado como não retirado.");
      return true;
    } catch (err) {
      const code = httpErrorCode(err);
      if (code === "manager_approval_required" || code === "manager_approval_invalid") {
        readyChallenge.value = { code, message: httpErrorMessage(err, "Revise o gerente e o PIN.") };
        return false;
      }
      if (code === "closing_day_refused") return refuseDay(err, "Atualize a tela antes de encerrar os pedidos não retirados.");
      await refresh();
      toast.warning(httpErrorMessage(err, "Nenhum pedido foi encerrado. Confira a lista e tente de novo."));
      return false;
    } finally {
      resolvingNotPickedUp.value = false;
    }
  }

  async function submit(
    quantities: Record<string, string>,
    release: ProductionRelease | null = null,
    expiredMaterials: Record<string, string> = {},
  ): Promise<boolean> {
    if (submitting.value) return false;
    submitting.value = true;
    const body: Record<string, unknown> = { closing_date: closing.value?.today, quantities };
    if (Object.keys(expiredMaterials).length) body.expired_materials = expiredMaterials;
    // Sem nada na tela para contar, isso vai dito: o servidor recusa se já houver.
    if (!Object.keys(quantities).length && !Object.keys(expiredMaterials).length) body.nothing_to_count = true;
    if (release) body.production_release = release;
    try {
      await action.call("/api/v1/backstage/closing/", { body, timeoutMs: POS_CLOSE_SALE_TIMEOUT_MS });
      productionBlock.value = "";
      releaseChallenge.value = null;
      await refresh();
      toast.success(release ? "Fechamento do dia registrado, com a liberação do gerente." : "Fechamento do dia registrado.");
      return true;
    } catch (err) {
      const code = httpErrorCode(err);
      if (code === "pending_production") {
        productionBlock.value = httpErrorMessage(err, "Há produção aberta.");
        await refresh();
        return false;
      }
      if (code === "manager_approval_required" || code === "manager_approval_invalid") {
        releaseChallenge.value = { code, message: httpErrorMessage(err, "Revise o gerente e o PIN.") };
        return false;
      }
      if (code === "closing_day_refused") return refuseDay(err, "Atualize a tela antes de fechar o dia.");
      // A leitura do dia manda: o fechamento pode ter sido gravado e a resposta não chegar.
      await refresh();
      if (closing.value?.already_closed) {
        toast.success("O dia está fechado. O registro está na tela.");
        return true;
      }
      toast.error(`${httpErrorMessage(err, "A contagem do fechamento não foi registrada.")} Os números seguem na tela. Tente de novo.`);
      return false;
    } finally {
      submitting.value = false;
    }
  }

  // Corrigir a contagem de um caixa fechado (DEV-2026-1259): o valor recontado, o
  // motivo e o gerente. A assinatura recusada volta ao diálogo do gerente; a recusa do
  // gesto (mesmo valor, motivo em branco) volta ao diálogo da correção, onde se resolve.
  const correctingCount = ref(false);
  const countChallenge = ref<{ code: string; message: string } | null>(null);
  const countCorrectionError = ref("");
  async function correctCount(correction: CountCorrection): Promise<boolean> {
    if (correctingCount.value) return false;
    correctingCount.value = true;
    try {
      await action.call("/api/v1/backstage/closing/count-correction/", {
        body: correction as unknown as Record<string, unknown>,
      });
      countChallenge.value = null;
      countCorrectionError.value = "";
      await refresh();
      toast.success("Contagem corrigida. A correção ficou registrada no caixa, com o motivo e quem autorizou.");
      return true;
    } catch (err) {
      const code = httpErrorCode(err);
      if (code === "manager_approval_required" || code === "manager_approval_invalid") {
        countChallenge.value = { code, message: httpErrorMessage(err, "Revise o gerente e o PIN.") };
        return false;
      }
      countCorrectionError.value = httpErrorMessage(err, "A correção não foi registrada. Confira e tente de novo.");
      await refresh();
      return false;
    } finally {
      correctingCount.value = false;
    }
  }

  // "Explicar o dia estranho" (V4-PDV): o sistema notou um sinal (o episódio) e quem
  // fecha diz o que houve, escolhendo no catálogo; `kindRef` vazio é "não houve nada".
  // O serviço e a rota já existiam (`closing/episodes/<id>/`); faltava a tela.
  const answering = ref<number | null>(null);
  async function answerEpisode(episodeId: number, kindRef: string, note = ""): Promise<boolean> {
    if (answering.value !== null) return false;
    answering.value = episodeId;
    try {
      await action.call(`/api/v1/backstage/closing/episodes/${episodeId}/`, { body: { kind_ref: kindRef, note } });
      await refresh();
      toast.success(kindRef ? "Resposta registrada. O dia fica marcado para o B.I. e para o plano." : "Registrado: não houve nada.");
      return true;
    } catch (err) {
      toast.error(`${httpErrorMessage(err, "A resposta não foi registrada.")} Tente de novo.`);
      return false;
    } finally {
      answering.value = null;
    }
  }

  return {
    closing,
    pending,
    error,
    accessDenied,
    refresh,
    submitting,
    submit,
    productionBlock,
    resolvingNotPickedUp,
    resolveNotPickedUp,
    readyChallenge,
    releaseChallenge,
    answering,
    answerEpisode,
    correctingCount,
    countChallenge,
    countCorrectionError,
    correctCount,
  };
}
