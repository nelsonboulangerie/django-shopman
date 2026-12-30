# Backstage POS Surface Contract

> **Vocabulário fechado do PDV:** objeto, atos e grandezas estão em
> [`suite-vocabulary.md`](suite-vocabulary.md) §3 — inclusive as decisões do dono que não se
> reabrem (*validar* fica; comanda se **divide**, **transfere** e **junta**; **item é
> unidade, nunca linha**).

Status: canonical backend/projection/action contract  
Date: 2026-05-23  
Surface class: backstage operational POS surfaces (`/gestor/pos/`, `surfaces/pos-nuxt`, future POS clients)

## Contract Rule

Backstage POS surfaces render projections and execute projected actions. They do
not own business decisions, order lifecycle, payment state, cash shift rules,
stock availability, customer identity, fiscal state or production handoff.

```text
Operator context -> POSProjection -> Action -> pos.sale-intent.v1 -> canonical service -> refreshed projection
```

The mature Django/HTMX POS runtime is a UX and flow reference. It is not the
domain canon. Any useful behavior discovered there must be backed by a
projection, action, capability, service or documented gap before another
surface depends on it.

## Canonical Endpoints

| Purpose | Method | Endpoint | Owner |
| --- | --- | --- | --- |
| POS projection | GET | `/api/v1/backstage/pos/` | `build_pos`, `build_pos_shift_summary`, `build_pos_tabs` |
| Create tab | POST | `/api/v1/backstage/pos/tabs/` | `register_pos_tab` |
| Open tab (responde `created`: esta abertura pôs a comanda em uso) | POST | `/api/v1/backstage/pos/tabs/{tab_ref}/open/` | `open_pos_tab_reporting` |
| Próxima livre, reservada pelo servidor (#2443) | POST | `/api/v1/backstage/pos/tabs/next-free/` | `reserve_next_free_pos_tab` |
| Save tab | POST | `/api/v1/backstage/pos/tabs/save/` | `save_pos_tab` |
| Clear tab | DELETE | `/api/v1/backstage/pos/tabs/{session_key}/clear/` | `clear_pos_tab` |
| Review sale | POST | `/api/v1/backstage/pos/sale/review/` | `review_sale` |
| Close sale | POST | `/api/v1/backstage/pos/sale/close/` | `close_sale` |
| Manager approval check | POST | `/api/v1/backstage/pos/manager-approval/check/` | `validate_manager_override` + `issue_sale_approval` (confere o PIN ou o crachá no próprio diálogo, com a mesma trava, e devolve `token`: o carimbo assinado preso a `scope` = operador, `tab_ref`, `discount_q`, `account_over_q` e `over_plan` que o diálogo mostrou, com o `note` opcional do gerente na liberação acima do plano) |
| Cancel recent sale | POST | `/api/v1/backstage/pos/sale/recent/cancel/` | `cancel_recent_order` / `reopen_recent_order_for_correction` |
| Open cash shift | POST | `/api/v1/backstage/pos/cash/open/` | `open_cash_shift` |
| Close cash shift | POST | `/api/v1/backstage/pos/cash/close/` | `close_cash_shift`. `acknowledged_pending[]` carries the `key` of each item of `cash_runtime.close_pendencies` the screen showed (fired tab not paid, change request not served, cash refund not made, `offline_sale`: a sale kept without connection on a device of this cash desk, key `offline:<TrustedDevice.pk>:<id>`, label `Venda guardada em <device label>`); an item the screen did not show is refused with 409 `cash_close_pending` and the list in `error.pendencies` (WP-E11). Outside the replay fingerprint, like `manager_approval`. Optional `noncash_count: {card: ["1.230,00", ...], pix: "30,00"}`: the total of each card machine report and the Pix confirmed in mixed sales, typed blind (#5257); recorded with the count as a `note` `noncash_count`, an illegible value refuses the close before touching the ledger, and the response never carries expected nor difference |
| Offline queue (this device's kept sales, DEV-2026-298) | POST | `/api/v1/backstage/pos/offline-queue/` | `pos_offline_queue.save`. Body `{revision, sales: [{id, total_q, captured_at, status}]}` (up to 100, `status` `pending` or `conflict`); stored per device in the cash desk `Workstation.metadata["offline_queue"]`. `revision` at or below the stored one changes nothing and answers `stale: true` with the stored `revision`. No station bound to a cash desk: 409 `station_required`; invalid body: 400 `offline_queue_invalid`. The POS sends it by itself whenever the loaded queue differs from the last accepted list and there is connection; `close_cash_shift` reads it as `offline_sale` |
| Cash movement | POST | `/api/v1/backstage/pos/cash/movement/` | `register_cash_movement` |
| Customer lookup | POST (`phone`/`ref` no corpo, fora da URL) | `/api/v1/backstage/pos/customer/lookup/` | `build_pos_customer_lookup` |
| Preorders (search · day · week) | GET | `/api/v1/backstage/pos/preorders/?date_from=&date_to=&q=` | `projections.preorders.build_preorder_list` |
| Preorder detail | GET | `/api/v1/backstage/pos/preorders/{ref}/` | `projections.preorders.build_preorder_detail` |
| Preorder hand-over (receive balance + deliver) | POST | `/api/v1/backstage/pos/preorders/{ref}/hand-over/` | `operator_orders.hand_over_at_counter` (settle in this station's open shift + advance to completed, one transaction; idempotent by `client_request_id`). `tenders[]` takes cash, debit, credit and, only beside one of them, a Pix attested at the counter (`pix_confirmed: true`, #2916) |
| Preorder balance in Pix (counter, #2897) | POST | `/api/v1/backstage/pos/preorders/{ref}/pix/` | `counter_pix.start` (Pix charge for the balance in the sale's payment shape; adopts the customer's live online Pix or cancels the pending digital charge first, never two live charges; idempotent) |
| Preorder cancel | POST | `/api/v1/backstage/orders/{ref}/cancel/` (the Gestor route) | `operator_orders.cancel_order` + `operator_cancel_policy` + manager PIN |
| Preorder edit (sale screen in edit mode) | POST | `/api/v1/backstage/pos/preorders/{ref}/edit-session/` | `pos_edit_session.open_edit_session` (virtual tab, no `tab_ref`; saved by `orders/{ref}/edit/preview/` + `orders/{ref}/edit/`) |
| Preorder swap (the missing item, from the Gestor's "Trocar por" link `?swap=<sku>`) | GET · POST | `/api/v1/backstage/pos/preorders/{ref}/swap/?sku=` | GET: `projections.pos_preorder_swap.build_preorder_swap` (alternatives by `order_promise.alternatives_for`, price difference by `order_edit.plan`, the line's quantity; SKUs not in the order are ignored). POST `{sku, offer, base_revision, expected_actor_id, idempotency_key, manager_approval?}`: re-reads the alternatives and saves through `order_edit.edit`; an alternative that no longer fits is refused (`swap_offer_gone`) |
| Preorder redo (after "Cancelar e refazer") | POST | `/api/v1/backstage/pos/preorders/{ref}/redo-tab/` | `pos_edit_session.open_redo_tab` (a regular sale tab `Refazer {ref}` pre-filled with the cancelled preorder; only after the cancel; resumed while open; refused once a sale closed on it) |
| Preorders realtime (SSE) | GET | BFF `/sse/orders` → `/events/orders/` (`backstage-orders-main`) | push-only; the Encomendas screens refetch the list on each event (ADR-016) |
| Reverse geocode | POST | `/api/v1/geocode/reverse` | storefront geocode API |

Surfaces must use action hrefs from `pos.actions[]` when present. Fallback paths
exist only to keep code resilient while projection loading fails in tests; they
must match the canonical table above.

## Projection Shape

`GET /api/v1/backstage/pos/` returns:

```json
{
  "pos": {},
  "shift": {},
  "tabs": []
}
```

`pos` contains:

- `products[]`: `sku`, `name`, `price_q`, `price_display`, `collection_ref`.
- `collections[]`: `ref`, `name`.
- `payment_methods[]`: canonical refs and labels for `cash`, `pix`, `credit`, `debit`,
  `mixed`, plus `link` when the link gateway is ready. Each entry carries
  `sales_modes` (`counter`, `order`): the screen offers the method only in those
  modes. `link` is `["order"]` only, and `close_sale` refuses it in the counter
  mode with `link_requires_order_mode`.
- `fulfillment_options[]`: `pickup`/`delivery` options and address requirement.
- `payment_collections[]`: terminal/on-delivery options and compatible methods.
- `checkout`: sale intent contract, sections, fields, option lists and
  capabilities.
- `actions[]`: projected action contract.
- `has_open_cash_session` and `cash_runtime`.
- `terminal_ref`, `terminal_label`, `terminal_default_fulfillment_type`,
  `terminal_health_status`, `terminal_components`.
- `favorite_collection_refs`, delivery minimum and fiscal readiness.
- `delivery_today` and `delivery_slots_today[]` (`ref`, `label`): today's
  half-hour grid; `delivery_slots_canonical[]` (`ref`, `label`, `starts_at`):
  the house's pre-order slots (`Shop.defaults["pickup_slots"]`), so a `slot-09`
  saved on an order whose date became today still resolves on the surface.

`shift` contains current-day counts and display totals. It is read-only summary,
not a cash closing calculation.

`cash_runtime.status` is one of:

- `open`: current operator has an open shift on the projected terminal.
- `closed`: projected terminal has no open shift and the operator must open
  cash before sale review/close.

There is no third state: custody belongs to the drawer, not to a person, so an
open drawer is `open` for everyone at the counter.

`cash_runtime.opened_before_today` is `true` when the open drawer was opened on
an earlier local day and nobody closed it: today's sales are going into that
day's cash. Selling is not blocked; the screen warns the operator and the
management with `cash_runtime.opened_day_display` (`"14/12"`) and the way out
(management counts the drawer and closes it in `/session`, then opens today's).
Both are `false`/`""` without an open shift.

`tabs[]` contains operator cards:

- `ref`, `display_ref`, `session_key`.
- `state`: `empty` or `in_use`.
- `status_label`, `status_class`.
- customer preview, item counts, display total, last touched time and item
  preview.

## Action Contract

Each action uses the minimal headless action fields from
`docs/reference/headless-surface-contract.md`:

- `ref`
- `kind`
- `label`
- `priority`
- `enabled`
- `reason`
- `href`
- `method`
- `payload_schema`
- `idempotency`
- `confirmation`

Expected action refs:

| Ref | Kind | Idempotency | Confirmation | Canonical decision owner |
| --- | --- | --- | --- | --- |
| `create_tab` | mutation | none | no | POS tab service |
| `open_tab` | mutation | none | no | POS tab service |
| `save_tab` | mutation | none | no | Orderman session service |
| `clear_tab` | mutation | none | destructive | Orderman session service |
| `review_sale` | mutation | none | no | POS intent/service |
| `close_sale` | mutation | required | submit confirmation by UX | POS service + Orderman |
| `cancel_recent_sale` | mutation | client_request_id | destructive | cancellation service |
| `open_cash_shift` | mutation | none | no | `cashman.services.open_shift` |
| `close_cash_shift` | mutation | none | destructive | `cashman.services.close_shift` |
| `cash_movement` | mutation | none | no | `cashman.services.record` (`cash_out`/`cash_in`) |
| `customer_lookup` | query | none | no | Guestman/customer projection |
| `reverse_geocode` | mutation | none | no | Geocode service |

## Sale Intent Payload

`review_sale` and `close_sale` accept `pos.sale-intent.v1`.

Required for commit:

- `intent_version`
- `items[]`
- `payment_method`
- `client_request_id`

Required when using a tab:

- `tab_ref` or `tab_session_key`.

Required for delivery:

- `fulfillment_type=delivery`
- `delivery_address`
- preferably `delivery_address_structured`.

Modo comercial do PDV:

- O intent e as projections expõem `sales_mode=counter|order`. A persistência
  usa `Session.data.pos.sales_mode` e `Order.data.pos.sales_mode`.
- `counter` significa levar agora no balcão: retirada, sem data/janela agendada;
  identificação do cliente opcional. Não exige uma confirmação de retirada por venda.
- `order` exige `customer_ref` ativo selecionado explicitamente, recebimento
  `pickup|delivery` explícito e `delivery_date` válida antes de salvar itens ou
  fechar. Retirada hoje também é encomenda. A janela continua opcional, a combinar.
- Rascunho de encomenda vazio aceita etapas incompletas, inclusive
  `fulfillment_type=""`. Não inventa retirada para preencher a etapa.
- Clientes existentes encontrados por telefone, CPF ou e-mail exigem seleção
  explícita; informar esses dados no cadastro novo não associa nem mescla sozinho.
- Payload legado sem modo continua aceito; se a comanda já tem modo salvo,
  a omissão herda esse modo. A troca explícita no próprio rascunho é permitida;
  transferência de itens entre modos diferentes é recusada.
- Filipeta operacional acompanha encomenda, inclusive pagamento pendente. A
  emissão fiscal continua seguindo seu contrato próprio.

Demais chaves canônicas (cliente e data são obrigatórios em `order`, como acima):

- customer: `customer_name`, `customer_ref`, `customer_phone`,
  `customer_tax_id`, `customer_email`, `customer_memory_action`.
- fulfillment: `delivery_date`, `delivery_time_slot`, `delivery_fee_q`,
  `order_notes`.
- payment: `payment_collection`, `payment_tenders`, `tendered_q`.
- total esperado (D42, 02/10/2026): `expected_total_q`, o total da revisão que a
  tela MOSTROU ao operador, em centavos. **Obrigatório no `close_sale` HTTP**
  (ausente = 422 `expected_total_required`); o `review_sale` o ignora. O servidor
  recalcula pela mesma conta da revisão e, se o dele for outro, para cima ou para
  baixo, recusa sem fechar nada: 422 `error.code = total_changed`, `field =
  expected_total_q`, `errors`, `error.context = {old_total_q, new_total_q}` e a
  frase "O total mudou de R$ X para R$ Y. Confira com o cliente antes de cobrar."
  A tela refaz a revisão e o operador finaliza de novo. Campo à parte: não muda o
  valor de nenhuma linha de pagamento (o lançamento único não-dinheiro segue só
  com o método). A retentativa da mesma venda (`client_request_id` que já virou
  pedido) devolve a venda feita, nunca esta recusa. Mesmo nome do checkout da loja.
- fiscal/receipt: `issue_fiscal_document`, `receipt_channels` (multi: `print`/`email`; vazio = sem comprovante), `receipt_email`.
- cadastro a partir do comprovante: `save_receipt_contact`, `save_receipt_tax_id`
  (booleanos). São a ORDEM EXPLÍCITA do operador para que o e-mail do
  comprovante / o CPF da nota virem contato do cliente. **Ausentes = não gravar**:
  `receipt_email` e `fiscal_tax_id` são fatos DA VENDA (a nota pode ir para o
  contador, no CPF da empresa) e nunca viram identidade sozinhos. Descartados
  quando o campo correspondente está vazio. Quando o cadastro já tem OUTRO valor,
  a ordem é de ATUALIZAR — e a tela precisa nomeá-la assim antes de enviar.
- `save_receipt_tax_id_confirmed` (booleano) é a SEGUNDA PALAVRA sobre o CPF, e
  **só o caso divergente a exige**: cadastro sem documento segue aprendendo o da
  nota com a ordem simples; cadastro que já tem OUTRO documento não troca sem
  ela. Sobrescrever é troca de identidade fiscal, e CPF não muda na vida real —
  a hipótese provável é "esta nota é de outra pessoa". A recusa é 422
  (`error.code = tax_id_overwrite_unconfirmed`, `field = customer_tax_id`), o
  cadastro fica intacto e a nota vai para o CPF informado do mesmo jeito. O
  e-mail NÃO paga esse pedágio: a assimetria é deliberada.
  Quando o valor já é de outro cadastro, a resposta é o conflito rico
  (`customer_conflict`, 422, com `field` e `candidates`), nunca 500.
- approval: `manual_discount`, `manager_approval`. `manual_discount`
  carries type/value/reason; backend normalizes `discount_q`. No fechamento da
  venda, `manager_approval` é `{token}` (o carimbo do check), nunca usuário e PIN
  (#2558): o servidor recusa com `manager_approval_invalid` carimbo de outro
  operador, de outra comanda, de outro valor ou já gasto por outra venda (a mesma
  venda, com o mesmo `client_request_id`, pode reapresentá-lo). Vale 15 minutos;
  na venda que sincroniza da fila sem conexão, a janela dela (24 h).
  Encomenda de outro dia acima do plano da data (D-041, WP-E2) também pede o
  gerente: a review publica `preorder_over_plan` (pedido, lote planejado para a
  data e o que dele está sem encomenda, por linha; a sobra de hoje nunca conta)
  com o motivo `preorder_over_plan`, o check recebe as linhas em
  `scope.over_plan`, e o fechamento recusa carimbo de outros números. Sem carimbo,
  `manager_approval_required` com os dois números na mensagem. O motivo que o
  gerente escreve no mesmo diálogo (opcional, uma linha; cortado em 200 caracteres,
  e valor que não é texto vira vazio) vai no check como `note`, com PIN ou crachá,
  viaja dentro do carimbo e o fechamento o grava em `preorder_over_plan.note`
  (#3688); o corpo do fechamento não tem campo de motivo.
- Lote da data futura já produzido, nada em aberto (`stock.closed_on`): vende o que o lote
  tem livre, e o que passa disso é recusado com `preorder_lot_closed`, dizendo quanto resta,
  sem carimbo que o libere (dono, 29/12/2026: "nem por remanejamento. As quantidades já
  estão consolidadas"). A régua é uma só, `stock.beyond_closed_lots`, e o livre é o do pão
  DAQUELE dia (`adapters.stock.free_of_closed_lot`): o lote já pronto de um dia posterior não
  entra, e o item que só vale no dia em que sai entra, mesmo assado na véspera. A conferência
  é feita com o saldo travado, dentro da transação que grava a venda e reserva o pão: de duas
  vendas ao mesmo tempo, a segunda mede o que a primeira deixou.
- `payment_collection = on_delivery` em RETIRADA de outro dia é recusado com
  `pay_at_pickup_other_day` (D-041: encomenda de outro dia cobra antes; a tela não
  oferece "Na retirada").
- runtime: `cash_shift_id`, `pos_terminal_ref` injected by backend API.

Unknown fields are rejected with `unexpected_intent_field`. Unknown versions are
rejected with `unknown_intent_version`.

`review_sale` response is the non-committing authority for subtotal, discount,
delivery fee, total, tender totals, cash change and warnings. It must let the
operator enter checkout when payment is still incomplete; `close_sale` is the
payment-completion enforcement action.

`close_sale` response may include a `payment` object for terminal digital
payments — i.e. the ones that go through a **remote gateway**. Counter card
(`credit`/`debit`) never does: the card machine is physical, the operator
attests what happened, and there is no QR nor link to render.

- `method`: `pix` or `card`;
- `status`: `pending`, `error` or `unavailable`;
- `intent_ref`: Payman intent when created;
- `amount_q` / `amount_display`;
- PIX display artifacts: `qr_code`, `copy_paste`, `expires_at`;
- card display artifact: `checkout_url`;
- `message` and optional `error`.

The surface may render these artifacts but must not treat them as payment
capture. Gateway/webhook/Payman status remains authoritative.

`close_sale` response also carries the fiscal position of the sale:

- `fiscal_expected` (bool, kept for compatibility): the emission rule says a
  NFC-e will exist for this sale.
- `fiscal_state`: one of `not_expected` | `queued` | `awaiting_payment` |
  `awaiting_pickup` | `awaiting_delivery` | `authorized` | `failed` |
  `not_issued` (`shopman.shop.services.fiscal.fiscal_state`). `not_issued` is a
  cancelled order with no emission attempt: no note will ever exist. A counter sale (takes the
  goods now) emits at sale close, or at capture for `pix`/card; an order with a
  pickup/delivery ahead (encomenda) gets only the non-fiscal receipt at payment
  and the note is born when the goods leave — at pickup (`awaiting_pickup`) or
  with the delivery bag (`awaiting_delivery`); order completion is the safety
  net. The surface must read the state, never guess the point. The same field is
  published per sale in `GET /api/v1/backstage/pos/recent-sales/` and as
  `fiscal_state` on every order card of the orders queue.

`GET /api/v1/backstage/pos/recent-sales/` answers the whole window in pages of 20,
newest first: `has_more` says older sales exist, and `?before=<position>` (the
`position` of the last sale received) brings them. `position` is opaque and sorts as
text. The surface polls the first page and at most one older page per turn.

## Capabilities

`pos.checkout.capabilities` is the public capability object. Expected keys:

| Capability | Contract |
| --- | --- |
| `prepare_checkout_action_ref` | action ref used before checkout, currently `save_tab`. |
| `review_action_ref` | sale review action, currently `review_sale`. |
| `submit_action_ref` | commit action, currently `close_sale`. |
| `supports_split_payment` | whether tender list UI is allowed. |
| `supports_cash_change` | whether tendered cash/change UI is allowed. |
| `supports_on_delivery_cash` | whether COD may be offered for delivery. |
| `supports_customer_lookup` | customer lookup by phone is available. |
| `supports_customer_memory` | memory actions may be shown. |
| `supports_delivery_address_autocomplete` | address autocomplete may be enabled. |
| `provider_readiness` | non-secret readiness rows for Focus NFe, Efí PIX and Stripe card. |
| `fiscal_document` | fiscal runtime status: `ready`, `warning`, `error`. |
| `receipt_requests_emission` | asking for the receipt (paper/e-mail) emits the NFC-e, exactly like "CPF na nota" — true when the deployment's `SHOPMAN_FISCAL_EMISSION_RESOLVER` carries `on_request_or_tax_id` (which reads the three counter requests), `on_requested_receipt` or `always`, and when it is empty (the fallback is the same request). Lives in `capabilities`, next to `supports_fiscal_document`. Gates the "prints itself / e-mail goes once authorized" copy. |
| `delivery_minimum_q` | display/validation hint; backend remains authority. |
| `requires_manager_approval_above_q` | threshold for approval credentials. |
| `address_autocomplete` | provider/key/fields/bias/reverse action metadata. |
| `tab_lifecycle` | tab ref format, allowed target states and tab actions. |
| `cash_management` | cash actions, movement kinds and shift requirement. |
| `sale_correction` | recent cancellation window and reason support. |
| `idempotent_replay` | client request id rules for online retry; it does not enable offline commit by itself. |
| `customer_lookup` | lookup key and projection guarantees. |
| `live_refresh` | refresh/push support. |

There is currently no canonical action for sending an open POS tab to
kitchen/KDS before checkout. Surfaces must not emulate this with `save_tab`,
local item flags or local "sent" status. Canonization should add a dedicated
projection/action with item delta, idempotency, printer/KDS recovery,
permission and audit semantics.

Current POS surfaces must treat offline commit as disabled. Production offline
requires the canonical journal/replay package described in ADR-013 before any
surface may enqueue sale commits while disconnected.

Surfaces may use capability flags to choose controls, but they must not derive
permissions or backend preconditions from local policy.

## Backend-First Validations

Backend must validate:

- staff/auth permission `cashman.operate_pos`;
- open cash shift for review/close when `cash_management.requires_open_shift_for_sale`;
- JSON object payload and intent version;
- allowed top-level keys only;
- non-empty item list for commit;
- positive quantities and non-negative amounts;
- delivery address for delivery;
- on-delivery payment only for delivery cash/mixed;
- individual on-delivery tender lines only for cash;
- split tender total equals sale total at `close_sale`; `review_sale` returns
  payment warnings instead of blocking checkout entry;
- cash tendered amount cannot be lower than sale total when provided at
  `close_sale`; `review_sale` returns a warning;
- receipt email required when `email` está em `receipt_channels`;
- `save_receipt_contact` / `save_receipt_tax_id` só valem com o campo
  correspondente preenchido (caso contrário são descartados);
- `save_receipt_tax_id_confirmed` só vale acompanhando `save_receipt_tax_id`, e
  é OBRIGATÓRIO quando a ordem sobrescreve um CPF já gravado no cadastro;
- manager approval above discount threshold;
- fiscal constraints currently unsupported by the POS fiscal pipeline;
- staging provider readiness: Focus NFe must be homologação, Efí must be
  sandbox and Stripe must use test/sandbox keys before sandbox smoke can pass;
- Focus NFe NFC-e emission is a canonical fiscal directive after commit and
  requires `fiscal.issue_document=true`; the surface never builds Focus payloads,
  chooses Focus URLs or infers fiscal authorization;
- active tab/session existence when a tab identity is supplied;
- idempotent replay by `client_request_id`;
- recent cancellation age and order statuses.

Surface prechecks are allowed only as operator guidance. They do not replace the
backend validation.

## Permissions

| Operation | Permission |
| --- | --- |
| Load POS projection | `cashman.operate_pos` |
| Open/close shift and movement | `cashman.operate_pos` |
| Tab lifecycle and sale review/close | `cashman.operate_pos` |
| Recent sale correction | `cashman.operate_pos` |
| Preorders (Encomendas) | `cashman.operate_pos` + `shop.manage_orders` |
| Manager approval | approving user must have `cashman.adjust_shift` |
| Cash shift audit/admin | `cashman.audit_shift` / admin permissions |

## Idempotency

- `close_sale` declares `idempotency=required`.
- Request key is `client_request_id`.
- A retry with the same key after commit must not create another order.
- A surface retry may resend only when the same payload and key are preserved.
- Current POS has no offline commit queue. A future queued/offline row is never
  an order and never changes cash shift totals until backend confirms commit.
- Saved tabs may preserve incomplete split tender drafts. `review_sale` returns
  warnings for incomplete/mismatched payment; `close_sale` requires split tender
  lines to close the backend-reviewed total before commit.

## Events And Audit

Minimum audit artifacts:

- cash shift open/close timestamps, operator, terminal and amounts;
- cash movement type, amount, reason and creator;
- tab open/save/clear logs with session and operator;
- order data POS metadata (`pos_operator`, `pos_committed_at`,
  `pos.intent_version`, `pos.terminal_ref`, `pos.cash_shift_id`,
  `pos.client_request_id`);
- customer POS capture metadata;
- cancellation event plus correction reason when supplied.

Realtime is SSE push on top of the canonical projection fetch (ADR-016). The
terminal subscribes, through the same-origin BFF (`usePosEvents.ts`), to
`/sse/cash`, `/sse/tabs` and `/sse/stock`, and the Encomendas screen to
`/sse/orders`. Each event re-fetches only the projection scope it touches
(`refreshScopeForChannel`). The projection fetch stays the source of truth:
polling runs only as a calm fallback (60 s) while the stream is down, and a
surface must not treat a pushed payload as authoritative state.

## Errors And Recovery

Error payload for API intent rejection:

```json
{
  "detail": "human message",
  "error": {
    "code": "stable_code",
    "message": "human message",
    "field": "field.path",
    "focus": "surface_focus_area",
    "recovery": "operator next step"
  }
}
```

Expected important codes:

- `cash_shift_required`
- `unknown_intent_version`
- `unexpected_intent_field`
- `delivery_address_required`
- `invalid_on_delivery_payment`
- `invalid_on_delivery_tender_payment`
- `payment_tenders_required`
- `payment_tenders_total_mismatch`
- `cash_tendered_amount_too_low`
- `manager_approval_required`
- `manager_approval_invalid`
- `pay_at_pickup_other_day`
- `receipt_email_required`
- `cart_empty`

Recovery must be field/action specific where possible. Generic "try again" is
acceptable only for unexpected infrastructure errors.

## State Ownership

| State/fact | Owner | Surface may keep local copy? |
| --- | --- | --- |
| Product price | POS projection/Offerman | display only |
| Cart draft | Orderman session or direct local draft before commit | yes, reconciled on save/review |
| Tab state | `build_pos_tabs` | no authoritative local state |
| Cash shift open/closed | `cashman.Shift` projection/API | no |
| Payment/tender status | POS service/Payman/Order data | no |
| Order status | Orderman | no |
| Customer profile | Guestman | draft fields only |
| Fiscal readiness | projection/fiscal settings | no |
| Provider readiness | backstage integration readiness service | no |
| Terminal health | `runtime_profile` projection | no |
| Offline retry | future ADR-013 journal keyed by idempotency | future only, not authoritative |

## Explicit Prohibitions

- No direct model/queryset access from a surface.
- No `/api/v1/catalog`, `/api/v1/storefront` or Stockman endpoints from the POS
  surface when POS projection already exposes what is needed.
- No local status for order, payment, cash shift, terminal, production or tab.
- No local inference that Focus NFe, Efí or Stripe are ready; surfaces render
  `provider_readiness`/fiscal projection and canonical action responses only.
- No replay of backend-generated default tender lines from a saved tab as if
  they were explicit operator payment input.
- No surface-created action refs or fallback business decisions.
- No total override field or admin override total.
- No offline commit in the current POS release.
- No cash close while a future local offline queue has pending critical rows;
  if the backend cannot detect a browser-local queue, the surface must block
  locally and expose the risk.
- No compatibility alias as public contract. Legacy wrappers may remain internal
  only while tests are migrated.

## Contract Tests

Required automated checks:

- Backend projection equals `projection_data(build_pos(...))`.
- Projection exposes all expected actions and capabilities.
- API review and close use the same intent parser. Payment completion is a
  review warning and a close error.
- API review/close reject missing open cash shift when required.
- Cash-open is idempotent per drawer: opening a drawer that is already open
  (a resend, or two devices at the same instant) returns its open shift.
- Close sale is idempotent by `client_request_id`.
- Close sale returns gateway display data for single-method PIX/card terminal
  payments when the configured adapter can create it.
- Customer lookup returns default/saved addresses and memory.
- Recent cancellation goes through canonical cancellation service.
- Frontend serializes only `pos.sale-intent.v1` keys.
- Frontend guardrail blocks non-canonical catalog/storefront/stock endpoints.
- Frontend guardrail confirms cash management uses projected actions.
- Frontend guardrail must not introduce offline commit without ADR-013
  capability/contract.
- Surface build succeeds.
