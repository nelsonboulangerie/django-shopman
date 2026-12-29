<script setup lang="ts">
// Limites por dia (/recipes/limits): o número sai do que a casa já vendeu, a conta fica escrita no cartão, e nada vale sem o toque do gerente ou do dono (n29-mais-de-99).
import type { DailyLimitProjection } from "~/types/recipeBook";

useHead({ title: "Limites por dia" });

const { items, forbidden, pending, error, refresh, decide, undo, busy, failures } = useDailyLimits();

/** O que cada item tem digitado em "Outro número". Existir aqui é o formulário dele estar aberto. */
const drafts = ref<Record<string, string | undefined>>({});
/** A decisão tomada nesta visita: só ela oferece Desfazer, e só enquanto for a que o cartão mostra. */
const decidedHere = ref<Record<string, string>>({});

const waiting = computed(() => items.value.filter((item) => item.status === "pending").length);
const subtitle = computed(() => (items.value.length ? `${waiting.value} a aprovar` : ""));
const saving = computed(() => Object.values(busy.value).some(Boolean));
/** Preso só o item que grava. Atualizar prende todos: a leitura velha apagaria a decisão nova. */
const locked = (item: DailyLimitProjection) => pending.value || !!busy.value[item.ref];

const problem = (item: DailyLimitProjection) => limitProblem(drafts.value[item.ref] ?? "");
const openOther = (item: DailyLimitProjection) => (drafts.value[item.ref] = item.suggested ?? item.current ?? "");

async function approve(item: DailyLimitProjection, limit: string | null) {
  const saved = await decide(item, limit);
  if (!saved) return;
  drafts.value[item.ref] = undefined;
  decidedHere.value[item.ref] = saved.decided_display;
}
</script>

<template>
  <main class="flex min-h-0 flex-1 flex-col">
    <RecipeHeader title="Limites por dia" :subtitle="subtitle" back="/recipes" :pending="pending || saving" @refresh="saving || refresh()" />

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

              <p v-if="!item.on_sale" class="text-sm font-medium">Este item saiu de venda. O limite ficou gravado na ficha.</p>
              <p v-if="failures[item.ref]" role="alert" class="text-sm font-medium text-error">{{ failures[item.ref] }}</p>

              <form
                v-if="drafts[item.ref] !== undefined"
                class="flex flex-wrap items-center gap-2 pt-1"
                @submit.prevent="problem(item) || approve(item, drafts[item.ref]!.trim())"
              >
                <NuxtFormField label="Limite por dia" :error="drafts[item.ref] ? problem(item) : ''" class="w-full">
                  <NuxtInput v-model="drafts[item.ref]" inputmode="decimal" class="w-36" :disabled="locked(item)" />
                </NuxtFormField>
                <NuxtButton type="submit" label="Aprovar este número" :loading="busy[item.ref]" :disabled="locked(item) || !!problem(item)" />
                <NuxtButton color="neutral" variant="outline" label="Voltar" :disabled="locked(item)" @click="drafts[item.ref] = undefined" />
              </form>
              <div v-else class="flex flex-wrap items-center gap-2 pt-1">
                <template v-if="item.status === 'pending'">
                  <NuxtButton
                    v-if="item.suggested && item.suggested !== item.current"
                    :label="`Aprovar ${item.suggested}`"
                    :loading="busy[item.ref]"
                    :disabled="locked(item)"
                    @click="approve(item, item.suggested)"
                  />
                  <NuxtButton
                    :color="item.suggested === item.current ? 'primary' : 'neutral'"
                    :variant="item.suggested === item.current ? 'solid' : 'outline'"
                    :label="item.current ? `Manter ${item.current}` : 'Manter sem limite'"
                    :disabled="locked(item)"
                    @click="approve(item, item.current)"
                  />
                </template>
                <NuxtButton
                  color="neutral"
                  variant="outline"
                  label="Outro número"
                  :disabled="locked(item)"
                  @click="openOther(item)"
                />
                <NuxtButton
                  v-if="decidedHere[item.ref] && decidedHere[item.ref] === item.decided_display"
                  color="neutral"
                  variant="ghost"
                  icon="i-lucide-undo-2"
                  label="Desfazer"
                  :disabled="locked(item)"
                  @click="undo(item)"
                />
              </div>
            </NuxtCard>
          </li>
        </ol>
      </template>
    </section>
  </main>
</template>
