interface NavigatorWithStandalone extends Navigator {
  standalone?: boolean
}

/** A loja está aberta como app instalado (tela de início), e não numa aba do navegador. */
export function isInstalledApp (): boolean {
  try {
    if (typeof window === 'undefined') return false
    if (window.matchMedia?.('(display-mode: standalone)').matches) return true
    return typeof navigator !== 'undefined' && Boolean((navigator as NavigatorWithStandalone).standalone)
  } catch {
    // silêncio-deliberado: sem a API, conta como aba do navegador
    return false
  }
}
