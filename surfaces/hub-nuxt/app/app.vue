<script setup lang="ts">
// Central: a home do Shopman e o launcher pós-login, no shell da suíte (fase 2, variante
// "início", `home`: o selo do topo da barra lateral é identidade, sem "voltar à Central").
// A casca é a mesma dos apps migrados (`OperatorSuiteShell`): barra lateral em três estados
// na mesa, gaveta pelo ☰ no tablet, com "Início" como única seção (por isso sem barra
// inferior: uma vaga só não aparece, `quickBarLayout` do kit). No celular, a linha do chão
// do modelo de navegação (`OperatorCompactBar`, 31/10/2026): o selo "Central" com o ponto
// da leitura, busca, Avisos e o ⋮, e a saudação como título da página (dono, 04/11/2026);
// o selo abre a gaveta (a Central não tem
// trocador: trocar de app não passa por ela, é ela). A página é o `OperatorPageHeader`
// (saudação, selo de cadência, busca da suíte, avisos da tela e o ⋯ único) e o conteúdo:
// os apps como uma grade de ícones, na ordem de sempre, cada um só com o ícone, o nome e,
// quando algo pede alguém, o número no canto do ícone (dono, 04/11/2026: "simplifique").
// O detalhe mora dentro do app. Tudo já vem filtrado por permissão.
// Sem CRUD: cada bloco abre a superfície dedicada (ou deep-linka pro Unfold, no caso da
// Loja). Herda do kit o OfflineBanner, o re-gate de 401 (useOperatorSession) e
// httpErrorMessage.
//
// Largura: o que muda com ela é estrutura de apresentação e mora no CSS (`md:hidden`,
// `hidden md:grid`). Nada aqui decide árvore por media query, então a carga direta a 390
// px hidrata a mesma árvore que o servidor mandou, sem piscar.
import { screenNoAction, type OperatorScreenAlert } from "../../operator-kit/app/presentation/screenState";
import type { OperatorHeaderAction } from "../../operator-kit/app/presentation/pageHeader";
import type { HubFailure } from "~/presentation/hub";
import type { HubTileProjection } from "~/types/hub";
import type { OperatorSession } from "../../operator-kit/app/types/operator";
import { useNow } from "@vueuse/core";
import { appIconCountChipProps } from "../../operator-kit/app/presentation/countChip";
import {
  HUB_NAMED_OF,
  HUB_REFRESH_LABEL,
  HUB_NEEDS_KEY,
  HUB_REFRESH_SHORT_LABEL,
  hubSections,
  hubBrandLine,
  hubFailure,
  hubFailureCopy,
  hubFooterParts,
  hubGreeting,
  hubIsEmpty,
  hubPushAlert,
  hubPushState,
  needTimeText,
  readClockLabel,
  serverClockOffset,
  staleQueueAlert,
  tileAriaLabel,
  tileAttentionCount,
  tileIcon,
  tileIconStyle,
  tileIconUrl,
  tileLinkAttrs,
} from "~/presentation/hub";

// O que só o navegador sabe (a origem da janela, o fuso, se a Central está instalada)
// entra depois de montar: antes disso a árvore é a do servidor.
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

const apiPath = useApiPath();
// A casa ao lado do nome do sistema: "Shopman · Nelson Boulangerie" (auditoria H06). O
// nome inteiro (`Shop.name`) vem da projection; o curto (`Shop.short_name`, que o kit lê
// para o nome da janela) é do PWA e só entra enquanto a projection não chegou.
const { prefix: house } = useOperatorWindowTitle();

// Versão publicada deste build (`NUXT_PUBLIC_APP_VERSION`/`SOURCE_VERSION`; "local" na
// máquina de quem desenvolve). É o que o operador lê para o suporte ao relatar algo.
const appVersion = String(useRuntimeConfig().public.appVersion || "local");

