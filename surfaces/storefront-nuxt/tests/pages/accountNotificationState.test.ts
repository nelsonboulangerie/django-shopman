import { describe, expect, it, vi } from 'vitest'
import { mountSuspended, registerEndpoint } from '@nuxt/test-utils/runtime'
import PreferencesPage from '~/pages/conta/preferencias.vue'
import { readBody } from 'h3'

let saved: unknown
registerEndpoint('/api/v1/account/preferences/notifications/', { method: 'POST', handler: async (event) => {
  saved = await readBody(event)
  return { notification_preferences: [] }
} })

registerEndpoint('/api/v1/account/summary/', () => ({
  food_preferences: [],
  notification_preferences: [
    { key: 'sms', label: 'SMS', description: 'Receber notificações por SMS', enabled: false, order_notifications_enabled: true },
    { key: 'email', label: 'Email', description: 'Receber novidades por email', enabled: false, order_notifications_enabled: false },
    { key: 'push', label: 'Push', description: 'Receber novidades no navegador', enabled: false, order_notifications_enabled: null }
  ],
  stock_alert_subscriptions: []
}))

describe('preferências: avisos do meu pedido e novidades são chaves separadas', () => {
  it('mostra cada estado e desliga o aviso do pedido sem tocar em novidades', async () => {
    clearNuxtData()
    const page = await mountSuspended(PreferencesPage)
    await vi.waitFor(() => expect(page.find('#order-notices-sms').exists()).toBe(true))
    expect(page.find('#order-notices-sms').attributes('aria-checked')).toBe('true')
    expect(page.find('#order-notices-email').attributes('aria-checked')).toBe('false')
    expect(page.find('#notification-pref-sms').attributes('aria-checked')).toBe('false')
    expect(page.find('#order-notices-push').attributes('disabled')).toBeDefined()
    expect(page.text()).toContain('Não foi possível consultar.')
    await page.find('#order-notices-sms').trigger('click')
    await vi.waitFor(() => expect(saved).toEqual({ channel: 'sms', enabled: false, topic: 'order' }))
    await page.find('#notification-pref-email').trigger('click')
    await vi.waitFor(() => expect(saved).toEqual({ channel: 'email', enabled: true }))
    page.unmount()
  })
})
