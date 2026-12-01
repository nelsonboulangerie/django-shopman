<script setup lang="ts">
import type { ShellResponse } from '~/types/shopman'
import { STOREFRONT_SHELL_KEY } from '~/composables/useStorefrontShell'

// O SELO da versão de teste da equipe (DEV-2026-096): um cartão no rodapé, para quem é
// da equipe saber que está vendo novidades em teste e poder ver a loja de sempre. Mora
// SÓ no rodapé (dono, 01/12): no topo das páginas ele interferia no fluxo em análise.
//
// Quem decide é o servidor: o selo só existe quando o shell traz `team_preview`, que sai
// apenas para quem vê (ou veria) uma versão fora do padrão POR SER DA EQUIPE. Cliente
// comum e anônimo não recebem o campo, e aqui nada aparece. A frase e o rótulo do botão
// vêm prontos do servidor, sem código de experimento.
//
// O botão é um comando no servidor (`POST`/`DELETE /api/v1/storefront/experience/opt-out/`,
// a escolha mora na sessão até a pessoa sair) e depois a loja relê o shell: a versão nova
// chega a toda tela pelo mesmo `useExperience` de sempre.

const { data } = useNuxtData<ShellResponse>(STOREFRONT_SHELL_KEY)
const preview = computed(() => data.value?.shell?.team_preview ?? null)

// A releitura é a do próprio shell (`refresh:manual`): o `refreshNuxtData` dispara com
// `refresh:hook`, e o `getCachedData` do shell devolveria a cópia já carregada.
const { refresh: refreshShell } = useStorefrontShell()

const apiPath = useShopmanApiPath()
const csrfHeaders = useShopmanCsrfHeaders()
const switching = ref(false)

async function switchVersion () {
  const current = preview.value
  if (!current || switching.value) return
  switching.value = true
  try {
    await $fetch(apiPath('/api/v1/storefront/experience/opt-out/'), {
      method: current.opted_out ? 'DELETE' : 'POST',
      headers: await csrfHeaders(),
      credentials: 'include'
    })
    await refreshShell({ dedupe: 'cancel' })
  } catch (e) {
    if (import.meta.client) useSonner.error(errorDetail(e, 'Não foi possível trocar a versão. Tente de novo.'))
  } finally {
    switching.value = false
  }
}
</script>

<template>
  <div
    v-if="preview"
    data-team-preview
    class="flex flex-col gap-3 rounded-lg border border-current/20 bg-current/5 p-4 text-left sm:flex-row sm:items-center sm:justify-between"
  >
    <div class="flex min-w-0 items-start gap-3">
      <Icon name="lucide:flask-conical" class="mt-0.5 size-4 shrink-0 opacity-80" />
      <p class="text-sm leading-6 opacity-90">{{ preview.message }}</p>
    </div>
    <UiButton
      variant="outline"
      size="sm"
      data-team-preview-action
      class="shrink-0 border-current/40 bg-transparent text-current hover:bg-current/10 hover:text-current"
      :disabled="switching"
      @click="switchVersion"
    >
      {{ preview.action_label }}
    </UiButton>
  </div>
</template>
