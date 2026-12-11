<script setup lang="ts">
import { alertActions } from "../../../../operator-kit/app/utils/alertActions";
// Nova receita (/recipes/new) — três portas na mesma tela: Anotação (colar texto),
// Foto (câmera/arquivo, redimensionada no navegador) e Manual (editor vazio). As
// duas primeiras leem por POST recipes/capture/ e mostram o rascunho lido —
// nome, língua, rendimento, ingredientes casados com candidatos, papel — para o
// padeiro conferir antes de "Continuar no editor", que cria a entry + versão em
// rascunho (POST recipes/) e navega para /recipes/<ref>/edit. Sem leitura
// automática no ambiente (503), a tela diz isso e aponta a porta manual.
import type { CaptureItemProjection, IngredientOptionProjection, VersionPayload } from "~/types/recipeBook";
import { CAPTURE_UNAVAILABLE_MESSAGE } from "~/composables/useRecipeCapture";
import {
  KIND_OPTIONS,
  ROLE_OPTIONS,
  YIELD_UNIT_OPTIONS,
  emptyFormula,
  formulaFromDraft,
  yieldNumberFromServed,
  yieldPayload,
} from "~/presentation/recipeBook";
import { joinQty } from "~/presentation/production";
import { quantityRule, type QuantityUnit } from "~/utils/quantity";

useHead({ title: "Nova receita" });

type Door = "note" | "photo" | "manual";
const route = useRoute();
const door = ref<Door>(route.query.door === "manual" ? "manual" : route.query.door === "photo" ? "photo" : "note");
// As três portas são escolha exclusiva da mesma tela: `NuxtTabs` sem conteúdo.
const doors: { value: Door; label: string; icon: string }[] = [
  { value: "note", label: "Anotação", icon: "i-lucide-notebook-pen" },
  { value: "photo", label: "Foto", icon: "i-lucide-camera" },
  { value: "manual", label: "Manual", icon: "i-lucide-pencil" },
];
const doorChoice = computed({
  get: () => door.value,
  set: (value: string | number) => {
    door.value = value as Door;
  },
});

const {
  canView,
  canEdit,
  captureAvailable,
  pending: accessPending,
  error: accessError,
  refresh: refreshAccess,
} = useRecipeBookAccess();
const { creating, createEntry } = useRecipeBook(ref(""), ref(""), ref(false));
const capture = useRecipeCapture();

// ── Anotação ────────────────────────────────────────────────────────────────
const noteText = ref("");
const languageHint = ref("");

async function readNote() {
  const draft = await capture.captureText(noteText.value.trim(), languageHint.value.trim());
  if (draft) seedDraft(draft.items, "note");
}

// ── Foto ────────────────────────────────────────────────────────────────────
const photoFile = ref<File | null>(null);
const photoPreview = ref("");

function onPhotoChange(event: Event) {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0] ?? null;
  if (photoPreview.value) URL.revokeObjectURL(photoPreview.value);
  photoFile.value = file;
  photoPreview.value = file ? URL.createObjectURL(file) : "";
}

async function readPhoto() {
  if (!photoFile.value) return;
  const draft = await capture.captureImage(photoFile.value, languageHint.value.trim());
  if (draft) seedDraft(draft.items, "photo");
}

onBeforeUnmount(() => {
  if (photoPreview.value) URL.revokeObjectURL(photoPreview.value);
});

// ── Rascunho lido (conferência antes do editor) ─────────────────────────────
// Cópia local editável: o padeiro troca o insumo entre os candidatos e o papel;
// o nome/rendimento também são dele. O `draft` do composable fica intacto: é a
// receita COMO FOI LIDA, e vira `origin` na versão.
const draftName = ref("");
const draftKind = ref("other");
const draftYieldQuantity = ref<number | null>(null);
const draftYieldUnit = ref("g");
const draftItems = ref<CaptureItemProjection[]>([]);
const draftSource = ref<"note" | "photo">("note");

function seedDraft(items: CaptureItemProjection[], source: "note" | "photo") {
  const draft = capture.draft.value;
  draftName.value = draft?.name ?? "";
  draftKind.value = draft?.kind && KIND_OPTIONS.some((option) => option.value === draft.kind) ? draft.kind : "other";
  draftYieldQuantity.value = yieldNumberFromServed(draft?.yield_quantity);
  draftYieldUnit.value = draft?.yield_unit || "g";
  draftItems.value = items.map((item) => ({ ...item, candidates: [...(item.candidates ?? [])] }));
  draftSource.value = source;
}

function candidateFor(item: CaptureItemProjection): IngredientOptionProjection | null {
  return item.candidates.find((candidate) => candidate.sku === item.sku) ?? null;
}