// Avisos neste dispositivo (dono, 04/11/2026: o rodapé saiu). O estado só aparece quando
// pede um gesto, como aviso da tela; o que chega e os dispositivos ficam a um toque no ⋮
// ("Avisos neste dispositivo"). A permissão só existe no navegador: lida depois de montar,
// e com a lista de dispositivos já lida (sem ela, "desligados" piscaria para quem já ligou).
// (Antes do `await` abaixo: depois dele o `onMounted` não tem instância.)
const push = useWebPush();
const pushRead = ref(false);
onMounted(async () => {
  if (push.supported.value && push.permission.value === "granted") await push.refresh();
  pushRead.value = true;
});
const pushState = computed(() =>
  hubPushState({
    read: pushRead.value,
    supported: push.supported.value,
    active: push.active.value,
    permission: push.permission.value,
    unavailableReason: push.unavailableReason.value,
  }),
);
const pushSettingsOpen = ref(false);

// Suporte: no pé da barra lateral, como em todo app (dono, 16/11/2026); o painel é da casca.
const supportOpen = ref(false);

// `/support` é o link que a equipe guarda. O hub é one-page; o painel abre
// por `?support=1`. Quando o hub ganhar pages/, esta rota vira a página.
const route = useRoute();
onMounted(() => {
  if (route.query.support === "1") supportOpen.value = true;
});
function reloadPage(): void {
  window.location.reload();
}

const { hub, tiles, queue, operatorName, shopName, error, refresh } = await useOperatorHub();
const brandLine = computed(() => hubBrandLine(shopName.value || house));

// As seções da barra lateral (regra em `hubSections`): "Início", "Precisa de você" com o
// número no canto do ícone e, no pé, "Configurações" (o Admin até `/config`, #3798).
const needs = computed(() => hub.value?.needs ?? []);
const today = computed(() => hub.value?.today ?? []);
const sections = computed(() =>
  hubSections({ settingsUrl: hub.value?.settings_url, needsCount: needs.value.length }),
);
// "Precisa de você" abre a lista num painel ao lado (a home continua limpa).
const needsOpen = ref(false);
function onSection(key: string): void {
  if (key === HUB_NEEDS_KEY) needsOpen.value = true;
}

// Vincular o dispositivo a um posto (kit, a mesma regra dos oito apps). A Central é a porta
// de entrada de todo dispositivo novo, e por isso oferece todos os tipos de posto. A
// antessala é a mesma chave que o cabeçalho lê para mostrar "Posto Expedição".
const { data: stationSession } = useFetch<OperatorSession>("/api/v1/backstage/operator/session/", {
  key: "operator-session",
  server: true,
});
const stationSetup = useStationSetupOffer({
  canIdentify: computed(() => Boolean(stationSession.value?.operator)),
  locked: computed(() => Boolean(stationSession.value?.locked)),
  stationRef: computed(() => stationSession.value?.station ?? ""),
});

// A hora em destaque (`OperatorClock`) e o tempo de cada item de "Precisa de você"
// contam pela hora do servidor.
const clockOffset = ref(0);
watch(
  () => queue.value?.server_now,
  (serverNow) => {
    clockOffset.value = serverNow ? serverClockOffset(serverNow, Date.now()) : 0;
  },
  { immediate: true },
);

// A hora da última leitura que chegou: o selo diz a cadência enquanto tudo anda e, se a
// releitura falha, de quando é o que está na tela.
const deviceNow = useNow({ interval: 30_000 });
const serverNowMs = computed(() => (mounted.value ? deviceNow.value.getTime() + clockOffset.value : Number.NaN));

const lastReadAt = ref(Number.NaN);
watch(
  [hub, mounted],
  () => {
    if (mounted.value && hub.value && !error.value) lastReadAt.value = Date.now();
  },
  { immediate: true },
);
const readClock = computed(() => readClockLabel(lastReadAt.value));

