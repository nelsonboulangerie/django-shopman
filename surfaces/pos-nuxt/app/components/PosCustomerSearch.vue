<script setup lang="ts">
// Shared customer search (Odoo-style get-or-create entry point): one field
// matches any unique key (name/phone/CPF/email), debounced, returning a list to
// pick from. Picking fills the cart + runs the full lookup by ref.
//
// A TECLA E O BOTÃO FAZEM A MESMA COISA, E ELA TEM NOME: o Enter decide pela
// regra pura de `presentation/customerSearch` — 1 resultado seleciona; N
// seleciona o destacado (↑/↓ navegam, padrão combobox); 0 + CPF válido
// cria/resolve direto; 0 + telefone transfere a query para o cadastro novo; 0 +
// nome cadastra SÓ COM O NOME; com cadastro associado e campo vazio, conclui.
//
// ⚠️ Sem resultado, o ato aparece como BOTÃO, com o rótulo dizendo o que vai
// acontecer e o `<kbd>Enter</kbd>` de affordance ao lado. A copy anterior
// falava do MECANISMO ("Enter preenche o cadastro novo com o que você
// digitou"), e quem está com o cliente na frente não lê isso como instrução.
// Used by both the comanda header and the payment screen's customer modal.
import type { POSCustomerSearchResult } from "~/types/pos";
import {
  cpfHint,
  customerSearchPlaceholder,
  enterAction,
  enterActionCaveat,
  enterActionLabel,
  formatPhoneDisplay,
  maskQueryIfCpf,
  moveHighlight,
} from "~/presentation/customerSearch";

const props = defineProps<{
  results: POSCustomerSearchResult[];
  busy: boolean;
  /** A busca falhou: a frase vem pronta (`customerSearchErrorMessage`). Vazio
   *  quando a última busca respondeu. Com erro, a tela NUNCA diz "nenhum
   *  cadastro" nem oferece cadastrar: não buscar não é não existir (P1-8). */
  error?: string;
  /** Já existe cadastro ASSOCIADO (com ref): Enter com o campo vazio conclui. */
  hasCustomerRef?: boolean;
  /** Nome já no formulário e ainda sem cadastro — a criação pendente, que o
   *  Enter com o campo vazio passa a NOMEAR em vez de executar de inércia. */
  pendingName?: string;
  /** Dentro de outro cartão (o assistente da encomenda, #2578): a lista é cartão `soft`, sem borda (D1). */
  nested?: boolean;
}>();
const NuxtCard = resolveComponent("NuxtCard");

const emit = defineEmits<{
  search: [string];
  select: [POSCustomerSearchResult];
  /** 0 resultados + CPF válido: criar/resolver direto pelo documento. */
  resolveCpf: [string];
  /** 0 resultados + telefone: levar o número ao cadastro novo. */
  transfer: [{ field: "phone"; value: string }];
  /** Cadastrar só com o nome — ato NOMEADO, oferecido como botão visível. */
  createNameOnly: [string];
  /** Cadastro já associado + Enter no campo vazio: concluir e fechar. */
  conclude: [];
}>();

const query = ref("");
const highlighted = ref(0);
// Enter durante a busca apenas antecipa o pedido. Um resultado que ainda não
// estava visível precisa de uma nova escolha quando chegar.
let timer: ReturnType<typeof setTimeout> | null = null;
// O termo mudou e a busca dele ainda não voltou. Enquanto isso, a lista na tela
// é de OUTRO termo: mostrá-la (com o Enter pronto) colava o cliente errado, e o
// "Nenhum cadastro" oferecia cadastrar quem existe (beta test de 05/11/2026).
const debouncing = ref(false);
const searching = computed(() => debouncing.value || props.busy);

watch(query, (q) => {
  const masked = maskQueryIfCpf(q);
  if (masked !== q) {
    // Idempotente: o watch roda de novo com o valor mascarado e agenda a busca.
    query.value = masked;
    return;
  }
  highlighted.value = 0;
  if (timer) clearTimeout(timer);
  debouncing.value = q.trim().length >= 2;
  timer = setTimeout(() => {
    timer = null;
    debouncing.value = false;
    emit("search", q);
  }, 350);
});

watch(() => props.results, () => {
  highlighted.value = 0;
});

const hint = computed(() => cpfHint(query.value));

