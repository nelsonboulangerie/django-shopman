# Glossário — Django Shopman

Termos de domínio usados no código e na documentação.

---

## Offerman (Catálogo)

| Termo | Definição |
|-------|-----------|
| **Product** | Produto vendável. Identificado por `sku` (único). Tem `base_price_q`, `unit`, `shelf_life_days`, flags `is_published`/`is_sellable`. |
| **Collection** | Agrupamento de produtos (ex: "Pães Artesanais", "Bebidas"). Pode ser hierárquico (parent FK) ou temporal (`valid_from`/`valid_until`). |
| **CollectionItem** | Associação produto ↔ coleção, com `sort_order`. |
| **Listing** | Tabela de preços por canal (ex: `balcao`, `ifood`, `web`). Tem `priority` e `is_active`. |
| **ListingItem** | Produto numa listing com `price_q` específico e flags de publicação/comercialização. |
| **ProductComponent** | Composição de bundles — relaciona produto pai com componentes e quantidades. |
| **Ocultar / Exibir** | Par canônico da copy de operador para visibilidade no catálogo (`is_published`). Estado: "Oculto". Nunca "despublicar"/"publicar" em tela. |
| **Pausar / Ativar** | Par canônico da copy de operador para estado ativo/pausado (`is_sellable`, listing/canal ativo). Estados: "Pausado"/"Ativo". |

## Stockman (Estoque)

| Termo | Definição |
|-------|-----------|
| **Quant** | Cache de quantidade num ponto espaço-tempo. WHERE = `position`, WHEN = `target_date`. Se `target_date` é null ou passado, é estoque físico; se futuro, é planejado. |
| **Move** | Registro imutável de movimentação. `delta` positivo = entrada, negativo = saída. Único model que altera quantidade atomicamente. |
| **Hold** | Reserva temporária de quantidade. Ciclo: PENDING → CONFIRMED → FULFILLED ou RELEASED. Tem TTL de expiração. Dois tipos: `reservation` (pedido reservou estoque) e `demand` (demanda planejada). |
| **Position** | Onde o estoque existe. Tipos: PHYSICAL (depósito, vitrine), VIRTUAL (em trânsito), PROCESS (área de produção). Flag `is_saleable` indica se é posição de venda. |
| **PositionKind** | Enum: `PHYSICAL`, `VIRTUAL`, `PROCESS`. |
| **Batch** | Lote de RASTREABILIDADE do estoque: `ref`, validade e fornecedor (`verbose_name="Referência do Lote"`). Segue o produto depois de pronto. Não confundir com o **Lote** da Produção (WorkOrder), que é o trabalho que o produziu — quando uma frase precisa dos dois, reescreva-a para falar de *rastreabilidade*, em vez de dizer "lote" duas vezes. |

## Orderman (Pedidos)

| Termo | Definição |
|-------|-----------|
| **Session** | Carrinho de compras em construção. Transiente — vive enquanto o cliente edita. Passa por modifiers e validators antes de commitar em Order. |
| **Order** | Pedido selado e imutável. Status: `new` → `accepted` → `preparing` → `ready` → `dispatched` → `delivered` → `completed` (ou `cancelled`/`returned`). `accepted` era `confirmed` até o rename de 2026-08-01 (`3b973a98`). |
| **OrderItem** | Linha do pedido com `qty`, `unit_price_q` (centavos), snapshot do SessionItem. |
| **OrderEvent** | Log de auditoria de mudanças de status (who, when, from/to status, reason, metadata). |
| **Channel** | Canal de venda de onde o pedido origina (PDV, e-commerce, iFood, WhatsApp). Tem `ref`, `pricing_policy`, `edit_policy`, `config` dict. |
| **Fulfillment** | Registro de envio/entrega de um pedido. Status: `PENDING` → `IN_PROGRESS` → `SHIPPED` → `DELIVERED` (ou `CANCELLED`). Tem `tracking_code`, `carrier`. |
| **Directive** | Tarefa assíncrona at-least-once. Tem `topic`, `payload`, `attempts`, status: `queued` → `running` → `done`/`failed`. Substitui Celery. |

