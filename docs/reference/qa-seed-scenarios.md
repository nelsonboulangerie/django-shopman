# QA seed scenarios — perfil `qa` do `seed`

> Origem: [SEED-DATA-QUALITY-PLAN](../plans/completed/SEED-DATA-QUALITY-PLAN.md) (Fases 1, 2, 3, 5).
> Este doc é o contrato que testes e QA ancoram. Refs previsíveis, datas relativas.

## Como rodar

```bash
# Perfil determinístico com cenários nomeados garantidos:
.venv/bin/python manage.py seed --flush --profile qa

# Perfil realista/aleatório de 35 dias (padrão, inalterado):
.venv/bin/python manage.py seed --flush            # == --profile demo
```

Os dois perfis compartilham **byte-a-byte** a base estática (catálogo, canais,
posições, receitas, operadores, grupos, estoque, promotions, templates, rule
configs, omotenashi copy, KDS, checklists). Só os dados **dinâmicos** divergem —
pedidos, produção operacional, comandas, caixa, alertas.

### Determinismo e idempotência

- No início do perfil `qa`, o RNG é semeado com constante fixa (`random.seed(...)`),
  então a matriz de produção da base sai idêntica a cada run.
- Os cenários nomeados usam **refs literais** (`QA-*`) — `secrets.*` (usado por
  `generate_order_ref`) não é semeável, por isso não dependemos dele.
- `seed --flush --profile qa` rodado 2× produz o **mesmo conjunto** de refs de
  `Order`, códigos de `WorkOrder`, `CashShift` e `POSTab`. O `--flush` agora
  também zera a sequência de código do craftsman (`crafting_code_sequence`), então
  os códigos `WO-YYYY-NNNNN` recomeçam do 00001 a cada reseed.
- **Todas as datas são relativas a `timezone.localdate()`/`timezone.now()`** — nunca
  literais de calendário. Os cenários não envelhecem.

## Cenários — Pedidos

| Ref | Canal | Status | Pagamento | Data / dado-chave | Âncora do QA |
|-----|-------|--------|-----------|-------------------|--------------|
| `QA-PREORDER-01` | web | `new` | dinheiro na entrega | `is_preorder=True`, `delivery_date=localdate()+1`, slot `manha` | Encomenda nova aguardando confirmação |
| `QA-PREORDER-02` | web | `accepted` | dinheiro na entrega | idem (encomenda amanhã) | Encomenda já confirmada no board |
| `QA-PAID-READY-01` | web | `ready` | PIX **captured** | pickup | Cancelamento tardio / estorno de pedido pago pronto |
| `QA-PAID-READY-02` | web | `dispatched` | Cartão **captured** | delivery | Pago em rota, cancelamento tardio |
| `QA-RETURNED-01` | web | `returned` | PIX **refunded** (capture + refund txn) | `return_reason` em `data`; alerta `order_returned` | Fluxo de devolução/estorno |
| `QA-PIX-PENDING-01` | web | `accepted` | PIX **pending** (`expires_at` futuro) | pickup | Pago × não-pago no card; timeout de pagamento |
| `QA-IFOOD-01` | ifood | `accepted` | external | `external_ref=IFOOD-QA-0001`, `handle_type=marketplace_order` | Fluxo de cancelamento marketplace |
| `QA-NOTES-01` | web | `preparing` | dinheiro na retirada | `order_notes` do cliente preenchido | Propagação da nota do cliente ao Gestor/KDS |
| `QA-NAMED-ITEMS-01` | pdv | `preparing` | dinheiro na retirada (`collection: on_delivery`) | `OrderItem.name` preenchido explicitamente | Regressão do bug de SKU cru |
| `QADH-<SKU>-<1..4>` | pdv | `completed` | (via `_seed_payments`) | 4 semanas atrás, mesmo dia-da-semana | Histórico de demanda p/ sugestão de produção (`craft.suggest`) |

