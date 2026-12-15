// Weighing read-side (per-prep tickets). Backs the "Por preparo" mode of the
// Preparação page and the blind-label print run: each ticket is one prep with
// its ingredients already scaled by the day's planned coefficient, plus the
// day's blind code (the only identity that goes on paper).
import type { Ref } from "vue";
import type {
  WeighingResponse,
  WeighingTicketProjection,
} from "~/types/production";
import { newProductionMutationKey } from "~/utils/mutationKey";
import { weighingRows } from "~/presentation/weighing";

export async function allocateColdWeighingProjection(
  current: WeighingResponse["weighing"] | null,
  allocationAttempts: Set<string>,
): Promise<WeighingResponse | null> {
  if (!current || current.codes_ready !== false) return null;
  const action = current.actions?.find(
    (candidate) => candidate.kind === "allocate_blind_codes" && candidate.enabled,
  );
  const attemptRef = current.source_revision;
  if (!action?.proof || !attemptRef || allocationAttempts.has(attemptRef)) return null;
  allocationAttempts.add(attemptRef);
  try {
    return await $fetch<WeighingResponse>(action.href, {
      method: "POST",
      body: {
        selected_date: current.selected_date,
        position: current.selected_position_ref,
        base_recipe: current.selected_base_recipe,
        idempotency_key: newProductionMutationKey(),
        projection_generated_at: current.generated_at,
        source_revision: current.source_revision,
        fresh_until: current.fresh_until,
        contract_version: current.contract_version,
        action_ref: action.ref,
        action_proof: action.proof,
      },
    });
  } catch (error) {
    // O servidor respondeu (recusou a autorização): não repetimos a mesma; o poll traz
    // uma revisão nova. A falha antes de chegar a ele (rede) libera a próxima volta do
    // poll para tentar de novo, senão a Produção ficava sem códigos (K2, #3918).
    if (!(error as { response?: unknown } | null)?.response) allocationAttempts.delete(attemptRef);
    return null;
  }
}

export function useWeighing(selectedDate: Ref<string>) {
  const { data, pending, error, refresh } = useFetch<WeighingResponse>(
    "/api/v1/backstage/production/weighing/",
    {
      key: "production-weighing",
      server: true,
      query: computed(() => ({ date: selectedDate.value })),
      onResponseError: operatorSessionOnError,
    },
  );

  // Dado velho visível > preparos vazios (#3671): a pesagem guarda a última leitura boa
  // do dia que a tela mostra (o `useFetch` zera o dado quando a releitura falha). Trocar de
  // dia a descarta, e a leitura de outro dia nunca é a exibida.
  const fresh = computed(() => {
    const current = data.value?.weighing ?? null;
    return current && current.selected_date === selectedDate.value ? current : null;
  });
  const lastGood = shallowRef<WeighingResponse["weighing"] | null>(null);
  watch(
    fresh,
    (next) => {
      if (next) lastGood.value = next;
    },
    { immediate: true },
  );
  watch(selectedDate, () => {
    lastGood.value = null;
  });
  const projection = computed(() => fresh.value ?? lastGood.value);
  const tickets = computed<WeighingTicketProjection[]>(
    () => projection.value?.tickets ?? [],
  );
  const dateDisplay = computed(
    () => projection.value?.selected_date_display ?? "",
  );

  // GET nunca aloca códigos. Uma projeção fria oferece um comando explícito;
  // cada revisão o dispara no máximo uma vez e substitui o dado local pela
  // resposta já pronta do POST, sem ciclo GET→POST→GET.
  const allocationAttempts = new Set<string>();
  // A alocação lê só a leitura que chegou, nunca a guardada: a guarda fria não realoca.
  watch(
    () => data.value?.weighing ?? null,
    async (current) => {
      if (!import.meta.client) return;
      const ready = await allocateColdWeighingProjection(current, allocationAttempts);
      if (ready) data.value = ready;
    },
    { immediate: true },
  );

  useAdaptivePoll(refresh, () => 60_000);

  // As linhas da balança vêm prontas do servidor; a tela e a etiqueta usam as
  // mesmas (P1-26).
  const rowsFor = (ticket: WeighingTicketProjection) => weighingRows(ticket);

  return {
    projection,
    tickets,
    dateDisplay,
    pending,
    error,
    refresh,
    rowsFor,
  };
}
