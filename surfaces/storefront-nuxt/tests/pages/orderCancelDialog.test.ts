// O sim do "Cancelar pedido" fica na caixa, girando, até o cancelamento responder (#3627,
// DEV-2026-263): o `UiAlertDialogAction` fechava no toque, antes da resposta. A página inteira
// monta; o servidor do cancelamento só responde quando o teste solta, com sucesso ou recusa.
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { beforeEach, describe, expect, it } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { mountSuspended, registerEndpoint } from '@nuxt/test-utils/runtime'
import { setResponseStatus } from 'h3'
import OrderPage from '~/pages/pedido/[ref]/index.vue'

// Cada chave do texto da casa diz o próprio nome; só as do diálogo têm a frase de verdade.
const types = readFileSync(join(process.cwd(), 'app/types/shopman.ts'), 'utf8')
const block = types.slice(types.indexOf('export interface TrackingCopyProjection'))
const copy = { ...Object.fromEntries([...block.slice(0, block.indexOf('\n}')).matchAll(/^ {2}(\w+)\??:/gm)].map(m => [m[1], m[1]])),
  cancel_cta: 'Cancelar pedido', cancel_dialog_title: 'Cancelar este pedido?', cancel_dialog_back: 'Voltar', cancel_dialog_confirm: 'Sim, cancelar' }
const cancel = { ref: 'cancel_order', kind: 'mutation', label: 'Cancelar pedido', priority: 'danger', enabled: true, reason: '',
  method: 'POST', href: '/api/v1/tracking/WEB-1/cancel/', payload_schema: {}, idempotency: 'none', confirmation: {} }
const tracking = (done: boolean) => ({ ref: 'WEB-1', status: done ? 'cancelled' : 'new', status_label: done ? 'Cancelado' : 'Recebido',
  status_color: 'info', is_preorder: false, when_display: null, copy, promise_deadline_label: '', progress_steps: [], total_display: 'R$ 13,00',
  promise: { state: 'received', title: 'Recebemos seu pedido', message: '', tone: 'info', deadline_at: null, deadline_kind: null, timer_mode: '',
    deadline_action: '', requires_active_notification: false, footnote: '', notification_topic: null, actions: [], payment_method: '',
    payment_method_label: '', pix_qr_code: null, pix_copy_paste: null, pix_expires_at: null, checkout_url: null, fulfillment_wait_kind: '', fulfillment_wait_until: null },
  delivery_fee_display: null, delivery_distance_display: null, is_delivery: false, timeline: [], items: [], delivery_fulfillments: [],
  pickup_fulfillments: [], fulfillments: [], pickup_info: null, actions: done ? [] : [cancel], is_active: !done, server_now_iso: new Date().toISOString(),
  payment_pending: false, payment_expired: false, payment_confirmed: false, payment_status_label: null, payment_expires_at: null,
  mock_payment_enabled: false, cancellation_note: '', cancellation_contact: null, waitlist_state: 'none', waitlist_deadline: null,
  waitlist_planned_for_display: null, confirmation_countdown: false, confirmation_expires_at: null, eta_display: null, whatsapp_url: '',
  support_url: '', share_text: '', share_cta: '', access_mode: 'full', is_debug: false, last_updated_iso: new Date().toISOString(),
  last_updated_display: 'agora', stale_after_seconds: 60 })

let cancelled = false
let refuse = false
let release: (() => void) | null = null
registerEndpoint('/api/v1/tracking/WEB-1/', () => tracking(cancelled))
registerEndpoint('/api/v1/tracking/WEB-1/cancel/', { method: 'POST',
  handler: event => new Promise((resolve) => {
    release = () => {
      if (refuse) { setResponseStatus(event as never, 409); resolve({ detail: 'O preparo já começou.' }); return } // o preparo começou
      cancelled = true
      resolve(tracking(true))
    }
  }) })

const dialog = () => document.querySelector('[role="alertdialog"]')
const button = (root: ParentNode, label: string) =>
  [...root.querySelectorAll('button')].find(b => b.textContent?.replace(/\s+/g, ' ').trim().startsWith(label)) as HTMLButtonElement | undefined
const settle = async (times = 8) => { for (let i = 0; i < times; i += 1) await flushPromises() }

/** Abre a página, toca no cancelar e no sim; o servidor ainda não respondeu. */
async function confirmsAndWaits () {
  const page = await mountSuspended(OrderPage, { route: '/pedido/WEB-1', attachTo: document.body })
  await settle()
  button(document, 'Cancelar pedido')!.click()
  await settle()
  button(dialog()!, 'Sim, cancelar')!.click()
  await settle()
  expect(dialog()).not.toBeNull()
  expect(button(dialog()!, 'Sim, cancelar')!.getAttribute('aria-busy')).toBe('true')
  expect(button(dialog()!, 'Voltar')!.disabled).toBe(true)
  return page
}

beforeEach(() => { cancelled = false; refuse = false; release = null; clearNuxtData() })

describe('Cancelar pedido: o sim espera o cancelamento responder', () => {
  it('a caixa fica aberta, girando e travada, o segundo toque não manda outro pedido, e fecha depois', async () => {
    const page = await confirmsAndWaits()
    const first = release
    button(dialog()!, 'Sim, cancelar')!.click()
    await settle()
    expect(release).toBe(first)
    release!()
    await settle(12)
    expect(dialog()).toBeNull()
    page.unmount()
  })

  it('recusado, a caixa fecha depois da resposta e o cancelar continua à mão', async () => {
    refuse = true
    const page = await confirmsAndWaits()
    release!()
    await settle(12)
    expect(dialog()).toBeNull()
    expect(button(document, 'Cancelar pedido')).toBeDefined()
    page.unmount()
  })
})
