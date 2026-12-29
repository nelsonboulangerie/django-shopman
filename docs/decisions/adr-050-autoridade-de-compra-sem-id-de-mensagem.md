# ADR-050 — Autoridade de compra sem identificador de mensagem: sacola em valor absoluto, fechamento pelo código do orçamento

**Status:** Aceito; emendado por ADR-054
**Data:** 2026-11-20
**Escopo:** `shopman/storefront/concierge/service.py` (`_claim`, `assert_turn_authority`), `tools.py` (`_guard`, `review_order`, `place_order`, `_code_confirmation`), `effect_authority.py` (`lock_turn_authority`), `turn_outcome.py` (`collapse_repeats`)
**Origem:** WP-11 de `docs/plans/completed/CONCIERGE-PLANO-DE-ACAO.md` (corte C6 revertido pelo dono em 16/11: "quero que a Concierge consiga montar o pedido do cliente NA CONVERSA"); compromisso DEV-2026-027

---

## Contexto

O ManyChat entrega a mensagem do WhatsApp **pelo menos uma vez**, sem identificador imutável
e sem horário verificado (`docs/guides/whatsapp-concierge.md`, "Ausência de ID de mensagem").
Um reenvio técnico é indistinguível de o cliente repetir a frase, e não há prova de que um
"sim" veio depois de um resumo. Por isso o contrato de hoje fecha toda mudança: com o
ingresso nesse estado (`_limited_event_assurance`), `_commercial_authority` é falso e
nenhuma ferramenta que muda sacola, pedido ou inscrição roda.

Isso impede o pedido na conversa (WP-12 a WP-14). O plano recomendava dois níveis de
autoridade; este ADR atacou o desenho antes de aceitar.

## Decisão

### 1. Autoridade de sacola (`_cart_authority`)

Concedida no claim quando **o cliente é verificado** (`binding.identity_assurance ==
"verified_customer"`) e **a conexão não é só leitura** (`SHOPMAN_CONCIERGE["read_only"]` e a
opção `read_only` da conexão), mesmo sem identificador de mensagem.

Vale para `set_item`, `set_fulfillment`, `review_order` e, com a prova do item 2,
`place_order` (`tools.CART_TOOLS`). Essas mudanças são reversíveis e em **valor absoluto**:
`set_item(sku, 4)` repetido dá 4, não 8.

