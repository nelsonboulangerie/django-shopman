# Guia — Lifecycle, Services, Adapters, Rules

> Como `shopman/` orquestra os 9 apps core para cenários de negócio concretos.

---

## Visão Geral

O módulo `shopman/` (em `shopman/shop/`) é o orquestrador do sistema. Ele não contém lógica de domínio — apenas **coordena** os apps core (Refs, Offerman, Stockman, Craftsman, Orderman, Guestman, Doorman, Payman) através de 4 conceitos separados:

1. **Lifecycle** (`lifecycle.py`) — **QUANDO**: coordenação config-driven via `dispatch(order, phase)`
2. **Services** (`services/`) — **O QUE**: lógica de negócio que chama Core services + adapters
3. **Adapters** (`adapters/`) — **COMO**: implementações swappable por provider (PIX, Stripe, ManyChat, etc.)
4. **Rules** (`rules/`) — **QUANTO/QUEM**: regras configuráveis via admin com RuleConfig no DB

```
shopman/
├── lifecycle.py        Signal → dispatch(order, phase) → services (config-driven)
├── production_lifecycle.py  Signal → dispatch_production(work_order, phase)
├── services/           services (availability, alternatives, stock, payment, customer, checkout, pricing, etc.)
├── adapters/           adapters (stock, payment_efi, payment_stripe, notification_*, etc.)
├── rules/              engine.py, pricing.py, validation.py
├── handlers/           directive handlers (notification, fulfillment, fiscal, loyalty, returns, etc.)
├── config.py           ChannelConfig dataclass (8 aspectos)
├── protocols.py        Contratos de backend (Stock, Customer, Notification, Pricing)
├── topics.py           Constantes de tópicos de directives
├── notifications.py    Registry + dispatch de notificações
├── confirmation.py     Helpers de confirmação
├── modifiers.py        D1, Discount, Employee, HappyHour modifiers
├── webhooks/           efi.py, stripe.py
├── admin/              Unfold admin (shop, orders, alerts, kds, closing, rules, dashboard)
├── views/              health/readiness
└── apps.py             Signal wiring + handler registration + rules boot
```

---

## Integração entre apps — qual mecanismo usar

Os cores (`packages/`) **não se importam**. Quando um app precisa causar efeito em
outro, há exatamente três ferramentas, e a escolha **não é gosto** — é o tipo de
interação que decide. Resumo (lei completa em [ADR-001](../decisions/adr-001-protocol-adapter.md)):

| Você precisa de… | Ferramenta | Onde mora o handler/impl |
|---|---|---|
| **Anunciar um evento** e não esperar retorno (consumir estoque ao finalizar produção, notificar, projetar catálogo) | **Signal** (`django.dispatch`) | Ponte opt-in `<emissor>/contrib/<alvo>/handlers.py` (point-to-point) **ou** o orquestrador `shopman/shop/` (processo multi-app) |
| **Resposta síncrona ou sequência** (reservar estoque e saber se deu; capturar pagamento *antes* de dar baixa; validar disponibilidade antes de planejar) | **Adapter/Protocol** (settings-wired) | `<core>/adapters/` ou `shopman/shop/adapters/` — só com **2+ impls reais**, nunca "para o futuro" |
| **Comando assíncrono confiável** (com retry/idempotência: notificação, NF-e) | **Directive** (fila do Orderman) | handler em `shopman/shop/handlers/` ([ADR-003](../decisions/adr-003-directives-sem-celery.md)) |

**Exemplos concretos:**
- **Pedido → estoque**: `order_changed` (signal) dispara `lifecycle.dispatch`, que chama
  `services.stock.hold/fulfill/release` via `get_adapter("stock")` — porque o orquestrador
  **precisa** do retorno e **sequencia** (só dá baixa depois do pagamento). É processo
  multi-app → mora no shop, via adapter.
- **Produção → estoque**: `production_changed` (signal) → `craftsman/contrib/stockman/handlers.py`
  escreve o ledger **direto** (`StockMovements`/`StockPlanning`, `kind=MAKE`). Efeito
  intrínseco 1:1 sem retorno → ponte `contrib`, sem adapter (o módulo *é* a ligação Stockman).
  **Esse é o único escritor do ledger de produção** — não há backend paralelo.

