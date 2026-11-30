# Cadastros: responsáveis, telas e permissões

**Para que serve.** Mapa de quem responde por cada cadastro, antes de existir a seção
**Configurações** (`/config`) da Central ([ADR-052](../decisions/adr-052-suite-numa-instalacao-caminhos-por-app.md) §7).
Configurações não ganha ficha própria de nada: ela **aponta** para a ficha que já existe,
no app que já é dono do cadastro, e mostra cada atalho só a quem tem a permissão. Este
mapa diz para onde apontar e com qual permissão.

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

## O que este mapa mostra para a primeira entrega pós-go-live

1. **Fornecedores e insumos** já têm dono (Compras), service de escrita, permissão única
   (`backstage.operate_purchase`) e exportação CSV: o piloto de `/config` só aponta para
   eles e volta ao ponto de partida.
2. **Preparação do posto** junta o que hoje está em três lugares (Postos no Gestor,
   terminal no PDV, PIN em Operações). O "app inicial" ainda não existe.
3. **Minha casa** (horários e datas especiais) é só Admin: não há API de operador nem
   permissão própria. É a lacuna maior e vai para depois do piloto.
4. Produtos, clientes, receitas e canais não exportam: o requisito de exportação do
   relatório (§6) é trabalho novo em cada um.