Nenhum pedido nasce sem forma de pagamento (decisão do dono, 06/11/2026): o seed
se confere no fim (`_assert_every_order_has_payment`) e falha listando o pedido.

Todos os `QA-*` carregam `snapshot={"seed_namespace":"qa","seed_key":<ref>}` para
filtragem. `QADH-*` carrega `snapshot.source="production_demand_history"`.

## Cenários — Produção (WorkOrder)

| Identificador | Estado | `target_date` | Âncora do QA |
|---------------|--------|---------------|--------------|
| `seed:production:today:<date>:<recipe>` | `planned` / `started` / `finished` (matriz mista, 14 receitas) | hoje | WO em **cada** estado disponível hoje |
| `seed:production:today-prep:<date>:<massa>` | `finished` (madrugada, escalonadas) | hoje | **A massa antes do pão** — fecham antes de a primeira fornada de acabado começar, em qualquer hora em que o seed rode |
| `seed:production:qa-stuck:<ontem>:baguete` | `started` (nunca finalizada) | ontem | **Fornada de dia anterior presa** — claramente identificável pelo `source_ref` |
| `seed:production:future-<1..7>:...` | `planned` (+ `Quant.target_date`) | amanhã..+7 | Estoque planejado datado (gate de encomenda do storefront) |
| `seed:production:history-<1..35>:...` | `finished` | hoje-1..hoje-35 | Histórico de BI / pickup slots / perdas |

O estoque de produção (`Quant` com `target_date`, incluindo o lote operacional
`started`) é reconciliado deterministicamente com a soma das WorkOrders ativas.
Assim, os cartões de hoje podem ser realmente concluídos, e um novo seed não
duplica nem deixa excedentes quando quantidade ou estado mudam.

## Cenários — Vitrine (disponibilidade da LOJA / cliente)

Para exercitar os estados de disponibilidade da vitrine do cliente, o perfil `qa`
dirige 4 SKUs reais (o resto fica `available`). Datas relativas; determinístico.

