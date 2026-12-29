# Omotenashi-first e Kaizen-first: laudo do sistema e plano de execução

**Data:** 2026-12-02 · **Compromisso:** DEV-2026-148 (issue #3905) · **Lei:**
[Constituição §0](../constitution.md#0-princípios-do-produto),
[ADR-053](../decisions/adr-053-emenda-omotenashi-first-e-kaizen-first.md) · **Invariantes:**
[principios-omotenashi-kaizen.md](../reference/principios-omotenashi-kaizen.md)

Substitui o [OMOTENASHI-FIRST-FULLNESS-PLAN](OMOTENASHI-FIRST-FULLNESS-PLAN.md) (05/2026, era
dos templates Django): a "definição de pronto" dele virou as invariantes O1 a O6.

## Em uma frase

O sistema já pratica os dois princípios onde alguém doeu antes (caixa, cancelamento de
pedido, checkout da loja, "Avise-me"), e falha onde ninguém olhou: **o "não" quase nunca vira
fato** (K3), **o envelope de quem/quando/onde da ADR-045 nunca foi escrito** (K1), **30 fatos
são gravados e ninguém lê** (K5), **15 regras mudam sem história** (K4) e **112 avisos de
erro não dizem onde se resolvem** (O2).

## Como foi medido

Árvore `05d8f18b8` (main de 02/12/2026). Seis leituras independentes, uma por área (Core em
dois cortes, orquestrador e API da loja, backstage e B.I., apps de operador, loja e
Concierge), mais as três travas desta emenda rodando sobre o repositório. Número aqui é
saída de comando; o que não foi conferido diz "não verificado".

| Medida | Valor | Comando |
|---|---|---|
| Modelos do `shopman.*` classificados | 205 (53 fatos, 17 regras, 50 cadastros, 26 estados, 31 infra, 11 partes, 9 derivados) | `test_kaizen_fact_catalog.py` |
| Fatos sem leitor (K5) | 30 | idem |
| Regras sem história (K4) | 15 | idem |
| Fatos sem quem (K1) | 4 | idem |
| Erro com texto de exceção genérica na tela (O1) | 19, todos em `shopman/backstage/api` | `python3 scripts/check_refusal_has_detail.py --strict` |
| Aviso `warning`/`error` sem ação nos `.vue` de operador (O2) | 112 em 75 arquivos | `guardrails.alertHasAction.test.ts` |
| Tipos de `OperatorAlert` sem destino (O2) | 91 de 136 | `_ALERT_HOMES` contra `TYPE_CHOICES` |
| Engolimento sem marcador em shop/storefront (K2) | 12 em 10 arquivos | `scan_python` de `check_silent_swallow.py` |

---

## 1. O que já cumpre (e serve de molde)

- **Cashman é o padrão-ouro do K1/K2:** `Entry` imutável, `operator` + `approved_by`, hora,
  turno e dispositivo carimbado pelo escritor único (`packages/cashman/.../ledger.py:108-113`);
  fechamento cego grava a diferença como lançamento.
- **Cancelamento de pedido é o padrão do K3:** lista fechada
  (`shopman/shop/services/cancel_reasons.py`), ator, `OperatorReasonDialog` obrigatório no
  Gestor e no PDV (encomenda).
- **Loja (Storefront) é o padrão do O3/O4/O6:** esgotado oferece "Me avise" ou parecidos,
  sacola vazia leva ao cardápio, fora da zona troca para retirada em 1 toque, checkout
  preenche nome, telefone, CPF e endereço, todo gesto de dinheiro passa por
  `run_idempotent_mutation` com `Idempotency-Key`.
- **Dois ciclos Kaizen fechados de verdade:** falta/sobra → `PlanCarryNote` → plano do dia
  (`projections/production.py:4128`); `OperationEpisode` → a sugestão de produção ignora o
  dia perturbado (`shop/services/production.py:162`).
- **Conversational-commerce registra cada turno** com envelope (`trace_id`, `cause_id`,
  `occurred_at`) e candidatas bloqueadas com código estável.

## 2. Laudo por invariante

Cada linha: prova, camada certa do conserto, tamanho (P/M/G) e o WP que a paga (§4).

### O1. Toda recusa diz o que aconteceu e o que resolve

| Prova | Falha | Camada | Tam. | WP |
|---|---|---|---|---|
| 19 `except ValueError/ValidationError/Exception as exc: Response({"detail": str(exc)})` em `backstage/api/catalog.py` (7), `operations.py` (11), `recipe_book.py` (1); baseline `refusal_has_detail` | texto do Python ("invalid literal for int()", repr de lista) chega ao operador | serviço levanta recusa de domínio nomeada; genérica vira 500 | M | O1 |
| `shopman/shop/api_errors.py`: `if response is None: return None`; sem `handler500` em `config/urls.py` | exceção não mapeada em `/api/v1/` sai no HTML 500 do Django, sem `detail` | `api_errors.exception_handler`: 500 JSON com frase fixa + `create_operator_alert` | P | O1 |
| `storefront/api/geocode.py:84` repassa `GeocodingError` com frases em inglês (`shop/services/geocoding.py:192,218,224,228`) | cliente lê "No result (status=ZERO_RESULTS)." no checkout | frases pt-BR com saída ("digite o endereço") em `geocoding.py` | P | O1 |
| `payman/service.py:1302-1305`, `intent.py:197` | "status atual é captured, esperado authorized" | mensagens do kernel | P | O1 |
| `offerman/service.py:81,83,629`: `CatalogError` sem mensagem, interpolado em `backstage/services/catalog.py:49` | "[LISTING_NOT_ACTIVE] LISTING_NOT_ACTIVE" na tela | orquestrador traduz por `exc.code` | P | O1 |
| `cashman/services/shifts.py:139-140` | motivo ausente sai com código `INVALID_AMOUNT` | kernel | P | O1 |
| 13 `httpErrorMessage(e, e instanceof Error ? e.message : …)` no Gestor (`useCatalogMatrix.ts` ×6, `useOrderDetail.ts:244`, `useCatalogBindings.ts:98`, `useFeedBoard.ts:109,176`, `useChannelSwitch.ts:63`, `useAlerts.ts:206`) e PDV (`PosRecentSales.vue:272`); `operator-kit/utils/localDeviceAgent.ts:78` | sem rede, o operador lê `[POST] "/api/…": <no response> Failed to fetch` | helper do kit (`ownErrorMessage`, só `name === "Error"`) + guardrail | P | O2 |

### O2. Todo aviso traz a ação que o resolve

| Prova | Falha | Camada | Tam. | WP |
|---|---|---|---|---|
| `operator-kit/app/presentation/screenState.ts:68`: `action?` opcional, sem campo para "sem gesto" | aviso de erro sem botão compila | tipo do kit: `action` ou `noAction: string` | P | O2 |
| `OperatorPageHeader.vue:306-356`: `dismissedAlertKeys` nunca é podado | no PDV/KDS, aviso fechado de manhã não volta o dia inteiro com a causa viva | componente do kit: podar quando a causa sai, reexibir | P | O2 |
| 112 `NuxtAlert`/`UAlert` `warning`/`error` sem ação (`KNOWN_DEBT` de `guardrails.alertHasAction.test.ts`); dead ends confirmados: `pos/pages/checklists.vue:119`, `purchase/pages/receive.vue:946` | "Não foi possível carregar as rotinas" sem tentar de novo | cada tela: ação, ou `<!-- O2: onde se resolve -->` | M | O2 |
| 4 `:alerts` sem ação: `pos/pages/session/index.vue:342`, `orders/pages/catalog.vue:1177`, `channels/[ref]/store.vue:148,152` | "O iFood recusou uma pausa" sem "Pausar de novo" | app | P | O2 |
| 6 caminhos escritos "no Admin" sem botão: `pos settings/printers.vue:40`, `settings/kitchen.vue:34`, `checklists.vue:145`, `orders feeds.vue:770`, `kds pages/index.vue:58`, `bi ai.vue:228` | o operador procura a tela que o texto nomeia | app: botão com destino | P | O2 |
| `backstage/projections/alerts.py:180` `_ALERT_HOMES`: 91 de 136 tipos sem destino; 3 de 5 alarmes do B.I. (`bi/alerts.py:108-113,131`) mandam "ir a B.I. › Vendas" por escrito | no sino, a única ação é "Visto" | `_ALERT_HOMES` + teste de catálogo (todo tipo com audiência e destino, ou "sem gesto" declarado) | M | O2 |
| 200 toasts `error`/`warning`, 13 com ação | falha de gesto sem "Tentar de novo" | teto por app, só cai | M | O2 |

### O3. Nenhum fluxo termina em beco sem saída

| Prova | Falha | Camada | Tam. | WP |
|---|---|---|---|---|
| `OperatorScreenState.vue:84`: `#actions` do vazio opcional; `state="error"` sem `@retry` deixa o botão inerte (`orders/pages/delivery.vue:319`) | "Tentar de novo" que não faz nada | kit: `@retry` obrigatório no erro; vazio exige saída ou `calm` declarado | P | O2 |
| 19 vazios sem saída; dead ends: `pos settings` (impressoras, cozinha, maquininhas), `kds index:53`, `hub app.vue:381`, `marketing second-control/[ref].vue:137`, `orders CatalogProductPanel.vue:962` (erro desenhado como vazio), `orders store.vue:244` | "Peça a um responsável…" sem botão | app | P | O2 |
| Concierge: `inform.item_unavailable` (`conversational_commerce/engine/moves/inform.py:51,100`) sem "Avise-me"; `tools.notify_when_available` (`shop/concierge/tools.py:2573`) sem chamador desde o corte O7 | WhatsApp diz "indisponível hoje" e para | pacote (movimento de aviso de reposição) + porta da Nice | M | O3 (no plano da Concierge) |
| Loja: Pix vencido antes do cancelamento (`shop/projections/order_tracking.py:1258-1266`) diz "pode pedir de novo" sem o botão (`reorder` só em `TERMINAL_STATUSES`, `:57,1035`) | cliente sem o gesto que a frase promete | projection | P | O3 |
| `backstage/projections/bi_over_short.py:671-673`: falha ao ler "Avise-me" devolve `{}` | "ninguém pediu" igual a "não consegui ler" | projection devolve estado de falha | P | K5 |

### O4. O sistema não pergunta o que já sabe

| Prova | Falha | Camada | Tam. | WP |
|---|---|---|---|---|
| `pos/pages/checklists.vue:174,191`: "Turno" digitado ("Ex.: manhã"), obrigatório | o PDV sabe o turno de caixa e pergunta | projection + app | M | O3 |
| `PosCartPanel.vue:515,1216`, `usePosSale.ts:2052,2506`: motivo do desconto nasce pré-escolhido e cai em `"cortesia"` | o B.I. não distingue motivo escolhido de padrão (é K3 também) | app | P | K3a |

### O6. Repetir não dobra

| Prova | Falha | Camada | Tam. | WP |
|---|---|---|---|---|
| Loja: ações do pedido geram chave nova a cada toque (`pedido/[ref]/index.vue:400,434`, `utils/remoteMutations.ts:1-6`) | retry com chave nova; quem segura é o estado do servidor | storefront-nuxt: uma chave por gesto até dar certo (como a `attemptKey` do checkout) | P | O3 |
| `StockMovements.receive` sem chave; o recebimento de compra segura por `source_ref` (`backstage/services/purchase.py:262-280`) | não verificado para outros chamadores | conferir no WP | P | K1 |

### K1. Todo fato tem quem, quando e onde

| Prova | Falha | Camada | Tam. | WP |
|---|---|---|---|---|
| `OperationalContext` (ADR-045) não existe: `grep -rn "OperationalContext\|workstation_ref\|correlation_id\|causation_ref" packages shopman` → 0; o equivalente parcial é `packages/utils/.../acting_device.py`, usado só por Cashman e `Session` | "quem baixou 12, de qual balcão, em qual turno" não tem resposta | a ADR-045 já decidiu; falta escrever | G | K1 |
| `Order.emit_event` (`orderman/models/order.py:370-407`) não carimba dispositivo, ao contrário de `Session.emit_events` (`session.py:467-471`) | cancelamento sem o balcão de origem | kernel, copiar o padrão da Session | P | K1 |
| `Fulfillment.save` (`orderman/models/fulfillment.py:68-90`) troca status sem evento nem ator | não se sabe quem despachou | orquestrador emite `Order.emit_event` | P | K1 |
| `Move` sem dispositivo; `user` FK anulável; `kind=ADJUST` como default (`stockman/services/movements.py:23,103,153`) | ajuste fantasma polui o B.I. | kernel: `kind` obrigatório, carimbo no `metadata` | P | K1 |
| `WorkOrderEvent.actor` aceita vazio; `void(actor=None)` grava `""` (`craftsman/services/execution.py:694-760`) | fornada cancelada sem autor | kernel | P | K1 |
| `PaymentTransaction` sem ator nem JSON (`payman/models/transaction.py:42-65`); `PaymentIntent` sem `failed_at` (`intent.py:116-120`) | estorno sem quem; Pix falhou sem hora | orquestrador grava `OrderEvent` com o id da transação (sem migração no Core) | P | K1 |
| `ShelfOutage` sem ator (`backstage/models/shelf_outage.py:37-52`): "Pausado" sem quem pausou | pausa vira número sem dono | `metadata` com o ator | P | K1 |
| `KDSTicket.cancelled_at` sem `cancelled_by` (`backstage/models/kds.py:145`) | | backstage | P | K1 |
| Custódia da maquininha de entrega se sobrescreve (`backstage/services/delivery_devices.py:46,87`) | não fica quem levou nem quando devolveu | fato de custódia | M | K1 |
| `AiInvocation`, `PaidApiCall` sem quem nem contexto (`shop/models/ai_invocation.py:27`, `paid_api_call.py:25`) | gasto sem o gesto que o gerou | os dois modelos | P | K1 |
| `TrustedDevice.revoke()` só `is_active=False` (`doorman/models/device_trust.py:169-172`); troca do telefone de login apaga `ContactPoint` sem fato (`guestman/services/identity.py:226-232`); `refs.transfer` guarda o ator "for logging only" (`refs/services.py:321,336`) | | kernels (com prova) | P | K1 |
| Atores são `CharField` livres e heterogêneos (`"system"`, `"shopman.shop.services.customer.ensure"`, username) | não dá para cruzar pessoa e dispositivo | vocabulário do `actor_ref` no `OperationalContext` | M | K1 |

### K2. Nada se perde

| Prova | Falha | Camada | Tam. | WP |
|---|---|---|---|---|
| 12 engolimentos sem marcador: `shop/adapters/_notification_templates.py:70`, `services/fomo.py:63`, `social_publish_rules.py:36`, `reschedule.py:278`, `session_transfer.py:617`, `handlers/__init__.py:405,562`, `marketing_security_signals.py:49`, `storefront/concierge/answer_reading.py:281,307`, `conversation_eval.py:481`, `presentation/account.py:232` | | cada arquivo: declarar ou gritar | P | K2 |
| `craftsman/contrib/demand/backend.py:108` (`except Exception → logger.debug`, demanda segue com `waste=0`); `craftsman/contrib/stockman/handlers.py:661` (`except Exception: continue`); `stockman/contrib/alerts/handlers.py:137` (cooldown gravado antes do aviso que falhou); `conversational_commerce/reply/ladder.py:209-212` | sugestão de produção ignora a perda em silêncio | kernels contrib | P | K2 |
| Merge de cliente reescreve o ledger de fidelidade: `LoyaltyTransaction.objects.filter(account=source).update(account=target)` (`guestman/contrib/merge/service.py:1197`); `LoyaltyTransaction` fora de `LEDGERS` em `check_ledger_immutability.py:48-55` | cadeia de `balance_after` quebrada; o desfazer não desfaz | lançamento compensatório + incluir na guarda | M | K2 |
| Merge muda consentimento sem `CommunicationConsentEvent` (`merge/service.py:988-996`) | estado "revogado" com prova legal "concedido" | `ConsentService._append_event` já existe | P | K2 |
| `OrderEvent`, `SessionEvent`, `WorkOrderEvent` sem guarda de runtime contra update/delete (só a estática) | | kernel: QuerySet guard + porta nomeada da LGPD | M | K2 |
| `Directive.last_error` sobrescrito a cada tentativa (`orderman/dispatch.py:127,143,160`) | a causa da 1ª falha some | `payload` | P | K2 |
| `release_expired` em massa sem motivo (`stockman/services/holds.py:497-521`) | reserva vencida igual a reserva desistida | kernel | P | K3a |
| `docs/reference/silencio-inventario.md` defasado (itens "aberto" já marcados) | | regenerar | P | K2 |

### K3. Todo "não" vira dado

Dois buracos de natureza diferente.

**K3a: motivo existe e é texto livre (ou default inventado).**

| Gesto | Prova | Camada | WP |
|---|---|---|---|
| Ajuste de estoque | `reason=f"Ajuste: {reason}"` (`stockman/services/movements.py:217`), origem `backstage/services/purchase_count.py:93,130`, `count.vue:152,174` | `Move.metadata["reason_key"]` (sem migração) + lista no orquestrador | K3a |
| Saída de caixa e abertura sem venda | `reason` livre de 200 (`cashman/models/entry.py:176`, `ledger.py:206`) | `payload["reason_key"]` | K3a |
| Cancelamento de pagamento e estorno | `cancel_reason` livre de 500 misturando código e prosa (`payman/models/intent.py:146`, `service.py:747,1099`) | kernel | K3a |
| Produção: cancelar, ajustar, falta aprovada, desvio de fórmula | payload livre (`craftsman/models/work_order_event.py:20-83`); `ShortageDialog.vue:340`, `AuthorizeFormulaDeviationDialog.vue:236` | `reason_key` no payload + lista | K3a |
| Cancelar venda fechada no PDV | motivo livre e opcional (`PosCancelSaleDialog.vue:63-69`) | `cancel_reasons` + `OperatorReasonDialog` | K3a |
| Devolução | motivo livre obrigatório (`OrderReturnDialog.vue:192`) | idem | K3a |
| Desconto manual | default `"cortesia"` (`shop/services/pos.py:3376,4351`) | sem default; lista fechada | K3a |
| Revogação de consentimento | sem campo de motivo (`guestman/contrib/consent/models.py:186-229`); revogação sintética com `source="customer_request"` (`shop/services/account.py:591-599,1393`) | kernel (sem slot JSON: prova escrita) + orquestrador | K3a |
| Ajuste de pontos, cancelamento fiscal | `description` livre (`loyalty/service.py:179-186`); `record_cancelled` não recebe motivo (`fiscalman/services.py:110-125`) | kernels | K3a |

**K3b: o "não" ao cliente não deixa fato nenhum.** Hoje só o "Avise-me" e o `ShelfOutage`
(lado da oferta) chegam ao B.I.

| "Não" | Prova | Hoje |
|---|---|---|
| Item indisponível ao adicionar (409) | `shop/services/cart.py:587`, `storefront/services/cart_mutations.py:196` | só a resposta |
| Produto esgotado visto | `StorefrontProductView` (`storefront/api/surface.py:709`) atrás de cache de borda | nada (só telemetria do cliente alcança) |
| Cupom recusado (`invalid`, `exhausted`, `expired`, `wrong_channel`, `not_eligible`) | `storefront/api/surface.py:1257-1275` | `logger.info` |
| Checkout recusado (zona, data) | `storefront/api/views.py:668-705` | só a resposta |
| Fora da zona no site e na Concierge | `storefront/api/telemetry.py:191`; `shop/concierge/effect_site.py:373` ("nada fica gravado") | log |
| Sacola abandonada | `cleanup_stale_sessions.py:49-72` apaga sessões de 48h | apagada sem rastro |
| Checkout abandonado | rascunho só no `localStorage` (`finalizar.vue:885`) | nada |
| Busca sem resultado | filtro no navegador (`SearchOverlay.vue:216`) | nada |
| Concierge: pediram o que não havia | só no JSON do `ConversationalRecord` | sem campo nem leitor |
| Login de cliente recusado | `doorman` chama `on_login_failed`, adaptador padrão é `pass` (`doorman/adapter.py:352-358`) | contador apagado pelo `cleanup_expired_codes` |
| Cliente desistiu do pedido | só `customer_requested` (`shop/services/customer_orders.py:671`) | sem o porquê |

**Não tem como cumprir hoje:** não existe o fato "procura não atendida". É desenho novo
(K3b), não conserto: um fato único no orquestrador (`shopman/shop`), com quem (cliente ou
sessão anônima), quando, canal, SKU quando houver e o motivo numa lista fechada; lido pelo
B.I. de Sobra e falta ao lado do "Avise-me" e do `ShelfOutage`.

### K4. Regra configurável tem calibração e história

15 regras sem `HistoricalRecords` (dívida `K4-historia` no catálogo): `shop.Shop`,
`shop.Channel`, `shop.Promotion`, `shop.Coupon`, `shop.DeliveryZone`,
`shop.DeliveryDistanceBand`, `shop.CourierRate`, `shop.AIConnection`,
`shop.ConversationalCommitment` (o `history` dele é JSONField, não simple_history),
`backstage.BIAlertRule`, `guestman.PriceTier`, `guestman.PriceTierAdvantage`,
`offerman.Listing` (só o `ListingItem` tem), `buyman.SupplierMaterialCost` (o docstring
diz "histórico de preço fica para uma fase futura", `models/cost.py:53`), `stockman.StockAlert`.

| Prova | Falha | Camada | WP |
|---|---|---|---|
| Cockpit de Marketing muda `Promotion`/`Coupon` com só `logger.info` (`backstage/api/marketing.py:517-631`) | desconto vai de 10% a 15% e ninguém sabe quando | `HistoricalRecords` + motivo no PATCH | K4 |
| `Channel.config` gravado sem auditoria (`backstage/services/feeds.py:47`); `Shop.defaults` em `backstage/services/catalog.py:1359-1372` | | idem | K4 |
| `reset_usage` faz `update(uses_count=0)` sem `LogEntry` (`shop/admin/promotion.py:213-216`), as irmãs registram | teto de usos reaberto sem rastro | padrão `_set_active` do mesmo arquivo | K4 |
| `BIAlertRule.last_reading` sobrescrita a cada avaliação (`backstage/bi/alerts.py:91`) | sem as leituras que não dispararam, não se calibra o limiar | série de leituras | K6 |
| Nenhuma mudança de regra pede o porquê (`history_change_reason`) | a história diz o quê, não por quê | formulário do Admin e do cockpit | K4 |

### K5. Todo fato tem leitor

30 fatos sem leitor (dívida `K5-leitor` no catálogo). Os que pesam:

| Fato | Prova | Decisão de engenharia (recomendada) | WP |
|---|---|---|---|
| `Order.data.cancellation_reason_key` | B.I. conta cancelados sem o motivo (`backstage/bi/sources/orderman.py:110-126`) | o B.I. lê | K5 |
| `KDSTicket.open_tickets_at_start` (carga da cozinha) | nenhum leitor; o comentário em `models/kds.py:128` diz que é "a variável que explica o preparo lento" | `bi_delivery_timing` recorta por carga | K5 |
| `SessionEvent` (`tab_cleared`, `unfired`: item tirado da comanda depois de lançado) | só o Admin forense (`orderman/admin.py:223`) | alarme do B.I. (`BIAlertRule`) | K5 |
| `TimelineEvent` | um escritor (`shop/services/customer.py:449`), só `event_type="order"`, cópia do `Order`; `TimelineService.get_timeline` sem chamador | **desconstruir:** parar de gravar a cópia | K5 |
| `ConversationalDecision`, `ConversationalOutcome` | sem escritor desde o corte da sombra (migração `0147`) | **desconstruir:** apagar modelos e Admin "Decisões em sombra" | K5 |
| `ConversationalRecord`/`Episode` | sem leitor no B.I. | leitor quando a Concierge sair do dono (K3b) | K5 |
| Eventos de auditoria do Marketing, `SupportMessage/Decision`, `ContactRelease`, `InstanceApplyRecord`, `PrivacyRequestReceipt` | leitor é o Admin/a prova legal | declarar `readers` (auditoria é leitura legítima), não apagar | K5 |
| `craftsman` `STEP_ADVANCED` | gravado (`execution.py:276`), nenhum leitor | decidir: tempo de etapa no B.I. ou parar de gravar | K5 |
| Números do B.I. sem fonte declarada | só `bi_sales` marca `source` por linha (`bi_sales.py:43,104`) | todo `bi_*` declara o fato de origem | K5 |

### K6. O ciclo fecha

| Prova | Falha | Camada | WP |
|---|---|---|---|
| Nenhum B.I. lê `OperatorAlert.acknowledged_at/resolved_at` (`grep acknowledged_at projections/bi_* bi/` → 0) | o mesmo aviso dispara por um mês e não existe o número "aviso sem dono" | B.I. de avisos: tempo até o Visto, nunca visto, reincidência | K6 |
| `reopen` apaga o Visto anterior (`shop/adapters/alert.py:80-84`) | perde-se quem viu da primeira vez | Visto vira evento append-only | K6 |
| Resolução pelo sistema marca `acknowledged=True` sem quem (`backstage/services/alerts.py:315,362,385`) | "Visto" se confunde com "a causa sumiu" | não mexer no Visto ao resolver | K6 |
| Disparo dentro do cooldown só soma `summary.silenced` (`bi/alerts.py:93-98`) | | `BIAlertEvent` com `silenced=True` | K6 |
| O modelo só tem "viu" e "a causa sumiu"; o gesto que resolveu não é registrado (exceto `IncidentAction`) | | campo/evento "resolvido por qual gesto" | K6 |

---

## 3. O que se desconstrói

Pré go-live, sem alias nem redirect:

- `shop.ConversationalDecision` e `shop.ConversationalOutcome`: modelos sem escritor.
- A cópia do pedido em `customer_timeline.TimelineEvent` (o escritor de
  `shop/services/customer.py:449` sai; o modelo fica para CONTACT/NOTE quando houver
  escritor real, ou sai junto se o WP provar que nada o usará).
- O default `"cortesia"` do desconto e o `kind=ADJUST` default do `Move`: default que
  inventa motivo mente para o B.I.
- `OMOTENASHI-FIRST-FULLNESS-PLAN.md` fica como histórico; este plano o substitui.

## 4. Plano de execução

No máximo **três sessões de código ao mesmo tempo**, cada uma num conjunto de arquivos que
não cruza com as outras da mesma onda. Cada WP fecha com a sua linha apagada da dívida
(baseline, `KNOWN_DEBT` ou `debt` do catálogo): é assim que a trava prova o conserto.

### Onda 1 (agora, em paralelo)

| WP | Escopo | Arquivos (sem cruzamento) | Fecha |
|---|---|---|---|
| **WP-OK-O1** (#3910) Recusa honesta | 19 dívidas `exception_text`; 500 JSON + alerta no `api_errors`; geocoding pt-BR; mensagens do Payman, Cashman e tradução do `CatalogError` | `shopman/backstage/api/*`, `shopman/shop/api_errors.py`, `shop/services/geocoding.py`, `packages/payman` (mensagens), `packages/cashman/services/shifts.py`, `backstage/services/catalog.py` | baseline `refusal_has_detail` só com exceções de máquina |
| **WP-OK-O2** (#3911) Aviso com saída e fluxo sem beco | tipo `action`/`noAction`; volta do aviso fechado; `OperatorScreenState` com saída obrigatória; triagem dos 112 avisos, 4 `:alerts`, 6 caminhos escritos, 19 vazios; `ownErrorMessage` + os 13 `e.message`; guardrails `screenStateExit`, `rawErrorMessage`, `writtenPath`, teto de toasts | `surfaces/operator-kit/**`, `surfaces/*-nuxt/app/**` (operador) | `KNOWN_DEBT` de `alertHasAction` vazio |
| **WP-OK-K4** (#3912) História das regras | `HistoricalRecords` nas 15 regras; `history_change_reason` obrigatório no Admin e no cockpit; `reset_usage` com `LogEntry` | `shopman/shop/models/*`, `backstage/models/bi_alerts.py`, models de `guestman`, `offerman`, `buyman`, `stockman` (com a prova escrita: o Core não tem história; `simple_history` já é precedente no Offerman), `shop/admin/promotion.py`, `backstage/api/marketing.py`, migrações | `K4-historia` fora do catálogo |

### Onda 2 (depois do merge da onda 1)

| WP | Escopo | Fecha |
|---|---|---|
| **WP-OK-K1** (#3913) Envelope de fato (ADR-045) | `OperationalContext` em `packages/utils` (value object, sem modelo); adoção no escritor único de `OrderEvent`, `Move`, `WorkOrderEvent`, `Entry` (já tem), `Directive`; vocabulário de `actor_ref`; `Fulfillment` por evento; ator em `ShelfOutage`, `KDSTicket`, custódia de maquininha, `PaymentTransaction` (via `OrderEvent`), `AiInvocation`, `PaidApiCall` | `K1-ator` fora do catálogo; teste novo: fato do catálogo sem `OperationalContext` no escritor reprova |
| **WP-OK-K5K6** (#3914) Fato com leitor e ciclo do aviso | leitores do §2 K5; desconstrução do §3; `readers` declarados para auditoria; B.I. de avisos; Visto append-only; `BIAlertEvent` silenciado; série de leituras do alarme; `_ALERT_HOMES` completo + teste de catálogo de avisos | `K5-leitor` fora do catálogo; teste do catálogo de avisos |
| **WP-OK-O3** (#3915) Loja e Concierge sem beco | `reorder` no Pix vencido; uma chave por gesto nas ações do pedido; "Avise-me" na Concierge (dentro da lei dela, [Constituição §2b](../constitution.md#2b-concierge-o-que-vale-sempre)); turno do checklist do PDV vindo do caixa | testes por fluxo |

### Onda 3 (depois da onda 2; D1 e D2 respondidas em 02/12)

| WP | Escopo | Fecha |
|---|---|---|
| **WP-OK-K3a** (#3916) Motivo fechado em todo "não" do operador | listas fechadas (padrão `cancel_reasons.py`) para ajuste de estoque, saída de caixa, pagamento, produção, venda fechada, devolução, desconto, consentimento, pontos, fiscal, reserva vencida; `OperatorReasonDialog` em todo gesto; trava: o catálogo ganha `reason_field` com `choices` exigido nos fatos de recusa | dívida `K3` (nova no catálogo) zerada |
| **WP-OK-K3b** (#3917) Procura não atendida | o fato único do §2 K3b no orquestrador, escrito pelos 11 "nãos" (conforme D1 e D2, §5), lido pelo B.I. de Sobra e falta | o B.I. mostra a procura perdida por motivo |
| **WP-OK-K2** (#3918) Nada se perde | 12 engolimentos; contribs do Core; ledger de fidelidade no merge; consentimento no merge; guarda de runtime dos eventos; `Directive.last_error` acumulado; inventário do silêncio regenerado | `make test-silent-swallow all=1` sem sítio mudo sem marcador |

**Por que essa ordem:** a onda 1 é a que o operador e o cliente sentem amanhã (O1, O2) e a
que impede a perda de história a partir de hoje (K4: cada dia sem história é calibração
perdida). K1 vem antes de K3 porque o motivo estruturado mora no mesmo escritor único que o
envelope toca (`movements.py`, `ledger.py`, `execution.py`): fazer junto é conflito, fazer
em série é um PR cada.

## 5. Decisões do dono

Respondidas pelo dono em 02/12/2026, pela coordenação. Ambas viram escopo do WP-OK-K3b (#3917).

- **D1. Procura que não virou venda: o que a casa guarda?** Opção 1, **sem prazo de
  descarte.** Palavras do dono: "Mais dados, melhor BI! Omotenashi não deveria prejudicar o
  Kaizen e vice-versa".
  - **O fato fica para sempre.** Ele guarda o motivo, o produto, o canal, a hora e o termo
    da busca sem resultado.
  - **O vínculo com o cliente identificado** fica enquanto a conta existir. Quando o
    cliente pede a exclusão, só o vínculo se apaga; o fato continua, anônimo.
  - **Por que fecha com a lei.** Dado anonimizado não é dado pessoal (LGPD, art. 12). A
    lei permite conservá-lo para uso exclusivo do controlador (art. 16, IV). A LGPD não
    fixa prazo máximo: o tratamento termina quando a finalidade se cumpre (art. 15, I), e a
    finalidade aqui é contínua.
  - **O que o WP inclui por causa disso:**
    1. Um passo em `anonymize_customer` (`shop/services/account.py`) que desliga o cliente
       do fato, no molde do `_anonymize_order_trail`.
    2. A finalidade nova em `/privacidade` (`storefront-nuxt/app/pages/privacidade.vue`,
       seção "Para que usa"), com a base legal do legítimo interesse (art. 7º, IX, e
       art. 10). Hoje a página não tem essa finalidade.
    3. O termo buscado entra sem dado pessoal: o mesmo filtro da cópia anonimizada da
       Concierge (`storefront/concierge/corpus.py`).
- **D2. Quando o cliente cancela um pedido, a loja pergunta por quê?** Opção 1, "sempre com
  muita elegância".
  - Um toque opcional, com 4 motivos fechados.
  - "Pular" sempre à vista, sem culpa e sem insistência.
  - Copy pela régua de [omotenashi-copy.md](../reference/omotenashi-copy.md).
  - O motivo escolhido vira o fato do K3b. O `customer_requested` (`shop/services/customer_orders.py:671`) ganha o porquê.

## 6. O que este plano não faz

- Não reescreve a copy palavra a palavra: isso é de
  [omotenashi-copy.md](../reference/omotenashi-copy.md) e das revisões de excelência.
- Não define diretrizes, metas nem a Constituição da casa: isso é do plano das diretrizes do
  B.I. (PRs #3899 a #3906), que consome os fatos que este plano garante.
