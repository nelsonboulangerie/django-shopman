import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { mountSuspended, registerEndpoint } from '@nuxt/test-utils/runtime'
import { setResponseStatus } from 'h3'

import CheckoutPage from '~/pages/finalizar.vue'
import type { CheckoutProjection } from '~/types/shopman'

// TIRAR O CUPOM QUE FALHA NÃO FICA CALADO.
//
// O cliente desligava a chave do cupom, o servidor recusava, e a tela não dizia
// nada: o desconto continuava aplicado e a chave voltava sozinha.

const context = 'ctx-cupom'

function projection (coupon: string | null): CheckoutProjection {
  return {
    copy: {},
    cart: {
      items: [], is_empty: false, items_count: 2, count: 2, revision: 1, draft_context: context,
      subtotal_q: 5000, subtotal_display: 'R$ 50,00',
      grand_total_q: coupon ? 4500 : 5000, grand_total_display: coupon ? 'R$ 45,00' : 'R$ 50,00',
      coupon_code: coupon, coupon_discount_q: coupon ? 500 : 0, coupon_discount_display: coupon ? 'R$ 5,00' : null,
      actions: []
    },
    customer_phone: '+5543999998888',
    customer_name: 'Marina',
    is_authenticated: true,
    requires_authentication: false,
    auth_action: null,
    saved_addresses: [],
    preselected_address_id: null,
    payment_methods: [{ ref: 'pix', label: 'Pix' }],
    default_payment_method: 'pix',
    actions: [{ ref: 'checkout', kind: 'mutation', label: 'Confirmar pedido', priority: 'primary', enabled: true, reason: '', method: 'POST', href: '' }],
    fulfillment_options: ['pickup'],
    has_pickup: true,
    has_delivery: false,
    pickup_slots: [{ ref: '19:30-20:00', label: '19:30 às 20:00', starts_at: '19:30', enabled: true, reason: '', is_earliest: true }],
    earliest_slot_ref: '19:30-20:00',
    pickup_grid: 'half_hour',
    loyalty_balance_q: 0,
    loyalty_value_display: null,
    max_preorder_days: 7,
    closed_dates_json: '[]',
    is_debug: false,
    support_whatsapp_url: '',
    pickup_hint: '',
    delivery_hint: '',
    card_provider: '',
    stripe_test_cards: [],
    default_ddd: '43',
    available_dates: [],
    closed_weekdays: []
  } as unknown as CheckoutProjection
}

const store = new Map<string, string>()
beforeAll(() => {
  Object.defineProperty(globalThis, 'localStorage', {
    configurable: true,
    value: {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => { store.set(k, String(v)) },
      removeItem: (k: string) => { store.delete(k) },
      clear: () => { store.clear() }
    }
  })
})

let served: CheckoutProjection
let refusal: Record<string, unknown> | null = null
let removals = 0
registerEndpoint('/api/v1/storefront/checkout/', () => ({ checkout: served }))
registerEndpoint('/api/v1/account/passkeys/', () => ({ passkeys: [] }))
registerEndpoint('/api/v1/cart/coupon/', {
  method: 'DELETE',
  handler: (event) => {
    removals += 1
    if (refusal) {
      setResponseStatus(event, 409)
      return refusal
    }
    served = projection(null)
    return { cart: served.cart }
  }
})

let mounted: { unmount: () => void } | null = null
afterEach(() => { mounted?.unmount(); mounted = null })
beforeEach(() => {
  document.cookie = 'csrftoken=local-test'
  refusal = null
  removals = 0
  served = projection('NELSON10')
  store.clear()
  store.set('shopman-checkout-draft', JSON.stringify({
    version: 2, context, attemptKey: null, savedAt: Date.now(), activeStep: 'payment', state: { fulfillment_type: 'pickup' }
  }))
})

async function dropCoupon () {
  clearNuxtData()
  const page = await mountSuspended(CheckoutPage)
  mounted = page
  await vi.waitFor(() => expect(page.find('#checkout-coupon-toggle').exists()).toBe(true))
  await page.find('#checkout-coupon-toggle').trigger('click')
  await vi.waitFor(() => expect(removals).toBe(1))
  return page
}

describe('tirar o cupom', () => {
  it('a recusa sai no cartão do cupom, e o cupom segue mostrado como aplicado', async () => {
    refusal = { detail: 'Sua sacola mudou. Confira e tente de novo.' }
    const page = await dropCoupon()
    await vi.waitFor(() => expect(page.find('[data-checkout-coupon]').text()).toContain('Sua sacola mudou. Confira e tente de novo.'))
    expect(page.find('[data-checkout-coupon]').text()).toContain('NELSON10')
  })

  it('sem frase do servidor, a tela diz o que houve e o que fazer', async () => {
    refusal = {}
    const page = await dropCoupon()
    await vi.waitFor(() => expect(page.find('[data-checkout-coupon]').text()).toContain('Não foi possível tirar o cupom. Tente de novo.'))
  })

  it('quando sai, nenhum erro aparece', async () => {
    const page = await dropCoupon()
    await vi.waitFor(() => expect(page.find('[data-checkout-coupon]').text()).not.toContain('NELSON10'))
    expect(page.find('#checkout-coupon-error').exists()).toBe(false)
  })
})