// Bloquear: a Central não é superfície com capacidade própria, então o Bloquear daqui
// trava o DISPOSITIVO (toda superfície desta sessão pede PIN ou crachá), e a Central
// mostra a trava do kit até alguém se identificar.
const deviceLocked = computed(() => Boolean(stationSession.value?.operator && stationSession.value?.locked));
const { run: lockDevice } = usePendingAction(async () => {
  await $fetch("/api/v1/backstage/operator/lock/", {
    method: "POST",
    credentials: "same-origin",
    body: { scope: "device" },
  });
  await refreshNuxtData("operator-session");
});

// Resiliência de rede (kit): reconciliação ao reconectar/reganhar foco.
const { isOnline, onReconnect } = useConnectivity();
onReconnect(() => refresh());

// Re-gate de sessão (kit): sessão expirada → volta pro login.
const { expired: sessionExpired } = useOperatorSession();

// ⚠️ Cinco causas distintas viravam UM booleano que subia o formulário de senha.
// API fora do ar, deploy em andamento e estação travada pediam senha, num balcão
// onde a credencial é PIN ou crachá, e onde senha não conserta nenhuma das três.
// A classificação é pura (`presentation/hub.ts`) para poder ser testada sem montar
// componente; os utilitários de erro são os do kit.
const failure = computed<HubFailure>(() =>
  hubFailure(error.value, {
    isUnauthenticated: isUnauthenticatedError,
    isStationLocked: isStationLockedError,
    isTransient: isTransientError,
    status: (e) => httpError(e).status,
  }),
);
const failureCopy = computed(() => hubFailureCopy(failure.value));
const needsLogin = computed(() => failure.value === "login" || sessionExpired.value);
// A releitura que falha com a fila já na tela NÃO derruba a tela: vira o aviso do
// cabeçalho, com a hora do que está na tela e o "Tentar de novo".
const staleRead = computed(() => failure.value === "unavailable" && Boolean(hub.value));
const hasBlockingFailure = computed(
  () => (failure.value !== "none" && !staleRead.value) || sessionExpired.value,
);
const isEmpty = computed(() => hubIsEmpty(tiles.value));

const alerts = computed<OperatorScreenAlert[]>(() => {
  const out: OperatorScreenAlert[] = [];
  if (staleRead.value) {
    out.push({
      id: "stale-read",
      color: "warning",
      ...staleQueueAlert(readClock.value),
      action: { label: "Tentar de novo", onSelect: () => void refresh() },
    });
  }
  const pushAlert = hubPushAlert(pushState.value);
  if (pushAlert) {
    const action =
      pushState.value === "off"
        ? { label: push.loading.value ? "Ligando…" : "Ligar avisos", onSelect: () => void push.activate() }
        : pushState.value === "blocked"
          ? { label: "Recarregar", onSelect: reloadPage }
          : undefined;
    if (action) out.push({ ...pushAlert, color: pushAlert.color, action });
    else if (pushAlert.color === "warning")
      out.push({
        ...pushAlert,
        color: pushAlert.color,
        noAction: screenNoAction("o navegador não entrega; a permissão muda nos ajustes do site"),
      });
    else out.push({ ...pushAlert, color: pushAlert.color });
  }
  return out;
});

// A leitura no ponto do selo da linha do chão (celular): periódica enquanto anda, atrasada
// quando a releitura falha com a fila na tela, sem conexão quando o dispositivo caiu.
const compactTone = computed(() => (!isOnline.value ? "off" : staleRead.value ? "late" : "calm"));

// O ⋯ único da tela: o que age sobre a tela inteira (fase 2, seção 11). Na linha do chão
// do celular é o mesmo ⋮, com a leitura (cadência e hora) no topo. "Atualizar" saiu (dono,
// 01/12/2026, opção B): a tela se atualiza sozinha; a versão foi para o rodapé.
const headerActions = computed<OperatorHeaderAction[]>(() => [
  {
    label: "Avisos neste dispositivo",
    icon: "i-lucide-bell",
    onSelect: () => {
      pushSettingsOpen.value = true;
    },
  },
]);