function chooseCandidate(index: number, sku: string) {
  const item = draftItems.value[index];
  if (!item) return;
  const candidate = item.candidates.find((option) => option.sku === sku);
  draftItems.value = draftItems.value.map((row, i) =>
    i === index ? { ...row, sku, role: candidate?.role && row.role === "other" ? candidate.role : row.role } : row,
  );
}

function setRole(index: number, role: string) {
  draftItems.value = draftItems.value.map((row, i) => (i === index ? { ...row, role } : row));
}

const unmatchedCount = computed(() => draftItems.value.filter((item) => !item.sku).length);
const draftError = ref("");

async function continueToEditor() {
  const draft = capture.draft.value;
  if (!draft) return;
  const name = draftName.value.trim();
  if (!name) {
    draftError.value = "Dê um nome à receita.";
    return;
  }
  draftError.value = "";
  const formula = formulaFromDraft({ ...draft, items: draftItems.value });
  const version: VersionPayload = {
    formula,
    yield_quantity: yieldPayload(draftYieldQuantity.value),
    yield_unit: draftYieldUnit.value,
    steps: (draft.steps ?? []).map((name) => ({ name })),
    notes: "",
    label: draftSource.value === "photo" ? "Lida de foto" : "Lida de anotação",
    origin: {
      kind: draftSource.value,
      language: draft.language,
      text: draftSource.value === "note" ? noteText.value : "",
      yield_quantity: draft.yield_quantity,
      yield_unit: draft.yield_unit,
      items: draft.items.map((item) => ({
        name: item.name,
        original_text: item.original_text,
        quantity: item.quantity,
        unit: item.unit,
      })),
      steps: draft.steps ?? [],
    },
    source: {
      kind: draftSource.value,
      language: draft.language,
      ...(draftSource.value === "note" ? { text: noteText.value } : {}),
      ...(draftSource.value === "photo" && photoFile.value ? { image_name: photoFile.value.name } : {}),
    },
  };
  const result = await createEntry({ name, kind: draftKind.value, output_sku: "", notes: draft.notes ?? "", version });
  if (result.ok && result.entry) await navigateTo(`/recipes/${result.entry.ref}/edit`);
  else if (result.message) draftError.value = result.message;
}

// ── Manual ──────────────────────────────────────────────────────────────────
const manualName = ref("");
const manualKind = ref("bread");
const manualYieldQuantity = ref<number | null>(1);
const manualYieldUnit = ref("g");
// A régua do campo vem da unidade (g sem decimais, kg com três); unidade lida fora
// da lista (foto, anotação) cai na régua do grama em vez de quebrar o campo.
const yieldRuleOf = (unit: string) => quantityRule(unit as QuantityUnit) ?? quantityRule("g");
const draftYieldRule = computed(() => yieldRuleOf(draftYieldUnit.value));
const manualYieldRule = computed(() => yieldRuleOf(manualYieldUnit.value));
const manualError = ref("");

async function startManual() {
  const name = manualName.value.trim();
  if (!name) {
    manualError.value = "Dê um nome à receita.";
    return;
  }
  manualError.value = "";
  const result = await createEntry({
    name,
    kind: manualKind.value,
    output_sku: "",
    notes: "",
    version: {
      formula: emptyFormula(manualKind.value === "bread" || manualKind.value === "viennoiserie" ? "flour" : "total"),
      yield_quantity: yieldPayload(manualYieldQuantity.value),
      yield_unit: manualYieldUnit.value,
      steps: [],
      source: { kind: "manual" },
    },
  });
  if (result.ok && result.entry) await navigateTo(`/recipes/${result.entry.ref}/edit`);
  else if (result.message) manualError.value = result.message;
}

const showUnavailable = computed(
  () => capture.unavailable.value || (!accessPending.value && !captureAvailable.value),
);
const hasDraft = computed(() => capture.state.value === "done" && !!capture.draft.value);
// Listas curtas e fixas: `NuxtSelect`. O insumo de cada ingrediente lido: `NuxtSelectMenu`.
const kinds: { value: string; label: string }[] = [...KIND_OPTIONS];
const yieldUnits = [...YIELD_UNIT_OPTIONS];
const roles: { value: string; label: string }[] = [...ROLE_OPTIONS];
const NO_SKU = "__none__";
function candidateItems(item: { candidates: { sku: string; name: string }[] }) {
  return [
    { value: NO_SKU, label: "Sem insumo (casar no editor)" },
    ...item.candidates.map((candidate) => ({ value: candidate.sku, label: `${candidate.name} · ${candidate.sku}` })),
  ];
}
const draftColumns = [
  { id: "ingredient", header: "Ingrediente lido", enableHiding: false },
  { id: "quantity", header: "Qtd", meta: { class: { th: "text-right", td: "text-right tabular-nums whitespace-nowrap" } } },
  { id: "sku", header: "Insumo" },
  { id: "role", header: "Papel" },
];
const touch = useTouchPointer();
</script>

