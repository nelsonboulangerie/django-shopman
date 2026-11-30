# Cadastros: responsáveis, telas e permissões

**Para que serve.** Mapa de cada cadastro antes de existir a seção **Configurações**
(`/config`) da Central ([ADR-052](../decisions/adr-052-suite-numa-instalacao-caminhos-por-app.md) §7).
Decisão do dono (30/11/2026): Configurações é a **casa canônica de todo cadastro**; os
outros apps não têm cadastro próprio e, quando precisam de um, **usam o componente
canônico** ou **redirecionam** para `/config`, caso a caso. A primeira tabela diz onde
cada cadastro vive hoje e com que permissão; a segunda, para onde ele vai e que caminho
cada app segue.

**Data do levantamento:** 30/11/2026, no `main` (`b06eec40c`). Compromisso DEV-2026-110.
Caminhos de API relativos a `shopman/backstage/`; telas relativas a `surfaces/`.
As permissões são as que o código exige hoje (`HasBackstagePermission` +
`required_permission`, `shopman/backstage/api/permissions.py`), não uma proposta.

## Escopo do valor

- **casa**: vale para a loja inteira (a `Shop` e os cadastros dela);
- **pessoa**: vale para o usuário atual (PIN, favoritos);
- **dispositivo**: vale para o terminal ou posto (impressora, maquininha, app inicial).

## O mapa

| Cadastro | Dono (model) | Tela de operador | Escrita (API → service) | Consultar | Alterar | Exportar | Escopo |
|---|---|---|---|---|---|---|---|
| Fornecedores | `buyman.Supplier` | Compras: `purchase-nuxt/app/pages/base/suppliers/` | `api/purchase.py` `PurchaseSupplierView` → `services/purchase_catalog.py` (`create_supplier`, `update_supplier`, `duplicate_supplier`) | `backstage.operate_purchase` | `backstage.operate_purchase` | CSV (`api/purchase_csv.py`), `backstage.operate_purchase` | casa |
| Insumos | `buyman.Material` | Compras: `pages/base/materials/`, `pages/base/costs.vue` | `api/purchase.py` `PurchaseMaterialView` → `services/purchase_catalog.py` | `backstage.operate_purchase` | `backstage.operate_purchase` | CSV (`materials`), `backstage.operate_purchase` | casa |
| Produtos | `offerman.Product` | Gestor: `orders-nuxt/app/pages/catalog.vue`, `pages/channels/[ref]/catalog.vue` | `api/catalog.py` → `services/catalog.py`; importação CSV em `CatalogProductImportView` | `shop.manage_catalog` | `shop.manage_catalog` | não existe | casa |
| Clientes | `guestman.Customer` | Gestor: `orders-nuxt/app/pages/customers/` (leitura também no B.I.) | `api/customers.py`, `api/customer_groups.py` → `services/customers.py`, `services/customer_groups.py` | `shop.manage_customers` | `shop.manage_customers` | não existe | casa |
| Receitas e fichas técnicas | `craftsman.Recipe` | Produção: `production-nuxt/app/pages/recipes/` | `api/recipe_book.py` → `services/recipe_book.py` | `craftsman.view_recipe` ou `backstage.operate_production` | `craftsman.change_recipe` (ou superusuário) | não existe | casa (favoritos por pessoa) |
| Canais | `shop.Channel` | Gestor: `orders-nuxt/app/pages/feeds.vue`, `pages/channels/[ref]` | `api/feeds.py` (ligar e desligar via `shop/services/channel_switch.py`), `api/catalog_bindings.py`, `api/channel_addons.py` | `shop.manage_catalog` | `shop.manage_catalog`; ligar e desligar também pede o ajuste de turno | não existe | casa |
| Horários e datas especiais | `shop.Shop.opening_hours` e datas especiais | **só Admin** | não há API de escrita de operador | só Admin | só Admin (sem permissão própria em `Shop.Meta`) | não existe | casa |
| Impressoras, maquininhas e terminal do PDV | `cashman.Terminal` (`metadata.hardware`) | PDV: `pos-nuxt/app/pages/settings/` (printers, card-machines, terminal, seating, kitchen, shortcuts) | `api/pos_settings.py` → `services/pos_settings.py` | `cashman.operate_pos` | `cashman.change_terminal` | não existe | dispositivo |
| Postos de trabalho | `backstage.Workstation` | Gestor: `orders-nuxt/app/pages/workstations.vue` (menu "Ajustes") | `api/workstations.py` | `cashman.manage_operators` | `cashman.manage_operators` | não existe | dispositivo |
| App inicial do dispositivo | **não existe** | não existe | não existe | não se aplica | não se aplica | não se aplica | dispositivo |
| Usuários e grupos | `auth.User`, `auth.Group` | **só Admin** | Admin | só Admin | só Admin | não existe | pessoa |
| PIN do operador | `doorman.PinCredential` | troca pelo próprio operador; reset pelo gerente | `api/operations.py` `OperatorPinResetView`, `StationProvisionView` | o próprio | reset e provisionamento: `cashman.manage_operators` | não existe | pessoa (provisionamento por dispositivo) |

## O que já se chama "Ajustes" ou "settings" (para Configurações não colidir)

