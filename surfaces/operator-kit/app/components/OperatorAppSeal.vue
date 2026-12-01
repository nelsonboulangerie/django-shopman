<script setup lang="ts">
// O selo do app na barra de 56px, onde o rail não existe (celular e tablet em pé):
// identidade e caminho para a Central, como o selo do topo do rail (V6-KIT, T-06).
// Uma peça para o `OperatorPageHeader` e para os cabeçalhos próprios (a venda do PDV, a
// Central). O alvo de toque é de 44px (a régua da casa); o selo desenhado tem 36.
// Na própria Central (sem `operatorHubUrl` para onde voltar, ou `home`), é só identidade.
// No app que adotou o trocador (o shell recebeu `switcherSections`, modelo de navegação
// de 31/10), o selo abre o trocador: seções deste app, outros apps, a Central e quem opera.
import { computed, ref } from "vue";

import { operatorAppNamed } from "../../appIdentity";

const props = withDefaults(defineProps<{
  /** Na Central: o selo é identidade, sem caminho de volta. */
  home?: boolean;
  placement?: "header" | "rail";
}>(), { home: false, placement: "header" });

interface SealIdentity { label: string; icon: string; iconSrc: string; color: string }

const HUB_BACK = `voltar ${operatorAppNamed("hub", "a")}`;

const config = useRuntimeConfig().public as { operatorHubUrl?: string; operatorPwa?: { identity?: SealIdentity } };
const identity = config.operatorPwa?.identity;
const switcherEnabled = useState<boolean>("suite-switcher-enabled", () => false);
const switcherOpen = useState<boolean>("suite-switcher-open", () => false);
const opensSwitcher = computed(() => switcherEnabled.value && !props.home);
const hubUrl = computed(() => (props.home || opensSwitcher.value ? "" : config.operatorHubUrl || ""));
const appColor = identity?.color || "var(--primary)";
const { attrsFor, hrefFor } = useOperatorAppLink();
// Na suíte, a Central do mesmo hostname (`/central/`), e não o subdomínio dela.
const hubHref = computed(() => hrefFor(hubUrl.value));
const hubLink = computed(() => attrsFor(hubHref.value));
const broken = ref(false);
const iconName = computed(() => {
  const icon = identity?.icon || "layout-grid";
  return icon.includes(":") ? icon : `lucide:${icon}`;
});
const ariaLabel = computed(() => {
  const app = identity?.label || "App";
  if (opensSwitcher.value) return `${app}: trocar de seção ou de app`;
  return hubUrl.value ? `${app}: ${HUB_BACK}` : identity?.label || undefined;
});
function onClick() {
  if (opensSwitcher.value) switcherOpen.value = true;
}
</script>

<template>
  <NuxtButton
    :to="hubHref || undefined"
    :target="hubUrl ? hubLink.target : undefined"
    :rel="hubUrl ? hubLink.rel : undefined"
    color="neutral"
    variant="ghost"
    square
    class="group"
    :class="placement === 'header' ? '-mx-1 my-1.5 rail:hidden' : ''"
    :aria-label="ariaLabel"
    :aria-haspopup="opensSwitcher ? 'dialog' : undefined"
    :aria-expanded="opensSwitcher ? switcherOpen : undefined"
    data-page-header-app
    @click="onClick"
  >
    <!-- Com Central para onde voltar, o selo vira a seta de voltar no hover e no foco:
         o caminho fica visível antes do clique, sem texto a mais na barra. -->
    <NuxtAvatar
      :src="identity?.iconSrc && !broken ? identity.iconSrc : undefined"
      :icon="iconName"
      alt=""
      :style="{ background: appColor }"
      :class="hubUrl ? 'group-hover:hidden group-focus-visible:hidden' : undefined"
      @error="broken = true"
    />
    <NuxtAvatar
      v-if="hubUrl"
      icon="i-lucide-arrow-left"
      class="hidden group-hover:inline-flex group-focus-visible:inline-flex"
      aria-hidden="true"
      data-page-header-app-back
    />
  </NuxtButton>
</template>