<template>
  <main class="flex min-h-0 flex-1 flex-col">
    <RecipeHeader title="Nova receita" back="/recipes" hide-refresh />

    <section v-if="accessPending" class="grid flex-1 place-items-center p-6 text-center">
      <p class="text-sm text-muted-foreground" role="status">Conferindo seu acesso às receitas.</p>
    </section>

    <section v-else-if="accessError" class="grid flex-1 place-items-center p-6 text-center">
      <div class="grid max-w-md gap-2 rounded-md border border-dashed p-10">
        <Icon name="lucide:cloud-off" class="mx-auto size-8 text-muted-foreground" />
        <p class="text-base font-semibold">Não foi possível conferir seu acesso</p>
        <p class="text-sm text-muted-foreground">
          Tente de novo. Se continuar, avise quem administra a loja.
        </p>
        <NuxtButton
          class="mx-auto mt-1"
          color="neutral"
          variant="outline"
          icon="i-lucide-refresh-cw"
          label="Tentar de novo"
          @click="refreshAccess()"
        />
        <NuxtLink to="/" class="text-sm text-primary underline-offset-2 hover:underline"
          >Voltar para a produção</NuxtLink
        >
      </div>
    </section>

    <section v-else-if="!canView" class="grid flex-1 place-items-center p-6 text-center">
      <div class="grid max-w-md gap-2 rounded-md border border-dashed p-10">
        <Icon name="lucide:lock" class="mx-auto size-8 text-muted-foreground" />
        <p class="text-base font-semibold">Seu acesso não inclui as receitas</p>
        <p class="text-sm text-muted-foreground">Peça a liberação a quem administra a loja.</p>
        <NuxtLink to="/" class="mt-1 text-sm text-primary underline-offset-2 hover:underline"
          >Voltar para a produção</NuxtLink
        >
      </div>
    </section>

    <section v-else-if="!canEdit" class="grid flex-1 place-items-center p-6 text-center">
      <div class="grid max-w-md gap-2 rounded-md border border-dashed p-10">
        <Icon name="lucide:lock" class="mx-auto size-8 text-muted-foreground" />
        <p class="text-base font-semibold">Só leitura</p>
        <p class="text-sm text-muted-foreground">
          Só a gestão da produção cria ficha técnica. Daqui você consulta as receitas da casa.
        </p>
        <NuxtLink to="/recipes" class="mt-1 text-sm text-primary underline-offset-2 hover:underline"
          >Voltar às receitas</NuxtLink
        >
      </div>
    </section>

    <section v-else class="min-h-0 flex-1 overflow-auto p-3 md:p-4">
      <div class="mx-auto grid max-w-4xl gap-4">
        <NuxtTabs
          v-model="doorChoice"
          :items="doors"
          :content="false"
          variant="pill"
          class="w-fit"
          aria-label="Como entrar a receita"
        />

        <!-- ── Anotação / Foto: entrada ──────────────────────────────────── -->
        <template v-if="door !== 'manual'">
          <NuxtAlert
            v-if="showUnavailable"
            color="info"
            variant="subtle"
            icon="i-lucide-sparkles"
            :title="CAPTURE_UNAVAILABLE_MESSAGE"
            :actions="alertActions('info', [{ label: 'Preencher à mão', icon: 'i-lucide-pencil', onClick: () => (door = 'manual') }])"
          />

          <template v-else-if="!hasDraft">
            <div v-if="door === 'note'" class="grid gap-2 rounded-md border bg-card p-4">
              <label class="grid gap-1 text-sm font-medium">
                Cole ou digite a receita, em qualquer língua
                <NuxtTextarea
                  v-model="noteText"
                  :rows="10"
                  class="w-full"
                  placeholder="Ex.: Pain de campagne: 1 kg farine T65, 700 g eau, 20 g sel, 200 g levain…"
                />
              </label>
              <div class="flex flex-wrap items-end gap-3">
                <label class="grid gap-1 text-xs font-medium text-muted-foreground">
                  Língua (opcional)
                  <NuxtInput
                    v-model="languageHint"
                    type="text"
                    placeholder="pt, fr, en, ja…"
                    class="w-32"
                  />
                </label>
                <NuxtButton
                  class="ml-auto"
                  icon="i-lucide-sparkles"
                  :loading="capture.reading.value"
                  :label="capture.reading.value ? 'Lendo…' : 'Ler anotação'"
                  :disabled="!noteText.trim()"
                  @click="readNote"
                />
              </div>
            </div>

            <div v-else class="grid gap-3 rounded-md border bg-card p-4">
              <label class="grid gap-1 text-sm font-medium">
                Foto da ficha ou do caderno
                <!-- Arquivo usa o seletor nativo do navegador (o valor de um campo de arquivo não se reatribui por código). -->
                <input
                  type="file"
                  accept="image/*"
                  capture="environment"
                  class="block min-h-8 w-full rounded-md text-sm text-muted-foreground outline-none file:mr-3 file:rounded-md file:border file:bg-background file:px-3 file:py-1.5 file:text-sm file:font-medium file:text-foreground focus-visible:ring-[3px] focus-visible:ring-ring/50"
                  @change="onPhotoChange"
                />
              </label>
              <img
                v-if="photoPreview"
                :src="photoPreview"
                alt="Prévia da foto escolhida"
                class="max-h-72 w-auto rounded-md border object-contain"
              />
              <p class="text-xs text-muted-foreground">
                A foto é reduzida neste dispositivo antes de subir (até 1600 px no maior lado).
              </p>
              <div class="flex flex-wrap items-end gap-3">
                <label class="grid gap-1 text-xs font-medium text-muted-foreground">
                  Língua (opcional)
                  <NuxtInput
                    v-model="languageHint"
                    type="text"
                    placeholder="pt, fr, en, ja…"
                    class="w-32"
                  />
                </label>
                <NuxtButton
                  class="ml-auto"
                  icon="i-lucide-sparkles"
                  :loading="capture.reading.value"
                  :label="capture.reading.value ? 'Lendo…' : 'Ler foto'"
                  :disabled="!photoFile"
                  @click="readPhoto"
                />
              </div>
            </div>

            <NuxtAlert
              v-if="capture.state.value === 'error'"
              color="error"
              variant="subtle"
              icon="i-lucide-cloud-off"
              :title="capture.error.value"
              :actions="alertActions('error', [{ label: 'Preencher à mão', onClick: () => (door = 'manual') }])"
            />
          </template>

          <!-- ── Rascunho lido: conferência ────────────────────────────── -->
          <div v-else class="grid gap-4">
            <div class="grid gap-3 rounded-md border bg-card p-4">
              <div class="flex flex-wrap items-center gap-2">
                <h2 class="text-lg font-semibold">O que foi lido</h2>
                <NuxtBadge
                  v-if="capture.draft.value?.language"
                  color="neutral"
                  :label="`Língua: ${capture.draft.value.language}`"
                />
                <NuxtButton class="ml-auto" color="neutral" variant="ghost" label="Ler outra" @click="capture.reset()" />
              </div>
              <div class="grid gap-3 sm:grid-cols-[1fr_auto_auto]">
                <label class="grid gap-1 text-xs font-medium text-muted-foreground">
                  Nome
                  <NuxtInput
                    v-model="draftName"
                    type="text"
                    class="w-full"
                  />
                </label>
                <label class="grid gap-1 text-xs font-medium text-muted-foreground">
                  Tipo
                  <NuxtSelect v-model="draftKind" :items="kinds" value-key="value" class="w-44" aria-label="Tipo" />
                </label>
                <label class="grid gap-1 text-xs font-medium text-muted-foreground">
                  Rendimento
                  <span class="flex items-center gap-1">
                    <NuxtInputNumber
                      v-model="draftYieldQuantity"
                      :min="draftYieldRule.min"
                      :step="draftYieldRule.step"
                      :format-options="{ maximumFractionDigits: draftYieldRule.maximumFractionDigits }"
                      locale="pt-BR"
                      class="w-32"
                      :ui="{ base: 'tabular-nums' }"
                      aria-label="Quantidade do rendimento"
                    />
                    <NuxtSelect v-model="draftYieldUnit" :items="yieldUnits" class="w-24" aria-label="Unidade do rendimento" />
                  </span>
                </label>
              </div>
            </div>

            <OperatorTable
              :data="draftItems"
              :columns="draftColumns"
              :row-key="(item) => `${item.name}-${draftItems.indexOf(item)}`"
              pinned="ingredient"
              empty-title="Nenhum ingrediente foi lido. Continue no editor e preencha à mão."
              caption="Ingredientes lidos do rascunho"
            >
              <template #ingredient-cell="{ row }">
                <span class="block font-medium">{{ row.original.name }}</span>
                <span
                  v-if="row.original.original_text && row.original.original_text !== row.original.name"
                  class="block text-xs text-muted-foreground"
                  >{{ row.original.original_text }}</span
                >
              </template>
              <template #quantity-cell="{ row }">{{ joinQty(row.original.quantity, row.original.unit) }}</template>
              <template #sku-cell="{ row }">
                <NuxtSelectMenu
                  :model-value="row.original.sku || NO_SKU"
                  :items="candidateItems(row.original)"
                  value-key="value"
                  class="w-56"
                  :color="row.original.sku ? 'primary' : 'warning'"
                  :highlight="!row.original.sku"
                  :search-input="{ autofocus: !touch, placeholder: 'Buscar insumo' }"
                  :aria-label="`Insumo para ${row.original.name}`"
                  @update:model-value="(sku: string) => chooseCandidate(draftItems.indexOf(row.original), sku === NO_SKU ? '' : sku)"
                />
                <span
                  v-if="candidateFor(row.original) && row.original.match_confidence"
                  class="mt-0.5 block text-xs text-muted-foreground"
                  >Confiança {{ row.original.match_confidence }}</span
                >
              </template>
              <template #role-cell="{ row }">
                <NuxtSelect
                  :model-value="row.original.role"
                  :items="roles"
                  value-key="value"
                  class="w-36"
                  :aria-label="`Papel de ${row.original.name}`"
                  @update:model-value="(role: string) => setRole(draftItems.indexOf(row.original), role)"
                />
              </template>
            </OperatorTable>

            <div v-if="capture.draft.value?.steps?.length" class="rounded-md border bg-card p-4">
              <p class="mb-1 text-xs font-medium uppercase tracking-wider text-muted-foreground">Etapas lidas</p>
              <ol class="list-decimal space-y-0.5 pl-5 text-sm">
                <li v-for="(step, index) in capture.draft.value.steps" :key="index">{{ step }}</li>
              </ol>
            </div>

            <div class="flex flex-wrap items-center gap-3">
              <p class="text-sm text-muted-foreground">
                <template v-if="unmatchedCount">{{ unmatchedCount }} sem insumo. Dá para casar no editor.</template>
                <template v-else>Todos os ingredientes têm insumo.</template>
              </p>
              <p v-if="draftError" class="text-sm text-destructive">{{ draftError }}</p>
              <NuxtButton
                class="ml-auto"
                icon="i-lucide-arrow-right"
                :loading="creating"
                :label="creating ? 'Criando…' : 'Continuar no editor'"
                @click="continueToEditor"
              />
            </div>
          </div>
        </template>

        <!-- ── Manual: direto ao editor vazio ────────────────────────────── -->
        <div v-else class="grid gap-3 rounded-md border bg-card p-4">
          <p class="text-sm text-muted-foreground">
            Dê um nome e um tipo; a fórmula você monta no editor, com a prévia da lente ao lado.
          </p>
          <div class="grid gap-3 sm:grid-cols-[1fr_auto_auto]">
            <label class="grid gap-1 text-xs font-medium text-muted-foreground">
              Nome
              <NuxtInput
                v-model="manualName"
                type="text"
                class="w-full"
                placeholder="Ex.: Pão de campanha"
                @keydown.enter="startManual"
              />
            </label>
            <label class="grid gap-1 text-xs font-medium text-muted-foreground">
              Tipo
              <NuxtSelect v-model="manualKind" :items="kinds" value-key="value" class="w-44" aria-label="Tipo" />
            </label>
            <label class="grid gap-1 text-xs font-medium text-muted-foreground">
              Rendimento
              <span class="flex items-center gap-1">
                <NuxtInputNumber
                  v-model="manualYieldQuantity"
                  :min="manualYieldRule.min"
                  :step="manualYieldRule.step"
                  :format-options="{ maximumFractionDigits: manualYieldRule.maximumFractionDigits }"
                  locale="pt-BR"
                  class="w-32"
                  :ui="{ base: 'tabular-nums' }"
                  aria-label="Quantidade do rendimento"
                />
                <NuxtSelect v-model="manualYieldUnit" :items="yieldUnits" class="w-24" aria-label="Unidade do rendimento" />
              </span>
            </label>
          </div>
          <div class="flex flex-wrap items-center gap-3">
            <p v-if="manualError" class="text-sm text-destructive">{{ manualError }}</p>
            <NuxtButton
              class="ml-auto"
              icon="i-lucide-arrow-right"
              :loading="creating"
              :label="creating ? 'Criando…' : 'Abrir o editor'"
              @click="startManual"
            />
          </div>
        </div>
      </div>
    </section>
  </main>
</template>