// O rodapé (opção B): o posto deste dispositivo, quando há, e a versão publicada deste
// build (o que o operador lê para o suporte).
const footerParts = computed(() =>
  hubFooterParts({ stationLabel: stationSession.value?.workstation?.context_label, version: appVersion }),
);

</script>

<template>
  <OperatorAppRoot>
    <div class="flex min-h-dvh bg-default text-default" data-hub-app>
      <NuxtRouteAnnouncer />
      <OfflineBanner />

      <!-- Gate de login (sessão ausente/expirada) -->
      <OperatorLogin
        v-if="needsLogin"
        mode="page"
        :login-url="apiPath('/api/v1/backstage/operator/login/')"
        :title="sessionExpired ? 'Sua sessão expirou' : brandLine"
        :description="
          sessionExpired
            ? 'Entre de novo para continuar.'
            : 'Acesse com sua conta de operador.'
        "
      />

      <!-- Falha que NÃO se resolve com senha: estação travada, sem permissão, ou a
           home fora do ar sem nada na tela. Cada uma tem a sua saída, e "Tentar de
           novo" só aparece onde tentar de novo faz sentido. -->
      <main v-else-if="hasBlockingFailure" class="grid min-h-dvh flex-1 place-items-center p-4" data-hub-failure>
        <div class="w-full max-w-md">
          <OperatorScreenState
            v-if="failureCopy.retry"
            state="error"
            :title="failureCopy.title"
            :description="failureCopy.hint"
            @retry="refresh()"
          />
          <NuxtEmpty
            v-else
            :icon="failure === 'station' ? 'i-lucide-lock' : 'i-lucide-shield-x'"
            :title="failureCopy.title"
            :description="failureCopy.hint"
          />
        </div>
      </main>

      <!-- Dispositivo travado pelo Bloquear daqui: a trava do kit, sem a Central por baixo. -->
      <OperatorLock v-else-if="deviceLocked" perm="" />

      <!-- Launcher, no shell da suíte. -->
      <OperatorSuiteShell
        v-else
        v-model:support-open="supportOpen"
        storage-key="hub"
        home
        :sections="sections"
        default-collapsed
        current="home"
        :label="`Seções ${HUB_NAMED_OF}`"
        :operator-name="operatorName || undefined"
        :support-context="{ app: 'hub', route: '/' }"
        @lock="lockDevice"
        @select="onSection"
      >
        <!-- `data-compact-page`: no celular a linha do chão é o cabeçalho inteiro (o kit
             esconde a barra de 56px abaixo de `md`; os avisos da tela continuam). -->
        <div class="flex min-h-0 flex-1 flex-col" data-compact-page>
          <OperatorCompactBar
            :title="hubGreeting(operatorName)"
            :tone="compactTone"
            :time="readClock"
            :conn-label="HUB_REFRESH_LABEL"
            search-button-label="Buscar pedido, cliente, produto, insumo ou tela"
            :options="headerActions"
            seal-app-as-title
          />
          <OperatorPageHeader
            :title="hubGreeting(operatorName)"
            search-placeholder="Buscar pedido, cliente, produto, insumo ou tela"
            :actions="headerActions"
            :actions-label="`Mais ações ${HUB_NAMED_OF}`"
            :alerts="alerts"
          >
            <!-- Variante "início": o selo é identidade, sem caminho de volta (já estamos
                 na Central). No celular a gaveta o mostra; na mesa, a barra lateral. -->
            <template #lead>
              <OperatorAppSeal home class="max-sm:hidden" data-hub-seal />
            </template>
            <template #status>
              <!-- A cadência só no curto, em todo tamanho (dono, 01/12/2026: "não precisa
                   estar em extenso, nem no desktop"); o extenso fica na dica. -->
              <OperatorLiveStatus
                :tone="staleRead ? 'late' : 'calm'"
                :time="staleRead ? readClock : ''"
                :label="HUB_REFRESH_SHORT_LABEL"
                :detail="`${HUB_REFRESH_LABEL}. ${brandLine}`"
              />
            </template>
            <!-- A hora, com o dia embaixo, à direita (dono, 01/12/2026: "como no KDS"); no
                 mesmo peso da saudação (dono, 02/12/2026). Na mesa, na barra do topo; no
                 celular, na linha da saudação. -->
            <template #actions>
              <!-- A hora fica no fluxo e centra na linha da saudação; o dia pende embaixo,
                   à direita, dentro da barra (64 px). -->
              <span class="relative inline-flex leading-none max-md:hidden" data-hub-clock>
                <OperatorClock part="time" :offset-ms="clockOffset" class="font-semibold text-highlighted" />
                <OperatorClock part="day" :offset-ms="clockOffset" class="absolute top-full right-0 mt-1" />
              </span>
            </template>
          </OperatorPageHeader>

          <main class="flex min-h-0 flex-1 flex-col overflow-y-auto" data-hub-content>
            <!-- `flex-1`: o conteúdo cresce e o rodapé assenta no pé da tela. -->
            <div class="mx-auto flex w-full max-w-[1120px] flex-1 flex-col gap-6 px-4 pt-4 pb-6 sm:px-6">
              <OperatorScreenState
                v-if="isEmpty"
                state="empty"
                icon="i-lucide-layout-grid"
                title="Sua conta ainda não tem acesso a nenhum app."
                description="Peça a um responsável o acesso aos apps do seu turno."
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
                      {{ hubGreeting(operatorName) }}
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
        </div>
      </OperatorSuiteShell>

      <OperatorStationSetup
        v-if="stationSetup.offer.value && !hasBlockingFailure"
        @done="stationSetup.done()"
        @dismiss="stationSetup.dismiss()"
        @unavailable="stationSetup.dismiss({ remember: false })"
      />
      <!-- "Precisa de você": a lista do que pede este operador agora, cada item com o gesto
           que o abre no app (dono, 01/12/2026: a seção na barra lateral, a home limpa). -->
      <NuxtSlideover v-model:open="needsOpen" title="Precisa de você" data-hub-needs>
        <template #body>
          <OperatorScreenState
            v-if="!needs.length"
            state="empty"
            icon="i-lucide-check"
            title="Nada esperando você agora."
            description="Quando algo pedir você, aparece aqui e no ícone do app."
            data-hub-needs-empty
          />
          <ul v-else class="flex flex-col divide-y divide-default" data-hub-needs-list>
            <li v-for="item in needs" :key="item.key" class="flex items-start gap-3 py-3" data-hub-need>
              <div class="min-w-0 flex-1">
                <p class="text-xs text-muted">{{ item.app_label }}</p>
                <p class="font-semibold text-highlighted">{{ item.title }}</p>
                <p v-if="item.detail" class="text-sm text-muted">{{ item.detail }}</p>
                <p
                  v-if="needTimeText(item, serverNowMs)"
                  class="text-sm"
                  :class="item.attention ? 'text-warning' : 'text-muted'"
                >
                  {{ needTimeText(item, serverNowMs) }}
                </p>
              </div>
              <NuxtButton
                :to="item.url"
                external
                color="neutral"
                variant="outline"
                :label="item.action_label || 'Abrir'"
                data-hub-need-open
              />
            </li>
          </ul>
        </template>
      </NuxtSlideover>
      <!-- O que chega e os dispositivos (o cartão do kit), a um toque no ⋮. -->
      <NuxtModal v-model:open="pushSettingsOpen" title="Avisos neste dispositivo" :ui="{ title: 'sr-only' }">
        <template #body>
          <OperatorPushSettings class="mt-0! border-0! bg-transparent! p-0!" />
        </template>
      </NuxtModal>
      <OperatorSonner />
      <OperatorPwaRuntime />
    </div>
  </OperatorAppRoot>
</template>
