<script setup lang="ts">
// VINCULAR ESTE DISPOSITIVO A UM POSTO DE TRABALHO: uma vez por máquina, em qualquer app.
//
// Aparece para quem gere operadores, logado, num dispositivo que ainda não é posto.
// Depois disso o dispositivo abre sozinho e pede PIN, e ninguém precisa trazer senha
// de gestor para a loja abrir.
//
// É oferta, não parede: no notebook pessoal do gestor a resposta certa é "usar sem vincular",
// e obrigar a escolher ali criaria um posto onde não há posto. Quem não pode vincular
// (403) nem vê: a oferta se dispensa sozinha.
//
// Cada app lista os postos que fazem sentido nele (a Produção oferece salas; a
// Cozinha, estações e Expedição), mas o posto é um só para todos os apps. Toda
// palavra desta tela vem do servidor (`workstation_vocabulary.py`).
import { workstationRadioOptions } from "../presentation/workstation";

const props = defineProps<{
  /** Id do app (`surfaces/registry.json`). Omitido → a identidade do app. */
  surface?: string;
  /** `inline` preserva o trabalho visível e abre os passos num Slideover. */
  mode?: "modal" | "inline";
  /** Destino canônico para cadastrar postos quando ainda não existe opção. */
  emptyTo?: string;
}>();

// `dismiss` é o "Usar sem vincular" de quem podia vincular; `unavailable`, o 403 de quem não
// pode. O shell lembra só o primeiro: quem não pode hoje pode passar a poder.
const emit = defineEmits<{
  (e: "done"): void;
  (e: "dismiss"): void;
  (e: "unavailable"): void;
}>();

const {
  workstations,
  copy,
  allowed,
  loaded,
  busy,
  error,
  confirmFor,
  load,
  provision,
} = useStationProvision(props.surface);
const escolhido = ref("");
const open = ref(false);

onMounted(async () => {
  await load();
  // Sem permissão, não há oferta: o app segue como se ela não existisse.
  if (!allowed.value) {
    emit("unavailable");
    return;
  }
  if (workstations.value.length === 1)
    escolhido.value = workstations.value[0]!.ref;
});

const options = computed(() => workstationRadioOptions(workstations.value));
const escolhidoHint = computed(
  () => options.value.find((o) => o.value === escolhido.value)?.hint ?? "",
);

// A segunda palavra só vale para o caixa que o servidor avisou.
const pedeConfirmacao = computed(
  () => Boolean(confirmFor.value) && confirmFor.value === escolhido.value,
);

async function confirmar() {
  if (await provision(escolhido.value, { confirm: pedeConfirmacao.value }))
    emit("done");
}
// A orientação vertical oficial preserva a frase e põe a ação abaixo em toda largura.
</script>

