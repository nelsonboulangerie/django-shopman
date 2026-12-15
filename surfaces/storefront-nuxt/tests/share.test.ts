import { afterEach, describe, expect, it, vi } from 'vitest'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import * as share from '../app/utils/share'
import { shareNatively, whatsAppShareHref } from '../app/utils/share'

const SUMMARY = 'Pedido WEB-1 na Nelson Boulangerie\n2× Croissant\nRetirada: hoje · 15:00 às 15:30'

describe('link de fallback do WhatsApp', () => {
  it('usa o endpoint de envio, nao o click-to-chat sem telefone', () => {
    // `wa.me/?text=` tem o telefone VAZIO e cai na pagina "Continue to Chat",
    // que perde o texto — era por isso que so o link cru chegava.
    const href = whatsAppShareHref(SUMMARY)

    expect(href).toContain('api.whatsapp.com/send')
    expect(href).not.toContain('wa.me/?')
  })

  it('leva o resumo inteiro, com as quebras de linha', () => {
    const href = whatsAppShareHref(SUMMARY)

    expect(new URL(href).searchParams.get('text'))
      .toBe(SUMMARY)
  })

  it('sem mensagem nao oferece link', () => {
    expect(whatsAppShareHref('   ')).toBe('')
  })
})

describe('Enviar resumo do pedido', () => {
  it('manda o texto do servidor e nenhum link do pedido', () => {
    // O link do pedido so abre para quem o fez: quem o recebia via
    // "Nao encontramos este pedido" (beta 06/11).
    const page = readFileSync(resolve(__dirname, '../app/pages/pedido/[ref]/index.vue'), 'utf8')

    expect(page).toContain("tracking.value?.share_text?.trim()")
    expect(page).not.toContain('orderShareUrl')
    expect(page).not.toContain('window.location.origin')
  })
})

// K2 (#3918): a folha do sistema que recusava (webview sem ela, permissão negada) e o
// cliente que desistia davam o mesmo `false`, e a tela não podia distinguir: o toque
// em "Enviar resumo" acabava em nada. Desistir é escolha; recusar é falha com saída.
describe('folha de compartilhar do sistema', () => {
  afterEach(() => { vi.unstubAllGlobals() })

  function shareThat (outcome: () => Promise<void>) {
    vi.stubGlobal('navigator', { share: vi.fn(outcome) })
  }

  it('cliente que desiste conta como folha aberta', async () => {
    shareThat(() => Promise.reject(Object.assign(new Error('cancelado'), { name: 'AbortError' })))
    expect(await shareNatively(SUMMARY)).toBe(true)
  })

  it('sistema que recusa é falha', async () => {
    shareThat(() => Promise.reject(Object.assign(new Error('negado'), { name: 'NotAllowedError' })))
    expect(await shareNatively(SUMMARY)).toBe(false)
  })

  it('folha que abriu e enviou', async () => {
    shareThat(() => Promise.resolve())
    expect(await shareNatively(SUMMARY)).toBe(true)
  })
})

describe('Enviar resumo: a folha que recusa não acaba em nada', () => {
  afterEach(() => { vi.unstubAllGlobals() })

  const HREF = whatsAppShareHref(SUMMARY)

  async function tap (outcome: () => Promise<void>) {
    // Pelo namespace: no main de antes a função não existe e o aceite reprova por assertion.
    expect(typeof (share as Record<string, unknown>).shareSummary).toBe('function')
    vi.stubGlobal('navigator', { share: vi.fn(outcome) })
    const notify = vi.fn()
    const open = vi.fn()
    await (share as unknown as { shareSummary: (m: string, h: string, n: typeof notify, o: typeof open) => Promise<void> })
      .shareSummary(SUMMARY, HREF, notify, open)
    return { notify, open }
  }

  it('recusada, avisa e oferece o WhatsApp, que abre o resumo no toque da ação', async () => {
    const { notify, open } = await tap(() => Promise.reject(Object.assign(new Error('negado'), { name: 'NotAllowedError' })))

    expect(notify).toHaveBeenCalledOnce()
    const notice = notify.mock.calls[0]![0] as { message: string, action: { label: string, onClick: () => void } }
    expect(notice.message).toBe('Não deu para abrir o compartilhar.')
    expect(notice.action.label).toBe('Enviar pelo WhatsApp')
    expect(open).not.toHaveBeenCalled()
    notice.action.onClick()
    expect(open).toHaveBeenCalledWith(HREF)
  })

  it('cliente que desiste não recebe aviso', async () => {
    const { notify } = await tap(() => Promise.reject(Object.assign(new Error('cancelado'), { name: 'AbortError' })))
    expect(notify).not.toHaveBeenCalled()
  })

  it('a página usa o Enviar resumo com a saída', () => {
    const page = readFileSync(resolve(__dirname, '../app/pages/pedido/[ref]/index.vue'), 'utf8')
    expect(page).toContain('await shareSummary(shareText.value, shareHref.value,')
  })
})
