<script setup lang="ts">
import type { AddressListResponse, SavedAddressProjection } from '~/types/shopman'
import { addressSheetDescription, addressSheetTitle, isStepUpRequired } from '~/presentation/account'
import { savedAddressLines } from '~/presentation/address'
import { formatCount } from '~/utils/display'

definePageMeta({ middleware: 'account' })

type AddressMode = 'create' | 'edit'

const apiPath = useShopmanApiPath()
const csrfHeaders = useShopmanCsrfHeaders()
const requestHeaders = import.meta.server ? useRequestHeaders(['cookie']) : undefined

const addressSheetOpen = ref(false)
const addressMode = ref<AddressMode>('create')
const addressEditing = ref<SavedAddressProjection | null>(null)
const addressIssue = ref('')
const addressDeleteOpen = ref(false)
const addressDeleteCandidate = ref<SavedAddressProjection | null>(null)
const addressDeletePending = ref(false)
const addressDefaultPending = ref<Record<number, boolean>>({})

const { data: addressData, pending, refresh: refreshAddresses } = await useFetch<AddressListResponse>(apiPath('/api/v1/account/addresses/'), {
  credentials: 'include',
  headers: requestHeaders,
  query: { include: 'copy' },
  lazy: true
})
usePageContentPending(pending)

const addresses = computed(() => addressData.value?.addresses ?? [])
// Copy do vazio vem do registro omotenashi; o fallback cobre só o carregamento.
const emptyCopy = computed(() => addressData.value?.copy ?? {
  empty_title: 'Nenhum endereço salvo',
  empty_message: 'Adicione um endereço para finalizar a próxima entrega com menos passos.'
})

const sheetTitle = computed(() => addressSheetTitle(addressMode.value))
const sheetDescription = computed(() => addressSheetDescription(addressMode.value))

function openCreateAddress () {
  addressMode.value = 'create'
  addressEditing.value = null
  addressIssue.value = ''
  addressSheetOpen.value = true
}

function openEditAddress (address: SavedAddressProjection) {
  addressMode.value = 'edit'
  addressEditing.value = address
  addressIssue.value = ''
  addressSheetOpen.value = true
}

async function onAddressDone () {
  await refreshAddresses()
  addressSheetOpen.value = false
  addressEditing.value = null
}

// Endereço salvo numa sessão que só conhece o número (link encaminhado): a API pede o
// código no número da conta (#3451). A caixa do código guarda o gesto e o refaz uma vez
// quando o código confere; cancelar não muda nada.
const stepUpOpen = ref(false)
let stepUpRetry: (() => Promise<unknown>) | null = null

function askStepUp (e: unknown, retried: boolean, retry: () => Promise<unknown>): boolean {
  if (retried || !isStepUpRequired(e)) return false
  stepUpRetry = retry
  stepUpOpen.value = true
  return true
}

async function onStepUpConfirmed () {
  const retry = stepUpRetry
  stepUpRetry = null
  await retry?.()
}

async function setDefaultAddress (address: SavedAddressProjection, retried = false) {
  addressDefaultPending.value = { ...addressDefaultPending.value, [address.id]: true }
  try {
    await $fetch(apiPath(`/api/v1/account/addresses/${encodeURIComponent(address.id)}/?action=default`), {
      method: 'POST',
      headers: await csrfHeaders(),
      credentials: 'include',
      body: { action: 'default' }
    })
    await refreshAddresses()
  } catch (e) {
    if (askStepUp(e, retried, () => setDefaultAddress(address, true))) return
    // Sem isto a falha era muda: o cliente tocava em "Definir padrão", a lista voltava
    // igual, e ele tocava de novo. O `addressIssue` não serve aqui — ele só é renderizado
    // dentro do diálogo de remoção.
    if (import.meta.client) useSonner.error(errorDetail(e, 'Não conseguimos definir este endereço como padrão agora. Tente de novo.'))
  } finally {
    addressDefaultPending.value = omitKey(addressDefaultPending.value, address.id)
  }
}

function askDeleteAddress (address: SavedAddressProjection) {
  addressDeleteCandidate.value = address
  addressIssue.value = ''
  addressDeleteOpen.value = true
}

function deleteAddress () {
  return removeAddress(false)
}

async function removeAddress (retried: boolean) {
  const address = addressDeleteCandidate.value
  if (!address || addressDeletePending.value) return
  addressDeletePending.value = true
  addressIssue.value = ''
  try {
    await $fetch(apiPath(`/api/v1/account/addresses/${encodeURIComponent(address.id)}/`), {
      method: 'DELETE',
      headers: await csrfHeaders(),
      credentials: 'include'
    })
  } catch (e) {
    // A caixa "Remover endereço?" fica aberta enquanto o código é pedido.
    if (askStepUp(e, retried, () => removeAddress(true))) return false
    addressIssue.value = errorDetail(e, 'Não foi possível remover o endereço agora.')
    return false // a caixa fica aberta, com o erro nela (#4459)
  } finally {
    addressDeletePending.value = false
  }
  // Removido: a releitura é da lista, não da remoção; se falhar, não desdiz o que já foi feito.
  await refreshAddresses()
  addressDeleteOpen.value = false
  addressDeleteCandidate.value = null
}

