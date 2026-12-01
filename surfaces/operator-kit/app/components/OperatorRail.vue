<script setup lang="ts">
// Rail de operador CANÔNICO — a espinha vertical em `bg-rail` (token próprio do chrome,
// de marca: disciplina de ERP) que TODAS as superfícies de operador adotam. É o portador
// nº1 da familiaridade: mesma peça em POS/Gestor/KDS/Produção e na home. Segura o que é
// COMUM (voltar à Central, capacidade do serviço, operador/travar, tema, e o que o app
// puser em #status); o específico de cada app entra pelos slots (#nav = funções;
// #status = saúde/conexão).
//
// Três estados que o operador escolhe conforme precisa (persistidos por dispositivo via
// `useRailState`): colapsado (só um puxador) · compacto (só ícone) · estendido (ícone +
// rótulo). A nav de SEÇÃO de cada app (abas do Gestor, visões do Produção) NÃO vive aqui —
// fica no topo do conteúdo; o rail concentra só o comum e economiza a horizontal.
import { computed, ref } from "vue";
import { OPERATOR_APPS, operatorAppNamed } from "../../appIdentity";
import { workstationKindIcon } from "../presentation/workstation";
import type { OperatorSession } from "../types/operator";

/** O nome da home sai da identidade canônica, como o nome de qualquer app. */
const HUB_LABEL = OPERATOR_APPS.hub.label;
/** "Voltar à Central": a contração sai do artigo da identidade, não de um literal. */
const HUB_BACK = `Voltar ${operatorAppNamed("hub", "a")}`;

interface OperatorRailIdentity { label: string; icon: string; iconSrc: string }

const props = defineProps<{
  /**
   * Ícone forte do app (DS §6), com ou sem `lucide:`. Recurso para quando o PNG falha.
   * Omitido → vem da identidade canônica do app (`app-identity.json`).
   */
  appIcon?: string;
  /** O ícone REAL do app — o PNG da família PWA. Omitido → vem da identidade canônica. */
  appIconSrc?: string;
  /** Rótulo do app. Omitido → vem da identidade canônica. */
  appLabel?: string;
  /** URL da Central (a home). Omitida na própria home → some o item. */
  hubUrl?: string;
  /** Operador ativo — mostra o item de travar/trocar; emite `lock` ao acionar. */
  operatorName?: string;
}>();

// A identidade do app (rótulo, PNG, ícone de recurso) sai de `app-identity.json` pela
// capability PWA e chega aqui pelo `runtimeConfig`. Cada app escrevia os três à mão no
// próprio `app.vue`, e foi assim que a Cozinha ficou "Cozinha" no rail e "KDS" na
// janela. As props seguem aceitas para o app sem a capability (harness de teste).
const identity = (useRuntimeConfig().public?.operatorPwa as { identity?: OperatorRailIdentity } | undefined)?.identity;
const label = computed(() => props.appLabel || identity?.label || "");
const iconSrc = computed(() => props.appIconSrc || identity?.iconSrc);

const emit = defineEmits<{ lock: [] }>();

// O posto deste dispositivo ("Posto Expedição"), como contexto: lido da antessala que
// o shell já buscou (`useOperatorLock`, chave `operator-session`), sem fetch a mais.
// Dispositivo que não é posto não mostra nada.
const { data: operatorSession } = useNuxtData<OperatorSession>("operator-session");
const workstationContext = computed(() => operatorSession.value?.workstation?.context_label ?? "");
const workstationIcon = computed(() => workstationKindIcon(operatorSession.value?.workstation?.kind ?? ""));

const { state, isCollapsed, isExtended } = useRailState();

// Voltar à Central é ir para OUTRA origem (`central.<zona>`). No app instalado isso
// precisa acontecer na janela dele, não dentro desta — ver `presentation/appLaunch.ts`.
const { attrsFor, hrefFor } = useOperatorAppLink();
// Na suíte, a Central do mesmo hostname (`/central/`), e não o subdomínio dela.
const hubHref = computed(() => hrefFor(props.hubUrl || ""));
const hubLink = computed(() => attrsFor(hubHref.value));

const colorMode = useColorMode();
function toggleTheme() {
  colorMode.preference = colorMode.value === "dark" ? "light" : "dark";
}
const themeLabel = computed(() => (colorMode.value === "dark" ? "Tema claro" : "Tema escuro"));

// Trava de giro (tablets): só aparece em dispositivo de toque com a API; a recusa do
// dispositivo é dita ao operador, nunca fingida como travada.
const orientation = useOrientationLock();
const orientationLabel = computed(() => (orientation.isLocked.value ? "Liberar giro" : "Travar giro"));
const orientationAriaLabel = computed(() => {
  if (!orientation.isLocked.value) return "Travar o giro da tela na orientação atual";
  return orientation.locked.value === "portrait"
    ? "Liberar o giro da tela (travado em retrato)"
    : "Liberar o giro da tela (travado em paisagem)";
});
async function toggleOrientation() {
  const result = await orientation.toggle();
  if (result.ok) useSonner.success(result.message);
  else useSonner.warning(result.message);
}

const appIconName = computed(() => {
  const icon = props.appIcon || identity?.icon || "layout-grid";
  return icon.includes(":") ? icon : `lucide:${icon}`;
});

