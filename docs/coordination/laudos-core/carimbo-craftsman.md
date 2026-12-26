# Laudo de mudança no Core: dispositivo, correlação e causa em `WorkOrderEvent`

Lido no `main` em 26/12/2026 (DEV-2026-1697). Origem: D-038, item 3 (carimbo dos fatos).

## O que o Core já oferece
- `packages/craftsman/shopman/craftsman/models/work_order_event.py:139`: `actor`, texto; os 48 eventos dos 14 dias até 26/12
  no alpha têm ator.
- `packages/craftsman/shopman/craftsman/models/work_order_event.py:133`: `payload`, JSON por tipo de evento.
- Faltam: dispositivo, correlação e causa.

## De quem é o dado
Do Craftsman. Só os serviços de planejamento e execução dele criam evento.

## Todos os chamadores
```console
$ grep -rn 'WorkOrderEvent.objects.create' packages/*/shopman shopman --include='*.py' | grep -v '/tests/' | cut -d: -f1 | sort | uniq -c
5 packages/craftsman/shopman/craftsman/services/execution.py
   3 packages/craftsman/shopman/craftsman/services/scheduling.py
```

## Porta única na implementação
`shopman/shop` já liga receivers a estes modelos num ponto só (`shopman/shop/handlers/_sse_emitters.py:276`). Um `pre_save` na
criação acrescenta ao `payload` um bloco `context`: dispositivo, correlação e causa, lidos do `ContextVar` do pedido
HTTP, como o `ActingDeviceMiddleware` já faz (`shopman/backstage/middleware.py:64`). Dado de contexto mora no JSON, sem
migração (CLAUDE.md §6.2). Provado em 26/12 com um teste descartável: os fatos gravados pelos serviços do próprio
pacote saíram todos com o dispositivo, sem tocar em `packages/`. Correlação e causa usam o mesmo caminho e não foram testadas.
Resolve: sim

## Por que é geral
Toda cozinha de produção com mais de um tablet pergunta em qual deles a fornada foi fechada.

## O melhor argumento contra
O esquema do `payload` é documentado por tipo de evento dentro do pacote, e o `shop` escreveria uma chave que o pacote não
conhece. Resposta: o carimbo só acrescenta uma chave, que entra antes em `docs/reference/data-schemas.md`.

## Conclusão
Não pedir: o `payload` já existe e o `shop` carimba os oito pontos de escrita. O que se perde se ficar para depois da abertura: em que dispositivo cada fornada foi iniciada e fechada. A pessoa e a hora já ficam. O carimbo não se refaz depois, porque ninguém mais sabe de que
dispositivo o gesto saiu.