<template>
  <template v-if="props.mode === 'inline' && loaded && allowed">
    <NuxtAlert
      color="neutral"
      variant="soft"
      icon="i-lucide-map-pin"
      :title="copy.setup_title"
      class="shrink-0"
      data-station-setup
    >
      <!-- No celular o convite é o título e os dois botões (F-16 do laudo do Gestor,
           #3170): com a explicação ele ocupava um quarto da tela. A explicação segue
           no painel que "Vincular" abre (a `description` do Slideover abaixo). -->
      <template #description>
        <span class="hidden sm:inline" data-station-setup-lead>{{
          options.length ? copy.setup_lead : copy.setup_empty
        }}</span>
      </template>
      <template #actions>
        <!-- No celular as duas ações dividem uma linha (F-16, #3170): uma embaixo da
             outra, o convite ocupava um quarto da tela. O bloco é a grade de duas
             colunas no celular e some do `sm` para cima (`sm:contents`), devolvendo os
             botões ao arranjo de sempre do alerta. O alerta fica sem ajuste por fora:
             a trava do Gestor (`canonicalPilot.guardrails`) só o admite nas peças que
             nomeia. Os botões ficam no tamanho `md` da suíte, o mesmo da ação de aviso
             (`alertActions`): o `xs` media 24 px de altura e errava o toque no
             celular (#2608, item 4). -->
        <div
          class="grid w-full grid-cols-2 gap-2 sm:contents"
          data-station-setup-actions
        >
          <NuxtButton
            v-if="options.length"
            color="neutral"
            variant="outline"
            :label="copy.setup_confirm"
            data-station-setup-open
            @click="open = true"
          />
          <NuxtButton
            v-else-if="emptyTo"
            color="neutral"
            variant="outline"
            icon="i-lucide-map-pin-plus"
            :label="copy.manage_title"
            :to="emptyTo"
            data-station-setup-empty-link
          />
          <NuxtButton
            color="neutral"
            variant="outline"
            label="Agora não"
            data-station-setup-dismiss
            @click="emit('dismiss')"
          />
        </div>
      </template>
    </NuxtAlert>

    <NuxtSlideover
      v-model:open="open"
      :title="copy.setup_title"
      :description="copy.setup_lead"
      data-station-setup-steps
    >
      <template #body>
        <div v-if="options.length" class="grid gap-3 text-left">
          <NuxtFormField
            :label="copy.setup_choice_label"
            :description="escolhidoHint"
          >
            <NuxtSelect
              v-model="escolhido"
              class="w-full"
              :items="options"
              value-key="value"
              label-key="label"
              :disabled="busy"
              data-station-setup-select
            />
          </NuxtFormField>
          <NuxtAlert
            v-if="error"
            :color="pedeConfirmacao ? 'warning' : 'error'"
            variant="subtle"
            :title="error"
          />
        </div>
        <p v-else class="text-sm text-muted" data-station-setup-empty>
          {{ copy.setup_empty }}
        </p>
      </template>
      <template #footer>
        <div class="grid w-full gap-2">
          <NuxtButton
            v-if="options.length"
            block
            :loading="busy"
            :disabled="!escolhido"
            :label="
              busy
                ? copy.setup_busy
                : pedeConfirmacao
                  ? copy.setup_confirm_shared
                  : copy.setup_confirm
            "
            data-station-setup-confirm
            @click="confirmar"
          />
          <NuxtButton
            block
            color="neutral"
            variant="outline"
            :label="copy.setup_dismiss"
            :disabled="busy"
            @click="emit('dismiss')"
          />
        </div>
      </template>
    </NuxtSlideover>
  </template>

  <NuxtModal
    v-else-if="loaded && allowed"
    :open="true"
    :dismissible="false"
    :close="false"
    :title="copy.setup_title"
    :description="copy.setup_lead"
    data-station-setup
  >
    <template #body>
      <div v-if="options.length" class="grid gap-2 text-left">
        <NuxtFormField
          :label="copy.setup_choice_label"
          :description="escolhidoHint"
        >
          <NuxtSelect
            v-model="escolhido"
            class="w-full"
            :items="options"
            value-key="value"
            label-key="label"
            :disabled="busy"
            data-station-setup-select
          />
        </NuxtFormField>
        <NuxtAlert
          v-if="error"
          :color="pedeConfirmacao ? 'warning' : 'error'"
          variant="subtle"
          :title="error"
        />
      </div>
      <NuxtEmpty
        v-else
        icon="i-lucide-map-pin-off"
        :title="copy.setup_empty"
        data-station-setup-empty
      />
    </template>
    <template #footer>
      <div class="grid w-full gap-2">
        <NuxtButton
          v-if="options.length"
          block
          icon="i-lucide-check"
          :loading="busy"
          :disabled="busy || !escolhido"
          :label="
            busy
              ? copy.setup_busy
              : pedeConfirmacao
                ? copy.setup_confirm_shared
                : copy.setup_confirm
          "
          data-station-setup-confirm
          @click="confirmar"
        />
        <NuxtButton
          block
          color="neutral"
          variant="outline"
          :disabled="busy"
          :label="copy.setup_dismiss"
          data-station-setup-dismiss
          @click="emit('dismiss')"
        />
      </div>
    </template>
  </NuxtModal>
</template>
