export interface SsrReadTiming {
  kind: 'site' | 'shell' | 'primary' | 'fallback'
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
  fallbackPath?: string
  ownerRequest?: object
  reads: SsrReadTiming[]
  reported?: boolean
  /** Observa um fetch desta visita (`useStorefrontRequestFetch`), sem mudar corpo nem erro. */
  observe?: <T extends (...args: never[]) => Promise<unknown>>(fetcher: T) => T
}
