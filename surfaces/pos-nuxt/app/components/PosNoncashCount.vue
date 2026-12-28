<script setup lang="ts">
// O cartão e o Pix conferido no balcão, contados às cegas no fechamento do turno (dono,
// 16/12/2026, #5257). Quem fecha digita o total do relatório de cada maquininha e o
// Pix que o balcão conferiu (venda mista, encomenda, acerto de conta); o esperado não aparece, nem depois.
// Quem confere esperado, contado e diferença é o dono, no Fim do dia.
import { noncashCountError, type NoncashCount } from "~/presentation/cash";

defineProps<{ disabled?: boolean }>();
const count = defineModel<NoncashCount>({ required: true });

const error = computed(() => noncashCountError(count.value));

function setCard(index: number, value: string) {
  const card = [...count.value.card];
  card[index] = value;
  count.value = { ...count.value, card };
}
function addMachine() {
  count.value = { ...count.value, card: [...count.value.card, ""] };
}
</script>

<template>
  <section class="grid gap-3" data-noncash-count>
    <div>
      <h3 class="op-title">Cartão e Pix</h3>
      <p class="op-micro text-muted-foreground">
        Digite o total do relatório de cada maquininha e os Pix que o balcão conferiu: na venda mista, na encomenda e no acerto de conta. O Pix pelo QR da venda já foi confirmado pelo banco. Em branco conta como zero.
      </p>
    </div>
    <NuxtFormField
      v-for="(value, index) in count.card"
      :key="index"
      :label="count.card.length > 1 ? `Maquininha ${index + 1}` : 'Maquininha'"
    >
      <NuxtInput
        :model-value="value"
        size="xl"
        class="w-full"
        inputmode="decimal"
        placeholder="0,00"
        :disabled="disabled"
        :ui="{ base: 'text-right tabular-nums' }"
        :aria-label="`Total do relatório da maquininha ${index + 1}`"
        data-noncash-card
        @update:model-value="setCard(index, String($event ?? ''))"
      />
    </NuxtFormField>
    <NuxtButton
      class="justify-self-start"
      color="neutral"
      variant="ghost"
      icon="i-lucide-plus"
      label="Outra maquininha"
      :disabled="disabled"
      data-noncash-add-machine
      @click="addMachine"
    />
    <NuxtFormField label="Pix conferido no balcão">
      <NuxtInput
        :model-value="count.pix"
        size="xl"
        class="w-full"
        inputmode="decimal"
        placeholder="0,00"
        :disabled="disabled"
        :ui="{ base: 'text-right tabular-nums' }"
        aria-label="Total dos Pix conferidos no balcão"
        data-noncash-pix
        @update:model-value="count = { ...count, pix: String($event ?? '') }"
      />
    </NuxtFormField>
    <p v-if="error" class="op-micro text-error" role="alert" data-noncash-error>{{ error }}</p>
  </section>
</template>
