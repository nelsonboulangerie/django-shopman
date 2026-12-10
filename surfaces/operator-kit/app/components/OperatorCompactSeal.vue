<script setup lang="ts">
// O selo da linha do chão (modelo de navegação, 31/10/2026): o app (pequeno) e o lugar
// (grande), com o chip da conexão no canto do ícone.
//
// São DOIS alvos, e o chip é o primeiro (issue #2664, 10/12/2026): o ícone com o chip
// abre o estado da conexão em português, sem jargão, e diz o que ele muda para quem
// opera; quando está ruim, diz o que fazer (O2). O texto com o ▾ abre o trocador (seções
// deste app, outros apps, a Central, quem opera). No app sem trocador (a Central, cujo
// shell é `home`: trocar de app não passa por ela, é ela), o texto abre a gaveta, a mesma
// que o ☰ abria antes de a linha do chão tomar o cabeçalho do celular: Início, Bloquear,
// os Avisos e o menu de quem opera. Sem texto (nada a trocar no selo), o painel do estado
// traz o caminho para o trocador, para o ícone não virar um botão sem saída.
//
// Cada estado tem forma e glifo próprios; o estado completo vive no painel do chip e no
// nome acessível do botão. `tone` ausente = sem chip (tela sem leitura viva) e o selo
// inteiro é o botão do trocador, como antes.
import { computed, ref } from "vue";

import { OPERATOR_APPS } from "../../appIdentity";

const props = withDefaults(defineProps<{
  tone?: "live" | "calm" | "late" | "off";
  time?: string;
  place?: string;
  /** O nome do app grande, numa linha, com o ▾, e sem lugar (a tela tem um lugar só, que a
   *  página diz no próprio título; a Central, dono, 04/11/2026). Ignora `place`. */
  appAsTitle?: boolean;
  /**
   * A cadência que o app escreve para o tom calmo ("Lê ao abrir e em Atualizar", no
   * Compras; "Atualiza sozinho a cada 30 s", no Catálogo). Sem ela, o kit diz "Atualiza
   * de tempos em tempos"; com ela, o painel não inventa uma cadência que a tela não tem.
   */
  connLabel?: string;
}>(), { time: "", place: "", appAsTitle: false, connLabel: "" });

const config = useRuntimeConfig().public as {
  operatorPwa?: { identity?: { label: string; icon: string; iconSrc?: string; color: string } };
};
const identity = config.operatorPwa?.identity;
const switcherEnabled = useState<boolean>("suite-switcher-enabled", () => false);
const switcherOpen = useState<boolean>("suite-switcher-open", () => false);
const drawerOpen = useState<boolean>("suite-drawer-open", () => false);
const connOpen = ref(false);
const expanded = computed(() => (switcherEnabled.value ? switcherOpen.value : drawerOpen.value));
function onClick() {
  if (switcherEnabled.value) switcherOpen.value = true;
  else drawerOpen.value = true;
}
/** O caminho para o trocador quando o selo é só o ícone (o painel o oferece). */
function openNav() {
  connOpen.value = false;
  onClick();
}

// O estado da conexão dito para quem opera: o que muda na tela e, quando está ruim, o
// que fazer. A copy segue `docs/reference/omotenashi-copy.md`: primeiro inequívoca,
// depois curta, e nada de jargão (D7). "Dispositivo" é o objeto que o operador segura.
const STATE = {
  live: {
    icon: "i-lucide-check",
    cls: "bg-success text-inverted",
    word: "Ao vivo",
    detail: "As mudanças aparecem na tela na hora, sem você atualizar.",
    action: "",
  },
  calm: {
    icon: "i-lucide-refresh-cw",
    cls: "bg-elevated text-highlighted ring-1 ring-(--ui-border-accented)",
    word: "Atualiza de tempos em tempos",
    detail: "A tela mostra a última leitura. Mudanças novas podem demorar a aparecer.",
    action: "",
  },
  late: {
    icon: "i-lucide-clock",
    cls: "bg-warning text-inverted",
    word: "Leitura atrasada",
    detail: "O que está na tela pode ter mudado. A tela tenta atualizar sozinha.",
    action: "Se a leitura não voltar, confira a rede do dispositivo.",
  },
  off: {
    icon: "i-lucide-x",
    cls: "bg-error text-inverted",
    word: "Sem conexão",
    detail: "A tela não recebe mudanças.",
    action: "Confira a rede do dispositivo. A tela volta sozinha quando a conexão voltar.",
  },
} as const;
const state = computed(() => (props.tone ? STATE[props.tone] : null));
const hasText = computed(() => Boolean(props.place || props.appAsTitle));
const connWord = computed(() => {
  if (!state.value) return "";
  if (props.tone === "calm" && props.connLabel.trim()) return props.connLabel.trim();
  return state.value.word;
});
const connDetail = computed(() => {
  if (!state.value) return "";
  return props.time ? `${state.value.detail} Última leitura às ${props.time}.` : state.value.detail;
});
const appLabel = computed(() => {
  const app = Object.values(OPERATOR_APPS).find((candidate) => candidate.label === identity?.label);
  return app?.shortLabel || identity?.label || "Aplicativo";
});
const where = computed(() => (props.place && !props.appAsTitle ? `${appLabel.value}, ${props.place}` : appLabel.value));
const opens = computed(() => (switcherEnabled.value ? "trocar de seção ou de app" : "abrir o menu"));
const spokenNav = computed(() => `${where.value}: ${opens.value}.`);
const spokenConn = computed(() =>
  state.value
    ? `Conexão: ${connWord.value}${props.time ? `, última leitura ${props.time}` : ""}. Abre o estado da conexão.`
    : "",
);
const iconName = computed(() => {
  const icon = identity?.icon || "layout-grid";
  return icon.includes(":") ? icon : `lucide:${icon}`;
});
</script>

