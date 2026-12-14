<script setup lang="ts">
// A página `/` da Central: os apps em grade, "Hoje" e o rodapé. A casca (portões de sessão,
// barra lateral, cabeçalho, painéis) é do `app.vue`, que lê a projection UMA vez e a entrega
// aqui. A Central tem página (e não só `app.vue`) para rodar com o vue-router, como os
// outros apps: sem `app/pages/` o Nuxt usa um roteador reduzido, cujo link interno da barra
// lateral ("Início") hidrata diferente do que o servidor desenhou (#2473).
import { appIconCountChipProps } from "../../../operator-kit/app/presentation/countChip";
import {
  hubIsEmpty,
  tileAriaLabel,
  tileAttentionCount,
  tileIcon,
  tileIconStyle,
  tileIconUrl,
  tileLinkAttrs,
} from "~/presentation/hub";
import type { HubTileProjection, HubTodayLine } from "~/types/hub";

const props = defineProps<{
  tiles: HubTileProjection[];
  today: HubTodayLine[];
  greeting: string;
  clockOffset: number;
  footerParts: string[];
}>();

const isEmpty = computed(() => hubIsEmpty(props.tiles));

// O que só o navegador sabe (a origem da janela, se a Central está instalada) entra depois
// de montar: antes disso a árvore é a do servidor.
const mounted = ref(false);
onMounted(() => {
  mounted.value = true;
});

// Como cada bloco abre depende de a Central estar instalada (janela própria por app)
// ou ser uma aba comum. A leitura é reativa: instalar com a tela aberta já muda o link.
const { installed } = useOperatorAppLink();
const linkContext = computed(() => ({
  installed: mounted.value && installed.value,
  currentOrigin: mounted.value ? window.location.origin : "",
}));

// O bloco mostra o ícone REAL do app (o PNG do PWA na origem do próprio app), e cai no
// Lucide do Django quando a URL não resolve OU quando a imagem falha (app fora do ar,
// deploy sem a família), na cor do app como o PNG. A falha é local por bloco: um app sem
// ícone não apaga os outros.
const brokenTileIcons = reactive(new Set<string>());
function tileImageSrc(tile: HubTileProjection): string | null {
  return brokenTileIcons.has(tile.ref) ? null : tileIconUrl(tile);
}
// A imagem que falha ANTES da hidratação (renderizada no servidor) não dispara o `@error`
// que o Vue ainda não ligou, e ficava o ícone quebrado do navegador. Na montagem, a que já
// terminou sem pixels também cai no Lucide. (Antes do `await` abaixo: depois dele o
// `onMounted` não tem instância e o Vue o descarta.)
onMounted(() => {
  for (const img of document.querySelectorAll<HTMLImageElement>("img[data-app-icon]")) {
    if (img.complete && img.naturalWidth === 0 && img.dataset.appIcon) brokenTileIcons.add(img.dataset.appIcon);
  }
});
</script>