**Furo achado e fechado.** O valor absoluto não basta: "mais 2" é relativo, e o leitor o
converte em absoluto contra a sacola de agora. Um reenvio de "mais 2" lido depois da
primeira aplicação viraria 6. Defesa: no mesmo lote não respondido, **mensagens idênticas
seguidas valem um comando** (`turn_outcome.collapse_repeats`, só com o ingresso limitado).
Nada é descartado: as duas ficam na transcrição, como o guia exige ("nenhum hash de contato
+ timestamp é usado para descartar mensagens"). O reenvio do provedor chega em segundos,
dentro do mesmo lote (o turno espera `dispatch_delay_seconds` e reivindica todas as
entradas sem resposta).

**Risco que fica, escrito:** um reenvio técnico que chegue DEPOIS de um turno inteiro
(resposta já enviada) é lido como o cliente repetindo a frase. É a mesma ambiguidade de
hoje para qualquer resposta; na sacola, o resumo mostra o total a cada mudança e o
fechamento (item 2) só acontece com o código, então o erro aparece antes de virar pedido.

### 2. Fechamento pelo código do orçamento

`place_order` com a autoridade completa (identificador verificado) segue como está: o "sim"
com horário verificado depois do resumo (`tools._confirmation`).

Sem ela, **só o código do orçamento confirma** (`tools._code_confirmation`):

- `review_order` devolve `quote_code`, quatro dígitos tirados do `quote_token`
  (`tools.quote_code`). O token muda quando a sacola, a entrega ou o pagamento
  mudam, então o código também muda;
- o resumo diz: "Responda ‘confirmo 4821’ para registrar.";
- aceitos: `4821`, `confirmo 4821`, `confirmar 4821`, `sim 4821`, `sim, confirmo 4821`.
  Toda mensagem depois do resumo tem de ser essa confirmação; outra fala no meio invalida,
  como já acontece no `_confirmation`.

**Furo achado e fechado.** Um "sim" sozinho não serve: o cliente pode responder "sim" ao
resumo v1 enquanto a casa já mandava o v2, e sem horário verificado o "sim" chega depois do
v2 e confirmaria o que o cliente não viu. Com o código, o "confirmo" do v1 carrega o código
do v1 e não confirma o v2.

**Repetição:** a mesma confirmação entregue duas vezes gera **um** pedido e **um** Pix, pelo
`quote_token` (`run_idempotent_mutation`, inalterado).

### 3. O que continua exigindo a autoridade completa

`add_to_order` (mexe em pedido já feito), `send_web_link` (copia a sacola para o site) e
`notify_when_available` (registra consentimento). Fora do WP-11.

### 4. A guarda do N2 não enfraquece

`effect_authority.lock_turn_authority` ganha `level`: o pedido fechado pelo código passa o
nível da sacola. A **posse** (cerca do turno, transferência à equipe, claim vencido,
identidade trocada) é reconferida igual, na transação do efeito (#2625).

### 4. A identidade por esse ingresso vem do provedor, pelo assinante (emenda de 21/11/2026)

A autoridade de sacola pede o vínculo `verified_customer`, mas o `run_turn` pulava a
identificação no ingresso sem identificador de mensagem (guarda de 12/09/2026): pelo ManyChat,
o vínculo verificado nunca nascia e a sacola não abria para ninguém. Medido no banco de produção
em 21/11/2026: o vínculo ativo do número do dono estava em `configured_transport`, sem cliente.

A identificação passa a rodar nesse ingresso com uma condição: **o perfil que veio no corpo da
mensagem não entra** (`profile={}`). Pelo ManyChat, quem identifica é o `getInfo` do assinante
(`ManychatIdentityBridge`): o telefone verificado pelo WhatsApp casa com o cadastro do cliente.
O assinante é o do vínculo, autenticado pela chave do ingresso; o que o ingresso não prova é a
identidade e a hora de cada mensagem, e isso continua tratado pelos itens 1 a 3. A autoridade
COMERCIAL continua falsa nesse ingresso, e a de sacola respeita o só leitura.

### 5. Alterar o pedido já feito pelo código da prévia (emenda de 24/11/2026, OC-11)

Trocar a data ou o horário, tirar um item e trocar o endereço de um pedido já feito
(`tools.amend_order`, `concierge/order_amendment.py`) passam a valer com a autoridade de
sacola, pela mesma prova do item 2: a prévia mostra o efeito (horário, item, endereço, taxa,
total) e o código tirado dela (`quote_code` sobre o hash do `order_edit.plan`); só
"confirmo NNNN" aplica. A confirmação recalcula a prévia com o pedido travado: se mudou
(outra edição, outro preço, outra taxa), o código antigo não aplica e a prévia nova sai com
outro código (X5). A mesma confirmação de novo não aplica outra vez (X4). O item 3 continua
valendo para `add_to_order`, `send_web_link` e `notify_when_available`.

Pedido com o Pix aberto e nada pago (decisão do dono, 24/11/2026): a alteração que muda o
valor troca o Pix. Depois do código, a Nice pergunta ao gateway se o Pix já foi pago; com o
pedido e os pagamentos travados, o `order_edit.edit(reissue_open_pix=True)` cancela o Pix
aberto no gateway por último e `payment.initiate` abre um novo pelo valor novo, em mensagem
própria. Pago no meio, o pagamento vale e a alteração vai à equipe; cancelamento recusado
no gateway, nada muda. Nunca um estorno silencioso.

### 6. O "sim" do motor no lugar do código (emenda de 24/11/2026)

O pedido pelo motor do framework (DEV-2026-080) fecha com "Posso registrar?" e "sim", frase aprovada pelo dono
em 23/11 no lugar do código. O motor prende esse "sim" aos termos que o cliente viu: a concessão
(`AuthorizationGrant`), o hash dos termos, a revisão da sacola (`Session.rev`) e a época de posse. A guarda do
Core confere tudo isso dentro do sítio de efeito, na mesma transação do registro. Sem esta emenda, a guarda da
seção 2 recusava o "sim" (`confirmation_required`, medido em 24/11), porque ele não é o código do resumo.

- **A casa aceita a confirmação do motor no lugar do código**, e só dentro do sítio de efeito do motor
  (`effect_site._place_by_engine`, `tools.engine_confirmed`). Fora dele, o código da seção 2 continua sendo a
  única confirmação. (Emendado em 29/12/2026: vale também no turno novo, seção 7.)
- **A confirmação é presa à revisão da casa feita no próprio efeito**, depois da guarda do Core
  (`EngineConfirmation.quote_token`).
- **Sacola mudada depois da oferta sobe a revisão**: a guarda do Core recusa o "sim", e a Nice diz o total novo
  para o cliente conferir. Nada é registrado.
- **A concessão vale uma vez.** O registro é uma mutação única pela concessão (`concierge.engine_grant`). O
  mesmo comando repete o mesmo pedido; outro comando com a mesma concessão é recusado
  (`confirmation_used`) antes de chegar à casa.
- **"Sim" sem a oferta no ar** não gera concessão, e nada é registrado.

### 7. O "sim" do turno novo (emenda de 29/12/2026, [ADR-054](adr-054-emenda-constituicao-da-concierge.md))

O turno novo (`shopman/shop/conversational/turn`, ligado em `concierge/turn_run.py` pelo #6174) atende no lugar do
motor do framework, e o "sim" dele vale pela mesma confirmação (`tools.engine_confirmed`), agora também fora do sítio
de efeito da seção 6 (`turn_cart._do_place_order`). É o artigo
[2b.5](../constitution.md#2b5-o-sim-vale-para-o-que-ele-viu) na prática.

- **O "sim" é preso ao resumo que o cliente viu.** O resumo entregue fica na memória do turno, com o que ele mostrava.
  No "sim" o código refaz a revisão da casa e só registra se ela mostrar o mesmo; se algo mudou, mostra o novo e pergunta
  de novo. Resumo que não chegou ao cliente, ou de antes da volta da equipe, não vale.
- **A confirmação é presa à revisão da casa feita no próprio registro** (`EngineConfirmation.quote_token`), como na
  seção 6: a porta do pedido confere sacola, preço, estoque e horário na hora.
- **Vale uma vez.** Registrada, a sacola fecha: um segundo "sim" não tem o que registrar.
- **O que muda com a autoridade não muda.** Com a de sacola (a mensagem do ManyChat não traz identificador), o turno
  monta a sacola, registra e cobra. Cancelar, dar desconto e acrescentar item a pedido feito seguem exigindo a completa
  (seção 3): a conversa vai para a equipe, com uma frase que diz isso.

## Consequências

- O pedido na conversa fica possível com o ManyChat de hoje, sem esperar identificador.
- **O cliente digita o código para confirmar** ("confirmo 4821"). O dono escolheu um botão
  "Confirmar pedido" (20/11/2026: "botao 'confirmar pedido' ok"), mas a documentação do
  ManyChat não o entrega no WhatsApp: resposta rápida não existe lá ("Quick Reply buttons
  are not supported by WhatsApp and Telegram channels"), os botões aceitos (`url`, `flow`,
  `node`) não levam payload, e o `dynamic_block_callback`, o único que leva o payload ao
  servidor, só está documentado para o Messenger. Por isso o texto com o código é a forma
  principal.
- **Ensaio do botão no número do dono (21/11/2026, #2926): recusado.** Duas tentativas com
  `concierge_button_probe`, e o ManyChat devolveu HTTP 400 `provider_rejected` nas duas
  (ensaio `ff3160e9454f`, código de teste 6473; ensaio `2247268e7826`, código 2817). A
  segunda foi dentro da janela de 24 horas, então a recusa é do botão no WhatsApp, não da
  janela. Nenhum clique chegou. **Fica o texto "confirmo NNNN" como forma única**; o botão
  só volta se o ManyChat passar a documentar o `dynamic_block_callback` no WhatsApp, e aí o
  mesmo comando refaz o ensaio (ele confere a janela antes e explica a recusa).
- **Contorno descartado:** gravar o código num campo do contato e o botão `flow` lê-lo no
  clique. O flow lê o valor de agora, então o botão de um resumo antigo confirmaria o
  orçamento novo, que é o furo que o código fecha.
- Se o ManyChat um dia entregar identificador verificado, o caminho de hoje
  (`_confirmation` com "sim") volta a valer sozinho, sem código.

## Alternativas descartadas

- **"sim" com o servidor contando a ordem de chegada.** O horário de chegada ao servidor
  não é o horário em que o cliente escreveu; o furo do item 2 continua.
- **Botão do ManyChat com o token no retorno, hoje.** Seria a prova mais limpa e é a escolha
  do dono, mas o WhatsApp do ManyChat não documenta botão com payload (ver Consequências).
  O ensaio de 21/11/2026 confirmou: o ManyChat recusa o botão no WhatsApp (HTTP 400).
- **Descartar mensagens repetidas por hash.** Proibido pelo guia: perde a repetição
  legítima do cliente.
