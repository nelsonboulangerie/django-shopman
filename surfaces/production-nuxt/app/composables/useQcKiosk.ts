// Quiosque de QC — read/write da finalização de fornada (ADR-017 §9).
//   - useFetch da projection do quiosque (GET /api/v1/backstage/production/qc/);
//   - SSE primeiro (ADR-016, WP-F15): o canal da Produção avisa o lote que a
//     Produção abriu ou outra tela fechou, e a tela refaz o GET canônico; o poll
//     de 30 s fica de reserva, só enquanto o canal não está aberto;
//   - finish com partição pela ordem do dia, quick-finish para fornada fora
//     do plano. Shortage estruturado sobe para o modal, como no KDS.
import type {
  ProductionQCResponse,
  ProductionShortageError,
  QCKioskProjection,
} from "~/types/production";
import type { QcPartitionGroup } from "~/presentation/qc";
import {
  correctProductionQuality,
  finishProductionWorkOrder,
  quickFinishProduction,
  reviewProductionQuality,
  reviewProductionQualityBatch,
} from "~/generated/productionContract";
import { qualityGate } from "~/presentation/qualityGate";
import { parseShortage } from "~/presentation/production";
import { newProductionMutationKey } from "~/utils/mutationKey";
import {
  useProductionMutationGuard,
  type ProductionMutationBlock,
  type ProductionMutationMetadata,
} from "~/composables/useProductionMutationGuard";
import { useProductionDay } from "~/composables/useProductionDay";
import { useProductionLive } from "~/composables/useProductionLive";

export interface QcActResult {
  ok: boolean;
  shortage?: ProductionShortageError;
  /** O servidor recusou o pedido em si (400): a resposta dada antes pode ter vencido. */
  invalid?: boolean;
  blocked?: ProductionMutationBlock;
}

