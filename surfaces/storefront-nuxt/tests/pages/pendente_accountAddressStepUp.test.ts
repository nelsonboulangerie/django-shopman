// Endereço salvo numa sessão que só conhece o número (#3451, DEV-2026-287). A API recusa
// com 403 `step_up_required` (OC-07, #3456) e a tela mostrava só a frase, sem caminho.
// Agora a recusa abre a caixa do código, que confirma com o propósito `address` e refaz o
// MESMO gesto uma vez. Afirma por endpoint, corpo, `data-*` e pelo `detail` servido aqui.
import { beforeEach, describe, expect, it } from 'vitest'
import { DOMWrapper, flushPromises } from '@vue/test-utils'
import { mountSuspended, registerEndpoint } from '@nuxt/test-utils/runtime'
import { getRequestHeaders, readBody, setResponseStatus } from 'h3'
import AddressesPage from '~/pages/conta/enderecos.vue'
import AddressPicker from '~/components/AddressPicker.vue'

const PHONE = '+5543999990001'
const home = {
  id: 7, label: 'Casa', label_key: 'home', formatted_address: 'Rua Paranaguá, 800 - Centro, Londrina - PR',
  route: 'Rua Paranaguá', street_number: '800', neighborhood: 'Centro', city: 'Londrina', state_code: 'PR',
  postal_code: '86020-030', complement: '', delivery_instructions: '', is_default: true
}
const work = { ...home, id: 8, label: 'Trabalho', label_key: 'work', formatted_address: 'Rua Sergipe, 10 - Centro, Londrina - PR', is_default: false }

const STEP_UP_REQUIRED = { detail: 'Confirme sua identidade para continuar.', field: null, errors: {}, code: 'step_up_required' }
const WRONG_CODE = 'Código do teste não confere.'

let addresses = [home, work]
let confirmed = false
let refuseAlways = false
let calls: Record<string, number> = {}
let stepUpBodies: Array<Record<string, unknown>> = []
let requestCodeBodies: Array<Record<string, unknown>> = []
let requestCodeReply: { status: number, body: Record<string, unknown> } | null = null
let stepUpWrong = false
// O header de CSRF de cada pedido de código e de cada step-up, na ordem.
let csrfSeen: string[] = []

function csrf (event: unknown) {
  const headers = getRequestHeaders(event as never)
  csrfSeen.push(String(Object.entries(headers).find(([k]) => k.toLowerCase() === 'x-csrftoken')?.[1] || ''))
}

// Uma recusa comum (não pede código): vale a de hoje, sem caixa do código.
const PLAIN_REFUSAL = 'Recusa comum servida pelo teste.'
let plainRefusal = false

function refuseUntilConfirmed (event: unknown, key: string, ok: () => unknown) {
  calls[key] = (calls[key] || 0) + 1
  if (plainRefusal) { setResponseStatus(event as never, 500); return { detail: PLAIN_REFUSAL } }
  if (!confirmed || refuseAlways) { setResponseStatus(event as never, 403); return STEP_UP_REQUIRED }
  return ok()
}

registerEndpoint('/api/v1/account/addresses/', () => ({ addresses, copy: { empty_title: 'Nenhum endereço', empty_message: '' } }))
registerEndpoint('/api/v1/account/addresses/7/', {
  method: 'DELETE',
  handler: event => refuseUntilConfirmed(event, 'delete', () => { addresses = addresses.filter(a => a.id !== 7); return {} })
})
registerEndpoint('/api/v1/account/addresses/7/', {
  method: 'PATCH',
  handler: event => refuseUntilConfirmed(event, 'patch', () => home)
})
registerEndpoint('/api/v1/account/addresses/8/', {
  method: 'POST',
  handler: event => refuseUntilConfirmed(event, 'default', () => ({ ...work, is_default: true }))
})
registerEndpoint('/api/auth/request-code/', {
  method: 'POST',
  handler: async (event) => {
    csrf(event)
    requestCodeBodies.push(await readBody(event))
    if (requestCodeReply) { setResponseStatus(event as never, requestCodeReply.status); return requestCodeReply.body }
    return { ok: true }
  }
})
registerEndpoint('/api/v1/account/step-up/', {
  method: 'POST',
  handler: async (event) => {
    csrf(event)
    stepUpBodies.push(await readBody(event))
    if (stepUpWrong) { setResponseStatus(event as never, 400); return { detail: WRONG_CODE } }
    confirmed = true
    return { ok: true, device_trusted: true }
  }
})

