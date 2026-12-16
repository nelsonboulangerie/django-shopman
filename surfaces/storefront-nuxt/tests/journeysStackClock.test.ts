import { mkdtempSync, rmSync, utimesSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, beforeAll, describe, expect, it } from 'vitest'

// O navegador das jornadas anda no relógio da pilha (#3294). O Django começa no instante
// que o scripts/run_storefront_journeys.sh grava em TEST_STACK_CONTROL_DIR/clock; se o
// navegador ficasse na hora real, o prazo do Pix e o tempo do aceite seriam contados de
// outro dia. Todo navegador das jornadas (o da cliente e os que a jornada abre: a
// operadora, o outro celular) acerta a hora antes da primeira tela.

type Support = typeof import('./journeys/support/stack')
let support: Support
const before = process.env.TEST_STACK_CONTROL_DIR

beforeAll(async () => {
  // O apoio das jornadas lê a pilha do ambiente ao ser importado.
  process.env.JOURNEY_STORE_URL ||= 'http://loja.jornadas.localhost:3190'
  process.env.JOURNEY_GESTOR_URL ||= 'http://gestor.jornadas.localhost:3194'
  process.env.JOURNEY_OTP_FILE ||= join(tmpdir(), 'jornadas-code')
  support = await import('./journeys/support/stack')
})

afterEach(() => {
  if (before === undefined) delete process.env.TEST_STACK_CONTROL_DIR
  else process.env.TEST_STACK_CONTROL_DIR = before
})

function fakeContext () {
  const times: Date[] = []
  const context = { clock: { setSystemTime: async (date: Date) => { times.push(date) } } }
  return { times, context: context as unknown as Parameters<Support['atStackTime']>[0] }
}

function stackClock (instant: string, writtenMsAgo: number): string {
  const dir = mkdtempSync(join(tmpdir(), 'relogio-pilha-'))
  writeFileSync(join(dir, 'clock'), instant)
  const written = new Date(Date.now() - writtenMsAgo)
  utimesSync(join(dir, 'clock'), written, written)
  return dir
}

describe('o relógio do navegador nas jornadas (#3294)', () => {
  it('o navegador da cliente começa no instante da pilha, que já andou desde a gravação', async () => {
    expect(typeof support.atStackTime).toBe('function')
    const dir = stackClock('2026-12-15T19:00:00-03:00', 600_000)
    process.env.TEST_STACK_CONTROL_DIR = dir
    try {
      const { times, context } = fakeContext()
      await support.atStackTime(context)
      expect(times).toHaveLength(1)
      // 19h na casa mais os 10 min desde a gravação, e não a hora real.
      expect(Math.abs(times[0]!.getTime() - Date.parse('2026-12-15T22:10:00Z'))).toBeLessThan(60_000)
    } finally {
      rmSync(dir, { recursive: true, force: true })
    }
  })

  it('o navegador que a jornada abre (a operadora, o outro celular) também', async () => {
    expect(typeof support.newStackContext).toBe('function')
    const dir = stackClock('2026-12-15T19:00:00-03:00', 0)
    process.env.TEST_STACK_CONTROL_DIR = dir
    try {
      const { times, context } = fakeContext()
      const options: unknown[] = []
      const browser = { newContext: async (opts: unknown) => { options.push(opts); return context } }
      const opened = await support.newStackContext(browser as unknown as Parameters<Support['newStackContext']>[0], { locale: 'pt-BR' })
      expect(opened).toBe(context)
      expect(options).toEqual([{ locale: 'pt-BR' }])
      expect(times).toHaveLength(1)
      expect(Math.abs(times[0]!.getTime() - Date.parse('2026-12-15T22:00:00Z'))).toBeLessThan(60_000)
    } finally {
      rmSync(dir, { recursive: true, force: true })
    }
  })

  it('sem o relógio da pilha (pilha à mão, na hora real), o navegador fica na hora real', async () => {
    expect(typeof support.atStackTime).toBe('function')
    delete process.env.TEST_STACK_CONTROL_DIR
    const { times, context } = fakeContext()
    await support.atStackTime(context)
    expect(times).toEqual([])
  })
})
