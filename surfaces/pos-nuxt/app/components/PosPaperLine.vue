<script setup lang="ts">
// A LINHA DO PAPEL de uma via, onde a pessoa está (#5638, #5644): a tela do pedido e a
// venda em Últimas vendas. A frase e o tom vêm de `presentation/saleResult.ts`
// (`paperSentNotice`/`paperFailedNotice`); aqui só o desenho, um só. Sem confirmação ou
// não saiu, o gesto mora na linha: Imprimir de novo (e a segunda saída, quando há).
import { PAPER_REPRINT_LABEL, type DanfePaperTone } from "~/presentation/saleResult";

defineProps<{
  line: { text: string; tone: DanfePaperTone };
  busy?: boolean;
  /** A segunda saída da falha (a nota na tela, para quem tem acesso). */
  also?: { label: string; onClick: () => void } | null;
}>();
const emit = defineEmits<{ reprint: [] }>();
</script>

<template>
  <div
    class="flex flex-wrap items-center gap-2 text-sm"
    :class="line.tone === 'failed' ? 'text-destructive' : line.tone === 'check' ? 'text-warning' : 'text-muted-foreground'"
    :role="line.tone === 'failed' ? 'alert' : 'status'"
  >
    <Icon
      :name="line.tone === 'failed' ? 'lucide:circle-alert' : line.tone === 'check' ? 'lucide:triangle-alert' : 'lucide:printer'"
      class="size-4"
    />
    <span>{{ line.text }}</span>
    <template v-if="line.tone === 'failed' || line.tone === 'check'">
      <NuxtButton color="neutral" variant="outline" size="md" :disabled="busy" @click="emit('reprint')">
        {{ PAPER_REPRINT_LABEL }}
      </NuxtButton>
      <NuxtButton v-if="line.tone === 'failed' && also" color="neutral" variant="ghost" size="md" @click="also.onClick()">
        {{ also.label }}
      </NuxtButton>
    </template>
  </div>
</template>