// Imagem que não carregou (build sem a família, cache velho) cai no Lucide — o rail
// nunca fica com um quadrado vazio no lugar da identidade.
const appIconBroken = ref(false);
const showAppImage = computed(() => Boolean(iconSrc.value) && !appIconBroken.value);
</script>

<template>
  <!-- Colapsado → não renderiza nada (some de verdade); quem traz de volta é o
       RailToggle no cabeçalho do app. Compacto / estendido: -->
  <aside
    v-if="!isCollapsed"
    class="flex shrink-0 flex-col bg-rail py-2 text-rail-foreground print:hidden"
    :class="isExtended ? 'w-52 px-2' : 'w-14 items-center px-1.5'"
    :aria-label="`Barra do app ${label}`"
    :data-rail-state="state"
  >
    <!-- Identidade + volta para a home (padrão Odoo): o ícone forte do app é também o
         atalho pra Central — no hover/foco vira uma seta "voltar". Na própria home
         (sem hubUrl) é identidade pura, sem atalho. -->
    <component
      :is="hubUrl ? 'a' : 'div'"
      :href="hubHref || undefined"
      :target="hubUrl ? hubLink.target : undefined"
      :rel="hubUrl ? hubLink.rel : undefined"
      :aria-label="hubUrl ? HUB_BACK : undefined"
      :title="hubUrl ? HUB_BACK : undefined"
      class="group mb-1 flex items-center gap-2"
      :class="isExtended ? 'w-full' : ''"
    >
      <!-- O PNG da família tem os cantos arredondados e transparentes (PWA_ICONS.md):
           o fundo do quadrado só existe para o Lucide e para a seta do hover, senão
           apareceria como uma moldura clara nos quatro cantos do ícone. -->
      <span
        class="grid size-11 shrink-0 place-items-center overflow-hidden rounded-md transition"
        :class="[
          showAppImage ? '' : 'bg-rail-foreground/15',
          hubUrl ? 'group-hover:bg-rail-foreground/25 group-focus-visible:bg-rail-foreground/25' : '',
        ]"
      >
        <img
          v-if="showAppImage"
          :src="iconSrc"
          class="size-11 rounded-md"
          :class="hubUrl ? 'group-hover:hidden group-focus-visible:hidden' : ''"
          alt=""
          decoding="async"
          @error="appIconBroken = true"
        >
        <Icon
          v-else
          :name="appIconName"
          class="size-5"
          :class="hubUrl ? 'group-hover:hidden group-focus-visible:hidden' : ''"
        />
        <Icon
          v-if="hubUrl"
          name="lucide:arrow-left"
          class="hidden size-5 group-hover:block group-focus-visible:block"
        />
      </span>
      <span v-if="isExtended" class="truncate text-sm font-semibold">
        <template v-if="hubUrl">
          <span class="group-hover:hidden group-focus-visible:hidden">{{ label }}</span>
          <span class="hidden group-hover:inline group-focus-visible:inline">{{ HUB_LABEL }}</span>
        </template>
        <template v-else>{{ label }}</template>
      </span>
    </component>

    <!-- Funções específicas do app (RailItem no slot). -->
    <nav class="flex w-full flex-col gap-0.5" :aria-label="`Funções do app ${label}`">
      <slot name="nav" />
    </nav>

    <!-- Cluster comum, ancorado embaixo. -->
    <div class="mt-auto flex w-full flex-col gap-0.5">
      <slot name="status" />

      <!-- Capacidade do serviço (memória/CPU do contêiner), comum a todo app: só com
           operador identificado, porque quem autoriza a leitura é a sessão. A chave
           remonta a leitura quando o operador troca. -->
      <ClientOnly>
        <OperatorCapacityStatus v-if="operatorName" :key="operatorName" />
      </ClientOnly>

      <!-- Contexto, não ação: o posto onde este dispositivo está vinculado. -->
      <div
        v-if="workstationContext"
        class="flex h-11 items-center rounded-md text-rail-foreground/80"
        :class="isExtended ? 'w-full gap-3 px-2.5' : 'w-11 justify-center'"
        :title="isExtended ? undefined : workstationContext"
        data-rail-workstation
      >
        <Icon :name="workstationIcon" class="size-5 shrink-0" aria-hidden="true" />
        <span v-if="isExtended" class="min-w-0 text-sm leading-tight">{{ workstationContext }}</span>
        <span v-else class="sr-only">{{ workstationContext }}</span>
      </div>

      <RailItem
        v-if="operatorName"
        icon="user-round"
        :label="operatorName"
        :aria-label="`${operatorName}: travar ou trocar`"
        @activate="emit('lock')"
      />

      <ClientOnly>
        <RailItem
          v-if="orientation.available.value"
          :icon="orientation.isLocked.value ? 'lucide:lock-keyhole' : 'lucide:rotate-cw-square'"
          :label="orientationLabel"
          :aria-label="orientationAriaLabel"
          :aria-pressed="orientation.isLocked.value"
          data-orientation-lock
          @activate="toggleOrientation"
        />
        <RailItem
          icon="lucide:moon"
          :label="themeLabel"
          :aria-label="themeLabel"
          @activate="toggleTheme"
        />
        <template #fallback>
          <span class="grid size-11 place-items-center rounded-md text-rail-foreground/80">
            <Icon name="lucide:moon" class="size-5" />
          </span>
        </template>
      </ClientOnly>
    </div>
  </aside>
</template>
