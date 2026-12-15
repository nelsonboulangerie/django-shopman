import type { StorefrontSsrRead } from '../../shared/types/ssrRead'

/**
 * O fetch das leituras do SSR desta visita, observado pelo `server/plugins/ssrRead.ts`.
 *
 * Até o nuxt 4.6, o `useRequestFetch()` devolvia o `event.$fetch`, e o plugin observava
 * trocando esse fetch. Desde o 4.7 ele monta um fetch próprio por visita, e a troca não
 * chega mais às leituras da página: o Server-Timing e o log perdiam o shell, o site e o
 * fallback do cardápio. O plugin deixa o observador na visita, e a página o pede aqui.
 */
export function useStorefrontRequestFetch (): typeof $fetch {
  if (import.meta.client) return $fetch
  const fetch = useRequestFetch()
  const state = useRequestEvent()?.context.storefrontSsrRead as StorefrontSsrRead | undefined
  return state?.observe ? state.observe(fetch) : fetch
}
