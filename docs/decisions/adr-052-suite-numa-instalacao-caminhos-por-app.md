# ADR-052 — A suíte numa instalação só: um endereço, um caminho por app, a federação por dentro

**Status:** Aceito
**Condição:** endereços, nomes e identidade decididos em 30/11/2026; a migração do ar espera o ensaio físico e a palavra do dono.
**Data:** 2026-11-30
**Evolui:** [ADR-041](adr-041-topologia-das-superficies-apps-federados.md) (só o endereçamento; a topologia federada segue)
**Escopo:** `surfaces/registry.json`, `surfaces/operator-router`, `surfaces/operator-kit` (manifesto, armazenamento, service worker), `.do/` (ingress, `OPERATOR_HOSTS`), `shopman/backstage/projections/hub.py`, links do entregador (`shopman/backstage/services/house_couriers.py`)
**Origem:** relatório consolidado da Central de 30/11/2026 (`docs/plans/shopman-central/Shopman-enderecos-e-identidade.md`), compromisso DEV-2026-110

---

## Contexto

O ADR-041 decidiu que cada superfície é um app Nuxt próprio e, de passagem, que cada
uma mora no próprio subdomínio (`central.`, `pdv.`, `kds.`, `gestor.`, `prod.`, `mkt.`,
`bi.`, `compras.`). Para o operador isso virou oito instalações: oito ícones na tela
inicial, oito janelas, oito convites de instalação. A equipe quer dizer "abre o Shopman"
e, dentro dele, "na Central, abre Produção".

O dono decidiu em 30/11/2026:

- a suíte de operação mora em **`sistema.boulangerie.com.br`**;
- o operador instala **Nelson · Shopman** (o nome curto da casa vem da configuração) uma
  vez por dispositivo, com o ícone ✦ creme sobre grafite;
- cada app tem um **caminho** nesse endereço;
- a federação continua: os projetos Nuxt, builds, BFFs, permissões e o `operator-kit`
  não se fundem.

## Decisão

### 1. O que muda e o que fica

Muda o **endereço**: de um subdomínio por app para um caminho por app sob um hostname
só. Fica a **topologia** do ADR-041: um app Nuxt por domínio de rotina, sem shell, sem
micro-frontend em runtime, o comum no `operator-kit`. A tela inicial lança os outros apps
por navegação comum, na mesma janela instalada.

**Emenda de 01/12/2026, palavra do dono: a Central deixa de ser um app.** Literal: "o
app Central, destacadamente, seria algo obsoleto, nem deveria ter icone proprio. A tela
inicial do Sistema é uma central de apps, por si só, é o próprio Hub." Então:

- a tela inicial é a **raiz** (`sistema.<zona>/`), sem `/central` e sem redirecionamento;
- ela não aparece como app entre os outros (seletor, barra, tiles, busca): o selo do
  Shopman, no topo do seletor, leva a ela;
- o nome e o ícone são os do sistema, **Shopman** e o ✦: a janela diz "Nelson · Shopman",
  e o manifesto que ela serve é o da instalação única (§4);
- o código continua no `hub-nuxt`, com a chave interna `hub`: muda o que o operador vê e
  o caminho, não a implementação.

| Destino | Caminho | Chave interna (não muda) | Grupo de deploy (ADR-030) |
|---|---|---|---|
| Shopman, a tela inicial do sistema | `/` | `hub` | `operator-floor` |
| PDV | `/pdv` | `pos` | `operator-floor` |
| Cozinha | `/cozinha` | `kds` | `operator-floor` |
| Gestor de pedidos | `/gestor` | `orders` | `operator-floor` |
| Produção | `/prod` | `production` | `operator-floor` |
| Compras | `/compras` | `purchase` | `operator-office` |
| Marketing | `/mkt` | `marketing` | `operator-office` |
| B.I. | `/bi` | `bi` | `operator-office` |
| Configurações | `/config` | seção do sistema (servida pelo `hub`) | `operator-floor` |
| Rotas | `/rota`, `/rota/<token>` | páginas do entregador (hoje no `storefront`) | ver §6 |

A loja segue em `www.nelsonboulangerie.com.br`; o Status segue independente em
`status.boulangerie.com.br`; o catálogo interno (`kitchensink`) fica fora da grade.

