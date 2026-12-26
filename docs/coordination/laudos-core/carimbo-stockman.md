# Laudo de mudança no Core: ator, dispositivo, correlação e causa em `Move`

Lido no `main` em 26/12/2026 (DEV-2026-1697). Origem: D-038, item 3 (carimbo dos fatos).

## O que o Core já oferece
- `packages/stockman/shopman/stockman/models/move.py:78`: `Move.metadata`, JSON livre, imutável junto com a linha.
- `packages/stockman/shopman/stockman/models/move.py:84`: `Move.user`, a pessoa, opcional.
- Faltam: dispositivo, correlação e causa. E a pessoa quase nunca chega: dos 47 movimentos dos 14 dias até 26/12 no
  alpha, nenhum tem `user`. Coluna nova não resolveria isso; quem chama é que não informa.

## De quem é o dado
Do Stockman. Escrevem nele os serviços do pacote e a ponte de estoque do Craftsman; `scripts/check_ledger_immutability.py` impede outro escritor.

## Todos os chamadores
```console
$ grep -rn 'Move.objects.create' packages/*/shopman shopman --include='*.py' | grep -v '/tests/' | cut -d: -f1 | sort | uniq -c
2 packages/craftsman/shopman/craftsman/contrib/stockman/handlers.py
   1 packages/stockman/shopman/stockman/services/holds.py
   4 packages/stockman/shopman/stockman/services/movements.py
   4 packages/stockman/shopman/stockman/services/planning.py
```

## Porta única na implementação
`shopman/shop` já liga receivers a estes modelos num ponto só (`shopman/shop/handlers/_sse_emitters.py:268`). Um `pre_save` na
criação acrescenta ao `metadata` um bloco `context`: pessoa, dispositivo, correlação e causa, lidos do `ContextVar` do pedido
HTTP, como o `ActingDeviceMiddleware` já faz (`shopman/backstage/middleware.py:64`). Dado de contexto mora no JSON, sem
migração (CLAUDE.md §6.2). Provado em 26/12 com um teste descartável: os fatos gravados pelos serviços do próprio
pacote saíram todos com o dispositivo, sem tocar em `packages/`. Correlação e causa usam o mesmo caminho e não foram testadas.
O `Move` é imutável depois de gravado, e o carimbo entra antes do INSERT: a imutabilidade continua valendo para ele.
Resolve: sim

## Por que é geral
Toda casa que confere estoque pergunta quem mexeu e em que dispositivo.

## O melhor argumento contra
O `metadata` já guarda chave de quem recebe compra e de quem produz, e um bloco a mais poderia colidir. Resposta: a chave
`context` é uma só, entra antes em `docs/reference/data-schemas.md`, e o receiver acrescenta sem reescrever as outras.

## Conclusão
Não pedir: o `metadata` já existe e o `shop` carimba os onze pontos de escrita. O que se perde se ficar para depois da abertura: quem e de que dispositivo saiu cada baixa, perda e ajuste de estoque. É a maior perda das quatro, porque hoje nem a pessoa fica gravada. O carimbo não se refaz depois, porque ninguém mais sabe de que
dispositivo o gesto saiu.
