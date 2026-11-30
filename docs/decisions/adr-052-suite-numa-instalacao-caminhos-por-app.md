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
micro-frontend em runtime, o comum no `operator-kit`. A Central lança os outros apps por
navegação comum, na mesma janela instalada.

| Destino | Caminho | Chave interna (não muda) | Grupo de deploy (ADR-030) |
|---|---|---|---|
| Shopman (entrada) | `/` | `hub` | `operator-floor` |
| Central | `/central` | `hub` | `operator-floor` |
| PDV | `/pdv` | `pos` | `operator-floor` |
| Cozinha | `/cozinha` | `kds` | `operator-floor` |
| Gestor de pedidos | `/gestor` | `orders` | `operator-floor` |
| Produção | `/prod` | `production` | `operator-floor` |
| Compras | `/compras` | `purchase` | `operator-office` |
| Marketing | `/mkt` | `marketing` | `operator-office` |
| B.I. | `/bi` | `bi` | `operator-office` |
| Configurações | `/config` | seção da Central (`hub`) | `operator-floor` |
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
2. **`operator-router`**: além do `Host`, aprende a rotear por **prefixo de caminho**
   num hostname de suíte. É opt-in: sem a configuração nova, nada muda (é assim que o
   protótipo vai ao `main` sem mexer no ar).
3. **Cada app** é servido com `NUXT_APP_BASE_URL=/<caminho>/`. Os apps já leem essa env
   (`nuxt.config.ts` de cada um); os ativos, o BFF (`/<caminho>/api/...`), o SSE e o
   service worker ficam sob o prefixo do app.
4. **`/`** é da Central: ela abre o app padrão deste dispositivo nesta casa e, sem
   preferência ou sem permissão do usuário atual para o padrão, fica na Central.
   **`/central`** abre sempre a grade.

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
  de cache prefixados pelo app. Nenhum SW com escopo `/` além do da Central, e o da
  Central não intercepta caminhos de outro app.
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
- Os manifestos por app (`hub`, `pos`...) deixam de ser oferecidos para instalação na
  origem nova; continuam válidos nos subdomínios antigos até a desativação.

### 5. Preferência e permissão

- A **preferência de abertura** pertence a **casa + dispositivo** e mora no dispositivo
  (é preferência, não estado compartilhado).
- O **acesso** pertence ao **usuário atual** e é decidido no servidor: a grade da Central
  já filtra por permissão (`shopman/backstage/projections/hub.py`), e cada API recusa o
  que a pessoa não pode. Link direto autorizado abre o destino pedido, seja qual for o
  padrão do dispositivo.

### 6. Transição

A migração é a parte que muda o ar. Ela não começa sem o ensaio físico (Android e
iPhone) e sem a palavra do dono, e acontece em pista dupla:

1. o hostname `sistema.` sobe ao lado dos subdomínios antigos, que continuam atendendo;
2. **PDV**: antes de desativar `pdv.`, cada terminal sincroniza a fila offline pela
   origem antiga e a coordenação confere o recebimento no servidor (a fila de uma
   origem não é visível na outra);
3. **Rotas**: o link emitido continua no domínio onde foi emitido até expirar (a chave
   do celular do entregador mora no armazenamento daquela origem, e o vínculo é o hash
   dela, `shopman/shop/services/courier_links.py`). Só os links **novos** saem no
   endereço novo. Os antigos morrem sozinhos, 2 h depois de a rota fechar;
4. os subdomínios antigos passam a redirecionar para o caminho correspondente só depois
   de não haver fila do PDV pendente nem corrida viva emitida neles.

### 7. `/config`: a casa de todo cadastro, reservada agora, entregue depois do go-live

`/config` fica **reservado** na Central: o caminho é dela, nenhum outro app o usa, e o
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