O caminho do app é decisão de produto e **não** se traduz para inglês: a regra "URL em
inglês" do CLAUDE.md vale para as rotas **dentro** de cada app (`/pdv/preorders`,
`/prod/plan`), não para o nome do app no endereço, que é o que a equipe fala. As chaves
internas (`kds`, `marketing`, `purchase`) continuam as do registro.

### 2. Quem atende cada caminho

1. **Ingress da DigitalOcean**: uma regra por prefixo no hostname `sistema.`, apontando
   para o service do grupo (`/pdv` → `operator-floor`, `/mkt` → `operator-office`), com o
   prefixo preservado.
2. **`operator-router`**: roteia só por **prefixo de caminho**, em qualquer `Host`. O
   app de caminho `/` (o hub) atende o que nenhum outro caminho pega, menos as sondas do
   grupo em `/health/*`.
3. **Cada app** é construído com `NUXT_APP_BASE_URL=/<caminho>/` (o hub, com `/`). Os
   ativos, o BFF (`/<caminho>/api/...`), o SSE e o service worker ficam sob o prefixo do
   app.
4. **`/`** é a tela inicial: ela abre o app padrão deste dispositivo nesta casa e, sem
   preferência ou sem permissão do usuário atual para o padrão, fica na grade.
   **`/central`** não existe (pré-go-live: sem redirect).

### 3. Uma origem: o que deixa de ser isolado por padrão

Com subdomínios, o navegador isolava sozinho o armazenamento de cada app. Numa origem
só, isso passa a ser responsabilidade nossa:

- **Sessão**: o cookie do Django segue no domínio pai, então a sessão já é a mesma entre
  apps. Nada novo aqui; trocar de app não pede login.
- **`localStorage`, `sessionStorage`, IndexedDB**: passam a ser compartilhados. Toda
  chave do kit e dos apps leva o prefixo do app (`pos:`, `kds:`...). A fila offline do
  PDV é a que mais importa: um app não pode ler nem limpar a fila do outro. O
  inventário das chaves é passo do protótipo.
- **Service workers**: um por app, com `scope` no prefixo do app (`/pdv/`), e os nomes
  de cache prefixados pelo app. Só a tela inicial tem escopo `/`. O navegador entrega cada
  página ao SW de escopo mais longo, então em `/pdv/` responde o do PDV; o da raiz só vê a
  navegação de um app cujo SW ainda não se registrou, e ali é só rede (nenhum cache dele
  pega caminho de outro app). O SW da raiz não usa a limpeza de precache do workbox: ela
  apaga todo precache cujo nome contém o escopo do SW, e o escopo da raiz está contido no
  de todo app (cada atualização da tela inicial apagaria a tela sem conexão do PDV;
  medido na bancada, e travado no e2e da suíte e no `suiteInstall.test.ts` do kit).
- **CSP e envelope de segurança** (ADR-038): continuam por app, porque cada Nitro gera o
  seu. A origem comum não autoriza afrouxar `script-src`.
- **CSRF**: a origem nova entra em `CSRF_TRUSTED_ORIGINS`.

### 4. Os manifestos

- **Nelson · Shopman**: `id: "/"`, `scope: "/"`, `start_url: "/"`, nome
  `"<casa> · Shopman"`, ícone ✦ (`surfaces/operator-kit/identity/suite/`). É o único
  convite de instalação dos apps de operador depois da migração.
- **Rotas · Nelson**: manifesto próprio, `id` e `scope` em `/rota/`, ícone de trajeto
  (`storefront-nuxt/public/pwa/rota/`). Continua instalável à parte, porque o
  entregador não é operador.
- Todo app de operador no `sistema.` serve esse mesmo manifesto. A tela inicial é ele
  mesmo, com os atalhos dela: é o manifesto dela que o navegador relê (o `start_url`).
  O manifesto por app fica só para o app servido sozinho na raiz (o `make run`).

### 5. Preferência e permissão

- A **preferência de abertura** pertence a **casa + dispositivo** e mora no dispositivo
  (é preferência, não estado compartilhado).
- O **acesso** pertence ao **usuário atual** e é decidido no servidor: a grade da tela inicial
  já filtra por permissão (`shopman/backstage/projections/hub.py`), e cada API recusa o
  que a pessoa não pode. Link direto autorizado abre o destino pedido, seja qual for o
  padrão do dispositivo.

### 6. Transição

**Emenda de 01/12/2026, palavra do dono: sem legado.**

