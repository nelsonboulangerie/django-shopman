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

  // A ordem dos eventos é a do navegador; `pointerdown 1` é o ponteiro de número 1. O campo perde o
  // foco no início do clique e o botão tocado o recebe: a barra que voltasse ali cobriria o botão.
  it.each([
    ['mouse', 'pointerdown 1 mouse, mousedown, sai do campo, quadro, recolhido, pointerup 1 mouse, mouseup, quadro, de volta'],
    ['toque', 'pointerdown 2 touch, pointerup 2 touch, quadro, mousedown, sai do campo, recolhido, mouseup, quadro, de volta'],
    ['toque que vira rolagem', 'pointerdown 2 touch, sai do campo, quadro, recolhido, pointercancel 2 touch, quadro, de volta'],
    ['mouse que vira arrasto', 'pointerdown 1 mouse, mousedown, sai do campo, quadro, recolhido, pointercancel 1 mouse, quadro, de volta'],
    ['mouse que solta num horário desabilitado, sem mouseup', 'pointerdown 1 mouse, mousedown, sai do campo, quadro, recolhido, pointerup 1 mouse, quadro, de volta'],
    ['dois cliques sem quadro entre eles', 'pointerdown 1 mouse, mousedown, pointerup 1 mouse, mouseup, pointerdown 1 mouse, mousedown, sai do campo, quadro, recolhido, pointerup 1 mouse, mouseup, quadro, de volta'],
    ['mouse preso com toque solto', 'pointerdown 1 mouse, mousedown, sai do campo, pointerdown 2 touch, pointerup 2 touch, mousedown, mouseup, quadro, recolhido, pointerup 1 mouse, mouseup, quadro, de volta'],
    ['mouse preso com toque cancelado', 'pointerdown 1 mouse, mousedown, sai do campo, pointerdown 2 touch, pointercancel 2 touch, quadro, recolhido, pointerup 1 mouse, mouseup, quadro, de volta']
  ])('%s: o chrome só volta com a tela solta', async (_gesto, passos) => {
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
    const editor = wrapper.find<HTMLInputElement>('#editor')
    const manual = wrapper.find<HTMLButtonElement>('#manual')
    editor.element.focus()
    await editor.trigger('focusin')

    for (const [n, passo] of passos.split(', ').entries()) {
      if (passo === 'quadro') {
        await new Promise(resolve => requestAnimationFrame(resolve))
        await nextTick()
      } else if (passo === 'sai do campo') {
        manual.element.focus()
        await editor.trigger('focusout')
        await manual.trigger('focusin')
      } else if (passo === 'recolhido' || passo === 'de volta') {
        const recolhido = document.documentElement.classList.contains('shop-form-keyboard-open')
        expect(recolhido, `passo ${n + 1}`).toBe(passo === 'recolhido')
      } else {
        const [tipo = '', id, pointerType] = passo.split(' ')
        manual.element.dispatchEvent(id
          ? new PointerEvent(tipo, { bubbles: true, pointerId: Number(id), pointerType })
          : new MouseEvent(tipo, { bubbles: true }))
      }
    }
    wrapper.unmount()
  })
})