| SKU | Estado na loja | Como | Âncora do QA |
|-----|----------------|------|--------------|
| `FENDU` | **esgotado + "me avise"** | sem estoque pronto, sem plano hoje | `availability=unavailable`, `is_notifiable=true`, não adiciona |
| `MELON` | **últimas unidades** | pronto = 2, % de "acabando" do SKU = 100 (#3376) | `availability=low_stock`, adiciona |
| `TABAT` | **lista de espera / previsto** | sem pronto hoje, produção planejada no próximo dia em que a casa abre | indisponível no menu de hoje, mas com suprimento planejado → orderável ao escolher data futura (encomenda) |
| `MDLN` | **pausado pelo operador** | `is_sellable=False` | publicado (aparece), `is_paused=true`, não adiciona, não notificável |

Âncora do teste: `test_nelson_seed_qa_profile_builds_named_scenarios`
(`shopman/backstage/tests/test_nelson_seed_operational.py`) afirma cada estado via
`build_catalog(channel_ref="web")`. Refs canônicos em
`Command.QA_STOREFRONT_STATES`.

### Os mesmos estados num banco já semeado (`qa_scenarios`)

Chegar nesta tabela custa `seed --flush --profile qa`. O alpha roda o perfil
`demo`, em que **todo produto se vende** (o Pain au Chocolat pela fornada de hoje,
sem vitrine até o lote finalizar, #3404) — então o "Avise-me" não tinha como
aparecer na tela para ser testado à mão. O comando `qa_scenarios` faz o recorte
oposto do reseed: arma o cenário **no banco que já está lá**, um SKU de cada vez.

```bash
python manage.py qa_scenarios                     # relatório (não escreve)
python manage.py qa_scenarios --arm               # arma todos os cenários
python manage.py qa_scenarios --arm sold_out=TRADI # esgota a baguete, e só ela
python manage.py qa_scenarios --restock TRADI     # repõe → dispara o "Avise-me"
python manage.py qa_scenarios --reset             # devolve tudo ao alvo do seed
python manage.py qa_scenarios --reset TRADI       # ... incluindo um SKU pausado à mão
```

O comando e o perfil `qa` armam os estados pela **mesma função**
(`seed.apply_storefront_state`), sobre a mesma tabela de SKUs
(`seed.STOREFRONT_STATES`): o cenário testado à mão é o cenário que a suíte
afirma, não uma imitação dele. Um quinto estado só do comando, `paused_channel`
(`ListingItem.is_sellable=False` na vitrine `web`, SKU `CO`), cobre a pausa de
**superfície** — o produto some do "pode pedir" na loja e segue vendável no
balcão. Detalhes em [commands.md](commands.md#qa_scenarios); âncora de teste em
`shopman/storefront/tests/web/test_qa_scenarios_command.py`.

## Cenários — Caixa e comandas

| Artefato | Estado | Detalhe | Âncora do QA |
|----------|--------|---------|--------------|
| `CashShift` (hoje) | `open` | fundo R$ 200 | Turno de caixa aberto |
| `CashShift` (ontem) | `closed` | `difference_q = -300` (falta R$ 3) + sangria R$ 300 | Conferência de fechamento com **divergência conhecida** |
| `DayClosing` (ontem) | fechado | itens + `production_summary` de ontem | Fechamento do dia |
| `POSTab 00001007` (via `_seed_sessions`) | comanda **aberta com itens** | Croissant + Pain au Chocolat | Comanda POS aberta |
| `POSTab 00002001` | comanda com **item já disparado à cozinha** | `Session seed-qa-postab-00002001` + `KDSTicket` criado via `fire_lines` | Item disparado ao KDS |

## Cenário — Marketing ponta a ponta

O perfil `qa` inclui a coorte `QA-MKT-001`…`QA-MKT-012`, toda sintética,
ativa, com consentimento WhatsApp verificável e etiqueta **QA Marketing E2E**
(`qa-marketing-e2e`). As 12 pessoas existem para atravessar, sem reduzir, o piso
real de 10 elegíveis de uma campanha geral. No perfil local de simulação, a
identidade chega ao ledger apenas como HMAC e o adapter final não faz rede.

O procedimento completo, inclusive flow sintético selado, TOTP, bypass noturno
hermético e diagnóstico read-only, está em
[`marketing-local-simulator.md`](../operations/marketing-local-simulator.md).

## Higiene de reseed (Fase 3)

- **`make seed --flush` (perfil demo) e `seed --flush --profile qa` são o estado
  limpo canônico.** A "poluição" vista no QA exploratório (206 pedidos, tickets
  zumbi) foi **acúmulo de reseeds sem `--flush`**, não bug do seed. Sempre reflush.
- **Sem zumbis no board:** o perfil demo fecha (`completed`) todo pedido de dia
  anterior; só pedidos de hoje ficam em estado ativo. O perfil qa não gera
  histórico ativo — só os cenários nomeados recentes.
- **`SHOPMAN_POS_DISCOUNT_APPROVAL_THRESHOLD_Q = 500`** (R$ 5,00): decisão de
  política do Pablo (2026-07-13, Questão 2 do QA). Desconto manual acima de R$ 5,00
  exige PIN do gerente; override de preço exige sempre. Default no
  `config/settings.py`; a suíte (`settings_test.py`) fixa `0` como baseline
  hermético e exercita o gate via `override_settings`.

## O que é bug de CÓDIGO (não paperover no seed)

O seed **não mascara** os três achados-manchete do QA — são bugs de código com fix
próprio (ver o Princípio-guia do plano). O dado do seed é fiel à operação real:

- Promoção "Semana do Pão" exigindo gerente: a promoção é um cenário **legítimo**.
- Guardrail de insumo em finish de `MASSA-*`: massas serem `PROCESS`/não-estocáveis
  é **design correto**.
