// O mock dos e2e não pode plantar `csrftoken` numa leitura comum: o navegador de
// teste tem de chegar ao primeiro clique tão limpo quanto o de uma cliente nova.
// A semente é do BFF (`server/utils/djangoProxy.ts`), que pede a leitura da
// sacola com `x-shopman-session-seed` antes da primeira escrita e recebe token e
// sessão como o Django real devolve. Ver
// docs/reports/go-live-acceleration-20260929/04-bug-segundo-clique.md, achado A.
import { spawn, type ChildProcess } from 'node:child_process'
import { once } from 'node:events'
import { createServer } from 'node:net'
import { fileURLToPath } from 'node:url'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'

const MOCK = fileURLToPath(new URL('./e2e/mockBackend.mjs', import.meta.url))
const SEED_HEADER = 'x-shopman-session-seed'

let child: ChildProcess | null = null
let base = ''

async function freePort (): Promise<number> {
  return await new Promise((resolve, reject) => {
    const probe = createServer()
    probe.once('error', reject)
    probe.listen(0, '127.0.0.1', () => {
      const address = probe.address()
      const port = typeof address === 'object' && address ? address.port : 0
      probe.close(() => resolve(port))
    })
  })
}

async function waitForMock (): Promise<void> {
  for (let attempt = 0; attempt < 100; attempt += 1) {
    try {
      if ((await fetch(`${base}/`)).ok) return
    } catch {
      // ainda subindo
    }
    await new Promise(resolve => setTimeout(resolve, 50))
  }
  throw new Error('o mock dos e2e não subiu')
}

function cookiesOf (response: Response): string {
  return response.headers.get('set-cookie') || ''
}

beforeAll(async () => {
  const port = await freePort()
  base = `http://127.0.0.1:${port}`
  child = spawn(process.execPath, [MOCK], {
    env: { ...process.env, MOCK_PORT: String(port) },
    stdio: ['ignore', 'pipe', 'pipe']
  })
  await waitForMock()
})

afterAll(async () => {
  if (!child || child.exitCode !== null) return
  child.kill()
  await once(child, 'exit')
})

describe('mock dos e2e e a semente de CSRF', () => {
  it('leitura comum não planta csrftoken: o navegador continua limpo', async () => {
    const response = await fetch(`${base}/api/v1/storefront/cart/`)
    expect(response.status).toBe(200)
    expect(cookiesOf(response)).not.toContain('csrftoken=')
    expect(cookiesOf(response)).not.toContain('sessionid=')
  })

  it('a semente do BFF planta csrftoken e sessionid, como o Django', async () => {
    const response = await fetch(`${base}/api/v1/storefront/cart/`, {
      headers: { [SEED_HEADER]: '1' }
    })
    expect(response.status).toBe(200)
    expect(cookiesOf(response)).toContain('csrftoken=e2e-mock')
    expect(cookiesOf(response)).toContain('sessionid=e2e-mock')
  })

  it('o PUT devolve a quantidade pedida, inclusive zero para remover', async () => {
    const put = async (qty: number) => {
      const response = await fetch(`${base}/api/v1/cart/skus/CROISSANT-CONTRATO/`, {
        method: 'PUT',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ qty })
      })
      expect(response.status).toBe(200)
      return await response.json() as { cart?: { items_count?: number } }
    }

    const removed = await put(0)
    expect(removed.cart, JSON.stringify(removed)).toBeTruthy()
    expect(removed.cart!.items_count).toBe(0)

    const added = await put(2)
    expect(added.cart, JSON.stringify(added)).toBeTruthy()
    expect(added.cart!.items_count).toBe(2)
  })
})