⚠️ **Anti-padrão (já cometido e removido):** criar um *backend de escrita* plugável quando
um signal basta. O craftsman tinha um `InventoryProtocol` de escrita (consume/receive) morto
e redundante com o signal-path → foi eliminado. Sobrou só o lado **leitura** de disponibilidade
(`INVENTORY_BACKEND`), **dormente** e com ativação rastreada (Buyman WP-B5b) — **não ligue**
antes de o insumo ter estoque, ou `adjust`/`finish` bloqueiam.

---

## Lifecycle — Dispatch Config-Driven

O comportamento de cada canal é 100% configurado via `ChannelConfig` — sem classes de lifecycle ou herança Python. `dispatch()` lê o config e chama os services corretos para cada fase.

### Como dispatch() Funciona

```
1. Core emite signal order_changed(order, event_type, actor)
   │
2. apps.py: on_order_changed handler
   ├── event_type="created"        → dispatch(order, "on_commit")
   ├── event_type="status_changed" → dispatch(order, f"on_{order.status}")
   └── aceite da venda de balcão   → hand_counter_accept_to_worker(order) (ver abaixo)
   │
3. dispatch() em lifecycle.py:
   ├── config = ChannelConfig.for_channel(order.channel_ref)
   └── Chama phase handler: _on_commit(order, config), _on_accepted(order, config), etc.
   │
4. Phase handler chama services baseado em config:
   ├── config.payment.timing == "at_commit" → payment.initiate(order)
   ├── config.fulfillment.timing == "post_commit" → fulfillment.create(order)
   ├── config.confirmation.mode == "immediate" → order.transition_status(ACCEPTED)
   └── config.stock.check_on_commit → availability.check() por SKU
```

