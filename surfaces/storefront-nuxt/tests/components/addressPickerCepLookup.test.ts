// A consulta de CEP é do servidor da loja (DEV-2026-1804), a mesma que a Concierge usa. A tela não
// muda para o cliente: mesmos campos preenchidos, mesmas frases, mesma queda silenciosa.
import { flushPromises, type VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import { mountSuspended, registerEndpoint } from '@nuxt/test-utils/runtime'
import { readBody, setResponseStatus } from 'h3'
import AddressPicker from '~/components/AddressPicker.vue'
import { cepSearchIssue } from '~/presentation/address'

const RUA_PARA = {
  route: 'Rua Pará', neighborhood: 'Centro', city: 'Londrina', state_code: 'PR',
  postal_code: '86010-450', formatted_address: 'Rua Pará, Centro, Londrina/PR'
}
const FAILED = { detail: 'servido pelo teste' }

let reply: { status: number, body: object }
let asked: unknown[]
registerEndpoint('/api/v1/geocode/cep/', {
  method: 'POST',
  handler: async (event) => {
    asked.push(await readBody(event))
    setResponseStatus(event, reply.status)
    return reply.body
  }
})
beforeEach(() => { asked = []; reply = { status: 200, body: RUA_PARA } })

async function settles (until: () => boolean) {
  for (let turn = 0; turn < 40 && !until(); turn++) {
    await flushPromises()
    await new Promise(resolve => setTimeout(resolve, 25))
  }
}

const value = (picker: VueWrapper, field: string) => (picker.find(field).element as HTMLInputElement).value

/** Digita o CEP na busca ou no formulário e espera a consulta terminar. */
async function typesCep (where: 'search' | 'form') {
  const picker = await mountSuspended(AddressPicker, { props: { context: 'checkout', selection: null } })
  if (where === 'search') {
    await picker.find('#address-search').setValue('86010-450')
    await settles(() => picker.find('[data-address-search-issue]').exists() || picker.text().includes('Rua Pará'))
  } else {
    await picker.find('[data-address-manual]').trigger('click')
    await picker.find('#address-cep').setValue('86010450')
    await settles(() => asked.length > 0 && !picker.find('#address-cep-status').exists())
  }
  expect(asked).toEqual([{ cep: '86010450' }])
  return picker
}

describe('AddressPicker: o CEP é consultado no servidor da loja', () => {
  it('no formulário, preenche rua, bairro e cidade', async () => {
    const picker = await typesCep('form')
    expect(['#address-route', '#address-neighborhood', '#address-city'].map(field => value(picker, field)))
      .toEqual(['Rua Pará', 'Centro', 'Londrina'])
  })

  it('no formulário, a consulta que falha não diz nada e deixa os campos abertos', async () => {
    reply = { status: 502, body: FAILED }
    const picker = await typesCep('form')
    expect(picker.text()).not.toContain(FAILED.detail)
    expect(value(picker, '#address-route')).toBe('')
  })

  it('na busca, vira sugestão com a rua', async () => {
    expect((await typesCep('search')).text()).toContain(RUA_PARA.formatted_address)
  })

  it.each([
    ['o CEP que não existe', 404, { ...FAILED, error: { code: 'cep_not_found' } }, false],
    ['o serviço de CEP fora do ar', 502, FAILED, true],
    ['o limite de uso', 429, FAILED, true],
    ['a rota que ainda não subiu', 404, FAILED, true]
  ])('na busca, %s diz a frase certa', async (_, status, body, unavailable) => {
    reply = { status, body }
    const picker = await typesCep('search')
    expect(picker.find('[data-address-search-issue]').text()).toBe(cepSearchIssue(unavailable))
  })
})
