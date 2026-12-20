export interface SsrReadTiming {
  kind: 'site' | 'shell' | 'primary' | 'secondary' | 'fallback'
  startedAt: number
  finishedAt?: number
  statuses: number[]
  errorCode?: string
  networkCodes?: string[]
}

export interface StorefrontSsrRead {
  id: string
  route: 'catalog' | 'product'
  startedAt: number
  primaryPath: string
  primary?: Promise<unknown>
  primaryRaw?: Promise<unknown>
  primaryRawResponse?: unknown
  primaryRawReceivedAtMs?: number
  /**
   * A segunda leitura pública da página, antecipada junto da principal: as sugestões do
   * produto. Assim o HTML do servidor traz o que a pessoa vê, sem somar outra espera.
   */
  secondaryPath?: string
  secondary?: Promise<unknown>
  fallbackPath?: string
  ownerRequest?: object
  reads: SsrReadTiming[]
  reported?: boolean
  /** Observa um fetch desta visita (`useStorefrontRequestFetch`), sem mudar corpo nem erro. */
  observe?: <T extends (...args: never[]) => Promise<unknown>>(fetcher: T) => T
}
