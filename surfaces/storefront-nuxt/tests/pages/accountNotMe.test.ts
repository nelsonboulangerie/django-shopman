// "Não é você?" na conta (#3451, DEV-2026-287). Quem herdou um número reciclado entra na
// conta da pessoa anterior; o servidor já desliga o número (`POST /api/v1/account/not-me/`,
// OC-07, #3456), mas a loja não tinha o gesto. A consequência vem antes do sim; o sim leva
// `{ confirm: true }` com o CSRF, limpa a sessão da loja e volta ao início; a recusa deixa a
// caixa aberta com o motivo do servidor.
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { DOMWrapper, flushPromises } from '@vue/test-utils'
import { mockNuxtImport, mountSuspended, registerEndpoint } from '@nuxt/test-utils/runtime'
import { getRequestHeaders, readBody, setResponseStatus } from 'h3'

import AccountPage from '~/pages/conta/index.vue'

const { navigateToMock, sonnerMock } = vi.hoisted(() => ({ navigateToMock: vi.fn(), sonnerMock: vi.fn() }))
mockNuxtImport('navigateTo', () => navigateToMock)
mockNuxtImport('useSonner', () => Object.assign(sonnerMock, { success: vi.fn(), error: vi.fn() }))

const CONSEQUENCE = 'Este número deixa de abrir esta conta e você sai dela. Na próxima entrada com ele, começa uma conta nova.'
const DONE = 'Pronto. Este número não abre mais esta conta.'
const REFUSAL = 'Recusa servida pelo teste.'
let refuse = false
// Sessão que só conhece o número: o servidor pede o código antes (`step_up_required`).
let needsCode = false
let codeRequests: unknown[] = []
let stepUps: unknown[] = []
let notMeBodies: unknown[] = []
let notMeCsrf: string[] = []

registerEndpoint('/api/v1/account/summary/', () => ({
  customer_first_name: 'Maria',
  active_orders: [],
  active_order_count: 0,
  total_order_count: 0,
  last_order: null,
  copy: { logout_farewell: '' }
}))
registerEndpoint('/api/auth/request-code/', {
  method: 'POST',
  handler: async (event) => { codeRequests.push(await readBody(event)); return { ok: true } }
})
registerEndpoint('/api/v1/account/step-up/', {
  method: 'POST',
  handler: async (event) => { stepUps.push(await readBody(event)); needsCode = false; return { ok: true } }
})
registerEndpoint('/api/v1/account/not-me/', {
  method: 'POST',
  handler: async (event) => {
    notMeBodies.push(await readBody(event))
    const headers = getRequestHeaders(event as never)
    notMeCsrf.push(String(Object.entries(headers).find(([k]) => k.toLowerCase() === 'x-csrftoken')?.[1] || ''))
    if (needsCode) {
      setResponseStatus(event as never, 403)
      return { detail: 'Confirme.', field: null, errors: {}, code: 'step_up_required' }
    }
    if (refuse) { setResponseStatus(event as never, 429); return { detail: REFUSAL } }
    return { ok: true, released: true }
  }
})

const dialog = () => document.querySelector('[role="alertdialog"]')
const settle = async (times = 10) => { for (let i = 0; i < times; i += 1) await flushPromises() }

async function opensNotMe () {
  const page = await mountSuspended(AccountPage, { attachTo: document.body })
  await settle()
  ;(document.querySelector('[data-account-not-me]') as HTMLButtonElement).click()
  await settle()
  expect(dialog()).not.toBeNull()
  expect(dialog()!.textContent?.replace(/\s+/g, ' ')).toContain(CONSEQUENCE)
  return page
}

async function confirms () {
  ;(dialog()!.querySelector('[data-not-me-confirm]') as HTMLButtonElement).click()
  await settle(14)
}

beforeEach(() => {
  refuse = false
  needsCode = false
  codeRequests = []
  stepUps = []
  notMeBodies = []
  notMeCsrf = []
  navigateToMock.mockReset()
  sonnerMock.mockReset()
  document.cookie = 'csrftoken=testtoken'
  useShopSession().setIdentity({ name: 'Maria', phone: '+5543999990002', isAuthenticated: true })
  clearNuxtData()
})

describe('"Não é você?" na conta', () => {
  it('o sim desliga o número com confirm e CSRF, limpa a sessão e volta ao início', async () => {
    const page = await opensNotMe()
    await confirms()

    expect(notMeBodies).toEqual([{ confirm: true }])
    expect(notMeCsrf).toEqual(['testtoken'])
    expect(useShopSession().isAuthenticated.value).toBe(false)
    expect(sonnerMock).toHaveBeenCalledWith(DONE)
    expect(navigateToMock).toHaveBeenCalledWith('/')
    page.unmount()
  })

  it('"Continuar na conta" fecha a caixa sem desligar nada', async () => {
    const page = await opensNotMe()
    const keep = [...dialog()!.querySelectorAll('button')].find(b => b.textContent?.trim() === 'Continuar na conta') as HTMLButtonElement
    keep.click()
    await settle()

    expect(dialog()).toBeNull()
    expect(notMeBodies).toEqual([])
    expect(useShopSession().isAuthenticated.value).toBe(true)
    page.unmount()
  })

  it('recusado, a caixa fica aberta com o motivo do servidor e a sessão fica', async () => {
    refuse = true
    const page = await opensNotMe()
    await confirms()

    expect(notMeBodies).toEqual([{ confirm: true }])
    expect(navigateToMock).not.toHaveBeenCalled()
    expect(dialog()).not.toBeNull()
    expect(dialog()!.textContent).toContain(REFUSAL)
    expect(useShopSession().isAuthenticated.value).toBe(true)
    page.unmount()
  })

  it('com o código pedido, confirma o número e o mesmo sim segue até o fim', async () => {
    needsCode = true
    const page = await opensNotMe()
    await confirms()

    const box = document.querySelector('[data-step-up-dialog]')
    expect(box).not.toBeNull()
    expect(codeRequests).toHaveLength(1)
    expect(useShopSession().isAuthenticated.value).toBe(true)

    const digits = new DOMWrapper(document.body).findAll('input[data-slot="pin-input-input"]')
    for (const [i, digit] of digits.entries()) await digit.setValue(String(i + 1))
    await settle()
    ;(document.querySelector('[data-step-up-confirm]') as HTMLButtonElement).click()
    await settle(24)

    expect(stepUps).toEqual([{ code: '123456', purpose: 'not_me' }])
    expect(notMeBodies).toEqual([{ confirm: true }, { confirm: true }])
    expect(useShopSession().isAuthenticated.value).toBe(false)
    expect(navigateToMock).toHaveBeenCalledWith('/')
    page.unmount()
  })
})
