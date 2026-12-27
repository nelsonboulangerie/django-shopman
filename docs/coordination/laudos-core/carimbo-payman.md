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
Aqui o JSON não existe, então o carimbo não entra na própria linha. O `shop` escuta a gravação da transação
(`shopman/shop/fact_context.py:137`) e cria, junto com ela, uma linha em `PaymentTransactionContext`
(`shopman/shop/models/fact_context.py:20`): quem, dispositivo, correlação e causa, imutável como a transação.
Feito no #5991 (DEV-2026-1699), no ar desde 26/12. O plano deste laudo era um evento no pedido; ficou a tabela, porque o
evento apareceria repetido no histórico que o cliente e a equipe leem. Ela cobre também o chargeback e a transação sem pedido.
Dois limites: aviso do provedor (webhook) sai sem pessoa nem dispositivo, e comando ou rotina sai sem carimbo.
Resolve: sim

## Por que é geral
Toda casa que devolve dinheiro pergunta quem devolveu.

## O melhor argumento contra
A resposta fica numa tabela do `shop`, e não na linha do dinheiro: quem audita só o Payman não a vê. Resposta: o vínculo é
a própria transação, as duas linhas são imutáveis, e uma coluna no futuro se preenche a partir da tabela.

## Conclusão
Não pedir: a tabela do `shop` carrega o carimbo de cada transação, e já está no ar. O que entrou antes dela fica sem carimbo
e não se refaz, porque ninguém mais sabe de que dispositivo o gesto saiu.