<template>
  <main class="flex min-h-0 flex-1 flex-col overflow-y-auto" data-hub-content>
    <!-- `flex-1`: o conteúdo cresce e o rodapé assenta no pé da tela. -->
    <div class="mx-auto flex w-full max-w-[1120px] flex-1 flex-col gap-6 px-4 pt-4 pb-6 sm:px-6">
      <OperatorScreenState
        v-if="isEmpty"
        state="empty"
        icon="i-lucide-layout-grid"
        title="Sua conta ainda não tem acesso a nenhum app."
        calm="Peça a um responsável o acesso aos apps do seu turno."
        data-hub-empty
      />

      <template v-else>
        <!-- No celular, a saudação é o título da página (dono, 04/11/2026): o selo da
             linha do chão diz só "Central". Na mesa ela já é o título do cabeçalho. -->
        <!-- A saudação e a hora na mesma linha e no mesmo peso, a hora à direita; o dia
             por extenso na linha de baixo, à direita, com a largura toda (dono, 02/12/2026). -->
        <div class="md:hidden" data-hub-phone-head>
          <div class="flex items-baseline justify-between gap-3">
            <h1 class="text-xl font-semibold text-highlighted" data-hub-phone-greeting>
              {{ greeting }}
            </h1>
            <OperatorClock
              part="time"
              :offset-ms="clockOffset"
              class="shrink-0 text-xl font-semibold text-highlighted"
              data-hub-clock-phone
            />
          </div>
          <p class="text-right leading-none" data-hub-clock-phone-day>
            <OperatorClock part="day" :offset-ms="clockOffset" />
          </p>
        </div>
        <!-- Os apps: grade de ícones, duas colunas no celular e mais na mesa, ícone
             grande na cor do app e o nome embaixo (dono, 04/11/2026: "Simplifique",
             "ícones em grade, como o Odoo faz"). No máximo um indicador: o número no
             canto superior direito do ícone (o chip de contagem da suíte, o do sino),
             que conta o que está parado esperando um gesto de quem opera
             (`attention_count`, critério na projection). Em dia, nada. O detalhe
             mora dentro do app. A ordem é a do registro: o ícone não troca de lugar. -->
        <!-- "Hoje" (dono, 01/12/2026, opção B): o estado da casa de relance, sem
             valor em reais. Cada linha só vem se a fonte respondeu. -->
        <section
          v-if="today.length"
          aria-label="Hoje"
          class="mx-auto flex w-full max-w-4xl flex-wrap items-center gap-x-5 gap-y-1.5 rounded-xl border border-default bg-elevated/50 px-4 py-2.5 text-sm md:mt-4"
          data-hub-today
        >
          <span v-for="line in today" :key="line.key" class="inline-flex items-center gap-2" :data-today="line.key">
            <!-- Aberto em verde, fechado apagado (dono, 02/12/2026: "uma bolinha
                 indicando Loja aberta/fechada"), como o caixa. -->
            <span
              v-if="line.tone === 'positive' || line.tone === 'off'"
              class="size-2 shrink-0 rounded-full"
              :class="line.tone === 'positive' ? 'bg-success' : 'bg-(--ui-text-dimmed)'"
              aria-hidden="true"
              :data-today-dot="line.tone"
            />
            {{ line.text }}
          </span>
        </section>
        <section aria-labelledby="hub-apps-title">
          <h2 id="hub-apps-title" class="sr-only">Apps</h2>
          <ul
            class="mx-auto grid w-full max-w-4xl grid-cols-2 gap-x-3 gap-y-4 pt-2 sm:grid-cols-3 md:grid-cols-4 md:gap-y-6 md:pt-6 lg:grid-cols-6"
            data-hub-apps
          >
            <li v-for="tile in tiles" :key="tile.ref" data-hub-app-item>
              <a
                :href="tile.url"
                :target="tileLinkAttrs(tile, linkContext).target"
                :rel="tileLinkAttrs(tile, linkContext).rel"
                :aria-label="tileAriaLabel(tile)"
                class="group flex flex-col items-center gap-2.5 rounded-xl px-2 py-3 text-center transition-colors hover:bg-elevated focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary active:bg-elevated"
                data-hub-app-link
                :data-attention="tileAttentionCount(tile) || undefined"
              >
                <NuxtChip
                  v-bind="appIconCountChipProps(tileAttentionCount(tile) || 1)"
                  :show="tileAttentionCount(tile) > 0"
                  position="top-right"
                >
                  <span
                    class="grid size-20 place-items-center overflow-hidden rounded-2xl text-primary shadow-sm"
                    :class="tileImageSrc(tile) || tileIconStyle(tile) ? '' : 'bg-primary/10'"
                    :style="tileImageSrc(tile) ? undefined : tileIconStyle(tile) ?? undefined"
                  >
                    <img
                      v-if="tileImageSrc(tile)"
                      :src="tileImageSrc(tile)!"
                      :data-app-icon="tile.ref"
                      class="size-20 rounded-2xl"
                      alt=""
                      loading="lazy"
                      decoding="async"
                      @error="brokenTileIcons.add(tile.ref)"
                    >
                    <NuxtIcon v-else :name="tileIcon(tile)" class="size-9" />
                  </span>
                </NuxtChip>
                <span class="text-sm leading-tight font-semibold text-highlighted" data-tile-title>{{ tile.label }}</span>
              </a>
            </li>
          </ul>
        </section>
      </template>

      <!-- Tem mais abaixo (kit): no celular a lista de apps passa da dobra. -->
      <MoreBelow />
    </div>
    <footer
      v-if="footerParts.length"
      class="mx-auto flex w-full max-w-[1120px] flex-wrap gap-x-4 gap-y-1 border-t border-default px-4 py-3 text-xs text-muted sm:px-6"
      data-hub-footer
    >
      <span v-for="part in footerParts" :key="part">{{ part }}</span>
    </footer>
  </main>
</template>