<template>
  <div
    class="relative flex min-w-0 items-center"
    :class="hasText ? 'flex-1' : 'shrink-0'"
    :data-conn="tone"
  >
    <NuxtPopover v-if="state" v-model:open="connOpen" :content="{ side: 'bottom', align: 'start' }">
      <NuxtButton
        color="neutral"
        variant="ghost"
        square
        class="size-11 shrink-0 justify-center p-0"
        :aria-label="spokenConn"
        :title="spokenConn"
        data-conn-chip
      >
        <span class="relative shrink-0">
          <NuxtAvatar
            :src="identity?.iconSrc || undefined"
            :icon="iconName"
            alt=""
            class="size-9"
            :style="{ background: identity?.color || 'var(--ui-primary)' }"
          />
          <span
            aria-hidden="true"
            data-conn-chip-marker
            class="absolute -bottom-0.5 -right-0.5 grid size-4 place-items-center rounded-full ring-2 ring-(--ui-bg)"
            :class="state.cls"
          >
            <NuxtIcon :name="state.icon" class="size-2.5" />
          </span>
        </span>
      </NuxtButton>
      <template #content>
        <div data-conn-state class="flex flex-col gap-1">
          <p class="text-sm font-semibold text-highlighted" data-conn-state-title>{{ connWord }}</p>
          <p class="text-sm text-muted">{{ connDetail }}</p>
          <p v-if="state.action" class="text-sm text-muted" data-conn-state-action>{{ state.action }}</p>
          <!-- Sem texto no selo, o ícone é o único alvo: o painel devolve o caminho do
               trocador, em vez de deixar a pessoa sem saída (O3). -->
          <NuxtButton
            v-if="!hasText"
            size="sm"
            color="neutral"
            variant="soft"
            class="mt-1 justify-center"
            :label="switcherEnabled ? 'Trocar de seção ou de app' : 'Abrir o menu'"
            @click="openNav"
          />
        </div>
      </template>
    </NuxtPopover>
    <NuxtButton
      v-if="hasText || !state"
      color="neutral"
      variant="ghost"
      class="relative min-h-11 min-w-0 gap-2 px-1"
      :class="hasText ? 'flex-1 justify-start' : 'size-11 shrink-0 justify-center p-0'"
      :aria-label="spokenNav"
      :title="spokenNav"
      aria-haspopup="dialog"
      :aria-expanded="expanded"
      data-compact-seal
      @click="onClick"
    >
      <span v-if="!state" class="relative shrink-0">
        <NuxtAvatar
          :src="identity?.iconSrc || undefined"
          :icon="iconName"
          alt=""
          class="size-9"
          :style="{ background: identity?.color || 'var(--ui-primary)' }"
        />
      </span>
      <span v-if="appAsTitle" class="flex min-w-0 items-center gap-0.5 font-semibold text-highlighted" data-compact-app-title>
        <span class="truncate">{{ appLabel }}</span>
        <NuxtIcon name="i-lucide-chevron-down" class="size-3.5 shrink-0 text-muted" />
      </span>
      <span v-else-if="place" class="flex min-w-0 flex-col text-left leading-tight">
        <span class="truncate text-xs text-muted">{{ appLabel }}</span>
        <span class="flex min-w-0 items-center gap-0.5 font-semibold text-highlighted">
          <span class="truncate" data-compact-place>{{ place }}</span>
          <NuxtIcon name="i-lucide-chevron-down" class="size-3.5 shrink-0 text-muted" />
        </span>
      </span>
    </NuxtButton>
  </div>
</template>