## Craftsman (Produção)

| Termo | Definição |
|-------|-----------|
| **Recipe** | Ficha técnica / BOM (Bill of Materials). `ref` único (slug), `output_ref` (string-agnostic), `batch_size` como rendimento base. `is_active` = vigente × arquivada (uma vigente por SKU). |
| **Modo de produção** | `Recipe.production_mode`: **Em lote** (`batch`, fabricado para estoque: planejado, sai por ordem de produção, que baixa os insumos) ou **Na hora** (`made_to_order`, fabricado sob pedido: nunca planejado, vai à estação de Preparo do KDS e a venda baixa os insumos, ADR-040). Revenda = SKU sem ficha vigente. É a única fonte da pergunta "é produzido em lote?": o produto não tem campo próprio (o antigo `Product.is_batch_produced` saiu em `offerman.0006`). |
| **RecipeItem** | Ingrediente na receita. Usa coeficiente francês para escalar quantidades proporcionalmente ao rendimento base. |
| **WorkOrder** | Ordem de produção. Liga uma receita às quantidades `planned`, `started` e `finished`, com status canônico `planned` → `started` → `finished` (ou `void`). Na tela, desde 03/10/2026 (parecer do dono): status **Planejada · Aberta · Fechada · Cancelada**, rótulos com fonte única nos choices de `WorkOrder.Status`. |
| **Produção** × **Cozinha** | Dois lugares (dono, 21/12/2026: *"Produção é produção! Produção aqui faz os pães, essencialmente. Cozinha é preparo/lanches/kds"*). **Produção** faz os pães e o que vai à vitrine em lote (Craftsman, `production-nuxt`, lote, fornada, plano, ficha). **Cozinha** é o preparo na hora: o KDS (`kds-nuxt`), as estações, o "Enviar à cozinha", o "Pronto" e o Painel de retirada. Quem opera a Produção é "a Produção" ou "quem produz", nunca "a Cozinha". Regra e travas em `suite-vocabulary.md` §1. |
| **Produção** (a etapa) | O evento `started` e a aba `/` da Produção: o ponto sem volta do lote, onde o lote é **aberto** e se declara o **previsto**. "Produção do lote" quando a frase sai do app (Central, alertas, B.I.). A palavra antiga (o substantivo de "abrir") não volta ao app: colidia com o caixa, e a trava a recusa (`production-nuxt/tests/lifecycleVocabulary.test.ts`). |
| **Finalização** | O evento `finished` e a aba `/close` da Produção: o lote fica pronto classificado (ADR-017 §9), é **fechado** e grava o **realizado**. "Finalização do lote" fora do app. O substantivo de "fechar" fica com o caixa e o dia, não com o lote. Não é "QC": a sigla não aparece na tela (`production-nuxt/tests/copyAbbreviations.test.ts`). |
| **Qualidade** | A aba `/quality` da Produção: a revisão do gestor sobre o lote já fechado (`quality_reviewed` / `quality_corrected`). Não classifica; a classificação é da Finalização. |
| **planejado · previsto · realizado** | As três quantidades do lote: `quantity` · `started_qty` · `finished`. Quando o lote fecha sem abertura explícita (`implicit` no evento), o previsto é **assumido** igual ao planejado, e o relatório diz isso. |
| **perda · aproveitamento** | Os indicadores do lote: perda = previsto − realizado; aproveitamento = realizado ÷ previsto (`yield_rate`). A perda se abre em duas partes, visíveis e somadas em toda tela (dono, 24/11): a **perda declarada** (as linhas de Perda da Finalização, com o defeito) e o **rendeu menos** (a causa gravada em `context.yield_deviation` do evento de fechamento); diferença sem registro aparece como *Sem causa registrada*. **Rendeu mais** aparece com a causa e nunca abate perda. Cada parte diz quem fechou e a hora; nada de soma em dinheiro. "Rendimento" fica reservado à ficha técnica (`batch_size`, `yield_quantity`) e à massa (`yield_margin`). |
| **Lote** | O nome DE TELA da WorkOrder, desde 22/09/2026 — *"lote, genérico mesmo"* (decisão do dono). Substitui "fornada" nas superfícies de operador, porque *fornada* só serve para o que vai ao forno e a casa produz coisa que não vai. O identificador no código continua `WorkOrder`/`batch`. Trava: `surfaces/operator-kit/tests/guardrails.vocabulary.test.ts`. |
| **Fornada** | O evento do forno. Pela [ADR-017](../decisions/adr-017-quality-as-production-outcome.md) uma fornada PRODUZ um lote — mesmo objeto, visto de dois lados. Segue sendo a palavra certa em prosa sobre o forno (enfornar, retirar, timer do forno) e na voz da LOJA, que continua dizendo "fornada" ao cliente. O que ela não é mais: o rótulo do botão do operador. |

