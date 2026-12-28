<script setup lang="ts">
// Antes de gravar um custo que parece errado, a pessoa confere (decisão do dono, 28/12/2026).
// Quem decide o que perguntar é o servidor; aqui só se mostra e se responde. Nada bloqueia.
import type { ReceiptCostQuestion } from "~/types/purchase";

const props = defineProps<{
  questions: ReceiptCostQuestion[];
  pending: boolean;
  /** A correção é dizer quantas vêm na embalagem (item contado em unidade). */
  asksPackage?: boolean;
}>();
const emit = defineEmits<{ fix: [question: ReceiptCostQuestion]; confirm: []; close: [] }>();

const open = computed({
  get: () => props.questions.length > 0,
  set: (value) => {
    if (!value) emit("close");
  },
});
// Sozinha na tela, a pergunta do preço diz o gesto exato, como na prévia que o dono viu.
const onlyAbovePrice = computed(() => props.questions.length === 1 && props.questions[0]?.kind === "above_price");
const fixLabel = computed(() => (onlyAbovePrice.value && props.asksPackage ? "Dizer quantas vêm na caixa" : "Corrigir"));
const confirmLabel = computed(() => (onlyAbovePrice.value ? "O custo é esse mesmo" : "Está certo, confirmar entrada"));
const TITLES: Record<ReceiptCostQuestion["kind"], string> = {
  above_price: "Custa mais do que se cobra",
  first_manual: "Primeira compra sem nota",
};
</script>

<template>
  <NuxtModal v-model:open="open" title="O custo está certo?" description="A entrada ainda não foi gravada.">
    <template #body>
      <ul class="space-y-3" data-cost-questions>
        <li v-for="question in questions" :key="question.lineId" :data-cost-question="question.lineId">
          <NuxtCard variant="soft">
            <p class="text-sm font-semibold">{{ question.name }}</p>
            <p class="text-xs text-muted">{{ TITLES[question.kind] }}</p>
            <p class="mt-1 text-sm tabular-nums">{{ question.message }}</p>
            <NuxtButton
              class="mt-2"
              :label="fixLabel"
              color="neutral"
              variant="outline"
              data-cost-fix
              @click="emit('fix', question)"
            />
          </NuxtCard>
        </li>
      </ul>
    </template>
    <template #footer>
      <div class="flex w-full justify-end gap-2">
        <NuxtButton label="Voltar" color="neutral" variant="outline" @click="emit('close')" />
        <NuxtButton
          icon="i-lucide-check"
          :label="confirmLabel"
          :loading="pending"
          data-cost-confirm
          @click="emit('confirm')"
        />
      </div>
    </template>
  </NuxtModal>
</template>
