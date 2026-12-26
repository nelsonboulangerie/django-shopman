# Laudo de mudança no Core: ator, dispositivo, correlação e causa em `PaymentTransaction`

Lido no `main` em 26/12/2026 (DEV-2026-1697). Origem: D-038, item 3 (carimbo dos fatos).

## O que o Core já oferece
- `packages/payman/shopman/payman/models/transaction.py:26`: linha imutável com tipo, valor, id do provedor, motivo e chave de
  idempotência. **Não tem JSON nem ator.**
- `packages/payman/shopman/payman/service.py:338`: captura e estorno são anunciados por sinal, com a transação no aviso.
- As transações em dinheiro também estão no livro do caixa, que já grava pessoa e dispositivo
  (`packages/cashman/shopman/cashman/services/ledger.py:113`).

## De quem é o dado
Do Payman. Só o `PaymentService` escreve.

## Todos os chamadores
```console
$ grep -rn 'PaymentTransaction.objects.create' packages/*/shopman shopman --include='*.py' | grep -v '/tests/' | cut -d: -f1 | sort | uniq -c
6 packages/payman/shopman/payman/service.py
```

## Porta única na implementação
Aqui o JSON não existe, então o carimbo não entra na própria linha. O `shop` já escuta o Payman num ponto só
(`shopman/shop/handlers/_sse_emitters.py:287`). Um receiver grava no pedido um evento com o número da transação, e esse
evento sai com ator, dispositivo e causa como qualquer outro. Provado em 26/12 com um teste descartável: uma captura e um
estorno geraram os dois eventos, cada um com a sua transação.
Dois limites: o chargeback não é anunciado por sinal (escuta-se a gravação da linha; a origem é sempre o provedor), e
transação sem pedido fica sem carimbo.
Resolve: sim

## Por que é geral
Toda casa que devolve dinheiro pergunta quem devolveu.

## O melhor argumento contra
A resposta ficaria no pedido, e não na linha do dinheiro: quem audita só o Payman não a vê. Resposta: o vínculo é o
número da transação, as duas linhas são imutáveis, e uma coluna no futuro se preenche a partir do evento.

## Conclusão
Não pedir: o evento do pedido carrega o carimbo, com o número da transação. O que se perde se ficar para depois da abertura: quem e de que dispositivo saiu cada captura e estorno em Pix ou maquininha que não passe pelo livro do caixa. O carimbo não se refaz depois, porque ninguém mais sabe de que
dispositivo o gesto saiu.