const body = () => new DOMWrapper(document.body)
const stepUpDialog = () => document.querySelector('[data-step-up-dialog]')
const removeDialog = () => document.querySelector('[role="alertdialog"]')
const pinInputs = () => body().findAll('input[data-slot="pin-input-input"]')
const button = (root: ParentNode, label: string) =>
  [...root.querySelectorAll('button')].find(b => b.textContent?.replace(/\s+/g, ' ').trim().startsWith(label)) as HTMLButtonElement | undefined
const settle = async (times = 10) => { for (let i = 0; i < times; i += 1) await flushPromises() }

async function typeCodeAndConfirm () {
  expect(pinInputs()).toHaveLength(6)
  for (const [i, casa] of pinInputs().entries()) await casa.setValue(String(i + 1))
  await flushPromises()
  ;(document.querySelector('[data-step-up-confirm]') as HTMLButtonElement).click()
  await settle(14)
}

function expectCodeAskedOnce () {
  expect(stepUpDialog()).not.toBeNull()
  expect(requestCodeBodies).toHaveLength(1)
  expect(JSON.stringify(requestCodeBodies[0])).toContain('43999990001')
}

async function openAddresses () {
  const page = await mountSuspended(AddressesPage, { attachTo: document.body })
  await settle()
  return page
}

async function tapRemove () {
  button(document, 'Remover')!.click()
  await settle()
  button(removeDialog()!, 'Remover')!.click()
  await settle()
}

beforeEach(() => {
  addresses = [home, work]
  confirmed = false
  refuseAlways = false
  calls = {}
  stepUpBodies = []
  requestCodeBodies = []
  requestCodeReply = null
  stepUpWrong = false
  csrfSeen = []
  plainRefusal = false
  document.cookie = 'csrftoken=testtoken'
  useShopSession().setIdentity({ name: 'Ana', phone: PHONE, isAuthenticated: true })
  clearNuxtData()
})

