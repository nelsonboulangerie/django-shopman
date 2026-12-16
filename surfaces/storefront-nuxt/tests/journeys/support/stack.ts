import { randomInt } from 'node:crypto'
import { existsSync, mkdirSync, readFileSync, rmSync, statSync } from 'node:fs'
import { resolve } from 'node:path'
import { test as base, expect, type Browser, type BrowserContext, type BrowserContextOptions, type Page, type TestInfo } from '@playwright/test'
import { serverNowFrom } from '../../../scripts/experience-compare.mjs'

// A pilha que as jornadas usam: URLs vindas do ambiente (playwright.journeys.config.ts
// recusa rodar sem elas) e os papéis do elenco de dev
// (shopman/shop/management/commands/setup_operators.py, que o `seed` roda). Nada aqui cria
// estado: os apoios só fazem o que a pessoa faz na tela.
export const stack = {
  store: process.env.JOURNEY_STORE_URL!.replace(/\/$/, ''),
  gestor: process.env.JOURNEY_GESTOR_URL!.replace(/\/$/, ''),
  otpFile: process.env.JOURNEY_OTP_FILE!
}

// O elenco de setup_operators.py. A Gerente tem senha porque é ela quem abre os
// dispositivos; o superusuário (`admin`) nunca entra numa jornada.
export const cast = {
  manager: { username: 'joyce', name: 'Joyce', password: 'admin', pin: '1234' }
} as const

export const gestorViewport = { width: 1366, height: 768 } as const

/** O relógio da pilha (#3294). O `scripts/run_storefront_journeys.sh` grava em
 *  `TEST_STACK_CONTROL_DIR/clock` o instante em que a pilha começa (hoje, no meio da tarde
 *  da casa), e o Django, o worker e o seed andam a partir dele (config/test_clock.py). O
 *  navegador anda no MESMO relógio: o prazo do Pix, o tempo do aceite e o "hoje" da tela
 *  são contados do instante do servidor, não da hora em que a rodada caiu. Sem a pasta
 *  (pilha subida à mão, na hora real), o navegador fica na hora real, como o Django. */
export async function atStackTime (context: BrowserContext): Promise<void> {
  const dir = process.env.TEST_STACK_CONTROL_DIR
  if (!dir) return
  const path = resolve(dir, 'clock')
  if (!existsSync(path)) return
  await context.clock.setSystemTime(serverNowFrom(readFileSync(path, 'utf8'), statSync(path).mtimeMs, Date.now()))
}

/** O navegador de uma pessoa a mais na jornada (a operadora, o outro celular), no relógio
 *  da pilha. */
export async function newStackContext (browser: Browser, options: BrowserContextOptions): Promise<BrowserContext> {
  const context = await browser.newContext(options)
  await atStackTime(context)
  return context
}

/** O `test` das jornadas: o navegador da cliente já começa no relógio da pilha. */
export const test = base.extend({
  context: async ({ context }, use) => {
    await atStackTime(context)
    await use(context)
  }
})

/** Quem volta, do seed `--profile qa`. */
export interface ReturningCustomer { phone: string, name: string, home?: string }

/** O elenco de quem volta: cada papel é de UMA jornada, no projeto (tamanho de tela) em que
 *  ela o usa. O código por SMS tem espera de reenvio por telefone, e as jornadas de um
 *  projeto rodam em fila: a mesma cliente em duas jornadas do mesmo projeto cai na espera
 *  (a J10 e a J11 no computador usavam a Ana, uma logo depois da outra, #3294). */
export const returningCast = [
  { journey: 'J10', projects: ['cliente-375'], customer: { phone: '43993333333', name: 'João' } }, // CLI-003
  { journey: 'J10', projects: ['cliente-1366'], customer: { phone: '43995555555', name: 'Ana' } }, // CLI-005
  { journey: 'J11', projects: ['cliente-375'], customer: { phone: '43991111111', name: 'Maria', home: 'Rua Belo Horizonte, 540' } }, // CLI-001
  { journey: 'J11', projects: ['cliente-1366'], customer: { phone: '43993333333', name: 'João', home: 'Rua Paranaguá, 800' } }, // CLI-003
  // Com a Casa guardada e sem CPF no cadastro: o Carlos (CLI-006).
  { journey: 'X11', projects: ['cliente-375'], customer: { phone: '43996666666', name: 'Carlos' } },
  // Cartão fidelidade com casas vazias (2 de 10 selos): CLI-004.
  { journey: 'X10', projects: ['cliente-375'], customer: { phone: '43994444444', name: 'Café' } }
] as const satisfies ReadonlyArray<{ journey: string, projects: readonly string[], customer: ReturningCustomer }>

