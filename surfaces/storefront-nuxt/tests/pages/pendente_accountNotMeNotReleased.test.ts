// "Não é você?" quando nada foi desligado (#4740, DEV-2026-297). O `POST /api/v1/account/not-me/`
// responde `{ ok: true, released: false }` quando o número da sessão já não estava ligado a esta
// conta; o servidor encerra a sessão mesmo assim. A tela só diz "Pronto. Este número não abre mais
// esta conta." quando o servidor diz que desligou (`released === true`); nos outros casos diz que a
// pessoa saiu e o que fazer se o número voltar a abrir a conta.
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { mockNuxtImport, mountSuspended, registerEndpoint } from '@nuxt/test-utils/runtime'
import { readBody } from 'h3'

import AccountPage from '~/pages/conta/index.vue'

const { navigateToMock, sonnerMock } = vi.hoisted(() => ({ navigateToMock: vi.fn(), sonnerMock: vi.fn() }))
mockNuxtImport('navigateTo', () => navigateToMock)
mockNuxtImport('useSonner', () => Object.assign(sonnerMock, { success: vi.fn(), error: vi.fn() }))

const DONE = 'Pronto. Este número não abre mais esta conta.'
const NOT_RELEASED = 'Você saiu da conta. Este número já não estava ligado a ela. Se ele abrir esta conta de novo, fale com a loja.'
let released: unknown
let notMeBodies: unknown[] = []

registerEndpoint('/api/v1/account/summary/', () => ({
  customer_first_name: 'Maria',
  active_orders: [],
  active_order_count: 0,
  total_order_count: 0,
  last_order: null,
  copy: { logout_farewell: '' }
}))
registerEndpoint('/api/v1/account/not-me/', {
  method: 'POST',
  handler: async (event) => {
    notMeBodies.push(await readBody(event))
    return { ok: true, released }
  }
})

const dialog = () => document.querySelector('[role="alertdialog"]')
const settle = async (times = 10) => { for (let i = 0; i < times; i += 1) await flushPromises() }

beforeEach(() => {
  released = undefined
  notMeBodies = []
  navigateToMock.mockReset()
  sonnerMock.mockReset()
  document.cookie = 'csrftoken=testtoken'
  useShopSession().setIdentity({ name: 'Maria', phone: '+5543999990002', isAuthenticated: true })
  clearNuxtData()
})

describe('"Não é você?" quando o servidor não diz que desligou o número', () => {
  it.each([
    ['false', false],
    ['ausente', undefined],
    ["'true' em texto", 'true']
  ])('released %s não diz "Pronto": diz que a pessoa saiu e o que fazer', async (_nome, valor) => {
    released = valor
    const page = await mountSuspended(AccountPage, { attachTo: document.body })
    await settle()
    ;(document.querySelector('[data-account-not-me]') as HTMLButtonElement).click()
    await settle()
    ;(dialog()!.querySelector('[data-not-me-confirm]') as HTMLButtonElement).click()
    await settle(14)

    expect(notMeBodies).toEqual([{ confirm: true }])
    expect(sonnerMock).not.toHaveBeenCalledWith(DONE)
    expect(sonnerMock).toHaveBeenCalledWith(NOT_RELEASED)
    // O servidor já encerrou a sessão: a loja a limpa e volta ao início, como no sim.
    expect(useShopSession().isAuthenticated.value).toBe(false)
    expect(navigateToMock).toHaveBeenCalledWith('/')
    page.unmount()
  })
})
