<script setup lang="ts">
// Ligar a trava da gaveta: um passo, conduzido pela tela (DEV-2026-1483).
// O operador fecha a gaveta e toca uma vez; o sistema abre, mede e grava.
import type { DrawerCalibrationState } from "~/composables/useDrawerCalibration";

const props = defineProps<{ open: boolean; state: DrawerCalibrationState; message: string }>();
const emit = defineEmits<{ "update:open": [boolean]; measure: [] }>();

const label = computed(() =>
  props.state === "armed" ? "Pronto" : props.state === "failed" ? "Tentar de novo" : "Medir a gaveta",
);

function primary() {
  if (props.state === "armed") emit("update:open", false);
  else emit("measure");
}
</script>

<template>
  <UiDialog :open="open" @update:open="(value) => emit('update:open', value)">
    <UiDialogContent class="sm:max-w-sm" data-drawer-calibration>
      <UiDialogHeader>
        <UiDialogTitle>Ligar a trava da gaveta</UiDialogTitle>
        <UiDialogDescription>
          Feche a gaveta e toque em Medir a gaveta. Ela abre sozinha uma vez, e a abertura fica registrada no caixa.
        </UiDialogDescription>
      </UiDialogHeader>
      <p v-if="state === 'measuring'" class="flex items-center gap-2 text-sm text-muted-foreground" role="status" aria-live="polite">
        <Icon name="lucide:loader-circle" class="size-4 animate-spin" />
        Medindo a gaveta
      </p>
      <p
        v-else-if="message"
        class="text-sm"
        :class="state === 'failed' ? 'text-error' : 'text-success'"
        role="status"
        aria-live="polite"
        data-drawer-calibration-message
      >
        {{ message }}
      </p>
      <NuxtButton
        class="justify-center"
        :label="label"
        :loading="state === 'measuring'"
        :disabled="state === 'measuring'"
        data-drawer-calibration-action
        @click="primary"
      />
    </UiDialogContent>
  </UiDialog>
</template>
