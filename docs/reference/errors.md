# Referência de Exceções e Códigos de Erro

> Gerado a partir dos arquivos `exceptions.py` do código atual.

---

## Dialeto HTTP de erro (superfícies headless)

Toda resposta de erro JSON das APIs (`/api/v1/` e `/api/v1/backstage/`) fala o
mesmo dialeto, que os fronts Nuxt leem via `httpError.ts`:

```json
{
  "detail": "Escolha a data.",
  "field": "delivery_date",
  "errors": {"delivery_date": ["Escolha a data."]}
}
```

| Chave | Presença | Uso |
|-------|----------|-----|
| `detail` | **Sempre** | Mensagem humana principal (pt-br). É o que as superfícies exibem (`errorDetail`/`httpErrorMessage`). |
| `field` | Erros de campo | Roteia o erro para o passo/campo dono (ex.: `finalizar.vue` reabre o passo do checkout). Campos aninhados usam caminho pontuado (`delivery_address_structured.cep`, `items.0.sku`). |
| `errors` | Erros de validação | Mapa completo `campo → [mensagens]` para render inline. |

Implementação:

- **Erros de negócio** são construídos manualmente nas views já nesse shape.
- **Falha de serializer DRF** é convertida pelo `EXCEPTION_HANDLER` custom
  (`shopman/shop/api_errors.py`, registrado em `config/settings.py`): o shape
  DRF cru `{"phone": ["..."]}` nunca chega ao front. Mensagens dos validators
  chegam em pt-br via i18n (`LANGUAGE_CODE = "pt-br"` + locale `pt_BR` do DRF).
- **Número que não é finito** (`1e400`, `NaN`, `Infinity`) no corpo JSON que uma rota lê, ou corpo JSON que não se
  lê, sai com 400 e frase fixa, sem `field`, pelo leitor da casa (`shopman/shop/api_parsers.py`).
- **Não encontrado mapeia por TIPO de exceção**, nunca por string: `PosRecentSaleNotFound`,
  `KDSTicketNotFound`, `KDSOrderNotFound`, `KDSInstanceNotFound` → 404; conflito de estado
  (`OrderConflict`/`OrderStateConflict`) → 409.

### Superset do PDV (deliberado)

O POS fala um dialeto **rico** por cima do canônico — `detail` continua
obrigatório; `error` agrega metadados estáveis de recuperação
(`shopman/shop/services/pos_intent.py`):

```json
{
  "detail": "CPF/CNPJ inválido: confira os dígitos.",
  "error": {
    "code": "invalid_customer_tax_id",
    "message": "CPF/CNPJ inválido: confira os dígitos.",
    "field": "customer_tax_id",
    "focus": "customer_tax_id",
    "recovery": "Corrija o documento ou remova para emitir sem CPF."
  }
}
```

Um front que só entende o dialeto canônico continua funcionando (lê `detail`);
o operator-kit usa `error.{code,focus,recovery}` para foco e ação de 1 clique.