## Guestman (Clientes)

| Termo | Definição |
|-------|-----------|
| **Customer** | Cliente com `ref`, nome, tipo (`individual`/`business`), grupo, telefone. |
| **PriceTier** | O grupo de clientes (varejo, atacado, staff), "Grupo" em toda tela desde 20/10/2026: escolhe a tabela de preço (`listing_ref`) e serve de segmento para promoção. UMA por cliente, e ela precifica. Chamava-se `CustomerGroup`, nome que escondia o efeito no preço. Não confundir com o tier de FIDELIDADE (`LoyaltyAccount.tier`, bronze/ouro). |
| **CustomerTag** (etiqueta) | Rótulo livre que o operador cria na ficha do cliente ("corredores", "sem glúten"). MUITAS por cliente, sem efeito em preço, e o único público que quem atende monta sozinho. Namespace PRÓPRIO, nunca o `taggit.Tag` global de `Product.keywords`. |
| **ContactPoint** | Ponto de contato do cliente (WhatsApp, email, etc.). `type` + `value_normalized`. |
| **CustomerAddress** | Endereço de entrega com label, componentes estruturados, flag `is_default`. |

## Doorman (Autenticação)

| Termo | Definição |
|-------|-----------|
| **AccessLink** | Token para criar sessão web a partir de chat ou email. Audience-scoped, single-use, TTL curto (5min). Fluxo: Manychat → backend → customer → exchange. |
| **VerificationCode** | Código OTP de 6 dígitos para verificação. Hash HMAC, entrega via SMS/WhatsApp, TTL configurável. |
| **Dispositivo** | O objeto que o operador segura (tablet, celular, PC, terminal). A palavra da casa em toda superfície de operador, no Admin e no Core, em qualquer canal — string, template, comentário, docstring (ampliação do dono, 18/09/2026) — nunca "aparelho". A **maquininha** de cartão é outra coisa e tem nome próprio: onde o objeto é ela, a palavra é *maquininha*. O **Storefront fica de fora por decisão**: a loja diz "aparelho" ao cliente, com autorização do dono. Travas: `test_vocabulario_de_tela.py` (Python) e `guardrails.vocabulary.test.ts` (superfícies de operador). |
| **TrustedDevice** | Registro de confiança de dispositivo (fingerprint, IP, user agent, `last_used`, `expires_at`). |
| **CustomerUser** | Mapeia Django User ↔ Customer (1:1). Desacopla autenticação de gestão de clientes. |

## Payman (Pagamentos)

| Termo | Definição |
|-------|-----------|
| **PaymentIntent** | Intenção de pagamento. Lifecycle: `pending` → `authorized` → `captured` (ou `failed`/`cancelled`). Tem `ref`, `order_ref`, `amount_q`, `gateway`. |
| **PaymentTransaction** | Registro imutável de transação (captura, reembolso). Ligado a um Intent. |
| **PaymentError** | Exceção base do payments core. Codes: `INTENT_NOT_FOUND`, `INVALID_TRANSITION`, `ALREADY_CAPTURED`, `AMOUNT_EXCEEDS_CAPTURED`, etc. |

