# Laudo de mudança no Core: reserva com validade no lugar do lock de sessão do ManyChat

Lido no `main` em 26/12/2026 (DEV-2026-1697). Origem: D-038, item 1 (reserva no lugar do lock).

## O que o Core já oferece
- `packages/guestman/shopman/guestman/contrib/manychat/resolver.py:55`: `_customer_provider_mutex` deixa uma busca por cliente
  por vez no ManyChat, com `pg_advisory_lock`, que pertence à **conexão** e não à transação.
- `packages/guestman/shopman/guestman/contrib/manychat/resolver.py:297` e
  `packages/guestman/shopman/guestman/contrib/manychat/resolver.py:344`: os dois usos, fora de transação de propósito, porque
  há chamada HTTP no meio.
- O app fala com o banco pelo PgBouncer em modo transaction. Fora de transação, cada comando pode cair numa conexão
  diferente: o `unlock` pode chegar a outra que não a que travou, e a trava fica presa até a conexão ser reciclada.
- O mesmo arquivo já grava no cliente a marca `manychat_resolution_pending`. Falta a ela dono e validade para ser a trava.

## De quem é o dado
Do Guestman: o vínculo do cliente com o contato do ManyChat e a marca de pendência.

## Todos os chamadores
```console
$ grep -rnE '_customer_provider_mutex|ManychatSubscriberResolver\.(resolve|reconcile)' packages/*/shopman shopman config/settings.py --include='*.py' | grep -v '/tests/' | cut -c1-150
packages/guestman/shopman/guestman/management/commands/reconcile_manychat_privacy.py:23:        outcome = ManychatSubscriberResolver.reconcile_pending
packages/guestman/shopman/guestman/contrib/manychat/resolver.py:55:def _customer_provider_mutex(customer_pk: int):
packages/guestman/shopman/guestman/contrib/manychat/resolver.py:297:        with _customer_provider_mutex(customer_pk):
packages/guestman/shopman/guestman/contrib/manychat/resolver.py:344:        with _customer_provider_mutex(customer_pk):
shopman/shop/services/manychat_erasure.py:153:        status = ManychatSubscriberResolver.reconcile_pending(customer_pk)
config/settings.py:1156:        "shopman.guestman.contrib.manychat.resolver.ManychatSubscriberResolver.resolve",
config/settings.py:1160:        "shopman.guestman.contrib.manychat.resolver.ManychatSubscriberResolver.resolve_active_customer",
```

## Porta única na implementação
As portas de envio são trocáveis por configuração (`resolver` e `otp_resolver` em `config/settings.py`), mas não bastam. A trava
está dentro dos métodos da classe, e a exclusão de conta e o comando de reconciliação chamam a classe direto. Trocar por
fora seria copiar para o `shop` os métodos privados do Core. Envolver a chamada numa transação também não dá: os
métodos exigem `durable=True`, que recusa transação externa.
Resolve: não

## Por que é geral
PgBouncer em modo transaction é o arranjo comum de Django em nuvem. Qualquer casa com ManyChat e pool tem o mesmo risco.

## O melhor argumento contra
Nunca foi visto acontecer: em 26/12 não havia trava presa no alpha, e eu não reproduzi o caso. Só trava a **primeira**
busca de cada cliente, e o WhatsApp abre depois do PDV. Resposta: o efeito, quando vier, é silencioso (um worker parado
esperando a trava), e a correção é local: um dono e um prazo na marca que já existe, sem migração. Por isso cabe
antes de abrir o WhatsApp, e não precisa segurar a abertura do PDV.

## Conclusão
Pedir, porque a trava mora dentro do Core e nenhuma porta de fora a alcança. Se ficar para depois da abertura do PDV, nada
de histórico se perde: o risco é um aviso ou código de login pelo WhatsApp parar para um cliente, ou um worker ficar
esperando. O prazo certo é antes de o WhatsApp abrir.