describe('Endereço salvo numa sessão de número: o código em vez do beco', () => {
  it('remover: a caixa do código só abre depois da recusa, e o código refaz a remoção', async () => {
    const page = await openAddresses()
    expect(stepUpDialog()).toBeNull()
    expect(requestCodeBodies).toHaveLength(0)

    await tapRemove()

    expect(calls.delete).toBe(1)
    expectCodeAskedOnce()
    expect(removeDialog()).not.toBeNull()

    await typeCodeAndConfirm()

    expect(stepUpBodies).toEqual([{ code: '123456', purpose: 'address' }])
    expect(csrfSeen).toEqual(['testtoken', 'testtoken'])
    expect(calls.delete).toBe(2)
    expect(stepUpDialog()).toBeNull()
    expect(removeDialog()).toBeNull()
    page.unmount()
  })

  it('definir padrão: a recusa abre o código, e o código refaz o gesto', async () => {
    const page = await openAddresses()
    button(document, 'Definir padrão')!.click()
    await settle()

    expect(calls.default).toBe(1)
    expectCodeAskedOnce()
    await typeCodeAndConfirm()

    expect(stepUpBodies).toEqual([{ code: '123456', purpose: 'address' }])
    expect(calls.default).toBe(2)
    expect(stepUpDialog()).toBeNull()
    page.unmount()
  })

  it('cancelar fecha a caixa e não refaz nada', async () => {
    const page = await openAddresses()
    button(document, 'Definir padrão')!.click()
    await settle()
    expect(stepUpDialog()).not.toBeNull()

    ;(document.querySelector('[data-step-up-cancel]') as HTMLButtonElement).click()
    await settle()

    expect(stepUpDialog()).toBeNull()
    expect(stepUpBodies).toEqual([])
    expect(calls.default).toBe(1)
    page.unmount()
  })

  it('código errado: a caixa fica, com o motivo e as casas vazias, e o gesto não é refeito', async () => {
    stepUpWrong = true
    const page = await openAddresses()
    button(document, 'Definir padrão')!.click()
    await settle()

    await typeCodeAndConfirm()

    expect(stepUpDialog()).not.toBeNull()
    expect(stepUpDialog()!.textContent).toContain(WRONG_CODE)
    expect(pinInputs().every(casa => (casa.element as HTMLInputElement).value === '')).toBe(true)
    expect(calls.default).toBe(1)
    page.unmount()
  })

  it('segunda recusa: o gesto é refeito uma vez só, e a caixa do código não reabre', async () => {
    refuseAlways = true
    const page = await openAddresses()
    await tapRemove()
    await typeCodeAndConfirm()

    expect(calls.delete).toBe(2)
    expect(stepUpDialog()).toBeNull()
    expect(requestCodeBodies).toHaveLength(1)
    expect(removeDialog()).not.toBeNull()
    expect(removeDialog()!.textContent).toContain(STEP_UP_REQUIRED.detail)
    page.unmount()
  })

  it('espera de reenvio: a caixa conta o tempo, sem erro', async () => {
    requestCodeReply = { status: 429, body: { error_code: 'cooldown', retry_after_seconds: 30, detail: 'Aguarde.' } }
    const page = await openAddresses()
    button(document, 'Definir padrão')!.click()
    await settle()

    expect(stepUpDialog()).not.toBeNull()
    expect(stepUpDialog()!.querySelector('[data-step-up-wait]')).not.toBeNull()
    expect(stepUpDialog()!.querySelector('[role="alert"], [data-slot="alert"]')).toBeNull()
    page.unmount()
  })

  it('código que não sai: a caixa fica, com o motivo, e o "Enviar código" segue como saída', async () => {
    requestCodeReply = { status: 500, body: { detail: 'Envio recusado pelo teste.' } }
    const page = await openAddresses()
    button(document, 'Definir padrão')!.click()
    await settle()

    expect(stepUpDialog()).not.toBeNull()
    expect(stepUpDialog()!.textContent).toContain('Envio recusado pelo teste.')
    expect(button(stepUpDialog()!, 'Enviar código')!.disabled).toBe(false)
    expect(document.querySelector('[data-step-up-cancel]')).not.toBeNull()
    expect(csrfSeen).toEqual(['testtoken'])

    // A saída funciona: pedir de novo manda outro código, ao mesmo número e com o CSRF.
    requestCodeReply = null
    button(stepUpDialog()!, 'Enviar código')!.click()
    await settle()
    expect(requestCodeBodies).toHaveLength(2)
    expect(JSON.stringify(requestCodeBodies[1])).toContain('43999990001')
    expect(csrfSeen).toEqual(['testtoken', 'testtoken'])
    expect(pinInputs().every(casa => !(casa.element as HTMLInputElement).disabled)).toBe(true)
    page.unmount()
  })

  it('recusa comum: vale a de hoje, e a caixa do código não abre', async () => {
    plainRefusal = true
    const page = await openAddresses()
    await tapRemove()

    expect(calls.delete).toBe(1)
    expect(stepUpDialog()).toBeNull()
    expect(requestCodeBodies).toHaveLength(0)
    expect(removeDialog()!.textContent).toContain(PLAIN_REFUSAL)
    page.unmount()
  })

  it('segunda recusa no AddressPicker: o salvar é refeito uma vez só, e a caixa do código não reabre', async () => {
    refuseAlways = true
    const picker = await mountSuspended(AddressPicker, {
      props: { context: 'account', editingAddress: home },
      attachTo: document.body
    })
    await settle()
    await picker.find('[data-address-confirm]').trigger('click')
    await settle()
    await typeCodeAndConfirm()

    expect(calls.patch).toBe(2)
    expect(stepUpDialog()).toBeNull()
    expect(requestCodeBodies).toHaveLength(1)
    expect(picker.emitted('done')).toBeUndefined()
    expect(picker.text()).toContain(STEP_UP_REQUIRED.detail)
    picker.unmount()
  })

  it('editar um salvo na conta (AddressPicker): a recusa abre o código, e o código refaz o salvar', async () => {
    const picker = await mountSuspended(AddressPicker, {
      props: { context: 'account', editingAddress: home },
      attachTo: document.body
    })
    await settle()
    await picker.find('[data-address-confirm]').trigger('click')
    await settle()

    expect(calls.patch).toBe(1)
    expectCodeAskedOnce()
    await typeCodeAndConfirm()

    expect(stepUpBodies).toEqual([{ code: '123456', purpose: 'address' }])
    expect(calls.patch).toBe(2)
    expect(picker.emitted('done')).toHaveLength(1)
    picker.unmount()
  })

  it('editar um salvo no checkout (AddressPicker): a recusa abre o código, e o código refaz o salvar', async () => {
    const picker = await mountSuspended(AddressPicker, {
      props: { context: 'checkout', savedAddresses: [home] },
      attachTo: document.body
    })
    await settle()
    await picker.find('[data-address-edit-saved]').trigger('click')
    await settle()
    await picker.find('[data-address-confirm]').trigger('click')
    await settle()

    expect(calls.patch).toBe(1)
    expectCodeAskedOnce()
    await typeCodeAndConfirm()

    expect(stepUpBodies).toEqual([{ code: '123456', purpose: 'address' }])
    expect(calls.patch).toBe(2)
    expect(picker.emitted('addresses-changed')).toHaveLength(1)
    picker.unmount()
  })
})
