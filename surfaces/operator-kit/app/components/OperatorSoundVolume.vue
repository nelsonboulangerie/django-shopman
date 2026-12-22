<script setup lang="ts">
// Volume dos avisos NESTE dispositivo (dono, 22/12, DEV-2026-1559): o mesmo controle ao
// lado do som do KDS e do Gestor, nos Ajustes do PDV e na Central (Avisos neste
// dispositivo). Todos leem e gravam o MESMO valor (`useDeviceVolume`): acertou num app,
// vale nos outros deste computador ou tablet. Ligar e desligar o som da estação é outro
// botão, e continua no servidor.
//
// `inline` mostra o controle aberto (página de ajustes, cartão da Central); sem ele, um
// botão quadrado abre o controle num popover.
withDefaults(defineProps<{ inline?: boolean }>(), { inline: false });
</script>

<template>
  <ClientOnly v-if="inline">
    <OperatorSoundVolumePanel data-sound-volume="inline" />
  </ClientOnly>
  <NuxtPopover v-else :content="{ side: 'bottom', align: 'end' }">
    <NuxtButton
      icon="i-lucide-sliders-horizontal"
      color="neutral"
      variant="outline"
      square
      aria-label="Volume dos avisos neste dispositivo"
      title="Volume dos avisos neste dispositivo"
      data-sound-volume="trigger"
    />
    <template #content>
      <OperatorSoundVolumePanel class="w-72 p-4" data-sound-volume="popover" />
    </template>
  </NuxtPopover>
</template>
