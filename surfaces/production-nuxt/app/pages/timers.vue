<script setup lang="ts">
// TIMERS — a página dos lembretes da bancada (pedido do Pablo, 18/09/2026).
//
// Era um diálogo no cabeçalho; virou tela porque o gesto de toda hora não cabia
// num modal: no fournil o timer não é uma coisa que se abre e fecha, é uma
// coisa que fica à vista. A tela tem dois blocos, nesta ordem:
//
// 1. DISPARAR — a fileira de etiquetas. UM toque na etiqueta já arma o timer
//    com a duração dela: zero digitação, zero confirmação. É o caminho
//    principal e por isso é o bloco mais gordo da tela. "Novo timer" fica no
//    fim da mesma fileira, porque ele é o caso que a fileira não previu.
// 2. EM ANDAMENTO — os cards, na linguagem do KDS. Toque no corpo faz a única
//    coisa que faz sentido no estado do card (ver presentation/timers.ts).
//
// A lista de etiquetas é do servidor; o timer continua sendo do dispositivo. Rede
// caída não apaga lembrete correndo, e a fileira em cache ainda dispara.
import { filterTags, minutesLabel } from "~/presentation/timers";
import { TIMER_TAGS_POLL_MS, type TimerTagProjection } from "~/composables/useTimerTags";

const timers = useFloorTimers();
const { tags, pending, forbidden, refresh, createTag, saving } = useTimerTags();

const query = ref("");
const creating = ref(false);

// O contador vem do localStorage — o servidor não o conhece —, então o
// primeiro render do cliente precisa BATER com o SSR (0) e só depois de montar
// mostrar o real. Mesmo cuidado do botão no cabeçalho.
const hydrated = ref(false);
onMounted(() => (hydrated.value = true));
const entries = computed(() => (hydrated.value ? timers.entries.value : []));
const activeCount = computed(() => (hydrated.value ? timers.activeCount.value : 0));

const visibleTags = computed(() => filterTags(tags.value, query.value));

/** O caminho principal: um toque, e o tempo já está correndo. O segundo toque
 *  na mesma etiqueta em menos de 800 ms é o mesmo gesto, não outro timer
 *  (beta 05/11: um toque duplo virou três "Freezer 20 min"). */
const TAG_REFIRE_GUARD_MS = 800;
const lastFired = new Map<string, number>();
function fireTag(tag: TimerTagProjection) {
  const now = Date.now();
  const previous = lastFired.get(tag.ref);
  if (previous !== undefined && now - previous < TAG_REFIRE_GUARD_MS) return;
  lastFired.set(tag.ref, now);
  timers.create(tag.minutes, { label: tag.label });
  useSonner.success(`${tag.label} · ${minutesLabel(tag.minutes)}`);
}

/** Encerrar é imediato, e o aviso oferece Desfazer com o mesmo fim. */
function clearTimer(key: string) {
  const removed = timers.clear(key);
  if (!removed) return;
  useSonner.success("Timer encerrado.", {
    action: { label: "Desfazer", onClick: () => timers.restore(key, removed) },
  });
}

async function startFree(payload: {
  minutes: number;
  label: string;
  saveAsTag: boolean;
}) {
  // O timer PRIMEIRO: guardar a etiqueta é um extra, e um extra que falha não
  // pode levar junto o lembrete que a pessoa pediu.
  timers.create(payload.minutes, { label: payload.label });
  creating.value = false;
  if (!payload.saveAsTag) return;
  const result = await createTag(payload.label, payload.minutes);
  if (!result.ok) return;
  useSonner.success(
    result.created
      ? `“${result.tag?.label}” entrou na fileira do fournil.`
      : `“${result.tag?.label}” já estava na fileira.`,
  );
}

// A etiqueta é uma tecla de chão: alvo grande, nome em cima e o tempo embaixo. O
// botão canônico em `xl`, esticado em ladrilho (quebra texto, altura do conteúdo).
const TILE_UI = {
  base: "min-h-28 h-auto flex-col items-start justify-between gap-2 p-4 text-left whitespace-normal",
};
// "Novo timer" é o caso que a fileira não previu: o mesmo ladrilho, com a borda
// tracejada de quem ainda não tem tempo escolhido.
const NEW_TILE_UI = {
  base: `${TILE_UI.base} ring-0 border border-dashed border-border`,
};

