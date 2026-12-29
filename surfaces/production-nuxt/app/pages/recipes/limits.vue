<script setup lang="ts">
// Limites por dia (/recipes/limits): o número sai do que a casa já vendeu, a conta fica
// escrita no cartão, e nada vale sem o toque do gerente ou do dono (n29-mais-de-99).
import type { DailyLimitProjection } from "~/types/recipeBook";

useHead({ title: "Limites por dia" });

const { items, forbidden, pending, error, refresh, decide, undo, busyRef, failure } = useDailyLimits();

const editing = ref("");
const typed = ref<number | null>(null);
/** O que foi decidido nesta visita: só esse oferece Desfazer. */
const decidedHere = ref<string[]>([]);

const waiting = computed(() => items.value.filter((item) => item.status === "pending").length);
const subtitle = computed(() => (items.value.length ? `${waiting.value} a aprovar` : ""));

function openOther(item: DailyLimitProjection) {
  editing.value = item.ref;
  typed.value = Number(item.suggested ?? item.current) || null;
}

async function approve(item: DailyLimitProjection, limit: string | null) {
  if (!(await decide(item, limit))) return;
  editing.value = "";
  if (!decidedHere.value.includes(item.ref)) decidedHere.value = [...decidedHere.value, item.ref];
}

async function revert(item: DailyLimitProjection) {
  if (await undo(item)) decidedHere.value = decidedHere.value.filter((ref) => ref !== item.ref);
}
</script>

<template>
  <main class="flex min-h-0 flex-1 flex-col">
    <RecipeHeader title="Limites por dia" :subtitle="subtitle" back="/recipes" :pending="pending" @refresh="refresh()" />

    <section v-if="forbidden" class="grid flex-1 place-items-center p-6 text-center">
      <div class="grid max-w-md gap-2 rounded-md border border-dashed p-10">
        <Icon name="lucide:lock" class="mx-auto size-8 text-muted-foreground" />
        <p class="text-base font-semibold">Área da gestão da produção</p>
        <p class="text-sm text-muted-foreground">Quem decide o limite de cada item é o gerente ou o dono.</p>
      </div>
    </section>

    <section v-else class="min-h-0 flex-1 overflow-auto p-3 md:p-4">
      <p v-if="pending && !items.length" class="text-sm text-muted-foreground">Carregando…</p>

      <OperatorScreenState
        v-else-if="error && !items.length"
        state="error"
        what="os limites por dia"
        @retry="refresh()"
      />

      <NuxtEmpty
        v-else-if="!items.length"
        icon="i-lucide-gauge"
        title="Nenhum item com ficha em uso."
        description="O limite aparece aqui quando um produto à venda tem ficha técnica em uso."
        variant="outline"
      />

      <template v-else>
        <p class="mb-3 max-w-3xl text-sm text-muted-foreground">
          Quantas unidades de cada item a casa aceita vender num dia. A sugestão sai do que já vendemos e só vale quando
          você aprova.
        </p>
        <ol class="grid w-full max-w-3xl grid-cols-1 gap-3" data-daily-limits>
          <li v-for="item in items" :key="item.ref" class="min-w-0">
            <NuxtCard :ui="{ body: 'grid gap-2' }" :data-daily-limit="item.ref">
              <div class="flex flex-wrap items-start justify-between gap-2">
                <p class="min-w-0 font-bold">{{ item.name }}</p>
                <NuxtBadge
                  :color="item.status === 'pending' ? 'warning' : item.status === 'decided' ? 'success' : 'neutral'"
                  :label="item.status_label"
                />
              </div>

              <p class="flex flex-wrap items-baseline justify-between gap-x-3">
                <span class="text-lg font-semibold tabular-nums">{{ item.headline }}</span>
                <span class="tabular-nums" :class="item.decided_display ? '' : 'text-muted-foreground'">{{ item.current_label }}</span>
              </p>
              <p v-for="line in item.basis" :key="line" class="text-sm text-muted-foreground tabular-nums">{{ line }}</p>
              <p v-if="item.decided_display" class="text-sm">{{ item.decided_display }}</p>

              <p v-if="failure.ref === item.ref" role="alert" class="text-sm font-medium text-error">{{ failure.message }}</p>

              <form
                v-if="editing === item.ref"
                class="flex flex-wrap items-end gap-2 pt-1"
                @submit.prevent="typed && approve(item, String(typed))"
              >
                <NuxtFormField label="Limite por dia">
                  <NuxtInputNumber v-model="typed" :min="1" :max="9999" class="w-36" />
                </NuxtFormField>
                <NuxtButton type="submit" label="Aprovar este número" :disabled="!typed" :loading="busyRef === item.ref" />
                <NuxtButton color="neutral" variant="outline" label="Voltar" @click="editing = ''" />
              </form>
              <div v-else class="flex flex-wrap items-center gap-2 pt-1">
                <template v-if="item.status === 'pending'">
                  <NuxtButton
                    v-if="item.suggested !== item.current"
                    :label="`Aprovar ${item.suggested}`"
                    :loading="busyRef === item.ref"
                    @click="approve(item, item.suggested)"
                  />
                  <NuxtButton
                    :color="item.suggested === item.current ? 'primary' : 'neutral'"
                    :variant="item.suggested === item.current ? 'solid' : 'outline'"
                    :label="item.current ? `Manter ${item.current}` : 'Manter sem limite'"
                    :disabled="busyRef === item.ref"
                    @click="approve(item, item.current)"
                  />
                </template>
                <NuxtButton
                  color="neutral"
                  variant="outline"
                  label="Outro número"
                  :disabled="busyRef === item.ref"
                  @click="openOther(item)"
                />
                <NuxtButton
                  v-if="decidedHere.includes(item.ref)"
                  color="neutral"
                  variant="ghost"
                  icon="i-lucide-undo-2"
                  label="Desfazer"
                  :loading="busyRef === item.ref"
                  @click="revert(item)"
                />
              </div>
            </NuxtCard>
          </li>
        </ol>
      </template>
    </section>
  </main>
</template>