/** O ato pendente — a MESMA fonte para a tecla e para o botão visível. */
const pendingAction = computed(() => enterAction({
  query: query.value,
  resultsCount: props.results.length,
  highlightedIndex: highlighted.value,
  hasCustomerRef: Boolean(props.hasCustomerRef),
  pendingName: props.pendingName,
}));
const emptyStateLabel = computed(() => enterActionLabel(pendingAction.value));
const emptyStateCaveat = computed(() => enterActionCaveat(pendingAction.value));

function run(action: ReturnType<typeof enterAction>) {
  if (action.type === "pick") {
    const result = props.results[action.index];
    if (result) pick(result);
  } else if (action.type === "resolve_cpf") {
    query.value = "";
    emit("resolveCpf", action.cpf);
  } else if (action.type === "transfer") {
    query.value = "";
    emit("transfer", { field: action.field, value: action.value });
  } else if (action.type === "create_name_only") {
    query.value = "";
    emit("createNameOnly", action.name);
  } else if (action.type === "conclude") {
    emit("conclude");
  }
}

function decide() {
  run(pendingAction.value);
}

function onEnter(event: KeyboardEvent) {
  event.preventDefault();
  event.stopPropagation();
  // Flush do debounce: o Enter não espera os 350ms.
  if (timer) {
    clearTimeout(timer);
    timer = null;
    debouncing.value = false;
    emit("search", query.value);
    if (query.value.trim().length >= 2) {
      return;
    }
  } else if (props.busy) {
    return;
  }
  // A busca falhou: o Enter busca de novo (o botão visível faz o mesmo). Nunca
  // decide sobre uma lista que não veio, nem cadastra quem pode já existir.
  if (props.error && query.value.trim().length >= 2) {
    emit("search", query.value);
    return;
  }
  decide();
}

function onArrow(event: KeyboardEvent, delta: 1 | -1) {
  if (!props.results.length) return;
  event.preventDefault();
  highlighted.value = moveHighlight(highlighted.value, delta, props.results.length);
  if (import.meta.client) {
    document.getElementById(optionId(highlighted.value))?.scrollIntoView({ block: "nearest" });
  }
}

function optionId(index: number): string {
  return `pos-customer-option-${index}`;
}

function pick(result: POSCustomerSearchResult) {
  if (props.busy || timer) return;
  emit("select", result);
  query.value = "";
}

// Let the parent reset the field / place focus when its modal (re)opens.
const inputRef = ref<{ inputRef?: HTMLInputElement } | null>(null);
function reset() {
  query.value = "";
}
function resultContact(result: POSCustomerSearchResult): string {
  return [result.phone ? formatPhoneDisplay(result.phone) : "", result.document, result.email].filter(Boolean).join(" · ");
}
function focus() {
  inputRef.value?.inputRef?.focus();
}
/** A busca da venda ("produto, código, comanda ou cliente") chega aqui com o que
 *  o operador já digitou: o campo nasce preenchido e a procura já começa. */
function seed(value: string) {
  query.value = value;
}
// O convite pelo espaço que o campo tem (#2885): no celular a frase longa saía
// cortada ("Buscar por nome, telefone, CPF ou e…").
const fieldRef = useTemplateRef<HTMLElement>("fieldRef");
const { width: fieldWidth } = useElementSize(fieldRef);
const placeholder = computed(() => customerSearchPlaceholder(fieldWidth.value));
defineExpose({ reset, focus, seed });
onBeforeUnmount(() => {
  if (timer) clearTimeout(timer);
});
</script>