Nos gestos de dinheiro do caixa (`pos/cash/*`, devolução, estorno, troco, acerto,
cancelar venda recente) e em `POST pos/sale/close/`, toda recusa sai com o canônico
**por cima** do superset: quando `error.field` existe, `field` sobe para o topo e
`errors` traz `{field: [detail]}` (#2347, WP-E6). Falha que não é recusa de negócio
(banco, bug) sai **500** com `error.code = "cash_system_error"` e, em `detail`, a frase
do gesto que não aconteceu ("O sistema não conseguiu registrar o movimento no
livro-caixa."); o texto da exceção vai só para o log.

| `error.code` | Status | O que aconteceu | O que resolve |
|---|---|---|---|
| `manager_approval_throttled` | 429 | O operador errou o PIN de gerente três vezes em 15 minutos; o PDV para de conferir antes de o gerente travar (P2-12) | Esperar, ou o gerente assinar com o crachá (crachá não conta) |
| `cash_system_error` | 500 | Falha do sistema num gesto de caixa | O que a saída da tela diz; repetir não grava duas vezes |
| `card_machine_refund_changed` | 409 | "Estornei na maquininha" (`POST pos/card-machine-refund/<ref>/`): a encomenda mudou depois que a tela mostrou o valor (`amount_q`, o que o operador estornou). Nada foi gravado; `detail` diz o valor de agora | A tela relê a lista; o operador confere na maquininha e toca de novo |
| `cash_float_changed` | 409 | "Corrigir fundo" (`POST pos/cash/float-correction/`): o turno (`shift`) ou o fundo (`previous_q`) que a tela mostrou não é o de agora, ou não veio. Conferido antes de tudo, até do PIN, e de novo sob a trava; nada foi gravado | A tela relê o caixa, mostra o fundo de agora e pede o PIN outra vez |
| `card_machine_refund_amount_required` | 422 | O mesmo gesto sem `amount_q` (centavos, inteiro maior que zero) | Atualizar a tela e tocar de novo |
| `cash_refund_changed` | 409 | "Devolvi em dinheiro" (`POST pos/cash/refund/<ref>/`): o valor a devolver mudou depois que a tela o mostrou (`amount_q`). Nada foi gravado; `detail` diz o valor de agora e a última devolução registrada, e `error.context.due_q` traz quanto falta (zero incluso) | A tela relê a lista; o operador confere o que entregou e toca de novo |
| `cash_refund_amount_required` | 422 | O mesmo gesto sem `amount_q` (centavos, inteiro maior que zero) | Atualizar a tela e tocar de novo |

### Recusa nomeada de operador (O1)

Recusa que a casa desenhou para a pessoa nasce de um tipo nomeado
(`shopman/shop/services/refusals.py`, `OperatorRefusal`) e não do texto de uma
exceção genérica. A resposta leva o canônico e um `error.code` estável; o texto
da exceção inesperada vai para o log, nunca para `detail`.

| `error.code` | Onde | O que aconteceu |
|---|---|---|
| `operator_refusal` | recusas de operador que não têm código próprio | a frase da casa diz o que não aconteceu |
| `catalog_refused` | catálogo (produto, célula, lote, foto, GTIN) | a mutação de catálogo foi recusada |
| `closing_refused` | fechamento do dia | o fechamento foi recusado |
| `order_refused` | recusa e cancelamento de pedido | o pedido não aceitou o gesto |
| `pos_refused` | PDV (comanda, cliente, venda, entrega de encomenda) | o gesto do balcão foi recusado |
| `recipe_compare_refused` | comparação de versões de receita | a referência de versão não foi lida |

### Recusas do PDV pela política "encomenda cobra antes" (422)

Encomenda não vai à cozinha enquanto não paga (política da casa, 28/08/2026), e o
Pix que o provedor não confirma só vale com o gesto do operador (P1-7). As três
saem no dialeto do PDV acima, com `focus: "payment"`:

| `error.code` | Onde | O que aconteceu | O que resolve |
|---|---|---|---|
| `preorder_unpaid` | `POST pos/tabs/fire/` | Comanda de encomenda, com cobrança no balcão, ainda sem pagamento | Cobrar no Pagamento (ela vai à cozinha sozinha quando o pagamento entra), ou marcar o pagamento na retirada ou na entrega e enviar de novo. A tela oferece "Abrir Pagamento" no aviso |
| `preorder_fired_unpaid` | `POST pos/sale/close/` | Encomenda já na cozinha fechando com Pix ou link sozinhos (pendentes até o provedor) | Receber em dinheiro ou cartão na maquininha |
| `pix_mixed_unconfirmed` | `POST pos/sale/close/` | Pix numa venda mista sem o gesto "Recebi o Pix" (`payment_tenders[i].pix_confirmed`) | Conferir no app do banco ou na maquininha e confirmar no diálogo do Pagamento |

### Recusa de negócio nomeada: reenvio do link de pagamento (409)

`POST /api/v1/backstage/pos/orders/<ref>/resend-payment-link/` (PDV) e
`POST /api/v1/backstage/orders/<ref>/resend-payment-link/` (gestor) recusam no
canônico mais `error.code` — `detail` é o que a tela mostra no toast; o código
é para a tela distinguir "venceu" de "cedo demais" sem casar a frase
(`shopman/shop/services/notification.py::resend_payment_link`):

| `error.code` | O que aconteceu | O que resolve |
|---|---|---|
| `payment_link_unavailable` | O pedido não é de `link`, ou a cobrança não nasceu (sem `checkout_url`) | Nada a reenviar; refazer a venda se o gateway falhou |
| `payment_link_order_cancelled` | Pedido cancelado (o vencimento cancela sozinho) | Refazer a venda |
| `payment_link_already_paid` | Payman mostra captura cobrindo o total | Nada — o cliente pagou |
| `payment_link_expired` | `payment.expires_at` no passado | Refazer a venda; não existe regenerar o link |
| `payment_link_send_pending` | O envio anterior ainda está `queued`/`running` | Aguardar; o worker retenta com backoff |
| `payment_link_resend_too_soon` | Último envio há menos de 60 s | Aguardar o que o `detail` diz |

Todos saem **409**. O 200 devolve `{ok, ref, detail, payment_link_notice}` — a
prova de envio ("Enviando o link ao cliente…") que o detalhe do gestor também
carrega em `payment_link_notice`.

### Recusa nomeada: a corrida de vários pedidos e o pedido que mudou (409 `revision_changed`)

`POST /api/v1/backstage/orders/courier-ride/` (uma corrida da TaOn para vários
pedidos) passa pelo protocolo de intenção das ações de operador
(`_intention_response` em `shopman/backstage/api/operations.py`): quem a tela leu
(`expected_actor_id`), uma `Idempotency-Key` por corrida e o que a tela leu de
CADA pedido (`base_revisions`: `{ref: courier.dispatch_revision}`, entregue pronto
na ação `courier-ride` da projeção). As recusas:

| Status | `code` | O que aconteceu | O que resolve |
|---|---|---|---|
| 400 | `intention_required` | Faltou a chave ou a revisão de algum pedido | Atualizar a fila e chamar de novo |
| 409 | `actor_changed` | Quem está identificado não é quem a tela leu | Atualizar a fila |
| 409 | `revision_changed` | Endereço, pagamento ou corrida de um pedido mudou depois que a tela foi lida. `errors` aponta cada pedido que mudou (`{ref: [mensagem]}`) e `detail` diz qual, pelo código curto | A tela mostra o `detail`, relê a fila e o operador confere antes de chamar |
| 409 | `intention_conflict` | A mesma chave com outros pedidos ou outra custódia | Nunca reaproveitar a chave de outra corrida |
| 400 | (sem código, ou `change_out_required`) | Recusa de negócio: diz qual pedido e por quê | O que o `detail` diz |

Repetir a mesma chave devolve o mesmo resultado com `replayed: true`, e
`GET ?idempotency_key=` lê o resultado sem executar nada. A corrida que já
existe com estes mesmos pedidos (outro dispositivo chamou) não é recusa: sai
**200** com `already_called: true` e a frase em `detail`. O 200 traz
`ride_number` e `ride_letter`, o número e a letra com que a corrida ficou.

### Recusa nomeada: `error.code` em 403

Nem toda recusa é igual, e o status HTTP sozinho não separa as três que o operador
enfrenta. `shopman/shop/api_errors.py` publica o código da recusa em `error.code`
quando ela tem nome:

| `error.code` | O que aconteceu | O que resolve |
|---|---|---|
| `not_authenticated` | A sessão do operador caiu (ex.: 7 dias sem uso) ou nunca existiu | Login |
| `station_locked` | O operador ativo saiu; a estação está travada | O PIN, ali mesmo |
| `operator_changed` (409) | A gravação levou um operador (`X-Shopman-Operator`) e a sessão já é de outra pessoa: a troca foi feita em outro app do mesmo navegador. Nada foi gravado (`ExpectedOperatorMiddleware`) | A tela relê quem opera; a pessoa confere e refaz |
| *(ausente)* | Falta de permissão comum | Nada que a tela possa oferecer |

⚠️ **O backstage nunca devolve 401.** `DEFAULT_AUTHENTICATION_CLASSES` tem uma
classe só (`SessionAuthentication`), que não implementa `authenticate_header()` —
e sem header de desafio o DRF rebaixa o `NotAuthenticated` para **403**. Por isso a
sessão expirada chega às superfícies como 403, e a única forma de distingui-la de
uma recusa de permissão é o `error.code`.

O front decide pelo **código**, nunca pelo status solto: `isUnauthenticatedError`
aceita 401 **ou** 403 com `not_authenticated`; `isStationLockedError` exige 403 com
`station_locked` (`surfaces/operator-kit/app/utils/httpError.ts`). Afrouxar isso
para "todo 403" transformaria toda negativa de permissão em "sessão expirada" e
mandaria o operador digitar senha para um problema que senha não resolve.

**Recusa de permissão comum continua sem `error`** — o handler ignora
`code == "permission_denied"` de propósito. É a ausência que diz "não há nada a
oferecer aqui".

⚠️ **Gate de operador recusa LEVANTANDO, nunca devolvendo `False`.** Um
`BasePermission` que devolve `False` entrega ao DRF a escolha da exceção, e ele
escolhe pelo estado da **autenticação**, não pelo que a recusa é: sem authenticator
bem-sucedido, vira `NotAuthenticated`. A estação autônoma (o totem) opera sem sessão
— então a recusa por falta de permissão dela saía como credencial ausente, com a
mensagem certa montada e descartada. `HasBackstagePermission` levanta as duas
recusas (`station_locked` e falta de permissão) por isso.

### Superset do storefront (deliberado)

Respostas de **recuperação** e **rate-limit** do storefront agregam metadados de
UI por cima do canônico — `detail` continua obrigatório. São consumidos pelo app
Nuxt (`useCartState`, lógica de retry); um front que só lê `detail` ignora o
resto sem quebrar:

```json
{
  "detail": "Atualize a quantidade: temos menos em estoque.",
  "error_code": "insufficient_supply",
  "title": "Revise este item",
  "actions": [ ... ],
  "retry_after_seconds": 60
}
```

| Chave | Presença | Uso |
|-------|----------|-----|
| `error_code` | Erros com recuperação | Roteia a UI para a ação certa (`mutation_in_progress`, `rate_limited`, `insufficient_supply`, `order_not_cancellable`, `contact_already_taken`…). |
| `title` | Alertas ricos (carrinho) | Título curto do alerta quando a tela não deriva o próprio (o 404 NÃO carrega `title` — a tela gera pelo status). |
| `actions` / `retry_after_seconds` | Rate-limit e conflitos | Ações de 1 clique e cadência de retry (`Retry-After` também vai no header). |
| `payment_status` | 409 `order_not_cancellable` | Enum **cru** do pagamento (`pending`/`authorized`/`captured`) que explica *por que* o cancelamento foi recusado. É o único ponto onde `payment_status` aparece — o payload de tracking usa `payment_status_label` (rótulo humano), sem colisão de nome. |

**Regra:** respostas simples — em especial **todo 404** — falam só o canônico
`{detail, field, errors}`. O superset só aparece onde há semântica de recuperação
real que o front consome; nunca é decoração de um erro comum.

### A sacola recusa: estoque (409) e item de outra data (409 `cart_date_mismatch`)

`PUT /api/v1/cart/skus/<sku>/` recusa com **409** em dois casos, e os dois sobem
a mesma folha da loja (`SubstituteSheet.vue`), que roteia pelo `error_code`:

**Estoque.** `available_qty` é o **teto da linha**: o máximo que ela pode ter
(o que ela já segura + o livre), **absoluto**, porque a ação de 1 toque
(`set_available_qty`, `qty: {const: available_qty}`) leva a linha até ele. Na
linha nova o teto é o livre. `line_qty` é quanto a linha tinha antes do pedido
recusado (`null` na linha nova); a ação só vem quando `available_qty > line_qty`,
porque teto igual à linha seria um botão que não faz nada e teto abaixo dela
encolheria a sacola. Exemplo que define a regra: fornada de 4, sacola com 2,
cliente pede 6 → `available_qty: 4`, `line_qty: 2`, botão "Pré-reservar 4
unidades no total". (Combo é exceção conhecida: o número segue sendo o livre
do componente que faltou.)

**Outra data.** Na loja online cada pedido tem **uma data só** (decisão do dono,
01/10/2026; no balcão a régua é outra). O item cuja reserva cairia em outra data
que a das reservas que a sacola já tem (pronto hoje × fornada de amanhã, ou duas
fornadas) é recusado, e a reserva recém-criada é desfeita
(`shopman/shop/services/cart.py::CartDateMismatchError`):

```json
{
  "detail": "Croissant é para amanhã, e sua sacola é para hoje. Cada pedido tem uma data só: envie este e monte outro pedido para amanhã.",
  "title": "Isso fica para outro pedido",
  "error_code": "cart_date_mismatch",
  "sku": "CROISSANT",
  "available_qty": null,
  "cart_date": "2026-10-01",
  "item_date": "2026-10-02",
  "cart_date_display": "hoje",
  "item_date_display": "amanhã",
  "substitutes": [],
  "is_notifiable": false,
  "actions": [{"ref": "review_cart", "kind": "link", "label": "Ver minha sacola", "href": "/sacola"}]
}
```

Não é "indisponível" (o item existe) nem "ajuste a quantidade" (nenhuma
quantidade resolve): `available_qty` é nulo, sem substituto e sem "me avise".
Reserva de demanda (café, croque: `quant` nulo) e SKU não rastreado não fixam a
data da sacola. O concierge devolve o mesmo `code` com a mesma frase.

### O envio recusa porque a sacola saiu ou sumiu (409 `order_already_sent` / `cart_empty`)

`POST /api/v1/checkout/` não repassa a frase do Core quando a recusa é da SACOLA
(#3267). Os códigos `revision_changed`, `already_committed`, `already_abandoned`,
`abandoned`, `not_found` e `empty_session` (e a sacola que já chega vazia) fazem a
API ler o estado ATUAL da sacola (`checkout.refused_cart`), e é ele que decide a
frase: o mesmo `revision_changed` é "sua sacola mudou" numa sacola viva e "este
pedido já foi enviado" numa sacola que outra aba selou.

| Estado da sacola | `error_code` | `detail` | `actions[0]` |
|------------------|--------------|----------|--------------|
| Virou pedido (outra aba enviou primeiro) | `order_already_sent` | "Este pedido já foi enviado." | "Ver o pedido" → `/pedido/<ref>` (também em `next_url`; o acesso ao pedido é dado a este navegador) |
| Encerrada, apagada ou sem item | `cart_empty` | "Sua sacola ficou vazia antes do envio." | "Ver o cardápio" → `/menu` |
| Viva | segue a recusa original (`revision_changed` reprecifica e reabre) | | |

Quando a chave da sacola já saiu da sessão (o envio que deu certo a tira), a outra
aba do mesmo navegador não tem sacola para ler. Aí vale o pedido mais novo que ESTE
navegador recebeu (`grant_order_access`), neste canal, da pessoa logada, criado há
menos de `checkout.RECENTLY_SENT_WINDOW` (30 min, o prazo padrão da reserva da
sacola): é `order_already_sent` com o link dele. Sem esse pedido, `cart_empty`.
Outro navegador da mesma pessoa não tem a concessão e recebe `cart_empty`.

O selo do Core ainda em andamento com a mesma chave (`in_progress`, quando o
recibo de 30 s da loja expirou antes) sai como `mutation_in_progress`, "Seu pedido
ainda está sendo enviado. Aguarde a confirmação nesta tela.", e a tela confere até
o pedido aparecer. `finalizar.vue` abre o pedido que já saiu com o aviso de página
"Este pedido já foi enviado." (o mesmo quando a tentativa cai em
`idempotency_conflict` e a tela recupera o pedido) e, na sacola que sumiu, recarrega
a tela vazia com o aviso de página e o botão "Ver o cardápio"; enquanto ele está à
vista, a etapa e a barra do total não repetem a frase nem a saída. Nenhuma dessas
recusas vira toast (`utils/checkoutBagRefusal.ts`, `components/PageNotice.vue`).

### O envio recusa porque a conta mudou no meio do checkout (400)

`POST /api/v1/checkout/` também não repassa a frase do Core quando a recusa vem da
CONTA (#3286). `checkout.map_order_error` troca o texto do Orderman pela frase da
casa, e `finalizar.vue` a apresenta no aviso de página, com a ação que resolve
(`utils/checkoutAccountRefusal.ts`):

| `error_code` | quando | `detail` | ação |
|--------------|--------|----------|------|
| `customer_inactive` | o titular é desativado entre a revisão e o selo | "Sua conta não está ativa. O pedido não foi enviado." | "Falar com a loja" (WhatsApp) |
| `customer_identity_changed` | a identidade da sessão muda na revalidação do selo | "Seus dados mudaram durante o envio. O pedido não foi enviado." | "Entrar de novo" → `/entrar?next=/finalizar` |
| `customer_identity_mismatch` / `customer_identity_ambiguous` | o ref da sacola e o telefone de quem está logado não são do mesmo titular | idem | idem |
| `session_anonymized` | a exclusão da conta anonimiza a sacola antes do selo | "Sua conta foi excluída e esta sacola não pode mais ser usada. O pedido não foi enviado." | "Falar com a loja" (WhatsApp) |
| `locked` | a sessão do canal não aceita edição | "Esta sacola não pode ser alterada. O pedido não foi enviado." | "Falar com a loja" (WhatsApp) |

`locked` não nasce no canal web: a sessão nasce com `edit_policy="open"`
(`ChannelConfig.editing.policy`), e o mapa fica pronto para o dia em que nascer.
Sem o WhatsApp da casa, a saída conservadora da tela é "Ver o cardápio" → `/menu`.
Na recusa `session_anonymized` a API também esquece a chave da sacola na sessão do
navegador, e a tela limpa a sacola local: o cardápio abre uma sacola nova em vez de
bater na sessão anonimizada.

### Recusa nomeada: contato já usado por outro cadastro (409)

`PATCH /api/v1/account/profile/` recusa a troca de e-mail quando o valor já
pertence a outro cliente (`shopman/shop/services/account.py::ContactAlreadyTaken`):

```json
{
  "detail": "Este e-mail já está em uso em outra conta.",
  "field": "email",
  "errors": {"email": ["Este e-mail já está em uso em outra conta."]},
  "error_code": "contact_already_taken",
  "title": "Confira o e-mail",
  "actions": [
    {"ref": "sign_in_with_email", "kind": "link", "label": "Entrar com esse e-mail", "href": "/entrar?next=/conta/perfil"},
    {"ref": "contact_whatsapp", "kind": "external", "label": "Falar com a padaria", "href": "https://wa.me/..."}
  ]
}
```

⚠️ **É o gêmeo do `customer_conflict` do PDV, menos a identidade.** O PDV manda
`error.candidates` com nome, telefone e e-mail dos dois cadastros porque é
superfície de **operador**, e quem está no balcão precisa saber com quem está
falando. A loja é superfície de **cliente**: dizer "este e-mail é do Fulano" para
quem digitou um endereço qualquer vazaria dado pessoal de terceiro. Aqui a recusa
diz que o e-mail não está disponível, aponta o campo, e oferece os dois caminhos
que servem sem revelar nada — entrar na conta que já o usa (se for dele, o OTP
prova) ou falar com a padaria. **Nunca acrescente `candidates` a esta resposta.**

### Superset do Marketing (deliberado)

As APIs do Marketing (`/api/v1/backstage/marketing/`,
`shopman/backstage/api/marketing.py`) falam dois shapes por cima do canônico —
`detail` continua obrigatório em todos, e um front que só lê `detail` funciona:

- **Comandos** (aprovar, disparar, publicar, cancelar, reagendar, repetir,
  reconciliar, testar, configurar) respondem `{code, detail, field_errors}` — é o
  `as_payload()` de `MarketingContractError` (`shopman/shop/services/marketing_contracts.py`)
  e de `MarketingCommandRejected`/`MarketingCommandConflict` (`marketing_commands.py`),
  que ainda carregam `retryable`, `request_id`, `current_version` e `receipt_ref`
  quando existem. `code` é o identificador estável que a tela roteia
  (`version_conflict`, `invalid_audience_rules`, `no_eligible_audience`…);
  `field_errors` é `campo → [mensagens]`, o gêmeo do `errors` canônico. Status:
  409 para conflito, 404 para recurso inexistente, 422 para o resto (ou o
  `status_code` que a exceção carrega, com `Retry-After` quando há espera). 428
  com `confirmation` é confirmação pendente, não erro.
- **CRUD de campanhas e modelos** (`rules/`, `templates/`) responde
  `{detail, field, fields}` em 400 — `fields` lista as chaves ofensivas (campo
  desconhecido, valor que não é inteiro); 404 fala só `detail`.
- **401** leva `code: "not_authenticated"` para o cockpit distinguir sessão
  expirada (reauth resolve) de capability negada (403, reauth não resolve).

`field_errors` e `fields` só estão declarados no OpenAPI
(`contracts/openapi/marketing_v2.openapi.json`). Um `MarketingContractError` que
uma view não traduziu cai em `_CampaignBase.handle_exception` e sai no shape de
comando (422) — nunca 500 sem código.

### Superset da Produção (deliberado; WP-F14)

As mutações da Produção (`/api/v1/backstage/production/…`) falam o canônico **por
cima** de um envelope próprio. Na validação (400), `detail` é a frase do primeiro
problema, nunca "Corrija os campos indicados"; `field` sobe quando o problema é de um
campo e `errors` traz o mapa campo → frases. `error.issues` segue para a tela marcar
cada campo (`shopman/backstage/api/_production_mutations.py::validation_error_body`).

```json
{
  "detail": "Um número válido é necessário.",
  "field": "quantity",
  "errors": {"quantity": ["Um número válido é necessário."]},
  "error": {"code": "validation_error", "issues": [{"field": "quantity", "code": "invalid", "message": "Um número válido é necessário."}]}
}
```

O Core nunca fala com o operador. `_operator_error`
(`shopman/backstage/services/production.py`) traduz `CraftError` e `StockError` na
borda, e os serviços que não passavam por ele (`register_old_dough`,
`authorize_formula_deviation`) passam pelo `_speaks_to_operator`: nada deles vira 500.

| Código do Core | O que o operador lê |
|---|---|
| `COMMITTED_HOLDS` | "Há 12 un. encomendadas para este dia. O plano não pode ficar abaixo disso." No Planejamento, a recusa vem **antes** do Core, como `order_shortage` (409) sem a oferta de forçar, com "Revisar quantidade" e "Ver encomendas" |
| `INSUFFICIENT_MATERIALS` | "Falta insumo para esta quantidade: Manteiga. Revise o número ou peça ao Compras antes de planejar." (o nome do insumo, nunca o SKU) |
| `DOWNSTREAM_DEFICIT` | "Reduzir este lote deixa faltar para os lotes que já estão planejados com ele (Croissant). Reduza esses lotes primeiro." |
| `TERMINAL_STATUS`, `VOID_FROM_DONE`, `INVALID_STATUS`, `STALE_REVISION`, `IDEMPOTENCY_CONFLICT`, `AMBIGUOUS_WORK_ORDER` | conflito (409) com "Atualize o painel" |
| `RECIPE_NOT_FOUND`, `WORK_ORDER_NOT_FOUND` | 404 com "Receita/Lote não encontrado. Atualize o painel." |
| código sem tradução | "Não deu para salvar esta mudança na produção. Atualize o painel e tente de novo."; o código vai para o log (`production.untranslated_craft_error`), para virar tradução |
| `StockError` (qualquer) | "O estoque não aceitou: {a frase do estoque}. Nada foi gravado. Atualize o painel e tente de novo." (sem `[CODIGO]`) |

As duas travas de redução do plano dizem uma frase só. Onde o Core recusaria
(`COMMITTED_HOLDS`), a Produção recusa antes e não oferece "Salvar com
justificativa". Onde só a trava dos pedidos ligados ao lote recusa, a frase é "Há 8 un.
encomendadas neste lote. Para planejar menos, é preciso justificar.", e quem tem
a permissão salva com justificativa. Trava: `shopman/backstage/tests/test_erros_em_portugues.py`.

---

## Hierarquia

```
Exception
├── BaseError (utils)                    # Base com code + message + data
│   ├── CatalogError (offerman)
│   ├── StockError (stockman)
│   ├── CraftError (craftsman)
│   │   └── StaleRevision
│   ├── CustomerError (guestman)
│   └── AuthError (doorman)
│       └── GateError
│
├── PaymentError (payman)                # Base independente com code + context
│
├── OrderError (orderman)                # Base independente com code + context
│   ├── ValidationError
│   ├── SessionError
│   ├── CommitError
│   ├── DirectiveError
│   ├── IssueResolveError
│   ├── IdempotencyError
│   ├── IdempotencyCacheHit
│   └── InvalidTransition
│
└── RefError (orderman/refs)
    ├── RefTypeNotFound
    ├── RefScopeInvalid
    └── RefConflict
```

---

## BaseError (Utils)

**Arquivo:** `packages/utils/shopman/utils/exceptions.py`

Classe base que todas as exceções de domínio dos core apps herdam. Oferece serialização via `as_dict()`.

```python
raise BaseError(code="SOME_CODE", message="descrição", extra_key="valor")
# .as_dict() → {"code": "SOME_CODE", "message": "descrição", "extra_key": "valor"}
```

---

## CatalogError (Offerman)

**Arquivo:** `packages/offerman/shopman/offerman/exceptions.py`
**Base:** `BaseError`
**Propriedade:** `.sku` — extrai SKU dos dados

| Código | Quando ocorre |
|--------|--------------|
| `SKU_NOT_FOUND` | SKU não encontrado no catálogo |
| `SKU_INACTIVE` | Produto existe mas está inativo |
| `NOT_A_BUNDLE` | Tentativa de expandir produto que não é bundle |
| `INVALID_PRICE_LIST` | Listing referenciado não existe |
| `PRICE_LIST_EXPIRED` | Listing expirou |
| `INVALID_QUANTITY` | Quantidade inválida (≤ 0) |
| `CIRCULAR_COMPONENT` | Ciclo detectado na árvore de componentes do bundle |

**Guia:** [offerman.md](../guides/offerman.md)

---

## StockError (Stockman)

**Arquivo:** `packages/stockman/shopman/stockman/exceptions.py`
**Base:** `BaseError`
**Propriedades:** `.available`, `.requested` — quantidades para erros de insuficiência

| Código | Quando ocorre |
|--------|--------------|
| `INSUFFICIENT_AVAILABLE` | Quantidade disponível insuficiente para hold/move |
| `INSUFFICIENT_QUANTITY` | Quantidade insuficiente para operação genérica |
| `INVALID_HOLD` | Hold não encontrado ou em estado inválido |
| `INVALID_STATUS` | Transição de status inválida |
| `INVALID_QUANTITY` | Quantidade ≤ 0 |
| `HOLD_IS_DEMAND` | Tentativa de operação inválida em hold de demanda |
| `HOLD_EXPIRED` | Hold expirou antes da operação |
| `REASON_REQUIRED` | Motivo obrigatório para ajuste de estoque |
| `QUANT_NOT_FOUND` | Quant não encontrado na posição/SKU |
| `CONCURRENT_MODIFICATION` | Conflito de concorrência (optimistic locking) |

**Guia:** [stockman.md](../guides/stockman.md)

---

## CraftError (Craftsman)

**Arquivo:** `packages/craftsman/shopman/craftsman/exceptions.py`
**Base:** `BaseError`

| Código | Quando ocorre |
|--------|--------------|
| `INVALID_QUANTITY` | Quantidade ≤ 0 para work order |
| `TERMINAL_STATUS` | Work order já em estado terminal (DONE/VOID) |
| `VOID_FROM_DONE` | Tentativa de anular work order já concluída |
| `STALE_REVISION` | Conflito de concorrência — revisão esperada não bate |
| `BOM_CYCLE` | Ciclo detectado na árvore BOM de receita |
| `RECIPE_NOT_FOUND` | Receita não encontrada |
| `WORK_ORDER_NOT_FOUND` | Work order não encontrada |

**Subclasse:** `StaleRevision(CraftError)` — levantada com `code="STALE_REVISION"` automaticamente, recebe `(order, expected_rev)`.

**Subclasse:** `RecipeBookError(CraftError)` — inventário de receitas (`RecipeEntry`/`RecipeVersion`, [RECIPE-INVENTORY-PLAN](../plans/completed/RECIPE-INVENTORY-PLAN.md) §5). `data["field"]` carrega o caminho do campo ofensor na fórmula (`items[2].sku`, `parts[0]`).

| Código | Quando ocorre | Na API do backstage (`/api/v1/backstage/recipes/*`) |
|--------|--------------|------|
| `FORMULA_INVALID` | Fórmula fora do schema, rendimento/unidade inválidos, ou a ficha recusou uma linha ao publicar (unidade do cadastro) | 400 com `field` |
| `ITEM_WITHOUT_SKU` | Ingrediente ou parte sem insumo associado ao publicar | 400 com `field` |
| `ENTRY_WITHOUT_SKU` | Receita sem SKU de saída ao publicar | 400 com `field=output_sku` |
| `PART_WITHOUT_FORMULA` | Parte cuja receita não tem versão publicada | 400 com `field` |
| `PART_EXCEEDS_BASE` | Parte leva mais de um ingrediente do que a base declara | 400 com `field` |
| `ANCHOR_EMPTY` | Âncora soma zero; não há como padronizar | 400 com `field=anchor` |
| `VERSION_NOT_DRAFT` | Editar ou publicar versão que não é rascunho | 409 com `error.code=version_not_draft` |
| `ENTRY_ARCHIVED` | Criar versão ou publicar em receita arquivada | 409 com `error.code=entry_archived` |

A tradução vive em `shopman/backstage/services/recipe_book.py` (`RecipeBookServiceError`). Receita ou versão inexistente é 404; leitura por IA sem credencial é 503 e provedor em falha é 502 (o mesmo mapeamento do assist do catálogo).

**Guia:** [craftsman.md](../guides/craftsman.md)

---

## CustomerError (Guestman)

**Arquivo:** `packages/guestman/shopman/guestman/exceptions.py`
**Base:** `BaseError`

| Código | Quando ocorre |
|--------|--------------|
| `CUSTOMER_NOT_FOUND` | Cliente não encontrado pelo ref |
| `ADDRESS_NOT_FOUND` | Endereço não encontrado para o cliente |
| `DUPLICATE_CONTACT` | Contato (telefone/email) já associado a outro cliente |
| `INVALID_PHONE` | Telefone não passou na validação (formato E.164) |
| `MERGE_DENIED` | Merge de clientes negado (requer validação prévia) |
| `CONSENT_NOT_FOUND` | Registro de consentimento não encontrado |
| `LOYALTY_NOT_ENROLLED` | Cliente não está inscrito no programa de fidelidade |
| `LOYALTY_INSUFFICIENT_POINTS` | Pontos insuficientes para resgate |

**Guia:** [guestman.md](../guides/guestman.md)

---

## AuthError (Doorman)

**Arquivo:** `packages/doorman/shopman/doorman/exceptions.py`
**Base:** `BaseError`

| Código | Quando ocorre |
|--------|--------------|
| `TOKEN_INVALID` | Bridge token inválido, expirado ou já usado |
| `CODE_INVALID` | Código de verificação incorreto ou expirado |
| `RATE_LIMIT` | Limite de taxa excedido (muitos códigos/tentativas) |
| `GATE_FAILED` | Gate genérico falhou (via `GateError`) |

**Subclasse:** `GateError(AuthError)` — levantada com `gate_name` e `code="GATE_FAILED"`. Usada pelos gates individuais.

**Guia:** [doorman.md](../guides/doorman.md)

---

## PaymentError (Payman)

**Arquivo:** `packages/payman/shopman/payman/exceptions.py`
**Base:** `Exception` (independente de `BaseError`)
**Construtor:** `__init__(code, message, context=None)`
**Serialização:** `.as_dict()` → `{"code": "...", "message": "...", "context": {...}}`

| Código | Quando ocorre |
|--------|--------------|
| `INTENT_NOT_FOUND` | Intent não encontrado pelo ref |
| `INVALID_TRANSITION` | Transição de status não permitida |
| `ALREADY_CAPTURED` | Intent já foi capturado |
| `ALREADY_REFUNDED` | Intent já foi totalmente reembolsado |
| `AMOUNT_EXCEEDS_CAPTURED` | Refund maior que o capturado |
| `CAPTURE_EXCEEDS_AUTHORIZED` | Capture maior que o autorizado |
| `INTENT_EXPIRED` | Intent expirado |

---

## OrderError (Orderman)

**Arquivo:** `packages/orderman/shopman/orderman/exceptions.py`
**Base:** `Exception` (independente de `BaseError`)
**Construtor:** `__init__(code, message, context=None)`

### ValidationError

| Código | Quando ocorre |
|--------|--------------|
| `missing_sku` | SKU ausente no item |
| `invalid_qty` | Quantidade inválida |
| `unsupported_op` | Operação não suportada pelo canal |

### SessionError

| Código | Quando ocorre |
|--------|--------------|
| `not_found` | Sessão não encontrada |
| `already_committed` | Sessão já foi commitada |
| `already_abandoned` | Sessão já foi abandonada |
| `locked` | Sessão está travada para edição |

### CommitError

| Código | Quando ocorre |
|--------|--------------|
| `blocking_issues` | Issues bloqueantes não resolvidas |
| `stale_checks` | Checks de pré-commit desatualizados |
| `missing_check` | Check obrigatório não executado |
| `hold_expired` | Hold de estoque expirou durante commit |
| `already_committed` | Sessão já commitada |

### DirectiveError

| Código | Quando ocorre |
|--------|--------------|
| `no_handler` | Nenhum handler registrado para o tópico |
| `handler_failed` | Handler falhou durante execução |

### IssueResolveError

| Código | Quando ocorre |
|--------|--------------|
| `issue_not_found` | Issue não encontrada na sessão |
| `no_resolver` | Nenhum resolver registrado para o tipo |
| `action_not_found` | Ação de resolução não encontrada |
| `stale_action` | Ação de resolução desatualizada |
| `resolver_error` | Erro durante resolução |

### IdempotencyError

| Código | Quando ocorre |
|--------|--------------|
| `in_progress` | Operação idempotente já em execução |
| `conflict` | Conflito de chave de idempotência |

### IdempotencyCacheHit

Não é erro — controle de fluxo. Contém `cached_response` com resultado anterior.

### InvalidTransition

| Código | Quando ocorre |
|--------|--------------|
| `invalid_transition` | Transição de status não permitida |
| `terminal_status` | Pedido em status terminal, não aceita transições |

**Guia:** [orderman.md](../guides/orderman.md)

---

## RefError (Ordering — Refs)

**Arquivo:** `packages/orderman/shopman/ordering/contrib/refs/exceptions.py`
**Base:** `Exception`

| Exceção | Quando ocorre |
|---------|--------------|
| `RefTypeNotFound(slug)` | Tipo de referência não registrado |
| `RefScopeInvalid(missing_keys, ref_type_slug)` | Chaves de escopo ausentes na referência |
| `RefConflict(ref_type_slug, value, existing_target_kind, existing_target_id)` | Referência já aponta para outro alvo |

---

## Padrão de Uso

```python
from shopman.stockman.exceptions import StockError

try:
    stock.hold(sku="PAO-FR", qty=10)
except StockError as e:
    if e.code == "INSUFFICIENT_AVAILABLE":
        print(f"Disponível: {e.available}, Pedido: {e.requested}")
    print(e.as_dict())
    # {"code": "INSUFFICIENT_AVAILABLE", "message": "...", "available": 5, "requested": 10}
```
