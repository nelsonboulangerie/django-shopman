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