O dono escreveu: "melhor NÃO manter legado: isso sempre vira bagunça!!! Estamos em
pré-go-live, lembra?!? Tudo começa limpo, do zer!"

A transição em pista dupla que estava aqui foi trocada por uma virada só. Na virada:

- o `sistema.` passa a ser o único endereço dos apps de operador;
- os oito subdomínios de operador saem do DNS e do ingress;
- não há build gêmeo nem redirect (a regra pré-go-live do CLAUDE.md);
- o que mora no dispositivo recomeça do zero: o vínculo de posto, as escolhas locais e
  o ícone instalado;
- a fila offline do PDV é conferida vazia antes da virada.

O Rotas segue na loja, onde já está; os links dele não mudam.

A ordem, o que depende dos subdomínios e o spec da virada estão em
[`docs/plans/shopman-central/MIGRACAO.md`](../plans/shopman-central/MIGRACAO.md). O ensaio
físico é feito sobre o estado final.

### 7. `/config`: a casa de todo cadastro, reservada agora, entregue depois do go-live

`/config` fica **reservado** no sistema (servido pelo hub, na raiz): nenhum app o usa, e o
menu não mostra entrada até haver destino funcional. A interface é pós-go-live (#3798).

O que Configurações **é** (dono, 30/11/2026, literal): *"os cadastros em Configurações,
pensei basicamente de trazer TUDO... Nos apps, eventualmente o que precisar de
cadastros, OU usa componentes do cadastro canonizado em Configurações OU redireciona
mesmo, o que for melhor caso a caso."* Daí três regras:

1. **Configurações é a casa canônica de todo cadastro**: fornecedores, insumos,
   clientes, produtos, coleções, receitas e afins, e também as configurações da casa,
   as regras e as copies. Cada cadastro tem **uma** ficha e **um** serviço de escrita, e
   eles moram em Configurações.
2. **Os outros apps não têm cadastro próprio.** Quando um fluxo precisa de um cadastro,
   ele segue um de dois caminhos, escolhido caso a caso:
   - **componente**: o app usa o componente canônico de Configurações no meio do próprio
     fluxo (cadastrar o fornecedor novo sem largar o recebimento, o cliente sem largar a
     venda). O componente vive na camada comum (`operator-kit`), não é copiado;
   - **redireciona**: o app leva a pessoa à ficha em `/config` e a traz de volta ao ponto
     de partida.
   O que é **operação** do dia (pausar um canal, abrir o caixa, ligar um posto) continua
   no app da operação; só o cadastro muda de casa.
3. **A organização interna é por assunto ou domínio** (Catálogo, Pessoas, Compras,
   Produção, Marketing, A casa, Dispositivos e postos), e por app só quando fizer
   sentido. Cada entrada aparece só a quem tem a permissão.

O Admin fica com credenciais, infraestrutura, auditoria técnica e intervenções
excepcionais. Isso **inverte**, para cadastro, a regra geral do CLAUDE.md de que
backstage novo nasce no Admin/Unfold: a decisão é do dono e vale só para Configurações.
O contrato `docs/reference/admin-surface-boundary.json` passa a apontar os workflows de
cadastro para `/config` à medida que cada um migra.

O inventário (cada cadastro, onde vive hoje, o grupo em Configurações e qual dos dois
caminhos os apps seguem) está em
[docs/reference/cadastros-responsaveis-e-permissoes.md](../reference/cadastros-responsaveis-e-permissoes.md).

### 8. Várias casas

Nesta etapa a Nelson usa `sistema.boulangerie.com.br`. O padrão futuro é um subdomínio
por casa com os mesmos caminhos. O descritor de instância (`config/instance_descriptors.py`)
ainda pressupõe uma loja por instância; mudar isso fica para quando houver plano concreto
de licenciamento ou franquia (ADR-042).

## Alternativas consideradas

- **Manter um subdomínio por app** e só trocar os nomes: não resolve as oito
  instalações, que é o problema.
- **Fundir os apps num só** (o "app único" do ADR-041): resolveria a instalação ao custo
  do isolamento de falha do PDV offline e da Cozinha. Rejeitado de novo.
- **Shell que carrega os apps em runtime**: idem ADR-041.

## Aceite

Endereços, nomes e identidade: decisão do dono, 30/11/2026. Migração: condicionada ao
ensaio físico em Android e iPhone e à palavra do dono, passada pela coordenação.
