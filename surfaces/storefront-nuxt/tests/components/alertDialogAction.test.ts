// O sim da caixa de confirmação do kit fecha DEPOIS da ação (#4459, DEV-2026-266). Era o
// `AlertDialogAction` do reka, que fecha no toque: a ação corria depois, sem sinal, nas onze
// caixas da loja. Agora ele gira e trava enquanto a promessa corre, e fecha quando ela
// assenta; a ação que resolve `false` deixa a caixa aberta.
import { afterEach, describe, expect, it } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { mountSuspended } from '@nuxt/test-utils/runtime'
import { defineComponent, h, ref } from 'vue'
import UiAlertDialog from '~/components/Ui/AlertDialog/AlertDialog.vue'
import UiAlertDialogContent from '~/components/Ui/AlertDialog/Content.vue'
import UiAlertDialogTitle from '~/components/Ui/AlertDialog/Title.vue'
import UiAlertDialogAction from '~/components/Ui/AlertDialog/Action.vue'

const open = ref(true)
const dialog = () => document.querySelector('[role="alertdialog"]')
const yes = () => dialog()!.querySelector('[data-slot="alert-dialog-action"]') as HTMLButtonElement

async function mountWith (onClick: () => unknown, disabled = false) {
  open.value = true
  const Harness = defineComponent({
    setup: () => () => h(UiAlertDialog, { 'open': open.value, 'onUpdate:open': (v: boolean) => { open.value = v } }, () =>
      h(UiAlertDialogContent, null, () => [h(UiAlertDialogTitle, null, () => 'Remover?'), h(UiAlertDialogAction, { onClick, disabled }, () => 'Remover')]))
  })
  const wrapper = await mountSuspended(Harness, { attachTo: document.body })
  await flushPromises()
  return wrapper
}

afterEach(() => { document.body.innerHTML = '' })

describe('UiAlertDialogAction: a caixa fecha depois da ação', () => {
  it('com promessa: fica aberta, girando e travada, e fecha quando ela assenta', async () => {
    let release!: () => void
    let calls = 0
    const wrapper = await mountWith(() => { calls += 1; return new Promise<void>((resolve) => { release = resolve }) })
    yes().click()
    await flushPromises()
    expect(open.value).toBe(true)
    expect(yes().getAttribute('aria-busy')).toBe('true')
    expect(yes().disabled).toBe(true)
    yes().click()
    expect(calls).toBe(1)
    release()
    await flushPromises()
    expect(open.value).toBe(false)
    wrapper.unmount()
  })

  it('a ação que devolve false, na promessa ou direto, deixa a caixa aberta (a tela mostra o erro nela)', async () => {
    for (const result of [() => Promise.resolve(false), () => false]) {
      const wrapper = await mountWith(result)
      yes().click()
      await flushPromises()
      expect(open.value).toBe(true)
      expect(yes().getAttribute('aria-busy')).toBeNull()
      wrapper.unmount()
    }
  })

  it('desligado pela tela (a confirmação desmarcada), o sim não chama a ação nem fecha', async () => {
    let calls = 0
    const wrapper = await mountWith(() => { calls += 1 }, true)
    expect(yes().disabled).toBe(true)
    yes().click()
    await flushPromises()
    expect(calls).toBe(0)
    expect(open.value).toBe(true)
    wrapper.unmount()
  })

  it('a ação que falha (rejeita ou lança) também fecha; clique sem promessa fecha na hora', async () => {
    for (const fails of [() => Promise.reject(new Error('falhou')), () => { throw new Error('falhou já') }]) {
      const failing = await mountWith(fails)
      yes().click()
      await flushPromises()
      expect(open.value).toBe(false)
      failing.unmount()
    }

    const sync = await mountWith(() => undefined)
    yes().click()
    await flushPromises()
    expect(open.value).toBe(false)
    sync.unmount()
  })
})
