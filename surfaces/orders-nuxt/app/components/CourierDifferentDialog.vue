<script setup lang="ts">
// "Voltou diferente" (prévia aprovada pelo dono em 28/12/2026): por pedido pago na
// porta, como foi de fato. Com sacola de volta, o servidor pede o PIN do gerente e a
// página abre o `OperatorManagerAuth` de sempre.
import type { OperatorOrderProjection } from "~/types/orders";
import { splitRef } from "~/presentation/board";
import {
  NOT_RECEIVED_REASONS, agreedAnswer, differentBody, handLines, isAnswered, methodOptions, modeOptions,
  type StopAnswer,
} from "~/presentation/courierBack";
import { formatBRL } from "../../../operator-kit/app/utils/money";

const props = defineProps<{
  open: boolean;
  order: Pick<OperatorOrderProjection, "courier_return_stops" | "courier_return_machine"> | null;
  busy?: boolean;
}>();
const emit = defineEmits<{ confirm: [body: Record<string, unknown>]; close: [] }>();

const answers = ref<Record<string, StopAnswer>>({});
const stops = computed(() => props.order?.courier_return_stops ?? []);
watch(
  () => props.open,
  (open) => {
    if (open) answers.value = Object.fromEntries(stops.value.map((stop) => [stop.ref, agreedAnswer()]));
  },
  { immediate: true },
);
const complete = computed(() => stops.value.every((stop) => isAnswered(answers.value[stop.ref] ?? agreedAnswer())));
const lines = computed(() => handLines(stops.value, answers.value, props.order?.courier_return_machine ?? ""));

function answer(ref_: string, change: Partial<StopAnswer>) {
  answers.value = { ...answers.value, [ref_]: { ...(change.mode ? agreedAnswer() : answers.value[ref_]!), ...change } };
}
</script>

<template>
  <NuxtModal
    :open="open"
    title="Entregador voltou"
    data-courier-different-dialog
    @update:open="(v: boolean) => { if (!v) emit('close'); }"
  >
    <template #body>
      <div class="flex flex-col gap-5">
        <section v-for="stop in stops" :key="stop.ref" class="flex flex-col gap-3" :data-different-stop="stop.ref">
          <p class="text-sm font-medium">
            {{ ["Pedido " + splitRef(stop.ref).code, stop.name, formatBRL(stop.amount_q)].filter(Boolean).join(" · ") }}
          </p>
          <NuxtRadioGroup
            :model-value="answers[stop.ref]?.mode"
            :items="modeOptions(stop)"
            variant="card"
            data-different-mode
            @update:model-value="(mode: unknown) => answer(stop.ref, { mode: mode as StopAnswer['mode'] })"
          />
          <NuxtFormField v-if="answers[stop.ref]?.mode === 'other'" label="Como pagou?">
            <NuxtRadioGroup
              :model-value="answers[stop.ref]?.method"
              :items="methodOptions(stop)"
              variant="card"
              data-different-method
              @update:model-value="(method: unknown) => answer(stop.ref, { method: String(method) })"
            />
          </NuxtFormField>
          <NuxtFormField v-if="answers[stop.ref]?.mode === 'not_received'" label="Por quê?">
            <NuxtRadioGroup
              :model-value="answers[stop.ref]?.why"
              :items="NOT_RECEIVED_REASONS"
              variant="card"
              data-different-why
              @update:model-value="(why: unknown) => answer(stop.ref, { why: String(why) })"
            />
          </NuxtFormField>
        </section>
        <NuxtAlert v-if="complete" color="info" variant="subtle" icon="i-lucide-list-checks" title="Deve estar com você">
          <template #description>
            <ul class="list-inside list-disc text-sm" data-different-lines>
              <li v-for="line in lines" :key="line">{{ line }}</li>
            </ul>
          </template>
        </NuxtAlert>
      </div>
    </template>
    <template #footer>
      <NuxtButton label="Voltar" color="neutral" variant="outline" @click="emit('close')" />
      <NuxtButton
        label="Conferido"
        color="primary"
        :disabled="busy || !complete"
        :loading="busy"
        data-different-confirm
        @click="emit('confirm', differentBody(answers))"
      />
    </template>
  </NuxtModal>
</template>