/** `gestureOpen`: a pessoa está com um lote na tela, que não troca de dia até ela terminar (#6385). */
export function useQcKiosk(initialDate = "", gestureOpen: Ref<boolean> = ref(false)) {
  // "" = hoje (default do backend). Outra data serve à fornada esquecida de
  // ontem — a finalização aceita qualquer dia com lote em produção.
  const selectedDate = ref(initialDate);
  // O dia que veio na leitura, e que vai em toda releitura: em "hoje", quem decidia o dia era a
  // hora de cada leitura, e o gesto aberto antes da meia-noite perdia a confirmação dada depois.
  const shownDate = ref("");
  // O dia mostrado acabou e não há lote na mão: a tela em "hoje" passa ao dia novo (WP-F19).
  const { todayISO } = useProductionDay();
  const dayOver = computed(
    () => !selectedDate.value && !gestureOpen.value && shownDate.value !== "" && shownDate.value !== todayISO.value,
  );

  const { data, pending, error, refresh } = useFetch<ProductionQCResponse>(
    "/api/v1/backstage/production/qc/",
    {
      key: "production-qc",
      server: true,
      query: computed(() => {
        const date = selectedDate.value || (dayOver.value ? "" : shownDate.value);
        return date ? { date } : {};
      }),
      watch: false, // guardar o dia que a leitura trouxe não é motivo para ler de novo
      onResponseError: operatorSessionOnError,
    },
  );

  // Dado velho visível > painel em branco: o `useFetch` zera o dado quando a releitura
  // falha (medido na pilha real com o Django parado, WP-F15), então o quiosque guarda a
  // última leitura boa do dia que mostra, e a tela avisa que ela é velha. Trocar de dia
  // a descarta. Sem nenhuma leitura boa, a tela mostra o erro com "Tentar de novo".
  const lastGood = shallowRef<QCKioskProjection | null>(null);
  watch(
    () => data.value?.qc ?? null,
    (next) => {
      if (!next) return;
      lastGood.value = next;
      // Lendo ainda, o que há é a leitura da outra tela, que pode ser de outro dia.
      if (!pending.value) shownDate.value = next.selected_date;
    },
    { immediate: true },
  );
  watch(selectedDate, () => {
    lastGood.value = null;
    shownDate.value = "";
    void refresh();
  });
  watch(dayOver, (over) => {
    if (over) void refresh();
  });
  const kiosk = computed(() => data.value?.qc ?? lastGood.value);
  const mutationGuard = useProductionMutationGuard(kiosk, refresh);

  const { realtime, fallbackPollMs } = useProductionLive(refresh, () => 30_000);

  const submitting = ref(false);
  // Como na Produção: a recusa guarda a chave, e outra contagem é outra tentativa, com
  // chave nova. No lote avulso, com a velha, o servidor recusava o número revisado.
  const attempts = new Map<string, { id: string; intent: string }>();

  async function post(
    attemptRef: string,
    request: (
      idempotencyKey: string,
      metadata: ProductionMutationMetadata,
    ) => Promise<unknown>,
    fallbackError = "Não deu para finalizar o lote. Tente de novo.",
    intent = "",
  ): Promise<QcActResult> {
    if (submitting.value) return { ok: false };
    const previous = attempts.get(attemptRef);
    const revised = previous !== undefined && previous.intent !== intent;
    // A ação que a tela leu já é da tentativa recusada: a revisada precisa de outra leitura.
    if (revised) await refresh();
    const authorization = mutationGuard.authorizeMutation(attemptRef);
    if (!authorization.ok) return { ok: false, blocked: authorization.blocked };
    submitting.value = true;
    const attempt = previous && !revised ? previous.id : newProductionMutationKey();
    attempts.set(attemptRef, { id: attempt, intent });
    try {
      await request(attempt, authorization.metadata);
      await refresh();
      attempts.delete(attemptRef);
      return { ok: true };
    } catch (err) {
      const shortage = parseShortage(httpError(err).data);
      if (shortage) return { ok: false, shortage };
      if (mutationGuard.handleMutationError(err)) return { ok: false };
      useSonner.error(httpErrorMessage(err, fallbackError));
      // Conflito de estado (lote finalizado/cancelado em outra tela): o painel
      // está mentindo — atualiza na hora em vez de esperar o poll de 30s.
      if (httpErrorCode(err) === "conflict") await refresh();
      return { ok: false, invalid: httpError(err).status === 400 };
    } finally {
      submitting.value = false;
    }
  }

  const finish = (
    pk: number,
    rev: number,
    quantity: string,
    partition: QcPartitionGroup[],
    force = false,
    reason = "",
    yieldDeviationConfirmed = false,
    yieldDeviationReason = "",
    overrideProof = "",
    // A confirmação do lote curto (decisão 1 do dono, 23/11/2026): a prova que a
    // recusa de encomenda devolveu, na MESMA tentativa (mesma chave).
    shortLotProof = "",
    // "É outra massa": a prova da pergunta, também na mesma tentativa.
    anotherDoughProof = "",
  ) =>
    post(`finish:${pk}`, (idempotencyKey, metadata) =>
      finishProductionWorkOrder(pk, {
        quantity,
        partition,
        force,
        expected_rev:
          kiosk.value?.actions.find((action) => action.ref === `finish:${pk}`)
            ?.expected_rev ?? rev,
        yield_deviation_confirmed: yieldDeviationConfirmed,
        yield_deviation_reason: yieldDeviationReason.trim(),
        ...metadata,
        idempotency_key: idempotencyKey,
        ...(force ? { reason: reason.trim() } : {}),
        ...(force && overrideProof ? { override_proof: overrideProof } : {}),
        ...(shortLotProof ? { short_lot_proof: shortLotProof } : {}),
        ...(anotherDoughProof ? { material_shortage_proof: anotherDoughProof } : {}),
      }),
    );

  // Fornada avulsa: plan + finish num passo, mesma partição. Sem
  // position_id — o backend resolve a posição padrão.
  const quickFinish = (
    recipeId: number,
    quantity: string,
    partition: QcPartitionGroup[],
    force = false,
    reason = "",
    overrideProof = "",
    shortLotProof = "",
    anotherDoughProof = "",
  ) =>
    post(`quick_finish:${recipeId}`, (idempotencyKey, metadata) =>
      quickFinishProduction({
        recipe_id: recipeId,
        quantity,
        partition,
        force,
        ...metadata,
        idempotency_key: idempotencyKey,
        ...(force ? { reason: reason.trim() } : {}),
        ...(force && overrideProof ? { override_proof: overrideProof } : {}),
        ...(shortLotProof ? { short_lot_proof: shortLotProof } : {}),
        ...(anotherDoughProof ? { material_shortage_proof: anotherDoughProof } : {}),
      }),
      undefined,
      JSON.stringify([quantity, partition]),
    );

  const correctQuality = (
    pk: number,
    rev: number,
    partition: QcPartitionGroup[],
    reason: string,
  ): Promise<QcActResult> => {
    const auditReason = reason.trim();
    if (!auditReason) {
      useSonner.error("Informe o motivo da correção.");
      return Promise.resolve({ ok: false });
    }
    return post(
      `correct_qc:${pk}`,
      (idempotencyKey, metadata) =>
        correctProductionQuality(pk, {
          partition,
          reason: auditReason,
          expected_rev:
            kiosk.value?.actions.find(
              (action) => action.ref === `correct_qc:${pk}`,
            )?.expected_rev ?? rev,
          ...metadata,
          idempotency_key: idempotencyKey,
        }),
      "Não deu para salvar a correção de qualidade. Tente de novo.",
    );
  };

  const reviewQuality = (pk: number, rev: number): Promise<QcActResult> =>
    post(
      `review_qc:${pk}`,
      (idempotencyKey, metadata) =>
        reviewProductionQuality(pk, {
          expected_rev:
            kiosk.value?.actions.find(
              (action) => action.ref === `review_qc:${pk}`,
            )?.expected_rev ?? rev,
          ...metadata,
          idempotency_key: idempotencyKey,
        }),
      "Não deu para confirmar a qualidade. Tente de novo.",
    );

  // Qualidade em lote (P19): os lotes sem exceção num ato só, tudo ou nada.
  // O conjunto enviado é o mesmo que a projeção assinou (pk@rev de cada lote
  // limpo); se um lote mudou, o servidor recusa tudo e a tela se atualiza.
  const reviewQualityBatch = (): Promise<QcActResult> => {
    const current = kiosk.value;
    const action = current?.actions.find(
      (candidate) => candidate.kind === "review_qc_batch",
    );
    if (!current || !action) return Promise.resolve({ ok: false });
    const items = qualityGate(current.orders).clean.map((order) => ({
      work_order_id: order.pk,
      expected_rev: order.rev,
    }));
    return post(
      action.ref,
      (idempotencyKey, metadata) =>
        reviewProductionQualityBatch({
          target_date: current.selected_date,
          items,
          ...metadata,
          idempotency_key: idempotencyKey,
        }),
      "Não deu para confirmar os lotes. Nada foi confirmado; tente de novo.",
    );
  };

  return {
    kiosk,
    selectedDate,
    pending,
    error,
    refresh,
    realtime,
    fallbackPollMs,
    submitting,
    finish,
    quickFinish,
    reviewQuality,
    reviewQualityBatch,
    correctQuality,
  };
}
