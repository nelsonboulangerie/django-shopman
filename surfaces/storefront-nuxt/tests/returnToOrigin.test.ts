import { describe, expect, it } from 'vitest'
import { returnToOrigin } from '../app/utils/returnToOrigin'

// DEV-2026-112: a página do botão da resposta, aberta no navegador do WhatsApp, devolve a
// pessoa ao navegador de onde ela começou, e só mostra o que funciona naquele aparelho.
describe('returnToOrigin', () => {
  const host = 'www.nelsonboulangerie.com.br'

  it('Safari no iPhone volta pelo esquema do Safari, com o nome certo', () => {
    expect(returnToOrigin('ios_safari', host)).toEqual({
      url: 'x-safari-https://www.nelsonboulangerie.com.br/entrar',
      label: 'Voltar ao Safari',
      line: 'Volte ao Safari, você já entrou.'
    })
  })

  it('Chrome no iPhone volta pelo esquema do Chrome', () => {
    expect(returnToOrigin('ios_chrome', host).url).toBe('googlechromes://www.nelsonboulangerie.com.br/entrar')
  })

  it('Chrome no Android volta por intent, com a loja como reserva', () => {
    const back = returnToOrigin('android_chrome', host)
    expect(back.url).toBe(
      'intent://www.nelsonboulangerie.com.br/entrar#Intent;scheme=https;package=com.android.chrome;'
      + 'S.browser_fallback_url=https%3A%2F%2Fwww.nelsonboulangerie.com.br%2Fentrar;end'
    )
    expect(back.label).toBe('Voltar ao Chrome')
  })

  it('o app instalado não tem endereço que o abra: só a linha, sem botão que falha', () => {
    expect(returnToOrigin('installed_app', host)).toEqual({ url: '', label: '', line: 'Volte ao app da loja, você já entrou.' })
  })

  it('navegador desconhecido: só a linha', () => {
    expect(returnToOrigin('phone', host)).toEqual({ url: '', label: '', line: 'Volte à loja, você já entrou.' })
  })
})
