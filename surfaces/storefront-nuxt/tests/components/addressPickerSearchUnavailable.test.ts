import { afterEach, describe, expect, it, vi } from 'vitest'
import { computed } from 'vue'
import { flushPromises } from '@vue/test-utils'
import { mockNuxtImport, mountSuspended } from '@nuxt/test-utils/runtime'

import AddressPicker from '~/components/AddressPicker.vue'

// K2 (#3918): a busca do Google que não respondia devolvia lista vazia, e a tela dizia
// "Nenhum endereço com esse nome": o cliente reescrevia um endereço que existe, ou
// concluía que a loja não o atende. Falha da busca é nossa e se diz como falha.
const { importLibrary, maps } = vi.hoisted(() => ({ importLibrary: vi.fn(), maps: { enabled: true } }))
mockNuxtImport('useGoogleMaps', () => () => ({
  enabled: computed(() => maps.enabled),
  shopLocation: computed(() => null),
  load: async () => true,
  importLibrary
}))

async function searchFor (text: string) {
  const picker = await mountSuspended(AddressPicker, { props: { context: 'checkout', selection: null } })
  vi.useFakeTimers()
  const input = picker.find('#address-search')
  ;(input.element as HTMLInputElement).value = text
  await input.trigger('input')
  await vi.advanceTimersByTimeAsync(350)
  vi.useRealTimers()
  await flushPromises()
  return picker
}

afterEach(() => {
  vi.useRealTimers()
  importLibrary.mockReset()
  maps.enabled = true
})

describe('AddressPicker: busca por nome que não respondeu', () => {
  it('diz que a busca não respondeu, e não que o endereço não existe', async () => {
    importLibrary.mockRejectedValue(new Error('Places fora do ar'))
    const picker = await searchFor('Rua Sergipe 500')

    const issue = picker.find('[data-address-search-issue]').text()
    expect(issue).toContain('A busca de endereço não respondeu agora')
    expect(issue).not.toContain('Nenhum endereço com esse nome')
    picker.unmount()
  })

  it('o Google que respondeu sem resultado segue dizendo que não achou', async () => {
    importLibrary.mockResolvedValue({
      AutocompleteSessionToken: function AutocompleteSessionToken () {},
      AutocompleteSuggestion: { fetchAutocompleteSuggestions: async () => ({ suggestions: [] }) }
    })
    const picker = await searchFor('Rua Que Nao Existe 1')

    expect(picker.find('[data-address-search-issue]').text()).toContain('Nenhum endereço com esse nome')
    picker.unmount()
  })

  it('a loja sem a chave do Maps não diz que o endereço não existe: pede o CEP', async () => {
    maps.enabled = false
    const picker = await searchFor('Rua Sergipe 500')

    const issue = picker.find('[data-address-search-issue]').text()
    expect(issue).toContain('Aqui a busca é pelo CEP')
    expect(issue).not.toContain('Nenhum endereço com esse nome')
    expect(importLibrary).not.toHaveBeenCalled()
    picker.unmount()
  })
})
