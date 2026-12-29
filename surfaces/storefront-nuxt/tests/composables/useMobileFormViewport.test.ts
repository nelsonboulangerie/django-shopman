import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h, nextTick, ref } from 'vue'
import { mountSuspended } from '@nuxt/test-utils/runtime'
import { isTextEntryControl, useMobileFormViewport } from '~/composables/useMobileFormViewport'

const media = vi.fn((query: string) => ({
  matches: query.includes('max-width') || query.includes('pointer: coarse'),
  media: query,
  addEventListener: () => {},
  removeEventListener: () => {}
}))

beforeEach(() => {
  vi.stubGlobal('matchMedia', media)
  document.documentElement.classList.remove('shop-form-keyboard-open')
})

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  document.body.innerHTML = ''
  document.documentElement.classList.remove('shop-form-keyboard-open')
})

describe('useMobileFormViewport', () => {
  it('distingue campo de digitação de rádio e botão', () => {
    expect(isTextEntryControl(document.createElement('input'))).toBe(true)
    expect(isTextEntryControl(document.createElement('textarea'))).toBe(true)
    const radio = document.createElement('input')
    radio.type = 'radio'
    expect(isTextEntryControl(radio)).toBe(false)
    expect(isTextEntryControl(document.createElement('button'))).toBe(false)
  })

  it('recolhe o chrome durante a digitação e o restaura no blur', async () => {
    const root = ref<HTMLElement | null>(null)
    const Harness = defineComponent({
      setup () {
        const keyboard = useMobileFormViewport(root)
        return () => h('main', {
          ref: root,
          onFocusin: keyboard.onFocusIn,
          onFocusout: keyboard.onFocusOut
        }, [h('input', { id: 'editor' }), h('input', { id: 'choice', type: 'radio' })])
      }
    })
    const wrapper = await mountSuspended(Harness, { attachTo: document.body })
    const editor = wrapper.find<HTMLInputElement>('#editor')

    await editor.trigger('focusin')
    expect(document.documentElement.classList.contains('shop-form-keyboard-open')).toBe(true)

    ;(editor.element as HTMLInputElement).blur()
    await editor.trigger('focusout')
    await new Promise(resolve => requestAnimationFrame(resolve))
    await nextTick()
    expect(document.documentElement.classList.contains('shop-form-keyboard-open')).toBe(false)
    wrapper.unmount()
  })

  // A ordem dos eventos é a do navegador. O campo perde o foco no início do clique, e o botão
  // tocado o recebe: a barra que voltasse ali cobriria o botão, e o clique se perderia.
  it.each([
    { gesto: 'mouse', antes: ['pointerdown', 'mousedown'], fim: ['pointerup', 'mouseup'] },
    { gesto: 'toque', antes: ['pointerdown', 'pointerup', 'mousedown'], fim: ['mouseup'] },
    { gesto: 'gesto que vira rolagem', antes: ['pointerdown'], fim: ['pointercancel'] }
  ])('$gesto: o chrome só volta quando o gesto termina', async ({ antes, fim }) => {
    const root = ref<HTMLElement | null>(null)
    const Harness = defineComponent({
      setup () {
        const keyboard = useMobileFormViewport(root)
        return () => h('main', {
          ref: root,
          onFocusin: keyboard.onFocusIn,
          onFocusout: keyboard.onFocusOut
        }, [h('input', { id: 'editor' }), h('button', { id: 'manual' })])
      }
    })
    const wrapper = await mountSuspended(Harness, { attachTo: document.body })
    const frame = async () => {
      await new Promise(resolve => requestAnimationFrame(resolve))
      await nextTick()
    }
    const recolhido = () => document.documentElement.classList.contains('shop-form-keyboard-open')
    const editor = wrapper.find<HTMLInputElement>('#editor')
    const manual = wrapper.find<HTMLButtonElement>('#manual')
    editor.element.focus()
    await editor.trigger('focusin')

    for (const evento of antes) {
      await manual.trigger(evento)
      await frame()
    }
    manual.element.focus()
    await editor.trigger('focusout')
    await manual.trigger('focusin')
    await frame()
    expect(recolhido()).toBe(true)

    for (const evento of fim) await manual.trigger(evento)
    await frame()
    expect(recolhido()).toBe(false)
    wrapper.unmount()
  })
})