## Cashman (Caixa)

| Termo | Definição |
|-------|-----------|
| **Terminal** | O dispositivo do PDV (`ref`, canal, hardware em `metadata`). Não guarda dinheiro. `Terminal.default()` = `pdv-main`. |
| **Shift** (turno) | A custódia: operador × terminal, de `opened_at` a `closed_at`. **Sem coluna de dinheiro**: esperado, contado e diferença são provados pelo livro. Um aberto por operador e um por terminal. |
| **Entry** (lançamento) | Uma linha do livro-caixa do turno, append-only. `kind` diz o que foi; `amount_q` é o **efeito no saldo**, assinado (zero quando não mexe em dinheiro); `parent` aponta o que responde/corrige; `approved_by` é a segunda assinatura. O sinal mora no tipo (CheckConstraint). |
| **livro-caixa** | `Σ Entry.amount_q` do turno. "Quanto era para ter" é a soma; "o que aconteceu, em ordem" é a lista (`services.timeline`). |
| **fechamento cego** | O operador conta sem ver o esperado; `close_shift` grava `count = contado − esperado`. A diferença é essa linha (ADR-011 §4, mantido pela ADR-022). |
| **sangria / suprimento** | `cash_out` (< 0, exige `approved_by` e motivo) / `cash_in` (> 0). |
| **cancelar não é devolver** | O cancel de venda em dinheiro deixa uma pendência derivada; `refund` (< 0) só nasce quando alguém devolve as notas pela gaveta, com PIN (`payment.refund_cash`). |
| **troco da entrega** | `courier_out` (< 0, no despacho) / `courier_in` (≥ 0, no acerto): custódia temporária do entregador, não pagamento. |
| **CashError** | Exceção do pacote. Codes: `INVALID_KIND`, `INVALID_AMOUNT`, `PARENT_REQUIRED`, `PARENT_MISMATCH`, `APPROVAL_REQUIRED`, `SHIFT_NOT_OPEN`, `SHIFT_NOT_CLOSED`, `SHIFT_ALREADY_OPEN`. |

## Orquestrador

| Termo | Definição |
|-------|-----------|
| **Shop** | Model singleton em `shop/` com identidade, localização, branding e defaults de negócio do estabelecimento. Cascata: canal ← Shop ← hardcoded. |
| **ChannelConfig** | Dataclass com 8 aspectos de configuração de canal (confirmation, payment, fulfillment, stock, notifications, pricing, editing, rules). Cascata via `for_channel()`. |
| **inventory** | Módulo orquestrador de estoque (`channels.handlers.stock`). Conecta stocking core com o fluxo do pedido via backends. |
| **identification** | Módulo orquestrador de identidade do cliente (`channels.handlers.customer`). Conecta customers core com o fluxo do pedido. |
| **confirmation** | Módulo orquestrador que lida com confirmação otimista de pedidos. Auto-confirma se operador não cancela dentro do prazo. |

## Convenções

| Termo | Definição |
|-------|-----------|
| **`_q` suffix** | Indica valor monetário em centavos (inteiro). Ex: `price_q = 1500` = R$ 15,00. Ver ADR-002. |
| **`ref`** | Identificador textual de entidade. Nunca `code` (exceção: `Product.sku`). Ver ADR-004. |
| **Confirmação otimista** | Pedido é auto-confirmado se operador não cancelar dentro do prazo configurado. |
| **Coeficiente francês** | Método de escalar ingredientes proporcionalmente ao batch size na produção. |
| **Tela do cliente** | O segundo monitor do balcão do PDV (`/display`), virado para quem está pagando. Nome mantido. |
| **Painel de retirada** | O painel público da Cozinha (`/pickup`), que mostra os pedidos em preparo e prontos para retirar. Chamava-se "Tela do cliente" até 22/09/2026 — dois objetos com o mesmo nome; este passou a se chamar pelo que faz. A URL segue em inglês e não mudou. |