useSeoMeta({ title: 'Endereços' })
</script>

<template>
  <main class="shop-section pt-0">
    <div class="shop-breadcrumb-bar mb-4">
      <div class="shop-container py-2">
        <UiBreadcrumbs :items="[{ label: 'Início', link: '/' }, { label: 'Conta', link: '/conta' }, { label: 'Endereços' }]" />
      </div>
    </div>
    <div class="shop-container shop-stack-block">

      <div class="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 class="shop-title">Endereços</h1>
          <p class="shop-muted">
            {{ pending ? 'Carregando…' : formatCount(addresses?.length || 0, 'endereço salvo', 'endereços salvos') }}
          </p>
        </div>
        <UiButton icon="lucide:plus" @click="openCreateAddress">Adicionar endereço</UiButton>
      </div>

      <UiSkeleton v-if="pending" class="h-32 rounded-lg" />

      <UiEmpty v-else-if="!(addresses || []).length" class="border">
        <UiEmptyMedia variant="icon">
          <Icon name="lucide:map-pin" />
        </UiEmptyMedia>
        <UiEmptyHeader>
          <UiEmptyTitle>{{ emptyCopy.empty_title }}</UiEmptyTitle>
          <UiEmptyDescription>{{ emptyCopy.empty_message }}</UiEmptyDescription>
        </UiEmptyHeader>
        <div class="flex justify-center">
          <UiButton icon="lucide:plus" @click="openCreateAddress">Adicionar endereço</UiButton>
        </div>
      </UiEmpty>

      <ul v-else class="grid grid-cols-1 gap-3 md:grid-cols-2">
        <li
          v-for="address in addresses || []"
          :key="address.id"
          class="flex flex-col gap-3 rounded-lg border bg-card p-4"
          :class="address.is_default ? 'border-primary/40' : ''"
        >
          <div class="flex items-start gap-3">
            <span class="flex size-10 shrink-0 items-center justify-center rounded-md bg-muted text-foreground">
              <Icon name="lucide:map-pin" class="size-5" />
            </span>
            <div class="min-w-0 flex-1">
              <div class="flex items-center gap-2 font-semibold">
                <!-- Sem etiqueta, quem fala é o endereço (#2775). -->
                {{ savedAddressLines(address).title }}
                <UiBadge v-if="address.is_default" variant="secondary">Padrão</UiBadge>
              </div>
              <p v-for="(line, index) in savedAddressLines(address).lines" :key="index" class="shop-muted" :class="index === 0 ? 'mt-0.5' : ''">{{ line }}</p>
            </div>
          </div>
          <div class="flex flex-wrap gap-2 border-t pt-3">
            <UiButton
              v-if="!address.is_default"
              variant="ghost"
              size="sm"
              icon="lucide:star"
              :loading="!!addressDefaultPending[address.id]"
              @click="setDefaultAddress(address)"
            >
              Definir padrão
            </UiButton>
            <UiButton variant="ghost" size="sm" icon="lucide:pencil" @click="openEditAddress(address)">Editar</UiButton>
            <UiButton variant="ghost" size="sm" icon="lucide:trash-2" class="ml-auto text-muted-foreground hover:text-destructive" @click="askDeleteAddress(address)">Remover</UiButton>
          </div>
        </li>
      </ul>

      <BottomSheet
        v-model:open="addressSheetOpen"
        max-width="2xl"
        :title="sheetTitle"
        :description="sheetDescription"
      >
        <div class="px-4 py-4">
          <AddressPicker
            :key="addressEditing?.id ?? 'create'"
            context="account"
            :editing-address="addressEditing"
            :initial-is-default="!(addresses || []).length"
            @done="onAddressDone"
          />
        </div>
      </BottomSheet>

      <UiAlertDialog v-model:open="addressDeleteOpen">
        <UiAlertDialogContent>
          <UiAlertDialogHeader>
            <UiAlertDialogTitle>Remover endereço?</UiAlertDialogTitle>
            <UiAlertDialogDescription>
              {{ addressDeleteCandidate?.formatted_address || 'Este endereço deixará de aparecer no checkout.' }}
            </UiAlertDialogDescription>
          </UiAlertDialogHeader>
          <UiAlert v-if="addressIssue" variant="destructive">
            <UiAlertTitle>Não foi possível remover</UiAlertTitle>
            <UiAlertDescription>{{ addressIssue }}</UiAlertDescription>
          </UiAlert>
          <UiAlertDialogFooter>
            <UiAlertDialogCancel :disabled="addressDeletePending">Cancelar</UiAlertDialogCancel>
            <UiAlertDialogAction variant="destructive" :disabled="addressDeletePending" @click="deleteAddress">Remover</UiAlertDialogAction>
          </UiAlertDialogFooter>
        </UiAlertDialogContent>
      </UiAlertDialog>

      <AccountStepUpDialog
        v-model:open="stepUpOpen"
        purpose="address"
        description="Para mudar um endereço salvo, confirme com o código que enviamos."
        @confirmed="onStepUpConfirmed"
      />
    </div>
  </main>
</template>
