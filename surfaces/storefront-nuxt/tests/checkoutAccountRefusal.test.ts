// #3286: a recusa do envio por mudança na conta chega com a frase da casa e com a
// saída que resolve, nunca como o texto do Core num toast sem caminho.
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'
import { checkoutAccountRefusal, SIGN_IN_AGAIN_HREF } from '../app/utils/checkoutAccountRefusal'

const SUPPORT = 'https://wa.me/554333231997'

describe('checkoutAccountRefusal', () => {
  it('a identidade que mudou manda entrar de novo', () => {
    expect(checkoutAccountRefusal({
      detail: 'Seus dados mudaram durante o envio. O pedido não foi enviado.',
      error_code: 'customer_identity_changed'
    }, SUPPORT)).toEqual({
      kind: 'customer_identity_changed',
      message: 'Seus dados mudaram durante o envio. O pedido não foi enviado.',
      action: { label: 'Entrar de novo', to: SIGN_IN_AGAIN_HREF }
    })
  })

  it('a sessão que caiu no envio oferece entrar e voltar ao checkout', () => {
    expect(checkoutAccountRefusal({
      detail: 'Entre por telefone para continuar.',
      error_code: 'authentication_required'
    }, SUPPORT)).toEqual({
      kind: 'authentication_required',
      message: 'Entre por telefone para continuar.',
      action: { label: 'Entrar', to: '/entrar?next=/finalizar' }
    })
  })

  it('o ref e o telefone de titulares diferentes pedem a mesma entrada', () => {
    expect(checkoutAccountRefusal({ error_code: 'customer_identity_mismatch' }, SUPPORT))
      .toMatchObject({ action: { label: 'Entrar de novo', to: SIGN_IN_AGAIN_HREF } })
  })

  it('a conta inativa manda falar com a loja no WhatsApp', () => {
    expect(checkoutAccountRefusal({
      detail: 'Sua conta não está ativa. O pedido não foi enviado.',
      error_code: 'customer_inactive'
    }, SUPPORT)).toEqual({
      kind: 'customer_inactive',
      message: 'Sua conta não está ativa. O pedido não foi enviado.',
      action: { label: 'Falar com a loja', href: SUPPORT, target: '_blank' }
    })
  })

  it('a sacola anonimizada e a bloqueada também falam com a loja', () => {
    expect(checkoutAccountRefusal({ error_code: 'session_anonymized' }, SUPPORT))
      .toMatchObject({ action: { label: 'Falar com a loja', href: SUPPORT } })
    expect(checkoutAccountRefusal({ error_code: 'locked' }, SUPPORT))
      .toMatchObject({ action: { label: 'Falar com a loja', href: SUPPORT } })
  })

  it('sem o WhatsApp da casa, a saída é recomeçar pelo cardápio', () => {
    expect(checkoutAccountRefusal({ error_code: 'customer_inactive' }))
      .toMatchObject({ action: { label: 'Ver o cardápio', to: '/menu' } })
  })

  it('sem a frase da API, a tela diz a frase da casa', () => {
    expect(checkoutAccountRefusal({ error_code: 'customer_inactive' }))
      .toMatchObject({ message: 'Sua conta não está ativa. O pedido não foi enviado.' })
  })

  it('as outras recusas seguem o caminho de sempre', () => {
    expect(checkoutAccountRefusal({ detail: 'Sua sacola mudou.', error_code: 'revision_changed' })).toBeNull()
    expect(checkoutAccountRefusal({ detail: 'Informe o endereço de entrega.', field: 'delivery_address' })).toBeNull()
    expect(checkoutAccountRefusal(undefined)).toBeNull()
  })
})

describe('finalizar.vue trata a recusa de conta com o aviso de página, sem toast', () => {
  const source = readFileSync(join(fileURLToPath(new URL('..', import.meta.url)), 'app/pages/finalizar.vue'), 'utf8')
  const handled = source.indexOf('checkoutAccountRefusal(data,')
  const branch = source.slice(handled, source.indexOf('// Preço/cupom mudou', handled))

  it('lê a recusa antes do toast genérico', () => {
    expect(handled).toBeGreaterThan(-1)
    expect(handled).toBeLessThan(source.lastIndexOf('useSonner.error(serverError.value)'))
  })

  it('nenhum toast na recusa de conta', () => {
    expect(branch).not.toMatch(/useSonner/)
  })

  it('o aviso é de atenção, nesta página, com a ação que a recusa decidiu', () => {
    expect(branch).toMatch(/showPageNotice\(accountRefusal\.message, route\.path, \{\s*tone: 'attention',\s*action: accountRefusal\.action/)
  })

  it('a sacola anonimizada some da tela junto com a chave que a API esqueceu', () => {
    expect(branch).toMatch(/accountRefusal\.kind === 'session_anonymized'\) clearCart\(\)/)
  })
})
