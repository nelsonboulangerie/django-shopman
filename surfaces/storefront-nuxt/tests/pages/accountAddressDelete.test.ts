// "Remover endereço?" na conta (#4459, DEV-2026-266): o sim fica na caixa, girando, até o
// servidor responder. Removeu: a caixa fecha. Não removeu: a caixa fica aberta, com o
// motivo nela. Antes a caixa sumia no toque e o erro, que mora dentro dela, nunca aparecia.
import { beforeEach, describe, expect, it } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { mountSuspended, registerEndpoint } from '@nuxt/test-utils/runtime'
import { setResponseStatus } from 'h3'
import AddressesPage from '~/pages/conta/enderecos.vue'

const home = { id: 7, label: 'Casa', label_key: 'home', formatted_address: 'Rua Paranaguá, 800 - Centro, Londrina - PR', complement: '', delivery_instructions: '', is_default: true }
let addresses = [home]
let refuse = false
let release: (() => void) | null = null
registerEndpoint('/api/v1/account/addresses/', () => ({ addresses, copy: { empty_title: 'Nenhum endereço', empty_message: '' } }))
registerEndpoint('/api/v1/account/addresses/7/', { method: 'DELETE',
  handler: event => new Promise((resolve) => {
    release = () => {
      if (refuse) { setResponseStatus(event as never, 409); resolve({ detail: 'Este endereço está num pedido em andamento.' }); return }
      addresses = []
      resolve({})
    }
  }) })

const dialog = () => document.querySelector('[role="alertdialog"]')
const button = (root: ParentNode, label: string) =>
  [...root.querySelectorAll('button')].find(b => b.textContent?.replace(/\s+/g, ' ').trim().startsWith(label)) as HTMLButtonElement | undefined
const settle = async (times = 8) => { for (let i = 0; i < times; i += 1) await flushPromises() }

/** Abre a conta, toca em Remover e no sim; o servidor ainda não respondeu. */
async function confirmsAndWaits () {
  const page = await mountSuspended(AddressesPage, { attachTo: document.body })
  await settle()
  button(document, 'Remover')!.click()
  await settle()
  button(dialog()!, 'Remover')!.click()
  await settle()
  expect(dialog()).not.toBeNull()
  expect(button(dialog()!, 'Remover')!.getAttribute('aria-busy')).toBe('true')
  return page
}

beforeEach(() => { addresses = [home]; refuse = false; release = null; clearNuxtData() })

describe('Remover endereço: a caixa espera o servidor', () => {
  it('removido, a caixa fecha depois da resposta', async () => {
    const page = await confirmsAndWaits()
    release!()
    await settle(12)
    expect(dialog()).toBeNull()
    page.unmount()
  })

  it('recusado, a caixa fica aberta com o motivo', async () => {
    refuse = true
    const page = await confirmsAndWaits()
    release!()
    await settle(12)
    expect(dialog()).not.toBeNull()
    expect(dialog()!.textContent).toContain('Este endereço está num pedido em andamento.')
    expect(button(dialog()!, 'Remover')!.disabled).toBe(false)
    page.unmount()
  })
})
