import { describe, expect, it, vi } from 'vitest'
import { mountSuspended, registerEndpoint } from '@nuxt/test-utils/runtime'
import PreferencesPage from '~/pages/conta/preferencias.vue'
import { readBody } from 'h3'

let saved: unknown
registerEndpoint('/api/v1/account/preferences/notifications/', { method: 'POST', handler: async (event) => {
  saved = await readBody(event)
  return { notification_preferences: [] }
} })

let whatsapp = { enabled: false, order_notifications_enabled: false }
registerEndpoint('/api/v1/account/summary/', () => ({
  food_preferences: [],
  notification_preferences: [
    { key: 'whatsapp', label: 'WhatsApp', description: 'Novidades e promoções por WhatsApp', ...whatsapp },
    { key: 'sms', label: 'SMS', description: 'Receber notificações por SMS', enabled: false, order_notifications_enabled: true },
    { key: 'email', label: 'Email', description: 'Receber novidades por email', enabled: false, order_notifications_enabled: false },
    { key: 'futuro', label: 'Canal novo', description: 'Novidades por um canal novo', enabled: false, order_notifications_enabled: null }
  ],
  stock_alert_subscriptions: [{ ref: 'a1', sku: 'PAO', product_name: 'Pão', event_type: 'stock_back', event_label: 'voltou ao estoque', active: true, requires_adult_confirmation: false, expires_at: null }]
}))

describe('preferências: avisos do meu pedido e novidades são chaves separadas', () => {
  it('mostra cada estado e desliga o aviso do pedido sem tocar em novidades', async () => {
    clearNuxtData()
    const page = await mountSuspended(PreferencesPage)
    await vi.waitFor(() => expect(page.find('#order-notices-sms').exists()).toBe(true))
    expect(page.find('#order-notices-sms').attributes('aria-checked')).toBe('true')
    expect(page.find('#order-notices-email').attributes('aria-checked')).toBe('false')
    expect(page.find('#notification-pref-sms').attributes('aria-checked')).toBe('false')
    expect(page.find('#order-notices-futuro').attributes('disabled')).toBeDefined()
    expect(page.text()).toContain('Não foi possível consultar.')
    await page.find('#order-notices-sms').trigger('click')
    await vi.waitFor(() => expect(saved).toEqual({ channel: 'sms', enabled: false, topic: 'order' }))
    await page.find('#notification-pref-email').trigger('click')
    await vi.waitFor(() => expect(saved).toEqual({ channel: 'email', enabled: true }))
    page.unmount()
  })

  it.each([
    { enabled: false, order_notifications_enabled: false, aviso: true },
    { enabled: false, order_notifications_enabled: true, aviso: false },
    { enabled: true, order_notifications_enabled: false, aviso: false }
  ])('diz que o aviso de produto não chega só com o WhatsApp desligado nas duas: $aviso', async ({ aviso, ...estado }) => {
    whatsapp = estado
    clearNuxtData()
    const page = await mountSuspended(PreferencesPage)
    await vi.waitFor(() => expect(page.find('#avisos-produtos').exists()).toBe(true))
    expect(page.find('[data-stock-alerts-off]').exists()).toBe(aviso)
    page.unmount()
  })
})
