# Migração da suíte para `sistema.boulangerie.com.br`

**Estado:** rascunho, esperando o ensaio físico (#3797) e a palavra do dono.
Decisão: [ADR-052](../../decisions/adr-052-suite-numa-instalacao-caminhos-por-app.md).
Compromisso: DEV-2026-110. Roteiro do ensaio: [ENSAIO-FISICO.md](ENSAIO-FISICO.md).

Nada aqui foi aplicado. Cada item muda o que está no ar.

## 1. DNS e DigitalOcean (mão do dono ou da coordenação, com a palavra dele)

1. **DNS**: criar `sistema.boulangerie.com.br` como CNAME para o app da DO, igual aos
   subdomínios atuais (`pdv.`, `central.`...).
2. **Domínio no app da DO**: incluir `sistema.STORE_DOMAIN` em `domains:` dos dois specs
   (`.do/app.subdomains.yaml` e `.do/app.alpha-subdomains.yaml`); o certificado sai
   sozinho depois do DNS.
3. **Ingress** (todas com `authority.exact: sistema.STORE_DOMAIN` e
   `preserve_path_prefix: true`):

   | Prefixo | Componente |
   |---|---|
   | `/central`, `/pdv`, `/cozinha`, `/gestor`, `/prod`, `/config` | `operator-floor` |
   | `/compras`, `/mkt`, `/bi` | `operator-office` |
   | `/rota` | ver §4 |
   | `/` (resto) | `operator-floor` (o roteador manda a raiz para `/central/` e responde 404 ao desconhecido) |

4. **Envs do `operator-floor`**: `OPERATOR_PATHS=hub=/central,pos=/pdv,kds=/cozinha,orders=/gestor,production=/prod`,
   `OPERATOR_SUITE_HOSTS=sistema.STORE_DOMAIN`, `OPERATOR_SUITE_ENTRY=hub`.
5. **Envs do `operator-office`**: `OPERATOR_PATHS=purchase=/compras,marketing=/mkt,bi=/bi`,
   `OPERATOR_SUITE_HOSTS=sistema.STORE_DOMAIN`.
6. **Django**: `CSRF_TRUSTED_ORIGINS` ganha `https://sistema.STORE_DOMAIN`;
   `SHOPMAN_*_BASE_URL` (tiles da Central e links do Admin) passam a
   `https://sistema.STORE_DOMAIN/<caminho>/`. Conferir que o cookie de sessão segue no
   domínio pai (ele já é compartilhado entre os subdomínios de hoje).

`OPERATOR_HOSTS` **não muda**: os subdomínios antigos continuam atendendo o mesmo
processo (o roteador põe o prefixo), e é isso que faz a pista dupla.

## 2. Código (este PR, ainda por fazer)

- `surfaces/Dockerfile.operator-group`: cada app construído com a base do caminho
  (`NUXT_APP_BASE_URL=/pdv/ npm run build`...). A base é de build (service worker e links
  do `<head>`) e o roteador confere a mesma em runtime.
- `surfaces/registry.json`: campo `path` por superfície; `scripts/check_surface_registry.py`
  cruza com `OPERATOR_PATHS` dos specs e com o `operator-router/groups.json`.
- Central: o gesto "app inicial deste dispositivo" e a leitura dele na entrada
  (`/central/?source=pwa`); `/central` sem o parâmetro abre sempre a grade.
- Tile **Loja online** para todo operador (hoje `is_superuser`, `projections/hub.py`).
- Título da janela na suíte: o Chrome prefixa o `name` do manifesto quando o título não
  começa por ele; com o manifesto "Nelson · Shopman" e o título "Nelson · PDV", a barra
  fica "Nelson · Shopman - Nelson · PDV". Decidir o título da janela na suíte.
- Armazenamento por app: inventário das chaves de `localStorage`/IndexedDB do kit e dos
  apps, e prefixo por app onde faltar (o protótipo imprime o inventário).

## 3. PDV: nenhuma venda offline se perde

A fila de vendas guardadas mora no armazenamento da **origem** (`pdv.`). Em `sistema.`
ela não aparece. Ordem:

1. `sistema.` no ar ao lado de `pdv.` (pista dupla);
2. em cada terminal, abrir o PDV antigo, esvaziar a fila (envio automático com rede) e
   conferir no servidor, terminal por terminal (roteiro §6);
3. reprovisionar o posto em `sistema.` (o vínculo do dispositivo e o bloqueio por PIN
   também moram na origem);
4. só então o subdomínio antigo passa a redirecionar.

## 4. Rotas: corridas vivas continuam onde nasceram

- Links já emitidos ficam no domínio da loja até expirar (2 h depois de a rota fechar,
  `shopman/shop/services/courier_links.py`): a chave do celular do entregador é da origem.
- Links novos (`shopman/backstage/services/house_couriers.py`, `link_url`) passam a sair
  em `sistema.STORE_DOMAIN/rota/<token>`.
- **Ponto técnico aberto**: as páginas de Rotas são do Storefront (base `/`), e os
  recursos dele (`/_nuxt/`, `/pwa/rota/`, a API do BFF) não estão sob `/rota`. Servir
  Rotas no `sistema.` pede ou regras extras de ingress para esses caminhos, ou mover as
  páginas do entregador para um app com base `/rota/`. A escolha é de engenharia e vem
  medida neste PR antes de sair do rascunho.
- Orientar a reinstalação do atalho do entregador no domínio novo.

## 5. Desligar o antigo

Só depois de: ensaio físico aprovado; nenhuma fila de PDV pendente nos subdomínios;
nenhuma corrida viva emitida no domínio da loja. Aí os subdomínios redirecionam
(`/` → `sistema.…/<caminho>/`) e o convite de instalação por app some.

## 6. Conformidade: a tela inicial do `sistema.` é a Central (dono, 01/12/2026)

O dono, no ar, depois de instalar pelo `sistema.`: a Central não é mais um app com ícone
próprio. A tela inicial do sistema é a própria central de apps, e o único ícone no
telefone é **Nelson · Shopman**. A coordenação concordou. Este plano diz como chegar lá
sem quebrar nada, na ordem segura.

### O que foi medido no ar (01/12/2026)

- **Por que propunha "Central".** Dentro do `sistema.`, os links entre apps saíam da
  suíte. O Django manda os endereços de sempre (`SHOPMAN_SURFACE_URLS`), e o tile do PDV
  na Central apontava para `https://pdv.boulangerie.com.br`. A volta do PDV à Central
  também saía, pelo `NUXT_PUBLIC_OPERATOR_HUB_URL`, para `https://central.boulangerie.com.br`.
  Assim o dono caía no `central.`, com o manifesto antigo ("Nelson · Central"). O
  manifesto do `sistema.` já era um só (`id "/"`, "Nelson · Shopman") em `/central/` e
  `/pdv/`.
- **Por que o nome saiu "Shopman".** O `short_name` do manifesto da suíte era só
  "Shopman", e é ele que o telefone propõe ao instalar.
- **O croissant.** A reserva do ícone da Produção, desenhada quando o PNG não carrega, era
  `croissant` (Django e `app-identity.json`), enquanto a arte é a baguete
  (`tabler:baguette`).

### A ordem

1. **Corrigir o `sistema.` por dentro (#3836).** Nada muda nos subdomínios.
   - Corrigido: o roteador passa ao processo da suíte o mapa `host → caminho` dos apps
     montados, e o kit troca o endereço (`suiteHref`). Os tiles da Central, o trocador,
     a busca e todo "Voltar à Central" ficam no `sistema.`.
   - Corrigido: o `short_name` passa a ser "Nelson · Shopman".
   - Corrigido: a reserva do ícone passa a ser o próprio símbolo da arte, e o croissant
     some.
   - Provado por emulação (Chromium e Pixel 7) no modo do ar (gêmeo).
2. **Ensaio do dono** (`ENSAIO-FISICO.md`, #3797), depois do deploy do passo 1:
   - reinstalar pelo `sistema.` (quem já instalou remove o ícone e instala de novo, para
     pegar o nome inteiro);
   - fazer a ida e a volta Central ↔ PDV e tentar instalar de novo de cada tela, com
     "Nelson · Shopman" como resposta esperada sempre;
   - fazer a venda em modo avião.
3. **Pista dupla, sem prazo apertado.** `central.` e `pdv.` continuam iguais: quem tem
   "Nelson · Central" ou "Nelson · PDV" instalado segue usando. Nenhum ícone antigo
   quebra. Dispositivo a dispositivo, a casa troca para "Nelson · Shopman".
4. **Os outros apps entram no `sistema.`** (Cozinha, Gestor, Produção, Compras,
   Marketing, B.I.), cada um com o seu gêmeo, medindo a memória do grupo como no passo
   do PDV.
   - Enquanto um app não está no `sistema.`, o link para ele sai da suíte de propósito
     e abre o subdomínio dele.
   - Quando ele entra, o mapa do roteador o inclui e o link passa a ficar no `sistema.`,
     sem mudança de código.
5. **Aposentar o `central.`** (seção 5 acima; #3835).
   - Só quando todo dispositivo da casa tiver "Nelson · Shopman" (a lista sai do ensaio
     e da troca do passo 3).
   - Até lá, ele serve como hoje.
   - Quando aposentar, ele redireciona para `sistema.boulangerie.com.br/central/`: o
     ícone antigo esquecido num telefone abre a suíte, que propõe instalar "Nelson ·
     Shopman", em vez de quebrar.
   - O DNS sai depois, quando o log não mostrar mais acesso.
   - O mesmo vale para cada subdomínio de app, na sua vez.

### Pergunta pronta para o dono (só no passo 5, sem pressa)

Ao aposentar o `central.`:
- **1:** redirecionar para o `sistema.`, e o ícone antigo esquecido abre a suíte
  (recomendado);
- **2:** desligar, e o ícone antigo para de abrir.

A regra de "rota renomeada não ganha redirect antes do go-live" é sobre caminho de URL. O
caso aqui é um app instalado em dispositivo, por isso a pergunta.