**O aceite da venda de balcão corre no worker** (#6328): o troco e a gaveta esperam a resposta. Com o dinheiro assentado
(`customer_holds_the_goods`), a transição para `accepted` grava na mesma transação a directive `order.lifecycle_phase` da
fase `on_accepted`, marcada `worker_only`; no fechamento só sai a via da Cozinha. O fechamento nunca chama o emissor: ele
grava a nota e só então solta o aceite, com hora depois da dela. Até o worker passar, o pedido fica `accepted` e
o pão, reservado. Quem cancela, devolve ou avança o pedido antes disso faz o aceite na hora, com o pedido travado
(`settle_counter_accept`), e o worker acha a fase cumprida. Com o worker parado, o `sweep_stuck_orders` faz o aceite depois de 15 min.

### Timing × Phase Table

| Aspecto | Valor | Fase |
|---------|-------|------|
| `payment.timing` | `"external"` | nenhum payment.initiate |
| `payment.timing` | `"at_commit"` | payment.initiate em on_commit. Exceção: o pedido que entrou na fila da fornada de hoje (`waitlist` em `fermata`) não nasce cobrado; a cobrança nasce quando o cliente confirma a vaga (`policies/waitlist_charge.py`, política da casa de 28/08/2026). A encomenda cobra no commit, como sempre |
| `payment.timing` | `"post_commit"` | payment.initiate em on_accepted (padrão) |
| `fulfillment.timing` | `"at_commit"` | fulfillment.create em on_commit |
| `fulfillment.timing` | `"post_commit"` | fulfillment.create em on_ready (padrão) |
| `fulfillment.timing` | `"external"` | nenhum fulfillment.create |
| `confirmation.mode` | `"immediate"` | auto-confirm em on_commit |
| `confirmation.mode` | `"auto_confirm"` | auto-confirm após timeout se operador não cancelar |
| `confirmation.mode` | `"auto_cancel"` | auto-cancel após timeout se operador não confirmar |
| `confirmation.mode` | `"manual"` | aguarda operador, sem timeout |
| `stock.check_on_commit` | `True` | per-item check antes do hold (POS, marketplace) |

### 10 Fases

| Fase | Trigger | Ações |
|------|---------|-------|
| `on_commit` | Order criada | `customer.ensure()`, `stock.hold()`, `loyalty.redeem()`, `handle_confirmation()` |
| (guard) | Antes de ACCEPTED | `ensure_confirmable()` — exige `availability_decision.approved == True` em `order.data`. Sem decisão positiva, `InvalidTransition("availability_not_approved")`. Exceção: canais com `payment.timing == "external"` (marketplace). Ver §Availability Approval abaixo |
| `on_accepted` | Status → ACCEPTED | `payment.initiate()` (se post_commit), `stock.fulfill()` (se counter), `notification.send` |
| `on_paid` | Webhook de pagamento | `fiscal.emit_on_payment()` (PDV: balcão emite; encomenda espera a saída), `stock.fulfill()`, `notification.send("payment_confirmed")` |
| `on_preparing` | Status → PREPARING | `kds.dispatch()`, `notification.send` |
| `on_ready` | Status → READY | `fiscal.emit_for_delivery_handoff()` (entrega da casa: a nota nasce com a sacola pronta), `fulfillment.create()` (se post_commit), `notification.send` |
| `on_dispatched` | Status → DISPATCHED | `fiscal.emit` (cobrar na entrega, iFood incluso) · `fiscal.emit_for_delivery_handoff()` (rede da entrega da casa) · `notification.send` |
| `on_delivered` | Status → DELIVERED | `notification.send` |
| `on_completed` | Status → COMPLETED | `loyalty.earn()`, `fiscal.emit()` (na retirada, é aqui que a nota da encomenda nasce; para o resto, rede idempotente) |

**Quando a NFC-e nasce** (decisão do dono, 26/09/2026 — "Via Recibo primeiro,
Nota depois"): a nota acompanha a SAÍDA da mercadoria. Venda de balcão (leva
agora) emite no fechamento/captura; encomenda paga antes recebe no pagamento só
a Via Recibo, e a nota sai na retirada (`COMPLETED`) ou com a sacola da entrega
(`READY`, despacho como rede). Uma regra, um dono:
`fiscal.emission_waits_for_handoff`. O iFood mantém a regra própria. 2027
(IBS/CBS sobre pagamento antecipado) pede revisão — ver o TODO na função.
| `on_cancelled` | Status → CANCELLED | `kds.cancel_tickets()`, `stock.release()`, `payment.cancel()` para intent não capturada, `payment.refund()` para saldo capturado, `fiscal.cancel()`, `notification.send` |
| `on_returned` | Status → RETURNED | `stock.revert()`, `payment.refund()`, `fiscal.cancel()`, `notification.send` |

### Availability Approval (Guard de Confirmação)

Antes de transitar para ACCEPTED, todo pedido deve ter uma decisão positiva de disponibilidade em `order.data["availability_decision"]`. Isso é enforced por `ensure_confirmable()` em `lifecycle.py`.

**Fluxo:**

1. Pedido criado (status NEW) — operador vê na fila
2. Operador avalia disponibilidade dos itens (via Gestor Pedidos)
3. Três ações possíveis:
   - `approve_order(order)` — aprova integralmente (`approved: True`)
   - `approve_with_adjustments(order, decisions)` — aprova com ajustes de quantidade por SKU
   - `reject_order(order)` — rejeita (`approved: False`, cancela o pedido)
4. Ao aprovar, `_record_availability_decision()` grava em `order.data["availability_decision"]`
5. `ensure_confirmable()` verifica: sem decisão positiva → `InvalidTransition("availability_not_approved")`

**Exceção:** canais com `payment.timing == "external"` (marketplace como iFood) pulam esse guard — o marketplace gerencia sua própria confirmação.

**Schema** de `availability_decision`:
```json
{
  "approved": true,
  "decisions": [{"sku": "PAO-001", "original_qty": 5, "approved_qty": 3, "action": "adjusted"}],
  "decided_at": "2026-04-24T10:00:00Z",
  "decided_by": "operator_username"
}
```

---

## Services — Lógica de Negócio

Cada service encapsula uma preocupação de negócio. Services chamam Core services (StockService, PaymentService, CatalogService, etc.) e adapters.

### Inventário

| Service | Métodos | Core Service | Natureza |
|---------|---------|--------------|----------|
| `availability` | check, reserve | Stockman.availability + adapter `stock.create_hold` | Sync |
| `alternatives` | find | Offerman/Stockman | Sync |
| `stock` | hold, fulfill, release, revert | adapter `stock` (adopta holds da sessão em `hold`) | Sync |
| `payment` | initiate, capture, refund | PaymentService via adapter | Sync |
| `customer` | ensure | CustomerService | Sync |
| `checkout` | process | CommitService, ModifyService | Sync |
| `checkout_defaults` | infer | PreferenceService | Sync |
| `pricing` | resolve | CatalogService.price() + Rules | Sync |
| `cancellation` | cancel | Order.transition_status() | Sync |
| `kds` | dispatch, cancel_tickets, on_all_tickets_done | KDSInstance, KDSTicket models/projections | Sync; cancelamento marca tickets abertos como `cancelled`, emite atualização KDS e expõe aviso recente ao operador |
| `fulfillment` | create, update | Fulfillment model | Sync |
| `notification` | send | Directive (async) | Async |
| `loyalty` | earn, redeem | Directive (async) | Async |
| `fiscal` | emit, cancel | Directive (async) | Async |

---

## Adapters — Implementações Swappable

Adapters implementam protocolos definidos em `protocols.py`. Trocar provider = mudar uma linha em settings.py.

```python
from shopman.adapters import get_adapter

adapter = get_adapter("payment", method="pix")  # → payment_efi module
adapter = get_adapter("notification")            # → notification_manychat (default)
adapter = get_adapter("stock")                   # → shopman.adapters.stock
```

---

## Rules — Regras Configuráveis via Admin

Rules são regras de negócio configuráveis pelo operador via admin (`RuleConfig` model).

### Rules Disponíveis

#### Pricing (modifiers)

| Code | Classe | Params | Descrição |
|------|--------|--------|-----------|
| `promotion` | `PromotionDiscount` | — | Promoções automáticas do admin |
| `employee_discount` | `EmployeeDiscount` | `percent: int` | Desconto para funcionários |
| `happy_hour` | `HappyHour` | `percent: int, start_hour, end_hour` | Desconto em horário específico |

#### Validation (validators)

| Code | Classe | Params | Descrição |
|------|--------|--------|-----------|
| `business_hours` | `BusinessHoursRule` | `start, end` | Seta flag `outside_business_hours` (NÃO bloqueia checkout) |
| `delivery_zone` | `DeliveryZoneRule` | — | Bloqueia entrega fora da zona e abaixo de `shop.defaults.rules.delivery_minimum_q` |

---

## ChannelConfig — Configuração por Canal

Cada canal de venda é configurado por um `ChannelConfig` dataclass com 8 aspectos. Cascata: canal ← Shop.defaults ← hardcoded.

Ver: [`config.py`](../../shopman/shop/config.py) e [`data-schemas.md`](../reference/data-schemas.md).

---

## Handlers (Directives assíncronas)

Handlers processam Directives criadas por services. Note que nem tudo passa por
Directive: `customer.ensure`, `stock.hold`, `payment.initiate` e `fulfillment.create`
são chamadas **síncronas diretas** em lifecycle.py — não criam Directive. Apenas
operações que podem ser enfileiradas/retentadas usam o mecanismo de Directive.

| Handler | Topic | Ação |
|---------|-------|------|
| `NotificationSendHandler` | `notification.send` | Envia notificação via adapter |
| `ConfirmationTimeoutHandler` | `confirmation.timeout` | Auto-confirma (auto_confirm) ou auto-cancela (auto_cancel) após timeout |
| `NFCeEmitHandler` | `fiscal.emit_nfce` | Emite NFC-e |
| `NFCeCancelHandler` | `fiscal.cancel_nfce` | Cancela NFC-e |
| `ReturnHandler` | `return.process` | Processa devolução |
| `LoyaltyEarnHandler` | `loyalty.earn` | Registra pontos de fidelidade |