useHead({ title: "Timers" });
</script>

<template>
  <main class="flex min-h-0 flex-1 flex-col">
    <ProductionHeader
      v-model:query="query"
      title="Timers"
      search-placeholder="Buscar timer"
      search-label="filtrando os timers"
      :count="activeCount"
      count-label="ativos"
      :pending="pending"
      :poll-ms="TIMER_TAGS_POLL_MS"
      @refresh="refresh()"
    />

    <section class="min-h-0 flex-1 overflow-auto p-3 md:p-4">
      <!-- ── 1. Disparar ────────────────────────────────────────────────── -->
      <h2 class="mb-2 op-eyebrow text-muted-foreground">
        Disparar
      </h2>
      <div class="mb-6 grid grid-cols-2 gap-2 sm:grid-cols-3 xl:grid-cols-5">
        <NuxtButton
          v-for="tag in visibleTags"
          :key="tag.ref"
          size="xl"
          color="neutral"
          variant="outline"
          :ui="TILE_UI"
          :aria-label="`Disparar ${tag.label}, ${minutesLabel(tag.minutes)}`"
          @click="fireTag(tag)"
        >
          <!-- O nome do ladrilho quebra em linhas, nunca corta: é rótulo de botão (#5147). -->
          <span class="w-full break-words text-lg font-semibold leading-tight">{{
            tag.label
          }}</span>
          <span class="text-3xl font-bold tabular-nums text-muted-foreground">{{
            minutesLabel(tag.minutes)
          }}</span>
        </NuxtButton>

        <NuxtButton
          size="xl"
          color="neutral"
          variant="outline"
          :ui="NEW_TILE_UI"
          @click="creating = true"
        >
          <span class="text-lg font-semibold leading-tight">Novo timer</span>
          <span class="flex items-center gap-1.5 text-sm text-muted-foreground">
            <Icon name="lucide:plus" class="size-4" /> Escolher os minutos
          </span>
        </NuxtButton>
      </div>

      <p
        v-if="forbidden"
        class="mb-6 rounded-md border border-dashed p-3 text-sm text-muted-foreground"
      >
        Sem acesso à fileira de etiquetas. O timer com minutos digitados continua
        funcionando.
      </p>
      <p
        v-else-if="!tags.length && !pending"
        class="mb-6 rounded-md border border-dashed p-3 text-sm text-muted-foreground"
      >
        Nenhuma etiqueta cadastrada ainda. Crie a primeira em “Novo timer”,
        marcando “Guardar como etiqueta”.
      </p>
      <p
        v-else-if="!visibleTags.length"
        class="mb-6 rounded-md border border-dashed p-3 text-sm text-muted-foreground"
      >
        Nenhuma etiqueta com “{{ query }}”.
      </p>

      <!-- ── 2. Em andamento ───────────────────────────────────────────── -->
      <h2 class="mb-2 op-eyebrow text-muted-foreground">
        Em andamento
      </h2>
      <ul
        v-if="entries.length"
        class="grid gap-3 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4"
      >
        <FloorTimerCard
          v-for="entry in entries"
          :key="entry.key"
          :entry="entry"
          :remaining="timers.remainingLabel(entry.key)"
          :sound-off="timers.soundOff.value"
          @seen="timers.seen(entry.key)"
          @clear="clearTimer(entry.key)"
          @extend="(extra: number) => timers.extend(entry.key, extra)"
          @enable-sound="timers.enableSound()"
        />
      </ul>
      <p
        v-else
        class="rounded-md border border-dashed p-6 text-center text-sm text-muted-foreground"
      >
        Nenhum timer correndo. Toque numa etiqueta acima para começar.
      </p>
      <!-- Tem mais abaixo (WP-F21): no fim do conteúdo que rola, antes do chrome. -->
      <MoreBelow />
    </section>

    <FloorTimerCreateDialog
      v-model:open="creating"
      :last-minutes="timers.lastMinutes.value"
      :tags="tags"
      :saving-tag="saving"
      @start="startFree"
    />
  </main>
</template>