/** Quem volta nesta jornada, neste projeto. */
export function returningCustomer (journey: string, testInfo: Pick<TestInfo, 'project'>): ReturningCustomer {
  const role = returningCast.find(r => r.journey === journey && (r.projects as readonly string[]).includes(testInfo.project.name))
  if (!role) throw new Error(`a ${journey} não tem cliente que volta no projeto ${testInfo.project.name}`)
  return role.customer
}

/** Espera o Nuxt hidratar: digitar antes disso perde o texto. */
export async function settled (page: Page): Promise<void> {
  await page.waitForLoadState('domcontentloaded')
  await page.waitForFunction(() => {
    const root = document.querySelector('#__nuxt') as (Element & { __vue_app__?: unknown }) | null
    return Boolean(root?.__vue_app__)
  })
  // A loja e o Gestor mantêm SSE aberto: "networkidle" pode nunca chegar.
  await page.waitForLoadState('networkidle', { timeout: 5_000 }).catch(() => undefined)
}

const captureCount = new Map<string, number>()

/** Captura de um passo, anexada ao relatório e gravada em test-results/journeys. */
export async function capture (page: Page, testInfo: TestInfo, name: string): Promise<void> {
  const step = (captureCount.get(testInfo.testId) ?? 0) + 1
  captureCount.set(testInfo.testId, step)
  const path = testInfo.outputPath(`${String(step).padStart(2, '0')}-${name}.png`)
  await page.screenshot({ path, fullPage: false })
  await testInfo.attach(name, { path, contentType: 'image/png' })
}

/** O que o arquivo do sender tinha antes de a cliente pedir o código. */
export interface InboxMark { mtimeMs: number, code: string }

function readInbox (): InboxMark {
  if (!existsSync(stack.otpFile)) return { mtimeMs: 0, code: '' }
  return { mtimeMs: statSync(stack.otpFile).mtimeMs, code: readFileSync(stack.otpFile, 'utf8').trim() }
}

/** A caixa de entrada é UM arquivo para a pilha inteira: com dois workers (a J5 roda a 375 e
 *  a 1366 juntas, esperando o mesmo fechamento), dois pedidos de código ao mesmo tempo
 *  fariam um apagar o do outro. Quem pede o código segura a caixa até lê-lo. A trava é uma
 *  pasta (mkdir é atômico); uma trava de mais de 2 min é de um processo que morreu. */
export async function withInbox<T> (fn: () => Promise<T>): Promise<T> {
  const lock = `${stack.otpFile}.lock`
  const deadline = Date.now() + 120_000
  for (;;) {
    try {
      mkdirSync(lock)
      break
    } catch {
      const stale = existsSync(lock) && Date.now() - statSync(lock).mtimeMs > 120_000
      if (stale) rmSync(lock, { recursive: true, force: true })
      else if (Date.now() > deadline) throw new Error(`a caixa de entrada da pilha ficou presa (${lock})`)
      else await new Promise(resolve => setTimeout(resolve, 250))
    }
  }
  try {
    return await fn()
  } finally {
    rmSync(lock, { recursive: true, force: true })
  }
}

/** Marca a caixa de entrada antes de tocar em "Receber por SMS". */
export function inboxMark (): InboxMark {
  return readInbox()
}

/** O código que chegou depois da marca, lido do arquivo do sender (E2EFileSender), como a
 *  cliente leria o SMS. O sender troca o arquivo inteiro a cada envio. */
export async function readLoginCode (mark: InboxMark): Promise<string> {
  let code = ''
  await expect
    .poll(
      () => {
        const now = readInbox()
        const arrived = now.mtimeMs > mark.mtimeMs || (now.code !== mark.code && now.code !== '')
        code = arrived ? now.code : ''
        return code
      },
      { message: `código de entrada no arquivo do sender (${stack.otpFile})`, timeout: 60_000 }
    )
    .toMatch(/^\d{6}$/)
  return code
}

/** Um celular que nunca comprou na loja: DDD 43, nono dígito, sorteado por execução. */
export function newCustomerPhone (): string {
  // Sorteio, não relógio: dois workers que começam no mesmo milissegundo (a J5 roda a 375
  // e a 1366 juntas) geravam o MESMO número, e o segundo caía na espera do reenvio.
  const tail = String(randomInt(100_000_000)).padStart(8, '0')
  return `439${tail}`
}
