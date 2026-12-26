# Laudo de mudança no Core: dispositivo, correlação e causa em `OrderEvent` e `Directive`

Lido no `main` em 26/12/2026 (DEV-2026-1697). Origem: D-038, item 3 (carimbo dos fatos).

## O que o Core já oferece
- `packages/orderman/shopman/orderman/models/order.py:466`: `OrderEvent.actor`, texto obrigatório.
- `packages/orderman/shopman/orderman/models/order.py:467`: `OrderEvent.payload`, JSON livre por tipo de evento.
- `packages/orderman/shopman/orderman/models/directive.py:35`: `Directive.payload`, JSON por tópico.
- `packages/orderman/shopman/orderman/models/session.py:470`: os eventos da comanda **já gravam o dispositivo**, por
  `packages/utils/shopman/utils/acting_device.py:56`. O evento `created` do pedido aponta a comanda de origem.
- Faltam no pedido e na diretiva: dispositivo, correlação e causa.

## De quem é o dado
Do Orderman. O `OrderEvent` tem um escritor, `emit_event` (`packages/orderman/shopman/orderman/models/order.py:400`). A `Directive` é criada pelo Orderman, pelo Stockman (alertas) e pelo `shop`.

## Todos os chamadores
```console
$ grep -rnE '(OrderEvent|Directive)\.objects\.(create|bulk_create)|model=OrderEvent' packages/*/shopman shopman --include='*.py' | grep -v '/tests/' | cut -d: -f1 | grep -v craftsman/services | sort | uniq -c
1 packages/orderman/shopman/orderman/dispatch.py
   1 packages/orderman/shopman/orderman/models/order.py
   1 packages/orderman/shopman/orderman/services/commit.py
   1 packages/orderman/shopman/orderman/services/modify.py
   1 packages/stockman/shopman/stockman/contrib/alerts/handlers.py
   1 shopman/shop/adapters/payment_mock.py
   3 shopman/shop/directives.py
   1 shopman/shop/handlers/_stock_receivers.py
   2 shopman/shop/handlers/kds_alerts.py
   2 shopman/shop/handlers/production_alerts.py
   1 shopman/shop/handlers/returns.py
   3 shopman/shop/lifecycle.py
   1 shopman/shop/services/card_authorization.py
   1 shopman/shop/services/courier.py
   1 shopman/shop/services/critical_alerts.py
   1 shopman/shop/services/flow_watch.py
   2 shopman/shop/services/loyalty.py
   1 shopman/shop/services/operator_orders.py
   1 shopman/shop/services/reschedule.py
```

## Porta única na implementação
`shopman/shop` já liga receivers a estes modelos num ponto só (`shopman/shop/handlers/_sse_emitters.py:276`). Um `pre_save` na
criação acrescenta ao `payload` um bloco `context`: dispositivo, correlação e causa, lidos do `ContextVar` do pedido
HTTP, como o `ActingDeviceMiddleware` já faz (`shopman/backstage/middleware.py:64`). Dado de contexto mora no JSON, sem
migração (CLAUDE.md §6.2). Provado em 26/12 com um teste descartável: os fatos gravados pelos serviços do próprio
pacote saíram todos com o dispositivo, sem tocar em `packages/`. Correlação e causa usam o mesmo caminho e não foram testadas.
Nenhuma escrita passa por `bulk_create`, então nenhuma escapa do sinal. A causa atravessa a fila porque quem registra os
handlers é o `shop`: ele reabre o contexto do `payload` antes de executar.
Resolve: sim

## Por que é geral
Toda casa com mais de um dispositivo e uma fila de tarefas pergunta de onde saiu o gesto e o que ele causou.

## O melhor argumento contra
A D-038 escreveu "colunas". Coluna é mais fácil de consultar e de indexar. Resposta: hoje ninguém consulta esse dado, e
o que não se recupera é o fato, não o formato. Gravado no JSON desde a abertura, ele vira coluna depois por migração, com
a história inteira. O inverso não existe.

## Conclusão
Não pedir: o `payload` já existe e o `shop` consegue carimbar todos os escritores. O que se perde se ficar para depois da abertura: de que dispositivo saiu cada avanço, cancelamento e devolução, e qual gesto causou cada aviso. A venda do balcão perde menos: a comanda já grava o dispositivo. O carimbo não se refaz depois, porque ninguém mais sabe de que
dispositivo o gesto saiu.
