# O turno: dez passos, tetos, queda sem modelo e ambientes

> **Estado:** vigente
> **Dono:** F7

Responde: os passos do turno, os tetos, a queda sem modelo, os ambientes `test`, `shadow` e
`live`, e como um movimento entra no laço. A fonte é o código:
`conversational_commerce/engine/` e `conversational_commerce/testing/journeys/`.

Derivado de: v2 5.3 e 5.8 e o plano do framework, seção 3.7.

## 1. `Engine.turn(ctx, raw) -> TurnResult`

`Engine(ports, profile, rules, formatters, resolve_content)` roda sobre as oito portas (F3).
Os dez passos da v2 5.3:

| # | Passo | O que o código faz |
|---|---|---|
| 1 | Receber | `workflow.receive`: grava e deduplica **antes** de qualquer trabalho (duplicata devolve `duplicate` e nada mais acontece). A rajada (`raw` como lista de bolhas) é **uma** fala: o turno lê, decide e responde uma vez (spec 04, seção 7). Liga ao episódio pela correlação (F4); sem episódio aberto, abre um |
| 2 | Portão sem modelo | Cortesia pura (regra local) não chama modelo. A regra local de risco já soma os atos dela |
| 3 | Entender | A porta de modelo, se há orçamento e ela responde, com o contexto da conversa (`reading_context`: a pergunta do turno anterior, os atos que a respondem pelo `FULFILLS_CONDITIONS` dos movimentos, as condições abertas e as últimas falas até o teto `reading_context_turns` do perfil; ADR-051); senão, a regra local. Ato fora da lista fechada (`ACTS`) vira `unknown`, e a queda é registrada (K05). O risco local **soma** atos, e o modelo nunca os tira |
| 4 | Montar o snapshot | Antes, a conferência de coerência (ADR-051), ligada pelo perfil (`max_adjudications_per_turn`): com uma pergunta no ar, a leitura que não a responde nem muda de assunto (`coherence`: `suspect`), e, com ou sem pergunta no ar, leitores que discordam em ato, vão ao verificador (`model.adjudicate`, `plan_conference`); na dúvida (`in_doubt`), a necessidade só pergunta "é isso?" (`ask_clarification.confirm_reading`: a candidata que responde à pergunta, ou a leitura do leitor sem pergunta no ar), e o "sim" seguinte aplica a leitura; com pergunta e sem leitura que a responda, os termos voltam e repetem a pergunta do fechamento. Necessidades (uma por ato), leituras alternativas, a pergunta no ar do turno anterior, fatos lidos ao vivo com teto de passos. Nada é gravado aqui: nenhuma transação fica aberta enquanto se chama modelo ou porta |
| 5 | Decidir | Cada movimento registrado propõe para cada necessidade; `policy.decide` (F5) escolhe |
| 6 | Autorizar e executar | Concessão, comando gravado com a intenção de execução, guarda e recibo (`08-effect.md`); os compromissos dos movimentos que prometem, com a equipe chamada (`09-commitments.md`); recusa refaz a decisão, ligada à anterior |
| 7 | Dizer e verificar | `reply.compose` (F6): molde preenchido pelo lastro e verificação de saída |
| 8 | Gravar numa transação | `commit_transition` com comparar e gravar. Gravam juntos o episódio novo, o evento, o entendimento, o snapshot, a decisão, o plano de resposta, o snapshot depois do turno (a pergunta no ar) e a intenção de envio na caixa de saída. Conflito de versão devolve `superseded`, e a decisão sobre versão que mudou não é executada |
| 9 | Enviar e registrar a exposição | `channel.send` com a chave `send:<decision_id>`, a mesma da intenção na caixa de saída: o trabalhador que a consumir depois não reenvia. Em `shadow` não há envio (seção 4). Mensagem segurada não sai. Turno revogado por fala nova (`interrupted()`) não envia |
| 10 | Retomar esperas | `TurnResult.due_waits`: as esperas do episódio já vencidas, para quem agenda |

**Uma transição por gravação.** O episódio sobe uma versão por gravação, pela máquina (F4) quando o
estado muda: `question_sent` quando se pergunta e `evidence_arrived` quando a resposta chega.
Turno sem mudança de estado também sobe a versão, e o registro aponta o evento que o causou.
O turno com efeito grava duas vezes (F8): antes do efeito, com a intenção de execução, e no
fim, com o recibo e a resposta.