<template>
  <div class="grid gap-3">
    <div ref="fieldRef" class="relative">
      <Icon name="lucide:search" class="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
      <UiInput
        ref="inputRef"
        v-model="query"
        class="h-8 pl-10 text-base"
        :placeholder="placeholder"
        role="combobox"
        aria-expanded="true"
        aria-controls="pos-customer-search-listbox"
        :aria-activedescendant="results.length && !searching ? optionId(highlighted) : undefined"
        aria-label="Buscar cliente"
        @keydown.enter="onEnter"
        @keydown.down="onArrow($event, 1)"
        @keydown.up="onArrow($event, -1)"
      />
      <Icon v-if="busy" name="lucide:loader-circle" class="absolute right-3 top-1/2 size-4 -translate-y-1/2 animate-spin text-muted-foreground" />
    </div>
    <p v-if="hint === 'valid'" class="flex items-center gap-1.5 text-xs text-muted-foreground">
      <Icon name="lucide:id-card" class="size-3.5 shrink-0" />
      CPF válido.
    </p>
    <p v-else-if="hint === 'invalid'" class="flex items-center gap-1.5 text-xs text-destructive" role="status">
      <Icon name="lucide:triangle-alert" class="size-3.5 shrink-0" />
      CPF inválido: confira os dígitos.
    </p>

    <p
      v-if="searching && query.trim().length >= 2"
      class="flex items-center justify-center gap-1.5 text-center text-xs text-muted-foreground"
      role="status"
    >
      <Icon name="lucide:loader-circle" class="size-3.5 shrink-0 animate-spin" />
      Buscando…
    </p>
    <div
      v-else-if="error && query.trim().length >= 2"
      class="grid gap-2"
      data-customer-search-error
    >
      <p class="flex items-start justify-center gap-1.5 text-center text-xs text-destructive" role="alert">
        <Icon name="lucide:triangle-alert" class="mt-0.5 size-3.5 shrink-0" />
        <span class="min-w-0">{{ error }}</span>
      </p>
      <NuxtButton
        type="button"
        color="neutral" variant="outline"
        class="h-8 w-full justify-center gap-2 text-sm"
        @click="emit('search', query)"
      >
        <Icon name="lucide:rotate-cw" class="size-4 shrink-0" />
        Buscar de novo
        <OperatorKbd aria-hidden="true">Enter</OperatorKbd>
      </NuxtButton>
    </div>
    <component
      :is="nested ? NuxtCard : 'div'"
      v-else-if="results.length"
      id="pos-customer-search-listbox"
      role="listbox"
      aria-label="Clientes encontrados"
      v-bind="nested ? { variant: 'soft', ui: { body: 'grid max-h-56 gap-0.5 overflow-auto p-1 sm:p-1' } } : { class: 'grid max-h-56 gap-0.5 overflow-auto rounded-md border p-1' }"
    >
      <NuxtButton
        v-for="(result, index) in results"
        :key="result.ref"
        color="neutral"
        variant="ghost"
        :id="optionId(index)"
        role="option"
        :aria-selected="index === highlighted"
        :disabled="busy"
        class="flex items-center justify-between gap-2 rounded-md px-3 py-2 text-left transition hover:bg-accent font-normal"
        :class="index === highlighted ? 'bg-accent' : ''"
        @mousemove="highlighted = index"
        @click="pick(result)"
      >
        <span class="min-w-0">
          <span class="block truncate text-sm font-medium">{{ result.name || "Sem nome" }}</span>
          <span class="block truncate text-xs tabular-nums text-muted-foreground">{{ resultContact(result) }}</span>
        </span>
        <span class="flex shrink-0 items-center gap-1.5">
          <OperatorKbd v-if="index === highlighted"  aria-hidden="true">Enter</OperatorKbd>
          <Icon name="lucide:chevron-right" class="size-4 shrink-0 text-muted-foreground" />
        </span>
      </NuxtButton>
    </component>
    <!-- SEM RESULTADO: o que fazer agora vira BOTÃO, com o resultado no rótulo.
         O `<kbd>` é affordance da mesma ação — a tecla nunca promete outra
         coisa, porque as duas leem o mesmo `pendingAction`. -->
    <div v-else-if="query.trim().length >= 2" class="grid gap-2">
      <p class="text-center text-xs text-muted-foreground">
        {{ hint === "valid" ? "Nenhum cadastro com este CPF." : "Nenhum cadastro encontrado." }}
      </p>
      <NuxtButton
        v-if="emptyStateLabel"
        type="button"
        color="neutral" variant="outline"
        class="h-8 w-full justify-center gap-2 whitespace-normal text-sm"
        @click="run(pendingAction)"
      >
        <Icon name="lucide:user-round-plus" class="size-4 shrink-0" />
        <span class="min-w-0">{{ emptyStateLabel }}</span>
        <OperatorKbd aria-hidden="true">Enter</OperatorKbd>
      </NuxtButton>
      <p v-if="emptyStateCaveat" class="flex items-start gap-1.5 text-center text-xs text-muted-foreground">
        <Icon name="lucide:info" class="mt-0.5 size-3.5 shrink-0" />
        <span class="min-w-0 text-left">{{ emptyStateCaveat }}</span>
      </p>
    </div>
  </div>
</template>
