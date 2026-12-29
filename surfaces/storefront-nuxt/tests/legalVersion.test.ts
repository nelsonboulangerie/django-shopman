import { createHash } from 'node:crypto'
import { readdirSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// A trava do RELÓGIO das páginas legais, e a do armazenamento no navegador.
//
// ## Por que ela existe
//
// A política de privacidade prometia, com estas palavras: *"Quando esta política mudar,
// a data no topo muda junto"*. Não mudava — a data era uma string cravada no `.vue`. A
// página de termos foi editada em 28/08/2026 e em 22/09/2026 e continuou anunciando
// "20 de agosto de 2026".
//
// Prometer o que o código não faz é a forma mais cara de mentir, porque **parece
// cuidado**: quem lê a data confia nela exatamente por ela existir.
//
// Agora a data vem da versão do documento (`shopman/storefront/presentation/legal.py`),
// e esta trava fecha o único buraco que sobra — mudar o texto e não mudar a versão.
//
// ## Como consertar quando ela reprovar
//
// Ela vai reprovar toda vez que você editar o texto de uma das páginas. É de propósito:
// 1. troque `LEGAL_VERSION` e `LEGAL_UPDATED_AT` em `shopman/storefront/presentation/legal.py`;
// 2. grave aqui o resumo novo que a mensagem de falha imprime.
// Dois gestos conscientes, que é o que faltava.

const raiz = resolve(__dirname, '..')
const paginas = ['app/pages/privacidade.vue', 'app/pages/termos.vue'] as const

// Atributo que CARREGA documento: o título (`<LegalDocument title>`), o destino de
// um link e as condições que ligam ou desligam um trecho. O resto de uma tag —
// nome, classe, `id` de âncora, `data-*` — é apresentação.
const TEXT_ATTRIBUTES = /(?:^|\s)(?::|v-bind:)?(title|to|href|v-if|v-else-if|v-for)="([^"]*)"/g

/**
 * Só o TEXTO que o cliente lê. Comentário, script e marcação mudam sem mudar o
 * documento: trocar `<section class>` por `<LegalSection>` (23/09/2026, índice e
 * seções numeradas) não é versão nova. O que fica: as palavras, o negrito (`**`),
 * o item de lista (`•`), o destino dos links e as condições de cada trecho.
 */
function textoDaPagina (caminho: string): string {
  const fonte = readFileSync(resolve(raiz, caminho), 'utf8')
  const template = fonte.slice(fonte.indexOf('<template>'))
  return template
    .replace(/<!--[\s\S]*?-->/g, '')
    .replace(/<\/?strong>/g, '**')
    .replace(/<li\b/g, ' • <li')
    .replace(/<[^>]*>/g, tag => ' ' + [...tag.matchAll(TEXT_ATTRIBUTES)]
      .map(([, name, value]) => (name === 'title' ? value : `${name}=${value}`))
      .join(' ') + ' ')
    .replace(/\s+/g, ' ')
    .trim()
}

function resumo (): string {
  const hash = createHash('sha256')
  for (const pagina of paginas) hash.update(textoDaPagina(pagina))
  return hash.digest('hex').slice(0, 16)
}

/**
 * Resumo do texto publicado na versão abaixo. Muda junto com ela, nunca sozinho.
 *
 * Pode mudar SEM a versão mudar só quando se prova que nenhuma palavra mudou. Foi
 * assim duas vezes. Em 23/09/2026 a régua passou a ignorar marcação: calculada sobre
 * o texto do `main` ANTES da troca de apresentação e sobre o texto depois, ela deu o
 * mesmo valor (`54ef09fa038daa8a`), a prova de que nenhuma palavra mudou.
 *
 * 2026-09-24: reescrita das duas páginas para ficarem curtas e inequívocas, com uma
 * mudança de mérito no §7 dos termos (produto com problema: a loja analisa e resolve,
 * dentro do CDC). Versão nova, resumo novo.
 *
 * 2026-09-24, depois: as páginas passaram de /privacy e /terms para /privacidade e
 * /termos (a loja fala português com o cliente; os caminhos antigos não redirecionam:
 * pré-go-live, o Google reindexa).
 * O diff dos dois `.vue` é só o destino dos dois links de termos.vue para a política
 * (`to="/privacy"` → `to="/privacidade"`): mesmo documento, endereço novo. A régua
 * conta destino de link, então o resumo mudou (`23d85fed71300bf0` → `051f28aae9f18c86`);
 * a versão não, porque o cliente não lê palavra nova.
 *
 * 2026-11-05: a frase do aviso de volta na política ("e para se você desligar as
 * mensagens", beta 05/11, LOJA-08) virou frase inteira. Palavra nova, versão nova.
 *
 * 2026-11-06: §7 dos termos com a regra do dono para cancelar. Antes do preparo o
 * cliente cancela na tela, pago ou não, e o valor volta inteiro; depois, não cancela
 * e fala com o responsável. A solicitação com protocolo deixou de existir.
 *
 * 2026-11-12: a lista "Com quem divide" ganhou a hospedagem (DigitalOcean, servidores
 * nos Estados Unidos) e a frase da Anthropic passou a dizer nome e endereço da
 * entrega. A lista sai de `shopman/shop/privacy_inventory.py`, não dos `.vue`: o
 * resumo do texto fica o mesmo, mas o cliente lê terceiro novo, então a versão muda.
 *
 * 2026-11-18: os termos ganharam a cláusula do pedido não retirado, em "Retirada e
 * entrega" (#2613, texto aprovado pelo dono): o que ainda puder voltar à venda é
 * devolvido pelo mesmo meio de pagamento; o que se perdeu fica com a loja.
 *
 * 2026-11-20: a política ganhou o uso da cópia anonimizada das mensagens do WhatsApp
 * para melhorar o atendimento, e o prazo dela (#2851, pedido do dono): sem nome,
 * contato, documento, data nem hora exata; amostra conferida toda semana.
 *
 * 2026-11-24: a cláusula do pedido não retirado ganhou o percentual (DEV-2026-089,
 * decisão do dono: 40% provisório): os itens de revenda voltam inteiros; dos itens
 * feitos para a encomenda, a loja retém até 40% do valor para cobrir o custo de
 * produção, e o restante volta pelo mesmo meio de pagamento.
 *
 * 2026-12-28: a lista "Com quem divide" ganhou o ViaCEP, que recebe só o CEP. Como em
 * 2026-11-12, a lista sai do inventário e o resumo do texto fica o mesmo.
 *
 * 2026-12-29: dois trechos que não batiam com o que a loja faz (DEV-2026-1992, dono em 28/12).
 * O "Me avise" não sai para quem desligou as mensagens, e a loja diz isso na hora do pedido;
 * entre o que não vai à IA, "pagamento" virou "número de cartão" (este, no inventário).
 *
 * 2026-12-30: a política conta o alerta de novo acesso, com a cidade, por 180 dias, e o motivo
 * (DEV-2026-1995). Só entra junto da limpeza que cumpre o prazo; acerte a data no dia da entrada.
 * Na mesma versão, a frase do "Me avise" aprovada pelo dono em 29/12: ele vai mesmo com Novidades
 * desligada (DEV-2026-2024).
 */
