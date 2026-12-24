# Operações

Guia curto para operadores / ops de produção. Cresce conforme amadurecemos
deploy, observabilidade e incident response.

## Health checks

Três endpoints, sem auth, sem CSRF, JSON puro (`ok`/`fail`/`skipped`, motivo só
no log protegido) e com limitador por processo. Código em
`shopman/shop/views/health.py`.

| Rota | Pergunta | Quem usa |
|---|---|---|
| `GET /health/live/` | o processo atende? (zero banco) | `liveness_health_check` da plataforma: falhou, a instância reinicia |
| `GET /health/database/` | ESTE processo alcança o banco? (um `SELECT 1` pelo pool) | `health_check` (readiness) dos dois services Django: falhou, a borda para de mandar tráfego para a instância |
| `GET /health/ready/` | banco, cache, migrations e fila (workers vivos, nada parado) | Alpha Smoke e diagnóstico; nunca sonda de plataforma (#780) |

`/health/` e `/ready/` são aliases de compatibilidade de `live` e `ready`.

Por que a readiness da plataforma não é o `/health/ready/`: a fila e as
migrations não são motivo para tirar o Admin do ar. Um `directive-worker`
parado deixaria o balcão inteiro em 503 sem curar nada. Motivo, custo e o que
muda com duas instâncias: [web-operator-resiliencia.md](../runbooks/web-operator-resiliencia.md).

### Snippet uptime monitor

```bash
curl -fsS https://admin.boulangerie.com.br/health/live/ || alerta
```

### Cache em dev e produção

`LocMemCache` não é production-grade (per-process, some a cada restart), então
o check de cache retorna `skipped` em fallback local — não é um sinal negativo
nesse modo. Em staging/producao, `REDIS_URL` é obrigatório: o check faz
roundtrip `set`/`get` e falha se o Redis estiver inacessível.

Redis é usado para cache compartilhado, `django-ratelimit`, caches operacionais
curtos e fanout SSE multi-worker. Ver o contrato em
[`docs/reference/runtime-dependencies.md`](../reference/runtime-dependencies.md).

### Observabilidade

Sucessos **não** geram log (evita poluição em ambientes com probes de alta
frequência). Falhas emitem `WARNING` em `shopman.shop.views.health` com a lista
de checks críticos que falharam.

## Logs estruturados

Em produção, `SHOPMAN_JSON_LOGS=true` por padrão quando `DJANGO_DEBUG=false`.
Cada linha vai para stdout como JSON compacto, com `timestamp`, `level`,
`logger`, `message` e campos extras como `event`, `order_ref`, `intent_ref`,
`gateway` e `provider`.

### Access log

O access log do daphne fica em `--access-log=/dev/null`: ele grava o caminho
cru com query string (o `?token=` do webhook da Efí) e o IP do cliente. No lugar
dele, com `SHOPMAN_ACCESS_LOG=true` no componente, o `AccessLogMiddleware`
escreve uma linha por request no logger `shopman.access`:

```
access GET /api/v1/backstage/orders/<str:ref>/ 200 41ms
```

Só método, o PADRÃO da rota (nunca o caminho pedido), status e duração; `5xx`
sai como `WARNING`. Sem IP, usuário, query string ou corpo. Sonda da plataforma
que responde 2xx não é registrada; a que falha é. Para achar os 5xx no log:
`doctl apps logs <app> web-operator --type run | grep '"http_status":5'`.

Para voltar ao formato humano em um ambiente específico:

```env
SHOPMAN_JSON_LOGS=false
```

Eventos operacionais críticos usam nomes estáveis:

- `payment.reconciled`
- `payment_reconciliation.failed`
- `webhook.failed`
- `operator_alert.created`
- `operator_alert.debounced`

## Server-Timing das leituras do storefront

As leituras do storefront (cardápio, `catalog/`, Continuum, home, shell, site,
legal, sacola, checkout, produto, acompanhamento, Conta) devolvem o header
`Server-Timing` num formato só, para comparar uma rota com a outra. Lê-se de fora,
sem credencial:

```bash
curl -s -o /dev/null -D- https://<loja>/api/v1/storefront/shell/ | grep -i server-timing
```

```
projection;dur=12.40, availability;dur=0.00, personalization;dur=0.00, shadow;dur=0.00, db;dur=6.10,
connect;dur=3.20;desc="1", cache;dur=0.90;desc="2", gc;dur=0.00;desc="0"
```

| estágio | o que é |
|---|---|
| `projection` | a view inteira (os demais ficam dentro dela) |
| `availability` / `personalization` / `shadow` | trechos do cardápio, quando a view passa por eles |
| `db` | soma do SQL do request (wrapper de execução do Django); **não** inclui abrir a conexão |
| `connect` | abertura de conexão de banco dentro do request, com os handlers de `connection_created`; `desc` = conexões abertas |
| `cache` | tempo e número de chamadas ao cache (`RedisCache` em produção: cada chamada é uma ida e volta ao Redis, e a primeira do request inclui conectar); `desc` = chamadas |
| `gc` | coleta de lixo disparada durante o request (pausa o processo inteiro); `desc` = coletas |

`connect`, `cache` e `gc` são o **custo fixo** do request: não dependem do que a
rota faz e somem da conta quando só se olha `db`. `connect;desc="1"` em toda
resposta quer dizer que cada request abre conexão nova com o Postgres; `desc` alto
em `cache` aponta leitura repetida da mesma chave; `gc` alto e esporádico é coleta
completa (geração 2). Os estágios não se somam de forma exata entre si (uma coleta
pode cair no meio de uma consulta), mas todos cabem em `projection`. Pelo host da
loja o BFF acrescenta `bff;dur=` (e `seed;dur=` quando semeia token e sessão antes da primeira escrita).

O log `storefront_catalog_observation` (cardápio e Continuum) traz os mesmos
números em campos: `connect_ms`/`connect_count`, `cache_ms`/`cache_calls`,
`gc_ms`/`gc_count`. Implementação: `shopman/shop/observability.py`.

As idas do PDV que o operador espera carimbam o mesmo header: a leitura do
terminal (`GET pos/`), abrir e salvar a comanda (`tabs/<ref>/open/`,
`tabs/save/`, inclusive com `?review=1`, que é o total do Pagamento), a revisão
(`sale/review/`) e o fechamento (`sale/close/`). O BFF dos apps de operador
repassa o `server-timing`, então ele aparece no DevTools do `pdv.` (aba Rede,
"Timing") sem credencial extra: é a forma de saber, no ar, quanto de uma espera
é servidor e quanto é rede.

## Alertas operacionais

Falhas que exigem ação humana criam `OperatorAlert` com debounce local:

- `webhook_failed`: webhook autenticado entrou, mas o processamento falhou.
- `payment_reconciliation_failed`: divergência de gateway/Payman ou falha ao
  aplicar reconciliação.

Esses alertas aparecem no Backstage junto dos alertas de estoque, produção e
pagamento já existentes. Replays ou erros de assinatura/token não criam alerta
por padrão para evitar spam; continuam aparecendo em log.

## Reconciliação financeira diária

Use após o fechamento do dia para cruzar pedido, `PaymentIntent`,
`PaymentTransaction`, livro-caixa (`cashman.Entry`) e `DayClosing`:

```bash
make reconcile-financial-day date=YYYY-MM-DD dry_run=1
make reconcile-financial-day date=YYYY-MM-DD require_closing=1
```

O comando grava o resumo em `DayClosing.data["financial_reconciliation"]` e as
divergências em `DayClosing.data["financial_reconciliation_errors"]`. Em
divergência `error` ou `critical`, cria `OperatorAlert` do tipo
`payment_reconciliation_failed`.

O `maintenance_worker` reroda "ontem" a cada ciclo. O alerta é um por dia
conciliado (`financial-day:<data>`): diz os pedidos que não batem e o gesto que
resolve, e leva o código e os números no detalhe técnico. A cada ciclo o comando
refaz os dias com alerta aberto: fecha o que passou a bater e atualiza o texto dos
outros. Só registra ERROR (evento no Sentry) no ciclo que ABRE o alerta ou que acha
nele um pedido novo: nem ciclo, nem restart, nem deploy repetem o aviso. Resolver o
alerta de ontem com a divergência ainda presente abre alerta novo, e ele avisa de novo.

`operator_alert.created` é sempre WARNING (rastro). Quem avisa o humano é o
alerta: na tela sempre, e o crítico também por e-mail ao `SHOPMAN_ALERT_EMAIL`
(`critical_alerts`). Alerta crítico sem esse destinatário registra ERROR.

Dinheiro em espécie deixou de ser invisível: o check `cash_ledger_mismatch`
exige que o que o Payman capturou (− estornou) em `cash` no dia seja o que
entrou (− saiu) na gaveta segundo o livro-caixa (`sale`, `cod_settled`,
`refund`). A divergência traz os dois totais, a diferença e os pedidos que
não batem. Um estorno de dinheiro feito fora do PDV (cancel pelo gestor,
devolução parcial) estorna no Payman sem linha `refund` na gaveta e aparece
aqui: é o sinal para registrar a saída do dinheiro no caixa.

O escopo atual valida o contrato interno. Snapshot real de gateway depende de
credenciais sandbox/staging e permanece no plano de smoke dos provedores.

## Smoke de gateways

Use antes de release e depois de mexer em webhooks/pagamentos:

```bash
make smoke-gateways
make smoke-gateways json=1
make smoke-gateways-sandbox
```

`make smoke-gateways` roda fixtures locais com rollback e exercita os caminhos
canônicos de EFI PIX, Stripe e iFood: replay, idempotência, pagamento atrasado,
refund cumulativo fora de ordem e pedido externo duplicado. A saída também mostra
se a validação real de sandbox/staging está `ready` ou `blocked_by_credentials`.

`make smoke-gateways-sandbox` é propositalmente estrito: sem credenciais reais de
sandbox/staging, falha com `blocked_by_credentials`. Não use o smoke local como
prova de que o provedor externo foi validado.

## Prontidão de piloto/release

Use quando quiser uma resposta única antes de avançar para piloto ou release:

```bash
make release-readiness
make release-readiness json=1
make alpha-readiness preprod_url=https://staging.example.com
make production-readiness manual_qa=docs/reports/manual-qa.md preprod_url=https://staging.example.com
make release-readiness-strict manual_qa=docs/reports/manual-qa.md preprod_url=https://staging.example.com
```

`make release-readiness` consolida checks locais (`django check`, migrations,
seed Omotenashi e smoke local de gateways) e separa bloqueios externos reais:
credenciais sandbox/staging, evidência manual/física e pre-prod. O modo padrão
retorna sucesso se o local está coerente e reporta `passed_with_external_blockers`.
`make alpha-readiness` é o gate de staging técnico para testadores convidados:
aceita Pix/card mockados quando declarados, mas ainda cobra URL de staging e as
integrações externas que precisam ser exercitadas. `make production-readiness`
é o gate de go-live real: qualquer bloqueio externo falha e switches de teste
como OTP debug, autopilot e captura simulada precisam estar desligados.

## QA manual Omotenashi

Use antes de release com mudança visual, fluxo de pedido, pagamento, KDS, POS ou
Backstage:

```bash
make seed
make omotenashi-qa strict=1
make omotenashi-qa json=1
make run
make omotenashi-browser-qa strict=1
make omotenashi-browser-ci
```

`make omotenashi-qa` garante que a rodada manual parte do mesmo seed e aponta
URLs/evidências para mobile, tablet/KDS e desktop gerente.
`make omotenashi-browser-qa` navega essa matriz em Chrome headless, gera
screenshots em `/tmp/shopman-omotenashi-qa-screens` e relatório JSON em
`/tmp/shopman-omotenashi-qa-browser.json`. Ele não substitui dispositivo físico
nem julgamento visual humano antes de release real. `make omotenashi-browser-ci`
é o gate local/CI: compila CSS, aplica migrations, recria seed, sobe servidor
temporário e executa a QA browser em modo estrito. O roteiro fica em
[`docs/guides/omotenashi-qa.md`](omotenashi-qa.md).

### Segurança

- Endpoints não expõem stacktrace, config, nem dados de negócio — apenas o
  nome da classe da exceção (`OperationalError`, `ConnectionRefusedError`).
- Não retornam sessão, token, ou cookie.
- Públicos por design (probes não autenticam).