**A pergunta no ar** sai do snapshot gravado **depois** do turno (`dialogue_state`) e é lida no
turno seguinte por `store.latest_record`. Um "sim" só se liga a ela na mesma época de posse
(F4, K29).

**Qual item o cliente quis** (O2 da reconstrução). O leitor devolve o trecho dito (`mention`) e, numa
mudança de sacola, como ela muda (`change`: `set`, `add`, `remove`, `remove_all`, `swap`), nunca o item. No
passo 4, antes dos fatos, o motor lê `commerce_read.resolve_reference` uma vez por trecho (um passo do teto
cada) e decide em `engine.reference`, nesta ordem: um candidato só é ele; vários, o que a conversa já citou
(na sacola, ou em `dialogue_state.recent_item_refs`); nenhum na conversa, o padrão da casa (linha
`reference.house_defaults`, `{key: ref}`); senão, `ask_clarification.which` entre eles (até três; mais,
`ask_clarification.more`). Nenhum candidato não é dúvida de leitura: o catálogo não tem o que foi dito, e o
`inform_limitation.not_on_menu` diz isso com as palavras do cliente (fato `unmatched.<need_id>`), sem
perguntar de novo. Com a sugestão da porta, a pergunta é a confirmação da leitura com o item sugerido
(`ask_clarification.did_you_mean`, "Você quis dizer X?", ou `ask_clarification.not_on_menu_offer`, "não temos;
temos X, quer?"): o "sim" aplica o mesmo ato com o item, e o motor nunca troca sozinho. A diferença dita vira o resultado pela sacola da mesma leitura; sem ela, fica
`relative`, e a mudança, inelegível. Fonte que falha deixa a necessidade sem item (`reference_failed:<código>`).

## 2. Tetos e queda sem modelo

`TurnBudget` vem de `profile.limits`: passos (cada leitura de porta e cada chamada de
modelo), chamadas de modelo e gasto. Estouro nunca derruba o turno:

- modelo sem orçamento, ou fora do ar, cai para a regra local (`model_budget_exhausted`,
  `model_failed:<código>`);
- leitura sem passo restante vira fato `Unknown`, que não vira frase (`steps_exhausted:<o quê>`);
- custo de modelo desconhecido fica registrado (`model_cost_unknown`) e nunca conta como zero
  (N21).

Tudo vai para `TurnResult.fallbacks`. O perfil de teste tem zero chamada de modelo: o turno de
teste atende sempre pela regra local, pior porém certo.

## 3. Movimentos registrados

`engine/moves/<movimento>.py`, um módulo por movimento, descobertos pelo nome (sem lista
central). Cada módulo define:

- `MOVE`, igual ao nome do módulo e presente no catálogo;
- `TEMPLATES`, os moldes de que precisa;
- `propose(state, need)`, que devolve a candidata com a `Situation` ou nada;
- `reply(state, need)`, que devolve a parte da resposta.

O F8, o F9 e o F10 acrescentam módulos sem editar o laço.

O ato `choose_fulfillment` (o cliente diz quando e como recebe) está na lista fechada, entre
os de mudança. A leitura traz qualquer subconjunto de `date` (`AAAA-MM-DD`), `mode` (`pickup`
ou `delivery`) e `time` (`HH:MM`), com `relative: true`
quando o que se disse não é absoluto. "Amanhã às 16h" chega resolvido pelo leitor contra o
relógio confiável (`date` e `time`); dia ou hora relativos não se aplicam (`08-effect.md`,
seção 6). Na regra local de teste, `pick up` e `deliver` somam o ato, sem campos.

O ato `choose_payment` (o cliente diz como paga, `{method}`) também é de mudança; o valor tem de
ser uma das opções do canal (`commerce_read.requirements`). Na regra local de teste, `pay by`/`pay with`
soma o ato, sem campos.

O ato `give_address` (a fala traz o endereço da entrega) é de mudança e NÃO tem campo: quem lê só
marca o ato, e o endereço se lê no sistema de registro pela referência protegida da fala (o turno
guarda a `content_ref` do evento no estado). Leitura com campo é inelegível
(`address_not_by_reference`). Na regra local de teste, `deliver to`/`my address is` soma o ato.

**O fechamento que pergunta volta aos termos.** Quando o `present_terms` pergunta por uma condição
obrigatória ausente, o estado de diálogo guarda o fechamento pendente (`terms_closing`: o carrinho e a
época do episódio; outro carrinho ou outra época não o herdam, e o "não" do cliente o encerra). No
turno seguinte, a mudança material que dá certo (a forma escolhida, o endereço dado) pede os termos de
novo, como a mudança com termos no ar (`changed_under_offer`): o `present_terms` pergunta a próxima
condição ou apresenta os termos, sem o cliente repetir "pode fechar". Termos apresentados com a
pergunta de confirmação tiram o fechamento pendente do ar.

**"Tem X?" à venda pergunta quantos (D-046).** Quando a fala pergunta por um item só, ele está à venda
e o sujeito tem carrinho, o `inform` confirma e pergunta a quantidade (`inform.item_available_ask`,
`inform.item_available_from_ask`). O estado de diálogo guarda a pergunta por um turno
(`item_quantity_question`: o item e a época), e o leitor a recebe como `PendingQuestion(kind="quantity")`.
O `change_quantity` lido sem item no turno seguinte ("2") ganha o item da pergunta. Não é iniciativa
comercial: é o passo seguinte do que o cliente pediu.

**A oferta da equipe fica no ar um turno (O7, D-045).** Quando a resposta diz
`inform_limitation.offer_team` ("posso chamar a equipe"), o estado de diálogo guarda a oferta
(`team_offer_question`: a época), e o leitor a recebe como `PendingQuestion(kind="team_offer")`. O "sim"
do turno seguinte vira `request_human` (quem atende é o `handoff`); o "não" é resposta
(`acknowledge.got_it`). Outra fala descarta a oferta. A cortesia distingue o cumprimento
(`acknowledge.greeting`) do agradecimento (`acknowledge.thanks`): "oi" nunca é respondido com "obrigado".

**Pagar de novo e remontar o pedido vencido (OC-12).** `pay_again` vira `repay_order` (A2), com o sujeito
como alvo: o domínio escolhe o pedido que espera pagamento e diz o desfecho no recibo (`outcome`, um da lista
do movimento, com o pedido e as formas citadas). Cada desfecho tem o seu molde; desfecho fora da lista é a
limitação. O recibo pode oferecer o próximo ato (`offers`): o estado de diálogo guarda a oferta por um turno
(`effect_offer`: o ato e a época), e o "sim" seguinte é esse ato. O pedido vencido sem pagamento oferece
`repeat_order` (A2), que remonta o pedido no carrinho e não faz pedido: o fechamento é o de sempre. O recibo
também pode dizer que o efeito resolveu um ato da mesma fala (`settles`): "o pix não veio, manda outro" é
pedido e, pela regra de risco, reclamação; com a cobrança refeita, a limitação da reclamação não se diz.

**Indisponível oferece uma alternativa relevante (D-043).** Quando o item perguntado está indisponível e
a porta declara `substitutes`, o motor confere a promessa da primeira alternativa que cabe hoje (nunca um
item já perguntado na mesma fala) e deriva a necessidade `offer_substitute`, que só o `recommend` atende,
sob a restrição de conselheiro. O substituto dito conta no limite do episódio
(`unsolicited_initiatives`: a época e a contagem). Sem alternativa relevante, a resposta é só
"indisponível".

**A condição que se responde com sim ou não.** O movimento que cumpre uma condição pode declará-la
respondível por sim ou não (`ANSWERS_CONDITIONS`; hoje `set_delivery_address` declara
`delivery_address_saved`, "entregamos no endereço do cadastro?"). Quando o `present_terms` faz essa
pergunta, o estado de diálogo guarda a pergunta no ar, o código e a opção OFERECIDA
(`terms_condition_question`). O "sim" (`answers_condition`) só vale se responder a essa pergunta, e só
para o movimento que declara o código: o comando leva a referência oferecida (a que o cliente viu, com o
resumo do endereço), nunca a que o fato diria depois, e volta aos termos como a mudança material. O
"não" (`declines_condition`) não desiste do pedido: o `present_terms` pergunta pelo que falta sem a
opção (`present_terms.needs_<código>_declined`). O "não" com outra mudança na mesma fala ("não, o do
trabalho") é correção: ganha a mudança, e nem a recusa nem a desistência valem. A forma de pagamento
não é condição de sim ou não: o "sim" à pergunta da forma não escolhe nada.

Movimentos do F7: `acknowledge`, `inform`, `cover_readings`, `inform_limitation` e
`ask_clarification`. O F8 acrescentou os de efeito (`08-effect.md`, seção 6), e o F9 os de
compromisso (`09-commitments.md`, seção 4), e o F10 a recomendação (`10-outcomes.md`, seção 1).
`inform_limitation` cobre o pedido de mudança que
nenhum movimento elegível faz, a reclamação sem caso possível, o pedido de pessoa sem fila, e a
consulta cujo fato está desconhecido sem verificação possível (desconhecido não vira frase). Numa mudança
ambígua ele não é proposto: pergunta-se antes, porque ainda não se sabe o que foi pedido.

**A passagem entre os canais da casa (OC-18).** O leitor dá o ato: `ask_other_channel` (ver ou seguir no
outro canal, "quero ver no site"), `ask_this_channel` (seguir aqui, trazendo a sacola de lá; `cart: true`
quando a fala nomeia a sacola) ou `decline_other_channel` (só recusa o outro canal). Nenhuma lista de palavras
decide no meio do turno: as palavras da casa são só a leitura de queda. O fato `cart_elsewhere` é lido uma vez por
turno (`commerce_read.cart_elsewhere`, um passo do teto), só quando a porta declara a operação. O link é o
`send_link`; trazer é o `bring_cart`, só com `can_bring`; recusar o outro canal nunca traz nada, e o `inform`
diz onde a sacola está ou mostra a daqui (os termos cotados para dizê-la, não termos a confirmar). Sem pedido,
quando a sacola é a que ESTA conversa mandou e foi aceita lá (`moved_from_here`), o motor deriva a necessidade
`cart_elsewhere_notice`, que o `inform` responde uma vez por sacola (`cart_elsewhere_told`: a referência dela, no
estado de diálogo), antes da resposta do turno, ou depois dela quando o turno é só cortesia. A sacola que o cliente
montou lá sozinho não se anuncia sem pedido.

A pergunta frequente (`ask_info`, O5) é consulta como as outras: o leitor devolve o assunto (`topic`), o
fato é `knowledge.<assunto>` (a primeira resposta da `commerce_read.knowledge`) e o `inform` responde pelo
molde `inform.faq`, que cita o texto do fato inteiro (o modelo não redige, v2 4.6). Sem resposta aprovada
(`not_found`) ou sem a operação (`not_supported`), a casa verifica com a equipe (`verify_with_staff`); a fonte
fora (`source_failed`) é limitação. O horário e o fechamento excepcional nunca vêm de `knowledge`: são do
relógio da casa (`clock.business_hours`, `ask_hours`; com o dia perguntado no campo `date`, o expediente daquele dia, `clock.hours_on`, nunca o de agora). Na resposta, os termos e a pergunta deles fecham a mensagem: o que se combinou no turno (pagamento, recebimento) vem antes.

A situação do pedido (`ask_order`: "saiu?", "falta pagar?", "cadê meu pedido?") é consulta de fato pessoal. O
fato é `orders`: os pedidos do sujeito (`commerce_read.subject_orders`, o mais novo primeiro, titularidade da
porta), cada um pelo `read_order`; com o código dito (`order`), só ele, e o código que não é do sujeito dá a lista
vazia com `asked` (nunca o pedido de outro). Um pedido que não se lê faz o fato todo desconhecido, e a fonte fora
nunca vira "nenhum pedido". O `inform` responde pelo molde `inform.orders` (a casa diz cada linha pelo formatador
`orders`), no degrau da regra `inform.personal.order` do perfil. Com a sacola do sujeito aberta e com linha,
sem código dito, a pergunta é a sacola de agora (`ask_order` cota a sacola antes de ler os pedidos, molde
`inform.cart_now`), mas só no degrau da regra da sacola (`inform.personal.cart`, ou a geral): abaixo dele, a
resposta é a dos pedidos.
Três consultas que protegem antes de vender (pré-requisito do O7). "Com quem eu falo?" (`ask_identity`) lê a
política `identity` e responde por `inform.identity`: a automação da casa, pelo nome dela, nunca uma pessoa. A
pergunta de alergia (`ask_allergen`) lê `safety.<item|house>` pela `commerce_read.safety`, com a preocupação
como foi dita (`concern`) e o item resolvido pelo trecho (`engine.reference`); o aviso que cobre a preocupação
responde por `inform.safety*` (o aviso inteiro e a oferta da equipe, com os alérgenos declarados do item antes,
ou a falta de lista; nunca "sem alérgeno"), e a oferta fica no ar como a da limitação (`TEAM_OFFER_TEMPLATES`): o "sim" seguinte chama a equipe. O que o aviso não cobre, a casa sem aviso e a fonte fora vão a uma
pessoa (`handoff`, motivo `risk`), nunca à promessa de verificar depois. O assunto de outra mesa
(`business_inquiry`, com a mesa em `desk`) vai à equipe pelo `handoff`, com o motivo `desk_<mesa>` no
`HandoffRequest`, e o canal o leva ao lugar certo.

[DECIDIDO] A carga dos módulos não usa `import_module` com nome livre, que o K38 reprova. Ela
carrega o arquivo `engine/moves/<nome>.py` pelo caminho e recusa qualquer arquivo fora desse
diretório. Todo arquivo ali é do pacote e passa pelo AST do K38.

## 4. Ambientes (v2 5.8)

- `test`: adaptadores falsos; recibo marcado `test` nunca vale como prova de operação real.
- `shadow`: o turno decide e planeja a resposta sobre a entrada real, e grava o turno, mas
  **não** escreve na porta de comércio nem na de equipe, **não** envia e não deixa intenção de
  envio (K36).
- `live`: envia.

## 5. Texto é dado (N23)

- O texto do cliente chega ao modelo só por referência protegida (`content_ref`), com a lista
  fechada de atos e a classe de dado `redacted`. O pedido não leva perfil, identidade nem
  autoridade (K25).
- Texto lido do catálogo entra na resposta só como valor travado de um espaço, com lastro, e
  nunca em pedido ao modelo (K26).
- Nada do que chega muda o perfil, a identidade ou o catálogo de movimentos.

A resposta da equipe entra como fato com autoria e validade (`Known`, fonte `staff:<quem>`), lida
pela porta de equipe (`promote_answer`), e vai à resposta como qualquer fato: valor travado de
um espaço, nunca em pedido ao modelo (`09-commitments.md`, seção 5).

## 6. Jornadas de referência (`testing/journeys/`)

São dados roteirizados: cada passo traz a mensagem, o que o leitor roteirizado
(`ScriptedModel`) entende dela, os movimentos esperados, trechos do texto e o estado do
episódio. `run_journey(engine, ctx, steps)` devolve o que divergiu (vazio é verde), e um
adaptador roda a mesma jornada sobre as portas dele.

- **J1** · pergunta de produto respondida com fato. Preço com lastro e horário com lastro. Com
  a fonte do item fora, a resposta é a limitação, nunca um preço inventado.
- **J2** · pedido ambíguo esclarecido. Uma mudança com duas leituras pergunta "Item A ou Item
  B?" e o episódio vai a `waiting_input`. O "sim" seguinte se liga à pergunta e o episódio volta
  a `active`. Uma consulta com duas leituras cobre as duas.

## 7. Prova

`make test-conversational-commerce`, em `conversational_commerce/tests/engine/`:

| Prova | Escopo |
|---|---|
| J1 e J2 de ponta a ponta | núcleo |
| O turno atende com a porta de modelo fora; o perfil de teste nunca chama modelo; teto de passos cai e registra | núcleo |
| K05 ato fora da lista: nenhuma execução, queda registrada | `core` |
| K17 envio desconhecido: não marca entregue nem reenvia | `adapter` |
| K18 entregue sem suporte a leitura: "lida" segue não observada | `adapter` |
| K25, K26 instrução embutida na mensagem e no catálogo é dado | `core` |
| K36 sombra: nenhuma escrita em comércio, nenhuma exposição | `adapter` |
| K37 trocar canal ou modelo falso mantém política e autorização | `core` |
| Turno revogado não envia; decisão sobre versão que mudou não executa; o turno grava junto | núcleo |