- Gestor: `/settings`, rótulo **Ajustes**, hoje só com **Postos** (`cashman.manage_operators`).
- PDV: `/settings/*`, seis páginas de terminal (impressoras, maquininhas, terminal, mesas,
  cozinha, atalhos).
- Marketing: `/settings` (modelos, campanhas, plataformas, ofertas).
- Central: nada. `/config` não existe em nenhuma superfície: está livre para a reserva.

## Atalhos da Central que dependem de permissão

| Tile | Exige |
|---|---|
| PDV | `cashman.operate_pos` |
| Cozinha | `backstage.operate_kds` |
| Gestor | `can_access_gestor` |
| Produção | `backstage.operate_production` |
| Compras | `backstage.operate_purchase` |
| Marketing | `shop.view_marketing` ou `shop.manage_campaigns` |
| B.I. | `backstage.view_bi` |
| Loja online | **superusuário** hoje (`projections/hub.py`); o relatório de 30/11 manda mostrar a todo operador. Mudança listada para a migração. |

## Destino em Configurações e o caminho de cada app

Organização por assunto. **Componente**: o app usa o componente canônico no meio do
próprio fluxo. **Redireciona**: o app leva à ficha em `/config` e volta. "Proposta" é o
que esta engenharia sugere; o caso a caso fecha quando cada cadastro migrar (#3798).
O que é operação do dia fica no app da operação.

| Grupo em `/config` | Cadastro | Onde vive hoje | Quem precisa no meio do fluxo | Caminho proposto | Fica no app (operação) |
|---|---|---|---|---|---|
| Catálogo | Produtos | Gestor (`catalog.vue`) | Gestor (cardápio do canal), PDV (item sem cadastro), Compras ("Permitir revenda") | Gestor e Compras: **componente**; PDV: **redireciona** | preço do canal e disponibilidade no Gestor |
| Catálogo | Coleções e listagens | só Admin | Gestor (cardápio do canal) | **redireciona** | — |
| Catálogo | Canais | Gestor (`feeds.vue`, `channels/[ref]`) | Gestor | **redireciona** | ligar, pausar e retomar canal no Gestor |
| Pessoas | Clientes | Gestor (`customers/`) | PDV (cliente na venda), Gestor (pedido) | PDV e Gestor: **componente** | — |
| Pessoas | Grupos de clientes e mesclas | Gestor (`customers/groups.vue`, `merges.vue`) | ninguém | **redireciona** | — |
| Pessoas | Operadores, grupos e permissões | só Admin | ninguém | **redireciona** | trocar o próprio PIN (kit) |
| Compras | Fornecedores | Compras (`base/suppliers/`) | Compras (pedido e recebimento) | **componente** | — |
| Compras | Insumos e custos | Compras (`base/materials/`, `base/costs.vue`) | Compras (pedido, recebimento, contagem), Produção (ficha) | **componente** | contagem e recebimento em Compras |
| Produção | Receitas e fichas técnicas | Produção (`recipes/`) | Produção (plano, avaliação) | **redireciona** (a ficha é longa) | plano, fornadas, qualidade na Produção |
| Marketing | Ofertas, promoções e cupons | Marketing (`settings/offers.vue`) | Marketing (campanha) | **componente** | campanhas e agenda no Marketing |
| Marketing | Modelos de mensagem e plataformas | Marketing (`settings/templates.vue`, `platforms.vue`) | Marketing | **redireciona** | publicar e agendar no Marketing |
| A casa | Dados da casa, horários, datas especiais | só Admin (`Shop` e afins) | ninguém | **redireciona** | — |
| A casa | Zonas e faixas de entrega | só Admin | Gestor (entregas) | **redireciona** | — |
| A casa | Regras (`RuleConfig`) | só Admin | ninguém | **redireciona** | — |
| A casa | Copies (`OmotenashiCopy`) e modelos de aviso (`NotificationTemplate`) | só Admin | ninguém | **redireciona** | — |
| Dispositivos e postos | Terminal, impressoras, maquininhas, mesas, atalhos | PDV (`settings/*`) | PDV (no próprio dispositivo) | **componente** ("Este dispositivo") | — |
| Dispositivos e postos | Postos de trabalho | Gestor (`workstations.vue`) | ninguém | **redireciona** | — |
| Dispositivos e postos | App inicial deste dispositivo | não existe | Central (entrada da suíte) | nasce em `/config` | — |

Fica no Admin: credenciais, integrações com segredo, infraestrutura, auditoria técnica e
intervenção excepcional (`admin-surface-boundary.json`, grupos de segurança e auditoria).

## O que este mapa mostra para a primeira entrega pós-go-live

1. **Fornecedores e insumos** já têm service de escrita, permissão única
   (`backstage.operate_purchase`) e exportação CSV: são o piloto da mudança de casa. A
   ficha sobe para `/config` como componente canônico, e Compras passa a usá-lo no
   recebimento em vez de ter a sua.
2. **Preparação do posto** junta o que hoje está em três lugares (Postos no Gestor,
   terminal no PDV, PIN em Operações). O "app inicial" ainda não existe.
3. **Minha casa** (horários e datas especiais) é só Admin: não há API de operador nem
   permissão própria. É a lacuna maior e vai para depois do piloto.
4. Produtos, clientes, receitas e canais não exportam: o requisito de exportação do
   relatório (§6) é trabalho novo em cada um.