const RESUMO_PUBLICADO = 'd0eb35eb54a0cc1f'
const VERSAO_PUBLICADA = '2026-12-30'

describe('páginas legais — o relógio', () => {
  it('a versão declarada no servidor é a mesma que esta trava conhece', () => {
    const legalPy = readFileSync(
      resolve(raiz, '../../shopman/storefront/presentation/legal.py'),
      'utf8'
    )
    const encontrada = /LEGAL_VERSION = "([^"]+)"/.exec(legalPy)?.[1]
    expect(
      encontrada,
      'LEGAL_VERSION sumiu de shopman/storefront/presentation/legal.py'
    ).toBeTruthy()
    expect(
      encontrada,
      `A versão do documento mudou para ${encontrada} e esta trava ainda conhece ` +
      `${VERSAO_PUBLICADA}. Atualize VERSAO_PUBLICADA e RESUMO_PUBLICADO aqui.`
    ).toBe(VERSAO_PUBLICADA)
  })

  it('o texto publicado é o texto desta versão', () => {
    expect(
      resumo(),
      'O texto de /privacidade ou /termos mudou sem a versão mudar junto.\n' +
      '1) troque LEGAL_VERSION e LEGAL_UPDATED_AT em shopman/storefront/presentation/legal.py;\n' +
      `2) grave aqui RESUMO_PUBLICADO = '${resumo()}'.`
    ).toBe(RESUMO_PUBLICADO)
  })
})

// ── A segunda metade: o que a loja deixa no navegador do cliente ────────────────
//
// A seção "Cookies" descrevia só cookie, e o checkout guardava nome, telefone, endereço
// e recado no `localStorage` por seis horas. Não era má-fé: a seção foi escrita quando
// o rascunho não existia, e ninguém tinha como saber que aquele parágrafo dependia dele.
//
// Esta trava obriga a conversa: chave nova no navegador reprova até alguém dizer se ela
// guarda dado do cliente — e, se guardar, a política precisa descrevê-la.

const CHAVES_DECLARADAS: Record<string, string> = {
  'shopman-checkout-draft': 'RASCUNHO DO CHECKOUT — guarda PII; descrito na política',
  'storefront-pwa-install-dismissed-until': 'só a data em que o convite foi dispensado',
  'shopman-order-secured': 'marca de que um pedido foi enviado nesta visita (sessionStorage); não guarda dado pessoal',
  'shopman-intention:': 'chave de idempotência de uma ação; não guarda dado pessoal',
  'shop-marketing-prompt': 'marca de convite já visto; não guarda dado pessoal',
  'shopman:storefront:pwa-update': 'marca da troca de versão do app instalado (gatilho e versão do build, até o boot seguinte); não guarda dado pessoal'
}

function arquivosDoApp (dir: string): string[] {
  const encontrados: string[] = []
  for (const entrada of readdirSync(dir, { withFileTypes: true })) {
    const caminho = resolve(dir, entrada.name)
    if (entrada.isDirectory()) encontrados.push(...arquivosDoApp(caminho))
    else if (/\.(ts|vue)$/.test(entrada.name)) encontrados.push(caminho)
  }
  return encontrados
}

const GRAVA_NO_NAVEGADOR = /(?:localStorage|sessionStorage)\.setItem\(\s*[`'"]([^`'"]+)/g

function chavesNoNavegador (): string[] {
  const chaves = new Set<string>()
  for (const arquivo of arquivosDoApp(resolve(raiz, 'app'))) {
    const fonte = readFileSync(arquivo, 'utf8')
    for (const achado of fonte.matchAll(GRAVA_NO_NAVEGADOR)) chaves.add(achado[1]!)
  }
  return [...chaves]
}

describe('páginas legais — o que fica no navegador', () => {
  it('toda chave gravada no navegador está declarada', () => {
    const declaradas = Object.keys(CHAVES_DECLARADAS)
    const novas = chavesNoNavegador().filter(
      chave => !declaradas.some(declarada => chave.startsWith(declarada))
    )
    expect(
      novas,
      'Estas chaves são gravadas no navegador do cliente e ninguém declarou o que elas ' +
      'guardam. Se guardam dado pessoal, a política de privacidade precisa descrevê-las ' +
      '— a seção "Cookies" já mentiu uma vez por causa disso.'
    ).toEqual([])
  })
})
