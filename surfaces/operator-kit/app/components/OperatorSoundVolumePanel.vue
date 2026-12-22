<script setup lang="ts">
// O miolo do volume dos avisos deste dispositivo (`OperatorSoundVolume`): a régua, o
// número e "Testar som". "Testar som" toca o aviso da casa no volume escolhido; o toque
// é o gesto que o navegador pede para liberar o som.
import { DEVICE_VOLUME_MIN } from "../utils/deviceVolume";

const { volume, setVolume } = useDeviceVolume();
const percent = computed(() => Math.round(volume.value * 100));
const model = computed({
  get: () => percent.value,
  set: (value: number | undefined) => {
    if (typeof value === "number") setVolume(value / 100);
  },
});
const { activateSound } = useAlertSound("operator_volume_test");
const testing = ref(false);
async function test() {
  testing.value = true;
  try {
    await activateSound();
  } finally {
    testing.value = false;
  }
}
const MIN_PERCENT = Math.round(DEVICE_VOLUME_MIN * 100);
</script>

<template>
  <div class="grid gap-3" data-sound-volume-panel>
    <div class="flex items-baseline justify-between gap-3">
      <p id="sound-volume-label" class="op-label">Volume dos avisos</p>
      <span class="op-body font-semibold tabular-nums" data-sound-volume-value>{{ percent }}%</span>
    </div>
    <NuxtSlider
      v-model="model"
      :min="MIN_PERCENT"
      :max="100"
      :step="10"
      aria-labelledby="sound-volume-label"
      data-sound-volume-slider
    />
    <p class="text-sm text-muted-foreground">Vale para todos os apps deste dispositivo.</p>
    <NuxtButton
      icon="i-lucide-play"
      label="Testar som"
      color="neutral"
      variant="outline"
      class="justify-self-start"
      :loading="testing"
      data-sound-volume-test
      @click="test"
    />
  </div>
</template>
