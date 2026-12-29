# Shopman Surfaces

Status: referencia operacional
Owner: Platform/Produto
Ultima verificacao: 2026-10-17 contra `surfaces/registry.json` e specs do HEAD

Shopman core/orquestrador e o canon: Orderman, Payman, Stockman, Guestman,
Doorman, ChannelConfig, Directives, services, projections, actions,
capabilities e contratos documentados. Superficies renderizam projections e
disparam actions/mutations canonicas; elas nao carregam regra de negocio
propria.

## Politica Publica

No alpha publico da DigitalOcean, o roteamento e por **subdominio** (host-based
ingress), nao mais por prefixo de caminho. O modelo path-routed (`/nuxt`, `/thing`)
e a superficie `storefront-nuxt` foram **aposentados** no cutover headless.

| Host | Superficie | Papel | Deployment |
| --- | --- | --- | --- |
| apex (`/`) | `surfaces/storefront-nuxt` | Loja do cliente (`customer-storefront`). | DigitalOcean |
| `api.` | Django headless | `/api/v1/*` + webhooks; nenhuma pagina de cliente. | DigitalOcean |
| `admin.` | Django Admin/Unfold | Configuracao, auditoria e risco. | DigitalOcean |
| `pos.` | `surfaces/pos-nuxt` | Venda de balcao (`counter-sales`). | DigitalOcean |
| `cozinha.` | `surfaces/kds-nuxt` | Preparo e saida (`kitchen-fulfillment`). | DigitalOcean |
| `gestor.` | `surfaces/orders-nuxt` | Operacao e cadastros diarios (`operations-management`). | DigitalOcean |
| `prod.` | `surfaces/production-nuxt` | Producao e fornadas (`production-floor`). | DigitalOcean |
| `compras.` | `surfaces/purchase-nuxt` | Compras e recebimento (`procurement`). | DigitalOcean |
| `central.` | `surfaces/hub-nuxt` | Launcher do operador (`operator-launcher`). | DigitalOcean |
| `mkt.` | `surfaces/marketing-nuxt` | Campanhas (`marketing-management`). | DigitalOcean |
| `bi.` | `surfaces/bi-nuxt` | Leitura analitica (`business-intelligence`). | DigitalOcean |
| nenhum | `surfaces/kitchensink-nuxt` | Preview do kit (`developer-preview`), nunca ferramenta operacional. | Preview |
| `status.` | `surfaces/status-nuxt` | Status publico (`public-status`). | Externo |

`kind` continua descrevendo a fronteira arquitetural (`customer`, `operator`,
`internal`); `role` descreve o trabalho/persona; `deployment` descreve onde o app
vive. Os tres campos sao obrigatorios e independentes. O registro e o gerador
reprovam omissao ou combinacao incoerente antes que uma superficie entre no CI.

Blueprints: `.do/app.alpha-subdomains.yaml` (alpha) e `.do/app.subdomains.yaml`
(template de producao). Cada superficie Nuxt serve em `/` no seu host; o BFF proxia
`/api/v1` → `api.` (ver `server/utils/djangoProxy.ts`). Dev local da loja:
`cd surfaces/storefront-nuxt && npm run dev` (`http://127.0.0.1:3000/`).

O contrato especifico, incluindo todas as rotas Nuxt/Django, lanes de plataforma,
capabilities e probes, esta em
[`marketing-surface-contract.md`](marketing-surface-contract.md). A lista e comparada
com o codigo por `make marketing-docs` no Runtime Gate.

## Regras De Superficie

- Consumir somente projections/actions/capabilities canonicas do storefront.
- Preferir extensao de projection existente quando uma superficie precisar de
  dado novo.
- Nao criar lifecycle, status, command ou control plane paralelo sem gap real
  provado.
- Nao copiar regra de Django/Penguin, Nuxt UI ou qualquer outra superficie.
- Adaptacao de rota/camada visual e permitida quando preserva contrato
  canonico, por exemplo mapear `next_url` herdado de pagamento para uma rota
  Nuxt local sem derivar status de pedido.
- Copy factual de disponibilidade, pagamento, prazo, estoque e recuperacao deve
  vir da projection/backend.

## Contratos Principais

| Fluxo | Contrato canonico |
| --- | --- |
| Home | `/api/v1/storefront/home/` |
| Menu | `/api/v1/storefront/menu/` |
| Produto | `/api/v1/storefront/products/{sku}/` |
| Carrinho | `/api/v1/storefront/cart/`, `/api/v1/cart/*` |
| Checkout | `/api/v1/storefront/checkout/`, `/api/v1/checkout/` |
| Auth | `/api/v1/auth/*` via proxy Nuxt `/api/auth/*` |
| Conta | `/api/v1/account/*` |
| Tracking | `/api/v1/tracking/{ref}/` |
| Pagamento | `/api/v1/payment/{ref}/`, `/api/v1/payment/{ref}/status/` |
| Recompra/cancelamento/rating | `/api/v1/orders/{ref}/*` |
| Geocode server-side | `/api/v1/geocode/reverse/`, `/api/v1/geocode/cep/` |

Novas superficies devem seguir o ciclo:

`InteractionContext -> Projection -> node canonico(actions[]) -> Action -> Intent -> Mutation -> Projection`.

### Status Operacional

O estado operacional da loja tem uma unica projection canonica:
`home.shop_status`, servida por `/api/v1/storefront/home/` e resolvida pelo
calendario operacional (`business_calendar.current_business_state`). Superficies
nao devem derivar "aberta", "fechada", "em pausa", horarios de abertura ou
fechamento a partir de `omotenashi` ou de relogio local. `omotenashi` e lente de
momento/copy/personalizacao; nao e fonte de verdade operacional.

### Checkout/Auth

Checkout web exige cliente autenticado por telefone quando a projection
`/api/v1/storefront/checkout/` declarar `requires_authentication = true`.
Superficies devem seguir `checkout.auth_action` e o `reason` da action
`checkout`; nao devem decidir localmente se login e opcional ou obrigatorio.

O fluxo de auth usa `/api/v1/auth/request-code/`,
`/api/v1/auth/verify-code/`, `device-check`, `trust-device` e `logout`. A
resposta de request-code informa o metodo real de entrega (`delivery_method` e
`delivery_label`) e `dev_console_hint` quando o ambiente local usa sender de
desenvolvimento. Copy de login vem de `home.auth_copy`; recuperacao WhatsApp
usa `home.public_config.whatsapp_url`.

## UI Thing

UI Thing nao e tratado como dependencia opaca. A superficie
`surfaces/storefront-nuxt` foi criada com o setup/CLI canonico
`npx nuxi@latest init`, `npx ui-thing@latest init` e
`npx ui-thing@latest add`. Os componentes vivem em
`surfaces/storefront-nuxt/app/components/Ui` e podem ser ajustados como
codigo da propria superficie.

A superficie Thing possui guardrails locais:

- `npm run test`: valida endpoints canonicos, payloads, uso de actions/projections
  e ausencia de controles nativos fora dos componentes UI Thing scaffoldados.
- `npm run test:ux`: smoke real via Chrome headless contra a superficie rodando,
  cobrindo status contraditorio, hero colapsado, busca duplicada no cardapio e
  mutacao canonica de quantidade/carrinho sem erro indevido de estoque, PDP
  com `h1`, botao de adicionar antes do stepper e checkout anonimo seguindo a
  action de auth projetada. O smoke roda na raiz da loja (`/`).
