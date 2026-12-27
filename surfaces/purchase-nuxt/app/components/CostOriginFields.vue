<script setup lang="ts">
// De onde veio o preço e de quando ele é (#5972): os dois campos que acompanham todo
// custo lançado à mão. Nascem vazios de propósito: data ou origem preenchida sozinha
// é palpite, e o que se quer aqui é o fato.
import type { CostOriginDraft, CostOriginKind } from "~/types/purchase";
import { COST_ORIGIN_OPTIONS } from "~/presentation/purchase";
import { todayIso } from "../../../operator-kit/app/presentation/dates";
import UiDateField from "../../../operator-kit/app/components/UiDateField.vue";

const origin = defineModel<CostOriginDraft>({ required: true });
</script>

<template>
  <div class="flex flex-wrap items-end gap-2" data-cost-origin>
    <NuxtFormField label="De onde veio o preço" required class="min-w-40 flex-1">
      <NuxtSelect
        :model-value="origin.kind || undefined"
        :items="COST_ORIGIN_OPTIONS"
        value-key="value"
        placeholder="Escolher"
        size="xl"
        aria-label="De onde veio o preço"
        class="w-full"
        data-cost-origin-kind
        @update:model-value="(value: unknown) => (origin = { ...origin, kind: value as CostOriginKind })"
      />
    </NuxtFormField>
    <NuxtFormField label="Data do preço" required class="min-w-48 flex-1">
      <UiDateField :model-value="origin.date" :max="todayIso()" label="Data do preço" class="w-full" :ui="{ segment: 'min-h-8 not-data-[segment=literal]:min-w-8 -my-1 content-center' }" data-cost-origin-date @update:model-value="(date: string) => (origin = { ...origin, date })" />
    </NuxtFormField>
  </div>
</template>
