/**
 * Por onde a página do botão da resposta (aberta no navegador embutido do WhatsApp) devolve
 * a pessoa ao navegador de onde ela começou a entrar (DEV-2026-112).
 *
 * - Safari no iPhone: `x-safari-https://` (iOS 17 ou mais novo).
 * - Chrome no iPhone: `googlechromes://`.
 * - Chrome no Android: `intent://`, com a própria loja como reserva.
 * - App instalado no iPhone, ou navegador sem endereço que o abra: nenhum. A página diz
 *   para voltar, e a tela de lá entra sozinha.
 *
 * O destino é /entrar: no navegador de origem, ele encontra a espera (localStorage) e o
 * cookie da sessão que foi liberada, e entra.
 */
export type ReturnVia = 'ios_safari' | 'ios_chrome' | 'android_chrome' | 'installed_app' | 'phone' | ''

export interface ReturnToOrigin {
  url: string
  label: string
  line: string
}

export function returnToOrigin (via: string, host: string): ReturnToOrigin {
  const path = '/entrar'
  switch (via) {
    case 'ios_safari':
      return { url: `x-safari-https://${host}${path}`, label: 'Voltar ao Safari', line: 'Volte ao Safari, você já entrou.' }
    case 'ios_chrome':
      return { url: `googlechromes://${host}${path}`, label: 'Voltar ao Chrome', line: 'Volte ao Chrome, você já entrou.' }
    case 'android_chrome': {
      const fallback = encodeURIComponent(`https://${host}${path}`)
      return {
        url: `intent://${host}${path}#Intent;scheme=https;package=com.android.chrome;S.browser_fallback_url=${fallback};end`,
        label: 'Voltar ao Chrome',
        line: 'Volte ao Chrome, você já entrou.'
      }
    }
    case 'installed_app':
      return { url: '', label: '', line: 'Volte ao app da loja, você já entrou.' }
    default:
      return { url: '', label: '', line: 'Volte à loja, você já entrou.' }
  }
}
