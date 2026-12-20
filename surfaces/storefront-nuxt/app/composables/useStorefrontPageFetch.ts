import type { StorefrontSsrRead } from '../../shared/types/ssrRead'
import { reuseSsrRead } from '#shared/utils/ssrRead'

/** Reaproveita apenas a promessa desta requisição SSR, nunca de outra visita. */
export function useStorefrontPageFetch (): typeof $fetch | undefined {
  if (import.meta.client) return undefined
  const state = useRequestEvent()?.context.storefrontSsrRead as StorefrontSsrRead | undefined
  const fetch = useStorefrontRequestFetch()
  return reuseSsrRead(state, fetch) ?? fetch
}

/**
 * O BFF já antecipou esta leitura pública nesta requisição SSR? Só a visita
 * anônima tem leitura antecipada (`server/plugins/ssrRead.ts`). Ler no SSR o que
 * já está em curso não soma espera ao HTML.
 */
export function useSsrReadAnticipated (path: string): boolean {
  if (import.meta.client) return false
  const state = useRequestEvent()?.context.storefrontSsrRead as StorefrontSsrRead | undefined
  return (!!state?.primary && state.primaryPath === path) || (!!state?.secondary && state.secondaryPath === path)
}
