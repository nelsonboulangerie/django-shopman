# Laudo de mudança no Core: contato do ManyChat que já existe e cliente marcado como pendente

Lido no `main` em 26/12/2026 (DEV-2026-1711). Dois problemas:

1. O ManyChat recusa criar o contato e o cliente fica marcado como pendente. Os avisos seguintes nem tentam o WhatsApp.
2. A recusa diz que o contato já existe, mas a busca não o acha, e a casa fica sem o id dele.

## O que o Core já oferece
- `packages/guestman/shopman/guestman/contrib/manychat/resolver.py:277`: o id já conhecido é lido **antes** da marca. Quem
  tem vínculo recebe, marcado ou não.
- `packages/guestman/shopman/guestman/contrib/manychat/resolver.py:287`: sem vínculo e com a marca, sai sem tentar.
- `packages/guestman/shopman/guestman/contrib/manychat/resolver.py:335`: `reconcile_pending` é pública e só lê no provedor.
  Se acha o contato, grava o vínculo. Se o provedor confirma que não há, tira a marca. Na dúvida, mantém.
- `packages/guestman/shopman/guestman/contrib/manychat/service.py:76`: `sync_subscriber` recebe o id de quem nos escreve, acha
  o cadastro pelo telefone e grava o vínculo.
- `packages/guestman/shopman/guestman/contrib/manychat/resolver.py:517`: a busca por campo espelho só acha o contato em que o
  robô do ManyChat copiou o WhatsApp ID.

## De quem é o dado
Do Guestman: o vínculo do cliente com o contato e a marca `manychat_resolution_pending`. O `shop` não precisa escrever em
nenhum dos dois: chama os métodos públicos acima.

## Todos os chamadores
```console
$ grep -rnE 'reconcile_pending\(|upsert_subscriber\(|sync_subscriber\(|config.get\("(otp_)?resolver"\)|ManychatSubscriberResolver\.resolve' packages/*/shopman shopman config/settings.py --include='*.py' | grep -v '/tests/' | cut -c1-150
packages/doorman/shopman/doorman/views/access_link.py:422:                customer = bridge.upsert_subscriber(subscriber)
packages/doorman/shopman/doorman/protocols/identity.py:79:    def upsert_subscriber(self, subscriber_data: dict) -> IdentityView | None: ...
packages/guestman/shopman/guestman/management/commands/reconcile_manychat_privacy.py:23:        outcome = ManychatSubscriberResolver.reconcile_pending
packages/guestman/shopman/guestman/contrib/manychat/service.py:76:    def sync_subscriber(
packages/guestman/shopman/guestman/contrib/manychat/resolver.py:335:    def reconcile_pending(cls, customer_pk: int) -> str:
packages/guestman/shopman/guestman/contrib/manychat/__init__.py:16:    customer = ManychatService.sync_subscriber(subscriber_data)
packages/guestman/shopman/guestman/contrib/manychat/views.py:9:    3. Calls ManychatService.sync_subscriber()
packages/guestman/shopman/guestman/contrib/manychat/views.py:77:                customer, created = ManychatService.sync_subscriber(subscriber)
packages/guestman/shopman/guestman/adapters/auth.py:420:    def upsert_subscriber(self, subscriber_data: dict):
packages/guestman/shopman/guestman/adapters/auth.py:424:            customer, _created = ManychatService.sync_subscriber(
shopman/shop/adapters/notification_manychat.py:50:    resolver_path = config.get("resolver")
shopman/shop/adapters/otp_manychat.py:32:    resolver_path = config.get("otp_resolver")
shopman/shop/services/auth.py:162:    return ManychatIdentityBridge().upsert_subscriber({"id": subject})
shopman/shop/services/manychat_erasure.py:153:        status = ManychatSubscriberResolver.reconcile_pending(customer_pk)
config/settings.py:1156:        "shopman.guestman.contrib.manychat.resolver.ManychatSubscriberResolver.resolve",
config/settings.py:1160:        "shopman.guestman.contrib.manychat.resolver.ManychatSubscriberResolver.resolve_active_customer",
```

## Porta única na implementação
**Problema 1, a marca.** Os avisos e o código de login chegam ao Core por uma função trocável, `resolver` e `otp_resolver`
(`config/settings.py:1154` e `config/settings.py:1158`). Basta uma função no `shop`: se o cliente está marcado, chama
`reconcile_pending` e depois `resolve`.

A implementação (#6012) usa os mesmos métodos, mas numa tarefa da fila, 2 minutos depois do aviso. O envio pode rodar
dentro do pedido em curso, e consultar o ManyChat ali atrasaria a venda. O aviso segue por SMS ou e-mail na hora.

**Problema 2, o id.** O caminho mais simples já existe: quando o cliente nos escreve, o ManyChat manda o id, e
`shopman/shop/services/auth.py:158` o entrega ao `sync_subscriber`. O aviso seguinte usa esse id mesmo com a marca ligada.

Provado com uma sonda descartável, com o provedor simulado e fora do repositório. Seis casos passam:
- hoje, o cliente marcado não tenta de novo (controle);
- com a função no `shop`, tenta de novo e, se o provedor aceita, grava o vínculo e tira a marca;
- com a função no `shop`, se o provedor recusa de novo, o aviso segue pelos outros canais e o próximo volta a tentar;
- o cliente marcado que nos escreve ganha vínculo e o aviso acha o id, com o telefone em três grafias (com `+`, sem `+` e sem o
  nono dígito).

**Limite do problema 2.** Hoje o vínculo por mensagem só nasce para quem a Concierge atende ou para quem entra no site pelo
WhatsApp. Quem nunca fizer nenhum dos dois continua recebendo por SMS ou e-mail. Mudar o Core não resolveria: no
caso medido, as duas buscas da API voltaram vazias e a recusa não trouxe o id.
Resolve: sim

## Por que é geral
A marca e a busca valem para qualquer casa com ManyChat, e a porta trocável também. Nada aqui é da Nelson.

## O melhor argumento contra
A regra "marcado não tenta mais" mora no Core, então contorná-la por fora seria remendo. Resposta: a marca existe para a
exclusão de conta não se declarar pronta sem certeza, e o próprio Core oferece `reconcile_pending` para sair dela. A
exclusão de conta já usa esse caminho (`shopman/shop/services/manychat_erasure.py:153`).

Os dois custos de consultar o provedor de novo são tratados no #6012: no máximo uma tentativa por cliente por dia, só
quando houve aviso, e com folga para não cruzar com outra busca do mesmo cliente.

## Conclusão
Não pedir: o `shop` resolve a marca pela porta trocável, e o id chega quando o cliente nos escreve. O trabalho por fora
está na issue #6010.
